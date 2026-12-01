"""
Tol Parchi — the daily weighing register.

Pure-Python helpers, no Streamlit imports, so tests can exercise the whole
posting path against the in-memory SQLite fixture.

A parchi is a slip written when goods are weighed out: one broker, one
customer, and one or more goods lines. What the customer owes splits three
ways — the weight value (kg x rate), the bardana (bags x price per bag) and
the majduri, the only figure typed by hand.

Parchis are entered through the day as `Draft` and nothing leaves
the page until the day is posted — `post_day()` then turns every draft of
that date into a customer bill and deducts its goods from stock, so the whole
day can be checked once and committed together.
"""

from datetime import date as _date

from utils.db import (
    _db_ph,
    _now_ts,
    deduct_stock_for_sale,
    log_audit,
    reverse_stock_for_bill_delete,
)

#: Stock always leaves from the shop counter; Tol Parchi has no location field.
PARCHI_STOCK_LOCATION = "Shop"

STATUS_DRAFT = "Draft"
STATUS_POSTED = "Posted"


# ── money ────────────────────────────────────────────────────────────


def parchi_line_total(bags, bag_rate, quantity_kg, rate) -> float:
    """
    Value of one goods line: (bags x price per bag) + (kg x rate per kg).

    Same shape as utils.calculator.line_total, which bills use, so a parchi
    and the bill it becomes always agree.
    """
    return round(float(bags or 0) * float(bag_rate or 0)
                 + float(quantity_kg or 0) * float(rate or 0), 2)


def parchi_totals(items, majduri=0) -> dict:
    """
    Totals for one parchi, split the way the slip reads.

    items: dicts carrying bags, bag_rate, quantity_kg, rate.

    goods    the weight value, sum of kg x rate
    bardana  the bag money, sum of bags x price per bag — derived, never
             typed, and part of what the customer owes
    majduri  the one hand-entered charge
    total    goods + bardana + majduri, which is also the sum of the line
             totals plus majduri, so the bill and the slip always agree
    """
    goods = round(sum(float(i.get("quantity_kg") or 0) * float(i.get("rate") or 0)
                      for i in items), 2)
    bardana = round(sum(float(i.get("bags") or 0) * float(i.get("bag_rate") or 0)
                        for i in items), 2)
    majduri = round(float(majduri or 0), 2)
    return {
        "goods": goods,
        "bardana": bardana,
        "majduri": majduri,
        "total": round(goods + bardana + majduri, 2),
        "bags": round(sum(float(i.get("bags") or 0) for i in items), 2),
        "kg": round(sum(float(i.get("quantity_kg") or 0) for i in items), 2),
    }


def resolve_customer_name(customer_name, broker_name) -> str:
    """
    Customer name is optional on a parchi; the broker's name stands in when
    it is left blank.
    """
    name = (customer_name or "").strip()
    return name if name else (broker_name or "").strip()


# ── remembered rates ─────────────────────────────────────────────────


def last_rate_for_good(conn, goods: str) -> dict:
    """
    The bag rate and per-kg rate last entered for this good, so repeat entries
    come pre-filled. Returns {} when the good has never been sold on a parchi.
    """
    ph = _db_ph(conn)
    row = conn.execute(
        f"SELECT i.bag_rate, i.rate "
        f"  FROM tol_parchi_items i "
        f"  JOIN tol_parchi p ON p.parchi_id = i.parchi_id "
        f" WHERE i.goods = {ph} "
        f" ORDER BY p.parchi_date DESC, i.item_id DESC "
        f" LIMIT 1",
        (goods,)).fetchone()
    if not row:
        return {}
    return {"bag_rate": float(row["bag_rate"] or 0), "rate": float(row["rate"] or 0)}


# ── reading a day ────────────────────────────────────────────────────


def day_parchis(conn, on_date) -> list:
    """Every parchi for one date, oldest first, each with its goods lines."""
    ph = _db_ph(conn)
    rows = conn.execute(
        f"SELECT p.*, b.broker_name "
        f"  FROM tol_parchi p "
        f"  JOIN brokers b ON b.broker_id = p.broker_id "
        f" WHERE p.parchi_date = {ph} "
        f" ORDER BY p.parchi_id",
        (str(on_date),)).fetchall()

    out = []
    for r in rows:
        parchi = dict(r)
        items = conn.execute(
            f"SELECT * FROM tol_parchi_items WHERE parchi_id = {ph} ORDER BY item_id",
            (parchi["parchi_id"],)).fetchall()
        parchi["items"] = [dict(i) for i in items]
        parchi["totals"] = parchi_totals(parchi["items"], parchi["majduri"])
        out.append(parchi)
    return out


def day_summary(parchis: list) -> dict:
    """Headline figures for the day sheet."""
    return {
        "count": len(parchis),
        "drafts": sum(1 for p in parchis if p["status"] == STATUS_DRAFT),
        "goods": round(sum(p["totals"]["goods"] for p in parchis), 2),
        "majduri": round(sum(p["totals"]["majduri"] for p in parchis), 2),
        "bardana": round(sum(p["totals"]["bardana"] for p in parchis), 2),
        "total": round(sum(p["totals"]["total"] for p in parchis), 2),
    }


def dates_with_parchis(conn, limit: int = 60) -> list:
    """Recent dates that have at least one parchi, newest first."""
    rows = conn.execute(
        "SELECT parchi_date, COUNT(*) AS n FROM tol_parchi "
        "GROUP BY parchi_date ORDER BY parchi_date DESC"
    ).fetchall()
    return [dict(r) for r in rows][:limit]


# ── writing ──────────────────────────────────────────────────────────


def save_parchi(conn, on_date, broker_id: int, customer_name: str,
                items: list, majduri=0, notes: str = "") -> int:
    """
    Insert one draft parchi and its goods lines. Does NOT commit.
    Returns the new parchi_id.
    """
    if not items:
        raise ValueError("A parchi needs at least one goods line.")

    ph = _db_ph(conn)
    import sqlite3 as _sqlite3
    is_sqlite = isinstance(conn, _sqlite3.Connection)

    cols = ("parchi_date, broker_id, customer_name, majduri, "
            "notes, status, created_at")
    vals = (str(on_date), broker_id, (customer_name or "").strip(),
            round(float(majduri or 0), 2),
            notes or "", STATUS_DRAFT, _now_ts())
    marks = ", ".join([ph] * len(vals))

    if is_sqlite:
        conn.execute(f"INSERT INTO tol_parchi ({cols}) VALUES ({marks})", vals)
        parchi_id = conn.execute("SELECT last_insert_rowid() AS id").fetchone()["id"]
    else:
        parchi_id = conn.execute(
            f"INSERT INTO tol_parchi ({cols}) VALUES ({marks}) RETURNING parchi_id",
            vals).fetchone()["parchi_id"]

    _insert_items(conn, parchi_id, items)
    return parchi_id


def _insert_items(conn, parchi_id: int, items: list) -> None:
    ph = _db_ph(conn)
    for it in items:
        conn.execute(
            f"INSERT INTO tol_parchi_items "
            f"(parchi_id, goods, bags, bag_rate, quantity_kg, rate, line_total) "
            f"VALUES ({ph}, {ph}, {ph}, {ph}, {ph}, {ph}, {ph})",
            (parchi_id, it["goods"],
             float(it.get("bags") or 0), float(it.get("bag_rate") or 0),
             float(it.get("quantity_kg") or 0), float(it.get("rate") or 0),
             parchi_line_total(it.get("bags"), it.get("bag_rate"),
                               it.get("quantity_kg"), it.get("rate"))))


def update_parchi(conn, parchi_id: int, broker_id: int, customer_name: str,
                  items: list, majduri=0, notes: str = "") -> None:
    """
    Rewrite a parchi and its lines. Does NOT commit.

    A posted parchi is edited in place: its bill and stock movement are undone
    first (see unpost_parchi), the parchi is rewritten as a draft, and the day
    is posted again when you are ready.
    """
    if not items:
        raise ValueError("A parchi needs at least one goods line.")

    ph = _db_ph(conn)
    row = conn.execute(
        f"SELECT status FROM tol_parchi WHERE parchi_id = {ph}",
        (parchi_id,)).fetchone()
    if row and row["status"] == STATUS_POSTED:
        unpost_parchi(conn, parchi_id)

    conn.execute(
        f"UPDATE tol_parchi SET broker_id = {ph}, customer_name = {ph}, "
        f"majduri = {ph}, notes = {ph} WHERE parchi_id = {ph}",
        (broker_id, (customer_name or "").strip(),
         round(float(majduri or 0), 2), notes or "", parchi_id))
    conn.execute(f"DELETE FROM tol_parchi_items WHERE parchi_id = {ph}", (parchi_id,))
    _insert_items(conn, parchi_id, items)


def set_parchi_flag(conn, parchi_id: int, flag: str, value: bool) -> None:
    """
    Tick or untick one of the two follow-up markers on a parchi.

    bill_made        the accountant has written the bill for this purchase
    goods_delivered  the goods have physically left the shop

    Both are just records of what has happened; neither affects the money, the
    bill or stock. Does NOT commit.
    """
    if flag not in ("bill_made", "goods_delivered"):
        raise ValueError(f"Unknown parchi flag: {flag}")
    ph = _db_ph(conn)
    conn.execute(
        f"UPDATE tol_parchi SET {flag} = {ph} WHERE parchi_id = {ph}",
        (bool(value), parchi_id))


def delete_parchi(conn, parchi_id: int) -> None:
    """Remove a parchi, undoing its bill and stock movement first if posted."""
    ph = _db_ph(conn)
    row = conn.execute(
        f"SELECT status FROM tol_parchi WHERE parchi_id = {ph}",
        (parchi_id,)).fetchone()
    if row and row["status"] == STATUS_POSTED:
        unpost_parchi(conn, parchi_id)
    conn.execute(f"DELETE FROM tol_parchi_items WHERE parchi_id = {ph}", (parchi_id,))
    conn.execute(f"DELETE FROM tol_parchi WHERE parchi_id = {ph}", (parchi_id,))


# ── posting a day ────────────────────────────────────────────────────


def check_stock_for_day(conn, on_date) -> list:
    """
    Compare what the day's drafts need against what the Shop holds.

    Returns one dict per short good: goods, needed_bags, have_bags, needed_kg,
    have_kg. An empty list means the day posts cleanly. Nothing is written.
    """
    ph = _db_ph(conn)
    needed = {}
    for p in day_parchis(conn, on_date):
        if p["status"] != STATUS_DRAFT:
            continue
        for it in p["items"]:
            acc = needed.setdefault(it["goods"], {"bags": 0.0, "kg": 0.0})
            acc["bags"] += float(it["bags"] or 0)
            acc["kg"] += float(it["quantity_kg"] or 0)

    short = []
    for goods, want in sorted(needed.items()):
        row = conn.execute(
            f"SELECT sl.bags, sl.quantity_kg FROM stock_levels sl "
            f"  JOIN stock_goods sg ON sg.good_id = sl.good_id "
            f" WHERE sg.good_name = {ph} AND sl.location = {ph} "
            f"   AND sl.batch_label = ''",
            (goods, PARCHI_STOCK_LOCATION)).fetchone()
        have_bags = float(row["bags"] or 0) if row else 0.0
        have_kg = float(row["quantity_kg"] or 0) if row else 0.0
        if want["bags"] > have_bags or want["kg"] > have_kg:
            short.append({
                "goods": goods,
                "needed_bags": round(want["bags"], 2), "have_bags": round(have_bags, 2),
                "needed_kg": round(want["kg"], 2), "have_kg": round(have_kg, 2),
                "missing": not row,
            })
    return short


def post_day(conn, on_date) -> dict:
    """
    Turn every draft parchi of this date into a customer bill and deduct its
    goods from Shop stock. Does NOT commit — the caller owns the transaction,
    so a failure part-way leaves the whole day untouched.

    Returns {"posted": n, "transaction_ids": [...], "warnings": [...]}.
    """
    ph = _db_ph(conn)
    import sqlite3 as _sqlite3
    is_sqlite = isinstance(conn, _sqlite3.Connection)

    posted, txn_ids, warnings = 0, [], []

    for p in day_parchis(conn, on_date):
        if p["status"] != STATUS_DRAFT:
            continue

        items = p["items"]
        totals = p["totals"]
        customer = resolve_customer_name(p["customer_name"], p["broker_name"])
        goods_label = ", ".join(dict.fromkeys(i["goods"] for i in items))

        # Say on the bill where it came from, and name the majduri. Majduri
        # sits in the total but in none of the lines, so without this the
        # bill's lines add up to less than its total and nothing on the bill
        # explains the difference.
        bill_note = f"Tol Parchi #{p['parchi_id']}"
        if totals["majduri"]:
            bill_note += f" · Majduri ₹{totals['majduri']:g}"
        if p["notes"]:
            bill_note += f" · {p['notes']}"

        bill_cols = ("broker_id, customer_name, date, type_of_goods, bags, quantity, "
                     "rate, total_amount, payment_status, bill_sent, "
                     "interest_rate_pct, calc_status, brokerage_paid, notes")
        bill_vals = (p["broker_id"], customer, str(on_date), goods_label,
                     totals["bags"], totals["kg"], 0, totals["total"],
                     "Pending", 0, 0.0, "Pending", "Unpaid", bill_note)
        marks = ", ".join([ph] * len(bill_vals))

        if is_sqlite:
            conn.execute(
                f"INSERT INTO customer_transactions ({bill_cols}) VALUES ({marks})",
                bill_vals)
            txn_id = conn.execute(
                "SELECT last_insert_rowid() AS id").fetchone()["id"]
        else:
            txn_id = conn.execute(
                f"INSERT INTO customer_transactions ({bill_cols}) VALUES ({marks}) "
                f"RETURNING transaction_id", bill_vals).fetchone()["transaction_id"]

        for it in items:
            conn.execute(
                f"INSERT INTO transaction_items "
                f"(transaction_id, type_of_goods, bags, bag_rate, quantity, rate, "
                f" freight, collection_point, line_total) "
                f"VALUES ({ph}, {ph}, {ph}, {ph}, {ph}, {ph}, 0, {ph}, {ph})",
                (txn_id, it["goods"], it["bags"], it["bag_rate"],
                 it["quantity_kg"], it["rate"],
                 PARCHI_STOCK_LOCATION, it["line_total"]))

        warnings += deduct_stock_for_sale(
            conn,
            [{"goods": i["goods"], "bags": i["bags"], "qty": i["quantity_kg"],
              "collection_point": PARCHI_STOCK_LOCATION} for i in items],
            on_date, customer)

        conn.execute(
            f"UPDATE tol_parchi SET status = {ph}, transaction_id = {ph}, "
            f"posted_at = {ph} WHERE parchi_id = {ph}",
            (STATUS_POSTED, txn_id, _now_ts(), p["parchi_id"]))

        try:
            log_audit(conn, "tol_parchi", p["parchi_id"], "POST",
                      new_value={"transaction_id": txn_id,
                                 "total": totals["total"],
                                 "date": str(on_date)})
        except Exception:
            import logging
            logging.getLogger(__name__).warning(
                "audit log failed for parchi %s", p["parchi_id"])

        posted += 1
        txn_ids.append(txn_id)

    return {"posted": posted, "transaction_ids": txn_ids, "warnings": warnings}


def unpost_parchi(conn, parchi_id: int) -> None:
    """
    Undo one posted parchi: restore the stock its bill took, delete the bill,
    and return the parchi to Draft. Does NOT commit.
    """
    ph = _db_ph(conn)
    row = conn.execute(
        f"SELECT transaction_id FROM tol_parchi WHERE parchi_id = {ph}",
        (parchi_id,)).fetchone()
    txn_id = row["transaction_id"] if row else None

    # Let go of the bill BEFORE deleting it. tol_parchi.transaction_id is a
    # foreign key, and PostgreSQL checks it the moment the row is deleted, so
    # clearing the reference afterwards fails with
    # "violates foreign key constraint tol_parchi_transaction_id_fkey".
    conn.execute(
        f"UPDATE tol_parchi SET status = {ph}, transaction_id = NULL, "
        f"posted_at = NULL WHERE parchi_id = {ph}",
        (STATUS_DRAFT, parchi_id))

    if txn_id:
        reverse_stock_for_bill_delete(conn, txn_id)
        conn.execute(f"DELETE FROM payments WHERE transaction_id = {ph}", (txn_id,))
        conn.execute(f"DELETE FROM transaction_items WHERE transaction_id = {ph}",
                     (txn_id,))
        conn.execute(f"DELETE FROM customer_transactions WHERE transaction_id = {ph}",
                     (txn_id,))
