# FX-TYPE2 evidence (2026-12-04)

Base: claude/fx-type d48ff78d (int6 1de47495 + FX-TYPE). Tests: tests/test_fx_type2_2026_12_04.py. No API call anywhere
(the writer is stubbed); no board render (single cases only).

## S1 captions: the fit checked at authoring (ruling option c)
- s1_caption_fit_measure.txt: script_engine.caption_fit_findings on the board's caption fixtures (the narrations of the
  fixture runs), nominal timing (as at authoring) and the voiced words.
- Measured: 13 of 21 sentences of the four 9:16 fixtures are flagged at authoring (Gol 2/5, Tunguska 3/4, Amber 4/6,
  Voynich 4/6); the voiced words flag the same sentence counts. Richat is 16:9 (one-line bursts): not checked.
- No render changes: nothing in the caption build, dwell, sync or tiers changed, so there is no pixel pair.

## S3 stat slide
- s3_gol_stat_ig_fb_before_after.jpg (Gol Gumbaz 1793278143 slide 2, the board's copy, both copies, lower stack crop,
  half size): before IG figure tier 4 (213 px on 1440) with FT EXTERNAL DIAMETER inline, FB tier 2 (293 px) with the
  referent stacked; after both tier 4 (213 px), both FT + EXTERNAL / DIAMETER lockup.
- s3_richat_stat_unit_colour_before_after.jpg (Richat 1793272675 slide 5): AGO bone -> gold with MILLION / YEARS.
  Drawn standalone the Richat slide takes tier 0 on both copies (the board's 220 vs 255 px comes from deck context
  this single-slide draw does not have); the size fix is shown on the Gol pair.

## S11
- 16:9 myth card, real Richat copy: THE RICHAT / STRUCTURE IS / AN IMPACT CRATER (myth 80 px) ->
  THE RICHAT STRUCTURE / IS AN IMPACT CRATER (myth 68 px, floor 64). 9:16 unchanged. Line plan measured, no pixel pair.
- Cover hairline: the retired lower_third style's gold rule removed (no pixel pair rendered).
