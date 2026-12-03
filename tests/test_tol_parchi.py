"""
Tol Parchi: totals, remembered rates, the optional customer name, and the
end-of-day posting that turns drafts into bills and moves stock.
"""
from datetime import date

import pytest

from utils.tol_parchi import (
    PARCHI_STOCK_LOCATION,
    STATUS_DRAFT,
    STATUS_POSTED,
    check_stock_for_day,
    day_parchis,
    day_summary,
    delete_parchi,
    last_rate_for_good,
    parchi_line_total,
    parchi_totals,
    post_day,
    resolve_customer_name,
    save_parchi,
    set_parchi_flag,
    unpost_parchi,
    update_parchi,
)

TODAY = date(2026, 11, 29)


@pytest.fixture
def broker(db):
    db.execute("INSERT INTO brokers (broker_name) VALUES ('Ajay Barabanki')")
    return db.execute(
        "SELECT broker_id FROM brokers WHERE broker_name='Ajay Barabanki'"
    ).fetchone()["broker_id"]


@pytest.fixture
def stocked(db):
    """Put 50 bags / 1000 kg of Fadcha at Shop, on top of the seeded register."""
    row = db.execute("SELECT good_id FROM stock_goods "
                     "WHERE good_name='Fadcha'").fetchone()
    if row:
        gid = row["good_id"]
    else:
        cid = db.execute("SELECT category_id FROM stock_categories "
                         "WHERE category_name='Arecanut'").fetchone()["category_id"]
        db.execute("INSERT INTO stock_goods (category_id, good_name) "
                   "VALUES (?, 'Fadcha')", (cid,))
        gid = db.execute("SELECT good_id FROM stock_goods "
                         "WHERE good_name='Fadcha'").fetchone()["good_id"]

    db.execute("INSERT INTO stock_levels (good_id, location, batch_label, "
               "bags, quantity_kg) VALUES (?, ?, '', 50, 1000) "
               "ON CONFLICT (good_id, location, batch_label) "
               "DO UPDATE SET bags=50, quantity_kg=1000",
               (gid, PARCHI_STOCK_LOCATION))
    return gid


def _shop_stock(db):
    """Fadcha's bags and kg at Shop."""
    return db.execute(
        "SELECT sl.bags, sl.quantity_kg FROM stock_levels sl "
        "  JOIN stock_goods sg ON sg.good_id = sl.good_id "
        " WHERE sg.good_name='Fadcha' AND sl.location=? AND sl.batch_label=''",
        (PARCHI_STOCK_LOCATION,)).fetchone()


def _line(goods="Fadcha", bags=10, bag_rate=20, kg=400, rate=100):
    return {"goods": goods, "bags": bags, "bag_rate": bag_rate,
            "quantity_kg": kg, "rate": rate}


# ── money ────────────────────────────────────────────────────────────


def test_line_total_adds_bag_charge_to_weight_value():
    # 10 bags x 20 = 200, plus 400 kg x 100 = 40,000
    assert parchi_line_total(10, 20, 400, 100) == 40200.0


def test_line_total_handles_blank_fields():
    assert parchi_line_total(None, None, 100, 50) == 5000.0
    assert parchi_line_total(0, 0, 0, 0) == 0.0


def test_goods_is_weight_value_and_bardana_is_bag_money():
    # 10 bags x 20 + 5 bags x 20 = 300 bardana
    # 400 kg x 100 + 100 kg x 50 = 45,000 goods
    t = parchi_totals([_line(), _line(bags=5, kg=100, rate=50)], majduri=400)
    assert t["goods"] == 45000.0
    assert t["bardana"] == 300.0
    assert t["majduri"] == 400
    assert t["total"] == 45000.0 + 300.0 + 400
    assert t["bags"] == 15
    assert t["kg"] == 500


def test_total_equals_the_line_totals_plus_majduri():
    """The slip and the bill must agree: bardana is inside the lines already."""
    items = [_line(), _line(bags=5, kg=100, rate=50)]
    lines = sum(parchi_line_total(i["bags"], i["bag_rate"],
                                  i["quantity_kg"], i["rate"]) for i in items)
    assert parchi_totals(items, majduri=400)["total"] == lines + 400


def test_bardana_is_zero_without_bags():
    t = parchi_totals([_line(bags=0, bag_rate=0)], majduri=0)
    assert t["bardana"] == 0.0
    assert t["total"] == t["goods"]


def test_totals_of_an_empty_parchi_are_zero():
    t = parchi_totals([], majduri=0)
    assert t["goods"] == 0 and t["total"] == 0


# ── optional customer name ───────────────────────────────────────────


def test_blank_customer_falls_back_to_broker():
    assert resolve_customer_name("", "Ajay Barabanki") == "Ajay Barabanki"
    assert resolve_customer_name("   ", "Ajay Barabanki") == "Ajay Barabanki"
    assert resolve_customer_name(None, "Ajay Barabanki") == "Ajay Barabanki"


def test_given_customer_name_is_kept():
    assert resolve_customer_name("Ramesh Traders", "Ajay") == "Ramesh Traders"


def test_posting_uses_broker_name_when_customer_blank(db, broker, stocked):
    save_parchi(db, TODAY, broker, "", [_line()])
    post_day(db, TODAY)
    row = db.execute("SELECT customer_name FROM customer_transactions").fetchone()
    assert row["customer_name"] == "Ajay Barabanki"


# ── remembered rates ─────────────────────────────────────────────────


def test_last_rate_is_empty_for_an_unseen_good(db):
    assert last_rate_for_good(db, "Fadcha") == {}


def test_last_rate_returns_the_most_recent_entry(db, broker):
    save_parchi(db, date(2026, 11, 27), broker, "A",
                [_line(bag_rate=18, rate=95)])
    save_parchi(db, date(2026, 11, 28), broker, "B",
                [_line(bag_rate=20, rate=118)])
    assert last_rate_for_good(db, "Fadcha") == {"bag_rate": 20.0, "rate": 118.0}


def test_last_rate_is_per_good(db, broker):
    save_parchi(db, TODAY, broker, "A",
                [_line(goods="Fadcha", rate=100), _line(goods="Chura", rate=268)])
    assert last_rate_for_good(db, "Chura")["rate"] == 268.0
    assert last_rate_for_good(db, "Fadcha")["rate"] == 100.0


# ── the day sheet ────────────────────────────────────────────────────


def test_parchis_are_grouped_by_their_own_day(db, broker):
    save_parchi(db, TODAY, broker, "A", [_line()])
    save_parchi(db, TODAY, broker, "B", [_line()])
    save_parchi(db, date(2026, 11, 28), broker, "C", [_line()])
    assert len(day_parchis(db, TODAY)) == 2
    assert len(day_parchis(db, date(2026, 11, 28))) == 1


def test_a_new_parchi_starts_as_draft(db, broker):
    save_parchi(db, TODAY, broker, "A", [_line()])
    assert day_parchis(db, TODAY)[0]["status"] == STATUS_DRAFT


def test_day_summary_adds_up_every_parchi(db, broker):
    save_parchi(db, TODAY, broker, "A", [_line()], majduri=400)
    save_parchi(db, TODAY, broker, "B", [_line()], majduri=100)
    s = day_summary(day_parchis(db, TODAY))
    assert s["count"] == 2 and s["drafts"] == 2
    assert s["majduri"] == 500
    assert s["bardana"] == 400          # 2 x (10 bags x 20)
    assert s["total"] == s["goods"] + s["bardana"] + 500


def test_saving_a_parchi_without_lines_is_refused(db, broker):
    with pytest.raises(ValueError):
        save_parchi(db, TODAY, broker, "A", [])


# ── posting the day ──────────────────────────────────────────────────


def test_nothing_reaches_bills_or_stock_before_posting(db, broker, stocked):
    save_parchi(db, TODAY, broker, "Ramesh", [_line()])
    assert db.execute("SELECT COUNT(*) AS n FROM customer_transactions"
                      ).fetchone()["n"] == 0
    assert _shop_stock(db)["bags"] == 50


def test_posting_creates_one_bill_per_parchi(db, broker, stocked):
    save_parchi(db, TODAY, broker, "Ramesh", [_line()], majduri=400)
    save_parchi(db, TODAY, broker, "Shyam", [_line(bags=5, kg=100)])
    result = post_day(db, TODAY)
    assert result["posted"] == 2
    assert db.execute("SELECT COUNT(*) AS n FROM customer_transactions"
                      ).fetchone()["n"] == 2


def test_the_bill_total_carries_goods_bardana_and_majduri(db, broker, stocked):
    save_parchi(db, TODAY, broker, "Ramesh", [_line()], majduri=400)
    post_day(db, TODAY)
    total = db.execute("SELECT total_amount FROM customer_transactions"
                       ).fetchone()["total_amount"]
    # 400 kg x 100 goods + 10 bags x 20 bardana + 400 majduri
    assert total == 40000.0 + 200.0 + 400


def test_posting_deducts_stock_from_shop(db, broker, stocked):
    save_parchi(db, TODAY, broker, "Ramesh", [_line(bags=10, kg=400)])
    post_day(db, TODAY)
    row = _shop_stock(db)
    assert row["bags"] == 40
    assert row["quantity_kg"] == 600


def test_posting_marks_parchis_posted_and_links_the_bill(db, broker, stocked):
    save_parchi(db, TODAY, broker, "Ramesh", [_line()])
    post_day(db, TODAY)
    p = day_parchis(db, TODAY)[0]
    assert p["status"] == STATUS_POSTED
    assert p["transaction_id"] is not None
    assert p["posted_at"]


def test_posting_twice_does_not_duplicate_bills(db, broker, stocked):
    save_parchi(db, TODAY, broker, "Ramesh", [_line()])
    post_day(db, TODAY)
    second = post_day(db, TODAY)
    assert second["posted"] == 0
    assert db.execute("SELECT COUNT(*) AS n FROM customer_transactions"
                      ).fetchone()["n"] == 1


def test_posting_leaves_other_days_alone(db, broker, stocked):
    save_parchi(db, TODAY, broker, "Today", [_line()])
    save_parchi(db, date(2026, 11, 28), broker, "Yesterday", [_line()])
    post_day(db, TODAY)
    assert day_parchis(db, date(2026, 11, 28))[0]["status"] == STATUS_DRAFT


def test_posted_bill_carries_the_goods_lines(db, broker, stocked):
    save_parchi(db, TODAY, broker, "Ramesh",
                [_line(goods="Fadcha"), _line(goods="Fadcha", bags=2, kg=60)])
    post_day(db, TODAY)
    rows = db.execute("SELECT type_of_goods, bags, bag_rate, quantity, rate, "
                      "collection_point FROM transaction_items").fetchall()
    assert len(rows) == 2
    assert all(r["collection_point"] == PARCHI_STOCK_LOCATION for r in rows)
    assert rows[0]["bag_rate"] == 20


# ── short stock ──────────────────────────────────────────────────────


def test_stock_check_is_quiet_when_there_is_enough(db, broker, stocked):
    save_parchi(db, TODAY, broker, "Ramesh", [_line(bags=10, kg=400)])
    assert check_stock_for_day(db, TODAY) == []


def test_stock_check_reports_what_is_short(db, broker, stocked):
    save_parchi(db, TODAY, broker, "Ramesh", [_line(bags=10, kg=1500)])
    short = check_stock_for_day(db, TODAY)
    assert len(short) == 1
    assert short[0]["goods"] == "Fadcha"
    assert short[0]["needed_kg"] == 1500 and short[0]["have_kg"] == 1000


def test_stock_check_adds_up_the_whole_day(db, broker, stocked):
    save_parchi(db, TODAY, broker, "A", [_line(bags=30, kg=600)])
    save_parchi(db, TODAY, broker, "B", [_line(bags=30, kg=600)])
    short = check_stock_for_day(db, TODAY)
    assert short and short[0]["needed_bags"] == 60


def test_stock_check_flags_a_good_missing_from_the_register(db, broker):
    save_parchi(db, TODAY, broker, "A", [_line(goods="Unknown Good")])
    short = check_stock_for_day(db, TODAY)
    assert short and short[0]["missing"] is True


def test_stock_check_ignores_already_posted_parchis(db, broker, stocked):
    save_parchi(db, TODAY, broker, "A", [_line(bags=10, kg=400)])
    post_day(db, TODAY)
    assert check_stock_for_day(db, TODAY) == []


# ── editing after posting ────────────────────────────────────────────


def test_unposting_restores_stock_and_removes_the_bill(db, broker, stocked):
    save_parchi(db, TODAY, broker, "Ramesh", [_line(bags=10, kg=400)])
    post_day(db, TODAY)
    pid = day_parchis(db, TODAY)[0]["parchi_id"]

    unpost_parchi(db, pid)

    row = _shop_stock(db)
    assert row["bags"] == 50 and row["quantity_kg"] == 1000
    assert db.execute("SELECT COUNT(*) AS n FROM customer_transactions"
                      ).fetchone()["n"] == 0
    p = day_parchis(db, TODAY)[0]
    assert p["status"] == STATUS_DRAFT and p["transaction_id"] is None


def test_editing_a_posted_parchi_reverses_then_redrafts(db, broker, stocked):
    save_parchi(db, TODAY, broker, "Ramesh", [_line(bags=10, kg=400)])
    post_day(db, TODAY)
    pid = day_parchis(db, TODAY)[0]["parchi_id"]

    update_parchi(db, pid, broker, "Ramesh", [_line(bags=4, kg=100)],
                  majduri=50)

    p = day_parchis(db, TODAY)[0]
    assert p["status"] == STATUS_DRAFT
    assert db.execute("SELECT COUNT(*) AS n FROM customer_transactions"
                      ).fetchone()["n"] == 0
    row = _shop_stock(db)
    assert row["bags"] == 50 and row["quantity_kg"] == 1000
    assert len(p["items"]) == 1 and p["items"][0]["bags"] == 4

    post_day(db, TODAY)
    row = _shop_stock(db)
    assert row["bags"] == 46 and row["quantity_kg"] == 900


def test_editing_a_draft_does_not_touch_stock(db, broker, stocked):
    save_parchi(db, TODAY, broker, "Ramesh", [_line()])
    pid = day_parchis(db, TODAY)[0]["parchi_id"]
    update_parchi(db, pid, broker, "Ramesh", [_line(bags=1, kg=10)])
    assert _shop_stock(db)["bags"] == 50


def test_deleting_a_posted_parchi_undoes_everything(db, broker, stocked):
    save_parchi(db, TODAY, broker, "Ramesh", [_line(bags=10, kg=400)])
    post_day(db, TODAY)
    pid = day_parchis(db, TODAY)[0]["parchi_id"]

    delete_parchi(db, pid)

    assert day_parchis(db, TODAY) == []
    row = _shop_stock(db)
    assert row["bags"] == 50 and row["quantity_kg"] == 1000
    assert db.execute("SELECT COUNT(*) AS n FROM customer_transactions"
                      ).fetchone()["n"] == 0
    assert db.execute("SELECT COUNT(*) AS n FROM tol_parchi_items"
                      ).fetchone()["n"] == 0


# ── foreign keys enforced ────────────────────────────────────────────
#
# SQLite leaves foreign keys off by default, PostgreSQL always enforces them.
# That gap let a real bug ship: unpost deleted the bill while tol_parchi still
# pointed at it, which Neon rejected with
# "violates foreign key constraint tol_parchi_transaction_id_fkey".
# These tests turn enforcement on so the ordering is pinned.


@pytest.fixture
def strict_db(db):
    db.execute("PRAGMA foreign_keys = ON")
    yield db
    db.execute("PRAGMA foreign_keys = OFF")


def test_unposting_releases_the_bill_before_deleting_it(strict_db, broker, stocked):
    save_parchi(strict_db, TODAY, broker, "Ramesh", [_line()])
    post_day(strict_db, TODAY)
    pid = day_parchis(strict_db, TODAY)[0]["parchi_id"]

    unpost_parchi(strict_db, pid)

    assert day_parchis(strict_db, TODAY)[0]["transaction_id"] is None
    assert strict_db.execute("SELECT COUNT(*) AS n FROM customer_transactions"
                             ).fetchone()["n"] == 0


def test_editing_a_posted_parchi_survives_foreign_keys(strict_db, broker, stocked):
    save_parchi(strict_db, TODAY, broker, "Ramesh", [_line()])
    post_day(strict_db, TODAY)
    pid = day_parchis(strict_db, TODAY)[0]["parchi_id"]

    update_parchi(strict_db, pid, broker, "Ramesh", [_line(bags=4, kg=100)],
                  majduri=50)

    p = day_parchis(strict_db, TODAY)[0]
    assert p["status"] == STATUS_DRAFT and p["transaction_id"] is None


def test_deleting_a_posted_parchi_survives_foreign_keys(strict_db, broker, stocked):
    save_parchi(strict_db, TODAY, broker, "Ramesh", [_line()])
    post_day(strict_db, TODAY)
    pid = day_parchis(strict_db, TODAY)[0]["parchi_id"]

    delete_parchi(strict_db, pid)

    assert day_parchis(strict_db, TODAY) == []
    assert strict_db.execute("SELECT COUNT(*) AS n FROM customer_transactions"
                             ).fetchone()["n"] == 0


# ── follow-up markers ────────────────────────────────────────────────


def test_a_new_parchi_has_neither_marker_ticked(db, broker):
    save_parchi(db, TODAY, broker, "A", [_line()])
    p = day_parchis(db, TODAY)[0]
    assert not p["bill_made"]
    assert not p["goods_delivered"]


def test_markers_tick_and_untick(db, broker):
    save_parchi(db, TODAY, broker, "A", [_line()])
    pid = day_parchis(db, TODAY)[0]["parchi_id"]

    set_parchi_flag(db, pid, "bill_made", True)
    set_parchi_flag(db, pid, "goods_delivered", True)
    p = day_parchis(db, TODAY)[0]
    assert p["bill_made"] and p["goods_delivered"]

    set_parchi_flag(db, pid, "bill_made", False)
    p = day_parchis(db, TODAY)[0]
    assert not p["bill_made"]
    assert p["goods_delivered"]          # the other one is untouched


def test_an_unknown_marker_is_refused(db, broker):
    save_parchi(db, TODAY, broker, "A", [_line()])
    pid = day_parchis(db, TODAY)[0]["parchi_id"]
    with pytest.raises(ValueError):
        set_parchi_flag(db, pid, "paid_in_full", True)


def test_markers_do_not_change_the_money(db, broker):
    save_parchi(db, TODAY, broker, "A", [_line()], majduri=400)
    pid = day_parchis(db, TODAY)[0]["parchi_id"]
    before = day_parchis(db, TODAY)[0]["totals"]
    set_parchi_flag(db, pid, "bill_made", True)
    assert day_parchis(db, TODAY)[0]["totals"] == before


# ──────────────────────────────────────────────────────────────
#  Schema seeding (set-based, after the cold-start fix)
# ──────────────────────────────────────────────────────────────

def test_seeding_covers_every_good_and_location(db):
    """
    The per-row seeding loops became single set-based statements to cut a
    minute off a cold start. Every good must still end up with a level row
    at every location, and every category with an unidentified-stock row.
    """
    from utils.db import STOCK_LOCATIONS

    goods = db.execute("SELECT COUNT(*) AS n FROM stock_goods").fetchone()["n"]
    cats = db.execute("SELECT COUNT(*) AS n FROM stock_categories").fetchone()["n"]
    levels = db.execute("SELECT COUNT(*) AS n FROM stock_levels").fetchone()["n"]
    unid = db.execute("SELECT COUNT(*) AS n FROM unidentified_stock").fetchone()["n"]

    assert goods > 0 and cats > 0
    assert levels == goods * len(STOCK_LOCATIONS)
    assert unid == cats * len(STOCK_LOCATIONS)


def test_seeding_is_idempotent(db):
    """Running the seed twice must not double any row."""
    from utils.db import ensure_schema

    before = db.execute("SELECT COUNT(*) AS n FROM stock_levels").fetchone()["n"]
    ensure_schema(conn=db)
    after = db.execute("SELECT COUNT(*) AS n FROM stock_levels").fetchone()["n"]
    assert after == before


def test_seeding_reaches_a_good_added_later(db):
    """
    A good added through the Stock Register has no level rows of its own, so
    the next startup has to give it one per location. This is why seeding
    still runs on every start rather than being skipped with the DDL.
    """
    from utils.db import STOCK_LOCATIONS, ensure_schema

    cid = db.execute(
        "SELECT category_id FROM stock_categories LIMIT 1").fetchone()["category_id"]
    db.execute("INSERT INTO stock_goods (category_id, good_name) VALUES (?, ?)",
               (cid, "Test Nut Grade Z"))
    db.commit()
    gid = db.execute("SELECT good_id FROM stock_goods WHERE good_name = ?",
                     ("Test Nut Grade Z",)).fetchone()["good_id"]
    assert db.execute("SELECT COUNT(*) AS n FROM stock_levels WHERE good_id = ?",
                      (gid,)).fetchone()["n"] == 0

    ensure_schema(conn=db)

    rows = db.execute(
        "SELECT location FROM stock_levels WHERE good_id = ? ORDER BY location",
        (gid,)).fetchall()
    assert sorted(r["location"] for r in rows) == sorted(STOCK_LOCATIONS)


# ──────────────────────────────────────────────────────────────
#  Posted bills must reconcile
# ──────────────────────────────────────────────────────────────

def test_posted_bill_names_its_parchi_and_majduri(db, broker):
    """
    Majduri lands in the bill total but in none of the lines, so the bill has
    to say so somewhere or it cannot be reconciled by whoever reads it.
    """
    from utils.tol_parchi import post_day, save_parchi

    d = date(2026, 5, 4)
    pid = save_parchi(db, d, broker, "Ramesh",
                      [{"goods": "2nd Fadcha", "bags": 4, "bag_rate": 25,
                        "quantity_kg": 200, "rate": 100}],
                      majduri=750, notes="weighed at the shop")
    db.commit()

    post_day(db, d)
    db.commit()

    txn_id = db.execute("SELECT transaction_id FROM tol_parchi WHERE parchi_id = ?",
                        (pid,)).fetchone()["transaction_id"]
    row = db.execute(
        "SELECT total_amount, notes FROM customer_transactions "
        "WHERE transaction_id = ?", (txn_id,)).fetchone()

    assert f"Tol Parchi #{pid}" in row["notes"]
    assert "Majduri" in row["notes"] and "750" in row["notes"]
    assert "weighed at the shop" in row["notes"]

    lines = db.execute(
        "SELECT COALESCE(SUM(line_total), 0) AS s FROM transaction_items "
        "WHERE transaction_id = ?", (txn_id,)).fetchone()["s"]
    # 4 × 25 + 200 × 100 = 20,100 of lines, plus 750 majduri.
    assert round(lines, 2) == 20100.0
    assert round(row["total_amount"], 2) == 20850.0
    assert round(row["total_amount"] - lines, 2) == 750.0


def test_posted_bill_without_majduri_has_no_stray_charge(db, broker):
    """With no majduri the lines must add up to the total exactly."""
    from utils.tol_parchi import post_day, save_parchi

    d = date(2026, 5, 5)
    pid = save_parchi(db, d, broker, "",
                      [{"goods": "2nd Fadcha", "bags": 2, "bag_rate": 10,
                        "quantity_kg": 50, "rate": 80}])
    db.commit()
    post_day(db, d)
    db.commit()

    txn_id = db.execute("SELECT transaction_id FROM tol_parchi WHERE parchi_id = ?",
                        (pid,)).fetchone()["transaction_id"]
    row = db.execute("SELECT total_amount, notes FROM customer_transactions "
                     "WHERE transaction_id = ?", (txn_id,)).fetchone()
    lines = db.execute(
        "SELECT COALESCE(SUM(line_total), 0) AS s FROM transaction_items "
        "WHERE transaction_id = ?", (txn_id,)).fetchone()["s"]

    assert round(row["total_amount"], 2) == round(lines, 2) == 4020.0
    assert "Majduri" not in row["notes"]


# ──────────────────────────────────────────────────────────────
#  Notes survive the round trip
# ──────────────────────────────────────────────────────────────

def test_note_is_saved_and_read_back(db, broker):
    """A note written on a parchi has to come back off the database."""
    from utils.tol_parchi import day_parchis, save_parchi

    d = date(2026, 6, 1)
    pid = save_parchi(db, d, broker, "Ramesh",
                      [{"goods": "2nd Fadcha", "bags": 2, "bag_rate": 10,
                        "quantity_kg": 100, "rate": 50}],
                      majduri=0, notes="Ajay Golden")
    db.commit()

    row = db.execute("SELECT notes FROM tol_parchi WHERE parchi_id = ?",
                     (pid,)).fetchone()
    assert row["notes"] == "Ajay Golden"

    on_sheet = [p for p in day_parchis(db, d) if p["parchi_id"] == pid]
    assert on_sheet and on_sheet[0]["notes"] == "Ajay Golden"


def test_editing_without_a_note_does_not_wipe_one(db, broker):
    """
    Re-saving a parchi keeps whatever note was passed in. The day sheet reads
    the note back into the form before an edit, so an edit that leaves it
    alone must not blank it.
    """
    from utils.tol_parchi import day_parchis, save_parchi, update_parchi

    d = date(2026, 6, 2)
    items = [{"goods": "2nd Fadcha", "bags": 1, "bag_rate": 5,
              "quantity_kg": 40, "rate": 60}]
    pid = save_parchi(db, d, broker, "", items, majduri=0, notes="weighed late")
    db.commit()

    loaded = [p for p in day_parchis(db, d) if p["parchi_id"] == pid][0]
    # What the editor does: hand back the note it was given.
    update_parchi(db, pid, broker, loaded["customer_name"], items,
                  majduri=0, notes=loaded["notes"])
    db.commit()

    row = db.execute("SELECT notes FROM tol_parchi WHERE parchi_id = ?",
                     (pid,)).fetchone()
    assert row["notes"] == "weighed late"


def test_posted_bill_carries_the_parchi_note(db, broker):
    """The note follows the parchi onto the customer bill when the day posts."""
    from utils.tol_parchi import post_day, save_parchi

    d = date(2026, 6, 3)
    pid = save_parchi(db, d, broker, "Ramesh",
                      [{"goods": "2nd Fadcha", "bags": 1, "bag_rate": 5,
                        "quantity_kg": 10, "rate": 20}],
                      majduri=0, notes="cash on delivery")
    db.commit()
    post_day(db, d)
    db.commit()

    txn_id = db.execute("SELECT transaction_id FROM tol_parchi WHERE parchi_id = ?",
                        (pid,)).fetchone()["transaction_id"]
    notes = db.execute("SELECT notes FROM customer_transactions "
                       "WHERE transaction_id = ?", (txn_id,)).fetchone()["notes"]
    assert "cash on delivery" in notes
    assert f"Tol Parchi #{pid}" in notes
