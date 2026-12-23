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

Review fix round 1 (lander rulings R1-R3, A, C, D, E, G):
R1. The nightly intake (photo refresh and film search) asks no Europeana without EUROPEANA_KEY_KIND=project.
R2. A disk under the pre-flight minimum plus one night's intake skips it, said once; pending film is capped per topic.
R3. One 429 hold for the process tree: the fetch script reports the hold it applied (Retry-After whole), kept in the
    database (a run and a restarted daemon hold it too) with this process's own commons hold.
A.  The documentary's photo searches take Commons' rendition, never the original; the Reel's are unchanged.
C.  Pictures first: when they cannot reach the floor, no deep sheet is built (no model call).
D.  Documentary work starts by 05:00 before a 07:00 run, and each step only if it ends before the run.
E.  A Reel-only host's nightly intake asks nothing and writes nothing (the reviewer's harness).
G.  A caption that opens with a bare figure ("18. That's...") keeps it for the number check.
"""
import contextlib
import copy
import hashlib
import importlib
import json
import subprocess
import sys
from datetime import UTC, datetime, timedelta
from pathlib import Path
from types import SimpleNamespace

import pytest

from src import config

ROOT = Path(__file__).resolve().parents[1]


def _photo(i):
    return {"file": f"p{i:03d}.jpg", "source_sha256": f"sha{i:03d}", "title": f"P{i}", "license": "CC0",
            "vision_review": {"shows_topic": "yes", "usable": True, "safe": True, "quality": 4}}


def _local(hour, minute, days=0):
    """Today's `hour:minute` in the operator's zone (DEFAULT_TIMEZONE), as UTC."""
    from src import local_time
    at = datetime.now(local_time.zone()).replace(hour=hour, minute=minute, second=0, microsecond=0)
    return (at + timedelta(days=days)).astimezone(UTC)


def _free(monkeypatch, module, gb):
    monkeypatch.setattr(module.shutil, "disk_usage", lambda path: SimpleNamespace(free=gb * 2 ** 30))


@pytest.fixture
def ap(monkeypatch):
    """asset_pipeline afresh, in tonight's pass at 03:30 before a 07:00 run, with ample disk room."""
    from src import asset_pipeline
    mod = importlib.reload(asset_pipeline)   # the conftest stubs ensure_pool; a fresh module has no hold
    monkeypatch.setattr(config, "COMMONS_CONTACT", "operator contact")
    monkeypatch.setattr(config, "DAILY_RUN_TIME", "07:00")
    monkeypatch.setattr(mod, "_now", lambda: _local(3, 30))
    _free(monkeypatch, mod, 100)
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

    def fetch_topic(topic, spec, allow_sa, target_images=8, assets_dir=None, **mode):
        searched.append((topic["id"], mode))
        commons._held_until["upload.wikimedia.org"] = commons.time.monotonic() + 900   # its 429, Retry-After 900
        return 3
    topics = [{"id": "a"}, {"id": "b"}]
    monkeypatch.setattr(fetch, "fetch_topic", fetch_topic)
    monkeypatch.setattr(fetch, "reconfirm_held", lambda *a: None)
    monkeypatch.setattr(fetch, "PipelineDatabase", lambda: SimpleNamespace(list_all_topics=lambda: topics))
    monkeypatch.setattr("src.topic_store.read_queries", lambda path: {"a": {"queries": ["q"]}, "b": {"queries": ["q"]}})
    monkeypatch.setattr(sys, "argv", ["fetch_commons_images.py"])
    assert fetch.main() == commons.RATE_LIMITED_EXIT
    assert searched == [("a", {})]                                    # no further topic; the Reel's call as before
    out = capsys.readouterr().out
    assert "rate limited by upload.wikimedia.org" in out
    # R3: the hold it applied, Retry-After whole, for the daemon to keep
    line = next(ln for ln in out.splitlines() if ln.startswith(commons.HOLD_UNTIL_LINE))
    left = (datetime.fromisoformat(line[len(commons.HOLD_UNTIL_LINE):]) - datetime.now(UTC)).total_seconds()
    assert 880 < left <= 900
    commons._held_until.clear()
    searched.clear()
    monkeypatch.setattr(sys, "argv", ["fetch_commons_images.py", "--documentary"])
    fetch.main()
    assert searched == [("a", {"documentary": True})]                 # A, R1: the documentary's mode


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
    monkeypatch.setattr(archive_film, "find", lambda topic, spec, assets_dir, max_clips=4, **k:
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


# ---------------------------------------------------------------------------------------------- R3. one hold


def test_a_429_this_process_met_holds_the_nightly_search_too(ap, monkeypatch):
    """The reviewer's scenario (a): the daemon met a 429 itself (a Telegram Fetch, a run's beat images). Before the
    fix the nightly pick still chose the topic and _fetch still started the fetch script."""
    from src import commons
    soon = commons.time.monotonic() + 3600
    monkeypatch.setattr(commons, "_held_until", {"commons.wikimedia.org": soon, "upload.wikimedia.org": soon})
    monkeypatch.setattr("src.documentary_length.photo_target", lambda tid: 61)
    _pools(monkeypatch, ap, {"due": {"images": [_photo(i) for i in range(12)]}})
    runs = []
    monkeypatch.setattr(ap.subprocess, "run", lambda cmd, **k: runs.append(cmd) or SimpleNamespace(
        returncode=0, stdout="", stderr=""))
    assert ap.documentary_refresh_pick([{"id": "due"}], Path("assets")) is None
    assert ap._fetch("due", Path("assets"), 61) is False and runs == []
    left = (ap.rate_limit_hold() - datetime.now(UTC)).total_seconds()
    assert 3500 < left <= 3600


def test_the_hold_the_fetch_script_applied_is_kept_whole_and_survives_a_restart(ap, monkeypatch):
    """The reviewer's scenario (b): the fetch script met Retry-After: 3600. Before the fix the daemon held 600 s."""
    from src import commons
    until = datetime.now(UTC) + timedelta(seconds=3600)
    out = f"Stopped: rate limited by upload.wikimedia.org\n{commons.HOLD_UNTIL_LINE}{until.isoformat()}\n"
    monkeypatch.setattr(ap.subprocess, "run", lambda cmd, **k: SimpleNamespace(
        returncode=commons.RATE_LIMITED_EXIT, stdout=out, stderr=""))
    ap._fetch("t", Path("assets"))
    assert ap.rate_limit_hold() == until
    assert ap.rate_limit_hold(datetime.now(UTC) + timedelta(seconds=commons.RATE_LIMIT_HOLD + 5)) == until
    restarted = importlib.reload(ap)      # a restarted daemon, or a run it starts: the database keeps the hold
    assert restarted._held_until is None and restarted.rate_limit_hold() == until
    assert restarted.rate_limit_hold(until + timedelta(seconds=1)) is None


def test_the_operators_fetch_waits_out_a_hold_another_process_met(ap, db, tmp_path, monkeypatch):
    from src import telegram_images
    from src.db import PipelineDatabase
    PipelineDatabase().set_setting(ap.RATE_LIMIT_SETTING, (datetime.now(UTC) + timedelta(hours=1)).isoformat())

    @contextlib.contextmanager
    def exclusive(*a, **k):
        yield True
    monkeypatch.setattr(telegram_images, "exclusive", exclusive)
    monkeypatch.setattr(telegram_images, "topic_for", lambda db, ref: {"id": "t", "title": "T"})
    monkeypatch.setattr(telegram_images, "_image_queries", lambda: {"t": {"queries": ["q"]}})
    monkeypatch.setattr("scripts.fetch_commons_images.fetch_topic", lambda *a, **k: pytest.fail("no search"))
    monkeypatch.setattr("scripts.fetch_commons_images.reconfirm_held", lambda *a, **k: pytest.fail("nothing asked"))
    with pytest.raises(ValueError, match="slow down"):
        telegram_images.fetch_images(db, tmp_path, "t")


def test_a_429_met_in_process_is_held_by_every_process(ap, monkeypatch):
    """Fix round 2 (ruling 1), the reviewer's probe: a 429 the daemon meets itself (a Telegram Fetch, a run's beat
    images, a Wikipedia read) is written to the shared hold; a process without that memory (a run, a restarted
    daemon) holds it, and asks Wikimedia nothing. Before the fix the stored setting stayed empty."""
    import requests

    from src import commons
    monkeypatch.setattr(commons, "_held_until", {})
    monkeypatch.setattr(commons.time, "sleep", lambda s: None)
    asked = []

    def get(url, **kwargs):
        asked.append(url)
        return _Resp(status_code=429, headers={"Retry-After": "3600"})
    monkeypatch.setattr(requests, "get", get)
    with pytest.raises(commons.RateLimited):
        commons._get("https://upload.wikimedia.org/a.jpg")
    commons._held_until.clear()                                         # another process: no memory of it
    monkeypatch.setattr(ap, "_held_until", None)
    held = ap.rate_limit_hold()
    assert held is not None and 3500 < (held - datetime.now(UTC)).total_seconds() <= 3600
    with pytest.raises(commons.RateLimited):
        commons._get("https://commons.wikimedia.org/w/api.php", {"action": "query"})
    with pytest.raises(commons.RateLimited):
        commons._get("https://en.wikipedia.org/wiki/Stone")
    assert asked == ["https://upload.wikimedia.org/a.jpg"]              # nothing more asked of Wikimedia
    restarted = importlib.reload(ap)
    assert restarted.rate_limit_hold() is not None


def test_a_museum_hosts_429_holds_only_that_host(ap, monkeypatch, capsys):
    """Fix round 2 (ruling 2): a museum's 429 never pauses Wikimedia's searches, is not shared, and the fetch script
    does not exit as rate limited for it."""
    import requests

    from src import commons
    from src.db import PipelineDatabase
    monkeypatch.setattr(commons, "_held_until", {})
    monkeypatch.setattr(commons.time, "sleep", lambda s: None)
    asked = []

    def get(url, **kwargs):
        asked.append(url)
        if "loc.gov" in url:
            return _Resp(status_code=429, headers={"Retry-After": "3600"})
        return _Resp(status_code=200, headers={"Content-Type": "image/jpeg"})
    monkeypatch.setattr(requests, "get", get)
    with pytest.raises(commons.RateLimited):
        commons._get("https://tile.loc.gov/a.jpg")
    with pytest.raises(commons.RateLimited):
        commons._get("https://tile.loc.gov/b.jpg")                      # that host: held, in this process
    assert commons._get("https://upload.wikimedia.org/c.jpg").status_code == 200
    assert ap.rate_limit_hold() is None and commons.hold_ends() is None
    assert not PipelineDatabase().get_setting(ap.RATE_LIMIT_SETTING)
    assert commons.held_hosts() == ["tile.loc.gov"] and commons.held_hosts(wikimedia=True) == []
    sys.path.insert(0, str(ROOT / "scripts"))
    import fetch_commons_images as fetch
    topics = [{"id": "a"}, {"id": "b"}]
    searched = []
    monkeypatch.setattr(fetch, "fetch_topic", lambda topic, *a, **k: searched.append(topic["id"]) or 9)
    monkeypatch.setattr(fetch, "reconfirm_held", lambda *a: None)
    monkeypatch.setattr(fetch, "PipelineDatabase", lambda: SimpleNamespace(list_all_topics=lambda: topics))
    monkeypatch.setattr("src.topic_store.read_queries", lambda path: {"a": {"queries": ["q"]}, "b": {"queries": ["q"]}})
    monkeypatch.setattr(sys, "argv", ["fetch_commons_images.py"])
    assert fetch.main() != commons.RATE_LIMITED_EXIT and searched == ["a", "b"]
    assert "rate limited" not in capsys.readouterr().out


# ---------------------------------------------------------------------------------------------- R1. Europeana


def _record_requests(monkeypatch):
    import requests

    from src import archive_film, museum_sources
    asked = []

    def get(url, *a, **k):
        asked.append(url)
        return _Resp(status_code=500, headers={}, text="", json=lambda: {})
    monkeypatch.setattr(requests, "get", get)
    monkeypatch.setattr(requests.Session, "request", lambda self, method, url, *a, **k: get(url))
    monkeypatch.setattr(archive_film.time, "sleep", lambda s: None)
    monkeypatch.setattr(museum_sources.time, "sleep", lambda s: None)
    monkeypatch.setattr(archive_film, "_held_until", 0.0)
    return asked


def _hosts(urls):
    return sorted({u.split("/")[2] for u in urls})


@pytest.mark.parametrize("project_key", [False, True])
def test_the_nightly_film_search_asks_europeana_only_with_a_project_key(project_key, ap, db, tmp_path, monkeypatch):
    """The reviewer's harness: documentaries on, a personal Europeana key, EUROPEANA_KEY_KIND personal (the default)
    -> no api.europeana.eu request; EUROPEANA_KEY_KIND=project -> Europeana is asked."""
    from src import documentary_length
    monkeypatch.setattr(config, "VIDEO_FORMATS", ["reel", "documentary"])
    monkeypatch.setattr(config, "EUROPEANA_API_KEY", "personal-key")
    monkeypatch.setattr(config, "EUROPEANA_KEY_KIND", "project" if project_key else "personal")
    monkeypatch.setattr(documentary_length, "deep_facts", lambda tid: 60)
    monkeypatch.setattr("src.topic_store.read_queries", lambda path: {})
    asked = _record_requests(monkeypatch)
    made = ap.documentary_film_intake([{"id": "t1", "title": "Stone ring"}], db, tmp_path)
    assert len(made) == 1 and "archive.org" in _hosts(asked)
    assert ("api.europeana.eu" in _hosts(asked)) is project_key


def test_the_documentary_photo_search_asks_europeana_only_with_a_project_key(monkeypatch):
    from src import museum_sources
    monkeypatch.setattr(config, "EUROPEANA_KEY_KIND", "personal")
    assert museum_sources.pool_sources(False) is None                   # the Reel's and operator's: every source
    assert "europeana" not in museum_sources.pool_sources(True)
    asked = []
    monkeypatch.setattr(museum_sources, "_ask", lambda name, query: asked.append(name) or ([], False))
    museum_sources.search_all("stone ring", [], museum_sources.pool_sources(True))
    assert asked and "europeana" not in asked
    monkeypatch.setattr(config, "EUROPEANA_KEY_KIND", "project")
    assert "europeana" in museum_sources.pool_sources(True)
    # the fetch script passes them to every museum search of its pass
    source = (ROOT / "scripts" / "fetch_commons_images.py").read_text(encoding="utf-8")
    assert "sources = pool_sources(documentary)" in source
    assert "else search_all(q, museum_keywords, sources))" in source


def test_the_key_kind_is_a_setting_that_changes_nothing(tmp_path):
    """Fix round 2 (ruling 7): EUROPEANA_KEY_KIND=personal|project, never mistaken for a credential; missing means
    personal, what runs now."""
    from src import env_sync
    assert config.EUROPEANA_KEY_KIND == "personal" and config.europeana_project_key() is False
    assert not env_sync.is_secret("EUROPEANA_KEY_KIND") and env_sync.is_secret("EUROPEANA_API_KEY")
    assert not hasattr(env_sync, "NOT_SECRET") and not hasattr(config, "EUROPEANA_PROJECT_KEY")
    template = (ROOT / ".env.example").read_text(encoding="utf-8")
    assert "\nEUROPEANA_API_KEY=\nEUROPEANA_KEY_KIND=personal\n" not in template   # its comment stands between
    assert "\nEUROPEANA_API_KEY=\n" in template and "\nEUROPEANA_KEY_KIND=personal\n" in template
    environment = tmp_path / "environment"
    environment.write_text("EUROPEANA_API_KEY=x\n", encoding="utf-8")
    example = tmp_path / "example"
    example.write_text("EUROPEANA_API_KEY=\nEUROPEANA_KEY_KIND=personal\n", encoding="utf-8")
    safe, differ, secrets, _ = env_sync.plan(environment, example)
    assert safe == [("EUROPEANA_KEY_KIND", "personal")] and differ == [] and secrets == []
    example.write_text("EUROPEANA_KEY_KIND=project\n", encoding="utf-8")
    assert env_sync.plan(environment, example)[1] == [("EUROPEANA_KEY_KIND", "project", "personal")]   # a change


# ---------------------------------------------------------------------------------------------- A. originals, capped


def test_the_documentary_downloads_originals_as_every_fetch_does():
    """Fix round 2 (ruling 5): no rendition path; candidates() takes the same branches for every caller."""
    import inspect

    from src import commons
    assert "rendition" not in inspect.signature(commons.candidates).parameters
    assert not hasattr(commons, "RENDITION_HEIGHT")
    source = (ROOT / "scripts" / "fetch_commons_images.py").read_text(encoding="utf-8")
    assert "rendition" not in source


def test_the_fetch_script_downloads_at_most_its_cap(monkeypatch, tmp_path, capsys):
    from scripts import fetch_commons_images as fetch
    from src import commons
    pages = [{"title": f"File:Temple {i}.jpg"} for i in range(10)]
    cands = [{"title": p["title"], "relevance": 1, "description": "", "categories": [], "license": "CC0",
              "download_url": f"https://upload.wikimedia.org/{i}.jpg", "width": 4000, "height": 3000}
             for i, p in enumerate(pages)]
    monkeypatch.setattr(commons, "_get", lambda *a, **k: pytest.fail("no request"))
    monkeypatch.setattr("src.photo_queries.recorded_anchor", lambda spec: None)
    monkeypatch.setattr(fetch, "search", lambda q, **k: pages)
    monkeypatch.setattr(fetch, "search_graded", lambda *a, **k: [])
    monkeypatch.setattr(fetch, "find_categories", lambda *a, **k: [])
    monkeypatch.setattr(fetch, "search_openverse", lambda *a, **k: [])
    monkeypatch.setattr(fetch, "candidates", lambda found, *a, **k: iter(cands))
    monkeypatch.setattr(fetch, "best_first", lambda found, *a, **k: list(found))
    monkeypatch.setattr("src.museum_sources.search_all", lambda q, kws: [])
    monkeypatch.setattr("src.storyboard.generate_storyboard", lambda *a, **k: None)
    downloads = []
    monkeypatch.setattr(fetch, "download_jpeg", lambda url, dest, **k: downloads.append(url) or (_ for _ in ()).throw(
        OSError("not a picture")))
    spec = {"queries": ["Temple"], "keywords": ["temple"], "exclude": ["Temple Bar"]}
    fetch.fetch_topic({"id": "capped", "title": "Temple"}, spec, False, target_images=8, assets_dir=tmp_path,
                      documentary=True, max_downloads=3)
    assert len(downloads) == 3 and f"{commons.DOWNLOADS_LINE}3" in capsys.readouterr().out
    downloads.clear()
    fetch.fetch_topic({"id": "reel", "title": "Temple"}, spec, False, target_images=8, assets_dir=tmp_path)
    assert len(downloads) == 10 and commons.DOWNLOADS_LINE not in capsys.readouterr().out   # the Reel's: no cap


def test_the_documentary_downloads_at_most_40_a_night(ap, monkeypatch):
    from src import credits, image_review
    monkeypatch.setattr("src.documentary_length.photo_target", lambda tid: 61)
    state = {"reviewed": True, "images": [_photo(i) for i in range(12)],
             "pool_fetched_at": (datetime.now(UTC) - timedelta(days=10)).isoformat()}
    monkeypatch.setattr(ap, "_load_pool", lambda folder: copy.deepcopy(state))
    monkeypatch.setattr(ap, "save_credits", lambda folder, cr: (state.clear(), state.update(copy.deepcopy(cr))))
    monkeypatch.setattr(ap, "pool_lock", lambda *a, **k: contextlib.nullcontext())
    monkeypatch.setattr(ap, "not_ready_reason", lambda *a, **k: "")
    monkeypatch.setattr(image_review, "review_pool", lambda topic, folder: {"status": "approved", "kept": 0})
    monkeypatch.setattr(credits, "rights_gap", lambda rec: "")
    allowed = []
    runs = []

    def run(cmd, **k):   # the fetch script: downloads 30 (or what it is allowed), keeps 6
        cap = int(cmd[cmd.index("--max-downloads") + 1])
        allowed.append(cap)
        runs.append(cmd)
        state["images"] = state["images"] + [_photo(200 + len(state["images"]) + i) for i in range(6)]
        return SimpleNamespace(returncode=0, stdout=f"{ap_commons().DOWNLOADS_LINE}{min(30, cap)}\n", stderr="")
    monkeypatch.setattr(ap.subprocess, "run", run)
    assert ap.ensure_pool({"id": "01_topic", "title": "Topic 1"}, Path("assets"), refresh=True, documentary=True)
    assert allowed == [40, 10]                                          # 30 + 10, then no third pass
    assert all("--documentary" in c for c in runs)
    assert "pool_doc_fetched_at" not in state                           # cut by the cap: searched again tomorrow


def ap_commons():
    from src import commons
    return commons


def test_only_the_documentarys_fetch_asks_for_the_documentary_mode(ap, monkeypatch):
    runs = []
    monkeypatch.setattr(ap.subprocess, "run", lambda cmd, **k: runs.append(cmd) or SimpleNamespace(
        returncode=0, stdout="", stderr=""))
    ap._fetch("t", Path("assets"), 30)
    ap._fetch("t", Path("assets"), 30, documentary=True, max_downloads=12)
    assert "--documentary" not in runs[0] and "--max-downloads" not in runs[0]
    assert runs[1] == runs[0] + ["--documentary", "--max-downloads", "12"]


# ---------------------------------------------------------------------------------------------- R2. disk room


def test_a_full_disk_skips_the_documentary_intake(ap, db, tmp_path, monkeypatch):
    from src import archive_film
    monkeypatch.setattr("src.documentary_length.photo_target", lambda tid: 61)
    monkeypatch.setattr("src.topic_store.read_queries", lambda path: {})
    _pools(monkeypatch, ap, {"due": {"images": [_photo(i) for i in range(12)]}})
    monkeypatch.setattr(archive_film, "find", lambda *a, **k: pytest.fail("no film search on a full disk"))
    _free(monkeypatch, ap, 7.6)                                         # under 5 GB (pre-flight) + 2.69 GB
    assert "under the 7.7 GB it keeps" in ap.documentary_space_short(tmp_path)   # 5 + (40 x 50 + 500 + 250) / 1024
    assert ap.documentary_refresh_pick([{"id": "due"}], Path("assets")) is None
    assert ap.documentary_film_intake([{"id": "due", "title": "Due"}], db, tmp_path) == []
    _free(monkeypatch, ap, 7.8)
    assert ap.documentary_space_short(tmp_path) is None
    assert ap.documentary_refresh_pick([{"id": "due"}], Path("assets")) == "due"


def test_a_full_disk_is_said_once_until_it_has_room(ap, db, monkeypatch, caplog):
    from src import notifications
    sent, resolved = [], []
    monkeypatch.setattr(notifications, "resolve", lambda db, *keys: resolved.extend(keys) or len(keys))
    monkeypatch.setattr(config, "VIDEO_FORMATS", ["reel"])
    _free(monkeypatch, ap, 1)
    assert ap.documentary_space_notice(db, lambda text, **k: sent.append((text, k))) is None   # Reels only: nothing
    monkeypatch.setattr(config, "VIDEO_FORMATS", ["reel", "documentary"])
    with caplog.at_level("WARNING", logger="src.asset_pipeline"):
        for _ in range(3):   # three nights
            assert ap.documentary_space_notice(db, lambda text, **k: sent.append((text, k)))
    assert len(sent) == 1 and sent[0][1] == {"group": "needs", "key": ap.DOC_SPACE_NOTICE}
    assert "Disk nearly full" in sent[0][0] and "Reels are not affected" in sent[0][0]
    assert len([r for r in caplog.records if "No documentary photo search" in r.getMessage()]) == 3   # one a night
    _free(monkeypatch, ap, 100)
    assert ap.documentary_space_notice(db, lambda text, **k: sent.append((text, k))) is None
    assert resolved == [ap.DOC_SPACE_NOTICE] and not db.get_setting(ap.DOC_SPACE_NOTICE)
    _free(monkeypatch, ap, 1)
    ap.documentary_space_notice(db, lambda text, **k: sent.append((text, k)))
    assert len(sent) == 2                                               # full again: said again, once


def test_pending_film_is_capped_per_topic(ap, db, tmp_path, monkeypatch):
    from src import archive_film
    monkeypatch.setattr("src.documentary_length.photo_target", lambda tid: 61)
    monkeypatch.setattr("src.topic_store.read_queries", lambda path: {})
    waiting = {"full": 2, "one": 1, "big": 0}
    monkeypatch.setattr(archive_film, "pending_list", lambda assets, tid: [(None, {})] * waiting[tid])
    monkeypatch.setattr(archive_film, "pending_mb", lambda assets, tid: 600.0 if tid == "big" else 10.0)
    asked = []
    monkeypatch.setattr(archive_film, "find", lambda topic, spec, assets, **k: asked.append((topic["id"], k)) or
                        {"saved": [], "ask": []})
    topics = [{"id": t, "title": t} for t in ("full", "big", "one")]
    made = ap.documentary_film_intake(topics, db, tmp_path)
    assert [t["id"] for t, _ in made] == ["one"]                       # at the cap: passed over, not recorded
    assert asked == [("one", {"max_clips": 1, "europeana": False, "max_pending_mb": ap.FILM_PENDING_MAX_MB})]
    assert not db.get_setting(ap.FILM_SEARCH_SETTING + "full")


def test_a_film_search_stops_at_the_pending_cap(tmp_path, monkeypatch):
    from src import archive_film
    cands = [{"id": f"c{i}", "source_url": f"https://archive.org/details/c{i}"} for i in range(4)]
    monkeypatch.setattr(archive_film, "archive_candidates", lambda q, k: (cands, []))
    monkeypatch.setattr(archive_film, "europeana_candidates", lambda q, k: pytest.fail("no Europeana"))
    offered = []
    monkeypatch.setattr(archive_film, "_offer", lambda folder, cand: offered.append(cand["id"]) or {"id": cand["id"]})
    monkeypatch.setattr(archive_film, "pending_mb", lambda assets, tid: 300.0 * len(offered))
    found = archive_film.find({"id": "t", "title": "T"}, {"queries": ["q1", "q2"]}, tmp_path, max_clips=4,
                              europeana=False, max_pending_mb=500)
    assert offered == ["c0", "c1"] and len(found["saved"]) == 2         # 600 MB after two: no third film
    offered.clear()
    assert len(archive_film.find({"id": "t2", "title": "T"}, {"queries": ["q"]}, tmp_path,
                                 europeana=False)["saved"]) == 4        # the operator's Find film: as before


# ---------------------------------------------------------------------------------------------- C. pictures first


def test_no_deep_sheet_is_built_when_the_pictures_cannot_reach_the_floor(monkeypatch):
    from src import documentary_length as dl
    from src.script_engine import ScriptEngine
    engine = ScriptEngine()
    built = []
    monkeypatch.setattr(engine, "deep_sheet", lambda topic: built.append(topic["id"]) or {"facts": [{}] * 60})
    monkeypatch.setattr(dl, "deep_facts", lambda tid: None)
    plan = engine.documentary_length({"id": "t"}, photos=12, graphics=3)
    assert built == [] and not plan.documentary and not plan.facts_known
    note = plan.reel_only_note()
    assert "no deep sheet built" in note and "too few pictures" in note and "17 more photos" in note
    assert "verified fact" not in note
    monkeypatch.setattr(dl, "deep_facts", lambda tid: 25)              # a sheet on disk still says its facts
    assert engine.documentary_length({"id": "t"}, photos=12, graphics=3).facts == 25 and built == []
    plan = engine.documentary_length({"id": "t"}, photos=40, graphics=3)   # 5:27 of pictures: the sheet is built
    assert built == ["t"] and plan.documentary and plan.facts == 60


# ---------------------------------------------------------------------------------------------- D. the night window


def test_documentary_work_starts_by_0500_and_ends_before_the_0700_run(ap, monkeypatch):
    run = _local(7, 0)
    assert ap.documentary_window(_local(3, 0)) == run and ap.documentary_window(_local(5, 0)) == run
    for late in (_local(5, 1), _local(8, 0), _local(2, 30), _local(23, 0)):   # 08:00: a misfire grace start
        assert ap.documentary_window(late) is None
    assert ap.documentary_step_fits(1800, _local(6, 30)) and not ap.documentary_step_fits(1800, _local(6, 31))
    assert not ap.documentary_step_fits(60, _local(7, 30))


def test_no_documentary_work_after_the_window(ap, db, tmp_path, monkeypatch):
    from src import archive_film
    monkeypatch.setattr("src.documentary_length.photo_target", lambda tid: 61)
    monkeypatch.setattr("src.topic_store.read_queries", lambda path: {})
    _pools(monkeypatch, ap, {"due": {"images": [_photo(i) for i in range(12)]}})
    monkeypatch.setattr(archive_film, "find", lambda *a, **k: pytest.fail("no film search after 05:00"))
    monkeypatch.setattr(ap, "_now", lambda: _local(5, 30))
    assert ap.documentary_refresh_pick([{"id": "due"}], Path("assets")) is None
    assert ap.documentary_film_intake([{"id": "due", "title": "Due"}], db, tmp_path) == []


def test_no_documentary_pass_starts_after_the_window(ap, monkeypatch):
    """Fix round 2 (ruling 3), the reviewer's 06:20 probe: the topic was picked at 03:00, its turn came at 06:20.
    Before the fix a pass whose fetch alone fitted before 07:00 still started."""
    from src import credits, image_review
    monkeypatch.setattr("src.documentary_length.photo_target", lambda tid: 61)
    state = {"reviewed": True, "images": [_photo(i) for i in range(12)],
             "pool_fetched_at": (datetime.now(UTC) - timedelta(days=10)).isoformat()}
    monkeypatch.setattr(ap, "_load_pool", lambda folder: copy.deepcopy(state))
    monkeypatch.setattr(credits, "rights_gap", lambda rec: "")
    monkeypatch.setattr(ap, "_fetch", lambda *a, **k: pytest.fail("no documentary pass after 05:00"))
    monkeypatch.setattr(image_review, "review_pool", lambda *a, **k: pytest.fail("no review"))
    monkeypatch.setattr(ap, "_now", lambda: _local(6, 20))
    assert ap.documentary_window() is None and ap.documentary_step_fits(ap.FETCH_TIMEOUT)
    assert ap.ensure_pool({"id": "01_topic", "title": "Topic 1"}, Path("assets"), refresh=True, documentary=True)
    assert ap.documentary_pass_seconds(40) == ap.FETCH_TIMEOUT + 40 * ap.REVIEW_SECONDS_PER_PHOTO


def test_a_documentary_refresh_stops_before_the_run(ap, monkeypatch):
    from src import credits, image_review
    monkeypatch.setattr("src.documentary_length.photo_target", lambda tid: 61)
    state = {"reviewed": True, "images": [_photo(i) for i in range(12)],
             "pool_fetched_at": (datetime.now(UTC) - timedelta(days=10)).isoformat()}
    monkeypatch.setattr(ap, "_load_pool", lambda folder: copy.deepcopy(state))
    monkeypatch.setattr(ap, "save_credits", lambda folder, cr: (state.clear(), state.update(copy.deepcopy(cr))))
    monkeypatch.setattr(ap, "pool_lock", lambda *a, **k: contextlib.nullcontext())
    monkeypatch.setattr(ap, "not_ready_reason", lambda *a, **k: "")
    monkeypatch.setattr(image_review, "review_pool", lambda topic, folder: {"status": "approved", "kept": 0})
    monkeypatch.setattr(credits, "rights_gap", lambda rec: "")
    fetches = []

    def fetch(tid, assets_dir, target=None, documentary=False, **k):
        fetches.append(documentary)
        state["images"] = state["images"] + [_photo(100 + len(state["images"]) + i) for i in range(6)]
        return True
    monkeypatch.setattr(ap, "_fetch", fetch)
    # the first pass in the window; a second at 06:30 would end its fetch and review (30 min + 40 x 10 s) after 07:00
    clock = [_local(5, 0), _local(5, 0), _local(6, 30)]
    monkeypatch.setattr(ap, "_now", lambda: clock.pop(0) if len(clock) > 1 else clock[0])
    assert ap.ensure_pool({"id": "01_topic", "title": "Topic 1"}, Path("assets"), refresh=True, documentary=True)
    assert fetches == [True]
    assert "pool_doc_fetched_at" not in state                           # ruling 4: cut by the window, not recorded
    fetches.clear()
    monkeypatch.setattr(ap, "_now", lambda: _local(6, 45))             # too near the run for a first pass
    assert ap.ensure_pool({"id": "01_topic", "title": "Topic 1"}, Path("assets"), refresh=True, documentary=True)
    assert fetches == []                                                # the Reel's pool is settled: nothing


# ---------------------------------------------------------------------------------------------- E. Reel-only inert


def _snapshot(root: Path):
    return {str(p.relative_to(root)): hashlib.sha256(p.read_bytes()).hexdigest()
            for p in sorted(root.rglob("*")) if p.is_file()}


@pytest.mark.parametrize("formats", [["reel"], ["reel", "documentary"]])
def test_a_reel_only_hosts_nightly_intake_asks_nothing_and_writes_nothing(formats, ap, db, tmp_path, monkeypatch):
    """The reviewer's harness (review record, finding E): worst case, a deep sheet exists and a personal Europeana
    key is set. With documentaries off nothing is asked, run or written; the control (on) does reach the intake."""
    from src import documentary_length
    monkeypatch.setattr(config, "VIDEO_FORMATS", formats)
    monkeypatch.setattr(config, "EUROPEANA_API_KEY", "personal-key")
    monkeypatch.setattr(documentary_length, "deep_facts", lambda tid: 60)
    monkeypatch.setattr("src.topic_store.read_queries", lambda path: {})
    asked, runs = _record_requests(monkeypatch), []
    monkeypatch.setattr(ap.subprocess, "run", lambda cmd, **k: runs.append(cmd) or SimpleNamespace(
        returncode=0, stdout="", stderr=""))
    for tid in ("t1", "t2", "t3"):
        (tmp_path / tid).mkdir()
        (tmp_path / tid / "credits.json").write_text(json.dumps({"reviewed": True, "images": [
            _photo(i) for i in range(12)]}), encoding="utf-8")
    topics = [{"id": t, "title": t} for t in ("t1", "t2", "t3")]
    before = _snapshot(tmp_path)
    pick = ap.documentary_refresh_pick(topics, tmp_path)
    film = ap.documentary_film_intake(topics, db, tmp_path)
    if formats == ["reel"]:
        assert pick is None and film == [] and asked == [] and runs == []
        assert _snapshot(tmp_path) == before
        assert all(not db.get_setting(ap.FILM_SEARCH_SETTING + t["id"]) for t in topics)
        from src.control import documentary_photos
        assert documentary_photos("t1", [_photo(i) for i in range(12)]) == ""
    else:
        assert pick == "t1" and len(film) == 1 and _hosts(asked) == ["archive.org"]   # R1: no Europeana


# ---------------------------------------------------------------------------------------------- G. a bare figure


def test_a_caption_that_opens_with_a_bare_figure_keeps_it_for_the_number_check():
    from src import trace_check

    def caption(text):
        return dict(trace_check.surfaces({"title": "The ring", "caption": text}))["caption"]
    assert caption("18. That's how many levels the city had.") == "18. That's how many levels the city had."
    assert caption("1. The stone ring\n2. The walls\n3. The well") == "The stone ring\nThe walls\nThe well"
    assert caption("1. 0:00 Intro") == "Intro"                            # a numbered timestamp is navigation
    assert caption("18. That's it.\n\n3. The ring\n4. Its walls") == "18. That's it.\n\nThe ring\nIts walls"


# ---------------------------------------------------------------------------------------------- fix round 3


def _doc_pool(ap, monkeypatch, state):
    from src import credits, image_review
    monkeypatch.setattr("src.documentary_length.photo_target", lambda tid: 61)
    monkeypatch.setattr(ap, "_load_pool", lambda folder: copy.deepcopy(state))
    monkeypatch.setattr(ap, "save_credits", lambda folder, cr: (state.clear(), state.update(copy.deepcopy(cr))))
    monkeypatch.setattr(ap, "pool_lock", lambda *a, **k: contextlib.nullcontext())
    monkeypatch.setattr(ap, "not_ready_reason", lambda *a, **k: "")
    monkeypatch.setattr(image_review, "review_pool", lambda topic, folder: {"status": "approved", "kept": 0})
    monkeypatch.setattr(credits, "rights_gap", lambda rec: "")


def test_a_busy_pool_is_not_recorded_as_a_documentary_search(ap, monkeypatch):
    """Fix round 3 (R2-1), the reviewer's probe: the pool lock is held at 03:00 (POOL_BUSY_EXIT): no search made."""
    state = {"reviewed": True, "images": [_photo(i) for i in range(12)],
             "pool_fetched_at": (datetime.now(UTC) - timedelta(days=10)).isoformat()}
    _doc_pool(ap, monkeypatch, state)
    runs = []
    monkeypatch.setattr(ap.subprocess, "run", lambda cmd, **k: runs.append(cmd) or SimpleNamespace(
        returncode=ap.POOL_BUSY_EXIT, stdout="", stderr=""))
    ap.ensure_pool({"id": "01_topic", "title": "Topic 1"}, Path("assets"), refresh=True, documentary=True)
    assert len(runs) == 1 and "pool_doc_fetched_at" not in state


def test_a_pass_that_makes_no_search_is_not_recorded_as_a_documentary_search(ap, monkeypatch):
    """Fix round 3 (R2-1): a Reel search an hour ago found nothing (searched_empty_recently), so no search is made."""
    state = {"reviewed": True, "images": [_photo(i) for i in range(12)],
             "pool_fetched_at": (datetime.now(UTC) - timedelta(hours=1)).isoformat(), "pool_fetch_added": 0}
    _doc_pool(ap, monkeypatch, state)
    runs = []
    monkeypatch.setattr(ap.subprocess, "run", lambda cmd, **k: runs.append(cmd) or SimpleNamespace(
        returncode=0, stdout="", stderr=""))
    ap.ensure_pool({"id": "01_topic", "title": "Topic 1"}, Path("assets"), refresh=True, documentary=True)
    assert runs == [] and "pool_doc_fetched_at" not in state


def test_a_made_documentary_search_that_ends_on_its_own_is_recorded(ap, monkeypatch):
    state = {"reviewed": True, "images": [_photo(i) for i in range(12)],
             "pool_fetched_at": (datetime.now(UTC) - timedelta(days=10)).isoformat()}
    _doc_pool(ap, monkeypatch, state)
    monkeypatch.setattr(ap.subprocess, "run", lambda cmd, **k: SimpleNamespace(
        returncode=0, stdout=f"{ap_commons().DOWNLOADS_LINE}5\n", stderr=""))   # nothing added: ends on its own
    ap.ensure_pool({"id": "01_topic", "title": "Topic 1"}, Path("assets"), refresh=True, documentary=True)
    assert "pool_doc_fetched_at" in state


def _fetch_script_with_shared_hold(monkeypatch, ap, argv):
    from src import commons
    from src.db import PipelineDatabase
    sys.path.insert(0, str(ROOT / "scripts"))
    import fetch_commons_images as fetch
    monkeypatch.setattr(commons, "_held_until", {})
    ap.register_holds()
    PipelineDatabase().set_setting(ap.RATE_LIMIT_SETTING, (datetime.now(UTC) + timedelta(hours=1)).isoformat())
    topics = [{"id": "a"}, {"id": "b"}]
    monkeypatch.setattr(fetch, "reconfirm_held", lambda *a: None)
    monkeypatch.setattr(fetch, "PipelineDatabase", lambda: SimpleNamespace(list_all_topics=lambda: topics))
    monkeypatch.setattr("src.topic_store.read_queries", lambda path: {"a": {"queries": ["q"]}, "b": {"queries": ["q"]}})
    monkeypatch.setattr(sys, "argv", ["fetch_commons_images.py", *argv])
    return fetch, commons


@pytest.mark.parametrize("argv", [[], ["--documentary", "--max-downloads", "40"]])
def test_a_shared_hold_stops_the_fetch_script_as_rate_limited(argv, ap, monkeypatch, capsys):
    """Fix round 3 (ruling 2): a hold another process met, already in force: no topic searched, exit 76."""
    fetch, commons = _fetch_script_with_shared_hold(monkeypatch, ap, argv)
    monkeypatch.setattr(fetch, "fetch_topic", lambda *a, **k: pytest.fail("nothing is asked under the hold"))
    assert fetch.main() == commons.RATE_LIMITED_EXIT
    out = capsys.readouterr().out
    assert "rate limited by Wikimedia" in out and "Commons request failed" not in out
    assert commons.HOLD_UNTIL_LINE in out


@pytest.mark.parametrize("argv", [[], ["--documentary", "--max-downloads", "40"]])
def test_a_shared_hold_met_mid_search_exits_rate_limited_not_failed(argv, ap, monkeypatch, capsys):
    """Fix round 3 (ruling 2), the reviewer's race: the hold lands while the script runs; its next request raises
    RateLimited from the shared hold. Before: "Commons request failed", exit 2, recorded as an empty search."""
    fetch, commons = _fetch_script_with_shared_hold(monkeypatch, ap, argv)
    from src.db import PipelineDatabase
    PipelineDatabase().set_setting(ap.RATE_LIMIT_SETTING, "")
    searched = []

    def fetch_topic(topic, *a, **k):
        searched.append(topic["id"])
        PipelineDatabase().set_setting(ap.RATE_LIMIT_SETTING, (datetime.now(UTC) + timedelta(hours=1)).isoformat())
        commons._get("https://commons.wikimedia.org/w/api.php", {"action": "query"})   # held: raises, nothing sent
    monkeypatch.setattr(fetch, "fetch_topic", fetch_topic)
    monkeypatch.setattr("requests.get", lambda *a, **k: pytest.fail("no request under the hold"))
    assert fetch.main() == commons.RATE_LIMITED_EXIT and searched == ["a"]
    out = capsys.readouterr().out
    assert "Commons request failed" not in out and "rate limited by Wikimedia" in out


def test_the_disk_headroom_follows_the_caps(ap, monkeypatch):
    """Fix round 3 (ruling 3): derived from the caps, not a constant."""
    monkeypatch.setattr(config, "COMMONS_DOWNLOAD_MAX_MB", 50)
    monkeypatch.setattr(config, "ARCHIVE_FILM_MAX_MB", 250)
    assert ap.documentary_space_headroom_gb() == (40 * 50 + 500 + 250) / 1024
    monkeypatch.setattr(config, "COMMONS_DOWNLOAD_MAX_MB", 100)
    monkeypatch.setattr(config, "ARCHIVE_FILM_MAX_MB", 1000)
    monkeypatch.setattr(ap, "DOC_DOWNLOADS_PER_NIGHT", 20)
    assert ap.documentary_space_headroom_gb() == (20 * 100 + 500 + 1000) / 1024
    _free(monkeypatch, ap, 8.0)                                         # under 5 + 3.42
    assert "under the 8.4 GB" in ap.documentary_space_short()


def test_an_unreadable_hold_database_is_no_hold_said_once(ap, monkeypatch, caplog):
    """Fix round 3 (ruling 4): read-only with a short timeout; an unreadable database is 'no hold', warned once."""
    import sqlite3

    from src.db import PipelineDatabase
    PipelineDatabase().set_setting("x", "y")   # the database exists
    assert ap.HOLD_READ_TIMEOUT <= 1.0

    def refuse(*a, **k):
        raise sqlite3.OperationalError("database is locked")
    monkeypatch.setattr(sqlite3, "connect", refuse)
    monkeypatch.setattr(ap, "_hold_read_warned", False)
    with caplog.at_level("WARNING", logger="src.asset_pipeline"):
        assert [ap._stored_hold() for _ in range(5)] == [None] * 5
    assert len([r for r in caplog.records if "could not be read" in r.getMessage()]) == 1


# ---------------------------------------------------------------------------------------------- fix round 4


def _held_fetch(ap, monkeypatch, state, add):
    """The fetch subprocess meets Wikimedia's hold (exit 76, a 10-minute hold line), adding `add` photos first."""
    runs = []
    until = (datetime.now(UTC) + timedelta(seconds=600)).isoformat()

    def run(cmd, **k):
        runs.append(cmd)
        state["images"] = state["images"] + [_photo(100 + i) for i in range(add)]
        return SimpleNamespace(returncode=ap_commons().RATE_LIMITED_EXIT,
                               stdout=f"{ap_commons().HOLD_UNTIL_LINE}{until}\n", stderr="")
    monkeypatch.setattr(ap.subprocess, "run", run)
    return runs


@pytest.mark.parametrize("documentary", [False, True])
def test_a_fetch_cut_by_a_hold_that_added_nothing_is_not_an_empty_search(documentary, ap, monkeypatch):
    """Fix round 4 (R3-1): a 10-minute hold met at 03:00 must not make the 07:00 run skip the pool for 21 h. The last
    record stands as it was, and the call does not ask again under the hold."""
    before = (datetime.now(UTC) - timedelta(days=10)).isoformat()
    state = {"reviewed": True, "images": [_photo(i) for i in range(3)], "pool_fetched_at": before,
             "pool_fetch_added": 4}
    _doc_pool(ap, monkeypatch, state)
    runs = _held_fetch(ap, monkeypatch, state, 0)
    ap.ensure_pool({"id": "01_topic", "title": "Topic 1"}, Path("assets"), refresh=True, documentary=documentary)
    assert len(runs) == 1
    assert state["pool_fetched_at"] == before and state["pool_fetch_added"] == 4
    assert not ap.searched_empty_recently(state) and "pool_doc_fetched_at" not in state
    assert ap.rate_limit_hold() is not None


@pytest.mark.parametrize("documentary", [False, True])
def test_a_fetch_cut_by_a_hold_that_added_photos_stays_recorded(documentary, ap, monkeypatch):
    state = {"reviewed": True, "images": [_photo(i) for i in range(3)],
             "pool_fetched_at": (datetime.now(UTC) - timedelta(days=10)).isoformat()}
    _doc_pool(ap, monkeypatch, state)
    runs = _held_fetch(ap, monkeypatch, state, 2)
    ap.ensure_pool({"id": "01_topic", "title": "Topic 1"}, Path("assets"), refresh=True, documentary=documentary)
    assert len(runs) == 1 and state["pool_fetch_added"] == 2
    assert datetime.now(UTC) - datetime.fromisoformat(state["pool_fetched_at"]) < timedelta(minutes=5)
    assert "pool_doc_fetched_at" not in state   # cut by the hold: the documentary's period is not recorded
