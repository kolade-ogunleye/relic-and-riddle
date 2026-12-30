"""QF-154: an empty 🎬 Reviews is not a dead end. Development had an unapproved render and Reviews said only
"No reviews are waiting." The rule was right (nothing awaited a decision), but the screen pointed nowhere. Two
real cases: a run blocked at the release gate (failed, a Needs-you item, no approval record; never approvable
below the bar) and a finished dry run older than the two-day post-candidate window. Reviews now names both,
with a button each, and a dry run's History page keeps Post for real behind its confirmation."""

import html
import json
from datetime import UTC, datetime, timedelta

from src import config, control, notifications
from src.control import HISTORY_BUTTON, HOME, make_command_handler

EMPTY = "No reviews are waiting."


def _age(db, run_id, hours):
    stamp = (datetime.now(UTC) - timedelta(hours=hours)).isoformat()
    with db._conn() as conn:
        conn.execute("UPDATE runs SET created_at = ?, updated_at = ? WHERE run_id = ?", (stamp, stamp, run_id))


PASS = {"status": "pass", "dry_run": True, "checks": [{"name": "visual_checks", "status": "pass"}]}   # a passing gate


def _run(db, tmp_path, run_id, status, hours, n=0, **kw):
    topic = db.list_all_topics()[n % 3]["id"]
    db.create_run(run_id, topic)
    (tmp_path / run_id).mkdir(exist_ok=True)
    (tmp_path / run_id / "m.mp4").write_bytes(b"master")      # Post for real reads the master and its own report
    (tmp_path / run_id / "release_report.json").write_text(json.dumps(PASS), encoding="utf-8")
    db.update_run(run_id, status, master_video_path=str(tmp_path / run_id / "m.mp4"), **kw)
    _age(db, run_id, hours)
    return run_id


def _blocked(db, tmp_path, run_id="run_gate", hours=3, n=0):
    _run(db, tmp_path, run_id, "failed", hours, n, error="Release blocked: visual_checks")
    (tmp_path / run_id / "release_report.json").write_text(json.dumps({"checks": [
        {"name": "visual_checks", "status": "fail",
         "detail": [{"issue": "beat 2: caption clipped at the edge", "severity": "major"}]}]}), encoding="utf-8")
    return run_id


def _old_dry(db, tmp_path, run_id, hours=72, n=0):
    return _run(db, tmp_path, run_id, "simulated", hours, n)


def _callbacks(buttons):
    return [b["callback_data"] for row in buttons for b in row]


def _named(db, run_id, icon="🚀"):
    """The pointer's label: the episode and the day of its label (rc104; it was "Newest dry run")."""
    from src.local_time import local
    return f"{icon} {db.run_name_within(run_id, 17)} · {local(db.get_run(run_id)['created_at']).strftime('%d %b')}"


def _handler(db, tmp_path, monkeypatch):
    monkeypatch.setattr(config, "OUTPUT_DIR", tmp_path)
    return make_command_handler(db, lambda: None, lambda: "")


def test_nothing_related_keeps_the_plain_empty_screen(db, tmp_path, monkeypatch):
    h = _handler(db, tmp_path, monkeypatch)
    assert h("creviews", "") == (EMPTY, [[HISTORY_BUTTON], [HOME]])
    # unrelated runs add nothing: an old failure outside the window, a failure before any video, a rejection
    _blocked(db, tmp_path, "run_old_fail", hours=72)
    db.create_run("run_early", db.list_all_topics()[1]["id"])
    db.update_run("run_early", "failed", error="script")
    _run(db, tmp_path, "run_rej", "rejected", 2)
    assert h("creviews", "") == (EMPTY, [[HISTORY_BUTTON], [HOME]])


def test_a_run_blocked_at_the_release_gate_is_pointed_to_with_its_details_and_no_approve(db, tmp_path, monkeypatch):
    h = _handler(db, tmp_path, monkeypatch)
    _blocked(db, tmp_path, "run_g1", hours=5)
    _blocked(db, tmp_path, "run_g2", hours=2, n=1)
    text, buttons = h("creviews", "")
    lines = text.split("\n")
    assert lines[0] == EMPTY
    # no open Needs-you item for either (handled, or never posted): the line does not send you to an empty panel
    assert "⛔ 2 blocked at the release gate · their Details say why" in lines
    labels = [ln for ln in lines if ln.startswith("  • ")]
    assert labels == [f"  • {html.escape(db.run_label(r))}" for r in ("run_g2", "run_g1")]
    assert "finished dry run" not in text
    assert buttons == [[{"text": "⛔ Newest blocked run", "callback_data": f"chist:{db.run_key('run_g2')}"}],
                       [HISTORY_BUTTON], [HOME]]
    notifications.post(db, notifications.NEEDS, "fail:run_g1", "Test run failed", run="run_g1")
    assert "⛔ 2 blocked at the release gate · see 🔔 Needs you" in h("creviews", "")[0].split("\n")
    item = notifications.open_item(db, "fail:run_g1")
    notifications.close(db, item["id"])                                        # handled: the pointer stops saying so
    assert "⛔ 2 blocked at the release gate · their Details say why" in h("creviews", "")[0].split("\n")
    # its Details say why and offer no way to approve or post it (below the bar stays below the bar)
    details, dbuttons = h("chist", db.run_key("run_g2"))
    assert "Why it was blocked" in details
    posting_actions = ("approve", "postreal", "promote", "postnow", "simpub")
    assert not [cb for cb in _callbacks(dbuttons) if cb.split(":")[0] in posting_actions]
    assert not [cb for cb in _callbacks(buttons) if cb.split(":")[0] in posting_actions]


def test_a_failure_after_rendering_that_the_gate_did_not_hold_is_named_as_such(db, tmp_path, monkeypatch):
    h = _handler(db, tmp_path, monkeypatch)
    _run(db, tmp_path, "run_crash", "failed", 1, error="encoder crashed")
    text, buttons = h("creviews", "")
    assert "⛔ 1 stopped after rendering · their Details say why" in text.split("\n")
    assert buttons[0] == [{"text": "⛔ Newest stopped run", "callback_data": f"chist:{db.run_key('run_crash')}"}]
    _blocked(db, tmp_path, "run_gate", hours=4, n=1)
    text, _ = h("creviews", "")
    assert "⛔ 2 stopped after rendering (1 at the release gate) · their Details say why" in text.split("\n")


def test_old_dry_runs_are_pointed_to_history(db, tmp_path, monkeypatch):
    h = _handler(db, tmp_path, monkeypatch)
    _old_dry(db, tmp_path, "run_d1", hours=100)
    _old_dry(db, tmp_path, "run_d2", hours=60, n=1)
    text, buttons = h("creviews", "")
    lines = text.split("\n")
    assert lines[0] == EMPTY and "2 finished dry runs · in 📚 History" in lines and "⛔" not in text
    labels = [ln for ln in lines if ln.startswith("  • ")]
    assert labels == [f"  • {html.escape(db.run_label(r))}" for r in ("run_d2", "run_d1")]   # newest first
    assert buttons == [[{"text": _named(db, "run_d2"), "callback_data": f"chist:{db.run_key('run_d2')}"}],
                       [HISTORY_BUTTON], [HOME]]
    # one inside the window is a post candidate, as before; the old ones trail the candidate list (review S3)
    _old_dry(db, tmp_path, "run_new", hours=3, n=2)
    text, more = h("creviews", "")
    assert "Post candidates" in text and html.escape(db.run_label("run_new")) in text.split("\n")[2]
    assert "2 finished dry runs · in 📚 History" in text.split("\n")
    assert f"chist:{db.run_key('run_d2')}" in _callbacks(more)


def test_both_pointers_together(db, tmp_path, monkeypatch):
    h = _handler(db, tmp_path, monkeypatch)
    _old_dry(db, tmp_path, "run_d1")
    _blocked(db, tmp_path, "run_g", hours=1, n=1)
    text, buttons = h("creviews", "")
    lines = text.split("\n")
    blocked = lines.index("⛔ 1 blocked at the release gate · their Details say why")
    assert blocked < lines.index("1 finished dry run · in 📚 History")
    assert _callbacks(buttons) == [
        f"chist:{db.run_key('run_g')}", f"chist:{db.run_key('run_d1')}", "chistory:", HOME["callback_data"]]
    assert all(len(b["text"]) <= 28 and len(b["callback_data"].encode()) <= 64 for row in buttons for b in row)


def test_the_dry_run_list_is_capped_at_three_then_and_n_more(db, tmp_path, monkeypatch):
    h = _handler(db, tmp_path, monkeypatch)
    for i in range(6):
        _old_dry(db, tmp_path, f"run_d{i}", hours=50 + i, n=i)
    text, buttons = h("creviews", "")
    lines = text.split("\n")
    assert "6 finished dry runs · in 📚 History" in lines
    labels = [ln for ln in lines if ln.startswith("  • ")]
    assert labels[:3] == [f"  • {html.escape(db.run_label(f'run_d{i}'))}" for i in range(3)]
    assert labels[3:] == ["  • and 3 more"]
    assert _callbacks(buttons)[0] == f"chist:{db.run_key('run_d0')}"


def test_history_offers_post_for_real_with_its_confirmation_for_an_old_dry_run(db, tmp_path, monkeypatch):
    monkeypatch.setattr("src.publisher.UploadPostPublisher.configured", lambda self: True)   # QF-162: an account
    h = _handler(db, tmp_path, monkeypatch)
    run_id = _old_dry(db, tmp_path, "run_old", hours=80)
    key = db.run_key(run_id)
    history, hbuttons = h("chistory", "")                     # listed in History, a number to its page
    assert f"chist:{key}" in _callbacks(hbuttons)
    text, buttons = h("chist", key)
    assert "Post for real" in text
    assert buttons == [[{"text": "🚀 Post for real", "callback_data": f"postreal:{key}"}], [HOME]]
    # the button asks first: Yes, post it is a second tap; nothing is posted by the first one
    confirm, cbuttons = h("postreal", key)
    assert "Post this for real?" in confirm and cbuttons[0][0]["callback_data"].startswith(f"promote:{key}:")
    # an approved or published run's page has no Post for real (only a finished dry run is posted this way)
    _run(db, tmp_path, "run_pub", "published", 80, n=1)
    _, pbuttons = h("chist", db.run_key("run_pub"))
    assert pbuttons == [[HOME]]


def test_a_dry_run_rerendered_in_place_is_a_candidate_and_none_is_in_neither_list(db, tmp_path, monkeypatch):
    """Review S2-2: run_A was created 72 h ago and finished 1 h ago (re-rendered in place); run_B was created and
    finished 60 h ago, after run_A's creation. Stopping at run_B hid run_A from both lists."""
    h = _handler(db, tmp_path, monkeypatch)
    _run(db, tmp_path, "run_A", "simulated", 72)
    _old_dry(db, tmp_path, "run_B", hours=60, n=1)
    fresh = (datetime.now(UTC) - timedelta(hours=1)).isoformat()
    with db._conn() as conn:
        conn.execute("UPDATE runs SET updated_at = ? WHERE run_id = 'run_A'", (fresh,))
    assert [r["run_id"] for r in control.post_candidates(db)] == ["run_A"]
    text, buttons = h("creviews", "")
    # its label, "created → finished" with one zone label at the end (rc84 item 1)
    assert "Post candidates" in text and html.escape(db.run_label("run_A")).rsplit(" ", 1)[0] in text.split("\n")[2]
    assert "1 finished dry run · in 📚 History" in text.split("\n")
    assert _callbacks(buttons)[:2] == [f"postreal:{db.run_key('run_A')}", f"chist:{db.run_key('run_B')}"]


def test_a_fourth_candidate_trails_the_list_as_an_earlier_dry_run(db, tmp_path, monkeypatch):
    h = _handler(db, tmp_path, monkeypatch)
    for i in range(4):
        _old_dry(db, tmp_path, f"run_c{i}", hours=2 + i, n=i)
    text, buttons = h("creviews", "")
    lines = text.split("\n")
    assert [ln for ln in lines if ln[:2] in ("1.", "2.", "3.", "4.")] == [
        f"{n}. {html.escape(db.run_label(f'run_c{n - 1}'))}" for n in (1, 2, 3)]          # the cap of three stays
    assert "1 finished dry run · in 📚 History" in lines and f"  • {html.escape(db.run_label('run_c3'))}" in lines
    assert f"chist:{db.run_key('run_c3')}" in _callbacks(buttons)


def test_history_offers_no_post_for_real_where_its_release_gate_line_failed(db, tmp_path, monkeypatch):
    h = _handler(db, tmp_path, monkeypatch)
    run_id = _old_dry(db, tmp_path, "run_held", hours=80)
    (tmp_path / run_id / "release_report.json").write_text(json.dumps({"checks": [
        {"name": "visual_checks", "status": "fail",
         "detail": [{"issue": "beat 2: caption clipped at the edge", "severity": "major"}]}]}), encoding="utf-8")
    text, buttons = h("chist", db.run_key(run_id))
    assert "• release gate: " in text and "release gate: passed" not in text
    assert "Post for real" not in text and buttons == [[HOME]]


def test_the_blocked_list_is_capped_at_three_then_and_n_more(db, tmp_path, monkeypatch):
    h = _handler(db, tmp_path, monkeypatch)
    for i in range(5):
        _blocked(db, tmp_path, f"run_g{i}", hours=1 + i, n=i)
    lines = h("creviews", "")[0].split("\n")
    assert "⛔ 5 blocked at the release gate · their Details say why" in lines
    assert [ln for ln in lines if ln.startswith("  • ")] == [
        f"  • {html.escape(db.run_label(f'run_g{i}'))}" for i in range(3)] + ["  • and 2 more"]


def test_the_pointers_trail_a_non_empty_reviews_list(db, tmp_path, monkeypatch):
    h = _handler(db, tmp_path, monkeypatch)
    _blocked(db, tmp_path, "run_g", hours=2)
    _old_dry(db, tmp_path, "run_new", hours=3, n=1)                       # a post candidate
    text, buttons = h("creviews", "")
    lines = text.split("\n")
    assert "Post candidates" in text and "⛔ 1 blocked at the release gate · their Details say why" in lines
    assert _callbacks(buttons) == [f"postreal:{db.run_key('run_new')}", f"chist:{db.run_key('run_g')}", "chistory:",
                                   HOME["callback_data"]]
    # a review waiting: its list, then the same lines; the candidate it does not list is named under History, and
    # no button under the reviews opens a run whose page offers Post for real (rc104): 📚 Review history keeps it
    _run(db, tmp_path, "run_wait", "pending_approval", 1, n=2)
    db.record_approval("run_wait", db.get_run("run_wait")["topic_id"])
    text, buttons = h("creviews", "")
    lines = text.split("\n")
    assert lines[0].startswith("🎬 <b>Reviews waiting</b> · 1")
    assert "⛔ 1 blocked at the release gate · their Details say why" in lines
    assert "1 finished dry run · in 📚 History" in lines
    assert _callbacks(buttons) == [f"rvshow:{db.run_key('run_wait')}", f"chist:{db.run_key('run_g')}",
                                   "chistory:", HOME["callback_data"]]
    assert not [cb for cb in _callbacks(buttons) if cb.split(":")[0] in ("approve", "promote", "postnow", "simpub")]
