"""rc103: why videos were lost (src/lost_videos.py), on /digest and in one silent message after a release. Real
database, invented episodes; no network, no model."""
import json
from datetime import UTC, datetime, timedelta

import pytest
import test_daemon_wiring as wiring

import main
from src import config, improve, lost_videos, message_table
from src.db import PipelineDatabase

daemon_env = wiring.daemon_env   # its fixture
START = datetime(2026, 11, 2, 20, tzinfo=UTC)
CHECKED = "RuntimeError: Script rejected by guardrail: REJECTED by fact checker: 1 untraceable claim(s): '9 feet'"
NO_PHOTO = "MissingAssetsError: Only 3 of the 9 approved photos of 'x' are strong enough for the video (need 5)"


@pytest.fixture
def db(tmp_path):
    base = PipelineDatabase(tmp_path / "p.db")
    base.made = 0
    with base._conn() as conn:
        conn.executemany("INSERT INTO topics (id, title) VALUES (?, ?)",
                         [("tower", "The Leaning <Tower>"), ("bridge", "The Old Bridge")])
    return base


def ended(db, status, decision=None, reason=None, text="", error=None, by="telegram:1", kind="reel", topic="tower"):
    """One more run, an hour after the one before, as it stands in the database."""
    db.made += 1
    run, at = f"run_{topic}_{db.made:03d}", (START + timedelta(hours=db.made)).isoformat()
    with db._conn() as conn:
        conn.execute("INSERT INTO runs (run_id, topic_id, status, error, content_format, created_at, updated_at) "
                     "VALUES (?,?,?,?,?,?,?)", (run, topic, status, error, kind, at, at))
        if decision:
            conn.execute("INSERT INTO approvals (run_id, topic_id, decision, decided_by, decision_timestamp, "
                         "created_at) VALUES (?,?,?,?,?,?)",
                         (run, topic, decision, by, None if decision == "pending" else at, at))
    if reason is not None:
        db.set_setting(f"decision_reason:{run}", json.dumps({"reason": reason, "text": text, "decision": decision}))
    return run


def approved(db, n):
    for _ in range(n):
        ended(db, "published", "approved")


def lost(db, n, reason="pictures"):
    for _ in range(n):
        ended(db, "regenerate", "regenerate", reason)


def only(db):
    found = lost_videos.attempts(db)
    assert len(found) == 1
    return found[0]


# ---------------------------------------------------------------- what an attempt is
@pytest.mark.parametrize("row", [
    {"status": "producing"}, {"status": "waiting_research"}, {"status": "pending_approval", "decision": "pending"},
    {"status": "cancelled"}, {"status": "timeout", "decision": "timeout", "by": "system"},
    {"status": "rejected", "decision": "rejected", "by": "system"},
    {"status": "simulated", "decision": "approved", "by": "auto-approve-flag"},
    {"status": "failed", "error": "Blocked at the release gate, not approved (auto-approve flag): visual_checks: x"},
    {"status": "failed", "error": "ValueError: Deep-dive fact verification failed", "kind": "deep_dive"},
])
def test_what_nobody_judged_is_no_attempt(db, row):
    ended(db, **row)
    assert lost_videos.attempts(db) == []


@pytest.mark.parametrize("row, is_lost", [
    ({"status": "published", "decision": "approved"}, False), ({"status": "scheduled", "decision": "approved"}, False),
    ({"status": "simulated", "decision": "approved"}, False),
    ({"status": "failed", "decision": "approved", "error": "the upload failed"}, False),   # approved all the same
    ({"status": "failed", "decision": "approved", "error": "Approved, then refused: Release blocked: visual_checks: x"},
     True),
    ({"status": "regenerate", "decision": "approved"}, True),    # its booking was replaced by a new version
    ({"status": "regenerate", "decision": "regenerate"}, True), ({"status": "rejected", "decision": "rejected"}, True),
    ({"status": "failed", "error": "x"}, True),
])
def test_approved_or_lost(db, row, is_lost):
    ended(db, **row)
    assert only(db)["lost"] is is_lost


def test_a_repaired_run_counts_once_as_it_ended_last(db):
    run = ended(db, "failed", error=NO_PHOTO)
    assert only(db)["lost"]
    db.update_run(run, "producing")
    assert lost_videos.attempts(db) == []
    db.update_run(run, "scheduled")
    assert not only(db)["lost"]


# ---------------------------------------------------------------- its one cause
@pytest.mark.parametrize("reason, text, error, cause, read", [
    ("pictures", "The ending is empty.", "", "pictures", "tapped"),     # the tapped reason is never overruled
    ("hook", "Another photo first.", "", "story", "tapped"), ("cover", "", "", "story", "tapped"),
    ("facts", "", "", "facts", "tapped"), ("voice", "", "", "other", "tapped"),
    ("other", "Everything is good. Only the number card had too little contrast.", "", "pictures", "words"),
    ("other", "Keep the photos. The ending says nothing.", "", "story", "words"),
    ("other", "Open with the question. First picture: the old map.", "", "story", "words"),
    ("other", "Same pictures in the same order, without blurring.", "", "pictures", "words"),
    ("other", "Never say it is the tallest: that is only true of its door.", "", "facts", "words"),
    ("other", "The year is wrong. Also a new title.", "", "facts", "words"),
    ("other", "The music is too loud over the ending.", "", "other", "words"),
    ("other", "I do not like it", "", "other", "words"),
    ("other", "Blocked at its posting slot: Release blocked: visual_checks: a cover word is cut", "", "pictures",
     "stopped"),
    ("other", "", "", "other", ""), ("", "", "", "other", ""),
    ("", "", NO_PHOTO, "pictures", "stopped"), ("", "", CHECKED, "facts", "stopped"),
    ("", "", "ScriptUnavailableError: The script writer (free) made 3 attempts for 'x' and each failed its checks "
     "(last: Narration does not end with terminal punctuation.", "story", "stopped"),
    ("", "", "ScriptUnavailableError: The script writer (free) made 3 attempts for 'x' and each failed its checks "
     "(last: 1 untraced number", "facts", "stopped"),
    ("", "", "ScriptUnavailableError: No script source for topic 'x'", "other", "stopped"),
    ("", "", "RuntimeError: Voiceover is 39.4s; too short for the 42s minimum.", "story", "stopped"),
    ("", "", "FreeQuotaUnavailable: The free quota is used up for now", "other", "stopped"),
    ("", "", "Interrupted: the process making it ended before it finished.", "other", "stopped"),
])
def test_one_cause_by_a_fixed_rule(reason, text, error, cause, read):
    assert lost_videos.cause_of(reason, text, error) == (cause, read)


def test_a_reason_on_record_that_cannot_be_read_is_none(db):
    run = ended(db, "rejected", "rejected")
    for broken in ("{", "[]", '"x"', '{"reason": null, "text": null}'):
        db.set_setting(f"decision_reason:{run}", broken)
        assert (only(db)["cause"], only(db)["read"]) == ("other", "")


# ---------------------------------------------------------------- better, worse, or chance
def test_fisher_is_the_exact_two_sided_test():
    assert lost_videos.fisher(3, 4, 1, 4) == pytest.approx(0.485714, abs=1e-6)     # the lady tasting tea
    assert lost_videos.fisher(6, 20, 14, 20) == pytest.approx(0.02564, abs=1e-4)
    assert lost_videos.fisher(0, 20, 0, 20) == 1


@pytest.mark.parametrize("before, now, said", [
    (14, 6, "better, by more than chance"), (6, 14, "worse, by more than chance"),
    (13, 7, "no clear change"), (10, 14, "no clear change"), (10, 10, "no clear change")])
def test_better_or_worse_only_beyond_chance(db, before, now, said):
    for n in (before, now):
        lost(db, n)
        approved(db, 20 - n)
    assert (f"{now} of the last 20 were lost (sent back or stopped), {before} of the 20 before: {said}."
            in lost_videos.block(db).split("\n")[1])


# ---------------------------------------------------------------- the text
def test_six_lines_with_one_example_each_and_the_days_in_the_operators_time(db):
    approved(db, 34)
    lost(db, 1, "facts")
    ended(db, "failed", error=NO_PHOTO, topic="bridge")
    lost(db, 1)
    lost(db, 1, "hook")
    ended(db, "rejected", "rejected")
    ended(db, "regenerate", "regenerate", "sound", topic="bridge")
    text = lost_videos.block(db)
    assert text == ("<b>Lost videos</b> · 3 Nov to 4 Nov\n"
                    "6 of the last 20 were lost (sent back or stopped), 0 of the 20 before: worse, "
                    "by more than chance.\n"
                    "🖼 Pictures: 2, such as Leaning &lt;Tower&gt;\n"
                    "📖 Story: 1, such as Leaning &lt;Tower&gt;\n"
                    "🔎 Facts: 1, such as Leaning &lt;Tower&gt;\n"
                    "❔ Other: 2, such as Old Bridge (1 with no reason on record)")


def test_too_few_videos_say_so(db):
    assert "Not enough videos yet" in lost_videos.block(db)
    lost(db, 2)
    approved(db, 5)
    assert "2 of the last 7 were lost (sent back or stopped). Not enough videos yet to compare: 7 of 40." in (
        lost_videos.block(db))
    approved(db, 32)
    assert "39 of 40" in lost_videos.block(db)
    approved(db, 1)
    assert "no clear change" in lost_videos.block(db)


def test_the_digest_has_the_same_block_and_nothing_to_tap(db):
    before = improve.digest_page(db)[1]
    lost(db, 20)
    approved(db, 20)
    text, rows = improve.digest_page(db)
    assert lost_videos.block(db) in text and rows == before


# ---------------------------------------------------------------- the message after a release
class Chat:
    def __init__(self):
        self.said = []

    def notify(self, text, **kw):
        self.said.append((text, kw))
        return True


def _receipt(tmp_path, monkeypatch, outcome="deployed", tag="v2"):
    path = tmp_path / "release.json"
    path.write_text(json.dumps({"tag": tag, "outcome": outcome, "at": tag, "previous": "v1", "running": "v2"}), "utf-8")
    monkeypatch.setenv(main.RELEASE_RECEIPT_ENV, str(path))


def test_one_silent_message_after_a_release(db, tmp_path, monkeypatch):
    monkeypatch.setattr(config, "TELEGRAM_CLEAN_CHAT", True)
    chat = Chat()
    lost(db, 20)
    approved(db, 20)
    assert not lost_videos.tend(db, chat.notify)       # no release
    _receipt(tmp_path, monkeypatch, "rejected")
    main.announce_release(db, Chat())
    assert not lost_videos.tend(db, chat.notify)       # refused, not installed
    _receipt(tmp_path, monkeypatch)
    main.announce_release(db, Chat(), startup=True)
    assert lost_videos.tend(db, chat.notify) and not lost_videos.tend(db, chat.notify)
    (text, kw), = chat.said
    assert text == lost_videos.block(db)
    assert kw["silent"] and kw["replace"] and kw["group"] == "info" and not kw.get("actions") and not kw.get("buttons")
    assert message_table.find(kw["key"]).where == message_table.WAITS


def test_the_next_one_waits_for_enough_new_videos(db):
    chat = Chat()
    approved(db, 39)
    lost_videos.released(db, "v2")
    assert not lost_videos.tend(db, chat.notify)       # 39: nothing to compare with yet
    approved(db, 1)
    assert lost_videos.tend(db, chat.notify)
    lost_videos.released(db, "v3")
    approved(db, 9)
    assert not lost_videos.tend(db, chat.notify)
    lost_videos.released(db, "v4")                     # a newer release does not start the wait again
    approved(db, 1)
    assert lost_videos.tend(db, chat.notify) and len(chat.said) == 2


def test_a_message_that_could_not_be_sent_is_tried_again(db):
    approved(db, 40)
    lost_videos.released(db, "v2")

    def broken(text, **kw):
        raise OSError("locked")
    with pytest.raises(OSError):
        lost_videos.tend(db, broken)
    assert lost_videos.tend(db, Chat().notify)


def test_the_daemon_looks_every_five_minutes(daemon_env, monkeypatch):
    looked = []
    monkeypatch.setattr(main, "announce_release", lambda *a, **k: None)
    monkeypatch.setattr(lost_videos, "tend", lambda db, notify: looked.append(notify))
    main.main(["daemon", "--time", "07:00", "--dry-run"])
    (poll,) = [f for f, t, k in wiring.FakeScheduler.instances[-1].jobs if t == "interval" and k.get("minutes") == 5]
    poll()
    assert len(looked) == 1
