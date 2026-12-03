# Layout post-merge fix row LF1 (2026-12-02)

Base: claude/freeze-int6 at 61508402. Tip: 6bfd3422 (branch claude/freeze-layoutfix-c8).

The renders are the dev corpus: 7 runs, each with 2 Story frames, an IG deck and an FB deck, so 116 frames. They were
redrawn from the runs' recipes by `mk.py` in marker mode, with the default palette. The tip renders come from 0a335837,
which still had the IG fade-in ramp that was removed at 6bfd3422 (see item 2). The tip renders for the second and
second-colours palettes were not made in the time box. The base second-colours render is in scratch.

Scripts (copies in this folder):
- an.py: band edges, stack tops, hard edges and empty ink bands per slide.
- sumr.py: the summary per deck.
- cmp.py: the subject and overlay no-regression check, read from the re-reviewer's analyze2.py.
- revert.py: the revert table.

## Item 1: band tops

**Root cause.**
- Zoned slides took the second band position only when the stack started ZONE_GAP (24 design px) under it.
- The deck's one-line kicker line sits 8 px under 1080, so a one-line slide kept its photograph at 900. That left an
  empty ink band down to type at 1088 to 1152, a third band top (Richat s06 on the board).
- Split slides never stepped at all (step=False).
- A body longer than the frame lifted the band by exactly its overflow. Aswan s04's kicker landed at 1025, between the
  two kicker lines.

**Fix.**
- There is one ZONE_GAP (0) for split and zoned slides, and splits step too. SPLIT_GAP and the step and gap parameters
  are deleted.
- A body lift is made in whole display-line pitches, so the band lands on the other kicker line.

**Measured on content slides, default palette** (bands_summary.txt), as (band edge, type top) pairs:

| deck | base | tip |
|---|---|---|
| Richat 1793272675 IG | (900,973) (900,1152) (1080,1152) | (900,973) (1080,1152) |
| 1793474843 IG | (900,973) (900,1152) | (900,973) (1080,1152) |
| other 5 IG decks | 2 ruled pairs | unchanged |
| FB, all 7 | edges 747 and 927; 2-line type 226 px under 747 | content edges all 927; type 973 / 1152-1168 |

- On IG, 0 of 7 decks pair type with the wrong edge at tip. At base, 2 did.
- Band edges per ratio at tip: IG {900, 1080}, FB {747, 927}.
- The FB 747 edge now appears only on the debate slide, whose stack top is 144 px under it.
- Covers, debates and figure slides are NON_CONTENT_ARCHETYPES: their stacks are bottom-aligned, but their edges are
  still ruled values. One example: Richat IG debate 959 -> 916 at edge 900.
- The board's Aswan s04 diagram is not in the dev corpus because the run kept no recipe. It is covered by the lift
  test instead.

## Item 2: the top edge of the photo window

**Root cause.** `_render_state.masthead_box` was set on Facebook interior slides, which draw no masthead. So the
photograph started under a box that was not there: a hard edge at y 151 with an empty ink band above it.

**Fix.**
- A Facebook interior slide has no masthead box, so its window starts at the canvas top.
- Its picker window protects no masthead box.
- An IG fade-in ramp was built, then removed: reverting it failed no test, and IG measures 0 hard edges without it.

| measure | base | tip |
|---|---|---|
| hard edges at a window top (y < 300) | 28 slides | **0** |
| empty ink bands above a photo | 32 | **0** |

The remaining rows sit at y 459-581, at the comparison's ink gutter between two windows, which is a designed seam. That
is 20 slides at tip against 20 at base, moved for FB. They are reported for a ruling and not changed.

## Item 3: 16:9 end screen

Production never makes it:
- `video_composer.compose_video` has `card = bool(end_card) and width < height`, so 16:9 gets no tail.
- `end_card.frames` has no caller in src; only tests and board tooling call it.
- The documentary is paused behind VIDEO_FORMATS (default "reel").
- The board's own inventory, board_evidence tier T4, says the same.

The board case's flat ink comes from board_motion.wide_ground_kw, which passes `ground_photo` only when the catalogue
names a last-scene photo, and the Richat REAL case names none. Stopped here, as ruled. The main.py:4028 comment ("The
16:9 end screen still draws the line") is stale.

## Item 4: the withheld Story body is recorded

**Fix.**
- `record_drawn_without` is one recorder for both ledgers, shared with the masthead row.
- `record_story_body_withheld` writes the row from the Story renderer, onto the open ledger (the board record), and from
  generate_story_sequence, onto payload layout_holds (the review card and the release-gate note).
- Each ledger gets the row once.

## No regression (default palette; noregression_default.txt)

| measure | base | tip |
|---|---|---|
| subject visible px, 152 photos | 39,058,825 | 44,727,036 (+14.5 %) |
| frames where subject visible drops more than 0.5 % | | 1 (Richat IG s02, -0.51 %; bbox top 167 -> 172) |
| overlay-on-subject (glyph share), frames worse by more than 0.001 | | 1 (the same frame, 0.666 -> 0.673) |
| covers full-bleed | 0 | 0 |

The one frame that got worse is put down to the fade-in ramp, which darkened the top 32 rows of the held window. The
ramp was removed at 6bfd3422. This is **not yet re-rendered**.

## Revert table (revert.log; tests/test_layout_lf1.py, 10 tests)

| reverted alone | result |
|---|---|
| none | 10 passed |
| item 1a: ZONE_GAP back to 24 | 3 failed |
| item 1b: body lifted by its overflow | 1 failed |
| item 2a: masthead box set on FB interior slides | 1 failed |
| item 2b: IG ramp | 10 passed, so the ramp was removed |
| item 4: renderer records no row | 1 failed |
| item 4: sequence records no row | 1 failed |

Pairs (half-size, base on the left, tip on the right):
- item1_richat_ig_s05: Richat IG s05.
- item1_1793474843_ig_s05: 1793474843 IG s05.
- item2_richat_fb_s03: Richat FB s03.
- item2_nazca_fb_s04: Nazca FB s04.

## LF1 completion (lander rulings on LF1, 2026-12-02)

**Code changes since the rulings:**
- 04b87cf2 retires item 3:
  - The board's 16:9 end-screen case is dropped from render_surfaces (now recorded as `retired`), from board_motion
    END_NAMES and its job, and from row 9.
  - end_card.frames' `ground_photo`, `flat_frame` and FLAT_GROUND_STD are deleted, along with
    board_motion.wide_ground_kw and their two tests.
  - The main.py:4028 comment is fixed.
- cfc501d2: the FB one-line kicker.
  - **Root cause:** the Facebook copy's own split height (SPLIT_PHOTO_H_FB 560, from round 2) predates the content
    frame both copies share (lane D cycle 2). Its type stands on Instagram's kicker lines, so its 747/927 edges left
    about 162 px of empty ink above the kicker, where Instagram leaves 9.
  - **Fix:** the constant is deleted. Both copies take 900/1080, which is the ruled value moved, with that reason.

**Board rows 5 and 6 at the tip**, drawn through production's entry by board.py at cfc501d2, are in
the builder's scratch (not committed). The base board is the panel-10 early-read board A. The figures below come from bm.py
(bm_base.txt, bm_tip.txt).

| mark | base board | tip board |
|---|---|---|
| band edges per deck and ratio (IG / FB) | IG {877, 883, 900}; FB {747, 927} | IG and FB {900, 1080}; Gol Gumbaz {883 (s02 figure slide, the recorded `photo_zone_shrunk`), 900} |
| hard edges at a window top (y < 300) | 18 | **0** |
| IG vs FB kicker offset under the band edge, same slide | FB is 109-153 px further down on 19 of 25 pairs | **0 px on 23 of 25 pairs** |
| Story frames carrying the item-4 row | 0 of 8 | **8 of 8**, including Richat 01 and 02 |

The two exceptions are Nazca s02 in each Nazca run, a comparison slide. Both copies share the edge, 900, but the type
top is 944 on IG and 973 on FB (+29). The two copies wrap the heading differently (the FB caption cleaning); this is
not a band position.

**Richat IG s02 re-rendered at cfc501d2:** subject visible 125,438 -> 125,438 and glyph share 0.6662 -> 0.6662,
identical to base (richat_ig_s02_rerender.json). The earlier drop came from the ramp.

**Not done in the time box:** the second and second-colours palettes, base -> tip.

## LF1 fix round (lander rulings on the LF1 review, 2026-12-02)

**S1-1, root cause.** debate and colossal_stat (ZONE_LADDER) stand on no shared kicker line: `_zone_edge` scales the
whole stack down until it clears the first band position. cfc501d2 moved Facebook's first position from 560 (747
canvas) to 675 (900), so every FB stack that cleared 747 but not 900 was set smaller (5 of 25 board FB slides).

**Fix, option (a) as ruled.** `MultiFormatGenerator.band_first(archetype, facebook)`: SPLIT_PHOTO_H_FB_LADDER (560)
for a ZONE_LADDER archetype on Facebook, SPLIT_PHOTO_H (675) otherwise. The split and zoned renderers and the
pickers' `photo_window` ask the same function. Content slides keep 900 / 1080. Ruled exception to two band tops per
ratio: two per archetype family on FB. For the captype merge (S2-2): captype's colossal_stat keep reads
`self.SPLIT_PHOTO_H_FB`; resolve it to `self.band_first("colossal_stat", facebook)` (merge-resolution item 6).

**S3-1.** Fix 2b is not redundant with 2a: 2a is the renderer's state, 2b the pickers' question (`_slide_unfit`
asks `photo_window`). It is now guarded by a test. **S3-2.** The board's dead 16:9 end-screen tooling is deleted
(wide_last, _dims, WIDE_GROUNDS, the wide_grounds keys, the endscreen_169 encoder and field branches, and their two
tests). end_card.frames' 16:9 branch is kept: the surface registry and lane E tests still call it.

**Type size, board rows 5 and 6 at 4d89924e through production's entry, default palette** (typecmp.py: per slide,
each text box's largest ink-line run in the PNG, against base 61508402 = panel-10-pre/A; typecmp_default.txt):

| copy | slides | smaller than base | box-count mismatch |
|---|---|---|---|
| FB | 25 | **0** (499af2df: 5) | 0 |
| IG | 25 | 0 | 0 |

The five S1-1 slides (Richat s05, Gol Gumbaz s02 and s07, both Nazca s07) are identical to base: edge 747 / 927, the
same runs, widths and lines. The other FB changes are content slides at 900 / 1080 with type unchanged.

**LF1 marks, same board:** hard edges at a window top 0; empty ink bands above an interior photo 0; Story frames with
the drawn-without row 8 of 8; band edges IG {883: 1, 900: 19, 1080: 5}, FB {747: 6, 900: 14, 1080: 5}. Kicker
offsets FB vs IG on content slides: 17 of 19 within 8 px; the 2 exceptions are Nazca s02 (both runs, +29, the heading
wraps differently per copy, as at 499af2df). The 6 ladder slides are outside the ruling (they stand on no kicker line).
