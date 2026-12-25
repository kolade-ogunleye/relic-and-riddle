"""rc91: a short caption carries one credit line with the address of a public page of the episode, and that page the
complete credits (owner's decision, 2026-12-24). The caption is Facebook's 10 to 400 characters, the address included on
every platform; the page is read over HTTPS before the short line may be posted, and anything short of a live, complete
page posts the full credits as before. With no page set up nothing changes. The independent review's findings F1 to F9
are kept here as tests."""
import json
import re
import shutil
import subprocess
from pathlib import Path

import pytest
from PIL import Image

from src import config, publishable, publisher
from src.credits import CAPTION_MAX, add_provenance_attributions, required_credits
from tests import test_qf43_publishable_card as qf43
from tests.test_qf43_publishable_card import _carousel_coordinator, _send
from tests.test_r5_approved_copy_posts import _approve

BASE = "https://credits.example.org"
BY, SA = "https://creativecommons.org/licenses/by/", "https://creativecommons.org/licenses/by-sa/"


def photo(n, artist, licence="CC BY 4.0", url=BY + "4.0/", **more):
    return {"path": f"scene_{n}.mp4", "file": f"{n:02d}_commons.jpg", "title": f"File:Stair & door {n}.jpg",
            "artist": artist, "license": licence, "license_url": url,
            "attribution_required": licence.startswith("CC BY"), "rights_status": "verified",
            "source_url": f"https://commons.wikimedia.org/wiki/File:Stair_{n}.jpg", **more}


PHOTOS = [photo(1, "Ann Lee", "CC BY 2.0", BY + "2.0/"), photo(2, "Sam Roe"),
          photo(3, "Kim Oh", "CC BY-SA 3.0", SA + "3.0/"), photo(4, "Old Museum", "CC0", "")]
TRACK = {"title": "Slow Stone", "creator": "T. Ypes", "license": "by", "license_version": "4.0",
         "source_url": "https://freesound.org/s/1", "license_url": BY + "4.0/"}
CAPTION = ("A city carved into one hill 🏛️\n\nIts builders left no name on any wall. The lowest room lies 85 meters "
           "down, past eight doors of rolling stone. Air still reaches it through shafts cut from the surface. Would "
           "you go down?\n\n#StoneCity #AncientMysteries #Archaeology")
DECK = "Swipe through the rooms.\n\nEach door weighed half a ton. Which room would you open?\n\n#StoneCity #Archaeology"
PAYLOAD = {"topic_id": "stone_city", "title": "The City Inside the Hill", "caption": CAPTION, "carousel_caption": DECK,
           "first_comment": "Which level would you explore first?",
           "hashtags": ["#StoneCity", "#AncientMysteries", "#Archaeology"]}


@pytest.fixture
def page_on(monkeypatch, tmp_path):
    for name, value in {"CREDITS_PAGE_BASE_URL": BASE, "CREDITS_PAGE_CHANNEL_SLUG": "st",
                        "CREDITS_PAGE_CHANNEL_NAME": "Stone & Co", "CREDITS_CONTACT": "https://example.org/contact",
                        "CREDITS_PAGE_GIT_REMOTE": "", "CREDITS_SITE_DIR": tmp_path / "host" / "credits-site"}.items():
        monkeypatch.setattr(config, name, value, raising=False)
    from src import credits_page
    credits_page._CACHE.clear()
    return credits_page


@pytest.fixture
def web(page_on, monkeypatch):
    """The internet: {address: the page's HTML, or an HTTP status}. What is not in it answers 404."""
    pages = {}

    def fetch(address):
        found = pages.get(address, 404)
        if isinstance(found, int):
            raise page_on.PageProblem(f"the credits page answered HTTP {found}")
        return found
    monkeypatch.setattr(page_on, "_fetch", fetch)
    return pages


def _serve(web, credits_page):
    """Puts the site's files on the web as they are now."""
    credits_page._CACHE.clear()
    for file in credits_page.section_dir().glob("*/index.html"):
        web[credits_page.address_of(file.parent.name)] = file.read_text(encoding="utf-8")


def _ledger(run_dir, photos=PHOTOS, tracks=()):
    data = {"generated_at": "2026-12-24T10:00:00+00:00", "assets": list(photos)}
    if tracks:
        data["ambient_bed"] = {"path": str(run_dir / "bed.wav")}
        (run_dir / "bed.wav.rights.json").write_text(json.dumps({"sources": list(tracks)}), encoding="utf-8")
    (run_dir / "provenance.json").write_text(json.dumps(data), encoding="utf-8")
    return data


@pytest.fixture
def stone(tmp_path, monkeypatch):
    """QF-43's run, with a ledger of four photos and the full credits in its copy, as a render writes them."""
    monkeypatch.setattr(config, "YOUTUBE_SHORTS", True)
    db, run_dir = qf43.review.__wrapped__(tmp_path)
    _ledger(run_dir)
    payload = add_provenance_attributions(dict(PAYLOAD), run_dir / "provenance.json")
    db.update_run("run_stone", "pending_approval", script_payload=payload)
    from src.telegram_state import put, review_fingerprint
    put(db, "review-media", "run_stone", review_fingerprint(db, "run_stone"))
    return db, run_dir, payload


def _envelope(db, run_dir, payload):
    video = run_dir / "master.mp4"
    return publisher.MetaPublisher(db=db, publishers=[]).build_envelope("run_stone", video, video, video, payload)


def _publish(credits_page, db):
    return credits_page.publish_pages([credits_page.update_for(db, db.get_run("run_stone"))])


# ------------------------------------------------------------------------------------------------ the caption
def _credit(photos=PHOTOS, tracks=(), tmp_path=None):
    from src.short_caption import credit_of
    data = {"assets": list(photos)}
    required = required_credits(data)
    from src.music import credit_line
    required += [{"kind": "music", "line": credit_line(t), "record": t} for t in tracks]
    return credit_of(required)


def _fit(caption, credit, tags=PAYLOAD["hashtags"], title="The City Inside the Hill"):
    from src.short_caption import fit, reel_texts
    return fit(caption, tags, credit, "credits.example.org/st/stone-city", reel_texts(title))


def test_the_line_names_the_photographers_the_licences_and_the_page():
    line = _credit().line(None, "credits.example.org/st/stone-city")
    assert line == ("📷 Ann Lee, Kim Oh, Sam Roe (CC BY / BY-SA, cropped; picture edit BY-SA 4.0). Credits: "
                    "credits.example.org/st/stone-city")
    assert "Old Museum" not in line                                                 # CC0: on the page only
    assert _credit([PHOTOS[3]]).line(None, "x") == ""                               # nothing asks for a line
    assert _credit([PHOTOS[3]], [TRACK]).line(None, "x/y") == (
        "🎵 T. Ypes (CC BY, edited). Credits: x/y")


def test_only_names_on_4_0_ever_give_way_and_they_are_counted():
    credit = _credit([*PHOTOS, photo(5, "Lena Hart")])
    assert credit.line(0) == "📷 Ann Lee, Kim Oh and 2 more (CC BY / BY-SA, cropped; picture edit BY-SA 4.0)"
    assert credit.line(1) == "📷 Ann Lee, Kim Oh, Sam Roe and 1 more (CC BY / BY-SA, cropped; picture edit BY-SA 4.0)"
    unnamed = _credit([photo(1, "Unknown", "CC BY 3.0", BY + "3.0/")])
    assert "names no author" in unnamed.problem or "author" in unnamed.problem      # no line without the name


def test_a_caption_fits_facebooks_400_characters_with_the_address_on_every_platform():
    from src.short_caption import count
    fitted = _fit(CAPTION, _credit())
    text = fitted.texts["reel.facebook_caption"]
    assert not fitted.over and 10 <= count(text) <= 400, count(text)
    assert all(count(t) <= 480 for t in fitted.texts.values())
    line = _credit().line(fitted.extra, PAGE)
    assert line.endswith(f". Credits: {PAGE}") and all(t.endswith("\n\n" + line) for t in fitted.texts.values())
    # text, hashtags, credit line: one blank line between them, the hook first, whole sentences only
    said, tags, _ = fitted.texts["reel.caption"].split("\n\n")
    assert said.split("\n")[0] == "A city carved into one hill 🏛️" and re.fullmatch(r"(#\w+ ?){1,3}", tags)
    assert said.endswith("Would you go down?")
    from src.short_caption import sentences
    whole = " ".join(CAPTION.split())
    assert all(s in whole for part in said.split("\n") for s in sentences(part))
    assert len({" ".join(t.split()) for t in fitted.texts.values()}) == len(fitted.texts)   # no two alike


def _said(text):
    """The caption text of a post, before its hashtags."""
    return text.split("\n\n")[0]


@pytest.mark.parametrize("caption", [CAPTION, "A city carved into one hill 🏛️\n\nWould you go down?\n\n#StoneCity"])
@pytest.mark.parametrize("photos", [PHOTOS, PHOTOS[3:]])
def test_facebook_reads_as_instagram_does_with_the_question_last_and_no_title_line(caption, photos):
    """The Damascus steel sample closed its Facebook text with the title, and a question stood before a statement."""
    from src.short_caption import carousel_texts, fit
    title = "The City Inside the Hill"
    texts = _fit(caption, _credit(photos), title=title).texts
    fb, ig = texts["reel.facebook_caption"], texts["reel.caption"]
    assert _said(fb) == _said(ig) and _said(fb).startswith("A city carved into one hill 🏛️\n") and fb != ig
    assert _said(fb).endswith("Would you go down?")
    assert title not in [line.strip() for t in texts.values() for line in t.split("\n")]
    assert title not in fb and re.fullmatch(r"(#\w+ ?){1,3}", fb.split("\n\n")[1])
    deck = fit(DECK, PAYLOAD["hashtags"], _credit(photos), "x.example/y", carousel_texts).texts
    assert _said(deck["carousel.facebook"]).endswith("Which room would you open?")
    assert deck["carousel.facebook"] != deck["carousel.instagram"]


def test_the_full_captions_keep_facebooks_own_order():
    from src.platform_copy import FACEBOOK, platform_captions
    assert platform_captions(CAPTION, "T")[FACEBOOK].split("\n\n")[1] == "Would you go down?"


def test_the_length_is_the_larger_of_code_points_and_utf16_units():
    from src.short_caption import count
    assert count("🏛️") == 3 and count("abc") == 3 and count("🔥" * 200) == 400
    body = "A line. " + "🔥" * 170 + " Would you go?\n\n#StoneCity"
    assert max(_fit(body, _credit()).lengths().values()) > 400


def test_what_gives_way_goes_in_order_and_never_in_the_middle():
    """The names on 4.0 but one, then the hashtags, then the second sentence, then that name, then the sentence. The
    names on 2.0 to 3.0 never."""
    from src.short_caption import count
    seen = []
    for size in range(0, 260, 4):
        sentence = ("It is " + "very " * 60)[:size].rstrip() + " old. " if size > 8 else ""
        fitted = _fit(f"Hook here.\n\nThe first sentence stands. {sentence}Would you go?\n\n#A", _credit(SIX))
        text = fitted.texts["reel.facebook_caption"]
        assert count(text) <= 400 and "Would you go?" in text
        seen.append((fitted.extra, len(fitted.hashtags), " old." in text or not sentence))
    assert seen[0] == (6, 3, True)
    names = [s[0] for s in seen if s[1] == 3 and s[2]]
    assert names == sorted(names, reverse=True) and names[-1] == 1                    # first the names, but one
    assert (1, 2, True) in seen                                                       # then a hashtag
    assert seen.index((1, 2, True)) > seen.index((1, 3, True)) and not seen[-1][2]    # then the second sentence


PAGE = "credits.example.org/st/stone-city"
SIX = [photo(n, f"Photographer Number {n:02d}", url=BY + "4.0/") for n in range(5, 11)]
TIGHT = ("Ancient skull surgery was far more sophisticated than we imagine. 🌿\n\nAcross Peru, trepanations appear to "
         "have been most common in regions where weapons capable of producing skull fractures were utilized. Would "
         "you have trusted a healer with a stone blade? 🏺\n\n#StoneCity #AncientMysteries #Archaeology")


@pytest.mark.parametrize("photos, needed", [(SIX, []), ([*PHOTOS, *SIX], ["Ann Lee", "Kim Oh"])])
def test_a_tight_caption_keeps_the_sentence_and_the_names_that_must_stand(photos, needed):
    """The trepanation sample: Facebook's whole credit rested on the first comment."""
    from src.short_caption import count
    credit = _credit(photos)
    people = [name for name, _ in credit.people]
    text = _fit(TIGHT, credit).texts["reel.facebook_caption"]
    assert count(text) <= 400 and "Across Peru" in text and text.endswith(f". Credits: {PAGE}")
    assert not all(name in text for name in people) and all(name in text for name in needed)
    easy = _fit("Hook.\n\nWould you go?", credit).texts["reel.facebook_caption"]
    assert all(name in easy for name in people) and easy.endswith(f". Credits: {PAGE}")


def test_the_last_name_goes_before_the_sentence_and_hook_plus_question_comes_last():
    credit = _credit(SIX)
    assert credit.line(0, PAGE) == f"📷 6 photographers (CC BY, cropped). Credits: {PAGE}"
    seen = []
    for n in range(30):   # a sentence that grows
        text = _fit(TIGHT.replace("were utilized", "were utilized" + " too" * n), credit).texts["reel.facebook_caption"]
        seen.append(("Across Peru" in text, "📷 6 photographers (" in text))
        assert _said(text).endswith("stone blade? 🏺")
    assert list(dict.fromkeys(seen)) == [(True, False), (True, True), (False, False)]


GUMBAZ = {"id": "g", "title": "The Whispering Gallery of Gol Gumbaz", "location": {"name": "Bijapur"}}


@pytest.mark.parametrize("topic, says, lead", [
    (GUMBAZ, "Sound glides along the curve of this ancient whispering gallery.", "Gol Gumbaz"),
    (GUMBAZ, "At Gol Gumbaz, sound glides along the curve.", ""),
    ({"title": "Borobudur"}, "The world's largest Buddhist temple guards a mystery.", "Borobudur"),
    ({"title": "The Unfinished Obelisk of Aswan"}, "Cracks stopped the largest monument.",
     "Unfinished Obelisk of Aswan"),
    ({"title": "The Mystery of Roman Self-Healing Concrete"}, "Modern concrete crumbles, a Roman harbor stands.", ""),
    ({"title": "The Wieliczka Underground Salt Cathedral", "location": {"name": "Wieliczka"}}, "A sanctuary in Poland.",
     "Wieliczka"),
    ({"title": "Ancient Skull Surgery (Trepanation)"}, "Ancient skull surgery was sophisticated.", ""),
    ({"title": "The Toxic Rivers of China's First Emperor"}, "China's first unifier was buried here.",
     "China's First Emperor"),
    (None, "A hook.", "")])
def test_the_words_of_every_text_name_the_subject(topic, says, lead):
    """Five of the 20 samples named their subject only in a hashtag."""
    from src.short_caption import fit, reel_texts, subject_of
    texts = fit(f"{says}\n\nWould you go?\n\n#GolGumbaz #A", ["#GolGumbaz", "#A"], _credit(), PAGE,
                reel_texts("A Title of Its Own", True), subject=subject_of(topic)).texts
    for label, text in texts.items():
        assert lead in _said(text), label
    assert _said(texts["reel.facebook_caption"]).startswith(f"{lead}: {says}" if lead else says)


@pytest.mark.parametrize("subject, title, short", [
    ("The Disappearance of the Amber Room", "The 6-Ton Amber Room That Vanished",
     "The 6-Ton Amber Room That Vanished: Gilded"),
    ("The Unfinished Obelisk of Aswan", "Why Aswan Kept Its Giant", "Why Aswan Kept Its Giant: Gilded"),
    ("The Disappearance of the Amber Room", "The Palace Riddle", "Amber Room. The Palace Riddle: Gilded")])
def test_the_subjects_name_opens_with_a_capital_and_stands_once(subject, title, short):
    """Review 2, R2: "the Amber Room. The 6-Ton Amber Room ..." in 3 of 89 real runs."""
    from src.short_caption import fit, reel_texts, subject_of
    topic = subject_of({"title": subject})
    assert topic.name in ("Amber Room", "Unfinished Obelisk of Aswan")
    texts = fit("Gilded panels lined the walls.\n\nWould you go?\n\n#A #B", ["#A", "#B"], _credit(), PAGE,
                reel_texts(title), subject=topic).texts
    assert texts["reel.caption"].startswith(f"{topic.name}: Gilded")
    assert texts["short.description"].startswith(short) and texts["short.description"].count(topic.name) <= 1


def test_photos_whose_records_name_no_one_are_counted_as_photos_with_the_address_everywhere():
    """The trepanation run itself: six photos on 4.0, each with the artist "Unknown"."""
    credit = _credit([photo(n, "Unknown") for n in range(1, 7)])
    fitted = _fit(TIGHT, credit)
    assert not fitted.over
    for text in fitted.texts.values():
        assert text.endswith(f"📷 6 photos (CC BY, cropped). Credits: {PAGE}")


@pytest.mark.parametrize("name", ["Reel caption (Instagram)", "Facebook Reel text", "YouTube Short description",
                                  "TikTok caption"])
@pytest.mark.parametrize("photos", [SIX, [*PHOTOS, *SIX]])
def test_the_gate_refuses_a_line_without_the_address_or_with_a_name_taken_out(page_on, tmp_path, name, photos):
    """Whatever built the text, and whoever it names."""
    from src.credits import credit_reach_problems
    from src.short_caption import OnPage, credit_of
    required = required_credits(_ledger(tmp_path, photos))
    credit, address = credit_of(required), "https://" + PAGE
    whole = page_on.page_html({"title": "S", "versions": [page_on.record_of("run_a", tmp_path)]})
    page = page_on.Page.read(address, whole, "run_a")

    def held(line):
        return credit_reach_problems({name: f"Hook.\n\n{line}"}, required, on_page=OnPage(page, credit, address))
    for extra in range(credit.optional + 1):
        assert held(credit.line(extra)), extra
        assert held(credit.line(extra, PAGE)) == []
    assert held(credit.line(None, PAGE).replace("Photographer Number 07, ", ""))


def test_a_name_taken_out_in_edit_text_comes_back(page_on, stone):
    """Edit text: the line sent back without a name is dropped, and written again from the ledger's credits."""
    from src.credits import keep_attribution, without_short_lines
    db, run_dir, payload = stone
    for line in ("📷 Ann Lee, Sam Roe (CC BY / BY-SA, cropped; picture edit BY-SA 4.0)", "📷 Ann Lee (CC BY)",
                 f"📷 Ann Lee. Credits: {PAGE}"):
        edited = keep_attribution(payload["caption"], without_short_lines(f"New hook.\n\nWould you go?\n\n{line}"))
        assert line not in edited
        posted = publishable.card_record({**payload, "caption": edited}, db, run_dir=run_dir, topic_id="stone_city",
                                         run_id="run_stone")
        for label in ("reel.facebook_caption", "reel.caption", "short.description"):
            assert all(n in posted["short_copy"]["copy"][label] for n in ("Ann Lee", "Sam Roe", "Kim Oh")), label


def test_an_approved_facebook_text_that_names_not_everyone_is_never_posted_without_the_address(stone, web, page_on,
                                                                                               monkeypatch):
    db, run_dir, payload, record = _approved(stone, monkeypatch)
    _publish(page_on, db)
    _serve(web, page_on)
    copy = dict(record["short_copy"]["copy"])
    copy["reel.facebook_caption"] = copy["reel.facebook_caption"].replace(f". Credits: {PAGE}", "")
    assert copy != record["short_copy"]["copy"]
    publishable.save_record(db, "run_stone", {**record, "short_copy": {**record["short_copy"], "copy": copy}})
    env = _envelope(db, run_dir, payload)
    assert env["credits"]["form"] == "full"


def test_the_names_that_fit_are_the_shortest_in_the_order_of_the_photos():
    credit = _credit([photo(1, "Someone With A Very Long Name From Far Away"), photo(2, "Zoe"), photo(3, "Al")])
    assert credit.line(2).startswith("📷 Zoe, Al and 1 more (") and credit.line(1).startswith("📷 Al and 2 more (")


def test_the_required_names_win_over_the_limit_and_are_said_to():
    old = [photo(n, f"Photographer Number {n:02d} of the Valley", "CC BY 3.0", BY + "3.0/") for n in range(5, 18)]
    fitted = _fit(CAPTION, _credit(old))
    assert "reel.facebook_caption" in fitted.over
    assert all(f"Number {n:02d}" in fitted.texts["reel.facebook_caption"] for n in range(5, 18))


def test_a_sentence_that_limits_the_one_before_it_is_never_left_out_alone():
    from src.short_caption import body_of
    body = body_of("The city held 20,000 people 🏛️\n\nThey stayed for months. However, that figure is disputed. Air "
                   "came through shafts. Would you go down?")
    assert body.middle == ["They stayed for months.", "However, that figure is disputed.", "Air came through shafts."]
    assert [k for k in range(4) if body.may_keep(k)] == [0, 2, 3]
    assert body.choices() == ([(0, 1), (2,)], [()])                                   # the last one stands alone


@pytest.mark.parametrize("text, parts", [
    ("Dr. J. R. Smith dug at St. Petersburg in 1901. He found it.", 2),
    ("It is 280 ft. deep by one count. Nobody agrees.", 2),
    ("The king (c. 1200) built it! 🔥 Then he left…", 2),
    ("It dates to 300 B.C. The rest is later.", 1)])
def test_a_sentence_is_never_split_in_two(text, parts):
    from src.short_caption import sentences
    assert len(sentences(text)) == parts and " ".join(sentences(text)) == text


# ------------------------------------------------------------------------------------------------ the page
def test_a_page_holds_each_credit_whole_and_reads_back(page_on, tmp_path):
    odd = photo(5, 'This photo was taken by Wolf Moroder. Please mention me <b>&amp; tell me</b> at wolf@example.com.',
                "CC BY 3.0", BY + "3.0/")
    data = _ledger(tmp_path, [*PHOTOS, odd], [TRACK])
    version = page_on.record_of("run_a", tmp_path)
    text = page_on.page_html({"title": "Stone <City>", "versions": [version]})
    page = page_on.Page.read("a", text, "run_a")
    required = required_credits(data, tmp_path)
    assert {i["kind"] for i in required} == {"share_alike", "image", "adapted", "music"} and not page.missing(required)
    assert "Old Museum" in text and "CC0" in text                                   # public domain and CC0 stand here
    assert "This photo was taken by Wolf Moroder" in text and "wolf@example.com" not in text   # notice, no address
    assert "Stone &lt;City&gt;" in text and "<script" not in text and "http-equiv=\"refresh\"" not in text
    assert not re.search(r'(?:src|@import|url\()\s*=?\s*["\'(]?https?:', text)       # nothing loaded from elsewhere
    assert 'name="viewport"' in text and "How to ask for a correction" in text and "https://example.org/contact" in text
    assert "run_a" not in text
    first = re.sub(r"<[^>]+>", "", text.split("<main>")[1]).strip().split("\n")[0]
    assert first == "Stone &amp; Co: Stone &lt;City&gt;"                             # whose page it is, before all else


def test_the_contact_is_printed_exactly_as_configured_and_never_replaced(page_on, monkeypatch):
    monkeypatch.setattr(config, "BRAND_CONTACT", "brand@example.invalid")
    monkeypatch.setattr(config, "COMMONS_CONTACT", "commons@example.invalid")
    episode = {"title": "S", "versions": []}
    monkeypatch.setattr(config, "CREDITS_CONTACT", "Made.Up+credits&co@example.invalid")
    for text in (page_on.page_html(episode), page_on.index_html([])):
        assert ('<a href="mailto:Made.Up%2Bcredits%26co@example.invalid">Made.Up+credits&amp;co@example.invalid</a>'
                in text)
    monkeypatch.setattr(config, "CREDITS_CONTACT", "")                                # none: no line, no other address
    assert page_on.enabled()
    for text in (page_on.page_html(episode), page_on.index_html([])):
        assert "correction" not in text and "mailto:" not in text and "example.invalid" not in text


@pytest.mark.parametrize("wrong", [
    lambda t: t.replace("Ann Lee", "Ann Leigh"),                                   # another author
    lambda t: t.replace("File:Stair_1.jpg", "File:Stair_9.jpg"),                    # another source
    lambda t: t.replace(">CC BY 2.0<", ">CC BY 4.0<"),                               # another version of the licence
    lambda t: t.replace(BY + "2.0/", BY + "4.0/"),                                   # another licence link
    lambda t: t.replace("Stair &amp; door 1.jpg", "Stair"),                         # another title
    lambda t: re.sub(r"<div><dt>Changes</dt>.*?</div>\n", "", t),                    # what was changed is not said
    lambda t: t.replace(SA + "4.0/", "https://example.org/"),                         # no share-alike licence
    lambda t: t.replace("Slow Stone", "Fast Stone"),                                 # another track
    lambda t: re.sub(r'<section id="v', '<section id="w', t)])                       # another version of the episode
def test_a_page_wrong_in_any_part_does_not_carry_the_credits(page_on, tmp_path, wrong):
    data = _ledger(tmp_path, PHOTOS, [TRACK])
    text = page_on.page_html({"title": "S", "versions": [page_on.record_of("run_a", tmp_path)]})
    assert wrong(text) != text
    assert page_on.Page.read("a", wrong(text), "run_a").missing(required_credits(data, tmp_path))


def test_an_incomplete_credit_makes_no_page(page_on, tmp_path):
    _ledger(tmp_path, [photo(1, "Ann Lee", source_url="")])
    with pytest.raises(page_on.PageProblem, match="lacks its source link"):
        page_on.record_of("run_a", tmp_path)


def test_slugs_are_short_stable_and_never_shared(page_on, tmp_path):
    section = page_on.section_dir()
    version = {"id": "v1", "date": "2026-12-24", "photos": [], "music": [], "share_alike": False}
    long = "ancient_persian_yakhchals_of_the_desert"
    first = page_on.update(section, long, "Yakhchals", version)
    other = page_on.update(section, long + "_two", "Another", version)
    assert first != other and all(re.fullmatch(r"ancient-persian-[0-9a-f]{4}", s) for s in (first, other))
    assert len(first) <= page_on.SLUG_MAX
    assert page_on.slug_for(long) == first and page_on.slug_for(long + "_two") == other
    for fits in ("stone_city", "unfinished_obelisk_aswan"):   # up to 24 characters: itself, no digest
        assert page_on.slug_for(fits) == fits.replace("_", "-")
    (section / "monte-alban").mkdir()                                                 # a folder that is not a page
    assert page_on.slug_for("monte_alban") == "monte-alban-2"
    assert page_on.address_of("monte-alban") == BASE + "/st/monte-alban"


def test_another_version_joins_the_page_and_a_posted_one_stays(page_on, stone):
    db, run_dir, _ = stone
    db.create_run("run_two", "stone_city")
    shutil.copytree(run_dir, run_dir.parent / "run_two")
    db.update_run("run_two", "approved", master_video_path=run_dir.parent / "run_two" / "master.mp4")
    slug, = _publish(page_on, db)
    text = page_on.section_dir() / slug / "index.html"
    page_on.publish_pages([page_on.update_for(db, db.get_run("run_two"))])
    assert page_on.version_id("run_stone") not in text.read_text(encoding="utf-8")    # never posted: taken off
    db.record_publication("stone_city", "run_stone", "upload-post", "published", {})
    _publish(page_on, db)
    page_on.publish_pages([page_on.update_for(db, db.get_run("run_two"))])
    shown = text.read_text(encoding="utf-8")
    assert page_on.version_id("run_stone") in shown and page_on.version_id("run_two") in shown


# ------------------------------------------------------------------------------------------------ the push
def _git(*args, cwd=None):
    return subprocess.run(["git", *args], cwd=cwd, check=True, capture_output=True, text=True, encoding="utf-8").stdout


@pytest.fixture
def remote(tmp_path, page_on, monkeypatch):
    """The shared site: a bare repository whose publishing branch holds another channel and the root index."""
    bare, seed = tmp_path / "site.git", tmp_path / "seed"
    _git("init", "--quiet", "--bare", str(bare))
    _git("init", "--quiet", "-b", "pages", str(seed))
    (seed / "other-channel").mkdir()
    (seed / "index.html").write_text("root, kept by hand", encoding="utf-8")
    (seed / "other-channel" / "index.html").write_text("theirs", encoding="utf-8")
    _commit(seed, "seed")
    _git("push", "--quiet", str(bare), "pages", cwd=seed)
    monkeypatch.setattr(config, "CREDITS_PAGE_GIT_REMOTE", bare.as_posix())
    monkeypatch.setattr(page_on.time, "sleep", lambda s: None)
    return bare, seed


def _commit(tree, message):
    _git("add", "--all", cwd=tree)
    _git("-c", "user.name=t", "-c", "user.email=t@example.invalid", "commit", "--quiet", "-m", message, cwd=tree)


def _on(bare, path):
    return _git("--git-dir", str(bare), "show", f"pages:{path}")


def test_a_push_touches_this_channels_section_only_under_a_neutral_name(remote, page_on, stone):
    bare, _ = remote
    slug, = _publish(page_on, stone[0])
    assert slug == "stone-city"
    changed = _git("--git-dir", str(bare), "show", "--name-only", "--format=%an <%ae>|%cn <%ce>", "pages").split()
    assert all(p.startswith("st/") for p in changed if "/" in p and "|" not in p)
    who = _git("--git-dir", str(bare), "log", "-1", "--format=%an %ae %cn %ce", "pages").strip()
    assert who == " ".join([config.CREDITS_PAGE_COMMIT_NAME, config.CREDITS_PAGE_COMMIT_EMAIL] * 2)
    assert _on(bare, "index.html") == "root, kept by hand" and _on(bare, "other-channel/index.html") == "theirs"
    before = _git("--git-dir", str(bare), "rev-parse", "pages")
    _publish(page_on, stone[0])                                                       # nothing new: no commit
    assert _git("--git-dir", str(bare), "rev-parse", "pages") == before


def test_a_push_another_channel_overtook_is_made_again_never_forced(remote, page_on, stone, monkeypatch):
    bare, seed = remote
    git, overtaken = page_on._git, []

    def racing(site, *args):
        if args[0] == "push" and not overtaken:
            overtaken.append(True)
            (seed / "other-channel" / "new.html").write_text("theirs, just now", encoding="utf-8")
            _commit(seed, "theirs")
            _git("push", "--quiet", str(bare), "pages", cwd=seed)
        assert "--force" not in args or args[0] == "checkout"
        return git(site, *args)
    monkeypatch.setattr(page_on, "_git", racing)
    _publish(page_on, stone[0])
    assert overtaken and _on(bare, "other-channel/new.html") == "theirs, just now"     # theirs is kept
    assert "Ann Lee" in _on(bare, "st/stone-city/index.html")


def test_no_key_path_in_what_a_failed_push_says(page_on, stone, monkeypatch, tmp_path):
    monkeypatch.setattr(config, "CREDITS_PAGE_GIT_REMOTE", (tmp_path / "nowhere.git").as_posix())
    monkeypatch.setattr(config, "CREDITS_PAGE_DEPLOY_KEY", str(tmp_path / "secret_key"))
    monkeypatch.setattr(page_on.time, "sleep", lambda s: None)
    with pytest.raises(page_on.PageProblem) as said:
        _publish(page_on, stone[0])
    assert "secret_key" not in str(said.value)


# ------------------------------------------------------------------------------------------------ the live check
class _Answer:
    def __init__(self, status=200, body=b"", location=""):
        self.status_code, self._body = status, body
        self.headers, self.is_redirect = {"Location": location}, bool(location)

    def iter_content(self, size):
        yield self._body

    def close(self):
        pass


def test_the_page_is_read_over_https_on_its_own_host(page_on, monkeypatch):
    asked, answers = [], {}

    def get(url, **kw):
        asked.append(url)
        return answers[url]
    monkeypatch.setattr(page_on.requests, "get", get)
    address = BASE + "/st/stone-city"
    answers.update({address: _Answer(301, location=address + "/"), address + "/": _Answer(body="é".encode())})
    assert page_on._fetch(address) == "é" and asked == [address, address + "/"]
    for bad in ("http://credits.example.org/x/", "https://elsewhere.example/x/"):
        answers[address] = _Answer(301, location=bad)
        with pytest.raises(page_on.PageProblem, match="not https on its own host"):
            page_on._fetch(address)
        assert bad not in asked
    answers[address] = _Answer(404)
    with pytest.raises(page_on.PageProblem, match="HTTP 404"):
        page_on._fetch(address)


# ------------------------------------------------------------------------------------------------ the post
def _approved(stone, monkeypatch):
    db, run_dir, payload = stone
    _send(db, monkeypatch, payload)
    _approve(db)
    return db, run_dir, payload, publishable.load_record(db, "run_stone")


def test_an_approved_post_goes_out_short_only_while_its_page_is_live_and_complete(stone, web, page_on, monkeypatch):
    db, run_dir, payload, record = _approved(stone, monkeypatch)
    full, short = record["copy"], record["short_copy"]["copy"]
    assert "📷 Ann Lee | " in full["reel.caption"] and "Ann Lee | " not in short["reel.caption"]

    def sent():
        page_on._CACHE.clear()
        env = _envelope(db, run_dir, payload)
        return publisher.reel_fields(env["metadata"]), env
    fields, env = sent()                                                              # no page yet
    assert fields["caption"] == full["reel.caption"] and env["credits"]["form"] == "full"
    assert "HTTP 404" in env["credits"]["why"]
    _publish(page_on, db)
    _serve(web, page_on)
    fields, env = sent()
    assert fields["caption"] == short["reel.caption"] and fields["facebook_caption"] == short["reel.facebook_caption"]
    assert publisher.youtube_short_fields(env["metadata"])["description"] == short["short.description"]
    assert fields["first_comment"] == PAYLOAD["first_comment"]
    assert env["credits"]["form"] == "short" and env["metadata"]["caption"] == short["reel.caption"]
    json.dumps(env)
    address = BASE + "/st/stone-city"
    web[address] = web[address].replace("Kim Oh", "Kim")                              # the live page loses a credit
    fields, env = sent()
    assert fields["caption"] == full["reel.caption"] and "does not hold" in env["credits"]["why"]
    monkeypatch.setattr(config, "CREDITS_PAGE_BASE_URL", "")                          # switched off after approval
    assert sent()[0]["caption"] == full["reel.caption"]


def test_the_request_has_the_short_captions_and_no_comment_of_the_credits(stone, web, page_on, monkeypatch):
    db, run_dir, payload, _ = _approved(stone, monkeypatch)
    up, asked = publisher.UploadPostPublisher(api_key="k", user="u"), []

    def offline(url, **kw):
        asked.append(dict(kw["data"]))
        raise publisher.requests.ConnectionError("offline")
    monkeypatch.setattr(publisher.requests, "post", offline)
    for live in (False, True):
        if live:
            _publish(page_on, db)
            _serve(web, page_on)
        with pytest.raises(publisher.PublishFailed):
            up.publish(_envelope(db, run_dir, payload))
        assert "facebook_first_comment" not in asked[-1] and asked[-1]["first_comment"] == PAYLOAD["first_comment"]
        assert asked[-1]["facebook_description"].endswith(f". Credits: {PAGE}") is live


@pytest.mark.parametrize("harm", ["Ann Lee", "Credits: ", " / BY-SA", PAGE])
def test_a_short_line_wrong_in_any_part_is_never_posted(stone, web, page_on, monkeypatch, harm):
    db, run_dir, payload, record = _approved(stone, monkeypatch)
    _publish(page_on, db)
    _serve(web, page_on)
    copy = dict(record["short_copy"]["copy"])
    copy["reel.caption"] = copy["reel.caption"].replace(harm, "")
    publishable.save_record(db, "run_stone", {**record, "short_copy": {**record["short_copy"], "copy": copy}})
    env = _envelope(db, run_dir, payload)
    assert env["credits"]["form"] == "full" and publisher.reel_fields(env["metadata"])["caption"] == record["copy"][
        "reel.caption"]


def test_the_gate_reads_the_page_and_not_the_line_alone(stone, page_on, tmp_path):
    """credits.credit_reach_problems: a perfect line whose page lacks a credit does not carry it."""
    from src.credits import credit_reach_problems
    from src.short_caption import OnPage, credit_of
    data = json.loads((stone[1] / "provenance.json").read_text(encoding="utf-8"))
    required = required_credits(data)
    credit, address = credit_of(required), BASE + "/st/stone-city"
    text = "Hook.\n\n" + credit.line(None, page_on.printed(address))
    whole = page_on.page_html({"title": "S", "versions": [page_on.record_of("run_stone", stone[1])]})
    good = OnPage(page_on.Page.read(address, whole, "run_stone"), credit, address)
    assert credit_reach_problems({"Reel": text}, required, {"Reel": CAPTION_MAX}, on_page=good) == []
    assert credit_reach_problems({"Reel": text}, required, {"Reel": CAPTION_MAX})      # the line alone: held
    poor = OnPage(page_on.Page.read(address, whole.replace("Sam Roe", "Sam"), "run_stone"), credit, address)
    assert credit_reach_problems({"Reel": text}, required, {"Reel": CAPTION_MAX}, on_page=poor)
    assert credit_reach_problems({"Reel": "Hook."}, required, {"Reel": CAPTION_MAX}, on_page=good)   # no line


def test_a_card_from_an_earlier_release_posts_exactly_as_approved(stone, web, page_on, monkeypatch):
    """rc89 and rc90 wrote no short captions: their approved posts are untouched with the page on and live."""
    db, run_dir, payload = stone
    monkeypatch.setattr(config, "CREDITS_PAGE_BASE_URL", "")
    _send(db, monkeypatch, payload)
    approved = _approve(db)
    record = publishable.load_record(db, "run_stone")
    assert "short_copy" not in record
    off = _envelope(db, run_dir, payload)
    monkeypatch.setattr(config, "CREDITS_PAGE_BASE_URL", BASE)
    _publish(page_on, db)
    _serve(web, page_on)
    on = _envelope(db, run_dir, payload)
    assert {**on, "created_at": ""} == {**off, "created_at": ""} and "credits" not in on
    assert on["metadata"]["approved_copy"] == approved


def test_with_no_page_set_up_the_prompts_the_card_and_the_report_are_as_before(stone, monkeypatch):
    from src import script_engine
    assert not config.CREDITS_PAGE_BASE_URL                                           # off by default
    for template in (script_engine.USER_PROMPT_TEMPLATE, script_engine.VERIFIED_USER_PROMPT_TEMPLATE):
        assert script_engine.caption_rules(template) == template
    db, run_dir, payload = stone
    record = publishable.card_record(payload, db, run_dir=run_dir, topic_id="stone_city", run_id="run_stone")
    assert "short_copy" not in record
    assert publishable.short_copy_check(payload, run_dir, db.get_run("run_stone")) is None


def test_the_writer_is_asked_for_a_short_caption_while_the_page_is_on(page_on):
    from src import script_engine
    for template in (script_engine.USER_PROMPT_TEMPLATE, script_engine.VERIFIED_USER_PROMPT_TEMPLATE):
        asked = script_engine.caption_rules(template)
        for old, new in script_engine._CAPTION_LENGTHS:   # every rule is found and replaced
            assert old in template and old not in asked and new in asked, old


# ------------------------------------------------------------------------------------------------ the carousel
def _deck(db, run_dir, monkeypatch, shown):
    """The run's carousel, its slides showing `shown` (photos in a pool whose credits.json holds every photo)."""
    from src import multi_format
    pool = run_dir.parent / "pool"
    pool.mkdir()
    rows = [dict(p, path=None) for p in [*PHOTOS, photo(7, "Deck Only", "CC BY 3.0", BY + "3.0/")]]
    (pool / "credits.json").write_text(json.dumps({"images": rows}), encoding="utf-8")
    for row in rows:
        Image.new("RGB", (8, 8)).save(pool / row["file"])
    coordinator, sent, post = _carousel_coordinator(db, run_dir, monkeypatch)
    _ledger(run_dir)
    names = [rows[i]["file"] for i in shown]
    monkeypatch.setattr(multi_format, "slide_record", lambda slide: {
        "photo": str(pool / names[(int(re.sub(r"\D", "", Path(slide).stem)) - 1) % len(names)])})
    return coordinator, sent, post


def test_a_carousel_and_the_gallery_credit_their_own_slides(stone, web, page_on, monkeypatch):
    db, run_dir, payload = stone
    _, sent, post = _deck(db, run_dir, monkeypatch, [1, 4])   # Sam Roe, and one not in the Reel
    db.update_run("run_stone", "pending_approval", script_payload=payload)
    from src.telegram_state import put, review_fingerprint
    put(db, "review-media", "run_stone", review_fingerprint(db, "run_stone"))
    _approved((db, run_dir, payload), monkeypatch)
    assert post() == "published"                                                      # no page: the full credits
    assert "📷 Deck Only | " in sent[-1]
    _publish(page_on, db)
    _serve(web, page_on)
    assert post() == "published"
    ig, fb = sent[-1].by_platform["instagram"], sent[-1].by_platform["facebook"]
    address = "credits.example.org/st/stone-city"
    line = f"📷 Deck Only, Sam Roe (CC BY, cropped). Credits: {address}"
    assert ig.endswith(line) and fb.endswith(line) and "Ann Lee" not in ig + fb and ig != fb
    page_on._CACHE.clear()
    web["https://" + address] = web["https://" + address].replace("Deck Only", "Someone")   # its photo is not on it
    assert post() == "published" and "📷 Deck Only | " in sent[-1]


# ------------------------------------------------------------------------------------------------ the private Short
def test_a_private_short_uploaded_in_one_form_is_not_out_of_date_in_the_other(stone, web, page_on, monkeypatch):
    from src.short_upload import content_of, form_uploaded
    db, run_dir, payload, _ = _approved(stone, monkeypatch)
    full = _envelope(db, run_dir, payload)
    _publish(page_on, db)
    _serve(web, page_on)
    short = _envelope(db, run_dir, payload)
    assert content_of(full) != content_of(short)
    assert form_uploaded(short, content_of(full))["metadata"] is short["other_form"]   # full credits: always good
    assert form_uploaded(short, content_of(short)) is short
    # the page is gone: at the release the full version goes up instead (F6); a mere look meanwhile sets nothing aside
    assert form_uploaded(full, content_of(short)) is None and form_uploaded(full, "other") is None
    assert form_uploaded(full, content_of(short), releasing=False) is not None


# ------------------------------------------------------------------------------------------------ approval, review
def test_approve_publishes_the_page_and_the_daemon_again_while_it_is_not_live(stone, web, page_on, monkeypatch):
    import datetime

    import main
    db, run_dir, payload, record = _approved(stone, monkeypatch)
    coordinator = main.PipelineCoordinator.__new__(main.PipelineCoordinator)
    coordinator.db, notices = db, []
    monkeypatch.setattr(main, "_notice", lambda who, text, **kw: notices.append(text))
    monkeypatch.setattr(coordinator, "_posting_held", lambda: False, raising=False)
    pushed, publish = [], page_on.publish_pages
    monkeypatch.setattr(page_on, "publish_pages", lambda updates: pushed.append(1) or publish(updates))
    assert coordinator._publish_credits_page("run_stone") is False and pushed == [1]    # published, not live yet
    db.add_scheduled_post("run_stone", "reel", "2030-01-01T00:00:00+00:00", [])
    now = datetime.datetime.now(datetime.UTC)
    for minutes in range(0, 300, 5):
        coordinator.follow_credits(now + datetime.timedelta(minutes=minutes))
    assert len(pushed) == 1 + coordinator.CREDITS_PAGE_TRIES and len(notices) == 1 and "full credits" in notices[0]
    _serve(web, page_on)
    assert coordinator._publish_credits_page("run_stone") is True
    db.set_setting("run_mode:run_stone", "dry_run")
    assert coordinator._publish_credits_page("run_stone") is False                    # a dry run publishes nothing


@pytest.mark.parametrize("remote_set, waits", [("", False), ("git@example.invalid:x/y.git", True)])
def test_a_post_made_now_waits_only_for_a_page_that_was_pushed(stone, web, page_on, monkeypatch, remote_set, waits):
    """Review 2, R3: without a git remote it waited its three minutes for a page nothing would publish."""
    import main
    db, *_ = _approved(stone, monkeypatch)
    coordinator = main.PipelineCoordinator.__new__(main.PipelineCoordinator)
    coordinator.db, clock = db, [0.0]
    monkeypatch.setattr(config, "CREDITS_PAGE_GIT_REMOTE", remote_set)
    monkeypatch.setattr(page_on, "publish_pages", lambda updates: ["stone-city"])

    class Clock:
        time, monotonic = staticmethod(main.time.time), staticmethod(lambda: clock[0])

        @staticmethod
        def sleep(seconds):
            clock[0] += seconds
    monkeypatch.setattr(main, "time", Clock)
    assert coordinator._publish_credits_page("run_stone", wait=180) is False
    assert (clock[0] >= 180) is waits and (clock[0] > 0) is waits


def test_a_page_that_cannot_be_published_never_stops_an_approval(stone, page_on, monkeypatch):
    import main
    db, *_ = _approved(stone, monkeypatch)
    coordinator = main.PipelineCoordinator.__new__(main.PipelineCoordinator)
    coordinator.db = db
    monkeypatch.setattr(page_on, "publish_pages", lambda updates: (_ for _ in ()).throw(RuntimeError("no network")))
    assert coordinator._publish_credits_page("run_stone") is False


def test_the_posts_tab_shows_the_length_the_line_and_the_page(stone, page_on, monkeypatch):
    from src.short_caption import count
    from src.telegram_bot import _also_posted, short_caption_lines
    db, run_dir, payload = stone
    posted = publishable.card_record(payload, db, run_dir=run_dir, topic_id="stone_city", run_id="run_stone")
    text = "\n".join(short_caption_lines(posted))
    fb = posted["short_copy"]["copy"]["reel.facebook_caption"]
    assert f"Facebook Reel, caption {count(fb)} of 400\n{fb}" in text
    assert f"Credits page: {BASE}/st/stone-city" in text and "are posted instead" in text
    assert "Short captions" in _also_posted(posted, posted["copy"])[0]
    assert not any("Short captions" in i for i in _also_posted(posted, posted["copy"], short_captions=False))
    posted["short_copy"]["over"] = ["reel.facebook_caption"]
    posted["short_copy"]["lengths"]["reel.facebook_caption"] = 431
    assert "caption 431 of 400: 31 over" in "\n".join(short_caption_lines(posted))


def test_the_release_report_names_the_page_and_holds_nothing_for_it(stone, page_on):
    db, run_dir, payload = stone
    check = publishable.short_copy_check(payload, run_dir, db.get_run("run_stone"))
    assert check["status"] == "pass" and BASE in check["detail"]
    _ledger(run_dir, [photo(1, "Unknown", "CC BY 3.0", BY + "3.0/")])
    check = publishable.short_copy_check(payload, run_dir, db.get_run("run_stone"))
    assert check["status"] == "pass" and "full credits" in check["detail"]


def test_an_edit_sent_back_with_the_short_line_is_stored_without_it():
    from src.credits import credit_line_problems, is_credit_line, keep_attribution, without_short_lines
    line = _credit().line(None, "credits.example.org/st/stone-city")
    old = "Old.\n\n📷 Ann Lee | T | CC BY 2.0 | https://a.example/1 | https://b.example/2"
    assert without_short_lines(f"New words.\n\n{line}") == "New words." and is_credit_line(line)
    assert keep_attribution(old, without_short_lines(f"New words.\n\n{line}")).count("📷") == 1
    assert without_short_lines(old) == old and credit_line_problems(old.splitlines()[-1]) == []


def test_backfill_writes_files_and_pushes_only_when_told(stone, remote, page_on, tmp_path, monkeypatch, capsys):
    import main
    db, bare = stone[0], remote[0]
    db.record_publication("stone_city", "run_stone", "upload-post", "published", {})
    out = tmp_path / "written"
    assert main.credits_pages_command(db, "backfill", [], None, False) == 1            # says where, or --push
    assert main.credits_pages_command(db, "backfill", [], out, False) == 0
    assert sorted(p.relative_to(out).as_posix() for p in out.rglob("*") if p.is_file()) == [
        "st/index.html", "st/stone-city/credits.json", "st/stone-city/index.html"]
    with pytest.raises(subprocess.CalledProcessError):
        _on(bare, "st/index.html")
    assert main.credits_pages_command(db, "backfill", ["run_stone"], None, True) == 0
    assert "Ann Lee" in _on(bare, "st/stone-city/index.html")
    capsys.readouterr()


@pytest.mark.parametrize("name, value", [
    ("CREDITS_PAGE_BASE_URL", "http://credits.example.org"), ("CREDITS_PAGE_BASE_URL", "https://x.example/?a=b"),
    ("CREDITS_PAGE_CHANNEL_SLUG", ""), ("CREDITS_PAGE_CHANNEL_SLUG", "../other"), ("CREDITS_PAGE_CHANNEL_NAME", ""),
    ("CREDITS_PAGE_GIT_BRANCH", "main")])
def test_a_page_set_up_in_part_is_off(page_on, monkeypatch, name, value):
    assert page_on.enabled()
    monkeypatch.setattr(config, name, value)
    assert not page_on.enabled() and page_on.setup_problem()


# ------------------------------------------------------------------------------------------------ the review, F1 to F9
MUSEUM = dict(photo(1, "National Park Service", "Public domain", ""), attribution_required=True)


def _with_photos(stone, photos, monkeypatch):
    db, run_dir, _ = stone
    _ledger(run_dir, photos)
    payload = add_provenance_attributions(dict(PAYLOAD), run_dir / "provenance.json")
    db.update_run("run_stone", "pending_approval", script_payload=payload)
    from src.telegram_state import put, review_fingerprint
    put(db, "review-media", "run_stone", review_fingerprint(db, "run_stone"))
    return _approved((db, run_dir, payload), monkeypatch)


def test_a_museum_credit_its_source_asks_for_stands_in_the_line(stone, web, page_on, monkeypatch):
    """F1 (tests B, M): a public-domain photo whose source asks for a credit was named nowhere."""
    db, run_dir, payload, _ = _with_photos(stone, [MUSEUM], monkeypatch)
    _publish(page_on, db)
    _serve(web, page_on)
    env = _envelope(db, run_dir, payload)
    fields = publisher.reel_fields(env["metadata"])
    assert env["credits"]["form"] == "short"
    for text in (fields["caption"], fields["facebook_caption"]):
        assert text.endswith(f"📷 National Park Service (Public domain, cropped). Credits: {PAGE}")
    assert _credit([MUSEUM, *PHOTOS]).line(None) == (
        "📷 National Park Service, Ann Lee, Kim Oh, Sam Roe (CC BY / BY-SA / Public domain, cropped; "
        "picture edit BY-SA 4.0)")


def test_a_carousel_names_the_museum_too(stone, web, page_on, monkeypatch):
    import sys
    monkeypatch.setattr(sys.modules[__name__], "PHOTOS", [MUSEUM, *PHOTOS[1:]])
    db, run_dir, payload = stone
    _, sent, post = _deck(db, run_dir, monkeypatch, [0])
    db.update_run("run_stone", "pending_approval", script_payload=payload)
    from src.telegram_state import put, review_fingerprint
    put(db, "review-media", "run_stone", review_fingerprint(db, "run_stone"))
    _approved((db, run_dir, payload), monkeypatch)
    _publish(page_on, db)
    _serve(web, page_on)
    assert post() == "published"
    assert all("National Park Service (Public domain, cropped)" in t for t in sent[-1].by_platform.values())


def test_a_stalled_ssh_is_stopped_with_git(stone, page_on, monkeypatch, tmp_path):
    """F2 (test H): git was stopped at its limit, and its ssh child then held this process by the output pipes. The
    stand-in is named by its path: Git for Windows puts its own ssh before the PATH it was given (Windows CI)."""
    import time
    fake = tmp_path / "bin"
    fake.mkdir()
    ran = tmp_path / "ran"
    (fake / "ssh").write_text(f"#!/bin/sh\n: > '{ran.as_posix()}'\nsleep 45\n", encoding="utf-8", newline="\n")
    (fake / "ssh").chmod(0o755)
    monkeypatch.setattr(page_on, "SSH", f'"{(fake / "ssh").as_posix()}"')
    monkeypatch.setattr(config, "CREDITS_PAGE_GIT_REMOTE", "ssh://git@example.invalid/x.git")
    monkeypatch.setattr(page_on, "GIT_SECONDS", 5)
    monkeypatch.setattr(page_on, "PUSHES", 1)
    started = time.monotonic()
    with pytest.raises(page_on.PageProblem, match="did not finish"):
        _publish(page_on, stone[0])
    assert time.monotonic() - started < 30 and ran.exists()


@pytest.mark.parametrize("bad", ["<![x[", "<![if IE]>", "<!DOCTYPE [<!x", "<![CDATA[", "\x00", "<!-", "<section id='",
                                 "&#xFFFFFFFFFF;", "&#" + "9" * 5000 + ";"])
def test_a_broken_page_gives_the_full_credits_and_never_a_failed_slot(stone, web, page_on, monkeypatch, bad):
    """F5a (test F)."""
    db, run_dir, payload, record = _approved(stone, monkeypatch)
    page_on._CACHE.clear()
    web[record["short_copy"]["address"]] = "<html>" + bad + "<p>x</p></html>"
    assert _envelope(db, run_dir, payload)["credits"]["form"] == "full"


def test_a_page_that_comes_slowly_is_given_up(page_on, monkeypatch):
    """F5b (test G): the time limit of the library is for each part of an answer."""
    clock = [0.0]

    class Drip(_Answer):
        def iter_content(self, size):
            while clock[0] < 3600:
                clock[0] += 14
                yield b"x"
    monkeypatch.setattr(page_on.requests, "get", lambda url, **kw: Drip())
    monkeypatch.setattr(page_on.time, "monotonic", lambda: clock[0])
    with pytest.raises(page_on.PageProblem, match="too slowly"):
        page_on._fetch(BASE + "/st/x")
    assert clock[0] < 60


@pytest.fixture
def slow_server(page_on, monkeypatch):
    """A real server on this machine: slow_server(mode) answers the page's address in that way. The suite's guard on
    connections (conftest) is opened for 127.0.0.1 alone, in this fixture alone; any other address stays refused."""
    import _socket
    import socket
    import threading
    import time
    sockets, get = [], page_on.requests.get
    guarded = socket.socket.connect

    def connect(self, address):
        here = isinstance(address, tuple) and address[0] == "127.0.0.1"
        return (_socket.socket.connect if here else guarded)(self, address)
    monkeypatch.setattr(socket.socket, "connect", connect)
    page = b"<p>whole</p>"

    def serve(listener, mode):
        try:
            client, _ = listener.accept()
            sockets.append(client)
            client.recv(4096)
            head = b"HTTP/1.1 200 OK\r\n"
            if mode in ("normal", "late"):
                time.sleep(1.5 if mode == "late" else 0)
                client.sendall(head + b"Content-Length: %d\r\n\r\n" % len(page) + page)
                return
            start, part = {"headers": (head + b"X-A: ", b"x"), "body": (head + b"Content-Length: 90000\r\n\r\n", b"x"),
                           "chunked": (head + b"Transfer-Encoding: chunked\r\n\r\n", b"1\r\nx\r\n")}[mode]
            client.sendall(start)
            for _ in range(100):
                client.sendall(part)
                time.sleep(0.1)
        except OSError:
            pass

    def start(mode):
        listener = socket.create_server(("127.0.0.1", 0))
        sockets.append(listener)
        threading.Thread(target=serve, args=(listener, mode), daemon=True).start()
        port = listener.getsockname()[1]
        monkeypatch.setattr(page_on.requests, "get", lambda url, **kw: get(f"http://127.0.0.1:{port}/", **kw))
    monkeypatch.setattr(page_on, "READ_SECONDS", 1)
    yield start
    for one in sockets:
        one.close()


@pytest.mark.parametrize("mode", ["headers", "body", "chunked", "late"])
def test_no_server_holds_the_reading_past_its_time(slow_server, page_on, mode):
    """Review 2, R1: with a Content-Length the body came as one part, and slow headers before any part; both took as
    long as the server liked, and the late page was used."""
    import time
    slow_server(mode)
    started = time.monotonic()
    with pytest.raises(page_on.PageProblem, match="too slowly"):
        page_on._fetch(BASE + "/st/x")
    assert time.monotonic() - started < 3


def test_a_page_that_comes_in_time_is_read(slow_server, page_on):
    slow_server("normal")
    assert page_on._fetch(BASE + "/st/x") == "<p>whole</p>"


def test_a_tiktok_keeps_the_reading_its_envelope_was_made_with(stone, web, page_on, monkeypatch):
    """F5c (test C): the page was asked again, and gone since the envelope the TikTok was refused."""
    monkeypatch.setattr(config, "TIKTOK_POSTS", True, raising=False)
    db, run_dir, payload, _ = _approved(stone, monkeypatch)
    _publish(page_on, db)
    _serve(web, page_on)
    env = json.loads(json.dumps(_envelope(db, run_dir, payload)))
    web.clear()
    page_on._CACHE.clear()
    out = publisher.MetaPublisher(db=db, publishers=[]).publish_tiktok(env, "b1", dry_run=True)
    assert out["status"] == "simulated" and out["envelope"]["text"].endswith(f"Credits: {PAGE}")


@pytest.mark.parametrize("how", ["off", "gone"])
def test_a_private_short_never_waits_for_the_page(stone, web, page_on, monkeypatch, how):
    """F6 (test D): the copy is out of date then, so the Short goes up with its full credits."""
    from src.short_upload import content_of, form_uploaded
    db, run_dir, payload, _ = _approved(stone, monkeypatch)
    _publish(page_on, db)
    _serve(web, page_on)
    short = _envelope(db, run_dir, payload)
    if how == "off":
        monkeypatch.setattr(config, "CREDITS_PAGE_BASE_URL", "")
    else:
        web.clear()
        page_on._CACHE.clear()
    now = _envelope(db, run_dir, payload)
    assert now["credits"]["form"] == "full" and form_uploaded(now, content_of(short)) is None


def test_a_lock_git_left_behind_stops_no_later_page(remote, stone, page_on):
    """F7 (test K)."""
    _publish(page_on, stone[0])
    (Path(config.CREDITS_SITE_DIR) / ".git" / "index.lock").write_text("", encoding="utf-8")
    assert _publish(page_on, stone[0]) == ["stone-city"]


def test_marks_that_turn_the_text_round_do_not_reach_the_page(page_on, tmp_path):
    """F8 (test I)."""
    turned = photo(1, 'Ev\u202eil <script>alert(1)</script> "q"', title='File:A\u202eb"><img src=x onerror=1>.jpg')
    data = _ledger(tmp_path, [turned])
    text = page_on.page_html({"title": "T\u202e</title><script>", "versions": [page_on.record_of("r", tmp_path)]})
    assert "<script" not in text and "<img" not in text and "\u202e" not in text
    assert not page_on.Page.read("a", text, "r").missing(required_credits(data, tmp_path))


def test_two_cards_waiting_at_once_have_two_addresses(page_on):
    """F9 (test J): long names were cut to the same page before either was published."""
    first, second = (page_on.slug_for(f"ancient_persian_yakhchals_of_{place}") for place in ("iran", "yazd"))
    assert first != second and max(len(first), len(second)) <= page_on.SLUG_MAX


def test_edit_text_offers_the_whole_caption_and_both_forms_are_made_from_it(stone, page_on):
    """F4: the cut caption was offered, and sent back unchanged it cost the full form its other sentences."""
    from src.credits import keep_attribution, keep_hashtags, without_short_lines
    from src.review_panel import _text_to_edit
    db, run_dir, payload = stone

    def card(p):
        return publishable.card_record(p, db, run_dir=run_dir, topic_id="stone_city", run_id="run_stone")
    posted = card(payload)
    offered = _text_to_edit(posted, payload)
    assert "Air still reaches it" in offered and "📷" not in offered and "🎬" not in offered
    assert "Air still reaches it" not in posted["short_copy"]["copy"]["reel.caption"]
    back = keep_attribution(payload["caption"], keep_hashtags(payload["caption"], without_short_lines(offered)))
    assert " ".join(back.split()) == " ".join(payload["caption"].split())             # unchanged is no edit
    again = card({**payload, "caption": back})
    assert again["short_copy"] == posted["short_copy"]
    assert again["copy"]["reel.caption"].split() == posted["copy"]["reel.caption"].split()
    assert _text_to_edit({"copy": {}}, payload) == ""                                # off: as before


@pytest.mark.parametrize("on", [False, True])
def test_edit_text_keeps_the_operators_own_photo_line_while_short_captions_are_off(stone, page_on, monkeypatch, on):
    """Review 2, R4: "📷 Photos: Ann (CC BY 4.0)" was dropped with the feature off."""
    import main
    db, _, payload = stone
    monkeypatch.setattr(config, "CREDITS_PAGE_BASE_URL", BASE if on else "")
    _send(db, monkeypatch, payload)
    assert ("short_copy" in publishable.load_record(db, "run_stone")) is on
    coordinator = main.PipelineCoordinator.__new__(main.PipelineCoordinator)
    coordinator.db, seen = db, []

    class Checked(Exception):
        pass

    def check(new, topic, approved=None):
        seen.append(new["caption"])
        raise Checked
    monkeypatch.setattr(coordinator, "_verify_final_copy", check, raising=False)
    coordinator.topic_engine = type("Topics", (), {"get_topic_by_id": staticmethod(db.get_topic_by_id)})
    own = "📷 Photos: Ann (CC BY 4.0)"
    with pytest.raises(Checked):
        coordinator.edit_copy("run_stone", {"caption": f"A new hook.\n\nWould you go?\n\n{own}"}, None)
    assert (own in seen[0].splitlines()) is not on and "📷 Ann Lee | " in seen[0]
