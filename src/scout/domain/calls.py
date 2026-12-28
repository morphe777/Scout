"""Which model serves which call.

R-80  Each step belongs to one type of call, and each type has its models, in this order: the
      exception of the profile, the model of the type (else the economical or the strong one),
      the backup.
R-81  The next one serves when the provider of the first is down. An answer that is refused or
      does not fit is not a breakdown: the backup would not make it better.
R-82  A confidential research only uses the providers that the person trusts, backup included.
      No trusted one for a type: the research is refused.
"""

from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field

from scout.domain.errors import LLMError

CallType = Literal["reflection", "sorting", "reading", "writing", "checking"]

# A type without its own model takes this one.
BASE: dict[CallType, str] = {
    "reflection": "smart_model",
    "sorting": "fast_model",
    "reading": "fast_model",
    "writing": "smart_model",
    "checking": "fast_model",
}
TYPE_OF: dict[str, CallType] = {
    "plan": "reflection",
    "gaps": "reflection",
    "route": "sorting",
    "look": "sorting",
    "select": "sorting",
    "group": "sorting",
    "read": "reading",
    "report": "writing",
    "follow": "writing",
    "project": "writing",
    "verify": "checking",
}
DOWN = {"llm_unreachable", "llm_certificate", "llm_timeout", "llm_busy", "llm_error"}

Price = Annotated[float | None, Field(ge=0, le=1000)]


class ModelChoice(BaseModel):
    model_config = ConfigDict(extra="forbid")

    provider_id: int
    model: str = Field(min_length=1, max_length=200)
    input_usd: Price = None  # per million tokens
    output_usd: Price = None


class TypeModels(BaseModel):
    """null: the economical or strong model; no backup."""

    model_config = ConfigDict(extra="forbid")

    model: ModelChoice | None = None
    backup: ModelChoice | None = None


def is_down(e: LLMError) -> bool:
    """R-81: key refused, no credit, model gone, provider silent or busy."""
    return e.fatal or e.code in DOWN
