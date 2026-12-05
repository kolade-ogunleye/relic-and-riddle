"""FX-MAPS2 (panel-10 pre-read F07, F08, F09 remainder): maps by construction.

- A land part the frame's edge cuts is shown whole or not at all (edge_sliver): Kaliningrad's sliver on the Amber
  9:16 locator, the Cape Verde islets on the Richat poster.
- A neighbour's name over its own country's inland water stands on its own ground (FINLAND over Saimaa was withheld
  on 9:16 as "23 of 25 points on its own ground" while 16:9 named it).
- A route's stop name keeps its air from the legs with its held plate's whole reach (KHOLAT SYAKHL's plate touched the
  arc on 9:16), and from the stops by its ink.
"""
import numpy as np

from src import graphics


FRAME = (0.0, 0.0, 1080.0, 1920.0)


def _rect(x0, y0, x1, y1):
    return [(x0, y0), (x1, y0), (x1, y1), (x0, y1)]


def test_a_small_part_the_frame_cuts_to_a_fragment_is_dropped():
    # an exclave whose tip shows at the frame's left edge (Kaliningrad on the Amber 9:16 locator): 20 x 90 px shown
    assert graphics.edge_sliver(_rect(-120, 1300, 20, 1390), FRAME)
    # an islet chain cut by the edge, under half of it shown (Cape Verde on the Richat poster)
    assert graphics.edge_sliver(_rect(-300, 100, 60, 190), FRAME)


def test_a_part_shown_whole_mostly_or_a_continents_corner_stays():
    assert not graphics.edge_sliver(_rect(100, 100, 150, 150), FRAME)            # inside the frame: whole
    assert not graphics.edge_sliver(_rect(-10, 100, 160, 190), FRAME)            # cut, most of it shown
    # a large part's corner (a continent's) is never left out: that would draw a false coast
    assert not graphics.edge_sliver(_rect(-2000, -2000, 30, 30), FRAME)
    assert not graphics.edge_sliver(_rect(-500, 2000, 300, 2500), FRAME)          # off the frame: not drawn anyway


def _lake_country():
    # Testland: lon -10..10, lat -10..10, with a lake (a hole) lon -2..2, lat -2..2
    outer = [(-10.0, -10.0), (10.0, -10.0), (10.0, 10.0), (-10.0, 10.0), (-10.0, -10.0)]
    lake = [(-2.0, -2.0), (2.0, -2.0), (2.0, 2.0), (-2.0, 2.0), (-2.0, -2.0)]
    return {"display": "Testland", "names": ["testland"], "short_names": [], "polygons": [[outer, lake]]}


def _table(c):
    # frame px = (lon + 10) * 10, (10 - lat) * 10: a 200 x 200 frame; the lake reads 0 (as view_country_ids draws
    # a resolvable hole)
    ids = np.ones((200, 200), dtype=np.uint16)
    ids[80:120, 80:120] = 0
    return ids, {1: c}


def _from_frame(x, y):
    return x / 10.0 - 10.0, 10.0 - y / 10.0


def test_a_neighbours_name_over_its_own_lake_stands_on_its_own_ground():
    c = _lake_country()
    box = (60.0, 90.0, 140.0, 110.0)          # across the lake, every point inside Testland's outer ring
    assert graphics.neighbour_name_fault("TESTLAND", box, _table(c), down=1, from_frame=_from_frame) == ""


def test_a_name_running_onto_the_sea_still_fails():
    c = _lake_country()
    ids, by = _table(c)
    ids[:, 150:] = 0                           # the sea east of x 150 (outside the outer ring there too)
    c["polygons"] = [[[(-10.0, -10.0), (5.0, -10.0), (5.0, 10.0), (-10.0, 10.0), (-10.0, -10.0)],
                      [(-2.0, -2.0), (2.0, -2.0), (2.0, 2.0), (-2.0, 2.0), (-2.0, -2.0)]]]
    box = (120.0, 90.0, 190.0, 110.0)
    assert "points on its own ground" in graphics.neighbour_name_fault("TESTLAND", box, (ids, by), down=1,
                                                                       from_frame=_from_frame)


def test_a_stop_names_plate_clears_the_leg_not_only_its_ink():
    # one candidate: a name whose ink clears a leg's box by 12 px (over the 8 px margin), its plate reaching 21 px
    cand = np.asarray([[[100.0, 100.0, 300.0, 130.0]]])
    leg = [(100.0, 142.0, 300.0, 160.0)]
    assert graphics.boxes_clear(cand, leg, 8)[0]                        # the ink alone clears (the old judgement)
    assert not graphics.route_names_clear(cand, [21.0], [], leg, 8)[0]  # the plate as drawn does not
    assert graphics.route_names_clear(cand, [0.0], [], leg, 8)[0]


def test_a_stop_name_beside_its_own_dot_is_judged_by_its_ink():
    # the name 34 px right of its stop (the stop's box 26 px round it): placed beside it as before; the plate's
    # cut round the dot is place_plate_set's keep_off
    stop = (474.0, 474.0, 526.0, 526.0)
    cand = np.asarray([[[534.0, 488.0, 760.0, 512.0]]])
    assert graphics.route_names_clear(cand, [21.0], [stop], [], 8)[0]


def test_a_base_name_never_stands_over_its_own_lake():
    outer = _rect(0, 0, 400, 400)
    lake = _rect(150, 150, 250, 250)
    rings = [[outer, lake]]
    assert graphics.box_on_holes(rings, (120, 180, 300, 210))             # across the lake
    assert not graphics.box_on_holes(rings, (20, 20, 120, 60))            # on dry land
    assert graphics.box_on_holes(rings, (20, 120, 145, 146), pad=8)       # its measure's ring reaches the lake
    assert not graphics.box_on_holes(rings, (20, 120, 145, 146), pad=0)


def test_a_mid_sized_islands_sliver_is_dropped_its_larger_share_kept():
    # Cyprus on Damascus 9:16: a part ~3 % of the frame whole, 20 x 60 px of it shown at the edge
    assert graphics.edge_sliver(_rect(-1000, 300, 20, 360), FRAME)
    # under half of it shown: a fragment too (the Damascus 9:16 frame showed a third of Cyprus)
    assert graphics.edge_sliver(_rect(-170, 360, 90, 570), FRAME)
    # most of it shown: kept, it reads as the island
    assert not graphics.edge_sliver(_rect(-100, 360, 160, 570), FRAME)


def test_an_islet_whose_coast_ends_on_the_edge_counts_as_cut():
    # the Cape Verde islet on the Richat 9:16 frame: its ring's left end on x 0 (its coast stroke cut there)
    islet = _rect(0, 1030, 12, 1048)
    assert not graphics.edge_sliver(islet, FRAME)                 # by its ring alone it is "inside"
    assert graphics.edge_sliver(islet, FRAME, touch=graphics.EDGE_TOUCH_PX)


def test_an_island_of_several_parts_is_judged_as_one_landmass():
    # Cyprus on Damascus 9:16: the cut part and a neighbouring country's piece of the same island, whole in the frame;
    # leaving out the cut part alone left that piece floating at the edge
    cut_part = _rect(-400, 300, 20, 360)
    piece = _rect(20, 330, 60, 360)              # shares the cut part's edge at x 20
    far_islet = _rect(300, 300, 320, 320)        # another island, whole: kept
    assert graphics.edge_fragments([cut_part, piece, far_islet], FRAME) == {0, 1}
    # a large landmass the edge cuts keeps every part, the cut one too
    mainland = _rect(-3000, -3000, 40, 3000)
    assert graphics.edge_fragments([mainland, _rect(40, 100, 60, 120), None], FRAME) == set()


def _views(n=10):
    # a camera narrowing on the frame's centre: the opening view 3x the resting one
    out = []
    for i in range(n):
        f = 3.0 - 2.0 * i / (n - 1)
        out.append((540 - 540 * f, 960 - 960 * f, 540 + 540 * f, 960 + 960 * f))
    return out


def test_a_landmass_whole_on_the_opening_frames_is_never_hidden_there():
    # FX-MAPS2 round 2 (review R1: Cyprus, whole on the Damascus 9:16 opening, was sea there): an island the resting
    # frame cuts to a fragment is hidden only on the frames that cut it so, shown on the others
    views = _views()
    island = graphics.geo.map_geometry.polygon([_rect(-300, 300, 60, 500)])
    alpha = graphics.edge_hide_alpha([island], views, 2.0, 2)
    assert alpha[0] == 0.0 and alpha[-1] == 1.0
    whole_on = [i for i, r in enumerate(views) if r[0] <= -300 and r[1] <= 300]
    assert whole_on and all(alpha[i] == 0.0 for i in whole_on)   # whole on screen: drawn, never sea


def test_an_islet_cut_on_every_frame_is_hidden_on_every_frame():
    views = [(0.0, 0.0, 1080.0, 1920.0)] * 5
    islet = graphics.geo.map_geometry.polygon([_rect(-20, 1030, 12, 1048)])
    assert graphics.edge_hide_alpha([islet], views, 2.0, 1) == [1.0] * 5
