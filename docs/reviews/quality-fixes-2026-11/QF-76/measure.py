"""QF-76 acceptance metric: a signed release installs a hashed dependency set. Usage: python measure.py <repo root>.
Prints JSON; writes measurements.json next to this script only when run on this tree's own root.

Read-only and offline (no pip, no network): it reads the tree given, so the same script measures the base and the fix.
1. requirements.lock: present, entries, entries without a sha256 hash, scripts/check_lock.py's disagreements.
2. The automatic deployer's pip arguments (deployment/windows/lib/ContentReleaseDeployer.ps1): --require-hashes,
   --no-deps, --only-binary=:all:, the file installed; whether a new release without the lock is refused.
3. The elevated procedure (Update-ContentReleaseTree.ps1): the PyPI fallback after an incomplete offline install.
4. CI: a step that regenerates the lock from uv.lock and fails on a difference.
"""
import json
import re
import subprocess
import sys
from pathlib import Path


def measure(root: Path) -> dict:
    out: dict = {}
    lock = root / "requirements.lock"
    out["lock_present"] = lock.is_file()
    if lock.is_file():
        text = re.sub(r"\\\n", " ", lock.read_text("utf-8"))
        rows = [r for r in text.splitlines() if r.strip() and not r.lstrip().startswith("#")]
        out["lock_entries"] = len(rows)
        out["lock_entries_without_hash"] = sum("--hash=sha256:" not in r for r in rows)
    check = subprocess.run([sys.executable, "-I", str(root / "scripts" / "check_lock.py"), str(root)],
                           capture_output=True, text=True, cwd=root, timeout=120)
    out["check_lock_exit"] = check.returncode
    out["check_lock_last_line"] = check.stdout.strip().splitlines()[-1] if check.stdout.strip() else ""

    lib = (root / "deployment/windows/lib/ContentReleaseDeployer.ps1").read_text("utf-8")
    if "function Get-ContentRequirementsInstall" in lib:
        body = lib[lib.index("function Get-ContentRequirementsInstall"):lib.index("function Update-ContentTree")]
        new_release = body[body.index("if (Test-Path"):body.index("if ($RequireHashedLock)")]
    else:
        body = lib[lib.index("function Update-ContentTree"):lib.index("function Read-ContentJson")]
        new_release = body[body.index("'pip', 'install'"):]
        new_release = new_release[:new_release.index("\n")]
    out["deployer_pip"] = {flag: f"'{flag}'" in new_release
                           for flag in ("--require-hashes", "--no-deps", "--only-binary=:all:")}
    out["deployer_installs"] = "requirements.lock" if "'requirements.lock'" in new_release else "requirements.txt"
    deployer = (root / "deployment/windows/Invoke-ContentReleaseDeployer.ps1").read_text("utf-8")
    out["deployer_refuses_release_without_lock"] = ("-Python $python -RequireHashedLock" in deployer
                                                    and "unhashed dependency install is refused" in body)
    manual = (root / "deployment/windows/Update-ContentReleaseTree.ps1").read_text("utf-8")
    forward = manual[manual.index("param("):manual.index("} catch {")]
    out["elevated_pypi_fallback"] = "installing from PyPI" in manual
    out["elevated_require_hashes_offline"] = ("--require-hashes" in forward and "--no-index" in forward
                                              and "-r requirements.lock" in forward)
    workflow = (root / ".github/workflows/tests.yml").read_text("utf-8")
    out["ci_lock_export_diff"] = ("uv export --locked --no-default-groups" in workflow
                                  and "diff -u requirements.lock" in workflow)
    out["acceptance"] = bool(out["lock_present"] and not out.get("lock_entries_without_hash")
                             and out["check_lock_exit"] == 0 and all(out["deployer_pip"].values())
                             and out["deployer_installs"] == "requirements.lock"
                             and out["deployer_refuses_release_without_lock"]
                             and not out["elevated_pypi_fallback"] and out["elevated_require_hashes_offline"]
                             and out["ci_lock_export_diff"])
    return out


if __name__ == "__main__":
    root = Path(sys.argv[1] if len(sys.argv) > 1 else ".").resolve()
    result = measure(root)
    print(json.dumps(result, indent=2))
    here = Path(__file__).resolve().parent
    if here.parents[3] == root:
        (here / "measurements.json").write_bytes((json.dumps(result, indent=2) + "\n").encode())
