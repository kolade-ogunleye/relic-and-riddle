# FX-TYPE2 evidence (2026-12-04, round 2)

Base: claude/fx-type d48ff78d (int6 1de47495 + FX-TYPE). Tests: tests/test_fx_type2_2026_12_04.py. No API call anywhere
(the writer is stubbed); no board render (single cases only).

## S1 captions: one targeted edit at authoring (lander round 2)
- s1_caption_fit_measure.txt: script_engine.caption_fit_findings on the board's caption fixtures (their narrations),
  nominal timing (as at authoring) and the voiced words. Flagged forms: one-word rows and proper names split across
  rows or bursts (the 8.0 anchors); a closed-word burst end is not flagged.
- Measured: 13 of 21 sentences of the four 9:16 fixtures flagged (Gol 2/5, Tunguska 3/4, Amber 4/6, Voynich 4/6),
  the same as round 1: the two sentences with a closed-word end (Tunguska "TIME, NEAR |", Voynich "WHERE THE MOST |")
  also carry a one-word row or a name split. A flagged passed draft costs ONE surgical edit call (no redraft); the
  counts before and after are recorded on the payload (caption_fit). No render change, so no pixel pair.

## S3 stat slide
- s3_gol_stat_ig_fb_before_after.jpg (Gol Gumbaz 1793278143 slide 2, the board's copy, both copies, lower stack crop,
  half size): before IG figure tier 4 (213 px on 1440) with FT EXTERNAL DIAMETER inline, FB tier 2 (293 px) with the
  referent stacked; after both tier 4 (213 px), both FT + EXTERNAL / DIAMETER lockup.
- The unit colour change (AGO gold) was reverted in round 2 (ruling 8 stands: the dimension word bone); its pair is
  deleted.

## S11
- s11_richat_myth_169_before_after.jpg: the 16:9 myth card, real Richat sheet copy, board ground (last frame, half
  size): THE RICHAT / STRUCTURE IS / AN IMPACT CRATER (myth 80 px) -> THE RICHAT STRUCTURE / IS AN IMPACT CRATER
  (68 px, floor 64).
- s11_richat_lower_third_cover_before_after.jpg: the Richat cover in the retired lower_third style (the board's Richat
  run's recorded style) on the fixture still, half size. FORCED: the AI disclosure is switched on over a real photo to
  show the badge form. Before: the gold hairline over the kicker and the one-line label with its separator; after: no
  hairline, the two-line label (the one cover form, lander ruling).
