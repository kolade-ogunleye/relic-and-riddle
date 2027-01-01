import json
import os
import pkgutil
import re
import sys
import threading as _threading
import time as _time
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

# First release, round 6: a test session's settings are the code's defaults plus what each test sets, never the
# checkout's .env. The suite also runs in the production tree during an install, beside production's .env: a
# rehearsal there failed 85 tests on that file's values (most of them caption tests, on FONT_SIZE), and a failure
# rolls the install back. src/config.py does not read the .env file this variable names
# (config.ENV_FILE_SWITCH), so it is set before src is first imported; xdist workers and the child processes a
# test starts inherit it, and a child given an application root of its own (RELIC_APP_ROOT) still reads its own.
# What the real environment itself sets still applies (it is named in the run's header).
APP_ROOT = Path(os.environ.get("RELIC_APP_ROOT") or ROOT).resolve()   # config.BASE_DIR, before src is imported
ENV_FILE = APP_ROOT / ".env"
os.environ["RELIC_IGNORE_ENV_FILE"] = str(ENV_FILE)
_TEMPLATE = ROOT / ".env.example"
SETTINGS_FROM_THE_ENVIRONMENT = sorted(
    set(re.findall(r"^#?\s*([A-Z][A-Z0-9_]*)=", _TEMPLATE.read_text(encoding="utf-8"), re.MULTILINE))
    & set(os.environ)) if _TEMPLATE.is_file() else []

from src import audio_engine  # noqa: E402
from src.db import PipelineDatabase  # noqa: E402
from tests import real_state, telegram_guard, tracked_writes

# QF-111: no code a test runs may write a path the release owns (tests/tracked_writes.py); installed before any test.
_TRACKED_GUARD = tracked_writes.install()
# First release, M1: nor may it open the checkout's real database, or write its logs, host state or .env
# (tests/real_state.py). The suite also runs in the production tree, inside an install window.
REAL_DATABASE = PipelineDatabase.__init__.__defaults__[0]   # data/pipeline.db under the application root
_DATABASE_INIT = PipelineDatabase.__init__
_REAL_STATE_GUARD = real_state.install({ROOT, REAL_DATABASE.parent.parent})
# Round 10: the application's output folder (config.OUTPUT_DIR as src/config.py defines it), where a host keeps its
# run folders. Named here from the application root, not read from config: the session's fixture replaces that name.
REAL_OUTPUT = APP_ROOT / real_state.OUTPUT

# rc88 (a carousel test's runaway): a test's stand-in for time.sleep (monkeypatch.setattr(<module>.time, "sleep", ...),
# as the planner's retry wait is stubbed) replaced the one time.sleep of the process, so it also reached the threads
# earlier tests had left running. A bot loop's review sweep stranded by another test turned on a stand-in that returns
# at once, logging a warning each turn into the running test's capture, and one pytest-xdist worker grew past 12 GB
# inside the carousel test. A stand-in now answers only the thread that set it and the threads started while it is
# set; every thread that was already running sleeps for real.
_REAL_SLEEP = _time.sleep
_SETATTR = pytest.MonkeyPatch.setattr


def sleep_for_this_test(stand_in):
    """`stand_in` for the threads of the test that sets it; the real time.sleep for every thread already running."""
    others = set(_threading.enumerate()) - {_threading.current_thread()}

    def sleep(seconds):
        return (_REAL_SLEEP if _threading.current_thread() in others else stand_in)(seconds)
    return sleep


def _is_time_module(path):
    """Whether the dotted `path` ("time", "src.scene_planner.time") names the time module."""
    try:
        return pkgutil.resolve_name(path) is _time
    except (ImportError, AttributeError, ValueError):   # setattr itself says what is wrong with the path
        return False


def _scoped_setattr(self, target, *args, **kwargs):
    """setattr with a stand-in for time.sleep scoped. Only pytest's public signature is used (setattr(module, "sleep",
    f) and setattr("a.b.time.sleep", f)): its private names change between releases."""
    if isinstance(target, str):
        path, _, attr = target.rpartition(".")
        if len(args) == 1 and attr == "sleep" and callable(args[0]) and _is_time_module(path):
            args = (sleep_for_this_test(args[0]),)
    elif target is _time and len(args) >= 2 and args[0] == "sleep" and callable(args[1]):
        args = (args[0], sleep_for_this_test(args[1]), *args[2:])
    return _SETATTR(self, target, *args, **kwargs)


pytest.MonkeyPatch.setattr = _scoped_setattr


def _stop_unless_the_env_file_was_skipped():
    """The session does not start unless src.config (imported by the lines above, after the switch was set) took
    nothing from the checkout's .env and says that it skipped it. Called once a process, from pytest_configure,
    before any test or fixture. Not at this file's top level (round 8): pytest loads this file as `conftest`, and
    a test that writes `from tests.conftest import ...` in its body executes it a second time under that name,
    inside a test, where entry_points_start_in_a_test has put config.ENV_FILE_IGNORED down. What this verifies
    (the file was not read) and what that fixture clears (the flag the application's refusal reads) are two facts;
    read at the top level, the second stopped 44 tests in CI wherever no file collected by the same process had
    made that import first."""
    settings = sys.modules["src.config"]
    if settings.ENV_FILE_KEYS or settings.ENV_FILE_SWITCH != "RELIC_IGNORE_ENV_FILE":
        raise pytest.UsageError(f"src.config took {len(settings.ENV_FILE_KEYS)} setting(s) from {ENV_FILE}: it was "
                                "imported before tests/conftest.py named that file as not to be read")
    if not settings.ENV_FILE_IGNORED:
        raise pytest.UsageError(f"src.config does not say that {ENV_FILE} was not read (config.ENV_FILE_IGNORED)")


# TG-G10 review F2: no code a test runs, nor a thread it leaves, may reach api.telegram.org (tests/telegram_guard.py)
telegram_guard.install()
# Test files whose leftover requests are only reported (warn-and-record), not failed: owned outside the change that
# added the guard, listed for their owners until their bots' threads stop with their tests. Empty: TG-G10 round 3
# made drain cancel the nudge and layout timers that the UI-01 files' bots left running.
TELEGRAM_GUARD_WARN_ONLY: frozenset[str] = frozenset()


@pytest.fixture(autouse=True)
def no_real_telegram(request):
    """Fails the test whose code (or a thread it started) tried to reach the real Telegram Bot API."""
    nodeid = request.node.nodeid
    left = telegram_guard.unreported_late()   # a thread an earlier test left running, caught between tests
    telegram_guard.begin(nodeid)
    blamed = [r for r in left if str(r["test"]).partition("::")[0] not in TELEGRAM_GUARD_WARN_ONLY]
    if blamed:
        pytest.fail("A thread left running by an earlier test tried the real Telegram Bot API after it ended: "
                    + "; ".join(f"{r['test']}: {r['url']} from {r['thread']}" for r in blamed), pytrace=False)
    yield
    telegram_guard.end()
    tried = telegram_guard.made_by(nodeid)
    probe = request.node.get_closest_marker("network_block_probe") is not None   # a proof of the block (guard doc)
    if tried and not probe and nodeid.partition("::")[0] not in TELEGRAM_GUARD_WARN_ONLY:
        pytest.fail("Real Telegram Bot API requests were tried (and refused): "
                    + "; ".join(f"{r['url']} from {r['thread']}" for r in tried), pytrace=False)

@pytest.fixture(autouse=True)
def entry_points_start_in_a_test():
    """Round 7: the application's entry points refuse to start in a process that skipped its own .env
    (config.ENV_FILE_IGNORED: service_runtime.configure(), main.py bot and daemon). The test session is that
    process by design, and its tests start those entry points in-process on made-up state, so each test runs with
    the fact put down; the tests of the refusal raise it again (tests/test_env_file_not_read.py). Per test, not
    once: a test that executes src.config again computes it afresh. Not through monkeypatch: a test that calls
    monkeypatch.undo() half-way (tests/test_rc_regenqueue.py) would take this back with its own patches. A child
    process is not touched by this."""
    settings = sys.modules["src.config"]
    found = settings.ENV_FILE_IGNORED
    settings.ENV_FILE_IGNORED = False
    yield
    settings.ENV_FILE_IGNORED = found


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
def caption_fit_unchecked(request, monkeypatch):
    """TEST ONLY (FX-TYPE2 S1): the writer's loop sees no caption-fit finding (script_engine.caption_fit_problems,
    a 9:16 caption construction of the whole narration, about 3-5 s a draft) unless the test is marked
    `caption_fit_checked`: the writer tests count their surgical edits (_revise_surgically) and the caption-fit edit
    would add one wherever the shared test narration is flagged. Production always checks."""
    if request.node.get_closest_marker("caption_fit_checked"):
        yield
        return
    from src import script_engine
    monkeypatch.setattr(script_engine, "caption_fit_problems", lambda narration, emphasis=None: [])
    yield


@pytest.fixture(autouse=True)
def verdicts_of_before_stand(request, monkeypatch):
    """TEST ONLY (rc104): a picture verdict from before the six questions of src/fitting.py is not asked about again:
    most sets here are such, and no test but fitting's own is about that look. A test module that says FIT_LOOKS has the
    real one. Production always asks."""
    if not getattr(request.module, "FIT_LOOKS", False):
        from src import fitting
        monkeypatch.setattr(fitting, "due", lambda images: [])
    yield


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
def rate_limit_holds_per_test():
    """rc88: a 429 a test serves holds its host for the rest of the process (commons._get, archive_film._get,
    asset_pipeline._fetch), so no test leaves a hold behind for a later test in the same worker."""
    yield
    if (commons := sys.modules.get("src.commons")) is not None:
        commons._held_until.clear()
        commons._search_rests_until.clear()   # rc100: a run a later test starts waited out ten real minutes of it
    if (film := sys.modules.get("src.archive_film")) is not None:
        film._held_until = 0.0
    if (evidence := sys.modules.get("src.free_evidence")) is not None:
        evidence._openalex_held_until, evidence._openalex_waited = None, False
    if (pool := sys.modules.get("src.asset_pipeline")) is not None:
        pool._held_until = pool._search_rests_until = None


@pytest.fixture(autouse=True)
def review_card_stands_still(monkeypatch):
    """rc92: a test taps a review card the moment it is drawn; in production Approve counts only on a card that has
    stood still for 3 seconds (an Undo or a deciding reason for 1). tests/test_rc92_safe_approval.py puts the rule
    back."""
    from src import review_panel
    monkeypatch.setattr(review_panel, "APPROVE_STILL_SECONDS", 0.0)
    monkeypatch.setattr(review_panel, "OTHER_STILL_SECONDS", 0.0)


@pytest.fixture(autouse=True)
def pages_stand_still(monkeypatch):
    """rc93: a test taps a page the moment it is drawn; in production a tap that starts a run or posts counts only on a
    page that has stood still for 1.5 seconds. tests/test_rc93_look.py puts the rule back."""
    from src import telegram_ui
    monkeypatch.setattr(telegram_ui, "START_STILL_SECONDS", float("-inf"))


@pytest.fixture(autouse=True)
def default_licences(monkeypatch):
    """Tests see the default settings, whatever the developer's .env says."""
    from src import config
    # Not the developer's formats, Shorts switch or retry waits (a test never sleeps a real minute).
    monkeypatch.setattr(config, "VIDEO_FORMATS", ["reel"])
    monkeypatch.setattr(config, "YOUTUBE_SHORTS", False)
    monkeypatch.setattr(config, "LOOP_FOLLOW_OVERLAY", False)   # QF-83's FOLLOW: its own tests turn it on
    monkeypatch.setattr(config, "TELEGRAM_CLEAN_CHAT", False)   # UI-01's clean chat: the test_ui01* tests turn it on
    from src import storage
    monkeypatch.setattr(storage, "_measured", lambda: (200.0, 1000.0))   # rc93: not this computer's own disk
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
    from src import still_vision
    still_vision._SEEN.clear()  # a still's kept verdict is one test's scripted answer, not another's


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
    monkeypatch.setattr("src.config.TIKTOK_POSTS", False)   # QF-152: TikTok cross-posts are opted into by a test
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
        control._SEEN.clear()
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
    monkeypatch.delenv("RELIC_STOP_RECEIPT", raising=False)   # a launcher's stop receipt is never read or removed
    monkeypatch.setattr("src.config.BACKUP_STATUS_FILE", sandbox / "backup-status.json")  # never data/'s receipt
    monkeypatch.setattr("src.env_sync.ROOT", sandbox)  # a daemon started by a test never touches the real .env
    monkeypatch.setattr("src.audio_engine.PACE_FILE", sandbox / "voice_pace.json")
    monkeypatch.setattr("src.colour_balance.CACHE_DIR", sandbox / "colour_balance")  # balanced copies of test photos
    monkeypatch.setattr("src.museum_sources.CACHE_FILE", sandbox / "museum_search.json")  # never a real run's searches
    # A museum another test left resting is not skipped here (search_all honours the rests too, 2026-12-07).
    monkeypatch.setattr("src.museum_sources._down_until", {})
    monkeypatch.setattr("src.script_engine.WORD_PACE_FILE", sandbox / "word_pace.json")
    # A test that spends a budget to its cap must not mark the real environment's provider as shut.
    monkeypatch.setattr("src.provider_status._file", lambda: sandbox / "provider_status.json")
    # Pool preparation fetches in a child process the socket block can't reach; tests opt in.
    monkeypatch.setattr("src.asset_pipeline.ensure_pool", lambda topic, assets_dir=None, beats=None, **kw: True)
    library = sandbox / "library.json"
    if music.LIBRARY.exists():
        library.write_bytes(music.LIBRARY.read_bytes())
    monkeypatch.setattr(music, "LIBRARY", library)
    # Round 10: nor does a test see, pick or move the audio this host keeps under data/music/<mood>/ (gitignored: a
    # clean checkout has none, production has its library's). music.load_library() lists a record only when its
    # file is there, so in production's tree a test's run picked a real track where a clean checkout bought its
    # stubbed score (tests/test_qf68_run_cost.py failed there on the missing music cost), and a Remove decided on
    # the copied library would have moved the real file aside. The folder a test sees is empty, as a clean
    # checkout's: a test that wants audio makes its own and names its folder.
    monkeypatch.setattr(music, "MUSIC_DIR", sandbox / "music")
    # QF-111: this host's own copies of tracked files (src/host_state.py): never the developer's data/host/.
    monkeypatch.setattr("src.config.HOST_STATE_DIR", sandbox / "host")
    # First release, M1: a database opened without a path (PipelineDatabase(), as the usage ledgers, the bot and the
    # orchestrator open it) is this test's own and starts empty, never the checkout's data/pipeline.db: in an
    # install window that file is production's. The default is bound where the class is defined, so the default
    # itself is replaced; src.db.DB_PATH for code that reads the name. A child process a test starts is outside
    # this: it gets its own application root (RELIC_APP_ROOT) or an explicit path from its test.
    own_database = sandbox / "data" / "pipeline.db"
    monkeypatch.setattr("src.db.DB_PATH", own_database)
    monkeypatch.setattr(_DATABASE_INIT, "__defaults__", (own_database,) + _DATABASE_INIT.__defaults__[1:])
    # The verdict caches a run keeps by photo hash (cache/*.json, gitignored): a test's verdicts stay the test's.
    monkeypatch.setattr("src.beat_images.FIT_CACHE_FILE", sandbox / "cache" / "picture_fit.json")
    monkeypatch.setattr("src.beat_images.CROP_CHOICE_FILE", sandbox / "cache" / "crop_choice.json")
    monkeypatch.setattr("src.photo_focus.CACHE_FILE", sandbox / "cache" / "photo_focus.json")
    monkeypatch.setattr("src.photo_focus._outage", {"fails": 0, "until": 0.0})
    monkeypatch.setattr("src.photo_pool.SIGNATURE_CACHE_FILE", sandbox / "cache" / "photo_signatures.json")
    # The writing rules a host adopted (data/prompt_patches.json, gitignored; read into every writer prompt):
    # a test reads none of them and adds none to them.
    monkeypatch.setattr("src.improve.PATCHES_FILE", sandbox / "prompt_patches.json")


@pytest.fixture(autouse=True)
def real_state_untouched(no_repo_writes):
    """First release, M1: a test fails when the code it ran reached for the checkout's real database (any open of
    data/pipeline.db or its side files), or wrote under logs/ or data/host/ or a .env file; round 10: or wrote,
    made or removed anything under output/, where a host keeps its run folders; round 11: or under data/music/,
    where it keeps its audio. The open, write or removal itself is refused (tests/real_state.py: with an OSError
    nothing tries again), so the real file stays as it was; the test fails here also when the code
    swallowed the refusal, as the usage recorders and the run clean-up do."""
    _REAL_STATE_GUARD.take()
    yield
    found = _REAL_STATE_GUARD.take()
    assert not found, ("this checkout's real state reached by the code under test (tests/real_state.py):\n"
                       + "\n".join(found))


@pytest.fixture(autouse=True)
def tracked_tree_untouched():
    """QF-111: a test fails when the code it ran wrote, replaced or deleted a path the release owns: a tracked file,
    or any path in the checkout git does not ignore (the write itself is refused, so the tree stays as it was).
    Runtime state belongs in gitignored places (src/host_state.py, the DB)."""
    _TRACKED_GUARD.take()
    yield
    found = _TRACKED_GUARD.take()
    assert not found, "release-owned paths written by the code under test (QF-111):\n" + "\n".join(found)


def _settings_line() -> str:
    """Names only, never a value: where this run's settings came from, and what they can still differ by."""
    there = "present" if ENV_FILE.exists() else "absent"
    return (f"settings: the code's defaults; {ENV_FILE.name} was not read ({there}); "
            f"set in the real environment: {', '.join(SETTINGS_FROM_THE_ENVIRONMENT) or 'none'}")


def pytest_report_header(config):
    return _settings_line()


def pytest_terminal_summary(terminalreporter):
    """Said at the end too, where a quiet run (-q, as an install's) prints no header: only when there is something
    to say, a .env beside the checkout or a setting in the real environment."""
    if ENV_FILE.exists() or SETTINGS_FROM_THE_ENVIRONMENT:
        terminalreporter.write_line(_settings_line())


def pytest_sessionstart(session):
    if not hasattr(session.config, "workerinput"):   # the controller (or a run without xdist), once
        session.config._tracked_tree_before = tracked_writes.tree_state()
        session.config._real_state_before = real_state.session_state(REAL_DATABASE.parent.parent)


def pytest_sessionfinish(session, exitstatus):
    """QF-111: a child process a test started (a script) is outside the audit hook: the checkout's tracked and
    not-ignored files must be as the session found them, or the run fails with the files named."""
    late = [r for r in telegram_guard.records if r["running"] != r["test"]]
    if late:
        # A thread a test left running reached for the Bot API after that test ended (TG-G10 review F2)
        sys.stderr.write("\nTG-G10 F2: real Telegram Bot API requests tried after their test ended:\n"
                         + "".join(f"  {r['test']}: {r['url']} from {r['thread']} (during {r['running']})\n"
                                   for r in late))
        if any(str(r["test"]).partition("::")[0] not in TELEGRAM_GUARD_WARN_ONLY for r in late):
            session.exitstatus = pytest.ExitCode.TESTS_FAILED
    if hasattr(session.config, "workerinput") or not hasattr(session.config, "_tracked_tree_before"):
        return
    changed = tracked_writes.changed_since(session.config._tracked_tree_before, tracked_writes.tree_state())
    if changed:
        sys.stderr.write("\nQF-111: the test run changed release-owned files: " + ", ".join(changed) + "\n")
        session.exitstatus = pytest.ExitCode.TESTS_FAILED
    # First release, M1: a child process a test started is outside the real-state hook too. The real database, the
    # host state, the output folder (round 10), the music folder (round 11) and .env must be as the session found
    # them, or the run fails with what changed; logs/ is reported.
    before, after = session.config._real_state_before, real_state.session_state(REAL_DATABASE.parent.parent)
    written = real_state.changed_since(before["fails"], after["fails"])
    if written and real_state.beside_a_running_bot(REAL_DATABASE.parent.parent):
        sys.stderr.write(f"\nReal state changed during the test run (reported, not failed: {real_state.BESIDE_A_BOT} "
                         "names this checkout, whose own bot is taken to be running):\n"
                         + "".join(f"  {line}\n" for line in written))
    elif written:
        sys.stderr.write("\nREAL STATE CHANGED during the test run (tests/real_state.py). A test, or a process it "
                         "started, wrote this checkout's own state; or another process using this checkout (its "
                         "bot) did, in which case run the tests in a checkout of their own, or set "
                         f"{real_state.BESIDE_A_BOT} to this checkout's path:\n"
                         + "".join(f"  {line}\n" for line in written))
        session.exitstatus = pytest.ExitCode.TESTS_FAILED
    logged = real_state.changed_since(before["reported"], after["reported"])
    if logged:
        sys.stderr.write("\nReal logs changed during the test run (reported, not failed: tests/real_state.py):\n"
                         + "".join(f"  {line}\n" for line in logged))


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


@pytest.fixture(autouse=True)
def fresh_provider_state(monkeypatch):
    """Every test starts with the LLM providers' in-process state as a new process has it: no free key cooling after
    a 429 (free_llm._free_down_until, keyed by (key, model), 600 s) or after a timeout or 503 (_free_slow_until), no
    spare key resting (_spare_down_until), no billed-key reason already logged (_announced: its line drops to DEBUG),
    no token usage left on the thread by an earlier call (gemini._usage: a paid fallback prices it) and no usage
    recorder or monthly-spend reader set by a main.py entry point (llm.configure_usage). A test that left the shared
    fake free key cooling made a later test's light call skip it (test_paid_fallback on CI shard 1, 2026-12-08).
    Provider caps are file-backed and already sandboxed (no_repo_writes); free_llm's ContextVars are reset by their
    own callers. The OpenAI tier (rc-openai) starts off whatever the host's .env says (a development .env with
    OPENAI_FALLBACK on would send every test's failed Gemini call to it); a test that wants it switches it on."""
    import threading

    from src import config, free_llm, gemini, llm
    monkeypatch.setattr(config, "OPENAI_FALLBACK", False)
    monkeypatch.setattr(config, "OPENAI_API_KEY", "")
    monkeypatch.setattr(config, "OPENAI_MONTHLY_BUDGET_USD", 0.0)
    monkeypatch.setattr(free_llm, "_free_down_until", {})
    monkeypatch.setattr(free_llm, "_free_slow_until", {})
    monkeypatch.setattr(free_llm, "_spare_down_until", 0.0)
    monkeypatch.setattr(free_llm, "_announced", set())
    monkeypatch.setattr(gemini, "_usage", threading.local())
    monkeypatch.setattr(llm, "_record_usage", None)
    monkeypatch.setattr(llm, "_month_spend", None)


def pytest_configure(config):
    _stop_unless_the_env_file_was_skipped()
    config.addinivalue_line("markers", "scale_evidence_checked: render_scale without evidence withholds the derived "
                            "figure, as in production (freeze c7 M4)")
    config.addinivalue_line("markers", "caption_fit_checked: the writer's loop runs the caption-fit check "
                            "(script_engine.caption_fit_problems), as in production (FX-TYPE2 S1)")
    config.addinivalue_line("markers", "network_block_probe: the test proves the network block; its refused Telegram "
                            "request does not fail it (tests/telegram_guard.py)")
    config.addinivalue_line("markers", "real_unesco: the test reads the real downloaded UNESCO site list (read only)")
    config.addinivalue_line("markers", "cycle7_captions: the test pins the cycle 1-7 caption builder (cycle7_captions)")
    config.addinivalue_line("markers", "cycle6_masthead: the test pins the cycle-6 per-post wordmark chooser")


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
def proven_facts(monkeypatch):
    """Every topic has a fact sheet of six proven facts about it (rc92: a topic is in the queue only with one)."""
    monkeypatch.setattr("src.topic_intake.sheet_on_file", lambda topic: {"facts": [
        {"id": f"F{i}", "statement": f"{topic.get('title')} is {i} metres long.", "evidence": [
            {"url": "https://en.wikipedia.org/wiki/X", "tier": 2, "quote": f"{topic.get('title')} {i}", "fetch": ""}]}
        for i in range(6)]})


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


def bind_passing_review_evidence(db, run_id):
    from src import publishable
    run = db.get_run(run_id)
    gate = {"checks": [{"name": "duration", "status": "pass"}]}
    root = Path(run["master_video_path"]).parent
    (root / "release_report.json").write_text(json.dumps(gate), encoding="utf-8")
    posted = publishable.card_record(run["script_payload"], db, root, topic_id=run["topic_id"])
    publishable.save_record(db, run_id, posted, release=gate)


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
        run = db.get_run(run_id)
        payload = run.get("script_payload") or {"title": "Review copy", "caption": "Current caption"}
        db.update_run(run_id, "pending_approval", script_payload=payload, master_video_path=directory / "master.mp4")
        db.record_approval(run_id, run["topic_id"], message_id)
        bind_passing_review_evidence(db, run_id)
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
    decision recorded from a worker pool) still writes to the scratch folder, not the real one. Round 10: every
    name the application holds for the folder goes there (real_state.send_output_folder_to), the default that
    ops.AssetLifecycleManager was defined with among them: a coordinator's run clean-up used it, and freed the
    scene clips of a real run when the suite ran in production's tree."""
    scratch = tmp_path_factory.mktemp("runs")
    real_state.send_output_folder_to(scratch, REAL_OUTPUT)
    yield scratch
    real_state.send_output_folder_to(REAL_OUTPUT, scratch)


@pytest.fixture(autouse=True)
def output_folder_is_scratch(scratch_output_dir):
    """Round 10: every test starts with the application's names for its output folder on the session's scratch
    folder, whatever an earlier test on the same worker did. A test that executes src.config again
    (importlib.reload: tests/test_rel_bait_2026_12_05.py) put the real folder back for the rest of its worker's
    session, and the made-up review cards of the tests that followed were appended to ledgers under the real
    output/. Only a name that holds the real folder is changed: a test's own folder (monkeypatch) stays, and
    nothing is put back at the test's end (a thread that outlives its test still writes to the scratch folder).
    A module imported during a test takes its name from src.config, which is already on the scratch folder.
    Done at the test's end as well: a fixture of wider scope that the next test builds (a module's bot) runs
    before that test's own fixtures do."""
    real_state.send_output_folder_to(scratch_output_dir, REAL_OUTPUT)
    yield
    real_state.send_output_folder_to(scratch_output_dir, REAL_OUTPUT)


@pytest.fixture
def plate_form_base(monkeypatch):
    """The base plate form selected (RR_PLATE_FORM=base). Lander ruling 2026-11-28 (third review, MERGE + FLIP): the
    block family is the default; a test pinning the integration-5 bands, hook plate or myth panel (base, kept for
    measurement and rollback) selects base explicitly; the block's own rules are pinned in tests/test_plate_form_c6.py."""
    monkeypatch.setenv("RR_PLATE_FORM", "base")


@pytest.fixture(autouse=True)
def cycle7_captions(request, monkeypatch):
    """Freeze cycle 8, captype (operator decision 2026-12-01, redesign by construction): the 9:16 and 16:9 caption
    bursts are built phrases first (src/caption_construct.py; its guards: tests/test_captype_c8_captions_2026_12_01.py).
    A test marked `cycle7_captions` pins the cycle 1-7 builder and its repair passes, which stay in the code as the
    measured alternative (video_composer.CAPTION_PHRASE_FIRST = False): the pin runs against that builder, unchanged."""
    if request.node.get_closest_marker("cycle7_captions") is None:
        yield
        return
    from src import video_composer
    monkeypatch.setattr(video_composer, "CAPTION_PHRASE_FIRST", False)
    video_composer._reel_caches_clear()
    yield
    video_composer._reel_caches_clear()


@pytest.fixture(autouse=True)
def cycle6_masthead(request, monkeypatch):
    """Freeze cycle 8, captype item 3 (brief: one wordmark form per surface type, by rule; masthead.WORDMARK_FORMS). A
    test marked `cycle6_masthead` pins the cycle-6 per-post chooser (stacked where the title row needs it), kept as the
    measured alternative (masthead.WORDMARK_FORM_BY_TYPE = False); it runs against that chooser unchanged."""
    if request.node.get_closest_marker("cycle6_masthead") is not None:
        from src import masthead
        monkeypatch.setattr(masthead, "WORDMARK_FORM_BY_TYPE", False)
    yield


@pytest.fixture
def trusted_subject(monkeypatch):
    """Layout c8 round 9 (lander ruling on the re-review: the test-only zone switches removed): `use(surface)` gives
    every photograph a REVIEWED subject region clear of that surface's copy, so the shipped path draws the full-bleed
    layout (subject_region.trusted, the region clear of the stack, the text block and the credit). "slide": a band
    across the picture's top, over the carousel's foot stack; "youtube": the frame's right third,
    clear of the type column. `box` overrides it (0-1)."""
    from src import subject_region as sr
    boxes = {"slide": (0.40, 0.03, 0.60, 0.12), "youtube": (0.72, 0.30, 0.95, 0.70)}

    def use(surface: str = "slide", box=None):
        rec = {"box": list(box or boxes[surface]), "source": "reviewed", "confidence": 1.0, "version": sr.VERSION,
               "method": sr.METHOD}
        monkeypatch.setattr(sr, "region", lambda path: dict(rec))
        sr.clear_cache()
        return {"focus_box": list(rec["box"]), "sha256": "", "reviewed": "test", "source": "reviewed"}
    yield use
    sr.clear_cache()
