"""FX-MAPS2 (panel-10 pre-read F07, F08, F09 remainder): maps by construction.

- Land is never removed (round 3, lander ruling); a landmass the frame's edge cuts to a fragment carries no name
  (edge_groups, box_on_shapes): the Cyprus third on Damascus 9:16, the Cape Verde islet on Richat 9:16.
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


def _parts(rings, rect, touch=0.0):
    return {m for g in graphics.edge_groups(rings, rect, touch) for m in g.parts}


def _frag(ring, rect, touch=0.0):
    return bool(_parts([ring], rect, touch))


def test_a_small_part_the_frame_cuts_to_a_fragment_is_a_fragment():
    # an exclave whose tip shows at the frame's left edge (Kaliningrad on the Amber 9:16 locator): 20 x 90 px shown
    assert _frag(_rect(-120, 1300, 20, 1390), FRAME)
    # an islet chain cut by the edge, under half of it shown (Cape Verde on the Richat poster)
    assert _frag(_rect(-300, 100, 60, 190), FRAME)


def test_a_part_shown_whole_mostly_or_a_continents_corner_is_no_fragment():
    assert not _frag(_rect(100, 100, 150, 150), FRAME)            # inside the frame: whole
    assert not _frag(_rect(-10, 100, 160, 190), FRAME)            # cut, most of it shown
    # a large part's corner (a continent's) is never left out: that would draw a false coast
    assert not _frag(_rect(-2000, -2000, 30, 30), FRAME)
    assert not _frag(_rect(-500, 2000, 300, 2500), FRAME)          # off the frame: not drawn anyway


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


def test_a_mid_sized_islands_sliver_is_a_fragment_its_larger_share_not():
    # Cyprus on Damascus 9:16: a part ~3 % of the frame whole, 20 x 60 px of it shown at the edge
    assert _frag(_rect(-1000, 300, 20, 360), FRAME)
    # under half of it shown: a fragment too (the Damascus 9:16 frame showed a third of Cyprus)
    assert _frag(_rect(-170, 360, 90, 570), FRAME)
    # most of it shown: kept, it reads as the island
    assert not _frag(_rect(-100, 360, 160, 570), FRAME)


def test_an_islet_whose_coast_ends_on_the_edge_counts_as_cut():
    # the Cape Verde islet on the Richat 9:16 frame: its ring's left end on x 0 (its coast stroke cut there)
    islet = _rect(0, 1030, 12, 1048)
    assert not _frag(islet, FRAME)                 # by its ring alone it is "inside"
    assert _frag(islet, FRAME, touch=graphics.EDGE_TOUCH_PX)


def test_an_island_of_several_parts_is_judged_as_one_landmass():
    # Cyprus on Damascus 9:16: the cut part and a neighbouring country's piece of the same island, whole in the frame;
    # leaving out the cut part alone left that piece floating at the edge
    cut_part = _rect(-400, 300, 20, 360)
    piece = _rect(20, 330, 60, 360)              # shares the cut part's edge at x 20
    far_islet = _rect(300, 300, 320, 320)        # another island, whole: kept
    assert _parts([cut_part, piece, far_islet], FRAME) == {0, 1}
    # a large landmass the edge cuts keeps every part, the cut one too
    mainland = _rect(-3000, -3000, 40, 3000)
    assert _parts([mainland, _rect(40, 100, 60, 120), None], FRAME) == set()



def test_no_name_stands_on_a_fragment():
    # round 3: the land is drawn; a name's place that meets a fragment's parts is refused
    shapes = [g for gr in graphics.edge_groups([_rect(-400, 300, 20, 360)], FRAME) for g in gr.shapes]
    assert shapes
    assert graphics.box_on_shapes((0, 320, 80, 350), shapes)
    assert not graphics.box_on_shapes((100, 320, 300, 350), shapes)
    assert not graphics.box_on_shapes((0, 320, 80, 350), [])


def test_land_is_never_removed_from_a_map():
    # round 3 (lander ruling): nothing that drops or hides land remains
    for gone in ("edge_sliver", "edge_fragments", "edge_hide_alpha", "EDGE_HIDE_FADE"):
        assert not hasattr(graphics, gone), gone


def test_a_base_name_is_refused_on_a_fragment_only_where_the_resting_view_shows_it():
    # round 4 (review R4): CYPRUS stays named through the opening, where Cyprus is whole, and off the cut third at rest
    frag = [graphics.geo.map_geometry.polygon([_rect(-400, 300, 20, 360)])]
    rest = (0.0, 0.0, 1080.0, 1920.0)
    assert graphics.fragment_refuses((0, 320, 80, 350), frag, rest)
    assert not graphics.fragment_refuses((-300, 320, -200, 350), frag, rest)    # off the resting view: kept


def test_only_admin0_countries_are_recorded_as_withheld():
    # round 4 (review R5): the 1:10m sub-entities with no 1:50m row carry no type
    assert graphics.admin0_nameable({"display": "Cyprus", "type": "Sovereign country", "label_rank": 5})
    assert not graphics.admin0_nameable({"display": "Akrotiri Sovereign Base Area", "type": "", "label_rank": 6})
    assert not graphics.admin0_nameable({"display": "Siachen", "type": "Indeterminate", "label_rank": 5})


def _place(sizes, arc_clear):
    n = len(sizes)
    return {"union": [(400.0, 400.0, 600.0, 430.0)] * n, "reach": [21.0] * n, "arc_clear": arc_clear,
            "size": sizes, "lead": [False] * n, "vague": [False] * n, "hero": [False] * n}


def test_the_clearance_move_never_changes_a_stop_names_size():
    # round 5 (review R4-1, lander ruling; KHOLAT SYAKHL went from cap 24 to 22 px on the Amber route 9:16 beside
    # CATHERINE PALACE at 24): the only place whose plate clears the arc needs a smaller size, so the name stays
    box = [FRAME]
    place = _place([34, 31], [False, True])
    assert graphics.route_clearance_move(place, 0, np.asarray([True, True]), box) == 0
    # a qualifying place at the same size still wins, after a smaller one earlier in the order
    place = _place([34, 31, 34], [False, True, True])
    assert graphics.route_clearance_move(place, 0, np.asarray([True, True, True]), box) == 2


def test_a_routes_names_take_the_next_size_step_together():
    # round 6 (lander ruling: one size across a route's stops; a plate 2.2 px from the arc is a legibility fault):
    # the step all the stops' names take is the one below the largest of their sizes, none at the ladder's foot
    steps = [34, 32, 30, 28]
    assert graphics.route_uniform_step(steps, [34, 34]) == 32
    assert graphics.route_uniform_step(steps, [32, 34]) == 32
    assert graphics.route_uniform_step(steps, [28, 28]) is None
