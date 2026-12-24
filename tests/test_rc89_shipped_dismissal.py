"""rc89 (production, 22 and 23 Dec): the Needs-you notice "A release changed files this host keeps" was dismissed and
came back when the next daily run started, for the same two files of one photo pool. A dismissal now holds for each
file at the version the release ships: a new file, or a new version of a dismissed one, is still said."""
import json

import pytest
import test_r3_shipped_changed_notice as base
from test_r3_shipped_changed_notice import _photo, _write
from test_rc_notices_2026_12_07 import coordinator

import main
from src import config, host_state, notifications
from src.db import PipelineDatabase
from src.notifications import open_item

checkout = base.checkout   # the fixture
KEY = "shipped-changed"
POOL = "assets/pool_fixture/"


@pytest.fixture
def host(checkout, db, monkeypatch):
    """This host's own copies of a pool's record and storyboard, both changed by the release since."""
    monkeypatch.setattr(config, "TELEGRAM_CLEAN_CHAT", True, raising=False)   # production's chat: items, not messages
    monkeypatch.setattr(type(db), "topic_in_play", lambda self, topic: True)
    co, _, _ = coordinator(db, monkeypatch)

    class Host:
        def ship(self, name, version):
            value = {"images": [_photo(1), _photo(100 + version)]} if name == "credits.json" else {"v": version}
            _write(checkout / POOL / name, value)

        def keep(self, name):
            host_state.write_json(checkout / POOL / name, {"images": [_photo(1)], "v": "this host's"})

        def run(self):
            """A run's start; the open notice, or None."""
            main.warn_shipped_changes(co)
            return open_item(co.db, KEY)
    h = Host()
    for name in ("credits.json", "storyboard.json"):
        h.ship(name, 1)
        h.keep(name)
        h.ship(name, 2)
    h.co = co
    return h


def _dismiss(host):
    notifications.close(host.co.db, open_item(host.co.db, KEY)["id"], notifications.DISMISSED)


def test_a_dismissed_notice_stays_dismissed_over_runs_a_restart_and_a_release_that_changes_nothing(host):
    item = host.run()
    assert "credits.json" in item["body"] and "storyboard.json" in item["body"]
    _dismiss(host)
    assert host.run() is None and host.run() is None
    host.co.db = PipelineDatabase(host.co.db.db_path)      # a restarted daemon, or the next run's worker
    assert host.run() is None
    for name in ("credits.json", "storyboard.json"):      # a release checked out again with the same files
        host.ship(name, 2)
    assert host.run() is None
    assert len(host_state.shipped_changed()) == 2          # the log still names them


def test_a_new_shipped_version_of_a_dismissed_file_is_said_and_only_it(host):
    host.run()
    _dismiss(host)
    host.ship("credits.json", 3)
    item = host.run()
    assert "credits.json" in item["body"] and "storyboard.json" not in item["body"]
    _dismiss(host)
    assert host.run() is None


def test_a_new_file_is_said(host):
    host.run()
    _dismiss(host)
    host.ship("notes.json", 1)
    host.keep("notes.json")
    host.ship("notes.json", 2)
    item = host.run()
    assert "notes.json" in item["body"] and "credits.json" not in item["body"]


def test_a_version_shipped_after_the_notice_was_shown_is_not_covered_by_its_dismissal(host):
    host.run()
    host.ship("credits.json", 3)   # the release came between the notice and the Dismiss
    _dismiss(host)
    assert "credits.json" in host.run()["body"]


def test_an_undone_dismissal_counts_no_more(host):
    first = host.run()
    _dismiss(host)
    assert host.run() is None
    with host.co.db._conn() as conn:   # ↩️ Undo, or Notices > Restore
        conn.execute("UPDATE notifications SET state = 'open', closed_at = NULL WHERE id = ?", (first["id"],))
    item = host.run()
    assert item["id"] == first["id"] and "credits.json" in item["body"] and "storyboard.json" in item["body"]


def test_the_dismissal_outlives_its_row_and_an_open_notice_is_kept_up_to_date(host):
    host.run()
    assert host.run() is not None                            # not dismissed: still there, one item
    _dismiss(host)
    host.run()
    with host.co.db._conn() as conn:                         # Notices keeps a closed row for 90 days
        conn.execute("DELETE FROM notifications")
    assert host.run() is None


def test_a_notice_resolved_by_itself_is_no_dismissal(host, monkeypatch):
    host.run()
    monkeypatch.setattr(type(host.co.db), "topic_in_play", lambda self, topic: False)
    assert host.run() is None                                # its topic left play: answered, not dismissed
    monkeypatch.setattr(type(host.co.db), "topic_in_play", lambda self, topic: True)
    assert host.run() is not None


def test_an_unreadable_record_says_them_all(host):
    host.run()
    _dismiss(host)
    host.co.db.set_setting(host_state.SHIPPED_SAID, json.dumps({"named": 3, "item": "x"}))
    assert host.run() is not None
