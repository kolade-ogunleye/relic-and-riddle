# FZ-STORY · Story frames keep the subject in the band (4 December 2026)

Base `da624995` (claude/freeze-int6). Design decided and not reopened: the blind A/B/C shipped variant A, round 8's
cover-scale fit in a zoned Story (photo band plus ink zone); the subject source stays reviewed-or-central; the
bottom of the frame stays clear for the organic Story UI.

## What changed

1. **The photo window is centred on the subject region at the band's scale.** At base, `src/multi_format.py`
   projected a horizontal slice of an already fitted full-height image, and the ink zone painted over the rest. A
   band starting at output row 970 therefore cropped from the photograph's middle: on the Richat hook the Eye's
   centre sat on the band's top edge (source y 0.5052-0.8229), and the reveal cut the dome. Now
   `subject_region.Subject.centered_in` moves the window along y to the region's centre at the same cover scale,
   clamped at the photograph's edges. The x window stays where the photo checks put it (the deck window or a
   photo-fitness move off a matte or a foreign object) unless it leaves out the region's centre; when photo
   fitness moved the crop, the band's window stays inside that crop (review S2-1).
2. **A cached Story keeps its withheld-body omission rows.** The board's omission ledger already held them; a Story
   served from cache lost them before the review card read them. `restore_story_body_omissions` (called from
   `main.py`) re-records them from the final layout, without duplicates.
3. **Two Story heading fixes** (accepted by the lander as in scope, Story-only, tested): the title's line pitch adds
   the previous row's descent (a comma touched the next line on Aswan), and a wide-column wrapped trial lets a
   heading the second palette refused set at its existing floor (Odesa).

Not changed: photo credits. The brief asked for an on-frame credit on every photo frame. That rested on a lander
error: the Richat reveal's photograph is NASA public domain, and the credits rule (QF-57; layout c8 round 10)
asks no credit of public-domain or CC0 photographs anywhere in the post. CC BY and BY-SA credits were complete at
base and remain so. A courtesy-credit version was built and reverted after review (it withheld about 11 more
signed bodies for a credit no licence requires).

## Measured

On the builder's replay of 28 real runs on 3 palettes (before the review's changes): source-region centres outside
the crop 29 -> 0; cached Story omissions lost 93 -> 0; Story safe box, organic UI clearance and both contrast gates
held on every frame; smallest drawn subject area 0.794x base (floor 0.75x). The review's x-window change keeps the
region centre in the crop by construction (x moves only when the centre would be outside it) and keeps the scale,
so these hold. The final representative set below was re-rendered on the final code.

Non-Story surfaces are unchanged by construction: `centered_in` has no caller outside the Story constructions, and
every changed `multi_format` function is Story-only (`story_window`, `story_zone_plan`, `story_zone_ground`,
`record_story_body_withheld`, `redraw_story_frame`).

## Revert table

| Change reverted | Test that fails |
| --- | --- |
| y re-centring (back to the band slice) | `tests/test_story_subject_band.py::test_cover_scale_band_draws_the_region_centre[0-None]` (base: v0 0.5052 > centre 0.5) |
| x kept from the photo checks | `test_centering_keeps_the_photo_checks_x_window_when_it_shows_the_centre` |
| fitter bounds | `test_centering_stays_inside_the_fitters_moved_crop` |
| omission restore | `tests/test_layout_lf1.py::test_the_review_card_keeps_story_omissions_when_packaging_reuses_frames` |

## Evidence pairs (half size, base left, final right)

Richat (both panel runs), Aswan, Odesa and one Amber control, on the three palettes; see the JPEG files in this
folder.

Builder: Codex (gpt-6.2-astra, xhigh), stopped at the Codex quota. The lander finished it, took the independent
review's S2-1 fix, reverted the courtesy credits and wrote this record.
