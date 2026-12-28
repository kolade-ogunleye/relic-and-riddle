"""rc97 (operator, 2026-12-26: only finished packages to approve): the carousel is drawn and looked at before every
review, production's too; the slot posts that drawing. One that cannot be drawn never holds the review: its card says
so."""
from pathlib import Path
from types import SimpleNamespace

import pytest
from PIL import Image

from src import carousel_lazy
from src.operator_jobs import JobCancelled
from tests import test_freeze_c6_opfb as opfb


class _Look:
    """The slide audit; `found`: its findings."""
    def __init__(self, found=()):
        self.found = list(found)

    def audit_carousel_slides(self, folder, payload=None):
        return {"issues": self.found}


class _Patch:
    """monkeypatch for opfb._make_run, whose stand-in deck is empty: `draw` draws this test's."""
    def __init__(self, monkeypatch, draw):
        self.monkeypatch, self.draw = monkeypatch, draw

    def setattr(self, target, name, *value, **k):
        if name == "generate_carousel_sequence":
            value = (self.draw,)
        return self.monkeypatch.setattr(target, name, *value, **k)

    def __getattr__(self, name):
        return getattr(self.monkeypatch, name)


@pytest.fixture
def make(db, monkeypatch, tmp_path, curated_payload):
    """`make(draw, found)`: a production run whose slides `draw` draws and whose look finds `found`. Returns (its
    folder, what it recorded, the generator)."""
    import main

    def run(draw=None, found=()):
        gen = opfb._Gen()
        monkeypatch.setattr(main.QualityAuditor, "audit_carousel_slides",
                            lambda self, folder, payload=None: {"issues": list(found)})
        opfb._make_run(db, _Patch(monkeypatch, draw or gen.generate_carousel_sequence), tmp_path, curated_payload)
        return tmp_path / "run", db.get_run("fu1")["script_payload"], gen
    return run


def _card(payload):
    from src.review_card import NOTE_KEYS
    return [payload[k] for k in NOTE_KEYS if payload.get(k)]


def test_production_draws_the_slides_and_the_slot_posts_those(make):
    run, payload, gen = make()
    record = carousel_lazy.load(run)
    assert record["review"]["status"] == carousel_lazy.REVIEW_MARK_LIVE and not record["held"]
    assert [c["facebook"] for c in gen.calls] == [False, True] and "carousel_review_note" not in payload
    assert carousel_lazy.drawn(run) == []                       # nothing where the publisher posts from
    seen = [(s["name"], s["sha256"]) for s in record["slides"]["carousel"]]
    preview = carousel_lazy.draw(run, payload, gen, _Look())    # the preview: at once
    posted = carousel_lazy.render(run, payload, gen, _Look())   # the slot
    assert len(gen.calls) == 2                                  # neither drew again
    assert [(s["name"], s["sha256"]) for s in preview["slides"]["carousel"]] == seen
    assert [(p.name, carousel_lazy._sha256(p)) for p in map(Path, posted)] == seen


def test_what_the_slides_use_changed_since_means_a_new_drawing(make):
    run, payload, gen = make()
    cards = [dict(c) for c in payload["carousel_slides"]]
    cards[0]["heading"] = "Another heading"
    held = carousel_lazy.draw(run, dict(payload, carousel_slides=cards), gen, _Look())
    assert "changed since the run was made" in held["held"] and len(gen.calls) == 2      # never the old slides
    carousel_lazy.discard(run)
    assert not carousel_lazy.draw(run, payload, gen, _Look())["held"] and len(gen.calls) == 4


@pytest.mark.parametrize("error", [RuntimeError("the renderer stopped"), OSError(28, "No space left on device")])
def test_slides_that_cannot_be_drawn_never_hold_the_review(make, db, error):
    def draw(*a, **k):
        raise error
    _run, payload, _gen = make(draw)
    assert db.get_run("fu1")["status"] == "failed"     # past its making: refused by the gate, for its stand-in files
    note, = [n for n in _card(payload) if n.startswith("🖼 The carousel")]
    assert str(error.args[-1]) in note and "video is not affected" in note


def test_a_disk_too_full_to_write_its_record_never_holds_the_review(make, monkeypatch):
    def full(*a, **k):
        raise OSError(28, "No space left on device")
    monkeypatch.setattr(carousel_lazy, "draw", full)
    _run, payload, _gen = make()
    note, = [n for n in _card(payload) if n.startswith("🖼 The carousel")]
    assert "could not be drawn yet" in note and "No space left" in note


def test_slides_their_look_holds_are_said_on_the_card(make):
    run, payload, _gen = make(found=[{"type": "slide", "severity": "major", "issue": "Slide 1 cuts a face."}])
    assert "cuts a face" in carousel_lazy.load(run)["held"]
    assert any("will not post as it is" in n and "cuts a face" in n for n in _card(payload))


def test_a_cancel_while_the_slides_are_drawn_stops_the_run(make, monkeypatch):
    def cancelled(*a, **k):
        raise JobCancelled("Cancelled by operator")
    monkeypatch.setattr(carousel_lazy, "draw_for_review", cancelled)
    with pytest.raises(JobCancelled):
        make()


def test_a_run_stopped_while_drawing_draws_afresh_when_it_goes_on(make, db):
    """The half-drawn deck has no record: it is never taken for a drawing."""
    class Stop(BaseException):
        pass

    def half(stills, payload, out, **k):
        (out / "carousel").mkdir(parents=True)
        Image.new("RGB", (40, 50)).save(out / "carousel" / "carousel_slide_01.jpg")
        raise Stop
    with pytest.raises(Stop):
        make(half)
    with db._conn() as conn:
        conn.execute("DELETE FROM runs WHERE run_id = 'fu1'")
    run, payload, gen = make()
    assert len(gen.calls) == 2 and not carousel_lazy.load(run)["held"] and "carousel_review_note" not in payload


def test_a_later_preview_answers_the_note(make, monkeypatch):
    """rc98: the card went on saying "could not be drawn yet" beside the slides a Preview had drawn since. The payload
    keeps the note (the review is bound to it); the card leaves it out."""
    from src import review_card
    real = carousel_lazy.draw

    def full(*a, **k):
        raise OSError(28, "No space left on device")
    monkeypatch.setattr(carousel_lazy, "draw", full)
    run, payload, gen = make()
    monkeypatch.setattr(carousel_lazy, "draw", real)
    review = SimpleNamespace(payload=payload, run_dir=run, record={}, posted={}, sources=False)
    assert any("could not be drawn yet" in n for n in review_card.notes(review))
    assert not carousel_lazy.draw(run, payload, gen, _Look())["held"]
    assert not any("could not be drawn yet" in n for n in review_card.notes(review))
