# One or two Reels a day (2026-12-25)

On top of the queue gate (9e4e83ce), after one independent review of 93cecf0d (last section). New: `src/cadence.py`. No `.env` setting, no table: two rows in `settings`.

**In short:** two a day start by themselves at 14 ready topics and end under 7. With one a day nothing changes. Two a
day use up to 14 topics a week, and new ones come only from the Ideas button. **Until many more topics become ready, two
a day will last 4 to 7 days at a time.** Topics are the limit, not the schedule.

## What is built

| Rule | How | Test in `tests/test_rc92_cadence.py` |
|---|---|---|
| One or two | counted at the end of the nightly check with the gate's own answer (`topic_intake.state`); each change said once | `test_two_a_day_starts_at_14_*` |
| Your switch | 🗓 Slots → 🎬 Reels a day (`/posts reels`): one (as installed since the ruling of 25 December), or up to two. One holds at once, two from the next count; tapped while two is on, nothing changes | `test_your_switch_*` |
| Second run | asked every 10 minutes while nothing runs or waits: after the day's own run, once a day, also after a restart; only if a slot of today is left beside every booked Reel, open review and approved Reel not booked yet, and 3 h (the longest a run may take) and 2 h for your review fit before it | `test_the_second_episode_starts_once_*`, `test_only_one_second_*`, `test_open_reviews_*`, `test_an_approved_first_*`, `test_two_approvals_*` |
| Its slot | the day's last free one, kept for it while it is made and reviewed. A late first takes the next free slot; a rejected second gives its slot back | `test_a_late_approval_*`, `test_the_second_approved_first_*`, `test_a_rejected_second_*` |
| Its topic | ready; another `region_group` and `sub_theme` than the day's other Reels; not sensitive beside a sensitive one. Without facts it stops there: no third topic is started | `test_the_second_topic_*`, `test_a_second_episode_without_facts_*` |
| Two reviews | each card names its own slot; the second adds "the day's second Reel" | `test_two_waiting_reviews_*` |
| Money | below | `test_no_second_episode_when_a_cap_*`, `test_what_gemini_cost_*`, `test_the_voice_plan_*` |
| Carousels | two on a carousel day, 3.5 hours before each Reel: 08:30 and 15:30 ET (07:30 and 14:30 ABT in winter, 06:30 and 13:30 in the New York summer). The first one posted that day is the Facebook grid, whatever its slot | `test_a_day_of_two_reels_*`, `test_facebook_grids_go_on_*`, `test_back_at_one_a_day_*` |
| After 14 days | how reach (views, where a platform gives no reach) and watch time of a Reel, one day after it posted, compare with the days at one a day before, at most 14: said once, silently, with the number of Reels on each side; tried again each night while too few are measured. Nothing switches by it (the project's rule: more often only while the reach of each post holds) | `test_after_14_days_*`, `test_a_comparison_*`, `test_the_days_before_*`, `test_a_damaged_row_*` |
| An unreadable night | topics whose picture record cannot be read do not end two a day | `test_a_night_whose_*` |

**Why 14 and 7.** 14 is a week of two a day. 7 is a week of one a day, so going back leaves a full week, before the
queue is said to run empty (from 3 ready down, until 6). The distance keeps it from switching every few days.

**Why 08:30 and 15:30.** Only to keep every post apart from the Reels. There is no evidence that these are good hours for
a carousel; the audience numbers can tell later.

## Checked first, and different from the brief

- The Reels go out at 12:00 and 19:00 US Eastern: **11:00 and 18:00 ABT** in winter (10:00 and 17:00 in the New York summer), not 12:00 and 18:00
  (`docs/reviews/rc90-shorts-2026-12-24`). Production's own settings were not read.
- A worker hands its review over as soon as the card is out, so an open review never holds the run slot.
- A review stays open at least 12 hours; nothing was needed for two windows.
- One day had one carousel slot, at the day's other Reel time: exactly where the second Reel goes. This had to change.

## Four weeks, simulated

`simulate.py`: the real database, booking, spacing, carousel plan and posting loop on a frozen clock, a new process
every night. An approval is booked 10 minutes later, after its Undo time, as the real worker does. Carousels on all seven
days, grids on Tue, Wed, Thu, 35% sensitive topics; what production has set was not read.

| Four weeks | nights counted two | Reels posted, booked | second episodes | carousels posted, waiting, expired | Facebook grids | longest wait | said | wrong |
|---|---|---|---|---|---|---|---|---|
| 0 ready | 0 | 0, 0 | 0 | 0, 0, 0 | 0 | 0.0 d | nothing | nothing |
| 5 ready | 0 | 5, 0 | 0 | 5, 0, 0 | 3 | 5.7 d | nothing | nothing |
| 13 ready | 0 | 13, 0 | 0 | 9, 0, 4 | 3 | 5.7 d | nothing | nothing |
| 14 ready | 5 | 14, 0 | 4 | 10, 0, 4 | 3 | 5.7 d | 04 Jan: two; 08 Jan: one | nothing |
| 14 ready, 5 more a week | 8 | 30, 0 | 6 | 17, 4, 9 | 5 | 4.0 d | 04 Jan: two; 11 Jan: one | nothing |
| 14 ready, 14 more a week | 28 | 50, 0 | 22 | 44, 6, 0 | 10 | 5.9 d | 04 Jan: two | nothing |
| 40 ready | 28 | 29, 0 | 12 | 27, 2, 0 | 7 | 5.9 d | 04 Jan: two | nothing |
| 40 ready, 14 more a week | 28 | 50, 0 | 22 | 44, 6, 0 | 10 | 5.9 d | 04 Jan: two | nothing |
| the same, held at one a day | 0 | 28, 0 | 0 | 17, 4, 7 | 7 | 5.7 d | nothing | nothing |
| the same, no sensitive topic | 28 | 56, 0 | 28 | 51, 5, 0 | 11 | 2.6 d | 04 Jan: two | nothing |
| the same, first approved 5.5 h late every third day | 28 | 46, 2 | 20 | 42, 6, 0 | 10 | 5.9 d | 04 Jan: two | nothing |
| the same, two days off | 26 | 46, 0 | 20 | 40, 6, 0 | 8 | 6.9 d | 04 Jan: two | nothing |
| mixed 0: late, rejected, failed, a day off | 27 | 32, 0 | 19 | 27, 5, 0 | 8 | 5.9 d | 04 Jan: two | nothing |
| mixed 1: late, rejected, failed, a day off | 27 | 32, 0 | 19 | 29, 3, 0 | 10 | 6.9 d | 04 Jan: two | nothing |
| mixed 2: late, rejected, failed, a day off | 27 | 31, 2 | 21 | 28, 5, 0 | 9 | 5.6 d | 04 Jan: two | nothing |

"Wrong" would name: two Reels or feed posts within 2 hours, three Reels a day, a second topic like the first, sensitive
topics without a clear day, a carousel within 48 hours of its Reel, two grids a day or one on another weekday, a run
begun while another was made, an approved Reel without a slot, anything posted twice.

**Without the two carousel slots** (no sensitive topic, two Reels a day, the old single slot): 26 carousels posted, each in
the same minute as a Reel, and 16 expired. With them: 51 posted, 5 still in time, none expired. Nothing else in the
booking of carousels and grids was changed.

- **Why some carousels expire at one a day.** A sensitive topic every other day leaves no clear day for the sensitive
  carousels. This is so today, without this change. With two a day the 08:30 slot comes before the day's Reel is
  approved, so they post, and the sensitive Reel moves a day or two instead.
- **40 ready and no new topics** gives 29 Reels, not 56: the sensitive ones are left over and may only go every other day,
  and still count as ready.
- **Facebook grids:** at most one a day, on your weekdays. Two Reels a day fill those days; they add none. For more grids,
  name more days in `FACEBOOK_CAROUSEL_DAYS`. The day's second carousel goes to Instagram only. While no second
  episode is made, or the first Reels are late, the grids go on.

A usual day (ABT): 07:00 first run, about 08:00 review and second run, about 09:00 second review, 11:00 and 18:00 Reels,
07:30 and 14:30 carousels of the Reels two to three days before.

## What an episode costs

Real records: development, 10 to 25 December, 19 Reels that reached review. Production was not read. A month is 30 days.

| | One episode | One a day | Two a day |
|---|---|---|---|
| Billed AI, December prices | $0.24 (most: $0.41) | $7 | $14 |
| Billed AI from 1 January 2027 (doubled) | $0.48 | $14 | $29 |
| Voice, 690 credits, and music, 1,525 (list price) | 2,215 credits, $0.18 | 66,000 credits, $5 | 133,000 credits, $11 |
| AI motion, where it is on: one clip | $0.84 | $25 | $50 |
| **From January, without motion** | **$0.66** | **$20** | **$40** |
| **From January, with motion** | **$1.50** | **$45** | **$90** |

With failed runs, new versions and the nightly work counted in, the billed AI was $0.32 for each review ($0.63 from
January). The Creator voice plan holds 121,000 credits: 54 episodes a month, not 60. Starter (30,000) holds 13.

**The rule.** A second episode starts only if what is left of each monthly cap, and of the voice plan until it resets,
covers 1.2 episodes for every day still to come and 2 more. The cost is the last 30 days' real spend for each episode
reviewed, everything around it included; Gemini's cost before 2027 counts double after. Otherwise it is skipped, said once
a month for each cap, and shown on the Reels a day screen. No second episode before 3 episodes are on record, nor while the
voice plan cannot be read.

**Months simulated** (`months.py`: 300 Januaries for each line, with December's spread of costs, one episode in four made
twice, 15% failing). "Short" is a month in which a first episode of a day no longer fits the limit. Keeping only the
average (the version reviewed first) left first episodes short; with the margin they are almost as safe as with no second at all.

| | Limit | Rule | Months with a first episode short | Second episodes a month |
|---|---|---|---|---|
| Billed AI | $22 | average + 1 | 69% | 1 |
| Billed AI | $22 | 1.2 x + 2 | 62% | 0 |
| Billed AI | $22 | no second at all | 62% | 0 |
| Billed AI | $25 | average + 1 | 45% | 4 |
| Billed AI | $25 | 1.2 x + 2 | 8% | 2 |
| Billed AI | $25 | no second at all | 7% | 0 |
| Billed AI | $30 | average + 1 | 36% | 13 |
| Billed AI | $30 | 1.2 x + 2 | 1% | 10 |
| Billed AI | $30 | no second at all | 0% | 0 |
| Billed AI | $40 | average + 1 | 13% | 28 |
| Billed AI | $40 | 1.2 x + 2 | 0% | 27 |
| Billed AI | $40 | no second at all | 0% | 0 |
| Voice plan | 80,000 | average + 1 | 90% | 0 |
| Voice plan | 80,000 | 1.2 x + 2 | 90% | 0 |
| Voice plan | 80,000 | no second at all | 90% | 0 |
| Voice plan | 100,000 | average + 1 | 12% | 4 |
| Voice plan | 100,000 | 1.2 x + 2 | 0% | 2 |
| Voice plan | 100,000 | no second at all | 0% | 0 |
| Voice plan | 121,000 | average + 1 | 6% | 11 |
| Voice plan | 121,000 | 1.2 x + 2 | 0% | 9 |
| Voice plan | 121,000 | no second at all | 0% | 0 |
| Voice plan | 180,000 | average + 1 | 0% | 30 |
| Voice plan | 180,000 | 1.2 x + 2 | 0% | 29 |
| Voice plan | 180,000 | no second at all | 0% | 0 |

At 80,000 voice credits a month one episode a day is already too many.

## YouTube Shorts

Two Shorts a day ask twice of the limit all of Upload-Post's customers share. It resets at 02:00 ABT and ran out by day on
22 and 24 December; the 18:00 Reel's Short is the likelier to be refused. Nothing was changed there: a Short still belongs
to its run, and is never sent twice. With `SHORTS_PRIVATE_FIRST` (off), both Shorts of a day approved that morning go up the
next night, one after the other, and both become public at the next Reel time, together. **Two a day is a good reason to
switch it on.**

## Upgrade and rollback

- One a day is unchanged: `simulate.py --trace` wrote the same 484 lines (bookings, posts, notices) here and on
  9e4e83ce, over six four-week cases. The one difference is the 🎬 button on Slots.
- No booking is moved by installing, by the switch or by going back to one a day.
- rc89 opened a database with two Reels on one day: no booking moved, all three due Reels posted at their times. It
  puts a carousel at the second Reel's time until those bookings are used up.

## Not proven

- No live run, bot, upload or provider was used. Production's plan, caps, times and queue were not read.
- Whether two Reels a day earn more views: only the audience numbers can tell.
- Facebook photo cards (`FB_PHOTO_CARDS`, off as shipped) use the day's other Reel time, so on a day of two they would
  go out with the second Reel. Settle that before switching them on.
- `CAROUSEL_DAYS` with fewer than seven days cannot hold 14 carousels a week: with three days, 6 slots.
- A sensitive topic that is ready counts, although it can only be used every other day.

## Independent review of 93cecf0d

| Found | Now | Test |
|---|---|---|
| An approved first Reel waiting for its Undo time counted as neither review nor booking: the second could take its slot | it counts, and only slots it can still reach count for it. Two Reels booked at the same moment never take one slot (at one a day too) | `test_an_approved_first_*`, `test_an_approval_too_late_*`, `test_two_approvals_*`, `test_two_reels_booked_*` |
| Facebook grids stopped while no second episodes were made | the first carousel posted on a day is its grid | `test_facebook_grids_go_on_*` |
| "Up to two" tapped while two was on went back to one | nothing changes | `test_up_to_two_tapped_*` |
| The money rule had no margin | 1.2 x and 2 more | `test_no_second_episode_when_a_cap_*`, `months.py` |
| Smaller: an unreadable night, a tap during the count, moved carousels not said, unclear reasons, an unreadable voice plan or one without a reset date | as listed above, and on the Reels a day screen | `test_a_night_*`, `test_one_a_day_tapped_*`, `test_the_switch_says_*`, `test_the_voice_plan_*` |

The second review found two more: a Reel's re-check of its facts held up every other booking (now only choosing the slot
and booking it are locked: `test_a_long_recheck_*`), and the comparison said nothing of Facebook and YouTube.

## Tests

- `tests/test_rc92_cadence.py`. Every test named in the table above fails on 93cecf0d.
- Before the review, twelve rules were taken out one at a time; each time a test failed.
- The four weeks and the comparison ran again on the merged tree, with bookings after the Undo time.
