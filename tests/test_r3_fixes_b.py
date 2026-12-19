"""Next release, small fixes B: each item from the 17-19 Dec production and dev runs (queue/STATUS.md items (3), (8),
(17), (18), (23), (28), i2, i3, i4). (21) and (22) are held by tests/test_stab_caption_credit_hold.py and (24) by
tests/test_stab_regen_span_contrast.py, as the stability release made them."""
from datetime import UTC, datetime

import numpy as np
import pytest
from PIL import Image

from src import asset_pipeline, control
from src.credits import save_credits

# ------------------------------------------------------------------------------------------------ (3) Render offer
_VERDICT = {"shows_topic": "yes", "usable": True, "safe": True}


def _photo_set(folder, n, reviewed=True):
    """A photo set on disk with `n` distinct photos the review kept as showing the topic."""
    folder.mkdir(parents=True, exist_ok=True)
    images = []
    for i in range(1, n + 1):
        name = f"{i:02d}_commons.jpg"
        pixels = np.random.default_rng(i).integers(0, 256, (48, 64, 3), dtype=np.uint8)
        Image.fromarray(pixels).save(folder / name)
        images.append({"file": name, "title": f"File:Photo {i}.jpg", "license": "CC0", "relevance": i,
                       "source_url": "https://commons.wikimedia.org/wiki/File:Fixture.jpg",
                       "artist": f"Photographer {i}", "shot_class": ("wide", "interior", "detail")[i % 3],
                       "vision_review": dict(_VERDICT)})
    save_credits(folder, {"images": images, "reviewed": reviewed,
                          "pool_fetched_at": datetime.now(UTC).isoformat()})


@pytest.fixture
def assets(tmp_path, monkeypatch):
    root = tmp_path / "assets"
    root.mkdir()
    monkeypatch.setattr(control, "ASSETS_DIR", root)
    monkeypatch.setattr(asset_pipeline, "ASSETS_DIR", root)
    return root


def _render_buttons(buttons):
    return [b for row in buttons for b in row if b["callback_data"].startswith("qrender:")]


def test_3_render_offers_the_first_topic_whose_photos_are_ready_not_the_next_by_rank(db, assets):
    from src.telegram_images import topic_ref
    topics = db.list_all_topics()
    nxt = db.get_next_topic()
    ready = next(t for t in topics if t["id"] != nxt["id"])
    _photo_set(assets / ready["id"], 12)                      # only this one is ready; the next has no photo set
    serial = next(i for i, t in enumerate(topics, 1) if t["id"] == ready["id"])
    assert asset_pipeline.pool_ready(ready["id"]) and not asset_pipeline.pool_ready(nxt["id"])
    text, buttons = control.dashboard_text_and_buttons(db, assets_dir=assets)
    (render,) = _render_buttons(buttons)
    assert render["text"] == f"⚡ Render #{serial} now"
    assert render["callback_data"] == f"qrender:{topic_ref(ready['id'])}"
    assert f"Ready to render: <b>{serial}. {ready['title']}</b>" in text
    q_text, q_buttons = control.make_command_handler(db, lambda: None, lambda **kw: "")("qrefresh", "")
    (q_render,) = _render_buttons(q_buttons)
    assert q_render == render                                   # the queue offers the same topic, by the same number


def test_3_no_ready_set_offers_no_render_and_says_so(db, assets):
    text, buttons = control.dashboard_text_and_buttons(db, assets_dir=assets)
    assert not _render_buttons(buttons) and "No topic has its photos ready to render" in text
    q_text, q_buttons = control.make_command_handler(db, lambda: None, lambda **kw: "")("qrefresh", "")
    assert not _render_buttons(q_buttons) and "No topic has its photos ready to render" in q_text


def test_3_a_tap_on_the_offered_topic_starts_exactly_it(db, assets):
    topics = db.list_all_topics()
    nxt = db.get_next_topic()
    ready = next(t for t in topics if t["id"] != nxt["id"])
    _photo_set(assets / ready["id"], 12)
    started = []

    def trigger_run(content_format="reel", extra=None):
        started.append(extra)
        return "🎬 Starting"
    h = control.make_command_handler(db, lambda: None, trigger_run)
    _, buttons = control.dashboard_text_and_buttons(db, assets_dir=assets)
    (render,) = _render_buttons(buttons)
    h(*render["callback_data"].split(":", 1))
    assert started == [["--topic-id", ready["id"]]]


# ------------------------------------------------------------------------------------------------ (8) did not start
def _worker(monkeypatch, db, run_cycle):
    import main
    from types import SimpleNamespace
    coordinator = SimpleNamespace(db=db, telegram_bot=SimpleNamespace(), run_cycle=run_cycle, reuse_from=None)
    monkeypatch.setattr(main, "PipelineCoordinator", lambda **kw: coordinator)
    monkeypatch.setattr(main, "apply_reuse_options", lambda coord, args: None)
    return main


def _jobs_screen(db):
    from types import SimpleNamespace

    from src.operator_jobs import Jobs
    from src.telegram_bot import TelegramApprovalBot
    return TelegramApprovalBot.jobs_view(SimpleNamespace(db=db, jobs=Jobs(db)))[0]


def test_8_a_named_render_refused_for_its_photos_is_listed_in_jobs_with_its_reason(db, monkeypatch, tmp_path):
    topic = db.list_all_topics()[1]
    main = _worker(monkeypatch, db, lambda *a, **k: {"status": "not_ready", "topic_id": topic["id"],
                                                     "reason": "not approved: 8 topic photos, 0 context: 8 of 9 "
                                                               "usable"})
    rc = main.main(["run", "--topic-id", topic["id"], "--result-file", str(tmp_path / "r.json")])
    assert rc == 0, (tmp_path / "r.json").read_text()
    assert not db.list_recent_runs(limit=5)                       # no run row: nothing selects or books from it
    screen = _jobs_screen(db)
    assert f"Render {topic['title']} · did not start" in screen and "8 of 9 usable" in screen
    assert "Nothing was made or spent" in screen


def test_8_a_refused_preflight_and_an_empty_queue_are_listed_too(db, monkeypatch, tmp_path):
    def refuse(*a, **k):
        raise main.PreflightRefused("Pre-flight health check failed; not starting a run: ffmpeg: not found")
    main = _worker(monkeypatch, db, refuse)
    assert main.main(["run", "--result-file", str(tmp_path / "r.json")]) == main.PREFLIGHT_EXIT_CODE

    def empty(*a, **k):
        raise main.QueueEmpty("No queued topic has an approved photo pool")
    _worker(monkeypatch, db, empty)
    assert main.main(["run", "--result-file", str(tmp_path / "r.json")]) == 0
    screen = _jobs_screen(db)
    assert "Run · did not start" in screen and "ffmpeg: not found" in screen and "approved photo pool" in screen


def test_8_a_not_started_record_ends_its_job_and_is_pruned_with_the_others(db):
    from src.operator_jobs import ENDED_STATES, NOT_STARTED, Jobs, record_not_started
    key = record_not_started(db, "Run", "nothing ready")
    jobs = Jobs(db)
    assert jobs.recorded_state(key) == NOT_STARTED and NOT_STARTED in ENDED_STATES
    assert not jobs.active and all(j["state"] == NOT_STARTED for j in jobs.recent())


# ------------------------------------------------------------------------------------------------ (17) "Unknown" author
# The production record of the photo whose Instagram credit read "📷 Unknown | ..." (17 Dec, run 1797531476), and a
# Wellcome Collection CC BY photo recorded with author "Unknown" (production sample, Trepanation)
_RED_VIEW = {"file": "16_commons.jpg", "title": "File:Lycurgus Cup red BM MME1958.12-2.1.jpg",
             "artist": "Unknown artistUnknown artist", "license": "CC BY 2.5",
             "license_url": "https://creativecommons.org/licenses/by/2.5",
             "source_url": "https://commons.wikimedia.org/wiki/File:Lycurgus_Cup_red_BM_MME1958.12-2.1.jpg"}
_WELLCOME = {"file": "03_commons.jpg", "title": "File:Trepanned skull, New Britain Wellcome M0005286.jpg",
             "artist": "Unknown", "license": "CC BY 4.0", "license_url": "https://creativecommons.org/licenses/by/4.0",
             "source_url": "https://commons.wikimedia.org/wiki/File:Trepanned_skull,_New_Britain_Wellcome_M0005286.jpg"}


@pytest.mark.parametrize("record", [_RED_VIEW, _WELLCOME])
def test_17_a_credit_never_prints_unknown_as_the_author(record):
    from src.credits import AUTHOR_AT_SOURCE, asset_attribution, credit_line_problems, rights_gap
    line = asset_attribution(record)
    author = line.removeprefix("📷").split(" | ")[0].strip()
    assert author == AUTHOR_AT_SOURCE and "Unknown" not in line and not credit_line_problems(line)
    assert record["source_url"] in line                            # the page it points to is in the same line
    assert rights_gap(record) == "author unknown"                  # the rights rule reads the same name: held


def test_17_a_caption_written_with_the_old_unknown_line_still_carries_the_credit():
    from src.credits import credit_present
    old = ("📷 Unknown | File:Lycurgus Cup red BM MME1958.12-2.1.jpg | CC BY 2.5 | " + _RED_VIEW["source_url"] + " | "
           + _RED_VIEW["license_url"])
    assert credit_present(_RED_VIEW, "Caption.\n\n" + old)


def test_17_a_named_author_is_printed_and_verifies_as_before():
    from src.credits import asset_attribution, rights_gap
    record = dict(_RED_VIEW, artist="Chappsnet")
    assert asset_attribution(record).startswith("📷 Chappsnet | ") and rights_gap(record) == ""


def test_17_a_library_track_without_a_creator_is_not_credited_to_unknown():
    from src.music import credit_line
    line = credit_line({"title": "Night", "license": "CC BY 4.0", "source_url": "https://example.org/t",
                        "license_url": "https://creativecommons.org/licenses/by/4.0"})
    assert line and "Unknown" not in line


# ------------------------------------------------------------------------------------------------ (18) Facebook opening
# The caption's shape on the production Reels (hook line, facts, question, share line, hashtags, credits)
_CAPTION = ("Astronauts use this massive bullseye to find their bearings from orbit. 🛰️\n\n"
            "Located on a desert plateau, this formation was named a geological heritage site in 2022. Stone tools lie "
            "across it.\n\nWhat do you think drew ancient toolmakers across these rings? 🧭\n\n"
            "Send this to a geology enthusiast, and follow for the next marvel.\n\n#Geology #Desert\n\n"
            "📷 Ann Lee | File:Rings.jpg | CC BY 4.0 | https://commons.wikimedia.org/wiki/File:Rings.jpg | "
            "https://creativecommons.org/licenses/by/4.0")


@pytest.mark.parametrize("caption", [_CAPTION, _CAPTION.replace("\n\nWhat do", " What do")])
def test_18_facebook_opens_on_the_hook_line_instagram_opens_on(caption):
    from src.platform_copy import FACEBOOK, INSTAGRAM, identical_pairs, platform_captions
    out = platform_captions(caption, "The Desert Bullseye")
    hook = caption.splitlines()[0]
    assert out[FACEBOOK].splitlines()[0] == hook == out[INSTAGRAM].splitlines()[0]
    assert out[FACEBOOK].split("\n\n")[1].startswith("What do you think")   # its own order: the question next
    assert not identical_pairs(out) and out[FACEBOOK].endswith(caption.split("\n\n")[-1])   # credits kept whole


def test_18_the_reel_title_is_the_title_never_the_first_line():
    from src.publisher import reel_fields
    fields = reel_fields({"title": "The Desert Bullseye", "caption": _CAPTION, "first_comment": ""})
    assert fields["title"] == "The Desert Bullseye" and fields["facebook_caption"].startswith(_CAPTION.splitlines()[0])


# ------------------------------------------------------------------------------------------------ (23) closing line
# Real closing lines: the pipeline's plain one (every December caption, dev and production) and writers' own share
# lines (production sample); and the real bait the same scan found (a dev first comment).
_CLOSING = ["Share this with someone who loves a good mystery, and follow for the next one.",
            "Send this to a treasure hunter you know, and follow for the next lost marvel. 🔍",
            "Send this to the codebreaker you know, and follow for the next relic.",
            "Share this with a friend who loves wartime history, and follow for more stories! ⚓"]
_BODY = ("In 1963, a homeowner opened a wall during renovations and found a hidden room. 🏛️\n\n"
         "The site was abandoned in 1923. Could you spend months underground to survive a siege? 🕯️")


def _everywhere(monkeypatch, platforms):
    from src import config
    monkeypatch.setattr(config, "ENGAGEMENT_ASK_PLATFORMS", frozenset(platforms))


@pytest.mark.parametrize("closing", _CLOSING)
def test_23_a_closing_line_every_platform_allows_survives_and_real_bait_is_still_cut(monkeypatch, closing):
    from src.bait_check import strip_bait
    _everywhere(monkeypatch, ("facebook", "instagram", "tiktok", "youtube"))
    caption = f"{_BODY}\n\n{closing}\n\n#Derinkuyu"
    assert strip_bait(caption)[0] == caption                      # the text reaches every platform: allowed on each
    baited = f"{_BODY} Tell us in the comments!\n\n{closing}\n\n#Derinkuyu"
    assert strip_bait(baited)[0] == caption
    assert strip_bait(f"{_BODY}\n\nYou won't believe what they found next.\n\n{closing}")[0] == f"{_BODY}\n\n{closing}"


@pytest.mark.parametrize("closing", _CLOSING)
def test_23_under_the_ruling_a_share_ask_is_still_cut(monkeypatch, closing):
    from src.bait_check import strip_bait
    _everywhere(monkeypatch, ("youtube",))                        # the default: operator ruling 2026-12-05
    assert strip_bait(f"{_BODY}\n\n{closing}\n\n#Derinkuyu")[0] == f"{_BODY}\n\n#Derinkuyu"


def test_23_the_pipeline_adds_no_closing_line_the_check_would_cut(monkeypatch):
    """main.py adds the share line to the captions only where every platform allows it: under the ruling the plain
    line was added to every caption, then cut before posting (production 2026-12-18)."""
    import inspect

    import main
    from src.bait_check import ask_allowed, removed_sentences
    from src.script_engine import share_prompt, with_share_line
    source = inspect.getsource(main.PipelineCoordinator)
    assert "share = share_prompt(payload) if ask_allowed(None) else \"\"" in source
    for platforms, kept in ((("youtube",), False), (("facebook", "instagram", "tiktok", "youtube"), True)):
        _everywhere(monkeypatch, platforms)
        share = share_prompt({}) if ask_allowed(None) else ""
        caption = with_share_line(_BODY + "\n\n#Derinkuyu", share)
        assert bool(share) is kept and (not share or share in caption)
        assert removed_sentences(caption) == []


# ----------------------------------------------------------------------------------------------- (28) slot notice cause
_MEMNON = {"title": "File:Memnon kolosserne - panoramio.jpg", "artist": "Spar Es Danmark", "license": "CC BY 3.0",
           "license_url": "https://creativecommons.org/licenses/by/3.0",
           "source_url": "https://commons.wikimedia.org/wiki/File:Memnon_kolosserne_-_panoramio.jpg"}


def _held_reason(posted: str, reviewed: str | None):
    from src.credits import asset_attribution, credit_reach_problems
    required = [{"kind": "image", "line": asset_attribution(_MEMNON), "record": _MEMNON}]
    name = "Reel caption (Instagram)"
    (reason,) = credit_reach_problems({name: posted}, required, {name: 2200},
                                      reviewed=None if reviewed is None else {name: reviewed})
    return reason


def test_28_a_credit_the_posting_clean_up_lost_is_named_as_such_not_blamed_on_the_copy():
    """Colossi, 18 Dec: the reviewed caption carried every credit; the clean-up before posting cut the closing line
    and the first credit's 📷 with it. The notice said "this copy was written before they were asked for"."""
    from src.credits import asset_attribution
    line = asset_attribution(_MEMNON)
    reviewed = "The statues sang at dawn.\nShare this with someone who loves a good mystery.\n" + line
    posted = "The statues sang at dawn.\n" + line.removeprefix("📷 ")          # what the old clean-up left
    reason = _held_reason(posted, reviewed)
    assert "in the reviewed copy but not in the text to be posted" in reason
    assert "clean-up before posting changed their lines" in reason and "written before" not in reason


def test_28_a_credit_the_copy_never_had_is_not_blamed_on_the_clean_up_or_on_its_age():
    reason = _held_reason("The statues sang at dawn.", "The statues sang at dawn.")
    assert "not in it yet" in reason and "clean-up" not in reason and "written before" not in reason
    assert "They fit" in reason


# ------------------------------------------------------------------------------------------------ i2 photos on the card
def test_i2_the_card_counts_the_photos_the_video_shows_not_the_pictures_tab(tmp_path):
    """Dev Derinkuyu 2026-12-18: the card said "2 pictures" (its two Story frames) for a video of 7 photos, a drawn
    map and two graphics over photos already counted."""
    import json

    from src.review_panel import video_photos
    page = "https://commons.wikimedia.org/?curid="
    assets = ([{"origin": "source_media", "source_url": page + str(i)} for i in range(7)]
              + [{"origin": "source_media", "source_url": page + "3"},          # a graphic over photo 3
                 {"origin": "source_media", "source_url": ""},                 # the drawn map
                 {"origin": "original_drawing", "source_url": None}])          # the timeline
    (tmp_path / "provenance.json").write_text(json.dumps({"assets": assets}), encoding="utf-8")
    assert video_photos(tmp_path) == 7
    assert video_photos(tmp_path / "missing") is None


def test_i2_the_facts_line_says_photos_in_the_video():
    import inspect

    from src import review_panel
    source = inspect.getsource(review_panel)
    assert 'facts.append(f"{photos} photo{\'s\' if photos != 1 else \'\'} in the video")' in source
    assert 'facts.append(f"{pictures} picture' not in source


# ------------------------------------------------------------------------------------------------ i3 voice credit
@pytest.mark.parametrize("provider, shown", [("elevenlabs", "ElevenLabs"), ("azure", "Azure Speech"),
                                             ("edge-tts", "Edge TTS")])
def test_i3_the_voice_note_names_the_provider_as_known_and_its_licence_in_words(provider, shown):
    """"Elevenlabs ( Commercially Licensed)": the provider .title()d and a coloured dot first inside the brackets."""
    import inspect

    import main
    from src.provider_watch import voice_name
    source = inspect.getsource(main.PipelineCoordinator)
    assert 'payload["voice_note"] = (f"🎙️ Voice: {voice_name(v_prov)} ({lic_badge})"' in source
    assert ('lic_badge = "commercially licensed" if v_lic else "not commercially licensed: review and test only"'
            in source)
    assert voice_name(provider) == shown


def test_i3_an_unlicensed_voice_is_named_as_known_in_its_licence_basis():
    from src.voice_licence import record_licence
    assert record_licence({"provider": "edge-tts"}) == (False, "Edge TTS: test runs only, no commercial licence")
    assert record_licence({"provider": "elevenlabs"})[1].startswith("ElevenLabs")


# ------------------------------------------------------------------------------------------------ i4 carousel key area
def _stack(monkeypatch, floor):
    import logging

    from PIL import Image

    from src import multi_format as mf
    gen = mf.MultiFormatGenerator()
    mf._render_state.key_floor = floor
    records = []
    handler = logging.Handler()
    handler.emit = records.append
    mf.log.addHandler(handler)
    try:
        gen._slide_text(Image.new("RGB", (1440, 1800)), None, 1440, 1800, "EXTREME DEPTHS",
                        "By one estimate, the city reaches approximately 280 feet (85 meters) deep.",
                        stat="APPROXIMATELY 280 FT DEEP", full=False, b_lines=3, h_spec=(84, 52),
                        figure_floor=4)
    finally:
        mf.log.removeHandler(handler)
        mf._render_state.key_floor = None
    return [r for r in records if r.levelname == "WARNING" and "taller than the key area" in r.getMessage()]


def test_i4_a_stack_inside_the_key_area_is_not_called_taller_than_it_when_only_the_photo_zone_gives_way(monkeypatch):
    """Dev Derinkuyu 2026-12-18, slide 4 (real copy): its stack lay 585 px inside the key area; the photo zone's band
    edge (the key floor) was what it did not clear, and the zone gave way. Four warnings said the text was taller."""
    assert _stack(monkeypatch, 1080) == []          # the band edge at 1440 wide: the zone gives way, no warning


def test_i4_a_stack_taller_than_the_key_area_is_still_reported(monkeypatch):
    from src import multi_format as mf
    monkeypatch.setattr(mf.MultiFormatGenerator, "KEY_TOP", 1100)   # a key area this stack cannot fit
    assert _stack(monkeypatch, None) != []
