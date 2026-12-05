"""QF-65e: QF-65d's follow-ups for compliance on live posting (item 1 was folded into UI-01h, a2ed7fe1).

Item 2: a gone clip's kind is judged by its recorded path. A guard that src/motion.apply writes AI clips only as
motion/motion_NN.mp4 (with a motion_NN_anchor frame), and the ledger verification also takes a clip made from an
<name>_anchor frame for AI motion, whatever folder its path names.
Item 3 (lander ruling): the ledger's rights_status is decided in one place, ai_label.ledger_rights. "unverified" is
not verified (held off Facebook, Instagram flagged) unless the run's licence record for that source carries a licence
on the posting gate's accepted list and a source URL; every decision is recorded with its reason. Fails closed.
Item 4: a credit withdrawn after render is caught by the posting credit gate (credits.withdrawn_credit, read by the
carousel's caption gate and the Story frames' credit check), never posted on the ledger's older record.

The item-3 and item-2 cases are built by tests/qf65e_cases.py, the builder measure.py uses too.
"""

import json
import re
from pathlib import Path

import pytest

from src import ai_label, config
from tests import qf65e_cases as cases


# ---------------------------------------------------------------- item 3: "unverified", decided in one place

@pytest.mark.parametrize("kind", ["story", "carousel"])
@pytest.mark.parametrize("case", list(cases.CASES))
def test_the_ledgers_rights_status_is_decided_by_the_ruling_and_recorded(tmp_path, monkeypatch, case, kind):
    out = cases.run_case(tmp_path, case, kind, monkeypatch.setattr)
    spec = cases.CASES[case]
    assert out["facebook"] == (spec["expect"] == "pass"), out
    assert out["instagram_flagged"], out                       # the stills have no record: Instagram keeps its flag
    assert out["decision"] == spec["decision"] and out["reason"], out
    assert out["recorded"], out                                # in the result and in the publication record
    if spec["expect"] == "hold":
        assert "are not verified" in out["held_reason"], out
    assert out["matches"]


@pytest.mark.parametrize("entry", [None, [], {}, {"rights_status": None}, {"rights_status": "VERIFIED"}])
def test_a_record_that_cannot_say_its_rights_are_verified_holds(entry):
    decision = ai_label.ledger_rights(entry, "scene_01.mp4")
    assert decision["decision"] == "held" and "scene_01.mp4" in decision["reason"]


def test_our_own_graphic_passes_only_on_its_own_verified_status():
    assert ai_label.ledger_rights({"rights_status": "verified"}, "graphic_map.mp4", pictured=False)["decision"] \
        == "verified"
    # an unverified graphic has no photo licence to pass on
    assert ai_label.ledger_rights({"rights_status": "unverified", "license": "CC BY 4.0",
                                   "source_url": "https://example.org/x"}, "graphic_map.mp4",
                                  pictured=False)["decision"] == "held"


def test_the_ledger_verification_decides_rights_only_through_ledger_rights():
    """One place: _ledger_scene reads no licence field itself (a second reading could disagree with the ruling)."""
    import inspect
    body = inspect.getsource(ai_label._ledger_scene)
    assert "ledger_rights(" in body
    assert not re.search(r"""entry(\.get\(|\[)["'](license|source_url|rights_status|artist)""", body)


# ---------------------------------------------------------------- item 2: the kind of a gone clip

@pytest.mark.parametrize("kind", ["story", "carousel"])
def test_a_gone_clip_made_from_an_anchor_frame_is_ai_whatever_its_path(tmp_path, monkeypatch, kind):
    out = cases.run_case(tmp_path, "anchor_frame_under_parallax", kind, monkeypatch.setattr)
    assert not out["facebook"] and out["instagram_flagged"]
    assert "AI motion clip (scene_01.mp4, made from scene_01_anchor.png)" in out["held_reason"]
    assert out["matches"]


def test_motion_apply_writes_ai_clips_only_as_motion_nn_with_their_anchor_frames(tmp_path, monkeypatch, db):
    """Guard (QF-65d review note 2): the ledger verification knows a gone AI clip by its path (motion/motion_NN)
    or the anchor frame it was made from. A rename of either in src/motion.py, or main.py giving apply another
    folder, would let an AI clip pass as a photo clip: this fails first."""
    import ast

    import main
    from src import motion
    monkeypatch.setattr(config, "MOTION_MAX_CLIPS", 2)
    monkeypatch.setattr(config, "MEDIA_MONTHLY_BUDGET_USD", 50.0)
    monkeypatch.setattr("src.media_budget.allow", lambda *a, **k: True)
    monkeypatch.setattr("src.media_budget.record", lambda *a, **k: None)
    monkeypatch.setattr(motion, "opening_slots", lambda scenes, durations=None: [True] * len(scenes))
    monkeypatch.setattr(motion, "can_move", lambda *a, **k: True)
    monkeypatch.setattr(motion, "_clips_on_disk", lambda work_dir: {})

    def pre_condition(image, out_path=None, archetype=""):
        Path(out_path).write_bytes(Path(image).read_bytes())
        return Path(out_path)

    def provider(img, out, on_billed=None):
        Path(out).write_bytes(b"ai clip of " + Path(img).name.encode())
        return Path(out)
    monkeypatch.setattr(motion, "pre_condition_anchor_frame", pre_condition)
    monkeypatch.setattr(motion, "providers", lambda *a, **k: [("kling-3.0", lambda: True, provider, 0.5)])
    photos = []
    for n in (1, 2):
        photo = tmp_path / "assets" / "t" / f"0{n}_commons.jpg"
        photo.parent.mkdir(parents=True, exist_ok=True)
        photo.write_bytes(cases.FAKE_JPEG + bytes([n]))
        photos.append(photo)
    run = tmp_path / "output" / "run_x"
    scenes, used = motion.apply(db, photos, run / "motion", memo={})
    assert len(used) == 2
    made = sorted(p.relative_to(run).as_posix() for p in run.rglob("*") if p.is_file()
                  and not p.name.endswith(".lineage.json"))
    assert made == ["motion/motion_01.mp4", "motion/motion_01_anchor.png",
                    "motion/motion_02.mp4", "motion/motion_02_anchor.png"]
    assert [Path(s).relative_to(run).as_posix() for s in scenes] == ["motion/motion_01.mp4", "motion/motion_02.mp4"]
    assert all(ai_label._motion(p) for p in made)    # what the ledger verification takes for AI motion
    # main.py gives apply the run's motion/ folder (the path the verification reads)
    calls = [n for n in ast.walk(ast.parse(Path(main.__file__).read_text(encoding="utf-8")))
             if isinstance(n, ast.Call) and isinstance(n.func, ast.Attribute) and n.func.attr == "apply"
             and isinstance(n.func.value, ast.Name) and n.func.value.id == "motion"]
    assert calls and all(ast.unparse(c.args[2]).endswith("/ 'motion'") for c in calls)


# ---------------------------------------------------------------- item 4: a credit withdrawn after render

PHOTO = {"artist": "Ann Lee", "title": "File:Vault.jpg", "license": "CC BY 4.0", "attribution_required": True,
         "source_url": "https://commons.wikimedia.org/wiki/File:Vault.jpg", "license_url": cases.BY4}
WITHDRAWALS = {
    "entry_removed": lambda e: {"images": []},
    "rejected_by_review_unaccepted": lambda e: {"images": [], "rejected_by_review": [{**e, "license": "CC BY-NC 4.0"}]},
    "licence_changed": lambda e: {"images": [{**e, "license": "CC BY-NC 4.0"}]},
    "licence_removed": lambda e: {"images": [{**e, "license": ""}]},
    "source_excluded": lambda e: {"images": [{**e, "source_url": "https://www.davidrumsey.com/luna/x"}]},
}


def _withdraw(credits_file: Path, how: str) -> None:
    entry = json.loads(credits_file.read_text(encoding="utf-8"))["images"][0]
    credits_file.write_text(json.dumps(WITHDRAWALS[how](entry)), encoding="utf-8")


def _ledger_of(run_dir):
    from tests.test_qf126_cc_by_credits import _ledger_asset
    return [_ledger_asset(run_dir, "vault.jpg", PHOTO)]


@pytest.mark.parametrize("how", list(WITHDRAWALS))
def test_a_carousel_whose_photo_credit_was_withdrawn_after_render_is_not_posted(tmp_path, how):
    """Before: the gate fell back to the ledger's record (written at render time) and posted the carousel."""
    from main import CarouselCreditHold
    from tests.test_qf126_cc_by_credits import _coordinator, _recorded_carousel
    slides, run_dir = _recorded_carousel(tmp_path, {"vault.jpg": PHOTO}, ledger=_ledger_of)
    payload = {"carousel_caption": "Swipe through the vault."}
    assert _coordinator()._carousel_request("r1", payload, slides)[0].startswith("Swipe")   # as rendered: posts
    _withdraw(run_dir / "photos" / "credits.json", how)
    with pytest.raises(CarouselCreditHold, match="withdrawn after the video was made") as held:
        _coordinator()._carousel_request("r1", payload, slides)
    assert "vault.jpg" in str(held.value)


def test_a_photo_rejected_in_review_with_a_valid_licence_keeps_its_credit(tmp_path):
    """Lander ruling (round 2): a review rejection (rejected_by_review, the vision review's or the operator's /drop)
    is about content fit, not rights. Its entry, with an accepted licence and a source not excluded, still credits
    it."""
    from src.credits import withdrawn_credit
    from tests.test_qf126_cc_by_credits import _coordinator, _recorded_carousel
    slides, run_dir = _recorded_carousel(tmp_path, {"vault.jpg": PHOTO}, ledger=_ledger_of)
    entry = json.loads((run_dir / "photos" / "credits.json").read_text(encoding="utf-8"))["images"][0]
    (run_dir / "photos" / "credits.json").write_text(json.dumps({"images": [], "rejected_by_review": [
        {**entry, "vision_review": {"reason": "does not show the subject", "kept": False}}]}), encoding="utf-8")
    assert withdrawn_credit(run_dir / "photos" / "vault.jpg") == ""
    assert _coordinator()._carousel_request("r1", {"carousel_caption": "Swipe."}, slides)[0].startswith("Swipe.")


def test_an_unreadable_credit_file_still_leaves_the_photo_to_the_ledger(tmp_path):
    """Unchanged (QF-126 round 2): a credits.json that cannot be read withdraws nothing; the ledger credits it."""
    from tests.test_qf126_cc_by_credits import _coordinator, _recorded_carousel
    slides, _ = _recorded_carousel(tmp_path, {"vault.jpg": PHOTO}, credits="{not json", ledger=_ledger_of)
    assert _coordinator()._carousel_request("r1", {"carousel_caption": "Swipe."}, slides)[0].startswith("Swipe.")


def test_a_carousel_without_slide_records_is_held_when_a_photo_of_its_episode_was_withdrawn(tmp_path):
    from main import CarouselCreditHold
    from tests.test_qf126_cc_by_credits import _coordinator
    from tests.test_qf126_cc_by_credits import _recordless_carousel
    pool = tmp_path / "pool"
    pool.mkdir()
    photo = pool / "vault.jpg"
    photo.write_bytes(b"vault")
    (pool / "credits.json").write_text(json.dumps({"images": [{**PHOTO, "file": "vault.jpg"}]}), encoding="utf-8")
    record = {**PHOTO, "path": str(photo), "file": "vault.jpg", "rights_status": "verified", "origin": "source_media"}
    slides = _recordless_carousel(tmp_path, [record])
    _withdraw(pool / "credits.json", "entry_removed")
    with pytest.raises(CarouselCreditHold, match="withdrawn after the video was made"):
        _coordinator()._carousel_request("r1", {"carousel_caption": "Swipe."}, slides)


@pytest.mark.parametrize("how", list(WITHDRAWALS))
def test_a_story_frame_whose_photo_credit_was_withdrawn_after_drawing_is_a_posting_problem(tmp_path, how):
    from src.multi_format import MultiFormatGenerator, story_credit_report
    from tests.test_qf126c_story_tasl_credit import BY, _payload, _topic
    photo = _topic(tmp_path, BY, "by.jpg")
    run = tmp_path / "run"
    run.mkdir()
    frames = MultiFormatGenerator().generate_story_sequence(photo, _payload(), run, scene_images=[photo])
    assert story_credit_report(frames)["problems"] == []
    _withdraw(photo.parent / "credits.json", how)
    problems = story_credit_report(frames)["problems"]
    assert len(problems) == len(frames) and all("may no longer be shown" in p and "by.jpg" in p for p in problems)


def test_an_illustration_with_its_own_lineage_record_has_no_credit_to_withdraw(tmp_path):
    from src.credits import withdrawn_credit
    art = tmp_path / "beat_images" / "gap_gen_beat04.jpg"
    art.parent.mkdir()
    art.write_bytes(cases.FAKE_JPEG)
    (art.parent / "credits.json").write_text(json.dumps({"images": []}), encoding="utf-8")
    (art.parent / (art.name + ".lineage.json")).write_text(json.dumps({"operation": "image_gen", "sources": []}),
                                                          encoding="utf-8")
    assert withdrawn_credit(art) == ""
