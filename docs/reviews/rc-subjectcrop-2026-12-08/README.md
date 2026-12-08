# rc-subjectcrop (Q-01): the Reel shows the window that shows the line, 2026-12-08

## Finding

Dev run `run_nazca_lines_runway_paradox_1796759558`, beat 10 ("Yet this arid plateau still prompts visitors to
ask."), showed `assets/nazca_lines_runway_paradox/09_commons.jpg` (3872 x 2592). The picture matcher rated it `exact`
because of the "LÍNEAS DE NASCA · Zona intangible" sign at the right edge (x about 2848-3424). The Reel's parallax
crop (`parallax._cover_crop`) was a plain centred crop, so it cut the sign, and the shot became a generic car on a
road (`nazca_scene_10_before_after_half.jpg`, left).

## Change (lander ruling 2026-12-08: judge the crop that is shown)

- `parallax.windows`: for a still wider than the 9:16 frame, the candidate windows are spaced evenly over its whole
  width: left, centre and right, or 4 windows for a photo at least three windows wide. The middle window of 3 is the
  old centred crop exactly. A photo whose windows would differ by less than a quarter of a window gets no candidates.
- `parallax.chosen_box`, called once per still in `render_scenes`, serially, before the clip jobs:
  1. A TRUSTED subject region (`subject_region.region` / `trusted`: a reviewed box) wins, and no look is made.
  2. Otherwise the candidates are drawn side by side, lettered A-D (`scene_NN.choices.jpg` in the run's parallax
     folder). One light vision look (`beat_images.crop_choice`, task `crop_choice`) gets them with the beat's
     narration line. It uses the same client branches, light model, 45 s request limit and call log as the picture
     check, with one attempt and no retry sleep. The answer is a letter or `none`. It is cached in
     `cache/crop_choice.json` by the photo's SHA-256, the line and the frame size, so a re-render or a repeat costs
     nothing.
  3. `none` is filed as `video.picture_relevance` (source `crop_choice`), the class the picture findings already use,
     and the centred crop is kept. It never blocks.
  4. When there is no answer (the check is off, offline, the call failed, or a letter is off the list), the box is
     None, and the crop is the old centred crop byte for byte.
- `_cover_crop` / `repeat_crop` / `render_clip` take that box. The crop window is centred on it and held inside the
  picture (`_place`). A repeat keeps its tighter framing, made inside the chosen base. The clip checkpoint's inputs
  carry the box.
- `main.py` passes each scene's narration line to `render_parallax`.

The untracked `assets/*/*.region.json` files in the operator's checkout are all `region()`'s own records
(`source: central`, confidence 0). They hold no box. Nothing in this change reads or writes them. A reviewed box
(`data/cover_art_direction.json`, bound to the photo's bytes) is the "trusted region" that wins.

## Candidate strip and result, beat 10

`nazca_scene_10_candidates.jpg` is the strip the look gets, drawn by the shipped code: A = left (road, diamond sign),
B = centre (the old crop: the car), C = right (the LÍNEAS DE NASCA sign).

![candidates](nazca_scene_10_candidates.jpg)

`nazca_scene_10_before_after_half.jpg` shows the base frame before (the centred crop) and after (window C). This photo
takes the crop's existing sky branch (a 1/1.25 window at the foot), centred on the chosen window. **The letter shown
here is window C, the one that holds the sign. It is not a model answer:** this evidence was made with no call (the
worktree holds no keys). The next dev run's `crop_choice` calls record the model's own letters.

## Other real photos (no answer: unchanged)

`nazca_scene_05`, `richat_scene_03` and `roman_scene_06` each have their candidate strip (`*_candidates.jpg`) and a
before/after pair with no answer (`*_no_answer_half.jpg`). The two frames of each pair are identical.
`measurements.json` lists all 24 parallax sources of the three runs. In every one of them,
`no_answer_byte_identical` is true.

## Added calls and cost

One light look per wide still per distinct line. It is cached, so a re-render or a repeat adds nothing.

| run | parallax stills | looks (wide, with a line) |
|---|---|---|
| Nazca 1796759558 | 7 | 6 (the detail crop is 9:16 already) |
| Richat 1796358116 | 7 | 7 |
| Roman concrete 1795857682 | 10 | 9 (one portrait photo) |

A look on the free key costs nothing. On the billed fallback it is priced like the other light looks
(`free_llm.PAID_PRICES`, $0.75 / $3.75 per million tokens in / out). The picture checks in the Nazca run measured
1,540-1,700 tokens in and about 105 out (a 512 px picture with a longer prompt). Taking 1,500-2,500 in and about 60 out
for the strip (an estimate, not measured), a look costs about $0.0013-0.0021 and a run about $0.01-0.02 when every
look is billed.

## Files

- `nazca_scene_10_candidates.jpg`, `nazca_scene_10_before_after_half.jpg`
- `nazca_scene_05_*`, `richat_scene_03_*`, `roman_scene_06_*`: `candidates.jpg` and `no_answer_half.jpg`
- `measurements.json`, `render.py` (argv: worktree, checkout holding the runs, out dir, scratch dir)

Tests: `tests/test_q01_subject_crop.py` (10 cases). All of them fail on 7e4acf18.
