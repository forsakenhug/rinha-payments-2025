"""A shared, durable SQLite ledger for two API processes on one host."""

from contextlib import contextmanager
from decimal import Decimal
import sqlite3
from time import time
from uuid import uuid4

from domain import Payment, money, parse_time


class Busy(Exception):
    pass


class Conflict(Exception):
    pass


class Ledger:
    def __init__(self, path):
        self.path = path
        with self.connection() as db:
            db.execute("PRAGMA journal_mode=WAL")
            db.executescript("""
                CREATE TABLE IF NOT EXISTS payments (
                    key TEXT PRIMARY KEY, cents INTEGER NOT NULL,
                    requested_at TEXT NOT NULL, instant INTEGER NOT NULL,
                    route TEXT NOT NULL, complete INTEGER NOT NULL DEFAULT 0,
                    owner TEXT, lease_until REAL NOT NULL
                );
                CREATE INDEX IF NOT EXISTS summary_by_time
                    ON payments(instant, route, cents) WHERE complete = 1;
            """)

    @contextmanager
    def connection(self):
        db = sqlite3.connect(self.path, timeout=5, isolation_level=None)
        db.row_factory = sqlite3.Row
        try:
            yield db
        finally:
            db.close()

    def claim(self, payment):
        """Return original payment, reserved route and ownership token.

        First attempts are cheaper default. Replayed ambiguous requests may
        only call their previously reserved processor.
        """
        owner = uuid4().hex
        now = time()
        with self.connection() as db:
            db.execute("BEGIN IMMEDIATE")
            row = db.execute("SELECT * FROM payments WHERE key=?", (payment.key,)).fetchone()
            if row is None:
                db.execute("INSERT INTO payments VALUES (?,?,?,?, 'default', 0, ?,?)",
                           (payment.key, payment.cents, payment.requested_at,
                            parse_time(payment.requested_at), owner, now + 30))
                db.commit()
                return payment, "default", owner, True
            if row["cents"] != payment.cents:
                raise Conflict
            if row["complete"]:
                return payment, row["route"], None, False
            if row["lease_until"] > now:
                raise Busy
            route = row["route"]
            fresh = route == "new"
            if fresh:
                route = "default"
            db.execute("UPDATE payments SET owner=?, lease_until=?, route=? WHERE key=?",
                       (owner, now + 30, route, payment.key))
            db.commit()
            return Payment(payment.key, payment.cents, row["requested_at"]), route, owner, fresh

    def update(self, key, old_owner, route, *, release=False, complete=False):
        with self.connection() as db:
            cur = db.execute(
                "UPDATE payments SET route=?, complete=?, owner=?, lease_until=? WHERE key=? AND owner=?",
                (route, int(complete), None if release else old_owner,
                 0 if release else time() + 30, key, old_owner))
            if cur.rowcount != 1:
                raise Busy

    def summary(self, start=None, end=None):
        statement = "SELECT route, COUNT(*) AS qty, SUM(cents) AS amount FROM payments WHERE complete=1"
        params = []
        for limit, op in ((start, ">="), (end, "<=")):
            if limit is not None:
                statement += f" AND instant {op} ?"
                params.append(limit)
        values = {route: {"totalRequests": 0, "totalAmount": Decimal("0.00")} for route in ("default", "fallback")}
        with self.connection() as db:
            for row in db.execute(statement + " GROUP BY route", params):
                values[row["route"]] = {"totalRequests": row["qty"], "totalAmount": Decimal(money(row["amount"]))}
        return values
