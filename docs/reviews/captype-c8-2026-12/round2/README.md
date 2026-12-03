# captype c8, round 2 (rulings RULINGS-captype-c8 C1-C7, 2026-12-01)

Branch `claude/freeze-captype-c8`, round 1 tip a110bb7a. Scratch and tools: the stream's scratch folder `captype/round2/`.
Pairs are half-size JPEGs. Every measure below is on the dev corpus (the dev checkout,
37 runs with words) unless it says otherwise.

## C1: the three carousel failures (root cause measured)
**Not a unit mix-up.** `_slide_text.stack_at` compares canvas px on both sides (`bottom - (low - high) >= px(top)`).
The 1.57:1 reading was the gold figure `20,000`, not the hedge: its comma hangs about a fifth of the size under the
baseline, and at the 400 token the `,` touched `IT WEIGHED` on the tight slide, so the figure's glyph surround read
gold on bone. The gap under the figure was 30 design px from the **baseline**. It now runs from the drawn runs'
**lowest ink** on that baseline (`_rows`), for every figure and size; the figure keeps its token steps.

| stat slide, synthetic bright photo (test_carousel_1440) | a110bb7a | tip |
|---|---|---|
| IG normal / tight: figure ratio | 5.20 / **1.57** | 4.94 / 5.00 |
| FB normal / tight: figure ratio | 6.90 / **1.57** | 4.81 / 5.21 |
| problems on the 4 slides | 2 below_gate | 0 |

Pair: `c1/stat_slide_tight_before_after.jpg` (a110bb7a left, tip right). Corpus measure: see "C1 on the corpus" below.

**C1 on the corpus** (`C:	mp\qf-scratch-c8\captype
ound2\c1\corpus_gap.py`): every dev run's carousel card whose
body states a figure (figures.stat_figure, as the stat slide draws it), 65 figure/heading pairs, each set by `_rows`
at the six stack scales (390 settings), at 1440 wide. Gap = heading's highest ink minus the figure lockup's lowest ink.

| | a110bb7a | tip |
|---|---|---|
| settings where the figure's ink touches or enters the heading (gap <= 0) | 8 (145,000 YEARS AGO; APPROXIMATELY 7,000) | **0** |
| settings under the gap token (30 design px x scale) | 384 | **0** |
| smallest gap | -7 px | 28 px (the token at scale 0.72) |

## C2: caption size against measure (A/B, default NOT switched)
Setting: `RR_CAPTION_REEL_MEASURE` (`config.CAPTION_REEL_MEASURE`): unset/`reviewed` = A, `safe_box` = B.

**A note on "centred on the frame":** the code as shipped already centres the 640 px measure on the shared Reel box
(x 480; config comment of 2026-11-09), because a 696 px plate centred on x 540 would cross the right rail (848). So A
and B share the centre x 480; B only widens the measure to the box's text room (735 - 2 x 28 = 679 px).

| 9:16, 37 clips | A: 640 px | B: 679 px |
|---|---|---|
| clips at 80 / 74 / 66 px | 0 / 2 / 35 | 0 / 10 / 27 |
| cap height at 1080 wide, 74 / 66 px | 65 / 58 px | 65 / 58 px |
| cap height at a 390 pt phone, 74 / 66 px | 23.5 / 20.9 pt | 23.5 / 20.9 pt |
| clip-weighted mean cap at 390 pt | 21.0 pt | 21.6 pt |
| plate centre off the frame centre | -60 px (-21.7 pt), every plate | -60 px, every plate |
| widest plate | 695 px | 734 px |
| bursts / two-row bursts | 1214 / 480 | 1192 / 443 |
| one-word rows (all recorded, for the dwell) | 96 | 58 |
| phrases parted across bursts (recorded) | 79 | 59 |
| bursts on screen under 0.8 s (recorded) | 3 | 3 |
| bursts off the clip size (recorded step) | 3 | 10 |
| composer_line_defect / closed row ends | 0 / 0 | 0 / 0 |

Safe-zone clearance of the widest plates, px (min over every plate; negative = inside the platform's band):

| platform (safe_zones.DELIVERABLES) | A left / right / top / bottom | B left / right / top / bottom |
|---|---|---|
| instagram_reels | 19 / 24 / 896 / 152 | **0 / 5** / 896 / 152 |
| facebook_reels | 19 / 24 / 897 / 20 | **0 / 5** / 897 / 20 |
| youtube_shorts | 67 / 20 / 853 / 32 | 48 / **1** / 853 / 32 |
| instagram_story | 67 / 187 / 872 / -102 | 48 / 168 / 872 / -102 |
| facebook_story | 67 / 187 / 872 / -102 | 48 / 168 / 872 / -102 |

The Story rows' -102 is the same in A and B: the 9:16 caption sits at the Reel's caption band, which is inside the
Story's 672 px bottom band; Stories are a separate deliverable that draws no narration captions (not a C2 difference).
B touches the Instagram/Facebook left rail (0 px) and leaves 1 px to the YouTube Shorts right rail.

The 5 worst clips at A (most recorded construction faults) stay at 66 px under B as well; B lowers their faults:

| clip | A px / faults (lone, parted, short) | B px / faults |
|---|---|---|
| richat_1792740961_long | 66 / 25 (9, 16, 0) | 66 / 10 (3, 7, 0) |
| hal_saflieni_1792949304 | 66 / 11 (4, 7, 0) | 66 / 9 (3, 6, 0) |
| amber_1792801257 | 66 / 9 (6, 2, 1) | 66 / 3 (1, 1, 1) |
| amber_1792781224 (near-white ground) | 66 / 7 (5, 1, 1) | 66 / 5 (3, 1, 1) |
| richat_1792737039_short | 66 / 7 (3, 4, 0) | 66 / 4 (1, 3, 0) |

Pairs (A left, B right; red ticks at x 113 and 848, the shared Reel box), each in default, second and second-colours:
`c2_caption_measure/{richat_long,hal_saflieni,amber_1792801257,amber_1792781224_white,richat_short}_<palette>.jpg`.
Times are the bursts where A and B draw different text. All numbers: `c2_caption_measure/measures.json`.

## C5: the cycle 1-7 general properties the construction fails, case by case (dev corpus, A measure)
Tool: the stream's scratch folder `captype/round2/c5/props.py` over the C2 A collection; every case:
`c5/general_properties_corpus.json`. The three pins stay marked `cycle7_captions` (they hold the old builder).

1. **captions_c6 `test_wide_bursts_end_on_phrase_bounds...`** (16:9 cut where `wide_cut_fault` names it, aligned to
   the narration's own words and punctuation): **4 cuts in 895 16:9 bursts** (round 1 table: 47 noun-phrase cuts at
   the base), each recorded in `construct.parted`: THAT THE UNDERGROUND NECROPOLIS | ORIGINALLY CONTAINED (Hal
   Saflieni), ALONGSIDE MIDDLE STONE AGE ATERIAN | TOOLS (Richat long), ESTABLISHING AN OFFICIAL | GEOLOGICAL
   HERITAGE SITE (Richat 1792778206), NEARLY ONE-THIRD | LARGER THAN ANY OBELISK (Aswan 1792985912). In each the
   phrase is wider than the 16:9 line at its size, so a cut inside it is the only form that keeps the burst under
   its measure: the property holds in aggregate (the pin's own test is "far fewer faulted cuts"); the 4 are trades.
2. **round2 `test_a_burst_shorter_than_0_6_s_joins_a_neighbour`**: 3 bursts under 0.6 s, all recorded
   (`construct.short`): THE ROOM 0.42 s (Amber 1792781224), HOUSED 0.43 s (Amber 1792801257) and **FROM 0.19 s (Aswan
   1793056896)**. The first two are sentence-led words where joining parts a bond. **FROM is a real open defect**:
   CALCULATIONS RANGING | FROM | NEARLY 1,090 TONNES / TO 1,168 TONNES. No construction holds FROM with its range at
   either measure (FROM NEARLY 1,090 TONNES is 706 px at 66; A 640, B 679), and each alternative parts a figure
   from its unit across rows (TY2 value/unit 8.0) or ends a row on FROM. Recorded, not hidden; left for the lander:
   the property is right, the builder cannot meet it at this measure (1 of 1214 bursts).
3. **freeze_captions `test_no_function_word_burst_and_reel_limits`**: (a) 3 one-word function bursts: ACROSS twice
   (Richat short and long, "... 30 miles across." and "... 40 kilometres across": the sentence's last word, an
   adverb there, so the pin's word list is wrong for it) and FROM (above). (b) 14 two-row bursts with a 5-word row
   (SHORE OF THE BLACK SEA x4, ON AUGUST 5 AND LASTED x4, BY THE FIRES OF WAR, THE ROOM IN 36 HOURS, RANGED FROM 62 TO
   67, TIERS TO AROUND 199 AD, 137 FEET AND 138 FEET, WHO ACQUIRED IT IN 1912): each row is at most 23 characters
   (cap 28) and fits the measure in drawn px; the 4-word cap was the cycle 1-7 proxy for width, which the
   construction measures directly. The property (as a word count) is wrong for a width-built row.

## C3: the YouTube thumbnail's wordmark at feed size
Tool: the stream's scratch folder `captype/round2/c3/yt_mark.py` on the five freeze-panel cover fixtures (real heroes and
payloads), per palette. The mark is drawn at ONE size in either form (`youtube_thumbnail.mast_px()` = 48 px on the
1920 canvas, `masthead.draw(..., max_width=form_width(mast_px, form))`): the stacked form sets the same font at the
same size on two lines, so its cap height is the one-line form's.

| | one line (drawn) | stacked (same size) |
|---|---|---|
| cap height at full size | 34 px | 34 px |
| cap at the 246 px feed width | 4.36 px | 4.36 px |
| cap at the 168 px feed width | 2.98 px | 2.98 px |
| group width | 488 px | 267 px |

**Condition of the ruling: met as worded.** The one-line cap at 246 px is not under the stacked form's (equal), so the
thumbnail keeps the one-line form (one form per surface type). Contrast at delivery, every fixture thumbnail:

| palette | topic | hook ratio | ring contrast at 246 / 168 | full size as saved | after the platform re-encode |
|---|---|---|---|---|---|
| default | wieliczka | 0.791 | 3.93 / 1.80 | 11.75 | 4.19 |
| default | greek_fire | 0.615 | 3.42 / 1.66 | 11.03 | 3.83 |
| default | tunguska | 0.619 | 4.21 / 1.83 | 13.20 | 4.65 |
| default | amber | 0.728 | 4.38 / 1.85 | 14.28 | 4.95 |
| default | richat | 0.584 | 4.36 / 1.86 | 13.94 | 4.82 |
| second | tunguska | 0.868 | 4.01 / 1.59 | 11.68 | 4.57 |
| second | richat | 0.736 | 4.17 / 1.63 | 13.65 | 4.67 |
| second | wieliczka, greek_fire, amber | - | thumbnail declined (no headline line sets in the second brand's wider display face at the feed floor; round 1's open AD-B-04) | | |
| second-colours | wieliczka | 1.034 | 3.77 / 1.56 | 11.15 | 4.12 |
| second-colours | greek_fire | 0.805 | 3.27 / 1.48 | 10.51 | 3.71 |
| second-colours | tunguska | 0.809 | 4.01 / 1.59 | 11.68 | 4.57 |
| second-colours | amber | 0.952 | 4.16 / 1.62 | 13.68 | 4.79 |
| second-colours | richat | 0.764 | 4.17 / 1.63 | 13.65 | 4.67 |

**The one case that changed form** (base 1a29f7ac drew Wieliczka stacked, default palette): stacked 4.4 px cap at 246, ring 3.67 at 246 / 1.59 at 168, 4.15 after re-encode; one line (tip): 4.4 px, 3.93 / 1.80, 4.19. Same cap, and the one-line mark reads no lower. The other four drew one line at the base too (identical values).

**For the lander (not changed here):** the platform gate at feed size (`downscale_check`) treats the mark as texture
(`_TEXTURE`: no cap floor, no contrast gate). Gated like a line (7 px cap at 168, 4.5 at 246) it fails in BOTH forms
(2.98 px; 3.3-4.4), so the stacked form would not fix it: only a larger mark (the `masthead.youtube_px` token, set by
the hook-ratio rule against the narrowest real hook row) would, which is a token decision outside C3.

## Revert table (each new guard reverted alone in a revert worktree, at 809320af; tool the stream's scratch folder `captype/round2/revert.py`)

| row | reverted in | tests on the revert |
|---|---|---|
| C1 | `src/multi_format.py` | 16 failed, 30 deselected in 18.38s |
| C2 | `src/video_composer.py` | 1 failed, 2 passed, 8 deselected in 18.15s |
| C4a publish on save | `src/still_layout.py` | 1 failed, 10 deselected in 14.58s |
| C4b one block per role | `src/line_policy.py` | 1 failed, 10 deselected in 14.65s |
| C4c runs on a baseline | `src/line_policy.py` | 1 failed, 10 deselected in 16.99s |
| C4d form flags | `src/line_policy.py` | 1 failed, 10 deselected in 14.24s |
| C4e carousel stack | `src/multi_format.py` | 1 failed, 10 deselected in 21.75s |
| C4f card fields | `src/design_cards.py` | 1 failed, 10 deselected in 22.17s |
| C4g end card | `src/end_card.py` | 1 failed, 10 deselected in 401.24s (0:06:41) |
| C5 GAPSIZE | `src/graphics.py` | 1 failed, 170 deselected in 19.87s |
| test caches keyed by the builder | `tests/test_freeze_captions_2026_11_04.py` layout key | the cycle 1-7 pin reads the construction's cached bursts (`cache_demo.py`: stale True; reverted: CI 46689536436's 13 cycle7_captions failures) |
| registry branch for the stacked form | `tests/surface_registry.py` | CI 46696797186 shard 4: test_every_declared_size_site_is_observed failed (masthead:stack_pitch); with it, 46707525010 shard 4 passed |

## C4: line_records at the layout level (ruling V1)
**Construction.** Each still renderer records every text block once, where it sets it, on the still's own layout:
`{role, lines, last_resort[], faults}` (`line_policy.line_block / form_block / record_block`; one block per role per
still, the last fit wins). Only a SAVED still publishes (`still_layout.save` and the thumbnail's, card's and end
card's own save points -> `line_policy.publish_lines`), so a trial fit, a solve attempt or a discarded deck plan is
never measured. The board's `render_surfaces.AttributedSurfaces.take_lines` puts the blocks on each surface
(`surfaces.json line_records[<case>]`; by the still's folder/stem for a deck's two copies, else the stills saved since
the job's previous surface; a grid tile keeps its cover's).

| renderer | blocks | last_resort from |
|---|---|---|
| carousel stack (`multi_format._slide_text`) | kicker, heading, body, figure lockup (one line), share | heading: its engine form's record; body: faults its fitter kept |
| Story frame | title rows, figure lockup, body | body: kept faults |
| cover lockup (`cover_design.lockup_line_faults`) | title | the lockup record's last-resort keys, kept faults |
| YouTube thumbnail (its saved plates) | title, kicker, figure lockup, credit | none recorded (the thumbnail's engine keeps no last-resort record: unrecorded) |
| design cards (`card_line_records`) | every drawn field | kept faults; the chapter title's conjunction_end_last_resort |
| end card / end screen / loop bridge | share lines, follow label | the tier's kept faults |

**Pass mark, fast render of the owned surfaces** (the stream's scratch folder `captype/round2/c4/`: render_surfaces with
the board's decks path; panel_measures.py over it; record `c4_measures_fast_board.json`): **TY2 measured on all 46 owned still cases** (covers reel/grid/YouTube x2 topics, 16 carousel/Story slides of Gol Gumbaz through production's deck entry, 20 cards, end screen, end card, bridge, bridge with FOLLOW; the last re-rendered after 2eabc745, which put the follow label on the record). Map and scale cases have no line record: their labels are
the maps16 / layout streams' code (cross-stream note in the hand-back), and the map's scale-bar labels DO reach
`type_records` (C5 board check: `map__amber_room_heist_1792790550__916`, 18 data-label rows, 200 KM ... 2 KM at
0.353 cap).

What the records now say (measured, not judged; K4 steps): one-word rows in two-line headings (THE WHISPERING / VAULT,
ACOUSTIC / GUIDANCE, CARVED / FROM SOLID SALT, INTRODUCTION: / ...), the chapter act 4 title's recorded EVIDENCE AND
(last_resort True, C6 note), ABOUT 40 KM / ACROSS on the hook card. These are the panel's TY2 material for the
lander; nothing was changed to move them in this round.
