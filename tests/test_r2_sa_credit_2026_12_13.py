"""ShareAlike credit on every surface, at review as at the slot (operator ruling, 2026-12-13).

Every licensed photo (CC BY, CC BY-SA) is credited on every published surface that shows it; the release gate refuses
a post that lacks it; a photo that is not ShareAlike is preferred when fit and quality are equal. The verification of
that day found the carousel's credits composed only when it posts (18 carousel-only photos in 11 of 14 dev runs, none
on a review card), no gate line for the carousel, the cover or the TikTok caption, and a dev run whose credit read
"by Unknown" for an author its record names.
"""

import json
from pathlib import Path
from types import SimpleNamespace

import pytest
import test_qf126_cc_by_credits as _qf126

from src import carousel_lazy, carousel_text, commons, image_review, release
from src.credits import ADAPTED_NOTICE, SHARE_ALIKE_NOTICE, asset_attribution
from src.multi_format import CAROUSEL_ADAPTED, CAROUSEL_SHARE_ALIKE

BY_SA = "https://creativecommons.org/licenses/by-sa/4.0"
VAULT = dict(_qf126.PHOTO)
STAIR = {"artist": "Sam Roe", "title": "File:Stair.jpg", "license": "CC BY-SA 4.0", "attribution_required": True,
         "source_url": "https://commons.wikimedia.org/wiki/File:Stair.jpg", "license_url": BY_SA}
PAYLOAD = {"carousel_caption": "Swipe through the rooms.", "carousel_slides": [{"heading": "A", "body": "B"}],
           "caption": "The Reel.", "title": "Rooms", "hashtags": []}


def _planned(tmp_path, photos):
    """A run whose carousel is not drawn yet: its plan lists `photos` ({file: credit record}), credits.json beside."""
    run_dir = tmp_path / "run_planned"
    (run_dir / "photos").mkdir(parents=True)
    for name in photos:
        (run_dir / "photos" / name).write_bytes(name.encode())
    (run_dir / "photos" / "credits.json").write_text(
        json.dumps({"images": [{**record, "file": name} for name, record in photos.items()]}), encoding="utf-8")
    (run_dir / carousel_lazy.PLAN).write_text(json.dumps({"version": 2, "stills": [
        {"path": str(run_dir / "photos" / name), "sha256": "x"} for name in photos]}), encoding="utf-8")
    (run_dir / "provenance.json").write_text(json.dumps({"assets": []}), encoding="utf-8")
    return run_dir


def _line(lines, name):
    return next(c for c in lines if c["name"] == name)


# ------------------------------------------------------------------ 1. the carousel's credits at review
def test_a_planned_carousel_has_its_credits_at_review_from_the_slot_composer(tmp_path):
    """A carousel-only CC BY-SA photo: its line, the slides' CC BY-SA 4.0 notice and the note of changes are composed
    at review from the plan, and the gate has a passing line for them (before: nothing until the slot)."""
    run_dir = _planned(tmp_path, {"vault.jpg": VAULT, "stair.jpg": STAIR})
    seen = carousel_text.review(run_dir, PAYLOAD, [])
    assert seen["source"] == carousel_text.PLAN and "held" not in seen
    assert seen["credits"] == [CAROUSEL_SHARE_ALIKE, asset_attribution(VAULT), asset_attribution(STAIR),
                               CAROUSEL_ADAPTED]
    assert seen["caption"] == "Swipe through the rooms.\n\n" + "\n".join(seen["credits"])
    # ... and that text is the slot's: the same function on the same photos
    assert seen["caption"] == carousel_text.compose(PAYLOAD, [], photos=[run_dir / "photos" / "vault.jpg",
                                                                        run_dir / "photos" / "stair.jpg"],
                                                    run_dir=run_dir)[0]
    check = _line(release.surface_credit_checks(PAYLOAD, {"assets": []}, run_dir), "carousel_credits")
    assert check["status"] == "pass" and check["credits"] == seen["credits"]
    assert "Instagram and Facebook" in check["detail"]


def test_drawn_slides_are_read_as_the_slot_reads_them(tmp_path):
    slides, run_dir = _qf126._recorded_carousel(tmp_path, {"vault.jpg": VAULT, "stair.jpg": STAIR})
    seen = carousel_text.review(run_dir, PAYLOAD, [])
    assert seen["source"] == carousel_text.SLIDES
    assert (seen["caption"], "") == _qf126._coordinator()._carousel_request("r1", PAYLOAD, slides)


def test_the_gate_refuses_a_carousel_photo_without_a_complete_credit_by_its_title_not_its_file(tmp_path):
    """A dry run blocks on "fail" (release.blocking_checks): the carousel's line is a fail, in plain words."""
    run_dir = _planned(tmp_path, {"vault.jpg": VAULT, "17_commons.jpg": {**STAIR, "source_url": ""}})
    check = _line(release.surface_credit_checks(PAYLOAD, {"assets": []}, run_dir), "carousel_credits")
    assert check["status"] == "fail" and release.blocking_checks({"checks": [check]}, dry_run=True) == [check]
    (said,) = check["detail"]
    assert "“File:Stair.jpg” by Sam Roe lacks its source link, which its licence asks for" in said
    assert "17_commons" not in said and release.plain_check("carousel_credits") == "Carousel credits"


def test_a_planned_photo_nothing_credits_is_refused_and_named_as_a_photo(tmp_path):
    run_dir = _planned(tmp_path, {"vault.jpg": VAULT, "stair.jpg": STAIR})
    (run_dir / "photos" / "credits.json").write_text(json.dumps({"images": [{**VAULT, "file": "vault.jpg"}]}),
                                                     encoding="utf-8")   # the stair's record removed since
    check = _line(release.surface_credit_checks(PAYLOAD, {"assets": []}, run_dir), "carousel_credits")
    assert check["status"] == "fail" and "withdrawn" in check["detail"][0] and "stair.jpg" not in check["detail"][0]


def test_credits_of_the_whole_plan_that_do_not_fit_are_a_note_and_the_slot_still_holds(tmp_path):
    """The plan lists more photos than the slides will show: their credits together not fitting is nothing missing
    (the slot holds the carousel if the drawn ones do not fit), but each one's credit must be complete."""
    long = {f"p{n}.jpg": {**VAULT, "artist": f"Author {n}", "title": f"File:{'t' * 55}{n}.jpg",
                          "source_url": f"https://example.org/{'s' * 150}/{n}",
                          "license_url": f"https://example.org/licence/{n}/{'l' * 40}"} for n in range(12)}
    run_dir = _planned(tmp_path, long)
    seen = carousel_text.review(run_dir, PAYLOAD, [])
    assert "held" not in seen and seen["note"] == carousel_text.FIT_NOTE and len(seen["credits"]) == 13
    check = _line(release.surface_credit_checks(PAYLOAD, {"assets": []}, run_dir), "carousel_credits")
    assert check["status"] == "pass"
    with pytest.raises(carousel_text.CarouselCreditHold, match="do not fit its caption"):
        carousel_text.compose(PAYLOAD, [], photos=[run_dir / "photos" / n for n in long], run_dir=run_dir)


def test_a_credit_facebooks_own_wording_would_lose_holds_the_carousel(tmp_path, monkeypatch):
    """Facebook's grid copy is written from the one caption (publisher._caption_for): a credit line lost there was
    read by nothing. The slot and the review refuse it by the same function."""
    from src import publisher
    slides, run_dir = _qf126._recorded_carousel(tmp_path, {"stair.jpg": STAIR})
    real = publisher._caption_for
    monkeypatch.setattr(publisher, "_caption_for", lambda kind, caption, platforms: (
        real(kind, caption, platforms).replace(CAROUSEL_SHARE_ALIKE if platforms == ["facebook"] else "\0", "")))
    with pytest.raises(carousel_text.CarouselCreditHold, match="Facebook's carousel caption would not carry") as held:
        _qf126._coordinator()._carousel_request("r1", PAYLOAD, slides)
    assert held.value.final
    assert carousel_text.review(run_dir, PAYLOAD, [])["held"].startswith("Facebook's carousel caption would not carry")


def test_a_diagram_of_ours_nothing_credits_is_said_at_review_without_blocking_the_reel(tmp_path):
    """The slot has held a carousel whose diagram slide's poster no record credits (QF-126); the review says so, as
    a note: no photo's credit is missing, so the Reel's Approve is not refused for it."""
    slides, run_dir = _qf126._recorded_carousel(tmp_path, {"vault.jpg": VAULT})
    poster = run_dir / "graphics" / "graphic_scale.jpg"
    poster.parent.mkdir()
    poster.write_bytes(b"poster")
    records = json.loads((run_dir / "carousel" / "still_layout.json").read_text(encoding="utf-8"))
    records["carousel_slide_01.jpg"]["recipe"].update(photo=str(poster), archetype="diagram")
    (run_dir / "carousel" / "still_layout.json").write_text(json.dumps(records), encoding="utf-8")
    (run_dir / "provenance.json").write_text(json.dumps({"assets": []}), encoding="utf-8")
    seen = carousel_text.review(run_dir, PAYLOAD, [])
    assert seen.get("note") == carousel_text.POSTER_NOTE and "held" not in seen
    with pytest.raises(carousel_text.CarouselCreditHold, match="cannot be read"):   # the slot, as before
        carousel_text.compose(PAYLOAD, [], slides)


def test_the_card_lists_the_carousels_credit_lines_word_for_word():
    from src.telegram_bot import _also_posted
    lines = [CAROUSEL_SHARE_ALIKE, asset_attribution(STAIR), CAROUSEL_ADAPTED]
    copy = {"reel.title": "T", "reel.caption": "C", "carousel.instagram": "Look.", "carousel.facebook": "Look."}
    posted = {"copy": copy, "carousel_own": True, "carousel_at_slot": True,
              "carousel_credits": {"source": "plan", "credits": lines}}
    item = next(i for i in _also_posted(posted, copy) if i.startswith("Carousel photo credits"))
    assert "every photo its slides may show" in item and "checked again there" in item
    assert all(part in item for part in ("Sam Roe", "File:Stair.jpg", "CC BY-SA 4.0", "These slides are licensed"))
    drawn = _also_posted({**posted, "carousel_credits": {"source": "drawing", "credits": lines}}, copy)
    assert any(i.startswith("Carousel photo credits, under its caption on Instagram and Facebook") for i in drawn)
    held = _also_posted({**posted, "carousel_credits": {"source": "plan", "held": "The carousel's credit lacks X."}},
                        copy)
    assert "⚠️ Carousel photo credits: The carousel&#x27;s credit lacks X." in held
    assert not any("Carousel photo credits" in i for i in _also_posted({"copy": copy, "carousel_own": True}, copy))


# ------------------------------------------------------------------ 2. the cover, TikTok and the photo card
def _cover(run_dir, hero):
    (run_dir / "still_layout.json").write_text(json.dumps({"thumbnail_cover.jpg": {"recipe": {"hero": str(hero)}}}),
                                               encoding="utf-8")


def test_a_cover_photo_the_video_does_not_use_must_be_credited_in_every_caption(tmp_path):
    run_dir = _planned(tmp_path, {"vault.jpg": VAULT, "stair.jpg": STAIR})
    hero = run_dir / "photos" / "stair.jpg"
    texts = {"Reel caption (Instagram)": "The Reel.", "Facebook Reel text": "The Reel."}
    assert release.cover_credit_problems(run_dir, {"assets": []}, texts) is None   # no record of the cover's photo
    _cover(run_dir, hero)
    (why,) = release.cover_credit_problems(run_dir, {"assets": []}, texts)
    assert "“File:Stair.jpg” by Sam Roe" in why and "stair.jpg" not in why and "CC BY-SA 4.0 notice" in why
    credited = "The Reel.\n\n" + "\n".join([SHARE_ALIKE_NOTICE, asset_attribution(STAIR), ADAPTED_NOTICE])
    assert release.cover_credit_problems(run_dir, {"assets": []}, dict.fromkeys(texts, credited)) == []
    # without the video's own CC BY-SA 4.0 notice, a ShareAlike cover photo is not credited whole
    bare = credited.replace(SHARE_ALIKE_NOTICE + "\n", "")
    assert release.cover_credit_problems(run_dir, {"assets": []}, dict.fromkeys(texts, bare))
    # a photo of the video: licence_credits holds its credit in every text, so the cover has nothing to add
    ledger = {"assets": [_qf126._ledger_asset(run_dir, "stair.jpg", STAIR, path=str(hero.resolve()))]}
    assert release.cover_credit_problems(run_dir, ledger, texts) == []
    # a public-domain cover photo asks for none
    _cover(run_dir, run_dir / "photos" / "vault.jpg")
    (run_dir / "photos" / "credits.json").write_text(json.dumps({"images": [
        {**VAULT, "file": "vault.jpg", "license": "Public domain", "attribution_required": False}]}), encoding="utf-8")
    assert release.cover_credit_problems(run_dir, {"assets": []}, texts) == []


def test_the_gate_has_a_cover_line_that_fails_on_an_uncredited_cover_photo(tmp_path):
    run_dir = _planned(tmp_path, {"stair.jpg": STAIR})
    _cover(run_dir, run_dir / "photos" / "stair.jpg")
    check = _line(release.surface_credit_checks(PAYLOAD, {"assets": []}, run_dir), "cover_credit")
    assert check["status"] == "fail" and release.plain_check("cover_credit") == "Cover credit"


def test_the_tiktok_line_checks_its_caption_only_while_tiktok_posts(tmp_path, monkeypatch):
    from src import config
    run_dir = _planned(tmp_path, {"vault.jpg": VAULT})
    ledger = {"assets": [_qf126._ledger_asset(run_dir, "vault.jpg", VAULT)]}
    monkeypatch.setattr(config, "TIKTOK_POSTS", False)
    off = _line(release.surface_credit_checks(PAYLOAD, ledger, run_dir), "tiktok_credits")
    assert off["status"] == "pass" and "off" in off["detail"]          # a kind that is not posted never blocks
    monkeypatch.setattr(config, "TIKTOK_POSTS", True)
    on = _line(release.surface_credit_checks(PAYLOAD, ledger, run_dir), "tiktok_credits")
    assert on["status"] == "fail" and any("TikTok caption" in p and "File:Vault.jpg" in p for p in on["detail"])
    whole = {**PAYLOAD, "caption": "The Reel.\n\n" + asset_attribution(VAULT) + "\n\n" + ADAPTED_NOTICE}
    assert _line(release.surface_credit_checks(whole, ledger, run_dir), "tiktok_credits")["status"] == "pass"


def test_a_photo_card_is_refused_at_approve_and_at_its_slot_when_its_credit_is_not_whole(tmp_path, monkeypatch):
    from src import fb_photo_card as pc
    from src.multi_format import story_credit
    run_dir = _planned(tmp_path, {"stair.jpg": STAIR})
    photo = run_dir / "photos" / "stair.jpg"
    card = run_dir / "fb_photo_card_7.jpg"
    card.write_bytes(b"card")
    (run_dir / "still_layout.json").write_text(json.dumps({card.name: {"recipe": {"credit_place": "caption"}}}),
                                               encoding="utf-8")
    lines = story_credit(photo)["lines"]
    post = {"id": 7, "run_id": "r1", "detail": {"card": str(card), "photo": str(photo), "card_sha": pc.file_sha(card),
                                                "text": pc.with_credit(lines, "A caption.")}}
    monkeypatch.setattr(pc, "photo_repeat", lambda db, post: "")
    assert pc.credit_hold(post) == "" and pc.refuse_booking(None, post) == ""
    post["detail"]["text"] = "A caption."            # the credit's lines gone from the caption since the draft
    why = pc.refuse_booking(None, post)
    assert "“File:Stair.jpg” by Sam Roe is not whole on this post" in why and "stair.jpg" not in why
    said = []
    db = SimpleNamespace(record_publication=lambda *a: said.append(a))
    sent = pc.publish_post(db, SimpleNamespace(publish_photos=lambda *a, **k: pytest.fail("posted")), post, False)
    assert sent["status"] == "failed" and "held and not posted" in sent["error"] and said


# ------------------------------------------------------------------ 3. licence as a tie-break, one line's choice only
def _pool(*rows):
    return [{"file": name, "license": licence, "relevance": relevance,
             "vision_review": {"shows_topic": shows, "usable": True, "safe": True, "duplicate_of": None,
                               "quality": quality, "depiction": "original"}}
            for name, licence, quality, relevance, shows in rows]


def test_of_two_level_candidates_for_a_line_the_one_that_is_not_sharealike_is_first():
    pool = _pool(("a.jpg", "CC BY-SA 4.0", 4, 6.0, "yes"), ("b.jpg", "CC BY 4.0", 4, 6.0, "yes"),
                 ("c.jpg", "CC BY-SA 3.0", 4, 6.0, "yes"), ("d.jpg", "Public domain", 3, 6.0, "yes"))
    order = [im["file"] for im in image_review.line_order(pool, lambda im: im)]
    assert order == ["b.jpg", "a.jpg", "c.jpg", "d.jpg"]     # b level with a and c; d is lower on quality: stays
    better = _pool(("a.jpg", "CC BY-SA 4.0", 5, 6.0, "yes"), ("b.jpg", "CC BY 4.0", 4, 6.0, "yes"))
    assert [im["file"] for im in image_review.line_order(better, lambda im: im)] == ["a.jpg", "b.jpg"]
    # the caller's own rank keeps them apart too (a photo fetched for the line stays ahead)
    level = image_review.line_order(pool[:2], lambda im: im, level=lambda im: im["file"] == "a.jpg")
    assert [im["file"] for im in level] == ["a.jpg", "b.jpg"]
    # a picture with no record ends a run: nothing moves across it
    mixed = [pool[0], {"file": "graphic"}, pool[1]]
    assert image_review.line_order(mixed, lambda im: im if "license" in im else None) == mixed


def test_the_pool_order_the_cover_and_the_stories_are_taken_from_does_not_read_the_licence():
    """Confinement (cover selection is frozen, QF-82; Story picks are ruled): usable_photos, whose order is the scene
    sequence the cover's photo, the Stories and the carousel plan come from, is the same whatever the licences."""
    rows = [("a.jpg", "CC BY-SA 4.0", 4, 6.0, "yes"), ("b.jpg", "CC BY 4.0", 4, 6.0, "yes"),
            ("c.jpg", "CC BY-SA 3.0", 5, 6.0, "yes"), ("d.jpg", "CC BY 4.0", 4, 6.0, "partly"),
            ("e.jpg", "CC BY-SA 4.0", 4, 6.0, "partly")]
    pool = _pool(*rows)
    blind = _pool(*[(name, "CC BY 4.0", q, r, s) for name, _, q, r, s in rows])
    assert [im["file"] for im in image_review.usable_photos(pool)] == ["c.jpg", "a.jpg", "b.jpg", "d.jpg", "e.jpg"]
    assert [im["file"] for im in image_review.usable_photos(blind)] == ["c.jpg", "a.jpg", "b.jpg", "d.jpg", "e.jpg"]


def test_the_reserve_offered_against_a_repeat_puts_the_level_photo_that_is_not_sharealike_first():
    pool = _pool(("a.jpg", "CC BY 4.0", 5, 6.0, "partly"), ("b.jpg", "CC BY 4.0", 5, 5.0, "partly"),
                 ("c.jpg", "CC BY-SA 4.0", 3, 4.0, "partly"), ("d.jpg", "CC BY 4.0", 3, 4.0, "partly"))
    assert [im["file"] for im in image_review.reserve_photos(pool)] == ["d.jpg", "c.jpg"]


def test_the_per_line_repair_tries_the_level_spare_that_is_not_sharealike_first(tmp_path, monkeypatch):
    """scene_planner.fit_to_lines, step 1: the placed photo does not show its line and two spare photos do, level on
    tier and merit; the pool lists the ShareAlike one first. The one that is not ShareAlike is tried and placed."""
    from PIL import Image

    from src import beat_images, config, scene_planner
    rows = {"placed.jpg": "CC BY 4.0", "hook.jpg": "CC BY 4.0", "sa.jpg": "CC BY-SA 4.0", "by.jpg": "CC BY 4.0"}
    for n, name in enumerate(rows):
        Image.new("RGB", (64, 64), (40 * n, 90, 120)).save(tmp_path / name)
    entries = {n: _pool((n, lic, 4, 6.0, "yes"))[0] for n, lic in rows.items()}
    monkeypatch.setattr(scene_planner, "_photo_entry", lambda p: entries.get(Path(p).name))
    monkeypatch.setattr(config, "PICTURE_VISION_CHECK", True)
    monkeypatch.setattr(config, "PRE_RENDER_PICTURE_FIT", True, raising=False)
    monkeypatch.setattr(beat_images, "load_fit_cache", lambda: {})
    monkeypatch.setattr(scene_planner, "_illustration_context",
                        lambda beats, *a, **k: {"verdicts": [None] * len(beats)})
    asked = []

    def line_fit(photo, line, subject, cache):
        asked.append(Path(photo).name)
        return {"fits": Path(photo).name != "placed.jpg", "reason": "seen", "cached": False}
    monkeypatch.setattr(beat_images, "line_fit", line_fit)
    beats = [{"start": 0, "end": 2, "text": "The hook."}, {"start": 2, "end": 4, "text": "A carved stair."}]
    pool = [tmp_path / n for n in rows]
    out, report = scene_planner.fit_to_lines(beats, [pool[1], pool[0]], pool, "Stair")
    assert asked == ["placed.jpg", "by.jpg"] and out[1].name == "by.jpg", (asked, report)
    # a spare photo found for this very line stays ahead of a level one that was not, whatever its licence
    asked.clear()
    out, _ = scene_planner.fit_to_lines(beats, [pool[1], pool[0]], pool, "Stair", line_beat={pool[2]: 2})
    assert asked == ["placed.jpg", "sa.jpg"] and out[1].name == "sa.jpg"


# ------------------------------------------------------------------ 4. an author the credit cannot print, at intake
GEOGRAPH = "Corbridge Roman Town Museum: The dodecahedron whose function still puzzles by Michael Garlick"


def _page(meta):
    return {"title": "File:Dodecahedron.jpg", "categories": [], "imageinfo": [{
        "mime": "image/jpeg", "width": 4000, "height": 3000, "url": "u", "size": 1000,
        "descriptionurl": "https://commons.wikimedia.org/wiki/File:Dodecahedron.jpg", "extmetadata": meta}]}


def test_a_photo_whose_credit_would_print_no_author_is_refused_at_intake(caplog):
    """Dev run_roman_dodecahedra_1796876756: photo 7 (CC BY-SA 2.0) was fetched with a title and its author in one
    91-character line as its artist; intake took any text of 150 characters or fewer as a named author, the credit
    (credits.author_name) printed "Unknown" for it, and the run failed licence_credits at review."""
    from src.credits import author_name
    assert author_name({"artist": GEOGRAPH}) == "Unknown"
    meta = {"Artist": {"value": GEOGRAPH}, "LicenseShortName": {"value": "CC BY-SA 2.0"}}
    with caplog.at_level("INFO"):
        assert list(commons.candidates([_page(meta)], [], allow_sa=True)) == []
    assert "needs a named author" in caplog.text
    # the same text on a file that needs no credit is still accepted
    free = {"Artist": {"value": GEOGRAPH}, "LicenseShortName": {"value": "CC0"},
            "LicenseUrl": {"value": "https://creativecommons.org/publicdomain/zero/1.0/"}}
    assert len(list(commons.candidates([_page(free)], [], allow_sa=True))) == 1


def test_the_author_is_the_first_field_a_credit_can_print():
    meta = {"Attribution": {"value": GEOGRAPH}, "Artist": {"value": "Michael Garlick"},
            "LicenseShortName": {"value": "CC BY-SA 2.0"}, "LicenseUrl": {"value": BY_SA}}
    assert commons._author(meta) == "Michael Garlick"
    (cand,) = commons.candidates([_page(meta)], [], allow_sa=True)
    assert asset_attribution(cand).startswith("📷 Michael Garlick | ")
    # a structured attribution line that is a name still comes first
    assert commons._author({"Attribution": {"value": "Jan Novak"}, "Artist": {"value": "Someone Else"}}) == "Jan Novak"
