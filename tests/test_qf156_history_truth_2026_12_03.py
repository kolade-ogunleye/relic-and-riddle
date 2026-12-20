"""QF-156: History tells the truth about runs their own release report held (REVIEW-qf155 S2-1), postreal does not
offer what no list offers (S3-3), the Reviews pointer marks held runs (S3-2), and lists ordered by finish time show
the finish time (S3-1).

Each entry lists the fix, its individual reversion and the tests that fail.

- F1. Remove History's "Held by the release gate" group and "N held" count. List and count held runs under ✅ Approved.
  * test_history_does_not_call_a_held_run_approved
- F2. Let postreal show the "Post this for real?" confirmation for any simulated or approved run.
  * test_postreal_does_not_offer_a_held_run
- F3. Call `_capped(db, earlier)` with unmarked labels and "and N more" in place of "· held" and "and N more, K held".
  * test_the_pointer_marks_held_runs
- F4a. Use db.run_label (created time) in place of finish_label in the pointer lists.
  * test_lists_ordered_by_finish_show_the_finish_time
  * QF-155 test_newest_stopped_run_is_the_one_that_stopped_last
  * QF-155 test_newest_dry_run_is_the_one_that_finished_last
- F4b. Use db.run_label (created time) in place of finish_label in the Reviews candidate list.
  * test_lists_ordered_by_finish_show_the_finish_time

F4 after the lander ruling (2026-12-03): the finish time shows only with the created time, for a run that finished
2 h or more after it was created; any other run keeps its created label.
"""

import json
from datetime import UTC, datetime, timedelta

from src import config
from src.control import HOME, make_command_handler
from src.local_time import local

FAIL = {"checks": [{"name": "visual_checks", "status": "fail",
                    "detail": [{"issue": "beat 2: caption clipped at the edge", "severity": "major"}]}]}
PASS = {"status": "pass", "dry_run": True, "checks": [{"name": "visual_checks", "status": "pass"}]}   # a passing gate
GATE = "visual_checks: beat 2: caption clipped at the edge"


def _run(db, tmp_path, run_id, status, created_h, updated_h=None, n=0, held=False, video=True):
    db.create_run(run_id, db.list_all_topics()[n % 3]["id"])
    (tmp_path / run_id).mkdir(exist_ok=True)
    db.update_run(run_id, status, **({"master_video_path": str(tmp_path / run_id / "m.mp4")} if video else {}))
    if video:   # Post for real reads the master and its own report
        (tmp_path / run_id / "m.mp4").write_bytes(b"master")
        (tmp_path / run_id / "release_report.json").write_text(json.dumps(FAIL if held else PASS), encoding="utf-8")
    now = datetime.now(UTC)
    created = (now - timedelta(hours=created_h)).isoformat()
    updated = (now - timedelta(hours=created_h if updated_h is None else updated_h)).isoformat()
    with db._conn() as conn:
        conn.execute("UPDATE runs SET created_at = ?, updated_at = ? WHERE run_id = ?", (created, updated, run_id))
    return run_id


def _handler(db, tmp_path, monkeypatch):
    monkeypatch.setattr(config, "OUTPUT_DIR", tmp_path)
    return make_command_handler(db, lambda: None, lambda: "")


def _callbacks(buttons):
    return [b["callback_data"] for row in buttons for b in row]


def _hhmm(iso):
    return local(iso).strftime("%d %b %H:%M")


def _zoned(iso):
    """As a run's label says it: with its zone's label (rc84 item 1)."""
    from src.local_time import strftime
    return strftime(local(iso), "%d %b %H:%M %Z")


def test_history_does_not_call_a_held_run_approved(db, tmp_path, monkeypatch):
    """The reviewer's "mixed": a passing dry run, a held one, an approved-status run with a failing report, a
    published run."""
    h = _handler(db, tmp_path, monkeypatch)
    _run(db, tmp_path, "run_ok", "simulated", 3)
    held = _run(db, tmp_path, "run_held", "simulated", 2, n=1, held=True)
    appr = _run(db, tmp_path, "run_appr", "approved", 30, n=2, held=True)
    _run(db, tmp_path, "run_pub", "published", 40)
    text, buttons = h("chistory", "")
    lines = text.split("\n")
    assert lines[0] == "📚 <b>Review history</b> · 0 blocked · 2 held · 2 approved"
    heading = "⛔ <b>Held by the release gate</b> · finished, not posted: its own checks failed"
    approved = "✅ <b>Approved</b> · passed, with its card checks"
    assert heading in lines and approved in lines
    held_part = lines[lines.index(heading):lines.index(approved)]
    approved_part = lines[lines.index(approved):]
    for run_id in (held, appr):
        label = db.run_label(run_id).replace('"', "&quot;")
        assert any(label in ln for ln in held_part) and not any(label in ln for ln in approved_part), run_id
    # QF-215: every status shows its card checks (never "clean" when none were stored)
    assert held_part.count(f"    <i>release gate: {GATE} · card checks: not recorded</i>") == 2
    assert sum(ln.startswith(("1.", "2.", "3.", "4.")) for ln in approved_part) == 2
    assert _callbacks(buttons)[:2] == [f"chist:{db.run_key(held)}", f"chist:{db.run_key(appr)}"]
    # the details page keeps its gate line, and offers nothing
    for run_id in (held, appr):
        page, pbuttons = h("chist", db.run_key(run_id))
        assert f"• release gate: {GATE}" in page and pbuttons == [[HOME]]
    # none held: no held group and no held count
    for run_id in (held, appr):
        (tmp_path / run_id / "release_report.json").unlink()
    text, _ = h("chistory", "")
    assert text.split("\n")[0] == "📚 <b>Review history</b> · 0 blocked · 4 approved" and "Held by" not in text


def test_postreal_does_not_offer_a_held_run(db, tmp_path, monkeypatch):
    monkeypatch.setattr("src.publisher.UploadPostPublisher.configured", lambda self: True)   # QF-162: an account
    """A typed /post or an old chat button for a run no list offers: one line why, Details and Home, no Post."""
    h = _handler(db, tmp_path, monkeypatch)
    ok = _run(db, tmp_path, "run_ok", "simulated", 3)
    held = _run(db, tmp_path, "run_held", "simulated", 2, n=1, held=True)
    appr = _run(db, tmp_path, "run_appr", "approved", 30, n=2, held=True)
    novideo = _run(db, tmp_path, "run_nv", "simulated", 4, video=False)
    for command in ("postreal", "post"):
        for run_id in (held, appr):
            text, buttons = h(command, db.run_key(run_id))
            assert f"The release gate held this run: {GATE}" in text.split("\n")
            assert "Post this for real?" not in text
            assert buttons == [[{"text": "📄 Details", "callback_data": f"chist:{db.run_key(run_id)}"}], [HOME]]
        text, buttons = h(command, db.run_key(novideo))
        assert "This run has no video to post." in text
        assert not [c for c in _callbacks(buttons) if c.startswith(("promote:", "postnow:"))]
        text, buttons = h(command, db.run_key(ok))
        assert "Post this for real?" in text
        assert any(c.startswith(f"promote:{db.run_key(ok)}:") for c in _callbacks(buttons))
    for row in buttons:
        for b in row:
            assert len(b["text"]) <= 28 and len(b["callback_data"].encode()) <= 64


def test_the_pointer_marks_held_runs(db, tmp_path, monkeypatch):
    """Five finished dry runs past the window, four held; the cap of three hides one held and one passing run."""
    h = _handler(db, tmp_path, monkeypatch)
    runs = [_run(db, tmp_path, "run_h1", "simulated", 60, n=0, held=True),
            _run(db, tmp_path, "run_h2", "simulated", 70, n=1, held=True),
            _run(db, tmp_path, "run_ok", "simulated", 80, n=2),
            _run(db, tmp_path, "run_h3", "simulated", 90, n=0, held=True),
            _run(db, tmp_path, "run_h4", "simulated", 100, n=1, held=True)]
    text, _ = h("creviews", "")
    lines = text.split("\n")
    shown = [ln for ln in lines if ln.startswith("  • ")]
    labels = [db.run_label(r).replace('"', "&quot;") for r in runs]
    assert shown == [f"  • {labels[0]} · held", f"  • {labels[1]} · held", f"  • {labels[2]}",
                     "  • and 2 more, 2 held"]
    # none held: no marks, "and N more" as before
    for r in runs:
        (tmp_path / r / "release_report.json").write_text(json.dumps(PASS), encoding="utf-8")
    shown = [ln for ln in h("creviews", "")[0].split("\n") if ln.startswith("  • ")]
    assert shown == [f"  • {label}" for label in labels[:3]] + ["  • and 2 more"]


def test_lists_ordered_by_finish_show_the_finish_time(db, tmp_path, monkeypatch):
    h = _handler(db, tmp_path, monkeypatch)
    # Reviews' candidate list: a run re-rendered in place (created 80 h ago, finished 10 h ago) shows both times
    cand = _run(db, tmp_path, "run_cand", "simulated", 80, updated_h=10)
    r = db.get_run(cand)
    title = db.run_label(cand)[:-len(_zoned(r["created_at"]))]
    text, _ = h("creviews", "")
    assert f"1. {title}{_hhmm(r['created_at'])} → {_zoned(r['updated_at'])}".replace('"', "&quot;") in text.split("\n")
    # the pointer: created first, finished last, listed first with both times; a run finished 40 minutes after it
    # was created keeps its created label, as History and the Post confirmation show it (lander ruling, 2026-12-03:
    # it showed the finish time only)
    with db._conn() as conn:
        conn.execute("DELETE FROM runs WHERE run_id = ?", (cand,))
    a = _run(db, tmp_path, "run_a", "simulated", 120, updated_h=50)
    b = _run(db, tmp_path, "run_b", "simulated", 100.67, updated_h=100, n=1)
    text, buttons = h("creviews", "")
    want = []
    for run_id, both in ((a, True), (b, False)):
        r = db.get_run(run_id)
        made, done = _hhmm(r["created_at"]), _hhmm(r["updated_at"])
        assert made != done
        when = f"{made} → {_zoned(r['updated_at'])}" if both else _zoned(r["created_at"])
        want.append(f"  • {db.run_label(run_id)[:-len(_zoned(r['created_at']))]}{when}".replace('"', "&quot;"))
    assert [ln for ln in text.split("\n") if ln.startswith("  • ")] == want
    assert _callbacks(buttons)[0] == f"chist:{db.run_key(a)}"
