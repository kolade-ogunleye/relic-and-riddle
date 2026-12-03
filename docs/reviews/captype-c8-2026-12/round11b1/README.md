# Captype c8, round 11b-1 (2026-12-02): R7, R8 + R10, and the 11a carry-overs

Scripts here: `story_ptr.py` (Story frame 01 of every dev run, with the pointer's geometry), `ptr_table.py` (head vs
tip table), `revert.py` (R8 and R10 reverted one at a time against `tests/test_captype_c8_r11b.py`) and
`rr_judge_shared.py` (the reviewer's judge with its row-end measure on the shared closed-word list).

## R7: raw PIL fonts and derived modules (`tests/font_role_sites.py`)
- A raw `ImageFont.truetype` / `FreeTypeFont` / `load_default` / `load` / `load_path` has no role and is never
  checked at draw, so the lister always lists it.
- Scanned modules are derived: every src module that imports PIL's ImageDraw or ImageFont, or calls a draw helper
  (`draw_run`, `_draw_tracked`). That gives 23 modules today, against the 15 that were listed by hand.
- The newly scanned sites that are not surfaces are out of scope, each with its reason:
  - `picture_qa` (an operator QA sheet);
  - `visual_critic` (it measures renders);
  - three internal makers in `font_engine`: the axis probe, `plain_face`, and the glyph raster of the caller's own
    font.
- At tip the lister reports untagged 0 and bad tags 0.
- Revert test: `test_a_raw_pil_font_in_a_drawing_module_is_listed_and_modules_are_derived`. It uses the reviewer's
  mutation (raw truetype appended to the real end_card.py) plus a new drawing module that no list names. It fails
  on the round-11a lister.

## R8: the accent bar is a src configure check
- `brand.accent_to_bar`, `brand.accent_bar_problems` and the VALIDATION_CHECKS entry `accent_bar` replace the
  evidence tool's copy, which is deleted.
- A brand whose GOLD misses 8.40 on INK or INK2 is refused at configure. The message gives the retune, or says
  that no lightness of the hue reaches the bar.
- Default, second, second-colours and third all pass, so no evidence pixels move.

## R10: the Story pointer's room comes from its drawn token
- The 96 px lead and the 110 px planned room were sized for the 36 px pointer. They are now em of the drawn size
  (`STORY_POINTER_LEAD`, `STORY_POINTER_ROOM`): 80 and 92 px at 30.
- Measured on all 25 dev runs' Story 01 (`ptr_table.txt`, default palette):
  - gap from the body's ink to the pointer's ink: 64-73 px at head, 48-57 px at tip;
  - the pad below the pointer is unchanged;
  - the block's lower edge rises 16 px on every frame.
- Pixels change only from the pointer down, except on Richat 1792737039, where the centred block moves 8 px as a
  whole.
- The pairs (before left, after right, half size) are in `pairs/`.

## Item 0 (11a carry-overs)
- CI 46931610961 on 9afbb0ee: every job is green (shards 1-8 and `test`).
- Skip diff by name against base 46617589580: 0 new and 0 gone (409 of 12924 at base, 409 of 13105 at the tip).
- The local brand_system_r4 F: the timed-out run was sequential, and its F was test 93 of 136 in collection order.
  That test is `test_every_observed_type_size_is_on_the_ladder_or_declared`, the shard-6 failure of 46915889406 that
  9afbb0ee's fixture entry fixed. It is green in CI shard 6 of 46931610961.
- `rr_judge_shared.py` is the reviewer's judge with its row-end measure on the shared list
  (`video_composer.caption_closed_end`).
  - The ruled hedge rows and the lead rows are counted apart; the guard is 3 lead rows.
  - The judge's own-list count is kept as `row_end_closed_ownlist`.
  - Tip, 9:16: row_end_closed 0, hedge rows 13, lead rows 3 (HOUSED INSIDE, SOUND THROUGHOUT, FAMOUS THROUGHOUT),
    guard ok. 16:9: all 0.
- The repo guard is `RULED_LEAD_ROWS = 3` in `tests/test_captype_c8_r11a.py`.
