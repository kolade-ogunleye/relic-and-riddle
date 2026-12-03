# Layout c8, round 6 (builder r6, 2026-12-01): the Story copy budget, F9 records, the 16:9 end screen's ink zone

Base 1a29f7ac; round 5 f0cb0696; round 6 code 6298a75f. Measure: the reviewer's marker-colour method
(C:\tmp\qf-scratch-c8\layout\r6\: mk_social.py, analyze.py, compare4.py, copied from r5). Base renders are the
reviewer's `base_marker_<palette>`. Default palette = the measure, second = the check. No API call, no spend, no
third-party call.

Files: `budget_base.json` (the ink foot of every dev Story frame, body whole / withheld / 4 / 8 words, at f0cb0696),
`cmp_story_d.txt` / `cmp_story_s.txt` (compare4, Story), `thennow_records.json` (F9), `revert.log`, `pairs\`.

## 1. The Story copy budget

### Measured first: what fits an ink foot of 540 px at the type tokens
The 18 dev Story frames (every run with Story recipes) were re-laid at f0cb0696 with the body as written, withheld,
and cut to 4 and 8 words (`budget_base.json`; the cut variants are measurement only, never drawn).
- The fixed copy alone, kicker + the two title fields at the Story's size (112-150 px) + the TASL credit (0-6
  lines) + the hook's pointer, ends at **594-787 px on a reveal and 870-943 px on a hook**.
- So **0 body words fit 540**: the fixed copy is already 54-403 px past it. The least foot on any frame is 594 (a
  reveal with no credit: kicker 308-338, title 364-594).
- Each body line costs 58 px (b_step) plus the body gap: a whole body (2-3 lines) adds 104-201 px.

### Construction (topic-agnostic; src/multi_format.py)
- `STORY_INK_FOOT` = the lower quantised band edge less STORY_ZONE_GAP. `story_copy_budget()` draws the body
  **whole** when the frame's ink foot with it stays within the budget, else withholds it **whole**. It is never cut at a
  word or a sentence, and never set under its token. The kicker, the title, the pointer and the credit are never cut.
- The band edges come from the measured feet without the body: **812** (every reveal: 594-787 + 24) and **970**
  (every hook: 870-943 + 24). Before they were 950/1060. There are still two positions, and the fallback fires 0 times
  (it fired once at f0cb0696: 1796046522 hook at 1170).
- Recorded per frame in `copy_budget` {budget, ruled 540, ink_foot_with_body, ink_foot, body, over_by}.
- `body_source` keeps the slide's text, and `body_drawn` is "".
- Release check (src/video_qa.py):
  - A body withheld by the budget is not a "story_text_incomplete" (a body cut short still is).
  - `story_copy_over_budget` (minor) fires when a foot passes the upper edge.
- Writer: unchanged, and recorded. The script stage still writes and fact-checks the Story body (fact_checker reads
  it as on-screen text), so the checked set is a superset of what is drawn.
  - The frame *selects* (draws or withholds whole).
  - Retiring the body from the writer prompt (`story_body_word_limit`) is a prompt change. It is left to the lander
    and the captype stream; a minimal validator change would reject every script, since 0 words fit.
- The zones-off and poll frames keep their body (`STORY_COPY_BUDGET`, `zoned`).

### Counts (marker method), base -> r5 -> r6
| item | default (measure) | second (check) |
|---|---|---|
| Story placements < 0.75x base | n/a -> 7 of 12 -> **3 of 12 (25 %)** | 8 -> **7** |
| visible subject px, Story | 10.04M -> 5.75M -> **7.12M** | 10.88M -> 6.02M -> **7.13M** |
| Nazca reveal x4 | -> 0.64 -> **0.779** | -> **0.703** |
| hooks (6) | 0.78-1.32 -> **0.93-1.40** | 0.81-1.43 |
| type / credit on the labelled subject | 12 -> 0 -> **0** | 0 |
| copy + credit inside the safe box | -> 12/12 -> **12/12** (credit foot <= 890) | 12/12 |
| subject >= 90 % clear of the bars | -> 12/12 -> **12/12** (0.955-1.0) | 12/12 |
| band tops (Story) | 950/1060 -> **812/970**; fallbacks 1 -> **0** | |

**Not met: the 3 remaining (25 %) are infeasible at the type tokens under the gates.** All three are reveals whose
labelled subject fills the frame's height: 1793272675 and 1793474843 (box y 0.00-0.99), and 1795857682 (0.06-0.97).
- With copy_top, the visible subject is at most the rows from the band edge to the reply bar (1580), plus the 10 %
  bar allowance: about 1 027 px per row.
- 0.75x needs:
  - 1 171 rows (1793474843): band edge <= 449;
  - 1 171 rows (1793272675): edge <= 449;
  - 1 093 rows (1795857682): edge <= 527.
- The least reachable edge is 618 (kicker + title, no body, no credit). That is ratio 0.60-0.64 even with no body at
  all, and this round draws 0.52-0.57 at the shared 812 edge.
- copy_bottom is worse (the copy would end at the safe box's foot, 1248).
- Only copy on the subject (forbidden) or a gate change reaches 0.75x.
- Second palette: its base draws the Nazca reveal at 1.133M px (default 1.023M), so the same r6 frame reads 0.703.
- For the lander: (a) record these as exceptions, or (b) rule on the gate (e.g. the 90 % bar-clear gate on
  full-height subjects, or a kicker-less reveal).

## 2. F9: then-and-now and bridge records
- `then_now.pane_records()`: the clip's layout record in a two-photo form ("panes": then, now), with the board's
  fields from the worse pane.
- Each pane's subject comes from the photo system's mask where one is known, else the pane's central region (the
  production rule).
- render_surfaces writes it under `thennow__<topic>__<tag>`.
- Pixels unchanged (the placement is not changed).

| case | THEN covered share of subject | NOW |
|---|---|---|
| Memnon 9:16 | 0.103 | 0.048 |
| Memnon 16:9 | 0.044 | 0.037 |
| Roman 9:16 | 0.104 | 0.048 |
| Roman 16:9 | 0.073 | 0.072 |

**Not met (<= 0.02).** None of the four photos has a reviewed box or a photo-system mask, so production's subject
is each pane's central region (0.15-0.85 x 0.12-0.88).
- Every documented marker place lies inside it by geometry:
  - 9:16: the THEN marker's rows 316-508 sit inside the pane's central rows 92-676, and every column candidate's
    x-range (137-824) overlaps 162-918;
  - 16:9: the markers sit at y 155-335, inside 130-950, and both "inner" and "outer" overlap x 144-816.
- No place choice reaches 0.02. A construction that does needs the markers off the photographs (for example, on an
  ink band at the divider). That is a then-and-now redesign; it is proposed and not built this round.
- Bridges already emit records through `frame_record` (round 3); they were not re-rendered this round.

## 3. Round-3 items
- **16:9 end screens.** `end_card.endscreen_zone`: at rest the text column is INK to x = 1040 (the video slot less
  END_SCREEN_GAP). It feathers over 200 px into the photograph (edge.slope_max), and the dim eases in as before, so
  the first frame is still the narration's last.
  - `stats["zones"]["photo_zone"]` is the photo zone. The record's subject is that zone's central region
    (x >= 1172), which the column's text (x <= 1040) never touches.
  - Measured on the owned render: see "panel_measures" below.
- **Gol Gumbaz s02**: measured in the same owned render.
- **The Nazca wing**: not visible. At r6 the hook's photo zone opens at 970 (1060 before). Its top edge holds
  desert and the dune's rim, and no foreign object (`pairs\nazca_hook_photo_top_edge__r6.jpg`).
- **L5 grid tile (Aswan obelisk)**: not built this round (time box). The Aswan covers are insets again (round-5
  rulings), and the grid tile is still `grid_crop`'s centre square.
