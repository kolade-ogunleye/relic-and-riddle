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
from omission_ledger import omission_ledger

from src import fact_evidence, reference_facts
from src.fact_evidence import drift_only, fact_review_problem

_AUTOUSE = (omission_ledger,)   # autouse: the omission ledger opens round each test, as make_all opens it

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
    from src.credits import (CREDITED_TEXT_FIELDS, add_provenance_attributions, credit_line_problems,
                             generate_provenance_ledger, ledger_photo_credits)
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
    page = "https://npgallery.nps.gov/AssetDetail/3454fd91-1dd8-b71b-0b21-a93398840c35"
    # rc87 review R2: the whole line; its licence slot is the asset page that states "Public domain:Full Granting
    # Rights", never "Unknown"
    assert line == ("📷 National Park Service | The Statue of Liberty on Liberty Island | Public domain | "
                    f"{page} | {page}")
    assert line in payload["caption"]
    assert credit_line_problems(line) == []
    for field in CREDITED_TEXT_FIELDS:
        assert "Unknown" not in str(payload.get(field) or ""), field


def test_a_published_credit_line_never_prints_unknown():
    """rc87 review R2: "Unknown" in a line's author, title, licence or licence link is a credit-line problem (the
    release gate's credit_lines check holds it) and an incomplete credit (licence_credits), public domain included.
    The source slot keeps it for the operator's own photograph, which has no public page."""
    from src.credits import credit_line_problems, incomplete_credit
    page = "https://npgallery.nps.gov/AssetDetail/3454fd91-1dd8-b71b-0b21-a93398840c35"
    bad = f"📷 National Park Service | The Statue of Liberty on Liberty Island | Public domain | {page} | Unknown"
    assert credit_line_problems(bad) == ['"Unknown" printed as the credit\'s licence link']
    assert incomplete_credit({"kind": "image", "line": bad, "record": {}}) == "its licence link"
    good = bad.replace("| Unknown", f"| {page}")
    assert credit_line_problems(good) == [] and incomplete_credit({"kind": "image", "line": good, "record": {}}) == ""
    assert credit_line_problems(f"📷 Unknown | Untitled | CC BY 4.0 | {page} | {page}")
    own = "📷 The operator | My photo | CC BY 4.0 | Unknown | https://creativecommons.org/licenses/by/4.0"
    assert credit_line_problems(own) == []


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


def test_the_liberty_base_fades_at_the_crop_not_a_cut_rectangle():
    """rc87 fix 5: below the foundation's upper step the rc85 cut-out was the crop's full width from row 1360 to the
    ground, cut hard at the crop's sides (a rectangle). The review of the first re-matte (a straight diagonal plinth
    through the step's ledge and the fort wall's courses) asked for no outline the monument does not have: the photo's
    lower step and wall are kept as they are and fade out at the crop's sides, the same in every row (no slope) below
    the step's own corner on the right (rows 1360-1369, the photo's outline, kept)."""
    import numpy as np
    alpha = _liberty_rgba()[..., 3]
    base = alpha[1370:]
    assert (base == base[0]).all()                                  # every row alike: no battered outline
    row = base[0]
    width = row.size
    assert row[0] == 0 and row[-1] == 0 and (row[60:width - 60] == 255).all()
    ramp = row[:60]
    assert all(b >= a for a, b in itertools.pairwise(ramp)) and 30 <= int(np.argmax(ramp == 255)) <= 60


def test_the_liberty_cut_out_carries_no_speck():
    """rc87 fix 5 (found by the TZ=UTC0 run of test_freeze_lane_a_c1): the first re-matte kept a 5 px solid grain of
    sky beside the flame. It widened the torch's measured reach (crown_reach, 0.050 -> 0.053) and the board's Aswan
    obelisk lost its referent note on 9:16. Every solid island of the cut-out is the body or a crown ray (70 px and
    more), never a speck."""
    import numpy as np
    from scipy import ndimage
    islands, _n = ndimage.label(_liberty_rgba()[..., 3] > 127, structure=np.ones((3, 3)))
    assert min(np.bincount(islands.ravel())[1:]) >= 50


@pytest.mark.parametrize("fact,credited", [(DERINKUYU, True),
                                           ({"value": 450.0, "unit": "ft", "dimension": "height",
                                             "subject": "Tower", "approximate": True}, False)],
                         ids=["liberty", "pyramid"])
def test_a_carousel_scale_slide_credits_the_photo_it_shows(tmp_path, monkeypatch, fact, credited):
    """rc87 review R6: the stored scale poster and the slide's redrawn drawing were in no record the run's ledger
    could follow (ledger_photo_credits None), so main._carousel_request held every carousel with a scale slide
    (CarouselCreditHold) and the Liberty credit reached no carousel caption. Now both posters lead to the run's scale
    clip: the Liberty slide asks the Liberty line, a drawn pyramid asks none."""
    import json

    from src import graphics, multi_format
    from src.credits import asset_attribution, generate_provenance_ledger, ledger_photo_credits, withdrawn_credit
    monkeypatch.setattr("src.config.ASSETS_DIR", tmp_path / "assets")
    payload = {"scale_fact": dict(fact), "narration_script": "", "caption": "Caption", "description": "Description"}
    made = graphics.make_all(payload, {"id": "t", "location": {}}, tmp_path, only={"scale"})
    scale = next(p for p in made if p.name == "graphic_scale.mp4")
    ledger = json.loads(generate_provenance_ledger(tmp_path, {"id": "t"}, payload, scale,
                                                   media_items=[scale]).read_text(encoding="utf-8"))
    poster = scale.with_suffix(".jpg")
    drawn, _why = multi_format.current_poster(tmp_path / "carousel_draw", poster, payload, room=(1296, 1100),
                                              slide_width=1440)
    assert drawn is not None and drawn != poster
    for shown in (poster, drawn):
        found = ledger_photo_credits(ledger, shown)
        assert withdrawn_credit(shown) == ""
        if credited:
            assert [asset_attribution(a) for a in found] == [asset_attribution(ledger["assets"][0])], shown
            assert "npgallery.nps.gov" in asset_attribution(found[0])
        else:
            assert found == [], shown


def _liberty_drawn(monkeypatch, tmp_path, value, dimension, size, carousel=False, gone=()):
    """The drawn height (px) of the Statue of Liberty cut-out on a scale graphic's last frame: the render loop as
    make_all runs it, one frame a second and no encoder (the paste's own height, graphics._paste_photo)."""
    from src import graphics
    seen = {}
    real = graphics._paste_photo

    def paste(d, photo, cx, base_y, h, colour, *moving):
        seen["h"] = h
        return real(d, photo, cx, base_y, h, colour, *moving)

    def encode(frames, path, n, width=1080, height=1920):
        for _frame in frames:
            pass
        return path
    monkeypatch.setattr(graphics, "VIDEO_FPS", 1)
    monkeypatch.setattr(graphics, "graded_frame", lambda frame, work, vignette=False: None)
    monkeypatch.setattr(graphics, "_encode", encode)
    monkeypatch.setattr(graphics, "_paste_photo", paste)
    fact = {"value": float(value), "unit": "ft", "dimension": dimension, "subject": "Test subject",
            "approximate": False, reference_facts.EXCLUDED: list(gone)}
    assert reference_facts.selected_reference(fact)["id"] == "R_LIBERTY"
    extra = {"drawing_floor": graphics.diagram_label_floor(1440)} if carousel else {}
    graphics.render_scale(fact, tmp_path / "s.mp4", *size, **extra)
    return seen["h"]


FORMATS = {"9x16": ((1080, 1920), False), "16x9": ((1920, 1080), False), "carousel": ((1296, 1100), True)}


@pytest.mark.parametrize("fmt,kailasa,derinkuyu,smallest",
                         [("9x16", 627, 496, 289), ("16x9", 618, 656, 309), ("carousel", 980.5, 998, 474.5)])
def test_a_liberty_pick_keeps_its_footprint_and_its_likeness_floor(monkeypatch, tmp_path, fmt, kailasa, derinkuyu,
                                                                    smallest):
    """rc87 review R4: a 5 px speck in the cut-out's top rows laid the 9:16 Kailasa chart 17 % shorter, unseen: the
    drawn height of a Liberty pick is pinned per format (production's Kailasa, 107 ft; Derinkuyu, 280 ft deep).
    R5: the smallest it is ever drawn (PHOTO_MAX_RATIO: a 610 ft subject with the pyramid excluded) stays at the
    size the blind reads named it at 90 or more; a larger ratio picks no Liberty."""
    size, carousel = FORMATS[fmt]
    assert _liberty_drawn(monkeypatch, tmp_path, 107, "height", size, carousel) == pytest.approx(kailasa, abs=2)
    assert _liberty_drawn(monkeypatch, tmp_path, 280, "depth", size, carousel) == pytest.approx(derinkuyu, abs=2)
    assert _liberty_drawn(monkeypatch, tmp_path, 610, "height", size, carousel, ["R_PYRAMID"]) == \
        pytest.approx(smallest, abs=2)


def test_a_photo_landmark_is_never_picked_past_its_likeness_ratio():
    """rc87 review R5: the smallest 16:9 Statue of Liberty (209 px, a 900 ft subject with the pyramid excluded) was
    named at 85 by a fresh reader. A photo landmark is picked only up to PHOTO_MAX_RATIO times smaller than the
    subject; past it the next landmark that fits, else none."""
    pick = reference_facts.selected_reference
    assert reference_facts.PHOTO_MAX_RATIO == 2
    for unit, scale in (("ft", 1.0), ("m", 3.28084)):
        for v in range(300, 1000, 7):
            for gone in ([], ["R_PYRAMID"]):
                ref = pick({"value": v / scale, "unit": unit, reference_facts.EXCLUDED: gone})
                if ref and ref.get("photo"):
                    assert v / ref["feet"] <= reference_facts.PHOTO_MAX_RATIO + 1e-9, (v, unit, gone)
    assert pick({"value": 900, "unit": "ft", reference_facts.EXCLUDED: ["R_PYRAMID"]}) is None
    assert pick({"value": 610, "unit": "ft", reference_facts.EXCLUDED: ["R_PYRAMID"]})["id"] == "R_LIBERTY"
    assert pick({"value": 900, "unit": "ft"})["id"] == "R_PYRAMID"
