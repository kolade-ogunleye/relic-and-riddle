# maps16 round 6b-1 (lander rulings on round 6a, items 0-2), 2026-12-02

Tip 8aae9e8e (render code). Scratch and scripts: `the scratch folder qf-scratch-c8\maps16\round6b\`.

## Step 1: the 3 Amber route 16:9 "calm-stain" rows are the stops' own ink glyphs
`amber_route_169_stain_crops.jpg` shows each crop three times, top to bottom: base, round 5, and round 5 with the
pixels the stain measure counted in red. From left to right the crops are CATHERINE, PALACE, KHOLAT SYAKHL and
Damascus 9:16 LEBANON.

- At base the stops sat on dark plates at other positions. At tip they are drawn in ink with no plate (`step ink -1`).
- `round5\stain.py` counts gold home pixels that got 20 % darker within 40 px of a label. It never left out the
  label's own glyphs.
- All 2342 + 2342 + 3684 px are glyph pixels of a drawn stop: 100 % fall inside a recorded alpha mask, 0 px are ground.
  CATHERINE's 2342 are PALACE's glyphs inside its 40 px ring.
- There is no calm, no route line and no stop mark in the count. The measure is corrected, not the render.
  `stain6b.py` splits each row into own glyph px, px inside a recorded held-plate box (F5), and ground px.

Corpus round 5, default palette:

| rows of 200 px or more, frames that agree (0.97 or more) | old measure | ground px only |
|---|---|---|
| Amber route 16:9 CATHERINE / PALACE / KHOLAT SYAKHL | 3 | 0 (all glyph) |
| held plates: Adrar x4, Amber route 9:16 x2, Lazio 9:16 | 7 | 0 (all inside the plate box; F5) |
| Damascus 9:16 LEBANON (350 px; round 5v's top-25 print cut it off) | 1 | 0 (rows 627-633: the top of the DAMASCUS OLD CITY site plate, 3 px higher at tip) |
| **unexplained calm-crossing rows** | | **0** |

The second palette has 0 rows of 200 px or more. The second-colours palette has no base renders to compare with.

## Step 2: Hal Saflieni leader fallback
- **Root cause.** `leader_marker` used the bounding box of the site's island as an obstacle. Malta lies NW-SE, so
  the box also covered open sea. The dot sat 63 px from the box's right edge and 88 px from its bottom. That is less
  than MARKER_LABEL_CLEAR plus the longest leader (24 + 48 px) on every side. So every leader place failed, and the
  name fell back to the first place inside the frame, over the island (on a plate).
  - This was measured with the diagnostic harness `harness6b.py` (`DIAG_LEADER=1`), which re-runs the layout:
    - with the box: fallback;
    - with the box but no small-island mask: fallback;
    - with the island's shape kept visible: a clear place over the sea to the north-east.
- **Fix (8aae9e8e).** The island's own shape is kept visible, joined with the small land parts that were already
  protected, instead of its bounding box.
  - New test: `tests/test_maps16_round6b_2026_12_02.py`, a diagonal island. It fails at d910b719 and passes at
    8aae9e8e.
  - The 10 existing leader_marker tests pass.
- **16:9** (`map__hal_saflieni_hypogeum_1792949304__169__default.jpg`): the name is on a 48 px leader over the sea,
  with no plate. The island is fully visible, and the worst contrast is 5.89.
- **9:16: not fixed. It is unchanged from round 5 (byte-identical) and still falls back, covering 28 % of the
  island.**
  - The 9:16 framing is closer (0.70 degrees), so the island is large around the dot. With the shape kept visible,
    no leader of 48 px or less reaches a clear place.
  - Without the island mask, the layout finds a place below the dot, which is again over the island.
  - This is a framing and leader-length limit, not the box defect. It is left for the lander:
    - (i) a ruled fallback;
    - (ii) let a leader past MAP_LEADER_MAX reach the coast when the site's own island is the only thing in the way;
    - (iii) frame the 9:16 close-up wider.

## No-regression set (tip 8aae9e8e, default palette, `round6b\summ_nr.txt`)
The set is 16 renders: Hal x2, Bosnia and DR Congo x2 each, and 10 corpus controls.

- **Declined:** 0.
- **Labels under 4.5:** 0 of 116 rmeasure rows.
- **Withheld:** CYPRUS only (Damascus 16:9).
- **Controls:** byte-identical to corpus_r5 on PNG and plates.json. layout.json differs only by round 6a's 3
  country keys.
- **Hal 16:9:** changed as described above. Hal 9:16 is identical.
