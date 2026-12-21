# rc86 carousel, part 2: carousel days per platform

Builder's record, 2026-12-20. Base: a86b8916 (part 1 with its fix round 1). Not reviewed: the review is another
agent's. Nothing here was run against production, a bot or the network.

## What changed

- `FACEBOOK_CAROUSEL_DAYS` (`src/config.py`, beside `CAROUSEL_DAYS`). Unset: every `CAROUSEL_DAYS` day, so an
  install changes nothing. It is a subset of `CAROUSEL_DAYS`: a weekday outside it is ignored, with one log line
  at start. An empty value, or one that names something that is not a weekday, is not used (the log says so).
- One helper, `post_schedule.carousel_platforms(day)`: `()` on a day that is not a carousel day, Instagram alone
  on a carousel day that is not a Facebook carousel day, both otherwise. Every consumer reads it.
- The slot loop (`main._post_carousel_if_due`) reads it at the slot and, on an Instagram-only day, passes
  `platforms=["instagram"]` to `_post_photos`: one request, Instagram's, under the key Instagram's request always
  had (`<run>-carousel-1`). On the other days the call is the one the base made (no new argument).
- A carousel sent so records `carousel_platforms: ["instagram"]` on its booking, from its claim on. Its booking is
  `published` when Instagram's request succeeds: the Facebook copy is not planned, so nothing is pending, failed
  or owed, and the episode reaches the same "all posted" statuses as a both-platform one.
- Facebook text posts and photo cards keep off the days a carousel goes to Facebook only
  (`fb_text_post.slot_days`, `fb_photo_card.slot_days`).
- The carousel plan's feed rule (a day holding a text post or photo card takes no carousel) applies only on days a
  carousel goes to Facebook: on an Instagram-only day the carousel keeps its slot beside the feed post.
- A Facebook retry of a carousel is refused on an Instagram-only carousel day
  (`posting_view.carousel_feed_refusal`), and a carousel sent to Instagram only has no Facebook retry at all
  (`posting_view.photo_failed_platforms` leaves Facebook out).
- Screens and words: "Instagram only" on Posting, the episode's page, Slots (a booked and a free slot), Status,
  the booking receipt, Post now's and Redraw's replies, Post anyway's notice, question and reply, the feed-day
  notice, the posted, failed and unknown notices. No new screen, button or callback: nothing to register in
  `telegram_ui.SCREENS`, and no label changed.
- Docs: `docs/deployment.md` ("Changing a setting: restart only", and the `FACEBOOK_CAROUSEL_DAYS` note);
  `.env.example` lists the setting as a commented line.

## When each consumer reads the setting on production

The setting is read once, when the process starts (`src/config.py`); a change needs the restart-only recipe.
After that every consumer calls `post_schedule.carousel_platforms`, which reads the two settings each time and
keeps nothing on a booking:

| Consumer | When it reads |
|---|---|
| `main._post_carousel_if_due` (the upload) | at the slot, after every check, just before `_post_photos` |
| Posting, episode page, Slots, Status | each time the screen is drawn, for the plan's slot |
| booking receipt, Post now, Redraw, Post anyway (notice, question, reply) | when written, for the plan's slot |
| `carousel_outlook` (the plan's feed rule) | each pass and each screen |
| `fb_text_post.slot_days`, `fb_photo_card.slot_days` | each planning pass (drafting and booking a slot) |
| `carousel_feed_refusal` (a retry) | when the retry is asked and again when it is confirmed, for today |

So a carousel booked before the setting changes keeps its slot and takes the platforms of that slot's day as the
setting stands at the slot; the screens show that answer from the restart on. A waiting carousel has no stored
day or platform: nothing is written at the change, on the first pass after it, or before the slot.

`.env.example` carries the setting as a comment on purpose: `src/env_sync.py` runs at every daemon start and
adds or reports each active template line that production's `.env` lacks. An active
`FACEBOOK_CAROUSEL_DAYS=tue,wed,thu` would be listed at every start as a setting that differs from what runs.

## Requirements and tests

All in `tests/test_rc86_carousel_platforms.py`. "Base" is a clean export of a86b8916 (`git archive`) with this
file copied in: 22 failed, 6 passed there; 28 passed on the branch.

| R | Test | On base |
|---|---|---|
| R1 | `test_the_setting_is_read_as_a_subset_of_the_carousel_days` (8 cases), `test_at_start_an_unset_setting_changes_nothing_and_a_day_outside_is_said_once`, `test_one_helper_says_which_platforms_a_days_carousel_goes_to` (5 cases) | red: no `config.facebook_carousel_days`, no `post_schedule.carousel_platforms` |
| R2 | `test_at_its_slot_each_carousel_goes_where_the_days_say_and_the_requests_are_counted` | red: 8 requests, not 6 |
| R3 | the same test (Richat, Voynich: the two requests, their order, keys, captions, copies); `test_unset_every_carousel_makes_the_two_requests_it_always_made` | red (the same test); the unset guard is green on base by design |
| R4 | `test_text_posts_and_photo_cards_keep_off_the_facebook_carousel_days_only`; `test_unset_the_feed_post_days_are_the_configured_days_minus_the_carousel_days` (4 cases) | red: `{}`, not Mon and Fri; the unset guard is green on base by design |
| R5 | `test_facebook_never_has_two_feed_posts_on_a_day_whatever_the_two_day_sets`; `test_four_weeks_of_bookings_keep_every_carousel_slot_and_one_facebook_feed_post_a_day` | red: no parser; red: the text posts and photo cards have no slot |
| R6 | the R2 test (no failed platform, no retry, the episode's statuses); `test_a_facebook_retry_waits_for_a_facebook_carousel_day`; `test_a_carousel_sent_to_instagram_only_is_never_retried_on_facebook` | red |
| R7 | `test_before_its_slot_every_screen_says_instagram_only_for_the_two_and_not_for_the_others`; the R2 test (after the post) | red |
| R8 | `test_bookings_made_before_the_setting_keep_their_days_and_nothing_is_booked_again`; the R7 and R2 tests (the same fixture: booked while unset, then set) | the first is green on base (nothing moves there either); the other two are red |
| R9 | `test_the_documents_name_the_setting_and_the_restart_recipe_uses_the_existing_blocks_commands` | red |

R5's property test enumerates every `CAROUSEL_DAYS` set (128) with every `FACEBOOK_CAROUSEL_DAYS` value (128
weekday sets as the setting's text, read through the setting's parser), three feed configurations, 28 days each:
49,152 configurations, 1,376,256 day checks, through `carousel_platforms`, `carousel_time`, `fb_text_post.slot_on`
and `fb_photo_card.slot_on`. It also asserts each lane has exactly the days the design gives it. It is red on base
only because the parser does not exist: the base is safe too (it has no day for the feed posts).

The request counts are asserted on the HTTP stand-in (`requests.post`), behind the real slot loop, `_post_photos`,
the booking's claim, `MetaPublisher.publish_photos` and the Upload-Post client.

## The production sample's four bookings (the review's real-data check)

Fixture: part 1's bookings of 2026-12-20 14:00 ABT with seven carousel days, booked while the setting is unset,
then `FACEBOOK_CAROUSEL_DAYS=tue,wed,thu`:

| Carousel | Slot (unchanged) | Requests | Platforms |
|---|---|---|---|
| Richat | Tue 22 Dec 18:00 ABT | 2 | Instagram, Facebook |
| Voynich | Thu 24 Dec 18:00 ABT | 2 | Instagram, Facebook |
| Gol Gumbaz | Fri 25 Dec 11:00 ABT | 1 | Instagram only |
| Colossi | Sat 26 Dec 18:00 ABT | 1 | Instagram only |

No booking row changes when the setting does or on the first pass after it; no notice is sent then. This is the
fixture, not production's database: re-run the check on the real bookings before signing.

## Not proven, and limits

- The caption builder (`_carousel_request`), the approval binding and the photo-repeat check are stand-ins in the
  request-count tests (their own tests cover them); the caption asserted is the publisher's per-platform caption.
- The content ledger still holds the Facebook rows a carousel booked (`content_ledger.record_booked`) after it
  posts to Instagram only: Facebook's fact, caption and photo reuse checks count them. It errs toward refusing a
  later Facebook post, never toward a second one. Not changed here.
- Post anyway still sets the feed rule aside on a Facebook carousel day, as on base (its question names the
  feed posts of that day). The property test covers bookings without that choice.
- A dry run simulates both carousel requests: it has no slot, so no day decides.
- A carousel's partial failure is recorded per request: the Facebook retry test writes the booking's failed
  platform as a partial publish records it.
- Linux, pyright, the full suite, production's `.env` and database, any bot or network: not run.

## Tests and lint as run by the builder

- `tests/test_rc86_carousel_platforms.py`: 28 passed on the branch; 22 failed and 6 passed on a clean export of
  a86b8916 (the 6: the four unset guards of R4, the unset guard of R3 and R8's "nothing is booked again").
- 29 files in one session (`-n 2`): the new file, the lane's two (`test_rc86_carousel_order.py`,
  `test_rc86_carousel_fix1.py`) and 26 more; 23 of the 29 are in the part 1 review's touched list of 85 files.
  1,976 passed, 1 failed. The failure is
  `tests/test_env_file_not_read.py::test_this_session_named_its_own_env_file_and_took_nothing_from_it`, when it runs
  after `tests/test_env_reconcile.py` in one process: the same two files give 1 failed, 49 passed on the clean
  export of a86b8916 and on the branch, and the file alone passes on the branch (37 passed). Neither file is in
  the touched list.
- `scripts/lint_ratchet.py check`: OK, no new findings (7,833 known). `main.py`'s E501 baseline went from 226 to
  225.
- Not run: the other 62 files of the part 1 review's touched list (`main.py` changed, so the brief's rule names
  all of them) and the full suite. The time box ended first.

## Commands

```
python -m pytest tests/test_rc86_carousel_platforms.py -q -p no:cacheprovider
python scripts/lint_ratchet.py check
```
