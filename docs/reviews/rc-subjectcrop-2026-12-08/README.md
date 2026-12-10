# rc-subjectcrop (Q-01): the Reel shows the window that shows the line, 2026-12-08

## Finding

Dev run `run_nazca_lines_runway_paradox_1796759558`, beat 10 ("Yet this arid plateau still prompts visitors to
ask."), showed `assets/nazca_lines_runway_paradox/09_commons.jpg` ("Náhorní plošina Nasca - panoramio (1)", 3872 x
2592). The picture matcher rated it `exact` because of the "LÍNEAS DE NASCA · Zona intangible" sign at the right edge
(x about 2848-3424). The Reel's parallax crop (`parallax._cover_crop`) was a plain centred crop. It cut the sign, and
the shot became a generic car on a road (`nazca_scene_10_before_after_half.jpg`, left).

## Change (lander rulings 2026-12-08, review round 2 included)

- `parallax.windows`: for a still wider than the 9:16 frame, the candidate windows are spaced evenly over its whole
  width. There is always an odd number of them, so **the middle one is always the old centred crop**
  (`(w - cw) // 2`): 3 windows (left, centre, right), or 5 for a photo at least three windows wide (left, centre-left,
  centre, centre-right, right). Every 16:9 photo and Richat's hook shot get 5. A photo whose windows would differ by
  less than a quarter of a window gets none.
- `parallax.chosen_box` runs once per still in `render_scenes`, serially, before the clip jobs:
  1. A TRUSTED subject region (`subject_region.region` / `trusted`: in practice a reviewed box) wins, and no look is
     made. This also re-frames a non-wide photo vertically when it has a reviewed box.
  2. A kept answer (`cache/crop_choice.json`) is used next, with no call and no strip drawn. Its key is the photo's
     SHA-256, the line, the frame size and the window layout (left edges, width, tile and label size), under
     `CROP_CHOICE_VERSION` (2). The version changes with the question or the strip.
  3. Otherwise, when a look can be made (`beat_images.crop_can_ask`), each candidate is drawn **as the clip will
     show it**, through `_cover_crop`, including the sky branch's tighter window at the foot. The tiles go side by side
     with their letters in a band above them (`scene_NN.choices.jpg`). One light look (`beat_images.crop_choice`,
     task `crop_choice`) gets the strip with the line, and the question names the centre letter.
  4. The prompt asks for the window that shows the line and keeps the element that makes the photo fit it. When the
     windows fit about equally it takes the centre window. It never takes a window whose edge cuts through a
     person's face or body, or through readable text. It is topic-agnostic.
  5. The chosen letter is logged: `Crop choice for beat N (<file>): window X of K[, kept] (<reason>)`.
  6. `none` files `video.picture_relevance` (source `crop_choice`) and keeps the centre crop. It never blocks.
     `main.py` supersedes earlier `crop_choice` findings before each render, as `picture_fit` does, so the ledger
     describes the shipped attempt.
  7. When there is no answer (the check is off, offline, a failed look, an answer off the list), the box is None and
     the crop is the old centred crop, byte for byte.
- **Outage bound:** each `render_scenes` call has one budget. After `CROP_FAILS_MAX` (2) failed looks in a row, or
  `CROP_WAIT_MAX` (60 s) spent on looks in all, no more are asked and the rest take the centre. The look goes through
  `free_llm.structured` like the other light checks, and rc-failover's own rule decides when the capped billed key
  takes it. There is no Claude look behind it, because a failed look only means the centre crop.
- `_cover_crop` / `repeat_crop` / `render_clip` take that box, centre the window on it and hold it inside the
  picture (`_place`). A repeat keeps its tighter framing inside the chosen base. The clip checkpoint carries the box.

## Candidate strips (drawn by the shipped code; no call was made)

Beat 10 (`nazca_scene_10_candidates.jpg`): A = left (road, diamond sign), B = centre (the old crop: the car),
C = right (the LÍNEAS DE NASCA sign). The tiles are the sky branch's frames, as shown.

![beat 10 candidates](nazca_scene_10_candidates.jpg)

Richat scene_01, the hook shot (`richat_scene_01_candidates.jpg`, 9930 x 4623): 5 windows, and C is the old centred
crop that holds the whole bullseye. In round 1 this photo had 4 windows, and none of them was the centre.

![Richat hook candidates](richat_scene_01_candidates.jpg)

`nazca_scene_10_before_after_half.jpg` shows the base frame before (centre) and after (window C). **The letter is
window C, the one that holds the sign. It is not a model answer:** the evidence was made with the look stubbed to
give no answer. The next dev run logs the model's own letters (log line above), and its `scene_NN.choices.jpg`
strips sit in the run's parallax folder for the audit.

## No answer: unchanged

`nazca_scene_05`, `richat_scene_01`, `richat_scene_03` and `roman_scene_06` each have a strip and a before/after
pair with no answer (`*_no_answer_half.jpg`); the two frames are identical. `measurements.json` lists all 24 parallax
sources of the three runs, and `no_answer_byte_identical` is true for every one.

## Added calls and cost

One light look per wide still per distinct line. It is kept, so a re-render, a repeat or a later attempt adds
nothing.

| run | parallax stills | looks (wide, with a line) |
|---|---|---|
| Nazca 1796759558 | 7 | 6 (the detail crop is 9:16 already) |
| Richat 1796358116 | 7 | 7 |
| Roman concrete 1795857682 | 10 | 9 (one portrait photo) |

A look on the free key costs nothing. On the capped billed key it is priced like the other light looks
(`free_llm.PAID_PRICES`, $0.75 / $3.75 per million tokens in / out). The picture checks in the Nazca run measured
1,540-1,700 tokens in and about 105 out. Taking 1,500-2,500 in and about 60 out for the strip (an estimate, not
measured), one look costs about $0.0013-0.0021, and one run costs about $0.01-0.02 when every look is billed. In an
outage, a render waits at most about 60 s plus one look's own limit on crop looks.

## Notes

- The untracked `assets/*/*.region.json` files in the operator's checkout are central records (`source: central`,
  confidence 0) written by `subject_region.region()`. They hold no box. Q-01 never reads them as a crop box.
  `chosen_box` calls `region()`, which, as before this change, writes such a central sidecar beside a photo under
  `assets/` or `cache/` when none exists. A reviewed box (`data/cover_art_direction.json`, bound to the photo's
  bytes) is the trusted region that wins.

## Photo credits

Every frame and tile here is cropped, resized and lettered from these photographs (credits from each run's
`provenance.json`):

| file | photograph | author | licence | source |
|---|---|---|---|---|
| nazca `09_commons.jpg` (scene_10) | Náhorní plošina Nasca - panoramio (1) | Pavel Špindler | CC BY 3.0 | https://commons.wikimedia.org/wiki/File:N%C3%A1horn%C3%AD_plo%C5%A1ina_Nasca_-_panoramio_(1).jpg |
| nazca `10_commons.jpg` (scene_05) | Nasca - Astronaut - panoramio | Pavel Špindler | CC BY 3.0 | https://commons.wikimedia.org/wiki/File:Nasca_-_Astronaut_-_panoramio.jpg |
| richat `05_commons` (scene_01) | Richat Structure, Mauritania - 6 January 2023 (52616008386) | SentinelHub | CC BY 2.0 | https://commons.wikimedia.org/wiki/File:Richat_Structure,_Mauritania_-_6_January_2023_(52616008386).jpg |
| richat `19_commons` (scene_03) | Richat Structure ISS030-E-12516 | NASA | Public domain | https://commons.wikimedia.org/wiki/File:Richat_Structure_ISS030-E-12516.jpg |
| roman `03_commons.jpg` (scene_06) | Roman concrete | Tiia Monto | CC BY 4.0 | https://commons.wikimedia.org/wiki/File:Roman_concrete.jpg |

Licences: CC BY 2.0 https://creativecommons.org/licenses/by/2.0/, CC BY 3.0
https://creativecommons.org/licenses/by/3.0/, CC BY 4.0 https://creativecommons.org/licenses/by/4.0/.

## Files

- `*_candidates.jpg`: the strips. `nazca_scene_10_before_after_half.jpg`: beat 10. `*_no_answer_half.jpg`: no answer.
- `measurements.json` (per photo: candidate windows, line, no-answer identity, credit), `render.py` (argv: worktree,
  checkout holding the runs, out dir, scratch dir).

Tests: `tests/test_q01_subject_crop.py`.
