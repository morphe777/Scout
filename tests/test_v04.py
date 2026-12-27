"""Dollars, rate and euros of each call, and the rate of the day."""

import asyncio
import sqlite3
from pathlib import Path

import pytest

from conftest import Harness
from scout.db import MIGRATIONS, migrate
from scout.domain.errors import ScoutError
from scout.rates import RETRY_S, read_ecb

DAY = 86400.0
NOON = 1798714800.0  # 2026-12-31 12:00 in Paris


async def rate(h: Harness, **values: object) -> dict[str, object]:
    r = await h.http.put("/api/settings", json=values)
    assert r.status_code == 200, r.text
    return dict(r.json())


async def test_r07_a_past_cost_never_changes(h: Harness) -> None:
    """A research paid 1.40 dollar keeps its euros when the rate moves ten days later."""
    made = await h.research()
    h.store.run("DELETE FROM calls")
    await rate(h, usd_eur=0.92)
    paid = {"research_id": made["id"], "caller": "admin", "kind": "llm", "service": "Fake"}
    h.store.record_call(**paid, cost_usd=1.4)
    await rate(h, usd_eur=0.5)
    r = (await h.http.get(f"/api/researches/{made['id']}")).json()
    assert (r["cost_usd"], r["cost_eur"]) == (pytest.approx(1.4), pytest.approx(1.288))
    # Resumed after the change: each call at its own rate.
    h.store.record_call(**paid, cost_usd=1.0)
    r = (await h.http.get(f"/api/researches/{made['id']}")).json()
    assert (r["cost_usd"], r["cost_eur"]) == (pytest.approx(2.4), pytest.approx(1.788))
    assert [c["usd_eur"] for c in h.store.all("SELECT usd_eur FROM calls ORDER BY id")] == [0.92, 0.5]  # fmt: skip


async def test_r07_every_call_keeps_the_three_figures(h: Harness) -> None:
    await rate(h, usd_eur=0.8)
    r = await h.research()
    calls = h.store.all("SELECT * FROM calls WHERE research_id = ?", r["id"])
    assert {c["kind"] for c in calls} == {"llm", "search"}
    for c in calls:
        assert c["usd_eur"] == 0.8 and c["cost_eur"] == pytest.approx(c["cost_usd"] * 0.8)
    assert {c["kind"] for c in calls if c["cost_usd"] > 0} == {"llm", "search"}
    s = (await h.http.get("/api/spending")).json()
    assert s["total_eur"] == pytest.approx(s["total_usd"] * 0.8) and s["total_usd"] > 0
    for part in ("by_service", "by_type", "by_profile", "by_caller", "by_project"):
        assert all(x["eur"] == pytest.approx(x["usd"] * 0.8) for x in s[part])
    detail = (await h.http.get(f"/api/researches/{r['id']}")).json()
    assert sum(c["usd"] for c in detail["costs"]) == pytest.approx(detail["cost_usd"])


async def test_r07_an_older_call_has_no_dollars(h: Harness) -> None:
    r = await h.research()
    h.store.run("UPDATE calls SET cost_usd = NULL WHERE id = (SELECT min(id) FROM calls)")
    out = (await h.http.get(f"/api/researches/{r['id']}")).json()
    assert out["cost_usd"] is None and out["cost_eur"] > 0  # never a partial sum
    assert (await h.http.get("/api/spending")).json()["total_usd"] is None


def test_r07_an_older_database_keeps_its_euros(tmp_path: Path) -> None:
    path = tmp_path / "scout.db"
    with sqlite3.connect(path) as conn:
        for script in MIGRATIONS[:3]:
            conn.executescript(script.replace("fold(", "lower("))
        conn.execute("PRAGMA user_version = 3")
        for cost in (1.288, 0):
            conn.execute(
                "INSERT INTO calls (at, caller, kind, service, cost_eur) VALUES (1, 'a', 'llm', 'x', ?)",
                (cost,),
            )
    assert not migrate(path)
    with sqlite3.connect(path) as conn:
        rows = conn.execute("SELECT cost_eur, cost_usd, usd_eur FROM calls ORDER BY id").fetchall()
    assert rows == [(1.288, None, None), (0, 0, None)]


def test_r08_the_answer_of_the_bank() -> None:
    xml = """<Cube time='2026-12-24'><Cube currency='USD' rate='1.0695'/></Cube>"""
    assert read_ecb(xml) == ("2026-12-24", 0.935)
    for wrong in ("", "<html>", xml.replace("1.0695", "0"), xml.replace("USD", "JPY")):
        with pytest.raises(ValueError):
            read_ecb(wrong)


async def test_r08_once_a_day_then_again(h: Harness, monkeypatch: pytest.MonkeyPatch) -> None:
    clock = [NOON]
    monkeypatch.setattr("scout.rates.now", lambda: clock[0])
    rates = h.services.rates
    rates.tried = 0
    assert not rates.due()  # typed by hand: left alone
    h.store.save_settings({"rate_auto": True})
    assert rates.due()
    await rates.update(daily=True)
    assert h.store.settings()["usd_eur"] == 0.935
    clock[0] += 2 * RETRY_S
    assert not rates.due()
    clock[0] = NOON + 12 * 3600 + 60  # past midnight in Paris, on the 1st of January
    assert rates.due()
    h.world.ecb = ("1.25", "2026-12-31")
    await rates.update(daily=True)
    assert h.store.settings()["usd_eur"] == 0.8
    # The same rate again (week-end): read all the same, and done for the day.
    clock[0] += DAY
    await rates.update(daily=True)
    assert not rates.due()


async def test_r08_a_silent_bank_changes_nothing(
    h: Harness, monkeypatch: pytest.MonkeyPatch
) -> None:
    clock = [NOON]
    monkeypatch.setattr("scout.rates.now", lambda: clock[0])
    h.world.ecb = None
    h.store.save_settings({"rate_auto": True})
    r = await h.http.post("/api/settings/rate/update")
    assert (r.status_code, r.json()["detail"]) == (502, "rate_failed")
    s = (await h.http.get("/api/settings")).json()
    assert s["usd_eur"] == 1.0 and s["rate_error"] == "ConnectError"
    assert not h.services.rates.due()
    clock[0] += RETRY_S
    assert h.services.rates.due()
    assert (await h.research())["status"] == "completed"
    h.world.ecb = ("1.0695", "2026-12-24")
    s = (await h.http.post("/api/settings/rate/update")).json()
    assert (s["usd_eur"], s["rate_day"], s["rate_error"]) == (0.935, "2026-12-24", None)


async def test_r08_the_app_does_it_alone(h: Harness) -> None:
    h.services.rates.tried = 0
    await rate(h, rate_auto=True)  # wakes the queue, which reads the rate
    for _ in range(200):
        if h.store.settings()["usd_eur"] == 0.935:
            break
        await asyncio.sleep(0.01)
    assert h.store.settings()["usd_eur"] == 0.935
    # Typed by hand again: it stays, and no longer passes for the bank's.
    s = await rate(h, rate_auto=False, usd_eur=0.9)
    assert (s["usd_eur"], s["rate_day"]) == (0.9, None) and not h.services.rates.due()


async def test_r08_turned_off_while_the_bank_answers(h: Harness) -> None:
    await h.services.rates.update(daily=True)  # rate_auto is off
    assert h.store.settings()["usd_eur"] == 1.0
    with pytest.raises(ScoutError):
        h.world.ecb = None
        await h.services.rates.update()


async def test_r08_back_to_the_bank_without_waiting(h: Harness) -> None:
    """The hour of patience follows a failure, not a rate read just before."""
    await h.http.post("/api/settings/rate/update")
    await rate(h, usd_eur=0.9)
    h.store.save_settings({"rate_auto": True})
    assert h.services.rates.due()
