# Captype c8, round 11b-2: R11, one unit form per run across surfaces (2026-12-02)

## Root cause
Each surface drew the unit token its own source field carried. The signed stat card ("Est. >830 sq mi") feeds the
number card and the cover/YouTube badge in its short form. The prose fields (narration, so the captions and the
YouTube description, plus the title, slides, Stories, the thumbnail line and the post caption) are spelled. So
Tunguska drew SQUARE MILES on the cover and captions, and SQ MI on the number card. The copy round's
`house_units` only folded abbreviation variants (LBS -> LB). It never chose between spelled and abbreviated.

## Construction (one place decides; surfaces read it)
- `typography.run_unit_forms(narration)` decides the run's form for every unit in the table:
  - a unit the narration writes takes the narration's form. The captions draw the narration word for word, and
    the YouTube description quotes it, so that form is the only one every surface can carry;
  - any other unit is spelled, in the narration's metric spelling.
- `typography.house_units(text, forms)` draws it, keeping the drawn case. It uses the singular for one and before
  a noun ("144-FOOT"). A token that is already spelled is left as the writer spelled it (metre or meter).
- Readers:
  - `spoken_units`: every still (number card, carousel/FB slides, Story frames, thumbnail, cover/YouTube copy);
  - `publishable.run_units`: title, caption, first comment, YouTube title and description, carousel caption;
  - `multi_format`'s companion manifest.
- Fixed on the way: the 16:9 number card converted its figure without the narration, so Gol Gumbaz drew "(44 M)"
  on 9:16 and "(44 METERS)" on 16:9. It is now passed the narration.

## Trade-off (truth > legibility > fit)
- **Long form, not short.** A caption is the voice's own word, and the description quotes the narration. Making
  the run's form short would mean drawing "SQ MI" under a spoken "square miles", and that changes truth on the
  caption surface.
- **Every surface still fits the long form.** None refused it. The 9:16 and 16:9 number cards step down their own
  ladder in 5 of the 10 changed runs (figure px, 9:16 / 16:9, base -> tip):
  - Amber 1792790550, 1792801257, 1792805842: 207 -> 180 / 210 -> 190;
  - Gol Gumbaz 1793278143: 380 -> 340 / 300 -> 300;
  - Nazca 1792961797: 340 -> 250 / 300 -> 300;
  - Richat 1792778206: 190 -> 170 / 210 -> 180;
  - Tunguska, Richat 1792737039, Aswan x2: unchanged.
  - The smallest figure on the changed cards is 130 px at both base and tip.
- **Recorded, not changed:** the map scale bar is a dual KM/MI ruler legend in the cartographic short form. It is
  maps16's surface, and its plates are being reworked there. In the corpus, the 2 scale bars on record are in runs
  whose narration writes no km or miles figure, so 0 runs are mixed. It is left for the lander.
</content>
</invoke>

## Completion under the lander's rulings on round 11b-2 (2026-12-02)
- **Map scale bar: exempt, recorded** in the `run_unit_forms` docstring. A scale bar is a cartographic ruler: its
  KM / MI labels are the ruler's axis labels in both systems, not the run's prose form of a unit.
- **16 pins restated** with literal expected strings and a dated R11 note. Their conversion behaviour is pinned as
  before.
  - `test_sys_d2_spoken_spans.py`: 14 cases;
  - `test_bait_emoji_units_2026_10_29.py`: 2 tests, the Derinkuyu "280 FEET (85 METRES)" and the card's FEET and
    "85 METRES".
- **16:9 number card:** `render_stat_cards` hands it the raw cards and the narration, so it converts once, with no
  narration-less second pass.
  - Dropping the narration fails `test_r11_the_16x9_number_card_reads_the_narration` (POUNDS against LB).
  - Number-card plans are unchanged by the move (`fit_tip2` equals `fit_tip`).
- **Captions:** the reviewer's rr_collect (with graphic_clips) on 37 runs gives a delivered ASS md5-identical to
  11b-1 on all 74 files. The rr_judge (shared list) and extra10 summaries equal 11b-1's on both ratios.
- **Revert table:**

  | reverted | tests that fail |
  |---|---|
  | `spoken_units` no longer reads the decision | 12 |
  | `publishable.run_units` no longer reads it | 2 |
  | the narration dropped from the 16:9 card | 2 |

- **Pairs:** `pairs/`, the 9:16 number card's last frame, base on the left and tip on the right, at half size. They
  cover the 5 runs whose card steps down: Amber 1792805842, Amber 1792790550, Gol Gumbaz 1793278143, Nazca
  1792961797 and Richat 1792778206.
