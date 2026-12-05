"""Release additions (lander, 2026-12-05): the bait check on every text we post (explicit asks to comment, share,
tag, vote or react; clickbait; shouting) with a genuine question allowed, and per-platform caption variation (no two
platforms receive identical text for one post). Offline: no model call, no network."""

import re

import pytest

from src import publishable, script_engine
from src.bait_check import ASK, CLICKBAIT, SHOUTING, bait_findings, strip_bait
from src.models import ScriptPackage
from src.platform_copy import (FACEBOOK, INSTAGRAM, TIKTOK, YOUTUBE_SHORT, check_distinct, identical_pairs,
                               platform_captions, split_caption)
from src.publisher import _caption_for, reel_fields, tiktok_fields, youtube_short_fields

CREDIT = "📷 Images via Wikimedia Commons: NASA/ESA HUBBLE TEAM (CC BY 4.0)"
CAPTION = ("A city carved into one hill vanished from every map. 🏛️\n\n"
           "Its builders cut twelve chambers into the rock near the river. Surveys traced the tunnels in 1963.\n\n"
           "Would you go down into the lowest chamber? 🤔\n\n"
           "Send this to the caver you know, and follow for the next relic.\n\n"
           "#StoneCity #Archaeology\n\n" + CREDIT)
TITLE = "The City Inside the Hill 🏛️"


def _kinds(text, shouting=True):
    return [f.kind for f in bait_findings(text, shouting)]


# ------------------------------------------------------------------ feature 1: the bait check
@pytest.mark.parametrize("text", [
    "Weigh in with your thoughts in the comments.",
    "Weigh in with your thoughts in the discussion.",
    "Let us know what you think in the comments!",
    "Share your thoughts in the comments.",
    "Tell us in the comments: who built it?",
    "Comment YES if you would go.",
    "Tag a friend who loves Rome.",
    "Share if you agree.",
    "Vote now: Rome or Greece?",
    "Leave a comment.",
    "Comment your favourite chamber!",
    "Which would you pick? Drop your answer in the comments.",
])
def test_explicit_asks_are_bait(text):
    assert ASK in _kinds(text)


@pytest.mark.parametrize("text", [
    "You won't believe what they found inside.",
    "You’ll never guess who built it.",
    "The answer will surprise you.",
    "Wait for the end.",
    "Find out why in the video.",
    "And then they opened the door and saw THIS...",
])
def test_clickbait_and_withheld_information(text):
    assert CLICKBAIT in _kinds(text)


@pytest.mark.parametrize("text", ["THE MOST INCREDIBLE TOMB EVER FOUND", "This is INSANE.", "It still stands!!"])
def test_shouting(text):
    assert SHOUTING in _kinds(text)


@pytest.mark.parametrize("text", [
    "What would you have built?",
    "Which theory do you back, and why?",
    "Would you vote for Rome or for Greece?",
    "The Romans would vote with stones.",
    "NASA JPL mapped it in WORLD WAR II era surveys.",
    "UNESCO listed it in 1979.",
    "Send this to the caver you know, and follow for the next relic.",
    "What happened next reshaped the city.",
    CAPTION,
])
def test_genuine_questions_and_facts_pass(text):
    assert bait_findings(text) == []


def test_credit_and_hashtag_lines_are_not_read():
    credit = "📷 Images via Wikimedia Commons: WOW AMAZING PHOTO TEAM (CC BY 4.0)"
    assert bait_findings("#COMMENT #TagAFriend\n" + credit) == []


def test_display_lines_skip_capitals_only():
    assert bait_findings("NO METEORITE IMPACT", shouting=False) == []
    assert ASK in _kinds("TELL US IN THE COMMENTS", shouting=False)


@pytest.mark.parametrize("text, expected", [
    ("What would you have built? Tell us in the comments! 💬", "What would you have built?"),
    ("What ancient landscape makes you feel smallest? Share your thoughts in the comments.",
     "What ancient landscape makes you feel smallest?"),
    ("Tell us in the comments: who do you think built it?", "Who do you think built it?"),
    ("You won't believe what they found inside. The tomb held 40 jars.", "The tomb held 40 jars."),
    ("It still stands!!! The walls are 30 m tall.", "It still stands! The walls are 30 m tall."),
    ("A hill city. 🏛️\n\nWould you go? Comment YES if you would.\n\n#StoneCity\n\n" + CREDIT,
     "A hill city. 🏛️\n\nWould you go?\n\n#StoneCity\n\n" + CREDIT),
])
def test_strip_bait_removes_the_bait_sentence(text, expected):
    out, left = strip_bait(text)
    assert out == expected and left == []


@pytest.mark.parametrize("text", ["Comment YES if you agree.", "THE MOST INCREDIBLE TOMB EVER FOUND",
                                  "Which would you pick, and let us know in the comments"])
def test_strip_bait_never_empties_or_rewrites_beyond_the_sentence(text):
    out, left = strip_bait(text)
    assert out == text and left   # left for the one-edit path (the copy edit)


@pytest.fixture
def pkg(curated_payload):
    return ScriptPackage.model_validate(curated_payload)   # the curated script, offline


def test_validate_structure_flags_clickbait_and_comment_asks_for_the_copy_edit(pkg):
    assert not [p for p in script_engine.validate_structure(pkg) if p.startswith("Engagement bait")]
    slides = list(pkg.carousel_slides)
    slides[6] = slides[6].model_copy(update={"body": "Which would you pick, and let us know in the comments"})
    bad = pkg.model_copy(update={"caption": "You won't believe this hill city. 🏛️\n" + pkg.caption.split("\n", 1)[1],
                                 "carousel_slides": slides})
    problems = [p for p in script_engine.validate_structure(bad) if p.startswith("Engagement bait")]
    assert any("in the caption" in p and "clickbait" in p for p in problems)
    assert any("in the carousel slide 7" in p for p in problems)
    assert {script_engine.copy_problem_fields(p, bad) for p in problems} == {("caption",), ("carousel_slides",)}


def test_slide_headings_in_capitals_are_not_shouting(pkg):
    slides = [s.model_copy(update={"heading": "NO METEORITE IMPACT"}) for s in pkg.carousel_slides]
    assert not [p for p in script_engine.validate_structure(pkg.model_copy(update={"carousel_slides": slides}))
                if p.startswith("Engagement bait")]


def test_normalize_copy_strips_comment_asks_from_captions_and_slide_7(pkg):
    slides = list(pkg.carousel_slides)
    slides[6] = slides[6].model_copy(update={"body": "What would you have built? Share your thoughts in the comments."})
    fixed = script_engine.normalize_copy(pkg.model_copy(update={
        "first_comment": "Which level first? Let us know in the comments!", "carousel_slides": slides}))
    assert fixed.first_comment == "Which level first?"
    assert fixed.carousel_slides[6].body == "What would you have built?"


def test_prompt_slide_7_is_a_genuine_question_with_no_comment_ask():
    for template in (script_engine.USER_PROMPT_TEMPLATE, script_engine.VERIFIED_USER_PROMPT_TEMPLATE):
        assert "call-to-comment" not in template and "debate in the comments" not in template
        assert "closing question slide" in template and "no ask to comment" in template
        assert "you won't believe" in template and "let us know in the comments" in template


def test_envelope_strips_bait_and_holds_what_cannot_be_stripped():
    payload = {"topic_id": "t", "title": TITLE, "caption": CAPTION.replace("🤔", "🤔 Tell us in the comments!"),
               "first_comment": "Which chamber first? Comment below!", "hashtags": ["#StoneCity", "#Archaeology"]}
    topic = {"id": "t", "hashtags": ["#StoneCity", "#Archaeology"]}
    meta = publishable.envelope_metadata(payload, topic)
    assert "comments" not in meta["caption"] and meta["first_comment"] == "Which chamber first?"
    publishable.check_envelope(meta, None, youtube=False)   # clean: no raise
    shouted = dict(payload, caption=CAPTION.replace("Surveys traced", "SURVEYS TRACED THE TUNNELS"))
    with pytest.raises(ValueError, match="engagement bait"):
        publishable.check_envelope(publishable.envelope_metadata(shouted, topic), None, youtube=False)


# ------------------------------------------------------------------ feature 2: per-platform caption variation
def _sentences(text):
    return sorted(s.strip() for s in re.split(r"(?<=[.!?])\s+|\n", text) if s.strip())


def test_each_platform_gets_its_own_text_with_the_same_sentences_tail_and_limit():
    texts = platform_captions(CAPTION, TITLE)
    assert set(texts) == {INSTAGRAM, FACEBOOK, YOUTUBE_SHORT, TIKTOK}
    assert texts[INSTAGRAM] == CAPTION and identical_pairs(texts) == []
    assert texts[FACEBOOK].startswith("The City Inside the Hill\n\n")       # its label line, no emoji
    assert texts[YOUTUBE_SHORT].startswith("Its builders cut twelve chambers")
    assert texts[TIKTOK].startswith("Would you go down into the lowest chamber? 🤔")
    tail = split_caption(CAPTION)[1]
    for platform, text in texts.items():
        assert text.endswith(tail), platform                                # hashtags, credits as written, last
        body = _sentences(text.replace("The City Inside the Hill\n", "")) if platform == FACEBOOK else _sentences(text)
        assert body == _sentences(CAPTION), platform                        # no sentence added or lost
    assert platform_captions(CAPTION, TITLE) == texts                       # deterministic


def test_inline_question_and_single_paragraph_captions_still_vary():
    one = ("A palace room vanished in wartime.\nIts amber walls were hidden behind wallpaper. Was it burned, or is it "
           "still hidden? 🤔\n#AmberRoom")
    texts = platform_captions(one, "The Lost Amber Room")
    assert identical_pairs(texts) == []
    assert texts[TIKTOK].startswith("Was it burned, or is it still hidden? 🤔")


def test_a_one_sentence_caption_with_a_title_still_varies_and_a_short_title_is_not_read_as_its_opening():
    texts = platform_captions("A caption.\n\nContains AI-generated illustrations where no photograph exists.", "T")
    assert identical_pairs(texts) == [] and texts[FACEBOOK].startswith("T\n\nA caption.")
    assert texts[YOUTUBE_SHORT].startswith("T: A caption.")


def test_check_distinct_refuses_identical_texts():
    with pytest.raises(ValueError, match="Instagram and Facebook would receive identical text"):
        check_distinct({INSTAGRAM: "Same.", FACEBOOK: "Same.", YOUTUBE_SHORT: "Other."})
    check_distinct({INSTAGRAM: "Same.", FACEBOOK: "", YOUTUBE_SHORT: "Other."})   # a platform not posted


def test_publishers_send_each_platform_its_own_text():
    meta = {"title": TITLE, "caption": CAPTION, "hashtags": ["#StoneCity", "#Archaeology"], "first_comment": "q?"}
    reel = reel_fields(meta)
    short = youtube_short_fields(meta)["description"]
    tiktok = tiktok_fields(meta)["caption"]
    assert len({reel["caption"], reel["facebook_caption"], short, tiktok}) == 4
    copy = publishable.card_copy(meta)
    assert copy["reel.facebook_caption"] == reel["facebook_caption"] and copy["short.description"] == short
    assert publishable.post_problems(copy, meta) == []


def test_envelope_with_identical_platform_text_is_not_sent():
    meta = {"title": "", "caption": "One line only.", "hashtags": [], "first_comment": ""}
    problems = publishable.post_problems(publishable.card_copy(meta), meta)
    assert any("identical text" in p for p in problems)
    with pytest.raises(ValueError, match="identical text"):
        publishable.check_envelope(meta, None, youtube=False)


def test_carousel_facebook_grid_differs_even_without_a_swipe_word():
    base = ("Twelve chambers lie under one hill. 🏛️\n\nSurveys traced the tunnels in 1963.\n\n"
            "Which chamber would you open first?\n\n#StoneCity")
    ig, fb = _caption_for("carousel", base, ["instagram"]), _caption_for("carousel", base, ["facebook"])
    assert ig == base and fb != ig and _sentences(fb) == _sentences(ig)


def test_card_says_facebook_text_and_held_copy():
    from src.telegram_bot import _also_posted
    meta = {"title": TITLE, "caption": CAPTION, "hashtags": ["#StoneCity"], "first_comment": "q?"}
    copy = publishable.card_copy(meta)
    items = _also_posted({"shorts": True, "hashtags": ["#StoneCity"], "copy_held": ["Not posted: x"]}, copy)
    assert items[0] == "⚠️ Not posted: x"
    assert any(i.startswith("Facebook Reel: the title above, and the caption above with") for i in items)
