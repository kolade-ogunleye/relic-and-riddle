"""ShareAlike credit on every surface, at review as at the slot (operator ruling, 2026-12-13).

Every licensed photo (CC BY, CC BY-SA) is credited on every published surface that shows it; the release gate refuses
a post that lacks it; a photo that is not ShareAlike is preferred when fit and quality are equal. The verification of
that day found the carousel's credits composed only when it posts (18 carousel-only photos in 11 of 14 dev runs, none
on a review card), no gate line for the carousel, the cover or the TikTok caption, and a dev run whose credit read
"by Unknown" for an author its record names.

Fix round 1 (review of 2026-12-13): one status line on the card and the credit text on its own Posts page (F1); a
cover photo nothing knows fails (F2); a carousel fault holds the carousel and never the Reel (F4); the same checks on
a real drawing (F5). The licence tie-break of the first round is removed (F6: it could not be confined).
"""

import json
from pathlib import Path
from types import SimpleNamespace

import pytest
import test_qf126_cc_by_credits as _qf126

from src import carousel_lazy, carousel_text, commons, release, review_panel
from src.credits import ADAPTED_NOTICE, SHARE_ALIKE_NOTICE, asset_attribution
from src.multi_format import CAROUSEL_ADAPTED, CAROUSEL_SHARE_ALIKE

BY_SA = "https://creativecommons.org/licenses/by-sa/4.0"
VAULT = dict(_qf126.PHOTO)
STAIR = {"artist": "Sam Roe", "title": "File:Stair.jpg", "license": "CC BY-SA 4.0", "attribution_required": True,
         "source_url": "https://commons.wikimedia.org/wiki/File:Stair.jpg", "license_url": BY_SA}
GEOGRAPH = "Corbridge Roman Town Museum: The dodecahedron whose function still puzzles by Michael Garlick"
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


def _beside_cover(lines):
    """The gate's surface lines but the cover's: these run folders have no cover, and a cover with no record of its
    photo fails its own line (tested on its own, below)."""
    return [c for c in lines if c["name"] != "cover_credit"]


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
    assert (seen["count"], seen["photos"]) == (2, 2)
    check = _line(release.surface_credit_checks(PAYLOAD, {"assets": []}, run_dir), "carousel_credits")
    assert check["status"] == "pass" and check["credits"] == seen["credits"] and not check.get("held")
    assert "Instagram and Facebook" in check["detail"]


def test_drawn_slides_are_read_as_the_slot_reads_them(tmp_path):
    slides, run_dir = _qf126._recorded_carousel(tmp_path, {"vault.jpg": VAULT, "stair.jpg": STAIR})
    seen = carousel_text.review(run_dir, PAYLOAD, [])
    assert seen["source"] == carousel_text.SLIDES
    assert (seen["caption"], "") == _qf126._coordinator()._carousel_request("r1", PAYLOAD, slides)


def test_a_carousel_credit_fault_holds_the_carousel_and_never_the_reel(tmp_path):
    """Lander ruling on the review's F4: the gate runs again when a Reel is booked and at its slot. A fault in a
    carousel photo's credit is said on the gate's line and on the card, by the photo's title and never its file, and
    it blocks neither a dry run nor a real one: the carousel's own slot refuses it (compose, below)."""
    run_dir = _planned(tmp_path, {"vault.jpg": VAULT, "17_commons.jpg": {**STAIR, "source_url": ""}})
    lines = release.surface_credit_checks(PAYLOAD, {"assets": []}, run_dir)
    check = _line(lines, "carousel_credits")
    assert check["status"] == "pass" and check["held"] and check["note"]
    assert "“File:Stair.jpg” by Sam Roe lacks its source link, which its licence asks for" in check["detail"]
    assert "held at its slot" in check["detail"] and "the Reel is not affected" in check["detail"]
    assert "17_commons" not in check["detail"] and release.plain_check("carousel_credits") == "Carousel credits"
    for dry_run in (True, False):   # no new line refuses a Reel for its carousel
        assert release.blocking_checks({"checks": _beside_cover(lines)}, dry_run=dry_run) == []
        assert release.release_problems({"checks": _beside_cover(lines)}, dry_run) == []
    seen = carousel_text.review(run_dir, PAYLOAD, [])
    assert seen["fault"] == {"photo": "photo “File:Stair.jpg”", "lacks": "no source link", "more": 0}
    with pytest.raises(carousel_text.CarouselCreditHold, match="lacks its source link"):   # the carousel's slot
        carousel_text.compose(PAYLOAD, [], photos=[run_dir / "photos" / "17_commons.jpg"], run_dir=run_dir)


def test_a_planned_photo_nothing_credits_holds_the_carousel_and_is_named_as_a_photo(tmp_path):
    run_dir = _planned(tmp_path, {"vault.jpg": VAULT, "stair.jpg": STAIR})
    (run_dir / "photos" / "credits.json").write_text(json.dumps({"images": [{**VAULT, "file": "vault.jpg"}]}),
                                                     encoding="utf-8")   # the stair's record removed since
    check = _line(release.surface_credit_checks(PAYLOAD, {"assets": []}, run_dir), "carousel_credits")
    assert check["held"] and "withdrawn" in check["detail"] and "stair.jpg" not in check["detail"]


def test_credits_of_the_whole_plan_that_do_not_fit_are_a_note_and_the_slot_still_holds(tmp_path):
    """The plan lists more photos than the slides will show: their credits together not fitting is nothing missing
    (the slot holds the carousel if the drawn ones do not fit), but each one's credit must be complete."""
    long = {f"p{n}.jpg": {**VAULT, "artist": f"Author {n}", "title": f"File:{'t' * 55}{n}.jpg",
                          "source_url": f"https://example.org/{'s' * 150}/{n}",
                          "license_url": f"https://example.org/licence/{n}/{'l' * 40}"} for n in range(12)}
    run_dir = _planned(tmp_path, long)
    seen = carousel_text.review(run_dir, PAYLOAD, [])
    assert "held" not in seen and seen["note"] == carousel_text.FIT_NOTE and len(seen["credits"]) == 13
    assert seen["count"] == 12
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


def _posted(credits):
    copy = {"reel.title": "T", "reel.caption": "C", "carousel.instagram": "Look.", "carousel.facebook": "Look."}
    return {"copy": copy, "carousel_own": True, "carousel_at_slot": True, "carousel_credits": credits}, copy


def test_the_card_carries_one_status_line_for_the_carousels_credits():
    """Operator ruling, 2026-12-13 (review F1): one status line on the card, the text on its own Posts page."""
    from src.telegram_bot import _also_posted
    lines = [CAROUSEL_SHARE_ALIKE, asset_attribution(STAIR), asset_attribution(VAULT), CAROUSEL_ADAPTED]

    def status(credits):
        items = [i for i in _also_posted(*_posted(credits)) if "Carousel photo credits" in i]
        assert len(items) == 1
        return items[0]
    drawn = status({"source": "drawing", "credits": lines, "count": 2, "photos": 3})
    assert drawn == "Carousel photo credits: 2 photos, all complete ✓ · full text on Posts"
    assert "Sam Roe" not in drawn and "http" not in drawn                     # the text is not on the card
    plan = status({"source": "plan", "credits": lines, "count": 7, "photos": 10})
    assert plan == "Carousel photo credits: 7 photos, all complete ✓ (of the 10 it may show) · full text on Posts"
    assert status({"source": "plan", "credits": [], "count": 0, "photos": 4}) == "Carousel photo credits: none asked"
    fault = {"photo": "photo 7, “File:Corbridge Roman Town Museum”", "lacks": "no author", "more": 2}
    held = status({"source": "plan", "held": "The carousel's credit for photo 7 ... lacks its author.",
                   "fault": fault})
    assert held.startswith("⚠️ Carousel photo credits: photo 7, “File:Corbridge Roman Town Museum”: no author "
                           "and 2 more · the carousel is held at its slot, the Reel is not affected")
    noted = status({"source": "plan", "credits": lines, "count": 2, "photos": 2, "note": carousel_text.FIT_NOTE})
    assert "too long together for its caption" in noted
    posted, copy = _posted(None)
    assert not any("Carousel photo credits" in i for i in _also_posted({k: v for k, v in posted.items()
                                                                        if k != "carousel_credits"}, copy))


def test_the_status_line_names_the_real_fault_of_a_real_hold(tmp_path):
    """The fields come from the hold itself (the review's F1: never parsed from its sentence): the dev run of the
    Roman dodecahedra's case, an author the credit prints as Unknown."""
    from src.telegram_bot import _also_posted
    run_dir = _planned(tmp_path, {"vault.jpg": VAULT, "stair.jpg": {**STAIR, "artist": GEOGRAPH}})
    seen = carousel_text.review(run_dir, PAYLOAD, [])
    assert seen["fault"] == {"photo": "photo “File:Stair.jpg”", "lacks": "no author", "more": 0}
    (item,) = [i for i in _also_posted(*_posted(seen)) if "Carousel photo credits" in i]
    assert item.startswith("⚠️ Carousel photo credits: photo “File:Stair.jpg”: no author · the carousel is held")


def _balanced(page):
    """Every tag a page opens it closes, in order, and no address is left outside a link."""
    import re
    stack = []
    for close, tag in re.findall(r"<(/?)(a|b|i|blockquote)\b[^>]*>", page):
        if close:
            assert stack and stack.pop() == tag, page
        else:
            stack.append(tag)
    assert not stack, page
    assert "http" not in re.sub(r'<a href="[^"]*">', "", page), page
    return True


def test_the_credit_text_is_on_its_own_posts_page_with_link_labels():
    lines = [CAROUSEL_SHARE_ALIKE, asset_attribution(STAIR), CAROUSEL_ADAPTED]
    (page,) = review_panel.credit_pages({"source": "slides", "credits": lines, "count": 1}, 900)
    assert page.startswith("<b>Carousel photo credits</b> · as posted, word for word\n<blockquote expandable>")
    assert page.endswith("</blockquote>") and _balanced(page)
    assert '📷 These slides are licensed <a href="https://creativecommons.org/licenses/by-sa/4.0/">CC BY-SA 4.0</a>' \
        in page
    assert ('📷 Sam Roe | File:Stair.jpg | CC BY-SA 4.0 | <a href="https://commons.wikimedia.org/wiki/File:Stair.jpg">'
            f'source</a> | <a href="{BY_SA}">licence</a>') in page
    (plan,) = review_panel.credit_pages({"source": "plan", "credits": lines, "count": 1}, 900)
    assert "for every photo it may show; the slot credits those drawn" in plan and "word for word" not in plan
    held = review_panel.credit_pages({"source": "plan", "held": "The carousel's credit for photo 7 lacks X."}, 900)
    assert "The carousel&#x27;s credit for photo 7 lacks X." in held[0] and "The Reel is not affected" in held[0]
    assert review_panel.credit_pages({"source": "plan", "credits": []}, 900) == []


def _twelve():
    """The longest dev case's shape (Nazca: 12 photos in the compact one-line-a-licence form, from the plan), then
    padded to a 2,100-character block."""
    from src.credits import with_compact_photo_lines
    records = [{**STAIR, "artist": f"Author {n % 4}", "title": f"File:A long descriptive photo title number {n}.jpg",
                "source_url": f"https://commons.wikimedia.org/wiki/File:A_long_descriptive_photo_title_number_{n}%C3%B3.jpg",
                "license": "CC BY-SA 4.0" if n % 2 else "CC BY 3.0",
                "license_url": BY_SA if n % 2 else "https://creativecommons.org/licenses/by/3.0"} for n in range(12)]
    one_line = [CAROUSEL_SHARE_ALIKE, *map(asset_attribution, records), CAROUSEL_ADAPTED]
    return with_compact_photo_lines(one_line, records), one_line


@pytest.mark.parametrize("form", ["compact", "one line a photo"])
def test_a_long_credit_text_is_split_between_credits_within_telegrams_limits(form):
    compact, one_line = _twelve()
    lines = compact if form == "compact" else one_line
    assert len("\n".join(one_line)) > 2100
    room = review_panel.ROOM - 40
    pages = review_panel.credit_pages({"source": "plan", "credits": lines, "count": 12, "photos": 12}, room)
    assert len(pages) > 1 or form == "compact"   # with link labels the compact form fits one page
    for page in pages:
        assert review_panel.visible_len(page) <= room <= 4096   # Telegram counts what is shown
        assert page.count("<a ") <= review_panel.CREDIT_LINKS < 100 and _balanced(page)
    # nothing is lost: every address is a link on some page, every title is there
    whole = "\n".join(pages)
    for record_line in one_line[1:-1]:
        _, title, _, source, _ = record_line.split(" | ")
        assert html_escape(source) in whole and title[:40] in whole


def html_escape(text):
    import html
    return html.escape(text, quote=True)


def test_the_posts_tab_gets_the_status_line_and_then_the_credit_pages(monkeypatch):
    """The panel's Posts pages: the packed blocks (with the one status line), then the credit pages untouched by
    paginate (which would cut a link at a word)."""
    lines = [CAROUSEL_SHARE_ALIKE, asset_attribution(STAIR), CAROUSEL_ADAPTED]
    posted, _ = _posted({"source": "slides", "credits": lines, "count": 1, "photos": 1})
    panel = object.__new__(review_panel.ReviewPanel)
    monkeypatch.setattr(review_panel.ReviewPanel, "_head", lambda self, *a: "Posts 1/1", raising=False)
    evidence = SimpleNamespace(posted=posted, report={}, hold="")
    pages = panel._text_pages("pst", 0, 1, "T", {}, evidence)
    assert "Carousel photo credits: 1 photo, all complete ✓ · full text on Posts" in pages[0]
    assert "Sam Roe" not in pages[0]
    room = review_panel.ROOM - review_panel.visible_len("Posts 1/1\nT\n\n")
    assert pages[1:] == review_panel.credit_pages(posted["carousel_credits"], room)


# ------------------------------------------------------------------ 1b. the same checks on a real drawing (F5)
@pytest.fixture
def drawing(tmp_path, monkeypatch):
    """A run whose carousel is drawn by the code's own step: carousel_lazy.plan, then draw_for_review (the slot's
    drawing, into the staging folder) with the real renderer; only the photo match (an LLM call) and the audit's
    vision look are stood in."""
    import test_carousel_1440_2026_10_28 as real

    from src import config
    from src.multi_format import MultiFormatGenerator
    monkeypatch.setattr(config, "STILL_VISION_CHECK", False)
    monkeypatch.setattr(MultiFormatGenerator, "_match_photos",
                        lambda self, cards, stills, **k: [stills[i % len(stills)] for i in range(len(cards))])
    run_dir = tmp_path / "run_drawn"
    photos = real._photos(run_dir / "photos")
    records = [VAULT, STAIR, {**VAULT, "license": "Public domain", "attribution_required": False,
                              "title": "File:Free.jpg"}]
    (run_dir / "photos" / "credits.json").write_text(json.dumps({"images": [
        {**r, "file": p.name} for p, r in zip(photos, records, strict=True)]}), encoding="utf-8")
    (run_dir / "provenance.json").write_text(json.dumps({"assets": []}), encoding="utf-8")
    payload = real.signed({"title": "T", "poll": real.POLL, "carousel_slides": real.FITTING[:3],
                           "carousel_caption": "Swipe through the rooms.", "caption": "The Reel.", "hashtags": []})
    assert carousel_lazy.plan(run_dir, photos, payload)
    auditor = SimpleNamespace(audit_carousel_slides=lambda folder, payload=None: {"issues": []})
    record = carousel_lazy.draw_for_review(run_dir, payload, MultiFormatGenerator(), auditor)
    assert record and not record.get("held"), record
    return run_dir, payload, record


def test_the_gate_and_the_card_read_a_drawing_as_its_slot_posts_it(drawing):
    """The review's F5: every gate reading of the first round came from a plan. From a staged drawing bound to its
    plan, and from the slides the slot installs, the review's text is the slot's caption, character for character."""
    run_dir, payload, record = drawing
    seen = carousel_text.review(run_dir, payload, [])
    assert seen["source"] == carousel_text.DRAWING and "held" not in seen and "note" not in seen
    assert seen["count"] == 2 and CAROUSEL_SHARE_ALIKE in seen["credits"] and CAROUSEL_ADAPTED in seen["credits"]
    assert asset_attribution(STAIR) in seen["credits"] and asset_attribution(VAULT) in seen["credits"]
    check = _line(release.surface_credit_checks(payload, {"assets": []}, run_dir), "carousel_credits")
    assert check["status"] == "pass" and check["source"] == "drawing" and check["credits"] == seen["credits"]
    (page,) = review_panel.credit_pages(seen, 900)
    assert "as posted, word for word" in page
    slides = carousel_lazy.install(run_dir, record)                 # what the slot does before it posts
    installed = carousel_text.review(run_dir, payload, [])
    assert installed["source"] == carousel_text.SLIDES
    assert installed["caption"] == seen["caption"] == _qf126._coordinator()._carousel_request("r1", payload, slides)[0]


def test_a_drawing_with_a_faulty_credit_holds_the_carousel_only(drawing):
    run_dir, payload, _ = drawing
    credits = json.loads((run_dir / "photos" / "credits.json").read_text(encoding="utf-8"))
    credits["images"][1]["license_url"] = ""
    (run_dir / "photos" / "credits.json").write_text(json.dumps(credits), encoding="utf-8")
    lines = release.surface_credit_checks(payload, {"assets": []}, run_dir)
    check = _line(lines, "carousel_credits")
    assert check["source"] == "drawing" and check["held"] and "lacks its licence link" in check["detail"]
    assert release.blocking_checks({"checks": _beside_cover(lines)}, dry_run=False) == []


def test_a_diagram_slide_nothing_credits_is_held_and_said_as_a_diagram(tmp_path):
    """A diagram slide whose picture no record proves to be the run's own (here: a file under a graphic's name,
    with no lineage and no sealed checksum) is held at its slot, as on base. The review says so before Approve, as
    a diagram and not "a photo", and the Reel is not held."""
    from src.telegram_bot import _also_posted
    slides, run_dir = _qf126._recorded_carousel(tmp_path, {"vault.jpg": VAULT})
    poster = run_dir / "graphics" / "graphic_scale.jpg"
    poster.parent.mkdir()
    poster.write_bytes(b"poster")
    records = json.loads((run_dir / "carousel" / "still_layout.json").read_text(encoding="utf-8"))
    records["carousel_slide_01.jpg"]["recipe"].update(photo=str(poster), archetype="diagram")
    (run_dir / "carousel" / "still_layout.json").write_text(json.dumps(records), encoding="utf-8")
    (run_dir / "provenance.json").write_text(json.dumps({"assets": []}), encoding="utf-8")
    with pytest.raises(carousel_text.CarouselCreditHold, match="cannot be read"):   # the slot, as on base
        carousel_text.compose(PAYLOAD, [], slides)
    seen = carousel_text.review(run_dir, PAYLOAD, [])
    assert seen["fault"] == {"photo": "the picture of a diagram slide", "lacks": "no credit record", "more": 0}
    (item,) = [i for i in _also_posted(*_posted(seen)) if "Carousel photo credits" in i]
    assert item.startswith("⚠️ Carousel photo credits: the picture of a diagram slide: no credit record · the "
                           "carousel is held at its slot, the Reel is not affected")
    lines = release.surface_credit_checks(PAYLOAD, {"assets": []}, run_dir)
    assert _line(lines, "carousel_credits")["held"] and release.blocking_checks({"checks": _beside_cover(lines)}) == []


# ------------------------------------------------------------------ 2. the cover, TikTok and the photo card
def _cover(run_dir, hero):
    (run_dir / "still_layout.json").write_text(json.dumps({"thumbnail_cover.jpg": {"recipe": {"hero": str(hero)}}}),
                                               encoding="utf-8")


def test_a_cover_photo_the_video_does_not_use_must_be_credited_in_every_caption(tmp_path):
    run_dir = _planned(tmp_path, {"vault.jpg": VAULT, "stair.jpg": STAIR})
    hero = run_dir / "photos" / "stair.jpg"
    texts = {"Reel caption (Instagram)": "The Reel.", "Facebook Reel text": "The Reel."}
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


@pytest.mark.parametrize("case", ["no record", "file gone"])
def test_a_cover_photo_nothing_knows_fails_the_cover_line(tmp_path, case):
    """The review's F2: a cover whose photo is in neither the ledger nor a credit record passed (nothing said it
    asks for no credit). Fail closed, as the carousel does for the same case."""
    run_dir = _planned(tmp_path, {"vault.jpg": VAULT})
    hero = run_dir / "elsewhere" / "unknown.jpg"   # a folder with no credit file (beside one, it reads as withdrawn)
    hero.parent.mkdir()
    if case == "no record":
        hero.write_bytes(b"a photo no record names")
    _cover(run_dir, hero)
    check = _line(release.surface_credit_checks(PAYLOAD, {"assets": []}, run_dir), "cover_credit")
    assert check["status"] == "fail" and "nothing says what credit the cover's photo asks" in check["detail"][0]
    assert release.blocking_checks({"checks": [check]}, dry_run=True) == [check]


def test_a_cover_with_no_record_of_its_photo_fails_the_cover_line(tmp_path):
    """Re-review of 2026-12-13, R1-1 (lander ruling): a run with no record of its cover's photo passed with a note.
    Every cover is drawn on a photo, so with no record nothing is verified: it fails, as an unknown photo does, and
    says what puts it right (a new render records the photo)."""
    run_dir = _planned(tmp_path, {"vault.jpg": VAULT})
    (run_dir / "thumbnail_cover.jpg").write_bytes(b"a cover")
    for record in (None, {}, {"thumbnail_cover.jpg": {"recipe": {"archetype": "cover"}}}):   # none, empty, no hero
        if record is not None:
            (run_dir / "still_layout.json").write_text(json.dumps(record), encoding="utf-8")
        check = _line(release.surface_credit_checks(PAYLOAD, {"assets": []}, run_dir), "cover_credit")
        assert check["status"] == "fail" and not check.get("note")
        (why,) = check["detail"]
        assert "no record of which photo its cover shows" in why and why.endswith("Re-render the video.")
        assert release.blocking_checks({"checks": [check]}, dry_run=True) == [check]
        assert release.blocking_checks({"checks": [check]}, dry_run=False) == [check]


def test_a_cover_whose_recorded_photo_is_credited_passes_the_cover_line(tmp_path):
    """The other side of R1-1: the record names the photo, and the photo is the video's (its credit is asked of
    every text by licence_credits) or its own credit is in every caption: the line passes, with no note."""
    run_dir = _planned(tmp_path, {"vault.jpg": VAULT, "stair.jpg": STAIR})
    hero = run_dir / "photos" / "stair.jpg"
    _cover(run_dir, hero)
    ledger = {"assets": [_qf126._ledger_asset(run_dir, "stair.jpg", STAIR, path=str(hero.resolve()))]}
    check = _line(release.surface_credit_checks(PAYLOAD, ledger, run_dir), "cover_credit")
    assert check["status"] == "pass" and "note" not in check and release.blocking_checks({"checks": [check]}) == []
    credit = "\n\n" + "\n".join([SHARE_ALIKE_NOTICE, asset_attribution(STAIR), ADAPTED_NOTICE])
    from src.publishable import payload_credit_texts
    credited = {**PAYLOAD, "caption": PAYLOAD["caption"] + credit}
    texts, _ = payload_credit_texts(credited)
    assert all(asset_attribution(STAIR) in t for t in texts.values())   # the fixture reaches every text the gate reads
    check = _line(release.surface_credit_checks(credited, {"assets": []}, run_dir), "cover_credit")
    assert check["status"] == "pass" and "note" not in check


def test_an_old_runs_review_card_shows_the_cover_failure_with_its_reason(tmp_path):
    """A run made before covers recorded their photo: its review card says the gate is blocked, names the cover
    line and gives the reason with what the review offers (Regenerate makes the new render)."""
    from src.telegram_bot import TelegramApprovalBot
    run_dir = _planned(tmp_path, {"vault.jpg": VAULT})   # no still_layout.json: an old run
    lines = release.surface_credit_checks(PAYLOAD, {"assets": []}, run_dir)
    for dry_run in (True, False):
        card = TelegramApprovalBot.release_lines({"dry_run": dry_run, "checks": lines})
        assert "all checks pass" not in card and "(note, not blocking)" not in card.split("cover_credit")[1][:20]
        assert ("• cover_credit: The run keeps no record of which photo its cover shows, so nothing says what "
                "credit the cover") in card
        assert "A new render is needed: Regenerate makes one." in card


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


# ------------------------------------------------------------------ 3. an author the credit cannot print, at intake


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


# ------------------------------------------------------------------ 4. a diagram slide of our own (review F3)
GEO = {"license": "Public domain", "source_url": "https://www.naturalearthdata.com/", "attribution_required": False}


def _drawn_clip(clip, monkeypatch, poster=(64, 36, (20, 40, 60))):
    """graphics._encode, the drawing code itself, saving a clip and its poster at `clip`; only ffmpeg is stood in
    (it writes the clip's bytes). Returns the poster."""
    from PIL import Image

    from src import graphics

    class Encoder:
        def __init__(self, cmd, **_):
            self.out, self.stdin, self.stderr = Path(cmd[-1]), self, self
            self.sent = b""

        def write(self, data):
            self.sent += data[:64]

        def close(self):
            self.out.write_bytes(b"clip:" + self.sent)

        def read(self):
            return b""

        def wait(self, timeout=None):
            return 0

        def poll(self):
            return 0
    monkeypatch.setattr(graphics.subprocess, "Popen", Encoder)
    width, height, colour = poster
    graphics._encode([Image.new("RGB", (width, height), colour)], clip, 1, width, height)
    return clip.with_suffix(".jpg")


def _deck_with_diagram(tmp_path, kind="scale", asset=None, media=(), redrawn=True, draw=None):
    """A drawn deck whose slide 1 shows a diagram of the run: graphics/graphic_<kind>.mp4 with the lineage our
    generator writes (lineage.record_graphic), its video poster and (`redrawn`) the poster redrawn for the slide
    with the lineage multi_format.current_poster writes. `draw` (pytest's monkeypatch): the clip and its poster are
    saved by the drawing code (_drawn_clip), which records the poster; without it the poster is a file put there,
    with no record. `asset`: the ledger's record of the graphic (a function of the .mp4 path). Returns (slides, run
    folder, the picture the slide shows)."""
    from src import lineage
    from src.credits import sha256_file
    slides, run_dir = _qf126._recorded_carousel(tmp_path, {"vault.jpg": VAULT})
    graphics = run_dir / "graphics"
    graphics.mkdir()
    generator = tmp_path / "generator.py"
    generator.write_text("# draws the graphic", encoding="utf-8")
    files = []
    for n, name in enumerate(media):
        files.append(tmp_path / name)
        files[-1].write_bytes(f"media {n}".encode())
    clip = graphics / f"graphic_{kind}.mp4"
    poster = clip.with_suffix(".jpg")
    if draw is not None:
        _drawn_clip(clip, draw)
    else:
        clip.write_bytes(b"the animation")
        poster.write_bytes(b"the video poster")
    lineage.record_graphic(clip, generator, {"builder": kind}, media_sources=files)
    picture = poster
    if redrawn:
        picture = run_dir / "carousel_draw" / "graphics_redrawn" / "k1" / poster.name
        picture.parent.mkdir(parents=True)
        picture.write_bytes(b"the drawing, redrawn for the slide")
        lineage.record_derived(picture, [clip], "diagram_redraw", {"kind": kind})
    records = json.loads((run_dir / "carousel" / "still_layout.json").read_text(encoding="utf-8"))
    records["carousel_slide_01.jpg"]["recipe"].update(photo=str(picture), archetype="diagram")
    (run_dir / "carousel" / "still_layout.json").write_text(json.dumps(records), encoding="utf-8")
    record = (asset or (lambda c: {"origin": "original_drawing", "license": None}))(clip)
    (run_dir / "provenance.json").write_text(json.dumps({"assets": [
        {"path": str(clip.resolve()), "sha256": sha256_file(clip), "file": clip.name, "rights_status": "verified",
         "source_paths": [str(f.resolve()) for f in files], **record}]}), encoding="utf-8")
    return slides, run_dir, picture


def _held(slides):
    with pytest.raises(carousel_text.CarouselCreditHold, match="cannot be read"):
        carousel_text.compose(PAYLOAD, [], slides)
    return True


@pytest.mark.parametrize("redrawn", [True, False], ids=["redrawn for the slide", "the video poster as drawn"])
def test_a_diagram_our_code_drew_for_this_run_composes_without_a_credit_and_is_disclosed(tmp_path, redrawn,
                                                                                         monkeypatch):
    """Base and the first round: held ("the credit record of 1 of its photos cannot be read"), 3 of 3 dev decks with
    a diagram slide. Now its records prove it: the slide's picture -> the run's graphic -> the ledger. The video
    poster's record is the one the drawing code writes as it saves the poster (graphics._encode)."""
    from src.telegram_bot import _also_posted
    slides, run_dir, _ = _deck_with_diagram(tmp_path, redrawn=redrawn, draw=monkeypatch)
    assert carousel_text.compose(PAYLOAD, [], slides) == ("Swipe through the rooms.", "")   # no credit line
    seen = carousel_text.review(run_dir, PAYLOAD, [])
    assert seen["own"] == 1 and seen["count"] == 0 and "held" not in seen
    (item,) = [i for i in _also_posted(*_posted(seen)) if "Carousel photo credits" in i]
    assert item == "Carousel photo credits: none asked · 1 diagram of ours, drawn for this run"
    (page,) = review_panel.credit_pages(seen, 900)
    assert "1 slide picture is a diagram of ours, drawn for this run by our own code" in page


def test_a_map_over_public_domain_data_asks_for_no_credit_and_any_other_media_holds(tmp_path):
    def over(credits):
        return lambda clip: {"origin": "source_media", "license": None, "embedded_source_credits": credits}
    free = [{**GEO, "path": str((tmp_path / "ok" / "land.geojson").resolve())}]
    slides, _, _ = _deck_with_diagram(tmp_path / "ok", "map", over(free), media=["land.geojson"])
    assert carousel_text.compose(PAYLOAD, [], slides) == ("Swipe through the rooms.", "")
    asked = [{**GEO, "attribution_required": True, "path": str((tmp_path / "asks" / "land.geojson").resolve())}]
    assert _held(_deck_with_diagram(tmp_path / "asks", "map", over(asked), media=["land.geojson"])[0])
    # a media file the graphic embeds that the ledger does not record as free
    other = [{**GEO, "path": str((tmp_path / "more" / "land.geojson").resolve())}]
    assert _held(_deck_with_diagram(tmp_path / "more", "map", over(other), media=["land.geojson", "photo.jpg"])[0])
    assert _held(_deck_with_diagram(tmp_path / "none", "map", over([]), media=["land.geojson"])[0])


def test_a_graphic_built_on_a_licensed_photo_is_credited_as_the_photo_is(tmp_path, monkeypatch):
    """The reviewer's case (graphic_timeline, CC BY 2.0 in both Richat ledgers): never "no credit"."""
    slides, _, _ = _deck_with_diagram(tmp_path, "timeline", lambda clip: {**STAIR, "origin": "source_media"},
                                      media=["photo.jpg"], redrawn=False, draw=monkeypatch)
    caption, _ = carousel_text.compose(PAYLOAD, [], slides)
    assert caption.splitlines()[2:] == [CAROUSEL_SHARE_ALIKE, asset_attribution(STAIR), CAROUSEL_ADAPTED]


def test_a_picture_under_a_graphics_name_that_no_record_proves_is_still_held(tmp_path):
    """Never "ours" by name or folder: a third-party image put where a diagram would be stays held."""
    # in the redrawn folder, under the graphic's name, with no lineage
    slides, run_dir, picture = _deck_with_diagram(tmp_path / "a")
    (picture.parent / (picture.name + ".lineage.json")).unlink()
    assert _held(slides)
    # in graphics/, under the poster's name, with no record of its drawing
    assert _held(_deck_with_diagram(tmp_path / "b", redrawn=False)[0])


def _sealed(run_dir):
    """The run's plan, sealed by carousel_lazy.seal_posters itself over whatever is in graphics/."""
    (run_dir / carousel_lazy.PLAN).write_text(json.dumps({"version": 2, "stills": []}), encoding="utf-8")
    plan = carousel_lazy.seal_posters(run_dir)
    assert plan and plan["posters"]
    return plan["posters"]


def test_a_foreign_image_under_the_graphics_name_when_the_plan_is_sealed_stays_held(tmp_path, monkeypatch):
    """The re-review's attack (R1-2), which composed as "ours" at c231bb5e: a third-party image already at
    graphics/graphic_<kind>.jpg when seal_posters runs. The seal lists its checksum, and proves nothing: only the
    record the drawing code writes as it saves a poster makes one ours, and seal_posters writes none."""
    from src import lineage
    slides, run_dir, poster = _deck_with_diagram(tmp_path / "found", "map", redrawn=False)
    poster.write_bytes(b"someone else's image")
    assert _sealed(run_dir) == {poster.name: lineage.sha256_file(poster)}       # sealed over the foreign image
    assert not lineage.poster_record(poster).exists()                            # and the seal minted no record
    assert carousel_text.own_graphic_credits(carousel_text.run_ledger(run_dir), run_dir, poster) is None
    assert _held(slides)
    # the same after a genuine drawing: the image replaces the drawn poster, then the plan is sealed over it
    slides, run_dir, poster = _deck_with_diagram(tmp_path / "swapped", "scale", redrawn=False, draw=monkeypatch)
    assert carousel_text.compose(PAYLOAD, [], slides)
    poster.write_bytes(b"someone else's image")
    _sealed(run_dir)
    assert _held(slides)


def test_a_poster_whose_record_does_not_match_it_stays_held(tmp_path, monkeypatch):
    from src import lineage
    # the poster's bytes are not the ones recorded
    slides, run_dir, poster = _deck_with_diagram(tmp_path / "a", redrawn=False, draw=monkeypatch)
    record = json.loads(lineage.poster_record(poster).read_text(encoding="utf-8"))
    lineage.poster_record(poster).write_text(json.dumps({**record, "sha256": "0" * 64}), encoding="utf-8")
    assert _held(slides)
    # the clip's bytes are not the ones the poster was recorded against
    slides, run_dir, poster = _deck_with_diagram(tmp_path / "b", redrawn=False, draw=monkeypatch)
    record = json.loads(lineage.poster_record(poster).read_text(encoding="utf-8"))
    record["sources"][0]["sha256"] = "0" * 64
    lineage.poster_record(poster).write_text(json.dumps(record), encoding="utf-8")
    assert _held(slides)
    # a record of another kind (a lineage record's operation) under the poster record's name
    slides, run_dir, poster = _deck_with_diagram(tmp_path / "c", redrawn=False, draw=monkeypatch)
    record = json.loads(lineage.poster_record(poster).read_text(encoding="utf-8"))
    lineage.poster_record(poster).write_text(json.dumps({**record, "operation": "crop"}), encoding="utf-8")
    assert _held(slides)
    # no record at all, or one that cannot be read
    slides, run_dir, poster = _deck_with_diagram(tmp_path / "d", redrawn=False, draw=monkeypatch)
    lineage.poster_record(poster).write_text("{", encoding="utf-8")
    assert _held(slides)
    lineage.poster_record(poster).unlink()
    assert _held(slides)


def test_a_poster_record_from_another_run_stays_held(tmp_path, monkeypatch):
    """Another run's poster, with its record (and then its clip and the clip's lineage too), copied in under the
    graphic's name: the record names the other run's files, so it proves nothing here."""
    import shutil

    from src import lineage
    _, other, drawn = _deck_with_diagram(tmp_path / "other", redrawn=False, draw=monkeypatch)
    slides, run_dir, poster = _deck_with_diagram(tmp_path / "here", redrawn=False, draw=monkeypatch)
    assert carousel_text.compose(PAYLOAD, [], slides)
    _drawn_clip(other / "graphics" / "graphic_scale.mp4", monkeypatch, poster=(64, 36, (200, 10, 10)))
    shutil.copy(drawn, poster)
    shutil.copy(lineage.poster_record(drawn), lineage.poster_record(poster))
    assert _held(slides)
    for name in ("graphic_scale.mp4", "graphic_scale.mp4.lineage.json"):
        shutil.copy(other / "graphics" / name, run_dir / "graphics" / name)
    assert _held(slides)


def test_the_drawing_code_records_each_poster_it_saves_and_nothing_else_does(tmp_path, monkeypatch):
    """graphics._encode: the poster's record names the poster and the clip by path and checksum. Under
    poster_only (a redraw for a slide, which has its own lineage record) and in seal_posters, none is written."""
    from PIL import Image

    from src import graphics, lineage
    clip = tmp_path / "run" / "graphics" / "graphic_scale.mp4"
    poster = _drawn_clip(clip, monkeypatch)
    record = json.loads(lineage.poster_record(poster).read_text(encoding="utf-8"))
    assert record["operation"] == lineage.POSTER_OPERATION
    assert (record["path"], record["sha256"]) == (str(poster.resolve()), lineage.sha256_file(poster))
    assert record["sources"] == [{"path": str(clip.resolve()), "sha256": lineage.sha256_file(clip)}]
    assert not lineage.sidecar(poster).exists()   # not a lineage record: the photo checks never read a poster
    with graphics.poster_only():
        graphics._encode([Image.new("RGB", (64, 36))], tmp_path / "redrawn" / "graphic_scale.mp4", 1, 64, 36)
    assert (tmp_path / "redrawn" / "graphic_scale.jpg").is_file()
    assert not lineage.poster_record(tmp_path / "redrawn" / "graphic_scale.jpg").exists()


def test_a_plan_reading_discloses_the_diagrams_of_ours_it_may_show(tmp_path, monkeypatch):
    """Re-review of 2026-12-13: a deck not drawn yet read "4 photos, all complete (of the 15 it may show)" with no
    word on its diagram. The plan's posters that the run's records prove ours are read with its photos; one with no
    record of its drawing is left out (the slot decides on the picture it draws)."""
    from src.telegram_bot import _also_posted
    run_dir = _planned(tmp_path, {"vault.jpg": VAULT})
    generator = tmp_path / "generator.py"
    generator.write_text("# draws the graphic", encoding="utf-8")
    clip = run_dir / "graphics" / "graphic_scale.mp4"
    _drawn_clip(clip, monkeypatch)
    from src import lineage
    lineage.record_graphic(clip, generator, {"builder": "scale"})
    found = run_dir / "graphics" / "graphic_map.jpg"
    found.write_bytes(b"an image found under a graphic's name")
    (run_dir / "provenance.json").write_text(json.dumps({"assets": [
        {"path": str(clip.resolve()), "sha256": lineage.sha256_file(clip), "file": clip.name,
         "rights_status": "verified", "origin": "original_drawing", "license": None}]}), encoding="utf-8")
    assert carousel_text._plan_diagrams(run_dir) == [clip.with_suffix(".jpg")]
    seen = carousel_text.review(run_dir, PAYLOAD, [])
    assert seen["source"] == carousel_text.PLAN and seen["own"] == 1 and seen["photos"] == 1 and "held" not in seen
    (item,) = [i for i in _also_posted(*_posted(seen)) if "Carousel photo credits" in i]
    assert "· 1 diagram of ours it may show, drawn for this run" in item
    assert "1 of the pictures it may show is a diagram of ours" in "\n".join(review_panel.credit_pages(seen, 900))
    clip.with_suffix(".jpg").write_bytes(b"changed since it was drawn")
    assert "own" not in carousel_text.review(run_dir, PAYLOAD, [])


def test_a_missing_or_mismatching_lineage_is_held(tmp_path):
    from src import lineage
    # the picture changed after its lineage was written
    slides, _, picture = _deck_with_diagram(tmp_path / "a")
    picture.write_bytes(b"another picture")
    assert _held(slides)
    # the graphic it names changed, or has no lineage of its own, or was not drawn by our generator
    slides, run_dir, _ = _deck_with_diagram(tmp_path / "b")
    (run_dir / "graphics" / "graphic_scale.mp4").write_bytes(b"another animation")
    assert _held(slides)
    slides, run_dir, _ = _deck_with_diagram(tmp_path / "c")
    lineage.sidecar(run_dir / "graphics" / "graphic_scale.mp4").unlink()
    assert _held(slides)
    slides, run_dir, picture = _deck_with_diagram(tmp_path / "d")
    clip = run_dir / "graphics" / "graphic_scale.mp4"
    lineage.record_derived(clip, [tmp_path / "d" / "generator.py"], "upscale")
    lineage.record_derived(picture, [clip], "diagram_redraw", {"kind": "scale"})
    assert _held(slides)
    # a lineage that names a file outside this run's graphics
    slides, run_dir, picture = _deck_with_diagram(tmp_path / "e")
    lineage.record_derived(picture, [tmp_path / "e" / "generator.py"], "diagram_redraw", {"kind": "scale"})
    assert _held(slides)
    # the ledger does not hold the graphic
    slides, run_dir, _ = _deck_with_diagram(tmp_path / "g")
    (run_dir / "provenance.json").write_text(json.dumps({"assets": []}), encoding="utf-8")
    assert _held(slides)


def test_the_redraw_records_the_drawings_lineage_to_the_runs_graphic(tmp_path, monkeypatch):
    """multi_format.current_poster, the step that redraws a diagram for its slide: the drawing it saves carries its
    lineage to the graphic it redraws (before: no record at all), and a drawing kept without one is drawn again."""
    from PIL import Image

    from src import graphics, lineage, multi_format
    poster = tmp_path / "run" / "graphics" / "graphic_route.jpg"
    poster.parent.mkdir(parents=True)
    Image.new("RGB", (64, 36)).save(poster)
    poster.with_suffix(".mp4").write_bytes(b"the animation")
    calls = []

    def render_route(spec, out, width, height):
        calls.append(out)
        Path(out).parent.mkdir(parents=True, exist_ok=True)
        Image.new("RGB", (width, height), (9, 9, 9)).save(Path(out).with_suffix(".jpg"))
        return out
    monkeypatch.setattr(graphics, "render_route", render_route)
    monkeypatch.setattr(graphics, "poster_current", lambda p: Path(p).parent.parent.name == multi_format.REDRAWN_DIR)
    stage = tmp_path / "run" / "carousel_draw"
    drawn, why = multi_format.current_poster(stage, poster, {"route": {"stops": ["a", "b"]}})
    assert drawn and "redrawn" in why and len(calls) == 1
    record = json.loads(lineage.sidecar(drawn).read_text(encoding="utf-8"))
    assert record["operation"] == "diagram_redraw"
    assert [Path(s["path"]) for s in record["sources"]] == [poster.with_suffix(".mp4").resolve()]
    assert lineage.source_chain(drawn)                                    # checked against the files as they are
    assert multi_format.current_poster(stage, poster, {"route": {"stops": ["a", "b"]}})[1].endswith("(cached)")
    assert len(calls) == 1
    lineage.sidecar(drawn).unlink()                                       # kept from before the record existed
    multi_format.current_poster(stage, poster, {"route": {"stops": ["a", "b"]}})
    assert len(calls) == 2 and lineage.sidecar(drawn).is_file()
