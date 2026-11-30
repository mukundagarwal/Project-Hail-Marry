"""
Keeping two screens in step.

The diary is used from more than one computer at a time, and Streamlit only
redraws a page when the person in front of it does something — so a bill
entered on one machine never appears on the other until someone clicks.

This module adds a small watcher: every REFRESH_SECONDS it asks the database
one cheap question — "has anything been written since I last looked?" — and
redraws the page only if the answer changed. Polling a marker rather than
redrawing on a timer matters, because a rerun while someone is part-way
through typing can drop the keystrokes they have not committed yet. For the
same reason, pages suspend the watcher while an entry form is open.

The marker itself is PostgreSQL's own write counter, which covers inserts,
updates and deletes across every table without reading any of them. SQLite
has no equivalent, so tests use a fingerprint of row counts instead.
"""

import sqlite3 as _sqlite3

REFRESH_SECONDS = 10

#: Where each browser stores the marker it last saw.
_SEEN_KEY = "_live_sync_seen"

#: Tables whose row counts stand in for the write counter under SQLite.
_FINGERPRINT_TABLES = (
    "customer_transactions", "payments", "transaction_items",
    "tol_parchi", "tol_parchi_items", "vendor_entries",
    "passbook_entries", "cash_in_hand_entries",
    "stock_levels", "stock_transfers", "brokers", "vendors",
)


def data_version(conn) -> str:
    """
    A short string that changes whenever the database is written to.

    On PostgreSQL this is the server's own tuple counter, so it catches an
    edit to an existing row just as surely as a new one, and costs nothing —
    no table is read. The figure is maintained by the statistics collector
    and can lag a write by a fraction of a second, which does not matter at a
    ten-second poll.

    On SQLite it falls back to row counts plus a couple of sums, which catch
    every insert and delete but only those updates that move a total.
    """
    if isinstance(conn, _sqlite3.Connection):
        return _sqlite_fingerprint(conn)

    row = conn.execute(
        "SELECT COALESCE(SUM(n_tup_ins + n_tup_upd + n_tup_del), 0) AS v "
        "FROM pg_stat_user_tables").fetchone()
    return str(row["v"] if row else 0)


def _sqlite_fingerprint(conn) -> str:
    parts = []
    for table in _FINGERPRINT_TABLES:
        try:
            parts.append(str(conn.execute(
                f'SELECT COUNT(*) AS n FROM "{table}"').fetchone()["n"]))
        except Exception:
            parts.append("-")          # table not in this schema
    for sql in ("SELECT COALESCE(SUM(total_amount), 0) AS s "
                "FROM customer_transactions",
                "SELECT COALESCE(SUM(bags) + SUM(quantity_kg), 0) AS s "
                "FROM stock_levels"):
        try:
            parts.append(f'{float(conn.execute(sql).fetchone()["s"]):.2f}')
        except Exception:
            parts.append("-")
    return "|".join(parts)


def _clear_caches() -> None:
    """
    Drop the cached lookups and stats so the redraw shows the other machine's
    work. Without this a page would redraw and still display its own stale
    numbers for up to five minutes.
    """
    from utils.db import (invalidate_customer_cache, invalidate_lookup_cache,
                          invalidate_vendor_cache)
    from utils.passbook_helpers import clear_passbook_cache

    for clear in (invalidate_customer_cache, invalidate_vendor_cache,
                  invalidate_lookup_cache, clear_passbook_cache):
        try:
            clear()
        except Exception:
            import logging
            logging.getLogger(__name__).debug(
                "cache clear failed during live sync", exc_info=True)


def render_live_sync(suspended: bool = False) -> None:
    """
    Watch for changes made elsewhere and redraw this page when they land.

    Call once per page, after the content. Pass suspended=True while a form
    is open so that nobody loses what they are typing.

    A sidebar switch turns the whole thing off, for anyone who would rather
    not have the page move under them during a long stretch of entry.
    """
    import streamlit as st
    from utils.db import get_conn

    with st.sidebar:
        on = st.toggle(
            f"Live sync · {REFRESH_SECONDS}s", value=True, key="_live_sync_on",
            help="Pick up changes made on the other computer automatically. "
                 "Paused on its own while you are filling in a form.")

    if not on:
        return

    @st.fragment(run_every=REFRESH_SECONDS)
    def _watch():
        if suspended:
            return
        try:
            conn = get_conn()
            try:
                version = data_version(conn)
            finally:
                conn.close()
        except Exception:
            return                      # a blip in the poll is not worth showing

        seen = st.session_state.get(_SEEN_KEY)
        if seen is None:
            st.session_state[_SEEN_KEY] = version
        elif version != seen:
            st.session_state[_SEEN_KEY] = version
            _clear_caches()
            st.rerun(scope="app")

    _watch()
