"""SQLite database of the app, one file in the data folder."""

import os
import sqlite3
from collections.abc import Iterator
from contextlib import closing, contextmanager
from pathlib import Path

from scout.domain.passages import fold

MIGRATIONS = [
    """
    CREATE TABLE app (
        id INTEGER PRIMARY KEY CHECK (id = 1),
        password_hash TEXT,
        language TEXT NOT NULL DEFAULT 'fr'
    );
    INSERT INTO app (id) VALUES (1);
    CREATE TABLE sessions (
        hash TEXT PRIMARY KEY, created_at REAL NOT NULL, expires_at REAL NOT NULL
    );
    CREATE TABLE settings (key TEXT PRIMARY KEY, value TEXT NOT NULL);
    CREATE TABLE tokens (
        id INTEGER PRIMARY KEY, name TEXT NOT NULL UNIQUE, hash TEXT NOT NULL UNIQUE,
        hint TEXT NOT NULL, access TEXT NOT NULL CHECK (access IN ('read', 'write')),
        month_cap_eur REAL, created_at REAL NOT NULL, expires_at REAL, revoked_at REAL,
        last_used_at REAL,
        -- Given to the researches that name none.
        project TEXT NOT NULL DEFAULT ''
    );
    CREATE TABLE projects (name TEXT PRIMARY KEY, month_cap_eur REAL);
    CREATE TABLE providers (
        id INTEGER PRIMARY KEY, name TEXT NOT NULL UNIQUE, base_url TEXT NOT NULL,
        api_key TEXT NOT NULL DEFAULT '', free INTEGER NOT NULL DEFAULT 0,
        max_parallel INTEGER NOT NULL DEFAULT 2, timeout_s INTEGER NOT NULL DEFAULT 600
    );
    CREATE TABLE connectors (
        id TEXT PRIMARY KEY, enabled INTEGER NOT NULL, config TEXT NOT NULL DEFAULT '{}',
        cost_usd REAL NOT NULL DEFAULT 0
    );
    -- data NULL = built-in profile, not changed by the user: its text comes from the app.
    CREATE TABLE profiles (
        id TEXT PRIMARY KEY, enabled INTEGER NOT NULL DEFAULT 1,
        data TEXT, updated_at REAL NOT NULL
    );
    CREATE TABLE researches (
        id TEXT PRIMARY KEY, query TEXT NOT NULL, context TEXT NOT NULL DEFAULT '',
        project TEXT NOT NULL DEFAULT '', watch_id INTEGER,
        -- '' = not chosen yet: the first step of the research does it.
        profile_id TEXT NOT NULL, profile TEXT NOT NULL, params TEXT NOT NULL,
        caller TEXT NOT NULL, status TEXT NOT NULL, stage TEXT NOT NULL DEFAULT 'plan',
        iteration INTEGER NOT NULL DEFAULT 0, finish_early TEXT,
        questions TEXT NOT NULL DEFAULT '[]', answer TEXT NOT NULL DEFAULT '',
        plan TEXT, report TEXT, warnings TEXT NOT NULL DEFAULT '[]',
        error TEXT, error_detail TEXT NOT NULL DEFAULT '',
        created_at REAL NOT NULL, started_at REAL, finished_at REAL, active_s REAL NOT NULL DEFAULT 0,
        search_text TEXT NOT NULL DEFAULT ''
    );
    CREATE INDEX researches_created ON researches (created_at);
    CREATE TABLE queries (
        id INTEGER PRIMARY KEY, research_id TEXT NOT NULL REFERENCES researches ON DELETE CASCADE,
        iteration INTEGER NOT NULL, engine TEXT NOT NULL, text TEXT NOT NULL,
        angle TEXT NOT NULL DEFAULT '', language TEXT NOT NULL DEFAULT 'en',
        status TEXT NOT NULL DEFAULT 'pending',
        results INTEGER, error TEXT
    );
    CREATE INDEX queries_research ON queries (research_id, iteration);
    CREATE TABLE sources (
        id INTEGER PRIMARY KEY, research_id TEXT NOT NULL REFERENCES researches ON DELETE CASCADE,
        iteration INTEGER NOT NULL, key TEXT NOT NULL, url TEXT NOT NULL,
        title TEXT NOT NULL DEFAULT '', snippet TEXT NOT NULL DEFAULT '',
        engines TEXT NOT NULL DEFAULT '[]', angle TEXT NOT NULL DEFAULT '', hits INTEGER NOT NULL DEFAULT 1,
        content TEXT, full_url TEXT, partial TEXT, published TEXT, score REAL, status TEXT NOT NULL DEFAULT 'found', reason TEXT,
        via TEXT, extract TEXT, relevance INTEGER, trust INTEGER, trust_reason TEXT,
        kind TEXT, bias TEXT NOT NULL DEFAULT '[]', leads TEXT NOT NULL DEFAULT '[]', number INTEGER,
        UNIQUE (research_id, key)
    );
    CREATE TABLE records (
        id INTEGER PRIMARY KEY, research_id TEXT NOT NULL REFERENCES researches ON DELETE CASCADE,
        source_id INTEGER NOT NULL REFERENCES sources ON DELETE CASCADE,
        data TEXT NOT NULL, unverified TEXT NOT NULL DEFAULT '[]', group_id INTEGER
    );
    CREATE INDEX records_research ON records (research_id);
    CREATE TABLE groups (
        id INTEGER PRIMARY KEY, research_id TEXT NOT NULL REFERENCES researches ON DELETE CASCADE,
        title TEXT NOT NULL, summary TEXT NOT NULL
    );
    CREATE TABLE syntheses (
        research_id TEXT NOT NULL REFERENCES researches ON DELETE CASCADE,
        iteration INTEGER NOT NULL, data TEXT NOT NULL, PRIMARY KEY (research_id, iteration)
    );
    CREATE TABLE questions (
        id INTEGER PRIMARY KEY, research_id TEXT NOT NULL REFERENCES researches ON DELETE CASCADE,
        at REAL NOT NULL, caller TEXT NOT NULL, question TEXT NOT NULL,
        status TEXT NOT NULL DEFAULT 'pending', answer TEXT NOT NULL DEFAULT '',
        enough INTEGER NOT NULL DEFAULT 0, error TEXT
    );
    -- A research made again on its own: request = the body of POST /api/researches.
    CREATE TABLE watches (
        id INTEGER PRIMARY KEY, name TEXT NOT NULL, request TEXT NOT NULL,
        every TEXT NOT NULL CHECK (every IN ('day', 'week', 'month')), hour INTEGER NOT NULL,
        -- Weekday (0 = Monday) or day of the month, depending on `every`.
        day INTEGER NOT NULL DEFAULT 0,
        enabled INTEGER NOT NULL DEFAULT 1, created_at REAL NOT NULL, next_at REAL NOT NULL,
        error TEXT, tries INTEGER NOT NULL DEFAULT 0, retry_at REAL
    );
    CREATE TABLE events (
        id INTEGER PRIMARY KEY, research_id TEXT NOT NULL REFERENCES researches ON DELETE CASCADE,
        at REAL NOT NULL, level TEXT NOT NULL, code TEXT NOT NULL, data TEXT NOT NULL DEFAULT '{}'
    );
    CREATE INDEX events_research ON events (research_id);
    -- Paid or not, every outside call: kept when a research is deleted (spending stays true).
    CREATE TABLE calls (
        id INTEGER PRIMARY KEY, at REAL NOT NULL, research_id TEXT, caller TEXT NOT NULL,
        profile_id TEXT NOT NULL DEFAULT '', kind TEXT NOT NULL, service TEXT NOT NULL,
        model TEXT NOT NULL DEFAULT '', step TEXT NOT NULL DEFAULT '',
        input_tokens INTEGER NOT NULL DEFAULT 0, output_tokens INTEGER NOT NULL DEFAULT 0,
        cost_eur REAL NOT NULL DEFAULT 0, ms INTEGER NOT NULL DEFAULT 0, error TEXT, project TEXT NOT NULL DEFAULT '',
        estimated INTEGER NOT NULL DEFAULT 0
    );
    CREATE INDEX calls_at ON calls (at);
    CREATE INDEX calls_research ON calls (research_id);
    CREATE TABLE pages (url TEXT PRIMARY KEY, at REAL NOT NULL, data TEXT NOT NULL);
    """,
    """
    -- Which query found which source, and at what rank.
    CREATE TABLE finds (
        query_id INTEGER NOT NULL REFERENCES queries ON DELETE CASCADE,
        source_id INTEGER NOT NULL REFERENCES sources ON DELETE CASCADE,
        rank INTEGER NOT NULL, PRIMARY KEY (query_id, source_id)
    ) WITHOUT ROWID;
    CREATE INDEX finds_source ON finds (source_id);
    -- The words really used when the first ones found nothing; suggestions of the engine.
    ALTER TABLE queries ADD COLUMN widened TEXT;
    ALTER TABLE queries ADD COLUMN related TEXT NOT NULL DEFAULT '[]';
    -- shown: already given to the model that chooses. flags: old, retracted, unreadable.
    ALTER TABLE sources ADD COLUMN shown INTEGER NOT NULL DEFAULT 0;
    ALTER TABLE sources ADD COLUMN flags TEXT NOT NULL DEFAULT '[]';
    ALTER TABLE sources ADD COLUMN answers TEXT NOT NULL DEFAULT '[]';
    ALTER TABLE sources ADD COLUMN facts TEXT NOT NULL DEFAULT '[]';
    ALTER TABLE sources ADD COLUMN sketch TEXT NOT NULL DEFAULT '[]';
    -- Number of the source that carries the same text.
    ALTER TABLE sources ADD COLUMN copy_of INTEGER;
    -- Sites that refused the last readings.
    CREATE TABLE unreadable (
        domain TEXT PRIMARY KEY, times INTEGER NOT NULL, at REAL NOT NULL
    );
    -- The pages kept before did not carry their links.
    DELETE FROM pages;
    """,
    """
    -- May serve the confidential researches.
    ALTER TABLE providers ADD COLUMN trusted INTEGER NOT NULL DEFAULT 0;
    -- Made again without the period, on the same site.
    ALTER TABLE queries ADD COLUMN undated INTEGER NOT NULL DEFAULT 0;
    """,
    """
    -- R-07: what was paid in dollars, and the rate of that moment. Null: call made before they
    -- were kept. Its euros stay as they are. What was free is 0 in both.
    ALTER TABLE calls ADD COLUMN cost_usd REAL;
    ALTER TABLE calls ADD COLUMN usd_eur REAL;
    UPDATE calls SET cost_usd = 0 WHERE cost_eur = 0;
    """,
    """
    -- R-28: what the last test showed, and since when the settings are these ones.
    ALTER TABLE connectors ADD COLUMN saved_at REAL NOT NULL DEFAULT 0;
    ALTER TABLE connectors ADD COLUMN checked_at REAL;
    ALTER TABLE connectors ADD COLUMN check_error TEXT;
    """,
    """
    -- R-83: why the collection ended. Null: not over, or made before it was kept and not known.
    ALTER TABLE researches ADD COLUMN stop_reason TEXT;
    UPDATE researches SET stop_reason = (
        SELECT code FROM events e WHERE e.research_id = researches.id AND code IN (
            'enough', 'saturated', 'stopped_by_user', 'stopped_too_long', 'budget_research',
            'budget_month', 'budget_token', 'budget_project') ORDER BY e.id DESC LIMIT 1)
    WHERE status IN ('completed', 'partial') AND NOT EXISTS (
        SELECT 1 FROM events e WHERE e.research_id = researches.id AND code = 'resumed');
    -- R-08: what the call could cost at most, to compare with what it did cost.
    ALTER TABLE calls ADD COLUMN worst_usd REAL;
    CREATE INDEX calls_step ON calls (step, model, service);
    -- R-90: a question to all the researches of a project. researches: those it was answered from.
    CREATE TABLE project_questions (
        id INTEGER PRIMARY KEY, project TEXT NOT NULL, at REAL NOT NULL, caller TEXT NOT NULL,
        question TEXT NOT NULL, status TEXT NOT NULL DEFAULT 'pending',
        answer TEXT NOT NULL DEFAULT '', contradictions TEXT NOT NULL DEFAULT '[]',
        enough INTEGER NOT NULL DEFAULT 0, sources TEXT NOT NULL DEFAULT '[]',
        researches TEXT NOT NULL DEFAULT '[]', left_out INTEGER NOT NULL DEFAULT 0, error TEXT
    );
    CREATE INDEX project_questions_project ON project_questions (project);
    -- What was drawn from a research goes with it.
    CREATE TRIGGER project_questions_forget AFTER DELETE ON researches BEGIN
        DELETE FROM project_questions WHERE instr(researches, '"' || OLD.id || '"') > 0;
    END;
    """,
    """
    -- The worst case of a call is no longer corrected with the bills: a cap reached is raised.
    DROP INDEX calls_step;
    ALTER TABLE calls DROP COLUMN worst_usd;
    """,
]


class DataDirError(Exception):
    pass


def check_data_dir(path: Path) -> None:
    """The app must be able to write in its data folder: otherwise stop at once, clearly."""
    try:
        path.mkdir(parents=True, exist_ok=True)
        probe = path / ".write-test"
        probe.write_text("ok")
        probe.unlink()
    except OSError as e:
        owner = path.stat().st_uid if path.exists() else "none"
        raise DataDirError(
            f"Cannot write in {path}: running as UID {os.getuid()}, folder owned by {owner}. "
            f"On the host: chown -R {os.getuid()}:{os.getgid()} <the folder mounted there>"
        ) from e


def open_database(path: Path) -> sqlite3.Connection:
    conn = sqlite3.connect(path, timeout=30, isolation_level=None, check_same_thread=False)
    conn.row_factory = sqlite3.Row
    conn.create_function("fold", 1, fold, deterministic=True)
    conn.execute("PRAGMA foreign_keys = ON")
    conn.execute("PRAGMA synchronous = NORMAL")
    return conn


@contextmanager
def transaction(conn: sqlite3.Connection) -> Iterator[None]:
    conn.execute("BEGIN IMMEDIATE")
    try:
        yield
    except BaseException:
        conn.execute("ROLLBACK")
        raise
    conn.execute("COMMIT")


def migrate(path: Path) -> bool:
    """Bring the schema up to date. True if the database was just created."""
    with closing(open_database(path)) as conn:
        conn.execute("PRAGMA journal_mode = WAL")
        version = int(conn.execute("PRAGMA user_version").fetchone()[0])
        for number, script in enumerate(MIGRATIONS[version:], start=version + 1):
            conn.executescript(
                f"BEGIN IMMEDIATE; {script}; PRAGMA user_version = {number}; COMMIT;"
            )
        return version == 0
