# captype c8, round 6 (lander rulings on round 5): CI and no-skip, the accent token retune

Tree: `claude/freeze-captype-c8`, round-5 tip 46e60370 -> round 6. Base 1a29f7ac. Tools in this folder (copies of
the stream's scratch folder `captype/r6/`): `probe6.py <tree> <out> <brand> <dev checkout>` (production's deck entry, Gol
Gumbaz jobs_social; every plate drawn in the palette's accent swept over 24 vertical offsets after the platform
re-encode), `sweep_table.py`, `skipdiff.py`, `pixdiff.py`, `pairs6.py`.

## 1. CI and skips
- Run 46797152133 (60805b32): **green on all 8 shards** (and the `test` job). The observed-sizes test
  (`test_brand_system_r4`, shard 6) passed, so CI reported no new observed size for the referent lockup: nothing
  to declare.
- Skips by name (`skipdiff.py`, every `shard-*/junit.xml` from `gh run download`): base run 46617589580 409 skipped of
  12924; 60805b32 409 skipped of 13075. **New skips: 0. Skips gone: 0.**
- Run 46804905007 (fc6643cd, the retune) failed shards 4 and 6 on the identifier tests: the round-5 evidence tool
  `round5/probe_f4.py` carried a local checkout path. Fixed in 4b27dfdd (the dev checkout is an argument). The
  round-5 tip's own run 46800458139 carries the same failure.

## 2. The accent token (lander design ruling on round 5, F4)
Rule: a palette's accent meets the block family's drawn bar, target x block.encode_margin = 7.0 x 1.2 = **8.40**, on
every ground it is drawn on: the opaque block **INK** and the split panel **INK2** (the deck's text grounds;
`render_surfaces.ACCENT_GROUNDS`). Where it is short, the accent is retuned by HLS lightness only (hue and saturation
kept), to the least step that meets the bar (`render_surfaces.accent_to_bar`, built into `second_brand`).

| palette | accent | INK | INK2 | HLS (h deg, l, s) |
|---|---|---|---|---|
| default (unchanged) | GOLD (242, 182, 48) | 10.60 | 9.74 | 41.4, 0.569, 0.882 |
| second / second-colours, round 5 | (48, 182, 242) | **8.32** | **7.60** | 198.6, 0.569, 0.882 |
| second / second-colours, round 6 | **(75, 191, 244)** | 9.20 | 8.41 | 198.8, 0.626, 0.885 |

The palette's INK is (18, 14, 11), INK2 (30, 24, 21). The 0.26 deg hue shift and the 0.003 saturation shift are 8-bit rounding. One lightness step
less (l - 0.004) is short of 8.40 on INK2 (pinned in the test). Roles that follow the token: `GOLD`,
`kicker.colour`, `figure.colour`, `GLOBE_LIMB` (aliases). GOLD_LIGHT, GOLD_DIM and GLOBE_HOME are their own tokens
and are not touched. The default palette has no change: `accent_to_bar` returns its input when the bar is met, and
the second palettes are built only in the evidence tool `render_surfaces.py`. `git diff 46e60370 -- src` is empty.

The brand's configure check `caption_dim_problems` refuses the second palettes, as it did before the retune: dE00
18.5 for the accent against 20.1 for bone. The value is the same for the old and the new accent. It is pre-existing,
and the renders configure with validate=False, as before.

## 3. The 24-offset pass mark (probe6.py; the slide moved down 0..23 px, then 960 px, q70, 4:2:0)
Every plate drawn in the accent, on every IG and FB carousel slide (20 plates per palette).

| palette | plates | any offset under 4.5 | worst offset | slide-02 kicker IG / FB (min-max) | slide-02 FT IG / FB | slide-02 144 IG / FB |
|---|---|---|---|---|---|---|
| default | 20 | 0 | 5.23 | 6.10-6.58 / 5.76-6.15 | 5.23-5.50 / 5.30-5.61 | 6.40-6.60 / 6.49-6.66 |
| second | 20 | 0 | 4.63 | 4.92-5.18 / 5.44-5.72 | 4.63-6.11 / 4.63-6.11 | 5.71-6.09 / 5.71-6.09 |
| second-colours | 20 | 0 | 4.60 | 5.30-5.61 / 4.96-5.41 | 4.60-4.81 / 4.70-4.88 | 5.42-5.66 / 5.63-5.85 |

Round 5, second-colours (FB): kicker 4.43-4.89 (2 of 24 under), FT 4.34-4.59 (20 of 24 under). The per-plate rows
are in the stream's scratch folder `captype/r6/probe_r6_<palette>/sweep_all.txt`.

**Production's deck entry, the re-encode log** (`under 4.5:1 after a platform re-encode`), per palette:
- default: header_brand only, as in round 5. No kicker or stat failure.
- second: header_brand only. The round-5 'kicker' + 'stat' line and the 'stat' line on slide 02 are both gone.
- second-colours: header_brand only. The round-5 'kicker' + 'stat' line on slide 02 is gone. Base's 'stat' is gone too.

header_brand is in base in all three palettes; it is out of this round's scope.

## 4. Pixels (pixdiff.py, round 5 -> round 6, the same 16 surfaces)
- default: **16 of 16 identical**.
- second, second-colours: 16 of 16 changed. The changes are the accent's own pixels and their encode ringing, 78-100 %
  within 3 px of an accent-hued pixel. The rest is ±1 on INK beside the accent marks.
- S1 holds: the dome and the photo window are clear above the kicker in every palette (`stills/`).

Surfaces whose pixels change, in the second palettes only: every surface that draws a role that follows the token.
`git grep` lists these users: art_direction, audience_chart, callouts, colour_vision, cover_design, design_cards,
end_card, graphics (maps: GLOBE_LIMB, timelines, scales), image_gen, masthead, multi_format (carousels, stories),
plate_form, substrate_compositor, then_now, timeline_dense, video_composer (the captions' active word), visual_engine,
youtube_thumbnail. Rendered and measured this round: the Gol carousels (IG, FB) and stories.

## Stills (half size)
`stills/gol_slide02_{ig,fb}_{default,second,second-colours}_r5_r6.jpg`: slide 02, round 5 | round 6.

## No-regression (the round-5 table, 37 dev runs, corpus.sh: rv_judge, extra.py, records, rv_sync)
Every output file is byte-identical to round 5's: `r6.judge916.txt`, `r6.extra916.txt` and `r6.recs916.txt` against
`r5.*` (cmp). The judge169 summary line and the sync's late and unseen lines are identical too.

| measure | round 5 | round 6 |
|---|---|---|
| bursts under 0.8 s, 9:16 / 16:9 | 0 / 0 | 0 / 0 |
| figure/unit splits | 0 | 0 |
| closed-word burst ends | 5 | 5 |
| composer_line_defect | 0 / 0 | 0 / 0 |
| closed-word row ends | 0 | 0 |
| words alone (one-word rows + one-word bursts) | 137 | 137 |
| one-word rows | 94 | 94 |
| one-word bursts | 43 | 43 |
| A/V sync late / not on screen | 0 / 0 | 0 / 0 |
