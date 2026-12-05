# FX-MAPS2 (2026-12-04): maps by construction, panel-10 pre-read F07, F08, F09 remainder

Base: claude/fx-mapphoto at b0f9bf35 (the map renderer only; nothing in multi_format.py's locator slide). Renders:
single cases through the board's own renderer (docs/reviews/quality-fixes-2026-11/QF-35a/render_surfaces.py, real
run inputs; the route is the board's Catherine Palace to Kholat Syakhl stand-in). Each JPEG is before | after, half
size.

| Evidence | Finding |
| --- | --- |
| F08_amber_map_916_before_after.jpg | Amber 9:16 locator: FINLAND named (as on 16:9), ESTONIA tracked |
| F08_amber_map_169_before_after.jpg | Amber 16:9 locator: the reference |
| F08_damascus_map_916_before_after.jpg | Damascus 9:16: LEBANON off the site plate; the cut third of Cyprus gone whole |
| F09_richat_map_916_before_after.jpg | Richat 9:16: the Cape Verde islet cut by the left edge gone; the whole islets stay |
| F07_route_916_before_after.jpg, F07_route_169_before_after.jpg | Route: stop plates clear of the arc, RUSSIA clear of the plates, one treatment |

## Rules (src/graphics.py)

1. A landmass is shown whole or not at all (`edge_fragments`, `edge_sliver`, `EDGE_*`). The parts within 1 px of
   one another are one landmass (Cyprus is Cyprus, N. Cyprus's pieces and neutral ground). A landmass the frame's
   edge cuts (or touches within `EDGE_TOUCH_PX`, where its coast stroke is cut) is left out when what shows is a
   fragment: under 0.25 % of the frame, of a landmass no bigger than a quarter of the frame; or under half of a
   landmass under 5 % of the frame. A larger landmass (a continent's) always stays, so no sea is drawn where land
   is. Applied where the resting frame's ground is drawn (`relief_base`, on the resting view) and on the frame's
   country tables and masks (`_view_polygons`, `view_masks`), so names and records see the same land.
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
| Damascus 9:16 Cyprus | a third of the island at the left edge: 9,390 land px in x 0-200, y 200-420 | 0 (the island left out whole) |
| Richat 9:16 Cape Verde | the islet whose ring ends on x 0: 12 rows lit on column 0 (y 950-1060) | 0 |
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
- Kaliningrad: see above (the brief's item is wrong on inspection: not an island fragment).

## Round 2 (review R1: land turned to sea on the opening frames)

The base is every frame of the travel, so a landmass left out because the resting view cuts it was sea on the
opening frames too. The locator now draws the full base, plus a copy of the base without the landmasses the resting
view cuts. On each frame, a landmass is hidden only where that frame's view cuts it to a fragment
(`edge_hide_alpha`: 0 while it shows as more than a fragment, then fading to 1 over `EDGE_HIDE_FADE` 0.3 s). Its
base names follow the same rule. Each hidden landmass and each of its names is recorded (`EDGE_RULE`). The route
keeps the outright drop, because its view does not travel.

Land turned to sea against the base tree (4426896d), on frames of the same render:

| Case | f000 | f030 | f045 | f179 (rest) |
| --- | --- | --- | --- | --- |
| Damascus 9:16 | 0 px | 0 px | 0 px | 9,408 px (the cut third of Cyprus, hidden from 1.7 s, recorded) |
| Greek fire 9:16 | 0 px | 0 px | 0 px | 608 px (the Cyprus and Greek-island slivers at the edges, hidden from 1.8 s / 2.0 s, recorded) |
| Richat 9:16 | - | - | - | the Cape Verde islet cut at the left edge: 0 lit rows on column 0 (hidden from 2.1 s) |

Evidence: R1_damascus_916_frames_before_after.jpg and R1_greekfire_916_frames_before_after.jpg (frames 0, 30, 45
and 179, before | after, half size).
