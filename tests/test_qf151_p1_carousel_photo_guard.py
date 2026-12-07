"""QF-151 P1 round 4 (review F1, ruling F6): a carousel booked undrawn (production: drawn only at its slot) never
posts a photo another post showed.

- The deck's photo selection at its slot skips every photo content_ledger.photo_in_use reports (another run's Reel
  cover, carousel or photo card, or this run's photo card), so no slot is lost (carousel_lazy.draw's `in_use`).
- A backstop right after the drawing, before posting: the drawn photos are checked against the ledger; a repeat is
  held with the reason, never posted.
- Once drawn and clear, the booking's ledger rows are recorded again with the drawn photos.
- A photo card takes any fitting photo of its run's pool; the later carousel draws without it.
The slot runs through PipelineCoordinator._post_carousel_if_due with the QF-81 harness (its renderer stubbed to draw
one slide per photo it is given, each with its still_layout record); nothing is posted (publish_photos stubbed).
"""
from datetime import timedelta
from pathlib import Path

from PIL import Image

from src import content_ledger, still_layout
from tests import test_qf81_lazy_carousels as lazy

coord = lazy.coord   # the QF-81 harness's coordinator fixture (a carousel booked undrawn, drawn at its slot)


def _drawing(c, monkeypatch):
    """The renderer draws one slide per photo it is given, recording that photo on the slide; returns the photo
    lists it was given, one per copy drawn."""
    given = []

    def draw(stills, payload, output_dir, facebook=False, graphics=None, strict_match=False):
        given.append([Path(p).name for p in stills])
        folder = Path(output_dir) / ("carousel_fb" if facebook else "carousel")
        folder.mkdir(parents=True, exist_ok=True)
        slides = []
        for n, photo in enumerate(stills, 1):
            slide = folder / f"carousel_slide_{n:02d}.jpg"
            Image.new("RGB", (8, 8)).save(slide)
            still_layout.save(slide, still_layout.Layout("carousel", (8, 8), (0, 0, 8, 8)),
                              {"archetype": "immersive", "photo": str(photo), "photo_next": str(photo)})
            slides.append(slide)
        return slides
    monkeypatch.setattr(c.multiformat_gen, "generate_carousel_sequence", draw)
    return given


def _shown_by(db, run_id, kind, photo, booking=None):
    plan = content_ledger.PostPlan(topic_id="01_topic", kind=kind, platforms=["facebook"], run_id=run_id,
                                   photos=[str(photo)], post_key=f"{kind}:{run_id}:test")
    content_ledger.record(db, plan, "booked" if booking else "published", booking_id=booking)


def _ledger_photos(db, run_id):
    with db._conn() as conn:
        return [dict(r) for r in conn.execute("SELECT item, state, booking_id, detail FROM content_ledger WHERE "
                                              "post_key = ? AND item = 'photo'", (f"{run_id}:carousel",))]


def test_the_runs_photo_card_takes_a_pool_photo_and_its_carousel_draws_without_it(coord, monkeypatch):
    given = _drawing(coord, monkeypatch)
    run_dir, _ = coord.make("r1", lazy.TUE - timedelta(days=3))
    p1 = run_dir / "photos" / "p1.jpg"
    # on its own day: a carousel never shares a day with a photo card (one non-Reel feed post a day, cand14 S5)
    card = coord.db.add_scheduled_post("r1", "fb_photo", (lazy.TUE + timedelta(days=4)).isoformat(), [],
                                       status="pending")
    _shown_by(coord.db, "r1", "fb_photo", p1, booking=card)          # the card took p1 from the carousel's pool
    carousel = lazy._carousels(coord, "r1")[0]
    assert carousel["files"] == [] and _ledger_photos(coord.db, "r1") == []   # booked undrawn: nothing to check
    lazy._slot(coord, lazy.TUE)
    assert given and all(names == ["p2.jpg"] for names in given)     # the deck never drew the card's photo
    posted = lazy._carousels(coord, "r1")[0]
    assert posted["status"] == "published" and [r[0] for r in coord.posted] == ["r1"]
    assert [Path(p).name for p in content_ledger.carousel_photos(run_dir)] == ["p2.jpg"]
    rows = _ledger_photos(coord.db, "r1")                            # re-recorded with what it drew
    assert rows and {r["booking_id"] for r in rows} == {carousel["id"]} and all("p2.jpg" in r["detail"] for r in rows)


def test_a_drawn_photo_another_run_showed_is_held_at_the_slot_never_posted(coord, monkeypatch):
    _drawing(coord, monkeypatch)
    run_dir, _ = coord.make("r1", lazy.TUE - timedelta(days=3))
    _shown_by(coord.db, "r0", "reel", run_dir / "photos" / "p1.jpg")   # another run's Reel cover showed p1
    monkeypatch.setattr(coord, "_photo_in_use", lambda run_id: (lambda path: None))   # the deck's guard missed it
    lazy._slot(coord, lazy.TUE)
    held = lazy._carousels(coord, "r1")[0]
    assert coord.posted == [] and held["status"] != "published"
    assert "p1.jpg" in str(held.get("detail")) and "shown by" in str(held.get("detail"))
    assert _ledger_photos(coord.db, "r1") == []                      # a held deck records nothing


def test_with_the_guard_the_same_carousel_draws_around_the_other_runs_photo_and_posts(coord, monkeypatch):
    given = _drawing(coord, monkeypatch)
    run_dir, _ = coord.make("r1", lazy.TUE - timedelta(days=3))
    _shown_by(coord.db, "r0", "reel", run_dir / "photos" / "p1.jpg")
    lazy._slot(coord, lazy.TUE)
    assert given and all(names == ["p2.jpg"] for names in given)
    assert lazy._carousels(coord, "r1")[0]["status"] == "published"
