"""Story images are retired (owner ruling, 2026-12-24; src/story_retired.py): nothing writes, draws, reviews, books or
posts one, and an episode an earlier release made still loads, approves, posts and re-renders with its Story copy
ignored."""
import copy
import inspect
import json
from datetime import UTC, datetime, timedelta
from pathlib import Path
from types import SimpleNamespace

import pytest

import main
from src import fact_evidence, figure_gate, notifications, posting_view, script_engine, story_retired
from src.models import ScriptPackage
from src.publication_lock import PHOTO_CLAIM_LOCK, publication_lock
from tests.test_carousel_waits_for_graphics_2026_11_02 import (
    test_the_carousel_waits_for_the_graphics_posters as _render_a_run,
)

SLIDES = [
    {"kicker": "Harbour works", "line1": "WAVES BROKE", "line2": "THE WALL", "body": "It took every storm."},
    {"kicker": "What held", "line1": "12 METRES", "line2": "OF STONE", "body": "Clay kept the water out."}]
EARLIER = {"title": "The harbour wall", "narration_script": "Waves cannot break this wall. It is 12 metres high.",
           "caption": "A wall by the sea.", "first_comment": "Seen it?", "youtube_title": "The wall",
           "thumbnail": {"line1": "THE WALL", "line2": "HELD"}, "story_slides": SLIDES,
           "carousel_slides": [{"heading": "The wall", "body": "It is 12 metres high."}],
           "poll": {"question": "Wall or dyke?", "options": ["Wall", "Dyke"]}, "share_line": "Send this on."}


# ------------------------------------------------------------------ an earlier release's episode
def test_an_earlier_script_keeps_its_signature_and_a_new_one_signs_no_story():
    """The fact review of a booked episode is bound to these bytes (rc89 and rc90 computed the same value)."""
    assert fact_evidence.public_fingerprint(EARLIER) == (
        "0bacb5f715fb6a82838be433230de4e132a2220a431895d986f99723451c21b8")
    new = {k: v for k, v in EARLIER.items() if k != "story_slides"}
    assert fact_evidence.public_fingerprint(new) == "5fe10436e1e1090373f081a7b9795d6eac6cb2466feddeef689ed2cf5c532b33"
    changed = copy.deepcopy(EARLIER)
    changed["story_slides"][0]["body"] = "Another line."
    assert fact_evidence.public_fingerprint(changed) != fact_evidence.public_fingerprint(EARLIER)


def test_an_earlier_payload_loads_with_its_story_copy_ignored(curated_payload):
    payload = {k: v for k, v in curated_payload.items() if k in ScriptPackage.model_fields}
    loaded = ScriptPackage.model_validate({**payload, "story_slides": SLIDES})
    assert "story_slides" not in ScriptPackage.model_fields and not hasattr(loaded, "story_slides")
    assert loaded == ScriptPackage.model_validate(payload)
    # its figures stay signed as they were, and it can no longer contradict the copy that is posted
    assert "story_slides" in figure_gate.EARLIER_COPY_KEYS


def test_the_writer_is_asked_for_no_story():
    schema = json.dumps(ScriptPackage.model_json_schema())
    assert "story_slides" not in schema and "StorySlide" not in schema
    prompts = " ".join(v for k, v in vars(script_engine).items() if k.isupper() and isinstance(v, str))
    assert "story_slides" not in prompts and "Story slide" not in prompts and "Story frame" not in prompts


@pytest.mark.parametrize("row, about", [
    ({"type": "story_text_too_small", "issue": "x"}, True), ({"type": "missing_stories"}, True),
    ({"deck": "stories", "surface": "slide 1"}, True), ({"surface": "Story frame 2", "drawn": "x"}, True),
    ({"type": "text_contrast", "issue": "stories/story_01.jpg: low"}, True),
    ({"type": "text_contrast", "issue": "carousel/slide_01.jpg: low"}, False),
    ({"type": "blank_card", "card": "story_01_hook.jpg"}, True),
    ({"type": "corrupt_card", "card": "story_2.png"}, True),
    ({"type": "non_standard_aspect_ratio", "card": "story_02_reveal.jpg"}, True),
    ({"type": "non_standard_aspect_ratio", "slide": "carousel_slide_02.jpg"}, False),
    ({"type": "blank_card", "card": "graphic_story_map.mp4"}, False), ({"type": "blank_card", "card": "story"}, False),
    ({"type": "other", "issue": "the story drags"}, False), ({"surface": "cover"}, False), ("story", False)])
def test_a_finding_about_the_story_pictures_is_told_from_the_rest(row, about):
    assert story_retired.about_story(row) is about


def test_an_earlier_release_report_is_read_without_its_story_checks():
    checks = [{"name": "facts", "status": "pass"}, {"name": "story_credits", "status": "fail", "detail": "x"}]
    report = {"status": "fail", "checks": checks}
    assert story_retired.without_checks(report) == {"status": "pass", "checks": checks[:1]}
    assert report["checks"] == checks and story_retired.without_checks(None) is None
    plain = {"status": "pass", "checks": checks[:1]}
    assert story_retired.without_checks(plain) is plain


STORY_ROW = {"type": "story_text_too_small", "severity": "major", "card": "story_01_hook.jpg", "issue": "30 px"}
OTHER_ROW = {"type": "video_check", "severity": "major", "issue": "Image shows a beach", "where": "beat 2"}
NOTE = {"type": "temporal_desync", "severity": "minor", "issue": "late by 2 s"}


@pytest.mark.parametrize("name, rows, left", [
    ("visual_checks", [STORY_ROW], []), ("visual_checks", [STORY_ROW, OTHER_ROW], [OTHER_ROW]),
    ("visual_checks", [OTHER_ROW], [OTHER_ROW]),
    ("drawn_figures", ["stories/story_02_reveal.jpg (figure): '280 FT' is not signed"], []),
    ("drawn_figures", ["stories/story_02_reveal.jpg (figure): x", "carousel/carousel_slide_02.jpg (stat): y"],
     ["carousel/carousel_slide_02.jpg (stat): y"]),
    # what a cut list leaves out is not known, and a word is no proof
    ("drawn_figures", ["stories/story_02_reveal.jpg: drawn, but no layout record", "and 3 more"], ["and 3 more"]),
    ("drawn_figures", ["graphics/graphic_story_map.mp4 (figure): 'stories/story_1.jpg'"],
     ["graphics/graphic_story_map.mp4 (figure): 'stories/story_1.jpg'"]),
    ("signed_figures_agree", ["'9,600 BCE' (carousel_slides[1].body) and '9500 BCE' (story_slides[1].body)"], []),
    ("signed_figures_agree", ["'9,600 BCE' (carousel_slides[1].body) and '9500 BCE' (stat_cards[0].value)"],
     ["'9,600 BCE' (carousel_slides[1].body) and '9500 BCE' (stat_cards[0].value)"])])
def test_a_shared_check_is_held_only_by_what_is_not_about_a_story(name, rows, left):
    from src.release import blocking_checks
    report = {"status": "fail", "checks": [{"name": "facts", "status": "pass"},
                                           {"name": name, "status": "fail", "detail": rows}]}
    out = story_retired.without_checks(report)
    assert [c["name"] for c in blocking_checks(out)] == ([name] if left else [])
    assert out["status"] == ("fail" if left else "pass")
    if left:
        assert out["checks"][1]["detail"] == left
    assert report["checks"][1]["detail"] == rows                       # the saved report is not touched


def test_the_minor_notes_beside_a_story_finding_are_kept():
    report = {"status": "fail", "checks": [{"name": "visual_checks", "status": "fail", "detail": [STORY_ROW],
                                            "notes": [NOTE]}]}
    (check,) = story_retired.without_checks(report)["checks"]
    assert check == {"name": "visual_checks", "status": "pass", "detail": [NOTE], "minor": True}


def test_a_waiting_review_held_by_a_story_finding_alone_can_be_approved(db, tmp_path, monkeypatch):
    from src import config
    from tests.test_ui01e_review_panel import a_review, caption, deliver, labels, make_bot
    monkeypatch.setattr(config, "TELEGRAM_CLEAN_CHAT", True)
    bot, fake = make_bot(db, monkeypatch)
    root, payload = a_review(db, tmp_path, monkeypatch, "old")
    path = root / "release_report.json"
    report = json.loads(path.read_text(encoding="utf-8"))
    row = next(c for c in report["checks"] if c["name"] == "visual_checks")
    row.update(status="fail", detail=[STORY_ROW])
    report["status"] = "fail"
    path.write_text(json.dumps(report), encoding="utf-8")
    from src import release
    release._ui01e_reports[str(root)] = report
    mid = deliver(bot, db, root, payload, "old")
    assert labels(fake, mid)[0] == ["Approve & post · Topic 1"] and "30 px" not in caption(fake, mid)


# ------------------------------------------------------------------ the bookings still open at the upgrade
def _booked(db, tmp_path, status, run_id="old", kind="story"):
    topic = db.list_all_topics()[0]["id"]
    if not db.get_run(run_id):
        db.create_run(run_id, topic)
        db.update_run(run_id, "published", master_video_path=tmp_path / run_id / "m.mp4", script_payload=EARLIER)
    due = (datetime.now(UTC) - timedelta(minutes=1)).isoformat()
    return db.add_scheduled_post(run_id, kind, due, ["a.jpg"], status=status)


def _row(db, post_id):
    with db._conn() as conn:
        row = dict(conn.execute("SELECT * FROM scheduled_posts WHERE id = ?", (post_id,)).fetchone())
    return row["status"], json.loads(row["detail_json"] or "{}")


def _activity(db):
    with db._conn() as conn:
        return [r[0] for r in conn.execute("SELECT payload FROM audit_log WHERE action = 'Story booking' ORDER BY id")]


def test_open_story_bookings_are_cancelled_once_logged_and_ask_nothing(db, tmp_path):
    open_ones = [_booked(db, tmp_path, s) for s in ("pending", "waiting", "blocked")]
    past = {s: _booked(db, tmp_path, s) for s in ("published", "failed", "unknown", "cancelled")}
    carousel = _booked(db, tmp_path, "waiting", kind="carousel")
    before = {s: _row(db, i) for s, i in past.items()}
    notifications.post(db, notifications.NEEDS, f"post-failed:{past['failed']}", "Stories not posted")
    notifications.post(db, notifications.NEEDS, f"post-failed:{carousel}", "Carousel not posted")
    story_retired.retire(db, tmp_path)
    assert [_row(db, i) for i in open_ones] == [("cancelled", {"reason": story_retired.REASON})] * 3
    assert {s: _row(db, i) for s, i in past.items()} == before          # what already ended keeps its record
    assert _row(db, carousel)[0] == "waiting"
    run = db.run_key("old")
    assert _activity(db) == [f"Story booking of run #{run} cancelled. Stories are no longer posted."] * 3
    # nothing "needs you" about a Story any more, and the other posts' items stay
    assert [n["dedupe_key"] for n in notifications.open_items(db)] == [f"post-failed:{carousel}"]
    story_retired.retire(db, tmp_path)
    assert story_retired.cancel_bookings(db) == 0 and len(_activity(db)) == 3   # once


def test_an_upload_an_ended_process_left_is_of_unknown_outcome(db, tmp_path):
    post = _booked(db, tmp_path, "posting")
    with publication_lock(db.db_path, PHOTO_CLAIM_LOCK + str(post)):   # still uploading: left alone
        assert story_retired.cancel_bookings(db) == 0 and _row(db, post)[0] == "posting"
    assert story_retired.cancel_bookings(db) == 1
    status, detail = _row(db, post)
    assert status == "unknown" and detail["error"] == story_retired.UNANSWERED
    assert "outcome unknown" in _activity(db)[0] and notifications.open_items(db) == []


def test_the_posting_pass_cancels_a_story_booked_since_and_posts_none(db, tmp_path):
    """A booking an earlier release's process wrote after this one started (or a rollback left) is taken at a pass."""
    post = _booked(db, tmp_path, "pending")
    c = main.PipelineCoordinator.__new__(main.PipelineCoordinator)
    c.db, c.schedule_posts, c.only_promoted, c.notices = db, True, False, []
    c._alert = lambda text, **k: c.notices.append(text)
    c.publisher = SimpleNamespace(publish_photos=lambda *a, **k: pytest.fail("a Story was posted"))
    c._post_due(datetime.now(UTC))
    assert _row(db, post)[0] == "cancelled" and c.notices == []


@pytest.mark.parametrize("status", ["failed", "unknown", "cancelled"])
def test_an_ended_story_booking_offers_no_action_and_a_stale_tap_posts_nothing(db, tmp_path, status):
    from src import control
    post = _booked(db, tmp_path, status)
    text, keys = control.posting_episode(db, "old")
    data = [b.get("callback_data", "") for row in keys or [] for b in row]
    assert "Stories" in text                                                 # its history is kept
    assert not [d for d in data if str(post) in d.split(":")[1:]]
    c = main.PipelineCoordinator.__new__(main.PipelineCoordinator)
    c.db = db
    c.publisher = SimpleNamespace(publish_photos=lambda *a, **k: pytest.fail("a Story was posted"))
    reply = c.retry_post(post)                                               # the button on a card already sent
    assert isinstance(reply, str) and "posted." not in reply and _row(db, post)[0] == status


@pytest.mark.parametrize("carousel", [True, False])
def test_past_story_views_are_in_no_carousel_total(db, carousel):
    from src import audience, control
    now = datetime.now(UTC)
    db.create_run("run_m", db.list_all_topics()[0]["id"])
    db.update_run("run_m", "published", script_payload={"title": "The harbour wall"})
    audience.ensure_schema(db)
    rows = [("instagram_story1", "story", 300)] + ([("instagram_carousel", "1d", 40)] if carousel else [])
    with db._conn() as conn:
        for platform, snapshot, views in rows:
            conn.execute("INSERT INTO audience_metrics (run_id, platform, snapshot, source, metrics_json, fetched_at) "
                         "VALUES ('run_m', ?, ?, 'instagram-graph', ?, ?)",
                         (platform, snapshot, json.dumps({"views": views}), now.isoformat()))
    text, _ = control.analytics_overview(db, now)
    line = next(x for x in text.split("\n") if "<b>Carousels</b>" in x)
    assert ("1 of 1 measured, 40 views" in line) if carousel else line.endswith("no data yet"), line
    page, _ = control.analytics_platform(db, "carousels", now=now)
    assert "story 1" in page and "300" in page                             # its own row stays, under its own name
    assert ("1 video measured" in page) is carousel


def test_a_past_story_says_its_end_once_and_asks_for_no_check(db, tmp_path):
    from src import control
    _booked(db, tmp_path, "pending"), _booked(db, tmp_path, "posting", run_id="cut")
    assert story_retired.cancel_bookings(db) == 2
    assert control.posting_episode(db, "old")[0].count(story_retired.REASON) == 1
    text = control.posting_episode(db, "cut")[0] + control.posting_panel(db)[0]
    assert "check the platform" not in text and "not known whether it posted" in text
    # the other posts keep their words: there is something to check and to answer
    _booked(db, tmp_path, "unknown", run_id="other", kind="carousel")
    assert "check the platform" in control.posting_episode(db, "other")[0]


# ------------------------------------------------------------------ an edit rc90 left half way
@pytest.mark.parametrize("kept", [True, False])
def test_a_half_made_story_edit_is_finished(db, tmp_path, kept):
    run_dir = tmp_path / "run_x"
    for name, text in (("stories", "new"), ("stories_edit_before", "before"), ("stories_edit_new", "staged")):
        (run_dir / name).mkdir(parents=True)
        (run_dir / name / "story_01.jpg").write_text(text, encoding="utf-8")
    (run_dir / "stories_edit.json").write_text(json.dumps({"story_slides": SLIDES}), encoding="utf-8")
    db.create_run("run_x", db.list_all_topics()[0]["id"])
    db.update_run("run_x", "pending_approval", script_payload=EARLIER if kept else {"story_slides": SLIDES[:1]})
    assert story_retired.settle_edits(db, tmp_path) == 1
    assert (run_dir / "stories" / "story_01.jpg").read_text(encoding="utf-8") == ("new" if kept else "before")
    assert sorted(p.name for p in run_dir.iterdir()) == ["stories"]
    assert story_retired.settle_edits(db, tmp_path) == 0


def test_a_caption_sent_with_story_lines_is_refused():
    sent = "A wall by the sea.\n\nstory 1 line 1: NO WAVE\nstory 1 sentence: It held."
    assert story_retired.EDIT_LINE.search(sent)
    assert not story_retired.EDIT_LINE.search("The story of 1 line: a wall.\nstory: it held.")
    assert "Story pictures" in story_retired.EDIT_REFUSED


# ------------------------------------------------------------------ a Reel's retry and its carousel
@pytest.mark.parametrize("status, reason, standing", [
    ("waiting", None, "live"), ("published", None, "live"), ("posting", None, "live"),
    ("cancelled", "cancelled by the operator", "settled"), ("failed", None, "settled"),
    ("cancelled", main.CANCELLED_WITH_REEL, None)])
def test_a_reel_retry_books_the_carousel_only_when_none_stands(db, tmp_path, status, reason, standing):
    post = _booked(db, tmp_path, status, kind="carousel")
    if reason:
        db.update_scheduled_post(post, status, detail={"reason": reason})
    assert posting_view.carousel_standing(db, "old") == standing


# ------------------------------------------------------------------ no Story step anywhere
def test_a_run_drawn_reviewed_approved_and_posted_has_no_story_step(db, monkeypatch, tmp_path, curated_payload):
    """The render stage, the review card, the approval and the posting passes, every provider a stub."""
    from tests.test_ui01e_review_panel import a_review, deliver, make_bot
    _render_a_run(db, monkeypatch, tmp_path, curated_payload)          # draws a run and leaves its folder
    assert not (tmp_path / "stories").exists()
    companion = json.loads((tmp_path / "companion_posting.json").read_text(encoding="utf-8"))
    assert "story" not in json.dumps(sorted(companion)).lower()
    bot, fake = make_bot(db, monkeypatch)
    root, payload = a_review(db, tmp_path, monkeypatch, "rev", slides=1)
    deliver(bot, db, root, payload, "rev")
    said = json.dumps([m for m in fake.messages.values()], default=str, ensure_ascii=False)
    assert "Stories" not in said and "Story" not in said
    assert not [u for u in fake.uploads if "story" in str(u).lower()]
    monkeypatch.setattr("src.release.require_release", lambda *a, **k: {"status": "pass"})
    c = main.PipelineCoordinator(db, schedule_posts=True)
    alerts, posted = [], []
    c._alert = lambda text, *a, **k: alerts.append(text)
    now = datetime(2026, 10, 13, 13, 30, tzinfo=UTC)
    assert c.schedule_run("rev", now=now)["status"] == "scheduled"
    assert "story" not in {p["kind"] for p in db.list_scheduled_posts()}

    def publish_run(run_id, dry_run=False, previous_status="queued"):
        posted.append("reel")
        db.update_run(run_id, "published")
        return {"status": "published"}
    monkeypatch.setattr(c, "publish_run", publish_run)
    monkeypatch.setattr(c.publisher, "publish_photos",
                        lambda run_id, tid, kind, files, **k: posted.append(kind) or {"status": "published"})
    due = datetime.fromisoformat(next(p["due_at"] for p in db.list_scheduled_posts() if p["kind"] == "reel"))
    for minutes in (1, 46, 120):
        c.post_due(now=due + timedelta(minutes=minutes))
    assert posted == ["reel"]
    assert not [t for t in alerts if "Stories" in t or "Story" in t], alerts


def test_no_module_keeps_a_way_to_draw_or_book_a_story():
    from src import multi_format, post_schedule, release, telegram_bot
    assert "story" not in main.REEL_FOLLOWERS and "story" not in main.PHOTO_UPLOAD_NAME
    for module in (multi_format, post_schedule, release, telegram_bot):
        left = [n for n in dir(module) if n.lower().startswith(("story_", "_story", "generate_story"))]
        assert left in ([], ["story_retired"]), (module.__name__, left)
    assert "add_scheduled_post(run_id, \"story\"" not in inspect.getsource(main)


def test_the_docs_say_what_a_rollback_does_to_stories_and_list_them_nowhere_else():
    docs = Path(__file__).resolve().parent.parent / "docs"
    guide = " ".join((docs / "deployment.md").read_text(encoding="utf-8").split())
    after = guide.split("After a rollback from rc91 to rc89", 1)[1][:700]
    assert "Book again" in after and "Retry Reel" in after and "books its Stories again" in after
    assert "stories" not in (docs / "implementation-status.md").read_text(encoding="utf-8").lower()
