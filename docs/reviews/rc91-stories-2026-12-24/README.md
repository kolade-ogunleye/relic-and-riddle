# Story images removed (rc91, 2026-12-24)

Owner ruling, 2026-12-24: Story images are retired on Instagram and Facebook. The feature is gone, not switched off:
nothing writes, draws, checks, reviews, books, posts or measures one. Nothing replaces it in the bot. What an episode
made by an earlier release still needs is in one module, `src/story_retired.py`.

Counts only: no production names, hashes or copy are in this note. Real data was read only: 74 development runs (a copy
of the database) and 34 runs of the production sample, 108 in all; 104 of them hold Story copy.

## What still read the Story copy, and what it reads now

| Reader | What it took | Now |
| --- | --- | --- |
| YouTube thumbnail headline (documentaries) | the Story hook as one spare headline | its own spare: the first number card (`number_card`) |
| Reel cover | nothing (all covers equal) | unchanged |
| Facebook text post | Story lines as "already said" | the Reel, its captions, its graphics and the carousel |
| Fact checks | Story lines of the script | gone for new scripts; an earlier script keeps the signature it was given |
| `companion_posting.json` | written only by the Story step | `multi_format.write_companion`, while the run is packaged |
| The carousel's credit lines | Commons page ids, looked up only by the Story step (the slot looks nothing up) | `main.note_photo_pages`, while the run is packaged |
| Facebook photo card | the Story frame's credit wording | the same code, named for what it is: `frame_credit`, `frame_credit_plates` |

## Upgrade: the same episodes, before and after

| Checked on real runs | Runs | Same as before |
| --- | --- | --- |
| Fact review signature (`public_fingerprint`), also against rc89 | 108 | 108 |
| "Fact review is current" and its reason, also against rc89 | 108 | 108 |
| Review signature an approval and a booking are bound to, also against rc89 (56 have Story pictures on disk) | 58 | 58 |
| Figure gate verdict (27 pass, 50 needs review, 16 fail) | 93 | 93 |
| Reel request, every field and file (18 send, 38 refused with the same words) | 56 | 56 |
| YouTube Short request (18 send, 38 refused with the same words) | 56 | 56 |
| Carousel request, Instagram and Facebook (9 send, 19 refused with the same words) | 28 | 28 |
| Rules signature of the fact checkers | 1 | 1 (their system prompts are untouched) |

A review rc90 left waiting shows none of the old report's Story checks and no Story picture, and its verdict is read
from the checks that are left; the file and the signature over it are not touched.

One finding went away: a carousel line that disagreed with a Story line. The Story is not posted, so nothing disagrees.

Bookings (a copy of the real database with one Story booking of each open state added): waiting, pending and blocked ones
are cancelled, one whose upload had been cut off is settled as of unknown outcome, each with one line in the activity
log; a second start changes nothing; no "needs you" item is raised and open ones about Stories are closed. Posted
Stories keep their booking, their receipt and their audience rows.

Rollback: rc89 opened that database, showed the page of all 90 runs and the Posts, Reviews, History, Analytics,
Notifications and Log screens. An episode made by rc91 has no Story copy, so rc89 posts it without Stories; its
**Re-render in rc89 stops** at the Story step (make a new version there instead).

## Covers and Facebook text posts, before and after

- Reel cover and grid tile: byte-identical on 108 of 108 runs.
- 16:9 thumbnail, drawn from all 108 runs as if each were a documentary: 100 byte-identical, 8 changed. In 7 the Story
  hook had been the headline: 2 now take the number card, 1 its own cover line, 4 (one script) the topic line, which is
  weaker. The eighth had the topic line and now takes the number card, which is stronger. No real documentary on record
  used the Story hook.
- Facebook text posts, 60 runs with a fact sheet: 50 have the same spare facts, 10 gain one or more that only their
  Story had said. None loses one.
- Carousel decks drawn again from the runs' saved photo choice: 3 decks, both copies, 42 slides and their credit lines, all byte-identical.

## The writer's prompt

A draft's prompt is about 1,070 characters shorter (template 632, system prompt 10, answer schema 428) and its answer
about 500 characters shorter (the mean Story copy of 70 runs): roughly 270 tokens in and 125 out for each draft. The
separate call that shortened long Story lines is gone.

## Tests that went, and why

Tests of code that no longer exists protect nothing. Where a deleted test also held a rule that stays, the rule is still
tested as listed.

| Deleted | Protected | Now |
| --- | --- | --- |
| `test_rc90_story_edit.py` (Story parts) | editing and drawing the Story lines again | gone with the feature |
| the same file, its general parts | hidden characters refused in every field, the panel freed after a failed, cancelled or restarted edit, one edit at a time, headlines held to the narration, captions that only mention a story | kept, moved to `test_rc90_edit_text.py` on the caption and title |
| `test_rc86_story_cancel.py` | a Story cancelled alone stays cancelled on Rebook, Retry Reel, Post now and in their texts | gone; the same rule for the carousel: `test_story_retired.py` (`carousel_standing`), `test_qf69b_photo_cancel.py` |
| `test_qf80_story_poll_frame.py`, 2 of `test_bait_emoji_units`, 3 of `test_r3_social`, 2 of `test_r4_social`, 1 of `test_covers_carousel_round2`, 1 of `test_review_once_map_labels`, 1 of `test_brand_overhaul` | the poll frame and its sticker room | gone |
| `test_layout_c8_r10.py`, 5 of `test_story_credits`, 9 of `test_qf126c`, 3 of `test_chart_and_story_release`, 1 of `test_qf65e` | a Story frame carries its photo's credit, and release holds one that does not | gone; what a picture must credit and how an address breaks stays in `test_photo_credits`, `test_qf126c_tasl_credit`, `test_qf151_p1_photo_card`; a withdrawn credit in `test_qf65e` for the carousel |
| `test_story_subject_band.py`, `test_story_gold_2026_11_01.py`, Story parts of `test_layout_c8_r3`, `r6`, `test_subject_region_c8`, `test_safe_zones`, `test_still_layout`, `test_no_cut_text`, `test_margin_encroachment`, `test_freeze_lane_d_c1` to `c4`, `test_freeze_c5_plates`, `test_heading_r7`, `test_fx_type`, `test_text_body_c5b`, `test_type_r8`, `test_plate_form_c6`, `test_captype_c8_r11b`, `test_ui_consistency`, `test_quality_audit`, `test_carousel_chrome`, `test_r3_social`, `test_r4_social`, `test_covers_carousel_round2`, `test_brand_overhaul`, `test_photo_fitness` | the Story frame's own layout: text whole and in its zone, title size, figure pair, scrim, crop, pointer | gone; the shared rules (text whole, heading breaks, figure form, subject kept clear, typeset glyphs) stay tested on the carousel, cover, cards and thumbnail in the same files |
| 5 of `test_audit_gaps`, half of one in `test_repeat_and_hedge_edits` | the Story copy budget in the prompt and the call that shortened it | gone |
| 5 of `test_qf65c`, 2 of `test_qf94` | no Story from an illustration; a glyph no font draws holds the Story | gone; the carousel's own in `test_qf65c`, `test_qf94` |
| 2 of `test_post_schedule`, 1 of `test_r5_approved_copy_posts`, 1 of `test_qf69b` | a Story follows its Reel; its last checks; its cancel in flight | gone; the carousel and TikTok cases stay |
| 5 params of `test_rc89_copy`, 2 of `test_findings_classifier`, 1 each of `test_layout_lf1`, `test_publisher`, `test_copy_edit`, `test_script_guardrail` | Story lines as one more public text: false limits, copy faults, three slides, two requests in order | gone; the same rules run on every text that is left, and a half-sent carousel is held as unknown (`test_publisher`) |
| 3 of `test_qf103` | what a waiting Story booking will send, and its retry | gone; what past Stories sent stays |
| 1 of `test_qf23` | a refused Story deck is set aside alone | gone with `hold_layout_error`, which only the Story step used; the carousel's hold: `test_qf81_lazy_carousels.py` |
| 2 of `test_audience_graph` | a Story is measured before it expires, or said expired after | replaced: a past Story keeps its row and is measured no more |

New: `test_story_retired.py` (earlier scripts, bookings, half-made edits, the writer's schema, and one run drawn,
reviewed, approved and posted with stubs that shows no Story anywhere).

## What still says "Story" on purpose

- `src/story_retired.py`, and the readers of past records: the post's name and icon in an episode's history, how many
  frames went out, its audience rows, its ledger rows (what a Story said still counts as said).
- The review signature still reads `stories/story_*.jpg` when a run has them, and backups still keep that folder: an
  approval made before the upgrade is checked against them.
- The two fact checkers' system prompts name "stories" among the surfaces. Every earlier review is signed under these
  rules, so changing a word would make all of them out of date.
- `facebook_no_story` in a comment: a field of the Facebook API, about the feed.
- Dated records: `docs/reviews/**` (their one-off scripts call functions that are gone), `docs/HANDOVER-design.md`,
  `decisions/`, and the scripts in `data/script_library` and `evals/`, whose signatures cover their Story lines.
- "story", "stories" for a narrative or the floors of a building.

## After the independent review

- A waiting rc89 or rc90 review whose Video check, drawn figures or signed figures failed on the Story pictures alone is
  no longer held. A row that does not surely name a Story picture stands, a cut list's "and 3 more" included; the gate
  still runs on the files before anything is approved or posted.
- Past Story views are in no total of the carousels; their own rows stay.
- Rules the deleted tests also held for other posts are tested again: `test_reel_followers_kept.py` (a cancel that lands
  while the Reel fails, what Retry Reel and Book again book, refuse and say, one cancel for each follower, the neutral
  audit name), `test_rc90_edit_text.py` (the signature of the fact-check rules, the three answers for a text that can
  no longer be changed, an edit after Undo approval or overtaken by a decision) and `test_r4_social` (the calm ground
  under the masthead). One is not back: a photo credit drawn from every record of every photo pool (minutes of
  drawing); the thin line that once broke it is tested in `test_qf126c_tasl_credit.py`.
