"""The release check: what installing a release on production runs instead of the whole test suite.

The whole suite took 7 h 27 min on the production VM (17 Dec 2026), with production stopped, and an earlier try filled
the disk after 2 h 50 min. It runs where it belongs: CI (18 shards, lint, the Windows job) and the development test
before the operator signs. On production this check runs in its place, in a few minutes and never more than
--time-limit-minutes (20). It is aimed at what only production's machine can show, the failures production has had:

  (a) a native library missing (FriBiDi: src.video_composer did not import, so the release could not start);
  (b) behaviour that depends on production's own settings (its .env: FONT_SIZE=72, a FONT_NAME, a value that no
      longer parses);
  (c) file-system and identity differences (junctions, ACLs, the rr-pipeline$ account);
  (d) disk exhaustion.

Before the steps, one report that never fails the check: "pins:", the installed packages against requirements.txt
(scripts/check_installed.py, no network). What is installed is the host's state, not the release's: a release that
changes no requirement installs none, so refusing it for a package that already trailed would refuse every tag until
someone repaired the host, and a release that brings the repair as well. A difference that breaks something fails the
native, imports or tests step by its own name; the report above it then says why.

Steps, in order; each must pass, and the first failure ends the check:

  disk      free space on the application's volume and on the temporary folder's, before anything else runs
            (--min-free-gb, 5 GB: what the pipeline's own pre-flight requires, src/ops.PreFlightHealthChecker)  (d)
  settings  src/config.py loaded the way production loads it (src/service_runtime.py configure: RELIC_APP_ROOT is the
            application root, RELIC_ENVIRONMENT=production, the root's own .env), every setting parsing, and the
            settings the daemon cannot start without present. A failure names the setting and the code line that
            read it, never a value: the check reads settings only through the application's own loader and prints
            no value, no file content and no exception message that could hold one                              (b)
  native    ffmpeg/ffprobe (scripts/check_ffmpeg.py), Pillow's raqm layout with FriBiDi, every font of
            fonts/license_evidence.json opening with raqm, and the upscaler model and every file tools/MANIFEST.json
            marks required (sha256). Before the imports: a missing FriBiDi is named here, not as the KeyError
            src/font_engine.py raises when src.video_composer measures a font at import. And git, which the
            pinned tests call by name (tests/tracked_writes.py): found as find_git() says, reported with its
            version and path, and tried on this checkout (trusting exactly this tree, as the deployer's own
            git calls do). Beside production it is required; in the install window an account without it is
            said in one line and the check goes on (below)                                                  (a)(c)
  imports   every module under src/ and main.py imported, with the same settings                                  (a)(b)
  tests     the pinned tests of scripts/release_check_tests.txt: settings isolation, the real-state guard
            (junctions, the real database and folders), Windows paths, locks and ACLs, the backup, the runtime
            contract and the release gate. One pytest process, its temporary folder removed afterwards, run without
            the variables the production launcher sets for the daemon (RELIC_ENVIRONMENT, RELIC_APP_ROOT, the
            deploy and receipt paths: TESTS_STEP_DROPS), as the suite runs on CI and in development, and with
            the folder of the git the native step found on PATH when PATH has none. In the install window,
            for an account with no usable git, the tests that need git are skipped by name                  (b)(c)

--beside-production (the release deployer's check, in a worktree beside the running production): leaves out the
settings and the models, which are production's tree's own files (the deployer's account is denied .env); the
launcher runs the whole check again, with them, under LAB\\rr-pipeline$ inside the window.

git by account (least privilege): the deployer's account has git, by design, and its check beside production
requires one that reads the checkout: there the tracked-files guard (tests/tracked_writes.py) is really on. The
pipeline account has none and gets none. In the install window (no --beside-production) a git that is missing or
cannot read the checkout does not stop the check: the native step says WINDOW_WITHOUT_GIT in one line, and the
tests step hands its pytest WITHOUT_GIT_VARIABLE, on which alone the tests that need git skip, by name (and only
while git really is unusable in that pytest: tests/tracked_writes.without_git). Where git is usable in the window
(the elevated procedure), everything runs as beside production. Every git call on the tree under check passes
-c safe.directory=<tree> (the native step's own; the tests' through TREE_VARIABLE, which only this check sets).

What it does not run is the rest of the suite (about 16,000 tests: rendering, captions, maps, Telegram, review,
scheduling, posting). That is behaviour of the code, the same on every machine with the same locked packages, and
CI and the development test prove it before a release is signed (docs/deployment.md, "Automatic release
deployment"). Network, providers and GPU encoding are not touched here either: the launcher's canary checks the API
and NVENC when the pipeline starts, and Promote-ContentRelease.ps1 runs scripts/runtime_probe.py.

    python scripts/release_check.py [--beside-production] [--min-free-gb 5] [--time-limit-minutes 20]

Exit status 0 when every step passed; 1 when a step failed (the release is refused); 3 when the check could not
finish here (too little free disk, the time limit reached, or, beside production, no git this account can run on
this checkout: the deployer tries again later instead of refusing the release). git is the check's own tool, not the
application's: the daemon never calls it, so a host without it says nothing about the release, and putting it right
needs no new signed tag. A missing FriBiDi or ffmpeg stays exit 1: the release itself cannot run without them. No
network, no provider call, no write outside the temporary folder it removes (and the folders src/config.py creates
under the application root, as at every start).
"""
from __future__ import annotations

import argparse
import hashlib
import importlib
import json
import linecache
import os
import re
import shutil
import subprocess
import sys
import tempfile
import time
import traceback
from pathlib import Path

CODE_ROOT = Path(__file__).resolve().parent.parent
PINNED = CODE_ROOT / "scripts" / "release_check_tests.txt"
MIN_FREE_GB = 5.0          # src/ops.PreFlightHealthChecker's own minimum: the pipeline does not start below it
TIME_LIMIT_MINUTES = 20.0
UPSCALER_MODEL = "tools/models/realesrgan_x4plus.onnx"
STAGES = ("settings", "native", "imports", "tests")
EXIT_FAILED = 1        # a step failed: the release is refused
EXIT_NOT_FINISHED = 3  # the check could not finish here (disk, time limit, no git): not a verdict on the release
# Set by the production launcher (deployment/windows/runtime/Start-ContentVmWorkload.ps1) for the daemon, never by a
# test session. The tests step runs without them, as the suite does on CI and in development: with
# RELIC_ENVIRONMENT=Production a test of src/maintenance.py met that module's production refusal (review M1).
TESTS_STEP_DROPS = ("RELIC_ENVIRONMENT", "RELIC_APP_ROOT", "RELIC_RELEASE_RECEIPT", "RELIC_DEPLOY_REQUEST",
                    "RELIC_DEPLOY_STATUS", "HNSHL_CONTENT_LAUNCHER_PID", "RELIC_GIT", "RELIC_RELEASE_CHECK_TREE",
                    "RELIC_RELEASE_CHECK_WITHOUT_GIT")
# What only this check hands the pytest it starts (tests/tracked_writes.py reads them; no other run carries them,
# and a carried one is dropped before the step sets its own). TREE_VARIABLE: the tree under check, which the
# tests' git calls then trust by name (-c safe.directory=<tree>). WITHOUT_GIT_VARIABLE: the same tree, set only in
# the install window when this account has no git that reads the checkout: the tests that need git skip on it.
TREE_VARIABLE = "RELIC_RELEASE_CHECK_TREE"
WITHOUT_GIT_VARIABLE = "RELIC_RELEASE_CHECK_WITHOUT_GIT"
WINDOW_WITHOUT_GIT = "git: not available to this account; the tracked-files guard runs in the check beside production"
# How the native step's line begins when git alone stopped it (every line of git_problems() begins "git "). Its
# exit 3 is read as "could not finish here" only together with this line: any other exit 3 of that step is a failure.
NATIVE_STOPPED_FOR_GIT = "FAIL native: git "
# The git the pinned tests call by name (find_git). GIT_VARIABLE names a git executable outright; MINGIT is where
# the release deployer's installer looks under the profile that holds the application tree
# (deployment/windows/lib/ContentDeployerInstall.ps1, Find-ContentDeployerGit: the two must stay the same).
GIT_VARIABLE = "RELIC_GIT"
MINGIT = ("AppData", "Local", "Microsoft", "WinGet", "Packages", "Git.MinGit_Microsoft.Winget.Source_8wekyb3d8bbwe",
          "cmd", "git.exe")
PROFILE_LIST = r"SOFTWARE\Microsoft\Windows NT\CurrentVersion\ProfileList"
# A setting read on a code line: os.getenv("X"), os.environ.get("X"), config._positive_minutes("X", ...)
_SETTING = re.compile(r"""(?:\bos\.getenv|\bos\.environ\.get|\b_positive_minutes)\(\s*["']([A-Z][A-Z0-9_]*)["']""")


# --- reporting without values -------------------------------------------------------------------------------------

def _inside(filename: str, root: Path) -> bool:
    try:
        return Path(filename).resolve().is_relative_to(root)
    except (OSError, ValueError):
        return False


def describe_failure(exc: BaseException, root: Path = CODE_ROOT) -> str:
    """What failed and where, never what a value was. An ImportError's message comes from the import machinery and
    names a module or a DLL ("No module named 'x'", "DLL load failed while importing _imaging"); it is shown. Any
    other exception is shown as its type, the application's code line that led to it, the settings that code reads
    and the library line that raised it: its message is not shown, because a message can hold a setting's value
    (src/config.py: "... must be a positive number of minutes, not <value>")."""
    if isinstance(exc, ImportError):
        return f"{type(exc).__name__}: {exc}"
    frames = traceback.extract_tb(exc.__traceback__)
    own = [f for f in frames if _inside(f.filename, root)]
    parts = [type(exc).__name__]
    names: list[str] = []
    for f in own:
        start = f.lineno or 0
        end = getattr(f, "end_lineno", None) or start
        for line in range(start, end + 1):
            names += [n for n in _SETTING.findall(linecache.getline(f.filename, line)) if n not in names]
    if own:
        last = own[-1]
        shown = Path(last.filename).resolve().relative_to(root).as_posix()
        parts.append(f"at {shown}:{last.lineno} `{(last.line or '').strip()[:160]}`")
    if frames and frames[-1] not in own:
        parts.append(f"raised in {Path(frames[-1].filename).name}:{frames[-1].lineno}")
    filename = getattr(exc, "filename", None)
    if isinstance(exc, OSError) and isinstance(filename, str) and _inside(filename, root):   # a file of the tree
        parts.append(f"on {Path(filename).resolve().relative_to(root).as_posix()}")
    if names:
        parts.append("reading " + ", ".join(names))
    return " ".join(parts) + " (the value and the message are not shown)"


# --- disk (d) -----------------------------------------------------------------------------------------------------

def disk_problems(paths: list[Path], min_free_gb: float) -> tuple[list[str], list[str]]:
    """(problems, notes): each distinct volume of `paths` must have min_free_gb free."""
    problems, notes, seen = [], [], set()
    for path in paths:
        try:
            usage = shutil.disk_usage(path)
        except OSError as e:
            problems.append(f"cannot read the free space of {path} ({type(e).__name__})")
            continue
        key = (usage.total, usage.free, os.path.splitdrive(str(Path(path).resolve()))[0].lower())
        if key in seen:
            continue
        seen.add(key)
        free = usage.free / 1024 ** 3
        line = f"{free:.1f} GB free on the volume of {path} (needs {min_free_gb:g} GB)"
        (problems if free < min_free_gb else notes).append(line)
    return problems, notes


# --- the installed packages: said, never a failure (the module's docstring) ----------------------------------------

def pins_report(code_root: Path) -> list[str]:
    """The lines that say how the installed packages compare with the release's requirements.txt. Never raises: a
    report that cannot be made says so."""
    try:
        if str(CODE_ROOT) not in sys.path:
            sys.path.insert(0, str(CODE_ROOT))
        from scripts.check_installed import differences
        found, checked = differences(code_root / "requirements.txt")
    except Exception as e:  # noqa: BLE001 - no packaging, no requirements.txt, metadata that cannot be read
        return [f"pins: could not be compared ({type(e).__name__}); not a failure"]
    if not found:
        return [f"pins: {checked} packages installed as requirements.txt pins them"]
    return [f"pins: {len(found)} of {checked} differ from requirements.txt (reported, not a failure):",
            *(f"  {line}" for line in found)]


# --- settings (b) -------------------------------------------------------------------------------------------------

def missing_settings(config) -> list[str]:
    """The settings the daemon cannot start without, by name only: the pre-flight's own offline list
    (src/ops.PreFlightHealthChecker.offline_missing, which check_live_credentials starts from, so the two cannot drift)
    and a voice key. Which voice plan is licensed is asked of ElevenLabs by the pre-flight when the daemon starts."""
    from src.ops import PreFlightHealthChecker
    ok = config.is_configured
    missing = PreFlightHealthChecker.offline_missing()
    if not (ok(config.ELEVENLABS_API_KEY) or (ok(config.AZURE_SPEECH_KEY) and ok(config.AZURE_SPEECH_REGION))):
        missing.append("a voice (ELEVENLABS_API_KEY, or AZURE_SPEECH_KEY+AZURE_SPEECH_REGION)")
    return missing


def stage_settings(app_root: Path) -> int:
    if not (app_root / ".env").is_file():
        print(f"FAIL settings: there is no .env at the application root {app_root}")
        return 1
    try:
        config = importlib.import_module("src.config")
    except Exception as e:  # noqa: BLE001 - every failure is reported, by name and place only
        print(f"FAIL settings: src/config.py does not load with this host's settings: {describe_failure(e)}")
        return 1
    if config.ENV_FILE_IGNORED:
        print(f"FAIL settings: {config.ENV_FILE_SWITCH} names this application's .env, so its settings were not "
              "read; remove it from this process's environment")
        return 1
    if Path(config.BASE_DIR).resolve() != app_root.resolve():
        print(f"FAIL settings: src/config.py took {config.BASE_DIR} as the application root, not {app_root}")
        return 1
    missing = missing_settings(config)
    if missing:
        print("FAIL settings: not set: " + "; ".join(missing))
        return 1
    print(f"settings: src/config.py loaded {len(config.ENV_FILE_KEYS)} settings from the application root's .env "
          "(values not shown); the required ones are set")
    return 0


# --- imports (a) --------------------------------------------------------------------------------------------------

def module_names(code_root: Path) -> list[str]:
    names = []
    for path in sorted((code_root / "src").rglob("*.py")):
        if "__pycache__" in path.parts:
            continue
        parts = list(path.relative_to(code_root).with_suffix("").parts)
        if parts[-1] == "__init__":
            parts.pop()
        names.append(".".join(parts))
    if (code_root / "main.py").is_file():
        names.append("main")
    return names


def stage_imports(code_root: Path) -> int:
    names = module_names(code_root)
    failed = []
    for name in names:
        try:
            importlib.import_module(name)
        except BaseException as e:  # noqa: BLE001 - SystemExit at import is a failure too
            failed.append(f"{name}: {describe_failure(e, code_root)}")
    if failed:
        print(f"FAIL imports: {len(failed)} of {len(names)} modules did not import:")
        for line in failed:
            print("  " + line)
        return 1
    print(f"imports: {len(names)} modules imported (src/ and main.py)")
    return 0


# --- native libraries and files (a) -------------------------------------------------------------------------------

def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with open(path, "rb") as f:
        for block in iter(lambda: f.read(1 << 20), b""):
            digest.update(block)
    return digest.hexdigest()


def raqm_problems(features=None) -> list[str]:
    if features is None:
        from PIL import features
    if not features.check("raqm"):
        return ["Pillow cannot lay text out with raqm (FriBiDi not found): put libfribidi-0.dll on PATH "
                "(docs/HANDOVER-design.md); text would render with BASIC layout and src.video_composer stops"]
    return []


def font_problems(code_root: Path) -> list[str]:
    from PIL import ImageFont
    problems = []
    listed = json.loads((code_root / "fonts" / "license_evidence.json").read_text(encoding="utf-8"))["fonts"]
    for entry in listed:
        path = code_root / "fonts" / entry["file"]
        if not path.is_file():
            problems.append(f"font missing: fonts/{entry['file']}")
            continue
        if _sha256(path) != entry["sha256"]:
            problems.append(f"font differs from its record: fonts/{entry['file']}")
            continue
        try:
            font = ImageFont.truetype(str(path), 48, layout_engine=ImageFont.Layout.RAQM)
            font.getbbox("Relic & Riddle")
        except Exception as e:  # noqa: BLE001
            problems.append(f"font does not open with raqm layout: fonts/{entry['file']} ({type(e).__name__})")
    return problems


def model_problems(code_root: Path, app_root: Path) -> list[str]:
    """The upscaler model and every file tools/MANIFEST.json marks required (the face detector tools/yunet.onnx, for
    the privacy blur), each present under the application root with its recorded sha256."""
    files = json.loads((code_root / "tools" / "MANIFEST.json").read_text(encoding="utf-8"))["files"]
    problems = []
    for entry in files:
        if entry["file"] != UPSCALER_MODEL and not entry.get("required"):
            continue
        path = app_root / entry["file"]
        if not path.is_file():
            problems.append(f"missing: {entry['file']} (tools/MANIFEST.json)")
        elif _sha256(path) != entry["sha256"]:
            problems.append(f"differs from tools/MANIFEST.json: {entry['file']}")
    return problems


def stage_native(code_root: Path, app_root: Path, beside_production: bool) -> int:
    sys.path.insert(0, str(code_root))
    from scripts import check_ffmpeg
    problems = list(check_ffmpeg.check(code_root))
    problems += raqm_problems()
    problems += font_problems(code_root)
    if not beside_production:
        problems += model_problems(code_root, app_root)
    no_git, git_note = git_problems(code_root, app_root)
    window_without_git = bool(no_git) and not beside_production
    if window_without_git:
        no_git = []     # the pipeline account keeps no git (the module's docstring): said below, never a problem
    if problems:
        problems += no_git
        print("FAIL native: " + str(len(problems)) + " problem(s):")
        for p in problems:
            print("  " + p)
        return 1
    if no_git:
        # Not a verdict on the release (the module's docstring): the check cannot run its tests on this host as it is.
        line = "FAIL native: " + no_git[0]
        print(line)
        return EXIT_NOT_FINISHED if line.startswith(NATIVE_STOPPED_FOR_GIT) else EXIT_FAILED
    from PIL import features
    print(f"native: ffmpeg/ffprobe {check_ffmpeg.RELEASE[0]}.{check_ffmpeg.RELEASE[1]} with the libraries and "
          f"filters src/ uses; raqm with FriBiDi {features.version('fribidi')}; fonts open"
          + ("" if window_without_git else f"; {git_note}")
          + ("" if beside_production else "; upscaler model and required tools/ files verified"))
    if window_without_git:
        print(WINDOW_WITHOUT_GIT)
    return 0


# --- git, for the pinned tests (c) ----------------------------------------------------------------------------------

def _variable(environment, name: str) -> str:
    """A variable of `environment` by name, whatever its case (a plain dict is not os.environ)."""
    for key, value in environment.items():
        if key.upper() == name.upper():
            return value or ""
    return ""


def _git_on_path(path: str) -> str | None:
    """The git a process finds by name on `path`: git.exe on Windows (a .cmd or .bat is not started by name)."""
    name = "git.exe" if os.name == "nt" else "git"
    for folder in path.split(os.pathsep):
        candidate = os.path.join(folder.strip('"'), name) if folder.strip() else ""
        if candidate and os.path.isfile(candidate) and (os.name == "nt" or os.access(candidate, os.X_OK)):
            return candidate
    return None


def runtime_roots(environment) -> list[Path]:
    """The runtime folder this process was started from, by what the release deployer and the launcher set: both
    put <runtime>\\bin first on PATH (Invoke-ContentReleaseDeployer.ps1, Start-ContentVmWorkload.ps1; no later
    PATH folder is taken for one), and the launcher names <runtime>/control/release.json (RELIC_RELEASE_RECEIPT)
    and <runtime>/logs/Deploy/status.json (RELIC_DEPLOY_STATUS). Nothing is read here."""
    roots: list[Path] = []
    first = _variable(environment, "PATH").split(os.pathsep)[0].strip().strip('"')
    if first and Path(first).name.lower() == "bin":
        roots.append(Path(first).parent)
    for name, above in (("RELIC_RELEASE_RECEIPT", 2), ("RELIC_DEPLOY_STATUS", 3)):
        value = _variable(environment, name)
        if value and len(Path(value).parents) >= above:
            roots.append(Path(value).parents[above - 1])
    seen, distinct = set(), []
    for root in roots:
        key = os.path.normcase(str(root))
        if key not in seen:
            seen.add(key)
            distinct.append(root)
    return distinct


def recorded_git(runtime_root: Path) -> str:
    """The git the release deployer runs (the `git` of <runtime>\\deploy.json), or "" when there is no such file,
    this account may not read it or it does not say. PowerShell 5.1 writes the file with a byte-order mark."""
    try:
        value = json.loads((runtime_root / "deploy.json").read_text(encoding="utf-8-sig")).get("git")
    except (OSError, ValueError, AttributeError):
        return ""
    return value if isinstance(value, str) else ""


def main_repository(tree: Path) -> Path | None:
    """The application root a linked worktree belongs to (the deployer checks a release in
    <runtime>\\staging\\<tag>, whose .git is a file: "gitdir: <application>/.git/worktrees/<tag>"); None for
    anything else."""
    try:
        first = (tree / ".git").read_text(encoding="utf-8").splitlines()[0]
    except (OSError, ValueError, IndexError):
        return None
    if not first.startswith("gitdir:"):
        return None
    gitdir = Path(first[len("gitdir:"):].strip())
    if not gitdir.is_absolute():
        gitdir = tree / gitdir
    if gitdir.parent.name == "worktrees" and gitdir.parent.parent.name == ".git":
        return gitdir.parent.parent.parent
    return None


def profile_folders() -> list[str]:
    """Every user profile folder of this machine, as the deployer's installer lists them (the registry's
    ProfileList); none where there is no such list."""
    if os.name != "nt":
        return []
    import winreg
    folders = []
    try:
        with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, PROFILE_LIST) as profiles:
            for index in range(winreg.QueryInfoKey(profiles)[0]):
                try:
                    with winreg.OpenKey(profiles, winreg.EnumKey(profiles, index)) as profile:
                        folders.append(winreg.ExpandEnvironmentStrings(
                            str(winreg.QueryValueEx(profile, "ProfileImagePath")[0])))
                except OSError:
                    continue
    except OSError:
        return []
    return [f for f in folders if f]


def profile_git(app_root: Path, profiles: list[str]) -> str:
    """Find-ContentDeployerGit's last rule: MinGit (lab play 54's per-user winget package) in the profile that holds
    the application tree, the longest such profile; "" when no profile holds it."""
    def plain(path) -> str:
        return str(path).replace("\\", "/").rstrip("/").casefold()
    app = plain(app_root)
    holders = [p for p in profiles if p and plain(p) and app.startswith(plain(p) + "/")]
    if not holders:
        return ""
    return str(Path(max(holders, key=lambda p: len(plain(p)))).joinpath(*MINGIT))


def find_git(code_root: Path, app_root: Path, environment=None, profiles: list[str] | None = None,
             ) -> tuple[str | None, list[str]]:
    """(the git executable the pinned tests will run, every place looked at in order). The pinned tests call git by
    name, and the accounts production's checks run under have none on PATH (the deployer calls its own by full path:
    v1.0.0-rc84 was refused for it, 20 Dec 2026). The first of these that exists:

      1. git on PATH;
      2. the executable RELIC_GIT names (the deployer and the launcher pass theirs from the next install on);
      3. the git of the deployer's deploy.json, in the runtime folder this process was started from
         (runtime_roots), where this account may read it;
      4. MinGit in the profile that holds the application tree (profile_git): of --app-root, of this tree, and of
         the repository this tree is a worktree of.

    Rules 3 and 4 are Find-ContentDeployerGit's, which chose the deployer's git; no other place is tried."""
    environment = os.environ if environment is None else environment
    looked: list[str] = []
    found = _git_on_path(_variable(environment, "PATH"))
    looked.append("PATH")
    if found:
        return found, looked
    candidates: list[str] = []
    named = _variable(environment, GIT_VARIABLE).strip().strip('"')
    looked.append(f"{GIT_VARIABLE} ({named or 'not set'})")
    if named:
        candidates.append(named)
    for root in runtime_roots(environment):
        recorded = recorded_git(root)
        if recorded:
            looked.append(f"the git of {root / 'deploy.json'} ({recorded})")
            candidates.append(recorded)
    profiles = profile_folders() if profiles is None else profiles
    apps: list[Path] = []
    for app in (app_root, code_root, main_repository(code_root)):
        if app is not None and app not in apps:
            apps.append(app)
    for app in apps:
        candidate = profile_git(app, profiles)
        if candidate and candidate not in candidates:
            looked.append(f"MinGit in the profile that holds {app} ({candidate})")
            candidates.append(candidate)
    if len(looked) == 2:
        looked.append("no deploy.json of a runtime folder could be read, and no user profile holds the application")
    for candidate in candidates:
        if os.path.isfile(candidate):
            return candidate, looked
    return None, looked


def git_environment(environment: dict[str, str], git: str | None) -> dict[str, str]:
    """`environment` with the folder of `git` on PATH when PATH has no git: last, so it stands in front of nothing
    (the runtime's ffmpeg and FriBiDi come first on PATH)."""
    env = dict(environment)
    if git and not _git_on_path(_variable(env, "PATH")):
        name = next((key for key in env if key.upper() == "PATH"), "PATH")
        env[name] = os.pathsep.join(p for p in (env.get(name, ""), os.path.dirname(os.path.abspath(git))) if p)
    return env


def trust(tree: Path) -> list[str]:
    """git's arguments that trust exactly `tree`, as the deployer's own git calls on this repository do
    (Invoke-ContentGit: -c safe.directory=<path with forward slashes>): the tree may belong to another account
    (git's ownership check), and the check runs its code anyway. On the command line only, for this one call."""
    return ["-c", "safe.directory=" + Path(tree).as_posix()]


def git_problems(code_root: Path, app_root: Path, environment=None) -> tuple[list[str], str]:
    """(problems, note). The note is "git <version> at <path>". A problem is one plain line: no git found (with
    every place looked at), a git that does not run, or one that cannot read this checkout as this account (the
    pinned tests ask it for the tracked files: tests/tracked_writes.py). The checkout is tried only where there is
    one (a tree without .git has no tracked files to ask for)."""
    environment = dict(os.environ if environment is None else environment)
    git, looked = find_git(code_root, app_root, environment)
    if not git:
        return [f"git not found, and the pinned tests cannot run without it (tests/tracked_writes.py). Looked at: "
                f"{'; '.join(looked)}. Put the folder of git.exe on this account's PATH or name git.exe in "
                f"{GIT_VARIABLE} (docs/deployment.md, \"The release check\")"], ""
    env = git_environment(environment, git)
    try:
        version = subprocess.run([git, "--version"], capture_output=True, text=True, encoding="utf-8",
                                 errors="replace", env=env, timeout=60, check=False)
    except (OSError, subprocess.SubprocessError) as e:
        return [f"git at {git} does not run as this account ({type(e).__name__})"], ""
    if version.returncode != 0:
        return [f"git at {git} does not run as this account (exit {version.returncode})"], ""
    number = version.stdout.strip().removeprefix("git version").strip() or "of an unknown version"
    note = f"git {number} at {git}"
    if not (code_root / ".git").exists():
        return [], note
    try:
        listed = subprocess.run([git, *trust(code_root), "-C", str(code_root), "ls-files", "-z", "--",
                                 "scripts/release_check.py"], capture_output=True, text=True, encoding="utf-8",
                                errors="replace", env=env, timeout=120, check=False)
    except (OSError, subprocess.SubprocessError) as e:
        return [f"{note} did not answer about this checkout ({type(e).__name__})"], note
    if listed.returncode != 0 or not listed.stdout.strip("\0\n "):
        said = (listed.stderr.strip().splitlines() or ["no file listed"])[0][:300]
        return [f"{note} cannot read this checkout as this account (git ls-files: exit {listed.returncode}: {said}); "
                "the pinned tests' tracked-tree guard needs it (tests/tracked_writes.py)"], note
    return [], note + ", which reads this checkout"


# --- pinned tests (b)(c) ------------------------------------------------------------------------------------------

def pinned_tests(path: Path = PINNED) -> list[str]:
    entries = []
    for line in path.read_text(encoding="utf-8").splitlines():
        line = line.split("#", 1)[0].strip()
        if line:
            entries.append(line)
    return entries


def pinned_problems(code_root: Path, entries: list[str]) -> list[str]:
    problems = [f"{e} is not a test file of this release" for e in entries
                if not (code_root / e.split("::", 1)[0]).is_file() or not e.startswith("tests/")]
    if not entries:
        problems.append("the pinned list is empty")
    return problems


def tests_command(entries: list[str], basetemp: Path, show_skips: bool = False) -> list[str]:
    """show_skips: every skipped test is listed with its reason (the window without git: the skips are named)."""
    return [sys.executable, "-m", "pytest", "-q", "-p", "no:cacheprovider", "--basetemp", str(basetemp),
            *(["-rs"] if show_skips else []), *entries]


# --- the check ----------------------------------------------------------------------------------------------------

def run_bounded(command: list[str], cwd: Path, env: dict[str, str], deadline: float,
                drain_seconds: float = 30.0) -> tuple[int | None, str]:
    """(exit code, output) of `command`; (None, output so far) when it outlives `deadline` (time.monotonic()), and
    then its whole process tree is stopped (a test's children included). The output is read for at most
    drain_seconds after that: a detached grandchild that still holds the pipe cannot hold the check past its limit."""
    process = subprocess.Popen(command, cwd=cwd, env=env, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                               text=True, encoding="utf-8", errors="replace", start_new_session=os.name != "nt")
    try:
        output, _ = process.communicate(timeout=max(1.0, deadline - time.monotonic()))
        return process.returncode, output
    except subprocess.TimeoutExpired:
        if os.name == "nt":
            subprocess.run(["taskkill", "/PID", str(process.pid), "/T", "/F"], capture_output=True, check=False)
        else:
            try:
                os.killpg(process.pid, 9)
            except OSError:
                pass
        process.kill()
        try:
            output, _ = process.communicate(timeout=drain_seconds)
        except subprocess.TimeoutExpired:
            output = "(the output could not be read: a process the step started still holds it)"
        return None, output or ""


def _child_environment(environment=None) -> dict[str, str]:
    # The pipeline account cannot write the code tree; the steps' output is read back as UTF-8.
    return dict(os.environ if environment is None else environment, PYTHONDONTWRITEBYTECODE="1",
                PYTHONIOENCODING="utf-8")


def tests_environment(environment=None) -> dict[str, str]:
    """The tests step's environment: this process's, without what the production launcher sets for the daemon
    (TESTS_STEP_DROPS and any RELIC_DEPLOY* path). The settings and imports steps keep production's."""
    env = _child_environment(environment)
    for name in list(env):
        if name.upper() in TESTS_STEP_DROPS or name.upper().startswith("RELIC_DEPLOY"):
            del env[name]
    return env


def run_tests_step(entries: list[str], code_root: Path, scratch: Path, deadline: float,
                   environment=None, app_root: Path | None = None, window: bool = False) -> tuple[int | None, str]:
    """The pinned tests, one serial pytest process in the tree, with tests_environment() and the git the native
    step reported reachable by name (find_git reads the launcher's variables, so before they are dropped). The
    tests' git calls trust this tree by name (TREE_VARIABLE). window: the install window, where alone an account
    with no git that reads the checkout runs the tests without it (WITHOUT_GIT_VARIABLE; the native step said so);
    everywhere else, and in the window with a usable git, nothing is skipped."""
    environment = dict(os.environ if environment is None else environment)
    app_root = code_root if app_root is None else app_root
    git, _ = find_git(code_root, app_root, environment)
    without_git = window and bool(git_problems(code_root, app_root, environment)[0])
    env = tests_environment(environment)
    if without_git:
        env[WITHOUT_GIT_VARIABLE] = Path(code_root).as_posix()   # and a git that cannot be used is not put on PATH
    else:
        env = git_environment(env, git)
    env[TREE_VARIABLE] = Path(code_root).as_posix()
    return run_bounded(tests_command(entries, scratch / "pytest", show_skips=without_git), code_root, env, deadline)


def safe_output() -> None:
    """What this process prints can always be written: a character its output's encoding lacks is written escaped
    (backslashreplace), never raised. Production's redirected stdout is cp1252 with strict errors (this script does
    not import src.config, which is what switches the application's processes to UTF-8), and the check echoes its
    steps' output: a path, an operating-system message in a skip reason, or the U+FFFD of a line decoded with
    errors="replace" would otherwise end a passing check with a UnicodeEncodeError, exit 1, and refuse the tag."""
    for stream in (sys.stdout, sys.stderr):
        reconfigure = getattr(stream, "reconfigure", None)   # a stream that cannot be reconfigured is left as it is
        if reconfigure is not None:
            try:
                reconfigure(errors="backslashreplace")
            except (ValueError, OSError):
                pass


def main(argv: list[str] | None = None) -> int:
    safe_output()
    parser = argparse.ArgumentParser(description="The release check production runs instead of the whole suite.")
    parser.add_argument("--beside-production", action="store_true",
                        help="the deployer's check in a worktree beside production: no settings, no models")
    parser.add_argument("--app-root", type=Path, default=CODE_ROOT,
                        help="the application root whose settings and model are checked (default: this tree)")
    parser.add_argument("--min-free-gb", type=float, default=MIN_FREE_GB)
    parser.add_argument("--time-limit-minutes", type=float, default=TIME_LIMIT_MINUTES)
    parser.add_argument("--stage", choices=STAGES, help=argparse.SUPPRESS)   # one step, in a child process
    parser.add_argument("--code-root", type=Path, default=CODE_ROOT, help=argparse.SUPPRESS)
    args = parser.parse_args(argv)
    app_root = args.app_root.resolve()
    code_root = args.code_root.resolve()

    if args.stage:
        # Before src is imported: the application root and environment production's launcher gives it.
        os.environ["RELIC_APP_ROOT"] = str(app_root)
        if not args.beside_production:
            os.environ["RELIC_ENVIRONMENT"] = "production"   # as src/service_runtime.py configure() sets it
        sys.path.insert(0, str(code_root))
        if args.stage == "settings":
            return stage_settings(app_root)
        if args.stage == "imports":
            return stage_imports(code_root)
        if args.stage == "native":
            return stage_native(code_root, app_root, args.beside_production)
        raise SystemExit("the tests step runs from the check itself")

    started = time.monotonic()
    deadline = started + args.time_limit_minutes * 60
    mode = "beside production" if args.beside_production else "in the install window"
    print(f"Release check ({mode}) of {code_root}, at most {args.time_limit_minutes:g} minutes", flush=True)

    def finish(passed: bool, why: str = "", finished: bool = True) -> int:
        took = time.monotonic() - started
        verdict = "passed" if passed else "FAILED" if finished else "DID NOT FINISH"
        print(f"Release check {verdict} in {took:.0f} s" + (f": {why}" if why else ""), flush=True)
        return 0 if passed else EXIT_FAILED if finished else EXIT_NOT_FINISHED

    problems, notes = disk_problems([app_root, Path(tempfile.gettempdir())], args.min_free_gb)
    for note in notes:
        print(f"disk: {note}", flush=True)
    if problems:
        for p in problems:
            print(f"FAIL disk: {p}", flush=True)
        return finish(False, "refused to start: too little free disk", finished=False)
    for line in pins_report(code_root):
        print(line, flush=True)

    entries = pinned_tests(code_root / "scripts" / "release_check_tests.txt")
    problems = pinned_problems(code_root, entries)
    if problems:
        for p in problems:
            print(f"FAIL tests: {p}", flush=True)
        return finish(False, "the pinned test list names what this release does not have")

    stages = [s for s in STAGES if not (args.beside_production and s == "settings")]
    scratch = Path(tempfile.mkdtemp(prefix="relic-release-check-"))
    try:
        for stage in stages:
            step_started = time.monotonic()
            if stage == "tests":
                code, output = run_tests_step(entries, code_root, scratch, deadline, app_root=app_root,
                                              window=not args.beside_production)
            else:
                command = [sys.executable, str(Path(__file__).resolve()), "--stage", stage, "--app-root", str(app_root),
                           "--code-root", str(code_root)] + (["--beside-production"] if args.beside_production else [])
                code, output = run_bounded(command, code_root, _child_environment(), deadline)
            print(output.rstrip(), flush=True)
            took = time.monotonic() - step_started
            if code is None:
                return finish(False, f"the {stage} step was stopped at the {args.time_limit_minutes:g}-minute limit",
                              finished=False)
            if stage == "native" and code == EXIT_NOT_FINISHED and any(
                    line.startswith(NATIVE_STOPPED_FOR_GIT) for line in output.splitlines()):
                return finish(False, "the native step found no git it can use here, and the pinned tests need one "
                                     f"(its line above says where it looked; {took:.0f} s)", finished=False)
            if code != 0:
                return finish(False, f"the {stage} step failed (exit {code}, {took:.0f} s)")
            print(f"-- {stage}: passed in {took:.0f} s", flush=True)
    finally:
        shutil.rmtree(scratch, ignore_errors=True)
    return finish(True)


if __name__ == "__main__":
    sys.exit(main())
