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
