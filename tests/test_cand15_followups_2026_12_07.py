"""cand15 follow-ups (2026-12-07), ruled by the lander after the rc-notices, rc-provenance and dev-rehearsal reviews:

- R2-N1: a partial Upload-Post read carries forward only the findings the new answer lacks;
- R2-N3: "booked later" (missed:<run>) stays while its Reel booking is open in any way (db.OPEN_BOOKING_STATUSES);
- R2-N4: a forced account check waits at most FORCED_WAIT_SECONDS for the automatic one; a "Check again" tap never
  waits for it.

Every test drives the real code (accounts.check against a fake requests.get, notice_conditions.sync against the real
database); nothing reaches the network and tests/telegram_guard.py stays on."""
from __future__ import annotations

import threading
from datetime import UTC, datetime

import requests
import test_rc_notices_2026_12_07 as notices_tests
import test_qf115_startup_pool_count as qf115_tests
import test_rc_provenance_2026_12_07 as provenance_tests
from test_rc_notices_2026_12_07 import REAUTH, coordinator, open_item

from src import accounts, notice_conditions

clean_chat = notices_tests.clean_chat        # the clean chat (autouse), as test_rc_notices runs it
publishers = notices_tests.publishers        # Upload-Post and Meta through a fake requests.get
run = provenance_tests.run                   # a run folder with a graphic drawn faster
slow_pools = qf115_tests.slow_pools          # QF-115's photo sets counted slowly

HEALTHY = {"success": True, "profile": {"social_accounts": {"instagram": {"username": "ig"},
                                                            "facebook": {"username": "fb"}},
                                        "facebook_page_id": "page"}}


# ------------------------------------------------------------------------------------------------ R2-N1
def test_r2_n1_a_partial_read_replaces_what_it_read_and_keeps_only_what_it_lacks(db, publishers):
    """The operator re-authenticated; the next check reads the profile (no re-auth now) and its Pages request times
    out. The fresh profile answers the re-auth; only the Pages findings it could not read are carried."""
    publishers.answers["users"] = [REAUTH]
    first = accounts.check(db, force=True)
    assert "Upload-Post needs you to re-authenticate: instagram." in first["problems"]
    publishers.answers["users"] = [HEALTHY]
    publishers.answers["pages"] = [requests.Timeout("read timed out")]
    result = accounts.check(db, force=True)
    up = result["upload_post"]
    assert up["reauth"] == [] and up["connected"] == ["facebook", "instagram"]       # read now
    assert up["facebook_pages"] == 1 and up["facebook_page_configured"] is True        # carried: not read now
    assert not any("re-authenticate" in p for p in result["problems"])
    assert result["transient"] == {"upload_post": 1}


def test_r2_n1_control_a_whole_timeout_still_keeps_the_open_reauth(db, publishers):
    publishers.answers["users"] = [REAUTH]
    accounts.check(db, force=True)
    publishers.answers["users"] = [requests.Timeout("read timed out")]
    result = accounts.check(db, force=True)
    assert "Upload-Post needs you to re-authenticate: instagram." in result["problems"]


def test_r2_n1_control_a_meta_outage_keeps_a_rejected_token(db, publishers):
    publishers.answers["meta"] = [{"_status": 400, "error": {"message": "Invalid OAuth access token"}}]
    assert accounts.check(db, force=True)["meta"]["valid"] is False
    publishers.answers["meta"] = [{"_status": 503}]
    result = accounts.check(db, force=True)
    assert result["meta"]["valid"] is False and result["meta"]["transient"] is True
    assert any("META_ACCESS_TOKEN is rejected" in p for p in result["problems"])


# ------------------------------------------------------------------------------------------------ R2-N3
def test_r2_n3_booked_later_stays_while_the_reel_booking_is_blocked(db, monkeypatch):
    """A blocked Reel booking is open (nothing has posted it: db.OPEN_BOOKING_STATUSES): its "booked later" item
    stays; it closes once the booking settles."""
    co, bot, _ = coordinator(db, monkeypatch)
    db.create_run("r_blocked", "01_topic")
    pid = db.add_scheduled_post("r_blocked", "reel", datetime.now(UTC).isoformat(), [])
    db.update_scheduled_post(pid, "blocked")
    co._alert("⏰ <b>Missed its first slot</b> (Mon 09:00): Topic 1 was approved too late for it, so it is booked "
              "for Tue 09:00.", section="needs", key="missed:r_blocked")
    notice_conditions.sync(db)
    assert open_item(db, "missed:r_blocked") is not None
    db.update_scheduled_post(pid, "cancelled")
    notice_conditions.sync(db)
    assert open_item(db, "missed:r_blocked") is None


# ------------------------------------------------------------------------------------------------ R2-N4
def test_r2_n4_a_forced_check_waits_a_bounded_time_then_checks_anyway(db, publishers, monkeypatch):
    """An automatic check that never ends (a server trickling bytes) holds the in-flight guard: the start's or the
    04:00 forced check waits at most FORCED_WAIT_SECONDS, then checks, and leaves the guard as it found it."""
    monkeypatch.setattr(accounts, "FORCED_WAIT_SECONDS", 0.2, raising=False)
    assert accounts._in_flight.acquire(blocking=False)            # the stuck automatic check
    try:
        forced = threading.Thread(target=accounts.forced_check, args=(db,), daemon=True)
        forced.start()
        forced.join(60)
        assert not forced.is_alive() and publishers.asked.count("users") == 1
        assert accounts._in_flight.locked()                       # still the automatic check's
    finally:
        accounts._in_flight.release()
    accounts.forced_check(db)                                     # a free guard: taken and given back
    assert not accounts._in_flight.locked()


def test_r2_n4_control_the_check_again_tap_never_waits_for_the_guard(db, publishers):
    """The operator's "Check again" (control.py, accounts.check(force=True)) stays outside the guard: a tap answers
    at once even while an automatic check is in flight."""
    from src.control import make_command_handler
    assert accounts._in_flight.acquire(blocking=False)
    try:
        handler = make_command_handler(db, lambda: None, lambda *a, **k: "")
        tap = threading.Thread(target=handler, args=("caccounts", ""), daemon=True)
        tap.start()
        tap.join(60)
        assert not tap.is_alive() and publishers.asked.count("users") >= 1
    finally:
        accounts._in_flight.release()


# ------------------------------------------------------------------------------------------------ rc-provenance nice
def _no_builder(path):
    """A lineage declaration with no builder named (settings.inputs has none), its media the run's photo."""
    from pathlib import Path

    from src import graphics, lineage
    return lambda media: lineage.record_graphic(path, Path(graphics.__file__), {}, media, [])


def test_provenance_a_declaration_with_no_builder_on_either_side_is_no_match(run):
    """R2-N1 (rc-provenance): both declarations lack a builder; None == None is not "drawn the same way", so the
    original's rights never carry over on it."""
    import json as _json

    from src import lineage
    photo, original = run["planned"]
    faster = run["rendered"][1]
    _no_builder(original)([photo])
    _no_builder(faster)([photo])
    lineage.record_derivation(faster, original, "retimed_draw", {"speed": 2.0})
    data = _json.loads(run["ledger"]().read_text(encoding="utf-8"))
    assert any(faster.name in i and "builder" in i for i in data["issues"]), data["issues"]
    asset = next(a for a in data["assets"] if a["path"] == str(faster.resolve()))
    assert asset["rights_status"] == "unverified" and "derived_from" not in asset


def test_provenance_control_one_side_without_a_builder_is_no_match(run):
    import json as _json

    from test_rc_provenance_2026_12_07 import _redeclare

    from src import lineage
    photo, original = run["planned"]
    faster = run["rendered"][1]
    _redeclare(original, [photo])
    _no_builder(faster)([photo])
    lineage.record_derivation(faster, original, "retimed_draw", {"speed": 2.0})
    data = _json.loads(run["ledger"]().read_text(encoding="utf-8"))
    assert any(faster.name in i for i in data["issues"]) and data["status"] == "failed"


# ------------------------------------------------------------------------------------------------ D-12
def _blocked_review(db, tmp_path, monkeypatch):
    """The real development run's review (tests/fixtures/ui02_review_v2) with its two failed checks, provenance and
    story_credits, delivered to the real review panel."""
    from test_ui01e_review_panel import a_review, deliver, make_bot

    from src import config, telegram_bot
    for name, value in (("REVIEW_UNDO_MINUTES", 10.0), ("REVIEW_APPROVE_UNDO_LEAD_MINUTES", 15.0)):
        monkeypatch.setattr(config, name, value, raising=False)       # as test_ui01e_review_panel's clean chat
    monkeypatch.setattr(telegram_bot, "_video_dimensions", lambda path: {"width": 720, "height": 1280})
    bot, fake = make_bot(db, monkeypatch)
    root, payload = a_review(db, tmp_path, monkeypatch, "blk", passing=False)
    return bot, fake, deliver(bot, db, root, payload, "blk")


def _face(bot, fake, db, mid, tab):
    from test_ui01e_review_panel import caption, rows, tap

    from src.notifications import plain
    key = db.run_key("blk")
    tap(bot, f"rvt:{key}:{tab}", mid)
    pages, seen = [caption(fake, mid)], 1
    while any(b["text"] == "▶" for row in rows(fake, mid) for b in row):
        seen += 1
        tap(bot, f"rvi:{key}:{seen}", mid)
        pages.append(caption(fake, mid))
    return plain("\n".join(pages))


def test_d12_checks_names_each_check_in_plain_words_never_its_key(db, tmp_path, monkeypatch):
    """Seen on the Nazca review: "⛔ Blocked · composition_inputs: …". Checks names each check as PLAIN_CHECKS does."""
    from src import release
    bot, fake, mid = _blocked_review(db, tmp_path, monkeypatch)
    checks = _face(bot, fake, db, mid, "chk")
    assert "• Source files: " in checks and "• Story credits: " in checks
    for key in ("provenance", "story_credits", "caption_length", "composition_inputs", "sync_drift",
                "thumbnail_cover_path", "visual_checks"):
        assert key not in checks, key
    passed = checks.split("✅ Passed · ", 1)[1]
    assert "Caption length" in passed and "Recorded sources" in passed and "Cover picture" in passed
    assert release.plain_check("a_new_check") == "A new check"                      # an unnamed one, in words


def test_d12_the_block_line_names_the_blocking_checks(db, tmp_path, monkeypatch):
    from test_ui01e_review_panel import answers, tap
    bot, fake, mid = _blocked_review(db, tmp_path, monkeypatch)
    posts = _face(bot, fake, db, mid, "pst")
    assert "2 checks block this version: Source files, Story credits" in posts
    tap(bot, f"rvb:{db.run_key('blk')}", mid)
    assert answers(fake)[-1] == ("2 checks block this version: Source files, Story credits. Below: why, and what "
                                 "you can do.")   # rc-blockline: the tap opens Checks


def test_d12_one_blocking_check_is_named_after_a_check_blocks(db):
    from src.review_evidence import ReviewEvidence
    evidence = ReviewEvidence({"checks": []}, {}, [{"name": "composition_inputs", "status": "fail"}])
    assert evidence.hold == "A check blocks this version: Recorded sources"


def test_d12_the_provenance_reason_says_the_ledgers_issue_in_plain_words(run):
    """R2-S1 (rc-provenance): a faster draw recorded from the wrong graphic. The card said "its source record is
    incomplete"; it now says which file, why, and what to do, in the review's words."""
    import json as _json

    from test_rc_provenance_2026_12_07 import _clip, _redeclare

    from src import lineage, release
    from src.hold_advice import REVIEW
    from src.video_qa import provenance_problems
    photo, timeline = run["planned"]
    faster = run["rendered"][1]
    the_map = _clip(run["dir"] / "graphics" / "graphic_map.mp4", "teal")
    _redeclare(the_map, [photo], "map")
    _redeclare(faster, [photo])
    lineage.record_derivation(faster, the_map, "retimed_draw", {"speed": 2.0})
    ledger = run["ledger"](None, [photo, the_map])
    assert _json.loads(ledger.read_text(encoding="utf-8"))["status"] == "failed"
    said, unused = provenance_problems(ledger)["problems"]
    assert said == (f"the faster version of a graphic ({faster.name}) was not drawn the same way as the graphic it "
                    "replaces (graphic_map.mp4), so it can't use that graphic's photo rights.")
    assert unused == "the planned picture graphic_map.mp4 is not in the video. Re-render the video."   # said once
    report = {"status": "fail", "dry_run": False, "checks": [{"name": "provenance", "status": "fail",
                                                               "detail": [said, unused]}]}
    [line] = release.plain_block_reasons(report, surface=REVIEW)
    assert line.startswith("Source files: the faster version of a graphic (")
    assert line.endswith("A new render is needed: Regenerate makes one.")          # the review's own button


def test_d12_an_unrecorded_file_and_more_issues_are_said_and_counted(tmp_path):
    import json as _json

    from src.video_qa import provenance_problems
    issues = ["The master used graphic_timeline.x2.00.mp4, which is neither a planned picture nor recorded as drawn "
              "from one", "Planned picture graphic_map.mp4 is not in the master", "Unreadable credits: c.json: bad",
              "No composition assets were supplied; coverage cannot be verified"]
    ledger = tmp_path / "provenance.json"
    ledger.write_text(_json.dumps({"status": "failed", "issues": issues}), encoding="utf-8")
    assert provenance_problems(ledger)["problems"] == [
        "the video uses graphic_timeline.x2.00.mp4, which has no record of where it came from.",
        "the planned picture graphic_map.mp4 is not in the video.",
        "Unreadable credits: c.json: bad. Re-render the video.",   # the advice once, after the last issue shown
        "and 1 more open issue(s) in its source record"]
    ledger.write_text(_json.dumps({"status": "failed", "issues": []}), encoding="utf-8")
    assert provenance_problems(ledger)["problems"] == ["its source record is incomplete (written with open issues)"]


# ------------------------------------------------------------------------------------------------ D-13
def _reviews_button(fake, bot, dash):
    from test_ui01e_review_panel import rows
    mid = bot._current_panel(dash)
    return [b["text"] for row in rows(fake, mid) for b in row if b["callback_data"] == "creviews:"]


def test_d13_the_dashboard_counts_a_review_that_arrives_or_leaves(db, tmp_path, monkeypatch):
    """Seen on the dev rehearsal: "🎬 Reviews (1)" with two reviews waiting after the Nazca review arrived. The
    renderer's tick draws the home dashboard again with control.reviews_waiting's count."""
    from test_rc_uifix_2026_12_07 import Inline
    from test_ui01b_dashboard_in_place import a_pending_review
    from test_ui01e_review_panel import make_bot
    bot, fake = make_bot(db, monkeypatch)
    monkeypatch.setattr(bot, "_background", lambda: Inline())
    a_pending_review(db, tmp_path, "run_one", expires=1_900_000_000.0)
    dash = bot.show_dashboard()
    bot.layout.tick(force=True)
    assert _reviews_button(fake, bot, dash) == ["🎬 Reviews (1)"]
    a_pending_review(db, tmp_path, "run_two", expires=1_900_000_000.0)     # delivered by another process
    bot.layout.tick(force=True)
    assert _reviews_button(fake, bot, dash) == ["🎬 Reviews (2)"]
    assert db.mark_review_stale("run_two")                                 # timed out: still waiting
    bot.layout.tick(force=True)
    assert _reviews_button(fake, bot, dash) == ["🎬 Reviews (2)"]
    db.update_approval_decision("run_one", "rejected")                     # decided: it leaves
    db.update_run("run_one", "rejected")
    bot.layout.tick(force=True)
    assert _reviews_button(fake, bot, dash) == ["🎬 Reviews (1)"]


def test_d13_control_a_screen_the_operator_opened_is_left_alone(db, tmp_path, monkeypatch):
    from test_rc_uifix_2026_12_07 import Inline
    from test_ui01b_dashboard_in_place import a_pending_review
    from test_ui01e_review_panel import make_bot

    from src.control import make_command_handler
    bot, fake = make_bot(db, monkeypatch)
    monkeypatch.setattr(bot, "_background", lambda: Inline())
    dash = bot.show_dashboard()
    bot.layout.tick(force=True)
    assert _reviews_button(fake, bot, dash) == ["🎬 Reviews"]
    handler = make_command_handler(db, lambda: None, lambda *a, **k: "", send_photo=bot.send_photo)
    from test_rc_uifix_2026_12_07 import press
    press(bot, "cstat:", bot._current_panel(dash), handler, 77)            # Status open
    shown = fake.messages[bot._current_panel(dash)]["text"]
    a_pending_review(db, tmp_path, "run_new", expires=1_900_000_000.0)
    bot.layout.tick(force=True)
    assert fake.messages[bot._current_panel(dash)]["text"] == shown        # not drawn over


# ------------------------------------------------------------------------------------------------ cand15 review
# The integration review's findings (REVIEW-CAND15): D-13's cost and guards (1-3), the source record's lines (4, 5).
def _home_with_one_review(db, tmp_path, monkeypatch):
    """A clean chat showing home with one review waiting ("🎬 Reviews (1)"), as test_d13 draws it."""
    from test_rc_uifix_2026_12_07 import Inline
    from test_ui01b_dashboard_in_place import a_pending_review
    from test_ui01e_review_panel import make_bot
    bot, fake = make_bot(db, monkeypatch)
    monkeypatch.setattr(bot, "_background", lambda: Inline())
    a_pending_review(db, tmp_path, "run_one", expires=1_900_000_000.0)
    dash = bot.show_dashboard()
    bot.layout.tick(force=True)
    assert _reviews_button(fake, bot, dash) == ["🎬 Reviews (1)"]
    return bot, fake, dash, a_pending_review


def _statements(monkeypatch):
    """Every SQL statement the database runs from now on (sqlite3.connect wrapped with a trace callback)."""
    import sqlite3

    from src import db as db_module
    seen: list[str] = []
    real = sqlite3.connect

    def connect(*args, **kwargs):
        conn = real(*args, **kwargs)
        conn.set_trace_callback(seen.append)
        return conn
    monkeypatch.setattr(db_module.sqlite3, "connect", connect)
    return seen


def test_review1_the_count_is_the_lists_count_in_every_state_and_reads_no_script(db, tmp_path, monkeypatch):
    """Finding 1: control.reviews_waiting_count is len(pending) + len(timed_out) of reviews_waiting (D-03's one
    count) for a pending, a stale, a recent and an old timed-out and a decided review; one connection, no script."""
    from test_ui01b_dashboard_in_place import a_pending_review

    from src import control

    def both():
        pending, timed_out = control.reviews_waiting(db)
        return len(pending) + len(timed_out)
    assert control.reviews_waiting_count(db) == both() == 0
    for run_id in ("r_pending", "r_stale", "r_timeout", "r_old", "r_decided"):
        a_pending_review(db, tmp_path, run_id)
    db.mark_review_stale("r_stale")
    db.update_approval_decision("r_timeout", "timeout")
    db.update_run("r_timeout", "timeout")
    db.update_approval_decision("r_old", "timeout")
    db.update_run("r_old", "timeout")
    with db._conn() as conn:   # timed out before TIMEOUT_HOLD_DAYS: no longer waiting
        conn.execute("UPDATE runs SET updated_at = '2000-01-01T00:00:00+00:00' WHERE run_id = 'r_old'")
    db.update_approval_decision("r_decided", "rejected")
    db.update_run("r_decided", "rejected")
    seen = _statements(monkeypatch)
    assert control.reviews_waiting_count(db) == 3
    counted = [s for s in seen if s.lstrip().upper().startswith("SELECT")]
    assert len(counted) == 1 and "script_payload" not in counted[0], seen
    assert both() == 3


def test_review1_home_is_checked_every_few_seconds_not_every_tick(db, tmp_path, monkeypatch):
    """Finding 1: the renderer's 1-second ticks ask D-13 every REVIEWS_SECONDS, and a review that arrives is counted
    on home within that time."""
    from src import telegram_layout
    bot, fake, dash, a_pending_review = _home_with_one_review(db, tmp_path, monkeypatch)
    asked = []
    real = bot.draw_reviews_dashboard
    monkeypatch.setattr(bot, "draw_reviews_dashboard", lambda now=None: asked.append(now) or real(now))
    a_pending_review(db, tmp_path, "run_two", expires=1_900_000_000.0)
    t0 = bot.layout._reviews_checked
    for second in range(1, 11):
        bot.layout.draw_reviews(t0 + second)
    assert telegram_layout.REVIEWS_SECONDS <= 3.0
    assert asked == [t0 + 3, t0 + 6, t0 + 9]
    assert _reviews_button(fake, bot, dash) == ["🎬 Reviews (2)"]


def test_review2_inline_kick_never_draws_reviews_but_a_plain_tick_does(db, tmp_path, monkeypatch):
    """Finding 2 (5d38ace6): a sender's inline kick (no renderer thread) never draws the Reviews redraw in its own
    thread; the renderer's next tick does."""
    bot, fake, dash, a_pending_review = _home_with_one_review(db, tmp_path, monkeypatch)
    calls = []
    real = bot.draw_reviews_dashboard
    monkeypatch.setattr(bot, "draw_reviews_dashboard", lambda now=None: calls.append(now) or real(now))
    a_pending_review(db, tmp_path, "run_two", expires=1_900_000_000.0)
    bot.layout._last_edit = 0.0
    bot.layout.kick()            # a sender's inline tick
    assert calls == []
    assert getattr(bot.layout._inline, "sender", None) is False
    bot.layout.tick(force=True)  # the renderer's tick
    assert len(calls) == 1
    assert _reviews_button(fake, bot, dash) == ["🎬 Reviews (2)"]


def test_review2_a_refused_redraw_is_not_asked_again_within_30_seconds(db, tmp_path, monkeypatch):
    """Finding 2 (storm guard): a redraw show_dashboard refuses (its expect: the panel moved on) is asked once per
    REVIEWS_REDRAW_SECONDS, not on every check."""
    import time
    bot, fake, dash, a_pending_review = _home_with_one_review(db, tmp_path, monkeypatch)
    asked = []
    monkeypatch.setattr(bot, "show_dashboard", lambda *a, **k: asked.append(k.get("expect")) or None)
    a_pending_review(db, tmp_path, "run_two", expires=1_900_000_000.0)
    t = time.time()
    for i in range(5):
        bot.draw_reviews_dashboard(t + i)
    assert len(asked) == 1
    bot.draw_reviews_dashboard(t + bot.REVIEWS_REDRAW_SECONDS + 1)
    assert len(asked) == 2


class _Flaky:
    """Telegram answering the dashboard's editMessageText with a passing error (a 502): `fail` more times (-1:
    always). Other requests reach the fake as they are."""

    def __init__(self, fake, fail=-1, only=None, error="HTTP 502 Bad Gateway"):
        self.fake, self.fail, self.only, self.error = fake, fail, only, error

    def __call__(self, method, timeout=30, **kw):
        data = dict(kw.get("data") or {})
        if (method == "editMessageText" and self.fail != 0
                and (self.only is None or self.only in str(data.get("text", "")))):
            self.fail -= 1 if self.fail > 0 else 0
            self.fake.calls.append((method, data))
            raise RuntimeError(f"Telegram editMessageText failed: {self.error}")
        return self.fake(method, timeout=timeout, **kw)


def _edits(fake):
    return [c for c in fake.calls if c[0] == "editMessageText"]


def test_review3_one_passing_error_then_home_shows_the_count_within_30_seconds(db, tmp_path, monkeypatch):
    """Round 2, R2-1: D-13's edit gets one 502, then Telegram is healthy and nothing else changes. The renderer's
    checks draw home again within REVIEWS_REDRAW_SECONDS; no dashboard is posted, the layout is not re-posted."""
    import time
    bot, fake, dash, a_pending_review = _home_with_one_review(db, tmp_path, monkeypatch)
    monkeypatch.setattr(bot, "_api", _Flaky(fake, fail=1))
    rebuilds = []
    monkeypatch.setattr(bot.layout, "rebuild", lambda *a, **k: rebuilds.append(a))
    a_pending_review(db, tmp_path, "run_two", expires=1_900_000_000.0)
    fake.calls.clear()
    t = time.time() + 10
    for second in range(0, 40):
        bot.layout.draw_reviews(t + second)
        bot._repost_if_asked()
        if _reviews_button(fake, bot, dash) == ["🎬 Reviews (2)"]:
            break
    assert _reviews_button(fake, bot, dash) == ["🎬 Reviews (2)"]
    assert second <= bot.REVIEWS_REDRAW_SECONDS + 3, second
    assert len(_edits(fake)) == 2                                          # the failed one, then the retry
    assert not [c for c in fake.calls if c[0].startswith("send")]
    assert rebuilds == [] and getattr(bot, "_repost_from", None) is None


def test_review3_a_lasting_passing_error_is_tried_once_per_30_seconds_and_never_posts(db, tmp_path, monkeypatch):
    """R2-1: Telegram keeps answering 502. At most one edit per REVIEWS_REDRAW_SECONDS, never a sendMessage or a
    re-post; once it is healthy, home shows the count."""
    import time
    bot, fake, dash, a_pending_review = _home_with_one_review(db, tmp_path, monkeypatch)
    flaky = _Flaky(fake)
    monkeypatch.setattr(bot, "_api", flaky)
    rebuilds = []
    monkeypatch.setattr(bot.layout, "rebuild", lambda *a, **k: rebuilds.append(a))
    a_pending_review(db, tmp_path, "run_two", expires=1_900_000_000.0)
    fake.calls.clear()
    t = time.time() + 10
    for second in range(0, 300):
        bot.layout.draw_reviews(t + second)
        bot._repost_if_asked()
    assert 1 < len(_edits(fake)) <= 300 / bot.REVIEWS_REDRAW_SECONDS + 1, len(_edits(fake))
    assert not [c for c in fake.calls if c[0].startswith("send")]
    assert rebuilds == [] and getattr(bot, "_repost_from", None) is None
    assert db.get_setting("telegram_dashboard_id") == str(dash)
    flaky.fail = 0
    for second in range(300, 340):
        bot.layout.draw_reviews(t + second)
    assert _reviews_button(fake, bot, dash) == ["🎬 Reviews (2)"]


def test_review3_a_dashboard_gone_is_not_posted_again_nor_retried(db, tmp_path, monkeypatch):
    """Finding 3 and R2-1: the dashboard's message was deleted; D-13's edit is told "message to edit not found". The
    automatic redraw posts nothing and asks Telegram no more (the operator's next screen replaces it, QF-206: the
    control below), not even when the count changes again."""
    import time
    bot, fake, dash, a_pending_review = _home_with_one_review(db, tmp_path, monkeypatch)
    rebuilds = []
    monkeypatch.setattr(bot.layout, "rebuild", lambda *a, **k: rebuilds.append(a))
    fake.messages.pop(bot._current_panel(dash))
    tried = []
    real = bot.edit_message_text
    monkeypatch.setattr(bot, "edit_message_text", lambda *a, **k: tried.append(a[0]) or real(*a, **k))
    a_pending_review(db, tmp_path, "run_two", expires=1_900_000_000.0)
    fake.calls.clear()
    t = time.time() + 10
    for second in range(0, 120):
        bot.layout.draw_reviews(t + second)
        bot._repost_if_asked()
    a_pending_review(db, tmp_path, "run_three", expires=1_900_000_000.0)
    for second in range(120, 240):
        bot.layout.draw_reviews(t + second)
        bot._repost_if_asked()
    assert len(_edits(fake)) == 1, _edits(fake)
    assert len(tried) == 1, tried                                          # not even tried again inside the bot
    assert not [c for c in fake.calls if c[0].startswith("send")]
    assert rebuilds == [] and getattr(bot, "_repost_from", None) is None


def test_review3_qf115_one_passing_error_then_the_count_replaces_counting(db, monkeypatch, slow_pools):
    """R2-1 for QF-115: the startup card says "counting photo sets…"; the counted redraw's edit gets one 502. The
    renderer's tick draws the count after REVIEWS_REDRAW_SECONDS, in place (no second dashboard).

    The count is held until the dashboard is posted (the fixture's gate and no clock: it ends only when the gate is
    set): its end then has one redraw, the listener's, and that one gets the 502. A count ending while the dashboard
    is being posted has two
    (test_review3_qf115_a_count_ending_while_the_dashboard_is_posted_is_drawn_exactly_twice, below)."""
    from test_qf115_startup_pool_count import counted, make_bot, start

    from src import config, notice_conditions
    monkeypatch.setattr(config, "TELEGRAM_CLEAN_CHAT", True)
    monkeypatch.setattr(notice_conditions, "current", lambda db_: [])
    slow_pools["delay"] = None   # no clock: the count ends when the gate is set (the fixture sets it at its end)
    bot, fake = make_bot(db, monkeypatch)
    monkeypatch.setattr(bot, "_api", _Flaky(fake, fail=1, only="with photos ready"))
    start(db, bot)               # show_dashboard's own check is over: the sets are still being counted
    slow_pools["gate"].set()
    counted()
    dash = int(db.get_setting("telegram_dashboard_id"))
    assert "counting photo sets…" in fake.messages[dash]["text"]            # the redraw's edit failed
    retry_at = getattr(bot, "_counted_retry_at", None)
    assert isinstance(retry_at, float)
    bot.layout.clock = lambda: retry_at - 1.0
    bot.layout.tick()
    assert "counting photo sets…" in fake.messages[dash]["text"]            # paced: not before its time
    bot.layout.clock = lambda: retry_at + 0.1
    bot.layout.tick()
    assert "with photos ready" in fake.messages[dash]["text"]
    assert "🟢 Bot started" in fake.messages[dash]["text"]
    assert sum(1 for m, d in fake.calls if m == "sendMessage" and "RELIC" in d.get("text", "")) == 1


def test_review3_qf115_a_count_ending_while_the_dashboard_is_posted_is_drawn_exactly_twice(db, monkeypatch, slow_pools):
    """QF-115 has two callers of the counted redraw at startup: the count's listener (the counter's thread) and
    show_dashboard's own check after posting (the calling thread). When the count ends after the dashboard's message
    is stored and before that check, both draw. Tolerated as it is (2026-12-14): exactly two attempts, one from each
    caller, the same card, in place. Here the first gets a 502 and the second follows at once, not
    REVIEWS_REDRAW_SECONDS later. This test holds today's behaviour, not a wish: a change that makes the redraw
    single-flight (or paces the second attempt) fails it, and must update it knowingly.

    The ordering is forced by events: the count is held by the fixture's gate (no clock) until the calling thread
    is at its check, and the check waits until the counter's thread (its listener's draw too) has ended."""
    import time

    from test_qf115_startup_pool_count import counted, make_bot, start

    from src import config, control, notice_conditions
    monkeypatch.setattr(config, "TELEGRAM_CLEAN_CHAT", True)
    monkeypatch.setattr(notice_conditions, "current", lambda db_: [])
    slow_pools["delay"] = None   # no clock: the count ends when the gate is set (the fixture sets it at its end)
    bot, fake = make_bot(db, monkeypatch)
    monkeypatch.setattr(bot, "_api", _Flaky(fake, fail=1, only="with photos ready"))
    draws, between = [], {}
    real_draw, real_check = bot.draw_counted_dashboard, bot._counted_meanwhile
    monkeypatch.setattr(bot, "draw_counted_dashboard",
                        lambda: draws.append(threading.current_thread().name) or real_draw())

    def check(text):
        if threading.current_thread() is threading.main_thread() and not between:
            dash = int(db.get_setting("telegram_dashboard_id"))             # the dashboard's message is stored
            between["counting"] = control.counting()
            slow_pools["gate"].set()
            counted()                                                       # the count ends; its listener has drawn
            between.update(ended=not control.counting(), draws=list(draws), text=fake.messages[dash]["text"],
                           retry_at=getattr(bot, "_counted_retry_at", None))
        return real_check(text)
    monkeypatch.setattr(bot, "_counted_meanwhile", check)
    start(db, bot)
    counted()
    assert between["counting"] is True and between["ended"] is True         # the ordering this test is about
    # the listener's draw came first: its edit got the 502, the counting line stayed and a paced retry was set
    assert between["draws"] == ["photo-set-count"]
    assert "counting photo sets…" in between["text"] and isinstance(between["retry_at"], float)
    # then show_dashboard's own check drew too: two redraws, one from each caller, and no more
    assert draws == ["photo-set-count", "MainThread"]
    dash = int(db.get_setting("telegram_dashboard_id"))
    counted_edits = [c for c in _edits(fake) if "with photos ready" in c[1].get("text", "")]
    assert len(counted_edits) == 2 and {int(c[1]["message_id"]) for c in counted_edits} == {dash}
    final = fake.messages[dash]["text"]
    assert "📋 Queue: 3 topics · 3 with photos ready" in final and "counting photo sets…" not in final
    assert "🟢 Bot started" in final
    assert sum(1 for m, d in fake.calls if m == "sendMessage" and "RELIC" in d.get("text", "")) == 1
    # the paced retry's state: the second draw went through, so nothing is left to retry and the tick asks no more
    assert getattr(bot, "_counted_retry_at", None) is None and getattr(bot, "_counted_due", False) is False
    edits = len(_edits(fake))
    later = time.time() + 2 * bot.REVIEWS_REDRAW_SECONDS
    bot.layout.clock = lambda: later
    bot.layout.tick()
    assert len(_edits(fake)) == edits and draws == ["photo-set-count", "MainThread"]
    assert fake.messages[dash]["text"] == final
    assert getattr(bot, "_repost_from", None) is None


def test_review3_qf115_a_dashboard_gone_is_not_retried(db, monkeypatch, slow_pools):
    """R2-1 for QF-115: the counted redraw is told "message to edit not found": no retry is scheduled, nothing is
    posted (the operator's next screen replaces it, QF-206)."""
    import time

    from test_qf115_startup_pool_count import counted, make_bot, start

    from src import config, notice_conditions
    monkeypatch.setattr(config, "TELEGRAM_CLEAN_CHAT", True)
    monkeypatch.setattr(notice_conditions, "current", lambda db_: [])
    slow_pools["delay"] = 0.3
    bot, fake = make_bot(db, monkeypatch)
    monkeypatch.setattr(bot, "_api", _Flaky(fake, only="with photos ready",
                                            error="HTTP 400 Bad Request: message to edit not found"))
    rebuilds = []
    monkeypatch.setattr(bot.layout, "rebuild", lambda *a, **k: rebuilds.append(a))
    start(db, bot)
    counted()
    assert getattr(bot, "_counted_retry_at", None) is None
    edits = len(_edits(fake))
    later = time.time() + 2 * bot.REVIEWS_REDRAW_SECONDS   # past any retry's time (well inside the layout's age rule)
    bot.layout.clock = lambda: later
    bot.layout.tick()
    assert len(_edits(fake)) == edits
    assert sum(1 for m, d in fake.calls if m == "sendMessage" and "RELIC" in d.get("text", "")) == 1
    assert getattr(bot, "_repost_from", None) is None


def test_review3_control_an_operator_dashboard_still_replaces_a_gone_panel(db, tmp_path, monkeypatch):
    """The operator's own dashboard draw keeps QF-206's repair: a gone panel is posted again in order."""
    bot, fake, dash, _ = _home_with_one_review(db, tmp_path, monkeypatch)
    rebuilds = []
    monkeypatch.setattr(bot.layout, "rebuild", lambda *a, **k: rebuilds.append(a))
    fake.messages.pop(bot._current_panel(dash))
    bot.show_dashboard()
    assert rebuilds == [("dashboard",)]


def test_review4_a_lineage_error_names_the_file_never_its_path():
    """Finding 4: lineage.derived_original's two errors carry whole paths; the card names the file only, and any
    other issue has its absolute paths cut to file names (Windows, UNC and POSIX)."""
    from src.credits import plain_ledger_issue
    win = "C:\\Users\\Some One\\output\\run_x\\graphics\\retimed\\graphic_map.x2.00.mp4"
    posix = "/home/someone/output/run_x/graphics/graphic_map.mp4"
    for path in (win, posix):
        said = plain_ledger_issue(f"Stale derivation record: {path}")
        assert said.startswith(f"the record of how {path.replace(chr(92), '/').rsplit('/', 1)[1]} was made")
        assert "output" not in said and "Some One" not in said and "someone" not in said
        said = plain_ledger_issue(f"Changed or missing original of graphic_map.x2.00.mp4: {path}")
        assert said.startswith("the original that graphic_map.x2.00.mp4 was drawn from (graphic_map")
        assert "output" not in said and "Some One" not in said and "someone" not in said
    assert plain_ledger_issue(f"Unreadable credits: {win}: bad JSON") == (
        "Unreadable credits: graphic_map.x2.00.mp4: bad JSON")
    assert plain_ledger_issue(f"Unreadable credits: {posix}: bad JSON") == (
        "Unreadable credits: graphic_map.mp4: bad JSON")
    assert plain_ledger_issue("Unreadable c.json at \\\\host\\share\\run\\c.json, and/or 1/2 more") == (
        "Unreadable c.json at c.json, and/or 1/2 more")


def test_review4_prose_slashes_are_not_paths():
    """Round 2, R2-2: a POSIX path's folders never hold spaces and never start at a bare " / ": prose with slashes is
    left as written, while a path in the same text is still cut to its file name."""
    from src.credits import plain_ledger_issue, scrub_paths
    for prose in ("CC BY-SA 4.0 / attribution / share-alike required",
                  "licence CC BY-SA 4.0 / attribution / share-alike required",
                  "photo 1 / 3 and photo 2 / 3 differ", "ratio 4 /5 vs 3 /4", "Kind /retimed_draw/ not accepted",
                  "16:9 / 9:16", "and/or 1/2", "see https://example.org/a/b.html"):
        assert scrub_paths(prose) == prose
        assert plain_ledger_issue(prose) == prose
    assert scrub_paths("CC BY-SA 4.0 / attribution / see /home/someone/run_x/c.json") == (
        "CC BY-SA 4.0 / attribution / see c.json")


def test_review4_a_stale_derivation_record_on_the_card_shows_no_path(run):
    """Finding 4, real files: the faster draw changed after its derivation record was written. The ledger's issue
    names its whole path; the release gate's line names the file only."""
    import json as _json

    from src.video_qa import provenance_problems
    faster = run["rendered"][1]
    with open(faster, "ab") as stream:
        stream.write(b"\0")
    ledger = run["ledger"]()
    issues = _json.loads(ledger.read_text(encoding="utf-8"))["issues"]
    assert any(i.startswith("Stale derivation record: ") and str(run["dir"].parent) in i for i in issues), issues
    said = provenance_problems(ledger)["problems"]
    assert any(f"the record of how {faster.name} was made" in line for line in said), said
    assert not any(str(run["dir"].parent) in line or "\\" in line for line in said), said


def test_review5_the_advice_is_said_once_and_the_rest_is_counted_right(tmp_path):
    """Finding 5: three or more issues say "A new render is needed" once, after the last issue shown, and the Blocked
    line's "(and N more)" is the real number of issues left out."""
    import json as _json

    from src import release
    from src.hold_advice import REVIEW
    from src.video_qa import provenance_problems
    issues = [f"Planned picture graphic_{n}.mp4 is not in the master" for n in range(5)]
    ledger = tmp_path / "provenance.json"
    ledger.write_text(_json.dumps({"status": "failed", "issues": issues}), encoding="utf-8")
    problems = provenance_problems(ledger)["problems"]
    assert problems == ["the planned picture graphic_0.mp4 is not in the video.",
                        "the planned picture graphic_1.mp4 is not in the video.",
                        "the planned picture graphic_2.mp4 is not in the video. Re-render the video.",
                        "and 2 more open issue(s) in its source record"]
    report = {"status": "fail", "dry_run": False, "checks": [{"name": "provenance", "status": "fail",
                                                               "detail": problems}]}
    [line] = release.plain_block_reasons(report, surface=REVIEW)
    assert line.count("A new render is needed") == 1
    assert line.endswith("A new render is needed: Regenerate makes one. (and 2 more)"), line
    ledger.write_text(_json.dumps({"status": "failed", "issues": issues[:3]}), encoding="utf-8")
    report["checks"][0]["detail"] = provenance_problems(ledger)["problems"]
    [line] = release.plain_block_reasons(report, surface=REVIEW)
    assert line.count("A new render is needed") == 1 and "more)" not in line, line
    report["checks"][0]["detail"] = ["a", "b", "c", "d", "e"]          # a list without its own count: as before
    assert release.plain_block_reasons(report)[0] == "Source files: a; b; c (and 2 more)"
