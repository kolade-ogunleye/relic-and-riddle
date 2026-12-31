"""Check the actual picture claims after the script, before a new take."""
import json
from typing import Any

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
    import numpy as np
    from PIL import Image
    for n, path in enumerate(w.media):
        data = np.random.default_rng(n).integers(0, 256, (160, 90, 3), dtype=np.uint8)
        Image.fromarray(data).save(path, "PNG")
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

    def prepare(payload=None):
        save_credits(w.media[0].parent, {"reviewed": True, "reviewed_by": "operator", "images": w.files})
        verified = payload if payload is not None else w.payload
        w.saved.write_text(json.dumps(verified), encoding="utf-8")
        return w.coord._script_for_voice(w.topic, "run_x", w.run_dir, False, verified, w.media,
                                         w.checkpoints, False, w.saved, lambda: {})

    def take(payload):
        from src import picture_supply
        picture_supply.confirm(w.topic, w.media[0].parent, w.run_dir, payload, w.media,
                               w.coord._feedback(), new_take=True)
        return payload
    w.prepare, w.take = prepare, take
    w.verify = lambda payload=None: take(prepare(payload))
    return w


@pytest.mark.parametrize("method", ["upload", "note"])
@pytest.mark.parametrize("turned", [True, False])
def test_a_hook_keeps_the_first_approved_photo_for_screening_and_selection(episode, monkeypatch, method, turned):
    from src import beat_images, operator_photos as op, photo_directions as pd, visual_engine

    w = episode
    folder = w.media[0].parent
    engine = visual_engine.VisualEngine(folder.parent)
    w.coord.visual_engine = engine
    monkeypatch.setattr(visual_engine, "MIN_SCENE_IMAGES", 2)
    data = dict(reviewed=True, reviewed_by="operator", images=w.files)
    save_credits(folder, data)
    original = engine.get_scene_sequence(w.topic)
    chosen = original[0]
    if method == "upload":
        pd.attach(data, folder, chosen, INTRO)
        save_credits(folder, data)
        feedback = {}
    else:
        number = next(n for n, (path, _) in pd._usable(folder, data).items() if path == chosen)
        text = f"Use photo {number} for “{INTRO}”"
        feedback = {"text": text, pd.FIELD: pd.capture(folder.name, text)}
    movie = folder / "hook_motion.mp4"
    movie.write_bytes(b"movie")
    screened = []

    def screen(paths, *args, **kwargs):
        screened.extend(paths)
        return paths

    monkeypatch.setattr(beat_images, "without_burned_in_text", screen)
    monkeypatch.setattr(w.coord, "_screen_photos", lambda _: None)
    monkeypatch.setattr(w.coord, "_upright_photos", lambda _: {chosen.name} if turned else set())
    media, excluded = w.coord._video_photos(w.topic)
    selection = op.requests(folder.name, INTRO, feedback)
    assert selection == {INTRO: chosen}
    assert media[0] == movie and screened == media
    if turned:
        assert chosen.name in excluded and chosen not in media
        with pytest.raises(MissingAssetsError):
            op.prepare(selection, media)
    else:
        assert screened == [movie, *original[1:], chosen]
        assert len(op.prepare(selection, media)) == 1
        assert engine.get_scene_sequence(w.topic) == media  # a refill uses the same engine


@pytest.mark.parametrize("reassign", [False, True])
def test_an_upload_changed_during_the_second_look_stops_before_voice(episode, monkeypatch, reassign):
    from src import photo_directions as pd

    w = episode
    folder = w.media[0].parent
    w.files[1]["vision_review"]["reason"] = "Close-up detail of a crack in the concrete."
    data = dict(reviewed=True, reviewed_by="operator", images=w.files)
    pd.attach(data, folder, w.media[0], INTRO)
    save_credits(folder, data)
    judge = pl.judge

    def changing(narration, photos, title):
        rows = judge(narration, photos, title)
        if REWORDED in narration:
            data.pop(pd.SENT)
            if reassign:
                pd.attach(data, folder, w.media[1], INTRO)
            save_credits(folder, data)
        return rows

    monkeypatch.setattr(pl, "judge", changing)
    w.saved.write_text(json.dumps(w.payload), encoding="utf-8")
    with pytest.raises(MissingAssetsError, match="changed"):
        w.coord._script_for_voice(w.topic, "run_x", w.run_dir, False, w.payload, w.media,
                                  w.checkpoints, False, w.saved, lambda: {})
    assert len(w.calls) == 2 and len(w.revisions) == 1


@pytest.mark.parametrize("first", ["upload", "note", "none"])
@pytest.mark.parametrize("has_upload", [True, False])
def test_rewording_can_activate_a_photo_attached_to_the_revised_sentence(episode, monkeypatch, first, has_upload):
    from src import photo_directions as pd

    w = episode
    folder = w.media[0].parent
    w.files[1]["vision_review"]["reason"] = "Close-up detail of a crack in the concrete."
    data = dict(reviewed=True, reviewed_by="operator", images=w.files)
    if first == "upload":
        pd.attach(data, folder, w.media[0], INTRO)
    if has_upload:
        pd.attach(data, folder, w.media[1], REWORDED)
    save_credits(folder, data)
    if first == "note":
        text = f"Use photo 1 for “{INTRO}”"
        feedback = {"text": text, pd.FIELD: pd.capture(w.topic["id"], text)}
        monkeypatch.setattr(w.coord, "_feedback", lambda: feedback)
    judge = pl.judge

    def named(*args):
        rows = judge(*args)
        assert rows
        if rows[1]["sentence"] == REWORDED:
            rows[1].update(kind="unshown", visual="named_subject", photo=None)
        return rows

    monkeypatch.setattr(pl, "judge", named)
    w.saved.write_text(json.dumps(w.payload), encoding="utf-8")
    out = w.coord._script_for_voice(w.topic, "run_x", w.run_dir, False, w.payload, w.media,
                                    w.checkpoints, False, w.saved, lambda: {})
    assert len(w.revisions) == 1 and len(w.calls) == 2
    if has_upload:
        assert REWORDED in w.take(out)["narration_script"] and not out[pl.STAGE]["unshown"]
        assert out[pl.STAGE]["rewritten"] == [MODERN]
    else:
        assert MODERN in out["narration_script"]
        with pytest.raises(MissingAssetsError):
            w.take(out)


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


@pytest.mark.parametrize("fault", ["rights", "stale", "disappeared", "non-image", "unapproved", "empty", "different"])
def test_a_shown_photo_must_be_available_even_if_nothing_needs_a_spare(episode, fault, tmp_path):
    from src.credits import sha256_file

    w = episode
    w.payload["narration_script"] = w.payload["narration_script"].replace(MODERN, REWORDED)
    result = w.prepare()
    path = w.media[0]
    data: dict[str, Any] = dict(reviewed=True, reviewed_by="operator", images=w.files)
    if fault == "rights":
        w.files[0]["license"] = "All rights reserved"
    elif fault == "stale":
        w.files[0]["source_sha256"] = "a" * 64
    elif fault == "non-image":
        path.write_bytes(b"not a photo")
        w.files[0]["source_sha256"] = sha256_file(path)
    elif fault == "disappeared":
        path.unlink()
    elif fault == "different":
        other = tmp_path / path.name
        other.write_bytes(w.media[1].read_bytes())
        w.media[0] = other
        w.take = lambda p: _take_at(w, p, path.parent)
    elif fault == "unapproved":
        data["reviewed"] = False
    else:
        data["images"] = []
    save_credits(path.parent, data)
    with pytest.raises(MissingAssetsError, match="before the voice"):
        w.take(result)


def _take_at(w, payload, root):
    from src import picture_supply
    picture_supply.confirm(w.topic, root, w.run_dir, payload, w.media, w.coord._feedback(), new_take=True)


def test_a_re_encoded_copy_without_stored_hashes_is_not_a_spare(episode):
    from PIL import Image

    w = episode
    with Image.open(w.media[0]) as im:
        im.save(w.media[1], "PNG", compress_level=0)
    assert w.media[0].read_bytes() != w.media[1].read_bytes()
    w.coord.revise_fails = True
    with pytest.raises(MissingAssetsError, match="before the voice"):
        w.verify()


def test_the_voice_check_never_blocks_reuse_of_a_recorded_take(episode):
    from src.audio_engine import VOICEOVER_FILE

    w = episode
    w.files[1]["vision_review"]["reason"] = "Close-up detail of concrete."
    w.coord.revise_fails = True
    with pytest.raises(MissingAssetsError):
        w.verify()
    (w.run_dir / VOICEOVER_FILE).write_bytes(b"licensed take")
    (w.run_dir / "words.json").write_text("[]", encoding="utf-8")
    loaded = w.prepare(json.loads(w.saved.read_text(encoding="utf-8")))
    assert loaded["narration_script"] == w.payload["narration_script"]
    assert len(w.calls) == len(w.revisions) == 1


def test_a_missing_plan_on_kept_words_is_checked_and_recorded_only_once(episode):
    w = episode
    save_credits(w.media[0].parent, {"reviewed": True, "reviewed_by": "operator", "images": w.files})
    w.take(w.payload)
    w.take(w.payload)   # another speed
    photos = pl.pool_descriptions(w.media[0].parent, w.media)
    assert len(w.calls) == 1 and w.checkpoints.reusable(pl.STAGE, pl.keys(w.payload["narration_script"], photos))


def test_a_changed_pool_cannot_spend_another_rewrite_in_the_same_run(episode):
    w = episode
    w.coord.revise_fails = True
    for detail in ("brick", "concrete"):
        w.files[1]["vision_review"]["reason"] = f"Close-up detail of {detail}."
        with pytest.raises(MissingAssetsError):
            w.verify()
    assert len(w.revisions) == 1


def test_protected_lines_take_their_only_spare_before_a_flexible_line(episode):
    from src import picture_supply

    w = episode
    folder = w.media[0].parent
    save_credits(folder, {"reviewed": True, "reviewed_by": "operator", "images": w.files})
    fixed = dict(sentence=REWORDED, kind="generable", visual="kind_of_thing", protected=True, sourced=True)
    flexible = dict(sentence=MODERN, kind="generable", visual="kind_of_thing")
    for pair in ([fixed, flexible], [flexible, fixed]):
        rows = [{"sentence": INTRO, "kind": "shown", "photo": 1}, *pair]
        photos = [{"file": p.name} for p in w.media]
        assert picture_supply.rewrite([], w.topic, folder, rows, photos, {}) == [flexible]


@pytest.mark.parametrize("method", ["note", "upload"])
def test_a_chosen_picture_prevents_search_and_rewording_of_its_line(episode, monkeypatch, method):
    from src import photo_directions as pd

    w = episode
    folder = w.media[0].parent
    data = dict(reviewed=True, reviewed_by="operator", images=w.files)
    feedback = {}
    if method == "upload":
        pd.attach(data, folder, w.media[1], MODERN)
    save_credits(folder, data)
    if method == "note":
        text = f"Use photo 2 for “{MODERN}”"
        feedback = {"text": text, pd.FIELD: pd.capture(w.topic["id"], text)}
    monkeypatch.setattr(w.coord, "_feedback", lambda: feedback)
    judge = pl.judge

    def named(*a):
        rows = judge(*a)
        assert rows
        if rows[1]["sentence"] == MODERN:
            rows[1].update(kind="unshown", visual="named_subject")
        return rows
    monkeypatch.setattr(pl, "judge", named)
    monkeypatch.setattr(w.coord, "_picture_side", lambda *a, **k: pytest.fail("searched for a selected line"))
    w.saved.write_text(json.dumps(w.payload), encoding="utf-8")
    script = w.coord._script_for_voice(w.topic, "run_x", w.run_dir, False, w.payload, w.media,
                                       w.checkpoints, False, w.saved, lambda: {})
    assert w.take(script)["narration_script"] == w.payload["narration_script"]
    assert not w.revisions and len(w.calls) == 1


@pytest.mark.parametrize("source", ["reserve", "search"])
def test_a_description_without_its_source_cannot_authorize_a_take(episode, source):
    w = episode
    folder = w.media[0].parent
    save_credits(folder, dict(reviewed=True, reviewed_by="operator", images=w.files))
    name = "lost.jpg"
    side: dict[str, Any] = {"photos": [{"file": name, "text": "Complete harbour."}]}
    if source == "search":
        side["found"] = [dict(a_row(str(w.run_dir / "beat_images" / name)), looked="Complete harbour.")]
    else:
        side["reserve"] = [name]
    (w.run_dir / pl.SIDE_FILE).write_text(json.dumps(side), encoding="utf-8")
    photos = pl.pool_descriptions(folder, w.media) + side["photos"]
    rows = pl.judge(w.payload["narration_script"], photos, w.topic["title"])
    assert rows
    rows[1].update(kind="shown", visual="named_subject", photo=3)
    key = pl.keys(w.payload["narration_script"], photos)
    record = w.run_dir / pl.RECORD_FILE
    record.write_text(json.dumps(dict(key, photos=photos, verdicts=rows)), encoding="utf-8")
    w.checkpoints.complete(pl.STAGE, key, [record])
    with pytest.raises(MissingAssetsError, match="before the voice"):
        w.take(w.payload)


def test_a_tampered_abstract_verdict_cannot_make_a_concrete_sentence_free(episode, monkeypatch):
    w = episode
    w.files[1]["vision_review"]["reason"] = "Close-up detail of concrete."
    w.coord.revise_fails = True
    with pytest.raises(MissingAssetsError):
        w.verify()
    path = w.run_dir / pl.RECORD_FILE
    data = json.loads(path.read_text(encoding="utf-8"))
    data["verdicts"][1]["visual"] = "abstract"
    path.write_text(json.dumps(data), encoding="utf-8")
    monkeypatch.setattr(pl, "judge", lambda *a: None)
    with pytest.raises(MissingAssetsError, match="before the voice"):
        w.take(w.payload)


def test_a_partly_relevant_scale_model_is_a_plan_when_the_renderer_allows_it(episode):
    from src import picture_supply

    w = episode
    folder = w.media[0].parent
    w.files[1]["vision_review"].update(reason="Scale model of the whole site.", shows_topic="partly")
    save_credits(folder, {"reviewed": True, "reviewed_by": "operator", "images": w.files})
    rows = [{"sentence": INTRO, "kind": "shown", "photo": 1},
            {"sentence": REWORDED, "kind": "unshown", "visual": "named_subject"}]
    photos = [{"file": p.name} for p in w.media]
    assert not picture_supply.gaps(w.topic, folder, rows, photos, {})


def test_a_model_outage_makes_one_attempt_before_it_holds_the_new_take(episode, monkeypatch):
    from src import picture_supply

    w = episode
    called = []
    monkeypatch.setattr(pl, "judge", lambda *a: called.append(1))
    payload = w.prepare()
    attempt = getattr(w.coord, "_picture_attempt", None)
    with pytest.raises(MissingAssetsError, match="before the voice"):
        picture_supply.confirm(w.topic, w.media[0].parent, w.run_dir, payload, w.media, {},
                               new_take=True, attempted=attempt == "run_x")
    assert called == [1]



@pytest.mark.parametrize("source", ["reserve", "search"])
def test_a_current_side_photo_counts_only_while_the_original_evidence_holds(episode, monkeypatch, source):
    import numpy as np
    from PIL import Image

    from src import image_review

    w = episode
    folder = w.media[0].parent
    images = list(w.files)
    side = {}

    def write(path, seed):
        path.parent.mkdir(exist_ok=True)
        pixels = np.random.default_rng(seed).integers(0, 256, (160, 90, 3), dtype=np.uint8)
        Image.fromarray(pixels).save(path, "PNG")

    if source == "reserve":
        extras = []
        for i in range(image_review.CONTEXT_SHOTS_MAX + 1):
            row = a_row(f"context-{i}.png", title="Quayside")
            row["vision_review"].update(reason="A view across the harbour.", shows_topic="partly")
            write(folder / row["file"], 10 + i)
            extras.append(row)
        images.extend(extras)
        reserved, = image_review.reserve_photos(images)
        path = folder / reserved["file"]
        side["reserve"] = [path.name]
    else:
        path = w.run_dir / "beat_images" / "quay.png"
        write(path, 20)
        found = dict(a_row(str(path), title="Quayside"), looked="A view across the harbour.")
        side["found"] = [found]
        save_credits(path.parent, {"images": [dict(found, file=path.name)]})
    save_credits(folder, dict(reviewed=True, reviewed_by="operator", images=images))
    side["photos"] = (pl.pool_descriptions(folder, [path]) if source == "reserve"
                      else [pl.found_description(side["found"][0])])
    (w.run_dir / pl.SIDE_FILE).write_text(json.dumps(side), encoding="utf-8")
    judge = pl.judge

    def harbour(*args):
        rows = judge(*args)
        assert rows
        rows[1].update(kind="shown", visual="named_subject", photo=3)
        return rows

    monkeypatch.setattr(pl, "judge", harbour)
    w.take(w.payload)
    w.take(w.payload)
    assert len(w.calls) == 1
    write(path, 61)   # Same name and caption, different picture.
    with pytest.raises(MissingAssetsError, match="before the voice"):
        w.take(w.payload)
    assert len(w.calls) == 1


def test_an_existing_pool_photo_cannot_be_substituted_under_an_old_description(episode):
    w = episode
    w.verify()
    w.media[0].write_bytes(w.media[1].read_bytes())
    with pytest.raises(MissingAssetsError, match="before the voice"):
        w.take(w.payload)
    assert len(w.calls) == 1


@pytest.mark.parametrize("fault", ["delete", "replace", "withdraw"])
def test_kept_words_recheck_the_photos_after_judging_a_missing_plan(episode, monkeypatch, fault):
    from src.credits import sha256_file

    w = episode
    data = dict(reviewed=True, reviewed_by="operator", images=w.files)
    folder = w.media[0].parent
    save_credits(folder, data)
    judge = pl.judge

    def change(*args):
        result = judge(*args)
        assert result
        result[1].update(kind="shown", photo=2)
        if fault == "delete":
            w.media[0].unlink()
        elif fault == "replace":
            w.media[0].write_bytes(w.media[1].read_bytes())
            w.files[0]["source_sha256"] = sha256_file(w.media[0])
        else:
            w.files[0]["license"] = "All rights reserved"
        save_credits(folder, data)
        return result

    monkeypatch.setattr(pl, "judge", change)
    with pytest.raises(MissingAssetsError, match="before the voice"):
        w.take(w.payload)
    assert len(w.calls) == 1


@pytest.mark.parametrize("version", [4, 5])
def test_refreshing_an_older_reconstruction_records_its_current_pictures_once(episode, version):
    w = episode
    folder = w.media[0].parent
    save_credits(folder, dict(reviewed=True, reviewed_by="operator", images=w.files))
    photos = pl.pool_descriptions(folder, w.media)
    payload = dict(w.payload, narration_script=w.payload["narration_script"].replace(MODERN, REWORDED))
    key = dict(pl.keys(payload["narration_script"], photos), v=version)
    payload[pl.STAGE] = key
    verdicts = pl.judge(payload["narration_script"], photos, w.topic["title"])
    assert verdicts
    verdicts[0]["reconstruction"] = True
    w.calls.clear()
    record = w.run_dir / pl.RECORD_FILE
    record.write_text(json.dumps(dict(key, photos=photos, verdicts=verdicts)), encoding="utf-8")
    w.checkpoints.complete(pl.STAGE, key, [record])
    current = w.prepare(payload)
    assert "sources" not in current[pl.STAGE]
    assert set(json.loads(record.read_text(encoding="utf-8"))["sources"]) == {p.name for p in w.media}
    w.take(current)
    w.take(current)
    assert len(w.calls) == 1


@pytest.mark.parametrize("source, fault", [
    ("reserve", "swap"), ("search", "swap"), ("reserve", "screened out"),
    ("search", "screened crop"), ("search", "broken lineage"),
    *(("search", kind + fault) for kind in ("original ", "crop ")
      for fault in ("withdrawn", "empty", "removed", "no record", "different source")),
])
def test_the_side_that_found_a_picture_must_still_be_able_to_show_it(episode, monkeypatch, source, fault):
    import numpy as np
    from PIL import Image

    from src import beat_images, image_review, lineage, picture_supply
    from src.credits import sha256_file

    w = episode
    folder = w.media[0].parent
    monkeypatch.setattr(config, "PICTURE_VISION_CHECK", True)
    monkeypatch.setattr(beat_images, "TEXT_CROP_DIR", w.run_dir / "crops")
    monkeypatch.setattr(beat_images, "picture_look", lambda *a, **kw: pytest.fail("unexpected paid look"))
    monkeypatch.setattr(w.coord, "_progress_note", lambda *a: None)

    def photo(path, seed):
        path.parent.mkdir(exist_ok=True)
        pixels = np.random.default_rng(seed).integers(0, 256, (240, 170, 3), dtype=np.uint8)
        Image.fromarray(pixels).save(path, "PNG")

    if source == "reserve":
        for i in range(image_review.CONTEXT_SHOTS_MAX + 1):
            row = a_row(f"port-{i}.png", title="Quayside")
            row["vision_review"].update(reason="A view across the harbour.", shows_topic="partly")
            photo(folder / row["file"], 10 + i)
            w.files.append(row)
        extra, = image_review.reserve_photos(w.files)
        path = folder / extra["file"]
        w.coord.visual_engine.reserve_sequence = lambda topic: [path]
        if fault == "screened out":
            bad = dict(text=True, edge="middle", reason="A sign in the middle.", answer_check=True,
                       screen=beat_images.TEXT_SCREEN_VERSION)
            (folder / beat_images.TEXT_SCREEN_FILE).write_text(json.dumps({sha256_file(path): bad}), encoding="utf-8")
    else:
        original = w.run_dir / "beat_images" / "quayside.png"
        photo(original, 52)
        path = original
        if fault in ("screened crop", "broken lineage") or fault.startswith("crop "):
            with Image.open(original) as im:
                path = beat_images._cropped_copy(original, im, (0, 0, 170, 224), "text_crop",
                                                 {"pixels": [0, 0, 170, 224]}, ("bottom", "16"))
            assert path and lineage.made_from(path, original)
        found = dict(a_row(str(path), title="Quayside"), looked="A view of the harbour.", beat=2)
        if path != original:
            found.update(cropped_from=str(original))
        record = dict(found, file=original.name)
        save_credits(original.parent, {"images": [record]})
        monkeypatch.setattr(beat_images, "source_gaps", lambda *a, **kw: ([], [found]))
    judge = pl.judge

    def answer(narration, photos, title):
        if narration != MODERN:
            result = judge(narration, photos, title)
            assert result
            result[1].update(kind="unshown", visual="named_subject")
            return result
        assert photos[-1]["file"] == path.name
        if fault == "swap":
            photo(path, 77)
        return [dict(sentence=MODERN, kind="shown", photo=len(photos), visual="named_subject")]

    monkeypatch.setattr(pl, "judge", answer)
    current = w.prepare()
    side = pl.load_side(w.run_dir)
    assert side["photos"][0]["file"] == path.name
    if fault == "broken lineage":
        photo(original, 79)
    if source == "search" and fault.startswith(("original ", "crop ")):
        change = fault.split(" ", 1)[1]
        if change == "no record":
            (original.parent / "credits.json").unlink()
        else:
            if change in ("withdrawn", "empty"):
                record["license"] = "All rights reserved" if change == "withdrawn" else ""
            if change == "different source":
                record["source_url"] = "https://example.org/other-image"
            save_credits(original.parent, {"images": [] if change == "removed" else [record]})
    if fault == "screened crop":
        picture_supply.confirm(w.topic, folder, w.run_dir, current, w.media, {}, new_take=True, attempted=True)
    else:
        with pytest.raises(MissingAssetsError, match="before the voice"):
            picture_supply.confirm(w.topic, folder, w.run_dir, current, w.media, {}, new_take=True, attempted=True)


@pytest.mark.parametrize("damage", ["missing rectangle", "bad bounds", "wrong pixels", "shifted", "real chain"])
def test_a_crop_must_show_the_rectangle_it_claims(tmp_path, monkeypatch, damage):
    from PIL import Image

    from src import beat_images, lineage, picture_sources
    from src.credits import sha256_file

    monkeypatch.setattr(beat_images, "TEXT_CROP_DIR", tmp_path / "copies")
    folder = tmp_path / "beat_images"
    folder.mkdir()
    source = folder / "tower.png"
    image = Image.new("RGB", (120, 100), "blue")
    image.putpixel((40, 40), (240, 50, 60))
    image.save(source)
    area = (5, 5, 115, 95)
    outer = beat_images._cropped_copy(source, image, area, "text_crop", {"pixels": list(area)}, ("top", "5"))
    assert outer
    with Image.open(outer) as im:
        inner = beat_images._cropped_copy(outer, im, (3, 3, 103, 83), beat_images.PLATE_FRAME_CROP,
                                          {"pixels": [3, 3, 103, 83]}, ("frame", "3", "3", "103", "83"))
    assert inner
    if damage == "wrong pixels":
        image.putpixel((40, 40), (86, 50, 1))
        image.save(source)
    if damage != "real chain":
        pixels = {"missing rectangle": None, "bad bounds": [-2, 5, 108, 95],
                  "shifted": [4, 5, 114, 95]}.get(damage, list(area))
        lineage.record_derived(outer, [source], "text_crop", {"pixels": pixels})
    assert lineage.made_from(outer, source) and lineage.made_from(inner, outer)
    hit = {"file": str(inner), "cropped_from": str(source)}
    saved = picture_sources.snapshot(folder, tmp_path, [{"file": inner.name}], found={inner.name: hit})
    assert saved[inner.name] == (sha256_file(inner) if damage == "real chain" else "")


@pytest.mark.parametrize("orientation", [None, 1, 6])
def test_a_credited_webp_survives_a_lossless_crop_without_losing_its_tags(tmp_path, monkeypatch, orientation):
    from PIL import Image

    from src import beat_images

    monkeypatch.setattr(beat_images, "TEXT_CROP_DIR", tmp_path / "copies")
    source = tmp_path / "original.webp"
    tags = Image.Exif()
    tags[315] = "Original photographer"
    if orientation:
        tags[274] = orientation
    Image.new("RGB", (120, 90), "red").save(source, exif=tags.tobytes(), lossless=True)
    area = (0, 5, 120, 90)
    with Image.open(source) as original:
        cropped = beat_images._cropped_copy(source, original, area, "text_crop", {"pixels": area}, ("top", "5"))
    assert cropped and beat_images.exact_crop(source, cropped, area)
    with Image.open(cropped) as rendered:
        assert dict(rendered.getexif()) == dict(tags)
        for key, wrong in ((315, "Another artist"), (274, 3)):
            changed = rendered.getexif()
            changed[key] = wrong
            other = tmp_path / f"changed-{key}.png"
            rendered.save(other, exif=changed.tobytes())
            assert not beat_images.exact_crop(source, other, area)
            if key in tags:
                changed[key] = tags[key]
            else:
                del changed[key]
        rendered.save(tmp_path / "changed-color.png", icc_profile=b"unrelated profile")
        assert not beat_images.exact_crop(source, tmp_path / "changed-color.png", area)


def test_swapping_the_source_as_the_crop_is_saved_does_not_return_a_picture(tmp_path, monkeypatch):
    from PIL import Image

    from src import beat_images

    monkeypatch.setattr(beat_images, "TEXT_CROP_DIR", tmp_path / "copies")
    source = tmp_path / "obelisk.png"
    image = Image.new("RGB", (120, 100), "blue")
    image.save(source)
    real_save = Image.Image.save

    def swapped(self, output, *args, **kwargs):
        real_save(self, output, *args, **kwargs)
        if output != source:
            real_save(Image.new("RGB", image.size, "red"), source)

    monkeypatch.setattr(Image.Image, "save", swapped)
    area = (5, 5, 115, 95)
    assert beat_images._cropped_copy(source, image, area, "text_crop", {"pixels": list(area)}, ("top", "5")) is None
