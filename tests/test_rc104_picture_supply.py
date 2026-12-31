"""Check the actual picture claims after the script, before a new take."""
import json

import pytest
from test_prevoice_lines_2026_10_28 import MODERN, REWORDED, world as world_fixture
from test_rc93_pictures import a_row

from src import config, prevoice_lines as pl
from src.credits import save_credits
from src.visual_engine import MissingAssetsError

world = world_fixture
INTRO = "This is the view that survives."
END = "And that is why it matters."


@pytest.fixture
def episode(world, monkeypatch):
    w = world
    monkeypatch.setattr(config, "ASSETS_DIR", w.media[0].parent.parent)
    monkeypatch.setattr(config, "VIDEO_WIDTH", 1080)
    monkeypatch.setattr(config, "VIDEO_HEIGHT", 1920)
    monkeypatch.setattr(w.coord, "_feedback", lambda: {})
    monkeypatch.setattr(w.coord, "_previous_run_dir", lambda: None)
    monkeypatch.setattr(w.coord, "_script_progress", lambda *a: None)
    w.topic["title"] = "The harbour"
    w.files = []
    for n, path in enumerate(w.media):
        path.write_bytes(f"different photo {n}".encode())
        row = a_row(path.name, title="An exterior panorama")
        row["vision_review"]["reason"] = "Wide exterior view of the whole site."
        w.files.append(row)
    w.saved = w.run_dir / "verified_script.json"
    w.payload = {"narration_script": " ".join((INTRO, MODERN, END)), "title": w.topic["title"]}
    w.calls = []

    def judge(narration, photos, title):
        w.calls.append(narration)
        return [{"sentence": s, "kind": kind, "visual": visual, "photo": photo}
                for s, kind, visual, photo in (
                    (INTRO, "shown", "named_subject", 1),
                    ((MODERN, "generable", "kind_of_thing", None) if MODERN in narration else
                     (REWORDED, "shown", "kind_of_thing", 2)),
                    (END, "abstract", "abstract", None))]

    monkeypatch.setattr(pl, "judge", judge)

    def check(payload=None):
        save_credits(w.media[0].parent, {"reviewed": True, "reviewed_by": "operator", "images": w.files})
        verified = payload if payload is not None else w.payload
        w.saved.write_text(json.dumps(verified), encoding="utf-8")
        return w.coord._script_for_voice(w.topic, "run_x", w.run_dir, False, verified, w.media,
                                         w.checkpoints, False, w.saved, lambda: {})
    w.verify = check
    return w


def test_one_spare_view_is_enough_for_one_unpictured_line(episode):
    assert episode.verify()["narration_script"] == episode.payload["narration_script"]
    assert not episode.revisions and len(episode.calls) == 1


def test_a_claimed_view_does_not_count_twice_and_the_one_rewrite_can_save_the_take(episode):
    episode.files[1]["vision_review"]["reason"] = "Close-up detail of a crack in the concrete."
    final = episode.verify()
    assert len(episode.revisions) == 1 and len(episode.calls) == 2
    assert REWORDED in final["narration_script"] and MODERN not in final["narration_script"]
    assert json.loads(episode.saved.read_text(encoding="utf-8")) == final


def test_no_second_try_or_voice_when_the_one_rewrite_does_not_close_the_gap(episode):
    episode.files[1]["vision_review"]["reason"] = "Close-up detail of a crack in the concrete."
    episode.coord.revise_fails = True
    with pytest.raises(MissingAssetsError, match="before the voice") as error:
        episode.verify()
    from src.photo_directions import upload_target
    target = str(error.value).split("/photos upload ", 1)[1]
    assert upload_target(target) == (f"t:{episode.topic['id']}", MODERN)
    saved = json.loads(episode.saved.read_text(encoding="utf-8"))
    assert saved["narration_script"] == episode.payload["narration_script"]
    assert len(episode.revisions) == 1
    with pytest.raises(MissingAssetsError):
        episode.verify(saved)
    assert len(episode.revisions) == 1 and len(episode.calls) == 1


@pytest.mark.parametrize("fault", ["claimed", "off", "licence", "stale", "duplicate", "people", "caption", "hash",
                                    "missing", "detail", "weak", "outside"])
def test_only_an_available_distinct_safe_general_view_counts(episode, fault):
    from src import picture_supply

    w = episode
    folder = w.media[0].parent
    selected = w.files[1]
    data = {"images": w.files, "reviewed": True, "reviewed_by": "operator"}
    if fault == "claimed":
        w.files.reverse()
        w.media.reverse()
    elif fault == "off":
        w.files.pop()
    elif fault == "licence":
        selected["license"] = "All rights reserved"
    elif fault == "stale":
        selected["source_sha256"] = "e" * 64
    elif fault == "duplicate":
        w.media[1].write_bytes(w.media[0].read_bytes())
    elif fault == "people":
        data["reviewed_by"] = "automatic"
        selected["vision_review"]["people_prominent"] = True
    elif fault == "caption":
        selected["vision_review"]["reason"] = "Wide exterior with added captions over the picture."
    elif fault == "hash":
        selected["hash_error"] = True
    elif fault == "missing":
        w.media[1].unlink()
    elif fault == "detail":
        selected["vision_review"]["reason"] = "Close-up detail of a crack in the concrete."
    elif fault == "weak":
        selected["vision_review"]["shows_topic"] = "no"
    elif fault == "outside":
        selected["file"] = "another.png"
        (folder / selected["file"]).write_bytes(b"never offered to the video")
    save_credits(folder, data)
    problem = {"sentence": MODERN, "kind": "generable", "visual": "kind_of_thing"}
    rows = [{"sentence": INTRO, "kind": "shown", "photo": 1}, problem]
    if fault == "claimed":
        rows.append({"sentence": END, "kind": "shown", "photo": 2})
    assert picture_supply.gaps(w.topic, folder, rows, [{"file": p.name} for p in w.media], {}) == [problem]


def test_an_operator_choice_claims_one_view_and_clears_only_its_line(episode):
    from src import picture_supply

    w = episode
    folder = w.media[0].parent
    save_credits(folder, {"images": w.files, "reviewed": True, "reviewed_by": "operator"})
    first = {"sentence": MODERN, "kind": "generable", "visual": "kind_of_thing"}
    second = {"sentence": REWORDED, "kind": "unshown", "visual": "kind_of_thing"}
    third = {"sentence": END, "kind": "abstract", "visual": "abstract"}
    rows = [{"sentence": INTRO, "kind": "shown", "photo": 1}, first, second, third]
    photos = [{"file": p.name} for p in w.media]
    assert picture_supply.gaps(w.topic, folder, rows, photos, {MODERN: w.media[1]}) == [second]


def test_a_flexible_line_leaves_the_only_plan_for_the_specific_line():
    from src.picture_supply import _unmatched

    assert _unmatched([[0, 1], [0]]) == []
    assert _unmatched([[0, 1], [0], [1]]) == [2]
    assert _unmatched([[], [1], [1, 0]]) == [0]
    assert _unmatched([[0, 1], [1, 2], [0]]) == []


def test_a_different_pool_cannot_use_the_old_verdict_to_buy_a_take(episode, monkeypatch):
    from src import picture_supply

    w = episode
    final = w.verify()
    monkeypatch.setattr(pl, "judge", lambda *a: None)
    w.media[1].unlink()
    with pytest.raises(MissingAssetsError, match="before the voice"):
        picture_supply.confirm(w.topic, w.media[0].parent, w.run_dir, final, w.media, {}, new_take=True)
