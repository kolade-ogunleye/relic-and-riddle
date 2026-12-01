"""
scripts/test_count.py
=====================
The README's test count is the suite's own (QF-91): the number between the README's test-count markers must equal
what `pytest --collect-only -q` collects on CI's Linux runner (Windows collects a few Windows-only tests more). CI
checks it on the collection it already makes for its shards; write it from that collection (the shard artifact).

    python scripts/test_count.py --check [COLLECTED]    # COLLECTED: saved `pytest --collect-only -q` output
    python scripts/test_count.py --write [COLLECTED]    # rewrite the README's number

Without COLLECTED the suite is collected here (no test runs). Exit status 1 when the numbers differ.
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


def collected(text: str) -> int:
    """The number of tests `pytest --collect-only -q` reports ("N tests collected", or "N/M tests collected (K
    deselected)": N, the tests that would run)."""
    for line in reversed(text.strip().splitlines()):
        m = COLLECTED.match(line.strip())
        if m:
            return int(m.group(1) or m.group(2))
    raise ValueError("no 'tests collected' line in the collection output")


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
    args = ap.parse_args(argv)
    text = Path(args.collected).read_text(encoding="utf-8") if args.collected else collect()
    count = collected(text)
    readme = README.read_text(encoding="utf-8")
    if args.write:
        README.write_bytes(MARKER.sub(f"<!-- test-count -->{count:,}<!-- /test-count -->", readme, count=1).encode())
        print(f"README.md: {count:,} tests")
        return 0
    stated = readme_count(readme)
    if stated != count:
        print(f"README.md says {stated:,} tests; the suite collects {count:,}. Run: python scripts/test_count.py --write")
        return 1
    print(f"README.md's test count matches the suite: {count:,}")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
