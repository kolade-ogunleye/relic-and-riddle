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
| Nazca 1796654372 hook | 982 | body withheld; photo band 970-1580 (610 px) | drawn; band 1006 (574 px), fallback edge, no note |
| Nazca 1796654372 reveal | 911 | body withheld; band 812 (768 px) | drawn; band 970 (610 px) |
| Nazca 1796698298 hook | 982 | body withheld; band 970 (610 px) | drawn; band 1006 (574 px), fallback edge, no note |
| Nazca 1796698298 reveal | 902 | body withheld; band 812 (768 px) | drawn; band 970 (610 px) |
| Richat 1796358116 hook | 1025 | body withheld; band 970 (610 px) | drawn; band 1049 (531 px), fallback edge, no note |
| Richat 1796358116 reveal | 749 | drawn; band 812 | unchanged |

So 5 of the 6 frames lost their body. Inventory B counted 9 frames across its passes, and the other runs are no
longer on disk.

**Fix.**
- The body is always drawn whole, and the photo band reflows under it.
- `story_copy_budget` is now only a record. Round 2 (lander ruling 4): the minor note `story_copy_over_budget` ("the
  photograph shows less") fires only when the ruled fallback edge leaves the photograph under a readable floor,
  `STORY_PHOTO_FLOOR` = 500 px (budget: ink foot 1056). The floor comes from these frames. The three hooks on the
  fallback edge keep 574, 574 and 531 px with their subjects whole: the hummingbird with its head and beak, and the
  Richat rings (confirmed by the independent review). `copy_bottom`'s 201 px strip did not. 500 sits under the
  smallest band shown readable. As first built, the note fired on every hook with a body (36-79 px "over" a 946
  budget); none of the six real frames gets it now.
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

**Photo attribution.** Each photograph is taken from the run's provenance (the frame's `photo_credit` and the
photo's `credits.json` record). Each is adapted: cropped, text added, re-rendered at half size.

| Frames | Photograph | Author | Licence |
|---|---|---|---|
| Nazca 1796654372 and 1796698298 hooks | "Nazca Lines Hummingbird", commons.wikimedia.org/?curid=29623932 | Unukorno | CC BY 3.0, creativecommons.org/licenses/by/3.0 |
| Nazca 1796654372 and 1796698298 reveals | "Nazca Lines from 3m in height", commons.wikimedia.org/?curid=2370288 | Y.Shishido | CC BY 2.5, creativecommons.org/licenses/by/2.5 |
| Richat 1796358116 hook | "Richat Structure, Mauritania - 6 January 2023 (52616008386)", commons.wikimedia.org/?curid=143262724 | SentinelHub | CC BY 2.0, creativecommons.org/licenses/by/2.0 |
| Richat 1796358116 reveal | "Richat Structure ISS030-E-12516", commons.wikimedia.org/wiki/File:Richat_Structure_ISS030-E-12516.jpg | NASA | Public domain (the licence asks for no attribution) |

## D-09: archive boilerplate in Instagram alt text

**Where.** `multi_format.slide_alt_text` takes "Photo: ..." from `_photo_subject`, which read the photo's
`credits.json` description. It joined every line, then cut at the first sentence. Real alt texts from the runs'
`carousel_draw/draw.json`:

- `Photo: Contains modified Copernicus Sentinel data [2023], processed by Sentinel Hub/Pierre Markuse Richat Structure, Mauritania - 6 January 2023 Image is about 77 kilometers wide Try out the EO Browser!`
- `Photo: Eye of the Sahara, Mauretania Date: 2019-11-13 Sentinel-2 L1C + Modified True Colour script Author: ... Contains modified Copernicus Sentinel data [2019], processed by Sentinel Hub Inspect in EO Browser.`
- `Photo: iss069e005471 (April 26, 2023) --- The Richat Structure, ...`

**Rule (topic-agnostic).**
- Caption lines: the description is split on line breaks and on ` --- `. A line is left out when it is:
  - a record field (`Date:`, `Author:`, `Source:`, `Published:`, `Keywords:` and so on);
  - a credit, licence or link line (`Contains`, `processed by`, `Photo by`, `Courtesy`, `©`, `(cc)`, `Try out`,
    `Inspect in`, `www.`, `http`);
  - a bare catalogue identifier.
- Round 2, ruling 1 (English when it exists). The caption is the first remaining line in Latin script with an English
  function word (the, of, in, on, at, from, with, and, for, by). Without one, it is the first Latin-script line, then
  the cleaned file title, and only then the first line.
- Round 2, ruling 2 (name the subject). The file title is cleaned: `File:`, the extension, `(3209890679)`,
  `(The Met 444626)`, a leading date number, a trailing frame number and `- panoramio` are stripped. The alt text
  leads with this title when its head phrase (the words before its first with, of, from, in, and, at or on) shares
  no word with the caption.
  - The head phrase, not the whole title, is what the ruling's own Damascus 10 case needs. "Knife with an Ivory
    Handle" shares "ivory" with the caption, yet the caption never names the knife.
  - A title that reads as a file name (camelCase or letters run into digits: `DromonEB01`,
    `MadridSkylitzesFol34v`, `Colossi of Memnon R01`) never leads.
- Catalogue numbers inside the caption (`iss069e005471`, `1958.1202.1`) are dropped too.

**Measured on every `credits.json` record in the dev assets.** Of 279 records, 67 change. None of them gains
boilerplate, and every changed alt text was read. Examples:

| Before | After |
|---|---|
| Richat Structure, Mauritania Date: 2020-01-27 Sentinel-2 L2A + True Color Script Author: ... Inspect in EO Browser | Richat Structure, Mauritania |
| Contains modified Copernicus Sentinel data [2023], processed by ... Try out the EO Browser! | Richat Structure, Mauritania - 6 January 2023 |
| iss069e005471 (April 26, 2023) --- The Richat Structure, also known as ... | The Richat Structure, also known as ... |
| Lycurgus Cup, Roman, 4th century AD, British Museum, 1958.1202.1 | Lycurgus Cup, Roman, 4th century AD, British Museum |
| PUBLISHED: www.mc-doualiya.com/... The Colossi of Memnon ... | The Colossi of Memnon (known to locals as el-Colossat, or es-Salamat) are two massive stone statues of Pharaoh Amenhotep III |
| Trepanned skull, New Britain Wellcome Images Keywords: indigenous: weapons; Ethnography | Trepanned skull, New Britain |
| (cc) David Berkowitz www.marketersstudio.com (Obelisk 12, 14, 15, 17) | Unfinished Obelisk - Aswan - Egypt |
| Mosaik im Bernsteinzimmer --- Mosaic in the Amber Room --- Мозаика ... (Amber 19) | Mosaic in the Amber Room |
| Russland - St. Petersburg - Das Bernsteinzimmer - ... --- The Amber Room panoramic photo ... (Amber 02) | The Amber Room panoramic photo from May 11, 2012 |
| Янтарная комната в Царском селе (Amber 09-11, 13, 14, 17, 18) | Reconstructed Amber Room |
| National Archaeological Museum, Athens, Greece. --- Ο Μηχανισμός ... (Antikythera 06, 07, 09-12) | The Antikythera Mechanism, National Archaeological Museum, Athens, Greece |
| early 19th century, Iran, Hilt: walrus ivory Blade: ... (Damascus 10) | Knife with an Ivory Handle and Qur'anic Inscriptions, early 19th century, Iran, Hilt: walrus ivory |
| 19th century, Indian, Steel, agate, Arms and Armor (Damascus 12; 11, 14-19 alike) | Sword (Shamshir), 19th century, Indian, Steel, agate, Arms and Armor |
| 1553, Engraving, Drawings and Prints (Roman concrete 22) | The Pantheon, broken away to show the interior, from "Speculum Romanae Magnificentiae", 1553, Engraving, Drawings and Prints |

**Known limits.**
- A Latin-script title in another language can lead: Nazca 09 gives "Náhorní plošina Nasca, Arriving at the Nazca
  lines", and Tunguska 15 gives "Srednesibirskoe ploskogorie vid s reki Tunguska, On Toungouska". Both are true to the
  picture.
- "Göbeklitepe Ören Yeri 2023, Göbeklitpe" keeps the uploader's typo.
- Damascus 10 still drops its "Blade: watered steel" line (first caption line only).

## Tests

- `tests/test_layout_c8_r6.py`: the budget never withholds, and its note fires only under the 500 px photo floor; the real Nazca and Richat hook bodies are drawn whole with
  `copy_top` and at least 400 px of photograph; a round-6 withheld record is a major `story_text_incomplete`.
- `tests/test_layout_lf1.py`: a run's Story draws every body, and the card's ledger has no Story withheld row.
- `tests/test_carousel_content_2026_10_28.py`: fourteen real-shaped records give a plain caption. Round 2 adds
  Amber 19, 02 and 09, Antikythera 06, Damascus 10, Obelisk 12 and a file-name title.
- These were restated (each asserted the old withholding or a quantised hook edge): `test_brand_overhaul_2026_10_29`, `test_layout_c8_r3`,
  `test_captype_c8_r11b`, `test_freeze_c5_plates`, `test_still_layout_2026_10_28`.
