"""
tests/test_doc_adaptive_length.py
=================================
doc-adaptive (operator ruling 2026-12-20): the 16:9 documentary's length is adaptive and configurable.

1. DOC_TARGET_MINUTES (8:00, preferred), DOC_FLOOR_MINUTES (4:00) and DOC_MAX_MINUTES (12:00) are settings; the length
   is min(cap, facts, pictures), made at or over the floor, never padded, and a documentary under the target says why
   and what would reach it on its progress card.
2. Approved archive film (assets/<topic>/footage/, never pending/) is measured as picture supply at the segment the
   footage ingest cuts from each clip, within FOOTAGE_MAX_SHARE, and counted once the 16:9 cut shows footage (it shows
   none yet: until then the card lists the clips as not counted).
3. A documentary candidate's (a topic with a deep sheet) nightly photo refresh aims at what DOC_TARGET_MINUTES needs;
   the photo screens show "documentary: N of M photos"; the Reel's pool decisions are unchanged.
4. The nightly intake searches archive film for documentary candidates; what it finds waits in pending/.
"""
import contextlib
import copy
import json
import os
import subprocess
import sys
from datetime import UTC, datetime, timedelta
from pathlib import Path
from types import SimpleNamespace

import pytest

from src import config
from src import documentary_length as dl

ROOT = Path(__file__).resolve().parents[1]


def _tonight(monkeypatch, module):
    """Tonight's pass at 03:30, inside the documentary's window before a 07:00 run (rc88 ruling D), with the disk room
    its intake keeps (R2). Returns the time."""
    from src import local_time
    at = datetime.now(local_time.zone()).replace(hour=3, minute=30, second=0, microsecond=0).astimezone(UTC)
    monkeypatch.setattr(config, "DAILY_RUN_TIME", "07:00")
    monkeypatch.setattr(module, "_now", lambda: at)
    monkeypatch.setattr(module.shutil, "disk_usage", lambda path: SimpleNamespace(free=100 * 2 ** 30))
    return at


@pytest.fixture
def night(monkeypatch):
    from src import asset_pipeline
    return _tonight(monkeypatch, asset_pipeline)


# ---------------------------------------------------------------------------------------------- 1. settings, length

def test_the_length_settings_default_to_8_4_and_12_minutes():
    assert (config.DOC_TARGET_MINUTES, config.DOC_FLOOR_MINUTES, config.DOC_MAX_MINUTES) == (8.0, 4.0, 12.0)
    assert (dl.target_minutes(), dl.floor_minutes(), dl.max_minutes()) == (8.0, 4.0, 12.0)


def _settings(env):
    code = ("from src import config; print(config.DOC_TARGET_MINUTES, config.DOC_FLOOR_MINUTES, "
            "config.DOC_MAX_MINUTES)")
    full = {k: v for k, v in os.environ.items() if not k.startswith("DOC_")}
    out = subprocess.run([sys.executable, "-c", code], cwd=ROOT, env={**full, **env}, capture_output=True,
                         text=True, timeout=120, check=True)
    return tuple(float(x) for x in out.stdout.split()[-3:])


def test_the_length_settings_are_read_from_the_environment_and_kept_in_order():
    assert _settings({"DOC_TARGET_MINUTES": "10", "DOC_FLOOR_MINUTES": "6", "DOC_MAX_MINUTES": "14"}) == (10, 6, 14)
    # a target under the floor is the floor; a floor over the cap is the cap; a target over the cap is the cap
    assert _settings({"DOC_TARGET_MINUTES": "3", "DOC_FLOOR_MINUTES": "5"}) == (5, 5, 12)
    assert _settings({"DOC_FLOOR_MINUTES": "20", "DOC_MAX_MINUTES": "10"}) == (10, 10, 10)


def test_a_documentary_between_the_floor_and_the_target_is_made_and_says_what_reaches_the_target():
    p = dl.plan(31, 34, 3)                           # 34 x 7.5 s + 3 x 9 s = 282 s; 31 facts support 6:53
    assert p.documentary and p.below_target and p.limited_by == "pictures"
    assert dl.clock(p.minutes) == "4:42"
    assert p.words == round(282 / 60 * 140)          # written to what the supply carries, never to 8:00 (no padding)
    assert p.target_note() == "4:42, limited by pictures: 8:00 needs 27 more photos and 5 more verified facts"
    assert "Under the 8:00 target: 4:42, limited by pictures" in p.status()
    assert p.status().startswith(p.summary())
    # the writer's prompt line (summary) carries no operator note
    assert "needs" not in p.summary() and "target" not in p.summary()


def test_at_or_over_the_target_there_is_no_note_and_facts_limited_names_its_facts():
    assert dl.plan(54, 200, 3).target_note() == "" and dl.plan(54, 200, 3).status() == dl.plan(54, 200, 3).summary()
    p = dl.plan(27, 200, 3)                          # 27 facts: 6:00
    assert p.limited_by == "facts"
    assert p.target_note() == "6:00, limited by verified facts: 8:00 needs 9 more verified facts"


def test_the_floor_and_target_come_from_the_settings(monkeypatch):
    p = dl.plan(31, 34, 3)                           # 4:42
    monkeypatch.setattr(config, "DOC_FLOOR_MINUTES", 5.0)
    assert not p.documentary and "5:00 floor" in p.reel_only_note() and "5:00 needs 3 more photos" in p.reel_only_note()
    monkeypatch.setattr(config, "DOC_FLOOR_MINUTES", 4.0)
    monkeypatch.setattr(config, "DOC_TARGET_MINUTES", 4.5)
    assert p.documentary and not p.below_target and p.target_note() == ""
    monkeypatch.setattr(config, "DOC_MAX_MINUTES", 4.0)
    assert dl.plan(99, 999, 3).minutes == 4.0


def test_a_reel_only_note_says_what_would_reach_the_floor():
    note = dl.plan(31, 12, 3).reel_only_note()       # 117 s
    assert note == ("Reel only: 31 facts, 12 photos + 3 graphics support 1:57 of documentary, under the 4:00 floor "
                    "(too few pictures): 4:00 needs 17 more photos. No documentary is made.")


def test_a_script_between_the_floor_and_the_old_8_minute_floor_is_kept(monkeypatch):
    """The script's own floor check follows DOC_FLOOR_MINUTES: 45 facts told in about 700 words (5:00) were refused
    as under 8:00 (1,008 words) before; they are a documentary now. Still never padded: under the floor's 504 words
    it is refused."""
    import test_doc_s2_depth as s2
    from src import script_engine, trace_check
    monkeypatch.setattr(script_engine, "_ready", lambda: True)
    monkeypatch.setattr(script_engine.fact_sheet, "ensure", lambda topic, report=None, deep=False: s2._sheet())
    monkeypatch.setattr(trace_check, "trace_act", lambda text, sheet, n: (True, [], []))
    for words_per_fact, kept in ((16, True), (10, False)):
        eng = script_engine.ScriptEngine()
        writer = s2.FakeWriter(s2._outline(), words_per_fact=words_per_fact)
        monkeypatch.setattr(script_engine, "_structured", writer)
        eng.documentary_length(s2.TOPIC, photos=None)
        if kept:
            pkg = eng.generate_deep_dive(s2.TOPIC)
            assert 504 <= pkg.total_words < 1008
        else:
            with pytest.raises(script_engine.ScriptUnavailableError, match="under the 4:00 floor"):
                eng.generate_deep_dive(s2.TOPIC)


def test_the_run_passes_the_approved_film_and_its_card_shows_why_it_is_under_the_target(db, tmp_path, monkeypatch):
    import test_doc_s2_depth as s2
    cards, seen = [], {}
    plan = dl.plan(31, 34, 3, footage=[6.0])
    main, coordinator, written, _ = s2._coordinator(db, tmp_path, monkeypatch, plan, cards)
    monkeypatch.setattr(main.footage, "approved_seconds", lambda tid: seen.setdefault("film", [6.0]))

    def length(topic, **kwargs):
        seen.update(kwargs)
        return plan
    coordinator.script_engine.documentary_length = length
    monkeypatch.setattr(main, "documentary_cover", lambda title, **k: {})
    monkeypatch.setattr(main, "signed_youtube_headline", lambda *a: (_ for _ in ()).throw(s2._Stop()))
    monkeypatch.setattr(coordinator, "_inherit_graphics_data", lambda *a: None, raising=False)
    coordinator.produce_deep_dive({"id": "01_topic", "title": "Topic 1"}, dry_run=True)
    assert seen["footage"] == [6.0] and seen["photos"] == 12
    step = next(c[2] for c in cards if c[0] == "step" and "Writing the documentary" in c[2])
    assert "Under the 8:00 target: 4:42, limited by pictures: 8:00 needs 27 more photos" in step
    assert "1 approved film clip not counted: the 16:9 cut shows no footage yet" in step


def test_the_audit_notes_a_documentary_under_the_target_not_under_a_fixed_8_minutes(monkeypatch):
    import main
    from src import improve
    improve._buffer.clear()
    monkeypatch.setattr(config, "DOC_TARGET_MINUTES", 5.0)
    main.PipelineCoordinator._audit_documentary(310.0, 5, [], [])
    assert not [n for n in improve._buffer if n["klass"] == "documentary.length"]
    main.PipelineCoordinator._audit_documentary(290.0, 5, [], [])
    assert [n for n in improve._buffer if n["klass"] == "documentary.length"]


# ---------------------------------------------------------------------------------------------- 2. archive film

def _clip(folder: Path, name: str, record: dict | None = None, data: bytes = b"film") -> Path:
    folder.mkdir(parents=True, exist_ok=True)
    path = folder / name
    path.write_bytes(data)
    if record is not None:
        path.with_suffix(".json").write_text(json.dumps(record), encoding="utf-8")
    return path


def test_approved_film_counts_its_one_segment_and_pending_or_unusable_film_counts_nothing(tmp_path, monkeypatch):
    from src import footage
    from src.credits import sha256_file
    monkeypatch.setattr(config, "ASSETS_DIR", tmp_path)
    folder = tmp_path / "01_topic" / "footage"
    basis = {"kind": "archive-film-operator-approved", "evidence": "https://archive.org/details/x",
             "checked_at": "2026-11-09T07:34:00Z", "check_note": "approved", "scope": "operator approved"}
    by = {"license": "CC BY 4.0", "license_url": "https://creativecommons.org/licenses/by/4.0/",
          "artist": "Ann Example"}
    ok = _clip(folder, "Approved.mp4", {"license": "Public domain", "worldwide_basis": basis})
    _clip(folder, "Short.mp4", by)
    _clip(folder, "OtherBytes.mp4", {**by, "sha256": "0" * 64})
    _clip(folder, "NoBasis.mp4", {"license": "Public domain"})              # public domain, no worldwide basis
    _clip(folder, "Approved.jpg", None)                                       # its still: not a clip
    _clip(folder / "pending", "01_Waiting.mp4", {"license": "Public domain", "worldwide_basis": basis})
    signed = _clip(folder, "Signed.mov", by)
    _clip(folder, "NoMaker.mp4", {**by, "artist": ""})                        # rc92: CC BY asks for the maker
    signed.with_suffix(".json").write_text(json.dumps({**by, "sha256": sha256_file(signed)}))
    durations = {"Approved.mp4": 505.7, "Short.mp4": 4.0, "Signed.mov": 6.0}
    monkeypatch.setattr(footage, "probe", lambda p: {"duration": durations[p.name], "width": 640, "height": 480})
    assert footage.approved_seconds("01_topic") == [footage.SEGMENT_SECONDS, footage.SEGMENT_SECONDS]
    assert ok.exists()
    monkeypatch.setattr(config, "FOOTAGE_ENABLED", False)
    assert footage.approved_seconds("01_topic") == []
    monkeypatch.setattr(config, "FOOTAGE_ENABLED", True)
    assert footage.approved_seconds("02_none") == []


def test_film_counts_within_the_footage_share_once_the_cut_shows_it(monkeypatch):
    clips = [6.0] * 40                                # 240 s of segments
    p = dl.plan(99, 20, 3, footage=clips)             # stills 177 s
    assert p.picture_seconds == 177 and "film clip" not in p.supply()   # the 16:9 cut shows no footage yet
    monkeypatch.setattr(dl, "FOOTAGE_IN_DOCUMENTARY", True)
    p = dl.plan(99, 20, 3, footage=clips)
    share = config.FOOTAGE_MAX_SHARE
    assert abs(p.footage_seconds - 177 * share / (1 - share)) < 1e-9      # footage <= its share of the pictures
    assert abs(p.footage_seconds / p.picture_seconds - share) < 1e-9
    assert p.supply() == "99 facts, 20 photos + 3 graphics + 40 film clips"
    few = dl.plan(99, 20, 3, footage=[6.0, 6.0])
    assert few.picture_seconds == 189                 # under the share: every clip's segment counts
    assert few.photos_short(8.0) == 39                # 480 - 189 = 291 s more, with film's share growing with it


# ---------------------------------------------------------------------------------------------- 3. photo supply

def test_a_candidates_photo_target_is_what_the_target_length_needs(monkeypatch):
    monkeypatch.setattr(config, "documentary_enabled", lambda: True)
    facts = {"deep": 45, "thin": 31, "starved": 17}
    monkeypatch.setattr(dl, "deep_facts", lambda tid: facts.get(tid))
    assert dl.photo_target("deep") == 61               # 8:00 - 3 graphics = 453 s / 7.5 s
    assert dl.photo_target("thin") == 52               # its facts support 6:53: 386 s / 7.5 s
    assert dl.photo_target("starved") is None          # 3:46 of facts: no picture supply makes a documentary
    assert dl.photo_target("reel_only") is None        # no deep sheet: not a candidate
    monkeypatch.setattr(config, "documentary_enabled", lambda: False)
    assert dl.photo_target("deep") is None             # documentaries paused: no topic is a candidate


def test_deep_facts_reads_the_deep_sheet_only(monkeypatch):
    from src import fact_sheet
    seen = []
    monkeypatch.setattr(fact_sheet, "load", lambda tid, deep=False: seen.append(deep) or (
        {"facts": [1, 2, 3]} if tid == "a" else None))
    assert dl.deep_facts("a") == 3 and dl.deep_facts("b") is None and seen == [True, True]


def _photo(i):
    return {"file": f"p{i:03d}.jpg", "source_sha256": f"sha{i:03d}", "title": f"P{i}", "license": "CC0",
            "vision_review": {"shows_topic": "yes", "usable": True, "safe": True, "quality": 4}}


@pytest.fixture
def pool(monkeypatch):
    """asset_pipeline._ensure_pool with its edges stubbed: the pool record in memory, a fetch that adds `add` usable
    photos, a review that asks no model. Returns (run, state, calls)."""
    import importlib

    from src import asset_pipeline, credits, image_review
    ap = importlib.reload(asset_pipeline)   # the conftest stubs ensure_pool
    _tonight(monkeypatch, ap)
    state, calls, add = {}, [], {"n": 6}
    monkeypatch.setattr(ap, "_load_pool", lambda folder: copy.deepcopy(state))
    monkeypatch.setattr(ap, "save_credits", lambda folder, cr: (state.clear(), state.update(copy.deepcopy(cr))))
    monkeypatch.setattr(ap, "pool_lock", lambda *a, **k: contextlib.nullcontext())
    monkeypatch.setattr(ap, "not_ready_reason", lambda *a, **k: "")

    def fetch(tid, assets_dir, target=None, documentary=False, max_downloads=None):
        calls.append(("fetch", target) + (("documentary",) if documentary else ()))
        n = len(state["images"])
        state["images"] = state["images"] + [_photo(n + i) for i in range(add["n"])]
        return True
    monkeypatch.setattr(ap, "_fetch", fetch)
    monkeypatch.setattr(image_review, "review_pool", lambda topic, folder: calls.append(("review",)) or
                        {"status": "approved", "kept": 0})
    monkeypatch.setattr(image_review, "screen_unchecked", lambda *a, **k: calls.append(("screen",)))
    monkeypatch.setattr(credits, "rights_gap", lambda rec: "")

    def run(usable, fetched_days=None, refresh=True, reviewed=True, adds=6, target=None, documentary=False):
        state.clear()
        state.update({"reviewed": reviewed, "images": [_photo(i) for i in range(usable)]})
        if fetched_days is not None:
            state["pool_fetched_at"] = (datetime.now(UTC) - timedelta(days=fetched_days)).isoformat()
        calls.clear()
        add["n"] = adds
        monkeypatch.setattr("src.documentary_length.photo_target", lambda tid: target, raising=False)
        ok = ap.ensure_pool({"id": "01_topic", "title": "Topic 1"}, Path("assets"), refresh=refresh,
                            documentary=documentary)
        return {"ready": ok, "calls": list(calls), "photos": len(state["images"]),
                "keys": sorted(k for k in state if k not in ("images",)), "added": state.get("pool_fetch_added")}
    return run, state, calls


# The Reel's pool decisions, recorded on the doc-adaptive base (498622cf, before this change) by this harness, and the
# same on v1.0.0-rc87 (40d9081c, the rc88 port's base): a topic that is not the night's documentary search, and any
# topic at a run start (refresh False), decides exactly these.
REEL_SCENARIOS = {
    "ready, fetched lately, nightly": dict(usable=12, fetched_days=10),
    "small, never fetched, nightly": dict(usable=10),
    "small, fetched long ago, nightly": dict(usable=10, fetched_days=100),
    "short, run start": dict(usable=5, refresh=False, reviewed=False),
    "ready, run start": dict(usable=12, fetched_days=10, refresh=False),
    "short, nothing found, nightly": dict(usable=5, adds=0),
}
REEL_DECISIONS = {
    "ready, fetched lately, nightly": {"ready": True, "calls": [], "photos": 12,
                                       "keys": ["pool_fetched_at", "reviewed"], "added": None},
    "small, never fetched, nightly": {"ready": True, "calls": [["fetch", None], ["review"], ["fetch", None], ["review"],
                                                               ["fetch", 24], ["review"]], "photos": 28,
                                      "keys": ["pool_fetch_added", "pool_fetched_at", "reviewed"], "added": 6},
    "small, fetched long ago, nightly": {"ready": True, "calls": [["fetch", None], ["review"], ["fetch", None],
                                                                  ["review"], ["fetch", 24], ["review"]], "photos": 28,
                                         "keys": ["pool_fetch_added", "pool_fetched_at", "reviewed"], "added": 6},
    "short, run start": {"ready": False, "calls": [["fetch", None], ["review"], ["fetch", None], ["review"],
                                                   ["fetch", None], ["review"]], "photos": 23,
                         "keys": ["pool_fetch_added", "pool_fetched_at", "reviewed"], "added": 6},
    "ready, run start": {"ready": True, "calls": [], "photos": 12, "keys": ["pool_fetched_at", "reviewed"],
                         "added": None},
    "short, nothing found, nightly": {"ready": False, "calls": [["fetch", None], ["review"]], "photos": 5,
                                      "keys": ["pool_fetch_added", "pool_fetched_at", "reviewed"], "added": 0},
}


@pytest.mark.parametrize("name", sorted(REEL_SCENARIOS))
@pytest.mark.parametrize("candidate", [None, 61])
def test_the_reels_pool_decisions_are_unchanged(pool, name, candidate):
    """A topic that is not a documentary candidate decides as before, nightly or at a run start; so does a candidate
    that is not the night's documentary search (rc88: one a night, documentary_refresh_pick), and any candidate at a
    run start (only the nightly refresh looks for documentary photos)."""
    run, _, _ = pool
    scenario = REEL_SCENARIOS[name]
    got = run(**scenario, target=candidate)
    got["calls"] = [list(c) for c in got["calls"]]
    assert got == REEL_DECISIONS[name]


def test_a_documentary_candidates_nightly_refresh_aims_at_the_target_once_a_period(pool):
    run, state, calls = pool
    # a Reel-ready pool of 12, searched 10 days ago: the Reel's refresh leaves it; the documentary's needs 61
    got = run(usable=12, fetched_days=10, adds=20, target=61, documentary=True)
    fetches = [c for c in got["calls"] if c[0] == "fetch"]
    assert fetches[0] == ("fetch", min(2 * 61, 12 + 2 * 49), "documentary")   # two candidates per photo it lacks
    assert len(fetches) == 3 and got["photos"] == 72               # up to PHOTO_POOL_FETCH_PASSES passes
    assert all(c[-1] == "documentary" for c in fetches)            # rc88: renditions, no Europeana (no project key)
    assert got["ready"] is True and "pool_doc_fetched_at" in got["keys"]
    # the next night: searched for the documentary within the period, so it is settled as the Reel's pool is
    state_before = copy.deepcopy(state)
    calls.clear()
    import src.asset_pipeline as ap
    assert ap.ensure_pool({"id": "01_topic", "title": "Topic 1"}, Path("assets"), refresh=True, documentary=True)
    assert calls == [] and state == state_before


def test_a_documentary_refresh_stops_at_what_it_needs_and_respects_the_operators_decision(pool):
    run, state, _ = pool
    got = run(usable=58, fetched_days=10, adds=6, target=61, documentary=True)   # one pass of 6 reaches 61
    assert [c for c in got["calls"] if c[0] == "fetch"] == [("fetch", 58 + 2 * 3, "documentary")]   # no quota pass
    assert got["ready"] is True
    from src import asset_pipeline as ap
    images = [_photo(i) for i in range(12)]
    assert ap.documentary_refresh_due({"images": images}, 61)
    assert not ap.documentary_refresh_due({"images": images, "reviewed_by": "operator"}, 61)
    assert not ap.documentary_refresh_due({"images": images}, None)
    assert not ap.documentary_refresh_due({"images": images, "pool_doc_fetched_at": datetime.now(UTC).isoformat()}, 61)
    old = (datetime.now(UTC) - timedelta(days=config.PHOTO_POOL_REFRESH_DAYS)).isoformat()
    assert ap.documentary_refresh_due({"images": images, "pool_doc_fetched_at": old}, 61)
    assert not ap.documentary_refresh_due({"images": images}, 12)


def _photo_set(tmp_path, n=14):
    from PIL import Image

    from src import credits
    folder = tmp_path / "01_topic"
    folder.mkdir(parents=True, exist_ok=True)
    rows = []
    for i in range(n):
        name = f"p{i:02d}.png"
        Image.new("RGB", (48, 36), (i * 12, 30, 90)).save(folder / name)
        rows.append({**_photo(i), "file": name})
    credits.save_credits(folder, {"reviewed": True, "images": rows})
    return folder


def test_the_photo_screens_show_a_candidates_documentary_photos(tmp_path, monkeypatch, db):
    from src import control, credits
    monkeypatch.setattr(credits, "rights_gap", lambda rec: "")
    folder = _photo_set(tmp_path)
    monkeypatch.setattr(dl, "photo_target", lambda tid: None)
    plain_caption, plain_list = control.review_caption(folder), control.images_text(tmp_path, db=db)
    assert "ocumentary" not in plain_caption and "ocumentary" not in plain_list
    monkeypatch.setattr(dl, "photo_target", lambda tid: 61 if tid == "01_topic" else None)
    caption = control.review_caption(folder)
    assert "Documentary: 14 of 61 photos, what its 16:9 documentary needs at its target length." in caption
    assert caption.replace("\nDocumentary: 14 of 61 photos, what its 16:9 documentary needs at its target length.",
                           "") == plain_caption                    # the Reel's lines are as they were
    listing = control.images_text(tmp_path, db=db)
    assert listing.startswith(plain_list)                              # the Reel's sections as they were
    assert listing[len(plain_list):] == ("\n\n<b>For a documentary</b> · photos its target length needs\n"
                                         "  • #1 · Topic 1 · documentary: 14 of 61 photos")
    handler = control.make_command_handler(db, lambda: None, lambda: "", assets_dir=tmp_path)
    text, _ = handler("reviewpick", "0")
    assert "Topic 1 · 14 images · documentary: 14 of 61 photos" in text
    queue = handler("queue", "")
    assert "🟢 Ready to render · documentary: 14 of 61 photos" in queue
    monkeypatch.setattr(dl, "photo_target", lambda tid: None)
    assert "🟢 Ready to render" in handler("queue", "") and "ocumentary: 14" not in handler("queue", "")


# ---------------------------------------------------------------------------------------------- 4. archive film intake

def test_the_nightly_intake_searches_archive_film_for_documentary_candidates_once_a_period(db, tmp_path, monkeypatch,
                                                                                         night):
    from src import archive_film, asset_pipeline, topic_store
    monkeypatch.setattr(dl, "photo_target", lambda tid: 61 if tid == "01_topic" else None)
    monkeypatch.setattr(topic_store, "read_queries", lambda path: {"01_topic": {"queries": ["q"], "keywords": ["k"]}})
    searched = []

    def find(topic, spec, assets_dir, max_clips=4, **kwargs):
        searched.append((topic["id"], spec, assets_dir))
        return {"saved": [{"id": "film"}], "ask": []}
    monkeypatch.setattr(archive_film, "find", find)
    topics = [{"id": "01_topic", "title": "Topic 1"}, {"id": "02_topic", "title": "Topic 2"}]
    made = asset_pipeline.documentary_film_intake(topics, db, tmp_path)
    assert [t["id"] for t, _ in made] == ["01_topic"] and made[0][1]["saved"] == [{"id": "film"}]
    assert searched == [("01_topic", {"queries": ["q"], "keywords": ["k"]}, tmp_path)]
    assert asset_pipeline.documentary_film_intake(topics, db, tmp_path) == []          # not again this period
    later = night + timedelta(days=config.PHOTO_POOL_REFRESH_DAYS + 1)
    assert len(asset_pipeline.documentary_film_intake(topics, db, tmp_path, now=later)) == 1


def test_a_failed_film_search_is_recorded_and_never_stops_the_pass(db, tmp_path, monkeypatch, night):
    from src import archive_film, asset_pipeline, topic_store
    monkeypatch.setattr(dl, "photo_target", lambda tid: 61)
    monkeypatch.setattr(topic_store, "read_queries", lambda path: {})
    monkeypatch.setattr(archive_film, "find", lambda *a, **k: (_ for _ in ()).throw(OSError("archive down")))
    made = asset_pipeline.documentary_film_intake([{"id": "01_topic", "title": "Topic 1"}], db, tmp_path)
    assert made[0][1]["saved"] == [] and "archive down" in made[0][1]["error"]
    assert db.get_setting(asset_pipeline.FILM_SEARCH_SETTING + "01_topic")


def test_the_nightly_pass_runs_the_film_intake_and_points_at_the_film_sheet():
    source = (ROOT / "main.py").read_text(encoding="utf-8")
    nightly = source[source.index("def _prebuild_fact_sheets():"):source.index("  prebuild_sheets(coordinator")]
    assert "documentary_film_intake(coordinator.db.ranked_topics()[:3], coordinator.db)" in nightly
    # rc88: one documentary photo search a night, the picked topic's
    assert "documentary = documentary_refresh_pick(upcoming)" in nightly
    assert 'ensure_pool(t, refresh=True, documentary=t["id"] == documentary)' in nightly
    assert 'f"filmlist:{topic_ref(t[\'id\'])}"' in nightly
