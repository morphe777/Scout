"""Language models, through any OpenAI-compatible address (OpenRouter, a private gateway...).

R-20  Every answer follows a strict schema and is checked. An answer that does not fit is asked
      again once, then the step fails: it is never replaced by an empty result.
R-21  Every call leaves a line: model, duration, tokens, real cost. When the provider gives no
      usage, or when the answer never came, the cost is estimated on the high side and marked.
      Only a call that never reached the provider, or that it turned away, costs nothing.
R-22  An answer cut by its limit is asked again with twice the room, twice at most.
R-23  A model that refuses to answer is not a wrong answer: said as such, not asked again.
R-24  Harmless differences are put right without a new call. When a part of a list is enough, an
      item that still does not fit after the second try is left out, never the whole answer.
"""

import asyncio
import json
import logging
import re
import time
from collections.abc import Callable
from contextlib import AbstractContextManager, nullcontext
from dataclasses import dataclass
from typing import Any

import httpx
from jsonschema import Draft202012Validator

from scout.domain.errors import LLMError
from scout.net import bad_certificate

log = logging.getLogger("scout.llm")

CUT = "cut before the end"
SHOWN = 30_000  # characters of a wrong answer sent back to be corrected
EXPLAINS = {"reason", "trust_reason"}  # texts that may be left out: empty says the same
FATAL = {"login_required", "limit_reached", "model_not_allowed", "not_ready"}


@dataclass(frozen=True)
class Model:
    provider: str
    base_url: str
    api_key: str
    model: str
    input_usd: float | None  # per million tokens
    output_usd: float | None
    free: bool  # paid by a subscription: costs nothing here
    timeout_s: int
    gate: asyncio.Semaphore
    rate: float  # EUR for one USD

    def cost_usd(self, tokens_in: float, tokens_out: float) -> float:
        if self.free:
            return 0.0
        return (tokens_in * (self.input_usd or 0) + tokens_out * (self.output_usd or 0)) / 1e6

    def cost_eur(self, tokens_in: float, tokens_out: float) -> float:
        return self.cost_usd(tokens_in, tokens_out) * self.rate


@dataclass
class Usage:
    input_tokens: int
    output_tokens: int
    cost_usd: float
    ms: int
    error: str | None = None
    estimated: bool = False
    worst_usd: float | None = None  # R-08: what was expected at most


def obj(**properties: Any) -> dict[str, Any]:
    """Strict object: every key required, nothing more."""
    return {
        "type": "object",
        "properties": properties,
        "required": list(properties),
        "additionalProperties": False,
    }


def arr(items: dict[str, Any]) -> dict[str, Any]:
    return {"type": "array", "items": items}


STR: dict[str, Any] = {"type": "string"}
INT: dict[str, Any] = {"type": "integer"}
NULL_STR: dict[str, Any] = {"type": ["string", "null"]}


def parse_json(text: str) -> Any:
    """The JSON of an answer, even inside a ``` block or after a sentence."""
    text = text.strip()
    try:
        return json.loads(text)
    except ValueError:
        pass
    decoder = json.JSONDecoder()
    at = text.find("{")
    while at >= 0:
        try:
            value, _ = decoder.raw_decode(text, at)
            return value
        except ValueError:
            at = text.find("{", at + 1)
    raise ValueError("no JSON in the answer")


def problem(value: Any, schema: dict[str, Any]) -> str | None:
    error = next(iter(Draft202012Validator(schema).iter_errors(value)), None)
    return None if error is None else f"{error.json_path}: {error.message}"[:300]


def tidy(value: Any, schema: dict[str, Any]) -> Any:
    """R-24: the same answer in the shape asked. Nothing is guessed: what is missing stays so."""
    kinds = schema.get("type")
    kinds = kinds if isinstance(kinds, list) else [kinds]
    if "object" in kinds:
        known: dict[str, Any] = schema.get("properties", {})
        if isinstance(value, list) and len(known) == 1:
            value = {next(iter(known)): value}
        if not isinstance(value, dict):
            return value
        out = {k: tidy(v, known[k]) for k, v in value.items() if k in known}
        for key, inner in known.items():
            if key in EXPLAINS and out.get(key) is None:
                out[key] = ""
            elif key not in out and "null" in (inner.get("type") or []):
                out[key] = None
        return out
    if "array" in kinds and isinstance(value, list):
        return [tidy(v, schema["items"]) for v in value]
    if isinstance(value, str):
        if "enum" in schema:
            low = value.strip().lower()
            return next((e for e in schema["enum"] if str(e).lower() == low), value)
        if "string" not in kinds and re.fullmatch(r"-?\d{1,15}", value.strip()):
            return int(value) if {"integer", "number"} & {*kinds} else value
    return value


def fitting(value: Any, schema: dict[str, Any]) -> Any:
    """R-24: without the items that do not fit. A list that would lose all of them is kept as it
    is, so that the answer is refused: nothing is not a result."""
    if isinstance(value, dict) and schema.get("type") == "object":
        known = schema["properties"]
        return {k: fitting(v, known[k]) if k in known else v for k, v in value.items()}
    if isinstance(value, list) and schema.get("type") == "array":
        kept = [
            v for x in value if problem(v := fitting(x, schema["items"]), schema["items"]) is None
        ]
        return kept or value
    return value


def estimate_tokens(text: str) -> int:
    """High on purpose (accents, JSON): used to hold money, never to bill."""
    return len(text) // 3 + 50


def _ms(started: float) -> int:
    return int((time.monotonic() - started) * 1000)


class LLM:
    def __init__(self, client: httpx.AsyncClient, pause: float = 2.0) -> None:
        self.client = client
        self.pause = pause

    async def ask(
        self,
        model: Model,
        system: str,
        user: str,
        schema: dict[str, Any],
        max_tokens: int,
        record: Callable[[Usage], None],
        guard: Callable[[float], AbstractContextManager[None]] = lambda worst: nullcontext(),
        tries: int = 4,
        partial: bool = False,  # R-24: a part of the items is enough
        excess: float = 1.0,  # R-08: by how much this provider goes over the worst case
    ) -> Any:
        messages = [{"role": "system", "content": system}, {"role": "user", "content": user}]
        error = ""
        text = finish = ""
        value: Any = None
        for attempt in range(3):
            if attempt == 2 and finish != "length":
                break
            if attempt and finish == "length":
                max_tokens = min(max_tokens * 2, 32000)  # R-22
            elif attempt:
                shown = [{"role": "assistant", "content": text}] if 0 < len(text) < SHOWN else []
                messages = [
                    *messages[:2],
                    *shown,
                    {
                        "role": "user",
                        "content": f"Your previous answer was refused ({error}). "
                        "Answer again with only the JSON object that follows the schema.",
                    },
                ]
            async with model.gate:
                text, finish = await self._post(
                    model, messages, schema, max_tokens, record, guard, tries, excess
                )
            value = None
            try:
                value = tidy(parse_json(text), schema)
            except ValueError as e:
                error = CUT if finish == "length" else str(e)
                continue
            wrong = problem(value, schema)
            if wrong is None:
                return value
            error = CUT if finish == "length" else wrong
        if partial and value is not None and finish != "length":
            value = fitting(value, schema)
            if problem(value, schema) is None:
                log.warning("model=%s items left out of an answer", model.model)
                return value
        raise LLMError("llm_bad_answer", error)

    async def _post(
        self,
        model: Model,
        messages: list[dict[str, str]],
        schema: dict[str, Any],
        max_tokens: int,
        record: Callable[[Usage], None],
        guard: Callable[[float], AbstractContextManager[None]],
        tries: int,
        excess: float,
    ) -> tuple[str, str]:
        strict = True
        limit_key = "max_tokens"
        size = estimate_tokens(json.dumps([messages, schema], ensure_ascii=False))
        worst = model.cost_usd(size, max_tokens)
        for attempt in range(4):
            body: dict[str, Any] = {
                "model": model.model,
                "messages": messages,
                limit_key: max_tokens,
            }
            if strict:
                body["response_format"] = {
                    "type": "json_schema",
                    "json_schema": {"name": "answer", "strict": True, "schema": schema},
                }
            else:  # models without structured output: the schema goes in the text
                body["messages"] = [
                    {
                        "role": "system",
                        "content": messages[0]["content"]
                        + "\n\nAnswer only with a JSON object that follows this schema:\n"
                        + json.dumps(schema),
                    },
                    *messages[1:],
                ]
            started = time.monotonic()
            code, detail = "llm_unreachable", ""
            billed = True  # when in doubt
            try:
                with guard(
                    worst * excess * model.rate
                ):  # R-02: before every request, retries included
                    response = await self.client.post(
                        f"{model.base_url.rstrip('/')}/chat/completions",
                        json=body,
                        headers={"Authorization": f"Bearer {model.api_key}"},
                        timeout=httpx.Timeout(model.timeout_s, connect=15),
                    )
            except asyncio.CancelledError:
                # Stopped while the provider was working: it may bill it.
                record(Usage(size, max_tokens, worst, _ms(started), "cancelled", True))
                raise
            except (httpx.ConnectError, httpx.ConnectTimeout, httpx.PoolTimeout) as e:
                billed, detail = False, type(e).__name__
                if bad_certificate(e):
                    code, detail, tries = "llm_certificate", "", 1
            except httpx.TimeoutException:
                code, detail = "llm_timeout", f"{model.timeout_s} s"
            except httpx.HTTPError as e:
                detail = type(e).__name__
            else:
                ms = int((time.monotonic() - started) * 1000)
                try:
                    data = response.json()
                except ValueError:
                    data = {}
                data = data if isinstance(data, dict) else {}
                failure = data.get("error")
                if response.status_code < 400 and not failure and data.get("choices"):
                    return self._answer(model, data, ms, record, size, worst)
                failure = failure if isinstance(failure, dict) else {"message": failure or ""}
                status = failure.get("code") if response.status_code < 400 else response.status_code
                detail = f"HTTP {status}: {str(failure.get('message') or '')[:200]}"
                name = str(failure.get("code") or "")
                if limit_key == "max_tokens" and "max_completion_tokens" in detail:
                    limit_key = "max_completion_tokens"
                    continue
                if (
                    strict
                    and response.status_code in (400, 404, 422)
                    and any(
                        w in detail.lower()
                        for w in ("response_format", "schema", "structured", "json")
                    )
                ):
                    strict = False
                    continue
                if name in FATAL or status in (400, 401, 402, 403, 404, 422):
                    record(Usage(0, 0, 0, ms, detail[:200]))
                    known = {
                        401: "llm_refused",
                        403: "llm_refused",
                        402: "llm_credit",
                        404: "llm_model",
                    }
                    code = f"llm_{name}" if name in ("login_required", "limit_reached") else ""
                    raise LLMError(
                        code or known.get(status if isinstance(status, int) else 0, "llm_rejected"),
                        detail,
                        # One content may be refused (moderation, too long): the next one may pass.
                        fatal=name in FATAL or status in (401, 402, 404),
                    )
                code = "llm_busy" if status == 429 else "llm_error"
                billed = status in (502, 504, 520, 522, 524)  # cut by a gateway on the way back
            ms = int((time.monotonic() - started) * 1000)
            error = f"{code} {detail}".strip()[:200]
            if billed:
                record(Usage(size, max_tokens, worst, ms, error, True))
            else:
                record(Usage(0, 0, 0, ms, error))
            log.warning("model=%s ms=%d %s %s", model.model, ms, code, detail)
            # It may be paid for each time, and a timeout is long: one more try, not three.
            if attempt >= tries - 1 or (billed and attempt >= min(1, tries - 2)):
                raise LLMError(code, detail)
            await asyncio.sleep(self.pause * 3**attempt)
        raise LLMError("llm_error")

    def _answer(
        self,
        model: Model,
        data: dict[str, Any],
        ms: int,
        record: Callable[[Usage], None],
        size: int,
        worst: float,
    ) -> tuple[str, str]:
        choice = data["choices"][0]
        message = choice.get("message") or {}
        text = str(message.get("content") or "")
        finish = str(choice.get("finish_reason") or "")
        declined = not text.strip() and (message.get("refusal") or finish == "content_filter")
        usage = data.get("usage") or {}
        tokens_in = int(usage.get("prompt_tokens") or 0)
        tokens_out = int(usage.get("completion_tokens") or 0)
        reported = usage.get("cost")
        estimated = not (tokens_in or tokens_out or reported)
        if estimated:
            tokens_in, tokens_out = size, estimate_tokens(text)
        cost = model.cost_usd(tokens_in, tokens_out)
        if isinstance(reported, int | float) and reported > 0:
            details = usage.get("cost_details") or {}
            if usage.get("is_byok"):  # the provider's own bill comes on top
                reported += float(details.get("upstream_inference_cost") or 0)
            cost = 0.0 if model.free else float(reported)
        elif reported is not None and cost > 0:
            # « 0 » for a model that has a price: no cap could be kept with it.
            estimated = True
        error = "llm_declined" if declined else None
        record(Usage(tokens_in, tokens_out, cost, ms, error, estimated, worst))
        log.info(
            "model=%s ms=%d in=%d out=%d usd=%.5f", model.model, ms, tokens_in, tokens_out, cost
        )
        if declined:  # R-23
            raise LLMError("llm_declined", str(message.get("refusal") or finish)[:200])
        return text, finish

    async def models(self, base_url: str, api_key: str) -> list[dict[str, Any]]:
        """Models offered by a provider, with their price in USD per million tokens if given."""
        try:
            response = await self.client.get(
                f"{base_url.rstrip('/')}/models",
                headers={"Authorization": f"Bearer {api_key}"},
                timeout=20,
            )
        except httpx.HTTPError as e:
            if bad_certificate(e):
                raise LLMError("llm_certificate") from None
            raise LLMError("llm_unreachable", type(e).__name__) from None
        if response.status_code >= 400:
            code = "llm_refused" if response.status_code in (401, 403) else "llm_error"
            raise LLMError(code, f"HTTP {response.status_code}")
        try:
            items = response.json()["data"]
        except (ValueError, KeyError, TypeError):
            raise LLMError("llm_error", "unexpected answer") from None

        def price(m: dict[str, Any], key: str) -> float | None:
            try:
                value = float((m.get("pricing") or {})[key])
            except (KeyError, TypeError, ValueError):
                return None
            return round(value * 1e6, 4) if value >= 0 else None

        return [
            {
                "id": str(m["id"]),
                "input_usd": price(m, "prompt"),
                "output_usd": price(m, "completion"),
                "context": m.get("context_length"),
            }
            for m in items
            if m.get("id")
        ]
