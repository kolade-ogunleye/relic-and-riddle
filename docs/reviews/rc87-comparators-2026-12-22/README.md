# rc87 comparators fix round (2026-12-21/22)

The independent review of the rc85 comparators (20-21 Dec) said MERGE-AFTER-FIXES. Its record was lost; the
findings come from the ledger and each was checked again against the code before it was fixed. Branch
`claude/rc87-comparators` = `0c5bb150` + the four rc85 comparator commits + this round. The Statue of Liberty ships.
The Rushmore head stays inactive. The independent review of this round (MERGE-AFTER-FIXES, R1-R6) is answered in
"Review round 2" below; the table is updated to the final state.

## Findings, root causes and changes

| # | Finding (ledger) | Still holds? | Root cause | Change (file: what) | Test (fails on 4efadf6d, passes now) |
|---|---|---|---|---|---|
| 1 | Rushmore head active before the likeness gate | yes | rc85 emptied `reference_facts.INACTIVE` while its likeness check had not run (every call returned 429) | `src/reference_facts.py`: `R_RUSHMORE_HEAD` back in `INACTIVE`. Its row, cut-out and rights record are kept. The photo code stays because Liberty uses it | `test_rc85_comparators.py::test_no_pick_returns_an_inactive_landmark` (0.5 to 2,000 ft, ft and m, with exclusions, through both entry points; names the Rushmore head itself, R3) |
| 2 | No rights record or credit for the NPS photos | yes | the scale graphic's lineage declared an original drawing with no media and no credit (`record_graphic(..., dependencies=[REFERENCE_FILE])`) | `src/graphics.py`: `landmark_credit` declares the cut-out as a media source, with the `credit_record` from its `.rights.json`. `src/credits.py`: the ledger uses a graphic's declared source credit when no credits.json lists that photo and the source asks for a printed credit. `src/image_rights.py`: a recorded `us-federal-work` basis (agency archive, no third-party claim; same rule as NASA). `data/comparators/*.rights.json`: `credit_record`, its licence slot the NPGallery asset page (R2). Carousel: R6 | `test_rc87_comparators.py::test_a_run_drawing_the_liberty_photo_credits_it_in_its_description` (the whole line), `::test_a_drawn_landmark_declares_no_photo`, `::test_a_carousel_scale_slide_credits_the_photo_it_shows` |
| 3 | Cache keys ignore the cut-out | yes | `graphics.drawing_code` hashed only the code. It is the stamp for stored and carousel posters and the carousel redraw key. The scale stage cache hashed the reference file but no cut-out | `src/graphics.py`: `landmark_files()` (`src/reference_facts.py`, the reference file and every cut-out it names) feeds both `drawing_code` and the stage cache. The in-process cut-out cache is keyed by size and mtime | `test_rc87_comparators.py::test_a_changed_cut_out_changes_every_key_that_holds_a_render_of_it` |
| 4 | `tests/test_graphics.py` D1/D2 pin red | yes, caused by #1 | `pick_reference(24) is None` failed because Rushmore was selectable | nothing beyond #1. The pin is the intended design and its comment now says so | `test_graphics.py::test_year_text_and_reference_choice` (red on 4efadf6d) |
| 5 | Liberty matte: sky fringe, faint crown rays, rectangular base | yes | BiRefNet's soft mask was eroded 1 px and applied to the photo. It kept the sky between the arm and the head and around the rays, kept the sky's colour in edge pixels, and cut the fort wall at the crop's sides | `data/comparators/statue_of_liberty.png` re-matted from its own pixels (`scripts/matte.py`; method in its docstring). The PNG keeps the photo's colour under every transparent pixel, so no new source was used. The base: the photo's own step and wall, faded out at the crop's sides | `::test_the_liberty_cut_out_carries_no_sky_fringe[dark/light]`, `::test_the_liberty_base_fades_at_the_crop_not_a_cut_rectangle`, `::test_the_liberty_cut_out_carries_no_speck`, `::test_a_liberty_pick_keeps_its_footprint_and_its_likeness_floor` |
| 6 | 9:16 at 20-40 ft drops the subject's name; the carousel loses a figure | yes on 4efadf6d; gone now | both occur only in the Rushmore band (the wide head leaves no place for the words). On 9:16 at 20 and 23 ft the subject's name was dropped. On 16:9 and the carousel at 20-60 ft, the landmark's "60 FT" figure was dropped (recorded omissions) | none beyond #1: 20-23 ft draws the person, and 24-101 ft declines as on rc84/rc86 | the sweep below. Before/after omission ledgers: `sheets/render_log_*.json` |
| 7 | Upscaled 1.56x | not for Liberty | 1.56x matches the Rushmore cut-out (549 rows drawn about 857 px), which is now inactive | none: Liberty is never drawn above 0.634x of its 1,575 source rows | measured (below) |
| 8 | HAZARD: an approved run held by a changed reference file | yes | stamps record the whole reference file's digest. `_current_unsigned` and `drift_only` required it to equal today's file whenever today's code selects a landmark. The rc85 file change would have held every booked run with a scale fact, permanently (drift_only refused the re-check too) | `src/fact_evidence.py`: `reference_current` accepts today's file, or a file a release shipped (kept whole in `data/reference_history/`) under which the run's fact selected the row, fact for fact, that today's file selects (R1). A stamp that records no file passes too, since it was checked with no landmark. A corrected, removed or replaced row holds the run; so does a file no release shipped. New stamps record the file as it is | `test_rc87_comparators.py` (6 hazard tests and, for R1, corrected feet / statement / source and a replaced row; fixtures: the rc78, rc86 and rc87 reference files as shipped). The two hazard tests fail on a clean 0c5bb150 tree and on 4efadf6d |

### Hazard detail (#8)

The production sample's booked stamps (2026-11) carry `reference_sha256` 9dabace6…, which is the e705f505 file in
CRLF. Each release-tag version of the reference file is kept in `data/reference_history/<LF sha256>.json` and
matched by its LF and its CRLF digest. The five stamped runs of the sample (Derinkuyu 280 ft x3, Wieliczka 327 m x2)
select the same Liberty and pyramid rows under today's file: they stay current.

When a release makes a landmark selectable for a size that had none, the run's public fingerprint moves: its
"Scale reference: …" line is part of what the checkers read. Such a run now takes QF-110's re-check of the same copy
and research (`drift_only` is True). Before, it was held for good. See the open risks.

## Measurements

- **Sky fringe** (`scripts/measure.py`). A fringe pixel is a visible pixel (alpha ≥ 8) that reads sky-blue: its blue
  exceeds red and green by more than 25, and is above 120.

  | Count | rc85 | now |
  |---|---|---|
  | own colour | 6,268 | 81 |
  | composited on a dark ground | 913 | 81 |
  | composited on a light ground | 1,307 | 81 |

  - The reviewer's 13,308 probably used a looser rule. Under blue > max(red, green) + 15 at any alpha the count is
    15,495 → 2,343.
  - The 2,343 that remain are shaded copper (mean colour 43, 78, 97 against the sky's 118, 150, 196). Of them,
    1,116 sit more than 10 px inside the outline.
- **Re-matte** (`v5`, shipped):
  - key 16 to 42 (RGB distance from the row's sky)
  - edge band 5 px; 3,781 px recovered (the crown's rays); 1,069 px of enclosed sky removed
  - the base (rows 1360 to the ground: the foundation's lower step and Fort Wood's wall, which run on past the
    crop): the photo as it is, faded out over 48 px at the crop's sides, every row alike below the step's own corner.
    The first re-matte's straight battered plinth (an outline the monument does not have) is gone
    (`sheets/cutout_base_full_size.jpg`)
  - 16 px of solid specks removed (step 6), the largest a 5 px grain of sky beside the flame. The first re-matte
    (`v3`) kept it. That widened `crown_reach` from 0.050 to 0.053, and the board's Aswan obelisk (138 ft) lost its
    referent note on 9:16 (`test_freeze_lane_a_c1`, which passes on 0c5bb150 and 4efadf6d). Now `crown_reach` is
    0.047, and the rc85 pin (0.045 to 0.050) holds unchanged. Test: `test_the_liberty_cut_out_carries_no_speck`.
  - size 568 x 1575 and ground row unchanged; 393,154 opaque px (rc85: 403,251); the proportion gate passes
    (unchanged)
  - Every sheet, the round-2 blind likeness crops, the after sweep and `upscale.json` are made from `v5`, the
    shipped cut-out. (The round-1 crops were `v3`, whose speck laid the 9:16 Kailasa chart 683 x 619 px against
    683 x 745 on 4efadf6d and now; the earlier README called that difference invisible, which was wrong.)
  - Chart footprint (content box of the last frame), 4efadf6d / now: Kailasa 9:16 683 x 745 / 683 x 745, 16:9
    1579 x 640 / 1579 x 640, carousel 1203 x 1006 / 1203 x 1006; Aswan 138 ft and Gol Gumbaz 178 ft 9:16 683 x 722
    both. The Liberty paste's drawn height is pinned per format by a test.
- **Scale of the Liberty paste** against its 1,575 source rows (`sheets/upscale.json`, v5: every 102-305 ft
  height and depth where Liberty is picked, all three formats), and down to the ratio's edge with the pyramid
  excluded (610 ft, R5; pinned by the footprint test).

  | Format | Drawn height (px), 102-305 ft | At the ratio's edge | Scale |
  |---|---|---|---|
  | 9:16 | 450 to 627 | 289 | 0.18x to 0.40x |
  | 16:9 | 611 to 656 | 309 | 0.20x to 0.42x |
  | carousel | 949 to 998 | 474 | 0.30x to 0.63x (the largest, 998 px) |

  No change was needed.
- **Omission ledgers** (`render_log_before.json` and `render_log_after.json` (v5), 21 facts x 3 formats).
  - Every Liberty and pyramid render records the same omissions before and after.
  - The renders that changed:
    - The Rushmore band, 20-60 ft:
      - 20-23 ft now draws the person, with the subject's name and both figures.
      - 24-60 ft declines, as on rc86.
      - Before, it dropped the subject's name on 9:16 (20 and 23 ft) and the "60 FT" figure on 16:9 and the
        carousel.
  - No render after this round omits a subject's name or figure.
  - Unchanged and not from the comparators: the pyramid's "ABOUT 481 FT" on 16:9 for subjects of 700 ft and more.

## Blind likeness, round 1 (the `v3` cut-out; superseded by round 2 below)

- **Namer.** A fresh agent saw only 15 unlabelled PNGs in a neutral folder. It was not told the labels, the expected
  answer or what the test was about.
- **The Liberty crops.** Six crops cut from the render's own last frame:
  - kept only inside the landmark's outline, so no word or bar shows
  - 9:16, 16:9 and the carousel at production's Kailasa fact, plus Derinkuyu at 9:16
  - the smallest sizes: 900 ft with the pyramid excluded, at 9:16 (196 px) and 16:9 (209 px)
- **Decoys.** The pyramid and the person drawings at two sizes each, the Rushmore cut-out at two sizes, and three
  production photos (Gol Gumbaz, Kailasa, Derinkuyu).
- **Scoring.** Against a key it never saw (`likeness/round1_KEY.json`, `round1_ANSWERS.txt`): the Statue of
  Liberty was named **6/6**.

  | Crop | Confidence |
  |---|---|
  | smallest 9:16 | 90 |
  | smallest 16:9 | 90 |
  | 9:16 | 97 |
  | 9:16 depth | 97 |
  | 16:9 | 98 |
  | carousel | 99 |

  - Mean 95.
  - No decoy was called the Statue of Liberty.
  - The gate (≥ 90) held, with no margin at the smallest sizes; the review's reader then gave the 209 px 16:9 crop
    85 (R5).
- **Rushmore.** In this pack the Rushmore cut-out was named at 85 and 90. That is one reader. The review's record
  (40-58) stands, and the head stays inactive until a cut-out passes a full gate.

## Review round 2 (independent review of 394ae6a0: MERGE-AFTER-FIXES)

| # | Finding | Root cause | Change | Test (fails on 394ae6a0, passes now) |
|---|---|---|---|---|
| R1 | A corrected landmark value could post | `reference_current` accepted a stamp made against any shipped file, whatever the file now said about the run's own row: a corrected figure went through QF-110's re-check (which reads today's copy, not the video), a corrected statement went through with no re-check | shipped files kept whole in `data/reference_history/`; the run's row under the file it was checked with must equal, fact for fact (id, label, feet, context, statement, quote, source_url), the row today's file selects; `reference_facts.selected_reference(fact, rows)` | `test_a_release_that_corrects_the_runs_own_landmark_holds_it[feet/statement/source]`, `test_a_release_that_replaces_the_runs_landmark_holds_it`, `test_every_shipped_reference_file_is_kept`; the reviewer's probe: held, `drift_only` False, at the tip (2 failed on 394ae6a0) |
| R2 | The Liberty line printed "\| Unknown" | the records' `license_url` was "" and `asset_attribution` prints "Unknown" for it; no gate asked for a public-domain licence link | both NPS records name their NPGallery asset page; `credit_line_problems` flags "Unknown" as an author, title, licence or licence link, `incomplete_credit` an "Unknown" licence link (public domain too); `asset_attribution` prints a public-domain photo's source page in the licence slot when none is recorded; public-domain lines stay out of the compact form (its QF-126b pin) | the whole Liberty line asserted; no "Unknown" in any credited field; `test_a_published_credit_line_never_prints_unknown` |
| R3 | The inactive-pick test was vacuous | it asserted "not in INACTIVE", true when INACTIVE is empty | names `R_RUSHMORE_HEAD` (pinned in INACTIVE, never returned) | `test_no_pick_returns_an_inactive_landmark` (fails on 4efadf6d) |
| R4 | Evidence from a cut-out not shipped | the sheets and crops were made before the speck fix | every sheet, `render_log_after.json`, `upscale.json` and the likeness pack regenerated from v5; the README line corrected | `test_a_liberty_pick_keeps_its_footprint_and_its_likeness_floor` (drawn height per format at Kailasa, Derinkuyu and the ratio's edge; passes on 394ae6a0, whose cut-out is right; with the v3 cut-out the 9:16 Kailasa paste is 499 px against 627: fails) |
| R5 | The 209 px 16:9 Liberty read at 85 | a photo landmark could be picked up to 3x smaller than the subject (the exclusion path, 600-915 ft) | `reference_facts.PHOTO_MAX_RATIO = 2`: past it the next landmark that fits, else none | `test_a_photo_landmark_is_never_picked_past_its_likeness_ratio`; blind read below |
| R6 | The Liberty credit did not reach the carousel; every carousel with a scale slide was held | the stored poster and the slide's redrawn drawing had no lineage the ledger could follow (`ledger_photo_credits` None, `CarouselCreditHold`) | `graphics.record_poster` (the poster names its clip; kept in the stage cache), `multi_format._record_redraw` (the redraw names the run's clip and the cut-out with its credit), `ledger_photo_credits` follows `derived_from` | `test_a_carousel_scale_slide_credits_the_photo_it_shows[liberty/pyramid]`; the reviewer's probe: `ledger=['Public domain']` for both posters (None on 394ae6a0) |
| also | Invented plinth; `reference_facts.py` in no cache key | see Measurements | the faded base; `landmark_files()` includes `src/reference_facts.py` | the fade test; the cache test |

### Blind likeness, round 2 (the shipped cut-out)

Two fresh readers, each its own agent, saw only 19 unlabelled crops in a neutral folder (the key moved out before
they started): nine Liberty crops cut from the renders' own last frames (Kailasa on all three surfaces, Derinkuyu
9:16, 500 ft and the ratio's edge, 610 ft, with the pyramid excluded) and ten decoys (the pyramid and person drawings
and the Rushmore cut-out at two sizes each; four production photos: Gol Gumbaz, the Unfinished Obelisk, Kailasa,
Wieliczka). Scored against `likeness/round2_KEY.json` (answers: `round2_ANSWERS.txt`):

| Crop | Drawn px | Reader A | Reader B |
|---|---|---|---|
| smallest 9:16 (610 ft) | 289 | 97 | 96 |
| smallest 16:9 (610 ft) | 309 | 98 | 97 |
| smallest carousel (610 ft) | 474 | 98 | 97 |
| 9:16, 500 ft | 353 | 97 | 96 |
| 16:9, 500 ft | 377 | 97 | 96 |
| Derinkuyu 9:16 | 496 | 97 | 95 |
| Kailasa 9:16 | 627 | 98 | 97 |
| Kailasa 16:9 | 618 | 98 | 96 |
| Kailasa carousel | 980 | 99 | 98 |

Liberty named 18/18, minimum 95, mean 97.1. No decoy was called the Statue of Liberty. Both readers named the
inactive Rushmore cut-out (87-92): it stays inactive as briefed.

## Evidence (half size)

`sheets/`:

All from the shipped cut-out (`v5`) and the final code.

- `sheet_916.jpg`, `sheet_169.jpg` and `sheet_carousel.jpg`: before (4efadf6d) | after for Kailasa (107 ft), Derinkuyu (about
  280 ft deep), the Colossi (60 ft, the worst case: Rushmore before, declined after) and the 20 ft sweep.
- `cutout_before_after.jpg`: the cut-out, rc85 | now, on a dark and a light ground, half size.
- `cutout_crown_full_size.jpg`: the crown and torch at full size.
- `cutout_base_full_size.jpg`: the base, rc85 | now, at full size.

The renders carry no narration or evidence, so the derived ratio is withheld on both sides alike.

## Deviations

- The credit line is printed although public domain does not require it. NPGallery's credit field reads "NPS Photo",
  and the brief asks for the credit on the description. It uses the existing path for "a public-domain photo a source
  asks a credit for" (`attribution_required`). Its licence slot is the NPGallery asset page, which states the
  licence (R2).
- The credit reaches the run through the graphic's lineage record, not through a credits.json entry. No credits.json
  sits beside `data/comparators/`, and writing one into the run's pool would mix it into the photo pool.
- `image_rights.recorded_basis_ok` gains the kind `us-federal-work`. Its rule is the same as NASA's own-work rule
  (third_party False). It is the same legal basis as the accepted `commons-pd-usgov`. The lander should confirm it.
- The evidence folder is dated 2026-12-22, as the brief says; the gates file says -21.
- Fix 6 needed no code change. Its defects are the Rushmore band's, and #1 removes that band.
- Two `tests/test_r4c_scale_landmark.py` pins that rc85 had rewritten for a selectable Rushmore head return to
  rc86's form (no height selects it; the failed-redraw case uses a 103 ft subject that only Liberty fits). Both are
  marked as changed pins.

## Open risks

- **A size that gains a landmark.** A release that activates a landmark for a size that had none moves the public
  fingerprint of runs already checked at that size. They take a paid QF-110 re-check (a checker call), not a permanent
  hold. Pinning the reference row in the stamp would avoid the re-check; that was not done here.
- **The shipped files must be kept.** `data/reference_history/` must gain the file whenever
  `data/reference_facts.json` changes. `test_every_shipped_reference_file_is_kept` fails until it does.
- **A row that a release only re-words** (say, its context) holds every run checked against it, by design (R1): the
  operator decides.
- **Likeness.** The smallest sizes now drawn scored 96-98 with two fresh readers; the ratio (2) rests on those reads
  and the round-1 and review reads.
- **The depth chart's surface line** is drawn across the statue's raised arm when Liberty (305 ft) is taller than the
  depth (Derinkuyu 280 ft): both round-2 readers noted "a white bar" under the torch (crop 16). Unchanged since rc85;
  not addressed here.
- **Lineage of earlier runs.** The cut-out is a recorded source of each scale graphic: a later re-matte makes
  `lineage.source_chain` raise "Changed or missing source" for runs rendered before it, as the reference file
  already does (deploy notes).
- **The carousel room.** The carousel was measured at the room size the rc85 harness used (1296 x 1100).
  `diagram_room()` was not instantiated.
