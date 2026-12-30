"""QF-155: one check decides where Post for real is offered. After QF-154, History withheld Post for real from a
dry run whose own release-gate line failed, while Reviews, the dashboard and the Needs-you item still offered it,
and the dry-run pointer said "Post for real is on each one's page" (REVIEW-qf154-r2 S3-1). The "Newest" pointer
buttons opened the newest created run, not the one that finished last (S3-3), and the reviews-waiting page called a
dry run of the last two days "earlier" (S3-2).

Each entry lists the fix, its individual reversion and the tests that fail.

- F1a. Replace `_postable` in `post_candidates` with the status + video filter.
  * test_a_gate_failed_dry_run_is_offered_post_for_real_nowhere
  * test_every_surface_agrees_with_history
- F1b. Replace `_postable` in `history_details` with the status + video filter.
  * test_a_gate_failed_dry_run_is_offered_post_for_real_nowhere
  * test_every_surface_agrees_with_history
- F1c. Always say "Post for real is on each one's page" in the pointer, including when it names held runs.
  * test_a_gate_failed_dry_run_is_offered_post_for_real_nowhere
  * test_the_pointer_does_not_promise_post_for_real_for_a_held_run
- F1d. Always use 🚀 on the pointer's button, changing 📄 to 🚀 when the newest is held.
  * test_a_gate_failed_dry_run_is_offered_post_for_real_nowhere
  * test_the_pointer_does_not_promise_post_for_real_for_a_held_run
- F2a. Return `stopped_after_render` in list_recent_runs creation order in place of finish order.
  * test_newest_stopped_run_is_the_one_that_stopped_last
- F2b. Return `earlier_dry_runs` in History creation order in place of finish order.
  * test_newest_dry_run_is_the_one_that_finished_last
- F3. Restore "earlier dry run" in place of "finished dry run".
  * test_a_dry_run_of_the_last_two_days_is_not_called_earlier
  * test_a_gate_failed_dry_run_is_offered_post_for_real_nowhere
  * test_the_pointer_does_not_promise_post_for_real_for_a_held_run

F1b alone is behaviour-equivalent to QF-154's own guard (`not (report and problems)`); it is the shared check
that makes the surfaces agree by construction, and the agreement test fails if History's rule drifts.
"""

import html
import json
from datetime import UTC, datetime, timedelta

from src import config, control, notice_conditions
from src.control import HISTORY_BUTTON, HOME, make_command_handler
from tests.test_qf154_reviews_pointers_2026_12_03 import _named

FAIL = {"checks": [{"name": "visual_checks", "status": "fail",
                    "detail": [{"issue": "beat 2: caption clipped at the edge", "severity": "major"}]}]}


PASS = {"status": "pass", "dry_run": True, "checks": [{"name": "visual_checks", "status": "pass"}]}   # a passing gate


def _stamps(db, run_id, created_h, updated_h=None):
    now = datetime.now(UTC)
    created = (now - timedelta(hours=created_h)).isoformat()
    updated = (now - timedelta(hours=created_h if updated_h is None else updated_h)).isoformat()
    with db._conn() as conn:
        conn.execute("UPDATE runs SET created_at = ?, updated_at = ? WHERE run_id = ?", (created, updated, run_id))


def _run(db, tmp_path, run_id, status, created_h, updated_h=None, n=0, held=False, **kw):
    db.create_run(run_id, db.list_all_topics()[n % 3]["id"])
    (tmp_path / run_id).mkdir(exist_ok=True)
    (tmp_path / run_id / "m.mp4").write_bytes(b"master")      # Post for real reads the master and its own report
    db.update_run(run_id, status, master_video_path=str(tmp_path / run_id / "m.mp4"), **kw)
    (tmp_path / run_id / "release_report.json").write_text(json.dumps(FAIL if held else PASS), encoding="utf-8")
    _stamps(db, run_id, created_h, updated_h)
    return run_id


def _both(db, run_id):
    """The label with "created → finished" (QF-156), spelled out here rather than read from finish_label."""
    from src.local_time import local, strftime
    r = db.get_run(run_id)
    made, done = (local(r[k]).strftime("%d %b %H:%M") for k in ("created_at", "updated_at"))
    labelled = strftime(local(r["created_at"]), "%d %b %H:%M %Z")   # the label's date says its zone (rc84 item 1)
    return db.run_label(run_id)[:-len(labelled)] + f"{made} → {done}{labelled[len(made):]}"


def _callbacks(buttons):
    return [b["callback_data"] for row in buttons for b in row]


def _handler(db, tmp_path, monkeypatch):
    monkeypatch.setattr(config, "OUTPUT_DIR", tmp_path)
    return make_command_handler(db, lambda: None, lambda: "")


def _offers(db, run_id, buttons):
    return f"postreal:{db.run_key(run_id)}" in _callbacks(buttons)


def test_a_gate_failed_dry_run_is_offered_post_for_real_nowhere(db, tmp_path, monkeypatch):
    """The reviewer's sim_failgate: s1 held at 2 h (in the window), d1 held at 72 h."""
    h = _handler(db, tmp_path, monkeypatch)
    s1 = _run(db, tmp_path, "run_s1", "simulated", 2, held=True)
    d1 = _run(db, tmp_path, "run_d1", "simulated", 72, n=1, held=True)
    assert control.post_candidates(db) == [] and control.post_candidates(db, limit=1) == []
    _, dash = control.dashboard_text_and_buttons(db, None, assets_dir=tmp_path)
    assert not [cb for cb in _callbacks(dash) if cb.startswith("postreal:")]
    assert not [i for i in notice_conditions.current(db) if "candidate:" in i["key"]]
    text, buttons = h("creviews", "")
    lines = text.split("\n")
    assert lines[0] == "No reviews are waiting." and "Post candidates" not in text
    assert not [cb for cb in _callbacks(buttons) if cb.startswith("postreal:")]
    # still pointed to, newest first, with the truth about Post for real
    assert "2 finished dry runs · in 📚 History" in lines
    assert "<i>Not listed here as post candidates; the release gate held them: their pages say why.</i>" in lines
    assert buttons[0] == [{"text": _named(db, s1, "📄"), "callback_data": f"chist:{db.run_key(s1)}"}]
    for run_id in (s1, d1):
        page, pbuttons = h("chist", db.run_key(run_id))
        assert "• release gate: visual_checks" in page and pbuttons == [[HOME]]


def test_every_surface_agrees_with_history(db, tmp_path, monkeypatch):
    """For each run of the window: offered as a candidate exactly when its History page offers Post for real."""
    h = _handler(db, tmp_path, monkeypatch)
    runs = [_run(db, tmp_path, "run_ok", "simulated", 3),
            _run(db, tmp_path, "run_held", "simulated", 2, n=1, held=True),
            _run(db, tmp_path, "run_pub", "published", 4, n=2),
            _run(db, tmp_path, "run_sch", "scheduled", 5)]
    assert [r["run_id"] for r in control.post_candidates(db)] == ["run_ok"]
    _, reviews = h("creviews", "")
    for run_id in runs:
        _, page = h("chist", db.run_key(run_id))
        assert _offers(db, run_id, page) == _offers(db, run_id, reviews) == (run_id == "run_ok"), run_id
    assert [i["run"] for i in notice_conditions.current(db) if "candidate:" in i["key"]] == ["run_ok"]


def test_the_pointer_does_not_promise_post_for_real_for_a_held_run(db, tmp_path, monkeypatch):
    h = _handler(db, tmp_path, monkeypatch)
    _run(db, tmp_path, "run_old", "simulated", 80)
    held = _run(db, tmp_path, "run_held", "simulated", 60, n=1, held=True)
    text, buttons = h("creviews", "")
    lines = text.split("\n")
    assert "2 finished dry runs · in 📚 History" in lines
    assert (
        "<i>Not listed here as post candidates; Post for real is on each one's page, "
        "except the 1 held by the release gate.</i>"
    ) in lines
    assert buttons[0] == [{"text": _named(db, held, "📄"), "callback_data": f"chist:{db.run_key(held)}"}]
    # none held: the line stays as QF-154 wrote it, and the newest is offered with 🚀
    (tmp_path / held / "release_report.json").write_text(json.dumps(PASS), encoding="utf-8")
    text, buttons = h("creviews", "")
    assert "<i>Not listed here as post candidates; Post for real is on each one's page.</i>" in text.split("\n")
    assert buttons[0][0]["text"] == _named(db, held)
    # one, held: singular
    (tmp_path / held / "release_report.json").write_text(json.dumps(FAIL), encoding="utf-8")
    with db._conn() as conn:
        conn.execute("UPDATE runs SET status = 'published' WHERE run_id = 'run_old'")
    lines = h("creviews", "")[0].split("\n")
    assert "<i>Not listed here as post candidates; the release gate held it: its page says why.</i>" in lines


def test_newest_stopped_run_is_the_one_that_stopped_last(db, tmp_path, monkeypatch):
    h = _handler(db, tmp_path, monkeypatch)
    _run(db, tmp_path, "run_first", "failed", 20, updated_h=1, error="encoder crashed")    # created first, stopped last
    _run(db, tmp_path, "run_second", "failed", 10, n=1, error="encoder crashed")
    text, buttons = h("creviews", "")
    assert buttons[0] == [{"text": "⛔ Newest stopped run", "callback_data": f"chist:{db.run_key('run_first')}"}]
    # 2026-12-03 (QF-156, S3-1, lander ruling): a run that finished 2 h or more after it was created shows both
    # times; any other keeps its created label
    assert [ln for ln in text.split("\n") if ln.startswith("  • ")] == [
        f"  • {html.escape(_both(db, 'run_first'))}", f"  • {html.escape(db.run_label('run_second'))}"]


def test_newest_dry_run_is_the_one_that_finished_last(db, tmp_path, monkeypatch):
    h = _handler(db, tmp_path, monkeypatch)
    _run(db, tmp_path, "run_a", "simulated", 120, updated_h=50)     # created first, finished last
    _run(db, tmp_path, "run_b", "simulated", 100, n=1)
    text, buttons = h("creviews", "")
    assert buttons == [[{"text": _named(db, "run_a"), "callback_data": f"chist:{db.run_key('run_a')}"}],
                       [HISTORY_BUTTON], [HOME]]
    # 2026-12-03 (QF-156, S3-1, lander ruling): both times for the re-rendered run, the created label otherwise
    assert [ln for ln in text.split("\n") if ln.startswith("  • ")] == [
        f"  • {html.escape(_both(db, 'run_a'))}", f"  • {html.escape(db.run_label('run_b'))}"]


def test_a_dry_run_of_the_last_two_days_is_not_called_earlier(db, tmp_path, monkeypatch):
    h = _handler(db, tmp_path, monkeypatch)
    _run(db, tmp_path, "run_c1", "simulated", 1)                                         # inside the window
    _run(db, tmp_path, "run_d1", "simulated", 72, n=1)                                   # past it
    _run(db, tmp_path, "run_wait", "pending_approval", 1, n=2)
    db.record_approval("run_wait", db.get_run("run_wait")["topic_id"])
    text, buttons = h("creviews", "")
    lines = text.split("\n")
    assert lines[0].startswith("🎬 <b>Reviews waiting</b> · 1")
    assert "2 finished dry runs · in 📚 History" in lines and "earlier" not in text
    assert _callbacks(buttons) == [f"rvshow:{db.run_key('run_wait')}", "chistory:", HOME["callback_data"]]   # rc104
