# rc87 lane: one on-screen AI label, AI-GENERATED, over every AI-made picture or clip (2026-12-21)

Operator-approved design (21 Dec). It is implemented here as approved, with no redesign. One label, exactly `AI-GENERATED`, goes over AI
illustrations (gap_gen_/gen_), AI motion clips (src/motion.py, lineage operation `ai_motion`) and anything else the shared
AI-label rule calls AI-made. The look, tokens and corners are unchanged. The 16:9 badge goes from 26 to 32 px at 1080 high, and the
9:16 badge stays at 30 px.

## Root cause (evidence)

1. **AI motion clips were never labelled on screen.** `video_composer._is_reconstruction_scene` matched the
   `gap_gen_`/`gen_` stems only, in the scene's name or its lineage chain. An AI motion clip is `motion/motion_NN.mp4`,
   and its record says `"operation": "ai_motion", "settings": {"ai_generated": true}`, so the old rule never matched it.
   Production sample (33 runs, Oct-Nov): 16 runs put a motion clip in the master, and all 16 shipped captions files have
   no `ReconBadge` event at all. Parked dev copy (24 runs): 4 motion scenes, all traced "ai" by the new rule, none badged
   by the old one.
2. **The old rule failed open.** It caught every exception (`except Exception: return False`), so an unreadable
   lineage meant no badge and no record. The platforms' label (`ai_label.trace` / `assess_video`) was a second,
   stricter rule for the same scenes, and it fails closed.
3. **The label's wording was drawn from one constant but laid out in three places.** The two-line form (`badge_lines`,
   `BADGE_ONE_FORM`, the cover's multi-line plate) existed only to break "AI ILLUSTRATION · NOT A PHOTO" at its
   separator.

## What changed (file: what)

- `src/ai_label.py`: adds `on_screen(path)`, the on-screen label's verdict, which is `trace()`'s. It is the same rule the
  platforms' label applies to each scene (`assess_video`). A trace that raises returns "unknown". Also adds
  `untraced_scenes(paths)`, which lists each "unknown" scene once, with its reason.
- `src/video_composer.py`:
  - `RECON_BADGE_LABEL = "AI-GENERATED"`.
  - `reconstruction_badge_intervals` badges a scene when `on_screen(...)[0] == "ai"`. The superseded
    `_is_reconstruction_scene` is deleted.
  - `compose_video` always writes `ai_label_untraced` to the composition manifest. When the key is absent, the
    manifest was written before rc87.
  - The two-line form is deleted: `badge_lines`, `BADGE_ONE_FORM`, `BADGE_LEAD`, and the multi-line branch of
    `recon_badge_geometry`. The plate width uses `BADGE_TRACK`, which equals the literal 1.5 it replaces.
- `src/release.py`: adds the `ai_label_on_screen` check (plain name "On-screen AI label"). If the manifest records any
  untraced scene, the check is `needs_review`; with none it passes. A manifest without the record (made before rc87) or
  an unreadable one gets no check, because `composition_inputs` already fails an unreadable manifest.
- `src/config.py`: `RECON_SIZE_WIDE` goes from 26 to 32.
- `src/cover_design.py`: `_provenance` draws one line, `AI-GENERATED`, at the first `PROVENANCE_SIZES` size that fits. The
  multi-line code and `PROVENANCE_LEAD` are deleted. The size rules are unchanged.
- `src/visual_engine.py`: the Reel cover's and YouTube thumbnail's `illustration` flag uses `ai_label.is_ai_picture`
  (the AI label's rule) instead of `scene_planner.is_illustration` (the gap_gen_ stem only). A prepared copy of an
  illustration is now labelled.
- `src/youtube_thumbnail.py`, `src/design_cards.py`, `src/video_qa.py`: docstrings and comments only. They describe the
  new wording and scope.
- Tests: the new `tests/test_rc87_ai_label_on_screen.py` (11 tests). The tests that pinned the old wording, size or
  two-line form are updated (list below). The `cycle6_badge` marker and its fixture are removed from `tests/conftest.py`.
- `.github/ruff_baseline.json`: the E501 count for `tests/test_illustration_tier_2026_11_02.py` drops from 7 to 6,
  because one long line was shortened.

### How "unknown" is handled (brief, defect 2)

`ai_label` already fails closed for the platforms. In `assess_video`, an untraceable scene turns the platform AI label
on. The release gate holds what it cannot verify with `needs_review` (`music_content_id`, `asset_rights`), and
`blocking_checks` blocks a real post on it, while a dry run only shows it. rc87 reuses both:

- the scene's verdict is `trace()`'s, so the post's platform flag is still forced on;
- the on-screen badge is not drawn (it is not called AI) and is not passed silently;
- the composer records the scene in the manifest, and the release gate's `ai_label_on_screen` check holds the video
  for review, naming each scene as the operator knows it (for example, "beat 2's moving shot").

At compose time this hold is rare. On the parked dev copy, every scene whose file is present traced as "ai" or "real":
165 parallax clips real, 42 graphics real, 4 motion clips ai, 1 still real, 1 footage clip real. All 39 "unknown"
verdicts there are files that are missing from the copy, which a composer always has.

## Inventory: every place the label is drawn, asserted or named

| Where | What | Now |
|---|---|---|
| src/video_composer.py `RECON_BADGE_LABEL` | the one constant | `AI-GENERATED` |
| src/video_composer.py `build_subtitles` (ReconBadge / ReconPlate, 9:16 and 16:9; the 16:9 documentary uses the same `compose_video`) | burned into every master | the constant, on one line |
| src/video_composer.py `recon_badge_geometry` / `badge_plan` / `clear_badge_intervals` | badge geometry | one line in either corner |
| src/video_composer.py `badge_lines`, `BADGE_ONE_FORM`, `BADGE_LEAD` | two-line form | deleted |
| src/cover_design.py `_provenance` (Reel cover, profile grid; `design_cards` hook frame reuses it) | cover disclosure | one line |
| src/youtube_thumbnail.py `_provenance` | thumbnail disclosure | the constant |
| src/visual_critic.py (ReconBadge wording check) | asserts the drawn wording equals the constant | unchanged code, new constant |
| src/visual_engine.py (cover and thumbnail `illustration` flag) | when the covers draw it | `ai_label.is_ai_picture` |
| Telegram / review card text | none names the label (searched src/telegram*, review*, notifications) | n/a |
| docs (outside docs/reviews) | none | n/a |
| tests/test_operator_batch_2026_11_03.py | `LABEL`; plate width equal to the old label's | `AI-GENERATED`; narrower |
| tests/test_illustration_tier_2026_11_02.py | constant | `AI-GENERATED` |
| tests/test_gap_engine.py | badge event text (two places) | `AI-GENERATED` |
| tests/test_captions_round2_2026_11_02.py | 16:9 size 26, wording (two places), plate width | 32, `AI-GENERATED` |
| tests/test_captions_c6.py | two-line alt corner, `badge_lines`, cover two lines, `cycle6_badge` markers | one line; `badge_lines` test deleted |
| tests/test_freeze_lane_f.py | cover lines in `([label], badge_lines())` | `[label]` |
| tests/test_fx_type2_2026_12_04.py | S11 cover two-line form | one form, first size, both windows |
| tests/test_qf35a_role_tokens.py | finds badge lines by "AI ILLUSTRATION" | by the constant |
| tests/test_capgate_c6_2026_11_28.py, tests/test_qf136_visual_critic.py | synthetic ASS fixtures with the old text | `AI-GENERATED` |
| tests/conftest.py | `cycle6_badge` fixture and marker | removed |
| src/publisher.py `ILLUSTRATION_DISCLOSURE` (caption text, not the on-screen label) | "Contains AI-generated illustrations…" | unchanged (see risks) |

## Measurements

- Badge at 9:16: 30 px, plate 262x41 px at (132, 300). It was 594x41 px for the old label.
- Badge at 16:9: 32 px, plate 276x42 px at (153, 129) at 1920x1080. It was 26 px, 524x38 px.
- Composed segment through `compose_video` and libass, with real run data: a credited photo of the topic, the run's real
  AI motion clip (`motion_01.mp4`, record `ai_motion`, kling-3.0), the photo again; the run's real narration (first 8 s)
  and words. Badge events run 2.30-5.70 s over the clip's beat at 2.5-5.5 s, which includes half a crossfade either
  side. Mean luma of the plate's top rows is 96.6 at 1.2 s (photo, no plate), 26-32 from 2.3 to 5.3 s (INK plate), and
  100.1 at 5.7 s (photo, no plate). Manifest `ai_label_untraced: []`.
- Stress set: the brightest, darkest and busiest badge corner among 260 asset photos, measured on the new box grown by
  20 px.
  - 9:16: greek_fire_siphon/06 (mean luma 251), wieliczka_salt_mine/07 (2), trepanation_miracle/15 (edges 145).
  - 16:9: trepanation_miracle/01 (252), roman_self_healing_concrete/03 (1), trepanation_miracle/15 (edges 89).

## Evidence renders (half-size JPEGs in this folder)

- `before_after_9x16.jpg`, `before_after_16x9.jpg`: before (rc86 base) and after, burned through each tree's own
  `build_subtitles` and libass.
  - The real AI motion clip frame shows no label before and AI-GENERATED after.
  - The worst-case corner photos stand in for an AI illustration in that corner: the old label before, the new one
    after.
  - Full-resolution corner crops are under each row.
- `phone_scale_16x9.jpg`: the 16:9 motion frame at 780 px wide with its 52 px caption line, before and after.
  Hierarchy: the caption leads, and the label is legible but secondary.
- `thumbnail_cover_before_after.jpg`, `youtube_thumbnail_before_after.jpg`: the Reel cover and the YouTube thumbnail of
  the real run (its script_metadata), on a frame of its real AI motion clip as the hero, rendered by each tree's own
  renderers.
- `composed_segment_strip.jpg`: frames of the composed segment above, at 1.2, 2.3, 2.7, 4.0, 5.3, 5.7 and 7.0 s.

## Tests

- The new tests fail before the change and pass after. The new file was run against the base tree; results are listed
  in the hand-back.
- Full suite under the default local timezone and under TZ=UTC0: counts are in the hand-back.

## Deviations

- The covers' label flag now uses `ai_label.is_ai_picture` (the shared rule) instead of the gap_gen_ stem. The brief
  says "anything the shared rule calls AI-made". `is_ai_picture` also labels a hero whose lineage record cannot be read,
  so it fails closed. The cover has no release hold of its own.
- The two-line badge form and its helpers are deleted, not kept. The label has no separator to break at, so the form
  could not occur. This keeps the code lean and does not change the look.

## Open risks

- **Hard cuts.** `reconstruction_badge_intervals` widens every AI beat by TRANS_DUR / 2 (0.2 s, 6 frames) on both
  sides. Most boundaries are hard cuts (dissolves only at act boundaries), so the badge also stands over the
  neighbouring real shot for 6 frames on each side (2.3-2.5 s and 5.5-5.7 s in the segment). This is the existing
  mechanism the brief names, and it is unchanged here. "Exactly while visible" would need the boundary fades passed in,
  which also touches `badge_plan`'s minimum-dwell and corner rules.
- **Video check findings.** `video_qa.is_reconstruction`, which drops "it is an illustration" style findings, still
  covers illustrations only. A style remark on an AI motion beat is still counted. This was left as is so that real
  motion defects are not hidden.
- **Caption disclosure.** The caption line `ILLUSTRATION_DISCLOSURE` ("Contains AI-generated illustrations…") is still
  driven by illustrations only. A run with only an AI motion clip has the on-screen label and the platform flag, but no
  caption line. This is out of this lane's scope.
- **Masters made before rc87.** Their composition manifests have no `ai_label_untraced` record, so the release check is
  skipped for them. Masters already composed with a motion clip (pending approvals or bookings) keep no on-screen label
  until re-rendered. Their platform AI label is still on.
- **New release check.** `ai_label_on_screen` adds a line under the card's passed checks ("On-screen AI label").
