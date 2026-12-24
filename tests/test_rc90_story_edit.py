"""rc90: Edit text changes the words on the drawn Stories, and draws only the Stories again.

Before, a Story whose line said the opposite of its narration could only be fixed by a new version (voice, music,
pictures). Every checker here is a stub over the real scope and stamp; the frames are drawn by the real renderer."""
import hashlib
import json
import re
import threading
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
    c.told = []
    c.telegram_bot = SimpleNamespace(_strip_buttons=lambda mid: None,
                                     notify=lambda text, **kw: c.told.append((text, len(sent))),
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
    assert "look at it under Pictures" in reply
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
    assert "(1 reason)" in reply                                # one cause, said once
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
    monkeypatch.setattr(run, "_decide_review", lambda *a, **k: (None, None), raising=False)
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


@pytest.mark.parametrize("typed", [
    "story 1 title: NEW", "story 1 line 1: NEW\nstory 1 lin 2: WALL", "Story one line 1: NEW", "stories 1 line 1: NEW",
    "line 1: NEW", "story 1 line 1 = X", "story 1 line1 NEW", "story 1: NEW", "small heading: NEW", "story 3 title: X",
    "caption: A wall by the sea.\n\nstory 1 lin 1: NEW\nstory 1 line 2: WALL"])
def test_a_mistyped_story_label_is_never_taken_as_a_caption(run, db, typed):
    """F11."""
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
    answered(bot)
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


# ------------------------------------------------------------------ fix round 1, one part a finding
def answered(bot):
    """Waits for the jobs the panel started beside itself."""
    from tests.test_ui01e_review_panel import settled
    settled(bot)


HIDDEN = {"right-to-left override": "THE \u202eLLAW", "bell": "THE \x07WALL", "nul": "THE\x00 WALL",
          "zero width": "900\u200b0", "soft hyphen": "The wa\u00adll.", "joiner between letters": "wa\u200dll",
          "accents": "W" + "\u0301" * 70 + "ALL"}


@pytest.mark.parametrize("field", ["story_1_line1", "story_1_kicker", "title", "caption", "carousel_caption",
                                   "first_comment"])
@pytest.mark.parametrize("name", HIDDEN)
def test_f1_a_hidden_character_is_refused_in_every_field_and_named(run, db, field, name):
    before = files(run.run_dir)
    reply = run.edit_copy("review", {field: HIDDEN[name]})
    assert reply.startswith("❌ Not changed: the new") and "type that part again by hand" in reply, reply
    assert ("more than 2 accents" if name == "accents" else "hidden character (U+") in reply
    assert files(run.run_dir) == before and run.judged == []


@pytest.mark.parametrize("text", [
    "Café, Nguyễn, Łódź and e\u0301", "Two lines.\nAnd a tab\there.", "Farmers \U0001f469\u200d\U0001f33e at work",
    "\u2764\ufe0f\u200d\U0001f525 and 1\ufe0f\u20e3",
    "\U0001f3f4\U000e0067\U000e0062\U000e0065\U000e006e\U000e0067\U000e007f",
    "\U0001f468\U0001f3fd\u200d\U0001f33e", "\u0645\u062f\u064a\u0646\u0629"])
def test_f1_accents_line_breaks_and_joined_emoji_stay(text):
    assert edit_refusal.unreadable(text) == ""


def test_f1_a_caption_with_a_joined_emoji_saves(run, db):
    caption = "Farmers \U0001f469\u200d\U0001f33e built it.\nBy hand."
    assert run.edit_copy("review", {"caption": caption}).startswith("✅")
    assert "\U0001f469\u200d\U0001f33e" in db.get_run("review")["script_payload"]["caption"]


def test_f2_an_unexpected_drawing_error_is_a_plain_refusal_and_its_details_are_logged(run, db, monkeypatch, caplog):
    before = files(run.run_dir)

    def broken(*a, **k):
        (run.run_dir / story_edit.STAGED).mkdir()
        raise ZeroDivisionError("inner detail")
    monkeypatch.setattr(run.multiformat_gen, "redraw_story_set", broken, raising=False)
    assert run.edit_copy("review", {"story_1_line1": "NEW WALL"}) == story_edit.FAILED
    assert files(run.run_dir) == before and "inner detail" in caplog.text


def panel(db, tmp_path, monkeypatch, drawn):
    import shutil

    from src import config
    from tests.test_ui01e_review_panel import a_review, callback_for, deliver, make_bot, tap
    monkeypatch.setattr(config, "TELEGRAM_CLEAN_CHAT", True)
    bot, wire = make_bot(db, monkeypatch)
    root, payload = a_review(db, tmp_path, monkeypatch, "one")
    shutil.rmtree(root / "stories", ignore_errors=True)
    shutil.copytree(drawn / "stories", root / "stories")
    db.update_run("one", "pending_approval", script_payload={**payload, "story_slides": SLIDES})
    mid = deliver(bot, db, root, {**payload, "story_slides": SLIDES}, "one")
    tap(bot, callback_for(wire, mid, "Edit text"), mid, "edit")
    return bot, wire, mid


@pytest.mark.parametrize("text", ["story 1 line 1: NEW", "A new caption."])
def test_f2_the_panel_gets_its_buttons_back_when_the_edit_fails(db, tmp_path, monkeypatch, drawn, text):
    from tests.test_ui01e_review_panel import caption, rows, typed
    bot, wire, mid = panel(db, tmp_path, monkeypatch, drawn)

    def broken(command, args):
        raise ZeroDivisionError("inner detail")
    typed(bot, text, handler=broken)
    answered(bot)
    assert "could not be finished" in caption(wire, mid) and "inner detail" not in caption(wire, mid)
    assert [b for row in rows(wire, mid) for b in row]


@pytest.mark.parametrize("at", [1, 2])
def test_f3_a_set_that_is_not_whole_is_neither_delivered_nor_approved(run, db, monkeypatch, at):
    bot, sent = offline_bot(db, monkeypatch)
    stories = run.run_dir / "stories"
    (run.run_dir / story_edit.JOURNAL).write_text(json.dumps({"story_slides": [{}]}), encoding="utf-8")
    stories.rename(run.run_dir / story_edit.BEFORE)
    if at == 2:
        import shutil
        shutil.copytree(run.run_dir / story_edit.BEFORE, stories)
    monkeypatch.setattr(story_edit, "_finish", lambda *a: (_ for _ in ()).throw(PermissionError("in use")))
    with pytest.raises(ValueError, match="stopped half way"):
        review_fingerprint(db, "review")
    said = []
    monkeypatch.setattr(bot, "_review_undelivered", lambda run_id, reason, **kw: said.append(str(reason)))
    row = db.get_run("review")
    assert bot.send_approval_request(Path(row["master_video_path"]), run.run_dir / "thumbnail_cover.jpg",
                                     row["script_payload"], "review") is None
    assert said == [story_edit.UNFINISHED]
    bot._handle_callback(click(202))
    assert db.get_approval("review")["decision"] == "pending"


def test_f3_a_committed_set_whose_old_folder_is_still_open_is_whole(run, db):
    run_dir = run.run_dir
    (run_dir / story_edit.BEFORE).mkdir()
    (run_dir / story_edit.JOURNAL).write_text(json.dumps({"story_slides": SLIDES}), encoding="utf-8")
    assert review_fingerprint(db, "review")


@pytest.mark.parametrize("during", ["approved", "revision"])
def test_f4_a_review_decided_or_edited_during_the_check_never_has_its_stories_moved(run, db, monkeypatch, during):
    passing, moved = trace_check.check, []

    def meanwhile(payload, sheet, *, only=None):
        if during == "approved":
            db.update_approval_decision("review", "approved")
        else:
            row = db.get_run("review")["script_payload"]
            assert db.commit_review_copy("review", db.get_approval("review")["revision"], row)
        return passing(payload, sheet, only=only)
    monkeypatch.setattr(trace_check, "check", meanwhile)
    monkeypatch.setattr(story_edit, "_rename", lambda a, b: moved.append((a, b)))
    assert run.edit_copy("review", {"story_1_line1": "NO WAVE BROKE"}) == main.EDIT_OVERTAKEN
    assert moved == []


def _facts(db, **slide):
    """The review on facts that give a wall about 900 metres long, and a disputed year."""
    sheet = main.fact_sheet_path("t")
    facts = [*SHEET["facts"],
             {"id": "F2", "statement": "The harbour wall was built in 1204.", "kind": "date", "disputed": True,
              "hedge": "by one estimate", "evidence": [{"url": "https://example.org/x", "quote": "Perhaps 1204."}]}]
    sheet.write_text(json.dumps({**SHEET, "facts": facts}), encoding="utf-8", newline="\n")
    payload = {**_payload(), "narration_script": "Waves cannot break this wall. It runs for about 900 metres."}
    db.update_run("review", "pending_approval", script_payload=stamp_as_checked(payload, sheet))


@pytest.mark.parametrize("words", ["800 metres", "Built in 1204", "900 metres", "12 metres", "Harbour works"])
def test_f5_a_figure_in_the_small_heading_meets_the_gate_line_1_meets(run, db, words):
    """Refused where line 1 is refused, accepted where it is; and drawn with the hedge line 1 is drawn with."""
    _facts(db)
    as_line = run.edit_copy("review", {"story_1_line1": words.upper(), "story_1_line2": "OF WALL"})
    _facts(db)
    as_heading = run.edit_copy("review", {"story_1_kicker": words + " long"})
    assert as_line.startswith("✅") == as_heading.startswith("✅"), (as_line, as_heading)
    if words == "800 metres":
        assert "do not state this figure" in as_heading
    if words == "900 metres":
        assert "bout 900" in slides(db)[0]["kicker"] and "with its hedge" in as_heading


def test_f6_the_rule_names_both_places_the_narration_can_be_and_spares_myths_and_open_questions():
    note = trace_check.SELF_CONSISTENCY_NOTE
    assert "it is in <package>, or in <checked_copy> when only an edit is judged" in note
    for spared in ("itself presents a belief as a belief", "corrects it in the same story, title or cover",
                   "nobody knows"):
        assert spared in note


def test_r1_the_contradiction_the_rule_was_written_for_is_named_and_not_excused():
    note = trace_check.SELF_CONSISTENCY_NOTE
    assert "'X CRUSHED Y' over a narration that says 'X cannot crush Y' contradicts it, also when the narration" in note
    assert "states a popular belief" not in note


def test_f7_a_story_that_was_not_edited_is_not_judged_and_never_blamed_on_the_edit(run, db):
    """Story 1 holds a figure today's gate refuses; Story 2's edit goes through and leaves Story 1 as it is."""
    payload = _payload()
    payload["story_slides"][0]["body"] = "A storm broke it in 77 places."
    db.update_run("review", "pending_approval", script_payload=stamp_as_checked(payload, main.fact_sheet_path("t")))
    before = (run.run_dir / "stories" / "story_01_hook.jpg").read_bytes()
    assert run.edit_copy("review", {"story_2_line2": "SAND"}).startswith("✅")
    assert (run.run_dir / "stories" / "story_01_hook.jpg").read_bytes() == before


def test_f7_a_figure_on_the_other_story_is_named_as_the_other_s(run, db, monkeypatch):
    from src.refusal import LayoutError
    from src.typography import TextFitError

    def redraw(*a, **k):
        error = LayoutError("gate")
        error.first = TextFitError("LONG WORDS")
        error.first.frame = 2
        error.rows = [{"surface": "Story frame 1", "field": "body", "drawn": "1963", "reason": "no such figure"}]
        raise error
    monkeypatch.setattr(run.multiformat_gen, "redraw_story_set", redraw, raising=False)
    reply = run.edit_copy("review", {"story_2_line2": "LONG WORDS"})
    assert "“LONG WORDS” (Story 2): it does not fit the picture; use fewer or shorter words" in reply
    assert "“1963” (Story 1): you did not change Story 1" in reply and "(Story 2): the narration" not in reply


def test_f8_only_words_that_do_not_fit_are_called_too_long(run, db, monkeypatch):
    from src.refusal import OwnRecordFailed

    def redraw(*a, **k):
        error = OwnRecordFailed("title_1 overlaps title_2")
        error.frame = 1
        raise error
    monkeypatch.setattr(run.multiformat_gen, "redraw_story_set", redraw, raising=False)
    reply = run.edit_copy("review", {"story_1_line2": "BELOW"})
    assert "Story 1: these words do not sit well on the picture; try a longer or a shorter line" in reply
    assert "fewer or shorter" not in reply


@pytest.mark.parametrize("words", ["NO", "UNBROKEN HARBOUR"])
def test_f9_the_other_story_stays_byte_for_byte(run, db, words):
    record = json.loads((run.run_dir / "stories" / "still_layout.json").read_text(encoding="utf-8"))
    before = (run.run_dir / "stories" / "story_02_reveal.jpg").read_bytes()
    assert run.edit_copy("review", {"story_1_line1": words}).startswith("✅")
    assert (run.run_dir / "stories" / "story_02_reveal.jpg").read_bytes() == before and run.told == []
    now = json.loads((run.run_dir / "stories" / "still_layout.json").read_text(encoding="utf-8"))
    assert now["story_02_reveal.jpg"] == record["story_02_reveal.jpg"]
    assert (now["story_01_hook.jpg"]["recipe"]["title_px"] == record["story_01_hook.jpg"]["recipe"]["title_px"])
    layout = json.loads((run.run_dir / "stories" / "layout.json").read_text(encoding="utf-8"))
    assert [e["frame"] for e in layout] == ["story_01_hook.jpg", "story_02_reveal.jpg"]


def test_f9_both_are_drawn_only_when_the_words_do_not_fit_at_the_set_s_size_and_the_owner_is_told_first(run, db,
                                                                                                       monkeypatch):
    from src.refusal import LayoutError
    real = MultiFormatGenerator._draw_story_set

    def draw(self, photos, payload, out, pages, only=None, px=None, step=None):
        if only:
            raise LayoutError("does not fit at this size")
        return real(self, photos, payload, out, pages)
    monkeypatch.setattr(MultiFormatGenerator, "_draw_story_set", draw)
    before = (run.run_dir / "stories" / "story_02_reveal.jpg").read_bytes()
    reply = run.edit_copy("review", {"story_1_line1": "UNBROKEN HARBOUR"})
    assert (run.run_dir / "stories" / "story_02_reveal.jpg").read_bytes() != before
    [(text, cards_sent)] = run.told
    assert "Story 2 was drawn again too" in text and "Story 2 was drawn again too" in reply
    assert cards_sent == 0 and len(run.sent) == 1


def test_f10_the_posts_page_names_the_fields_as_the_edit_card_does(run, db, monkeypatch):
    refused = trace_check.Findings("x", [{"claim": "Gold", "where": "story", "why": "untraced"}])
    monkeypatch.setattr(trace_check, "check", lambda payload, sheet, *, only=None: (False, 0.0, [], refused))
    run.edit_copy("review", {"story_1_kicker": "Gold wall", "story_1_line2": "GOLD"})
    kept = edit_refusal.load(db.get_run("review"), db.get_approval("review")["revision"])
    assert "The new Story 1 small heading and Story 1 line 2 failed" in edit_refusal.blocks(kept)[0]


@pytest.mark.parametrize("words", ["Part of a series.\nStory 2 of 5: the wall",
                                   "The harbour.\nStory 1: how it was built", "Story 1 line 1 is my favourite."])
def test_f11_a_caption_that_only_contains_such_words_saves(run, db, words):
    edits = []
    _handler(db, edits)("edittext", f"{db.run_key('review')}@0 caption: {words}")
    assert edits == [{"caption": words}]
    _handler(db, edits)("edittext", f"{db.run_key('review')}@0 Story 2 of 5: the wall")
    assert edits[1:] == [{"caption": "Story 2 of 5: the wall"}]


@pytest.mark.parametrize("decision", ["approved", "rejected"])
def test_f12_r7_a_half_made_swap_after_a_decision(run, db, decision):
    """Approved: the set that was approved (the copy the database holds) is put back, so the post can go on; decided
    otherwise: left alone."""
    whole, bound = files(run.run_dir / "stories"), review_fingerprint(db, "review")
    (run.run_dir / "stories").rename(run.run_dir / story_edit.BEFORE)
    (run.run_dir / story_edit.JOURNAL).write_text(json.dumps({"story_slides": [{}]}), encoding="utf-8")
    before = files(run.run_dir)
    db.update_approval_decision("review", decision)
    if decision == "approved":
        run._approve_posting = lambda run_id, dry_run: "slot"
        run.schedule_run = lambda run_id, now: {"stories": files(run.run_dir / "stories")}
        assert run._after_approval("review") == {"stories": whole}
        assert review_fingerprint(db, "review") == bound
    else:
        assert "no longer waiting" in run.edit_copy("review", {"story_1_line1": "NEW"})
        assert files(run.run_dir) == before


@pytest.mark.parametrize("second", ["story 1 line 1: OTHER", "A new caption."])
def test_a_story_edit_runs_beside_the_panel_and_one_at_a_time(db, tmp_path, monkeypatch, drawn, second):
    """R2: a second edit, a caption's too, is refused in words while one runs. The bot answers every update on one
    thread: a check of about a minute on it held up every other tap."""
    from tests.test_ui01e_review_panel import callback_for, caption, rows, tap, typed
    bot, wire, mid = panel(db, tmp_path, monkeypatch, drawn)
    go, calls = threading.Event(), []

    def slow(command, args):
        calls.append(args)
        go.wait(30)
        return "❌ Not changed: a reason."
    try:
        typed(bot, "story 1 line 1: NEW", handler=slow, wait=False)          # returns while the edit still runs
        assert not go.is_set() and "Checking your Story text, about a minute" in caption(wire, mid)
        tap(bot, callback_for(wire, mid, "← Summary"), mid, "meanwhile")
        assert "Checking your Story text" not in caption(wire, mid)
        tap(bot, callback_for(wire, mid, "Edit text"), mid, "again")
        typed(bot, second, 901, handler=slow, wait=False)
        assert "another edit of this episode" in caption(wire, mid) and len(calls) == 1
    finally:
        go.set()
    answered(bot)
    assert "Not changed: a reason." in caption(wire, mid)        # said though the owner had gone on
    assert [b for row in rows(wire, mid) for b in row]


# ------------------------------------------------------------------ fix round 2
def test_r2_a_caption_edit_the_owner_left_is_answered_too(db, tmp_path, monkeypatch, drawn):
    """A new review came, or the owner went to Summary, before the caption's answer: it was dropped in silence."""
    from tests.test_ui01e_review_panel import callback_for, caption, tap, typed
    bot, wire, mid = panel(db, tmp_path, monkeypatch, drawn)
    go = threading.Event()

    def slow(command, args):
        go.wait(30)
        return main.EDIT_OVERTAKEN
    try:
        typed(bot, "A new caption.", handler=slow, wait=False)
        tap(bot, callback_for(wire, mid, "← Summary"), mid, "meanwhile")
    finally:
        go.set()
    answered(bot)
    assert "Review changed while checking the edit" in caption(wire, mid)


def test_r2_an_answer_with_no_panel_left_is_a_notice(db, tmp_path, monkeypatch, drawn):
    bot, _wire, _mid = panel(db, tmp_path, monkeypatch, drawn)
    said = []
    monkeypatch.setattr(bot.review, "message", lambda: None)
    monkeypatch.setattr(bot, "notify", lambda text, **kw: said.append(text))
    bot.review._edit_result("one", 99, "❌ Not changed: a reason.")
    assert len(said) == 1 and "Not changed: a reason." in said[0]


@pytest.mark.parametrize("saved", [False, True])
def test_r3_an_edit_a_restart_ended_is_said_and_the_panel_is_free(db, tmp_path, monkeypatch, drawn, saved):
    from tests.test_ui01e_review_panel import caption, rows, typed
    bot, wire, mid = panel(db, tmp_path, monkeypatch, drawn)
    go = threading.Event()
    try:
        typed(bot, "story 1 line 1: NEW", handler=lambda c, a: go.wait(30) and "", wait=False)
        bot.review.tick()
        assert "Checking your Story text" in caption(wire, mid)          # its own process: still checking
        if saved:
            with db._conn() as conn:
                conn.execute("UPDATE approvals SET revision = revision + 1 WHERE run_id = 'one'")
        monkeypatch.setattr(bot.review, "_process", lambda: "another process")
        bot.review.tick()
        shown = caption(wire, mid)
        assert "Checking your Story text" not in shown
        assert ("Resend for review" if saved else "by a restart. Nothing was changed; send it again") in shown
        labels = [b["text"] for row in rows(wire, mid) for b in row]
        assert labels and (not saved or "Resend for review" in labels)
    finally:
        go.set()
    answered(bot)


WRITING = {
    "Persian with a non-joiner": "\u0645\u06cc\u200c\u0631\u0648\u062f",
    "Hindi with a joiner": "\u0915\u094d\u200d\u0937",
    "Malayalam final consonant": "\u0d05\u0d35\u0d28\u0d4d\u200d", "Bengali": "\u09b0\u200d\u09cd\u09af\u09be\u09ac",
    "Sinhala": "\u0dc1\u0dca\u200d\u0dbb\u0dd3",
    "Arabic with a direction mark": "\u0645\u062f\u064a\u0646\u0629\u200f 12",
    "Hebrew with a direction mark": "\u05e2\u05d9\u05e8\u200e!",
    "marked Arabic": "\u0645\u064f\u062d\u064e\u0645\u0651\u064e\u062f",
    "pointed Hebrew": "\u05e9\u05c1\u05b8\u05bc\u05dc\u05d5\u05b9\u05dd",
    "Hindi with three marks": "\u0915\u093c\u0941\u0902\u0926\u0942\u091c\u093c"}
STILL = {"override": "\u0645\u202e\u062f", "isolate": "\u0645\u2066\u062f", "zero width space": "\u0645\u200b\u062f",
         "soft hyphen": "\u0645\u00ad\u062f", "byte order mark": "\ufeff\u0645", "Latin joiner": "wa\u200cll",
         "direction mark in Latin": "the\u200f wall", "joiner at a word's edge": "\u0645\u200d",
         "five marks": "\u05d0" + "\u05b8" * 5}


@pytest.mark.parametrize("name", WRITING)
def test_r4_real_writing_is_kept_in_a_caption(name):
    assert edit_refusal.unreadable(WRITING[name]) == ""


@pytest.mark.parametrize("name", STILL)
def test_r4_what_hides_or_turns_words_is_refused_in_any_script(name):
    assert edit_refusal.unreadable(STILL[name])


def test_r4_the_place_is_named_in_any_script():
    word = "\u0645\u062f\u064a\u0646\u0629"
    assert f"after “{word}”" in edit_refusal.unreadable(f"{word} \u202e12")


def test_r4_a_story_refuses_such_writing_only_as_letters_no_font_draws(run, db):
    reply = run.edit_copy("review", {"story_1_line1": WRITING["Persian with a non-joiner"]})
    assert "no font here draws" in reply and "\u200c" not in reply.split("no font here draws")[1]


def test_r5_cancel_job_before_the_swap_changes_nothing_and_says_so(run, db, monkeypatch):
    from src.operator_jobs import JobCancelled, cancellable
    before, event, passing = files(run.run_dir), threading.Event(), trace_check.check

    def cancelled_meanwhile(payload, sheet, *, only=None):
        event.set()
        return passing(payload, sheet, only=only)
    monkeypatch.setattr(trace_check, "check", cancelled_meanwhile)
    with pytest.raises(JobCancelled), cancellable(event):
        run.edit_copy("review", {"story_1_line1": "NO WAVE BROKE"})
    assert files(run.run_dir) == before and slides(db) == SLIDES and run.sent == []


def test_r5_the_panel_says_a_cancelled_edit(db, tmp_path, monkeypatch, drawn):
    from src.operator_jobs import checkpoint
    from tests.test_ui01e_review_panel import caption, typed
    bot, wire, mid = panel(db, tmp_path, monkeypatch, drawn)

    def cancelled(command, args):
        bot.jobs.cancel(next(iter(bot.jobs.active)))
        checkpoint()
    typed(bot, "story 1 line 1: NEW", handler=cancelled)
    assert "Not changed: the edit was cancelled." in caption(wire, mid)


def test_r6_a_run_that_begins_during_the_drawing_keeps_the_checkers(run, db, monkeypatch):
    real, before = story_edit.draw, files(run.run_dir)

    def draw(*a):
        out = real(*a)
        monkeypatch.setattr(db, "get_active_progress", lambda: {"run_id": "another"})
        return out
    monkeypatch.setattr(story_edit, "draw", draw)
    assert run.edit_copy("review", {"story_1_line1": "NO WAVE BROKE"}) == main.EDIT_WAITS_FOR_RUN
    assert run.judged == [] and files(run.run_dir) == before


@pytest.mark.parametrize("change", [
    {"story_1_line1": "OVER 12 METRES", "story_1_line2": "HIGH"},
    {"story_1_line1": "OVER", "story_1_line2": "12 METRES"},
    {"story_1_kicker": "Over 12 metres high"}, {"story_1_body": "The wall is over 12 metres high."},
    {"story_1_body": "The wall is under 12 metres high."}])
def test_a_limit_the_facts_do_not_give_is_refused_as_in_a_title(run, db, change):
    before = files(run.run_dir)
    reply = run.edit_copy("review", change)
    assert "do not put this figure that way" in reply, reply
    assert run.judged == [] and {k for k in files(run.run_dir) if k not in before} == {edit_refusal.EDIT_REFUSED_FILE}


@pytest.mark.parametrize("change", [{"story_1_line1": "12 METRES", "story_1_line2": "HIGH"},
                                    {"story_1_body": "The wall is 12 metres high."}])
def test_a_figure_said_as_the_facts_say_it_is_drawn(run, db, change):
    assert run.edit_copy("review", change).startswith("✅")


def test_r8_the_recorded_size_is_said_to_be_a_maximum():
    assert "at most its title size" in " ".join(MultiFormatGenerator.redraw_story_set.__doc__.split())
