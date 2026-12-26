"""Pools are approved on merit by a vision review when the operator isn't available; the operator's
own decision always stands, and no model means no approval."""
import json

import pytest
from PIL import Image

from src import image_review
from src.credits import drop_images, load_credits, sheet_order, write_contact_sheet
from src.llm import LLMError
from src.telegram_images import review_digest

TOPIC = {"id": "kailasa", "title": "Kailasa Temple", "location": {"name": "Ellora", "country": "India"}}


def _pool(tmp_path, n, **extra):
    imgs = []
    for i in range(1, n + 1):
        f = f"{i:02d}_commons.jpg"
        Image.new("RGB", (64, 48), (i * 10, 0, 0)).save(tmp_path / f)
        imgs.append({"file": f, "title": f"File:Kailasa {i}.jpg", "license": "CC0", "source_url": "https://commons.wikimedia.org/wiki/File:Fixture.jpg"})
    (tmp_path / "credits.json").write_text(json.dumps({"reviewed": False, "images": imgs, **extra}), encoding="utf-8")
    return imgs


def _verdicts(spec):
    return image_review.PoolReview(verdicts=[image_review.PhotoVerdict(main_subject=1, quality=3, depiction="original", 
        index=i, reason="r", shot_class=("wide", "interior", "detail")[i % 3], **v) for i, v in spec.items()])


def test_pool_approved_on_merit_and_failures_dropped(monkeypatch, tmp_path):
    _pool(tmp_path, 11)
    good = {"shows_topic": "yes", "usable": True, "safe": True}
    spec = {i: dict(good) for i in range(1, 12)}
    spec[2] = {**good, "shows_topic": "no"}          # a namesake town
    spec[4] = {**good, "duplicate_of": 3}            # near-duplicate
    monkeypatch.setattr(image_review.free_llm, "call", lambda *a, **k: _verdicts(spec))
    summary = image_review.review_pool(TOPIC, tmp_path)
    credits = load_credits(tmp_path)
    assert summary["status"] == "approved" and credits["reviewed"] and credits["reviewed_by"] == "vision"
    assert [i["file"][:2] for i in credits["images"]] == ["01", "03", "05", "06", "07", "08", "09", "10", "11"]


def test_too_few_good_photos_means_held(monkeypatch, tmp_path):
    _pool(tmp_path, 5)
    spec = {i: {"shows_topic": "no", "usable": True, "safe": True} for i in range(1, 6)}
    monkeypatch.setattr(image_review.free_llm, "call", lambda *a, **k: _verdicts(spec))
    assert image_review.review_pool(TOPIC, tmp_path)["status"] == "held"
    assert load_credits(tmp_path)["reviewed"] is False


def test_operator_decision_stands_and_no_model_means_no_approval(monkeypatch, tmp_path):
    _pool(tmp_path, 6, reviewed=True, reviewed_by="operator")
    monkeypatch.setattr(image_review.free_llm, "call", lambda *a, **k: pytest.fail("re-reviewed an operator decision"))
    assert image_review.review_pool(TOPIC, tmp_path)["status"] == "operator decision stands"
    _pool(tmp_path, 6)

    def down(*a, **k):
        raise LLMError("quota")
    monkeypatch.setattr(image_review.free_llm, "call", down)
    assert image_review.review_pool(TOPIC, tmp_path)["status"] == "review unavailable"
    assert load_credits(tmp_path)["reviewed"] is False


def test_drop_numbers_match_the_contact_sheet(tmp_path):
    imgs = _pool(tmp_path, 4)
    # Photos that show the topic come first on the sheet (2026-10-25), so photo 03 is labelled 1.
    imgs[2]["vision_review"] = {"shows_topic": "yes", "usable": True, "safe": True}
    (tmp_path / "credits.json").write_text(json.dumps({"reviewed": False, "images": imgs}), encoding="utf-8")
    assert [i["file"] for i in sheet_order(tmp_path, imgs)][0] == "03_commons.jpg"
    write_contact_sheet(tmp_path, imgs)
    drop_images(tmp_path, [1], review_digest(tmp_path))
    assert not (tmp_path / "03_commons.jpg").exists() and (tmp_path / "01_commons.jpg").exists()


def test_dropped_photos_are_never_fetched_again(tmp_path):
    imgs = _pool(tmp_path, 3)
    write_contact_sheet(tmp_path, imgs)
    drop_images(tmp_path, [2], review_digest(tmp_path))
    rejected = [r["title"] for r in load_credits(tmp_path).get("rejected_by_review", [])]
    assert rejected == ["File:Kailasa 2.jpg"]  # the fetcher skips these titles


def test_crowded_photos_rank_last_and_are_flagged_to_the_planner(monkeypatch, tmp_path):
    from src import scene_planner as sp
    _pool(tmp_path, 6)
    good = {"shows_topic": "yes", "usable": True, "safe": True}
    spec = {i: dict(good) for i in range(1, 7)}
    spec[1] = {**good, "people_prominent": True}
    monkeypatch.setattr(image_review.free_llm, "call", lambda *a, **k: _verdicts(spec))
    image_review.review_pool(TOPIC, tmp_path)
    images = load_credits(tmp_path)["images"]
    assert images[-1]["file"] == "01_commons.jpg"
    sp._folder_credits.cache_clear()
    assert "prominent visitors" in sp._photo_caption(tmp_path / "01_commons.jpg")


def test_an_unchanged_pool_is_not_sent_again(monkeypatch, tmp_path):
    _pool(tmp_path, 5)
    calls = []
    spec = {i: {"shows_topic": "no" if i == 5 else "yes", "usable": True, "safe": True} for i in range(1, 6)}
    def review(system, content, schema, **kwargs):
        calls.append(1)
        count = sum(item.get("type") == "image" for item in content)
        return _verdicts({index: verdict for index, verdict in spec.items() if index <= count})
    monkeypatch.setattr(image_review.free_llm, "call", review)
    assert image_review.review_pool(TOPIC, tmp_path)["status"] == "held"           # 4 kept: too few
    assert image_review.review_pool(TOPIC, tmp_path)["status"].startswith("held (unchanged")
    assert len(calls) == 1                                                          # no second vision call
    credits = load_credits(tmp_path)                                                # a refill adds a photo
    Image.new("RGB", (64, 48)).save(tmp_path / "09_commons.jpg")
    credits["images"].append({"file": "09_commons.jpg", "title": "File:Kailasa 9.jpg", "license": "CC0", "source_url": "https://commons.wikimedia.org/wiki/File:Fixture.jpg"})
    (tmp_path / "credits.json").write_text(json.dumps(credits), encoding="utf-8")
    image_review.review_pool(TOPIC, tmp_path)
    assert len(calls) == 2                                                          # changed pool: reviewed
    image_review.review_pool(TOPIC, tmp_path, force=True)
    assert len(calls) == 3                                                          # forced: reviewed



def test_only_new_photos_are_screened_and_the_approval_stands(tmp_path, monkeypatch):
    # Production 2026-10-25: photos fetched after an approval were never looked at, and reached the video.
    imgs = _pool(tmp_path, 3, reviewed=True, reviewed_by="operator")
    imgs[0]["vision_review"] = {"shows_topic": "yes", "usable": True, "safe": True}
    (tmp_path / "credits.json").write_text(json.dumps({"reviewed": True, "reviewed_by": "operator", "images": imgs}), encoding="utf-8")
    sent = []

    def call(system, content, schema, **kw):
        sent.append(sum(1 for c in content if c.get("type") == "image"))
        return _verdicts({1: {"shows_topic": "partly", "usable": True, "safe": True},
                          2: {"shows_topic": "no", "usable": True, "safe": True}})
    monkeypatch.setattr(image_review.free_llm, "call", call)
    monkeypatch.setattr(image_review, "image_block", lambda p, *a: {"type": "image"})
    assert image_review.screen_unchecked(TOPIC, tmp_path) == 2 and sent == [2]
    cr = load_credits(tmp_path)
    assert [image_review.tier(i) for i in cr["images"]] == ["topic", "context", "weak"]
    assert cr["reviewed"] is True and cr["reviewed_by"] == "operator" and len(cr["images"]) == 3
    assert image_review.screen_unchecked(TOPIC, tmp_path) == 0                     # nothing left to look at


def test_a_kept_photo_is_used_and_stories_use_only_strong_ones(tmp_path):
    from src.credits import keep_images
    imgs = _pool(tmp_path, 3)
    imgs[0]["vision_review"] = {"shows_topic": "yes", "usable": True, "safe": True}
    imgs[1]["vision_review"] = {"shows_topic": "partly", "usable": True, "safe": True}
    (tmp_path / "credits.json").write_text(json.dumps({"reviewed": True, "images": imgs}), encoding="utf-8")
    keep_images(tmp_path, [3], review_digest(tmp_path))                            # the unchecked one, kept by you
    cr = load_credits(tmp_path)
    assert [image_review.tier(i) for i in cr["images"]] == ["topic", "context", "kept"]
    stems = image_review.strong_stems(tmp_path)
    assert stems == {"01_commons", "03_commons"}
    paths = [tmp_path / "01_commons_ab12.jpg", tmp_path / "02_commons.jpg", tmp_path / "03_commons.jpg"]
    assert image_review.only_strong(paths, stems) == [paths[0], paths[2]]          # prepared copies keep the stem


def _distinct_pool(tmp_path, n, start=1):
    """n photos of distinct noise (no two are near duplicates), no verdicts, appended to the record."""
    import numpy as np
    path = tmp_path / "credits.json"
    credits = json.loads(path.read_text(encoding="utf-8")) if path.is_file() else {"reviewed": False, "images": []}
    for i in range(start, start + n):
        f = f"{i:02d}_commons.jpg"
        Image.fromarray(np.random.default_rng(i).integers(0, 256, (48, 64, 3), dtype=np.uint8)).save(tmp_path / f)
        credits["images"].append({"file": f, "title": f"File:Kailasa {i}.jpg", "license": "CC0",
                                  "source_url": f"https://commons.wikimedia.org/wiki/File:Kailasa_{i}.jpg",
                                  "artist": f"Photographer {i}", "shot_class": ("wide", "interior", "detail")[i % 3]})
    path.write_text(json.dumps(credits), encoding="utf-8")
    return credits


def _model(answer, sent):
    """A vision model stub: records how many photos each call was shown and answers each with answer(call number)."""
    def call(system, content, schema, **kwargs):
        count = sum(1 for item in content if item.get("type") == "text" and item["text"].startswith("Photo "))
        sent.append(count)
        return _verdicts({i: answer(len(sent)) for i in range(1, count + 1)})
    return call


GOOD = {"shows_topic": "yes", "usable": True, "safe": True}
BAD = {"shows_topic": "no", "usable": True, "safe": True}


def _stored(tmp_path):
    return {im["file"]: json.dumps(im["vision_review"], sort_keys=True) for im in load_credits(tmp_path)["images"]}


def test_an_automatic_review_sends_only_new_photos_and_keeps_every_stored_verdict(monkeypatch, tmp_path):
    # Production 2026-12-17: a 16-photo set plus a fetch of 9 went to 4 usable in three passes: each automatic
    # review re-sent the whole set to a model that does not repeat itself and replaced every verdict.
    sent = []
    _distinct_pool(tmp_path, 16)
    monkeypatch.setattr(image_review.free_llm, "call", _model(lambda n: GOOD, sent))
    assert image_review.review_pool(TOPIC, tmp_path)["status"] == "approved" and sent == [12, 4]
    before = _stored(tmp_path)
    assert all(json.loads(v)["sha256"] for v in before.values())           # each verdict names the bytes it judged
    credits = _distinct_pool(tmp_path, 9, start=17)                           # a fetch adds 9 (and clears the approval)
    credits["reviewed"] = False
    (tmp_path / "credits.json").write_text(json.dumps(credits), encoding="utf-8")
    sent.clear()
    monkeypatch.setattr(image_review.free_llm, "call", _model(lambda n: BAD, sent))   # the model now rejects all
    summary = image_review.review_pool(TOPIC, tmp_path)
    after = load_credits(tmp_path)
    assert sent == [9]                                                       # only the 9 new photos were sent
    assert {f: v for f, v in _stored(tmp_path).items() if f in before} == before   # 16 verdicts byte-identical
    assert len(after["images"]) == 16 and summary["status"] == "approved" and after["reviewed"] is True
    assert len(after["rejected_by_review"]) == 9


def test_a_model_that_flips_cannot_erode_a_set_over_three_passes(monkeypatch, tmp_path):
    # The 17 Dec sequence: three passes, each adding photos, against a model whose verdict flips on every call.
    sent = []
    _distinct_pool(tmp_path, 12)
    monkeypatch.setattr(image_review.free_llm, "call", _model(lambda n: GOOD if n % 2 else BAD, sent))
    image_review.review_pool(TOPIC, tmp_path)
    kept_after_first = {im["file"] for im in load_credits(tmp_path)["images"]}
    assert len(kept_after_first) == 12
    for start in (13, 16, 19):
        _distinct_pool(tmp_path, 3, start=start)
        image_review.review_pool(TOPIC, tmp_path)
    assert kept_after_first <= {im["file"] for im in load_credits(tmp_path)["images"]}
    assert sent == [12, 3, 3, 3]


def test_a_forced_review_still_sends_every_photo(monkeypatch, tmp_path):
    sent = []
    _distinct_pool(tmp_path, 10)
    monkeypatch.setattr(image_review.free_llm, "call", _model(lambda n: GOOD, sent))
    image_review.review_pool(TOPIC, tmp_path)
    image_review.review_pool(TOPIC, tmp_path)
    assert sent == [10]
    image_review.review_pool(TOPIC, tmp_path, force=True)
    assert sent == [10, 10]


def test_a_photo_whose_bytes_changed_is_judged_again(monkeypatch, tmp_path):
    import numpy as np
    sent = []
    _distinct_pool(tmp_path, 10)
    monkeypatch.setattr(image_review.free_llm, "call", _model(lambda n: GOOD, sent))
    image_review.review_pool(TOPIC, tmp_path)
    pixels = np.random.default_rng(99).integers(0, 256, (48, 64, 3), dtype=np.uint8)
    Image.fromarray(pixels).save(tmp_path / "03_commons.jpg")
    credits = load_credits(tmp_path)
    credits["reviewed"] = False
    (tmp_path / "credits.json").write_text(json.dumps(credits), encoding="utf-8")
    image_review.review_pool(TOPIC, tmp_path)
    assert sent == [10, 1]


def test_screening_stamps_the_judged_bytes(monkeypatch, tmp_path):
    sent = []
    _distinct_pool(tmp_path, 2)
    monkeypatch.setattr(image_review.free_llm, "call", _model(lambda n: GOOD, sent))
    assert image_review.screen_unchecked(TOPIC, tmp_path) == 2
    from src.credits import sha256_file
    assert all(im["vision_review"]["sha256"] == sha256_file(tmp_path / im["file"])
               for im in load_credits(tmp_path)["images"])
    credits = load_credits(tmp_path)
    credits["review_fingerprint"] = "an earlier set"
    (tmp_path / "credits.json").write_text(json.dumps(credits), encoding="utf-8")
    image_review.review_pool(TOPIC, tmp_path)                                  # screened photos are not sent again
    assert sent == [2]


def test_an_approved_set_stays_approved_when_the_review_of_its_new_photos_cannot_run(monkeypatch, tmp_path):
    sent = []
    _distinct_pool(tmp_path, 9)
    monkeypatch.setattr(image_review.free_llm, "call", _model(lambda n: GOOD, sent))
    assert image_review.review_pool(TOPIC, tmp_path)["status"] == "approved"
    credits = _distinct_pool(tmp_path, 1, start=10)                           # the fetch adds one, clears the approval
    credits["reviewed"] = False
    (tmp_path / "credits.json").write_text(json.dumps(credits), encoding="utf-8")

    def down(*a, **k):
        raise LLMError("quota")
    monkeypatch.setattr(image_review.free_llm, "call", down)
    assert image_review.review_pool(TOPIC, tmp_path)["status"] == "review unavailable"
    after = load_credits(tmp_path)
    r = image_review.readiness(after["images"], after["reviewed"])
    assert after["reviewed"] is True and r["usable"] == 9 and r["unchecked"] == 1 and r["ready"]


def _approved_nine_then(tmp_path, monkeypatch, sent, add):
    """A vision-approved set of 9, then `add(credits)` changes the record as a fetch would (clearing the approval)."""
    _distinct_pool(tmp_path, 9)
    monkeypatch.setattr(image_review.free_llm, "call", _model(lambda n: GOOD, sent))
    assert image_review.review_pool(TOPIC, tmp_path)["status"] == "approved"
    credits = load_credits(tmp_path)
    add(credits)
    credits["reviewed"] = False
    (tmp_path / "credits.json").write_text(json.dumps(credits), encoding="utf-8")
    return image_review.review_pool(TOPIC, tmp_path), load_credits(tmp_path)


def test_new_photos_under_the_resolution_floor_are_set_aside_not_used(monkeypatch, tmp_path):
    # Review of the standing approval: two new photos with a 1100 px crop broke the crop budget, yet became usable.
    sent = []

    def add(credits):
        for row in _distinct_pool(tmp_path, 2, start=10)["images"][-2:]:
            credits["images"].append({**row, "vertical_crop_width": 1100})
    summary, after = _approved_nine_then(tmp_path, monkeypatch, sent, add)
    assert sent == [9, 2] and summary["status"] == "approved" and after["reviewed"] is True
    assert {im["file"] for im in after["images"]} == {f"{i:02d}_commons.jpg" for i in range(1, 10)}
    assert image_review.readiness(after["images"])["usable"] == 9
    aside = [r for r in after["diversity_reserve"] if r["file"] in ("10_commons.jpg", "11_commons.jpg")]
    assert len(aside) == 2 and all(r["reserve_reason"].startswith(image_review.HELD_ASIDE) for r in aside)
    assert "crop budget" in after["review_note"] and "2 new photo(s) set aside" in after["review_note"]


def test_a_new_protected_duplicate_is_set_aside_not_used(monkeypatch, tmp_path):
    sent = []

    def add(credits):
        credits["images"][0]["operator_keep"] = True
        (tmp_path / "10_commons.jpg").write_bytes((tmp_path / credits["images"][0]["file"]).read_bytes())
        credits["images"].append({"file": "10_commons.jpg", "title": "File:Kailasa 10.jpg", "license": "CC0",
                                  "artist": "Photographer 10", "presentation": "full_image"})
    summary, after = _approved_nine_then(tmp_path, monkeypatch, sent, add)
    assert sent == [9, 1] and after["reviewed"] is True
    assert "10_commons.jpg" not in {im["file"] for im in after["images"]} and len(after["images"]) == 9
    assert [r["reserve_reason"] for r in after["diversity_reserve"] if r["file"] == "10_commons.jpg"][0].startswith(
        image_review.HELD_ASIDE + ": Near-duplicate")


def test_removing_photos_keeps_an_approved_set_approved(tmp_path):
    imgs = _pool(tmp_path, 11)
    (tmp_path / "credits.json").write_text(json.dumps({"reviewed": True, "images": imgs}), encoding="utf-8")
    write_contact_sheet(tmp_path, imgs)
    assert "stays approved" in drop_images(tmp_path, [1], review_digest(tmp_path))
    assert load_credits(tmp_path)["reviewed"] is True
    drop_images(tmp_path, [1, 2], review_digest(tmp_path))                          # too few left: a fresh decision
    assert load_credits(tmp_path)["reviewed"] is False
