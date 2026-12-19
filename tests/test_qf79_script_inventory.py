"""QF-79: every script is classified in scripts/README.md, and the scripts the launcher, the release deployer and the
promotion procedure run stay at the paths their consumers name (docs/reviews/project-quality-review-2026-11-05.md,
QF-79). The archived one-offs were deleted on 2026-12-01 (dead-code audit, B8); git history keeps them."""
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
SCRIPTS = ROOT / "scripts"
README = SCRIPTS / "README.md"
CLASSES = {"live", "operator", "data", "validation", "eval", "one-off"}
ROW = re.compile(r"^\| `([^`]+)` \| ([a-z-]+) \|")


def script_files():
    return sorted(p.relative_to(SCRIPTS).as_posix() for p in SCRIPTS.rglob("*")
                  if p.is_file() and p.suffix in {".py", ".ps1"} and "__pycache__" not in p.parts)


def inventory():
    assert README.exists(), "scripts/README.md is missing"
    rows = {}
    for line in README.read_text(encoding="utf-8").splitlines():
        m = ROW.match(line)
        if m:
            assert m.group(1) not in rows, f"listed twice: {m.group(1)}"
            rows[m.group(1)] = m.group(2)
    return rows


def test_every_script_is_listed_with_a_class():
    rows = inventory()
    missing = [f for f in script_files() if f not in rows]
    assert not missing, f"scripts without a row in scripts/README.md: {missing}"


def test_every_row_names_an_existing_script_and_a_defined_class():
    rows = inventory()
    assert not [f for f in rows if not (SCRIPTS / f).is_file()], "rows for scripts that do not exist"
    assert {f: c for f, c in rows.items() if c not in CLASSES} == {}


def test_live_scripts_stay_at_the_paths_their_consumers_use():
    rows = inventory()
    live = {f for f, c in rows.items() if c == "live"}
    for consumer, name in (("deployment/windows/Invoke-ContentReleaseDeployer.ps1", "release_gate.py"),
                           ("deployment/windows/Promote-ContentRelease.ps1", "runtime_probe.py"),
                           ("deployment/windows/Update-ContentReleaseTree.ps1", "release_check.py"),
                           ("deployment/windows/lib/ContentReleaseDeployer.ps1", "release_check.py"),
                           ("deployment/windows/runtime/lib/ContentReleaseHold.ps1", "release_check.py"),
                           ("main.py", "eval_prompts.py"), ("src/control.py", "fetch_music.py"),
                           ("src/telegram_images.py", "fetch_commons_images.py"),
                           (".github/workflows/tests.yml", "check_lock.py")):
        assert Path(name).stem in (ROOT / consumer).read_text(encoding="utf-8"), consumer
        assert name in live and (SCRIPTS / name).is_file(), name
    for name in ("service_runtime.py", "release_gate.py", "release_check.py", "runtime_probe.py",
                 "windows_runtime.ps1"):
        assert name in live and (SCRIPTS / name).is_file(), name
