"""One pending Reel can be reviewed even when its slides cannot be posted."""
import json
from copy import deepcopy

import pytest

from src import carousel_lazy, config, review_card
from src.review_evidence import ReviewEvidence


def review(path, **extra):
    posted = {"posting": "slot", "carousel_at_slot": True,
              "copy": {"short.description": "Short", "reel.caption": "Reel"}, **extra}
    evidence = ReviewEvidence({"checks": []}, posted, [])
    return review_card.Review("r", "122", "r", "Animal Mummies", {}, evidence, {}, path,
                              effect="Moves another booking.")


def draw(path, **fields):
    folder = path / carousel_lazy.STAGE
    folder.mkdir(exist_ok=True)
    (folder / carousel_lazy.RECORD).write_text(json.dumps(fields), encoding="utf-8")


@pytest.mark.parametrize("kind", ["layout", "audit", "note", "preview", "temporary", "photos"])
def test_drawing_warning_is_separate_from_video_and_booking(tmp_path, monkeypatch, kind):
    monkeypatch.setattr(config, "YOUTUBE_SHORTS", True)
    r = review(tmp_path)
    if kind in ("note", "layout", "audit"):
        r.payload["carousel_review_note"] = "🖼 The carousel will not post as it is: contrast 1.00."
    if kind == "layout":
        draw(tmp_path, held="cannot be set", layout_hold=True)
    if kind in ("audit", "preview"):
        draw(tmp_path, held="contrast", slides={"carousel": [{"name": "slide.jpg"}]})
    if kind == "temporary":
        r.payload["carousel_review_note"] = "🖼 The carousel could not be drawn yet: temporary error."
    if kind == "photos":
        r.posted["carousel_held"] = "no real photo"
    original = deepcopy(r.posted)
    v = review_card.verdict(r, seen=True)
    assert v.ok and r.posted == original
    warning = "Carousel preview unavailable" if kind == "temporary" else "Carousel held"
    for line in (v.short, "\n".join(v.brief)):
        destination = line.splitlines()[0]
        assert "Reel" in destination and "Short" in destination and "carousel" not in destination.lower()
        assert warning in line and r.effect in line
    draw(tmp_path, slides={"carousel": [{"name": "redrawn.jpg"}]})
    restored = review_card.verdict(r, seen=True)
    assert ("carousel" in restored.brief[0]) == (kind != "photos")
    assert ("Carousel held" in restored.short) == (kind == "photos")
    assert "preview unavailable" not in restored.short and r.posted == original


@pytest.mark.parametrize("fields", [{"posting": "dry_run"}, {"scheduling_hold": "wait"}, {"booking_note": "late"}])
def test_hold_survives_the_alternate_timing_messages(tmp_path, fields):
    draw(tmp_path, held="contrast")
    r = review(tmp_path, **fields)
    full = review_card.when_line(r)
    assert "Carousel held" in full and review_card.when_brief(r) == full.splitlines()
    if fields.get("posting") == "dry_run":
        assert "posts nothing" in full


def test_only_a_planned_carousel_is_described(tmp_path):
    draw(tmp_path, held="contrast")
    r = review(tmp_path, carousel_at_slot=False)
    assert "carousel" not in review_card.when_line(r).lower()
    r.posted["copy"]["carousel.instagram"] = "caption"
    assert "Carousel held" in review_card.when_line(r)
    r.posted["documentary"] = True
    assert "carousel" not in review_card.when_line(r).lower()


def test_preview_refusal_survives_a_good_drawing(tmp_path):
    from src.control import carousel_preview_verdict
    draw(tmp_path, slides={"carousel": [{"name": "slide.jpg"}]})
    r = review(tmp_path)
    r.record["carousel"] = {"note": carousel_preview_verdict({"held": "the credits do not fit"})}
    v = review_card.verdict(r, seen=True)
    assert v.ok and "nothing blocks it" not in v.head
    assert "Carousel held" in v.short and "carousel" not in v.brief[0]
    r.record["carousel"] = {"note": carousel_preview_verdict({})}
    assert "carousel" in review_card.when_brief(r)[0]


def test_failed_preview_job_does_not_promise_slides(tmp_path):
    r = review(tmp_path)
    r.record["carousel"] = {"pages": [], "note": "⚠️ It could not be drawn. Tap 🖼 Preview carousel to try again."}
    v = review_card.verdict(r, seen=True)
    assert v.ok and "Carousel preview unavailable" in v.short and "carousel" not in v.brief[0]


def test_drawn_preview_with_inconclusive_posting_check_is_neither_held_nor_ready(tmp_path):
    from src.control import carousel_preview_verdict
    draw(tmp_path, slides={"carousel": [{"name": "slide.jpg"}]})
    r = review(tmp_path)
    r.record["carousel"] = {"note": carousel_preview_verdict({"rehearsal_passed": False})}
    v = review_card.verdict(r, seen=True)
    assert v.ok and "posting check incomplete" in v.short and "carousel" not in v.brief[0]
    assert "held" not in v.short and "unavailable" not in v.short


def test_only_a_verified_preview_answers_carousel_rehearsal(tmp_path, monkeypatch):
    from types import SimpleNamespace
    from src import control, review_panel

    r = review(tmp_path)
    draw(tmp_path, slides={"carousel": [{"name": "slide.jpg"}]})
    video = "🎭 The video would not post like this: check the date."
    slides = "🎭 The carousel would not post like this: its credits do not fit."
    r.payload["rehearsal_note"] = video + "\n" + slides
    original = deepcopy(r.payload)
    db = SimpleNamespace(resolve_run=lambda ref: "r")
    panel = SimpleNamespace(db=db, record=lambda key: r.record, _files=lambda record: [], view=lambda: {})
    monkeypatch.setattr("src.telegram_state.put", lambda *a: None)
    for sure in (False, True):
        result = control.carousel_preview_pages(
            db, "122", lambda _, passed=sure: {"run_dir": str(tmp_path), "rehearsal_passed": passed}
        )
        review_panel.ReviewPanel._preview_done(panel, "r", result)
        v = review_card.verdict(r, seen=True)
        assert ("Carousel held" in v.short) == (not sure)
        assert ("carousel" in v.brief[0]) == sure
        notes = "\n".join(review_card.notes(r))
        assert (slides in notes) == (not sure) and video in notes
        assert r.payload == original
