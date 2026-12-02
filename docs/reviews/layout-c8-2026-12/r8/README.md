# Layout c8 round 8 (2026-12-01/02): retire the then-and-now place search; split slides under the zone rule; panel_measures

Base for counts 1a29f7ac; r7 tip 0e7df6bc; r8 code ce1922d1 + e05f557b, tests b97b44d0 + 54ecb85c + c29e2dd2 + CI-timings commit.
No API call, no spend, no third-party call, no production write. Scratch: C:\tmp\qf-scratch-c8\layout\r8\.

## 1. Then-and-now place search retired
- `git grep THENNOW_BAND`: **0** hits. src/then_now.py: 805 lines net out (the place search in render(), and the glow, shade,
  paper-gate, plate-tier, side and group helpers only it used; reachability measured from every non-test caller,
  reach2.py). render() is the band renderer.
- Also fixed: pane_records' `panes` argument was shadowed by a local of the same name, so the band panes it was given
  were never read (it fell back to panel_box). Records only; no pixel changes.
- Tests: 64 test functions (92 CI ids with params; the file test_thennow_paper_2026_11_04.py whole) and 1 helper deleted.
  The lander's "37" was round 7's restated count; CI 46824748648 named 92 ids (the glow/shade/paper helpers' own unit
  tests go with the helpers), and 4 real-run tests skipped on CI read the same deleted records. Restated (dated, in
  place): test_freeze_r8_rules (2), test_freeze_r8_rules2 (1), test_qf35a_role_tokens (2); CI timings baseline 409 -> 393
  (16 skipped ids of deleted tests; test_qf135_ci_shards).
- Renders: the 4 then-and-now clips (Roman, Memnon; 9:16, 16:9) are **byte-identical** to round 7 (4 MP4 + 4 last frames).

## 2. Split slides under the zone rule (Gol Gumbaz 1793278143 s02)
Construction (src/multi_format.py `_split_zoned`, `_zone_edge`): every split archetype (editorial_split, blueprint,
comparison, colossal_stat) probes its stack first and keeps its first band position (the 675 split) while the stack's
top ink is at or under the photograph's foot (SPLIT_GAP 0: the split's fade lies above the foot). A stack outside the
content lines (ZONE_LADDER: debate, colossal_stat) takes its own scale ladder down to clear it; else the one ruled
fallback, photo_zone_shrunk. Recorded in lay.meta["zones"] (mode "split"). The full-bleed zoned path uses the same
_zone_edge (byte-identical).
- Decision (trade-off order): SPLIT_GAP 0, not ZONE_GAP 24. Real two-line-frame content stacks sit 9-25 px under the
  foot (Richat 1793272675 s05: 25); ZONE_GAP would shrink those zones and add band tops (CD3) for no subject gain.
- Cost: the Gol Gumbaz figure lockup is set one or two ladder rungs smaller (pairs/).

| slide | stack top r7 -> r8 | photo foot | covered share r7 -> r8 | drawn subject (record, central [0,152,1440,842/747]) |
|---|---|---|---|---|
| Gol Gumbaz 1793278143 carousel s02 | 745 -> 928 (ladder) | 900 | **0.049 -> 0.0** | 0.951 -> 1.0 clear; photo pixels changed only where the old type stood (x 69-661, y 698-892) |
| Gol Gumbaz 1793278143 FB s02 | 745 -> 801 (ladder) | 747 | **0.0012 -> 0.0** | 0.999 -> 1.0; changed px only y 745-746 |
Not in the labelled marker set, so no marker-pixel numbers exist for this run; the photo zone is otherwise byte-identical.

Corpus (split_corpus_r7_r8.json; every carousel and FB slide of every dev run with recipes, real mode, r7 vs r8 trees):
98 slides, **96 byte-identical**, the 2 above changed; 50 split slides, **0** with the stack above the foot, **0** over 0.02
(r7: 1); band tops carousel 900/1080, FB 747/927 (split 900 / 747); fallbacks **0**.

## 3. No regression and panel_measures
- Marker renders (the reviewer's marker-colour method): carousel+FB default **76/76** and second **76/76** byte-identical
  to round 7 (cmp_carousel_fb_*.txt), so type on the labelled subject 0, exceptions 15 (13 drawn smaller + Richat
  1793272675 s02 ISS, carousel and FB), masthead 6.97 / 6.63 are round 7's values unchanged; analyze.py on r8 equals r7's
  an_d.json in every pixel field (only the new zones record differs).
- Owned render (render_surfaces, 9 jobs): 77/79 images byte-identical to r7; the 2 changed are Gol Gumbaz s02 above.
  End-card/end-screen records reused from r7 (end_card.py untouched).
- panel_measures (panel_measures_owned.json): **88/88 measured, 88 at 9.5 on AD3 and CD1, 0 at 8.0**.
