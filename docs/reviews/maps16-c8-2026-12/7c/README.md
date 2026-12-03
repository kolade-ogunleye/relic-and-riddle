# maps16 c8 round 7c: the r3 re-review findings F1 to F5

- **Code:** 8f1ce53a.
- **Measured** on the full 82-render corpus: the reviewer's 76 renders, plus LIECHTENSTEIN and SAN MARINO 16:9 in all
  three palettes.
- **Instruments:** the reviewer's r3 probe (probe.py, fields.py) and measure (rmeasure.py), copied into the maps16
  scratch folder, and a drawn-plate measure (platepx.py). platepx.py counts the view's country and sea edges inside
  each held plate's drawn box (plates.json `plate_box`).

## F1, step 1: every name ink on its flat ground (ratio as drawn, 6:1 wanted)
| ink | ground | default | second / second-colours |
|---|---|---|---|
| neighbour (MAP_NAME) | flat LAND_TINT | **5.64** | **5.34** |
| outside name (COUNTRY_OUT_FILL) | SEA_TOP | 8.52 | 8.59 |
| sea name (WATER_FILL) | SEA_TOP / SEA_DEEP | 5.97 / 6.47 | 5.17 / 5.47 |
| off-ground home name (GOLD_LIGHT) | flat LAND_TINT | 8.57 | 7.16 |
| home name, INK at 0.55 / 0.75 / 0.85 / 1.0 | flat HOME_TINT | 3.15 / 4.95 / 6.10 / 7.53 | 3.37 / 5.61 / 7.10 / 9.11 |

The neighbour ink falls short of 6:1 on its flat land in every palette; this pair is the cause of the second
palettes' edge step. PERU (Nazca 16:9, home ink at 0.85) stands 6.10 on the flat home fill. Its 3.04 L* step came from
the home relief round it, which is darker than the flat fill, not from the pair.

## F1 options, in the ruled order
- **(a) the land tint: TAKEN.** LAND_TINT (56,53,48) becomes (48,45,41). This is 0.85 of the old tint with its hue
  kept: the nearest step at which the flat fill stands 6:1 to the neighbour ink on both palettes (6.34 default, 6.00
  second).
  - brand.map_fill_problems, which includes the LAND/SEA separation, home/land 3:1 over the relief envelope and the
    casing, returns no problems on either palette.
  - The home stays the lighter land.
- **(b) the ink: not needed.** It would also pass: (195,188,174), 6.37 / 6.03, sea ink dE00 22.5 / 18.5. It is not
  taken, because (a) comes first and passes.
- **(c) not reached.**
- **PERU (the same class):** a land field's flat fill is now its own region as drawn in the 8 px ring outside the
  field. It moves only as far as the ratio needs. This is the "sea as drawn" rule applied to land.

## Marks (pass marks from the r3 rulings)
| mark | 399f37e2 (r3 review) | 7c tip |
|---|---|---|
| edge step, frame fields (408), max / count > 3 L* | 4.41 / 63 | **2.54 / 0** |
| edge step, base fields (18) | - | 0.93 / 0 |
| components per field | 1 | 1 (0 fields with more than one) |
| spread inside the field, as drawn | 0.0 | 0.0 |
| labels under 4.5 delivered (609 rows) | 0 | **0** |
| worst delivered (median / worst decile) | 5.07 / 4.88 | **5.07 / 4.88** (ARABIAN SEA, Kailasa 16:9 second) |
| field px outside its own region / fields over more than 1 id | 0 / 0 | 0 / 0 |
| LIECHTENSTEIN plate, drawn: under the plate / plate + ring | 54 / 303 | **0 / 0** (all 3 palettes) |
| SAN MARINO plate, drawn: under the plate / plate + ring | 44 / 128 | **0 / 0** (all 3 palettes) |
| bar plates, drawn box (scale box + scale_plate_grow) | Richat x4 0; Kailasa 189 (fallback); Colossi 53 (fallback) | Richat 9:16 x4 **0**; Kailasa 9:16 x3 **189** (ruled fallback, logged); Colossi 9:16 **53** (ruled fallback, logged) |
| scale bars lost against base | 0 | 0 (the same 5 omitted as at 7b, all omitted at base too) |
| runtime, 82 renders, 3 workers, poster-only | - | 4,522 s wall |

The reviewer's measure flags 6 renders with 3 changed px within 1 px of an id edge (Amber, Greek fire). This is the
same sub-visible feathering the r3 review already recorded.

## Pairs (half size; base | tip)
- `land_aswan169_secondcolours_base_tip.jpg`: the shifted land tint (int6 base | 7c tip).
- `land_crop_r3_tip.jpg`: LIBYA and SAUDI ARABIA, 399f37e2 above and 7c below.
- `liechtenstein169_7b_7c.jpg` and `sanmarino169_7b_7c.jpg`: the plates moved off the border and the coast (7b | 7c).
