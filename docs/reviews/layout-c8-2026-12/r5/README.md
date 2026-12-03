# Layout c8, round 5 (builder r5, 2026-12-01): revised F4, F3 by an enumerated construction set

Base 1a29f7ac; round 4 626c7417; round 5 commits 7d5e9527 (code) and the test and docs commits after it.
Measure: the reviewer's marker-colour method (C:\tmp\qf-scratch-c8\review-layout\, copied to
C:\tmp\qf-scratch-c8\layout\r5\: mk_social.py, analyze.py, compare4.py). Base renders are the reviewer's
`base_marker_<palette>`. The default palette is the measure and the second palette is the check. analyze.py adds
`clear_vis`, the share of the visible subject in rows 269..1580 (revised F4). No API call, no spend, no
third-party call.

Files in this folder:
- `cmp_default.txt` and `cmp_second.txt`: compare4 output, with every placement below 0.75x listed.
- `extra_counts.txt`: band tops, fallbacks, and Story copy inside the safe box.
- `cover_whatif.txt`: the cover what-if.
- `revert.log`
- `pairs\`: base | r4 | r5 triptychs at half size, on the marker renders.

## What changed
- **Story (revised F4).**
  - The photograph is full-bleed at the frame's own window (`story_window`: the base crop and scale), so the
    drawn subject is never scaled down.
  - The copy (text block and credit) stands on an ink zone that spans the frame's width from its edge.
  - There are two constructions, each with two quantised band edges, scored on the subject region's visible area:
    - `copy_top`: band edges (950, 1060);
    - `copy_bottom`: band edges (600, 470).
  - The far platform bar (top 269 px, reply bar 340 px) takes an ink fade when the region would leave more than
    10 % of its visible rows there.
  - The record is `zones.construction`, `constructions` (each one's score) and `bar_fade`.
  - The credit placement and the layout record use the subject as the frame shows it (its open rows).
- **Carousel and FB, single photo (F3).**
  - The photo zone picks one of two picture sizes, scored on the subject region's area in the zone's clear rows:
    - `zone`: the r4 held window;
    - `full`: the full-bleed slide's own covering size, as the base drew it.
  - The pick is recorded in `windows[].constructions`.
- **Two-photo split (F3).**
  - Each photograph is subject-held in its own window, the lower one clear of the band's fade (`split_held`).
  - This fixes the Nazca FB s06 loss.
- **`subject_region.Subject.share` (weighted, central region):** only the part of a box over the drawn picture
  counts. Before, a copy on ink outside the photo's open rows was given an extrapolated share.
- **CI (run 46776615503 red, 2 tests):** `test_masthead_tokens_change_the_complete_surfaces[carousel/facebook-
  plate.shade]`.
  - Since bca57806 a zoned slide's mark stands on ink and is never scrimmed.
  - The plumbing pin now runs on the unzoned slide (ZONED False).

## Counts (marker method), base -> r4 -> r5
| item | default | second (check) |
|---|---|---|
| placements | 99 | 47 (no FB base in second) |
| type/credit/masthead on subject (glyph share > 0.003) | 50 -> 1 (Story hook 0.014) -> **0** | 32 -> 0* -> **0** |
| visible subject px, carousel | 17.08M -> 12.69M -> **17.17M** | 16.37M -> - -> 16.35M |
| visible subject px, FB | 15.39M -> 11.19M -> **14.52M** | - |
| visible subject px, Story | 10.04M -> 0.51M -> **5.75M** | 10.88M -> - -> 6.02M |
| placements < 0.75x base | n/a -> 38 (38.4 %) -> **22 (22.2 %)**: Story 7, carousel 9, FB 6 | 17 (Story 8, carousel 9) |
| lost subjects (real) | 0 -> 1 (Nazca FB s06) -> **2**: the same photo, 1793272675 s02 (carousel + FB) | 1 (same) |
| Nazca FB s06 lower photo (cyan) | 51211 -> lost -> **81062 px** (1.58x) | - |
| Story: >= 90 % of visible subject clear of the bars | - -> - -> **12/12** (0.947-1.0) | 12/12 |
| Story: copy and credit inside the safe box | - -> 12/12 -> **12/12** | |
| band tops per ratio | IG 4 -> 2 -> **2** (900, 1080); FB 2 (747, 927); Story 2 used (950, 1060; copy_bottom never picked) | |
| fallbacks fired | - -> 0 -> **0** | |
| masthead, lowest after re-encode | 4.04 -> 6.97 -> **6.97** | 6.63 |

\* second r4: 0 on the re-rendered runs only. "Lost" excludes the reviewer's natural-cyan false positives: the
debate slide 1793272675 s07 draws no second photo, but its Earth picture has cyan.

## Not met, with the arithmetic (decided by trade-off order: gates > legibility > subject visibility)
- **Story reveals below 0.75x (7 of 12).**
  - The gates are: copy off the subject, copy inside the safe box, and 90 % of the visible subject clear of the
    bars.
  - Under those gates the visible subject is at most (1580 - ink foot) x 1080 px.
  - The ink foot (copy plus credit) measures 788-1028 px at the sequence's anchor.
  - Nazca reveal: the base shows 1.023M px, and 0.75x needs 711 rows at the subject's 976 px width. 1580 - 950
    gives 630 rows, plus about 40 in the fade, so it reaches 0.64.
  - Richat reveals: the subject fills the whole frame (base 1.48-1.62M), and 0.75x needs 1030-1125 rows. That is
    infeasible while any copy stands in the 269..1580 window.
  - Reaching the mark needs shorter copy (captype: legibility first) or a lander change to one of the gates.
  - The hooks pass at 0.78-1.32.
- **Carousel and FB below 0.75x (15).**
  - These are large subjects, and the stack takes about 45 % of the slide.
  - Text off the subject means the subject rows under the stack are hidden. The `full` size keeps base scale and
    `zone` keeps the region whole; the pick is the larger of the two.
- **Lost: 1793272675 s02 (ISS photograph).**
  - The labelled subject (0.43-0.53 x 0.79-0.90) lies outside the conservative central region (0.12-0.88), and the
    region is all the renderer knows (trust is "reviewed only").
  - r4 showed 984 px of it (0.078x).
  - Only a reviewed box can hold it.
- **Covers (item 4): not changed; 15 of 29 fill.**
  - All 14 unfit heroes lack a reviewed box.
  - The 9 landscape heroes cannot hold the central region in a 9:16 crop by geometry: 0.7 x 1.5 x 1920 = 2016 px
    is more than 1080 px.
  - The portraits (Aswan x3, Voynich, Tunguska) hold 0.925 of it, against a need of 0.98.
  - What-if (`cover_whatif.txt`): with the reviewer's labelled boxes taken as reviewed boxes, 19 of 29 fill.
    Aswan (0.35-0.98 tall) and Voynich still stay contained.
  - So 22 of 29 needs both reviewed boxes and a cover construction where the type's ink band may cover the lower
    part of a tall subject. That is a lander ruling (it trades the SUBJECT_WHOLE hold); this round has not built it.

## Pixel identity
- Covers, YouTube, end cards and end screens do not call the changed paths.
  - Their `subject_region` calls use a full-canvas out box, where the clipped share is unchanged.
  - Not re-rendered against 626c7417 this round: this is code-path evidence only.
- Changed by design:
  - zoned Story frames;
  - zoned single-photo carousel and FB slides (where `full` wins);
  - comparison slides;
  - layout records of zoned slides (the share is now clipped to the drawn picture).
