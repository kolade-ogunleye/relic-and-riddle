# maps16 merge round: claude/freeze-int6 (with captype) merged into maps16 (2026-12-03)

Merge commit `314b3a2d` (parents: maps16 `8799280c`, int6 `c8e781ce`). Same corpus, harness, probe and measure
scripts as rounds 7c/7d (82 renders: 76 map/route jobs plus the 6 San Marino / Liechtenstein place renders, poster
frame), in the scratch folder `qf-scratch-c8\maps16\merge\` beside `r7c\`.

## Conflicts and how each was resolved
| file | hunks | resolution |
|---|---|---|
| `src/graphics.py` | 8 | maps16's logic on every hunk (map_floored, on_known_ground, the ring-air neighbour attempts, the two-row in-fill name), with captype's `role='label'` added to each of its `get_font` calls. The int6 side's held-plate-in-fill branch (`label_boost("country")` -> `_home_plate`) stays deleted: maps16 retired the c7 ladder and `_home_plate` (round 2, M2: `home_plate_plates` at the gate) |
| `src/graphics.py` | - | 2 more maps16 sites tagged `role='label'` (country_spot's two-row pass, home_plate_plates); the role lister now finds 0 untagged sites |
| `.github/ci_shard_timings.json`, `tests/test_qf135_ci_shards.py` | 3 | skip baseline 409 + 1 (maps16 N5, needs Natural Earth) - 16 (layout's retired then-and-now ids) = **394**; per-file rows and skipped ids of both sides sum to 394 |
| `tests/fixtures/type_sizes_observed.json` | 2 | regenerated with `tests/observe_render.py` on the merged tree (16 min, idle machine): every `graphics:` site equals maps16's fixture, every other site equals int6's |

No gate/legibility trade-off was needed: captype's role tag is a record (it does not change a size or a pixel;
`test_captype_c8_r7_font_roles`), so maps16's sizes and gates stand unchanged and every map name carries the label role.
SIZE_SITES needed no new line: maps16 had already declared its sites (`graphics:home_plate_plates` in round 2).

## maps16 measures, unchanged
| measure | round 7c/7d (811b6dce / 8799280c) | merge 314b3a2d |
|---|---|---|
| delivered contrast rows under 4.5 (rmeasure, min of median and worst decile) | 0 of 609 | **0 of 617** |
| worst delivered (median / worst decile) | 5.07 / 4.88 | **5.07 / 4.88** |
| edge step, frame fields: n / max / over 3 | 408 / 2.54 / 0 | **412 / 2.54 / 0** |
| edge step, base fields: n / max / over 3 | 18 / 0.93 / 0 | **18 / 0.93 / 0** |
| fields with more than one component; changed px outside own region | 0; 0 | **0; 0** |
| microstate plates (LIECHTENSTEIN, SAN MARINO x 3 palettes): edge px under plate / plate + ring | 0 / 0 | **0 / 0** (identical lines) |
| bar plates (plate corners): edge px under the drawn plate | Richat 9:16 x3 0; Kailasa x3 189, Colossi 53 (ruled fallbacks) | the same; the 2 new Roman 9:16 bar plates **0** |
| scale bars drawn / omitted | 77 / 5 | **81 / 1** |
| r7d CVD gate test (`test_r7d_the_land_tint_stays_apart_from_the_sea_under_every_vision_on_every_palette`) | pass | pass (CI 47162090152) |

The 8 more contrast rows and 4 more frame fields are the 4 scale bars now drawn (Richat 9:16 x2 and Roman 9:16 x2,
omitted at 7c) and Richat long 9:16's bar, now 200 KM bare instead of 500 KM on a plate; all 617 rows are 4.88 or more.

### What moved, and why
- 81 of 82 PNGs differ from 7c. On the clusters inspected (Amber, Greek fire, Kailasa, Liechtenstein), every difference
  is inside the scale bar (`amber169_scalebar_r7c_merge.jpg`: int6 sets the figure and its unit with a tighter gap,
  "100 KM" -> "100KM") or, on the second palettes, in the pin's accent tone (int6's accent rule). The maps16 measures
  above are equal, and no field, microstate plate or contrast row moved below its 7c value.
- The narrower scale figures let 4 omitted bars fit (5 -> 1 omitted).
- Aswan 16:9 (1792985912 x2, 1792993374, 1793056896): the bare bar (no plate) moved corner (ul -> ll on two runs)
  and now lies on the Red Sea coast: 41 and 88 edge px under its box + 21 px (`aswan1792993374_169_r7c_merge.jpg`).
  R8's keep-out rule covers bar plates only, so no gate fails. Attribution: int6 alone (c8e781ce, same harness)
  draws 1792993374 16:9's bar in the same `ll` corner at the same x (box 1473-1732), so the move comes from int6's
  scale-bar figures, not from the merge. Proposed as a post-merge row: extend the coast/border keep-out to bare bars.

## Map type: roles and sizes
Every map name font is tagged `label` (scale figures `data_label`, the scale graphic's figure `figure`). Sizes before
and after the merge are identical on all 37 `graphics:` sites of the registry observation (the fixture lists only
off-ladder sizes; label tokens are 27, 30, 34, 36 px). Map name sites:

| site | role | observed sizes at 8799280c | after the merge |
|---|---|---|---|
| country_name, country_name_place, country_plate, home_plate_plates | label | 28 | 28 |
| relief_base | label | 16, 19, 26, 42, 49, 51, 54, 60, 63, 65, 66, 68, 76, 77, 79 | the same |
| _place_name / _text (sized by callers) | label | 16, 42, 51, 65, 68 / 42, 51, 65, 271-304 | the same |
| _render_scale_wide / _render_scale_vertical | label / figure, label | 38 / 28, 35, 38, 76 | the same |

They are **not yet ladder tokens**: the captype rulings put porting the map ladders onto the token table in the
post-merge **maptokens** stream ("Map size ladders ... NOT captype's work"). Snapping them in this merge would change
every measured map gate above (gates and truth rank first), so the off-token sizes stay declared in SIZE_SITES and the
fixture, visible to that row.
