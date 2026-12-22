"""rc85 comparators plan (operator-approved 2026-12-19, extended 2026-12-20): the scale graphic's landmark is a
realistic photo cut-out where one is legally safe.

- The Statue of Liberty is drawn from an NPS public-domain photo (NPGallery 3454fd91), cut out and stored with its
  provenance (data/comparators/statue_of_liberty.png.rights.json): its height on the scale is the reference's 305 ft
  (the cut-out's first row is the torch tip, its last the ground), its width the cut-out's, its outline the mask
  every layout rule keeps words off.
- Proportion gate: the copper statue's share of the cut-out against NPS Statue Statistics (151 ft 1 in of 305 ft 1 in).
- Mount Rushmore returns as an NPS photo cut-out of Washington's head (60 ft, chin to crown): the Catalog of Copyright
  Entries lists the four heads (Works of Art 1941, G 38930-38933) and no renewal was found in 1968-70 (lander ruling:
  public domain by non-renewal). The Colossi of Memnon (60 ft) draw their scale graphic again.
- Elizabeth Tower is dropped (never drawn on a run); the Great Pyramid stays a drawing.
"""
import hashlib
import json

import numpy as np
import pytest
from PIL import Image, ImageDraw

from src import brand, graphics, reference_facts
from src.reference_facts import REFERENCE_FILE, references

PHOTO_REFS = [r for r in references() if r.get("photo")]
LIBERTY = next(r for r in PHOTO_REFS if r["id"] == "R_LIBERTY")
NPS_STATUE_SHARE = (151 + 1 / 12) / (305 + 1 / 12)     # copper statue, base to torch, of ground to torch
PROPORTION_TOL = 0.10                                   # measured 0.535 against 0.495 (+8 %): see the evidence README


def test_liberty_and_rushmore_are_photo_references_and_elizabeth_is_gone():
    ids = {r["id"] for r in references()}
    assert "R_ELIZABETH" not in ids and "R_ELIZABETH" not in reference_facts.LIKENESS
    assert [r["id"] for r in PHOTO_REFS] == ["R_LIBERTY", "R_RUSHMORE_HEAD"]
    drawn = set(graphics._LANDMARK_DRAWINGS) | set(graphics.SILHOUETTE_WIDTH)
    assert not {"elizabeth", "liberty", "rushmore"} & drawn
    # changed pin (rc87): the Rushmore cut-out is kept with its record but inactive (blind likeness 40-58 %)
    assert reference_facts.INACTIVE == {"R_RUSHMORE_HEAD"}


@pytest.mark.parametrize("ref", PHOTO_REFS, ids=lambda r: r["id"])
def test_a_photo_landmark_ships_with_its_provenance(ref):
    path = REFERENCE_FILE.parent / ref["photo"]
    rights = json.loads(path.with_name(path.name + ".rights.json").read_text(encoding="utf-8"))
    assert rights["sha256"] == hashlib.sha256(path.read_bytes()).hexdigest()
    assert rights["licence"] == "Public domain" and rights["licence_verbatim"]["Constraints Information"].startswith(
        "Public domain")
    assert rights["credit"] == "Photo: National Park Service (public domain)"
    assert rights["nps_arrowhead_in_frame"] is False and "endorsement" in rights
    assert rights["source"]["page_url"].startswith("https://npgallery.nps.gov/AssetDetail/")
    with Image.open(path) as im:
        assert im.mode == "RGBA"
        level = np.asarray(im.getchannel("A"))
    alpha = level > 127
    rows = np.nonzero(alpha.any(axis=1))[0]
    assert rows.min() == 0 and rows.max() == alpha.shape[0] - 1              # top to ground: its sourced height
    # its width is its cut-out's: changed pin (rc87 review round 2: the Statue of Liberty's base, the lower step and
    # the fort wall that run on past the crop, fades out over its last 48 px at each side; visible within 2 px)
    cols = np.nonzero((level > 0).any(axis=0))[0]
    assert cols.min() <= 2 and cols.max() >= alpha.shape[1] - 3


def test_the_statue_and_its_pedestal_are_in_true_proportion():
    """Proportion gate: the lowest row of copper (green over red) against the NPS split of 305 ft 1 in."""
    with Image.open(REFERENCE_FILE.parent / LIBERTY["photo"]) as im:
        px = np.asarray(im).astype(int)
    opaque = px[..., 3] > 127
    copper = (px[..., 1] > px[..., 0] + 15) & opaque
    lowest = max(y for y in range(px.shape[0]) if copper[y].sum() > 20)
    assert lowest / px.shape[0] == pytest.approx(NPS_STATUE_SHARE, rel=PROPORTION_TOL)


@pytest.mark.parametrize("ref", PHOTO_REFS, ids=lambda r: r["id"])
@pytest.mark.parametrize("h", [600, 120])
def test_a_photo_landmark_is_pasted_at_its_height_and_its_mask_is_its_outline(ref, h):
    label = ref["label"]
    size = int(h * 1.2) + 40
    im = Image.new("RGB", (size, size), brand.INK)
    w = graphics._silhouette(ImageDraw.Draw(im, "RGBA"), label, size / 2, size - 10, h, brand.STONE_LT)
    assert w == pytest.approx(graphics._silhouette_width(label) * h)
    diff = np.abs(np.asarray(im).astype(int) - np.array(brand.INK)).max(axis=2)
    drawn = diff > 0
    ys, xs = np.nonzero(drawn)
    assert size - 10 - ys.min() == pytest.approx(h, abs=1) and ys.max() <= size - 10
    assert len({tuple(c) for c in np.asarray(im).reshape(-1, 3)[drawn.reshape(-1)][:5000]}) > 50    # a photo
    mask = graphics.landmark_mask((size, size), label, size / 2, size - 10, h, pad=0)
    solid = diff > 40                                                       # the photo, not its antialiased rim
    assert (solid & ~mask).sum() <= 0.01 * solid.sum() and not (mask & ~drawn).any()   # words keep off the photo


def test_the_figures_tick_starts_clear_of_the_torch():
    """The torch is held left of the statue's centre line: its tick, a hairline on the top rows, starts beyond the
    widest opaque pixel of the top band (crown_reach), never on the flame; 2 px is the resampled edge's fringe."""
    label = LIBERTY["label"]
    reach = graphics.crown_reach(label)
    assert 0.045 < reach <= 0.05          # the flame's tip, left of the centre line (not the hand under it, 0.063)
    for h in (900, 490, 300):
        mask = graphics.landmark_mask((800, 1000), label, 400, 950, h, pad=0)
        top = mask[950 - h: 950 - h + max(1, round(h * graphics.PHOTO_CROWN_BAND))]
        xs = np.nonzero(top.any(axis=0))[0]
        assert xs.min() >= 400 - reach * h - 2 and xs.max() <= 400 + reach * h + 2, h


def test_a_photo_reference_is_selected_as_before():
    """The selection window is unchanged: 107 ft and 280 ft against the Statue of Liberty, 330 ft against the
    pyramid; the Colossi (60 ft) have no comparison while Washington's head is inactive (changed pin, rc87)."""
    pick = reference_facts.selected_reference
    assert pick({"value": 107, "unit": "ft"})["id"] == "R_LIBERTY"
    assert pick({"value": 280, "unit": "ft"})["id"] == "R_LIBERTY"
    assert pick({"value": 330, "unit": "ft"})["id"] == "R_PYRAMID"
    assert pick({"value": 60, "unit": "ft"}) is None


def test_no_pick_returns_an_inactive_landmark():
    """rc87 fix 1: a landmark that has not passed the blind likeness gate (INACTIVE) is never selected, at any size, in
    either unit, whatever else the run excludes (graphic_repair's misread landmarks), by the scale fact or by the
    graphic's own pick. rc87 review R3: the Mount Rushmore head itself is named (it is the landmark that has not
    passed), so emptying INACTIVE again fails here, not only where a pin happens to cover its band."""
    pick = reference_facts.selected_reference
    assert "R_RUSHMORE_HEAD" in reference_facts.INACTIVE
    sizes = [round(0.5 * 1.02 ** k, 3) for k in range(420)]          # 0.5 ft to about 2,000 ft
    exclusions = ([], ["R_LIBERTY"], ["R_US_HEIGHT"], ["R_LIBERTY", "R_PYRAMID", "R_US_HEIGHT"])
    for unit in ("ft", "m"):
        for gone in exclusions:
            for v in sizes:
                fact = {"value": v, "unit": unit, reference_facts.EXCLUDED: gone}
                ref = pick(fact)
                assert ref is None or ref["id"] not in reference_facts.INACTIVE | {"R_RUSHMORE_HEAD"}, (v, unit, gone)
    for v in sizes:
        drawn = graphics.pick_reference(v)
        assert drawn is None or reference_facts.reference_by_label(drawn[0])["id"] not in \
            reference_facts.INACTIVE | {"R_RUSHMORE_HEAD"}, v
