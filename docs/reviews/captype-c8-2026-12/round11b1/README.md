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
