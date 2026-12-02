import json
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from src import audio_engine  # noqa: E402
from src.db import PipelineDatabase  # noqa: E402
from tests import tracked_writes

# QF-111: no code a test runs may write a path the release owns (tests/tracked_writes.py); installed before any test.
_TRACKED_GUARD = tracked_writes.install()

CURATED = ROOT / "data" / "scripts" / "derinkuyu_underground_city.json"


@pytest.fixture(autouse=True, scope="session")
def scale_evidence_unchecked_session():
    """TEST ONLY (freeze c7 M4, lander correction 2026-11-28): unit tests of the scale drawing that do not care about
    its derived figure draw it unchecked when they pass no evidence (module fixtures too); production withholds it.
    A test marked `scale_evidence_checked` runs with the production rule (scale_evidence_unchecked below)."""
    from src import graphics
    with graphics.scale_evidence_test_opt_out():
        yield


@pytest.fixture(autouse=True)
def scale_evidence_unchecked(request):
    if not request.node.get_closest_marker("scale_evidence_checked"):
        yield
        return
    from src import graphics
    token = graphics._SCALE_EVIDENCE_TEST_OPT_OUT.set(False)   # the production rule for this test
    try:
        yield
    finally:
        graphics._SCALE_EVIDENCE_TEST_OPT_OUT.reset(token)


@pytest.fixture(autouse=True)
def marine_cache_per_test(monkeypatch):
    """geo.marine_polygons (an lru_cache) never outlives a test that pointed geo.MARINE_FILE elsewhere (ci1 round 4).
    test_figure_truth_r7's map test patched MARINE_FILE to the synthetic world's missing file, so the cache held no
    water; monkeypatch restored the path but not the cache, and a later test in the same worker found no Sea of
    Marmara ("KeyError: 'Sea of Marmara'", "no water named {}"). This fixture depends on monkeypatch, so its
    teardown runs first, while the test's patches still hold: a test that changed MARINE_FILE leaves the cache
    cleared. Tests that keep the real file keep the cache (a reload is about 0.3 s per variant)."""
    from src import geo
    real = geo.MARINE_FILE
    yield
    if geo.MARINE_FILE != real:
        geo.marine_polygons.cache_clear()


@pytest.fixture(autouse=True)
def default_licences(monkeypatch):
    """Tests see the default licence policy (no CC BY-SA), whatever the developer's .env says."""
    from src import config
    monkeypatch.setattr(config, "IMAGES_ALLOW_SHARE_ALIKE", False)
    monkeypatch.setattr(config, "BEAT_IMAGES_ALLOW_SHARE_ALIKE", False)
    # Nor the developer's formats, Shorts switch or retry waits (a test never sleeps a real minute).
    monkeypatch.setattr(config, "VIDEO_FORMATS", ["reel"])
    monkeypatch.setattr(config, "YOUTUBE_SHORTS", False)
    monkeypatch.setattr(config, "LOOP_FOLLOW_OVERLAY", False)   # QF-83's FOLLOW: its own tests turn it on
    monkeypatch.setattr(config, "TELEGRAM_CLEAN_CHAT", False)   # UI-01's clean chat: the test_ui01* tests turn it on
    monkeypatch.setattr(config, "SCENE_PLAN_RETRY_SECONDS", 0.0)
    monkeypatch.setattr(config, "PICTURE_CHECK_RETRY_SECONDS", 0.0)
    # Nor the deployment's model and dry-run choices: production's FREE_TIER_HEAVY=false and
    # CLAUDE_FALLBACK=true failed 8 tests in rc8's on-host suite (2026-10-23), which rolled the update back.
    monkeypatch.setattr(config, "FREE_TIER_HEAVY", True)
    monkeypatch.setattr(config, "CLAUDE_FALLBACK", False)
    monkeypatch.setattr(config, "GEMINI_SPARE_KEY_PERMITTED", False)
    monkeypatch.setattr(config, "ELEVENLABS_IN_DRY_RUNS", False)
    monkeypatch.setattr(config, "MOTION_IN_DRY_RUNS", False)
    monkeypatch.setattr(config, "BOT_RUNS_DRY", True)
    monkeypatch.setattr(config, "SPEECH_SPEEDUP_MAX", 1.08)
    from src import improve
    improve._buffer.clear()  # audit notes buffered by one test are not another test's findings


@pytest.fixture(autouse=True)
def no_claude(monkeypatch):
    """Tests never call the real API unless they patch it in explicitly."""
    monkeypatch.setattr("src.llm.ANTHROPIC_API_KEY", "")


@pytest.fixture(autouse=True)
def root_logging_restored():
    """Each test leaves the root logger as it found it (its handlers, level and the _pipeline_configured flag; the
    levels setup_logging sets on noisy library loggers are not restored and need not be). ops.setup_logging() (run by main.main) adds a
    StreamHandler bound to the sys.stderr of the moment, which under pytest is the test's capture; once pytest
    closes it, a later test on the same worker that logs or flushes root handlers raised "I/O operation on closed
    file" (test_integrity_gates, after test_script_library or test_regenerate_reason; QF-96, 2026-11-10)."""
    import logging
    root = logging.getLogger()
    handlers, level = list(root.handlers), root.level
    configured = getattr(root, "_pipeline_configured", None)
    yield
    for handler in [h for h in root.handlers if h not in handlers]:
        root.removeHandler(handler)
        handler.close()
    root.setLevel(level)
    # False, not deleted: setup_logging reads it with a False default, and a test's monkeypatch may still undo it.
    root._pipeline_configured = bool(configured)


@pytest.fixture(autouse=True)
def no_real_services(monkeypatch):
    """
    Tests must never reach a real service. Credentials read from the developer's .env are
    blanked, and any real network connection fails the test outright. (An earlier version
    let orchestrator tests send real Telegram alerts such as "Publish outcome unknown for r1".)
    """
    import socket

    monkeypatch.setattr("src.gemini.GEMINI_API_KEY", "")
    for name in ("TELEGRAM_BOT_TOKEN", "TELEGRAM_CHAT_ID", "ELEVENLABS_API_KEY", "UPLOAD_POST_API_KEY", "GEMINI_API_KEY",
                 "KLING_API_KEY", "AZURE_SPEECH_KEY",
                 "META_ACCESS_TOKEN", "META_PAGE_ACCESS_TOKEN", "HEALTHCHECK_PING_URL"):
        monkeypatch.setattr(f"src.config.{name}", "")
    monkeypatch.setattr("src.config.TELEGRAM_APPROVER_IDS", set())
    monkeypatch.setattr("src.config.GEMINI_FREE_API_KEY", "")
    monkeypatch.setattr("src.config.SCRIPT_ENGINE", "claude")  # free-engine tests opt in explicitly
    # Settings a developer's .env changes must not change test outcomes; tests opt in explicitly.
    monkeypatch.setattr("src.config.VOICE_REQUIRE_LICENSED", False)
    # QF-33: no platform is monetised unless a test says so, as the voice licence gate above: with the shipped default
    # every library track would be skipped for Content ID (none is cleared), and tests of picking, rotation and the
    # pipeline's music would test the drone instead. tests/test_qf33_content_id_music.py opts in.
    monkeypatch.setattr("src.config.MONETISED_PLATFORMS", frozenset())
    monkeypatch.setattr("src.config.PAID_FALLBACK_LIGHT_MONTHLY_USD", 0.0)
    monkeypatch.setattr("src.config.GROQ_LIGHT_FALLBACK", False)  # a local .env never changes test behaviour
    monkeypatch.setattr("src.config.FREE_LIGHT_MODEL", "")
    monkeypatch.setattr("src.config.BACKUP_TRANSPORT", "sync-folder")
    monkeypatch.setattr("src.config.GEMINI_SPARE_KEY_PERMITTED", False)
    monkeypatch.setattr("src.upscale.ONNX_MODEL", Path(__file__).parent / "no_such_model.onnx")  # tests opt in to real inference
    monkeypatch.setattr("src.config.PAID_FALLBACK_HEAVY_MONTHLY_USD", 0.0)
    monkeypatch.setattr("src.config.MEDIA_MONTHLY_BUDGET_USD", 0.0)
    monkeypatch.setattr("src.audio_engine.VOICE_PREFER", "elevenlabs")  # the code's default
    monkeypatch.setattr("src.telegram_bot.TELEGRAM_BOT_TOKEN", "")
    monkeypatch.setattr("src.telegram_bot.TELEGRAM_CHAT_ID", "")
    monkeypatch.setattr("src.telegram_bot.TELEGRAM_APPROVER_IDS", set())
    monkeypatch.setattr("src.audio_engine.ELEVENLABS_API_KEY", "")
    monkeypatch.setattr("src.audio_engine.AZURE_SPEECH_KEY", "")
    monkeypatch.setattr("src.audio_engine.AZURE_SPEECH_REGION", "")
    # The code's default (QF-127): a developer's .env never declares a paid Azure tier for the tests.
    monkeypatch.setattr("src.config.AZURE_SPEECH_TIER", "F0")
    monkeypatch.setattr("src.audio_engine.AZURE_SPEECH_TIER", "F0")
    monkeypatch.setattr("src.control.HEALTHCHECK_PING_URL", "")
    # Every credential the log masker knows, blanked in config too: a failing test once printed a real key.
    from src import config as _config
    from src.ops import SecretMasker
    for _name in SecretMasker.SECRET_NAMES:
        monkeypatch.setattr(_config, _name, "")
    monkeypatch.setattr("src.config.COMMONS_CONTACT", "")

    def blocked(*args, **kwargs):
        raise RuntimeError("Tests may not open real network connections; mock the call instead.")

    monkeypatch.setattr(socket.socket, "connect", blocked)
    monkeypatch.setattr(socket, "create_connection", blocked)
    # Scripts are measured by speaking them (edge-tts); offline that is "unmeasurable". Tests of the
    # measurement itself use the real_measure fixture.
    monkeypatch.setattr(audio_engine, "measure_spoken_seconds", lambda text, speed=1.0: None)


TEST_FACT_RECORD_KEY = "test-only-fact-record-key-0123456789abcdef"


@pytest.fixture(autouse=True)
def fact_record_key(no_real_services, monkeypatch):
    """Fact-check records are signed under FACT_RECORD_KEY (src/record_signing.py): tests sign and verify under this
    test key, never a developer's .env key (no_real_services blanks the real one first). A test of a missing or
    rotated key sets config.FACT_RECORD_KEY itself."""
    from src import config, record_signing
    monkeypatch.setattr(config, "FACT_RECORD_KEY", TEST_FACT_RECORD_KEY)
    monkeypatch.setattr(record_signing, "_warned", set())
    return TEST_FACT_RECORD_KEY


@pytest.fixture
def card_last_guard(monkeypatch):
    """Lane F cycle 2: the myth field gate takes only copy that every format's myth card sets
    (design_cards.myth_fit_problem, run by card_fields.findings). Tests of the myth card's OWN refusals and fits (the
    last guard: one format's line limit, its source line, its floors) install fields past that gate with this; the
    gate itself is tested in tests/test_freeze_lane_f.py."""
    from src import design_cards
    monkeypatch.setattr(design_cards, "myth_fit_problem", lambda *a, **k: "")
    # the field gate's length as before the copy rule (160), so the card's own character gates are reached too
    monkeypatch.setattr(design_cards, "myth_chars_max", lambda: 160)


def stamp_as_checked(payload, sheet_path):
    """The fact review as main._verify_final_copy records it after both (mocked) checkers passed on the payload's
    copy, with their signed runs (operator decision 2026-11-04: record_fact_review refuses a stamp without them).
    For tests whose subject is not the checkers themselves."""
    from src.fact_evidence import stamp_checked_review
    audit = {"claim": "mocked", "where": "title", "fact_ids": [], "claim_type": "rhetorical_framing",
             "verdict": "traced", "note": ""}
    stamp_checked_review(payload, sheet_path, (True, 100.0, [audit], "mock trace check"),
                         ("pass", 100.0, [dict(audit, verdict="supported", quote_ids=[])], "mock evidence check"),
                         {"trace_check": "mock-trace", "evidence_check": "mock-evidence"})
    return payload


@pytest.fixture
def checked_stamp():
    """stamp_as_checked, as a fixture."""
    return stamp_as_checked


@pytest.fixture
def thennow_stand_ins(monkeypatch):
    """The then-and-now tests of markers, plates, glows and motion draw synthetic pairs of one size that no
    registration made: stand-in pairings (as the board's dev pairs are), drawn as at base and recorded unregistered.
    Freeze cycle 6 (THENNOW round 3, R4): production draws registered pairs only and refuses one unfit for a format;
    that rule is tested on registered pairs in tests/test_freeze_thennow_c6.py."""
    from src import then_now
    monkeypatch.setattr(then_now, "is_registered", lambda old_size, new_size: False)


@pytest.fixture(autouse=True)
def no_stale_slowdown(monkeypatch):
    """The slow-step note (src/slowdown.py) is process-wide: one test's "free model busy" showed on a later test's
    progress card in the full suite (2026-10-28)."""
    from src import slowdown
    monkeypatch.setattr(slowdown, "_latest", {})


@pytest.fixture(autouse=True)
def drained_bots(no_real_services, monkeypatch):
    """Every bot a test makes is drained before that test's patches (and the network block above) are undone: a
    navigation thread left running sent a real editMessageReplyMarkup with a test token once its stub was gone
    (HTTP 401 in the full suite, 2026-10-28)."""
    import threading
    import weakref
    from src.telegram_bot import TelegramApprovalBot
    made = weakref.WeakSet()
    real_init = TelegramApprovalBot.__init__

    def tracked(self, *args, **kwargs):
        real_init(self, *args, **kwargs)
        made.add(self)
    monkeypatch.setattr(TelegramApprovalBot, "__init__", tracked)
    yield
    for bot in list(made):
        waiter = threading.Thread(target=bot.drain, daemon=True)  # never hang the suite on a stuck test job
        waiter.start()
        waiter.join(10)


_COUNT_THREADS = ("photo-set-count", "photo-set-redraw")


def _reset_photo_set_count() -> list[str]:
    """control's photo-set count back to a new process's (QF-137): its counter and redraw threads joined first, then
    no set counted, none pending, no counter, no caller told "counting", no bot listening. Returns the names of
    the count's threads still alive after a minute."""
    import threading
    import time

    from src import control
    deadline = time.monotonic() + 60
    for thread in [t for t in threading.enumerate() if t.name in _COUNT_THREADS]:
        # threading.enumerate() also lists a thread still in start() (its "limbo"); joining it then raises
        # "cannot join thread before it is started" (CI 44596810807 teardown), so wait for it to start, then join
        while True:
            try:
                thread.join(max(0.0, deadline - time.monotonic()))
                break
            except RuntimeError:
                if time.monotonic() >= deadline:
                    break
                time.sleep(0.01)
    alive = [t.name for t in threading.enumerate() if t.name in _COUNT_THREADS and t.is_alive()]
    with control._count_lock:
        control._READY_CACHE.clear()
        control._count_pending.clear()
        control._counter = None
        control._count_shown = False
    control.when_pools_counted(None)
    return alive


@pytest.fixture(autouse=True)
def photo_set_count_reset(drained_bots):
    """Every test starts and ends with control's photo-set count as a new process has it (QF-137). The count is
    module state (src/control.py, QF-115): the sets' answers, the pending sets, the background counter and the bot
    listening for it outlived their test on a pytest-xdist worker. A layout tick's ready_pools(wait=0) then saw
    whatever an earlier test on that worker left: answers already known, or a counter that finished between the
    test's two ticks and sent "Photo sets not ready" (QF-135's shard 6, every run). A counter or redraw a test
    started is joined at its end, before its patches and fake Bot API are undone; one still running after a minute
    fails the test rather than reach the next."""
    _reset_photo_set_count()
    yield
    alive = _reset_photo_set_count()
    assert not alive, f"the photo-set count's threads outlived the test: {alive}"


_REAL_MEASURE = audio_engine.measure_spoken_seconds


@pytest.fixture
def real_measure():
    return _REAL_MEASURE


@pytest.fixture(autouse=True)
def no_repo_writes(monkeypatch, tmp_path_factory):
    """Tests must never change the repository's own data: operator issue reports go to a temp
    folder, and music use counts to a temp copy of the library (orchestrator tests pick real
    tracks). An earlier version filed ~90 fake issues and inflated real track use counts."""
    from src import music
    sandbox = tmp_path_factory.mktemp("repo_writes")
    monkeypatch.setattr("src.config.ISSUES_DIR", sandbox / "issues")
    monkeypatch.setattr("src.config.LOG_DIR", sandbox / "logs")
    monkeypatch.setattr("src.config.BACKUP_STATUS_FILE", sandbox / "backup-status.json")  # never data/'s receipt
    monkeypatch.setattr("src.env_sync.ROOT", sandbox)  # a daemon started by a test never touches the real .env
    monkeypatch.setattr("src.audio_engine.PACE_FILE", sandbox / "voice_pace.json")
    monkeypatch.setattr("src.colour_balance.CACHE_DIR", sandbox / "colour_balance")  # balanced copies of test photos
    monkeypatch.setattr("src.museum_sources.CACHE_FILE", sandbox / "museum_search.json")  # never a real run's searches
    monkeypatch.setattr("src.script_engine.WORD_PACE_FILE", sandbox / "word_pace.json")
    # A test that spends a budget to its cap must not mark the real environment's provider as shut.
    monkeypatch.setattr("src.provider_status._file", lambda: sandbox / "provider_status.json")
    # Pool preparation fetches in a child process the socket block can't reach; tests opt in.
    monkeypatch.setattr("src.asset_pipeline.ensure_pool", lambda topic, assets_dir=None, beats=None: True)
    library = sandbox / "library.json"
    if music.LIBRARY.exists():
        library.write_bytes(music.LIBRARY.read_bytes())
    monkeypatch.setattr(music, "LIBRARY", library)
    # QF-111: this host's own copies of tracked files (src/host_state.py): never the developer's data/host/.
    monkeypatch.setattr("src.config.HOST_STATE_DIR", sandbox / "host")


@pytest.fixture(autouse=True)
def tracked_tree_untouched():
    """QF-111: a test fails when the code it ran wrote, replaced or deleted a path the release owns: a tracked file,
    or any path in the checkout git does not ignore (the write itself is refused, so the tree stays as it was).
    Runtime state belongs in gitignored places (src/host_state.py, the DB)."""
    _TRACKED_GUARD.take()
    yield
    found = _TRACKED_GUARD.take()
    assert not found, "release-owned paths written by the code under test (QF-111):\n" + "\n".join(found)


def pytest_sessionstart(session):
    if not hasattr(session.config, "workerinput"):   # the controller (or a run without xdist), once
        session.config._tracked_tree_before = tracked_writes.tree_state()


def pytest_sessionfinish(session, exitstatus):
    """QF-111: a child process a test started (a script) is outside the audit hook: the checkout's tracked and
    not-ignored files must be as the session found them, or the run fails with the files named."""
    if hasattr(session.config, "workerinput") or not hasattr(session.config, "_tracked_tree_before"):
        return
    changed = tracked_writes.changed_since(session.config._tracked_tree_before, tracked_writes.tree_state())
    if changed:
        sys.stderr.write("\nQF-111: the test run changed release-owned files: " + ", ".join(changed) + "\n")
        session.exitstatus = pytest.ExitCode.TESTS_FAILED


@pytest.fixture(autouse=True)
def fresh_render_state():
    """Every test starts with an empty per-thread slide state (multi_format._render_state: subject, Facebook copy,
    heading frame). A carousel render leaves its subject on the thread, and a test that drew a slide without naming
    one passed only when an earlier test on the same worker had left a subject behind; CI's shards split files by
    test id, so the order no longer supplied it (QF-137b)."""
    from src import multi_format
    multi_format._render_state.__dict__.clear()
    yield
    multi_format._render_state.__dict__.clear()


# QF-75: map tests that fail on int6's own code, found once CI ran them with the map data (they had skipped there).
# maps16 round 6 fixes them (RULINGS-wave1). Strict: a fixed test fails as XPASS and must then leave this list.
KNOWN_FAILURES = {
    "tests/test_qf20_neighbour_layout.py::test_visible_neighbour_retained_with_scale_bar_and_other_labels[athos]",
    "tests/test_qf20_neighbour_layout.py::test_visible_neighbour_retained_with_scale_bar_and_other_labels[barak]",
    "tests/test_qf20_neighbour_layout.py::test_visible_neighbour_retained_with_scale_bar_and_other_labels[goree-wide]",
    "tests/test_round16_review_2026_11_05.py::test_luxembourg_names_its_home[16x9]",
    "tests/test_round11_review_2026_11_04.py::test_a_polar_render_is_drawn_polar_and_never_fades_past_a_pole"
    "[svalbard-size0]",
    "tests/test_globe_relief_2026_11_03.py::test_home_relief_is_quiet_and_its_coast_has_no_teal[derinkuyu]",
    "tests/test_freeze_lane_a_c3.py::test_the_close_up_is_framed_on_the_site_with_named_context[paracas-16x9]",
    # run 46824073365 (every map test running): 32 more on int6's code, ruled the same way
    # (ci1 round 4: the Lalibela seas, the smaller seas and the water at the site left this list. They failed only
    # after test_figure_truth_r7's map test left geo.marine_polygons cached on a missing MARINE_FILE; with
    # conftest.marine_cache_per_test they pass in any order.)
    "tests/test_round12_review_2026_11_04.py::test_schengen_16x9_frames_luxembourg_to_hold_its_name",
    "tests/test_round13_review_2026_11_04.py::test_the_sweep_draws_only_names_the_verifier_passes[42-16x9]",
    "tests/test_round13_review_2026_11_04.py::test_the_sweep_draws_only_names_the_verifier_passes[53-16x9]",
    "tests/test_round13_review_2026_11_04.py::test_the_sweep_draws_only_names_the_verifier_passes[54-16x9]",
    "tests/test_round13_review_2026_11_04.py::test_the_sweep_draws_only_names_the_verifier_passes[56-16x9]",
    "tests/test_round13_review_2026_11_04.py::test_the_sweep_draws_only_names_the_verifier_passes[56-9x16]",
    "tests/test_round15_review_2026_11_05.py::test_the_directives_places_name_their_home_or_drop_it_with_a_reason"
    "[liechtenstein-16x9]",
    "tests/test_round15_review_2026_11_05.py::test_the_directives_places_name_their_home_or_drop_it_with_a_reason"
    "[liechtenstein-9x16]",
    "tests/test_round15_review_2026_11_05.py::test_the_directives_places_name_their_home_or_drop_it_with_a_reason"
    "[vatican-16x9]",
    "tests/test_round15_review_2026_11_05.py::test_the_directives_places_name_their_home_or_drop_it_with_a_reason"
    "[vatican-9x16]",
    "tests/test_round15_review_2026_11_05.py::test_the_sweep_names_every_home_and_passes_the_independent_check"
    "[106-16x9]",
    "tests/test_round15_review_2026_11_05.py::test_the_sweep_names_every_home_and_passes_the_independent_check"
    "[137-16x9]",
    "tests/test_round15_review_2026_11_05.py::test_the_sweep_names_every_home_and_passes_the_independent_check"
    "[15-16x9]",
    "tests/test_round15_review_2026_11_05.py::test_the_sweep_names_every_home_and_passes_the_independent_check"
    "[164-16x9]",
    "tests/test_round15_review_2026_11_05.py::test_the_sweep_names_every_home_and_passes_the_independent_check"
    "[185-16x9]",
    "tests/test_round15_review_2026_11_05.py::test_the_sweep_names_every_home_and_passes_the_independent_check"
    "[42-16x9]",
    "tests/test_round15_review_2026_11_05.py::test_the_sweep_names_every_home_and_passes_the_independent_check"
    "[42-9x16]",
    "tests/test_round15_review_2026_11_05.py::test_the_sweep_names_every_home_and_passes_the_independent_check"
    "[43-16x9]",
    "tests/test_round15_review_2026_11_05.py::test_the_sweep_names_every_home_and_passes_the_independent_check"
    "[43-9x16]",
    "tests/test_round15_review_2026_11_05.py::test_the_sweep_names_every_home_and_passes_the_independent_check"
    "[44-16x9]",
    "tests/test_round15_review_2026_11_05.py::test_the_sweep_names_every_home_and_passes_the_independent_check"
    "[44-9x16]",
    "tests/test_round15_review_2026_11_05.py::test_the_sweep_names_every_home_and_passes_the_independent_check"
    "[45-16x9]",
    "tests/test_round15_review_2026_11_05.py::test_the_sweep_names_every_home_and_passes_the_independent_check"
    "[45-9x16]",
    "tests/test_round15_review_2026_11_05.py::test_the_sweep_names_every_home_and_passes_the_independent_check"
    "[47-16x9]",
    "tests/test_round15_review_2026_11_05.py::test_the_sweep_names_every_home_and_passes_the_independent_check"
    "[59-16x9]",
    "tests/test_round15_review_2026_11_05.py::test_the_sweep_names_every_home_and_passes_the_independent_check"
    "[59-9x16]",
    "tests/test_round15_review_2026_11_05.py::test_the_sweep_names_every_home_and_passes_the_independent_check"
    "[72-16x9]",
    "tests/test_round15_review_2026_11_05.py::test_the_sweep_names_every_home_and_passes_the_independent_check"
    "[93-16x9]",
    "tests/test_round15_review_2026_11_05.py::test_the_sweep_names_every_home_and_passes_the_independent_check"
    "[95-9x16]",
}



def pytest_collection_modifyitems(config, items):
    for item in items:
        if item.nodeid in KNOWN_FAILURES:
            item.add_marker(pytest.mark.xfail(strict=True, reason="maps16 round 6 (RULINGS-wave1)"))


def pytest_configure(config):
    config.addinivalue_line("markers", "scale_evidence_checked: render_scale without evidence withholds the derived "
                            "figure, as in production (freeze c7 M4)")
    config.addinivalue_line("markers", "real_unesco: the test reads the real downloaded UNESCO site list (read only)")


@pytest.fixture(autouse=True)
def scratch_unesco_cache(request, monkeypatch, tmp_path_factory):
    """Tests never write the real UNESCO cache: a failed (blocked) download once left an empty stub there that the
    next run took for the real list (2026-10-29). The cache is a scratch path unless a test is marked real_unesco,
    and the in-memory download back-off starts empty either way."""
    from src import unesco
    monkeypatch.setattr(unesco, "_failed_downloads", {})
    if request.node.get_closest_marker("real_unesco") is None:
        monkeypatch.setattr(unesco, "CACHE_FILE", tmp_path_factory.mktemp("unesco") / "sites.xml")


@pytest.fixture
def db(tmp_path):
    bank = tmp_path / "topic_bank.json"
    bank.write_text(json.dumps({"topics": [
        {"id": f"0{i}_topic", "title": f"Topic {i}", "hook": "h", "location": {"name": "X", "country": "Y"}}
        for i in range(1, 4)
    ]}), encoding="utf-8")
    return PipelineDatabase(db_path=tmp_path / "test.db", topic_bank_file=bank)


@pytest.fixture
def curated_payload():
    data = json.loads(CURATED.read_text(encoding="utf-8"))
    payload = {k: v for k, v in data.items() if not k.startswith("_")}
    # Positive guardrail fixture: keep the curated facts with an admissible hook.
    # The repository's older curated file itself is still checked as supplied.
    opening = "In Cappadocia, a house renovation in 1963 revealed an underground tunnel."
    payload["narration_script"] = opening + " " + payload["narration_script"].split(". ", 1)[1]
    payload["hook_sentence"] = opening
    # QF-16: the curated penultimate sentence ("Its earliest tunnels may be nearly three thousand years old, and ...")
    # is qualified, so it would get the one hedge edit and ship flagged; the positive fixture's payoff is the same
    # sentence's other supplied fact, unhedged. The repository's curated file itself still faces the real rule.
    sentences = payload["narration_script"].split(". ")
    sentences[-2] = "Byzantine-era Christians later expanded its tunnels to hide from raids"
    payload["narration_script"] = ". ".join(sentences)
    # QF-15: the penultimate sentence is the payoff; it names the opening's "tunnel".
    payload["payoff_sentence"] = payload["narration_script"].split(". ")[-2] + "."
    payload.update({"topic_id": "derinkuyu_underground_city", "origin": "curated",
                    "location": {"name": "Derinkuyu", "country": "Turkey"}})
    return payload


@pytest.fixture
def delivered_review(db, tmp_path):
    """Seed a real artifact binding; old tests must not approve an unbound card."""
    from src.telegram_state import initialize, put, review_fingerprint
    def prepare(run_id, message_id):
        initialize(db)
        directory = tmp_path / ("review_" + run_id)
        directory.mkdir(exist_ok=True)
        (directory / "master.mp4").write_bytes(b"offline video")
        (directory / "thumbnail_cover.jpg").write_bytes(b"offline cover")
        if not db.get_run(run_id):
            db.create_run(run_id, "01_topic")
        db.update_run(run_id, "pending_approval", master_video_path=directory / "master.mp4")
        db.record_approval(run_id, "01_topic", message_id)
        fingerprint = review_fingerprint(db, run_id)
        put(db, "review-media", run_id, fingerprint)
        put(db, "review-card", f"{run_id}:{message_id}", fingerprint)
        return directory
    return prepare


@pytest.fixture(autouse=True, scope="session")
def idle_progress_ticker():
    """A progress ticker started by a test sleeps a day, not a minute: one that outlived its test woke after the
    per-test network block was lifted and made a real Telegram request (verification, 2026-10-25). A test of
    the ticker itself sets its own interval on its bot."""
    from src.telegram_bot import TelegramApprovalBot
    saved = TelegramApprovalBot.PROGRESS_TICK_SECONDS
    TelegramApprovalBot.PROGRESS_TICK_SECONDS = 86400
    yield
    TelegramApprovalBot.PROGRESS_TICK_SECONDS = saved


@pytest.fixture(autouse=True, scope="session")
def scratch_output_dir(tmp_path_factory):
    """Nothing a test makes lands in the real output folder: the card ledgers of test runs (run_f, run_x, ...)
    piled up under output/ for days (2026-10-25). Session-wide, so a bot thread that outlives its test (a
    decision recorded from a worker pool) still writes to the scratch folder, not the real one."""
    from src import config
    scratch = tmp_path_factory.mktemp("runs")
    previous = config.OUTPUT_DIR
    config.OUTPUT_DIR = scratch
    main_module = sys.modules.get("main")
    previous_main = getattr(main_module, "OUTPUT_DIR", None)
    if main_module is not None:
        main_module.OUTPUT_DIR = scratch
    yield scratch
    config.OUTPUT_DIR = previous
    if main_module is not None and previous_main is not None:
        main_module.OUTPUT_DIR = previous_main


@pytest.fixture
def plate_form_base(monkeypatch):
    """The base plate form selected (RR_PLATE_FORM=base). Lander ruling 2026-11-28 (third review, MERGE + FLIP): the
    block family is the default; a test pinning the integration-5 bands, hook plate or myth panel (base, kept for
    measurement and rollback) selects base explicitly; the block's own rules are pinned in tests/test_plate_form_c6.py."""
    monkeypatch.setenv("RR_PLATE_FORM", "base")
