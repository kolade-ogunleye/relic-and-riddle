"""The release check (scripts/release_check.py): what an install runs on production instead of the whole suite, which
took 7 h 27 min on the VM with production stopped (17 Dec 2026). It must still catch what production's machine has
shown: a module or native library that does not load, a setting of production's own that does not parse (named,
never shown), too little disk, and the pinned file-system, identity and settings tests. Each test imports the script
itself, so a tree without it fails each test by name."""
import os
import shutil
import subprocess
import sys
import time
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
SCRIPT = ROOT / "scripts" / "release_check.py"
SECRET = "rc-secret-4f9a17"   # a made-up value that must never be printed

# The settings the daemon cannot start without, made up (no real value anywhere in this file).
REQUIRED = {"GEMINI_FREE_API_KEY": f"gemini-{SECRET}", "TELEGRAM_BOT_TOKEN": f"123456:{SECRET}",
            "TELEGRAM_CHAT_ID": "987654", "TELEGRAM_APPROVER_IDS": "987654",
            "UPLOAD_POST_API_KEY": f"upload-{SECRET}", "UPLOAD_POST_USER": "rr-user",
            "ELEVENLABS_API_KEY": f"eleven-{SECRET}"}


def _check():
    sys.path.insert(0, str(ROOT))
    from scripts import release_check
    return release_check


def _environment(**extra):
    env = {k: v for k, v in os.environ.items() if k not in ("RELIC_APP_ROOT", "RELIC_ENVIRONMENT")}
    env.update(PYTHONIOENCODING="utf-8", PYTHONDONTWRITEBYTECODE="1", **extra)
    return env


def _stage(stage, *args, timeout=300):
    assert SCRIPT.is_file(), "scripts/release_check.py is missing"
    run = subprocess.run([sys.executable, str(SCRIPT), "--stage", stage, *args], cwd=ROOT, capture_output=True,
                         text=True, encoding="utf-8", errors="replace", env=_environment(), timeout=timeout)
    return run.returncode, run.stdout + run.stderr


def _app_root(tmp_path, settings):
    root = tmp_path / "app"
    root.mkdir()
    if settings is not None:
        (root / ".env").write_text("".join(f"{k}={v}\n" for k, v in settings.items()), encoding="utf-8")
    return root


# --- what the check runs ------------------------------------------------------------------------------------------

def test_the_pinned_tests_are_files_of_this_release_and_cover_each_production_failure_class():
    check = _check()
    entries = check.pinned_tests()
    assert check.pinned_problems(ROOT, entries) == []
    for needed in ("tests/test_env_file_not_read.py",           # (b) production's .env is never read by a test
                   "tests/test_real_state_guard.py",            # (c) the real database and folders, junctions
                   "tests/test_qf75_windows_paths.py",          # (c) locks, icacls, DXGI on Windows
                   "tests/test_service_runtime.py",             # the runtime contract the managed tasks call
                   "tests/test_release_gate.py"):               # the deployer's idle gate
        assert needed in entries, needed
    # a short list, not the suite: the suite has hundreds of files
    every = [p for p in (ROOT / "tests").glob("test_*.py")]
    assert len(entries) * 10 < len(every)


def test_a_pinned_entry_this_release_lacks_is_a_failure_not_a_skip(tmp_path):
    check = _check()
    assert check.pinned_problems(ROOT, ["tests/test_not_in_this_release.py"])
    assert check.pinned_problems(ROOT, ["scripts/release_check.py"])      # only tests/ entries
    assert check.pinned_problems(ROOT, [])


def test_the_tests_step_is_one_serial_pytest_of_the_pinned_list_with_its_own_temporary_folder(tmp_path):
    check = _check()
    command = check.tests_command(["tests/test_release_gate.py"], tmp_path / "pytest")
    assert command[:3] == [sys.executable, "-m", "pytest"]
    assert command[-1] == "tests/test_release_gate.py" and "tests" not in command
    assert "-n" not in command                                    # no workers: memory and disk stay small
    assert command[command.index("--basetemp") + 1] == str(tmp_path / "pytest")
    assert command[command.index("-p") + 1] == "no:cacheprovider"


def test_the_limit_is_20_minutes_and_a_step_that_outlives_it_is_stopped():
    check = _check()
    assert check.TIME_LIMIT_MINUTES == 20
    started = time.monotonic()
    code, _ = check.run_bounded([sys.executable, "-c", "import time; time.sleep(120)"], ROOT, _environment(),
                                time.monotonic() + 2)
    assert code is None
    assert time.monotonic() - started < 60


# --- (a) a module or native library that does not load -------------------------------------------------------------

def test_a_module_that_does_not_import_fails_the_check_by_name(tmp_path):
    tree = tmp_path / "tree"
    (tree / "src").mkdir(parents=True)
    (tree / "src" / "fine.py").write_text("X = 1\n", encoding="utf-8")
    (tree / "src" / "needs_a_package.py").write_text("import relic_package_not_installed\n", encoding="utf-8")
    (tree / "src" / "needs_a_library.py").write_text(
        "import ctypes\nLIB = ctypes.CDLL('relic-library-not-installed-0.dll')\n", encoding="utf-8")
    (tree / "main.py").write_text("from src import fine\n", encoding="utf-8")
    code, out = _stage("imports", "--code-root", str(tree), "--beside-production")
    assert code == 1, out
    assert "2 of 4 modules did not import" in out
    assert "src.needs_a_package: ModuleNotFoundError: No module named 'relic_package_not_installed'" in out
    assert "src.needs_a_library: " in out and "src/needs_a_library.py:2" in out
    assert "src.fine" not in out and "main:" not in out


def test_every_module_of_a_tree_that_loads_passes(tmp_path):
    tree = tmp_path / "tree"
    (tree / "src").mkdir(parents=True)
    (tree / "src" / "fine.py").write_text("X = 1\n", encoding="utf-8")
    (tree / "main.py").write_text("from src import fine\n", encoding="utf-8")
    code, out = _stage("imports", "--code-root", str(tree), "--beside-production")
    assert code == 0, out
    assert "2 modules imported" in out


def test_pillow_without_raqm_fails_the_native_step_naming_fribidi():
    check = _check()

    class NoRaqm:
        @staticmethod
        def check(name):
            return name != "raqm"

    problems = check.raqm_problems(NoRaqm())
    assert problems and "FriBiDi" in problems[0] and "libfribidi-0.dll" in problems[0]


def test_an_upscaler_model_that_is_missing_or_different_fails_the_native_step(tmp_path):
    check = _check()
    assert f"missing: {check.UPSCALER_MODEL} (tools/MANIFEST.json)" in check.model_problems(ROOT, tmp_path)
    model = tmp_path / check.UPSCALER_MODEL
    model.parent.mkdir(parents=True)
    model.write_bytes(b"not the model")
    assert f"differs from tools/MANIFEST.json: {check.UPSCALER_MODEL}" in check.model_problems(ROOT, tmp_path)


def test_every_file_the_manifest_marks_required_is_checked_by_its_sha256(tmp_path):
    """Review L4: tools/yunet.onnx, the face detector of the privacy blur, is required in tools/MANIFEST.json."""
    check = _check()
    assert "missing: tools/yunet.onnx (tools/MANIFEST.json)" in check.model_problems(ROOT, tmp_path)
    face = tmp_path / "tools" / "yunet.onnx"
    face.parent.mkdir(parents=True)
    face.write_bytes(b"not the detector")
    assert "differs from tools/MANIFEST.json: tools/yunet.onnx" in check.model_problems(ROOT, tmp_path)
    # optional, unprovisioned files are not required
    assert not [p for p in check.model_problems(ROOT, tmp_path) if "u2net" in p or "vulkan" in p]


def test_the_native_step_runs_before_the_imports_so_a_missing_library_is_named(tmp_path):
    """Review L2: without FriBiDi the imports failed first, as a KeyError in src/font_engine.py; the native step names
    FriBiDi. A tree whose native step fails and whose module does not import must stop at the native step."""
    tree = tmp_path / "tree"
    for folder in ("src", "scripts", "tests", "fonts"):
        (tree / folder).mkdir(parents=True)
    shutil.copy(ROOT / "scripts" / "check_ffmpeg.py", tree / "scripts" / "check_ffmpeg.py")
    (tree / "scripts" / "release_check_tests.txt").write_text("tests/test_placeholder.py\n", encoding="utf-8")
    (tree / "tests" / "test_placeholder.py").write_text("def test_x():\n    pass\n", encoding="utf-8")
    (tree / "fonts" / "license_evidence.json").write_text(
        '{"fonts": [{"file": "NotInstalled-Regular.ttf", "sha256": "00"}]}', encoding="utf-8")
    (tree / "src" / "needs_a_package.py").write_text("import relic_package_not_installed\n", encoding="utf-8")
    run = subprocess.run([sys.executable, str(SCRIPT), "--code-root", str(tree), "--app-root", str(tree),
                          "--beside-production", "--min-free-gb", "0"], cwd=ROOT, capture_output=True, text=True,
                         encoding="utf-8", errors="replace", env=_environment(), timeout=300)
    out = run.stdout + run.stderr
    assert run.returncode == 1, out
    assert "font missing: fonts/NotInstalled-Regular.ttf" in out and "the native step failed" in out
    assert "imports" not in out.split("FAIL native")[1] and "relic_package_not_installed" not in out
    _check()
    from scripts import release_check
    assert release_check.STAGES.index("native") < release_check.STAGES.index("imports")


# --- (b) production's own settings: named, never shown ---------------------------------------------------------------

@pytest.mark.parametrize("name, value", [
    ("CLAUDE_MONTHLY_BUDGET_USD", f"not-a-number-{SECRET}"),     # float() at import
    ("TIKTOK_PRIVACY_LEVEL", SECRET.upper()),                   # refused with the value in its message
    ("RUN_DEADLINE_MINUTES", "-424242"),                        # refused with the value in its message
])
def test_a_setting_that_does_not_parse_fails_by_name_and_its_value_is_never_shown(tmp_path, name, value):
    root = _app_root(tmp_path, {**REQUIRED, name: value})
    code, out = _stage("settings", "--app-root", str(root))
    assert code == 1, out
    assert name in out
    assert value not in out and value.lower() not in out.lower() and SECRET not in out.lower()
    assert "src/config.py:" in out and "the value and the message are not shown" in out


def test_a_required_setting_that_is_missing_fails_by_name(tmp_path):
    settings = dict(REQUIRED)
    del settings["TELEGRAM_BOT_TOKEN"]
    code, out = _stage("settings", "--app-root", str(_app_root(tmp_path, settings)))
    assert code == 1, out
    assert "not set: TELEGRAM_BOT_TOKEN/TELEGRAM_CHAT_ID (human approval)" in out
    assert SECRET not in out


def test_the_required_settings_are_the_pre_flights_own_offline_list(monkeypatch):
    """Review L3: the check and the daemon's pre-flight read one list (PreFlightHealthChecker.offline_missing), so a
    requirement added to or dropped from the pre-flight changes the release check with it."""
    check = _check()
    from src import config
    from src.ops import PreFlightHealthChecker
    monkeypatch.setattr(PreFlightHealthChecker, "offline_missing", staticmethod(lambda: ["A-NEW-REQUIREMENT"]))
    monkeypatch.setattr(config, "AZURE_SPEECH_KEY", "made-up-azure-key")     # a voice with no request (dry run)
    monkeypatch.setattr(config, "AZURE_SPEECH_REGION", "westeurope")
    passed, message = PreFlightHealthChecker().check_live_credentials(dry_run=True)
    assert not passed and "A-NEW-REQUIREMENT" in message
    assert check.missing_settings(config) == ["A-NEW-REQUIREMENT"]
    monkeypatch.setattr(PreFlightHealthChecker, "offline_missing", staticmethod(lambda: []))
    assert PreFlightHealthChecker().check_live_credentials(dry_run=True)[0]
    assert check.missing_settings(config) == []


def test_complete_settings_pass_without_a_value_printed(tmp_path):
    code, out = _stage("settings", "--app-root", str(_app_root(tmp_path, REQUIRED)))
    assert code == 0, out
    assert "values not shown" in out
    for value in REQUIRED.values():
        assert value not in out


def test_no_env_file_at_the_application_root_fails(tmp_path):
    code, out = _stage("settings", "--app-root", str(_app_root(tmp_path, None)))
    assert code == 1 and "there is no .env" in out


def test_a_failure_description_keeps_the_place_and_drops_the_message():
    check = _check()
    try:
        float(os.getenv("RELIC_RELEASE_CHECK_PROBE") or f"x-{SECRET}")
    except ValueError as e:
        text = check.describe_failure(e, ROOT)
    assert SECRET not in text
    assert text.startswith("ValueError at tests/test_release_check.py:")
    assert "reading RELIC_RELEASE_CHECK_PROBE" in text


# --- (d) disk ----------------------------------------------------------------------------------------------------

def test_too_little_free_disk_refuses_before_any_step_runs():
    assert SCRIPT.is_file(), "scripts/release_check.py is missing"
    run = subprocess.run([sys.executable, str(SCRIPT), "--min-free-gb", "1000000000"], cwd=ROOT,
                         capture_output=True, text=True, encoding="utf-8", errors="replace", env=_environment(),
                         timeout=120)
    out = run.stdout + run.stderr
    assert run.returncode == 3, out          # not a verdict on the release: the deployer tries again later
    assert "FAIL disk:" in out and "refused to start: too little free disk" in out
    assert "-- settings" not in out and "-- imports" not in out and "imports:" not in out


def test_each_volume_is_measured_once_and_a_low_one_is_named(tmp_path, monkeypatch):
    check = _check()
    usage = type("Usage", (), {"total": 100 * 1024 ** 3, "used": 0, "free": 3 * 1024 ** 3})
    monkeypatch.setattr(check.shutil, "disk_usage", lambda path: usage)
    problems, notes = check.disk_problems([tmp_path, tmp_path], 5.0)
    assert len(problems) == 1 and "3.0 GB free" in problems[0] and "needs 5 GB" in problems[0]
    assert notes == []
    problems, notes = check.disk_problems([tmp_path], 2.0)
    assert problems == [] and len(notes) == 1 and "3.0 GB free" in notes[0]


# --- review round 1: the launcher's environment, the limit's exit status, a pipe a grandchild holds ----------------

LAUNCHER_SETS = {"RELIC_ENVIRONMENT": "Production", "RELIC_RELEASE_RECEIPT": "x/control/release.json",
                 "RELIC_DEPLOY_REQUEST": "x/logs/Pipeline/deploy.request",
                 "RELIC_DEPLOY_STATUS": "x/logs/Deploy/status.json", "HNSHL_CONTENT_LAUNCHER_PID": "4242"}
CHILD_PROBE = "RELIC_RELEASE_CHECK_CHILD_PROBE"


def test_the_tests_step_drops_what_the_launcher_sets_and_keeps_the_rest():
    check = _check()
    env = check.tests_environment({**LAUNCHER_SETS, "RELIC_APP_ROOT": "x", "PATH": "p", "RELIC_DEPLOY_OTHER": "y"})
    assert env["PATH"] == "p" and env["PYTHONDONTWRITEBYTECODE"] == "1"
    assert not {*LAUNCHER_SETS, "RELIC_APP_ROOT", "RELIC_DEPLOY_OTHER"} & set(env)


def test_the_tests_steps_child_sees_none_of_the_launchers_variables():
    """Asserts only inside the tests step started by the test below (CHILD_PROBE set); elsewhere it has nothing to
    check."""
    if os.environ.get(CHILD_PROBE) != "1":
        return
    assert not {*LAUNCHER_SETS, "RELIC_APP_ROOT"} & set(os.environ)


def test_the_tests_step_stays_green_under_the_launchers_environment(tmp_path):
    """Review M1: the launcher (Start-ContentVmWorkload.ps1) sets RELIC_ENVIRONMENT=Production for the daemon, and
    with it tests/test_maintenance.py met src/maintenance.py's production refusal: every in-window check failed."""
    check = _check()
    environment = {**os.environ, **LAUNCHER_SETS, "RELIC_APP_ROOT": str(tmp_path / "app"), CHILD_PROBE: "1"}
    code, out = check.run_tests_step(
        ["tests/test_maintenance.py::test_apply_ignores_live_run_data_and_commits_only_the_pins",
         "tests/test_release_check.py::test_the_tests_steps_child_sees_none_of_the_launchers_variables"],
        ROOT, tmp_path, time.monotonic() + 600, environment)
    assert code == 0, out
    assert "2 passed" in out


def test_a_check_stopped_at_its_limit_exits_3_so_the_deployer_tries_again():
    """Review L1: a check that could not finish (its limit, here a fraction of a second) is not a verdict on the
    release; exit 1 is kept for a step that ran and failed."""
    assert SCRIPT.is_file(), "scripts/release_check.py is missing"
    run = subprocess.run([sys.executable, str(SCRIPT), "--beside-production", "--min-free-gb", "0",
                          "--time-limit-minutes", "0.01"], cwd=ROOT, capture_output=True, text=True,
                         encoding="utf-8", errors="replace", env=_environment(), timeout=180)
    out = run.stdout + run.stderr
    assert run.returncode == 3, out
    assert "DID NOT FINISH" in out and "limit" in out


def test_a_grandchild_that_holds_the_output_cannot_hold_the_check_past_its_limit(tmp_path):
    """Review L5: after the step is stopped its output is read for a bounded time; a detached grandchild that keeps
    the pipe open (its parent already gone, so no tree kill reaches it) no longer hangs the check."""
    check = _check()
    pid_file = tmp_path / "grandchild.pid"
    spawn = ("import pathlib, subprocess, sys; "
             "c = subprocess.Popen([sys.executable, '-c', 'import time; time.sleep(120)']); "
             "pathlib.Path(sys.argv[1]).write_text(str(c.pid)); print('started', flush=True)")
    started = time.monotonic()
    try:
        code, _ = check.run_bounded([sys.executable, "-c", spawn, str(pid_file)], ROOT, _environment(),
                                    time.monotonic() + 3, drain_seconds=3)
        assert time.monotonic() - started < 60
    finally:
        if pid_file.is_file():
            pid = int(pid_file.read_text())
            if os.name == "nt":
                subprocess.run(["taskkill", "/PID", str(pid), "/T", "/F"], capture_output=True, check=False)
            else:
                try:
                    os.kill(pid, 9)
                except OSError:
                    pass
    assert code in (None, 0)    # None where the pipe stayed held (Windows); POSIX stops the whole session at once
