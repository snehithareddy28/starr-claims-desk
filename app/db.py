"""All storage: one SQLite file. The claims table is also the work queue."""
import json
import os
import sqlite3
from datetime import datetime, timezone
from pathlib import Path

DATA = Path(os.getenv("DATA_DIR", "data"))

SCHEMA = """
CREATE TABLE IF NOT EXISTS claims (
    id INTEGER PRIMARY KEY,
    claim_id TEXT NOT NULL, policy_number TEXT NOT NULL,
    network INTEGER,                -- 1 yes, 0 no, NULL unknown
    source TEXT NOT NULL,           -- hook or upload
    status TEXT NOT NULL DEFAULT 'queued',  -- queued, processing, ready, failed
    step TEXT DEFAULT 'Waiting', progress INTEGER DEFAULT 0,
    attempts INTEGER DEFAULT 0, error TEXT,
    extraction TEXT, member TEXT, result TEXT, explanation TEXT, timings TEXT,
    created_at TEXT NOT NULL, ready_at TEXT,
    final_decision TEXT, final_amount INTEGER, decided_by TEXT, decided_at TEXT,
    overridden INTEGER DEFAULT 0, officer_reason TEXT
);
CREATE TABLE IF NOT EXISTS files (
    id INTEGER PRIMARY KEY, claim INTEGER NOT NULL REFERENCES claims(id),
    name TEXT NOT NULL, url TEXT, path TEXT
);
CREATE TABLE IF NOT EXISTS bills (  -- lets us spot the same bill in two claims
    claim INTEGER NOT NULL REFERENCES claims(id), claim_id TEXT NOT NULL,
    bill_key TEXT NOT NULL, PRIMARY KEY (claim, bill_key)
);
CREATE TABLE IF NOT EXISTS hospitals (  -- network status, as set by officers
    name TEXT PRIMARY KEY, network INTEGER NOT NULL
);
CREATE TABLE IF NOT EXISTS pushes (  -- decisions sent to the core system
    claim INTEGER PRIMARY KEY REFERENCES claims(id), request_id TEXT UNIQUE NOT NULL,
    status TEXT NOT NULL, reference TEXT, core_status TEXT, error TEXT, updated_at TEXT
);
CREATE TABLE IF NOT EXISTS audit (
    id INTEGER PRIMARY KEY, at TEXT NOT NULL, claim INTEGER,
    actor TEXT NOT NULL, event TEXT NOT NULL, detail TEXT NOT NULL
);
CREATE TRIGGER IF NOT EXISTS audit_no_update BEFORE UPDATE ON audit
    BEGIN SELECT RAISE(ABORT, 'the audit log cannot be changed'); END;
CREATE TRIGGER IF NOT EXISTS audit_no_delete BEFORE DELETE ON audit
    BEGIN SELECT RAISE(ABORT, 'the audit log cannot be changed'); END;
"""


def now():
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def connect():
    DATA.mkdir(parents=True, exist_ok=True)
    con = sqlite3.connect(DATA / "claims.db", timeout=30, isolation_level=None)
    con.row_factory = sqlite3.Row
    con.execute("PRAGMA journal_mode=WAL")  # pages can be read while the worker writes
    return con


def run(sql, *values):
    """Run one statement and return its rows."""
    con = connect()
    try:
        return con.execute(sql, values).fetchall()
    finally:
        con.close()


def setup():
    con = connect()
    con.executescript(SCHEMA)
    con.close()


def log(claim, actor, event, **detail):
    run("INSERT INTO audit (at, claim, actor, event, detail) VALUES (?,?,?,?,?)",
        now(), claim, actor, event, json.dumps(detail, default=str))


def add_claim(claim_id, policy_number, network, source, files, actor):
    """Save a claim and its files together, so the worker never sees half a claim."""
    con = connect()
    try:
        con.execute("BEGIN IMMEDIATE")
        row = con.execute(
            "INSERT INTO claims (claim_id, policy_number, network, source, created_at) VALUES (?,?,?,?,?)",
            (claim_id, policy_number, network, source, now())).lastrowid
        for f in files:
            con.execute("INSERT INTO files (claim, name, url, path) VALUES (?,?,?,?)",
                        (row, f["name"], f.get("url"), f.get("path")))
        con.execute("COMMIT")
    finally:
        con.close()
    log(row, actor, "claim_received", claim_id=claim_id, source=source, files=len(files), network=network)
    return row


def get_claim(row):
    found = run("SELECT * FROM claims WHERE id=?", row)
    return found[0] if found else None


def update_claim(row, **values):
    names = ", ".join(f"{k}=?" for k in values)
    run(f"UPDATE claims SET {names} WHERE id=?", *values.values(), row)
