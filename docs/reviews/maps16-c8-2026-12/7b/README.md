# maps16 c8 round 7b: one even field per label (R3 + R4), borders and coasts kept out of plates (R6 + R7)

Code: 56eef939 (construction), 0b236a74 (two more guard tests). Base: claude/freeze-int6 at 1a29f7ac.
Re-review tip: 6f5a3741 (the R3 + R4 findings). Corpus: the reviewer's 76 renders, plus LIECHTENSTEIN and
SAN MARINO 16:9 in each of the three palettes. Scratch: the maps16 round7b and r7bc folders.

## Step 1: label ink against the flat fills, as drawn (ratio target 6:1)
| ink | SEA_TOP | SEA_DEEP | LAND_TINT | HOME_TINT |
|---|---|---|---|---|
| default sea name (110,155,166) | 5.97 calm | 6.47 flat | 4.01 | 1.26 |
| default neighbour name (184,177,163) | 8.52 flat | 9.24 flat | 5.73 calm | 1.13 |
| default home name INK | 1.07 | 1.02 | 1.58 | 8.00 flat |
| second / second-colours sea name (110,136,166) | 5.17 calm | 5.47 calm | 3.26 | 1.85 |
| second / second-colours neighbour name | 8.59 flat | 9.09 flat | 5.42 calm | 1.11 |
| second / second-colours home name INK | 1.02 | 1.04 | 1.61 | 9.70 flat |

**Root cause of R3.** The second palettes' sea name cannot reach 6:1 on any ground: its cap is black. The old calm
scaled the sea under each word toward that cap, which drew a black cloud, split per word.

**Root cause of R4.** The home name's lift followed the relief up to its 90th percentile, which left pale patches.

## Construction
- **The field.** Each label (every row of it) gets ONE rounded field built from its box. It is padded by the ring's
  reach, feathered, and clipped to its region; the largest piece is kept.
- **Its tone.** Inside the field the ground is the region's flat fill wherever that fill stands 6:1 to the name.
  Otherwise the field takes the palette's calm tone for that ground, which is never past the ground's own darkest
  (or lightest) flat fill. On the second palettes, the sea field sits at SEA_DEEP's level.
- **Deleted.** The glyph-shaped footprint, the per-pixel cap and lift, and LABEL_GROUND_LIFT_PCT.
- **Scale-bar plates** (on their own plate and at the legend corner) cover no border and no coast; an islet's coast
  under the feature floor counts. The ruled fallback is the place that covers the fewest of those px; it is
  recorded as corner `fallback-*`.
- **Off-ground held plates** (microstates) sort water first, then by the border and coast px they cover.

## Measured
| mark | result |
|---|---|
| connected field components per label | 1, every field in 82 renders |
| L* p95 - p5 inside the field (drawn ground, alpha 1) | 0.0 |
| field px on a drawn boundary (25-render subset: every second-palette render, the route, Aswan, Kailasa, Richat, Odessa) | 0 of 172 fields measured on the frame's regions (the 458 fields drawn into the base are clipped to their own country) |
| labels under 4.5 delivered (reviewer's measure) | 0 of 570 map rows; worst 4.88 |
| Richat 9:16 bar plates (4 runs) | 0 border/coast px |
| Kailasa 9:16 bar plate (3 palettes) | ruled fallback: plate-ul, 342 px (every place covers a border or coast) |
| Singing Colossi 9:16 bar plate | ruled fallback: plate-ll, 112 px |
| LIECHTENSTEIN, SAN MARINO 16:9 plates (3 palettes) | 0 border/coast px under the plate and its ring |
| scale bars lost | 0 (the tip omits a subset of what the re-review corpus omits; Richat 740961_long 9:16 gains its bar) |

### Stain (the reviewer's stain_any: px darkened under 0.8 x base, base = int6)
| palette | re-review tip (6f5a3741) | 7b tip |
|---|---|---|
| default, 148 rows | 69,262 px, max 6,406 | 67,502 px, max 4,513 |
| second, 21 rows | 219,448 px, max 37,359 | 193,501 px, max 32,541 |

On the second palettes the measure still counts the sea field. The field is uniform at SEA_DEEP's level, about
2.5 L* under SEA_TOP, so it reads as a soft, even plate rather than a cloud (`gulf_crop_base_r2_tip.jpg`). This is
the ruled calm tone; the measure's 0.8 luminance ratio counts any even field darker than the sea it replaces.

## Pairs (half size, base | tip; crops stacked base / re-review / tip)
- `russia_route169_default_base_tip.jpg` and `russia_crop_base_r2_tip.jpg`. Base drew RUSSIA on a held INK plate;
  the tip draws it on one even home-fill field.
- `redsea_aswan169_secondcolours_base_tip.jpg` and `redsea_crop_base_r2_tip.jpg` (re-review above, tip below). Base
  did not draw RED SEA on second-colours: on its delivered frame it read 1.80, and its halo ladder followed.
- `gulf_finland169_second_base_tip.jpg` and `gulf_crop_base_r2_tip.jpg`.
- `kailasa916_default_base_tip.jpg`: the bar's ruled fallback.
