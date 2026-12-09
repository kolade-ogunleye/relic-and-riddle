# rc-story (2026-12-08): U-20 Story body always drawn, D-09 alt text without archive boilerplate

Base `c60c6942`. Evidence frames are re-rendered from the real dev runs' kept recipes
(`stories/still_layout.json`: photo, slide copy, kicker step, title size), at base and at this branch, half size
(540x960). The Nazca "before" frames match the runs' delivered frames (mean absolute difference about 1 grey level).
The Richat run was drawn on 2026-12-03 code, so its photo window differs a little from today's base. Its text and
bands match.

## U-20: a Story frame drawn without its body

**Root cause.** Layout c8 round 6 (LF1) gave the zoned Story frame a copy budget, `STORY_INK_FOOT` = 788 px. That is
the lower quantised band edge (812) less the 24 px zone gap. A body whose ink foot passed it was withheld whole
(`story_copy_budget` set `body: "withheld"`). The frame was drawn without the signed sentence. The only record was a
drawn-without row on the run's ledger. The copy itself always fitted: the safe box held it, and the upper band edge
(970), or the ruled fallback edge, had room for it. Measured on the three dev runs still on disk:

| Frame | Ink foot with body | Before (base) | After |
|---|---|---|---|
| Nazca 1796654372 hook | 982 | body withheld; photo band 970-1580 (610 px) | drawn; band 1006 (574 px), fallback, note "36 px over" |
| Nazca 1796654372 reveal | 911 | body withheld; band 812 (768 px) | drawn; band 970 (610 px) |
| Nazca 1796698298 hook | 982 | body withheld; band 970 (610 px) | drawn; band 1006 (574 px), fallback, note "36 px over" |
| Nazca 1796698298 reveal | 902 | body withheld; band 812 (768 px) | drawn; band 970 (610 px) |
| Richat 1796358116 hook | 1025 | body withheld; band 970 (610 px) | drawn; band 1049 (531 px), fallback, note "79 px over" |
| Richat 1796358116 reveal | 749 | drawn; band 812 | unchanged |

So 5 of the 6 frames lost their body. Inventory B counted 9 frames across its passes, and the other runs are no
longer on disk.

**Fix.**
- The body is always drawn whole, and the photo band reflows under it.
- `story_copy_budget` is now only a record. Its budget is the upper edge's ink foot (946). `over_by` counts only when
  the ruled fallback edge is taken, and the release check states it as a minor note (`story_copy_over_budget`: "the
  photograph shows less").
- If a body is ever not drawn whole, `story_text_incomplete` (major) now catches it. The round-6 exemption for a
  withheld body is gone.
- A body that cannot fit the Story box at all is still refused loudly (QF-23 `TextFitError`). It is never cut.

**Second defect found while rendering.** With the body drawn, the hooks' copy no longer fitted either `copy_top`
edge. `story_zone_plan` only considered the ruled `copy_top` fallback when no construction fitted at all, so
`copy_bottom`'s 470 edge won. That left the hook's photograph as a 201 px strip at the top of the frame. The fallback
now competes on subject area whenever no `copy_top` edge holds the copy, and it wins on all three hooks (531-574 px of
photograph). See the `*_hook_after.jpg` files.

**Removed (net code deletion).** `record_story_body_withheld`, `restore_story_body_omissions`, `_story_layout`,
`STORY_BUDGET_RULE`, `STORY_INK_FOOT_RULED`, the withhold branch in the renderer, the `main.py` restore call and the
video-QA exemption. The packaging cache keys on `src/multi_format.py`, so frames drawn under the old rule are redrawn.

**Trade-off.** A reveal frame's photograph is 158 px shorter (768 to 610 px), and a hook's is 36-79 px shorter. The
signed sentence is on the frame, and the photo's subject stays visible on all six frames.

Files: `<topic>_<run>_<frame>_before.jpg` / `_after.jpg`.

## D-09: archive boilerplate in Instagram alt text

**Where.** `multi_format.slide_alt_text` takes "Photo: ..." from `_photo_subject`, which read the photo's
`credits.json` description. It joined every line, then cut at the first sentence. Real alt texts from the runs'
`carousel_draw/draw.json`:

- `Photo: Contains modified Copernicus Sentinel data [2023], processed by Sentinel Hub/Pierre Markuse Richat Structure, Mauritania - 6 January 2023 Image is about 77 kilometers wide Try out the EO Browser!`
- `Photo: Eye of the Sahara, Mauretania Date: 2019-11-13 Sentinel-2 L1C + Modified True Colour script Author: ... Contains modified Copernicus Sentinel data [2019], processed by Sentinel Hub Inspect in EO Browser.`
- `Photo: iss069e005471 (April 26, 2023) --- The Richat Structure, ...`

**Rule (topic-agnostic).**
- The caption is the description's first line (lines split on line breaks and on ` --- `) that is not a record field
  (`Date:`, `Author:`, `Source:`, `Published:`, `Keywords:` and so on), a credit, licence or link line (`Contains`,
  `processed by`, `Photo by`, `Courtesy`, `©`, `Try out`, `Inspect in`, `www.`, `http`), or a bare catalogue
  identifier.
- Catalogue numbers inside the caption (`iss069e005471`, `1958.1202.1`) are dropped too.
- With no caption line left, the file title is used, as before.

**Measured on every `credits.json` description in the dev assets (261).** 29 change, and none of them gains
boilerplate. Examples:

| Before | After |
|---|---|
| Richat Structure, Mauritania Date: 2020-01-27 Sentinel-2 L2A + True Color Script Author: ... Inspect in EO Browser | Richat Structure, Mauritania |
| Contains modified Copernicus Sentinel data [2023], processed by ... Try out the EO Browser! | Richat Structure, Mauritania - 6 January 2023 |
| iss069e005471 (April 26, 2023) --- The Richat Structure, also known as ... | The Richat Structure, also known as ... |
| Lycurgus Cup, Roman, 4th century AD, British Museum, 1958.1202.1 | Lycurgus Cup, Roman, 4th century AD, British Museum |
| PUBLISHED: www.mc-doualiya.com/... www.giordanowines.co.uk/... The Colossi of Memnon ... | The Colossi of Memnon (known to locals as el-Colossat, or es-Salamat) are two massive stone statues of Pharaoh Amenhotep III |
| Trepanned skull, New Britain Wellcome Images Keywords: indigenous: weapons; Ethnography | Trepanned skull, New Britain |
| The Unfinished Obelisk (cc) David Berkowitz www.marketersstudio.com | The Unfinished Obelisk |

**Known limit.** A multilingual record keeps its first-language line. For example, the Amber Room's
`Mosaik im Bernsteinzimmer --- Mosaic in the Amber Room --- ...` now gives `Mosaik im Bernsteinzimmer`. The old text
was all three languages run together. Picking a language is out of scope for this row.

## Tests

- `tests/test_layout_c8_r6.py`: the budget never withholds; the real Nazca and Richat hook bodies are drawn whole with
  `copy_top` and at least 400 px of photograph; a round-6 withheld record is a major `story_text_incomplete`.
- `tests/test_layout_lf1.py`: a run's Story draws every body, and the card's ledger has no Story withheld row.
- `tests/test_carousel_content_2026_10_28.py`: seven real-shaped archive descriptions give a plain caption.
- These were restated (each asserted the old withholding or a quantised hook edge): `test_brand_overhaul_2026_10_29`, `test_layout_c8_r3`,
  `test_captype_c8_r11b`, `test_freeze_c5_plates`, `test_still_layout_2026_10_28`.
