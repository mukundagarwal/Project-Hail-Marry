"""
Database connection, schema, constants, and audit helper.
All other modules import constants and DB helpers from here.
Uses PostgreSQL (Supabase) via psycopg2.
"""

import os
import json
import time
import threading
import psycopg2
import psycopg2.extras
import psycopg2.pool
import psycopg2.extensions
import pandas as pd
from datetime import date as _date

try:
    from dotenv import load_dotenv
    load_dotenv()
except ImportError:
    pass

# ── Business constants ─────────────────────────────────────────
INTEREST_RATE_PCT              = 24.0   # annual interest rate, percent
DEFAULT_GRACE_DAYS             = 35     # days before interest starts accruing
TXNS_PER_PAGE                  = 20     # transactions shown per page in ledger
BROKERAGE_RATE_PCT             = 1.0    # brokerage charged on bill total, percent
DAYS_PER_YEAR_30_360           = 360    # denominator in 30/360 interest formula
DAYS_PER_MONTH_30_360          = 30     # days per month in 30/360 convention
STOCK_HISTORY_RETENTION_DAYS   = 30     # days of stock history rows to keep
LOGIN_ATTEMPTS_RETENTION_DAYS  = 7      # days of login attempt rows to keep
LOGIN_MAX_FAILED_ATTEMPTS      = 5      # failed attempts before lockout triggers
LOGIN_LOCKOUT_WINDOW_MINUTES   = 15     # rolling window for lockout, minutes

# ── Firm names ─────────────────────────────────────────────────
FIRM_SP = "SP Spices"
FIRM_MT = "Mukund Traders"
FIRMS   = (FIRM_SP, FIRM_MT)

# ── Bank accounts per firm ──────────────────────────────────────
BANK_ACCOUNTS = {
    FIRM_SP: ("BOB", "CBI", "Kotak"),
    FIRM_MT: ("BOB", "CBI"),
}
DEFAULT_BANK_ACCOUNT = "BOB"

# ── Passbook source types ───────────────────────────────────────
SRC_MANUAL       = "Manual"
SRC_VENDOR_RTGS  = "VendorRTGS"
SRC_CUST_CHQ_TXN = "CustomerChequeTxn"
SRC_CUST_CHQ_PMT = "CustomerChequePmt"
SRC_ALLOCATION   = "CustomerAllocation"
SRC_OPENING      = "Opening"

# ── Cash in Hand source types ──────────────────────────────────
SRC_CUSTOMER_CASH    = "CustomerCash"
SRC_SETTLEMENT_CASH  = "SettlementCash"
SRC_VENDOR_UB        = "VendorUB"
SRC_CIH_OPENING      = "CIHOpening"

# ── Cheque statuses ─────────────────────────────────────────────
CHQ_PENDING = "Pending"
CHQ_CLEARED = "Cleared"

# ── Goods catalogues ──────────────────────────────────────────
ARECA_NUT_GOODS = [
    "Jini","Jam","Patent","Vichras","Moti","P. Fadcha","P. Vichras",
    "Goa 1 No.","Goa 2 No.","Goa 3 No.","Goa 4 No.","Goa 5 No.","Goa 6 No.",
    "Kumta Argera","Sagar Argera","K.P","Bitte","Kumta Fator","Kumta Rass","Kerala Rass",
]
BLACK_PEPPER_GOODS = [
    "Trishul BP","Super BP","Vasu BP","Shakti BP",
    "Green Global BP","Silver BP","Mahadev BP",
]
GOODS_OPTIONS = ARECA_NUT_GOODS + BLACK_PEPPER_GOODS

# ── Stock locations ─────────────────────────────────────────────
STOCK_LOCATIONS = ("Transport", "Shop", "Anandpuri", "Cold")


class _PgConn:
    """
    Thin wrapper around a psycopg2 connection that adds a conn.execute()
    method matching sqlite3's API, so the rest of the app needs minimal changes.

    Each call to .execute() creates a fresh cursor, executes the query,
    and returns that cursor (which has .fetchone() / .fetchall()).
    Rows are returned as RealDictRow objects (dict-like, accessed by column name).
    """

    def __init__(self, pg_conn, pool=None):
        self._conn = pg_conn
        self._pool = pool  # if set, close() returns conn to pool instead of closing
        self._closed = False

    def execute(self, sql, params=None):
        cur = self._conn.cursor()  # RealDictCursor (set at connection level)
        cur.execute(sql, params or ())
        return cur

    def cursor(self):
        """Plain (non-dict) cursor — used by pandas.read_sql."""
        import psycopg2.extensions
        return self._conn.cursor(cursor_factory=psycopg2.extensions.cursor)

    def commit(self):
        self._conn.commit()

    def rollback(self):
        self._conn.rollback()

    def close(self):
        """Return connection to pool (if pooled) or close it. Safe to call multiple times."""
        if self._closed:
            return
        self._closed = True
        if self._pool is not None:
            self._pool.putconn(self._conn)
        else:
            self._conn.close()

    @property
    def raw(self):
        """Underlying psycopg2 connection — for advanced use."""
        return self._conn

    def __enter__(self):
        return self

    def __exit__(self, exc_type, exc_val, exc_tb):
        if exc_type:
            self.rollback()
        else:
            self.commit()
        # Do NOT close here — connection stays open for subsequent queries in the same
        # page render cycle. Caller (page try/finally or helper _own_conn guard) closes it.
        return False


def _get_db_url():
    url = os.environ.get("DATABASE_URL")
    if not url:
        try:
            import streamlit as st
            url = st.secrets.get("DATABASE_URL")
        except Exception:
            pass
    if not url:
        raise RuntimeError(
            "DATABASE_URL is not set. Add it to .env or .streamlit/secrets.toml"
        )
    return url


# ── Connection pool (reused across Streamlit reruns) ──────────
_pool: psycopg2.pool.ThreadedConnectionPool | None = None
_pool_lock = threading.Lock()

# ── Schema initialization flag ─────────────────────────────────
_schema_initialized = False


def _get_pool() -> psycopg2.pool.ThreadedConnectionPool:
    global _pool
    if _pool is None:
        with _pool_lock:
            if _pool is None:
                _pool = psycopg2.pool.ThreadedConnectionPool(
                    minconn=1,
                    maxconn=10,
                    dsn=_get_db_url(),
                    cursor_factory=psycopg2.extras.RealDictCursor,
                )
    return _pool


def get_conn() -> _PgConn:
    """Open a new PostgreSQL connection wrapped in _PgConn."""
    pool = _get_pool()
    last_exc: Exception | None = None
    for _attempt in range(5):
        try:
            pg_conn = pool.getconn()
        except Exception as e:
            last_exc = e
            if _attempt < 4:
                time.sleep(1)
            continue
        try:
            if pg_conn.closed:
                pool.putconn(pg_conn, close=True)
                continue
            if pg_conn.status != psycopg2.extensions.STATUS_READY:
                pg_conn.rollback()
            # Live ping: psycopg2 reports closed=0/STATUS_READY even when the
            # underlying TCP socket is dead (Neon serverless hibernation drops
            # connections after ~5 min of inactivity). SELECT 1 forces a real
            # round-trip so we catch the broken socket before returning.
            with pg_conn.cursor() as _ping:
                _ping.execute("SELECT 1")
            pg_conn.rollback()
            pg_conn.autocommit = False
            return _PgConn(pg_conn, pool=pool)
        except Exception as e:
            last_exc = e
            try:
                pool.putconn(pg_conn, close=True)
            except Exception:
                pass
            if _attempt < 4:
                time.sleep(1)
    raise RuntimeError(
        f"Could not obtain a healthy database connection after 5 attempts. "
        f"Last error: {last_exc}"
    )


def pg_read_sql(sql, conn, params=None):
    """
    Replacement for pd.read_sql() that works with psycopg2 RealDictCursor.
    Use this everywhere instead of pd.read_sql(sql, conn).
    """
    cur = conn.execute(sql, params) if params else conn.execute(sql)
    rows = cur.fetchall()
    if not rows:
        cols = [d[0] for d in cur.description] if cur.description else []
        return pd.DataFrame(columns=cols)
    return pd.DataFrame([dict(r) for r in rows])


try:
    import streamlit as _st_mod
    _cache_ttl_300    = _st_mod.cache_data(ttl=300, show_spinner=False)
    _cache_ttl_60     = _st_mod.cache_data(ttl=60,  show_spinner=False)
    _cache_ttl_30     = _st_mod.cache_data(ttl=30,  show_spinner=False)
    _cache_resource   = _st_mod.cache_resource
except Exception:
    _cache_ttl_300    = lambda f: f   # identity — tests / non-Streamlit contexts
    _cache_ttl_60     = lambda f: f
    _cache_ttl_30     = lambda f: f
    _cache_resource   = lambda f: f


@_cache_ttl_300
def get_all_brokers_cached():
    """Broker list cached 5 min. Call invalidate_lookup_cache() after add/delete."""
    conn = get_conn()
    try:
        rows = conn.execute(
            "SELECT broker_id, broker_name FROM brokers ORDER BY broker_name"
        ).fetchall()
        return [dict(r) for r in rows]
    finally:
        conn.close()


@_cache_ttl_300
def get_all_vendors_cached():
    """Vendor list cached 5 min. Call invalidate_lookup_cache() after add/delete."""
    conn = get_conn()
    try:
        rows = conn.execute(
            "SELECT vendor_id, vendor_name FROM vendors ORDER BY vendor_name"
        ).fetchall()
        return [dict(r) for r in rows]
    finally:
        conn.close()


@_cache_ttl_300
def get_merged_goods_cached():
    """Merged goods dict cached 5 min. Call invalidate_lookup_cache() after add/delete."""
    conn = get_conn()
    try:
        return get_merged_goods(conn, ARECA_NUT_GOODS, BLACK_PEPPER_GOODS)
    finally:
        conn.close()


@_cache_ttl_60
def get_cached_home_stats(today_iso: str) -> dict:
    """Customer home-page aggregate stats (60s cache). today_iso is the cache-key discriminator."""
    conn = get_conn()
    try:
        row = conn.execute("""
            SELECT
                (SELECT COUNT(*) FROM brokers) AS n_b,
                COUNT(*) AS n_t,
                COALESCE(SUM(ct.total_amount), 0) AS rev,
                COALESCE(SUM(ct.total_amount - COALESCE(p.paid, 0))
                    FILTER (WHERE ct.payment_status IN ('Pending','Partial')), 0) AS pend
            FROM customer_transactions ct
            LEFT JOIN (
                SELECT transaction_id, SUM(amount) AS paid
                FROM payments GROUP BY transaction_id
            ) p ON ct.transaction_id = p.transaction_id
        """).fetchone()
        return dict(row) if row else {}
    finally:
        conn.close()


@_cache_ttl_60
def get_cached_overdue_map(today_iso: str) -> dict:
    """Overdue-count per broker_id (60s cache)."""
    conn = get_conn()
    try:
        rows = conn.execute("""
            SELECT ct.broker_id, COUNT(*) AS overdue_count
            FROM customer_transactions ct
            LEFT JOIN (
                SELECT transaction_id, SUM(amount) AS paid
                FROM payments GROUP BY transaction_id
            ) p ON ct.transaction_id = p.transaction_id
            WHERE ct.payment_status IN ('Pending','Partial')
              AND (%s::date - ct.date::date) > 60
              AND (ct.total_amount - COALESCE(p.paid, 0)) >= 0.075 * ct.total_amount
            GROUP BY ct.broker_id
        """, (today_iso,)).fetchall()
        return {int(r["broker_id"]): int(r["overdue_count"]) for r in rows}
    finally:
        conn.close()


@_cache_ttl_30
def get_cached_transactions_for_broker(broker_id: int) -> list:
    """All transactions + total_paid for a broker (30s cache). Invalidate on any write."""
    conn = get_conn()
    try:
        rows = conn.execute("""
            SELECT ct.*, COALESCE(p.paid, 0) AS total_paid
            FROM customer_transactions ct
            LEFT JOIN (
                SELECT transaction_id, SUM(amount) AS paid
                FROM payments GROUP BY transaction_id
            ) p ON ct.transaction_id = p.transaction_id
            WHERE ct.broker_id=%s ORDER BY ct.date ASC
        """, (broker_id,)).fetchall()
        return [dict(r) for r in rows]
    finally:
        conn.close()


@_cache_ttl_30
def get_cached_ledger_stats(broker_id: int, today_iso: str) -> dict:
    """Ledger header stats for a broker (30s cache)."""
    conn = get_conn()
    try:
        row = conn.execute("""
            SELECT COUNT(*) cnt,
                COALESCE(SUM(ct.total_amount),0) total,
                COALESCE(SUM(ct.total_amount - COALESCE(p.paid, 0))
                    FILTER (WHERE ct.payment_status IN ('Pending','Partial')), 0) AS pending,
                COALESCE(SUM(COALESCE(p.paid, 0)), 0) AS paid,
                COALESCE(SUM(CASE WHEN ct.payment_status='Paid' AND ct.final_settlement IS NOT NULL
                                  THEN ct.final_settlement ELSE 0 END),0) settled,
                COALESCE(SUM(CASE WHEN ct.calc_status='Pending' THEN 1 ELSE 0 END),0) uncalc,
                COALESCE(SUM(CASE WHEN ct.payment_status IN ('Pending','Partial')
                    AND (%s::date - ct.date::date) > 60
                    AND (ct.total_amount - COALESCE(p.paid, 0)) >= 0.075 * ct.total_amount
                    THEN 1 ELSE 0 END),0) overdue_cnt
            FROM customer_transactions ct
            LEFT JOIN (
                SELECT transaction_id, SUM(amount) AS paid
                FROM payments GROUP BY transaction_id
            ) p ON ct.transaction_id = p.transaction_id
            WHERE ct.broker_id=%s
        """, (today_iso, broker_id)).fetchone()
        return dict(row) if row else {}
    finally:
        conn.close()


@_cache_ttl_60
def get_cached_vendor_home_stats() -> dict:
    """Vendor home-page aggregate stats (60s cache)."""
    conn = get_conn()
    try:
        row = conn.execute("""
            SELECT
                (SELECT COUNT(*) FROM vendors) AS n_vendors,
                COALESCE(SUM(amount) FILTER (WHERE amount < 0), 0) AS tot_bills,
                COALESCE(SUM(amount) FILTER (WHERE amount > 0), 0) AS tot_pmts,
                COALESCE(SUM(amount), 0) AS net_bal
            FROM vendor_entries
        """).fetchone()
        return dict(row) if row else {}
    finally:
        conn.close()


@_cache_ttl_30
def get_cached_vendor_balances() -> dict:
    """Balance per vendor_id (30s cache)."""
    conn = get_conn()
    try:
        rows = conn.execute(
            "SELECT vendor_id, ROUND(SUM(amount)::numeric,2) bal "
            "FROM vendor_entries GROUP BY vendor_id"
        ).fetchall()
        return {int(r["vendor_id"]): float(r["bal"]) for r in rows}
    finally:
        conn.close()


@_cache_ttl_300
def get_cached_stock_categories() -> list:
    """All stock categories sorted by name (5 min cache)."""
    conn = get_conn()
    try:
        rows = conn.execute(
            "SELECT category_id, category_name FROM stock_categories ORDER BY category_name"
        ).fetchall()
        return [dict(r) for r in rows]
    finally:
        conn.close()


@_cache_ttl_300
def get_cached_goods_for_category(category_id: int) -> list:
    """Goods for a category sorted by name (5 min cache)."""
    conn = get_conn()
    try:
        rows = conn.execute(
            "SELECT good_id, good_name FROM stock_goods "
            "WHERE category_id=%s ORDER BY good_name", (category_id,)
        ).fetchall()
        return [dict(r) for r in rows]
    finally:
        conn.close()


@_cache_ttl_300
def get_cached_customer_names() -> list:
    """Distinct customer names sorted (5 min cache). Used for passbook Add Transaction."""
    conn = get_conn()
    try:
        rows = conn.execute(
            "SELECT DISTINCT customer_name FROM customer_transactions ORDER BY customer_name"
        ).fetchall()
        return [r["customer_name"] for r in rows]
    finally:
        conn.close()


def invalidate_lookup_cache():
    """Clear all 5-minute lookup caches. Call after any write to brokers, vendors, or goods."""
    for _fn in (get_all_brokers_cached, get_all_vendors_cached, get_merged_goods_cached,
                get_cached_stock_categories, get_cached_goods_for_category,
                get_cached_customer_names):
        try:
            _fn.clear()
        except Exception:
            continue


def invalidate_customer_cache():
    """Clear customer/broker transaction caches. Call before st.rerun() after any write."""
    for _fn in (get_cached_home_stats, get_cached_overdue_map,
                get_cached_transactions_for_broker, get_cached_ledger_stats):
        try:
            _fn.clear()
        except Exception:
            continue


def invalidate_vendor_cache():
    """Clear vendor entry caches. Call before st.rerun() after any vendor write."""
    for _fn in (get_cached_vendor_home_stats, get_cached_vendor_balances):
        try:
            _fn.clear()
        except Exception:
            continue


def _db_ph(conn) -> str:
    """Return SQL placeholder for this connection: '?' for SQLite, '%s' for PostgreSQL."""
    import sqlite3 as _sqlite3
    return "?" if isinstance(conn, _sqlite3.Connection) else "%s"


def execute_in_clause(conn, sql_template: str, ids, extra_params=()):
    """
    Execute SQL with an IN clause that works on both PostgreSQL and SQLite.
    sql_template must contain the literal text '{IN_CLAUSE}' where the list goes.
    extra_params: additional positional parameters that appear AFTER the IN list
    in the SQL template (use the dialect-appropriate placeholder in the template).
    Returns the cursor, or None if ids is empty.

    Example:
        cur = execute_in_clause(
            conn,
            "DELETE FROM passbook_entries WHERE source_id IN {IN_CLAUSE} AND firm=%s",
            [1, 2, 3], ("SP Spices",))
    """
    if not ids:
        return None
    ph = _db_ph(conn)
    placeholders = ",".join([ph] * len(ids))
    sql = sql_template.replace("{IN_CLAUSE}", f"({placeholders})")
    return conn.execute(sql, list(ids) + list(extra_params))


def _sqlite_ddl(conn):
    """Create all tables in a SQLite connection. Used by tests only."""
    stmts = [
        """CREATE TABLE IF NOT EXISTS brokers (
            broker_id   INTEGER PRIMARY KEY AUTOINCREMENT,
            broker_name TEXT UNIQUE NOT NULL
        )""",
        """CREATE TABLE IF NOT EXISTS customer_transactions (
            transaction_id    INTEGER PRIMARY KEY AUTOINCREMENT,
            broker_id         INTEGER NOT NULL REFERENCES brokers(broker_id),
            customer_name     TEXT NOT NULL,
            date              TEXT NOT NULL,
            total_amount      REAL NOT NULL DEFAULT 0,
            payment_status    TEXT NOT NULL DEFAULT 'Pending',
            payment_received  REAL NOT NULL DEFAULT 0,
            discount_pct      REAL NOT NULL DEFAULT 0,
            brokerage_applied INTEGER NOT NULL DEFAULT 0,
            brokerage_paid    TEXT NOT NULL DEFAULT 'Unpaid',
            calc_status       TEXT NOT NULL DEFAULT 'Pending',
            final_settlement  REAL,
            interest_amount   REAL NOT NULL DEFAULT 0,
            bill_sent         REAL,
            grace_days        INTEGER DEFAULT 35,
            notes             TEXT DEFAULT '',
            type_of_goods     TEXT DEFAULT '',
            bags              REAL DEFAULT 0,
            quantity          REAL DEFAULT 0,
            rate              REAL DEFAULT 0,
            payment_method    TEXT DEFAULT '',
            interest_rate     REAL DEFAULT 0,
            interest_rate_pct REAL DEFAULT 0,
            brokerage_amount  REAL DEFAULT 0,
            discount_amount   REAL DEFAULT 0,
            settlement_date   TEXT,
            days_overdue      INTEGER DEFAULT 0,
            cheque_number     TEXT DEFAULT '',
            cheque_date       TEXT DEFAULT '',
            deposit_firm      TEXT DEFAULT '',
            created_at        TEXT
        )""",
        """CREATE TABLE IF NOT EXISTS payments (
            payment_id         INTEGER PRIMARY KEY AUTOINCREMENT,
            transaction_id     INTEGER NOT NULL REFERENCES customer_transactions(transaction_id),
            payment_date       TEXT NOT NULL,
            amount             REAL NOT NULL,
            method             TEXT NOT NULL DEFAULT 'Cash',
            note               TEXT,
            days_from_start    INTEGER NOT NULL DEFAULT 0,
            interest_charged   REAL NOT NULL DEFAULT 0,
            passbook_entry_id  INTEGER,
            cheque_number      TEXT DEFAULT '',
            cheque_date        TEXT DEFAULT '',
            deposit_firm       TEXT DEFAULT '',
            cheque_status      TEXT DEFAULT 'Pending'
        )""",
        """CREATE TABLE IF NOT EXISTS vendors (
            vendor_id   INTEGER PRIMARY KEY AUTOINCREMENT,
            vendor_name TEXT UNIQUE NOT NULL
        )""",
        """CREATE TABLE IF NOT EXISTS vendor_entries (
            entry_id    INTEGER PRIMARY KEY AUTOINCREMENT,
            vendor_id   INTEGER NOT NULL REFERENCES vendors(vendor_id),
            entry_date  TEXT NOT NULL,
            ledger_type TEXT NOT NULL,
            firm        TEXT,
            entry_kind  TEXT NOT NULL,
            particulars TEXT,
            amount      REAL NOT NULL DEFAULT 0,
            bags        REAL,
            quantity_kg REAL,
            good_id     INTEGER,
            note        TEXT DEFAULT ''
        )""",
        """CREATE TABLE IF NOT EXISTS passbook_entries (
            entry_id      INTEGER PRIMARY KEY AUTOINCREMENT,
            firm          TEXT NOT NULL,
            entry_date    TEXT NOT NULL,
            details       TEXT,
            amount        REAL NOT NULL DEFAULT 0,
            txn_type      TEXT NOT NULL,
            cheque_status TEXT,
            cheque_number TEXT DEFAULT '',
            cheque_date   TEXT DEFAULT '',
            source_type   TEXT NOT NULL DEFAULT 'Manual',
            source_id     INTEGER,
            bank_account  TEXT NOT NULL DEFAULT 'Unknown',
            notes         TEXT NOT NULL DEFAULT ''
        )""",
        """CREATE TABLE IF NOT EXISTS passbook_opening_balance (
            firm           TEXT PRIMARY KEY,
            opening_amount REAL NOT NULL DEFAULT 0,
            opening_date   TEXT NOT NULL,
            notes          TEXT DEFAULT ''
        )""",
        """CREATE TABLE IF NOT EXISTS cash_in_hand_entries (
            entry_id    INTEGER PRIMARY KEY AUTOINCREMENT,
            entry_date  TEXT NOT NULL,
            details     TEXT,
            amount      REAL NOT NULL DEFAULT 0,
            txn_type    TEXT NOT NULL,
            source_type TEXT NOT NULL DEFAULT 'Manual',
            source_id   INTEGER,
            notes       TEXT NOT NULL DEFAULT '',
            UNIQUE (source_type, source_id)
        )""",
        """CREATE TABLE IF NOT EXISTS cash_in_hand_opening (
            id             INTEGER PRIMARY KEY,
            opening_amount REAL NOT NULL DEFAULT 0,
            opening_date   TEXT NOT NULL,
            notes          TEXT NOT NULL DEFAULT ''
        )""",
        """CREATE TABLE IF NOT EXISTS stock_categories (
            category_id   INTEGER PRIMARY KEY AUTOINCREMENT,
            category_name TEXT UNIQUE NOT NULL
        )""",
        """CREATE TABLE IF NOT EXISTS stock_goods (
            good_id     INTEGER PRIMARY KEY AUTOINCREMENT,
            category_id INTEGER NOT NULL REFERENCES stock_categories(category_id),
            good_name   TEXT NOT NULL
        )""",
        """CREATE TABLE IF NOT EXISTS stock_levels (
            good_id     INTEGER NOT NULL REFERENCES stock_goods(good_id),
            location    TEXT NOT NULL,
            batch_label TEXT NOT NULL DEFAULT '',
            batch_notes TEXT,
            bags        REAL NOT NULL DEFAULT 0,
            quantity_kg REAL NOT NULL DEFAULT 0,
            UNIQUE (good_id, location, batch_label)
        )""",
        """CREATE TABLE IF NOT EXISTS unidentified_stock (
            category_id INTEGER NOT NULL REFERENCES stock_categories(category_id),
            location    TEXT NOT NULL,
            bags        REAL NOT NULL DEFAULT 0,
            quantity_kg REAL NOT NULL DEFAULT 0,
            notes       TEXT,
            UNIQUE (category_id, location)
        )""",
        """CREATE TABLE IF NOT EXISTS stock_transfers (
            transfer_id   INTEGER PRIMARY KEY AUTOINCREMENT,
            transfer_date TEXT NOT NULL,
            good_id       INTEGER,
            from_location TEXT,
            to_location   TEXT,
            bags_moved    REAL NOT NULL DEFAULT 0,
            kg_moved      REAL NOT NULL DEFAULT 0,
            note          TEXT,
            CHECK (from_location IS NULL OR to_location IS NULL
                   OR from_location != to_location)
        )""",
        """CREATE TABLE IF NOT EXISTS transaction_items (
            item_id          INTEGER PRIMARY KEY AUTOINCREMENT,
            transaction_id   INTEGER NOT NULL
                             REFERENCES customer_transactions(transaction_id),
            type_of_goods    TEXT NOT NULL DEFAULT '',
            bags             INTEGER DEFAULT 0,
            bag_rate         REAL DEFAULT 0,
            quantity         REAL DEFAULT 0,
            rate             REAL DEFAULT 0,
            freight          REAL DEFAULT 0,
            collection_point TEXT DEFAULT '',
            line_total       REAL DEFAULT 0
        )""",
        """CREATE TABLE IF NOT EXISTS tol_parchi (
            parchi_id      INTEGER PRIMARY KEY AUTOINCREMENT,
            parchi_date    TEXT NOT NULL,
            broker_id      INTEGER NOT NULL REFERENCES brokers(broker_id),
            customer_name  TEXT NOT NULL DEFAULT '',
            majduri        REAL NOT NULL DEFAULT 0,
            notes          TEXT,
            status         TEXT NOT NULL DEFAULT 'Draft',
            bill_made      INTEGER NOT NULL DEFAULT 0,
            goods_delivered INTEGER NOT NULL DEFAULT 0,
            transaction_id INTEGER REFERENCES customer_transactions(transaction_id),
            posted_at      TEXT,
            created_at     TEXT,
            CHECK (status IN ('Draft', 'Posted'))
        )""",
        """CREATE TABLE IF NOT EXISTS tol_parchi_items (
            item_id     INTEGER PRIMARY KEY AUTOINCREMENT,
            parchi_id   INTEGER NOT NULL REFERENCES tol_parchi(parchi_id),
            goods       TEXT NOT NULL DEFAULT '',
            bags        REAL NOT NULL DEFAULT 0,
            bag_rate    REAL NOT NULL DEFAULT 0,
            quantity_kg REAL NOT NULL DEFAULT 0,
            rate        REAL NOT NULL DEFAULT 0,
            line_total  REAL NOT NULL DEFAULT 0
        )""",
        """CREATE TABLE IF NOT EXISTS stock_history (
            id            INTEGER PRIMARY KEY AUTOINCREMENT,
            recorded_at   TEXT NOT NULL,
            category_name TEXT,
            good_name     TEXT,
            location      TEXT,
            change_type   TEXT,
            bags_before   REAL,
            bags_after    REAL,
            bags_change   REAL,
            kg_before     REAL,
            kg_after      REAL,
            kg_change     REAL,
            source        TEXT
        )""",
        """CREATE TABLE IF NOT EXISTS audit_log (
            id         INTEGER PRIMARY KEY AUTOINCREMENT,
            table_name TEXT,
            record_id  INTEGER,
            action     TEXT,
            old_value  TEXT,
            new_value  TEXT,
            ts         TEXT DEFAULT (strftime('%Y-%m-%dT%H:%M:%S','now'))
        )""",
        """CREATE TABLE IF NOT EXISTS login_attempts (
            attempt_id   INTEGER PRIMARY KEY AUTOINCREMENT,
            ip_address   TEXT,
            attempted_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%S','now')),
            success      INTEGER NOT NULL DEFAULT 0
        )""",
    ]
    for stmt in stmts:
        conn.execute(stmt)
    # Partial unique indexes (enforce idempotency for opening balance rows)
    conn.execute("""
        CREATE UNIQUE INDEX IF NOT EXISTS uq_passbook_opening_per_firm_account
        ON passbook_entries (firm, bank_account) WHERE source_type = 'Opening'
    """)
    conn.execute("""
        CREATE UNIQUE INDEX IF NOT EXISTS uq_cih_opening
        ON cash_in_hand_entries (source_type) WHERE source_type = 'CIHOpening'
    """)
    # Performance indexes for source-based lookups
    conn.execute("""
        CREATE INDEX IF NOT EXISTS idx_passbook_source
        ON passbook_entries (source_type, source_id)
    """)
    conn.execute("""
        CREATE INDEX IF NOT EXISTS idx_cih_source
        ON cash_in_hand_entries (source_type, source_id)
    """)
    conn.execute("""
        CREATE INDEX IF NOT EXISTS idx_payments_passbook_entry
        ON payments (passbook_entry_id)
    """)
    conn.execute("""
        CREATE INDEX IF NOT EXISTS idx_stock_history_recorded_at
        ON stock_history (recorded_at DESC)
    """)
    conn.execute("""
        CREATE INDEX IF NOT EXISTS idx_audit_log_table_ts
        ON audit_log (table_name, ts DESC)
    """)
    conn.execute("""
        CREATE INDEX IF NOT EXISTS idx_login_attempts_ip_time
        ON login_attempts (ip_address, attempted_at)
    """)
    conn.execute("""
        CREATE INDEX IF NOT EXISTS idx_passbook_firm_account
        ON passbook_entries (firm, bank_account)
    """)
    conn.execute("""
        CREATE INDEX IF NOT EXISTS idx_passbook_firm_account_date
        ON passbook_entries (firm, bank_account, entry_date)
    """)
    conn.execute("""
        CREATE INDEX IF NOT EXISTS idx_customer_txns_status
        ON customer_transactions (payment_status)
    """)
    conn.execute("""
        CREATE INDEX IF NOT EXISTS idx_customer_txns_broker
        ON customer_transactions (broker_id)
    """)
    conn.execute("""
        CREATE INDEX IF NOT EXISTS idx_vendor_entries_vendor
        ON vendor_entries (vendor_id)
    """)
    conn.execute("""
        CREATE INDEX IF NOT EXISTS idx_tol_parchi_date
        ON tol_parchi (parchi_date)
    """)
    conn.execute("""
        CREATE INDEX IF NOT EXISTS idx_tol_parchi_items_parchi
        ON tol_parchi_items (parchi_id)
    """)
    conn.commit()


def _sql_literal_union(values, column):
    """
    A one-column inline table of trusted constants, in syntax both dialects read.

    Used to turn per-row seeding loops into a single statement. The values come
    from module constants (locations, goods catalogues), never from anything a
    person typed, and quotes are doubled regardless.
    """
    return " UNION ALL ".join(
        "SELECT '{}' AS {}".format(str(v).replace("'", "''"), column)
        for v in values)


def _migration_fingerprint() -> str:
    """
    A short digest of this module's schema code.

    Taken from the source itself rather than a hand-kept version number, so it
    cannot go stale because someone changed the DDL and forgot to bump it.
    """
    import hashlib
    import inspect
    try:
        src = inspect.getsource(ensure_schema) + inspect.getsource(_sqlite_ddl)
    except (OSError, TypeError):
        return ""               # no source to hash: always migrate
    return hashlib.sha256(src.encode("utf-8")).hexdigest()[:32]


def _migration_needed(conn, ph) -> tuple:
    """
    Whether the DDL and one-time repairs still have to run, and the stamp to
    write afterwards.

    Every statement in that block is its own round trip to a database a couple
    of hundred milliseconds away, and there are some seventy of them, so
    re-running the lot on each cold start cost the better part of a minute
    before anyone could even reach the login box. They only ever need to run
    when they change, so we stamp the fingerprint into the database and skip
    them while it matches. An empty fingerprint means "cannot tell", and we
    migrate.
    """
    stamp = _migration_fingerprint()
    if not stamp:
        return True, stamp
    try:
        conn.execute("""
            CREATE TABLE IF NOT EXISTS schema_meta (
                meta_key   TEXT PRIMARY KEY,
                meta_value TEXT NOT NULL
            )
        """)
        conn.commit()
        row = conn.execute(
            f"SELECT meta_value FROM schema_meta WHERE meta_key = {ph}",
            ("ddl_fingerprint",)).fetchone()
    except Exception:
        conn.rollback()
        return True, stamp
    return (row is None or row["meta_value"] != stamp), stamp


def _stamp_migration(conn, ph, stamp) -> None:
    """Record that the DDL at this fingerprint has been applied."""
    if not stamp:
        return
    conn.execute(
        f"DELETE FROM schema_meta WHERE meta_key = {ph}", ("ddl_fingerprint",))
    conn.execute(
        f"INSERT INTO schema_meta (meta_key, meta_value) VALUES ({ph}, {ph})",
        ("ddl_fingerprint", stamp))


def ensure_schema(conn=None):
    """
    Seeds reference/initial data on first startup.
    Production: DDL lives in Supabase; this only seeds initial rows (runs once per process).
    Tests: pass a sqlite3.Connection explicitly — tables are created, then seeded, every call.
    """
    global _schema_initialized

    _own = conn is None
    if _own:
        # Production path — guard against running twice in the same process
        if _schema_initialized:
            return
        conn = get_conn()

    import sqlite3 as _sqlite3
    _is_sqlite = isinstance(conn, _sqlite3.Connection)
    ph = "?" if _is_sqlite else "%s"

    try:
        _today_iso = _date.today().isoformat()
        _STOCK_LOCATIONS = STOCK_LOCATIONS
        _STOCK_SEEDS = {
            "Arecanut":     ARECA_NUT_GOODS,
            "Black Pepper": BLACK_PEPPER_GOODS,
        }

        # SQLite (tests): create tables since Supabase DDL isn't available
        if _is_sqlite:
            _sqlite_ddl(conn)

        # Tests build the schema from scratch each time, so they always migrate.
        _migrate, _stamp = (True, "") if _is_sqlite \
            else _migration_needed(conn, ph)

        # ── Tol Parchi tables (PostgreSQL) ──
        if _migrate and not _is_sqlite:
            conn.execute("""
                CREATE TABLE IF NOT EXISTS tol_parchi (
                    parchi_id      SERIAL PRIMARY KEY,
                    parchi_date    TEXT NOT NULL,
                    broker_id      INTEGER NOT NULL REFERENCES brokers(broker_id),
                    customer_name  TEXT NOT NULL DEFAULT '',
                    majduri        DOUBLE PRECISION NOT NULL DEFAULT 0,
                    notes          TEXT,
                    status         TEXT NOT NULL DEFAULT 'Draft',
                    bill_made      BOOLEAN NOT NULL DEFAULT FALSE,
                    goods_delivered BOOLEAN NOT NULL DEFAULT FALSE,
                    transaction_id INTEGER REFERENCES customer_transactions(transaction_id),
                    posted_at      TEXT,
                    created_at     TEXT,
                    CHECK (status IN ('Draft', 'Posted'))
                )""")
            conn.execute("""
                CREATE TABLE IF NOT EXISTS tol_parchi_items (
                    item_id     SERIAL PRIMARY KEY,
                    parchi_id   INTEGER NOT NULL REFERENCES tol_parchi(parchi_id),
                    goods       TEXT NOT NULL DEFAULT '',
                    bags        DOUBLE PRECISION NOT NULL DEFAULT 0,
                    bag_rate    DOUBLE PRECISION NOT NULL DEFAULT 0,
                    quantity_kg DOUBLE PRECISION NOT NULL DEFAULT 0,
                    rate        DOUBLE PRECISION NOT NULL DEFAULT 0,
                    line_total  DOUBLE PRECISION NOT NULL DEFAULT 0
                )""")
            # bardana became a derived figure (bags x price per bag), so the
            # stored column is gone; drop it where an earlier build made it.
            conn.execute("ALTER TABLE tol_parchi DROP COLUMN IF EXISTS bardana")
            for _tp in [
                "ALTER TABLE tol_parchi ADD COLUMN IF NOT EXISTS "
                "bill_made BOOLEAN NOT NULL DEFAULT FALSE",
                "ALTER TABLE tol_parchi ADD COLUMN IF NOT EXISTS "
                "goods_delivered BOOLEAN NOT NULL DEFAULT FALSE",
            ]:
                conn.execute(_tp)
            conn.execute("CREATE INDEX IF NOT EXISTS idx_tol_parchi_date "
                         "ON tol_parchi (parchi_date)")
            conn.execute("CREATE INDEX IF NOT EXISTS idx_tol_parchi_items_parchi "
                         "ON tol_parchi_items (parchi_id)")

        # ── Migration: batch columns on stock_levels (PostgreSQL) ──
        if _migrate and not _is_sqlite:
            for _msql in [
                "ALTER TABLE stock_levels ADD COLUMN IF NOT EXISTS batch_label TEXT NOT NULL DEFAULT ''",
                "ALTER TABLE stock_levels ADD COLUMN IF NOT EXISTS batch_notes TEXT",
            ]:
                conn.execute(_msql)
            conn.execute(
                "ALTER TABLE stock_levels DROP CONSTRAINT IF EXISTS stock_levels_good_id_location_key"
            )
            conn.execute("""
                DO $$ BEGIN
                    IF NOT EXISTS (
                        SELECT 1 FROM pg_constraint
                        WHERE conname = 'stock_levels_good_id_location_batch_key'
                    ) THEN
                        ALTER TABLE stock_levels
                            ADD CONSTRAINT stock_levels_good_id_location_batch_key
                            UNIQUE (good_id, location, batch_label);
                    END IF;
                END $$
            """)
            conn.execute(
                "ALTER TABLE unidentified_stock ADD COLUMN IF NOT EXISTS notes TEXT"
            )
            conn.execute("""
                DO $$ BEGIN
                    IF NOT EXISTS (
                        SELECT 1 FROM pg_constraint
                        WHERE conname = 'stock_transfers_no_self_transfer'
                    ) THEN
                        ALTER TABLE stock_transfers
                            ADD CONSTRAINT stock_transfers_no_self_transfer
                            CHECK (from_location IS NULL OR to_location IS NULL
                                   OR from_location != to_location);
                    END IF;
                END $$
            """)
            conn.execute(
                "ALTER TABLE passbook_entries ADD COLUMN IF NOT EXISTS "
                "bank_account TEXT NOT NULL DEFAULT 'Unknown'"
            )
            conn.execute("DROP INDEX IF EXISTS uq_passbook_opening_per_firm")
            conn.execute("""
                CREATE UNIQUE INDEX IF NOT EXISTS uq_passbook_opening_per_firm_account
                ON passbook_entries (firm, bank_account) WHERE source_type = 'Opening'
            """)
            conn.execute("""
                CREATE UNIQUE INDEX IF NOT EXISTS uq_cih_opening
                ON cash_in_hand_entries (source_type) WHERE source_type = 'CIHOpening'
            """)
            conn.execute(
                "ALTER TABLE payments ADD COLUMN IF NOT EXISTS passbook_entry_id INTEGER"
            )
            conn.execute("""
                CREATE INDEX IF NOT EXISTS idx_passbook_source
                ON passbook_entries (source_type, source_id)
            """)
            conn.execute("""
                CREATE INDEX IF NOT EXISTS idx_cih_source
                ON cash_in_hand_entries (source_type, source_id)
            """)
            conn.execute("""
                CREATE INDEX IF NOT EXISTS idx_payments_passbook_entry
                ON payments (passbook_entry_id)
            """)
            # Batch 5 migrations
            for _col_sql in [
                "ALTER TABLE payments ADD COLUMN IF NOT EXISTS cheque_number TEXT DEFAULT ''",
                "ALTER TABLE payments ADD COLUMN IF NOT EXISTS cheque_date TEXT DEFAULT ''",
                "ALTER TABLE payments ADD COLUMN IF NOT EXISTS deposit_firm TEXT DEFAULT ''",
                "ALTER TABLE payments ADD COLUMN IF NOT EXISTS cheque_status TEXT DEFAULT 'Pending'",
                "ALTER TABLE passbook_entries ADD COLUMN IF NOT EXISTS cheque_number TEXT DEFAULT ''",
                "ALTER TABLE passbook_entries ADD COLUMN IF NOT EXISTS cheque_date TEXT DEFAULT ''",
                "ALTER TABLE passbook_opening_balance ADD COLUMN IF NOT EXISTS notes TEXT DEFAULT ''",
                "ALTER TABLE customer_transactions ADD COLUMN IF NOT EXISTS bill_sent REAL",
                "ALTER TABLE customer_transactions ADD COLUMN IF NOT EXISTS brokerage_paid TEXT DEFAULT 'Unpaid'",
                "ALTER TABLE customer_transactions ADD COLUMN IF NOT EXISTS grace_days INTEGER DEFAULT 35",
                "ALTER TABLE customer_transactions ADD COLUMN IF NOT EXISTS notes TEXT DEFAULT ''",
                "ALTER TABLE audit_log ADD COLUMN IF NOT EXISTS ts TEXT",
                "ALTER TABLE passbook_entries ADD COLUMN IF NOT EXISTS notes TEXT DEFAULT ''",
                "ALTER TABLE cash_in_hand_entries ADD COLUMN IF NOT EXISTS notes TEXT DEFAULT ''",
            ]:
                conn.execute(_col_sql)
            conn.execute("ALTER TABLE audit_log DROP COLUMN IF EXISTS created_at")
            conn.execute(
                "ALTER TABLE vendor_entries ADD COLUMN IF NOT EXISTS note TEXT DEFAULT ''"
            )
            # Vendor RTGS payments are immediate bank transfers — clear any Pending
            # cheque_status that was set by the old schema DEFAULT 'Pending'.
            conn.execute(
                "UPDATE passbook_entries SET cheque_status=NULL "
                "WHERE source_type='VendorRTGS' AND cheque_status IS NOT NULL"
            )
            # Migrate legacy 'Unknown' bank_account rows to BOB.
            # Opening rows may already have a BOB sibling (inserted by seeding on a prior
            # run before this migration cleaned up): delete those duplicates first, then
            # update any remaining Unknown rows across all source_types.
            conn.execute("""
                DO $$
                BEGIN
                    -- Drop Unknown Opening rows that already have a BOB twin for the same firm
                    DELETE FROM passbook_entries dup
                    USING passbook_entries keeper
                    WHERE dup.source_type = 'Opening'
                      AND (dup.bank_account = 'Unknown' OR dup.bank_account IS NULL)
                      AND keeper.firm = dup.firm
                      AND keeper.source_type = 'Opening'
                      AND keeper.bank_account = 'BOB';

                    -- Update all remaining Unknown / NULL rows to BOB
                    UPDATE passbook_entries
                    SET bank_account = 'BOB'
                    WHERE bank_account = 'Unknown' OR bank_account IS NULL;
                END $$
            """)
            # ── Performance indexes ──────────────────────────────
            conn.execute("""
                CREATE INDEX IF NOT EXISTS idx_passbook_firm_account
                ON passbook_entries (firm, bank_account)
            """)
            conn.execute("""
                CREATE INDEX IF NOT EXISTS idx_passbook_firm_account_date
                ON passbook_entries (firm, bank_account, entry_date)
            """)
            conn.execute("""
                CREATE INDEX IF NOT EXISTS idx_customer_txns_status
                ON customer_transactions (payment_status)
            """)
            conn.execute("""
                CREATE INDEX IF NOT EXISTS idx_customer_txns_broker
                ON customer_transactions (broker_id)
            """)
            conn.execute("""
                CREATE INDEX IF NOT EXISTS idx_vendor_entries_vendor
                ON vendor_entries (vendor_id)
            """)
            conn.execute("""
                CREATE TABLE IF NOT EXISTS login_attempts (
                    attempt_id   SERIAL PRIMARY KEY,
                    ip_address   TEXT,
                    attempted_at TIMESTAMP NOT NULL DEFAULT NOW(),
                    success      BOOLEAN NOT NULL DEFAULT FALSE
                )
            """)
            conn.execute("""
                CREATE INDEX IF NOT EXISTS idx_login_attempts_ip_time
                ON login_attempts (ip_address, attempted_at)
            """)
            conn.execute("""
                CREATE INDEX IF NOT EXISTS idx_stock_history_recorded_at
                ON stock_history (recorded_at DESC)
            """)
            conn.execute("""
                CREATE INDEX IF NOT EXISTS idx_audit_log_table_ts
                ON audit_log (table_name, ts DESC)
            """)
            conn.commit()

        # ── Seed stock categories & goods ──────────────────────
        # Seeding has to run on every startup, because a good added through the
        # Stock Register needs its level rows the next time round. One statement
        # per set rather than one per row: the row-at-a-time version made close
        # to three hundred round trips here, which is nearly a minute of the
        # user waiting on a link to a database in another country.
        _loc_union = _sql_literal_union(_STOCK_LOCATIONS, "location")

        for cat_name, goods_list in _STOCK_SEEDS.items():
            conn.execute(
                f"INSERT INTO stock_categories (category_name) VALUES ({ph}) "
                f"ON CONFLICT DO NOTHING",
                (cat_name,))
            if goods_list:
                conn.execute(f"""
                    INSERT INTO stock_goods (category_id, good_name)
                    SELECT c.category_id, g.good_name
                    FROM stock_categories c
                    CROSS JOIN ({_sql_literal_union(goods_list, "good_name")}) g
                    WHERE c.category_name = {ph}
                      AND NOT EXISTS (
                          SELECT 1 FROM stock_goods s
                          WHERE s.category_id = c.category_id
                            AND s.good_name   = g.good_name)
                """, (cat_name,))

        # ── Seed stock levels for every good × location ────────
        conn.execute(f"""
            INSERT INTO stock_levels (good_id, location, bags, quantity_kg)
            SELECT g.good_id, l.location, 0, 0
            FROM stock_goods g
            CROSS JOIN ({_loc_union}) l
            WHERE NOT EXISTS (
                SELECT 1 FROM stock_levels s
                WHERE s.good_id  = g.good_id
                  AND s.location = l.location)
        """)

        # ── Seed unidentified_stock ────────────────────────────
        conn.execute(f"""
            INSERT INTO unidentified_stock
                   (category_id, location, bags, quantity_kg)
            SELECT c.category_id, l.location, 0, 0
            FROM stock_categories c
            CROSS JOIN ({_loc_union}) l
            WHERE NOT EXISTS (
                SELECT 1 FROM unidentified_stock u
                WHERE u.category_id = c.category_id
                  AND u.location    = l.location)
        """)

        # ── Passbook opening balances ──────────────────────────
        for _firm in FIRMS:
            conn.execute(
                f"INSERT INTO passbook_opening_balance "
                f"(firm, opening_amount, opening_date) VALUES ({ph}, 0, {ph}) "
                f"ON CONFLICT DO NOTHING",
                (_firm, _today_iso))
            _ob = conn.execute(
                f"SELECT opening_amount, opening_date "
                f"FROM passbook_opening_balance WHERE firm={ph}",
                (_firm,)).fetchone()
            _exists = conn.execute(
                f"SELECT 1 FROM passbook_entries "
                f"WHERE firm={ph} AND source_type={ph} AND bank_account={ph}",
                (_firm, SRC_OPENING, DEFAULT_BANK_ACCOUNT)).fetchone()
            if _ob and not _exists:
                _oa    = float(_ob["opening_amount"])
                _otype = 'Credit' if _oa >= 0 else 'Debit'
                conn.execute(
                    f"INSERT INTO passbook_entries "
                    f"(firm, entry_date, details, amount, txn_type, source_type, bank_account) "
                    f"VALUES ({ph}, {ph}, 'Opening Balance', {ph}, {ph}, {ph}, {ph})",
                    (_firm, _ob["opening_date"], abs(_oa), _otype, SRC_OPENING,
                     DEFAULT_BANK_ACCOUNT))

        # ── Cash in Hand opening ───────────────────────────────
        conn.execute(
            f"INSERT INTO cash_in_hand_opening (id, opening_amount, opening_date, notes) "
            f"VALUES (1, 0, {ph}, '') ON CONFLICT DO NOTHING",
            (_today_iso,))
        _cih_ob = conn.execute(
            "SELECT opening_amount, opening_date FROM cash_in_hand_opening WHERE id=1"
        ).fetchone()
        _cih_exists = conn.execute(
            f"SELECT 1 FROM cash_in_hand_entries WHERE source_type={ph}",
            (SRC_CIH_OPENING,)).fetchone()
        if _cih_ob and not _cih_exists:
            _coa   = float(_cih_ob["opening_amount"])
            _ctype = 'Credit' if _coa >= 0 else 'Debit'
            conn.execute(
                f"INSERT INTO cash_in_hand_entries "
                f"(entry_date, details, amount, txn_type, source_type) "
                f"VALUES ({ph}, {ph}, {ph}, {ph}, {ph})",
                (_cih_ob["opening_date"], 'Opening Balance',
                 abs(_coa), _ctype, SRC_CIH_OPENING))

        # One-time fix: clear any stale cheque_status on Opening rows.
        # The ON CONFLICT upsert previously omitted resetting these columns,
        # so existing Opening rows may have inherited a prior cheque_status='Pending'
        # which caused the window function to exclude the Opening credit from the
        # running balance, producing incorrect negative balances.
        conn.execute(f"""
            UPDATE passbook_entries
            SET cheque_status = NULL, cheque_number = NULL
            WHERE source_type = {ph}
              AND (cheque_status IS NOT NULL OR cheque_number IS NOT NULL)
        """, (SRC_OPENING,))

        if _migrate and not _is_sqlite:
            _stamp_migration(conn, ph, _stamp)

        conn.commit()
        if _own:
            _schema_initialized = True
    except Exception:
        conn.rollback()
        raise
    finally:
        if _own:
            conn.close()


@_cache_resource
def _ensure_schema_once():
    """
    Schema setup — guaranteed to run exactly once per Streamlit session.
    Uses cache_resource so all reruns within a session skip the DB round-trip.
    Call ensure_schema(conn=...) directly in tests.
    """
    ensure_schema()
    return True


def get_merged_goods(conn, base_areca: list, base_bp: list) -> dict:
    """
    Return merged goods dict keyed by category name, plus '__all__' and '__empty__'.
    DB rows are merged with the provided base lists; DB extras are appended in insert order.
    """
    rows = conn.execute("""
        SELECT sc.category_name, sg.good_name
        FROM stock_goods sg
        JOIN stock_categories sc
          ON sg.category_id = sc.category_id
        ORDER BY sc.category_name ASC, sg.good_id ASC
    """).fetchall()

    result = {
        "Arecanut":     list(base_areca),
        "Black Pepper": list(base_bp),
    }

    for row in rows:
        cat  = row["category_name"]
        good = row["good_name"]
        if cat == "Arecanut":
            if good not in result["Arecanut"]:
                result["Arecanut"].append(good)
        elif cat == "Black Pepper":
            if good not in result["Black Pepper"]:
                result["Black Pepper"].append(good)
        else:
            if cat not in result:
                result[cat] = []
            if good not in result[cat]:
                result[cat].append(good)

    all_goods = []
    for cat, goods in result.items():
        all_goods.extend(goods)

    result["__all__"]   = all_goods
    result["__empty__"] = len(all_goods) == 0
    return result


def add_unidentified_stock(conn, category_id: int, location: str,
                            bags: float, quantity_kg: float) -> None:
    """Add bags/kg to the unidentified_stock row for this category+location (upsert)."""
    ph = _db_ph(conn)
    conn.execute(
        f"INSERT INTO unidentified_stock"
        f"    (category_id, location, bags, quantity_kg)"
        f" VALUES ({ph}, {ph}, {ph}, {ph})"
        f" ON CONFLICT(category_id, location) DO UPDATE SET"
        f"     bags        = unidentified_stock.bags        + excluded.bags,"
        f"     quantity_kg = unidentified_stock.quantity_kg + excluded.quantity_kg",
        (category_id, location,
         round(float(bags), 2),
         round(float(quantity_kg), 2))
    )


def reverse_unidentified_stock(conn, category_id: int, location: str,
                                bags: float, quantity_kg: float) -> None:
    """Subtract bags/kg from the unidentified_stock row for this category+location."""
    ph = _db_ph(conn)
    conn.execute(
        f"UPDATE unidentified_stock"
        f"   SET bags        = bags        - {ph},"
        f"       quantity_kg = quantity_kg - {ph}"
        f" WHERE category_id = {ph} AND location = {ph}",
        (round(float(bags), 2),
         round(float(quantity_kg), 2),
         category_id, location)
    )


def _now_ts() -> str:
    """
    Current timestamp as an ISO-format string (YYYY-MM-DDTHH:MM:SS).
    String format ensures correct lexicographic comparison in SQLite TEXT columns
    and is accepted by PostgreSQL TEXT columns without type-casting issues.
    """
    from datetime import datetime
    return datetime.now().strftime("%Y-%m-%dT%H:%M:%S")


def log_audit(conn, table_name: str, record_id: int, action: str,
              old_value: dict = None, new_value: dict = None):
    """Insert one row into audit_log. old_value and new_value are JSON-serialised if provided."""
    ph = _db_ph(conn)
    conn.execute(
        f"INSERT INTO audit_log (ts, table_name, record_id, action, old_value, new_value) "
        f"VALUES ({ph}, {ph}, {ph}, {ph}, {ph}, {ph})",
        (_now_ts(), table_name, record_id, action,
         json.dumps(old_value) if old_value is not None else None,
         json.dumps(new_value) if new_value is not None else None)
    )


def record_login_attempt(ip: str, success: bool, conn=None) -> None:
    """Record a login attempt. conn= is optional; omit to open/close automatically."""
    _own = conn is None
    if _own:
        conn = get_conn()
    ph = _db_ph(conn)
    try:
        conn.execute(
            f"INSERT INTO login_attempts (ip_address, attempted_at, success) "
            f"VALUES ({ph}, {ph}, {ph})",
            (ip, _now_ts(), success)
        )
        if _own:
            conn.commit()
    finally:
        if _own:
            conn.close()


def check_lockout(ip: str, max_attempts: int = LOGIN_MAX_FAILED_ATTEMPTS,
                  window_minutes: int = LOGIN_LOCKOUT_WINDOW_MINUTES,
                  conn=None) -> tuple:
    """
    Returns (is_locked, failed_count).
    Locked when >= max_attempts failed attempts within the last window_minutes.
    conn= is optional; omit to open/close automatically.
    """
    from datetime import datetime, timedelta
    _own = conn is None
    if _own:
        conn = get_conn()
    ph = _db_ph(conn)
    cutoff = (datetime.now() - timedelta(minutes=window_minutes)).strftime("%Y-%m-%dT%H:%M:%S")
    try:
        row = conn.execute(
            f"SELECT COUNT(*) AS failed FROM login_attempts "
            f"WHERE ip_address = {ph} AND success = {ph} AND attempted_at >= {ph}",
            (ip, False, cutoff)
        ).fetchone()
        failed = int(row["failed"])
        return (failed >= max_attempts, failed)
    finally:
        if _own:
            conn.close()


def purge_old_login_attempts(days: int = LOGIN_ATTEMPTS_RETENTION_DAYS, conn=None) -> None:
    """Remove login_attempts older than `days` days to keep the table small."""
    from datetime import datetime, timedelta
    _own = conn is None
    if _own:
        conn = get_conn()
    ph = _db_ph(conn)
    cutoff = (datetime.now() - timedelta(days=days)).strftime("%Y-%m-%dT%H:%M:%S")
    try:
        conn.execute(
            f"DELETE FROM login_attempts WHERE attempted_at < {ph}", (cutoff,)
        )
        if _own:
            conn.commit()
    finally:
        if _own:
            conn.close()


def log_stock_change(conn, category_name: str, good_name: str,
                     location: str, change_type: str,
                     bags_before: float, bags_after: float,
                     kg_before: float, kg_after: float,
                     source: str = "") -> None:
    """Append one row to stock_history capturing before/after levels and computed deltas."""
    from datetime import datetime
    ph = _db_ph(conn)
    conn.execute(
        f"INSERT INTO stock_history"
        f"    (recorded_at, category_name, good_name, location,"
        f"     change_type, bags_before, bags_after, bags_change,"
        f"     kg_before, kg_after, kg_change, source)"
        f" VALUES ({ph}, {ph}, {ph}, {ph}, {ph}, {ph}, {ph}, {ph}, {ph}, {ph}, {ph}, {ph})",
        (
            datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
            category_name, good_name, location, change_type,
            round(float(bags_before), 2), round(float(bags_after), 2),
            round(float(bags_after - bags_before), 2),
            round(float(kg_before), 2), round(float(kg_after), 2),
            round(float(kg_after - kg_before), 2),
            source
        )
    )


def purge_old_stock_history(conn) -> None:
    """Delete stock_history rows older than STOCK_HISTORY_RETENTION_DAYS days."""
    from datetime import datetime, timedelta
    cutoff = (datetime.now() - timedelta(days=STOCK_HISTORY_RETENTION_DAYS)).strftime("%Y-%m-%d %H:%M:%S")
    ph = _db_ph(conn)
    conn.execute(
        f"DELETE FROM stock_history WHERE recorded_at < {ph}",
        (cutoff,)
    )


def deduct_stock_for_sale(conn, bill_items: list, sale_date, customer_name: str) -> list:
    """
    Deduct stock for each bill item and log a stock_transfer row.
    Returns a list of warning strings for items that could not be deducted.
    Does NOT commit — caller is responsible.
    """
    _VALID_LOCS = {"Transport", "Shop", "Anandpuri", "Cold"}
    ph = _db_ph(conn)
    warnings = []

    for it in bill_items:
        good_row = conn.execute(
            f"SELECT good_id FROM stock_goods WHERE good_name={ph}",
            (it["goods"],)).fetchone()

        if not good_row:
            warnings.append(
                f"'{it['goods']}' not found in Stock Register — stock not updated.")
            continue

        gid = good_row["good_id"]
        loc = it.get("collection_point", "")

        if not loc:
            raise ValueError(
                f"Cannot deduct stock for '{it['goods']}': collection_point is empty. "
                "This indicates a data integrity issue. Please verify the bill.")

        if loc not in _VALID_LOCS:
            warnings.append(
                f"'{it['goods']}': unknown collection point '{loc}' — stock not updated.")
            continue

        bags_sold = int(it["bags"])
        kg_sold   = float(it["qty"])

        _cs_row = conn.execute(
            f"SELECT sl.bags, sl.quantity_kg,"
            f"       sg.good_name, sc.category_name"
            f"  FROM stock_levels sl"
            f"  JOIN stock_goods sg ON sl.good_id = sg.good_id"
            f"  JOIN stock_categories sc ON sg.category_id = sc.category_id"
            f" WHERE sl.good_id = {ph} AND sl.location = {ph} AND sl.batch_label = ''",
            (gid, loc)).fetchone()

        if not _cs_row:
            warnings.append(
                f"⚠ No stock record found for '{it['goods']}' at {loc} "
                "— stock NOT updated. Check Stock Register.")
            continue

        _cs_b_bags = float(_cs_row["bags"] or 0)
        _cs_b_kg   = float(_cs_row["quantity_kg"] or 0)
        _cs_cat    = _cs_row["category_name"]
        _cs_good   = _cs_row["good_name"]

        conn.execute(
            f"UPDATE stock_levels SET bags=bags-{ph}, quantity_kg=quantity_kg-{ph} "
            f"WHERE good_id={ph} AND location={ph} AND batch_label=''",
            (bags_sold, kg_sold, gid, loc))

        conn.execute(
            f"INSERT INTO stock_transfers "
            f"(transfer_date, good_id, from_location, to_location, bags_moved, kg_moved, note) "
            f"VALUES ({ph}, {ph}, {ph}, 'Sold', {ph}, {ph}, {ph})",
            (str(sale_date), gid, loc, bags_sold, kg_sold,
             f"Bill sale — {customer_name}"))

        try:
            log_stock_change(
                conn, _cs_cat, _cs_good, loc,
                "Customer Sale",
                _cs_b_bags, _cs_b_bags - bags_sold,
                _cs_b_kg,   _cs_b_kg   - kg_sold,
                source=f"Customer: {customer_name}"
            )
        except Exception as _e:
            import logging
            logging.getLogger(__name__).warning(
                "stock_history log failed: %s", _e)

        updated = conn.execute(
            f"SELECT bags, quantity_kg FROM stock_levels "
            f"WHERE good_id={ph} AND location={ph} AND batch_label=''", (gid, loc)).fetchone()
        if updated and (updated["bags"] < 0 or updated["quantity_kg"] < 0):
            warnings.append(
                f"⚠ {it['goods']} at {loc} is now below zero "
                f"(bags: {updated['bags']}, kg: {updated['quantity_kg']:.1f}) "
                "— update stock register.")

    return warnings


def reverse_stock_for_bill_delete(conn, transaction_id: int) -> None:
    """
    Restore stock levels for every item on a bill being deleted.
    Must be called inside an open transaction (before the DELETE on transaction_items).
    Works with both SQLite (tests) and PostgreSQL (production).
    """
    import sqlite3 as _sqlite3
    ph = "?" if isinstance(conn, _sqlite3.Connection) else "%s"

    items = conn.execute(
        f"SELECT type_of_goods, bags, quantity, collection_point "
        f"FROM transaction_items WHERE transaction_id={ph}",
        (transaction_id,)
    ).fetchall()

    for item in items:
        good_name = item["type_of_goods"]
        bags      = int(item["bags"] or 0)
        qty_kg    = float(item["quantity"] or 0)
        loc       = item["collection_point"] or ""

        if not loc or not good_name:
            continue

        good_row = conn.execute(
            f"SELECT good_id FROM stock_goods WHERE good_name={ph}",
            (good_name,)
        ).fetchone()

        if not good_row:
            continue

        gid = good_row["good_id"]

        before_row = conn.execute(
            f"SELECT sl.bags AS b, sl.quantity_kg AS k, "
            f"sg.good_name AS gn, sc.category_name AS cn "
            f"FROM stock_levels sl "
            f"JOIN stock_goods sg ON sl.good_id = sg.good_id "
            f"JOIN stock_categories sc ON sg.category_id = sc.category_id "
            f"WHERE sl.good_id={ph} AND sl.location={ph} AND sl.batch_label=''",
            (gid, loc)
        ).fetchone()

        conn.execute(
            f"UPDATE stock_levels "
            f"SET bags=bags+{ph}, quantity_kg=quantity_kg+{ph} "
            f"WHERE good_id={ph} AND location={ph} AND batch_label=''",
            (bags, qty_kg, gid, loc)
        )

        if before_row:
            try:
                log_stock_change(
                    conn,
                    before_row["cn"], before_row["gn"], loc,
                    "Bill Delete Reversal",
                    float(before_row["b"] or 0),
                    float(before_row["b"] or 0) + bags,
                    float(before_row["k"] or 0),
                    float(before_row["k"] or 0) + qty_kg,
                    source=f"Bill delete: txn {transaction_id}"
                )
            except Exception:
                import logging
                logging.getLogger(__name__).warning(
                    "stock_history log failed during bill delete reversal for txn %s",
                    transaction_id
                )


_ALL_STOCK_LOCATIONS = STOCK_LOCATIONS


def ensure_good_at_all_locations(conn, good_id: int) -> None:
    """
    Insert zero-quantity stock_levels rows for all 4 locations if missing.
    Idempotent — safe to call multiple times.
    """
    ph = _db_ph(conn)
    for loc in _ALL_STOCK_LOCATIONS:
        conn.execute(
            f"INSERT INTO stock_levels "
            f"(good_id, location, batch_label, bags, quantity_kg) "
            f"VALUES ({ph}, {ph}, '', 0, 0) ON CONFLICT DO NOTHING",
            (good_id, loc),
        )


def ensure_category_at_all_locations(conn, category_id: int) -> None:
    """
    Insert zero unidentified_stock rows for all 4 locations if missing.
    Idempotent — safe to call multiple times.
    """
    ph = _db_ph(conn)
    for loc in _ALL_STOCK_LOCATIONS:
        conn.execute(
            f"INSERT INTO unidentified_stock "
            f"(category_id, location, bags, quantity_kg) "
            f"VALUES ({ph}, {ph}, 0, 0) ON CONFLICT DO NOTHING",
            (category_id, loc),
        )
