# Candidate 10, CI fixes (groups B and C), 2026-12-05

CI run 47494652971 on the pre-panel-10 candidate (05afdbf7) failed eight tests in these two groups; int6 (1de47495)
was green. No product pixels change in this commit: each failure was a measuring instrument reading a surface
the candidate's reviewed streams changed by lander ruling. Every truth check is kept; each assertion now reads the
surface that is actually delivered.

## C. Map close-up: the target on the site from the first frame

`test_the_close_up_is_framed_on_the_site_with_named_context[amber-9x16, paracas-16x9, tunguska-9x16]`

Cause (traced, Tunguska 9:16 at 1 fps, a spy on `_draw_target` and `_encode` with the caller of each draw):

| draw | target y (px) | drawn by |
|---|---|---|
| 1 | 787.9 | `opening_name` -> `draw_frame` (FX-MOTION F03, c5456eeb: measures the home's name on the latest travel frame) |
| encode starts | | |
| 2 | 851.2 | `frames` -> `draw_frame` (delivered frame 0) |
| 3 | 826.8 | delivered frame 1 |
| 4 | 787.9 | delivered frame 2 |

`layout.json` `target_first` = (540.0, 851.25): the delivered first frame's target is exactly on it (0 px). The test
took the first `_draw_target` call of the whole render as the clip's first frame; since F03 the first call is the
opening-name probe, a late travel frame drawn before the clip is encoded (it is never delivered). The reported
offsets (63.4 / 128.6 / 151.3 px) are each case's distance between its first and last travel frame. Not a product
regression: the delivered clip is unchanged and correct. The test now records the target draws of the encoded
frames only (the bound stays < 1 px; the per-frame contrast loop also lines up with the delivered frames again,
which it did not while the probe's draw was counted as frame 0).

Side observation (not changed, for FX-MOTION): at the test's 1 fps, Tunguska's opening probe reads the home's name
at 1.00:1 ("cannot ride the travel"), so the opening holds no name there; at 1 fps the entry fade
(`COUNTRY_EARLY_IN`) rounds to zero frames, which is probably why. Worth a check at 30 fps on the board.

## B. Scale (the Reel's compact form, FX-MOTION rounds 4/5/5b)

- `test_brand_system_r4::test_every_observed_type_size_is_on_the_ladder_or_declared`: the compact form's legend
  row (landmark name, then its figure) is drawn by `slide_legend` from `_render_scale_vertical.compose` at
  `max(28, floor)`, the same size the full form's legend and every other stated quantity on the 9:16 drawing use
  (`SCALE_RULER_PX` 28, already declared at `graphics:_render_scale_vertical`). The ladder's neighbours do not
  serve: 30 would set the landmark's figure above the drawing's other figures (one system) and narrow the answer's
  step (38 against 28), 27 is the label floor under them. Declared: `graphics:slide_legend` in
  `RUNTIME_SIZE_SITES` (the font is made by its caller) and 28 at both sites in `type_sizes_observed.json`.
- `test_freeze_c5_figures` (one-figure rule; answer one step above): on 9:16 the measure
  (`figures_measures.hierarchy_rows`) now takes the compact heading's figure as the answer where no floor figure
  or block label is drawn (`COMPACT_FORMATS`), still requiring its px above the landmark's figure and the bracket.
  The depth check asserts no floor figure on 9:16 and that the heading states the fact's value; a landmark figure
  is allowed only in the legend row (with its name), never beside the depth ruler. 16:9 and the slide are
  unchanged (full form).
- `test_r4_graphics::test_height_carries_the_shared_ruler_and_the_landmark_note[size0]`: the meaning check stays
  on 16:9; 9:16 asserts no meaning, the heading's figure once ("ABOUT 107 FT TALL") and the landmark named.
- `test_qf24_full_frame::test_every_portrait_graphic_keeps_its_words_whole_inside_the_organic_box`
  ('scale_height', 'OBELISK'): on inspection no word is cut or outside the box (the box assertion passed); the
  failing check was that the subject's name ("Unfinished obelisk") is drawn, and the compact form has no subject
  line by ruling. The 9:16 scale's words are now its heading figure and its landmark's name, all whole and inside.
