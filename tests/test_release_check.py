"""The release check (scripts/release_check.py): what an install runs on production instead of the whole suite, which
took 7 h 27 min on the VM with production stopped (17 Dec 2026). It must still catch what production's machine has
shown: a module or native library that does not load, a setting of production's own that does not parse (named,
never shown), too little disk, and the pinned file-system, identity and settings tests. Each test imports the script
itself, so a tree without it fails each test by name."""
import json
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
    """Review L4, on a made-up manifest: this release marks none of its files required."""
    check = _check()
    code, app = tmp_path / "code", tmp_path / "app"
    (code / "tools").mkdir(parents=True)
    (code / "tools" / "MANIFEST.json").write_text(json.dumps({"files": [
        {"file": "tools/needed.onnx", "sha256": "0" * 64, "required": True},
        {"file": "tools/optional.onnx", "sha256": "0" * 64, "required": False}]}), encoding="utf-8")
    assert check.model_problems(code, app) == ["missing: tools/needed.onnx (tools/MANIFEST.json)"]
    (app / "tools").mkdir(parents=True)
    (app / "tools" / "needed.onnx").write_bytes(b"not the file")
    assert check.model_problems(code, app) == ["differs from tools/MANIFEST.json: tools/needed.onnx"]
    # the visual critic's face model and the unprovisioned files are not asked for: no run needs them
    assert [p for p in check.model_problems(ROOT, app) if check.UPSCALER_MODEL not in p] == []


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
    env = check.tests_environment({**LAUNCHER_SETS, "RELIC_APP_ROOT": "x", "PATH": "p", "RELIC_DEPLOY_OTHER": "y",
                                   "RELIC_GIT": "g"})
    assert env["PATH"] == "p" and env["PYTHONDONTWRITEBYTECODE"] == "1"
    assert not {*LAUNCHER_SETS, "RELIC_APP_ROOT", "RELIC_DEPLOY_OTHER", "RELIC_GIT"} & set(env)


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


# --- git for the pinned tests: v1.0.0-rc84 was refused on production because the deployer's account has none on PATH --

GIT_NAME = "git.exe" if os.name == "nt" else "git"
QF111 = "tests/test_qf111_runtime_never_writes_tracked.py"


def _file(path, text="made up"):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")
    if os.name != "nt":
        path.chmod(0o755)
    return path


def _host(tmp_path):
    """A made-up production layout: the runtime folder (bin, deploy.json, staging/<tag> as a linked worktree), two
    profiles, the application tree in the operator's, and MinGit where the deployer's installer looks for it."""
    check = _check()
    runtime = tmp_path / "ContentRuntime"
    operator = tmp_path / "profiles" / "operator.name"
    app = operator / "relic-and-riddle"
    tree = runtime / "staging" / "v9.9.9-rc1"
    (runtime / "bin").mkdir(parents=True)
    (app / ".git" / "worktrees" / tree.name).mkdir(parents=True)
    tree.mkdir(parents=True)
    (tree / ".git").write_text(f"gitdir: {(app / '.git' / 'worktrees' / tree.name).as_posix()}\n", encoding="utf-8")
    return {"check": check, "runtime": runtime, "app": app, "tree": tree,
            "profiles": [str(tmp_path / "profiles" / "admin"), str(operator), str(tmp_path / "profiles")],
            "mingit": operator.joinpath(*check.MINGIT),
            "recorded": tmp_path / "tools" / "recorded" / "git.exe",
            "named": tmp_path / "tools" / "named" / "git.exe"}


def _record(host, git, bom=True):
    (host["runtime"] / "deploy.json").write_text(
        json.dumps({"git": str(git), "ssh": "x"}), encoding="utf-8-sig" if bom else "utf-8")


def test_git_on_path_is_used_first_and_nothing_else_is_looked_at(tmp_path):
    host = _host(tmp_path)
    check = host["check"]
    on_path = _file(tmp_path / "onpath" / GIT_NAME)
    _file(host["named"])
    env = {"PATH": os.pathsep.join([str(host["runtime"] / "bin"), str(on_path.parent)]),
           "RELIC_GIT": str(host["named"])}
    assert check.find_git(host["tree"], host["tree"], env, host["profiles"]) == (str(on_path), ["PATH"])
    assert check.git_environment(env, str(on_path)) == env                 # PATH is left as it is


def test_with_no_git_on_path_it_is_found_through_each_rule_in_order(tmp_path):
    host = _host(tmp_path)
    check, tree, app = host["check"], host["tree"], host["app"]
    deployer = {"PATH": os.pathsep.join([str(host["runtime"] / "bin"), str(tmp_path / "empty")])}   # as the deployer
    launcher = {"Path": str(tmp_path / "empty"),                                                    # as the launcher
                "RELIC_RELEASE_RECEIPT": str(host["runtime"] / "control" / "release.json")}
    status = {"PATH": "", "RELIC_DEPLOY_STATUS": str(host["runtime"] / "logs" / "Deploy" / "status.json")}
    for made in (host["named"], host["recorded"], host["mingit"]):
        _file(made)
    _record(host, host["recorded"])

    # 2. RELIC_GIT, before the deployer's own record and the profile
    found, looked = check.find_git(tree, tree, {**deployer, "RELIC_GIT": str(host["named"])}, host["profiles"])
    assert found == str(host["named"]) and looked[0] == "PATH" and "RELIC_GIT" in looked[1]
    # ... and a RELIC_GIT that names no file is passed over, not trusted
    gone = str(tmp_path / "gone" / "git.exe")
    found, _ = check.find_git(tree, tree, {**deployer, "RELIC_GIT": gone}, host["profiles"])
    assert found == str(host["recorded"])

    # 3. deploy.json's git, from <runtime>\bin first on PATH (the deployer, and the launcher) or the launcher's
    #    variables; a "bin" further along PATH is not taken for the runtime's
    for env in (deployer, launcher, status):
        found, looked = check.find_git(tree, tree, env, host["profiles"])
        assert found == str(host["recorded"]), env
        assert any("deploy.json" in line for line in looked)
    later = {"PATH": os.pathsep.join([str(tmp_path / "empty"), str(host["runtime"] / "bin")])}
    assert check.runtime_roots(later) == [] and check.runtime_roots(deployer) == [host["runtime"]]
    assert check.runtime_roots({**launcher, **status, "PATH": deployer["PATH"]}) == [host["runtime"]]
    _record(host, host["recorded"], bom=False)
    assert check.find_git(tree, tree, deployer, host["profiles"])[0] == str(host["recorded"])

    # 4. MinGit in the profile that holds the application tree: a deploy.json that cannot be read, says nothing or
    #    names a file that is gone fails soft. From the deployer's worktree the application is the repository the
    #    worktree belongs to; under the launcher the tree is the application itself.
    for text in ("not json {", '{"ssh": "x"}', '{"git": 7}', '["git"]'):
        (host["runtime"] / "deploy.json").write_text(text, encoding="utf-8")
        assert check.find_git(tree, tree, deployer, host["profiles"])[0] == str(host["mingit"]), text
    _record(host, tmp_path / "gone" / "git.exe")
    assert check.find_git(tree, tree, deployer, host["profiles"])[0] == str(host["mingit"])
    (host["runtime"] / "deploy.json").unlink()
    found, looked = check.find_git(tree, tree, deployer, host["profiles"])
    assert found == str(host["mingit"]) and str(app) in looked[-1]
    assert check.find_git(app, app, launcher, host["profiles"])[0] == str(host["mingit"])
    assert check.main_repository(tree) == app and check.main_repository(app) is None


def test_the_profile_rule_is_the_installers_own(tmp_path):
    """Find-ContentDeployerGit (deployment/windows/lib/ContentDeployerInstall.ps1) chose the deployer's git; the
    check looks in the same place by the same rule: the longest profile that holds the application tree, any case,
    and never a profile that merely shares the start of its name."""
    host = _host(tmp_path)
    check, app = host["check"], host["app"]
    installer = (ROOT / "deployment" / "windows" / "lib" / "ContentDeployerInstall.ps1").read_text(encoding="utf-8")
    assert "\\".join(check.MINGIT) in installer
    assert check.PROFILE_LIST in (ROOT / "deployment" / "windows" / "Install-ContentReleaseDeployer.ps1").read_text(
        encoding="utf-8")
    operator = Path(host["profiles"][1])
    assert check.profile_git(app, host["profiles"]) == str(operator.joinpath(*check.MINGIT))
    shouted = str(operator).upper()
    assert check.profile_git(app, [shouted + os.sep]) == str(Path(shouted).joinpath(*check.MINGIT))
    assert check.profile_git(app, [str(operator)[:-2]]) == ""          # "operator.na" does not hold "operator.name\..."
    assert check.profile_git(operator, [str(operator)]) == ""          # the profile itself is not a tree inside it
    assert check.profile_git(tmp_path / "elsewhere" / "relic-and-riddle", [str(operator), ""]) == ""
    # no git anywhere: every place looked at is said, and nothing else is tried
    found, looked = check.find_git(host["tree"], host["tree"], {"PATH": str(host["runtime"] / "bin")}, host["profiles"])
    assert found is None
    assert looked[:2] == ["PATH", "RELIC_GIT (not set)"] and str(host["mingit"]) in looked[-1] and len(looked) == 3


def test_the_gits_folder_goes_last_on_path_and_only_when_path_has_none(tmp_path):
    check = _check()
    git = _file(tmp_path / "MinGit" / "cmd" / GIT_NAME)
    first = str(tmp_path / "ContentRuntime" / "bin")
    assert check.git_environment({"Path": first, "X": "1"}, str(git)) == {
        "Path": first + os.pathsep + str(git.parent), "X": "1"}
    assert check.git_environment({"X": "1"}, str(git)) == {"X": "1", "PATH": str(git.parent)}
    assert check.git_environment({"PATH": first}, None) == {"PATH": first}
    with_git = {"PATH": os.pathsep.join([first, str(git.parent)])}
    assert check.git_environment(with_git, str(tmp_path / "other" / GIT_NAME)) == with_git


def _folder(path) -> str:
    return os.path.normcase(os.path.realpath(str(path).strip('"')))


def _without_git(links, environment=None):
    """The environment with every PATH folder that holds a git removed, and no RELIC_GIT: what production's
    deployer and launcher give the check. Where such a folder holds the interpreter or the shell as well (/usr/bin
    on Linux), taking it off PATH takes those two with it, so `links` goes last on PATH in its place: a new folder
    of links to those two and to nothing else, which leaves git as absent as on a host without one. Windows keeps
    the plain removal (git has a folder of its own there, and CI's account cannot make links): it skips if they
    ever share one."""
    env = {k: v for k, v in (os.environ if environment is None else environment).items() if k.upper() != "RELIC_GIT"}
    name = next((k for k in env if k.upper() == "PATH"), "PATH")
    folders = [d for d in env.get(name, "").split(os.pathsep) if d]
    removed = {_folder(d) for d in folders if (Path(d.strip('"')) / GIT_NAME).is_file()}
    shell = os.environ.get("ComSpec") if os.name == "nt" else shutil.which("sh")
    tools = [p for p in (sys.executable, getattr(sys, "_base_executable", None), shell)
             if p and _folder(Path(p).parent) in removed]
    if tools and os.name == "nt":
        shared = ", ".join(sorted({_folder(Path(p).parent) for p in tools}))
        pytest.skip(f"git shares a PATH folder with the interpreter or the shell here ({shared}): taking it off PATH "
                    "would not leave a pytest that can start, so this run cannot stand for a host without git")
    kept = [d for d in folders if _folder(d) not in removed]
    if tools:
        Path(links).mkdir(parents=True, exist_ok=True)
        for tool in tools:
            link = Path(links) / Path(tool).name
            if not link.is_symlink():
                link.symlink_to(tool)
        assert sorted(f.name for f in Path(links).iterdir()) == sorted({Path(tool).name for tool in tools})
        kept.append(str(links))
    env[name] = os.pathsep.join(kept)
    assert shutil.which("git", path=env[name]) is None
    return env


def _real_git():
    """The git of this run, or a skip: by name in the one run that has none by design (the release check's install
    window, for an account without git: tests/tracked_writes.without_git)."""
    from tests import tracked_writes
    real = None if tracked_writes.without_git() else shutil.which(GIT_NAME)
    if not real:
        pytest.skip(tracked_writes.without_git() or "no git on PATH to stand in for the host's")
    return real


def test_the_pinned_tracked_tree_tests_pass_with_git_reached_only_through_the_check(tmp_path):
    """The incident itself: with no git on PATH the two tests below failed (FileNotFoundError; the guard off) and
    the release was refused. The tests step now puts the git it found on PATH; here it is found through RELIC_GIT.
    The guard is really on: test_the_guard_is_on_for_this_suite is one of the two."""
    check = _check()
    environment = {**_without_git(tmp_path / "tools"), "RELIC_GIT": _real_git()}
    code, out = check.run_tests_step(
        [f"{QF111}::test_this_hosts_copies_and_runtime_side_files_are_ignored_by_git",
         f"{QF111}::test_the_guard_is_on_for_this_suite"], ROOT, tmp_path, time.monotonic() + 600, environment)
    assert code == 0, out
    assert "2 passed" in out


def test_with_no_git_the_native_step_names_it_in_one_line(tmp_path, monkeypatch, capsys):
    check = _check()
    monkeypatch.setattr(check, "profile_folders", lambda: [])
    # nothing of this host's: no <runtime>\\bin on PATH, none of the launcher's variables, no profile
    problems, note = check.git_problems(ROOT, ROOT, {"PATH": str(tmp_path)})
    assert len(problems) == 1 and note == ""
    line = problems[0]
    assert line.startswith("git not found") and "\n" not in line
    assert "PATH; RELIC_GIT (not set)" in line and "tests/tracked_writes.py" in line and "docs/deployment.md" in line

    # The step: git alone missing is no verdict on the release (exit 3, one line); beside a problem that is one
    # (a font, FriBiDi), the step fails as before (exit 1) and names git with it.
    from scripts import check_ffmpeg
    monkeypatch.setattr(check_ffmpeg, "check", lambda root: [])
    monkeypatch.setattr(check, "raqm_problems", lambda: [])
    monkeypatch.setattr(check, "font_problems", lambda root: [])
    monkeypatch.setattr(check, "git_problems", lambda code_root, app_root: ([line], ""))
    capsys.readouterr()
    assert check.stage_native(ROOT, ROOT, True) == check.EXIT_NOT_FINISHED == 3
    assert capsys.readouterr().out == f"FAIL native: {line}\n"
    monkeypatch.setattr(check, "font_problems", lambda root: ["font missing: fonts/Made-Up.ttf"])
    assert check.stage_native(ROOT, ROOT, True) == check.EXIT_FAILED == 1
    out = capsys.readouterr().out
    assert "FAIL native: 2 problem(s):" in out and "font missing" in out and line in out


def test_a_git_that_cannot_read_the_checkout_is_named_too(tmp_path):
    """A tree that says it is a checkout and is none (as git answers for one another account owns: "fatal: ...")."""
    check = _check()
    _real_git()
    real = check._git_on_path(os.environ.get("PATH", ""))
    (tmp_path / ".git").write_text("gitdir: not-a-repository\n", encoding="utf-8")
    problems, note = check.git_problems(tmp_path, tmp_path)
    assert note.startswith("git ") and f" at {real}" in note
    assert len(problems) == 1 and "cannot read this checkout as this account" in problems[0] and "\n" not in problems[0]
    problems, note = check.git_problems(ROOT, ROOT)                       # this checkout is read
    assert problems == [] and note.endswith("which reads this checkout")


@pytest.mark.parametrize("native_exit, native_said, expected, verdict", [
    (3, "FAIL native: git not found, and the pinned tests cannot run without it", 3, "DID NOT FINISH"),
    (1, "FAIL native: git not found, and the pinned tests cannot run without it", 1, "FAILED"),
    # an exit 3 that is not the step's own git line (a library that aborts with 3) is a failure, never a retry
    (3, "Fatal Python error: Aborted", 1, "FAILED"),
    (3, "FAIL native: 1 problem(s):\n  font missing: fonts/git-made-up.ttf", 1, "FAILED"),
])
def test_no_git_ends_the_check_with_exit_3_so_the_tag_is_tried_again_not_refused(
        tmp_path, monkeypatch, capsys, native_exit, native_said, expected, verdict):
    """Exit 3 is the deployer's "could not finish here" (Invoke-ContentReleaseCheck: Retry; the launcher: Stopped):
    the tag waits 15, 30, 60 minutes and is paused for the operator after the sixth try beside production or the
    second in the window, never refused, so git put right on the host installs the same signed tag. Exit 3 is read
    so only from the native step: pytest's own exit 3 (an internal error) stays a failure."""
    check = _check()
    ran = []

    def stub(command, cwd, env, deadline, drain_seconds=30.0):
        ran.append(command[command.index("--stage") + 1] if "--stage" in command else "tests")
        return (native_exit, native_said) if ran[-1] == "native" else (3, "INTERNALERROR")

    monkeypatch.setattr(check, "run_bounded", stub)
    assert check.main(["--beside-production", "--min-free-gb", "0"]) == expected
    out = capsys.readouterr().out
    assert ran == ["native"] and f"Release check {verdict}" in out
    assert native_said in out            # the step's output is shown whatever is made of its exit status
    assert "free disk" not in out        # the installed launcher reads "disk" from that wording (Get-ContentCheckStop)
    if expected == 1 and native_exit == 3:
        assert "the native step failed (exit 3" in out
    if expected == 3:
        assert "no git" in out.splitlines()[-1]
        # pytest's exit 3 is not "could not finish"
        monkeypatch.setattr(check, "STAGES", ("tests",))
        assert check.main(["--beside-production", "--min-free-gb", "0"]) == 1
        assert "the tests step failed (exit 3" in capsys.readouterr().out


# --- lander's rulings, 20 Dec 2026. A: the pipeline account keeps no git, so in the install window the check goes on
# --- without it and the tests that need git skip by name; B: git is told to trust the tree under check --------------

def _qf111_and_the_marker_test():
    return [f"{QF111}::test_this_hosts_copies_and_runtime_side_files_are_ignored_by_git",
            f"{QF111}::test_the_guard_is_on_for_this_suite",
            "tests/test_release_check.py::test_no_run_but_the_checks_window_without_git_carries_the_marker"]


def test_in_the_window_an_account_without_git_is_said_in_one_line_and_the_check_goes_on(monkeypatch, capsys):
    """Beside production no usable git stops the check (exit 3: the deployer's account has git by design). In the
    install window it does not: the pipeline account has none and gets none."""
    check = _check()
    from scripts import check_ffmpeg
    monkeypatch.setattr(check_ffmpeg, "check", lambda root: [])
    for name in ("raqm_problems", "font_problems", "model_problems"):
        monkeypatch.setattr(check, name, lambda *args: [])
    monkeypatch.setattr(check, "git_problems", lambda code_root, app_root: (["git not found, and ..."], ""))
    capsys.readouterr()
    assert check.stage_native(ROOT, ROOT, False) == 0
    lines = capsys.readouterr().out.splitlines()
    assert len(lines) == 2 and lines[0].startswith("native: ") and "git" not in lines[0]
    assert lines[1] == check.WINDOW_WITHOUT_GIT == (
        "git: not available to this account; the tracked-files guard runs in the check beside production")
    assert check.stage_native(ROOT, ROOT, True) == check.EXIT_NOT_FINISHED         # beside production: as before
    assert capsys.readouterr().out.startswith("FAIL native: git not found")
    # with a usable git the window's step is the one beside production's, with the model: nothing is said or left out
    monkeypatch.setattr(check, "git_problems", lambda code_root, app_root: ([], "git 9.9.9 at made-up"))
    assert check.stage_native(ROOT, ROOT, False) == 0
    out = capsys.readouterr().out
    assert "; git 9.9.9 at made-up; upscaler model" in out and check.WINDOW_WITHOUT_GIT not in out


@pytest.mark.parametrize("arguments, usable, marked", [
    ([], False, True),                              # the install window, no git for this account: the one case
    ([], True, False),                              # the window with a usable git: everything runs
    (["--beside-production"], True, False),
])
def test_only_the_window_without_git_hands_its_pytest_the_marker(monkeypatch, capsys, arguments, usable, marked):
    check = _check()
    started = {}

    def stub(command, cwd, env, deadline, drain_seconds=30.0):
        started["tests" if "pytest" in command else command[command.index("--stage") + 1]] = (command, env)
        return 0, ""

    monkeypatch.setattr(check, "run_bounded", stub)
    monkeypatch.setattr(check, "git_problems", lambda *args: ([] if usable else ["git not found"], ""))
    # a marker this process carries (a nested run) is never passed on: the step sets its own or none
    monkeypatch.setenv(check.WITHOUT_GIT_VARIABLE, "carried")
    monkeypatch.setenv(check.TREE_VARIABLE, "carried")
    assert check.main([*arguments, "--min-free-gb", "0"]) == 0
    command, env = started["tests"]
    assert env[check.TREE_VARIABLE] == ROOT.as_posix()          # the tree the tests' git calls trust, in every mode
    assert (env.get(check.WITHOUT_GIT_VARIABLE) == ROOT.as_posix()) is marked
    assert check.WITHOUT_GIT_VARIABLE in env or not marked
    assert ("-rs" in command) is marked                         # the skips are listed with their reason
    assert "Release check passed" in capsys.readouterr().out


def test_beside_production_the_tests_step_never_runs_without_git(monkeypatch):
    """The default of run_tests_step is the strict one: only main(), in the window, asks for the other."""
    check = _check()
    seen = {}
    monkeypatch.setattr(check, "run_bounded", lambda command, cwd, env, deadline: seen.update(env=env) or (0, ""))
    monkeypatch.setattr(check, "git_problems", lambda *args: (["git not found"], ""))
    check.run_tests_step(["tests/test_release_gate.py"], ROOT, ROOT, time.monotonic() + 5, {"PATH": ""})
    assert check.WITHOUT_GIT_VARIABLE not in seen["env"] and seen["env"][check.TREE_VARIABLE] == ROOT.as_posix()
    assert {check.TREE_VARIABLE, check.WITHOUT_GIT_VARIABLE} <= set(check.TESTS_STEP_DROPS)
    # in the window, a git that is there and cannot be used (seen, not runnable) is not put on PATH for the tests
    monkeypatch.setattr(check, "find_git", lambda *args, **kwargs: (str(ROOT / "made-up" / GIT_NAME), ["PATH"]))
    check.run_tests_step(["tests/test_release_gate.py"], ROOT, ROOT, time.monotonic() + 5, {"PATH": "p"}, window=True)
    assert seen["env"]["PATH"] == "p" and seen["env"][check.WITHOUT_GIT_VARIABLE] == ROOT.as_posix()
    check.run_tests_step(["tests/test_release_gate.py"], ROOT, ROOT, time.monotonic() + 5, {"PATH": "p"})
    assert seen["env"]["PATH"] == "p" + os.pathsep + str(ROOT / "made-up")


def test_no_run_but_the_checks_window_without_git_carries_the_marker():
    """CI and development never carry WITHOUT_GIT_VARIABLE: a run that does is the release check's own pytest in the
    install window, where git really is unusable. Anywhere else this test fails, and nothing was skipped for it."""
    from tests import tracked_writes
    marker = os.environ.get(tracked_writes.WITHOUT_GIT_VARIABLE)
    if marker is None:
        assert tracked_writes.without_git() is None
        return
    assert not (os.environ.get("CI") or os.environ.get("GITHUB_ACTIONS")), "CI never runs its tests without git"
    assert tracked_writes._norm(marker) == tracked_writes._norm(ROOT), "the marker names another tree"
    assert not tracked_writes.install().active, (
        f"{tracked_writes.WITHOUT_GIT_VARIABLE} is set and git is usable here: only scripts/release_check.py sets it, "
        "in the install window, for an account without git")
    assert tracked_writes.without_git() == tracked_writes.WITHOUT_GIT_REASON


def test_in_the_window_without_git_the_tests_that_need_git_skip_by_name(tmp_path, monkeypatch):
    """The window's tests step as the pipeline account gets it: no git on PATH and none found. The two tracked-tree
    tests skip under the named reason, and the marker's own test passes (git really is unusable there)."""
    check = _check()
    from tests import tracked_writes
    # the nested run stands for production's window, which has neither of CI's variables (the marker's own test
    # fails wherever they are set: CI never runs without git)
    environment = {k: v for k, v in _without_git(tmp_path / "tools").items()
                   if k.upper() not in ("CI", "GITHUB_ACTIONS")}
    monkeypatch.setattr(check, "find_git", lambda *args, **kwargs: (None, ["PATH"]))
    code, out = check.run_tests_step(_qf111_and_the_marker_test(), ROOT, tmp_path, time.monotonic() + 600,
                                     environment, window=True)
    assert code == 0, out
    assert "1 passed, 2 skipped" in out
    assert out.count(tracked_writes.WITHOUT_GIT_REASON[:60]) == 2 and "SKIPPED [1]" in out
    # beside production the same host is not let through: the two tests fail, as on 20 Dec 2026
    code, out = check.run_tests_step(_qf111_and_the_marker_test()[:2], ROOT, tmp_path, time.monotonic() + 600,
                                     environment)
    assert code == 1 and "2 failed" in out, out


def test_the_marker_skips_nothing_while_git_is_usable_and_a_run_that_carries_it_fails(tmp_path):
    """The skip cannot be triggered by setting the variable: with git usable the guard is on, both tracked-tree tests
    run, and the run fails on the marker's own test (a CI or development run never carries it)."""
    check = _check()
    _real_git()
    env = check.tests_environment(dict(os.environ))
    env[check.TREE_VARIABLE] = env[check.WITHOUT_GIT_VARIABLE] = ROOT.as_posix()
    code, out = check.run_bounded(check.tests_command(_qf111_and_the_marker_test(), tmp_path / "pytest",
                                                      show_skips=True), ROOT, env, time.monotonic() + 600)
    assert code == 1, out
    assert "1 failed, 2 passed" in out and "skipped" not in out.splitlines()[-1]
    assert "is set and git is usable here" in out or "CI never runs its tests without git" in out


def test_git_is_told_to_trust_the_tree_under_check_and_only_then(tmp_path, monkeypatch):
    """Ruling B, with a made-up git that records what it is asked: under the release check (TREE_VARIABLE names this
    tree) every git call on the tree carries -c safe.directory=<tree>, the trust the deployer's Invoke-ContentGit
    declares; in any other run, and for any other tree, the command is the plain one. Never through GIT_CONFIG_*."""
    check = _check()
    from tests import tracked_writes
    assert (check.TREE_VARIABLE, check.WITHOUT_GIT_VARIABLE) == (
        tracked_writes.TREE_VARIABLE, tracked_writes.WITHOUT_GIT_VARIABLE)
    trust = ["-c", "safe.directory=" + ROOT.as_posix()]
    asked = []

    class Answer:
        returncode, stdout, stderr = 0, b"", b""

    monkeypatch.setattr(tracked_writes, "_run", lambda command, **options: asked.append(command) or Answer())

    def before_the_tree():
        asked.clear()
        tracked_writes.tracked_files()
        tracked_writes.ignored(str(ROOT / "data" / "x.json"))
        tracked_writes.tree_state()
        assert [c[c.index("-C"):][:2] for c in asked] == [["-C", str(ROOT)]] * 3
        return [c[:c.index("-C")] for c in asked]

    monkeypatch.delenv(check.TREE_VARIABLE, raising=False)
    assert before_the_tree() == [["git"]] * 3                               # CI, development: nothing added
    monkeypatch.setenv(check.TREE_VARIABLE, str(tmp_path))
    assert before_the_tree() == [["git"]] * 3                               # the check of another tree
    monkeypatch.setenv(check.TREE_VARIABLE, ROOT.as_posix())
    assert before_the_tree() == [["git", *trust]] * 3                       # the check of this tree
    assert tracked_writes.git_command(ROOT, "check-ignore", "--no-index", "a") == [
        "git", *trust, "-C", str(ROOT), "check-ignore", "--no-index", "a"]
    assert tracked_writes.git_command(tmp_path, "ls-files") == ["git", "-C", str(tmp_path), "ls-files"]
    qf111 = (ROOT / QF111).read_text(encoding="utf-8")
    assert 'tracked_writes.git_command(ROOT, "check-ignore", "--no-index", *paths)' in qf111
    assert '["git"' not in qf111 and '["git"' not in (ROOT / "tests" / "tracked_writes.py").read_text(
        encoding="utf-8").replace('return ["git", *trust, "-C", str(root), *arguments]', "")
    for path in ("scripts/release_check.py", "tests/tracked_writes.py", QF111):
        assert "GIT_CONFIG_" not in (ROOT / path).read_text(encoding="utf-8"), path

    # the check's own try of git on the checkout
    ran = []

    def made_up_git(command, **options):
        ran.append(command)
        said = "git version 9.9.9\n" if command[1:] == ["--version"] else "scripts/release_check.py\0"
        return type("Ran", (), {"returncode": 0, "stdout": said, "stderr": ""})()

    monkeypatch.setattr(check, "find_git", lambda *args, **kwargs: ("made-up-git", ["PATH"]))
    monkeypatch.setattr(check.subprocess, "run", made_up_git)
    problems, note = check.git_problems(ROOT, ROOT, {"PATH": ""})
    monkeypatch.undo()
    assert problems == [] and note == "git 9.9.9 at made-up-git, which reads this checkout"
    assert ran[1][:5] == ["made-up-git", *trust, "-C", str(ROOT)] and ran[1][5] == "ls-files"


# --- review of 20 Dec 2026: the check's own echo on production's cp1252 stdout, and the native step's git lines ------

@pytest.mark.parametrize("step_exit, expected", [(0, 0), (1, 1)])
def test_a_character_cp1252_lacks_in_a_steps_output_never_changes_the_checks_exit(monkeypatch, step_exit, expected):
    """Production's redirected stdout is cp1252 with strict errors. A step's output that holds U+FFFD (a line
    decoded with errors="replace") or any other character cp1252 lacks was a UnicodeEncodeError in the check's own
    echo: exit 1, a passing release refused. It is written escaped, and the check ends with the step's own result."""
    import io
    check = _check()
    said = "skipped: cannot create a link at caf\ufffd \u4e2d\u6587 \u2192 elsewhere"
    with pytest.raises(UnicodeEncodeError):
        print(said, file=io.TextIOWrapper(io.BytesIO(), encoding="cp1252", errors="strict"))    # what it was
    raw = io.BytesIO()
    monkeypatch.setattr(sys, "stdout", io.TextIOWrapper(raw, encoding="cp1252", errors="strict"))
    monkeypatch.setattr(sys, "stderr", io.TextIOWrapper(io.BytesIO(), encoding="cp1252", errors="strict"))
    monkeypatch.setattr(check, "run_bounded", lambda command, cwd, env, deadline: (step_exit, said))
    result = check.main(["--beside-production", "--min-free-gb", "0"])
    sys.stdout.flush()
    written = raw.getvalue().decode("cp1252")
    monkeypatch.undo()
    assert result == expected
    assert "caf\\ufffd \\u4e2d\\u6587 \\u2192 elsewhere" in written
    assert ("Release check passed" if expected == 0 else "the native step failed (exit 1") in written
    # a stream that cannot be reconfigured (a test's, a tool's) is left as it is
    monkeypatch.setattr(sys, "stdout", io.StringIO())
    monkeypatch.setattr(sys, "stderr", object())
    check.safe_output()


def test_every_line_git_alone_stops_the_native_step_with_is_the_one_the_check_reads(tmp_path, monkeypatch, capsys):
    """Exit 3 of the native step means "no usable git" only with the step's own git line (NATIVE_STOPPED_FOR_GIT):
    each of git_problems()'s lines makes one."""
    check = _check()
    from scripts import check_ffmpeg
    lines = []
    monkeypatch.setattr(check, "profile_folders", lambda: [])
    lines.append(check.git_problems(ROOT, ROOT, {"PATH": str(tmp_path)})[0][0])                   # not found
    made_up = _file(tmp_path / "made-up" / GIT_NAME)
    monkeypatch.setattr(check, "find_git", lambda *args, **kwargs: (str(made_up), ["PATH"]))
    lines.append(check.git_problems(ROOT, ROOT, {"PATH": str(tmp_path)})[0][0])                   # does not run

    def answers(command, **options):
        if command[1:] == ["--version"]:
            return type("Ran", (), {"returncode": 0, "stdout": "git version 9.9.9\n", "stderr": ""})()
        return type("Ran", (), {"returncode": 128, "stdout": "", "stderr": "fatal: detected dubious ownership\n"})()

    monkeypatch.setattr(check.subprocess, "run", answers)
    lines.append(check.git_problems(ROOT, ROOT, {"PATH": str(tmp_path)})[0][0])                   # cannot read
    monkeypatch.undo()
    assert len(lines) == 3 and "does not run" in lines[1] and "dubious ownership" in lines[2]
    monkeypatch.setattr(check_ffmpeg, "check", lambda root: [])
    monkeypatch.setattr(check, "raqm_problems", lambda: [])
    monkeypatch.setattr(check, "font_problems", lambda root: [])
    for line in lines:
        monkeypatch.setattr(check, "git_problems", lambda code_root, app_root, line=line: ([line], ""))
        capsys.readouterr()
        assert check.stage_native(ROOT, ROOT, True) == check.EXIT_NOT_FINISHED
        assert capsys.readouterr().out.startswith(check.NATIVE_STOPPED_FOR_GIT), line
