"""Maps16 round 6a (lander rulings on round 5v, 2026-12-02).

(a) A microstate cannot hold its own name; the c7 ruling (off-ground home names in the home's gold, with a leader)
    stands, and round 15's "an outside home name never over other land" is restated: a home name set off its ground
    over other land is right only where (1) it sits on a held plate, (2) a leader reaches its own ground, (3) it
    covers no other labelled place or marker, and (4) open water within the leader's reach is preferred where it
    exists. (1)-(3) are geo_truth.offground_faults, run by every sweep test; (4) is the renderer's ordering here.
(b) A long home name is set in its fill on two rows broken at a phrase before any place outside it (never under
    the 27 px 9:16 floor).
"""
import numpy as np
import pytest

from src import graphics
from tests import geo_truth



# ---------------------------------------------------------------------------------------------- (a) rule 4
def _microstate(water: bool):
    """A 1080 x 1920 frame: a 30 px home inside a neighbour's land, with (or without) open water 50 px south."""
    w, h = 1080, 1920
    land = np.zeros((h, w), bool)
    land[600:1300, 100:980] = True
    if water:
        land[1020:1300, :] = False                     # open water 50 px south of the home
    home = np.zeros((h, w), bool)
    home[940:970, 560:590] = True
    land &= ~home
    return w, h, land, home


def test_an_off_ground_home_name_takes_open_water_in_its_leaders_reach_first() -> None:
    w, h, land, home = _microstate(water=True)
    got = graphics.country_outside_place("SAN MARINO", home, (575.0, 955.0), [], w, h, None, land,
                                         (575.0, 1000.0, 576.0, 1001.0), over_land=True)
    assert got is not None
    b = got[1]
    assert not land[int(b[1]):int(b[3]) + 1, int(b[0]):int(b[2]) + 1].any(), b      # on the open water
    assert graphics.ground_leader(b, home) is not None


def test_with_no_open_water_in_reach_it_is_set_over_the_land_beside_it() -> None:
    w, h, land, home = _microstate(water=False)
    got = graphics.country_outside_place("SAN MARINO", home, (575.0, 955.0), [], w, h, None, land,
                                         (575.0, 1000.0, 576.0, 1001.0), over_land=True)
    assert got is not None
    b = got[1]
    assert land[int(b[1]):int(b[3]) + 1, int(b[0]):int(b[2]) + 1].any(), b


# ---------------------------------------------------------------------------------------------- (a) rules 1-3
def _vatican_lay(**country) -> tuple[dict, dict]:
    """A sidecar for VATICAN set off its ground over Italy at 16:9 (its points from a real render's projection)."""
    box = [975, 585, 1203, 612]
    lon0, lat0, dlon, dlat = 12.4553, 41.9004, 0.0190 / 224, -0.0015 / 23   # about 5.3 m a px
    pts = [[lon0 + (x - 977) * dlon, lat0 + (y - 587) * dlat] for x, y in graphics.name_check_points(tuple(box))]
    chk = {"kind": "home", "text": "VATICAN", "box": box, "fault": "", "lonlat": pts}
    c = {"text": "VATICAN", "box": box, "inside": False, "offground": True, "plate": True,
         "leader": [[973.9, 582.2], [962.1, 553.8]], "leader_lonlat": [[12.4552, 41.9007], [12.4538, 41.9030]]}
    c.update(country)
    lay = {"country": c, "label": "St Peter's Basilica", "label_box": [1004, 462, 1541, 498], "anchor": [960.0, 540.0],
           "name_checks": [chk], "neighbours": ["ITALY"], "water": []}
    return lay, chk


def _vatican() -> list:
    """The home's own ground for the restated check, without the Natural Earth download (CI has none): Vatican City's
    extent (lon 12.4457-12.4584, lat 41.9002-41.9075) as one polygon, the shape geo_truth.features_named returns."""
    ring = [[12.4457, 41.9002], [12.4584, 41.9002], [12.4584, 41.9075], [12.4457, 41.9075], [12.4457, 41.9002]]
    return [geo_truth.Feature({"NAME": "Vatican"}, {"type": "Polygon", "coordinates": [ring]})]


def test_the_restated_check_passes_a_plated_name_with_its_leader() -> None:
    lay, chk = _vatican_lay()
    assert geo_truth.offground_faults(lay, chk, _vatican()) == []


def test_an_off_ground_name_not_on_a_held_plate_fails() -> None:
    lay, chk = _vatican_lay(plate=False)
    assert any("held plate" in f for f in geo_truth.offground_faults(lay, chk, _vatican()))


def test_an_off_ground_name_whose_leader_misses_its_ground_fails() -> None:
    lay, chk = _vatican_lay(leader_lonlat=[[12.4552, 41.9007], [12.4700, 41.8950]])
    assert any("leader" in f for f in geo_truth.offground_faults(lay, chk, _vatican()))
    lay, chk = _vatican_lay(leader_lonlat=None)
    assert any("leader" in f for f in geo_truth.offground_faults(lay, chk, _vatican()))


def test_an_off_ground_name_over_another_label_or_the_marker_fails() -> None:
    lay, chk = _vatican_lay()
    lay["name_checks"].append({"kind": "neighbour", "text": "ITALY", "box": [1100, 600, 1250, 630], "fault": "",
                               "lonlat": []})
    assert any("ITALY" in f for f in geo_truth.offground_faults(lay, chk, _vatican()))
    lay, chk = _vatican_lay()
    lay["anchor"] = [1000.0, 625.0]
    assert any("marker" in f for f in geo_truth.offground_faults(lay, chk, _vatican()))


# ---------------------------------------------------------------------------------------------- (b)
def test_a_long_home_name_breaks_at_a_phrase_on_two_rows() -> None:
    F27 = graphics.get_font(graphics.brand.TEXT_FONT, 27, weight=600)
    assert graphics.home_name_rows("BOSNIA AND HERZEGOVINA", F27) == ["BOSNIA AND", "HERZEGOVINA"]
    assert graphics.home_name_rows("DEMOCRATIC REPUBLIC OF THE CONGO", F27) == [
        "DEMOCRATIC REPUBLIC", "OF THE CONGO"]
    assert graphics.home_name_rows("ITALY", F27) is None


def test_a_two_row_name_fits_a_fill_its_one_row_does_not() -> None:
    w, h = 1080, 1920
    ring = [(380.0, 700.0), (700.0, 700.0), (700.0, 900.0), (380.0, 900.0)]   # 320 x 200 px
    one = graphics.country_name_place("BOSNIA AND HERZEGOVINA", [ring], (540.0, 1400.0), (500.0, 1420.0, 580.0,
                                      1440.0), [], w, h, 27)
    assert one is None
    two = graphics.country_name_place("BOSNIA AND HERZEGOVINA", [ring], (540.0, 1400.0), (500.0, 1420.0, 580.0,
                                      1440.0), [], w, h, 27, rows=["BOSNIA AND", "HERZEGOVINA"])
    assert two is not None
    b = two[1]
    assert ring[0][0] <= b[0] and b[2] <= ring[1][0] and ring[0][1] <= b[1] and b[3] <= ring[2][1]
