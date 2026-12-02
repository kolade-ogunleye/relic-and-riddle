# captype c8, round 8 (lander rulings on round 7): off-token sites, caption_dim by construction, the count

Tree `claude/freeze-captype-c8`, round-7 tip 53bd6127 -> round 8. Base for counts 1a29f7ac. Tools here:
`offtoken.py` (round 7's, with a measure-only exemption, a run surface judged on its format's frame, and
`--fb-only` / `--parts`), `pix8.py` (Story frame 1, Reel cover, YouTube thumbnail for 7 runs), `pairs8.py`,
`val8.py` / `dimrec.py` / `valon.py` (palette checks).

## 1. Off-token sites (lander rulings on round 7)

| site | was | now | how | surfaces whose pixels change |
|---|---|---|---|---|
| Story Reel pointer (multi_format `_render_story_frame`) | label 36 (32 tight) | **30** | the tall label token, `role_px("label","tall")` | every Story hook frame (36 / 36 runs) |
| Reel cover tagline (cover_design) | body 38, fitted to 32 | **40** | `TAGLINE_PX = TAGLINE_MIN = 40` (tall body fallback); one size, shortened (recorded) if it does not fit | every Reel cover + grid tile carrying a tagline (36 / 36) |
| YouTube qualifier (`_qual_font`) | label 116 (text face, grown to the floor) | **display_m**: text face 136, else condensed 112, one line then two | `_qual_px`: the least wide display_m tier holding LINE_FLOOR in that face (text 112 holds only 6.91 < 7) | YouTube thumbnails with a hedge (Gol, Nazca, Tunguska, Aswan x2, Amber) |
| YouTube dimension word (DIM_PX) | label 44 | **44, declared** `label.youtube_dim` | see legibility below | none (record only) |
| YouTube masthead | masthead 48 | **48, declared** `masthead.youtube` (SYS-B-5) | `masthead.draw(role=)`; 64 breaks hook_ratio_max on the worst hook row | none (record only) |
| masthead `group_width` | 48-62 | exempt (measure only) | judge's `MEASURE_ONLY`, recorded (40,601 draws) | none |
| Nazca Story credit 22 | judged on a 1080 landscape layer | on token | judge: a Story surface is judged on 1080x1920 (`KNOWN_FRAMES`) | none |

Also exposed and fixed: at 40 px the tagline's colour was judged for the first time (an off-size draw was never colour-
judged): STONE_LT, not in body's colours. Declared in `ROLE_COLOURS["body"]` (the cover's stone deck since 2026-11-02,
9.1:1 on INK); pixels unchanged.

Qualifier decision (trade-off order, truth first): at the text face's 136 step Amber's two-line hedge
("ESTIMATED / MORE THAN") no longer fit and its figure was withheld; the condensed face's two-line step keeps it (Amber's
hedge is now in the condensed face). The others keep the text face, larger (116 -> 136).

### Legibility at 320 px wide (YouTube, 1920 canvas; `stills/*_at320_before_after.png`)

| text | px | cap at 320 | x-height at 320 |
|---|---|---|---|
| dimension word at the wide label token | 34 | 4.00 | 3.17 |
| dimension word, declared step | 44 | 5.17 | 4.00 |
| wide label floor (TYPE_FLOOR) | 30 | 3.50 | 2.83 |
| masthead, declared step | 48 | 5.67 | 4.83 |
| masthead at the wide token | 64 | 7.50 | 6.33 |
| qualifier, text 116 (before) / 136 / condensed 112 | | 13.67 / 16.00 / 16.00 | 10.50 / 12.33 / 13.67 |

Criterion: capitals at least 5 px at 320 px (the least a capital keeps distinct strokes in; the system's own record
calls the masthead's 4.4 px capitals at 246 px "a texture"). 34 gives 4.0: not legible, so DIM is declared at 44. The
smallest text on the after thumbnails is the dimension word (x-height 4.00 px at 320), unchanged from before.

### Pixels (before = 53bd6127 code, after = tip; `pairs8.txt`, `stills/`)
21 surfaces, 7 runs: every Story frame 1 (pointer band only) and every Reel cover changed; YouTube changed on 6 of 7
(qualifier), Richat unchanged (dimension word only, declared at its size).

## 2. caption_dim by construction

**Root cause.** The dim is CAPTION_DIM_FROM (STONE_LT) moved toward the caption plate on the lightness axis only, so it
keeps the stone's hue lean, and each palette's stone leans toward its own accent (default warm, b* +6.5, toward gold;
the swapped palettes' stone cool, b* -4.5, toward their blue). The default passes by its accent's strength alone (gold
C* 72, L* 77.6: dE00 25.9 against 21.1). The second palettes' blue accent is half as chromatic (C* 39) and only 8.7 L*
above the dim (73.1 vs 64.4), so it lands dE00 18.5 from the dim against bone's 20.1. Nothing in the derivation looked
at the accent; the rule was only checked, and the board turned the check off.

**Construction** (`brand.caption_dim_record`): after the lightness step, where dE00 GOLD-dim < BONE-dim, the dim moves
toward the grey of its own luminance (contrast on the plate kept) by the least 1 % step that makes the accent change at
least as much as a plain word. A palette already holding the rule is untouched; one no grey up to neutral separates is
still refused (`test_an_accent_no_grey_dim_separates_is_refused`).

| palette | dim | neutral step | on plate | bone/dim | dE00 bone | dE00 accent | problems |
|---|---|---|---|---|---|---|---|
| default | (160,154,143) unchanged | 0 | 5.00 | 2.40 | 21.10 | 25.92 | none |
| second | (147,158,164) -> **(151,157,160)** | 0.44 | 5.03 | 2.31 | 20.27 | 20.28 | none |
| second-colours | same as second | 0.44 | 5.03 | 2.31 | 20.27 | 20.28 | none |
| third | (162,156,128) unchanged | 0 | 5.00 | 2.48 | 21.79 | 29.36 | none |

Default caption pixels are unchanged by construction (its record is identical; the caption table below is identical).

**Validation ON.** The bypass was `brand.configure(cfg, validate=False)` in `board.py configure_palette` and
`render_surfaces.py configure_evidence`. Both now call `render_surfaces.configure_validated`: `brand.configure(cfg,
waive=EVIDENCE_WAIVERS[palette])`. A waived check still runs; its problems are printed and kept in `brand.last_waived`
(the board also lists them in its refusal table). caption_dim is waived for no palette. Waivers (`valon_after.json`,
`valon_third.json`):
- second: display (operator ruling 6: the Montserrat display is the corpus's refused evidence face; 7 problems),
  masthead_palette (1: 5.49 < 5.5 on the bright stress ground; identical with the round-5 accent, so pre-existing; the
  red/blue swap lifts INK; open for the lander, not captype's);
- second-colours: masthead_palette (same);
- third (render_surfaces only): display (Cinzel, 8), map_fill (every colour moved by design, 9).

## 3. Counts

Off-token (`judge_runs_all.json`; 36 dev runs; IG decks from round 7's records (deck code unchanged), Story, Reel cover
+ grid and YouTube re-collected on the tip, **Facebook copies collected: 252 surfaces**): 542,145 draws, **untagged 0,
off-token open 0**, ruled 3,835 (DEVIATIONS / role_font, as round 7), colour off-token 0, word space over 0.5 cap 0,
refused surfaces 4 (as round 7).

Maps and the other registry surfaces (`judge_registry.json`, `offtoken.py collect --registry --no-runs`, the
observed-size fixture's synthetic renders; finished this round): 64,980 draws, 43,764 on scratch layers (not judged),
colour off-token 0, word space 0, **off-token open 7,996** in 40 site/role rows (graphics 6,886, design_cards 762,
cover_design 154, then_now 139, youtube_thumbnail 44 (`_provenance` credit 30), masthead 11), **untagged 378** (site
"?": drawn with no src frame on the stack, e.g. the graphics' frame threads; role unset). Not fixed here: most rows are
the maps' own ladders (place labels 27-48, scale-bar data labels at the TYPE_FLOOR 27, the year/stat figure plates),
which the token table does not hold, and the registry judge's frame is a guess per layer (`FRAME_MIN`), so some rows
(e.g. `ink_box` judged as a carousel canvas) are judge artifacts. Needs a ruling: declare those ladders in
DECLARED_SIZES, port them (maps16 / layout), or fix the registry frame record first.

Caption table (corpus.sh, 37 runs, tip code): judge916, judge169, extra916, recs916 and sync **byte-identical to round
6**: 0/0 short, 0 splits, 5 closed burst ends, 0/0 composer_line_defect, 0 closed row ends, 137/94/43, 0/0 sync.
