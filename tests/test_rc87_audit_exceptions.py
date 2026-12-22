"""rc87: the dependency audit's narrow exceptions (scripts/audit_exceptions.py, .github/audit_exceptions.json).

Pillow 13.0.0 carries GHSA-rr9w-vmjp-9cg9 (an integer divide in Pillow's image-math module), with no fixed release.
It is excepted only while nothing here can reach it: no code of this repository names that module, and the exception
applies only to that exact Pillow pin, until its date."""

import datetime as dt
import importlib.util
import json
import subprocess
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
MODULE = "Image" + "Math"          # spelled apart so this file does not name it itself


def _script():
    spec = importlib.util.spec_from_file_location("audit_exceptions", ROOT / "scripts" / "audit_exceptions.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def _entry(**over):
    e = {"id": "GHSA-rr9w-vmjp-9cg9", "package": "pillow", "version": "13.0.0", "until": "2027-01-31",
         "reason": "unreachable here"}
    return {**e, **over}


def test_no_code_in_the_repository_names_the_excepted_module():
    tracked = subprocess.run(["git", "ls-files", "*.py", "*.ps1", "*.pyw"], cwd=ROOT, capture_output=True,
                             text=True, check=True).stdout.split()
    named = [f for f in tracked if MODULE in (ROOT / f).read_text(encoding="utf-8", errors="replace")]
    assert tracked and named == [], f"{named} name {MODULE}: GHSA-rr9w-vmjp-9cg9 is excepted only while nothing does"


def test_the_exception_applies_only_to_its_exact_pin_until_its_date():
    m = _script()
    pins = m.locked_versions("pillow==13.0.0 \\\n    --hash=sha256:ab\nnumpy==2.0.0 ; python_version >= '3.11'\n")
    assert pins == {"pillow": "13.0.0", "numpy": "2.0.0"}
    day = dt.date(2027, 1, 31)
    assert m.applicable([_entry()], pins, day) == (["GHSA-rr9w-vmjp-9cg9"], [])
    ids, problems = m.applicable([_entry()], pins, day + dt.timedelta(days=1))
    assert ids == [] and "ended 2027-01-31" in problems[0]
    ids, problems = m.applicable([_entry()], {**pins, "pillow": "13.0.1"}, day)
    assert ids == [] and "remove the exception" in problems[0]
    ids, problems = m.applicable([_entry(), _entry(id="GHSA-xxxx", reason="")], pins, day)
    assert ids == [] and len(problems) == 1           # one bad entry: nothing is ignored at all


def test_a_lapsed_exception_fails_the_step(tmp_path):
    m = _script()
    locked = tmp_path / "locked.txt"
    locked.write_text("pillow==13.0.1\n", encoding="utf-8")
    assert m.main(["audit_exceptions.py", str(locked)]) == 1


def test_the_committed_exceptions_are_well_formed_and_match_the_production_lock():
    m = _script()
    data = json.loads((ROOT / ".github" / "audit_exceptions.json").read_text(encoding="utf-8"))
    pins = m.locked_versions((ROOT / "requirements.lock").read_text(encoding="utf-8"))
    for e in data["exceptions"]:
        until = dt.date.fromisoformat(e["until"])
        assert until <= dt.date(2027, 1, 31)                  # no exception runs past the operator's end date
        ids, problems = m.applicable([e], pins, until)        # valid on its last day against the shipped lock
        assert ids == [e["id"]] and problems == [], problems
