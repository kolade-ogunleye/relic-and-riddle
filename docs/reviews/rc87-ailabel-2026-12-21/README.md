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
  untraced scene, the check is `needs_review`; with none it passes. A master composed before rc87 is decided from its
  manifest's own scenes (fix round 1, R2, below). An unreadable manifest gets no check, because `composition_inputs`
  already fails it.
- `src/config.py`: `RECON_SIZE_WIDE` goes from 26 to 32.
- `src/cover_design.py`: `_provenance` draws one line, `AI-GENERATED`, at the first `PROVENANCE_SIZES` size that fits. The
  multi-line code and `PROVENANCE_LEAD` are deleted. The size rules are unchanged.
- `src/visual_engine.py`: the Reel cover's and YouTube thumbnail's `illustration` flag uses `ai_label.is_ai_picture`
  (the AI label's rule) instead of `scene_planner.is_illustration` (the gap_gen_ stem only). A prepared copy of an
  illustration is now labelled.
- `src/youtube_thumbnail.py`, `src/design_cards.py`, `src/video_qa.py`: docstrings and comments only. They describe the
  new wording and scope.
- Tests: the new `tests/test_rc87_ai_label_on_screen.py` (25 tests after fix round 1). The tests that pinned the old wording, size or
  two-line form are updated (list below). The `cycle6_badge` marker and its fixture are removed from `tests/conftest.py`.
- `.github/ruff_baseline.json`: the E501 count for `tests/test_illustration_tier_2026_11_02.py` drops from 7 to 6,
  because one long line was shortened.

### Fix round 1 (independent review: merge after fixes)

- **R1, badge timing from the composed timeline.** `video_composer.scene_timeline` is now the one place the scene
  boundaries (frame-rounded), the act dissolves and each clip's span are computed. `compose_video` cuts the picture on
  it, and `reconstruction_badge_intervals` reads the badge from it. The badge is on exactly the frames an AI-made scene
  shows:
  - at a hard cut (every 9:16 boundary, most 16:9 ones), from half a frame before the scene's first frame to half a
    frame before the next scene's first frame, so the centisecond event times never take in a neighbour's frame or miss
    one of the scene's;
  - at an act dissolve (0.5 s), over the whole dissolve: 0.25 s each side;
  - for an AI scene 0 under the opening hook, from the first frame after the hook starts to dissolve into it
    (`HOOK_HOLD`, 1.07 s), not from the caption offset (1.4 s).
  The fixed `TRANS_DUR / 2` pad is gone.
- **R2, masters composed before rc87.** A manifest with no `ai_label_untraced` record is decided from its own scene
  list. Any scene `on_screen` cannot trace, any AI-made scene the old composer did not badge (it badged gap_gen_/gen_
  illustrations only, so every AI motion clip), or an illustration whose captions file has no `ReconBadge` event holds
  the video: `needs_review`, "composed before the on-screen AI label covered it; re-render it to label it"
  (`hold_advice.AI_LABEL_RERENDER`, worded per surface: "a new version is one" on a held booking). A pre-rc87
  master with no AI scene, or with only badged illustrations, passes.
- **R3, cache key.** `src/ai_label.py` is in both master render caches' rule lists (`main.py`, 16:9 "sources" and 9:16
  "rules"), so a change to the rule re-renders the master.
- **A1, lineage for then-and-now and photo callouts.** `then_now.record` and `callouts.record` write the clip's
  `record_graphic` lineage (our own drawing over the photos it shows; then-and-now with both photos' credits). The
  clips now trace "real" over real photos and "ai" over an AI picture, instead of "unknown" (a hold).

- **Follow-up F1, F2 (after the re-review).** A pre-rc87 scene whose file or record is gone is verified from the
  run's `provenance.json` (`ai_label.scene_verdicts`, the QF-65d rule the Story and carousel checks use; it now
  serves both) and held only when neither proves it. The hold is subject first, its reason after, one finding per
  kind (unlabelled AI scenes together, unlabelled illustrations, untraceable scenes; at most three, which the card
  shows), and the advice (`hold_advice.AI_LABEL_RERENDER`, worded per surface) is the last sentence of the last
  finding. An AI motion clip is named by its beat ("the AI motion clip at beat 1"; `asset_names` maps
  `motion_NN.mp4` to "AI motion clip N" elsewhere). Real text, pre-rc87 Nazca dev run (motion_02 at beat 1):
  - before, booked post: "On-screen AI label: motion_02.mp4: AI-made (AI motion clip (motion_02.mp4, kling-3.0)) and
    shown without the AI-GENERATED label; composed before the on-screen AI label covered it; a new render labels it
    (a new version is one).; beat 6's moving shot: not shown to be AI-made or real (beat 2's picture is missing);
    composed before ... (repeated per scene)"
  - after, booked post: "On-screen AI label: the AI motion clip at beat 1 is AI-made but has no AI-GENERATED label:
    this video was made before the label existed. A new version labels it."
  - after, review card: "... this video was made before the label existed. Regenerate makes a new version that
    labels it."
  - several clips: "the AI motion clips at beats 1 and 4 are AI-made but have no AI-GENERATED label: ..."
- **Follow-up FU-1, FU-2, FU-A1 (second re-review).**
  - FU-2: a source photo whose record cannot be followed inside the ledger check is "unknown" (held with its
    reason), never an exception out of `write_release_report`.
  - FU-1: untraceable scenes are grouped by their reason as the operator reads it (the scene's own name taken out
    of ledger reasons, the ledger boilerplate shortened to "file gone; provenance.json: ..."), 3 named per reason
    then "and N more", 2 reasons then "N more for other reasons", each reason cut at a word at 110 chars.
    Production sample (33 pre-rc87 manifests, read-only): review-line lengths max 2323 before, 391 after; 15 of the
    19 holds are 183 chars. Trepanation 1793711111, review card: before, one 2323-char line listing 9 scenes each
    with its own copy of "the rights of scene_NN.mp4 are not verified: ..."; after, "On-screen AI label: one of
    the topic's photos (its file is gone and the run's records do not show what made it) cannot be checked for AI:
    this video was made before the label existed. Regenerate makes a new version that labels it." (230 chars).
  - FU-A1: a freed clip the ledger shows made from a credited photo, nothing AI, but held for its rights is not an
    AI-label hold (`scene_verdicts` marks it `rights_held`); Photo rights (`asset_rights`) holds it, as it already
    did on that run.
  - Final wording: the reasons are plain words (`release._untraced_why`: "its file is gone and its photo is not the
    one recorded", "... and the run's records do not show what made it"; no file names, provenance.json or
    checksums on the card), and moving shots that share a reason are named by their beats ("the moving shots at
    beats 4, 7 and 10"). The Story/carousel "not posted" notice reads the release report on the booked surface
    (main.py `_block_reasons`, cut at 300 chars): every sample hold fits it, worst 288 chars (Antikythera
    1792951635): "On-screen AI label: the AI motion clip at beat 1 is AI-made but has no AI-GENERATED label: this
    video was made before the label existed; the moving shots at beats 4, 7 and 10 (each: its file is gone and its
    photo is not the one recorded) cannot be checked for AI. A new version labels it." Review-card lines: 183 (15
    of 19), 216, 221, 230, 310. That notice joins all blocking checks' reasons, so another check before this one can
    still push it past 300.
  - dev copy, 24 pre-rc87 manifests: 15 pass / 9 held before; 20 pass / 4 held after, the 4 being exactly the runs
    with an unlabelled AI motion clip (the 5 held only on freed files now verify from their ledgers).

**Release notes line (R2):** after rc87 is installed, a pending or booked video composed before rc87 that shows an AI
motion clip, or a scene that cannot be traced, is held at post time ("On-screen AI label: AI motion clip 2 (beat 1) is AI-made but has no AI-GENERATED label: this
video was made before the label existed. A new version labels it.")
until it is re-rendered. Videos with no AI-made scene, or only labelled illustrations, are not affected.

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
| src/publisher.py `ILLUSTRATION_DISCLOSURE` (caption text, not the on-screen label) | "Contains AI-generated illustrations…" | unchanged (see backlog A3) |
| src/then_now.py `record`, src/callouts.py `record` (fix round 1, A1) | lineage of the then-and-now and photo-callout clips | traced to their photos: labelled when one is AI-made |
| Story frames (src/multi_format.py:1742-1747) | AI pictures excluded by construction (QF-65c: `real_stills`, `is_ai_picture` on the hero) | nothing to label |
| Carousel slides, both copies (src/multi_format.py:2614-2633, 4425-4429; src/carousel_lazy.py:128-129, 172-174, 216) | AI pictures excluded (QF-65c: `real_stills`, `is_ai_picture`) | nothing to label |
| Facebook photo card (src/fb_photo_card.py:133-135 `_reviewed_real`) | only a photo that traces to a credited real photo | nothing to label |
| Videos as stills | a video is never a Story frame or slide (`is_video` filters above) | n/a |

## Measurements

- Badge at 9:16: 30 px, plate 262x41 px at (132, 300). It was 594x41 px for the old label.
- Badge at 16:9: 32 px, plate 276x42 px at (153, 129) at 1920x1080. It was 26 px, 524x38 px.
- Composed segment through `compose_video` and libass, with real run data: a credited photo of the topic, the run's real
  AI motion clip (`motion_01.mp4`, record `ai_motion`, kling-3.0), the photo again; the run's real narration (first 8 s)
  and words. Hard cuts at frame 75 (2.5 s) and 165 (5.5 s). The plate is found frame by frame (mean luma of its top
  rows under 80). Manifest `ai_label_untraced: []`.
  - Before fix round 1: events 2.30-5.70 s; label on frames 69-170 (102 frames), 6 frames over the real photo on each
    side.
  - After: events 2.48-5.48 s; label on frames 75-164 (90 frames), exactly the clip.
- R1 exposure (reviewer's production-sample measurement): 16 of 33 runs with a motion clip, all 9:16; 22 AI/neighbour
  boundaries, all hard cuts, 15 onto a real photo's parallax clip. Each put the label over the neighbour for 6 frames
  (3.0 s across the 16 runs). After R1: 0 frames.
- R2 on the parked dev copy (24 manifests, all pre-rc87): 15 pass, 9 held. 4 of the 9 are held for an AI motion clip
  shown unlabelled (the case R2 catches); the rest for scene files missing from the copy (a host that composed the run
  keeps them).
- A1, production sample run_roman_self_healing_concrete (copied to scratch, the sample untouched):
  `graphic_thennow.mp4` traced "unknown" ("a clip with no record of where it came from"), so it was held; with the
  record `then_now.record` writes it traces "real" and is not untraced. Its `asset_rights` hold is decided separately
  by its photos' licences (`credits.py`: embedded media are verified only with a full licence record and no
  attribution requirement), so it may still hold there.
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
- `composed_segment_strip.jpg`: the cut frames of the composed segment above, before fix round 1 (top) and after
  (bottom): frames 69 and 74 (real photo), 75 and 164 (AI clip), 165 and 170 (real photo), each with a full-resolution
  crop of the badge corner and whether the label is on.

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

- **Under the opening hook.** For an AI scene 0, the badge now shows from the hook's dissolve start (1.07 s), while
  the hook card is fading out over it. Not rendered with a real hook card in this lane (the timing is tested on the
  captions file). A hook element in the badge corner during those ~0.3 s would be overprinted; check on the next dev
  run with a motion clip first.
- **Video check findings.** `video_qa.is_reconstruction`, which drops "it is an illustration" style findings, still
  covers illustrations only. A style remark on an AI motion beat is still counted. This was left as is so that real
  motion defects are not hidden.
- **Masters made before rc87 (R2).** Pending or booked videos with an AI motion clip are held at post time until
  re-rendered (release notes line above). On production, 16 of 33 sampled runs had a motion clip.
- **New release check.** `ai_label_on_screen` adds a line under the card's passed checks ("On-screen AI label").

## Backlog (not in this lane)

- **A3, caption sentence.** `ILLUSTRATION_DISCLOSURE` ("Contains AI-generated illustrations…") stays
  illustration-only. Decided: the on-screen label plus the platforms' AI labels (`is_ai_generated`,
  `containsSyntheticMedia`, TikTok `is_aigc`) carry feed disclosure.
- **A4, TikTok inset.** TikTok is published (`publisher.publish_tiktok`) but has no `safe_zones.PLATFORM_UI` inset, so
  the badge and captions are not verified against TikTok's overlay.
- **A6, dead code.** `video_composer.splice_single_beat` has no production caller and would splice a beat with no
  captions or badge; remove in a later sweep.
