import json
import os
import secrets
import sqlite3
import time
from contextlib import contextmanager
from pathlib import Path
from statistics import median


SCHEMA = """
CREATE TABLE IF NOT EXISTS settings (key TEXT PRIMARY KEY, value TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS accounts (
    id INTEGER PRIMARY KEY, platform TEXT NOT NULL, external_id TEXT NOT NULL,
    url TEXT NOT NULL, name TEXT NOT NULL, category TEXT NOT NULL, source TEXT NOT NULL,
    followers INTEGER, active INTEGER NOT NULL DEFAULT 1, last_sync INTEGER,
    UNIQUE(platform, external_id)
);
CREATE TABLE IF NOT EXISTS works (
    id INTEGER PRIMARY KEY, platform TEXT NOT NULL, external_id TEXT NOT NULL,
    account_id INTEGER REFERENCES accounts(id), url TEXT, title TEXT NOT NULL,
    kind TEXT NOT NULL, body TEXT, published INTEGER, duration INTEGER, first_seen INTEGER NOT NULL,
    updated INTEGER NOT NULL, inbox INTEGER NOT NULL DEFAULT 0, seen INTEGER NOT NULL DEFAULT 0,
    media TEXT, pictures TEXT NOT NULL DEFAULT '[]', transcript TEXT, report TEXT,
    UNIQUE(platform, external_id)
);
CREATE INDEX IF NOT EXISTS works_account_date ON works(account_id, published);
CREATE TABLE IF NOT EXISTS snapshots (
    id INTEGER PRIMARY KEY, work_id INTEGER NOT NULL REFERENCES works(id),
    observed INTEGER NOT NULL, source TEXT NOT NULL, likes INTEGER, comments INTEGER,
    saves INTEGER, shares INTEGER, plays INTEGER, approximate INTEGER NOT NULL DEFAULT 0
);
CREATE INDEX IF NOT EXISTS snapshots_work ON snapshots(work_id, id DESC);
CREATE TABLE IF NOT EXISTS jobs (
    id INTEGER PRIMARY KEY, kind TEXT NOT NULL, target TEXT NOT NULL,
    status TEXT NOT NULL DEFAULT 'queued', payload TEXT NOT NULL DEFAULT '{}', message TEXT,
    created INTEGER NOT NULL, updated INTEGER NOT NULL, available INTEGER NOT NULL,
    attempts INTEGER NOT NULL DEFAULT 0, owner TEXT, lease INTEGER
);
CREATE UNIQUE INDEX IF NOT EXISTS jobs_open ON jobs(kind, target) WHERE status IN ('queued','running');
CREATE TABLE IF NOT EXISTS scheduled_runs (day TEXT PRIMARY KEY, started INTEGER NOT NULL);
CREATE TABLE IF NOT EXISTS entries (
    id INTEGER PRIMARY KEY, kind TEXT NOT NULL, title TEXT NOT NULL, content TEXT NOT NULL,
    work_id INTEGER REFERENCES works(id), segment_id TEXT, updated INTEGER NOT NULL
);
CREATE TABLE IF NOT EXISTS topics (
    id INTEGER PRIMARY KEY, title TEXT NOT NULL, brief TEXT NOT NULL DEFAULT '',
    work_id INTEGER REFERENCES works(id), idea_id INTEGER, chat_json TEXT NOT NULL DEFAULT '[]', created INTEGER NOT NULL
);
CREATE UNIQUE INDEX IF NOT EXISTS topic_by_work ON topics(work_id) WHERE work_id IS NOT NULL;
CREATE UNIQUE INDEX IF NOT EXISTS topic_by_idea ON topics(idea_id) WHERE idea_id IS NOT NULL;
CREATE TABLE IF NOT EXISTS versions (
    id INTEGER PRIMARY KEY, topic_id INTEGER NOT NULL REFERENCES topics(id), parent_id INTEGER,
    blocks TEXT NOT NULL, references_json TEXT NOT NULL DEFAULT '[]',
    missing TEXT NOT NULL DEFAULT '[]', humanizer_note TEXT NOT NULL DEFAULT '',
    unknowns_json TEXT NOT NULL DEFAULT '[]', reason TEXT NOT NULL, created INTEGER NOT NULL
);
CREATE TABLE IF NOT EXISTS suggestions (
    id INTEGER PRIMARY KEY, topic_id INTEGER NOT NULL REFERENCES topics(id),
    version_id INTEGER NOT NULL REFERENCES versions(id), block_id TEXT NOT NULL,
    replacement TEXT NOT NULL, note TEXT NOT NULL, status TEXT NOT NULL DEFAULT 'pending'
);
CREATE TABLE IF NOT EXISTS usage (
    id INTEGER PRIMARY KEY, task TEXT NOT NULL, model TEXT NOT NULL,
    input_tokens INTEGER, output_tokens INTEGER, created INTEGER NOT NULL
);
CREATE TABLE IF NOT EXISTS account_reviews (
    id INTEGER PRIMARY KEY,
    account_id INTEGER NOT NULL REFERENCES accounts(id) ON DELETE CASCADE,
    stats_json TEXT NOT NULL,
    report_json TEXT NOT NULL,
    work_count INTEGER NOT NULL,
    created INTEGER NOT NULL
);
CREATE INDEX IF NOT EXISTS account_reviews_acct ON account_reviews(account_id, id DESC);
"""


def migrate(conn):
    """Idempotently migrate v1/v2 schemas to v3."""
    expected = {
        "works": [("duration", "INTEGER")],
        "topics": [("chat_json", "TEXT NOT NULL DEFAULT '[]'")],
        "versions": [
            ("humanizer_note", "TEXT NOT NULL DEFAULT ''"),
            ("unknowns_json", "TEXT NOT NULL DEFAULT '[]'"),
        ],
    }
    for table, columns in expected.items():
        existing = {row[1] for row in conn.execute(f"PRAGMA table_info({table})").fetchall()}
        for col, definition in columns:
            if col not in existing:
                conn.execute(f"ALTER TABLE {table} ADD COLUMN {col} {definition}")
    conn.executescript("""
        CREATE TABLE IF NOT EXISTS account_reviews (
            id INTEGER PRIMARY KEY,
            account_id INTEGER NOT NULL REFERENCES accounts(id) ON DELETE CASCADE,
            stats_json TEXT NOT NULL,
            report_json TEXT NOT NULL,
            work_count INTEGER NOT NULL,
            created INTEGER NOT NULL
        );
        CREATE INDEX IF NOT EXISTS account_reviews_acct ON account_reviews(account_id, id DESC);
    """)
    conn.execute("PRAGMA user_version=3")


def now():
    return int(time.time())


def encode(value):
    return json.dumps(value, ensure_ascii=False, separators=(",", ":"))


def decode(value, default=None):
    return json.loads(value) if value else default


def data_directory():
    return Path(os.environ.get("GAOJIAN_DATA") or Path(os.environ["LOCALAPPDATA"]) / "Gaojian")


class Store:
    def __init__(self, home):
        self.home = Path(home).resolve()
        self.home.mkdir(parents=True, exist_ok=True)
        self.media = self.home / "media"
        self.media.mkdir(exist_ok=True)
        self.database = self.home / "workbench.sqlite"
        with self.open() as conn:
            conn.execute("PRAGMA journal_mode=WAL")
            conn.executescript(SCHEMA)
            migrate(conn)
            conn.execute(
                "INSERT OR IGNORE INTO settings VALUES ('install_id',?)", (secrets.token_hex(16),)
            )

    @contextmanager
    def open(self):
        conn = sqlite3.connect(self.database, timeout=20)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA foreign_keys=ON")
        try:
            with conn:
                yield conn
        finally:
            conn.close()

    def get(self, sql, args=()):
        with self.open() as conn:
            return row_dict(conn.execute(sql, args).fetchone())

    def all(self, sql, args=()):
        with self.open() as conn:
            return [dict(row) for row in conn.execute(sql, args)]

    def write(self, sql, args=()):
        with self.open() as conn:
            return conn.execute(sql, args).lastrowid

    def setting(self, key, default=""):
        row = self.get("SELECT value FROM settings WHERE key=?", (key,))
        return row["value"] if row else default

    def configure(self, values):
        with self.open() as conn:
            conn.executemany(
                "INSERT INTO settings VALUES (?,?) ON CONFLICT(key) DO UPDATE SET value=excluded.value",
                values.items(),
            )


def row_dict(row):
    return dict(row) if row is not None else None


def enqueue(conn, kind, target, payload=None):
    target = str(target)
    stamp = now()
    conn.execute(
        """INSERT OR IGNORE INTO jobs(kind,target,payload,created,updated,available)
           VALUES (?,?,?,?,?,?)""", (kind, target, encode(payload or {}), stamp, stamp, stamp)
    )
    return conn.execute(
        "SELECT id FROM jobs WHERE kind=? AND target=? AND status IN ('queued','running')",
        (kind, target),
    ).fetchone()["id"]


def upsert_work(conn, work, account_id, inbox=False, stamp=None):
    stamp = stamp or now()
    fields = (
        work["platform"], work["external_id"], account_id, work.get("url"),
        work["title"], work["kind"], work.get("body"), work.get("published"), work.get("duration"),
        stamp, stamp, int(inbox), encode(work.get("pictures", [])),
    )
    existing = conn.execute(
        "SELECT id FROM works WHERE platform=? AND external_id=?", fields[:2]
    ).fetchone()
    ident = conn.execute(
        """INSERT INTO works(platform,external_id,account_id,url,title,kind,body,published,duration,
                       first_seen,updated,inbox,pictures) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)
           ON CONFLICT(platform,external_id) DO UPDATE SET
             account_id=COALESCE(excluded.account_id,works.account_id), url=COALESCE(excluded.url,works.url),
             title=CASE WHEN excluded.title='未命名作品' THEN works.title ELSE excluded.title END,
             kind=excluded.kind, body=COALESCE(excluded.body,works.body),
             published=COALESCE(excluded.published,works.published),
             duration=COALESCE(excluded.duration,works.duration),updated=excluded.updated,
             pictures=CASE WHEN excluded.pictures='[]' THEN works.pictures ELSE excluded.pictures END
           RETURNING id""", fields,
    ).fetchone()["id"]
    counters = tuple(work.get(key) for key in ("likes", "comments", "saves", "shares", "plays"))
    source = work["source"]
    if any(value is not None for value in counters) or not existing:
        conn.execute(
            """INSERT INTO snapshots(work_id,observed,source,likes,comments,saves,shares,plays,approximate)
               VALUES (?,?,?,?,?,?,?,?,?)""", (ident, stamp, source, *counters, int(work.get("approximate", False))),
        )
    return ident, existing is None


WORK_FIELDS = """
SELECT w.*, a.name AS author, a.category, a.followers,
       s.source,s.likes,s.comments,s.saves,s.shares,s.plays,s.approximate,s.observed
FROM works w LEFT JOIN accounts a ON a.id=w.account_id
LEFT JOIN snapshots s ON s.id=(SELECT id FROM snapshots WHERE work_id=w.id ORDER BY id DESC LIMIT 1)
"""


def measure(works, stamp, threshold):
    by_account = {}
    for row in works:
        published = row["published"]
        if (row["account_id"] is not None and published is not None and row["likes"] is not None
                and not row["approximate"] and stamp-90*86400 <= published <= stamp-2*86400):
            by_account.setdefault((row["account_id"], row["kind"]), []).append(row)
    for rows in by_account.values():
        rows.sort(key=lambda row: row["published"], reverse=True)

    for row in works:
        sample = [
            item["likes"] for item in by_account.get((row["account_id"], row["kind"]), [])
            if item["id"] != row["id"]
        ][:30]
        baseline = median(sample) if len(sample) >= 5 else None
        ratio = row["likes"] / baseline if baseline and row["likes"] is not None and not row["approximate"] else None
        row.update(baseline=baseline, baseline_size=len(sample), multiplier=round(ratio, 2) if ratio is not None else None,
                   breakout=ratio is not None and ratio >= threshold)
    return works
