"""rc104: the view a picture shows is on record, so an unused one can stand under a sentence no photo shows: a likeness
of the topic's person by its review, any picture by your word, and by a model's look once that is switched on. The plan
is that of the Iron Pillar of Delhi (28 December 2026), rebuilt from its error text and the kind of record its pictures
have. No network, no model."""
from types import SimpleNamespace

import numpy as np
import pytest
from PIL import Image

import main
from src import asset_pipeline as ap
from src import beat_images, claude_first, config, image_review, photo_views, picture_set, run_cost, scene_planner
from src import picture_coverage as pc
from src.credits import PoolBusy, load_credits, save_credits
from src.telegram_images import review_digest

MARY = {"id": "mary", "title": "Mary, Queen of Scots: The Lost Letters", "location": {"city": "Paris"}}
PILLAR = {"id": "pillar", "title": "The Iron Pillar of Delhi", "location": {"city": "Delhi", "country": "India"}}
LINES = ["What did she hide?", "Nineteen years a prisoner in England,", "watched by the men of Elizabeth.",
         "She wrote in a cipher of her own.", "The papers lay in France under a wrong name,", "filed as Italian.",
         "Three codebreakers found them online,", "and read them in 2023.", "They hold fifty thousand words."]


def rows(kind, n):
    seen = {"mary": ("A picture of Mary, Queen of Scots, by its record.",
                     {"subject_kind": "person", "subject": "Mary, Queen of Scots", "portrait": True}),
            "pillar": ("Shows the Iron Pillar clearly.", {"subject_kind": "thing"})}[kind]
    title = {"mary": "Mary, Queen of Scots Met DP8900", "pillar": "Iron Pillar of Delhi "}[kind]
    return [{"file": f"{i:02d}_commons.jpg", "title": f"File:{title}{i:02d}.jpg", "license": "CC0", "relevance": i,
             "source_url": "https://commons.wikimedia.org/wiki/File:Fixture.jpg", "artist": f"Photographer {i}",
             "vision_review": {"shows_topic": "yes", "usable": True, "safe": True, "duplicate_of": None, "quality": 4,
                               "depiction": "drawing", "shot_class": "archival", "reason": seen[0], **seen[1]}}
            for i in range(1, n + 1)]


def make(folder, kind, n=12):
    folder.mkdir()
    images = rows(kind, n)
    for i, row in enumerate(images):
        pixels = np.random.default_rng(i).integers(0, 256, (160, 90, 3), dtype=np.uint8)
        Image.fromarray(pixels).resize((900, 1600)).save(folder / row["file"])
    save_credits(folder, {"images": images, "reviewed": True})
    scene_planner._folder_credits.cache_clear()
    return [folder / r["file"] for r in images]


@pytest.fixture
def switched_on(monkeypatch):
    monkeypatch.setattr(config, "PHOTO_VIEWS_LOOK", True)


@pytest.fixture
def assets(tmp_path, monkeypatch):
    for module in (ap, config, main):
        monkeypatch.setattr(module, "ASSETS_DIR", tmp_path)
    monkeypatch.setattr(config, "VIDEO_WIDTH", 1080)
    monkeypatch.setattr(config, "VIDEO_HEIGHT", 1920)
    monkeypatch.setattr(beat_images, "FIT_CACHE_FILE", tmp_path / "fit.json")
    monkeypatch.setattr(pc, "crop_look", lambda *a, **k: None)   # no detail is offered: the hardest case
    return tmp_path


def answers(monkeypatch, view="whole", limit=99):
    calls = []

    def call(system, content, schema, **kw):
        n = sum(c["type"] == "image" for c in content)
        if len(calls) >= limit:
            raise photo_views.LLMError("no answer")
        calls.append(n)
        assert kw["task_class"] == "light"
        return photo_views.Views(pictures=[{"index": i, "view": view} for i in range(1, n + 1)])
    monkeypatch.setattr(photo_views.free_llm, "call", call)
    return calls


def plan(topic, photos, monkeypatch, shown=(0, 1, 4, 7)):
    """The gate's answer on the plan: only the lines of `shown` have a photo of their own."""
    own = {LINES[k]: photos[i].name for i, k in enumerate(shown)}
    monkeypatch.setattr(beat_images, "line_fit", lambda p, line, subject, cache, digest=None, context=None: {
        "fits": own.get(line) == p.name, "reason": "It does not show it.", "cached": True})
    beats = [{"text": t, "start": 3.5 * i, "end": 3.5 * (i + 1), "visual": "named_subject"}
             for i, t in enumerate(LINES)]
    seconds = [3.5] * len(beats)
    first = photos[:len(beats)]
    scenes, fit = scene_planner.fit_to_lines(beats, first, photos, topic["title"], durations=seconds, topic=topic)
    scenes, fit = scene_planner.settle_repeats(beats, scenes, seconds, fit, photos, [], topic["title"], topic)
    return scene_planner.reel_photo_coverage(scenes, seconds), fit, scenes


def stand_in(out, pool, why=None):
    """What takes the first shot, whose own photo is shown again later."""
    return scene_planner._stand_in(0, LINES[4], out, pool, [], "abstract", {}, MARY["title"], "Paris", why=why)


def test_the_likeness_of_the_person_stands_in_with_no_new_look(assets, monkeypatch):
    photos = make(assets / "mary", "mary")
    calls = answers(monkeypatch)
    assert photo_views.look(MARY) == 0 and not calls
    assert stand_in([photos[0], *photos[:3]], photos) == photos[3]
    monkeypatch.setattr(photo_views, "likeness", lambda entry: False)   # as it was
    why = {}
    assert stand_in([photos[0], *photos[:3]], photos, why) is None and why["unknown"] == 9


def test_a_reel_is_not_mostly_one_face(assets):
    """The reserve holds the portraits beyond the four a set counts: they reach the plan (visual_engine)."""
    photos, why = make(assets / "mary", "mary", 16), {}
    data = load_credits(assets / "mary")
    for row in data["images"][8:]:   # the second half shows her castle
        row["vision_review"].update(portrait=False, reason="Wide view of the whole castle from outside.")
    save_credits(assets / "mary", data)
    scene_planner._folder_credits.cache_clear()
    assert len(image_review.reserve_photos(load_credits(assets / "mary")["images"])) == 4
    faces, castle = photos[:8], photos[8:]
    assert stand_in([castle[1], *faces[:4], *castle[1:4]], faces, why) is None   # 4 of 8 are her face
    assert why == {"portraits": 4}
    assert stand_in([castle[1], *faces[:3], *castle[1:5]], faces) == faces[3]
    assert stand_in([castle[1], *faces[:4], *castle[1:4]], photos) in castle    # another picture may
    long = [castle[1], *faces[:4], *castle[1:]]
    assert len(long) == 12 and stand_in(long, faces) == faces[4]                # half of a longer one is six


def test_the_look_is_off_until_it_was_measured(assets, monkeypatch):
    make(assets / "pillar", "pillar")
    calls = answers(monkeypatch)
    assert config.PHOTO_VIEWS_LOOK is False and photo_views.look(PILLAR) == 0 and not calls
    assert run_cost.STAGE_MAP["photo_views"] == "checks"
    assert "photo_views" in claude_first.THRESHOLDS_ON_GEMINI and "photo_views" not in claude_first.ROUTES


def test_the_pillar_passes_after_one_look(assets, monkeypatch, switched_on):
    photos = make(assets / "pillar", "pillar")
    before, fit, _ = plan(PILLAR, photos, monkeypatch)
    assert before["repeats"] and "have no view on their records" in scene_planner.coverage_refusal(before, fit)
    calls = answers(monkeypatch)
    assert photo_views.look(PILLAR) == 12 and calls == [12]
    gate, fit, scenes = plan(PILLAR, photos, monkeypatch)
    assert gate["ok"], gate["problems"]
    assert len({p.name for p in scenes}) == len(LINES)
    assert photo_views.look(PILLAR) == 0 and calls == [12]   # kept: never asked again


def test_only_what_the_record_does_not_say_is_asked_and_a_part_never_stands_in(assets, monkeypatch, switched_on):
    make(assets / "pillar", "pillar", 6)
    data = load_credits(assets / "pillar")
    said = ["Wide view of the whole site.", "Interior of the hall.", "Close-up of the inscription.",
            "A statue on its base.", "Wide shot from outside.", None]
    for row, words in zip(data["images"], said, strict=True):
        row["vision_review"]["reason"] = words or row["vision_review"]["reason"]
        row["vision_review"].pop("shot_class")
    data["images"][0]["vision_review"]["usable"] = False
    save_credits(assets / "pillar", data)
    assert [im["file"][:2] for im in photo_views.due(load_credits(assets / "pillar")["images"])] == ["06"]
    answers(monkeypatch, "part")
    assert photo_views.look(PILLAR) == 1
    assert scene_planner._stand_in_view(load_credits(assets / "pillar")["images"][5]) == "detail"


def test_each_batch_is_kept_and_a_photo_with_other_bytes_is_left_alone(assets, monkeypatch, switched_on):
    make(assets / "pillar", "pillar", 14)
    data = load_credits(assets / "pillar")
    data["images"][0]["source_sha256"] = "0" * 64   # the file was replaced since its record
    save_credits(assets / "pillar", data)
    calls = answers(monkeypatch, limit=1)
    assert photo_views.look(PILLAR) == 12 and calls == [12]   # the second batch got no answer
    images = load_credits(assets / "pillar")["images"]
    assert [bool(im.get(photo_views.KEY)) for im in images] == [False, *[True] * 12, False]
    row = {**images[1], "source_sha256": "0" * 64}
    assert scene_planner._stand_in_view(images[1]) == "exterior" and not photo_views.known(row)


def test_what_was_answered_while_a_search_held_the_set_is_not_paid_for_twice(assets, monkeypatch, switched_on):
    make(assets / "pillar", "pillar")
    calls = answers(monkeypatch)

    def busy(*a, **k):
        raise PoolBusy("a search")
    with monkeypatch.context() as held:
        held.setattr("src.credits.pool_lock", busy)
        assert photo_views.look(PILLAR) == 0 and calls == [12]
    assert photo_views.look(PILLAR) == 12 and calls == [12]


def test_few_general_views_are_logged_and_refuse_nothing(assets, monkeypatch, caplog):
    make(assets / "pillar", "pillar")
    monkeypatch.setattr(ap, "ensure_pool", lambda topic, folder=None, **k: True)
    skipped = []
    with ap.choosing(), caplog.at_level("INFO"):
        assert ap.first_ready([PILLAR], skipped=skipped) is PILLAR and not skipped
    assert "none of its photos shows the whole" in caplog.text
    coordinator = SimpleNamespace(db=None)   # a run whose voice may be paid for is never ended by it
    monkeypatch.setattr(main.host_state, "exists", lambda path: True)
    main.PipelineCoordinator._photo_pool_gate(coordinator, PILLAR, "run_x", {"narration_script": " ".join(LINES)})
    assert photo_views.short({"id": "none", "title": "T"}) == ""


def test_your_word_goes_before_every_other_and_is_not_asked_about(assets, monkeypatch, switched_on):
    make(assets / "pillar", "pillar", 3)
    folder, calls = assets / "pillar", answers(monkeypatch)
    first = picture_set.pictures(folder)[0]
    assert photo_views.say(folder, first.token, "part") == "detail"
    assert photo_views.look(PILLAR) == 2 and calls == [2]
    row = next(r for r in load_credits(folder)["images"] if r["file"] == first.row["file"])
    assert photo_views.yours(row) and scene_planner._stand_in_view(row) == "detail"
    assert photo_views.say(folder, first.token, "") == "unknown"
    with pytest.raises(ValueError):
        photo_views.say(folder, first.token, "sideways")


def test_a_view_is_no_change_of_the_set_you_looked_at(assets, monkeypatch, switched_on):
    make(assets / "pillar", "pillar")
    folder = assets / "pillar"
    seen = review_digest(folder)
    answers(monkeypatch)
    assert photo_views.look(PILLAR) == 12 and review_digest(folder) == seen
    photo_views.say(folder, picture_set.pictures(folder)[0].token, "plan")
    assert review_digest(folder) == seen
    data = load_credits(folder)
    data["images"][0]["license"] = "CC BY 4.0"
    save_credits(folder, data)
    assert review_digest(folder) != seen


@pytest.mark.parametrize("digest_key", [None, "sha256", "source_sha256", "vision_review"])
def test_view_belongs_to_these_file_bytes_on_the_card_and_in_the_plan(assets, digest_key):
    from src.credits import StalePhotoSelection, sha256_file
    from src.picture_card import PictureCard

    folder = assets / "pillar"
    first, = make(folder, "pillar", 1)
    _, other = make(assets / "replacement", "pillar", 2)
    if digest_key:
        data = load_credits(folder)
        row = data["images"][0]
        if digest_key == "vision_review":
            row["vision_review"]["sha256"] = sha256_file(first)
        else:
            row[digest_key] = sha256_file(first)
        save_credits(folder, data)
    picture = picture_set.pictures(folder)[0]
    assert photo_views.say(folder, picture.token, "whole") == "exterior"
    assert scene_planner._stand_in_view(scene_planner._photo_entry(first)) == "exterior"
    first.write_bytes(other.read_bytes())
    new = picture_set.pictures(folder)[0]
    assert "not known" in PictureCard._view_button("1", new)["text"]
    for fresh in (False, True):
        if fresh:
            scene_planner._folder_credits.cache_clear()
        assert scene_planner._stand_in_view(scene_planner._photo_entry(first)) == "unknown"
    if digest_key:
        with pytest.raises(StalePhotoSelection):
            photo_views.say(folder, new.token, "inside")
    else:
        assert photo_views.say(folder, new.token, "inside") == "interior"


@pytest.mark.parametrize("legacy", ["bare", "absent", "normal"])
def test_editing_a_view_does_not_change_an_older_sets_review_digest(assets, legacy):
    import json

    folder = assets / "pillar"
    make(folder, "pillar", 1)
    rows = load_credits(folder)["images"]
    if legacy == "bare":
        (folder / "credits.json").write_text(json.dumps(rows), encoding="utf-8")
    elif legacy == "absent":
        (folder / "credits.json").write_text(json.dumps({"images": rows}), encoding="utf-8")
    before = review_digest(folder)
    pic = picture_set.pictures(folder)[0]
    assert photo_views.say(folder, pic.token, "part") == "detail"
    assert review_digest(folder) == before
    data = load_credits(folder)
    data["reviewed"] = not data["reviewed"]
    save_credits(folder, data)
    assert review_digest(folder) != before


def test_view_look_budget_covers_the_set_across_calls(assets, monkeypatch, switched_on):
    make(assets / "pillar", "pillar", 7)
    monkeypatch.setattr(photo_views, "LOOK_MOST", 4)
    monkeypatch.setattr(photo_views, "LOOK_BATCH", 2)
    calls = answers(monkeypatch, "unclear")
    assert [photo_views.look(PILLAR) for _ in range(3)] == [4, 0, 0]
    folder = assets / "pillar"
    data = load_credits(folder)
    data["images"].reverse()
    save_credits(folder, data)
    assert photo_views.look(PILLAR) == 0
    data["images"].reverse()
    save_credits(folder, data)
    first = folder / data["images"][0]["file"]
    offline = first.with_suffix(".offline")
    first.rename(offline)
    try:
        assert photo_views.look(PILLAR) == 0
    finally:
        offline.rename(first)
    assert photo_views.look(PILLAR) == 0
    data = load_credits(folder)
    data["images"][0]["vision_review"]["reason"] = "Wide view from outside."
    save_credits(folder, data)
    assert photo_views.look(PILLAR) == 0
    pic = next(p for p in picture_set.pictures(folder) if p.row["file"] == first.name)
    assert photo_views.say(folder, pic.token, "inside") == "interior"
    assert photo_views.look(PILLAR) == 0
    assert photo_views.say(folder, pic.token, "") == "exterior"
    assert photo_views.look(PILLAR) == 0
    data = load_credits(folder)
    data["images"][1]["vision_review"]["usable"] = False
    save_credits(folder, data)
    assert photo_views.look(PILLAR) == 0
    assert calls == [2, 2]
    assert sum(photo_views.KEY in im for im in load_credits(folder)["images"]) == 3


def test_a_view_correction_arriving_during_review_survives(assets, monkeypatch):
    folder = assets / "pillar"
    make(folder, "pillar", 10)
    data = load_credits(folder)
    data["reviewed"] = False
    data["images"][-1].pop("vision_review")
    save_credits(folder, data)
    pic = next(p for p in picture_set.pictures(folder) if p.row["file"].startswith("01_"))

    def review(topic, path, images, **kw):
        assert photo_views.say(path, pic.token, "part") == "detail"
        return {i: image_review.PhotoVerdict(index=i, shows_topic="yes", usable=True, safe=True,
                                            quality=4, depiction="original", reason="Shows the pillar.")
                for i in range(1, len(images) + 1)}

    monkeypatch.setattr(image_review, "_verdicts", review)
    monkeypatch.setattr(image_review.main_subjects, "of", lambda *a, **k: {})
    result = image_review.review_pool(PILLAR, folder)
    assert "not applied" in result["status"]
    first = next(im for im in load_credits(folder)["images"] if im["file"] == pic.row["file"])
    assert photo_views.yours(first) and photo_views.known(first) == "detail"


def test_a_swapped_picture_never_seeds_the_originals_view_cache(assets, monkeypatch, switched_on):
    first, = make(assets / "pillar", "pillar", 1)
    original = first.read_bytes()

    def swap(*args, **kwargs):
        first.write_bytes(b"another file")
        return {0: "whole"}

    with monkeypatch.context() as changing:
        changing.setattr(photo_views, "_ask", swap)
        assert photo_views.look(PILLAR) == 0
    first.write_bytes(original)
    calls = answers(monkeypatch, "part")
    assert photo_views.look(PILLAR) == 1 and calls == [1]
    assert scene_planner._stand_in_view(scene_planner._photo_entry(first)) == "detail"


def test_a_context_model_counts_only_as_a_plan_with_rights():
    model = rows("pillar", 1)[0]
    model["vision_review"].update(shows_topic="partly", reason="Scale model of the whole site.")
    assert photo_views.general([model]) == [model]
    model["license"] = "All rights reserved"
    assert not photo_views.general([model])
    model["license"] = "CC0"
    model["vision_review"]["reason"] = "Wide view of the whole site."
    assert not photo_views.general([model])


def test_the_rule_counts_by_the_plan_s_own_words(assets):
    make(assets / "mary", "mary", 5)
    images = load_credits(assets / "mary")["images"]
    assert len(photo_views.general(images)) == 5
    images[0]["description"] = "With a printed label."
    images[1]["vision_review"]["usable"] = False
    images[2]["license"] = "All rights reserved"
    assert len(photo_views.general(images)) == 2


def test_the_plan_of_a_run_that_goes_on_records_them_too(monkeypatch):
    seen = []
    monkeypatch.setattr(photo_views, "look", lambda topic, folder: seen.append(topic["id"]))
    monkeypatch.setattr(main, "fit_to_lines", lambda *a, **k: ([], {"judged": 0, "cached": 0}))
    coordinator = SimpleNamespace(_progress_note=lambda *a: None, _check_cancel=lambda run: None)
    main.PipelineCoordinator._fit_pictures(coordinator, "run_x", MARY, [], [], [], [], [])
    assert seen == ["mary"]


@pytest.mark.parametrize("pinned", [False, True])
@pytest.mark.parametrize("needed", [1, 2])
def test_before_voice_reserve_and_pinned_portraits_share_the_limit(tmp_path, pinned, needed):
    from src.picture_supply import gaps

    images = rows("mary", 10)
    for im in images[4:9]:
        im["vision_review"].update(portrait=False, reason="Close detail of a door.")
    ready = {im["file"]: im for im in images}
    # The fifth portrait is a reserve already cited by the fourth line.
    numbers = [1, 2, 3, 10, 5, 6, 7, 8] if needed == 1 else [1, 2, 10, 5, 6, 7, 8]
    used = [{"sentence": line, "kind": "shown", "photo": n} for line, n in zip(LINES, numbers, strict=False)]
    orders = {}
    if pinned:
        item = used[numbers.index(10)]
        item.update(kind="unshown", photo=None)
        orders[item["sentence"]] = tmp_path / images[9]["file"]
    missing = [{"sentence": line, "kind": "unshown", "visual": "named_subject"}
               for line in LINES[len(used):]]
    verdicts = used + missing
    assert gaps(MARY, tmp_path, verdicts, images, orders, ready=ready) == [missing[-1]]
    images[8]["vision_review"]["reason"] = "Wide view of the whole castle from outside."
    assert not gaps(MARY, tmp_path, verdicts, images, orders, ready=ready)


@pytest.mark.parametrize("pin", [False, True])
def test_writer_counts_only_cited_reserve_portraits(assets, monkeypatch, pin):
    from src import picture_sources, picture_supply

    folder = assets / "mary"
    make(folder, "mary", 10)
    data = load_credits(folder)
    photos = data["images"]
    for row in photos[5:]:
        row["vision_review"].update(portrait=False, reason="A close detail of a door.")
    data.update(reviewed=True, reviewed_by="operator")
    save_credits(folder, data)
    reserve, = image_review.reserve_photos(photos)
    primary = [row for row in photos if row["file"] != reserve["file"]]
    files = {row["file"] for row in photos}
    usable = picture_sources.own(folder, files)
    assert len(usable) == 9 and reserve["file"] not in usable
    primary.sort(key=lambda row: not photo_views.likeness(row))
    numbers = [1, 2, 3, 10, 5, 6, 7, 8]
    verdicts = [{"sentence": line, "kind": "shown", "photo": n}
                for line, n in zip(LINES, numbers, strict=False)]
    orders = {}
    if pin:
        verdicts[3].update(kind="unshown", photo=None)
        orders[LINES[3]] = folder / reserve["file"]
    flexible = {"sentence": LINES[-1], "kind": "unshown", "visual": "kind_of_thing"}
    verdicts.append(flexible)
    monkeypatch.setattr(picture_supply, "enabled", lambda: True)
    assert picture_supply.rewrite([], MARY, folder, verdicts, [*primary, reserve], orders) == [flexible]
    # A reserve on file but never assigned to a sentence cannot consume a slot or supply a fallback.
    verdicts[3].update(kind="shown", photo=9)
    assert not picture_supply.rewrite([], MARY, folder, verdicts, [*primary, reserve], {})
    verdicts[3].update(kind="shown", photo=4)
    assert picture_supply.rewrite([], MARY, folder, verdicts, [*primary, reserve], {}) == [flexible]
