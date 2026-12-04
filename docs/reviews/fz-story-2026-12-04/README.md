# FZ-STORY · 4 December 2026

Base `da624995`. The measurements compare that commit with the uncommitted Story fix. The same verified copy and photograph drive each side of each pair. Each frame row names its source image, palette, matching method, measurements and before/after JPEG. The left and right halves each show a 1080 × 1920 frame at 540 × 960.

## Findings

1. **On-frame credits.** The panel identifies `19_commons.jpg` as Richat's reveal photo. Its source record names NASA, marks it public domain and sets `attribution_required` to false. Richat's hook uses a separate CC BY 2.0 SentinelHub photograph. At base, `src/multi_format.py:5541` returned no lines for the NASA record. The composer drew credits only when the licence required them, and the release report skipped the same photos at base line 5717. The tip draws full attribution for licensed photos and a courtesy acknowledgement from a recorded creator or source for PD and CC0. Missing provenance holds a candidate or a saved recipe. The release report checks the saved credit element's text and bounds alongside its source, completeness, type size and contrast.
2. **Withheld signed copy.** The reported board omission could not be reproduced. The Richat rows are at `surfaces.json:11831` and `:11840` in panel A, under `surface_omissions`. The board reads that ledger at `board_evidence.py:477`. The layout record describes geometry. A separate review-card defect was reproducible: `main.py:3774` clears prior holds, and the Story checkpoint at `src/checkpoints.py:87` returns the delivered files on a hit without invoking the generator that populated `layout_holds`. The tip reads the delivered Story layout after final QA, so a warm run or a tighter redraw supplies the final body and measured reason to the same recorder the fresh draw uses. Telegram reads those holds at `src/telegram_bot.py:2338`.
3. **Placement.** At base, `src/multi_format.py:933` projected a horizontal slice of an already fitted full-height image, and line 2154 painted ink over the rest. Starting an ink band at output row 970 consequently made the source crop begin at normalized y = 970/1920 on Richat's hook. The tip centres the source region inside the actual visible band, clamps at the picture edges, and uses that window for pixels and measurements. The normal photograph retains the original cover scale. Designated whole-image sources retain their native-size ceiling. Reviewed full-bleed placement also checks the centre and the organic UI clearance.

| Panel A Richat | Source y range at base | Source y range at tip | Tip on-frame credit |
| --- | --- | --- | --- |
| Hook | 0.5052–0.8229 | 0.3283–0.6460 | Full CC BY 2.0 attribution to SentinelHub |
| Reveal | 0.4229–0.8229 | 0.3000–0.7000 | `Photo: NASA`, box (86, 630)–(256, 649), 8.34:1 |

The hook's source-region centre is y = 0.48715 after removal of the photograph's existing caption strip. The reveal's is y = 0.5. The published layout uses coordinates normalized to the cleaned photo.



## Measured results

| Story measure | Base | Tip |
| --- | ---: | ---: |
| Frames delivered | 111 | 115 |
| Frames refused | 7 | 3 |
| Photos without a visible on-frame credit | 40 | 0 |
| CC BY or BY-SA credits missing | 0 | 0 |
| Withheld signed bodies | 93 | 108 |
| Withheld bodies missing a board omission | 0 | 0 |
| Withheld bodies missing a fresh review-card omission | 0 | 0 |
| Withheld bodies missing a cached review-card omission | 93 | 0 |
| Source-region centres outside the crop | 29 | 0 |
| Frames with a text or credit box outside the Story safe box | 0 | 0 |
| Frames below 90% organic UI clearance | 0 | 0 |
| Delivered frames below either contrast gate | 0 | 0 |
| Minimum contrast on the delivered JPEG | 7.57:1 | 7.57:1 |
| Minimum contrast after platform recompression | 4.67:1 | 4.66:1 |

| Palette | Drawn base → tip | Missing credit | Centre outside | Withheld bodies | Missing on warm card | Minimum area / base |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| default | 55 → 56 | 20 → 0 | 25 → 0 | 54 → 56 | 54 → 0 | 0.794× |
| second | 48 → 51 | 19 → 0 | 0 → 0 | 31 → 44 | 31 → 0 | 1.000× |
| second-colours | 8 → 8 | 1 → 0 | 4 → 0 | 8 → 8 | 8 → 0 | 1.000× |

Of the 111 frames with a delivered base image, 0 fall below the 0.75× area floor. The smallest ratio is 0.79427×. The tip retains 100.00% of the maximum source-region intersection possible at the chosen scale on its least favourable frame. Its lowest subject clearance from the organic UI is 100.0%.

On the panel’s 24 recipe replays, missing credits went from 3 to 0, crop misses from 8 to 0, and missing warm-card rows from 23 to 0. Summed drawn subject area was 18,541,440 → 18,541,440 px². The smallest area ratio on this subset was 1.000×.



## Method

## Corpus and measurement

The fixture catalogue names 29 distinct runs. Twenty-eight supply a signed Story hook and reveal, giving 56 images per palette and 168 attempts per tree. The older Richat long-form run `1792740961_long` has neither a verified Story script nor a saved Story frame. The Richat run reported in this brief is already among the 28. [Fixture catalogue](../freeze-panel-2026-11-04/fixtures/fixtures.json)

Seven runs saved the frame recipes. For the other 21, the source was recovered from the run's archived JPEG and verified against the original local photograph. Matching used image features and geometric alignment, followed by a pixel-correlation check. The per-frame CSV records the source path relative to the development fixture root, the matching method, inliers and correlation. Replay used the same photograph and the same signed copy at base and tip. The four panel runs provide a separate calibration. All 24 base frame hashes matched the corresponding archived A, B and C surfaces.

The credit measurement checks that the glyph cores on the final image contain their recorded ink colour. The omission checks require the withheld words, the budget rule and a reason in the board and review-card paths. The warm-card check restores from saved layout, with a separate two-pass coordinator integration test. The crop check uses the source after caption stripping, independently projects its centre, and correlates sampled image pixels against the recorded source window. Drawn area is the clipped subject box on the output canvas. In this corpus every source resolves to CENTRAL. The reviewed-box regression uses an off-centre, coordinate-marked source to check the pixels drawn by the same composer.

Title, credit and other text boxes were checked against `safe_box("story")`, x 65–1015 and y 269–1248. The subject measurement uses the organic UI’s separate y 269–1580 window and its 90% criterion. Contrast was measured on the quality-95 JPEG and on the platform recompression using the shipped contrast reader. The 340 px organic bottom inset remains the lander’s assumption. Safe box


4. **Headlines that the base refused.** Aswan's comma in `OVER 1,000 TONS` and the descender in other headings extended below a baseline that the next row treated as clear. The composer now measures the previous row’s descent before placing the next row. On the default Aswan reveal, the 2 px overlap became a 13 px gap at the same 124 px title size. The second palette's Odesa hook also exhausted the narrow title measure and tried only single-line fields in its 912 px emergency column. At the single-line floor, `CARVED UNDERGROUND` needed 915.30 px. Its three full-column rows measure 899.91, 342.63 and 670.50 px at the existing 120 px wrap floor. Both changes apply to Story headings across topics. Line placement · Wide-column fit



## Evidence pairs (half size, base left, fix right)

A representative set: Richat (the panel case), Aswan and Odesa (headline fits changed), and one Amber control, on all three palettes. The full 115-frame replay stayed in the builder's scratch.

- [default__amber_room_heist_1792790550__story_story_01_hook.jpg](default__amber_room_heist_1792790550__story_story_01_hook.jpg)
- [default__amber_room_heist_1792790550__story_story_02_reveal.jpg](default__amber_room_heist_1792790550__story_story_02_reveal.jpg)
- [default__odessa_catacombs_1792970549__story_story_01_hook.jpg](default__odessa_catacombs_1792970549__story_story_01_hook.jpg)
- [default__odessa_catacombs_1792970549__story_story_02_reveal.jpg](default__odessa_catacombs_1792970549__story_story_02_reveal.jpg)
- [default__odessa_catacombs_1793098390__story_story_01_hook.jpg](default__odessa_catacombs_1793098390__story_story_01_hook.jpg)
- [default__odessa_catacombs_1793098390__story_story_02_reveal.jpg](default__odessa_catacombs_1793098390__story_story_02_reveal.jpg)
- [default__odessa_catacombs_1793100750__story_story_01_hook.jpg](default__odessa_catacombs_1793100750__story_story_01_hook.jpg)
- [default__odessa_catacombs_1793100750__story_story_02_reveal.jpg](default__odessa_catacombs_1793100750__story_story_02_reveal.jpg)
- [default__richat_structure_sahara_eye_1792737039_short__story_story_01_hook.jpg](default__richat_structure_sahara_eye_1792737039_short__story_story_01_hook.jpg)
- [default__richat_structure_sahara_eye_1792737039_short__story_story_02_reveal.jpg](default__richat_structure_sahara_eye_1792737039_short__story_story_02_reveal.jpg)
- [default__richat_structure_sahara_eye_1792778206__story_story_01_hook.jpg](default__richat_structure_sahara_eye_1792778206__story_story_01_hook.jpg)
- [default__richat_structure_sahara_eye_1792778206__story_story_02_reveal.jpg](default__richat_structure_sahara_eye_1792778206__story_story_02_reveal.jpg)
- [default__richat_structure_sahara_eye_1793272675__story_story_01_hook.jpg](default__richat_structure_sahara_eye_1793272675__story_story_01_hook.jpg)
- [default__richat_structure_sahara_eye_1793272675__story_story_02_reveal.jpg](default__richat_structure_sahara_eye_1793272675__story_story_02_reveal.jpg)
- [default__richat_structure_sahara_eye_1793474843__story_story_01_hook.jpg](default__richat_structure_sahara_eye_1793474843__story_story_01_hook.jpg)
- [default__richat_structure_sahara_eye_1793474843__story_story_02_reveal.jpg](default__richat_structure_sahara_eye_1793474843__story_story_02_reveal.jpg)
- [default__unfinished_obelisk_aswan_1792985912__story_story_01_hook.jpg](default__unfinished_obelisk_aswan_1792985912__story_story_01_hook.jpg)
- [default__unfinished_obelisk_aswan_1792985912__story_story_02_reveal.jpg](default__unfinished_obelisk_aswan_1792985912__story_story_02_reveal.jpg)
- [default__unfinished_obelisk_aswan_1792993374__story_story_01_hook.jpg](default__unfinished_obelisk_aswan_1792993374__story_story_01_hook.jpg)
- [default__unfinished_obelisk_aswan_1792993374__story_story_02_reveal.jpg](default__unfinished_obelisk_aswan_1792993374__story_story_02_reveal.jpg)
- [default__unfinished_obelisk_aswan_1793056896__story_story_01_hook.jpg](default__unfinished_obelisk_aswan_1793056896__story_story_01_hook.jpg)
- [default__unfinished_obelisk_aswan_1793056896__story_story_02_reveal.jpg](default__unfinished_obelisk_aswan_1793056896__story_story_02_reveal.jpg)
- [second-colours__richat_structure_sahara_eye_1793272675__story_story_01_hook.jpg](second-colours__richat_structure_sahara_eye_1793272675__story_story_01_hook.jpg)
- [second-colours__richat_structure_sahara_eye_1793272675__story_story_02_reveal.jpg](second-colours__richat_structure_sahara_eye_1793272675__story_story_02_reveal.jpg)
- [second-colours__unfinished_obelisk_aswan_1792993374__story_story_01_hook.jpg](second-colours__unfinished_obelisk_aswan_1792993374__story_story_01_hook.jpg)
- [second__amber_room_heist_1792790550__story_story_01_hook.jpg](second__amber_room_heist_1792790550__story_story_01_hook.jpg)
- [second__amber_room_heist_1792790550__story_story_02_reveal.jpg](second__amber_room_heist_1792790550__story_story_02_reveal.jpg)
- [second__odessa_catacombs_1792970549__story_story_02_reveal.jpg](second__odessa_catacombs_1792970549__story_story_02_reveal.jpg)
- [second__odessa_catacombs_1793098390__story_story_02_reveal.jpg](second__odessa_catacombs_1793098390__story_story_02_reveal.jpg)
- [second__odessa_catacombs_1793100750__story_story_02_reveal.jpg](second__odessa_catacombs_1793100750__story_story_02_reveal.jpg)
- [second__richat_structure_sahara_eye_1792737039_short__story_story_01_hook.jpg](second__richat_structure_sahara_eye_1792737039_short__story_story_01_hook.jpg)
- [second__richat_structure_sahara_eye_1792737039_short__story_story_02_reveal.jpg](second__richat_structure_sahara_eye_1792737039_short__story_story_02_reveal.jpg)
- [second__richat_structure_sahara_eye_1792778206__story_story_01_hook.jpg](second__richat_structure_sahara_eye_1792778206__story_story_01_hook.jpg)
- [second__richat_structure_sahara_eye_1792778206__story_story_02_reveal.jpg](second__richat_structure_sahara_eye_1792778206__story_story_02_reveal.jpg)
- [second__richat_structure_sahara_eye_1793272675__story_story_01_hook.jpg](second__richat_structure_sahara_eye_1793272675__story_story_01_hook.jpg)
- [second__richat_structure_sahara_eye_1793272675__story_story_02_reveal.jpg](second__richat_structure_sahara_eye_1793272675__story_story_02_reveal.jpg)
- [second__richat_structure_sahara_eye_1793474843__story_story_01_hook.jpg](second__richat_structure_sahara_eye_1793474843__story_story_01_hook.jpg)
- [second__richat_structure_sahara_eye_1793474843__story_story_02_reveal.jpg](second__richat_structure_sahara_eye_1793474843__story_story_02_reveal.jpg)
- [second__unfinished_obelisk_aswan_1792985912__story_story_01_hook.jpg](second__unfinished_obelisk_aswan_1792985912__story_story_01_hook.jpg)
- [second__unfinished_obelisk_aswan_1792985912__story_story_02_reveal.jpg](second__unfinished_obelisk_aswan_1792985912__story_story_02_reveal.jpg)
- [second__unfinished_obelisk_aswan_1792993374__story_story_01_hook.jpg](second__unfinished_obelisk_aswan_1792993374__story_story_01_hook.jpg)
- [second__unfinished_obelisk_aswan_1793056896__story_story_01_hook.jpg](second__unfinished_obelisk_aswan_1793056896__story_story_01_hook.jpg)

Builder: Codex (gpt-6.2-astra, xhigh), stopped at the Codex quota; the lander finished the evidence and checks.
