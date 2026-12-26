"""rc97: after the look a set records how many of its pictures show what its topic asks to see, and waits, with the
reason, while fewer than two do. The real review record, readiness and night; the model's look is a stand-in."""
import pytest
from tests import test_rc92_gate as gate_tests
from tests.test_rc97_asked import TOWER

from src import asset_pipeline as ap, image_review, topic_intake as ti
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
    assert "Asked to see: the two tones (Why does the Nemi Tower change colour?)" in said[0]
    assert "Asked to see" not in said[-1]
