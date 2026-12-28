"""A column added by two threads or processes at the same moment (CI, 28 December 2026: a tap on Home failed with
"duplicate column name: cond_count" while another thread made the same table)."""
import sqlite3
from concurrent.futures import ThreadPoolExecutor
from threading import Barrier

import pytest

from src import notifications
from src.db import PipelineDatabase, add_column


class _Late:
    """A connection whose look at the columns is older than the other one's change."""
    def __init__(self, conn):
        self.conn = conn

    def execute(self, sql, *args):
        return [] if sql.startswith("PRAGMA table_info") else self.conn.execute(sql, *args)


def test_a_column_somebody_else_has_just_added_is_no_error():
    conn = sqlite3.connect(":memory:")
    conn.execute("CREATE TABLE t (a TEXT)")
    add_column(conn, "t", "b", "TEXT")
    add_column(_Late(conn), "t", "b", "TEXT")
    assert [r[1] for r in conn.execute("PRAGMA table_info(t)")] == ["a", "b"]


def test_any_other_error_is_still_an_error():
    conn = sqlite3.connect(":memory:")
    with pytest.raises(sqlite3.OperationalError):
        add_column(_Late(conn), "not_there", "b", "TEXT")


def test_the_items_table_made_by_many_threads_at_once(tmp_path, monkeypatch):
    db = PipelineDatabase(tmp_path / "x.db")
    monkeypatch.setattr(notifications, "_ready", set())
    with db._conn() as conn:
        conn.execute("DROP TABLE IF EXISTS notifications")
    meet = Barrier(6)

    def make(_):
        meet.wait()
        notifications.ensure(db)
    with ThreadPoolExecutor(6) as pool:
        list(pool.map(make, range(6)))
    with db._conn() as conn:
        assert {"cond_count", "matter"} <= {r[1] for r in conn.execute("PRAGMA table_info(notifications)")}
