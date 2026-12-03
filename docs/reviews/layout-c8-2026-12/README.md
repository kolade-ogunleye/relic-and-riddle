# Layout c8 (design freeze cycle 8, stream LAYOUT): subject-aware placement by construction

Base claude/freeze-int6 1a29f7ac; branch claude/freeze-layout-c8. Round 1 (fc6ea790): the subject region, the one
anchor rule, the Story credit, FOLLOW, the 16:9 end screen. Round 2 (this README): lander rulings R1-R7 of
2026-12-01 (queue\RULINGS-layout-c8.md).

## R1: the subject-box source (measured; none accepted)
The same 93 labelled objects (corpus/subject/subject_labels.json, kind "object"; 91 on disk for the vision calls).
contains = cover(label, box) >= 0.85 (the test that rejected salience); wrong object = cover < 0.5. Gate: contains
>= 95 % AND 0 wrong objects.

| candidate | pad | contains | wrong object | mean IoU | time / photo | install, licence |
|---|---|---|---|---|---|---|
| a Gemini vision box (the R1 vision prompt, removed in round 4; billed gemini-3.8-flash) | 0.00 | 80.2 % | 8.8 % | 0.780 | ~40 s wall (API, loaded) | none; ~$0.0017 a photo |
| a same | 0.08 | 89.0 % | 3.3 % | 0.625 | | |
| b Grounding DINO tiny, top box | 0.08 | 77.4 % | 14.0 % | 0.552 | 60 s CPU (16 threads) | 689 MB, Apache-2.0, torch + transformers |
| b Grounding DINO tiny, union of boxes score >= 0.3 | 0.08 | 89.2 % | 6.5 % | 0.549 | 60 s | as above |
| b OWLv2 base ensemble, top box | 0.08 | 44.1 % | 28.0 % | 0.460 | 31 s CPU (6 threads) | 620 MB, Apache-2.0, torch + transformers |
| b OWLv2, union of boxes score >= 0.2 | 0.08 | 65.6 % | 19.4 % | 0.485 | 31 s | as above |
| c Grounding DINO top box refined by the BiRefNet mask | 0.08 | 49.5 % | 31.2 % | 0.472 | 60 s + ~2 s | + 224 MB, MIT |
| c0 BiRefNet mask box alone | 0.08 | 65.6 % | 19.4 % | 0.501 | ~2 s | 224 MB, MIT |
| c0 U2-Net / IS-Net mask box | 0.08 | 61.3 / 59.1 % | 25.8 / 26.9 % | 0.48 / 0.50 | ~1 s | 176-179 MB, Apache-2.0 |

No candidate passes. `subject_region.VISION_ACCEPTED` stays False and `trusted()` refuses a vision box; every
untrusted photograph takes R2. Detector rows reuse the cycle-6 subject stream's raw outputs (same labels, prompts: the
photo's title and the run's topic words); scripts: scratch cand/eval_all.py, cand/run_cand.py, r1v/measure.py.
Spend (lander ruling R1 as amended): 136 requests in all, under the 150 cap: 10 on the free key (9 HTTP 503, 1 timeout
at 120 s, no answer) and 126 on the existing billed light key (91 objects + 35 scenes), $0.21 of the $2.00 cap
(159,445 tokens in, 24,107 out at $0.75 / $3.75 per million). Scenes: 35 of 35 contained (whole_view answers).

## R2: separated zones (carousel full-bleed archetypes, YouTube thumbnail)
Rule (multi_format._photo_ground): a cover, immersive or debate slide draws its stack over the photograph only when
the subject region is trusted and the stack is clear of it; else the photograph stands above a quantised band edge
(the split slides' photo height, or ZONE_STEP lower when the stack's top leaves that room: two band tops, CD3) and the
stack sits on INK. One ruled fallback: a stack taller than the room ends the photo zone ZONE_GAP above its top
("photo_zone_shrunk", recorded). Record: lay.meta["zones"]. YouTube (youtube_thumbnail._zoned_photo): no trusted box,
or a trusted box reaching under the type column, puts the photograph right of the type's measured edge, INK under the
type, no gradient over the picture; meta["zones"].

Corpus (corpus/layout_c8_r2.py, every dev run with carousel recipes, both copies; no render):

| measure | base | tip |
|---|---|---|
| full-bleed archetype slides | 48 | 48 (48 zoned, 0 trusted) |
| slides with type on the LABELLED subject (truth, R5), of 34 labelled | 34 | 0 |
| mean share of the stack's box on the labelled subject | 0.527 | 0.000 |
| mean labelled subject visible clear of type | 0.382 | 0.912 |
| slides whose labelled subject is less visible at tip | — | 0 |

## R3: the cover photo
hero_photo.pick: a first still the Reel cover can only contain gives way, without margin, to a pool still of known
relevance at least the first's that fills the cover (fills_cover is now cover_design._filled itself). 29 dev runs
(scratch hero_r3.json): heroes that fill the Reel cover 15 -> 23, none lost. Aswan 1792985912: 01 (contained inset)
-> 02 (full-bleed): pair default__cover__aswan_1792985912__r3_hero. The grid tile of that cover shows the obelisk's
lower half with its tip at the tile's top edge (recorded, not judged here).

## R4: owned single cases
- Memnon 9:16 NOW (then_now._now_pane): an unregistered tall pair cuts the NOW pane for its own pane; the colossus is
  whole in NOW (pair default__thennow__singing_colossi_of_memnon__916).
- Richat YouTube "EYE": the trusted box reached under the type: zoned, the eye whole right of the title.
- Richat carousel cover plate, Aswan s01 / s07, Richat s06: zoned (pairs).
- Band tops: two positions per format on zoned slides (900 / 1080 px on Instagram).
- NOT closed: the Nazca wing (the zoned window still shows the wing at the photo's top edge, under the masthead);
  the AI badge and callouts were not rewired (no panel-9 finding open on them).

## Panel layout records (instrument ruling V1)
Every carousel slide (both copies) and Story frame now records `layout_record` = {canvas, subject_box (canvas px,
clipped to where the photograph is drawn), subject_source, subject_confidence, text_boxes, plate_boxes [], face_boxes
[], photo {file, out_box, crop}} in lay.meta and still_layout.json; render_surfaces.py writes them to
`layout_records[<case>]` (the deck entry through board_decks, the replay and Story frames from the frame's meta).
Split slides now draw their photograph down to its view's foot only (crop and scale unchanged), the fade ending there,
so no stack sits on the picture. Measured with tools/panel_measures.overlap_measures on Richat 1793272675's deck: 5
of 7 slides clear (covered share 0.000-0.019); the two comparison slides 0.037 (the masthead over the upper photo's
central region); its Story hook 0.267 (the Story's text block over the central region: Story frames are not zoned).
Not covered yet: covers, YouTube, then-and-now, end screens, hook/chapter cards, callouts.

## R7: credits
On-image credits per surface on the dev corpus (still_layout records): carousel 0 / 49 frames, Facebook carousel
0 / 49, Story 4 / 25; covers, YouTube thumbnails and in-video frames draw none (code). Caption credit lines on 34 runs:
credit_line_problems 0. credits.ON_IMAGE_CREDIT_SOURCES / on_image_credit_required: the per-source flag, empty by
default; no dev source needs it. Story credit on the labelled subject: round 1 measure 10 -> 9 of 15 (not 0: NOT
closed; see the hand-back).

## Pairs
pairs/<palette>__<case>__base_vs_tip.jpg: half size, base (1a29f7ac) left, tip right. 34 pairs: default 16 + the R3
cover pair (Aswan deck s01/s06/s07, Richat IG/FB cover, s06, s07, Story hook, Nazca IG/FB cover, Richat YouTube,
Memnon NOW, Aswan / Antikythera covers), second 13, second-colours 5 (Aswan s01/s06/s07, Richat YouTube, Memnon NOW).
Renders: scratch evidence.sh / evidence2.sh (extras.py, rs.sh: one job per process, per-job timeouts). The default and
second tip renders were drawn at 1cab7cb3..441abe65, before 9dc301dd (split slides' photo cut at the view's foot;
it changes none of the zoned owned slides' layout).

# Round 3 (lander rulings L1-L6 and R1d, 2026-12-01)
Base f31cfb3c (round 2); branch claude/freeze-layout-c8. No API call this round: every subject box comes from cached
outputs (round-2 Gemini answers, cycle-6 Grounding DINO detections, the R1c evaluation's Claude answers).

## L1 / R1d: agreement-gated trust
Measured first as briefed, the rule fixed before measuring: IoU(Gemini box unpadded, DINO top box) >= 0.5, the trusted
box their union padded 0.04. On the 93 labelled objects (91 with both boxes): 59 agree (coverage 63.4 %), 57 contain the
labelled subject (96.6 %), 0 take a different object; every agreeing scene comes out as the whole picture
(scratch round3/l1_agree.py, sensitivity over IoU 0.5-0.7, pad 0-0.08, union / mean / Gemini box, DINO top / union).

R1d then held every rule (all chosen on this set) until a blind holdout confirms one, and added: a trusted box covering
0.9 or more of the picture stays zoned. So **no rule is in force by default** (`subject_region.agreement_rule()` is None
and every photograph draws R2's separated zones). A rule is put in force by configuration only:
`config.SUBJECT_AGREEMENT_RULE` names a preset of `subject_region.AGREEMENT_RULES` or gives a JSON rule (k of n
sources, IoU, pad, union / mean). Store: data/subject_agreement.json, boxes by photograph sha256 and source (vision =
Gemini, dino = DINO union of boxes >= 0.3, dino_top, claude). Every preset measured with the 0.9 cap (l1_agreement.py,
l1_agreement.json; coverage over the 93 objects):

| preset | trusted | contained | wrong | objects left zoned by the 0.9 cap | scenes trusted under 0.9 |
|---|---|---|---|---|---|
| all3_union_pad0 | 32 (34.4 %) | 100 % | 0 | 21 | 0 |
| claude_dino_union_pad0 | 37 (39.8 %) | 97.3 % | 0 | 20 | 1 |
| gemini_dino_union_pad008 | 23 (24.7 %) | 95.7 % | 0 | 36 | 0 |
| claude_gemini_union_pad008 | 43 (46.2 %) | 90.7 % | 0 | 38 | 0 |
| l1_gemini_dinotop_union_pad004 (L1 as briefed) | 34 (36.6 %) | 94.1 % | 0 | 25 | 0 |

The 0.9 cap removes the boxes that cover most of the picture, which were mostly contained, so containment on what is
left falls below the uncapped figures (the R1c evaluation's table is uncapped). Production has no box producer, so
whatever the rule, production photographs stay on the central region until one is installed (hand-back).
Wired through `subject_region.region` (carousel, Story) and `subject_region.placement_focus` (Reel cover, YouTube, the
hero pick), so a configured rule reaches every placement surface at once.

### Adopted (lander ruling on the holdout, 2026-12-01): Claude AND DINO, union, pad 0
The holdout (51 new photographs, labelled blind) confirmed it; it is now `AGREEMENT_RULE` (preset
claude_dino_union_pad0): trust = Claude's box and DINO's box (union of its boxes scoring >= 0.3) agree at IoU >= 0.5,
box = their union, pad 0; a box of 0.9 of the picture or more, or a missing or failing source, keeps the zones.
- Boxes: `src/subject_boxes.py`. Order: the photograph's sidecar `<photo>.subject.json` (sha256, source, model), the
  seed store (the labelled and holdout sets' cached outputs: 179 photographs, 176 with both boxes), then, only with
  the live switch on (off by default; the switch and the producers were removed in round 4, F6), the live producers: Claude through
  src/llm.py (the R1c request as measured, medium effort, ledgered; ~$0.012 a photograph, once), DINO on the CPU.
- DINO packaging: the ONNX/CPU export failed here (TorchScript exporter: `aten::isin`, then with that patched
  `aten::cummax`, unsupported at opset 17; the dynamo exporter needs the onnx / onnxscript packages, not installed,
  and installing them is a third-party call this stream may not make). So the reference stack, which is NOT yet in
  pyproject / uv.lock (adding torch + transformers needs `uv lock`, network): the QF-76 step for the lander.
  Install size: torch 2.15.0+cpu 556 MB, transformers 5.22.2 124 MB, tokenizers 7.9 MB, safetensors 0.9 MB,
  huggingface_hub 5.2 MB (site-packages), plus the weights 690 MB (tools/models/grounding-dino-tiny, gitignored; sha256
  in tools/MANIFEST.json, checked before the model loads: a mismatch gives no DINO box, so zones).
- Reference-stack parity (scratch round3/dino_parity.py; production path vs the cached cycle-6 outputs, 4 photos):
  prompts identical on 4/4; box within 1.2 / 2.1 / 4.0 px on three, 27 px on Aswan 10 (its only detection over 0.3
  moved): the reference stack does not reproduce itself bit for bit here (cycle 6 ran 16 threads, this 2). NOT the
  +-1 px the ONNX gate names; recorded for the lander.

## L2: the zoned Story (multi_format.story_zone_plan / story_zone_paste)
The frame keeps its one text anchor at the top of the Story safe box. INK from the frame's top to the band edge holds
the text block and the credit (directly under the block, by construction off the photograph); the photograph fills
the zone from the band edge to the frame's foot, cropped about its region's centre, its top 96 px fading up from the
ink. Band edge: the first of STORY_BAND_TOPS (960, 1120) at least 40 px under the ink's foot (measured: the dev runs'
text-block feet 763-1170, median 870); the ONE ruled fallback, the edge 40 px under the ink ("band_below_block",
recorded). Full-bleed only for a trusted subject the text block and credit both clear (share and V3's 0.02 of the
subject). Record: lay.meta["zones"], the layout record's photo window = the zone.

Corpus (corpus/layout_c8_r3.py: every dev Story frame with recipes, 18 frames, 12 on labelled photographs, 10 with
credits; judged on the LABELLED subject through each frame's own layout record; base = round 2 tip f31cfb3c):

| palette | frames with text or credit on the subject | credits on the subject | mean subject visible clear of text | zoned | fallbacks | safe-box violations |
|---|---|---|---|---|---|---|
| default | 11 -> 0 | 9 -> 0 | 0.517 -> 0.936 | 0 -> 18 | 1 | 0 -> 0 |
| second | 8 -> 0 | 6 -> 0 | 0.537 -> 0.935 | 0 -> 18 | 0 | 0 -> 0 |
| second-colours | as default (colours only: the same type metrics, the same geometry) | | | | | |

Every labelled frame's visible share rose (lowest at tip 0.84). With the adopted rule no Story frame is full-bleed:
no trusted subject clears the text block (the boxes are large and the block sits at the frame's top third).
Open: the Nazca hook's photograph (upscaled 06) shows the foreign aircraft wing at the photo zone's top edge: under no
text, but visible (the zone shows ~90 % of the picture's width and all its height; nothing says which part to keep
without a trusted box). It needs a trusted-box crop or another photograph.

## Carousel, covers and the adopted rule (judged on the labelled subject)
- Carousel full-bleed archetypes (corpus/layout_c8_r2.py at the round-3 tip, r3/carousel_tip.json): 48 slides, 34
  labelled; type on the labelled subject 34 -> 0; labelled subject visible clear of type 0.382 -> 0.912; slides less
  visible 0. Full-bleed slides gained under the adopted rule: 0 (no trusted subject clears its stack).
- Story frames gained full-bleed: 0 (above).
- Reel covers that fill (scratch round3/covers_gain.py with the hero pick rerun at the tip, r3/hero_tip_r3.json):
  base (round 2) 23 of 29 -> 23 of 29. One pick changes: Roman 1793163918 03 -> 06 (its trusted box says a full-width
  crop of 03 cuts the subject; the pick takes 06, which fills with its subject whole). Gained by the adoption: 0; the
  R3 gain (15 -> 23 over round 1) stands.
- Text on the labelled subject stays 0 on every measured surface.

## L3: the masthead on a known ground (multi_format.masthead_calm / header_band)
The strip under the mark is a known ground only when it is calm (ground energy <= GROUND_ENERGY_MAX 9.0 and luma
spread p95-p5 <= 48) AND a trial mark on it reads >= MASTHEAD_DELIVERED_MIN 4.5 after the platform re-encode (added
after Richat s03: calm and bright, 4.04 delivered). Otherwise a reserved INK2 header band from the top to the mark's
box foot, fading 48 design px into the picture. Record lay.meta["masthead_ground"]. Evidence slides (Richat
1793272675 and Nazca 1793247464 carousels, 14 slides a palette, base = f31cfb3c; r3/l3_table.json):

| palette | slides on an unknown ground under the mark (base -> tip) | lowest masthead ratio after re-encode (base -> tip) | slides reading lower at tip | mark shown |
|---|---|---|---|---|
| default | 14 -> 0 | 4.04 -> 6.97 | 0 | 14 / 14 |
| second | 14 -> 0 | 3.87 -> 6.63 | 0 | 14 / 14 |
| second-colours | 14 -> 0 | 3.87 -> 6.63 | 0 | 14 / 14 |

The Nazca wing (cover slide 01) and the comparison slides' upper photograph (Nazca 02, Richat 04/05) no longer sit
under the mark (pairs). Every real slide measured gets the band: real photographs' top strips are textured, and
the Facebook cover's mark reads 3.6-4.3 delivered even on flat mid grounds.

## L5: grid crops of the covers that became full-bleed (r3/l5_grid.json, r3/l5_sheet.jpg)
Eight R3 heroes; one run has no verified script (skipped); seven rendered at the tip and checked on pixels against the
1:1 profile tile (y 420-1500) and the 3:4 centre (y 240-1680). Richat 1793272675 (labelled; eye whole in both),
Richat 1796046522, Tunguska (contained), Wieliczka: subject whole. The three Aswan covers (hero 02, the privacy
cache copy): the obelisk's tip lies above the 1:1 tile's top edge (and at the 3:4's). NOT closed: the grid crop
cannot follow the subject upward without dropping the hook type, which grid_proof requires in the tile (type at
y 1180-1430 needs a tile top >= 350; the tip sits near y 200). The construction that solves it already exists
(cover_design.COVER_GRID_FOCUS keeps a known subject inside the profile square), but this hero has no trusted box:
it is the privacy-cache copy, whose sha256 differs from the labelled original, so its boxes are not cached. Next
step (for the lander): carry the subject boxes from an original to its derived copies (privacy, upscale), or produce
them on the copy (a live producer; removed in round 4, F6).

## Pairs (round 3)
pairs/<palette>__r3__<run>__<surface>__base_vs_tip.jpg: base (f31cfb3c) left, tip right, each at half size; 24
pairs = 3 palettes x (Richat and Nazca Story hook and reveal; Nazca carousel 01 (wing) and 02 (comparison); Richat
04 and 05 (comparison)). Renders: scratch round3/fs.py (production's own frame and slide renderers from the runs'
recipes).

## Revert table (tests/test_layout_c8_r3.py; each file reverted alone to f31cfb3c; scratch round3/revert.sh)
See r3/revert_table.md.

## L4: layout records (panel ruling V1) and panel_measures
New records: the Reel cover and its grid tile (visual_engine.cover_layout_records, from the cover's composition; in
the cover's still_layout.json recipe), the YouTube thumbnail (youtube_thumbnail photo_window + visual_engine
.youtube_layout_record, in its .qa.json), end cards / end screens / loop bridges (end_card stats boxes;
render_surfaces frame_record, ground "last_frame" / "last_scene_photo"), carried to surfaces.json layout_records by
render_surfaces. A surface on a video frame is recorded photo-grounded (photo.ground), never "photo absent".
The carousel record now clips the subject below the masthead's ink band (no photograph there).

Fast owned-surfaces render at the tip (render_surfaces, one job per process: 5 cover jobs + 4 social jobs; the 9
end-card cases' records by scratch round3/endcard_records.py, which draws each card's first frame only (a full
render_surfaces endcard job takes over 15 min here: the bridge ladder draws every rung); board round3/pm/A;
tools/panel_measures.py, r3/panel_measures_owned.json): **88 photo cases (15 covers: Reel, grid, YouTube; 64 social:
carousel, Facebook carousel, Story; 5 end cards; 4 end screens), AD3 and CD1 measured on 88 of 88.** 83 at 9.5; 5 at
8.0: the four 16:9 end screens (their line lies in the central region of the dimmed last frame, covered share 0.051,
a proxy subject) and Gol Gumbaz 1793278143 carousel s02 (its text block starts over the split photograph's fade,
central proxy 0.072; a split archetype, not a zoned one). Both open.
NOT measured: loop bridges (records emitted by render_surfaces' bridge(); no bridge job finished in time),
then-and-now (two photographs in one frame: the single-subject record cannot hold both panes without a schema change
for the instrument), hook / chapter / myth cards, callouts, captions (on the board a flat ground, no photograph).

## Round 4 (2026-12-01): the independent review's fix list (F1-F10)
Counts on the reviewer's own marker-colour measure (C:\tmp\qf-scratch-c8\review-layout\analyze.py, labelled subject
painted magenta/cyan, base 1a29f7ac renders reused), placements with a drawn base subject (>= 50 px): 99 default
(12 Story, 44 carousel, 43 FB), 47 second (Story + carousel, magenta only). Files: r4\cmp_default.txt,
r4\cmp_second.txt, r4\hero_r4.json, r4\fills_r4.json, r4\revert.log. Pairs: pairs\*__r4__* (base | 163ad537 | r4,
half size, marker renders) and pairs\secondcol__r4__* (real renders, second-colours FB and second Story).

| item | base -> 163ad537 -> r4 |
|---|---|
| F6 git grep ask_claude / ask_dino / ask_vision / SUBJECT_BOXES_LIVE | - -> many -> 0; data/subject_agreement.json out of the repo |
| type / credit / masthead on the subject (default, carousel+FB+Story) | 50 -> 0 -> 0 (+1 Story hook 0.014, open) |
| same, second palette (magenta) | 32 -> 0 -> 8 (masthead over a held subject, Nazca s03/s07 and Richat s07) at cc771a40; 0 after bca57806 on the two re-rendered runs (the other runs not re-rendered) |
| cover picks differing from base (29 runs) | 0 -> 9 -> 0 (Richat keeps the Eye; F1 by construction: no reviewed box keeps the storyboard hero) |
| Reel covers that fill, judged on the drawn photo (clean_hero) | 15 -> 22 (reviewer) -> 15 |
| lost subjects | 0 -> 3 -> 1 (Nazca FB s06, the two-photo comparison: not touched) |
| placements < 0.75 x base drawn subject (default) | - -> n/a -> 38 of 99 (Story 12, carousel 14, FB 12) |
| Story subject inside the safe box (>= 0.9 of visible px) | 0/12 -> 0/12 -> 12/12 (both palettes); copy inside 100 % |
| band tops per ratio | IG 4, FB 2, Story 2 -> IG 2 (900/1080), FB 2 (747/927), Story 2 (470/600); fallback 0 |
| masthead lowest after re-encode | 4.04 -> 6.97 -> 6.97 |
| on_image_credit_required | - -> present -> deleted |
