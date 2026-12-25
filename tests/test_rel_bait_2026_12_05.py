"""Release additions (lander, 2026-12-05): the bait check on every text we post (explicit asks to comment, share,
tag, vote or react; clickbait; shouting) with a genuine question allowed, and per-platform caption variation (no two
platforms receive identical text for one post). Offline: no model call, no network."""

import re

import pytest

from src import publishable, script_engine
from src.bait_check import ASK, CLICKBAIT, SHOUTING, bait_findings, strip_bait
from src.models import ScriptPackage
from src.platform_copy import (
    FACEBOOK,
    INSTAGRAM,
    TIKTOK,
    YOUTUBE_SHORT,
    check_distinct,
    identical_pairs,
    platform_captions,
    split_caption,
)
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
    "What happened next reshaped the city.",
    "Pilgrims follow the river north to the gate.",
    CAPTION.replace("Send this to the caver you know, and follow for the next relic.\n\n", ""),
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
    # Facebook opens on the hook Instagram opens on (next release, item (18)), its question next, no title line
    # (Upload-Post sends facebook_title); the Short leads with the title
    assert texts[FACEBOOK].startswith("A city carved into one hill vanished from every map. 🏛️\n\nWould you go down")
    assert TITLE[:10] not in texts[FACEBOOK]
    assert texts[YOUTUBE_SHORT].startswith("The City Inside the Hill: A city carved into one hill")
    assert texts[TIKTOK].startswith("Would you go down into the lowest chamber? 🤔")
    tail = split_caption(CAPTION)[1]
    for platform, text in texts.items():
        assert text.endswith(tail), platform                                # hashtags, credits as written, last
        body = _sentences(text.replace("The City Inside the Hill: ", ""))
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
    assert identical_pairs(texts) == [] and texts[FACEBOOK].startswith("A caption.\n\nT")
    assert texts[YOUTUBE_SHORT].startswith("T: A caption.") and texts[TIKTOK].startswith("T\n\nA caption.")


def test_check_distinct_refuses_identical_texts():
    with pytest.raises(ValueError, match="Instagram and Facebook would receive identical text"):
        check_distinct({INSTAGRAM: "Same.", FACEBOOK: "Same.", YOUTUBE_SHORT: "Other."})
    check_distinct({INSTAGRAM: "Same.", FACEBOOK: "", YOUTUBE_SHORT: "Other."})   # a platform not posted


def test_publishers_send_each_platform_its_own_text():
    caption = strip_bait(CAPTION)[0]   # as envelope_metadata gives it: no share ask (operator ruling 2026-12-05)
    meta = {"title": TITLE, "caption": caption, "hashtags": ["#StoneCity", "#Archaeology"], "first_comment": "q?"}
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
    assert any("word for word" in p for p in problems)
    with pytest.raises(ValueError, match="word for word"):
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
    assert ("Facebook Reel: the title above, and the caption above reordered: the same first line, then “Would you "
            "go down into the lowest chamber? 🤔”") in items
    assert any("first comment Would you go down into the lowest chamber?" in i for i in items)


def test_first_comment_varies_per_platform_with_the_copys_own_questions(monkeypatch):
    from src import config
    monkeypatch.setattr(config, "YOUTUBE_SHORTS", True)
    from src.platform_copy import platform_first_comments
    q = "Which chamber would you open first?"
    got = platform_first_comments(q, CAPTION, TITLE)
    assert got[INSTAGRAM] == got[FACEBOOK] == q                 # one Upload-Post request carries both
    assert got[YOUTUBE_SHORT] == "Would you go down into the lowest chamber? 🤔"   # the caption's own question
    assert got[TIKTOK] == "The City Inside the Hill: " + q
    plain = platform_first_comments(q, "One line only.", TITLE)
    assert len({plain[INSTAGRAM], plain[YOUTUBE_SHORT], plain[TIKTOK]}) == 3
    asked = platform_first_comments("Which level first? Let us know in the comments!", CAPTION, TITLE)
    assert asked[INSTAGRAM] == "Which level first?"
    meta = {"title": TITLE, "caption": CAPTION, "hashtags": ["#StoneCity"], "first_comment": q}
    copy = publishable.card_copy(meta)
    assert copy["short.first_comment"] == youtube_short_fields(meta)["first_comment"] == got[YOUTUBE_SHORT]
    assert tiktok_fields(meta)["first_comment"] == got[TIKTOK]
    same = dict(copy, **{"short.first_comment": q})
    assert any("first comment" in p and "word for word" in p for p in publishable.post_problems(same, meta))


@pytest.mark.parametrize("line", ["Send this to the caver you know, and follow for the next relic.",
                                  "Follow for more history!", "Subscribe for the next relic.", "Hit follow."])
def test_share_and_follow_asks_are_bait_except_on_youtube(line):
    """Operator ruling 2026-12-05: no share/follow asks on Facebook, Instagram or TikTok; YouTube may ask."""
    assert ASK in _kinds(line) and ASK in [f.kind for f in bait_findings(line, platform="instagram")]
    assert bait_findings(line, platform="youtube") == []


def test_the_setting_is_per_platform(monkeypatch):
    from src import config
    line = "Send this to the caver you know, and follow for the next relic."
    assert strip_bait(CAPTION)[0] == CAPTION.replace(line + "\n\n", "")     # removed from posted captions
    monkeypatch.setattr(config, "ENGAGEMENT_ASK_PLATFORMS", frozenset({"youtube", "tiktok"}))
    assert bait_findings(line, platform="tiktok") == [] and bait_findings(line, platform="facebook")


def test_the_writer_is_told_no_share_line_and_one_is_dropped(pkg):
    for template in (script_engine.USER_PROMPT_TEMPLATE, script_engine.VERIFIED_USER_PROMPT_TEMPLATE):
        assert "- share_line: null." in template and "Send this to the codebreaker" not in template
    fixed = script_engine.normalize_copy(pkg.model_copy(update={"share_line": "Send this to the caver you know."}))
    assert fixed.share_line is None


def test_youtube_texts_may_keep_a_subscribe_ask():
    meta = {"title": TITLE, "caption": CAPTION, "hashtags": ["#StoneCity"], "first_comment": "q?"}
    copy = publishable.card_copy(meta)
    copy["short.description"] += "\n\nSubscribe for the next relic."
    problems = publishable.post_problems(copy, meta)
    assert not [p for p in problems if "short.description" in p]
    assert [p for p in problems if "reel.caption" in p]        # the Instagram caption still carries the share ask


# ------------------------------------------------------------------ round 3 (review REL-BAIT)
SHARE = "Send this to the caver you know, and follow for the next relic."


def test_saved_scripts_meet_todays_copy_rules_by_removal_not_rewrite(curated_payload):
    """F3: a kept, library or cached script written before the share/follow ruling is normalised, not refused."""
    from main import PipelineCoordinator
    saved = dict(curated_payload, share_line=SHARE, guardrail_passed=True,
                 caption=curated_payload["caption"].rstrip() + "\n\n" + SHARE)
    assert script_engine.validate_structure(ScriptPackage.model_validate(
        {k: v for k, v in saved.items() if k != "guardrail_passed"}))   # as stored: refused today
    normal = script_engine.normalize_saved(saved)
    assert normal["share_line"] is None and SHARE not in normal["caption"] and normal["guardrail_passed"] is True
    assert not script_engine.validate_structure(ScriptPackage.model_validate(
        {k: v for k, v in normal.items() if k != "guardrail_passed"}))
    kept = dict(saved)
    PipelineCoordinator._passes_today(kept, "run_x")
    assert kept["share_line"] is None and SHARE not in kept["caption"]


@pytest.fixture
def review(tmp_path):
    """QF-43's review fixture (tests/test_qf43_publishable_card.py): its topic bank, run and delivered review media."""
    import json

    from PIL import Image

    from src.db import PipelineDatabase
    from src.telegram_state import initialize, put, review_fingerprint
    from tests.test_qf43_publishable_card import PAYLOAD as Q43
    from tests.test_qf43_publishable_card import TOPIC as Q43_TOPIC
    bank = tmp_path / "topic_bank.json"
    bank.write_text(json.dumps({"topics": [Q43_TOPIC]}), encoding="utf-8")
    db = PipelineDatabase(db_path=tmp_path / "test.db", topic_bank_file=bank)
    initialize(db)
    run_dir = tmp_path / "run_stone"
    run_dir.mkdir()
    (run_dir / "master.mp4").write_bytes(b"offline review video")
    Image.new("RGB", (20, 20)).save(run_dir / "thumbnail_cover.jpg")
    db.create_run("run_stone", "stone_city")
    db.update_run("run_stone", "pending_approval", script_payload=Q43, master_video_path=run_dir / "master.mp4")
    db.record_approval("run_stone", "stone_city", None)
    put(db, "review-media", "run_stone", review_fingerprint(db, "run_stone"))
    return db, run_dir


def _legacy(db, run_id="run_stone"):
    """The run's card record as a card sent before the per-platform texts recorded it."""
    from src.telegram_state import put as put_state
    record = publishable.load_record(db, run_id)
    copy = {k: v for k, v in record["copy"].items() if k not in ("reel.facebook_caption", "short.first_comment")}
    copy["short.description"] = copy["reel.caption"]
    old = {k: v for k, v in record.items() if k != publishable.PER_PLATFORM}   # written before the stamp
    put_state(db, publishable.REVIEW_COPY, run_id, dict(old, copy=copy))


def test_a_pre_deploy_card_booking_posts(review, monkeypatch):
    """F1 (lander ruling): a card record without the per-platform fields is a legacy card: its per-platform texts are
    derived from its approved caption and it posts; a card that carries them is still held to them (blocked)."""
    from src import publisher
    from src.release import ReleaseBlocked
    from tests.test_qf43_publishable_card import PAYLOAD, _send
    db, run_dir = review
    _send(db, monkeypatch)
    _legacy(db)
    video = run_dir / "master.mp4"
    env = publisher.MetaPublisher(db=db, publishers=[]).build_envelope("run_stone", video, video, video, PAYLOAD)
    assert env["metadata"]["caption"].startswith("A city carved into one hill")
    _send(db, monkeypatch)   # a card with the fields: a changed title is a blocked booking, not a daily retry
    with pytest.raises(ReleaseBlocked, match="not what the review card showed"):
        publisher.MetaPublisher(db=db, publishers=[]).build_envelope("run_stone", video, video, video,
                                                                     dict(PAYLOAD, title="Another title"))


def test_a_pre_deploy_card_with_a_share_line_posts_without_it(review, monkeypatch):
    from src import publisher
    from tests.test_qf43_publishable_card import PAYLOAD, _send
    db, run_dir = review
    shared = dict(PAYLOAD, caption=PAYLOAD["caption"].replace("Would you go down?", "Would you go down? " + SHARE))
    db.update_run("run_stone", "pending_approval", script_payload=shared)
    from src.telegram_state import put, review_fingerprint
    put(db, "review-media", "run_stone", review_fingerprint(db, "run_stone"))
    _send(db, monkeypatch, shared)
    record = publishable.load_record(db, "run_stone")
    assert any("share/follow ask" in r["why"] for r in record["copy_removed"])        # S1: said on the card
    copy = {k: v for k, v in record["copy"].items() if k not in ("reel.facebook_caption", "short.first_comment")}
    copy["reel.caption"] = copy["reel.caption"].replace("Would you go down?", "Would you go down? " + SHARE)
    from src.telegram_state import put as put_state
    old = {k: v for k, v in record.items() if k != publishable.PER_PLATFORM}
    put_state(db, publishable.REVIEW_COPY, "run_stone", dict(old, copy=copy))          # the legacy card showed it
    video = run_dir / "master.mp4"
    env = publisher.MetaPublisher(db=db, publishers=[]).build_envelope("run_stone", video, video, video, shared)
    assert SHARE not in env["metadata"]["caption"]


def test_a_pre_deploy_carousel_card_posts(review, monkeypatch):
    from tests.test_qf43_publishable_card import CAROUSEL, _carousel_coordinator, _send
    db, run_dir = review
    _, sent, post = _carousel_coordinator(db, run_dir, monkeypatch)
    _send(db, monkeypatch, CAROUSEL)
    _legacy(db)
    assert post() == "published"


def test_a_deterministic_carousel_refusal_is_held_without_retry(review, monkeypatch):
    from tests.test_qf43_publishable_card import CAROUSEL, _carousel_coordinator, _send
    db, run_dir = review
    coordinator, sent, post = _carousel_coordinator(db, run_dir, monkeypatch)
    _send(db, monkeypatch, CAROUSEL)
    db.update_run("run_stone", "approved", script_payload=dict(CAROUSEL, carousel_caption="Changed after the card."))
    assert post() == "failed" and sent == []
    assert "not what the review card showed" in coordinator.alerts[-1] and "Retry" not in str(coordinator.alerts[-1])


def test_only_posted_platforms_are_compared(monkeypatch):
    """F2: TikTok is not compared until QF-152 posts it; the Short only while Shorts are on."""
    from src import config
    meta = {"title": "", "caption": "One line only.", "hashtags": [], "first_comment": "Photo credits are below."}
    copy = publishable.card_copy(meta)
    monkeypatch.setattr(config, "YOUTUBE_SHORTS", False)
    held = publishable.post_problems(copy, meta)
    assert held and all("TikTok" not in p and "YouTube" not in p for p in held)
    assert "✏️ Edit text" in held[0]                                       # named on the card's own screen
    assert "Make a new version" in publishable.post_problems(copy, meta, screen="booking")[0]


def test_first_comment_fallbacks_need_no_question_mark():
    from src.platform_copy import platform_first_comments
    got = platform_first_comments("Photo credits are in the caption.", "Hook line.\n\nBody. Would you go?", "T")
    assert len({got[INSTAGRAM], got[YOUTUBE_SHORT], got[TIKTOK]}) == 3


@pytest.mark.parametrize("text", ["Smash that like button!", "Smash that follow button.",
                                  "Don't forget to like and share!", "Let us know below.",
                                  "Let me know your thoughts below 👇", "Sound off below!"])
def test_cheap_english_misses_are_caught(text):
    assert ASK in _kinds(text) and ASK in [f.kind for f in bait_findings(text, platform="youtube")]


@pytest.mark.parametrize("text", ["They don't like the cold.", "Remember the lost legion.",
                                  "The crypt lies far below the nave."])
def test_cheap_misses_patterns_leave_facts(text):
    assert bait_findings(text) == []


def test_card_names_removed_sentences_and_shows_each_text_word_for_word():
    from src.telegram_bot import _also_posted
    caption = strip_bait(CAPTION)[0]
    meta = {"title": TITLE, "caption": caption, "hashtags": ["#StoneCity"], "first_comment": "q?"}
    copy = publishable.card_copy(meta)
    items = _also_posted({"shorts": True, "hashtags": ["#StoneCity"], "copy_removed": [
        {"field": "caption", "text": SHARE, "why": "share/follow ask, operator ruling 2026-12-05"}]}, copy)
    assert items[0].startswith("Removed before posting from the caption: “Send this to the caver you know")
    assert any(i.startswith("Facebook Reel text, word for word: ") for i in items)
    assert any(i.startswith("YouTube Short description, word for word: ") for i in items)


def test_an_unknown_platform_name_is_warned_at_start_up(monkeypatch, caplog):
    import importlib

    from src import config
    monkeypatch.setenv("ENGAGEMENT_ASK_PLATFORMS", "youtub")
    with caplog.at_level("WARNING"):
        importlib.reload(config)
    try:
        assert "youtub" in caplog.text and config.ENGAGEMENT_ASK_PLATFORMS == frozenset({"youtub"})
    finally:
        monkeypatch.delenv("ENGAGEMENT_ASK_PLATFORMS")
        importlib.reload(config)


# ------------------------------------------------------------------ round 4 (review REL-BAIT H1-H3)
def test_new_records_are_stamped_and_a_damaged_stamped_record_is_blocked(review, monkeypatch):
    """H1: only an unstamped record is a legacy card; a stamped record missing a per-platform field is damaged and is
    blocked (never posted with that field unchecked)."""
    from src import publisher
    from src.release import ReleaseBlocked
    from src.telegram_state import put as put_state
    from tests.test_qf43_publishable_card import PAYLOAD, _send
    db, run_dir = review
    _send(db, monkeypatch)
    record = publishable.load_record(db, "run_stone")
    assert record[publishable.PER_PLATFORM] == publishable.PER_PLATFORM_VERSION
    assert not publishable.is_legacy_card(record)
    damaged = dict(record["copy"])
    del damaged["reel.facebook_caption"]
    damaged["short.description"] = "Something the card never showed."
    put_state(db, publishable.REVIEW_COPY, "run_stone", dict(record, copy=damaged))
    video = run_dir / "master.mp4"
    with pytest.raises(ReleaseBlocked, match="not what the review card showed"):
        publisher.MetaPublisher(db=db, publishers=[]).build_envelope("run_stone", video, video, video, PAYLOAD)
    _legacy(db)   # the same record unstamped: a legacy card, derived from its approved caption, posts
    publisher.MetaPublisher(db=db, publishers=[]).build_envelope("run_stone", video, video, video, PAYLOAD)


def test_legacy_comparison_ignores_trailing_whitespace():
    """H2: the strip trims a trailing newline the envelope may keep (no hashtag line left): not a mismatch."""
    shown = "A hill city.\n\nWould you go? " + SHARE + "\n"
    assert publishable._approved(shown, "A hill city.\n\nWould you go?\n")
    assert publishable._approved("Same text.", "Same text.\n")
    assert not publishable._approved("Same text.", "Other text.")


@pytest.mark.parametrize("clean, v2, edit, redo", [
    (False, False, "✏️ Edit text", "♻️ Regenerate"),
    (False, True, "✏️ Edit text", "♻️ Redo with a note"),
    (True, True, "Edit text", "Regenerate"),
])
def test_hold_wording_names_the_buttons_the_review_shows(monkeypatch, clean, v2, edit, redo):
    """H3: the live card, the V2 card and the clean chat's panel label their buttons differently."""
    from src import config
    monkeypatch.setattr(config, "TELEGRAM_CLEAN_CHAT", clean)
    monkeypatch.setattr(config, "TELEGRAM_CARDS_V2", v2)
    monkeypatch.setattr(config, "YOUTUBE_SHORTS", True)   # the Short's first comment is compared only while it posts
    assert publishable.review_button_names() == (edit, redo)
    meta = {"title": "", "caption": "One line only.", "hashtags": [], "first_comment": "One line only."}
    held = publishable.post_problems(publishable.card_copy(meta), meta)
    assert any(f"Tap {edit} and change the caption" in h for h in held)
    assert any(f"Tap {redo} for a new version" in h for h in held)
