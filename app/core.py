import hashlib, hmac, json, os, re, sqlite3, threading, time, uuid
from contextlib import contextmanager
from datetime import datetime, timezone
import psycopg
from psycopg.rows import dict_row

REGIONS = {"africa": ("AFRICA", 8001), "america": ("AMERICA", 8001), "europe": ("EUROPE", 8001)}
JWT_SECRET = os.getenv("JWT_SECRET", "academic-demo-secret-change-in-production")
SERVICE_SECRET = os.getenv("SERVICE_SECRET", "regional-hmac-secret-change-in-production")

def now():
    return datetime.now(timezone.utc).isoformat()

class DatabaseConnection:
    def __init__(self, connection):
        self.connection = connection

    def execute(self, query, parameters=()):
        ignore_insert = query.lstrip().upper().startswith("INSERT OR IGNORE INTO")
        if ignore_insert:
            query = re.sub(r"^\s*INSERT\s+OR\s+IGNORE\s+INTO", "INSERT INTO", query, flags=re.IGNORECASE)
            query = f"{query.rstrip().rstrip(';')} ON CONFLICT DO NOTHING"
        return self.connection.execute(query.replace("?", "%s"), parameters)

    def executescript(self, script):
        for statement in script.split(";"):
            statement = statement.strip()
            if statement:
                self.connection.execute(statement)

    def commit(self):
        self.connection.commit()

    def close(self):
        self.connection.close()

@contextmanager
def db(region):
    connection = psycopg.connect(os.environ["DATABASE_URL"], row_factory=dict_row, connect_timeout=10)
    conn = DatabaseConnection(connection)
    try:
        yield conn
    finally:
        conn.close()

SCHEMA = """
CREATE TABLE IF NOT EXISTS users(id TEXT PRIMARY KEY, email TEXT UNIQUE NOT NULL, password_hash TEXT NOT NULL,
 name TEXT NOT NULL, role TEXT NOT NULL, region TEXT NOT NULL, active INTEGER DEFAULT 1);
CREATE TABLE IF NOT EXISTS accounts(id TEXT PRIMARY KEY, user_id TEXT NOT NULL, region TEXT NOT NULL,
 number TEXT UNIQUE NOT NULL, currency TEXT NOT NULL DEFAULT 'USD', balance_cents INTEGER NOT NULL DEFAULT 0,
 available_cents INTEGER NOT NULL DEFAULT 0, status TEXT DEFAULT 'ACTIVE');
CREATE TABLE IF NOT EXISTS transfers(id TEXT PRIMARY KEY, idempotency_key TEXT UNIQUE,
 source_account TEXT NOT NULL, source_user TEXT NOT NULL, source_region TEXT NOT NULL,
 destination_account TEXT NOT NULL, destination_user TEXT, destination_region TEXT NOT NULL,
 amount_cents INTEGER NOT NULL, currency TEXT NOT NULL, type TEXT NOT NULL, description TEXT,
 reference TEXT, state TEXT NOT NULL, failure_reason TEXT, created_at TEXT NOT NULL,
 processed_at TEXT, retry_count INTEGER DEFAULT 0);
CREATE TABLE IF NOT EXISTS ledger(id TEXT PRIMARY KEY, transfer_id TEXT NOT NULL,
 account_id TEXT NOT NULL, region TEXT NOT NULL, entry_type TEXT NOT NULL,
 amount_cents INTEGER NOT NULL, balance_after INTEGER NOT NULL, created_at TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS audit(id TEXT PRIMARY KEY, actor TEXT, region TEXT, action TEXT NOT NULL,
 resource TEXT, details TEXT, created_at TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS events(id TEXT PRIMARY KEY, region TEXT NOT NULL, transfer_id TEXT,
 event TEXT NOT NULL, details TEXT, created_at TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS notifications(id TEXT PRIMARY KEY, user_id TEXT NOT NULL, region TEXT NOT NULL,
 transfer_id TEXT, message TEXT NOT NULL, read INTEGER DEFAULT 0, created_at TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS node_state(region TEXT PRIMARY KEY, operational INTEGER DEFAULT 1,
 state TEXT DEFAULT 'ACTIVE', last_heartbeat TEXT, uptime_seconds INTEGER DEFAULT 0,
 quarantine_count INTEGER DEFAULT 0, failed_count INTEGER DEFAULT 0);
CREATE TABLE IF NOT EXISTS reconciliation(id TEXT PRIMARY KEY, transfer_id TEXT NOT NULL,
 region TEXT NOT NULL, kind TEXT NOT NULL, details TEXT, status TEXT DEFAULT 'OPEN', created_at TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS outbox(id TEXT PRIMARY KEY, transfer_id TEXT NOT NULL, destination_region TEXT NOT NULL,
 payload TEXT NOT NULL, status TEXT DEFAULT 'PENDING', attempts INTEGER DEFAULT 0,
 next_attempt TEXT, last_error TEXT, created_at TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS failover_credits(transfer_id TEXT PRIMARY KEY, destination_region TEXT NOT NULL,
 destination_account TEXT NOT NULL, amount_cents INTEGER NOT NULL, payload TEXT NOT NULL,
 status TEXT NOT NULL DEFAULT 'HELD', created_at TEXT NOT NULL, updated_at TEXT NOT NULL);
"""

LEGACY_TABLES = (
    "users", "accounts", "transfers", "ledger", "audit", "events",
    "notifications", "node_state", "reconciliation", "outbox", "failover_credits",
)

def migrate_legacy_sqlite(conn):
    legacy_path = os.getenv("LEGACY_DB")
    if not legacy_path or not os.path.isfile(legacy_path):
        return
    with conn.execute("SELECT count(*) AS count FROM users") as cursor:
        if cursor.fetchone()["count"]:
            return

    legacy = sqlite3.connect(f"file:{legacy_path}?mode=ro", uri=True)
    legacy.row_factory = sqlite3.Row
    try:
        tables = {row["name"] for row in legacy.execute("SELECT name FROM sqlite_master WHERE type='table'")}
        for table in LEGACY_TABLES:
            if table not in tables:
                continue
            columns = [row["name"] for row in legacy.execute(f"PRAGMA table_info({table})")]
            if not columns:
                continue
            quoted_columns = ",".join(f'"{column}"' for column in columns)
            placeholders = ",".join(["%s"] * len(columns))
            query = f'INSERT INTO "{table}" ({quoted_columns}) VALUES ({placeholders}) ON CONFLICT DO NOTHING'
            rows = legacy.execute(f'SELECT {quoted_columns} FROM "{table}"')
            for row in rows:
                conn.connection.execute(query, tuple(row))
        conn.commit()
    except Exception:
        conn.connection.rollback()
        raise
    finally:
        legacy.close()
