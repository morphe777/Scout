"""Everything read from or written to the database."""

import hashlib
import json
import secrets
import sqlite3
from pathlib import Path
from typing import Any

from scout.domain.clock import iso, month_start, now
from scout.domain.errors import ScoutError
from scout.domain.passages import fold
from scout.domain.profile import Profile
from scout.engines.registry import CONNECTORS, ENGINES
from scout.profiles import builtins
from scout.vault import Vault

DEFAULTS: dict[str, Any] = {
    # null = unlimited
    "research_cap_eur": 1.0,
    "month_cap_eur": 20.0,
    "usd_eur": 0.92,
    # The rate above follows the European Central Bank, once a day.
    "rate_auto": True,
    "parallel_researches": 2,
    "parallel_pages": 4,
    "page_chars": 24000,
    "cache_days": 7,
    # null = kept for ever
    "retention_days": None,
    "fast_model": None,
    "smart_model": None,
    # Type of call -> its model and its backup.
    "call_models": {},
    # Alerts: where to post them, and the address of the app for their link.
    "webhook_url": "",
    "public_url": "",
}

# Unknown (null) as soon as one call was made before the dollars were kept: never a partial sum.
SUM_USD = "CASE WHEN count(*) = count(cost_usd) THEN coalesce(sum(cost_usd), 0) END"


def row_dict(row: sqlite3.Row | None) -> dict[str, Any] | None:
    return None if row is None else dict(row)


class Store:
    def __init__(self, conn: sqlite3.Connection, vault: Vault) -> None:
        self.conn = conn
        self.vault = vault

    def all(self, sql: str, *args: Any) -> list[dict[str, Any]]:
        return [dict(r) for r in self.conn.execute(sql, args)]

    def one(self, sql: str, *args: Any) -> dict[str, Any] | None:
        return row_dict(self.conn.execute(sql, args).fetchone())

    def value(self, sql: str, *args: Any) -> Any:
        row = self.conn.execute(sql, args).fetchone()
        return None if row is None else row[0]

    def run(self, sql: str, *args: Any) -> sqlite3.Cursor:
        return self.conn.execute(sql, args)

    # ---- settings ----

    def language(self) -> str:
        return str(self.value("SELECT language FROM app"))

    def settings(self) -> dict[str, Any]:
        saved = {r["key"]: json.loads(r["value"]) for r in self.all("SELECT * FROM settings")}
        return {k: saved.get(k, v) for k, v in DEFAULTS.items()}

    def save_settings(self, values: dict[str, Any]) -> None:
        for key, value in values.items():
            self.run("INSERT OR REPLACE INTO settings VALUES (?, ?)", key, json.dumps(value))

    def note(self, key: str) -> Any:
        """What the app remembers for itself, beside the settings."""
        saved = self.value("SELECT value FROM settings WHERE key = ?", f"_{key}")
        return None if saved is None else json.loads(saved)

    def save_note(self, key: str, value: Any) -> None:
        self.save_settings({f"_{key}": value})

    # ---- projects ----

    def project_name(self, name: str) -> str:
        """The way it was first written: « Maison » and « maison » are the same project."""
        name = " ".join(name.split())
        for r in self.all(
            "SELECT name FROM projects UNION SELECT project FROM tokens"
            " UNION SELECT project FROM researches"
        ):
            if name and fold(r["name"]) == fold(name):
                return str(r["name"])
        return name

    # ---- access tokens (only their hash is stored) ----

    @staticmethod
    def _hash(token: str) -> str:
        return hashlib.sha256(token.encode()).hexdigest()

    def create_token(
        self,
        name: str,
        access: str,
        expires_at: float | None,
        month_cap: float | None,
        project: str = "",
    ) -> tuple[int, str]:
        token = "scout_" + secrets.token_urlsafe(32)
        try:
            cur = self.run(
                "INSERT INTO tokens (name, hash, hint, access, created_at, expires_at, month_cap_eur,"
                " project) VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                name, self._hash(token), token[-4:], access, now(), expires_at, month_cap, project,
            )  # fmt: skip
        except sqlite3.IntegrityError:
            raise ScoutError("name_taken", status=409) from None
        return int(cur.lastrowid or 0), token

    def renew_token(self, token_id: int) -> str:
        """A new secret for the same name, caps and history; the old one stops at once."""
        end = self.value("SELECT expires_at FROM tokens WHERE id = ?", token_id)
        if end and end <= now():  # the new one would not work either
            raise ScoutError("token_expired", status=409)
        token = "scout_" + secrets.token_urlsafe(32)
        cur = self.run(
            "UPDATE tokens SET hash = ?, hint = ?, revoked_at = NULL WHERE id = ?",
            self._hash(token), token[-4:], token_id,
        )  # fmt: skip
        if cur.rowcount == 0:
            raise ScoutError("unknown_token", status=404)
        return token

    def check_token(self, token: str) -> dict[str, Any] | None:
        row = self.one("SELECT * FROM tokens WHERE hash = ?", self._hash(token))
        if row is None or row["revoked_at"] or (row["expires_at"] and row["expires_at"] <= now()):
            return None
        if (row["last_used_at"] or 0) < now() - 60:
            self.run("UPDATE tokens SET last_used_at = ? WHERE id = ?", now(), row["id"])
        return row

    def tokens(self) -> list[dict[str, Any]]:
        rows = self.all(
            """SELECT t.id, name, hint, access, month_cap_eur, project, t.created_at, expires_at, revoked_at,
               last_used_at,
               (SELECT count(*) FROM researches r WHERE r.caller = t.name) AS researches,
               (SELECT coalesce(sum(cost_eur), 0) FROM calls c
                WHERE c.caller = t.name AND c.at >= ?) AS month_eur
               FROM tokens t ORDER BY t.created_at DESC""",
            month_start(),
        )
        for r in rows:
            for k in ("created_at", "expires_at", "revoked_at", "last_used_at"):
                r[k] = iso(r[k])
        return rows

    # ---- language model providers ----

    def providers(self) -> list[dict[str, Any]]:
        """Without the keys: only whether one is there, and still readable."""
        rows = self.all("SELECT * FROM providers ORDER BY name")
        for r in rows:
            r["has_key"] = bool(self.vault.open(r.pop("api_key")))
            r["free"], r["trusted"] = bool(r["free"]), bool(r["trusted"])
        return rows

    def provider(self, provider_id: int) -> dict[str, Any]:
        row = self.one("SELECT * FROM providers WHERE id = ?", provider_id)
        if row is None:
            raise ScoutError("unknown_provider", status=404)
        row["api_key"] = self.vault.open(row["api_key"])
        return row

    def model_choices(self) -> list[tuple[str, dict[str, Any]]]:
        """Every model chosen somewhere, with the name of its place."""
        s = self.settings()
        out = [(k, s[k]) for k in ("fast_model", "smart_model")]
        for kind, choice in s["call_models"].items():
            out += [(kind, choice["model"]), (kind, choice["backup"])]
        for r in self.all("SELECT id FROM profiles WHERE data IS NOT NULL"):
            out += [(r["id"], c) for c in self.profile_models(r["id"]).values()]
        return [(place, c) for place, c in out if c]

    # ---- connectors and engines ----

    def connector(self, connector_id: str) -> dict[str, Any]:
        """Settings in clear, for the engines only."""
        known = CONNECTORS[connector_id]
        row = self.one("SELECT * FROM connectors WHERE id = ?", connector_id)
        if row is None:
            return {"enabled": known.enabled, "config": {}, "cost_usd": known.cost_usd}
        config = {k: self.vault.open(v) for k, v in json.loads(row["config"]).items()}
        return {"enabled": bool(row["enabled"]), "config": config, "cost_usd": row["cost_usd"]}

    def ready(self, connector_id: str) -> bool:
        state = self.connector(connector_id)
        needed = [o.key for o in CONNECTORS[connector_id].options if o.required]
        return state["enabled"] and all(state["config"].get(k) for k in needed)

    def connectors(self) -> list[dict[str, Any]]:
        month = {
            r["service"]: r
            for r in self.all(
                """SELECT service, count(*) AS calls, sum(error IS NOT NULL) AS errors,
                   sum(cost_eur) AS eur FROM calls WHERE kind = 'search' AND at >= ? GROUP BY service""",
                month_start(),
            )
        }
        out = []
        for c in CONNECTORS.values():
            state = self.connector(c.id)
            engines = [e.id for e in ENGINES.values() if e.connector == c.id]
            used = [month[e] for e in engines if e in month]
            seen, error = self.health(c.id, engines)
            ready = self.ready(c.id)
            if not state["enabled"]:
                known = "off"
            elif not ready:
                known = "to_set"
            else:
                known = "failing" if error else "ready" if seen else "untested"
            out.append(
                {
                    "id": c.id,
                    "name": c.name,
                    "enabled": state["enabled"],
                    "ready": ready,
                    "state": known,
                    "cost_usd": state["cost_usd"],
                    "engines": engines,
                    "options": [
                        {
                            "key": o.key,
                            "secret": o.secret,
                            "required": o.required,
                            "set": bool(state["config"].get(o.key)),
                            "value": "" if o.secret else state["config"].get(o.key, ""),
                        }
                        for o in c.options
                    ],
                    "month_calls": sum(u["calls"] for u in used),
                    "month_errors": sum(u["errors"] for u in used),
                    "month_eur": sum(u["eur"] for u in used),
                    "last_error": error,
                }
            )
        return out

    def health(self, connector_id: str, engines: list[str]) -> tuple[bool, str | None]:
        """R-28: what its last call or test has shown with the present settings: (was there one,
        its error code). It informs, it never turns a service off."""
        row = self.one("SELECT * FROM connectors WHERE id = ?", connector_id) or {}
        since = row.get("saved_at") or 0
        last = self.one(
            f"SELECT error, at FROM calls WHERE at >= ? AND service IN ({','.join('?' * len(engines)) or 'NULL'})"  # noqa: S608
            " ORDER BY id DESC LIMIT 1",
            since, *engines,
        )  # fmt: skip
        if last:
            return True, last["error"].split(":")[0] if last["error"] else None
        return row.get("checked_at") is not None, row.get("check_error")

    def checked(self, connector_id: str, error: str | None) -> None:
        known = CONNECTORS[connector_id]
        self.run(
            "INSERT OR IGNORE INTO connectors (id, enabled, cost_usd) VALUES (?, ?, ?)",
            connector_id, int(known.enabled), known.cost_usd,
        )  # fmt: skip
        self.run(
            "UPDATE connectors SET checked_at = ?, check_error = ? WHERE id = ?"
            " AND (checked_at IS NULL OR check_error IS NOT ?)",
            now(), error, connector_id, error,
        )  # fmt: skip

    def save_connector(
        self, connector_id: str, enabled: bool, config: dict[str, str | None], cost_usd: float
    ) -> None:
        """config: a missing or null secret keeps the saved one; an empty text deletes it."""
        current = self.connector(connector_id)["config"]
        out = {}
        for o in CONNECTORS[connector_id].options:
            value = config.get(o.key)
            value = current.get(o.key, "") if value is None else value.strip()
            if value:
                out[o.key] = self.vault.seal(value) if o.secret else value
        self.run(
            "INSERT OR REPLACE INTO connectors (id, enabled, config, cost_usd, saved_at)"
            " VALUES (?, ?, ?, ?, ?)",
            connector_id, int(enabled), json.dumps(out), cost_usd, now(),
        )  # fmt: skip

    # ---- profiles ----

    def profiles(self, enabled_only: bool = False) -> list[dict[str, Any]]:
        saved = {r["id"]: r for r in self.all("SELECT * FROM profiles")}
        base = builtins(self.language())
        out = []
        for pid in [*base, *sorted(k for k in saved if k not in base)]:
            row = saved.get(pid)
            custom = row is not None and row["data"] is not None
            data = json.loads(row["data"]) if row and custom else base[pid].model_dump()
            enabled = row is None or bool(row["enabled"])
            if enabled or not enabled_only:
                out.append(
                    {
                        "id": pid,
                        "builtin": pid in base,
                        "modified": custom and pid in base,
                        "enabled": enabled,
                        "profile": Profile.model_validate(data).model_dump(),
                    }
                )
        return out

    def profile(self, profile_id: str) -> dict[str, Any]:
        found = next((p for p in self.profiles() if p["id"] == profile_id), None)
        if found is None:
            raise ScoutError("unknown_profile", profile_id, 404)
        return found

    def profile_models(self, profile_id: str) -> dict[str, dict[str, Any]]:
        """The exceptions of a profile, as they are now; none if it is gone."""
        data = self.value("SELECT data FROM profiles WHERE id = ?", profile_id)
        return json.loads(data).get("models", {}) if data else {}

    def save_profile(self, profile_id: str, enabled: bool, data: Profile | None) -> None:
        self.run(
            "INSERT OR REPLACE INTO profiles (id, enabled, data, updated_at) VALUES (?, ?, ?, ?)",
            profile_id, int(enabled), None if data is None else data.model_dump_json(), now(),
        )  # fmt: skip

    # ---- spending ----

    def record_call(
        self, *, cost_usd: float = 0.0, usd_eur: float | None = None, **call: Any
    ) -> None:
        """R-07: dollars, rate and euros are written together and never change afterwards.
        usd_eur: the rate already used to check the caps, else the one of now."""
        rate = self.settings()["usd_eur"] if usd_eur is None else usd_eur
        call |= {"cost_usd": cost_usd, "usd_eur": rate, "cost_eur": cost_usd * rate}
        if call.get("research_id"):
            sql, key = "SELECT project FROM researches WHERE id = ?", call["research_id"]
        else:
            sql, key = "SELECT project FROM tokens WHERE name = ?", call["caller"]
        project = self.value(sql, key)
        call = {"at": now(), "project": project or "", **call}
        names = ", ".join(call)
        marks = ", ".join("?" * len(call))
        self.run(f"INSERT INTO calls ({names}) VALUES ({marks})", *call.values())  # noqa: S608

    def spent(self, research_id: str) -> float:
        return float(
            self.value(
                "SELECT coalesce(sum(cost_eur), 0) FROM calls WHERE research_id = ?", research_id
            )
        )

    def spent_usd(self, research_id: str) -> float | None:
        value = self.value(f"SELECT {SUM_USD} FROM calls WHERE research_id = ?", research_id)  # noqa: S608
        return None if value is None else float(value)

    def month_spent(self, caller: str | None = None, project: str | None = None) -> float:
        sql = "SELECT coalesce(sum(cost_eur), 0) FROM calls WHERE at >= ?"
        args: list[Any] = [month_start()]
        for column, value in (("caller", caller), ("project", project)):
            if value is not None:
                sql += f" AND {column} = ?"
                args.append(value)
        return float(self.value(sql, *args))

    # ---- researches ----

    def event(self, research_id: str, code: str, level: str = "info", **data: Any) -> None:
        self.run(
            "INSERT INTO events (research_id, at, level, code, data) VALUES (?, ?, ?, ?, ?)",
            research_id, now(), level, code, json.dumps(data, ensure_ascii=False),
        )  # fmt: skip

    def event_once(self, research_id: str, code: str, level: str, **data: Any) -> None:
        known = self.all(
            "SELECT data FROM events WHERE research_id = ? AND code = ?", research_id, code
        )
        if data not in [json.loads(r["data"]) for r in known]:
            self.event(research_id, code, level, **data)

    def readable(self, reader: str | None) -> tuple[str, list[str]]:
        """R-53: the researches that this token may read. None: the person, everything."""
        if reader is None:
            return "1 = 1", []
        return "(coalesce(json_extract(params, '$.confidential'), 0) = 0 OR caller = ?)", [reader]

    def research(self, research_id: str, reader: str | None = None) -> dict[str, Any]:
        row = self.one("SELECT * FROM researches WHERE id = ?", research_id)
        if row is None:
            raise ScoutError("unknown_research", research_id, 404)
        clause, args = self.readable(reader)
        sql = f"SELECT 1 FROM researches WHERE id = ? AND {clause}"  # noqa: S608
        if not self.value(sql, research_id, *args):
            raise ScoutError("confidential_research", research_id, 403)
        for key in ("profile", "params", "questions", "warnings"):
            row[key] = json.loads(row[key])
        for key in ("plan", "report"):
            row[key] = json.loads(row[key]) if row[key] else None
        return row

    def update(self, research_id: str, **values: Any) -> None:
        sets = ", ".join(f"{k} = ?" for k in values)
        out = [
            json.dumps(v, ensure_ascii=False) if isinstance(v, dict | list) else v
            for v in values.values()
        ]
        self.run(f"UPDATE researches SET {sets} WHERE id = ?", *out, research_id)  # noqa: S608
        if "plan" in values or "report" in values:
            self.index(research_id)

    def index(self, research_id: str) -> None:
        """What the search of the past researches reads: one text, already without accents."""
        self.run(
            "UPDATE researches SET search_text = fold(query || ' ' || context || ' ' || project"
            " || ' ' || coalesce(plan, '') || ' ' || coalesce(report, '')) WHERE id = ?",
            research_id,
        )

    def warn(self, research_id: str, code: str, **data: Any) -> None:
        """Shown with the report: what the reader must know about its limits."""
        warnings = json.loads(
            self.value("SELECT warnings FROM researches WHERE id = ?", research_id)
        )
        entry = {"code": code, **data}
        if entry not in warnings:
            self.update(research_id, warnings=[*warnings, entry])
            self.event(research_id, code, "warning", **data)

    def backup(self, folder: Path) -> None:
        """R-71: a whole copy, safe to save while the app writes in the other one."""
        folder.mkdir(exist_ok=True)
        saved = folder / "scout.db"
        draft = folder / "scout.db.new"
        draft.unlink(missing_ok=True)
        self.run("VACUUM INTO ?", str(draft))
        draft.replace(saved)

    def purge(self) -> int:
        """Old pages of the cache, then old researches if a duration is set."""
        s = self.settings()
        self.run("DELETE FROM pages WHERE at < ?", now() - s["cache_days"] * 86400)
        if s["retention_days"] is None:
            return 0
        cur = self.run(
            "DELETE FROM researches WHERE status NOT IN ('queued', 'running') AND created_at < ?",
            now() - s["retention_days"] * 86400,
        )
        return cur.rowcount
