"""REL-LEDGER (2026-12-05): the content ledger and its gate (src/content_ledger.py), the additive migration, the
backfill, the hero planner's reuse check and the posting paths' calls."""
import json
import sqlite3
from datetime import UTC, datetime, timedelta
from pathlib import Path
from types import SimpleNamespace

import numpy as np
import pytest
from PIL import Image

from src import config, content_ledger as cl
from src.db import PipelineDatabase

NOW = datetime(2026, 12, 5, 12, 0, tzinfo=UTC)


def _photo(path: Path, seed: int, size=(640, 480)) -> Path:
    rng = np.random.default_rng(seed)
    small = rng.integers(0, 255, (12, 16, 3), dtype=np.uint8)   # coarse structure: a distinct perceptual hash
    Image.fromarray(small).resize(size, Image.Resampling.BICUBIC).save(path, quality=92)
    return path


def _topic(db, topic_id):
    with db._conn() as conn:
        conn.execute("INSERT OR IGNORE INTO topics (id, title) VALUES (?, ?)", (topic_id, topic_id))


CAPTION_A = ("Orbiting crews once steered by a vast desert landmark, long mistaken for a meteorite scar. Magma deep "
             "under the plateau pushed the rock into a dome that wind and water later carved into rings.\n\n"
             "#Geology #Desert\n\n📷 Images via Wikimedia Commons: A. Photographer (CC BY 2.0)")
CAPTION_B = ("A sealed chamber under the old city kept its frescoes bright for two thousand years, because no "
             "light or moving air reached the plaster until the excavators broke through in the spring.")


# ------------------------------------------------------------------ migration
OLD_SCHEMA = """
CREATE TABLE topics (id TEXT PRIMARY KEY, title TEXT NOT NULL, sub_theme TEXT, hook TEXT, location_json TEXT,
  key_facts_json TEXT, hashtags_json TEXT, meta_categories_json TEXT, status TEXT DEFAULT 'queued',
  priority INTEGER DEFAULT 0, times_published INTEGER DEFAULT 0, last_run_id TEXT, updated_at TEXT);
CREATE TABLE runs (run_id TEXT PRIMARY KEY, topic_id TEXT NOT NULL, status TEXT NOT NULL, script_payload_json TEXT,
  master_video_path TEXT, thumbnail_cover_path TEXT, thumbnail_grid_path TEXT, created_at TEXT NOT NULL,
  updated_at TEXT NOT NULL);
CREATE TABLE publications (id INTEGER PRIMARY KEY AUTOINCREMENT, topic_id TEXT NOT NULL, run_id TEXT NOT NULL,
  channel TEXT NOT NULL, status TEXT NOT NULL, response_payload_json TEXT, created_at TEXT NOT NULL);
INSERT INTO topics (id, title, status) VALUES ('t1', 'Old topic', 'published');
INSERT INTO runs VALUES ('r_old', 't1', 'published', '{}', NULL, NULL, NULL, '2026-11-01T00:00:00+00:00',
  '2026-11-01T00:00:00+00:00');
INSERT INTO publications (topic_id, run_id, channel, status, response_payload_json, created_at)
  VALUES ('t1', 'r_old', 'upload-post', 'published', '{}', '2026-11-01T00:00:00+00:00');
"""


def test_migration_adds_the_ledger_to_an_old_database_and_keeps_its_data(tmp_path):
    path = tmp_path / "old.db"
    conn = sqlite3.connect(path)
    conn.executescript(OLD_SCHEMA)
    conn.close()
    db = PipelineDatabase(db_path=path, topic_bank_file=tmp_path / "none.json")
    with db._conn() as conn:
        cols = {r["name"] for r in conn.execute("PRAGMA table_info(content_ledger)")}
        indexes = {r["name"] for r in conn.execute("PRAGMA index_list(content_ledger)")}
        assert conn.execute("SELECT COUNT(*) FROM publications").fetchone()[0] == 1
    assert {"post_key", "run_id", "topic_id", "kind", "platform", "item", "item_hash", "detail", "state",
            "booking_id", "posted_at", "recorded_at", "source"} <= cols
    assert {"idx_content_ledger_item", "idx_content_ledger_topic"} <= indexes
    assert db.get_run("r_old")["status"] == "published"
    cl.record(db, cl.PostPlan("t1", "reel", ["facebook"], run_id="r_old", caption=CAPTION_B), "published")
    again = PipelineDatabase(db_path=path, topic_bank_file=tmp_path / "none.json")   # idempotent: rows kept
    with again._conn() as conn:
        assert conn.execute("SELECT COUNT(*) FROM content_ledger").fetchone()[0] == 1


# ------------------------------------------------------------------ normalizing
def test_statement_hash_ignores_case_punctuation_and_spacing_but_not_numbers():
    a = cl.fact_hash("The ring is 40 kilometres across.")
    assert a == cl.fact_hash("  the RING is 40 kilometres   across ")
    assert a != cl.fact_hash("The ring is 50 kilometres across.")
    assert cl.fact_hash("It held 1,200 people") == cl.fact_hash("It held 1200 people")
    assert cl.fact_hash("It is 94.5 m deep") != cl.fact_hash("It is 945 m deep")


def test_caption_normalization_drops_credits_hashtags_emoji_and_links():
    plain = cl.normalize_caption(CAPTION_A)
    assert "wikimedia" not in plain and "geology" not in plain and "#" not in plain
    other = CAPTION_A.upper().replace(".", "!").replace("#Geology #Desert", "#Rocks") + " 🌍 https://example.org/x"
    assert cl.caption_hash(other) == cl.caption_hash(CAPTION_A)


# ------------------------------------------------------------------ the caption gate
def test_identical_caption_on_another_post_is_refused_with_the_reason(db):
    _topic(db, "t1")
    _topic(db, "t2")
    cl.record(db, cl.PostPlan("t1", "reel", ["facebook", "instagram"], run_id="ra", caption=CAPTION_A), "published")
    v = cl.check(db, cl.PostPlan("t2", "carousel", ["instagram"], run_id="rb",
                                 caption=CAPTION_A.replace("#Geology", "#Other")), now=NOW)
    assert not v.ok
    assert "repeats word for word the caption of the Reel of ra" in str(v)


def test_near_identical_caption_is_refused_and_a_fresh_one_passes(db):
    _topic(db, "t1")
    cl.record(db, cl.PostPlan("t1", "reel", ["facebook"], run_id="ra", caption=CAPTION_A), "published")
    edited = CAPTION_A.replace("Orbiting crews once steered by", "Space crews used to steer by")
    v = cl.check(db, cl.PostPlan("t1", "reel", ["facebook"], run_id="rb", caption=edited), now=NOW)
    assert not v.ok and "nearly repeats" in str(v)
    assert v.conflicts[0]["similarity"] >= config.CAPTION_NEAR_DUPLICATE
    assert cl.check(db, cl.PostPlan("t1", "reel", ["facebook"], run_id="rc", caption=CAPTION_B), now=NOW).ok


def test_a_post_is_never_a_repeat_of_itself_and_short_captions_are_not_compared(db):
    _topic(db, "t1")
    plan = cl.PostPlan("t1", "reel", ["facebook", "instagram"], run_id="ra", caption=CAPTION_A)
    cl.record(db, plan, "booked")
    assert cl.check(db, plan, now=NOW).ok                       # its booking re-checked at the slot, or a retry
    cl.record(db, cl.PostPlan("t1", "story", ["instagram"], run_id="rx", caption="Tap for more"), "published")
    assert cl.check(db, cl.PostPlan("t1", "story", ["instagram"], run_id="ry", caption="Tap for more"), now=NOW).ok


def test_a_separate_cross_post_with_the_same_caption_is_refused(db):
    _topic(db, "t1")
    cl.record(db, cl.PostPlan("t1", "reel", ["facebook", "instagram"], run_id="ra", caption=CAPTION_A), "published")
    tiktok = cl.PostPlan("t1", "reel", ["tiktok"], run_id="ra", post_key="ra:reel:tiktok", caption=CAPTION_A)
    assert not cl.check(db, tiktok, now=NOW).ok


def test_caption_threshold_separates_the_measured_classes():
    """Pinned to the development measure (docs/reviews/rel-ledger-2026-12-05): different topics scored at most 0.27,
    fresh captions of the same topic sharing one fact sentence at most 0.48, repeats 1.0."""
    assert 0.48 < config.CAPTION_NEAR_DUPLICATE < 1.0
    shared = "geological surveys record the feature at 40 kilometres across though satellites describe almost 50"
    a = cl.normalize_caption("Swipe through the layers of the great eye. " + shared + ". What looks otherworldly?")
    b = cl.normalize_caption("A colossal dome was once taken for a crater. " + shared + ". By one estimate thousands "
                             "of stone tools lie around it, left by hunters who camped by its rings for millennia.")
    assert cl.caption_similarity(a, b) < config.CAPTION_NEAR_DUPLICATE


# ------------------------------------------------------------------ the fact gate
FACT_1 = "The ring is 40 kilometres across."
FACT_2 = "Its rocks cooled between 94 and 104 million years ago."
FACT_3 = "By one estimate it is 50 kilometres across."


def test_a_text_post_cannot_state_a_fact_a_reel_stated_on_the_same_platform(db):
    _topic(db, "t1")
    cl.record(db, cl.PostPlan("t1", "reel", ["facebook", "instagram"], run_id="ra", facts=[FACT_1]), "published")
    text = cl.PostPlan("t1", "fb_text", ["facebook"], post_key="text-1", facts=["the ring is 40 kilometres ACROSS"])
    v = cl.check(db, text, now=NOW)
    assert not v.ok and "was already stated by the Reel of ra (posted on Facebook" in str(v)
    assert cl.check(db, cl.PostPlan("t1", "fb_text", ["facebook"], post_key="text-2", facts=[FACT_2]), now=NOW).ok


def test_the_fact_gate_is_per_platform_and_reels_own_their_facts(db):
    _topic(db, "t1")
    cl.record(db, cl.PostPlan("t1", "reel", ["instagram"], run_id="ra", facts=[FACT_1]), "published")
    assert cl.check(db, cl.PostPlan("t1", "fb_text", ["facebook"], post_key="text-1", facts=[FACT_1]), now=NOW).ok
    cl.record(db, cl.PostPlan("t1", "fb_text", ["facebook"], post_key="text-1", facts=[FACT_2]), "published")
    assert cl.check(db, cl.PostPlan("t1", "reel", ["facebook"], run_id="rb", facts=[FACT_2]), now=NOW).ok
    photo = cl.PostPlan("t1", "fb_photo", ["facebook"], post_key="card-1", facts=[FACT_2])
    assert not cl.check(db, photo, now=NOW).ok                   # text and photo posts: one use across the page


def test_fact_window_and_a_cancelled_booking_free_the_fact(db, monkeypatch):
    _topic(db, "t1")
    cl.record(db, cl.PostPlan("t1", "fb_text", ["facebook"], post_key="old", facts=[FACT_1]), "published",
              at=NOW - timedelta(days=40))
    text = cl.PostPlan("t1", "fb_text", ["facebook"], post_key="new", facts=[FACT_1])
    assert not cl.check(db, text, now=NOW).ok                     # default 0: never again
    monkeypatch.setattr(config, "CONTENT_FACT_REUSE_DAYS", 30.0)
    assert cl.check(db, text, now=NOW).ok
    monkeypatch.setattr(config, "CONTENT_FACT_REUSE_DAYS", 0.0)
    db.create_run("rb", "01_topic")
    booking = db.add_scheduled_post("rb", "story", NOW.isoformat(), [])
    cl.record(db, cl.PostPlan("t1", "fb_text", ["facebook"], post_key="booked", facts=[FACT_2]), "booked",
              booking_id=booking)
    later = cl.PostPlan("t1", "fb_text", ["facebook"], post_key="later", facts=[FACT_2])
    assert not cl.check(db, later, now=NOW).ok                    # held while the booking is open
    db.cancel_photo_booking(booking)
    assert cl.check(db, later, now=NOW).ok                        # a cancelled booking holds nothing


def test_the_fact_key_survives_a_sheet_rebuild_that_renumbers_ids(db):
    _topic(db, "t1")
    old_sheet = {"built_at": "2026-10-01", "facts": [{"id": "fact-1", "statement": FACT_1}]}
    new_sheet = {"built_at": "2026-12-01", "facts": [{"id": "fact-7", "statement": FACT_1},
                                                     {"id": "fact-1", "statement": FACT_2}]}
    payload = {"final_fact_audits": [{"where": "[narration]", "fact_ids": ["fact-1"]}]}
    facts = cl.run_facts(payload, old_sheet, "2026-11-01T00:00:00+00:00")
    cl.record(db, cl.PostPlan("t1", "reel", ["facebook"], run_id="ra", facts=facts["reel"]), "published")
    assert [f["id"] for f in cl.unused_facts(db, "t1", "facebook", sheet=new_sheet)] == ["fact-1"]
    assert cl.run_facts(payload, new_sheet, "2026-11-01T00:00:00+00:00") == {}   # never read through renumbered ids


def test_unused_facts_lists_the_next_verified_facts_in_sheet_order(db):
    _topic(db, "t1")
    sheet = {"facts": [{"id": "fact-1", "statement": FACT_1}, {"id": "fact-2", "statement": FACT_2},
                       {"id": "fact-3", "statement": FACT_3, "disputed": True, "hedge": "by one estimate"}]}
    cl.record(db, cl.PostPlan("t1", "reel", ["facebook"], run_id="ra", facts=[FACT_1]), "published")
    assert [f["id"] for f in cl.unused_facts(db, "t1", "facebook", sheet=sheet)] == ["fact-2"]
    assert [f["id"] for f in cl.unused_facts(db, "t1", "facebook", sheet=sheet, include_disputed=True)] == [
        "fact-2", "fact-3"]
    assert [f["id"] for f in cl.unused_facts(db, "t1", "instagram", sheet=sheet)] == ["fact-1", "fact-2"]
    assert cl.unused_facts(db, "t1", "facebook", sheet=sheet)[0]["hash"] == cl.fact_hash(FACT_2)


def test_run_facts_reads_each_surface_into_its_post_kind():
    sheet = {"facts": [{"id": "fact-1", "statement": FACT_1}, {"id": "fact-2", "statement": FACT_2},
                       {"id": "fact-3", "statement": FACT_3}]}
    payload = {"final_fact_audits": [{"where": "[title]", "fact_ids": ["fact-1"]},
                                     {"where": "[story]", "fact_ids": ["fact-2"]},
                                     {"where": "[slide]", "fact_ids": ["fact-3"]},
                                     {"where": "[carousel caption]", "fact_ids": ["fact-2"]},
                                     {"where": "[caption]", "fact_ids": ["fact-9"]}]}
    assert cl.run_facts(payload, sheet) == {"reel": [FACT_1], "story": [FACT_2], "carousel": [FACT_3, FACT_2]}
    traced = {"sentence_trace": [{"fact_ids": ["fact-2", "fact-1"]}]}
    assert cl.run_facts(traced, sheet) == {"reel": [FACT_2, FACT_1]}


# ------------------------------------------------------------------ the photo gate
def test_a_photo_shown_by_another_run_is_refused_within_the_window(db, tmp_path):
    _topic(db, "t1")
    hero = _photo(tmp_path / "hero.jpg", 1)
    resized = tmp_path / "hero_small.png"
    Image.open(hero).resize((320, 240)).save(resized)               # the same photograph, other bytes
    cl.record(db, cl.PostPlan("t1", "reel", ["facebook"], run_id="ra", photos=[str(hero)]), "published",
              at=NOW - timedelta(days=10))
    v = cl.check(db, cl.PostPlan("t1", "carousel", ["instagram"], run_id="rb", photos=[str(resized)]), now=NOW)
    assert not v.ok and "was shown by the Reel of ra" in str(v) and "90 days" in str(v)
    other = _photo(tmp_path / "other.jpg", 2)
    assert cl.check(db, cl.PostPlan("t1", "carousel", ["instagram"], run_id="rb", photos=[str(other)]), now=NOW).ok
    assert cl.check(db, cl.PostPlan("t1", "carousel", ["instagram"], run_id="rb", photos=[str(hero)]),
                    now=NOW + timedelta(days=81)).ok             # 91 days after it was shown


def test_a_reel_and_its_own_companions_share_photos_but_a_photo_card_does_not(db, tmp_path):
    _topic(db, "t1")
    hero = _photo(tmp_path / "hero.jpg", 3)
    cl.record(db, cl.PostPlan("t1", "reel", ["facebook"], run_id="ra", photos=[str(hero)]), "published")
    assert cl.check(db, cl.PostPlan("t1", "story", ["facebook"], run_id="ra", photos=[str(hero)]), now=NOW).ok
    assert cl.check(db, cl.PostPlan("t1", "carousel", ["facebook"], run_id="ra", photos=[str(hero)]), now=NOW).ok
    card = cl.PostPlan("t1", "fb_photo", ["facebook"], run_id="ra", post_key="ra:card", photos=[str(hero)])
    assert not cl.check(db, card, now=NOW).ok


def test_a_prepared_copy_is_compared_as_its_original(db, tmp_path):
    from src.lineage import record_derived
    _topic(db, "t1")
    original = _photo(tmp_path / "07_commons.jpg", 4)
    with Image.open(original) as im:
        im.crop((90, 0, 550, 480)).resize((900, 940)).save(tmp_path / "07_crop.png")   # cropped: hashes drift
    record_derived(tmp_path / "07_crop.png", [original], "text_crop")
    assert cl.root_photo(tmp_path / "07_crop.png") == original
    cl.record(db, cl.PostPlan("t1", "reel", ["facebook"], run_id="ra", photos=[str(tmp_path / "07_crop.png")]),
              "published")
    assert cl.photo_in_use(db, original, run_id="rb") is not None and "07_commons.jpg" in cl.photo_in_use(
        db, original, run_id="rb")
    assert cl.photo_in_use(db, original, run_id="ra") is None        # its own run's family


def test_the_hero_planner_takes_the_next_photo_not_in_use(tmp_path):
    from src.hero_photo import pick
    stills = [_photo(tmp_path / f"0{i}_commons.jpg", 10 + i) for i in range(1, 4)]
    used = {stills[0]}
    chosen = pick(stills, None, avoid=lambda p: "shown last week" if p in used else None)
    assert chosen != stills[0] and chosen in stills
    everything = pick(stills, None, avoid=lambda p: "shown")         # all in use: nothing passed over
    assert everything in stills


# ------------------------------------------------------------------ writing
def test_record_is_idempotent_and_publishing_promotes_the_booked_rows(db):
    _topic(db, "t1")
    db.create_run("ra", "01_topic")
    booking = db.add_scheduled_post("ra", "reel", NOW.isoformat(), [])
    plan = cl.PostPlan("t1", "reel", ["facebook", "instagram"], run_id="ra", facts=[FACT_1], caption=CAPTION_B)
    assert cl.record(db, plan, "booked", booking_id=booking) == 4
    assert cl.record(db, plan, "booked", booking_id=booking) == 0
    assert cl.record(db, plan, "published") == 4
    with db._conn() as conn:
        rows = conn.execute("SELECT state, booking_id FROM content_ledger").fetchall()
    assert {(r["state"], r["booking_id"]) for r in rows} == {("published", booking)}


def test_unknown_kind_and_keyless_posts_are_refused():
    with pytest.raises(ValueError):
        cl.PostPlan("t1", "tweet", ["x"], run_id="r")
    with pytest.raises(ValueError):
        cl.PostPlan("t1", "fb_text", ["facebook"])


# ------------------------------------------------------------------ backfill
def _run_with_records(db, tmp_path, run_id, caption, hero_seed):
    run_dir = tmp_path / run_id
    run_dir.mkdir()
    hero = _photo(run_dir / "hero_source.jpg", hero_seed)
    (run_dir / "still_layout.json").write_text(json.dumps(
        {"thumbnail_cover.jpg": {"kind": "cover", "recipe": {"hero": str(hero)}}}), encoding="utf-8")
    (run_dir / "master.mp4").write_bytes(b"0")
    db.create_run(run_id, "01_topic")
    db.update_run(run_id, "published", master_video_path=str(run_dir / "master.mp4"),
                  script_payload={"topic_id": "01_topic", "caption": caption,
                                  "carousel_caption": caption + " Swipe on."})
    return run_dir, hero


def test_backfill_records_earlier_publications_once(db, tmp_path):
    _, hero = _run_with_records(db, tmp_path, "r_pub", CAPTION_A, 21)
    _run_with_records(db, tmp_path, "r_dry", CAPTION_B, 22)
    db.record_publication("01_topic", "r_pub", "upload-post", "published", {"platforms": ["facebook", "instagram"]})
    db.record_publication("01_topic", "r_pub", "facebook:cover", "published", {})
    db.record_publication("01_topic", "r_pub", "upload-post:carousel", "published", {"platforms": ["instagram"]})
    db.record_publication("01_topic", "r_dry", "dry-run", "simulated", {})
    assert cl.backfill(db) > 0
    assert cl.backfill(db) == 0                                       # once per database
    with db._conn() as conn:
        rows = [dict(r) for r in conn.execute("SELECT run_id, kind, platform, item, source FROM content_ledger")]
    assert {r["run_id"] for r in rows} == {"r_pub"}
    assert {(r["kind"], r["platform"]) for r in rows} == {("reel", "facebook"), ("reel", "instagram"),
                                                          ("carousel", "instagram")}
    assert {r["source"] for r in rows} == {"backfill"}
    assert cl.photo_in_use(db, hero, run_id="r_next") is not None
    v = cl.check(db, cl.PostPlan("01_topic", "reel", ["facebook"], run_id="r_next", caption=CAPTION_A), now=NOW)
    assert not v.ok


# ------------------------------------------------------------------ the posting paths
def test_the_release_gate_refuses_a_reel_repeating_another_post(db, tmp_path):
    import main
    from src.release import ReleaseBlocked
    _run_with_records(db, tmp_path, "r_first", CAPTION_A, 31)
    cl.record(db, cl.run_plan(db, "r_first", "reel", ["facebook", "instagram"]), "published")
    _run_with_records(db, tmp_path, "r_again", CAPTION_A, 32)
    fake = _coordinator_stub(db, [])
    with pytest.raises(ReleaseBlocked, match="^the Facebook caption of this Reel repeats word for word"):
        main.PipelineCoordinator._ledger_gate(fake, db.get_run("r_again"))
    _run_with_records(db, tmp_path, "r_fresh", CAPTION_B, 33)
    main.PipelineCoordinator._ledger_gate(fake, db.get_run("r_fresh"))   # passes


def test_a_published_reel_and_carousel_are_recorded_by_the_publisher(db, tmp_path):
    from unittest.mock import MagicMock
    from src.publisher import MetaPublisher
    _run_with_records(db, tmp_path, "r1", CAPTION_B, 41)
    pub = MagicMock()
    pub.name, pub.platforms = "a", ("facebook", "instagram")
    pub.publish.return_value = {"status": "published"}
    envelope = {"run_id": "r1", "topic_id": "01_topic", "platforms": ["facebook", "instagram"],
                "metadata": {"title": "T", "caption": CAPTION_A}}
    res = MetaPublisher(db, [pub]).publish_reel(envelope)
    assert res["status"] == "published"
    with db._conn() as conn:
        rows = conn.execute("SELECT platform, item, state FROM content_ledger WHERE kind = 'reel'").fetchall()
    assert {(r["platform"], r["item"], r["state"]) for r in rows} >= {
        ("facebook", "caption", "published"), ("instagram", "caption", "published"), ("facebook", "photo", "published")}
    # the caption as sent, not the script's
    assert not cl.check(db, cl.PostPlan("01_topic", "carousel", ["facebook"], run_id="r9", caption=CAPTION_A)).ok


# ------------------------------------------------------------------ round 2: new versions and settled bookings
def _booked_version(db, tmp_path, run_id, booking_kind="reel"):
    """A version of the topic booked with everything it says and shows recorded, as _schedule_run records it."""
    _run_with_records(db, tmp_path, run_id, CAPTION_A, 51)
    db.update_run(run_id, "scheduled")
    booking = db.add_scheduled_post(run_id, booking_kind, NOW.isoformat(), [])
    plan = cl.run_plan(db, run_id, "reel", ["facebook", "instagram"])
    plan.facts = [FACT_1]
    cl.record(db, plan, "booked", booking_id=booking)
    return booking


def _new_version_verdict(db, tmp_path, run_id):
    """The next version of the same topic: same caption, same hero photo (it was made from the same records)."""
    run_dir = tmp_path / run_id
    run_dir.mkdir()
    hero = run_dir / "hero_source.jpg"
    hero.write_bytes((tmp_path / "r_v1" / "hero_source.jpg").read_bytes())
    (run_dir / "still_layout.json").write_text(json.dumps(
        {"thumbnail_cover.jpg": {"recipe": {"hero": str(hero)}}}), encoding="utf-8")
    (run_dir / "master.mp4").write_bytes(b"0")
    db.create_run(run_id, "01_topic")
    db.update_run(run_id, "approved", master_video_path=str(run_dir / "master.mp4"),
                  script_payload={"topic_id": "01_topic", "caption": CAPTION_A})
    plan = cl.run_plan(db, run_id, "reel", ["facebook", "instagram"])
    return cl.check(db, plan, now=NOW), cl.photo_in_use(db, hero, run_id=run_id)


def test_a_booked_version_blocks_another_run_while_it_holds(db, tmp_path):
    _booked_version(db, tmp_path, "r_v1")
    verdict, in_use = _new_version_verdict(db, tmp_path, "r_v2")
    assert not verdict.ok and in_use                  # the control: a live booking of another run does hold


@pytest.mark.parametrize("how", ["make a new version", "regenerate", "rejected", "failed", "timeout",
                                 "simulated"])
def test_a_new_version_is_never_refused_by_its_superseded_unpublished_version(db, tmp_path, how):
    booking = _booked_version(db, tmp_path, "r_v1")
    if how == "make a new version":               # main.prepare_new_version: bookings cancelled, run "regenerate"
        assert db.cancel_reel_bookings("r_v1", "replaced by a new version") == 1
        db.update_run("r_v1", "regenerate")
    else:                                         # the version sent back while its booking is still on the books
        db.update_run("r_v1", how)
    assert db.booking_open(booking) == (how != "make a new version")
    verdict, in_use = _new_version_verdict(db, tmp_path, "r_v2")
    assert verdict.ok, str(verdict)
    assert in_use is None                         # the hero planner may use the same photo again
    sheet = {"facts": [{"id": "fact-1", "statement": FACT_1}]}
    assert [f["id"] for f in cl.unused_facts(db, "01_topic", "facebook", sheet=sheet)] == ["fact-1"]


@pytest.mark.parametrize("status", ["cancelled", "failed", "expired"])
def test_a_settled_booking_frees_its_rows(db, tmp_path, status):
    booking = _booked_version(db, tmp_path, "r_v1")
    assert not _new_version_verdict(db, tmp_path, "r_v2")[0].ok
    db.update_scheduled_post(booking, status, detail={"reason": "test"})
    verdict, in_use = _new_version_verdict(db, tmp_path, "r_v3")
    assert verdict.ok and in_use is None


def test_a_published_version_still_blocks_a_new_one(db, tmp_path):
    _booked_version(db, tmp_path, "r_v1")
    cl.record_published(db, "r_v1", "reel", ["facebook", "instagram"])
    db.update_run("r_v1", "rejected")             # whatever its run says later: it went out
    verdict, _ = _new_version_verdict(db, tmp_path, "r_v2")
    assert not verdict.ok


def test_a_resumed_rerender_of_the_same_run_is_its_own_post(db, tmp_path):
    _booked_version(db, tmp_path, "r_v1")
    plan = cl.run_plan(db, "r_v1", "reel", ["facebook", "instagram"])
    assert cl.check(db, plan, now=NOW).ok         # Re-render (resume) keeps the run id: its own rows


# ------------------------------------------------------------------ round 3 (review F1-F4)
# The real dev pair (damascus_steel_nanotubes, 2026-10-25): the carousel caption paraphrases its own Reel's (0.67)
DAMASCUS_REEL = (
    "Damascus steel is characterized by distinctive surface patterns reminiscent of flowing water. ⚔️\n\n"
    "From the 3rd century to the 17th century, ingots of wootz steel were shipped from South India to production "
    "centers across the Middle East. Although imported steel was forged into swords within Damascus, there is no "
    "evidence of local crucible steel smelting in the city. The crucible steel-making techniques used to produce the "
    "material were originally developed in India and Sri Lanka.\n\nWhat ancient manufacturing technique do you find "
    "most impressive? 🤔\n\n#DamascusSteel #AncientMetallurgy #CrucibleSteel #SyrianHistory")
DAMASCUS_CAROUSEL = (
    "Swipe through to uncover the forensic science behind historical crucible steel. ⚔️\n\nAlthough imported steel "
    "was forged into swords within Damascus, there is no evidence of local crucible steel smelting in the city. From "
    "the 3rd century to the 17th century, ingots of wootz steel were shipped from South India to production centers "
    "across the Middle East.\n\nWhich ancient metallurgical feat surprises you most? 🤔\n\n#DamascusSteel "
    "#AncientMetallurgy #CrucibleSteel #SyrianHistory")


def test_a_carousel_caption_may_paraphrase_its_own_reel_but_not_another_runs(db):
    _topic(db, "t1")
    assert cl.caption_similarity(cl.normalize_caption(DAMASCUS_REEL),
                                 cl.normalize_caption(DAMASCUS_CAROUSEL)) > config.CAPTION_NEAR_DUPLICATE
    cl.record(db, cl.PostPlan("t1", "reel", ["facebook", "instagram"], run_id="r1", caption=DAMASCUS_REEL), "booked")
    own = cl.PostPlan("t1", "carousel", ["facebook", "instagram"], run_id="r1", caption=DAMASCUS_CAROUSEL)
    assert cl.check(db, own, now=NOW).ok                          # its own Reel: one family
    other = cl.PostPlan("t1", "carousel", ["facebook", "instagram"], run_id="r2", caption=DAMASCUS_CAROUSEL)
    assert not cl.check(db, other, now=NOW).ok                    # another run's Reel: a repeat


def test_an_unreadable_row_is_skipped_and_the_others_still_hold(db):
    _topic(db, "t1")
    cl.record(db, cl.PostPlan("t1", "reel", ["facebook"], run_id="ra", caption=CAPTION_A), "published")
    cl.record(db, cl.PostPlan("t1", "reel", ["facebook"], run_id="rx", caption=CAPTION_B), "published")
    with db._conn() as conn:
        conn.execute("UPDATE content_ledger SET detail = '{not json' WHERE run_id = 'rx'")
    assert len(cl._live_rows(db, "caption")) == 1
    assert cl.check(db, cl.PostPlan("t1", "reel", ["facebook"], run_id="rb", caption=CAPTION_B), now=NOW).ok
    assert not cl.check(db, cl.PostPlan("t1", "reel", ["facebook"], run_id="rc", caption=CAPTION_A), now=NOW).ok


def _coordinator_stub(db, alerts):
    """PipelineCoordinator's ledger methods on a stand-in: its db, platforms and _alert (a list's append)."""
    import main
    fake = SimpleNamespace(db=db, _alert=lambda text, **kw: alerts.append((text, kw)),
                           _ledger_platforms=lambda: ["facebook", "instagram"],
                           _carousel_words=lambda *a, **k: ("Carousel: in its slot", ""))
    for name in ("_ledger_gate", "_ledger_check", "_ledger_error", "_episode_action", "_book_tiktok"):
        setattr(fake, name, getattr(main.PipelineCoordinator, name).__get__(fake))
    return fake


@pytest.mark.parametrize("error", [sqlite3.OperationalError("database is locked"),
                                   sqlite3.DatabaseError("database disk image is malformed"),
                                   OSError("cannot identify image file"), TypeError("unhashable type: 'list'")])
def test_the_gate_fails_open_on_an_internal_error_with_one_notice(db, tmp_path, monkeypatch, error):
    monkeypatch.setattr(config, "TELEGRAM_CLEAN_CHAT", True)      # the item fields reach the stand-in
    _run_with_records(db, tmp_path, "r1", CAPTION_A, 61)
    alerts = []
    fake = _coordinator_stub(db, alerts)

    def broken(*a, **k):
        raise error
    monkeypatch.setattr(cl, "_live_rows", broken)
    fake._ledger_gate(db.get_run("r1"))                           # no raise: the Reel goes on
    fake._ledger_gate(db.get_run("r1"))
    needs = [t for t, kw in alerts if kw.get("key") == "ledger-error:r1"]
    assert needs and "Repeat check skipped" in needs[0] and "goes on without it" in needs[0]
    assert all(kw.get("replace") for t, kw in alerts)             # one item per run, replaced, never piled up
    assert all(kw.get("actions") == [{"text": "🗓️ Posting", "callback_data": f"cpost:{db.run_key('r1')}"}]
               for t, kw in alerts)                               # what can be done: its Posting page


def test_a_real_refusal_still_holds_and_reads_once(db, tmp_path):
    from src.release import ReleaseBlocked
    _run_with_records(db, tmp_path, "r_first", CAPTION_A, 71)
    cl.record(db, cl.run_plan(db, "r_first", "reel", ["facebook", "instagram"]), "published")
    _run_with_records(db, tmp_path, "r_again", CAPTION_A, 72)
    fake = _coordinator_stub(db, [])
    with pytest.raises(ReleaseBlocked) as caught:
        fake._ledger_gate(db.get_run("r_again"))
    text = str(caught.value)
    assert "Not posted" not in text                              # _blocked_reply adds it once (review F3)
    assert "the Facebook caption of this Reel repeats word for word" in text
    assert "Make a new version writes a new caption" in text
    assert "facebook" not in text.replace("Facebook", "")       # display names only
    assert text.count("2026") <= 1                               # one date (the run's label carries it)


def test_a_photo_refusal_names_when_it_frees_and_the_booking_to_cancel(db, tmp_path):
    _topic(db, "t1")
    hero = _photo(tmp_path / "hero.jpg", 81)
    db.create_run("ra", "01_topic")
    booking = db.add_scheduled_post("ra", "reel", NOW.isoformat(), [])
    cl.record(db, cl.PostPlan("t1", "reel", ["facebook"], run_id="ra", photos=[str(hero)]), "booked",
              booking_id=booking, at=NOW)
    v = cl.check(db, cl.PostPlan("t1", "carousel", ["instagram"], run_id="rb", photos=[str(hero)]), now=NOW)
    assert "it can be shown again from 5 Mar 2027" in str(v) and "or once that booking is cancelled" in str(v)


def test_book_followers_books_the_companions_unchecked_on_an_error(db, tmp_path, monkeypatch):
    import main
    monkeypatch.setattr(config, "TELEGRAM_CLEAN_CHAT", True)
    run_dir, _ = _run_with_records(db, tmp_path, "r1", CAPTION_A, 91)
    (run_dir / "carousel").mkdir(exist_ok=True)
    _photo(run_dir / "carousel" / "carousel_slide_01.jpg", 92)
    db.update_run("r1", "scheduled")
    alerts = []
    fake = _coordinator_stub(db, alerts)

    def broken(*a, **k):
        raise sqlite3.OperationalError("database is locked")
    monkeypatch.setattr(cl, "_live_rows", broken)
    lines = main.PipelineCoordinator._book_followers(fake, "r1", run_dir, NOW)
    assert any("Carousel" in x for x in lines)
    assert [p["kind"] for p in db.list_scheduled_posts(("pending", "waiting"), run_id="r1")] == ["carousel"]
    assert any(kw.get("key") == "ledger-error:r1" for _, kw in alerts)


def test_the_backfill_tries_an_errored_run_again_at_the_next_start(db, tmp_path, monkeypatch):
    _run_with_records(db, tmp_path, "r_pub", CAPTION_A, 95)
    db.record_publication("01_topic", "r_pub", "upload-post", "published", {"platforms": ["facebook"]})
    real = cl.run_plans

    def broken(*a, **k):
        raise OSError("records unreadable for now")
    monkeypatch.setattr(cl, "run_plans", broken)
    assert cl.backfill(db) == 0
    assert json.loads(db.get_setting(cl.BACKFILL_RETRY_KEY)) == [["r_pub", "reel"]]
    monkeypatch.setattr(cl, "run_plans", real)
    assert cl.backfill(db) > 0                                    # the next start
    assert json.loads(db.get_setting(cl.BACKFILL_RETRY_KEY)) == []
    assert cl.backfill(db) == 0


def test_check_time_at_forty_thousand_rows(db, tmp_path):
    """Review F4c: 20,000 caption rows and 20,000 photo rows. Reported, with a generous ceiling."""
    import time
    _topic(db, "t1")
    rng = np.random.default_rng(5)
    words = [f"w{i}" for i in range(3000)]
    with db._conn() as conn:
        for i in range(20000):
            text = " ".join(rng.choice(words, 40))
            conn.execute("INSERT INTO content_ledger (post_key, run_id, topic_id, kind, platform, item, item_hash, "
                         "detail, state, posted_at, recorded_at) VALUES (?, ?, 't1', 'reel', 'facebook', 'caption', ?,"
                         " ?, 'published', ?, ?)", (f"c{i}:reel", f"c{i}", f"h{i}", json.dumps({"text": text}),
                                                    NOW.isoformat(), NOW.isoformat()))
            bits = int(rng.integers(0, 2 ** 62))
            conn.execute("INSERT INTO content_ledger (post_key, run_id, topic_id, kind, platform, item, item_hash, "
                         "detail, state, posted_at, recorded_at) VALUES (?, ?, 't1', 'reel', 'facebook', 'photo', ?,"
                         " ?, 'published', ?, ?)", (f"p{i}:reel", f"p{i}", f"s{i}",
                                                    json.dumps({"source_sha256": f"s{i}", "phash": f"{bits:016x}",
                                                                "dhash": f"{bits ^ 0xFFFF:016x}"}),
                                                    NOW.isoformat(), NOW.isoformat()))
    photos = [str(_photo(tmp_path / f"c{i}.jpg", 200 + i)) for i in range(10)]
    plan = cl.PostPlan("t1", "carousel", ["facebook", "instagram"], run_id="new", caption=CAPTION_B, photos=photos)
    started = time.perf_counter()
    assert cl.check(db, plan, now=NOW).ok
    took = time.perf_counter() - started
    print(f"check, 10 photos + 2 captions against 40,000 rows: {took:.2f} s")
    assert took < 30
