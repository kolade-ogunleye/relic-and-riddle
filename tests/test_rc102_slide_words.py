"""The words on the carousel's slides as fields of ✏️ Edit text while a review waits (rc102): checked as every other
field, and a drawing of the old words is never posted."""
import json
import threading
from pathlib import Path
from types import SimpleNamespace

import pytest

import main
from src import carousel_lazy, slide_words
from src.control import edit_prompt, make_command_handler
from src.telegram_bot import TelegramApprovalBot
from src.telegram_state import ReviewDelivery, review_fingerprint
from tests import test_rc90_edit_text as rc90
from tests.test_rc99_slide_fit import cards

run = rc90.run
OLD, NEW = "The wall is 12 metres high.", "It is 12 metres from foot to top."


@pytest.fixture
def review(run, db, monkeypatch, curated_payload):
    """The review of rc90's edit tests with a carousel of seven slides, planned and drawn for it."""
    c = run
    payload = {**db.get_run("review")["script_payload"], "carousel_slides": cards(curated_payload, 4, OLD),
               "carousel_review_note": "🖼 The carousel will not post as it is.",
               "slide_fit_note": "✂️ Said shorter"}
    db.update_run("review", "pending_approval", script_payload=payload)
    photo = c.run_dir / "photo.jpg"
    photo.write_bytes(b"photo")
    carousel_lazy.plan(c.run_dir, [photo], payload)
    c.shown, c.redrawn = [], []

    def draw(stills, payload, output_dir, facebook=False, **k):
        c.shown.append(payload["carousel_slides"][3]["body"])
        folder = Path(output_dir) / ("carousel_fb" if facebook else "carousel")
        folder.mkdir(parents=True)
        slide = folder / "carousel_slide_01.jpg"
        slide.write_bytes(f"{payload['carousel_slides'][3]['body']} {facebook}".encode())
        return [slide]
    c.multiformat_gen = SimpleNamespace(generate_carousel_sequence=draw)
    monkeypatch.setattr("src.multi_format.slide_alt_text", lambda s: "alt")
    monkeypatch.setattr(carousel_lazy, "_sheet", lambda stage: None)
    monkeypatch.setattr(main.QualityAuditor, "audit_carousel_slides", lambda self, d, payload=None: {"issues": []})
    monkeypatch.setattr(c, "_photo_in_use", lambda run_id: None)
    monkeypatch.setattr(c, "_verify_final_copy", lambda payload, topic, approved=None: c.judged.append(
        (approved["carousel_slides"][3]["body"], payload["carousel_slides"][3]["body"])))
    c.redraw = c._redraw_edited
    monkeypatch.setattr(c, "_redraw_edited", c.redrawn.append)
    c.draw = lambda **k: carousel_lazy.draw(c.run_dir, db.get_run("review")["script_payload"], c.multiformat_gen,
                                            main.QualityAuditor(), **k)
    assert c.draw()["held"] == ""
    c.shown.clear()
    return c


def test_a_slides_words_are_checked_and_the_new_card_binds_them(review, db):
    said = review.edit_copy("review", slide_words.typed(f"slide 4: {NEW}\ntitle:\nslide 2 heading: "))
    assert said.startswith("✅ Slide 4 updated and fact-checked") and "The slides are drawn again" in said
    payload = db.get_run("review")["script_payload"]
    assert payload["carousel_slides"][3]["body"] == NEW and review.judged == [(OLD, NEW)]
    assert not {"carousel_review_note", "slide_fit_note"} & set(payload)     # said of the slides as they were
    assert review.sent == [review_fingerprint(db, "review")]                 # the card shows and binds the new plan
    assert carousel_lazy.load(review.run_dir) is None and review.redrawn == ["review"]
    review.redraw("review")
    assert set(review.shown) == {NEW} and carousel_lazy.ready(review.run_dir, payload)


def test_an_old_drawing_is_never_posted_after_an_edit(review, db):
    """Whatever brings it back (a delete that failed, a drawing that ended late): an approved run keeps its drawing over
    a change of the code alone, never over a change of its words."""
    stage = review.run_dir / carousel_lazy.STAGE
    old = {p.relative_to(stage): p.read_bytes() for p in stage.rglob("*") if p.is_file()}
    before_rc102 = json.loads(old[Path(carousel_lazy.RECORD)])
    review.edit_copy("review", "slide_4", NEW)
    for record in (before_rc102, {k: v for k, v in before_rc102.items() if k != "fields"}):
        for name, content in old.items():
            (stage / name).parent.mkdir(parents=True, exist_ok=True)
            (stage / name).write_bytes(content)
        (stage / carousel_lazy.RECORD).write_text(json.dumps(record), encoding="utf-8")
        payload = db.get_run("review")["script_payload"]
        assert not carousel_lazy.ready(review.run_dir, payload)
        review.shown.clear()
        assert review.draw(approved=True)["held"] == "" and set(review.shown) == {NEW}


def test_a_drawing_whose_words_change_while_it_is_made_is_thrown_away(review, db):
    real, once = review.multiformat_gen.generate_carousel_sequence, []

    def draw(*a, facebook=False, **k):
        if facebook and not once:
            once.append(review.edit_copy("review", "slide_4", NEW))
            Path(a[2]).mkdir(parents=True, exist_ok=True)
        return real(*a, facebook=facebook, **k)
    review.multiformat_gen.generate_carousel_sequence = draw
    record = review.draw(reuse=False)
    assert once[0].startswith("✅") and record["held"] and carousel_lazy.load(review.run_dir) is None
    review.shown.clear()
    assert review.draw(approved=True)["held"] == "" and set(review.shown) == {NEW}


def test_a_stop_between_the_words_and_the_plan_is_mended_before_the_card_goes_out(review, db, monkeypatch):
    def stop(*a):
        raise KeyboardInterrupt
    with monkeypatch.context() as m:
        m.setattr(carousel_lazy, "seal_words", stop)
        with pytest.raises(KeyboardInterrupt):
            review.edit_copy("review", "slide_4", NEW)
    run = db.get_run("review")
    assert run["script_payload"]["carousel_slides"][3]["body"] == NEW
    assert "changed since the run was made" in review.draw()["held"]
    ReviewDelivery.capture(db, run, Path(run["master_video_path"]), review.run_dir / "thumbnail_cover.jpg")
    assert review.draw()["held"] == "" and set(review.shown) == {NEW}


@pytest.mark.parametrize(("field", "text", "said"), [
    ("slide_9", "Nine.", "there is no slide 9. This carousel has 7 slides."),
    ("slide_4", "Wide words WWWWWWWWWWWW " * 30, "does not fit slide 4"),
    ("slide_4", "It is ‮12 metres.", "the new slide 4 cannot be used"),
    ("slide_4", f"  {OLD} ", "Nothing changed"),
])
def test_what_cannot_be_used_is_said_and_changes_nothing(review, db, field, text, said):
    before, files = db.get_run("review"), rc90.files(review.run_dir)
    assert said in review.edit_copy("review", field, text)
    assert db.get_run("review") == before and rc90.files(review.run_dir) == files and review.judged == []


def test_a_refused_check_keeps_the_text_the_plan_and_the_drawing(review, db, monkeypatch):
    from src.trace_check import FactCheckRefused

    def refuse(*a, **k):
        raise FactCheckRefused("no", [{"claim": NEW, "where": "slide", "why": "untraced"}])
    monkeypatch.setattr(review, "_verify_final_copy", refuse)
    before, files = db.get_run("review"), rc90.files(review.run_dir)
    assert "the new slide 4 failed the fact check" in review.edit_copy("review", "slide_4", NEW)
    after = {k: v for k, v in rc90.files(review.run_dir).items() if k != "edit_refused.json"}
    assert db.get_run("review") == before and after == files and review.sent == []


def test_slides_an_older_version_drew_once_are_not_changed(review, db):
    (review.run_dir / carousel_lazy.PLAN).unlink()
    (review.run_dir / "carousel").mkdir()
    (review.run_dir / "carousel" / "carousel_slide_01.jpg").write_bytes(b"posted as it is")
    assert "Make a new version" in review.edit_copy("review", "slide_4", NEW)


def test_two_edits_draw_the_last_words_only(review, db):
    review.edit_copy("review", "slide_4", NEW)
    threads = [threading.Thread(target=review.redraw, args=("review",)) for _ in range(2)]
    for t in threads:
        t.start()
    for t in threads:
        t.join(30)
    assert review.shown == [NEW, NEW]                                        # two copies, drawn once


# ------------------------------------------------------------------ what is typed
def test_a_template_names_every_slide_and_reads_back_as_typed(curated_payload):
    payload = {**curated_payload, "carousel_slides": cards(curated_payload, 4, OLD)}
    shown = edit_prompt(payload, "7")
    text = shown[0] if isinstance(shown, tuple) else shown
    assert f"slide 4: {OLD}" in text and "slide 4 heading:" in text and len(text) < 4096
    assert slide_words.typed("Slide 04 Heading : A  B\nslide 4 text: One\ntwo; title: T\nslide 5:\nSLIDE 6: x") == {
        "slide_4_heading": "A  B", "slide_4": "One\ntwo", "title": "T", "slide_6": "x"}
    assert slide_words.put(payload, {"slide_4": "One\ntwo"})["carousel_slides"][3]["body"] == "One two"
    assert payload["carousel_slides"][3]["body"] == OLD                      # a copy
    long = edit_prompt({**payload, "caption": "word " * 400, "carousel_caption": "word " * 400}, "7")
    assert len(long[0] if isinstance(long, tuple) else long) < 4096


def test_the_typed_words_reach_the_edit(db, review):
    asked = []
    handle = make_command_handler(db, lambda: None, lambda: "", run_actions={
        "edit": lambda run_id, changes, **k: asked.append(changes) or "✅"})
    handle("edittext", f"review slide 4 heading: The wall\nslide 4: {NEW}")
    assert asked == [{"slide_4_heading": "The wall", "slide_4": NEW}]
    assert TelegramApprovalBot._EDIT_START.match("slide 4: x") and TelegramApprovalBot._EDIT_START.match("Title: x")
    assert not TelegramApprovalBot._EDIT_START.match("A slide 4: x")
