# Captype c8, round 9 (2026-12-02): lander rulings on round 8

Base e4426e39 (round 8). Commits 80f5d2dc (caption_dim margin), 06077b98 (masthead light ink, waiver removed),
f5b1260d (YouTube kicker bounded; monument cover records shortening), bd60bbf2 (test fix). No .env, no spend,
no network except the CI push and `gh`. LF only, no stash.

## 1. caption_dim margin (pass mark: accent-vs-dim beats bone-vs-dim by >= 1.0 dE00 in every palette)

Rule (`brand.CAPTION_DIM_ACCENT_MARGIN = 1.0`): where dE00(accent, dim) < dE00(bone, dim) + 1.0, the dim moves toward
the grey of its own luminance by the least 1 % step that gives the margin (its contrast on the plate stays >= 5.0).
Grey reaches the margin, so the accent's lightness was **not** moved. The accent (75, 191, 244) keeps 9.20 on INK and
8.41 on INK2.

| palette | dim r8 | dim r9 | grey step r8 -> r9 | on plate | bone/dim | dE00 bone-dim | dE00 accent-dim | margin r8 -> r9 |
|---|---|---|---|---|---|---|---|---|
| default | (160, 154, 143) | unchanged | 0 -> 0 | 5.004 | 2.40 | 21.10 | 25.92 | 4.82 -> 4.82 |
| second | (151, 157, 160) | (154, 157, 158) | 0.44 -> 0.73 | 5.062 | 2.29 | 20.33 | 21.44 | 0.016 -> 1.10 |
| second-colours | (151, 157, 160) | (154, 157, 158) | 0.44 -> 0.73 | 5.062 | 2.29 | 20.33 | 21.44 | 0.016 -> 1.10 |
| third | (162, 156, 128) | unchanged | 0 -> 0 | 5.001 | 2.48 | 21.79 | 29.36 | 7.57 -> 7.57 |

The full grey-step sweep is in `probe_dim.py` (output in the hand-back); full grey gives 1.93 for the second palettes.
The default already had the margin, so its caption pixels are unchanged. Tests: the parametrised palette test now asserts
the margin; `test_the_evidence_palettes_hold_the_accent_margin_by_construction` pins every evidence palette's margin
(>= 1.0); `test_a_margin_under_one_de00_is_refused` checks that round 8's 0.016 dim is a problem.

## 2. masthead-palette check: no waiver, bar 5.6

**Root cause (which pair gives 5.49).** On BRIGHT_STRESS the name runs from near white onto the dark part (level 40).
Bone cannot reach the gate there (5.16 with every ruled step), so the light variant carries it: the name in **INK**
on the **bone lift**, which is capped at scrim.masthead_peak 0.60. Its worst glyph sits over the dark part, where the
lifted ground is 0.6 x BONE over 40. The red/blue swap makes INK lighter, (18, 14, 11) with Y 0.0047 against the
default's (11, 14, 18) with 0.0043. It also makes BONE dimmer, (226, 237, 243) with Y 0.831 against 0.850, so the
lifted ground is darker. Swap test on the stress ground (`probe_mh.py`):

| palette | INK on the BONE lift, best |
|---|---|
| second as is | 5.49 |
| second, default INK | 5.53 |
| second, default BONE | 5.58 |
| second, both default | 5.62 |
| default | 5.62 |

Neither role alone explains it: both swapped roles lose about half each.

**Construction** (`masthead.light_ink`, LIGHT_GROUND_MIN's note): the light variant's name colour is
masthead.colour_light (INK), moved toward black in linear light (hue kept). It moves by the least amount that lets it
reach `contrast.masthead_palette` (5.6, the gate + 0.1, new GATES token) under the full lift on every stored light
ground (near white, bright stone, stress). The lifted ground does not depend on the ink, so the needed luminance is
computed from the reading, Y' = (Y + 0.05) x r / 5.6 - 0.05. The result is then checked, rounded down in 8-bit.
Grey-first does not apply here. Of the two levers, the ink (the text only) changes the picture less than a whiter lift,
which would repaint the photo's top band. Probe `probe_mh2` (scratch): ink x0.6 gives 5.67; a lift to white gives 6.25
but repaints the band.

| palette | light ink | stress best (line) | drawn | palette_problems |
|---|---|---|---|---|
| default | (11, 14, 18) untouched | 5.62 | 5.55 | exempt (as before) |
| second | (18, 14, 11) -> (14, 11, 8), factor 0.767 | 5.49 -> 5.61 | 5.53 | [] |
| second-colours | same | 5.49 -> 5.61 | 5.53 | [] |
| third | (26, 11, 6) untouched | 5.75 | 5.54 | [] |

The check now fails when the best reading is under 5.6 (it was: not shown). **Waivers removed:** `masthead_palette`
in EVIDENCE_WAIVERS for second and second-colours. Every evidence palette validates with no masthead waiver.
**Note for the lander:** the DRAWN ratio stays the planner's least treatment that reaches the gate (5.53 / 5.55 on
this ground; margin_short recorded, MARGIN 6.0). That rule is unchanged and governs the default too. The 5.6 is the
palette's capacity, not the drawn value. The stacked form (a note, never a refusal) moves from 4.94 to 5.05.

## 3. _kicker_font and taglines

**Caller search:** `_kicker_font` has one caller, `youtube_thumbnail.render` (the F20 headline fill). Tests call it
directly in test_heading_r7 and test_type_r8. **Reachable:** yes. `probe_kicker.py` renders
{line1 "SAHARA EYE", line2 over the word budget, eyebrow "DESERT ANOMALY"}. line2 is dropped
(headline_lines_dropped), and the eyebrow is offered as the kicker, so `_kicker_font` is called. So it is **bounded**
to its token TYPE["wide"]["kicker"] = 40 (QUAL_PX deleted, no other user). At 40 px its cap is 28 px, which is
2.45 px at 168 px wide, under LINE_FLOOR 7. So on YouTube it is never drawn: every reach records
`headline_fill_dropped`. It no longer grows to about 114 px. It was not drawn on the 36-run corpus before either.

**Taglines (`tagcount.py`, 36 dev runs, Reel cover + grid as the offtoken collector renders them):** 36 taglines
drawn, all at 40, **0 shortened**. The longest relative to its room (`tagroom.py`, approximate face) is "ABOUT 7,000
RESTING SOULS" at 0.73, then "WHY EGYPT WALKED AWAY" at 0.69 and "DISMANTLED IN 36 HOURS" at 0.66. Original ->
drawn is identical for all 36. **Visibility fix:** the monument cover dropped `_tagline_lines`' and
`_eyebrow_lines`' shortened flag (`_`). It now records "tagline" / "eyebrow" in `lay.shortened`, as `_rows` does for
the other covers (record only, no pixels).

## No-regression

- Pixels (`pix8.py`, Story frame 1 + Reel cover + YouTube on the 7 round-8 runs): default, round-8 `pix_after2` vs
  tip: **21/21 identical**. second-colours, e4426e39 (git archive) vs tip: **21/21 identical**. The light variant's
  ink and the dim are not drawn on those stills: the dim is a video caption colour, and the light variant is not the
  masthead chosen on these heroes.
- Caption table, dev-run counts and CI: in the hand-back (HANDBACK-captype-c8.md, round 9).
- Caption table (`corpus.sh`, 37 runs, tip code): r9.judge916 / judge169 / extra916 / recs916 / sync_r9
  **byte-identical to round 8** (0/0 defects, 0 sync late, 0 not on screen).
- Dev-run counts (`judge_runs_all.json`; round 8's deck, Story and Facebook collections plus the Reel cover, grid and
  YouTube re-collected on the tip, `c_cov`): 542,145 draws, **untagged 0, off-token open 0, colour 0**, ruled 3,835,
  word space 0, refused 4: identical to round 8.
