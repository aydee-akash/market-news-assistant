"""SQLite storage. One connection, one lock: simple and safe for a single process.

Tables
  companies        ticker -> name, aliases
  articles         latest valid version of every article id (incl. withdrawn ones)
  mentions         one row per (article, company): what the article says about that company
  deleted_tickers  companies the user deleted (tombstones, cleared by /reset)
  llm_cache        cached LLM answers keyed by a content hash, so re-ingest costs nothing
  sessions         chat state per session_id
"""
import json
import sqlite3
import threading
from typing import Any, Iterable

from app import config

SCHEMA = """
CREATE TABLE IF NOT EXISTS companies (
    ticker TEXT PRIMARY KEY,
    name TEXT NOT NULL,
    aliases TEXT NOT NULL DEFAULT '[]'
);
CREATE TABLE IF NOT EXISTS articles (
    id TEXT PRIMARY KEY,
    version INTEGER NOT NULL,
    status TEXT NOT NULL,
    headline TEXT NOT NULL,
    body TEXT NOT NULL,
    body_clean TEXT NOT NULL,
    source TEXT,
    published_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS mentions (
    article_id TEXT NOT NULL,
    ticker TEXT NOT NULL,
    event_type TEXT NOT NULL,
    status TEXT NOT NULL,
    value REAL,
    sentiment TEXT NOT NULL,
    quote TEXT NOT NULL,
    is_correction INTEGER NOT NULL DEFAULT 0,
    method TEXT NOT NULL DEFAULT 'rules',
    PRIMARY KEY (article_id, ticker)
);
CREATE INDEX IF NOT EXISTS mentions_ticker ON mentions(ticker);
CREATE TABLE IF NOT EXISTS deleted_tickers (ticker TEXT PRIMARY KEY);
CREATE TABLE IF NOT EXISTS llm_cache (key TEXT PRIMARY KEY, value TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS sessions (session_id TEXT PRIMARY KEY, state TEXT NOT NULL);
"""


class Database:
    def __init__(self, path: str | None = None):
        self.path = path or config.DB_PATH
        self.lock = threading.RLock()
        self.conn = sqlite3.connect(self.path, check_same_thread=False)
        self.conn.row_factory = sqlite3.Row
        with self.lock:
            self.conn.executescript(SCHEMA)
            self.conn.commit()

    # ---- generic helpers -------------------------------------------------
    def query(self, sql: str, params: Iterable[Any] = ()) -> list[sqlite3.Row]:
        with self.lock:
            return self.conn.execute(sql, tuple(params)).fetchall()

    def execute(self, sql: str, params: Iterable[Any] = ()) -> None:
        with self.lock:
            self.conn.execute(sql, tuple(params))
            self.conn.commit()

    # ---- reset -------------------------------------------------------------
    def reset(self) -> None:
        with self.lock:
            for table in ("companies", "articles", "mentions", "deleted_tickers", "sessions"):
                self.conn.execute(f"DELETE FROM {table}")
            # llm_cache is kept on purpose: it is keyed by content hash, holds no
            # user data, and saves money when the same articles are ingested again.
            self.conn.commit()

    # ---- companies -----------------------------------------------------------
    def upsert_companies(self, companies: list[dict]) -> None:
        with self.lock:
            for c in companies:
                self.conn.execute(
                    "INSERT INTO companies(ticker, name, aliases) VALUES (?, ?, ?) "
                    "ON CONFLICT(ticker) DO UPDATE SET name=excluded.name, aliases=excluded.aliases",
                    (c["ticker"], c["name"], json.dumps(c.get("aliases") or [])),
                )
            self.conn.commit()

    def companies(self) -> list[dict]:
        rows = self.query("SELECT ticker, name, aliases FROM companies ORDER BY ticker")
        return [{"ticker": r["ticker"], "name": r["name"], "aliases": json.loads(r["aliases"])} for r in rows]

    def company(self, ticker: str) -> dict | None:
        for c in self.companies():
            if c["ticker"] == ticker:
                return c
        return None

    # ---- articles ------------------------------------------------------------
    def upsert_article(self, a: dict, body_clean: str) -> bool:
        """Store an article if it is new or a higher version. Returns True if stored."""
        with self.lock:
            row = self.conn.execute("SELECT version FROM articles WHERE id = ?", (a["id"],)).fetchone()
            if row is not None and row["version"] >= a["version"]:
                return False
            self.conn.execute(
                "INSERT OR REPLACE INTO articles(id, version, status, headline, body, body_clean, source, published_at)"
                " VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                (a["id"], a["version"], a["status"], a["headline"], a["body"], body_clean,
                 a.get("source"), a["published_at"]),
            )
            self.conn.commit()
            return True

    def articles(self, include_withdrawn: bool = False) -> list[dict]:
        sql = "SELECT * FROM articles"
        if not include_withdrawn:
            sql += " WHERE status = 'published'"
        sql += " ORDER BY published_at, id"
        return [dict(r) for r in self.query(sql)]

    def article_count(self) -> int:
        return self.query("SELECT COUNT(*) AS n FROM articles")[0]["n"]

    # ---- mentions ------------------------------------------------------------
    def replace_mentions(self, mentions: list[dict]) -> None:
        with self.lock:
            self.conn.execute("DELETE FROM mentions")
            deleted = {r["ticker"] for r in self.conn.execute("SELECT ticker FROM deleted_tickers")}
            for m in mentions:
                if m["ticker"] in deleted:
                    continue
                self.conn.execute(
                    "INSERT OR REPLACE INTO mentions(article_id, ticker, event_type, status, value, sentiment,"
                    " quote, is_correction, method) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
                    (m["article_id"], m["ticker"], m["event_type"], m["status"], m["value"], m["sentiment"],
                     m["quote"], int(m.get("is_correction", False)), m.get("method", "rules")),
                )
            self.conn.commit()

    def mentions_for(self, ticker: str) -> list[dict]:
        rows = self.query(
            "SELECT m.*, a.published_at, a.headline FROM mentions m JOIN articles a ON a.id = m.article_id "
            "WHERE m.ticker = ? AND a.status = 'published' ORDER BY a.published_at, m.article_id",
            (ticker,),
        )
        return [dict(r) for r in rows]

    # ---- deletion --------------------------------------------------------------
    def delete_ticker(self, ticker: str) -> int:
        with self.lock:
            cur = self.conn.execute("DELETE FROM mentions WHERE ticker = ?", (ticker,))
            self.conn.execute("INSERT OR IGNORE INTO deleted_tickers(ticker) VALUES (?)", (ticker,))
            self.conn.commit()
            return cur.rowcount

    def is_deleted(self, ticker: str) -> bool:
        return bool(self.query("SELECT 1 FROM deleted_tickers WHERE ticker = ?", (ticker,)))

    # ---- llm cache -------------------------------------------------------------
    def cache_get(self, key: str) -> Any | None:
        rows = self.query("SELECT value FROM llm_cache WHERE key = ?", (key,))
        return json.loads(rows[0]["value"]) if rows else None

    def cache_put(self, key: str, value: Any) -> None:
        self.execute("INSERT OR REPLACE INTO llm_cache(key, value) VALUES (?, ?)", (key, json.dumps(value)))

    # ---- sessions --------------------------------------------------------------
    def get_session(self, session_id: str) -> dict:
        rows = self.query("SELECT state FROM sessions WHERE session_id = ?", (session_id,))
        return json.loads(rows[0]["state"]) if rows else {}

    def save_session(self, session_id: str, state: dict) -> None:
        self.execute(
            "INSERT OR REPLACE INTO sessions(session_id, state) VALUES (?, ?)", (session_id, json.dumps(state))
        )
