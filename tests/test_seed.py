from __future__ import annotations

import sqlite3

from querypilot.data.seed_db import create_database


def test_database_is_deterministic(tmp_path):
    a = create_database(tmp_path / "a.db")
    b = create_database(tmp_path / "b.db")
    query = "SELECT COUNT(*), SUM(quantity * unit_price) FROM order_items"
    with sqlite3.connect(a) as ca, sqlite3.connect(b) as cb:
        assert ca.execute(query).fetchone() == cb.execute(query).fetchone()


def test_no_orders_before_signup(db_path):
    with sqlite3.connect(db_path) as conn:
        bad = conn.execute(
            "SELECT COUNT(*) FROM orders o JOIN customers c USING (customer_id) "
            "WHERE o.order_date < c.signup_date"
        ).fetchone()[0]
    assert bad == 0
