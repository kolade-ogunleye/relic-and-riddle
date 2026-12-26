"""rc97: after the look a set records how many of its pictures show what its topic asks to see, and waits, with the
reason, while fewer than two do. The real review record, readiness and night; the model's look is a stand-in."""
from datetime import UTC, datetime, timedelta

import pytest
from tests import test_rc92_gate as gate_tests
from tests.test_rc92_gate import A, B
from tests.test_rc97_asked import TOWER

import main
from src import asked_pictures, asset_pipeline as ap, image_review, queue_page, topic_intake as ti
from src.credits import load_credits

world = gate_tests.world   # its fixture


def _reviewed(world, monkeypatch, showing, n=12, tid="t", **fields):
    """The real review of a set of `n` new pictures, of which the look finds what is asked in the first `showing`."""
    from src.image_review import PhotoVerdict
    world.pictures(tid, n, reviewed=False, unchecked=n)
    gate_tests._edit(world, tid, **{ti.SEARCH_COMPLETE: "", **fields})   # its categories filled it
    monkeypatch.setattr(image_review, "_verdicts", lambda topic, folder, images, **k: {
        i: PhotoVerdict(index=i, shows_topic="yes", usable=True, safe=True, quality=4, depiction="original", reason="x",
                        shows_asked=i <= showing) for i in range(1, len(images) + 1)})
    monkeypatch.setattr(image_review.main_subjects, "of", lambda *a, **k: {})
    monkeypatch.setattr(image_review.main_subjects, "about", lambda *a, **k: "")
    monkeypatch.setattr(image_review.main_subjects, "keep", lambda *a, **k: None)
    image_review.review_pool(TOWER, world.assets / tid)
    return load_credits(world.assets / tid)


def _missed(world, monkeypatch, tid=A):
    """A set approved without the picture its topic's whole question asks for."""
    monkeypatch.setitem(TOWER, "id", tid)
    _reviewed(world, monkeypatch, 0, 12, tid=tid, asked_looked=True)
    monkeypatch.setitem(TOWER, "id", "t")
    assert ti.pictures(tid).kind == ti.MISSED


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
    assert credits["reviewed"] is True and credits["asked_note"] and credits["asked_missed"]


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
    assert credits["reviewed"] is True and ti.pictures("t").kind == ti.MISSED
    assert ti.pictures("t").why == "No picture shows the two tones yet"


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
    assert ti.pictures("t").kind == ti.IN


def test_a_topic_whose_picture_is_not_found_is_never_made_by_itself(world, monkeypatch):
    from src import cadence, control
    world.pictures(B)
    _missed(world, monkeypatch)
    for tid in (A, B):
        world.facts(tid)
    world.db.bump_topic(A)                                          # to the front, and still not by itself
    out = []
    assert A not in {t["id"] for t in ti.for_today(world.db.ranked_topics(), out)}
    assert [(t["id"], why) for t, why in out] == [(A, "no picture shows the two tones yet")]
    state = world.state(A)
    assert not state.ready and not state.pictures_ready and world.state(B).ready
    assert cadence.ready_topics(world.db) == (1, 0)                 # the supply, Home's count and the low warning
    assert control.new_version_short(world.db, None) == ""
    assert A not in {t["id"] for t in main.prebuild_candidates(world.db, 9, 9)}       # and costs no research
    assert ap.first_ready([world.db.get_topic_by_id(A)], world.assets)["id"] == A     # started by name
    from src.telegram_images import topic_ref
    words, buttons = queue_page.topic_page(world.db, world.assets, topic_ref(A), None)
    assert "it is not made by itself; you can start it" in words and "v2.make" in str(buttons)
    gate_tests._edit(world, A, reviewed_by="operator")
    assert world.state(A).ready                                     # your approval of its pictures


def test_it_is_looked_for_again_after_the_rest_and_one_a_night(world, monkeypatch):
    ids = ("t", A)
    for tid in ids:
        _missed(world, monkeypatch, tid)
    topics = [{**TOWER, "id": tid} for tid in ids]
    searched = []
    monkeypatch.setattr(ap, "_fetch", lambda tid, *a, **k: searched.append(tid) or True)
    ti.look_for_pictures(topics)
    assert searched == [] and ti.due_for_search(topics, now=datetime.now(UTC) + timedelta(days=29)) == []
    past = (datetime.now(UTC) - timedelta(days=31)).isoformat()
    for tid in ids:
        gate_tests._edit(world, tid, asked_missed=past, pool_search_complete_at=past, pool_fetched_at=past)
    ti.look_for_pictures(topics)
    assert searched == ["t"]
    ti.look_for_pictures(topics)
    assert searched == ["t", A]                                     # the other one the next night
    ti.look_for_pictures(topics)
    assert len(searched) == 2 and ti.pictures("t").kind == ti.MISSED


def test_a_later_find_brings_it_back(world, monkeypatch):
    _missed(world, monkeypatch)
    folder = world.assets / A
    rows = load_credits(folder)["images"]
    for row in rows[:2]:
        row["vision_review"]["shows_asked"] = True
    gate_tests._edit(world, A, images=rows, review_fingerprint="", reviewed=False)
    image_review.review_pool({**TOWER, "id": A}, folder)
    credits = load_credits(folder)
    assert credits["asked_missed"] == "" and ti.pictures(A).kind == ti.IN


# ---- the review of 2026-12-26: a state that changes while someone is choosing
@pytest.mark.parametrize("how", ["the wait ran out", "the run's own search found none"])
def test_a_run_that_chooses_never_takes_what_became_missed_just_then(world, monkeypatch, how):
    monkeypatch.setitem(TOWER, "id", A)
    _reviewed(world, monkeypatch, 0, 12, tid=A)

    def search(*_a, **_k):
        gate_tests._edit(world, A, asked_looked=True, pool_search_complete_at=datetime.now(UTC).isoformat())
        return True
    if how == "the wait ran out":
        gate_tests._edit(world, A, asked_held_since=(datetime.now(UTC) - timedelta(hours=45)).isoformat())
    monkeypatch.setattr(ap, "_fetch", search if how != "the wait ran out" else lambda *_a, **_k: False)
    passed: list = []
    with ap.choosing():
        assert ap.first_ready([dict(TOWER)], world.assets, passed) is None
    assert ti.pictures(A).kind == ti.MISSED and passed and passed[0][1]
    assert ap.first_ready([dict(TOWER)], world.assets)["id"] == A          # started by name


@pytest.mark.parametrize("state", ["held", "missed"])
def test_an_idea_is_set_aside_for_what_its_pictures_do_not_show(world, monkeypatch, state):
    from src import idea_pool, topic_proposer
    monkeypatch.setitem(TOWER, "id", A)
    _reviewed(world, monkeypatch, 0, 12, tid=A)
    monkeypatch.setattr(ap, "_fetch", lambda *_a, **_k: False)
    monkeypatch.setattr(topic_proposer, "bank_topic", lambda _r: dict(TOWER))
    if state == "missed":
        gate_tests._edit(world, A, asked_looked=True)
        image_review.review_pool(dict(TOWER), world.assets / A)
    with pytest.raises(idea_pool.TooFewPictures) as said:
        idea_pool._pictures(world.db, {"spec": True, "record": {"slug": A}, "idea": {}})
    assert "it needs" not in str(said.value)


def _screened(world, monkeypatch, showing, **fields):
    from src.image_review import PhotoVerdict
    world.pictures("t", 12, reviewed=False, unchecked=12)
    gate_tests._edit(world, "t", **fields)
    monkeypatch.setattr(image_review, "_verdicts", lambda topic, folder, images, **k: {
        i: PhotoVerdict(index=i, shows_topic="yes", usable=True, safe=True, quality=4, depiction="original", reason="x",
                        shows_asked=i <= showing) for i in range(1, len(images) + 1)})
    for name, value in (("of", {}), ("about", ""), ("keep", None)):
        monkeypatch.setattr(image_review.main_subjects, name, lambda *a, _v=value, **k: _v)
    assert image_review.screen_unchecked(TOWER, world.assets / "t") == 12
    return load_credits(world.assets / "t")


def test_a_look_by_hand_records_it_too_and_decides_nothing(world, monkeypatch):
    credits = _screened(world, monkeypatch, 0)
    assert credits["asked_shown"] == 0 and credits["asked_note"] == "no picture shows the two tones yet"
    assert credits["reviewed"] is False and asked_pictures.holding(credits)
    credits = _screened(world, monkeypatch, 2)
    assert credits["asked_shown"] == 2 and credits["reviewed"] is False and not asked_pictures.holding(credits)
    credits = _screened(world, monkeypatch, 0, reviewed=True, reviewed_by="vision", asked_missed="")
    assert credits["reviewed"] is True and not credits["asked_missed"] and ti.pictures("t").kind == ti.IN
    since = datetime.now(UTC).isoformat()
    credits = _screened(world, monkeypatch, 2, reviewed=True, reviewed_by="vision", asked_missed=since)
    assert credits["asked_missed"] == ""                            # a find by hand brings it back


def test_a_weak_picture_of_it_counts_for_nothing():
    """Judged to show the weapons, and too dark to use: the set still waits for two that do."""
    look = {"shows_topic": "yes", "usable": True, "safe": True, "shows_asked": True}
    good = {"file": "1.jpg", "vision_review": look}
    weak = {"file": "2.jpg", "vision_review": {**look, "usable": False}}
    record = asked_pictures.Asked(TOWER).record([good, weak])
    assert record["asked_files"] == ["1.jpg"] and record["asked_note"].startswith("only 1 picture shows")
    unseen = {"file": "3.jpg", "title": "File:Tower colour.jpg"}   # not looked at yet: its record is believed
    assert asked_pictures.Asked(TOWER).record([good, unseen])["asked_shown"] == 2
