"""Fake outside world: models, SearXNG, Serper, pages. No network, always the same answers."""

import json
import re
from typing import Any

import httpx

LLM = "http://llm.example.test/v1"
LLM2 = "http://backup.example.test/v1"
SEARXNG = "http://searxng.example.test"
PRICES = {"Fast shop": "499,90", "Cheap shop": "479,00", "Third shop": "525,50"}


def page(host: str) -> str:
    name = host.split(".")[0].replace("-", " ").capitalize()
    price = PRICES.get(name, "510,00")
    filler = (
        "<p>"
        + "The Widget X200 is a small widget for the workshop, sold since 2025. " * 12
        + "</p>"
    )
    return f"""<html><head><title>{name} - Widget X200</title></head><body><article>
    <h1>Widget X200 at {name}</h1><p>Price: {price} € delivered in 2 days.</p>
    <p>I am sick of losing one hour every evening to copy my stock by hand, says a craftsman of {name}.</p>
    {filler}</article></body></html>"""


class World:
    """Behaviour can be changed by a test: failures, prices of the models, wrong answers."""

    def __init__(self) -> None:
        self.calls: list[tuple[str, str]] = []
        self.prompts: list[tuple[str, str]] = []
        self.search_fails = False
        self.serper_status = 200
        self.llm_status = 200
        self.llm_broken: set[str] = set()  # steps that answer something else than JSON
        self.fenced = True
        self.ask_questions = False
        self.enough = False
        self.chosen = 5  # pages taken in a long list
        self.dead_hosts: set[str] = set()
        self.usage = {"prompt_tokens": 1000, "completion_tokens": 200}
        self.bad_citation = False
        self.verdicts: dict[int, str] = {}  # statement -> verdict, else supported
        self.answers = [1, 2]  # sub-questions that every page answers
        self.on_llm: Any = None
        # Changes the answer of a step: text sent to the model -> response, or None.
        self.refuse: Any = None
        self.finish = "stop"
        self.follow_text = "Yes, in 2 days [1]."
        # Cites the first source of every research shown, and one that does not exist.
        self.project_answer: dict[str, Any] = {"contradictions": [], "enough": True}
        self.last_llm: dict[str, Any] = {}
        self.dead_llm: set[str] = set()  # hosts of the providers that do not answer
        # The European Central Bank: dollars for one euro, and the day. None: no answer.
        self.ecb: tuple[str, str] | None = ("1.0695", "2026-12-24")
        self.served: list[tuple[str, str]] = []  # host and model of each call

    # ---- services ----

    async def service(self, request: httpx.Request) -> httpx.Response:
        url = str(request.url)
        if url.startswith((LLM, LLM2)):
            if request.url.host in self.dead_llm:
                raise httpx.ConnectError("refused")
            if url.endswith("/models"):
                return httpx.Response(200, json={"data": [
                    {"id": "fast-1", "pricing": {"prompt": "0.0000001", "completion": "0.0000004"}, "context_length": 200000},
                    {"id": "smart-1", "pricing": {"prompt": "0.000003", "completion": "0.000015"}, "context_length": 200000},
                ]})  # fmt: skip
            body = json.loads(request.content)
            self.served.append((request.url.host, body["model"]))
            return await self.llm(body)
        if url.startswith(SEARXNG):
            self.calls.append(("searxng", request.url.params["q"]))
            if self.search_fails:
                return httpx.Response(400)
            return httpx.Response(200, json={"results": self.results(request.url.params["q"])})
        if request.url.host == "www.ecb.europa.eu":
            if self.ecb is None:
                raise httpx.ConnectError("refused")
            rate, day = self.ecb
            return httpx.Response(
                200,
                text=f"""<gesmes:Envelope><Cube><Cube time='{day}'>
                <Cube currency='USD' rate='{rate}'/><Cube currency='JPY' rate='168.3'/>
                </Cube></Cube></gesmes:Envelope>""",
            )
        if request.url.host == "google.serper.dev":
            self.calls.append(("serper", json.loads(request.content)["q"]))
            if self.serper_status != 200:
                return httpx.Response(self.serper_status)
            return httpx.Response(200, json={"shopping": [
                {"title": "Widget X200", "source": "Market place", "link": "https://market.example.org/x200", "price": "489,00 €", "delivery": "Free"},
            ], "organic": []})  # fmt: skip
        return httpx.Response(200, json={})

    def results(self, q: str) -> list[dict[str, Any]]:
        hosts = ["fast-shop.example.com", "cheap-shop.example.com", "third-shop.example.com"]
        if "pass two" in q:
            hosts = ["late-shop.example.com"]
        return [
            {
                "url": f"https://www.{h}/x200?utm_source=x",
                "title": f"Widget X200 {h}",
                "content": "A widget",
            }
            for h in hosts
        ]

    def web(self, request: httpx.Request) -> httpx.Response:
        host = request.url.host.removeprefix("www.")
        self.calls.append(("web", host))
        if host in self.dead_hosts or host == "web.archive.org":
            return httpx.Response(404)
        return httpx.Response(200, html=page(host))

    # ---- models ----

    async def llm(self, body: dict[str, Any]) -> httpx.Response:
        schema = body["response_format"]["json_schema"]["schema"]
        user = body["messages"][1]["content"]
        keys = set(schema["properties"])
        step = next(
            name
            for name, key in (
                ("route", "profile"), ("plan", "sub_questions"), ("select", "chosen"), ("read", "pages"),
                ("gaps", "known"), ("group", "groups"), ("report", "findings"), ("test", "capital"),
                ("project", "contradictions"), ("follow", "answer"),
                ("verify", "checks"), ("look", "queries"),
            )
            if key in keys
        )  # fmt: skip
        self.calls.append(("llm", step))
        self.prompts.append((step, user))
        if self.on_llm:
            await self.on_llm(step)
        self.last_llm = body
        if self.refuse and (response := self.refuse(step, user)):
            return response
        if self.llm_status != 200:
            return httpx.Response(
                self.llm_status, json={"error": {"message": "no", "code": self.llm_status}}
            )
        content = (
            "Sorry, I cannot."
            if step in self.llm_broken
            else json.dumps(getattr(self, f"_{step}")(user, schema))
        )
        if self.fenced and step not in self.llm_broken:
            content = f"Here it is:\n```json\n{content}\n```"
        return httpx.Response(200, json={
            "choices": [{"message": {"content": content}, "finish_reason": self.finish}],
            "usage": self.usage,
        })  # fmt: skip

    def _test(self, _: str, __: Any) -> Any:
        return {"capital": "Paris"}

    def _route(self, _: str, __: Any) -> Any:
        return {"profile": "best_price"}

    def _plan(self, user: str, schema: Any) -> Any:
        engines = schema["properties"]["queries"]["items"]["properties"]["engine"]["enum"]
        asks = (
            self.ask_questions
            and "always an empty list" not in user
            and "ANSWERS TO YOUR" not in user
        )
        return {
            "title": "Best offer for the Widget X200",
            "understanding": "Find where to buy the Widget X200 at the lowest total price.",
            "questions_to_requester": ["New only, or refurbished too?"] if asks else [],
            "assumptions": ["Delivery in France"],
            "sub_questions": ["Which shops sell it?", "What is the total price?"],
            "queries": [
                {"engine": e, "text": f"Widget X200 price {e}", "site": None, "language": "fr", "angle": "Offers"}
                for e in engines if e in ("searxng", "serper_shopping")
            ],
        }  # fmt: skip

    def _look(self, _: str, schema: Any) -> Any:
        engines = schema["properties"]["queries"]["items"]["properties"]["engine"]["enum"]
        return {"queries": [{"engine": engines[0], "text": f"Widget {i}", "site": None,
                             "language": "fr", "angle": "First look"} for i in range(3)]}  # fmt: skip

    def _verify(self, user: str, _: Any) -> Any:
        numbers = [int(n) for n in re.findall(r"^=== STATEMENT (\d+) ===", user, re.M)]
        return {"checks": [{"statement": n, "verdict": self.verdicts.get(n, "supported"),
                            "reason": "It says less." if n in self.verdicts else ""} for n in numbers]}  # fmt: skip

    def _select(self, user: str, _: Any) -> Any:
        return {"chosen": [int(n) for n in re.findall(r"^(\d+)\. ", user, re.M)][: self.chosen]}

    def _read(self, user: str, schema: Any) -> Any:
        items = schema["properties"]["pages"]["items"]["properties"]
        out = []
        for number, text in re.findall(r"=== PAGE (\d+) ===\n(.*?)(?==== PAGE|</data)", user, re.S):
            entry: dict[str, Any] = {
                "page": int(number), "relevance": 80, "trust": 70, "trust_reason": "Shop page with price.",
                "kind": "data", "published": "2026-12-20", "bias": [], "leads": ["Widget X300"],
                "answers": self.answers,
                "facts": [{"text": "It is delivered in 2 days.", "quote": "delivered in 2 days"},
                          {"text": "It flies.", "quote": "the Widget X200 can fly over the house"}],
                "extract": "The Widget X200 is sold with delivery in 2 days.",
            }  # fmt: skip
            if "records" in items:
                fields = items["records"]["items"]["properties"]
                price = re.search(r"Price: ([\d,]+)", text)
                seller = re.search(r"(?:Widget X200 at|Seller:) ([\w ]+)", text)
                values = {
                    "product": "Widget X200", "seller": seller[1] if seller else "?", "currency": "EUR",
                    "price": float(price[1].replace(",", ".")) if price else None, "shipping": 0,
                    "condition": "new", "name": seller[1] if seller else "Acme", "event": "Acme buys Foo",
                    "offer": "Stock follow-up for craftsmen", "pricing": "29 € per month",
                    "target": "Craftsmen", "strengths": "Simple", "weaknesses": "No export", "pain": "Copying the stock by hand",
                    "quote": (re.search(r"I am sick.*", text) or [""])[0][:200] or None,
                }  # fmt: skip
                entry["records"] = [{k: values.get(k) for k in fields}]
            if "follow" in items:
                entry["follow"] = [1]
            out.append(entry)
        return {"pages": out}

    def _gaps(self, _: str, schema: Any) -> Any:
        engines = schema["properties"]["queries"]["items"]["properties"]["engine"]["enum"]
        return {
            "known": "Three shops sell it.", "gaps": ["Refurbished offers"], "enough": self.enough,
            "new_questions": [],
            "queries": [{"engine": engines[-1] if "searxng" not in engines else "searxng",
                         "text": "Widget X200 pass two", "site": None, "language": "fr", "angle": "Refurbished"}],
        }  # fmt: skip

    def _group(self, user: str, _: Any) -> Any:
        numbers = [int(n) for n in re.findall(r"^(\d+)\. ", user, re.M)]
        return {
            "groups": [
                {"title": "Stock copied by hand", "summary": "Every evening.", "items": numbers}
            ]
        }

    def _report(self, _: str, __: Any) -> Any:
        findings = [
            {"text": "Cheap shop has the lowest price.", "confidence": "high", "sources": [1, 2]},
            {"text": "Delivery takes 2 days.", "confidence": "medium", "sources": [1]},
        ]
        if self.bad_citation:
            findings.append({"text": "Invented fact.", "confidence": "low", "sources": [999]})
        return {
            "answer": "The best offer is at **Cheap shop**, 479 € delivered [1].", "findings": findings,
            "body": "## Offers\n\nThree shops sell it [1][2]" + (", or not [999]." if self.bad_citation else "."),
            "contradictions": [], "gaps": ["Refurbished offers"], "next_steps": ["Watch the price in January"],
        }  # fmt: skip

    def _follow(self, _: str, __: Any) -> Any:
        return {"answer": self.follow_text, "enough": True}

    def _project(self, user: str, _: Any) -> Any:
        first = [m[1] for m in re.finditer(r"\nSOURCES:\n\[(\d+)\]", user)]
        return {
            "answer": f"Both say so {''.join(f'[{n}]' for n in first)} [999].",
            **self.project_answer,
        }
