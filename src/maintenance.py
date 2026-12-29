"""
src/maintenance.py
==================
Dependency maintenance: finds outdated and vulnerable pinned packages, and applies
approved updates safely.

  check()  -> UpdatePlan: for each package pinned in requirements.txt
                safe      newer minor/patch release available (same major version)
                security  known vulnerability (pip-audit: PyPA/OSV advisories)
                major     newer major version: listed for manual review, never auto-applied
  apply()  -> on a git branch: bump the safe and security pins (requirements.txt and
              pyproject.toml), lock them again with uv (uv.lock, and its hashed export
              requirements.lock), install that lock with --require-hashes, run the test
              suite, and fast-forward main only if everything passes. Otherwise the branch
              is deleted and the previous lock is installed again. Development only, and
              only where the installation says so (RELIC_ENVIRONMENT=development in its
              environment): anywhere else it raises before touching git or pip. In
              production, moving the checkout off its signed release tag pauses the release
              deployer; there, updates arrive as a pull request and a signed release tag.

Every install here is the hashed one production makes (pip --require-hashes --no-deps -r
requirements.lock): each file is checked against the sha256 the lock names, and nothing the lock
does not name is fetched. requirements.txt has the direct pins only, without hashes, so an
install from it would take whatever an index answers for every indirect package.
"""

import json
import logging
import re
import shutil
import subprocess
import sys
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Dict, List, Optional

from . import config
from .config import BASE_DIR

log = logging.getLogger(__name__)

REQUIREMENTS = BASE_DIR / "requirements.txt"
PYPROJECT = BASE_DIR / "pyproject.toml"        # the same pins, as uv reads them
UV_LOCK = BASE_DIR / "uv.lock"
LOCK = BASE_DIR / "requirements.lock"          # uv's hashed export of uv.lock: what is installed
# The four files an update changes, and all that its commit holds
PIN_FILES = (REQUIREMENTS, PYPROJECT, UV_LOCK, LOCK)
# As CI makes it (.github/workflows/tests.yml) and scripts/check_lock.py describes it
EXPORT = ["export", "--locked", "--no-default-groups", "--no-emit-project", "--no-header", "--format",
          "requirements-txt", "-o", str(LOCK)]
# As production installs it (deployment/windows/lib/ContentReleaseDeployer.ps1)
HASHED_INSTALL = ["-m", "pip", "install", "-q", "--disable-pip-version-check", "--require-hashes", "--no-deps",
                  "--only-binary=:all:", "-r", str(LOCK)]
_PIN = re.compile(r"^([A-Za-z0-9_.\-]+)==([^\s#;]+)")  # name==version, optionally followed by "; marker"


@dataclass
class Update:
    name: str
    current: str
    target: str
    reason: str          # "safe" | "security" | "major"
    advisories: List[str] = field(default_factory=list)


@dataclass
class UpdatePlan:
    updates: List[Update]

    @property
    def applicable(self) -> List[Update]:
        return [u for u in self.updates if u.reason in ("safe", "security")]

    @property
    def manual(self) -> List[Update]:
        return [u for u in self.updates if u.reason == "major"]


def _major(version: str) -> str:
    """Compatibility line: '2' for 2.x; '0.13' for 0.13.x (0.x minor bumps may break APIs)."""
    parts = version.split(".")
    return ".".join(parts[:2]) if parts[0] == "0" else parts[0]


def _norm(name: str) -> str:
    return re.sub(r"[-_.]+", "-", name).lower()


def read_pins(path: Path = REQUIREMENTS) -> Dict[str, str]:
    pins = {}
    for line in path.read_text(encoding="utf-8").splitlines():
        m = _PIN.match(line.strip())
        if m:
            pins[_norm(m.group(1))] = m.group(2)
    return pins


def _run(args: List[str], timeout: int = 900) -> subprocess.CompletedProcess:
    return subprocess.run(args, cwd=str(BASE_DIR), capture_output=True, text=True, timeout=timeout,
                          encoding="utf-8", errors="replace")


PRODUCTION_REFUSAL = ("Updates are not applied in production: they arrive as a pull request and a signed "
                      "release tag, which the release deployer installs.")
UNSAID_REFUSAL = ("Updates are applied in development only, and this installation does not say that it is one. "
                  "Set RELIC_ENVIRONMENT=development in the development .env and restart; in production they "
                  "arrive as a pull request and a signed release tag.")
NO_UV = ("Updates need uv to lock the new versions with their hashes, and uv is not installed here. Nothing was "
         "changed.")


def _environment() -> str:
    return str(getattr(config, "RELIC_ENVIRONMENT", "") or "").strip().lower()


def apply_allowed() -> bool:
    """True only where the installation itself says that it is development. Production's launcher sets
    RELIC_ENVIRONMENT (src/service_runtime.py), and src/config.py reads an unset one as "development": a production
    process started any other way would so have counted as development. A setting that was not made is no
    statement, so it is refused like production: apply() raises and no Apply button is offered (check() stays a
    report)."""
    return _environment() == "development" and bool(getattr(config, "RELIC_ENVIRONMENT_SET", False))


def refusal() -> str:
    """Why nothing is applied here, in the words for this installation."""
    return PRODUCTION_REFUSAL if _environment() == "production" else UNSAID_REFUSAL


def apply_buttons(plan: "UpdatePlan") -> "list[dict] | None":
    """The weekly report's button row: Apply updates when there is something to apply, outside production."""
    if plan.applicable and apply_allowed():
        return [{"text": "🧰 Apply updates", "callback_data": "upd:apply"}]
    return None


def retry_buttons() -> "list[dict] | None":
    """An update refused while a review decision was acted on: Apply updates again, outside production only."""
    return [{"text": "🧰 Apply updates", "callback_data": "upd:apply"}] if apply_allowed() else None


def _latest_versions() -> Dict[str, str]:
    res = _run([sys.executable, "-m", "pip", "list", "--outdated", "--format=json"], timeout=300)
    if res.returncode != 0:
        raise RuntimeError(f"pip list failed: {res.stderr[-300:]}")
    return {_norm(p["name"]): p["latest_version"] for p in json.loads(res.stdout or "[]")}


def _vulnerabilities() -> Dict[str, dict]:
    """name -> {"ids": [...], "fix": lowest fix version} for vulnerable pinned packages."""
    res = _run([sys.executable, "-m", "pip_audit", "-r", str(REQUIREMENTS), "--format", "json",
                "--progress-spinner", "off"], timeout=600)
    if not res.stdout.strip():
        raise RuntimeError(f"pip-audit failed: {res.stderr[-300:]}")
    data = json.loads(res.stdout)
    deps = data["dependencies"] if isinstance(data, dict) else data
    out = {}
    for d in deps:
        vulns = d.get("vulns") or []
        if not vulns:
            continue
        fixes = sorted({v for x in vulns for v in (x.get("fix_versions") or [])}, key=_version_key)
        out[_norm(d["name"])] = {"ids": sorted({x["id"] for x in vulns}), "fix": fixes[-1] if fixes else None}
    return out


def _version_key(v: str):
    return [int(p) if p.isdigit() else p for p in re.split(r"[.\-+]", v)]


def build_plan(pins: Dict[str, str], latest: Dict[str, str], vulns: Dict[str, dict]) -> UpdatePlan:
    updates = []
    for name, current in sorted(pins.items()):
        vuln = vulns.get(name)
        newest = latest.get(name)
        if vuln:
            fix = vuln["fix"]
            if fix and _major(fix) == _major(current):
                # Prefer the newest release in the same major line when it also includes the fix.
                target = newest if newest and _major(newest) == _major(current) else fix
                updates.append(Update(name, current, target, "security", vuln["ids"]))
            else:
                updates.append(Update(name, current, fix or (newest or "?"), "major", vuln["ids"]))
        elif newest and newest != current:
            reason = "safe" if _major(newest) == _major(current) else "major"
            updates.append(Update(name, current, newest, reason))
    return UpdatePlan(updates)


def check() -> UpdatePlan:
    return build_plan(read_pins(), _latest_versions(), _vulnerabilities())


def report_text(plan: UpdatePlan) -> str:
    import html
    if not plan.updates:
        return "🧰 <b>Weekly update check</b>: all pinned packages are current, no known vulnerabilities."
    lines = ["🧰 <b>Weekly update check</b>"]
    for u in plan.updates:
        icon = {"security": "🔴", "safe": "🟢", "major": "🟡"}[u.reason]
        extra = f" — {len(u.advisories)} advisor{'y' if len(u.advisories) == 1 else 'ies'}" if u.advisories else ""
        lines.append(f"{icon} {html.escape(u.name)} {html.escape(u.current)} → {html.escape(u.target)} ({u.reason}){extra}")
    if plan.applicable and not apply_allowed():
        lines.append("🔴/🟢 arrive as a pull request and a signed release tag; nothing is applied here.")
    elif plan.applicable:
        lines.append("Approve to apply 🔴/🟢 on a branch; it merges only if all tests pass.")
    if plan.manual:
        lines.append("🟡 major versions are left for manual review.")
    return "\n".join(lines)


_PROJECT_PIN = re.compile(r"""^(\s*["'])([A-Za-z0-9_.\-]+)==([^\s;"']+)""")


def _write_project_pins(updates: list[Update], path: Path = PYPROJECT) -> None:
    """The same versions in pyproject.toml's dependencies, which is what uv locks. Only that list is touched: a
    tool of the dev group may carry the name of nothing in requirements.txt, and is not this module's to move."""
    targets = {u.name: u.target for u in updates}
    out, inside = [], False
    for line in path.read_text(encoding="utf-8").splitlines():
        if inside and line.strip().startswith("]"):
            inside = False
        m = _PROJECT_PIN.match(line) if inside else None
        if m and _norm(m.group(2)) in targets:
            line = line[:m.start(3)] + targets[_norm(m.group(2))] + line[m.end(3):]
        if re.match(r"^dependencies\s*=\s*\[\s*$", line):
            inside = True
        out.append(line)
    path.write_bytes(("\n".join(out) + "\n").encode("utf-8"))


def _write_pins(updates: List[Update], path: Path | None = None) -> None:
    """The new versions written into `path`; without one, into both files that hold the direct pins."""
    if path is None:
        _write_pins(updates, REQUIREMENTS)
        return _write_project_pins(updates)
    targets = {u.name: u.target for u in updates}
    out = []
    for line in path.read_text(encoding="utf-8").splitlines():
        m = _PIN.match(line.strip())
        if m and _norm(m.group(1)) in targets:
            # Replace only the version; keep any environment marker ("; sys_platform == ...").
            line = line[:m.start(2)] + targets[_norm(m.group(1))] + line[m.end(2):]
        out.append(line)
    path.write_text("\n".join(out) + "\n", encoding="utf-8")


def apply(plan: UpdatePlan, include: Optional[List[str]] = None) -> str:
    """Applies the plan's safe/security updates (or the named ones) with test-gated rollback.

    Raises before any git or pip command wherever the installation is not said to be development (apply_allowed),
    and when uv, which makes the hashed lock, is not there."""
    if not apply_allowed():
        raise RuntimeError(refusal())
    updates = [u for u in plan.updates if u.name in include] if include else plan.applicable
    if not updates:
        return "Nothing to apply."
    uv = shutil.which("uv")
    if not uv:
        raise RuntimeError(NO_UV)
    files = [str(p) for p in PIN_FILES]
    # Tracked source changes block the update; the assets and data a live run writes do not (they are
    # always dirty on a working installation, so the weekly apply never ran: 2026-10-24).
    if _run(["git", "status", "--porcelain", "--untracked-files=no", "--", ".", ":!assets", ":!data"]).stdout.strip():
        raise RuntimeError("Working tree has uncommitted changes outside assets/ and data/; commit or stash them first.")
    base = _run(["git", "rev-parse", "--abbrev-ref", "HEAD"]).stdout.strip()
    branch = f"updates/{datetime.now().strftime('%Y%m%d-%H%M%S')}"
    _run(["git", "checkout", "-b", branch])
    try:
        _write_pins(updates)
        for step, args in (("uv lock", [uv, "lock"]), ("uv export", [uv, *EXPORT])):
            made = _run(args)
            if made.returncode != 0:
                raise RuntimeError(f"{step} failed: {made.stderr[-400:]}")
        install = _run([sys.executable, *HASHED_INSTALL])
        if install.returncode != 0:
            raise RuntimeError(f"pip install failed: {install.stderr[-400:]}")
        tests = _run([sys.executable, "-m", "pytest", "-q"])
        if tests.returncode != 0:
            raise RuntimeError("tests failed:\n" + "\n".join(tests.stdout.strip().splitlines()[-8:]))
        summary = ", ".join(f"{u.name} {u.current}->{u.target}" for u in updates)
        _run(["git", "commit", "-q", "-m", f"Update dependencies: {summary}", "--", *files])  # the pins and locks only
        _run(["git", "checkout", base])
        merge = _run(["git", "merge", "--ff-only", branch])
        if merge.returncode != 0:
            raise RuntimeError(f"merge failed: {merge.stderr[-300:]}")
        _run(["git", "branch", "-d", branch])
        return f"✅ Updated {summary}. All tests passed. Restart the daemon to load the new versions."
    except Exception:
        _run(["git", "checkout", "--", *files])
        _run(["git", "checkout", base])
        _run(["git", "branch", "-D", branch])
        _run([sys.executable, *HASHED_INSTALL])  # the old versions again, from the lock as it was
        raise
