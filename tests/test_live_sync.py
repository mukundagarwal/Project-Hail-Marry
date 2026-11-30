"""
The change marker behind live sync: it must move when the database is
written to, and hold still when it is not.
"""
from datetime import date

import pytest

from utils.live_sync import REFRESH_SECONDS, data_version
from utils.tol_parchi import post_day, save_parchi, set_parchi_flag

TODAY = date(2026, 11, 30)


@pytest.fixture
def broker(db):
    db.execute("INSERT INTO brokers (broker_name) VALUES ('Ajay Barabanki')")
    return db.execute("SELECT broker_id FROM brokers "
                      "WHERE broker_name='Ajay Barabanki'").fetchone()["broker_id"]


def _line():
    return {"goods": "Fadcha", "bags": 10, "bag_rate": 20,
            "quantity_kg": 400, "rate": 100}


def test_the_marker_holds_still_when_nothing_is_written(db):
    assert data_version(db) == data_version(db)


def test_a_new_parchi_moves_the_marker(db, broker):
    before = data_version(db)
    save_parchi(db, TODAY, broker, "Ramesh", [_line()])
    assert data_version(db) != before


def test_a_new_broker_moves_the_marker(db):
    before = data_version(db)
    db.execute("INSERT INTO brokers (broker_name) VALUES ('Someone New')")
    assert data_version(db) != before


def test_posting_a_day_moves_the_marker(db, broker):
    save_parchi(db, TODAY, broker, "Ramesh", [_line()])
    before = data_version(db)
    post_day(db, TODAY)
    assert data_version(db) != before


def test_deleting_moves_the_marker(db, broker):
    save_parchi(db, TODAY, broker, "Ramesh", [_line()])
    before = data_version(db)
    db.execute("DELETE FROM tol_parchi_items")
    assert data_version(db) != before


def test_the_marker_is_a_short_string(db):
    v = data_version(db)
    assert isinstance(v, str) and len(v) < 400


def test_the_poll_interval_is_what_was_asked_for():
    assert REFRESH_SECONDS == 10
