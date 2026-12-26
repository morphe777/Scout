"""Business rules, by ID."""

from datetime import datetime

import pytest

from scout.domain.budget import Budget, Hold, Limit, effective_cap
from scout.domain.clock import PARIS, month_start, today
from scout.domain.errors import BudgetReached
from scout.domain.profile import Profile, RecordSpec
from scout.domain.records import arrange, clean, number, record_key, useful
from scout.domain.research import check_report, fix_citations, order, pick, volume
from scout.domain.urls import domain_of, in_domains, is_web, page_key, public_ip
from scout.llm import obj, parse_json, problem
from scout.profiles import builtins


def paris(*args: int) -> float:
    return datetime(*args, tzinfo=PARIS).timestamp()  # type: ignore[arg-type,misc]


def test_r01_months_are_paris_months() -> None:
    # 31 January 23:30 in Paris is still January; 1 February 00:30 is 31 January in UTC.
    assert month_start(paris(2027, 1, 31, 23, 30)) == paris(2027, 1, 1)
    assert month_start(paris(2027, 2, 1, 0, 30)) == paris(2027, 2, 1)
    assert today(paris(2026, 12, 31, 23, 59)).isoformat() == "2026-12-31"


def test_r01_no_cap_is_unlimited() -> None:
    with Budget([Limit("budget_month", None, lambda: 1e9)]).hold(1e6):
        pass


def test_r02_calls_in_parallel_cannot_go_over_the_cap() -> None:
    budget = Budget([Limit("budget_research", 1.0, lambda: 0.4)])
    with budget.hold(0.5):
        with pytest.raises(BudgetReached) as e, budget.hold(0.2):
            pass
        assert e.value.code == "budget_research"
    with budget.hold(0.6):
        pass


def test_r02_month_is_shared_between_researches() -> None:
    shared = Hold()
    a = Budget([Limit("budget_month", 1.0, lambda: 0.0, shared)])
    b = Budget([Limit("budget_month", 1.0, lambda: 0.0, shared)])
    with a.hold(0.7), pytest.raises(BudgetReached), b.hold(0.5):
        pass


def test_r03_the_report_is_set_aside() -> None:
    budget = Budget([Limit("budget_research", 1.0, lambda: 0.0)])
    budget.set_aside(0.5)
    with pytest.raises(BudgetReached), budget.hold(0.6):
        pass
    with budget.hold(0.6, final=True):
        pass


def test_r04_lowest_cap_wins() -> None:
    assert effective_cap(1.0, 5.0) == 1.0
    assert effective_cap(None, 5.0) == 5.0
    assert effective_cap(None, None) is None


@pytest.mark.parametrize(
    "other",
    [
        "http://example.com/a/",
        "https://www.example.com/a?utm_source=x",
        "https://example.com/a#part",
        "https://EXAMPLE.com:443/a",
    ],
)
def test_r05_same_page_same_key(other: str) -> None:
    assert page_key(other) == page_key("https://example.com/a")


def test_r05_different_pages_stay_apart() -> None:
    assert page_key("https://example.com/p?id=1") != page_key("https://example.com/p?id=2")
    thread = page_key("https://www.reddit.com/r/Freelancers/comments/1sj14r0/how_do_you/")
    assert thread == page_key("https://old.reddit.com/r/Freelancers/comments/1sj14r0/?tl=fr")
    assert thread != page_key("https://www.reddit.com/r/Freelancers/comments/1sj14r1/how_do_you/")
    assert page_key("https://example.com/A") != page_key("https://example.com/a")


@pytest.mark.parametrize(
    "ip", ["127.0.0.1", "10.0.0.1", "192.168.1.1", "169.254.169.254", "::1", "fd00::1", "::ffff:10.0.0.1", "0.0.0.0", "100.64.0.1"]
)  # fmt: skip
def test_r06_private_addresses(ip: str) -> None:
    assert not public_ip(ip)


def test_r06_public_addresses_and_schemes() -> None:
    assert public_ip("93.184.216.34")
    assert is_web("https://example.com/x")
    assert not is_web("file:///etc/passwd")
    assert not is_web("https://user:pw@example.com/")
    assert domain_of("https://www.Example.com/x") == "example.com"
    assert in_domains("https://old.reddit.com/r/x", ["reddit.com"])
    assert not in_domains("https://notreddit.com", ["reddit.com"])


@pytest.mark.parametrize(
    ("text", "value"),
    [
        ("1 299,90 €", 1299.90), ("1,299.90", 1299.90), ("1.299,90", 1299.90), ("499", 499.0),
        ("1\u202f299 €", 1299.0), ("1,299", 1299.0), ("4,5/5", 4.5), ("0.125", 0.125), ("free", None),
        (True, None), (12.5, 12.5), ("1,234,567", 1234567.0),
    ],
)  # fmt: skip
def test_r11_numbers(text: object, value: float | None) -> None:
    assert number(text) == value


SPEC = RecordSpec.model_validate(
    {
        "name": "Offers",
        "fields": [
            {"key": "seller", "label": "Seller", "required": True},
            {"key": "price", "label": "Price", "type": "price", "required": True},
            {"key": "shipping", "label": "Shipping", "type": "price"},
            {"key": "total", "label": "Total", "type": "price", "sum_of": ["price", "shipping"]},
            {"key": "currency", "label": "Currency"},
            {"key": "quote", "label": "Quote", "type": "quote"},
        ],
        "key_fields": ["seller", "price"],
        "sort_by": "total",
    }
)


def test_r10_a_quote_must_be_in_the_page() -> None:
    page = "He said: « I’m sick of this tool, really » and left."
    data, _ = clean({"seller": "A", "quote": "I'm sick of this tool"}, SPEC, page)
    assert data["quote"] == "I'm sick of this tool"
    data, _ = clean({"seller": "A", "quote": "I love this tool so much"}, SPEC, page)
    assert data["quote"] is None


@pytest.mark.parametrize(
    ("page", "found"),
    [
        ("now 1 299,90 € only", True), ("$1,299.90", True), ("price 1299.9 EUR", True),
        ("11299,90", False), ("1299,95 €", False), ("1 299,901", False), ("1299€90", True),
    ],
)  # fmt: skip
def test_r11_a_price_is_checked_in_the_page(page: str, found: bool) -> None:
    _, unverified = clean({"seller": "A", "price": 1299.90}, SPEC, page)
    assert ("price" not in unverified) is found


def test_r11_total_adds_known_shipping() -> None:
    data, _ = clean({"seller": "A", "price": 10, "shipping": 4.9}, SPEC, "10 € + 4,90 €")
    assert data["total"] == 14.9
    data, _ = clean({"seller": "A", "price": None, "shipping": 4.9}, SPEC, "")
    assert data["total"] is None
    assert not useful(data, SPEC)


def test_r12_r13_duplicates_and_sort() -> None:
    def row(seller: str, total: float | None, currency: str = "EUR") -> dict[str, object]:
        data = {"seller": seller, "price": total, "total": total, "currency": currency}
        return {"data": data, "unverified": [], "source_id": 1}

    rows = [row("B", 100), row("A", 9), row("b", 100), row("C", None), row("D", 5, "USD")]
    out = arrange(rows, SPEC)  # type: ignore[arg-type]
    # 9 before 100 (not text order), other currency after, unknown last, « b » is a duplicate.
    assert [r["data"]["seller"] for r in out] == ["A", "B", "D", "C"]
    assert record_key({"seller": None, "price": None}, SPEC, 7) == "#7"


def test_r20_json_is_found_in_a_talkative_answer() -> None:
    assert parse_json('```json\n{"a": 1}\n```') == {"a": 1}
    assert parse_json('Of course {here}: {"a": {"b": 2}} done') == {"a": {"b": 2}}
    with pytest.raises(ValueError, match="no JSON"):
        parse_json("sorry")
    schema = obj(a={"type": "integer"})
    assert problem({"a": 1}, schema) is None
    assert problem({"a": "1"}, schema) and problem({}, schema) and problem({"a": 1, "b": 2}, schema)


def profile(**changes: object) -> Profile:
    base = builtins("fr")["general"].model_dump()
    return Profile.model_validate({**base, "iterations": 2, "queries": 10, "pages": 15, **changes})


def test_r30_depth() -> None:
    p = profile()
    assert volume(p, "quick") == (1, 5, 8)
    assert volume(p, "standard") == (2, 10, 15)
    assert volume(p, "deep") == (3, 20, 30)


def candidate(url: str, **changes: object) -> dict[str, object]:
    row = {
        "url": url,
        "score": 0,
        "hits": 1,
        "content": None,
        "snippet": "Some words",
        "engines": "[]",
    }
    return {**row, **changes}


def test_r32_one_site_does_not_take_all_the_room() -> None:
    p = profile(preferred_domains=["good.example"])
    rows = [candidate(f"https://big.example/{i}") for i in range(20)]
    rows += [candidate(f"https://good.example/{i}") for i in range(8)]
    chosen = pick(rows, 12, p)  # type: ignore[arg-type]
    assert sum("big" in c["url"] for c in chosen) == 4
    assert len(chosen) == 12
    ranked = order([candidate("https://a.example"), candidate("https://b.example", hits=3)], p)  # type: ignore[list-item]
    assert ranked[0]["url"] == "https://b.example"


def test_r33_citations() -> None:
    assert fix_citations("Yes [1, 99], no [99]. See [2][3]", {1, 2}) == "Yes [1], no. See [2]"
    base = {"answer": "x [9]", "body": "", "contradictions": [], "gaps": [], "next_steps": []}
    found = [{"text": "a", "sources": [1, 1, 9]}, {"text": "b", "sources": [9]}]
    out, removed = check_report({**base, "findings": found}, {1})
    assert removed == 1
    assert out["findings"] == [{"text": "a", "sources": [1]}]
    assert out["answer"] == "x "


def test_builtin_profiles_are_the_same_in_both_languages() -> None:
    from scout.engines.registry import ENGINES

    fr, en = builtins("fr"), builtins("en")
    assert list(fr) == list(en) and len(fr) >= 10
    for pid in fr:
        assert set(fr[pid].engines) <= set(ENGINES)
        a, b = fr[pid].records, en[pid].records
        assert (a is None) == (b is None)
        if a and b:
            assert [f.key for f in a.fields] == [f.key for f in b.fields]
