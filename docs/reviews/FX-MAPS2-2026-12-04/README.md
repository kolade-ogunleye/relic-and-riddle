# FX-MAPS2 (2026-12-04): maps by construction, panel-10 pre-read F07, F08, F09 remainder

Base: claude/fx-mapphoto at b0f9bf35 (the map renderer only; nothing in multi_format.py's locator slide). Renders:
single cases through the board's own renderer (docs/reviews/quality-fixes-2026-11/QF-35a/render_surfaces.py, real
run inputs; the route is the board's Catherine Palace to Kholat Syakhl stand-in). Each JPEG is before | after, half
size.

| Evidence | Finding |
| --- | --- |
| F08_amber_map_916_before_after.jpg | Amber 9:16 locator: FINLAND named (as on 16:9), ESTONIA tracked |
| F08_amber_map_169_before_after.jpg | Amber 16:9 locator: the reference |
| F08_damascus_map_916_before_after.jpg | Damascus 9:16: LEBANON off the site plate; Cyprus drawn as cropped, unnamed |
| F09_richat_map_916_before_after.jpg | Richat 9:16: land as base (the cut Cape Verde islet stays drawn, unnamed) |
| F07_route_916_before_after.jpg, F07_route_169_before_after.jpg | Route: stop plates clear of the arc, RUSSIA clear of the plates, one treatment |

## Rules (src/graphics.py)

1. Land is never removed from a map, at rest or in travel (round 3, lander ruling: a landmass the frame's edge cuts
   is honest cropping). A landmass (the parts within 1 px of one another) the frame's edge cuts to a fragment
   (`edge_groups`, `landmass_fragment`, `EDGE_*`: under 0.25 % of the frame shown of a landmass up to a quarter of
   it, or under half shown of a landmass under 5 % of it) carries no name: the base's names never meet it
   (`box_on_shapes`, relief_base), the close-up's never stand on it (`fragment_parts`, close_neighbours), and a
   country whose only ground in view is such a fragment is recorded as withheld (`fragment_only_names`).
2. A neighbour's name over its own country's inland water stands on its own ground (`neighbour_name_fault`,
   `_outer_rings`); and a base name is never set over its country's own lakes, its measure's ring included
   (`box_on_holes`, in `relief_base`'s name loop).
3. Neighbour names: the letter-spaced form is tried at every air and size before normal spacing
   (`close_neighbours`).
4. A neighbour's name keeps `MARKER_LABEL_CLEAR` from the site's name as drawn, its held plate's whole reach
   (`site_plate`, for the close-up's names and the base's `reserved`); a base name keeps `MARKER_LABEL_CLEAR` from
   the words, as the close-up's do (16 px before).
5. Every nameable country in the graphics box that the map leaves unnamed is recorded (`NEIGHBOUR_NAME_RULE`); a
   part already recorded for its own reason keeps that row.
6. Route: a stop's name clears the legs by its held plate's whole reach (`route_names_clear`), the stops by its ink
   (the plate's cut round a dot is `place_plate_set`'s keep_off); the country names keep `ROUTE_NAME_NB_AIR` off a
   stop's plate as drawn.

## Measurements

Scripts on the PNGs: plate colour (34, 32, 28) components, the gold stroke (r > 220, 150 < g < 200, b < 90), cv2
distance transform.

| Case | Before | After |
| --- | --- | --- |
| Amber 9:16 FINLAND | withheld: "23 of 25 points on its own ground" (Saimaa's lake points read as sea); with only that fixed, the same place over the lakes read 3.20:1 delivered (slide_platform) and was withheld | named on lake-free ground, no record |
| Amber 9:16 ESTONIA | normal spacing beside tracked LATVIA | tracked |
| Amber 9:16 Kaliningrad sliver | gold, 20 x 90 px at the left edge | unchanged, by the rule: it is the continent's landmass. Leaving it out drew sea (10, 15, 25) at (2, 1350) where land is |
| Damascus 9:16 LEBANON to the site plate | 15 px | 32 px (token 24) |
| Damascus 9:16 Cyprus | a third of the island at the left edge, unnamed there | the same land (no pixel turned to sea on frames 0/30/45/179); CYPRUS recorded as withheld |
| Route 9:16 stop plate to the arc | KHOLAT SYAKHL 2.2 px, CATHERINE PALACE 5.4 px | 32.0, 36.0 px |
| Route 16:9 stop label to the arc | bare names beside the stops | 35.0, 37.0 px |
| Route stop-name treatment | 9:16 held plates, 16:9 bare | held plates on both |
| Route 9:16 RUSSIA to the nearest stop plate | 11 px (crude box) | 78 px, above the arc |

## Not changed, and why

- The neutral (disputed) slate fill: operator ruling QF-20 Q2 (HANDOFF section 7: "neutral fill, dashed outline,
  no country name or highlight"), asserted by tests/test_qf20_map_geometry.py. Drawing it as ordinary land would
  overturn the ruling; a legend entry is a new design element. Left open.
- A name whose tracked form finds no room still falls back to normal spacing (FINLAND on Amber 9:16, MOROCCO on
  Richat 9:16, the Damascus 9:16 neighbours): withholding it would cost the name. Left open.
- Kaliningrad, Cyprus, the Cape Verde islet: drawn as the frame crops them (round 3 ruling); only their names are
  withheld on a fragment.

## Round 2 and round 3

Round 2 (review R1) hid the cut landmasses frame by frame. It was superseded by the round 3 lander ruling: land is
never removed. The drop and hide machinery (the second base, the fade, the rest-view drop, the route's drop) is gone;
only the fragment's name is withheld. Land turned to sea against the base tree (4426896d), on frames 0/30/45/179 of the
same renderer: see HANDBACK-FX-MAPS2 Round 3 and the table below.

Land turned to sea, final tree against the base tree (4426896d), same renderer and frames (px classified as sea in
the after frame and not in the before, of the pixels that changed):

| Case | f000 | f030 | f045 | f179 (rest) |
| --- | --- | --- | --- | --- |
| Damascus 9:16 | 0 | 0 | 0 | 0 |
| Greek fire 9:16 | 0 | 0 | 0 | 0 |
| Richat 9:16 | 184 (the PORTUGAL name, see below) | 0 | 0 | 0 |
| Amber 9:16 | 6 | 13 | 0 | 0 |
| Amber 16:9 | 7 | 37 | 0 | 0 |
| Route 9:16 | 0 | 23 | 23 | 23 |
| Route 16:9 | 0 | 2 | 2 | 2 |

The non-zero counts are name pixels, not land, checked on crops. Richat f000: the opening-only PORTUGAL base name
(dropped at rest in both trees, "made room for SENEGAL") is no longer set over its own reservoir (rule 2). The other
counts come from moved or retracked names and the route's stop plates.

Round-1 claims re-checked on the final tree:
- Route plate to the arc: 32.0 / 36.0 px on 9:16 and 35.0 / 37.0 px on 16:9.
- Amber 16:9: GULF OF FINLAND drawn.
- Amber 9:16: 73 px from the round-1 final (FINLAND named, ESTONIA tracked); Amber 16:9: 179 px.
- LEBANON to the plate: 32 px.
- Cyprus: drawn as cropped (9,405 land px in x 0-200, y 200-420); CYPRUS recorded as withheld.

## Round 4 (review MERGE-AFTER-FIXES)

- **F07 route.** The plate's reach from the legs is no longer a filter or a ranking key; both changed layouts and
  cost stop names. After the layout, a chosen name moves to its best place whose held plate clears the legs by its
  whole reach, but only where that costs nothing. The new place must be:
  - no nearer a leader;
  - no vaguer;
  - clear of the furniture, of every other name and of stacking;
  - with its plate inside the box.

  Otherwise the name stays. The neighbours keep `ROUTE_NAME_NB_AIR` off a stop's ink, as base; the home's name keeps
  it off the plate as drawn.
- **Own-lakes rule for base names.** It now checks the name's ink only, not its measure's ring: with the ring, the
  Egypt route's ISRAEL lost its base place and the far IRAQ was named.
- **Amber route, 9:16 (plated):** plate to arc 33.0 / 36.0 px; RUSSIA sits above the arc, clear of both plates.
- **Amber route, 16:9 (bare, as base):** ink to arc 36.0 / 42.0 px, the same as base. One treatment across ratios no
  longer holds: it was a by-product in round 1.
- **R4:** a base name is refused on a fragment only where its box meets the resting view (`fragment_refuses`).
- **R5:** only admin-0 countries are recorded as withheld (`admin0_nameable`).

## Round 5 (review R4-1, lander ruling)

The clearance post-pass never changes a stop name's size: one system across a route's stops outranks extra
clearance. It moves a name only to a qualifying place at the same size (`route_clearance_move`); otherwise the name
stays where the base layout put it. Evidence: `R5_route_916_size_before_after.jpg` (Amber route 9:16, cba647c4
against round 5).

| Amber route 9:16 | Base (b0f9bf35) | Round 4 (cba647c4) | Round 5 |
| --- | --- | --- | --- |
| KHOLAT SYAKHL cap height / ink width | 24 / 324 px | 22 / 306 px | 24 / 324 px |
| CATHERINE PALACE cap height / ink width | 24 / 390 px | 24 / 390 px | 24 / 390 px |
| KHOLAT SYAKHL plate to arc | 2.2 px | 33.0 px | 2.2 px (base place) |
| CATHERINE PALACE plate to arc | 5.4 px | 36.0 px | 36.0 px |
| RUSSIA ink to arc / to nearest plate | 12.4 / 11.8 px | 29.0 / 30.0 px | 21.2 / 20.6 px |

No place at 24 px clears the arc by the plate's whole reach for KHOLAT SYAKHL on this layout, so it keeps its base
place and its plate sits 2.2 px from the arc, as in base. RUSSIA now sits below the arc, still kept off both plates.

## Round 6 (revised lander ruling: legibility outranks one system, still one size per route)

- **Uniform size step.** A route's stop names share one size. The cost-free clearance move keeps a name at its size
  (`route_clearance_move`). Where a held plate still meets a leg, every stop's name takes the next size step
  together (`route_uniform_step`; the stops arranged again at that size alone, then the same move). That layout is
  kept only where every plate then clears the legs at no cost (no stop unnamed, vaguer or stacked; the hero's status
  the same). Otherwise the layout stays and the near-touch is logged. Evidence: `R6_route_916_uniform_step_before_after.jpg`.

| Amber route 9:16 | Round 5 | Round 6 |
| --- | --- | --- |
| KHOLAT SYAKHL cap / ink width | 24 / 324 px | 22 / 306 px |
| CATHERINE PALACE cap / ink width | 24 / 390 px | 22 / 370 px |
| KHOLAT SYAKHL plate to arc | 2.2 px | 33.0 px |
| CATHERINE PALACE plate to arc | 36.0 px | 37.0 px |
| RUSSIA ink to arc / nearest plate | 21.2 / 20.6 px | 29.0 / 30.0 px |

The Amber route 16:9 (bare names) is pixel-identical to round 4 (0 changed px): ink to arc 83.7 px nearest piece.

- **rr4 16:9 (test fixture).** Round 4's plate-reach keep-off for the home's name kept EGYPT out of its fill, so
  `country_spot` set it on the sea beside it with a leader (`R6_rr4_16x9_egypt_on_sea_before.jpg`, the synthetic
  fixture's rest frame) and the route drew where it must be declined.
  - The bisection was one switch: home keep-off off (`taken_home = taken_r`) makes the test pass.
  - Fix: the plate's reach is a preference only. Where it leaves the home's name no place in its fill, the base
    keep-off is tried in the fill before any place off its ground.
  - Result: EGYPT goes back to its fill; the name check refuses it (an island of the home without the site), and
    the route is declined as on int6.
