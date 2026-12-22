"""
tests/test_rc88_docadapt.py
===========================
rc88 port of the adaptive-length documentary: its nightly intake within the lander's rulings of 2026-12-20 and the
Wikimedia rule.

1. One documentary photo search a night (ruling Q3): the first documentary candidate whose search is due, among the
   nightly pass's topics, and none without COMMONS_CONTACT (Wikimedia's User-Agent policy) or while a 429 is held.
2. A 429 stops the search: commons._get asks a host that answered 429 (not waited out) nothing more for its hold; the
   fetch script exits RATE_LIMITED_EXIT; asset_pipeline makes no further photo search in the process, ends the passes,
   and does not record the documentary search as made.
3. Archive film: at most one search a night; archive.org's 429 stops the whole search and is not recorded as made.
"""
import contextlib
import copy
import importlib
import subprocess
import sys
from datetime import UTC, datetime, timedelta
from pathlib import Path
from types import SimpleNamespace

import pytest

from src import config


def _photo(i):
    return {"file": f"p{i:03d}.jpg", "source_sha256": f"sha{i:03d}", "title": f"P{i}", "license": "CC0",
            "vision_review": {"shows_topic": "yes", "usable": True, "safe": True, "quality": 4}}


@pytest.fixture
def ap(monkeypatch):
    from src import asset_pipeline
    mod = importlib.reload(asset_pipeline)   # the conftest stubs ensure_pool; a fresh module has no hold
    monkeypatch.setattr(config, "COMMONS_CONTACT", "operator contact")
    return mod


# ---------------------------------------------------------------------------------------------- 1. one a night

def _pools(monkeypatch, ap, records):
    monkeypatch.setattr(ap, "load_credits", lambda folder: copy.deepcopy(records[Path(folder).name]))


def test_one_documentary_photo_search_a_night_the_first_due_candidate(ap, monkeypatch):
    targets = {"reel_only": None, "searched": 61, "due": 61, "also_due": 52}
    monkeypatch.setattr("src.documentary_length.photo_target", lambda tid: targets[tid])
    recent = datetime.now(UTC).isoformat()
    small = [_photo(i) for i in range(12)]
    _pools(monkeypatch, ap, {"reel_only": {"images": small},
                             "searched": {"images": small, "pool_doc_fetched_at": recent},
                             "due": {"images": small}, "also_due": {"images": small}})
    topics = [{"id": t} for t in ("reel_only", "searched", "due", "also_due")]
    assert ap.documentary_refresh_pick(topics, Path("assets")) == "due"
    assert ap.documentary_refresh_pick(topics[:2], Path("assets")) is None
    monkeypatch.setattr(config, "COMMONS_CONTACT", "")
    assert ap.documentary_refresh_pick(topics, Path("assets")) is None        # Wikimedia asks for a contact


def test_no_documentary_photo_search_while_a_429_is_held(ap, monkeypatch):
    monkeypatch.setattr("src.documentary_length.photo_target", lambda tid: 61)
    _pools(monkeypatch, ap, {"due": {"images": [_photo(i) for i in range(12)]}})
    monkeypatch.setattr(ap, "_held_until", datetime.now(UTC) + timedelta(minutes=5))
    assert ap.documentary_refresh_pick([{"id": "due"}], Path("assets")) is None


def test_a_candidate_not_picked_tonight_is_refreshed_as_a_reel_pool(ap, monkeypatch):
    """ensure_pool(refresh=True) without `documentary` never asks for documentary photos, even for a candidate."""
    asked = []
    monkeypatch.setattr("src.documentary_length.photo_target", lambda tid: asked.append(tid) or 61)
    state = {"reviewed": True, "images": [_photo(i) for i in range(12)],
             "pool_fetched_at": (datetime.now(UTC) - timedelta(days=10)).isoformat()}
    monkeypatch.setattr(ap, "_load_pool", lambda folder: copy.deepcopy(state))
    monkeypatch.setattr(ap, "_fetch", lambda *a, **k: pytest.fail("a Reel-ready pool searched lately is not searched"))
    monkeypatch.setattr("src.credits.rights_gap", lambda rec: "")
    assert ap.ensure_pool({"id": "01_topic", "title": "Topic 1"}, Path("assets"), refresh=True) is True
    assert asked == []


# ---------------------------------------------------------------------------------------------- 2. a 429 stops


class _Resp(SimpleNamespace):
    def raise_for_status(self):
        if self.status_code >= 400:
            import requests
            raise requests.HTTPError(f"{self.status_code}")

    def close(self):
        pass


def test_commons_asks_a_host_nothing_more_after_a_429_it_did_not_wait_out(monkeypatch):
    import requests

    from src import commons
    monkeypatch.setattr(commons, "_held_until", {})
    monkeypatch.setattr(commons.time, "sleep", lambda s: None)
    asked = []

    def get(url, **kwargs):
        asked.append(url)
        if "upload.wikimedia.org" in url:
            return _Resp(status_code=429, headers={"Retry-After": "900"})
        return _Resp(status_code=200, headers={"Content-Type": "image/jpeg"})
    monkeypatch.setattr(requests, "get", get)
    with pytest.raises(commons.RateLimited):
        commons._get("https://upload.wikimedia.org/a.jpg", max_wait=60)
    assert asked == ["https://upload.wikimedia.org/a.jpg"]          # Retry-After 900 s is past the minute: stop
    assert commons.held_hosts() == ["upload.wikimedia.org"]
    with pytest.raises(commons.RateLimited):
        commons._get("https://upload.wikimedia.org/b.jpg")             # the next file of the search: not asked
    assert asked == ["https://upload.wikimedia.org/a.jpg"]
    assert commons._get("https://images.example.org/c.jpg").status_code == 200   # another host is asked
    assert isinstance(commons.RateLimited("x"), requests.HTTPError)  # each caller handling an HTTP error still does
    monkeypatch.setattr(commons.time, "monotonic", lambda: 10 ** 12)  # past the hold
    assert commons.held_hosts() == []


def test_the_fetch_script_stops_and_says_so_after_a_429(monkeypatch, capsys):
    sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
    import fetch_commons_images as fetch

    from src import commons
    monkeypatch.setattr(commons, "_held_until", {})
    searched = []

    def fetch_topic(topic, spec, allow_sa, target_images=8, assets_dir=None):
        searched.append(topic["id"])
        commons._held_until["upload.wikimedia.org"] = commons.time.monotonic() + 600   # its 429
        return 3
    topics = [{"id": "a"}, {"id": "b"}]
    monkeypatch.setattr(fetch, "fetch_topic", fetch_topic)
    monkeypatch.setattr(fetch, "reconfirm_held", lambda *a: None)
    monkeypatch.setattr(fetch, "PipelineDatabase", lambda: SimpleNamespace(list_all_topics=lambda: topics))
    monkeypatch.setattr("src.topic_store.read_queries", lambda path: {"a": {"queries": ["q"]}, "b": {"queries": ["q"]}})
    monkeypatch.setattr(sys, "argv", ["fetch_commons_images.py"])
    assert fetch.main() == commons.RATE_LIMITED_EXIT
    assert searched == ["a"]                                          # no further topic in this run
    assert "rate limited by upload.wikimedia.org" in capsys.readouterr().out


def test_after_a_429_no_photo_search_is_made_and_the_documentary_search_is_not_recorded(ap, monkeypatch):
    from src import commons, credits, image_review
    monkeypatch.setattr("src.documentary_length.photo_target", lambda tid: 61)
    state = {"reviewed": True, "images": [_photo(i) for i in range(12)],
             "pool_fetched_at": (datetime.now(UTC) - timedelta(days=10)).isoformat()}
    monkeypatch.setattr(ap, "_load_pool", lambda folder: copy.deepcopy(state))
    monkeypatch.setattr(ap, "save_credits", lambda folder, cr: (state.clear(), state.update(copy.deepcopy(cr))))
    monkeypatch.setattr(ap, "pool_lock", lambda *a, **k: contextlib.nullcontext())
    monkeypatch.setattr(ap, "not_ready_reason", lambda *a, **k: "")
    monkeypatch.setattr(image_review, "review_pool", lambda topic, folder: {"status": "approved", "kept": 0})
    monkeypatch.setattr(credits, "rights_gap", lambda rec: "")
    runs = []

    def run(cmd, **kwargs):   # the fetch script: adds 6 photos, then a host answers 429
        runs.append(cmd)
        state["images"] = state["images"] + [_photo(100 + len(state["images"]) + i) for i in range(6)]
        return SimpleNamespace(returncode=commons.RATE_LIMITED_EXIT, stdout="Stopped: rate limited", stderr="")
    monkeypatch.setattr(ap.subprocess, "run", run)
    assert ap.ensure_pool({"id": "01_topic", "title": "Topic 1"}, Path("assets"), refresh=True, documentary=True)
    assert len(runs) == 1                                             # no second pass round the 429
    assert "pool_doc_fetched_at" not in state and state["pool_fetch_added"] == 6   # searched again another night
    assert ap.rate_limit_hold() is not None
    assert ap._fetch("02_topic", Path("assets")) is False and len(runs) == 1   # nor another topic's search
    assert ap.rate_limit_hold(datetime.now(UTC) + timedelta(seconds=commons.RATE_LIMIT_HOLD + 1)) is None


def test_a_fetch_that_was_not_rate_limited_holds_nothing(ap, monkeypatch):
    monkeypatch.setattr(ap.subprocess, "run", lambda cmd, **k: SimpleNamespace(returncode=2, stdout="", stderr=""))
    assert ap._fetch("01_topic", Path("assets")) is True and ap.rate_limit_hold() is None
    monkeypatch.setattr(ap.subprocess, "run", lambda *a, **k: (_ for _ in ()).throw(subprocess.TimeoutExpired("x", 1)))
    assert ap._fetch("01_topic", Path("assets")) is True and ap.rate_limit_hold() is None


# ---------------------------------------------------------------------------------------------- 3. archive film


def test_one_archive_film_search_a_night(ap, db, tmp_path, monkeypatch):
    from src import archive_film, topic_store
    monkeypatch.setattr("src.documentary_length.photo_target", lambda tid: 61)
    monkeypatch.setattr(topic_store, "read_queries", lambda path: {})
    monkeypatch.setattr(archive_film, "_held_until", 0.0)
    searched = []
    monkeypatch.setattr(archive_film, "find", lambda topic, spec, assets_dir, max_clips=4:
                        searched.append(topic["id"]) or {"saved": [], "ask": []})
    topics = [{"id": "01_topic", "title": "Topic 1"}, {"id": "02_topic", "title": "Topic 2"}]
    assert [t["id"] for t, _ in ap.documentary_film_intake(topics, db, tmp_path)] == ["01_topic"]
    assert [t["id"] for t, _ in ap.documentary_film_intake(topics, db, tmp_path)] == ["02_topic"]   # the next night
    assert ap.documentary_film_intake(topics, db, tmp_path) == [] and searched == ["01_topic", "02_topic"]


def test_archive_orgs_429_stops_the_whole_film_search_and_is_not_recorded(ap, db, tmp_path, monkeypatch):
    import requests

    from src import archive_film, topic_store
    monkeypatch.setattr("src.documentary_length.photo_target", lambda tid: 61)
    monkeypatch.setattr(topic_store, "read_queries", lambda path: {"01_topic": {"queries": ["q1", "q2", "q3"],
                                                                                "keywords": ["k"]}})
    monkeypatch.setattr(archive_film, "_held_until", 0.0)
    monkeypatch.setattr(archive_film.time, "sleep", lambda s: None)
    monkeypatch.setattr(archive_film, "europeana_candidates", lambda q, k: [])
    asked = []
    monkeypatch.setattr(requests, "get", lambda url, **k: asked.append(url) or _Resp(status_code=429, headers={}))
    made = ap.documentary_film_intake([{"id": "01_topic", "title": "Topic 1"}], db, tmp_path)
    assert len(asked) == 1 and archive_film.rate_limited()            # its first query's search, then nothing
    assert made[0][1]["saved"] == []
    assert not db.get_setting(ap.FILM_SEARCH_SETTING + "01_topic")   # searched again another night
    assert ap.documentary_film_intake([{"id": "01_topic", "title": "Topic 1"}], db, tmp_path) == []
    assert len(asked) == 1


# ---------------------------------------------------------------------------------------------- 4. acts by length


def test_acts_scale_with_the_length_from_three():
    """Lander ruling Q5 (2026-12-20): a 4:00 documentary has 3 acts (5 at the old minimum: 112 words an act)."""
    from src import documentary_length as dl
    assert dl.MIN_ACTS == 3
    assert [dl.plan(facts, None).acts for facts in (18, 23, 25, 36, 54)] == [3, 3, 4, 5, 8]   # 4:00 ... 12:00
    assert all(w >= dl.WORDS_PER_ACT * 0.8 for w in dl.plan(18, None).act_words())
