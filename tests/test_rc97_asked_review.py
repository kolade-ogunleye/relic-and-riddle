"""rc97: after the look a set records how many of its pictures show what its topic asks to see, and waits, with the
reason, while fewer than two do. The real review record, readiness and night; the model's look is a stand-in."""
from datetime import UTC, datetime, timedelta

import pytest
from tests import test_rc92_gate as gate_tests
from tests.test_rc97_asked import TOWER

from src import asked_pictures, asset_pipeline as ap, image_review, topic_intake as ti
from src.credits import load_credits

world = gate_tests.world   # its fixture


def _reviewed(world, monkeypatch, showing, n=12, **fields):
    """The real review of a set of `n` new pictures, of which the look finds what is asked in the first `showing`."""
    from src.image_review import PhotoVerdict
    world.pictures("t", n, reviewed=False, unchecked=n)
    gate_tests._edit(world, "t", **{ti.SEARCH_COMPLETE: "", **fields})   # its categories filled it
    monkeypatch.setattr(image_review, "_verdicts", lambda topic, folder, images, **k: {
        i: PhotoVerdict(index=i, shows_topic="yes", usable=True, safe=True, quality=4, depiction="original", reason="x",
                        shows_asked=i <= showing) for i in range(1, len(images) + 1)})
    monkeypatch.setattr(image_review.main_subjects, "of", lambda *a, **k: {})
    monkeypatch.setattr(image_review.main_subjects, "about", lambda *a, **k: "")
    monkeypatch.setattr(image_review.main_subjects, "keep", lambda *a, **k: None)
    image_review.review_pool(TOWER, world.assets / "t")
    return load_credits(world.assets / "t")


@pytest.mark.parametrize("showing, note", [
    (0, "no picture shows the two tones yet"), (1, "only 1 picture shows the two tones, 2 are needed"), (2, "")])
def test_a_set_without_it_is_not_approved_and_says_why(world, monkeypatch, showing, note):
    credits = _reviewed(world, monkeypatch, showing)
    assert (credits["reviewed"], credits["asked_shown"], credits["asked_note"]) == (not note, showing, note)
    assert len(credits["asked_files"]) == showing
    seen = ti.pictures("t")
    if note:
        assert seen.kind == ti.SHORT and seen.why == note[0].upper() + note[1:] and note in credits["review_note"]
        assert note in ap.not_ready_reason("t", world.assets)
        assert ti.due_for_search([TOWER]) == [TOWER]                # the next night looks for it
    else:
        assert seen.kind == ti.IN


def test_the_night_searches_a_full_set_that_is_held_for_it(world, monkeypatch):
    _reviewed(world, monkeypatch, 0, 20)
    asked = []
    monkeypatch.setattr(ap, "_fetch", lambda tid, *a, **k: asked.append(tid) or True)
    ti.look_for_pictures([TOWER])
    assert asked == ["t"]


def test_a_set_approved_before_or_by_you_stays_so(world, monkeypatch):
    assert _reviewed(world, monkeypatch, 0, reviewed_by="vision")["reviewed"] is True
    gate_tests._edit(world, "t", reviewed=True, reviewed_by="operator")
    assert ti.pictures("t").kind == ti.IN


def test_the_look_is_told_what_is_asked(monkeypatch, tmp_path):
    said = []
    monkeypatch.setattr(image_review.free_llm, "call", lambda system, content, *a, **k: said.append(
        content[0]["text"]) or (_ for _ in ()).throw(image_review.LLMError("no model")))
    subjects = {"subjects": [], "by": "none"}
    for topic in (TOWER, {**TOWER, "title": "The Nemi Tower", "hook": "Who built it?"}):
        assert image_review._batch_verdicts(topic, tmp_path, [], subjects) is None
    assert ("Asked to see: the two tones (Why does the Nemi Tower change colour?); any of these counts: colour,"
            in said[0])
    assert "Asked to see" not in said[-1]


def test_the_look_is_booked_as_a_picture_review(monkeypatch, tmp_path):
    from src.llm import current_task
    booked = []

    def call(*a, **k):
        booked.append(current_task())
        raise image_review.LLMError("no model")
    monkeypatch.setattr(image_review.free_llm, "call", call)
    image_review._batch_verdicts(TOWER, tmp_path, [], {"subjects": [], "by": "none"})
    assert set(booked) == {"image_review"}


def test_one_whole_search_without_it_ends_the_wait(world, monkeypatch):
    credits = _reviewed(world, monkeypatch, 0, asked_looked=True)
    assert credits["reviewed"] is True and credits["asked_note"] and credits["asked_missed"] is True


def test_the_wait_ends_after_two_nights_without_any_search(world, monkeypatch):
    since = _reviewed(world, monkeypatch, 0)[asked_pictures.SINCE]
    monkeypatch.setattr(ap, "_fetch", lambda *a, **k: False)                            # no search is ever made
    monkeypatch.setattr(image_review, "_verdicts", lambda *a, **k: pytest.fail("every picture was looked at already"))
    ti.look_for_pictures([TOWER])
    assert load_credits(world.assets / "t")[asked_pictures.SINCE] == since              # the first night: not anew
    gate_tests._edit(world, "t", asked_held_since=(datetime.now(UTC) - asked_pictures.HOLD_FOR).isoformat())
    assert ti.pictures("t").kind == ti.APPROVE
    ti.look_for_pictures([TOWER])
    credits = load_credits(world.assets / "t")
    assert credits["reviewed"] is True and ti.pictures("t").ready
    assert credits["asked_note"] == ti.pictures("t").missed == "no picture shows the two tones yet"


def test_a_full_set_is_not_searched_for_it_night_after_night(world, monkeypatch):
    _reviewed(world, monkeypatch, 0, 20)
    nights = []
    monkeypatch.setattr(ap, "_fetch", lambda *a, **k: nights.append(1) or True)
    for night in range(5):
        gate_tests._edit(world, "t", asked_held_since=(datetime.now(UTC) - timedelta(days=night)).isoformat()
                         if not load_credits(world.assets / "t")["reviewed"] else "",
                         pool_fetched_at=(datetime.now(UTC) - timedelta(days=1)).isoformat())
        ti.look_for_pictures([TOWER])
    assert len(nights) == 2


@pytest.mark.parametrize("fields", [{"asked_no_hold": "record only"}, {"title": "The Nemi Tower: The Hidden Colour"}])
def test_what_cannot_be_shown_is_recorded_and_never_held(world, monkeypatch, fields):
    monkeypatch.setitem(TOWER, *next(iter(fields.items())))
    credits = _reviewed(world, monkeypatch, 0)
    assert credits["reviewed"] is True and credits["asked_shown"] == 0 and credits["asked_note"]
    assert ti.pictures("t").missed == ""


def test_a_topic_made_without_its_answer_is_the_last_the_day_takes_by_itself(world, monkeypatch):
    _reviewed(world, monkeypatch, 0, asked_looked=True)
    plain = [{"id": f"p{n}", "title": "P", "priority": 0} for n in range(3)]
    states = {"t": ti.pictures("t"), **{p["id"]: ti.Intake(kind) for p, kind in zip(
        plain, (ti.IN, ti.SHORT, ti.UNREADABLE), strict=True)}}
    topic = {**TOWER, "priority": 0}
    assert ti.in_order([topic, *plain], states)[-1] is topic
    assert ti.in_order([{**topic, "priority": 1}, *plain], states)[0]["id"] == "t"      # you start it
    gate_tests._edit(world, "t", reviewed_by="operator")
    assert ti.pictures("t").missed == ""                                                # your yes: as every other
