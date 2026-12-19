"""CI only (r3 review M2): fail unless every named test ran and passed in a junit file (none skipped, none missing).

    python require_ran.py JUNIT TEST_ID [TEST_ID ...]
"""
from __future__ import annotations

import sys
import xml.etree.ElementTree as ET
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "scripts"))
import ci_shards  # noqa: E402


def main(argv: list[str]) -> int:
    if len(argv) < 2:
        print(__doc__, file=sys.stderr)
        return 2
    cases = {case["key"]: case for case in ci_shards.read_junit(Path(argv[0]))}
    failed = {(c.get("classname", ""), c.get("name", "")) for c in ET.parse(argv[0]).getroot().iter("testcase")
              if c.find("failure") is not None or c.find("error") is not None}
    problems = []
    for test_id in argv[1:]:
        case = cases.get(ci_shards.junit_key(test_id))
        if case is None:
            problems.append(f"{test_id}: did not run")
        elif case["skipped"]:
            problems.append(f"{test_id}: skipped ({case['reason']})")
        elif case["key"] in failed:
            problems.append(f"{test_id}: failed")
        else:
            print(f"ran: {test_id}")
    for problem in problems:
        print(f"FAIL: {problem}")
    return 1 if problems else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
