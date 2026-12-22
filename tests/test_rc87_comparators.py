"""rc87 comparators fix round (the independent review of the rc85 comparators, 2026-12-20/21).

- Hazard (decision 2026-12-21): a run approved under an earlier release's data/reference_facts.json posts what was
  approved; a release that changes the file never holds it, and a new run is checked against the new file.
"""
import hashlib
from pathlib import Path

import pytest

from src import fact_evidence, reference_facts
from src.fact_evidence import drift_only, fact_review_problem

REPO_FILE = reference_facts.REFERENCE_FILE


FIXTURES = Path(__file__).parent / "fixtures" / "rc87_reference"


def _blob(rev):
    """data/reference_facts.json as release `rev` shipped it (git show v1.0.0-<rev>:data/reference_facts.json), LF."""
    return (FIXTURES / f"reference_facts_{rev}.json").read_bytes().replace(b"\r\n", b"\n")


@pytest.fixture
def booked(tmp_path, monkeypatch, checked_stamp):
    """A copy shaped like production's booked records: the reference file checked out with CRLF (production's tree),
    as v1.0.0-rc86 shipped it, and a run stamped against it with its scale fact (Derinkuyu, 280 ft deep, the
    production sample's shape: fact_review.reference_path and reference_sha256)."""
    ref = tmp_path / "data" / "reference_facts.json"
    ref.parent.mkdir()
    ref.write_bytes(_blob("rc86").replace(b"\n", b"\r\n"))
    monkeypatch.setattr(reference_facts, "REFERENCE_FILE", ref)
    monkeypatch.setattr(fact_evidence, "REFERENCE_FILE", ref)
    sheet = tmp_path / "facts.json"
    sheet.write_text('{"facts": []}', encoding="utf-8")

    def run(value, unit="ft"):
        payload = {"guardrail_passed": True, "title": "Derinkuyu", "narration_script": "Verified text",
                   "scale_fact": {"value": value, "unit": unit, "dimension": "depth", "subject": "Derinkuyu"}}
        return checked_stamp(payload, sheet)
    return ref, sheet, run


def _release(ref, content):
    """A release installs its reference file (production's tree: CRLF)."""
    ref.write_bytes(content.replace(b"\n", b"\r\n"))


def test_a_release_that_changes_the_reference_file_does_not_hold_an_approved_run(booked):
    ref, _, run = booked
    payload = run(280)
    assert payload["fact_review"]["reference_sha256"] == hashlib.sha256(ref.read_bytes()).hexdigest()
    assert fact_review_problem(payload) == ""
    _release(ref, REPO_FILE.read_bytes())                # this release's file (photo cut-outs, no Elizabeth Tower)
    assert fact_review_problem(payload) == ""            # held on 0c5bb150: "must match ... research file"
    assert not drift_only(payload)                       # current as it is: no re-check is asked for


def test_a_size_that_gains_a_landmark_is_checked_again_not_held_for_good(booked, monkeypatch):
    """A run whose size had no landmark when it was checked (no reference recorded: the graphic was declined), after a
    release that makes one selectable (rc85 made the 60 ft Rushmore head selectable): the copy the checkers read now
    names the landmark ("Scale reference: ..." in trace_check.surfaces), so its public fingerprint moved, as with any
    code change, and QF-110's re-check of the same copy and research stands in for the stamp (drift_only). On
    0c5bb150 it was held for good: the stamp records no reference digest, which was read as a changed file."""
    _, _, run = booked
    monkeypatch.setattr(reference_facts, "INACTIVE", frozenset({"R_RUSHMORE_HEAD"}))    # as v1.0.0-rc86 shipped
    payload = run(60)
    assert reference_facts.selected_reference(payload["scale_fact"]) is None
    assert "reference_sha256" not in payload["fact_review"]
    monkeypatch.setattr(reference_facts, "INACTIVE", frozenset())
    assert reference_facts.selected_reference(payload["scale_fact"])["id"] == "R_RUSHMORE_HEAD"
    assert drift_only(payload)                           # False on 0c5bb150: never re-checked, held


def test_a_new_run_is_checked_against_the_new_file(booked):
    ref, _, run = booked
    old = run(280)
    _release(ref, REPO_FILE.read_bytes())
    new = run(280)
    assert new["fact_review"]["reference_sha256"] == hashlib.sha256(ref.read_bytes()).hexdigest()
    assert new["fact_review"]["reference_sha256"] != old["fact_review"]["reference_sha256"]
    assert reference_facts.selected_reference(new["scale_fact"]).get("photo")     # the new file's row draws it
    assert fact_review_problem(new) == ""


def test_a_reference_file_no_release_shipped_still_holds(booked):
    """Only a shipped file stands in: a stamp made against an edited file (not a release's) is held once the file
    is a release's again."""
    ref, _, run = booked
    ref.write_bytes(ref.read_bytes().replace(b"305.0", b"306.0"))
    payload = run(280)
    assert fact_review_problem(payload) == ""
    _release(ref, REPO_FILE.read_bytes())
    assert "research file" in fact_review_problem(payload)


def test_every_shipped_reference_file_is_listed():
    """The current file is listed (LF and CRLF), so the next change to it keeps this release's reviews current: append
    the new file's pair to reference_facts.RELEASED_REFERENCE_DIGESTS when you change it."""
    lf = REPO_FILE.read_bytes().replace(b"\r\n", b"\n")
    for content in (lf, lf.replace(b"\n", b"\r\n")):
        assert hashlib.sha256(content).hexdigest() in reference_facts.RELEASED_REFERENCE_DIGESTS
    for rev in ("rc78", "rc86"):
        assert hashlib.sha256(_blob(rev)).hexdigest() in reference_facts.RELEASED_REFERENCE_DIGESTS


def test_the_record_of_a_new_stamp_is_unchanged(booked):
    """record_fact_review still records the reference file whenever a landmark is selected, and only then."""
    ref, _, run = booked
    assert run(280)["fact_review"]["reference_path"] == str(ref.resolve())
    assert "reference_path" not in run(5000)["fact_review"]
