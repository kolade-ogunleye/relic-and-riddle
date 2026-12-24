"""rc90: Edit text changes the words on the drawn Stories, and draws only the Stories again.

Before, a Story whose line said the opposite of its narration could only be fixed by a new version (voice, music,
pictures). Every checker here is a stub over the real scope and stamp; the frames are drawn by the real renderer."""
import hashlib
import json
import re
from pathlib import Path
from types import SimpleNamespace

import numpy as np
import pytest
from PIL import Image

import main
from src import edit_refusal, fact_evidence, fact_sheet, story_edit, trace_check
from src.control import edit_prompt, make_command_handler
from src.multi_format import MultiFormatGenerator
from src.publisher import MetaPublisher
from src.release import story_frames
from src.telegram_state import review_fingerprint
from tests.conftest import stamp_as_checked
from tests.test_telegram_release_safety import click, offline_bot, ready_review

SHEET = {"topic_id": "t", "facts": [
    {"id": "F1", "statement": "The harbour wall is 12 metres high.", "kind": "number", "disputed": False, "hedge": "",
     "evidence": [{"url": "https://example.org/x", "quote": "The wall is 12 metres high."}]}]}
RULES = "144d754f7bf329d550b82ffd01b4a560a9b74b4bf93652e16cd75085049f0202"   # 5618fc53's
SLIDES = [
    {"kicker": "Harbour works", "line1": "WAVES BROKE", "line2": "THE WALL", "body": "The wall took every storm."},
    {"kicker": "What held", "line1": "STONE ON", "line2": "CLAY", "body": "Clay behind the stone kept water out."},
    {"kicker": "Your turn", "line1": "WALL OR", "line2": "DYKE?", "body": "Which one would you build?"}]


def _payload():
    return {"title": "The harbour wall", "caption": "A wall by the sea.\n\n#History", "first_comment": "Seen it?",
            "narration_script": "Waves cannot break this wall. It is 12 metres high.", "hashtags": ["#History"],
            "guardrail_passed": True, "story_slides": [dict(s) for s in SLIDES],
            "self_healing": {"score": 85, "issues": [
                {"type": "story_text_too_small", "severity": "major", "card": "story_01_hook.jpg", "issue": "old"},
                {"type": "other", "severity": "minor", "issue": "kept"}], "atomic_breakdown": {"stories": {"issues": [
                    {"type": "story_text_too_small", "severity": "major", "card": "story_01_hook.jpg",
                     "issue": "old"}]}}}}


@pytest.fixture(scope="module")
def drawn(tmp_path_factory):
    """One run folder with its two Story frames drawn by the real renderer (copied for each test)."""
    root = tmp_path_factory.mktemp("drawn")
    noise = np.random.default_rng(7).integers(60, 110, (60, 34, 3), dtype=np.uint8)
    Image.fromarray(noise).resize((1080, 1920)).save(root / "hero.jpg")
    MultiFormatGenerator().generate_story_sequence(root / "hero.jpg", _payload(), root)
    return root


@pytest.fixture
def run(db, tmp_path, monkeypatch, drawn):
    import shutil
    run_dir = ready_review(db, tmp_path)
    shutil.copytree(drawn / "stories", run_dir / "stories")
    for name in ("voiceover.mp3", "ambient_bed.wav", "thumbnail_profile_grid.jpg", "companion_posting.json"):
        (run_dir / name).write_bytes(name.encode())
    sheet = tmp_path / "sheet.json"
    sheet.write_text(json.dumps(SHEET), encoding="utf-8", newline="\n")
    monkeypatch.setattr(main, "fact_sheet_path", lambda topic_id: sheet)
    monkeypatch.setattr(fact_sheet, "used_sheet", lambda topic_id, topic, data: data)
    payload = _payload()
    stamp_as_checked(payload, sheet)
    db.update_run("review", "pending_approval", script_payload=payload)
    monkeypatch.setattr("src.release.write_release_report", lambda run: {"checks": []})
    monkeypatch.setattr("src.telegram_state.proven_review_proxy", lambda run: Path(run["master_video_path"]))
    judged = []

    def check(payload, sheet, *, only=None):
        judged.append(only)
        return True, 100.0, [{"claim": t, "where": w, "fact_ids": ["F1"], "claim_type": "domain_fact",
                              "verdict": "traced", "note": ""} for w, t in only or []], "All claims trace."

    def evidence(payload, sheet, *, only=None):
        return "pass", 100.0, [{"claim": t, "where": w, "claim_type": "domain_fact", "verdict": "supported",
                                "quote_ids": [1], "note": ""} for w, t in only or []], "Supported."
    monkeypatch.setattr(trace_check, "check", check)
    monkeypatch.setattr(trace_check, "evidence_check", evidence)
    sent = []
    c = main.PipelineCoordinator.__new__(main.PipelineCoordinator)
    c.db, c.multiformat_gen = db, MultiFormatGenerator()
    c.topic_engine = SimpleNamespace(get_topic_by_id=db.get_topic_by_id)
    c.telegram_bot = SimpleNamespace(_strip_buttons=lambda mid: None,
                                     send_approval_request=lambda *a: sent.append(review_fingerprint(db, "review")))
    c.run_dir, c.judged, c.sent = run_dir, judged, sent
    return c


def files(root):
    return {p.relative_to(root).as_posix(): hashlib.sha256(p.read_bytes()).hexdigest()
            for p in sorted(root.rglob("*")) if p.is_file()}


def slides_of(db, run_id):
    return db.get_run(run_id)["script_payload"]["story_slides"]


def slides(db):
    return slides_of(db, "review")


# ------------------------------------------------------------------ the edit
def test_a_story_line_is_changed_and_only_the_stories_are_drawn_again(run, db):
    before, old = files(run.run_dir), db.get_run("review")["script_payload"]
    revision = db.get_approval("review")["revision"]
    reply = run.edit_copy("review", {"story_1_line1": "NO WAVE BROKE"}, expected_revision=revision)
    assert reply.startswith("✅ Story 1 line 1 updated and fact-checked"), reply
    assert "look at them under Pictures" in reply
    after = files(run.run_dir)
    changed = {k for k in before.keys() | after.keys() if before.get(k) != after.get(k)}
    assert "stories/story_01_hook.jpg" in changed
    assert all(k.startswith("stories/") or k == "script_metadata.json" for k in changed), changed
    new = db.get_run("review")["script_payload"]
    assert slides(db)[0]["line1"] == "NO WAVE BROKE" and slides(db)[1:] == SLIDES[1:]
    # the fact check judged the changed Story only, and the record it left is the release gate's
    assert run.judged == [[("story", "Harbour works NO WAVE BROKE THE WALL The wall took every storm.")]]
    assert fact_evidence.fact_review_problem(new) == ""
    # nothing but the Story, its review and its measured audit changed in the copy
    assert {k for k in new if new[k] != old.get(k)} <= {
        "story_slides", "fact_review", "final_fact_audits", "second_check", "copy_check_note", "self_healing",
        "layout_holds"}
    assert not new.get("layout_holds")
    assert [i["issue"] for i in new["self_healing"]["issues"]] == ["kept"]      # the old frame's finding went with it
    assert json.loads((run.run_dir / "script_metadata.json").read_text(encoding="utf-8")) == new


def test_an_edit_draws_the_unchanged_words_as_the_run_first_drew_them(run, db, drawn):
    """The same photos, credits, brand and layout rules: put back, the words give the same bytes."""
    run.edit_copy("review", {"story_1_line1": "NO WAVE BROKE"})
    run.edit_copy("review", {"story_1_line1": SLIDES[0]["line1"]})
    for name in ("story_01_hook.jpg", "story_02_reveal.jpg"):
        assert (run.run_dir / "stories" / name).read_bytes() == (drawn / "stories" / name).read_bytes()


def test_approval_covers_the_new_stories_and_an_older_card_cannot_approve_them(run, db, monkeypatch):
    bot, _ = offline_bot(db, monkeypatch)
    old = review_fingerprint(db, "review")
    revision = db.get_approval("review")["revision"]
    run.edit_copy("review", {"story_2_body": "Clay behind the stone kept the water out."})
    assert db.get_approval("review")["revision"] == revision + 1
    assert run.sent == [review_fingerprint(db, "review")] != [old]      # the card sent is of the new set
    bot._handle_callback(click(202))
    assert db.get_approval("review")["decision"] == "pending"
    assert run.edit_copy("review", {"story_1_line1": "X"}, expected_revision=revision).startswith("This review changed")


def test_the_review_s_pictures_are_the_new_frames(run, db):
    from src.review_panel import pictures_of
    run.edit_copy("review", {"story_1_line1": "NO WAVE BROKE"})
    pictures = pictures_of(db.get_run("review")["script_payload"], run.run_dir)
    shown = [p for p in pictures if "Story frame" in p["caption"]]
    assert [Path(p["path"]) for p in shown] == story_frames(run.run_dir)
    assert "NO WAVE BROKE" in (run.run_dir / "stories" / "still_layout.json").read_text(encoding="utf-8")


# ------------------------------------------------------------------ refusals: said, kept, nothing changed
@pytest.mark.parametrize(("change", "why"), [
    ({"story_1_line1": "THE WALL THAT STOOD AGAINST EVERY SINGLE WINTER STORM THE SEA SENT IN NINE LONG CENTURIES"},
     "holds at most 80"),
    ({"story_1_line1": "THE UNQUESTIONABLY INDESTRUCTIBLE", "story_1_line2": "BREAKWATERCONSTRUCTIONDEPARTMENT"},
     "does not fit the picture"),
    ({"story_1_body": "The wall took every storm that came in from the sea for nine long centuries, and the clay "
                      "behind it kept the harbour dry through all of them without a single repair."}, "holds 3"),
    ({"story_1_body": "The wall took every storm"}, "ending with a full stop"),
    ({"story_1_body": "Comment below if you saw it."}, "asks viewers"),
    ({"story_1_line1": "900 METRES", "story_1_line2": "OF WALL"}, "do not state this figure"),
    ({"story_1_line1": "THE \u6f22 WALL"}, "no font here draws"),
])
def test_words_that_cannot_go_on_a_story_are_refused_in_plain_words_and_kept(run, db, change, why):
    before = files(run.run_dir)
    payload, approval = db.get_run("review")["script_payload"], db.get_approval("review")
    reply = run.edit_copy("review", change)
    assert reply.startswith("❌ Not changed") and why in reply, reply
    assert run.judged == [] and run.sent == []                  # no fact check paid for words that cannot be drawn
    after = files(run.run_dir)
    assert after.pop(edit_refusal.EDIT_REFUSED_FILE) and after == before
    assert db.get_run("review")["script_payload"] == payload and db.get_approval("review") == approval
    kept = edit_refusal.load(db.get_run("review"), approval["revision"])
    assert why in edit_refusal.blocks(kept)[1].replace("&#x27;", "'")
    assert "cannot go on the Story" in edit_refusal.blocks(kept)[0]


def test_a_figure_is_drawn_with_the_hedge_the_facts_give_it_and_the_reply_says_so(run, db):
    payload = {**_payload(), "narration_script": "Waves cannot break this wall. It runs for about 900 metres."}
    db.update_run("review", "pending_approval", script_payload=stamp_as_checked(payload, main.fact_sheet_path("t")))
    reply = run.edit_copy("review", {"story_1_line1": "900 METRES", "story_1_line2": "OF STONE"})
    assert reply.startswith("✅") and "the facts give that figure with its hedge" in reply, reply
    assert "ABOUT 900" in reply


def test_a_credit_the_live_frames_already_lack_is_not_the_edit_s_refusal(run, db, monkeypatch):
    from src import multi_format
    problem = "story_01_hook.jpg: its photo's credit takes 6 lines"
    monkeypatch.setattr(multi_format, "story_credit_report", lambda frames: {
        "credited": [], "problems": [problem] if story_edit.STAGED in str(frames[0]) else []})
    assert "credit takes 6 lines" in run.edit_copy("review", {"story_1_line1": "NO WAVE BROKE"})
    monkeypatch.setattr(multi_format, "story_credit_report", lambda frames: {"credited": [], "problems": [problem]})
    assert run.edit_copy("review", {"story_1_line1": "NO WAVE BROKE"}).startswith("✅")


def test_a_line_the_fact_check_refuses_leaves_the_old_set(run, db, monkeypatch):
    before = files(run.run_dir)
    refused = trace_check.Findings("1 untraceable claim(s)",
                                   [{"claim": "Gold", "where": "story", "why": "untraced: no fact"}])
    monkeypatch.setattr(trace_check, "check", lambda payload, sheet, *, only=None: (False, 0.0, [], refused))
    reply = run.edit_copy("review", {"story_1_line2": "THE GOLD WALL"})
    assert reply.startswith("❌ Not changed: the new Story 1 line 2 failed the fact check (1 claim refused).")
    after = files(run.run_dir)
    after.pop(edit_refusal.EDIT_REFUSED_FILE)
    assert after == before


def test_only_posted_stories_are_offered_and_a_run_without_records_offers_none(run, db):
    text = story_edit.template(db.get_run("review"))
    assert text.splitlines()[:4] == ["story 1 small heading: Harbour works", "story 1 line 1: WAVES BROKE",
                                     "story 1 line 2: THE WALL", "story 1 sentence: The wall took every storm."]
    assert "story 3" not in text                                 # the poll's slide is never drawn
    assert "posts only Story 1 and 2" in run.edit_copy("review", {"story_3_line1": "NEW"})
    (run.run_dir / "stories" / "still_layout.json").unlink()
    assert story_edit.template(db.get_run("review")) == ""
    assert "Regenerate makes new ones" in run.edit_copy("review", {"story_1_line1": "NEW"})


def test_a_photo_that_is_gone_refuses(run, db, monkeypatch):
    side = run.run_dir / "stories" / "still_layout.json"
    record = json.loads(side.read_text(encoding="utf-8"))
    record["story_01_hook.jpg"]["recipe"]["photo"] = str(run.run_dir / "gone.jpg")
    side.write_text(json.dumps(record), encoding="utf-8")
    assert "its photo is no longer on this computer" in run.edit_copy("review", {"story_1_line1": "NEW"})


# ------------------------------------------------------------------ only while the review waits
def test_a_booked_or_posted_episode_is_refused_in_plain_words(run, db):
    before = files(run.run_dir)
    db.update_approval_decision("review", "approved")
    assert "Undo approval" in run.edit_copy("review", {"story_1_line1": "NEW"})
    db.add_scheduled_post("review", "reel", "2030-01-01T00:00:00+00:00", [])
    assert "booked to post" in run.edit_copy("review", {"story_1_line1": "NEW"})
    db.update_run("review", "published")
    assert "has been posted" in run.edit_copy("review", {"story_1_line1": "NEW"})
    assert files(run.run_dir) == before


def test_after_undo_approval_the_waiting_revision_is_edited_like_any_other(run, db):
    db.update_approval_decision("review", "approved")
    assert db.undo_review_decision("review", "approved", 202, 600)
    revision = db.get_approval("review")["revision"]
    assert run.edit_copy("review", {"story_1_line1": "NO WAVE BROKE"}, expected_revision=revision).startswith("✅")


def test_an_approval_that_wins_during_the_check_keeps_the_old_set(run, db, monkeypatch):
    before = files(run.run_dir)
    passing = trace_check.check

    def approve_meanwhile(payload, sheet, *, only=None):
        db.update_approval_decision("review", "approved")
        return passing(payload, sheet, only=only)
    monkeypatch.setattr(trace_check, "check", approve_meanwhile)
    assert run.edit_copy("review", {"story_1_line1": "NO WAVE BROKE"}).startswith("Review changed")
    assert files(run.run_dir) == before


def test_a_second_edit_of_the_same_stories_waits(run, db):
    with story_edit.editing(db, "review") as mine:
        assert mine and run.edit_copy("review", {"story_1_line1": "NEW"}) == story_edit.BUSY


# ------------------------------------------------------------------ a crash leaves one whole set
class Stopped(BaseException):
    """The process ends here: nothing after it runs."""


@pytest.mark.parametrize("at", ["first rename", "second rename", "saved"])
def test_a_process_stopped_in_the_swap_leaves_one_whole_set(run, db, monkeypatch, at):
    before, payload = files(run.run_dir / "stories"), db.get_run("review")["script_payload"]
    real, commit, done = story_edit._rename, db.commit_review_copy, []

    def rename(source, target):
        real(source, target)
        done.append(target)
        if (at, len(done)) in (("first rename", 1), ("second rename", 2)):
            raise Stopped

    def save(*a):
        commit(*a)
        raise Stopped
    monkeypatch.setattr(story_edit, "_rename", rename)
    if at == "saved":
        monkeypatch.setattr(db, "commit_review_copy", save)
    monkeypatch.setattr(story_edit, "_finish", lambda *a: None)
    monkeypatch.setattr(story_edit, "discard_drawing", lambda *a: None)
    with pytest.raises(Stopped):
        run.edit_copy("review", {"story_1_line1": "NO WAVE BROKE"})
    monkeypatch.undo()
    story_edit.settle(db, "review")                       # what the next start or resend of the review does
    now = files(run.run_dir / "stories")
    copy = db.get_run("review")["script_payload"]
    if at == "saved":
        assert copy["story_slides"][0]["line1"] == "NO WAVE BROKE" and now != before
    else:
        assert copy == payload and now == before
    assert not [p for p in run.run_dir.iterdir() if p.name.startswith("stories_edit")]


def test_a_resend_and_a_resumed_wait_settle_a_stopped_swap_first(run, db, monkeypatch):
    asked = []
    monkeypatch.setattr(story_edit, "settle", lambda db, run_id: asked.append(run_id))
    bot, _ = offline_bot(db, monkeypatch)
    bot.send_approval_request(run.run_dir / "gone.mp4", run.run_dir / "thumbnail_cover.jpg", {}, "review")
    assert asked == ["review"]
    db.update_run("review", "published")
    with pytest.raises(main.ReviewSettled):
        run._request_approval("review", False, False)
    assert asked == ["review", "review"]


def test_frames_in_use_change_nothing(run, db, monkeypatch):
    before = files(run.run_dir)

    def busy(source, target):
        raise PermissionError("in use")
    monkeypatch.setattr(story_edit, "_rename", busy)
    assert run.edit_copy("review", {"story_1_line1": "NEW WALL"}) == story_edit.IN_USE
    assert files(run.run_dir) == before and slides(db) == SLIDES


# ------------------------------------------------------------------ rollback, and what posts
def test_the_edited_stories_are_what_the_bookings_post(run, db):
    """The release before this one books and posts the frames in stories/ by their sequence names, and reads the
    slides from the same field: an edited run is a run like any other to it."""
    run.edit_copy("review", {"story_1_line1": "NO WAVE BROKE"})
    frames = story_frames(run.run_dir)
    assert [p.name for p in frames] == ["story_01_hook.jpg", "story_02_reveal.jpg"]
    assert sorted(p.name for p in (run.run_dir / "stories").iterdir()) == [
        "layout.json", "still_layout.json", "story_01_hook.jpg", "story_02_reveal.jpg"]
    topic = db.get_run("review")["topic_id"]
    out = MetaPublisher(db=db).publish_photos("review", topic, "story", [str(p) for p in frames], dry_run=True)
    assert out["status"] == "simulated" and out["planned_parts"] == 2


def test_the_rules_every_fact_review_is_signed_under_are_unchanged():
    """A booked episode's review, and one edited here and then rolled back, stay valid (the prompt carries the new
    rule, never SYSTEM)."""
    assert fact_evidence.review_rules_fingerprint() == RULES
    assert trace_check.SELF_CONSISTENCY_NOTE not in trace_check.SYSTEM


# ------------------------------------------------------------------ the edit card and the reply
def _handler(db, edits, sent=None):
    return make_command_handler(db, lambda: None, lambda: "", send_message=(lambda t, b=None: sent.append((t, b)))
                                if sent is not None else None,
                                run_actions={"edit": lambda run, changes, **kw: edits.append(changes) or "Edited"})


def test_the_edit_card_offers_each_story_field_on_its_own_line_and_reads_it_back(run, db):
    edits, sent = [], []
    handler = _handler(db, edits, sent)
    card = handler("edit", db.run_key("review"))
    text = card[0] if isinstance(card, tuple) else card
    assert "story 2 sentence: Clay behind the stone kept water out." in text and sent == []
    template = re.search(r"<code class[^>]*>(.*?)</code>", text, re.S)[1].split("\n", 1)[1]
    handler("edittext", f"{db.run_key('review')}@0 {template}")
    assert edits[0]["story_1_kicker"] == "Harbour works" and edits[0]["story_2_line2"] == "CLAY"
    assert edits[0]["caption"].startswith("A wall by the sea.")
    handler("edittext", f"{db.run_key('review')}@0 Story1 Line2: THE\u2019 WALL\nstory 1 sentence: It held;")
    assert edits[1] == {"story_1_line2": "THE\u2019 WALL", "story_1_body": "It held"}


def test_a_long_caption_puts_the_story_text_on_its_own_card_whole(run, db):
    payload = db.get_run("review")["script_payload"]
    db.update_run("review", "pending_approval", script_payload={
        **payload, "caption": "Long words here. " * 128, "carousel_caption": "Other words there. " * 55})
    sent = []
    assert _handler(db, [], sent)("edit", db.run_key("review")) == ""
    (first, _), (second, _) = sent
    assert "The Story text is on the next card." in first and "story 1 line 1" not in first
    assert story_edit.template(db.get_run("review")).replace("'", "&#x27;") in second
    assert re.search(r"\[edit run [0-9]+@[0-9]+\]", second)      # a reply to it is read as one to the first
    assert max(len(re.sub("<[^>]+>", "", t)) for t in (first, second)) <= 4096      # as Telegram counts it


def test_an_edit_card_with_no_stories_is_as_before():
    assert "story" not in edit_prompt({"title": "T", "caption": "C"}, "7@1")[0].lower()


@pytest.mark.parametrize("typed", ["story 1 title: NEW", "story 1 line 1: NEW\nstory 1 lin 2: WALL"])
def test_a_mistyped_story_label_is_never_taken_as_a_caption(run, db, typed):
    edits = []
    assert "is not a Story line I know" in _handler(db, edits)("edittext", f"{db.run_key('review')}@0 {typed}")
    assert edits == []


def test_the_panel_sends_the_story_text_takes_it_back_and_approves_only_the_new_set(db, tmp_path, monkeypatch, drawn):
    import shutil

    from src import config
    from tests.test_ui01e_review_panel import a_review, callback_for, caption, deliver, make_bot, rows, tap, typed
    monkeypatch.setattr(config, "TELEGRAM_CLEAN_CHAT", True)
    bot, wire = make_bot(db, monkeypatch)
    root, payload = a_review(db, tmp_path, monkeypatch, "one")
    shutil.rmtree(root / "stories", ignore_errors=True)
    shutil.copytree(drawn / "stories", root / "stories")
    payload = {**payload, "story_slides": SLIDES}
    db.update_run("one", "pending_approval", script_payload=payload)
    mid = deliver(bot, db, root, payload, "one")
    before = rows(wire, mid)
    tap(bot, callback_for(wire, mid, "Edit text"), mid, "edit")
    assert "Story text" in caption(wire, mid)
    texts = []
    api = bot._api
    monkeypatch.setattr(bot, "_api", lambda method, **kw: texts.append(kw) or api(method, **kw)
                        if method == "sendMessage" else api(method, **kw))
    tap(bot, callback_for(wire, mid, "📱 Story text"), mid, "story")
    assert "story 1 line 1: WAVES BROKE" in texts[-1]["data"]["text"]
    # typed back: the edit runs, the panel is delivered again with the new frames, and only that delivery approves
    old_approve = next(b["callback_data"] for row in before for b in row if b["text"] == "Approve & post")
    old = {p["sha256"] for p in bot.review.record("one")["pictures"]}
    c = main.PipelineCoordinator.__new__(main.PipelineCoordinator)
    c.db, c.telegram_bot, c.multiformat_gen = db, bot, MultiFormatGenerator()
    c.topic_engine = SimpleNamespace(get_topic_by_id=db.get_topic_by_id)
    c._verify_final_copy = lambda payload, topic, approved=None: None
    monkeypatch.setattr("src.telegram_state.proven_review_proxy", lambda run: Path(run["master_video_path"]))
    handler = make_command_handler(db, lambda: None, lambda: "", run_actions={"edit": c.edit_copy})
    typed(bot, "story 1 line 1: NO WAVE BROKE", handler=handler)
    assert slides_of(db, "one")[0]["line1"] == "NO WAVE BROKE"
    record = bot.review.record("one")
    new = hashlib.sha256((root / "stories" / "story_01_hook.jpg").read_bytes()).hexdigest()
    assert new in {p["sha256"] for p in record["pictures"]} - old
    assert record["fingerprint"] == review_fingerprint(db, "one")
    bot.review.tap({"id": "stale", "data": old_approve, "from": {"id": 7}, "message": {
        "message_id": mid, "chat": {"id": 100}}}, None)
    assert db.get_approval("one")["decision"] == "pending"
    assert tap(bot, callback_for(wire, mid, "Approve & post"), mid, "now") == "approved"


# ------------------------------------------------------------------ a headline that says what the narration denies
@pytest.mark.parametrize(("payload", "only", "asked"), [
    ({"narration_script": "Frost cannot split this glass.", "story_slides": [
        {"kicker": "K", "line1": "FROST SPLIT", "line2": "THE GLASS", "body": "It broke."}]}, None, True),
    ({"narration_script": "Frost cannot split this glass.", "caption": "New words."}, [("caption", "New words.")],
     False),
    ({"title": "Frost split the glass"}, None, False),            # nothing to hold it to
])
def test_the_first_check_is_asked_to_hold_the_headlines_to_the_narration_in_the_same_call(monkeypatch, payload, only,
                                                                                         asked):
    calls = []

    def call(system, prompt, model, **kw):
        calls.append(prompt)
        return trace_check.TraceReport(claims=[trace_check.TracedClaim(
            claim="Frost split the glass", where="story", fact_ids=["F1"], verdict="contradicts",
            note="the narration says frost cannot split it")])
    monkeypatch.setattr(trace_check.free_llm, "call", call)
    passed, _, _, notes = trace_check.check(payload, SHEET, only=only)
    assert len(calls) == 1 and (trace_check.SELF_CONSISTENCY_NOTE in calls[0]) is asked
    assert not passed and notes.items[0]["why"].startswith("contradicts")


def test_one_story_is_no_context_for_the_next():
    """Changing Story 1's last sentence never sends Story 2's unchanged words back to the checker."""
    old = {"story_slides": SLIDES}
    new = {"story_slides": [dict(SLIDES[0], body="The wall took every storm. It held."), *SLIDES[1:]]}
    assert trace_check.edit_scope(old, new) == [("story", "It held.")]
