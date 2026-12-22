"""
scripts/audit_exceptions.py
===========================
The dependency audit (CI shard 1: ``pip_audit --strict``) fails on any advisory. An advisory with no fixed release
that this code cannot reach may be excepted in .github/audit_exceptions.json, narrowly: one advisory id, for one
package at one exact version, until a date. This prints the ``--ignore-vuln`` arguments for the exceptions that apply
to the locked requirements given, and exits 1 (printing why on stderr) when any exception has lapsed, either because
its date has passed or because the lock no longer pins that version (Pillow was updated: remove the exception). A
lapsed exception is never applied quietly: the audit is strict again until someone looks.

    ignores=$(python scripts/audit_exceptions.py "$RUNNER_TEMP/locked.txt")
    python -m pip_audit --strict ... $ignores -r "$RUNNER_TEMP/locked.txt"
"""

import datetime as dt
import json
import re
import sys
from pathlib import Path

EXCEPTIONS = Path(__file__).resolve().parent.parent / ".github" / "audit_exceptions.json"
_ID = re.compile(r"^(GHSA(-[23456789cfghjmpqrvwx]{4}){3}|PYSEC-\d{4}-\d+|CVE-\d{4}-\d+)$")


def locked_versions(text: str) -> dict[str, str]:
    """Each exact pin of a requirements export (``name==version``, continuation lines and hashes ignored)."""
    pins = {}
    for line in text.splitlines():
        m = re.match(r"^([A-Za-z0-9][A-Za-z0-9._-]*)==([^ ;\\]+)", line.strip())
        if m:
            pins[m.group(1).lower().replace("_", "-")] = m.group(2)
    return pins


def applicable(exceptions: list[dict], pins: dict[str, str], today: dt.date) -> tuple[list[str], list[str]]:
    """(ids to ignore, problems). An exception applies only while its package is locked at its exact version and
    today is on or before its date; any other state is a problem, and nothing is ignored when there is one."""
    ids, problems = [], []
    for e in exceptions:
        vid, pkg, ver = str(e.get("id", "")), str(e.get("package", "")).lower(), str(e.get("version", ""))
        try:
            until = dt.date.fromisoformat(str(e.get("until", "")))
        except ValueError:
            problems.append(f"{vid or '?'}: no valid 'until' date")
            continue
        if not _ID.match(vid) or not pkg or not ver or not str(e.get("reason", "")).strip():
            problems.append(f"{vid or '?'}: an exception needs an advisory id, package, version and reason")
        elif today > until:
            problems.append(f"{vid}: the exception ended {until.isoformat()}: review {pkg} again")
        elif pins.get(pkg) != ver:
            problems.append(f"{vid}: the lock pins {pkg} {pins.get(pkg, '(absent)')}, not {ver}: remove the exception")
        else:
            ids.append(vid)
    return ([] if problems else ids), problems


def main(argv: list[str]) -> int:
    if len(argv) != 2:
        print("usage: audit_exceptions.py <locked requirements>", file=sys.stderr)
        return 2
    exceptions = json.loads(EXCEPTIONS.read_text(encoding="utf-8")).get("exceptions", [])
    ids, problems = applicable(exceptions, locked_versions(Path(argv[1]).read_text(encoding="utf-8")),
                               dt.datetime.now(dt.UTC).date())
    for p in problems:
        print(f"audit exception lapsed: {p}", file=sys.stderr)
    if problems:
        return 1
    print(" ".join(f"--ignore-vuln {i}" for i in ids))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
