# FX-INTEG review round 2 follow-ups G1 and G2 (2026-12-05)

The Reel's compact 9:16 scale graphic (src/graphics.py `_render_scale_vertical`). Base: claude/fx-integ 170064ac.

## G1: the omission ledger states only what the delivered drawing omits
- Cause: the compact layout's first pass (no foot band) could not place the landmark's figure and recorded
  "the landmark's figure 60 FEET" on the ledger. The second pass (`foot_band=True`) drew it in the foot-band legend,
  and the first pass's row stayed. The review card and the release gate would name a drawn figure as left out.
- Fix (the class, not the Colossi case):
  - `refusal.withdraw(surface, element)` takes a row back off the open ledger.
  - `graphics.withdraw_drawn_landmark`, called once the drawing's plates are final (after every re-layout), withdraws
    "the landmark's figure X" when the landmark's own figure plate (`ref_label`) draws X, and "the landmark NAME" when
    its name rows (`ref_name*`/`ref_note*`) draw NAME. Another plate with the same words (the subject block's figure)
    never withdraws the landmark's row. What is truly left out (the referent note) stays recorded.
- Measured on the Colossi dev run 1792952878 (its verified_script scale_fact and narration, drawn as make_all draws
  it, with its evidence and palette):

| ledger rows, 9:16 | before (170064ac) | after |
|---|---|---|
| the landmark's figure 60 FEET | recorded (false: the legend draws it) | withdrawn |
| the referent note MOUNT RUSHMORE HEAD, CARVED HEAD HEIGHT | recorded (true) | recorded |

- The drawn frame is pixel-identical before and after (difference bounding box: none): only the record changes.
- 16:9 is unchanged: there the landmark's figure has no place on the drawing (the line of meaning states it), so its
  row is a true record of the drawing and stays.
- Wieliczka 1792974672: ledger unchanged on both formats (no landmark row was recorded).
- Evidence: g1_colossi_9x16_ledger_before_after_half.jpg (last frame, before | after, with each ledger).

## G2: the refusal path is tested
- `scale_landmark_unnamed` had no test. With no place for the landmark (no referent block, no legend: beside or in
  the shaft, nor in the foot band), a synthetic height and depth fact on the compact form raise LayoutError
  `scale_landmark_unnamed` after the foot-band pass was tried, and write no clip or sidecar. make_all holds it
  (layout_holds code `scale_landmark_unnamed`) and ships no scale graphic. The 16:9 form is not refused.
- No product change for G2 (the path existed; the real facts never reach it).

## Tests
tests/test_fx_integ_2026_12_05.py (8). On 170064ac the three G1 tests fail; the five G2 tests pass (a test gap).
