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
