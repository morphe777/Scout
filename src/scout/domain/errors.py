"""Errors with a stable code: the interface translates the code, agents read code and detail."""


class ScoutError(Exception):
    def __init__(self, code: str, detail: str = "", status: int = 400) -> None:
        super().__init__(f"{code}: {detail}" if detail else code)
        self.code = code
        self.detail = detail
        self.status = status


class BudgetReached(ScoutError):
    """R-02: the next call could go over the cap."""

    def __init__(self, code: str = "budget_research") -> None:
        super().__init__(code, status=409)


class LLMError(ScoutError):
    """fatal: trying another page is pointless (key refused, unknown model, login lost...)."""

    def __init__(self, code: str, detail: str = "", fatal: bool = False) -> None:
        super().__init__(code, detail, 502)
        self.fatal = fatal


class EngineError(ScoutError):
    def __init__(self, code: str, detail: str = "") -> None:
        super().__init__(code, detail, 502)
