"""rc87 comparators fix round (the independent review of the rc85 comparators, 2026-12-20/21).

- Rights: a run that draws a photo landmark credits it as any photo of the run is credited: its lineage record names
  the cut-out and its credit, the provenance ledger records it verified, and the description carries its line.
- Cache: every key that holds a render of a cut-out changes when the cut-out's bytes do.
- Hazard (decision 2026-12-21): a run approved under an earlier release's data/reference_facts.json posts what was
  approved; a release that changes the file never holds it, and a new run is checked against the new file.
"""
import hashlib
import itertools
import json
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
    _release(ref, _blob("rc87"))                         # this release's file (photo cut-outs, no Elizabeth Tower)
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
    _release(ref, _blob("rc87"))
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
    _release(ref, _blob("rc87"))
    assert "research file" in fact_review_problem(payload)


def test_every_shipped_reference_file_is_kept():
    """The current file is kept whole in data/reference_history (read as LF and as CRLF), so the next change to it
    keeps this release's reviews current where their rows hold: add the file there when you change it."""
    lf = REPO_FILE.read_bytes().replace(b"\r\n", b"\n")
    for content in (lf, *(_blob(rev) for rev in ("rc78", "rc86", "rc87"))):
        for blob in (content, content.replace(b"\n", b"\r\n")):
            rows = reference_facts.released_references(hashlib.sha256(blob).hexdigest())
            assert rows == json.loads(content)["references"]


@pytest.mark.parametrize("old,new", [(b'"feet": 305.0', b'"feet": 300.0'),
                                     (b"305 feet 1 inch", b"300 feet 1 inch"),
                                     (b"home.nps.gov/stli", b"www.nps.gov/stli")],
                         ids=["feet", "statement", "source"])
def test_a_release_that_corrects_the_runs_own_landmark_holds_it(booked, old, new):
    """rc87 review R1: the 280 ft run was checked and drawn against the Statue of Liberty at 305 ft; a release that
    corrects that row (its figure, its statement, its source) is a fact change, not a code change: the run is held
    (as on 0c5bb150) and never re-checked against copy that names the corrected row while the video shows the old."""
    ref, _, run = booked
    payload = run(280)
    corrected = _blob("rc87")
    assert old in corrected
    _release(ref, corrected.replace(old, new))
    assert "research file" in fact_review_problem(payload)
    assert not drift_only(payload)


def test_a_release_that_replaces_the_runs_landmark_holds_it(booked):
    """A 310 ft run drawn against Elizabeth Tower (rc86's file); rc87's file has no Elizabeth Tower, so the run would
    now be named against the Great Pyramid while its video shows the tower: held."""
    ref, _, run = booked
    payload = run(310)
    assert reference_facts.selected_reference(payload["scale_fact"])["id"] == "R_ELIZABETH"
    _release(ref, _blob("rc87"))
    assert reference_facts.selected_reference(payload["scale_fact"])["id"] == "R_PYRAMID"
    assert "research file" in fact_review_problem(payload)
    assert not drift_only(payload)


def test_the_record_of_a_new_stamp_is_unchanged(booked):
    """record_fact_review still records the reference file whenever a landmark is selected, and only then."""
    ref, _, run = booked
    assert run(280)["fact_review"]["reference_path"] == str(ref.resolve())
    assert "reference_path" not in run(5000)["fact_review"]


DERINKUYU = {"value": 280.0, "unit": "ft", "dimension": "depth", "subject": "Derinkuyu underground city",
             "approximate": True}


def test_a_run_drawing_the_liberty_photo_credits_it_in_its_description(tmp_path, monkeypatch):
    """rc87 fix 2: the Statue of Liberty cut-out (an NPS photo) reached no credit and no ledger record: the scale
    graphic declared itself an original drawing with no media. Production's fact (Derinkuyu, about 280 ft deep)."""
    from src import graphics
    from src.credits import add_provenance_attributions, generate_provenance_ledger, ledger_photo_credits
    monkeypatch.setattr("src.config.ASSETS_DIR", tmp_path / "assets")
    payload = {"scale_fact": dict(DERINKUYU), "narration_script": "", "caption": "Caption",
               "description": "Description"}
    made = graphics.make_all(payload, {"id": "t", "location": {}}, tmp_path, only={"scale"})
    scale = next(p for p in made if p.name == "graphic_scale.mp4")
    liberty = (REPO_FILE.parent / reference_facts.selected_reference(DERINKUYU)["photo"]).resolve()
    ledger = generate_provenance_ledger(tmp_path, {"id": "t"}, payload, scale, media_items=[scale])
    data = json.loads(ledger.read_text(encoding="utf-8"))
    (asset,) = data["assets"]
    assert asset["rights_status"] == "verified" and asset["license"] == "Public domain"
    assert str(liberty) in asset["source_paths"] and asset["artist"] == "National Park Service"
    assert asset["worldwide_basis"]["kind"] == "us-federal-work"
    assert ledger_photo_credits(data, liberty) == [asset]
    add_provenance_attributions(payload, ledger)
    line = next(ln for ln in payload["description"].splitlines() if "npgallery.nps.gov" in ln)
    assert line.startswith("📷 National Park Service | The Statue of Liberty on Liberty Island | Public domain | "
                           "https://npgallery.nps.gov/AssetDetail/3454fd91-1dd8-b71b-0b21-a93398840c35")
    assert line in payload["caption"]


def test_a_drawn_landmark_declares_no_photo():
    from src import graphics
    assert graphics.landmark_credit({"value": 8, "unit": "ft"}) == ([], [])          # the person
    assert graphics.landmark_credit({"value": 450, "unit": "ft"}) == ([], [])        # the pyramid
    assert graphics.landmark_credit({"value": 24, "unit": "ft"}) == ([], [])         # none (Rushmore inactive)


def test_a_changed_cut_out_changes_every_key_that_holds_a_render_of_it(tmp_path, monkeypatch):
    """rc87 fix 3: the scale clip's stage cache (make_all: graphics.landmark_files in its sources) and the stored and
    carousel posters' stamp (graphics.drawing_code) hashed the code and the reference file, never the cut-out."""
    import shutil

    from src import graphics
    from src.checkpoints import file_inputs
    data = tmp_path / "data"
    shutil.copytree(REPO_FILE.parent / "comparators", data / "comparators")
    shutil.copy(REPO_FILE, data / REPO_FILE.name)
    monkeypatch.setattr(reference_facts, "REFERENCE_FILE", data / REPO_FILE.name)
    monkeypatch.setattr(graphics, "REFERENCE_FILE", data / REPO_FILE.name)
    liberty = data / "comparators" / "statue_of_liberty.png"
    assert liberty in graphics.landmark_files()
    graphics.drawing_code.cache_clear()     # once a process (a release restarts it); here, before and after
    code, sources = graphics.drawing_code(), file_inputs(graphics.landmark_files())
    raw = bytearray(liberty.read_bytes())
    raw[-20] ^= 0xFF                      # one byte of the file (its PNG trailer area), nothing else
    liberty.write_bytes(bytes(raw))
    graphics.drawing_code.cache_clear()
    try:
        assert graphics.drawing_code() != code
    finally:
        graphics.drawing_code.cache_clear()
    assert file_inputs(graphics.landmark_files()) != sources


def _liberty_rgba():
    import numpy as np
    from PIL import Image
    lib = next(r for r in reference_facts.references() if r["id"] == "R_LIBERTY")
    with Image.open(REPO_FILE.parent / lib["photo"]) as im:
        return np.asarray(im.convert("RGBA")).astype(float)


@pytest.mark.parametrize("ground", [(12, 14, 18), (235, 235, 235)], ids=["dark", "light"])
def test_the_liberty_cut_out_carries_no_sky_fringe(ground):
    """rc87 fix 5: the rc85 matte left the photo's sky round the arm, the crown and the left edge. Counted at full size
    on a dark and a light ground: a visible pixel (alpha >= 8) that reads sky-blue there (its blue over its red and
    green by more than 25, and over 120). 913 dark and 1,307 light on 4efadf6d; under 200 now (81 measured)."""
    import numpy as np
    px = _liberty_rgba()
    a = px[..., 3:] / 255
    comp = px[..., :3] * a + np.array(ground) * (1 - a)
    sky = (comp[..., 2] - np.maximum(comp[..., 0], comp[..., 1]) > 25) & (comp[..., 2] > 120) & (a[..., 0] >= 8 / 255)
    assert sky.sum() < 200


def test_the_liberty_base_is_a_plinth_not_a_cut_rectangle():
    """rc87 fix 5: below the foundation's upper step the rc85 cut-out was the crop's full width from row 1360 to the
    ground (a rectangle cut at the crop's sides). Now the outline widens row by row to the ground (a battered plinth),
    still standing on the crop's full width at the ground (its last row is the ground, its width the cut-out's)."""
    import numpy as np
    solid = _liberty_rgba()[..., 3] > 127
    widths = [int(np.ptp(np.nonzero(row)[0])) + 1 for row in solid[1362:]]
    assert widths[-1] == solid.shape[1] and widths[0] <= 0.9 * solid.shape[1]
    assert all(b >= a for a, b in itertools.pairwise(widths))


def test_the_liberty_cut_out_carries_no_speck():
    """rc87 fix 5 (found by the TZ=UTC0 run of test_freeze_lane_a_c1): the first re-matte kept a 5 px solid grain of
    sky beside the flame. It widened the torch's measured reach (crown_reach, 0.050 -> 0.053) and the board's Aswan
    obelisk lost its referent note on 9:16. Every solid island of the cut-out is the body or a crown ray (70 px and
    more), never a speck."""
    import numpy as np
    from scipy import ndimage
    islands, _n = ndimage.label(_liberty_rgba()[..., 3] > 127, structure=np.ones((3, 3)))
    assert min(np.bincount(islands.ravel())[1:]) >= 50
