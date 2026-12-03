"""QF-154: an empty 🎬 Reviews is not a dead end. Development had an unapproved render and Reviews said only
"No reviews are waiting." The rule was right (nothing awaited a decision), but the screen pointed nowhere. Two
real cases: a run blocked at the release gate (failed, a Needs-you item, no approval record; never approvable
below the bar) and a finished dry run older than the two-day post-candidate window. Reviews now names both,
with a button each, and a dry run's History page keeps Post for real behind its confirmation."""

import html
import json
from datetime import datetime, timedelta, timezone

from src import config, control
from src.control import HISTORY_BUTTON, HOME, make_command_handler

EMPTY = "No reviews are waiting."


def _age(db, run_id, hours):
    stamp = (datetime.now(timezone.utc) - timedelta(hours=hours)).isoformat()
    with db._conn() as conn:
        conn.execute("UPDATE runs SET created_at = ?, updated_at = ? WHERE run_id = ?", (stamp, stamp, run_id))


def _run(db, tmp_path, run_id, status, hours, n=0, **kw):
    topic = db.list_all_topics()[n % 3]["id"]
    db.create_run(run_id, topic)
    (tmp_path / run_id).mkdir(exist_ok=True)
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
    assert "⛔ 2 blocked at the release gate · see 🔔 Needs you" in lines
    newest = html.escape(db.run_label("run_g2"))
    assert f"  • {newest}" in lines and "earlier dry run" not in text
    assert buttons == [[{"text": "⛔ Newest blocked run", "callback_data": f"chist:{db.run_key('run_g2')}"}],
                       [HISTORY_BUTTON], [HOME]]
    # its Details say why and offer no way to approve or post it (below the bar stays below the bar)
    details, dbuttons = h("chist", db.run_key("run_g2"))
    assert "Why it was blocked" in details
    assert not [cb for cb in _callbacks(dbuttons) if cb.split(":")[0] in ("approve", "postreal", "promote", "postnow", "simpub")]
    assert not [cb for cb in _callbacks(buttons) if cb.split(":")[0] in ("approve", "postreal", "promote", "postnow", "simpub")]


def test_a_failure_after_rendering_that_the_gate_did_not_hold_is_named_as_such(db, tmp_path, monkeypatch):
    h = _handler(db, tmp_path, monkeypatch)
    _run(db, tmp_path, "run_crash", "failed", 1, error="encoder crashed")
    text, buttons = h("creviews", "")
    assert "⛔ 1 stopped after rendering · see 🔔 Needs you" in text.split("\n")
    assert buttons[0] == [{"text": "⛔ Newest stopped run", "callback_data": f"chist:{db.run_key('run_crash')}"}]
    _blocked(db, tmp_path, "run_gate", hours=4, n=1)
    text, _ = h("creviews", "")
    assert "⛔ 2 stopped after rendering (1 at the release gate) · see 🔔 Needs you" in text.split("\n")


def test_old_dry_runs_are_pointed_to_history(db, tmp_path, monkeypatch):
    h = _handler(db, tmp_path, monkeypatch)
    _old_dry(db, tmp_path, "run_d1", hours=100)
    _old_dry(db, tmp_path, "run_d2", hours=60, n=1)
    text, buttons = h("creviews", "")
    lines = text.split("\n")
    assert lines[0] == EMPTY and "2 earlier dry runs · in 📚 History" in lines and "⛔" not in text
    labels = [ln for ln in lines if ln.startswith("  • ")]
    assert labels == [f"  • {html.escape(db.run_label(r))}" for r in ("run_d2", "run_d1")]   # newest first
    assert buttons == [[{"text": "🚀 Newest dry run", "callback_data": f"chist:{db.run_key('run_d2')}"}],
                       [HISTORY_BUTTON], [HOME]]
    # one inside the window is a post candidate, as before; the old ones are not on that screen
    _old_dry(db, tmp_path, "run_new", hours=3, n=2)
    text, _ = h("creviews", "")
    assert "Post candidates" in text and "earlier dry run" not in text
    # the pointer counts only runs past the window, even where the candidate list does not show a recent one
    monkeypatch.setattr(control, "post_candidates", lambda db, **kw: [])
    text, _ = h("creviews", "")
    assert "2 earlier dry runs · in 📚 History" in text.split("\n")


def test_both_pointers_together(db, tmp_path, monkeypatch):
    h = _handler(db, tmp_path, monkeypatch)
    _old_dry(db, tmp_path, "run_d1")
    _blocked(db, tmp_path, "run_g", hours=1, n=1)
    text, buttons = h("creviews", "")
    lines = text.split("\n")
    assert lines.index("⛔ 1 blocked at the release gate · see 🔔 Needs you") < lines.index("1 earlier dry run · in 📚 History")
    assert _callbacks(buttons) == [f"chist:{db.run_key('run_g')}", f"chist:{db.run_key('run_d1')}", "chistory:", HOME["callback_data"]]
    assert all(len(b["text"]) <= 28 and len(b["callback_data"].encode()) <= 64 for row in buttons for b in row)


def test_the_dry_run_list_is_capped_at_three_then_and_n_more(db, tmp_path, monkeypatch):
    h = _handler(db, tmp_path, monkeypatch)
    for i in range(6):
        _old_dry(db, tmp_path, f"run_d{i}", hours=50 + i, n=i)
    text, buttons = h("creviews", "")
    lines = text.split("\n")
    assert "6 earlier dry runs · in 📚 History" in lines
    labels = [ln for ln in lines if ln.startswith("  • ")]
    assert labels[:3] == [f"  • {html.escape(db.run_label(f'run_d{i}'))}" for i in range(3)]
    assert labels[3:] == ["  • and 3 more"]
    assert _callbacks(buttons)[0] == f"chist:{db.run_key('run_d0')}"


def test_history_offers_post_for_real_with_its_confirmation_for_an_old_dry_run(db, tmp_path, monkeypatch):
    h = _handler(db, tmp_path, monkeypatch)
    run_id = _old_dry(db, tmp_path, "run_old", hours=80)
    key = db.run_key(run_id)
    history, hbuttons = h("chistory", "")                     # listed in History, a number to its page
    assert f"chist:{key}" in _callbacks(hbuttons)
    text, buttons = h("chist", key)
    assert "Post for real" in text and buttons == [[{"text": "🚀 Post for real", "callback_data": f"postreal:{key}"}], [HOME]]
    # the button asks first: Yes, post it is a second tap; nothing is posted by the first one
    confirm, cbuttons = h("postreal", key)
    assert "Post this for real?" in confirm and cbuttons[0][0]["callback_data"] == f"promote:{key}"
    # an approved or published run's page has no Post for real (only a finished dry run is posted this way)
    _run(db, tmp_path, "run_pub", "published", 80, n=1)
    _, pbuttons = h("chist", db.run_key("run_pub"))
    assert pbuttons == [[HOME]]
