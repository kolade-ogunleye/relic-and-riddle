"""QF-76: a signed release installs a hashed dependency set. requirements.lock is uv's hashed export of uv.lock (CI
regenerates it and fails on a difference; scripts/check_lock.py checks it offline), the automatic deployer installs
it with --require-hashes --no-deps --only-binary=:all:, and the elevated procedure installs it offline from the
staged wheels with no PyPI fallback. The Pester suite (deployment/windows/tests) runs the deployer's install; these
checks keep the wiring in CI, which has no Windows job yet (QF-75)."""
import re
import shutil
import tomllib
from pathlib import Path

from packaging.utils import canonicalize_name

from scripts import check_lock

ROOT = Path(__file__).resolve().parent.parent
WINDOWS = ROOT / "deployment" / "windows"
WORKFLOW = ROOT / ".github" / "workflows" / "tests.yml"
EXPORT = "uv export --locked --no-default-groups --no-emit-project --no-header --format requirements-txt"


def _problems(root):
    from scripts import check_lock
    return check_lock.lock_problems(root)


def _copy(tmp_path) -> Path:
    for name in ("requirements.txt", "requirements.lock", "pyproject.toml", "uv.lock"):
        shutil.copy(ROOT / name, tmp_path / name)
    return tmp_path


def test_the_committed_lock_agrees_with_uv_lock_and_requirements():
    assert _problems(ROOT) == []


def test_every_requirement_is_hashed_and_the_lock_holds_the_whole_set():
    from scripts import check_lock
    entries, problems = check_lock.hashed_lock(ROOT / "requirements.lock")
    assert problems == []
    assert len(entries) > 60                      # the transitive closure, not only the 29 direct pins (--no-deps)
    assert all(hashes for hashes in entries.values())
    pins = dict(entries.keys())                                  # no split resolution today: one per name
    assert pins["pillow"] == "13.0.0" and "ruff" not in pins      # production set: no dev group


def test_a_missing_lock_is_refused(tmp_path):
    root = _copy(tmp_path)
    (root / "requirements.lock").unlink()
    assert any("requirements.lock is missing" in p for p in _problems(root))


def test_a_pin_the_lock_does_not_hold_is_a_disagreement(tmp_path):
    root = _copy(tmp_path)
    req = root / "requirements.txt"
    req.write_text(req.read_text("utf-8").replace("scipy==1.17.1", "scipy==1.17.0"), "utf-8")
    assert any("requirements.txt pins scipy==1.17.0, requirements.lock has 1.17.1" in p for p in _problems(root))


def test_an_unhashed_entry_is_a_disagreement(tmp_path):
    root = _copy(tmp_path)
    lock = root / "requirements.lock"
    lock.write_text(lock.read_text("utf-8") + "evil-package==1.0\n", "utf-8")
    problems = _problems(root)
    assert any("evil-package==1.0 has no sha256 hash" in p for p in problems)
    assert any("evil-package==1.0, uv.lock does not lock it" in p for p in problems)


def test_a_hash_uv_lock_does_not_hold_is_a_disagreement(tmp_path):
    root = _copy(tmp_path)
    lock = root / "requirements.lock"
    text = lock.read_text("utf-8")
    first = re.search(r"--hash=sha256:[0-9a-f]{64}", text[text.index("\npillow==13.0.0"):]).group(0)
    lock.write_text(text.replace(first, "--hash=sha256:" + "0" * 64, 1), "utf-8")
    assert any("pillow==13.0.0 lists a hash uv.lock does not hold" in p for p in _problems(root))


def _drop_entry(text: str, name: str) -> str:
    """requirements.lock without the entry for ``name`` (its pin line and its hash continuation lines)."""
    out, skipping = [], False
    for line in text.splitlines(keepends=True):
        if not line.startswith((" ", "\t")):
            skipping = line.lower().startswith(name + "==")
        if not skipping:
            out.append(line)
    return "".join(out)


def test_a_lock_entry_removed_is_a_disagreement(tmp_path):
    """Review O2: a transitive package dropped from requirements.lock (pip --no-deps would install without it)."""
    for name in ("requirements.txt", "pyproject.toml", "uv.lock"):
        (tmp_path / name).write_bytes((ROOT / name).read_bytes())
    original = (ROOT / "requirements.lock").read_text("utf-8")
    trimmed = _drop_entry(original, "aiosignal")
    assert trimmed != original and "aiosignal==" not in trimmed
    (tmp_path / "requirements.lock").write_text(trimmed, encoding="utf-8", newline="\n")
    problems = check_lock.lock_problems(tmp_path)
    assert any("aiosignal" in p and "does not hold it" in p for p in problems), problems
    assert check_lock.main(["check_lock.py", str(tmp_path)]) == 1


def test_a_lock_entry_production_does_not_need_is_a_disagreement(tmp_path):
    for name in ("requirements.txt", "pyproject.toml", "uv.lock"):
        (tmp_path / name).write_bytes((ROOT / name).read_bytes())
    lock = tomllib.loads((ROOT / "uv.lock").read_text("utf-8"))
    needed = check_lock.production_closure(lock)
    extra = next(p for p in lock["package"] if (canonicalize_name(p["name"]), p["version"]) not in needed
                 and "virtual" not in p.get("source", {}))
    hashes = " ".join(f"--hash={a['hash']}" for a in extra.get("wheels", [])[:1])
    (tmp_path / "requirements.lock").write_text((ROOT / "requirements.lock").read_text("utf-8")
                                                + f"{extra['name']}=={extra['version']} {hashes}\n", encoding="utf-8", newline="\n")
    problems = check_lock.lock_problems(tmp_path)
    assert any(canonicalize_name(extra["name"]) in p and "do not reach" in p for p in problems), problems


def test_the_production_closure_is_exactly_the_committed_lock():
    lock = tomllib.loads((ROOT / "uv.lock").read_text("utf-8"))
    entries, _ = check_lock.hashed_lock(ROOT / "requirements.lock")
    assert set(entries) == check_lock.production_closure(lock)


def test_ci_fails_when_the_lock_differs_from_its_export():
    text = WORKFLOW.read_text("utf-8")
    step = next(s for s in re.split(r"\n      - ", text) if EXPORT in s)
    assert "if: matrix.shard == 1" in step
    assert 'diff -u requirements.lock "$RUNNER_TEMP/requirements.lock"' in step
    assert "python scripts/check_lock.py" in text


def _install_args() -> str:
    lib = (WINDOWS / "lib" / "ContentReleaseDeployer.ps1").read_text("utf-8")
    body = lib[lib.index("function Get-ContentRequirementsInstall"):lib.index("function Update-ContentTree")]
    return body


def test_the_deployer_installs_the_lock_with_hashes_and_no_resolution():
    body = _install_args()
    hashed = body[body.index("if (Test-Path"):body.index("if ($RequireHashedLock)")]
    for arg in ("'--require-hashes'", "'--no-deps'", "'--only-binary=:all:'", "'-r', 'requirements.lock'"):
        assert arg in hashed, arg
    assert "requirements.txt" not in hashed
    assert "unhashed dependency install is refused" in body


def test_a_new_release_requires_the_lock_and_a_lock_change_is_installed():
    deployer = (WINDOWS / "Invoke-ContentReleaseDeployer.ps1").read_text("utf-8")
    # only a forward release must carry the lock; a signed tag on an earlier commit is the documented rollback (O1)
    assert "$forward = -not (Test-ContentEarlierRelease -Git $git -App $app -Target $target)" in deployer
    assert "Update-ContentTree -Git $git -App $app -Target $target -Python $python -RequireHashedLock:$forward" in deployer
    # the restore keeps its call (AGENTS.md: the rollback is not weakened or changed)
    assert "Update-ContentTree -Git $git -App $app -Target $State.previous -Python $python)" in deployer
    assert "'requirements.txt', 'requirements.lock')).ExitCode" in deployer
    lib = (WINDOWS / "lib" / "ContentReleaseDeployer.ps1").read_text("utf-8")
    assert "'--', 'requirements.txt', 'requirements.lock')" in lib


def test_the_elevated_procedure_has_no_pypi_fallback():
    text = (WINDOWS / "Update-ContentReleaseTree.ps1").read_text("utf-8")
    body = text[text.index("param("):text.index("} catch {")]
    # a forward release, or a rollback to one that has the lock: hashed, offline, no PyPI
    locked = body[body.index("if (Test-Path -LiteralPath (Join-Path $App 'requirements.lock'))"):body.index("} elseif ($Rollback -and $earlier)")]
    assert "--require-hashes --no-deps --only-binary=:all:" in locked and "--no-index --find-links" in locked
    assert "-r requirements.lock" in locked
    assert "PyPI" not in locked.replace("no PyPI fallback", "")
    assert "-r requirements.txt" not in locked
    # a release from before the lock installs as it shipped, only on -Rollback to an earlier commit (O1)
    rollback = body[body.index("} elseif ($Rollback -and $earlier)"):body.index("} else {", body.index("} elseif ($Rollback -and $earlier)"))]
    assert "-r requirements.txt" in rollback and "installing from PyPI" in rollback
    assert text.count("installing from PyPI") == 1
    assert "git merge-base --is-ancestor $target $previous" in body
    assert "if ($Rollback -and -not $earlier) { throw" in body
    assert "unhashed dependency install is refused" in body


def test_a_rollback_to_a_release_before_the_lock_is_documented():
    doc = (WINDOWS.parents[1] / "docs" / "deployment.md").read_text("utf-8")
    assert "`Update-ContentReleaseTree.ps1 -Commit <earlier tag> -Rollback`" in doc
    assert "a forward release without that lock is refused" in doc
