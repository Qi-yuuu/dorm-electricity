"""Share expiring electricity queries with the Microsoft Edge extension."""

import json
import re
import secrets
import sqlite3
import time
from contextlib import closing, contextmanager

from .config import app_dir


@contextmanager
def database():
    directory = app_dir()
    directory.mkdir(parents=True, exist_ok=True)
    with closing(sqlite3.connect(directory / "state.sqlite3", timeout=4)) as connection:
        connection.row_factory = sqlite3.Row
        with connection:
            connection.execute("""
                CREATE TABLE IF NOT EXISTS job (
                    token TEXT PRIMARY KEY, config TEXT, interactive INTEGER, expires REAL,
                    status TEXT, value TEXT, error_code TEXT, browser TEXT NOT NULL DEFAULT 'edge'
                )""")
            if "browser" not in {r["name"] for r in connection.execute("PRAGMA table_info(job)")}:
                # An older install predates Edge support. Another native host
                # may open the same database while it is being upgraded.
                connection.execute("BEGIN IMMEDIATE")
                if "browser" not in {r["name"] for r in connection.execute("PRAGMA table_info(job)")}:
                    connection.execute("ALTER TABLE job ADD COLUMN browser TEXT NOT NULL DEFAULT 'legacy'")
            connection.execute("CREATE TABLE IF NOT EXISTS setting (name TEXT PRIMARY KEY, value TEXT)")
            yield connection


def clear_jobs():
    with database() as db:
        db.execute("DELETE FROM job")


def start_job(config, interactive):
    token = secrets.token_hex(16)
    lifetime = 360 if interactive else 240
    job_options = {**config.query_fields(), "keep_edge_open": config.keep_edge_open,
                   "background_query": config.background_query}
    browser = "webview2" if config.independent_webview else "edge"
    status = "running" if config.independent_webview else "pending"
    with database() as db:
        db.execute("DELETE FROM job")
        db.execute("""INSERT INTO job (token, config, interactive, expires, status, value, error_code, browser)
                      VALUES (?, ?, ?, ?, ?, '', '', ?)""",
                   (token, json.dumps(job_options), interactive, time.time() + lifetime, status, browser))
    return token


def job_state(token):
    with database() as db:
        row = db.execute("SELECT status, value, error_code, expires FROM job WHERE token=? AND browser IN ('edge','webview2')",
                         (token,)).fetchone()
    return dict(row) if row else None


def discard_pending(token):
    with database() as db:
        return bool(db.execute("DELETE FROM job WHERE token=? AND status='pending' AND browser='edge'",
                               (token,)).rowcount)


def get_setting(name, default=None):
    with database() as db:
        row = db.execute("SELECT value FROM setting WHERE name=?", (name,)).fetchone()
    return json.loads(row[0]) if row else default


def set_setting(name, value):
    set_settings({name: value})


def set_settings(values):
    """Commit related preferences together."""
    with database() as db:
        db.executemany("INSERT OR REPLACE INTO setting VALUES (?, ?)",
                       [(name, json.dumps(value)) for name, value in values.items()])


def extension_ready():
    return bool(get_setting("extension_ready_edge", False))


def set_extension_ready(ready):
    set_setting("extension_ready_edge", bool(ready))


def valid_reading(value):
    return isinstance(value, str) and re.fullmatch(r"-?[0-9]{1,9}(\.[0-9]{1,8})?", value) is not None


def handle_message(message):
    if not isinstance(message, dict) or message.get("browser") != "edge":
        return {"ok": False}
    kind = message.get("type")
    if kind in ("ready", "hello", "ping"):
        set_extension_ready(True)
        return {"ok": True, "browser": "edge"}
    if kind == "poll":
        with database() as db:
            row = db.execute("SELECT token, config FROM job WHERE status='pending' AND interactive=0 AND expires>? AND browser='edge'",
                             (time.time(),)).fetchone()
        return {"ok": True, "token": row["token"] if row else None,
                "background_query": bool(row and json.loads(row["config"]).get("background_query") is True)}
    token = message.get("token")
    if not isinstance(token, str) or not re.fullmatch(r"[0-9a-f]{32}", token):
        return {"ok": False}
    if kind == "active":
        with database() as db:
            row = db.execute("SELECT 1 FROM job WHERE token=? AND status='running' AND expires>? AND browser='edge'",
                             (token, time.time())).fetchone()
        return {"ok": True, "active": row is not None}
    if kind == "claim":
        with database() as db:
            cursor = db.execute("UPDATE job SET status='running' WHERE token=? AND expires>? AND status='pending' AND browser='edge'",
                                (token, time.time()))
            if not cursor.rowcount:
                return {"ok": False}
            row = db.execute("SELECT config, interactive FROM job WHERE token=?", (token,)).fetchone()
            db.execute("INSERT OR REPLACE INTO setting VALUES ('extension_ready_edge', 'true')")
        fields = json.loads(row[0])
        keep_edge_open = fields.pop("keep_edge_open", False) is True
        background_query = fields.pop("background_query", False) is True
        return {"ok": True, "browser": "edge", "config": fields, "interactive": bool(row[1]),
                "keep_edge_open": keep_edge_open and not background_query, "background_query": background_query}
    if kind == "result":
        value = message.get("value")
        if not valid_reading(value):
            return {"ok": False}
        status, code = "done", ""
    elif kind == "error":
        value = message.get("message")
        if not isinstance(value, str) or not value.strip():
            return {"ok": False}
        value = value.strip()[:450]
        status = "error"
        code = "login_required" if message.get("code") == "login_required" else ""
    else:
        return {"ok": False}
    with database() as db:
        cursor = db.execute("UPDATE job SET status=?, value=?, error_code=? "
                            "WHERE token=? AND status='running' AND expires>? AND browser='edge'",
                            (status, value, code, token, time.time()))
        return {"ok": bool(cursor.rowcount)}
