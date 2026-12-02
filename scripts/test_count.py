"""
scripts/test_count.py
=====================
The README's test count is the suite's own (QF-91): the number between the README's test-count markers must equal
what `pytest --collect-only -q` collects on CI's Linux runner (Windows collects a few Windows-only tests more).

CI checks it on the collection it already makes for its shards, and enforces it only where the README ships: the
integration CI refs (claude/qf-ci-int*) and remediation/baseline. A stream ref gets a notice (--notice) and leaves
the README's line alone, so parallel streams never conflict on it and no merge has to add their counts up. The
lander writes the number in each integration merge commit from that integration CI run's collection (the shard-1
artifact's collected.txt):

    python scripts/test_count.py --check COLLECTED      # COLLECTED: saved `pytest --collect-only -q` output
    python scripts/test_count.py --notice COLLECTED     # a GitHub notice with both numbers; never fails
    python scripts/test_count.py --write COLLECTED      # rewrite the README's number

Without COLLECTED the suite is collected here (no test runs). --write refuses that on Windows, whose collection is
not CI's. Exit status 1 when the numbers differ (--check), 2 when --write is refused. A collection with no "tests
collected" line (the collection itself failed) is said in one line: --notice still exits 0 (the suite step has
failed already), --check and --write exit 1. A partial collection ("N tests collected, K errors") is not the suite's
count: --write refuses it (exit 1) and leaves the README alone.
"""

import argparse
import re
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
README = ROOT / "README.md"
MARKER = re.compile(r"<!-- test-count -->([\d,]+)<!-- /test-count -->")
COLLECTED = re.compile(r"^(?:(\d+)/)?(\d+) tests? collected")
ERRORS = re.compile(r"\b\d+ errors?\b")
FROM_CI = "collected.txt from this CI run's shard-1 artifact (shard-1/collected.txt)"


def collected(text: str) -> int:
    """The number of tests `pytest --collect-only -q` reports ("N tests collected", or "N/M tests collected (K
    deselected)": N, the tests that would run)."""
    for line in reversed(text.strip().splitlines()):
        m = COLLECTED.match(line.strip())
        if m:
            return int(m.group(1) or m.group(2))
    raise ValueError("no 'tests collected' line in the collection output")


def partial(text: str) -> bool:
    """True when the collection's "tests collected" line also reports errors (a file that failed to import)."""
    for line in reversed(text.strip().splitlines()):
        if COLLECTED.match(line.strip()):
            return bool(ERRORS.search(line))
    return False


def readme_count(text: str) -> int:
    m = MARKER.search(text)
    if not m:
        raise ValueError("README.md has no <!-- test-count --> marker")
    return int(m.group(1).replace(",", ""))


def collect() -> str:
    r = subprocess.run([sys.executable, "-m", "pytest", "--collect-only", "-q", "-p", "no:cacheprovider"],
                       cwd=ROOT, capture_output=True, text=True, encoding="utf-8", timeout=1800)
    return r.stdout


def main(argv: list[str]) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("collected", nargs="?")
    mode = ap.add_mutually_exclusive_group(required=True)
    mode.add_argument("--check", action="store_true")
    mode.add_argument("--write", action="store_true")
    mode.add_argument("--notice", action="store_true")
    args = ap.parse_args(argv)
    if args.write and not args.collected and sys.platform == "win32":
        print(f"--write needs {FROM_CI}: Windows collects Windows-only tests that CI's Linux runner does not.")
        return 2
    text = Path(args.collected).read_text(encoding="utf-8") if args.collected else collect()
    readme = README.read_text(encoding="utf-8")
    try:
        count = collected(text)
    except ValueError:
        where = args.collected or "this collection"
        if args.notice:
            print(f"::notice title=README test count::no 'tests collected' line in {where}: the collection failed, "
                  "so there is no count to compare (see the suite step)")
            return 0
        print(f"No 'tests collected' line in {where}: the collection failed, so there is no count. "
              "Fix the collection first (pytest --collect-only -q).")
        return 1
    if args.write and partial(text):
        print(f"The collection in {args.collected or 'this collection'} reported errors, so {count:,} is a partial "
              "count; README.md is unchanged. Fix the collection first (pytest --collect-only -q).")
        return 1
    if args.write:
        README.write_bytes(MARKER.sub(f"<!-- test-count -->{count:,}<!-- /test-count -->", readme, count=1).encode())
        print(f"README.md: {count:,} tests")
        return 0
    stated = readme_count(readme)
    if args.notice:
        print(f"::notice title=README test count::collected {count:,}; README says {stated:,} "
              f"(enforced on the integration and baseline refs; the lander writes it at the integration merge)")
        return 0
    if stated != count:
        print(f"README.md says {stated:,} tests; the suite collects {count:,}. "
              f"Run: python scripts/test_count.py --write <{FROM_CI}>")
        return 1
    print(f"README.md's test count matches the suite: {count:,}")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
