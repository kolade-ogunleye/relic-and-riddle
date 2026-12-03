# Captype c8, fix round F1: the scale graphic reads the run's unit decision (2026-12-02)

Finding F1 (REVIEW-captype-c8-r3): `graphics.render_scale` and the carousel's scale slide drew FT / M while the run said FEET.

## Construction
- `render_scale(..., narration=)`; `make_all` and `multi_format.current_poster` pass the run's narration. Both cache keys carry it.
- `graphics.scale_run_form` is the graphic's one reader of `typography.run_unit_forms`. Every drawn unit token passes it
  where its text is made: the heading figure and conversion, the landmark and subject labels, the rulers' zero and floor
  marks, the bracket note and the line of meaning. The operands and the arithmetic keep FT / M, so no number changes.
- `figure_gate` reads FEET / METRES / INCHES as ft / m / in (`_length_word`). No rule changed.
- A landmark line of meaning sits on one row, so the row with its figure names it. The ladder steps to 32 px (9:16)
  or 30 px (16:9) only when a band size would split that line. This also fixes base's 16:9 Aswan gate fault
  ("about 305 ft tall." unnamed).

## Measures (dev corpus, 49 runs, 54 run-units; `unitforms_f1.py` adds the scale surfaces from `scale_runs.py`)
- Mixed run-units: base 691c9bc5 **3** (Colossi ft, Aswan ft, Wieliczka m: all on the scale surfaces), tip **0**.
- figure_gate on the scale graphic (9:16, 16:9, slide drawing), 3 runs with a scale_fact: base has 1 graphics fault
  (Aswan 16:9); tip has 0. Colossi's 2 headline faults ("720 TON" title/thumbnail) are run-wide and the same at base.
- The slide drawing was rendered at 920x1000 with diagram_label_floor(1080), not the live art box.

## Cost, recorded
- Colossi 1792952878 9:16: "60 FEET" is wider than "60 FT", so the landmark figure has no clear place. The comparison
  "is nearly the same height" is withheld (recorded on the ledger). Base drew it. Gate passes. Not fixed in F1.
- Aswan 9:16 line of meaning: 34 -> 32 px. The ruler's zero reads "0 FEET" at the ruler's unit gap.

## Pairs (`pairs/`, half size, base left, tip right)
Aswan 1792993374 and Wieliczka 1792974672: 9:16, 16:9 and the slide drawing.

## Completion under the lander's rulings on F1 and "F1 CI" (2026-12-02)
- **Ruler tick marks keep the short form.** The zero, the steps and a depth's floor mark (`floor_figure`, "ABOUT
  327 M") are axis labels, exempt like the map scale bar. The counter skips the `ruler*` and `floor_figure` elements.
  Aswan 9:16 draws "0 FT" again.
- **The 9:16 line of meaning's step under its band** is the label role's token tier, 30 px at 1080 wide (not 32).
  On 16:9 the step is 30 design px, off the wide tier of 34. That size is declared in `brand_system.SIZE_SITES` for
  the maptokens row.
- **Colossi 1792952878 9:16.** The landmark's figure "60 FEET" steps down from 28 px to the 27 px label floor and is
  placed there. Its name has no place, so the line of meaning states it, as at base. The comparison "is nearly the
  same height." is drawn.
- **Measures at the tip** (scale graphics re-rendered, `scale_runs.py`):
  - mixed run-units: 54, base **3**, tip **0**;
  - figure_gate graphics faults over 3 runs x 3 variants: base 1 (Aswan 16:9), tip **0**;
  - Colossi's 2 run-wide headline faults ("720 TON") are the same at base.
- **Delivered captions:** the reviewer's collector at 665ebac2 gives 74 .ass files, md5-identical to 11b-2's.
- **Pairs** (`pairs/`) are re-rendered from the tip with the ruler exemption.
