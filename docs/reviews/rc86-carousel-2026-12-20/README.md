# rc86: the earliest deadline goes first (carousel order), with fix round 1

Branch `claude/rc86-carousel`, base `acc59587`. The independent review of `24fd15d6` (2026-12-20) passed the order
change and asked for five fixes; this file is one of them. It holds what was measured, on which code, with which
command, and what is not proven.

## What the numbers are

- Every number below comes from a command run on 2026-12-20 on this branch at `b947e91d` ("after") or on a clean
  export of `acc59587` ("before"). Two commits follow `b947e91d`: one changes the reply to a button whose booking
  no longer exists, which no measurement here uses, and names the no-slot notice's buttons and actions in its call
  (the same call as before); the one that adds this file rewords the three citations (a comment and two
  docstrings) and one more docstring, and adds one test: no code that runs.
- The scripts are the independent reviewer's own (`rvlib.py`, `r1_p1.py`, `r1_prop.py`, `r2_sim.py`,
  `r2_feasible.py`, `r345.py`, `p1_first_pass.py`, `p3_restart.py`), run unchanged from a copy, and two written
  for this round on the reviewer's bench (`forecast.py`, `screens.py`). They are review evidence and are **not in
  this repository**; they are kept with the review record and the fix round's hand-back. Each drives the real
  application (`posting_view.carousel_outlook`, `PipelineCoordinator._post_carousel_if_due`, the reply functions)
  on temporary SQLite databases with a frozen clock, no network and no `.env`; a carousel "posts" by having its
  booking recorded as published.
- `measure.py` and `qf73b_replies.py` in this folder are the lane's own bench, which `tests/test_rc86_carousel_order.py`
  and `tests/test_rc86_carousel_fix1.py` run. The capacity figures here do **not** come from `measure.py` (its
  capacity part is a model of the loop, checked against the loop on one fixture); they come from the real loop.
- Settings, as production's are understood (not read from production): audience zone America/New_York, Reels at
  12:00 and 19:00 Eastern, the carousel at the other time, gap 48 h, age 7 days. Times are Alberta time (ABT,
  UTC-6) unless marked.
- Everything named "fixture" is built from the brief's bookings. No production database, `.env` or log was read.

Commands, with `<scripts>` the folder holding the scripts, `<tip>` this branch, `<base>` the export of `acc59587`,
`<work>` an empty folder:

```
python <scripts>/r1_p1.py <tip|base> <work>             # the 20 Dec plan, 24 booking orders; seven-day check
python <scripts>/r1_prop.py <tip|base> <work>           # 300 random bookings against the largest assignment
python <scripts>/r2_sim.py <tip|base> <work> three      # the slot loop, 3 Reels a week, all 35 weekday patterns
python <scripts>/r2_sim.py <tip> <work> rest            # 4 a week, weekdays varying by week, late Reels, 7 days
python <scripts>/r2_sim.py <tip> <work> receipts        # slot named at booking against slot posted
python <scripts>/r2_feasible.py <tip>                   # the largest possible assignment for the varying weeks
python <scripts>/r345.py <tip> <work>                   # receipts, notices, both buttons, expiry, load line
python <scripts>/p1_first_pass.py <tip> <work>          # first passes after an install, seven carousel days
python <scripts>/p3_restart.py <tip> <work>             # a stop between a booking's write and its notice
python <scripts>/forecast.py <tip|copy without the refusal> <work>   # "Post anyway", below
python <scripts>/screens.py <tip|base> <work>           # the screens below
```

## 1. The order

Before: at a carousel slot the newest waiting carousel went first, so a newer one that still had a later slot took
an older one's last slot. After: priority (a Redraw, a Post anyway; the earlier choice first), then the earliest
deadline, then the earlier Reel, then the lower booking id.

The bookings of 20 Dec 14:00 ABT (fixture: Richat's Reel posted 20 Dec 11:01; Voynich, Gol Gumbaz and Colossi
booked for 21 Dec 18:00, 22 Dec 11:00, 23 Dec 18:00), default carousel days, `r1_p1.py`:

| Carousel | Window opens | Deadline | After (all 24 booking orders) |
|---|---|---|---|
| Richat | Tue 22 Dec 11:01 | Sun 27 Dec 11:01 | Tue 22 Dec 18:00 |
| Voynich | Wed 23 Dec 18:00 | Mon 28 Dec 18:00 | Thu 24 Dec 18:00 |
| Gol Gumbaz | Thu 24 Dec 11:00 | Tue 29 Dec 11:00 | Tue 29 Dec 11:00 (the slot is exactly its deadline) |
| Colossi | Fri 25 Dec 18:00 | Wed 30 Dec 18:00 | Wed 30 Dec 18:00 (exactly its deadline) |

After: 1 outcome for the 24 orders in which the four bookings can have been made, 4 of 4 with a slot, 0 waits.
Before: 3 different outcomes depending on the order the bookings were made in: in 12 of the 24 orders Voynich has
no slot, in 8 Gol Gumbaz has none, and in 4 all four have one (the plan above).

On 300 random sets of bookings (no spacing, no feed days, no priority), `r1_prop.py` compares the plan with the
largest assignment of carousels to slots that their windows allow:

| | Carousels planned | Largest possible | Sets where the plan is smaller |
|---|---|---|---|
| Before | 814 | 930 | 108 of 300 |
| After | 930 | 930 | 0 of 300 |

## 2. Capacity

Through the real slot loop, 4 weeks of Reels and 9 days to drain, each episode booked 20 h before its Reel slot,
each Reel posting a minute after its slot (`r2_sim.py`):

| Schedule (default days Tue, Wed, Thu unless said) | Scenarios | Carousels posted, after | Before |
|---|---|---|---|
| 3 Reels a week, the same weekdays every week (all 35 patterns) | 35 | 420 of 420 | 350 of 420 (24 patterns lose one or more) |
| 3 Reels a week, weekdays differing from week to week | 8 | 90 of 96 (5 schedules lose one or two) | not run |
| 4 Reels a week (12 of the 35 patterns) | 12 | 154 of 192 (every pattern loses some) | not run |
| 3 Reels a week, each Reel 2 h 30 min late | 6 | 72 of 72 | not run |
| Seven carousel days, 7 Reels a week | 1 | 28 of 28 | not run |
| Seven carousel days, 3 Reels a week | 3 | 36 of 36 | not run |

In every "after" run: 0 carousels posted twice, 0 days with two carousels, 0 posted outside the window, 0 left
waiting at the end. Every carousel that expired was told: in the 4-a-week runs 38 expired with 76 Needs-you notices
(one at booking, one with the actions once its Reel had posted) and 38 "Carousel expired" Infos; in the varying
weeks 6 expired with 12 and 6. The runs where nothing expired sent no notice.

**The rule, as measured.** Three carousels a week always fit on three carousel days **only when the Reel weekdays
repeat every week** (420 of 420). When the weekdays differ from week to week, three a week do not always fit:
90 of 96 in the eight schedules tried, and 90 is also the largest number any order could post there
(`r2_feasible.py` computes the largest possible assignment for the same eight schedules from windows and slots
alone: 90 of 96; per schedule 12, 10, 11, 11, 12, 11, 12, 11 of 12). So those 6 are lost to the windows, not to the
order. From four Reels a week on three carousel days the slot count binds whatever the order.

## 3. The slot named at booking is the slot posted

`r2_sim.py` records, when each episode is booked, the slot the plan gives its carousel (what its receipt names),
and later where it posted:

| Run | Named at booking | Posted at that slot |
|---|---|---|
| After, 3 a week, all 35 patterns (`three`) | 420 | 420 |
| After, 3 a week, 12 patterns (`receipts`) | 144 | 144 |
| After, 4 a week, 6 patterns (`receipts`) | 77 | 77 (the other 19 of 96 had no slot at booking, were told so, and expired) |
| After, 4 a week, 12 patterns (`rest`) | 154 | 154 (38 of 192 had no slot at booking, were told so, and expired) |
| After, 3 a week, weekdays varying (`rest`) | 90 | 90 (6 of 96 had no slot at booking, were told so, and expired) |
| After, Reels 2 h 30 min late; seven days, 7 and 3 a week (`rest`) | 72; 28; 36 | 72; 28; 36 |
| Before, 3 a week, all 35 patterns (`three`) | 420 | 238 |

All consumers (Posting, the episode page, Slots, Status, the approval receipt, Post now's and Redraw's replies, the
slot loop) read `posting_view.carousel_outlook`; `tests/test_rc86_carousel_order.py` holds them to one answer.

## 4. Told in time: notices, receipts, both buttons

Fixture for this section and the screens: the four bookings above and two more episodes approved at 20 Dec 14:00
(Reels 24 Dec 11:00 and 25 Dec 18:00). Six carousels wait; the plan gives five a slot. The sixth's window holds
Tue 29, Wed 30 and Thu 31 Dec, which go to carousels with earlier deadlines (`r345.py`).

Receipts at booking (the real `_book_followers`; in `r345.py` an episode's label carries the time its run was
made, here the time of the measurement, where `screens.py` below sets the labels of the real runs):

```
🖼 Carousel: Thu 31 Dec 11:00 ABT (12:00 EST audience) (the first carousel slot free for it)
🖼 Carousel waiting: no carousel slot before its deadline, Fri 01 Jan 18:00 ABT (19:00 EST audience): the carousel of "Gol Gumbaz" · 20 Dec 21:16 ABT, whose deadline is earlier, takes its carousel slot, Tue 29 Dec 11:00 ABT (12:00 EST audience); Post anyway and Let it expire are offered once its Reel has posted
```

| When | What the sixth episode's operator gets | Count |
|---|---|---|
| 20 Dec 14:01, the first pass after the booking | Needs-you notice "Carousel without a slot", no action yet | 1, still 1 after 30 passes |
| 25 Dec 18:02, the pass after its Reel posted (18:01) | the notice again, with Post anyway and Let it expire | 1 (2 in all; no other carousel got any) |
| before, same fixture (`screens.py` on the base) | nothing at booking; two carousels without a slot (Gol Gumbaz, Colossi), told on 22 Dec 11:02 and 23 Dec 18:02, a minute after their own Reels | 0 at booking |

The three paths from 25 Dec 19:00, each on a copy of the database, driven to 9 Jan (`r345.py`):

| Path | Reply | Database | Then |
|---|---|---|---|
| Post anyway | "posts at its next carousel slot, Tue 29 Dec 11:00 ABT ... The carousel of "Gol Gumbaz" ... gives up that slot and has none left before its deadline, Tue 29 Dec 11:01 ABT (12:01 EST audience): it expires then unless a slot comes free, and you will get a notice for it." | sixth: waiting, `post_anyway`, `priority` added; no other booking changed | sixth posts Tue 29 Dec 11:00, Colossi Wed 30, the fifth Thu 31; Gol Gumbaz gets 1 Needs-you notice (25 Dec 19:01, the next pass) and 1 "Carousel expired" Info at the first pass after its deadline; 0 days with two carousels |
| Let it expire | "won't post: you let it expire (no carousel slot before its deadline). Its Reel and other posts are not affected." | sixth: expired, reason "no carousel slot before its deadline", by "operator" | the other three post Tue 29, Wed 30, Thu 31; 0 Info for the sixth (the reply said it), 0 further notices; a second tap answers "is not waiting any more (expired: you let it expire (no carousel slot before its deadline)). Nothing was changed." |
| Nothing | none | sixth: expired at the bench's first pass after its deadline (deadline Fri 01 Jan 18:01, pass 18:21), reason "no carousel slot before its deadline" | 1 "Carousel expired" Info; nothing repeats in 3 more days of passes |

While the Reel is only booked both buttons answer and change nothing (fix 4): "waits for its Reel, which has not
posted yet: Post anyway is offered once it has. Nothing was changed." and the same for Let it expire; the booking's
status and detail are unchanged after each.

The three Post anyway texts each carry Gol Gumbaz's deadline, Tue 29 Dec 11:01 ABT (12:01 EST audience) (fix 2:
3 of 3; before the fix round 0 of 3): the notice, the question and the reply, all quoted in this file.

### Durable notices (fix 1)

`TelegramApprovalBot.notify` never raises. It returns a message id or `True` when the notice was sent (or, in the
clean chat, recorded as an item) and `False` when it was not. The posting loop now records a notice as said only
after that answer:

- the Needs-you notice: sent first; its flag and offer are written to the booking only on success. Until then the
  booking keeps why it has no slot, and the next pass sends it;
- the expiry: the same write that expires the booking records `expiry_notice: owed`; `sent` is written after the
  send; every pass sends what is still owed. A booking that expired before this record existed is never announced.

`p3_restart.py` (the send raises once, then a new coordinator runs on the same database):

| | Before the fix round (review) | After |
|---|---|---|
| Early notice after a stop: notices in the next 120 passes | 0 | 1 |
| Notices in all once its Reel has posted | 1 (the first was lost) | 2 (the second carries the actions) |
| Expiry Info after a stop: Infos in the next 5 days | 0 | 1 |

`tests/test_rc86_carousel_fix1.py` adds the failed send (the sender answers `False` once): 1 notice within 2 passes
and no second one in 30 passes; 1 "Carousel expired" within 2 passes and no second one in 5 days of passes; with the
send succeeding first time, 1 try and 1 sent.

### The load line (fix 3)

Shown on Posting and on Slots while the plan leaves at least one waiting carousel without a slot; its numbers are
the plan's (carousels the plan looked at, those it gives a slot). Fixture at 20 Dec 14:30: 2 of 2 screens,
"🖼 6 carousels waiting, 5 with a slot; 1 has none before its deadline" (before the fix round: 0 of 2, the line
compared six carousels with six slots still to come). At 25 Dec 19:00: "🖼 4 carousels waiting, 3 with a slot; 1 has
none before its deadline". With today's four bookings alone (4 waiting, 4 with a slot): no line.

## 5. Post anyway

The code offers Post anyway and Let it expire only once the carousel's Reel has posted
(`posting_view.acts_offered`; `post_carousel_anyway` and `expire_spaced_carousel` refuse before). The lane's
reason was that a choice made while the Reel is only booked, on a forecast, does not hold. That was cited to a
section that did not exist. Measured now (`forecast.py`), on the six-booking fixture, with the choice made at
20 Dec 14:30 on a copy of this branch whose only change is that `post_carousel_anyway` does not refuse (three
lines removed), and on this branch itself, where the same tap is refused and the choice is made three minutes
after the Reel's slot:

| Course of events | Choice made | Slot the reply named | Slot it posted at | Carousel said to give its slot up | Carousels posted elsewhere than the plan after the choice |
|---|---|---|---|---|---|
| Every Reel posts a minute after its slot | on the forecast (copy) | Tue 29 Dec 11:00 | Tue 29 Dec 11:00 | Gol Gumbaz: expired, as said | 0 of 6 |
| The sixth Reel's booking is then moved two days later (posts Sun 27 Dec 18:01) | on the forecast (copy) | Tue 29 Dec 11:00 | **Wed 30 Dec 18:00** | Gol Gumbaz: **posted** Tue 29 Dec 11:00; **Colossi**, never named, lost Wed 30 Dec and expired | 3 of 6 |
| Every Reel posts a minute after its slot | after the Reel posted (branch) | Tue 29 Dec 11:00 | Tue 29 Dec 11:00 | Gol Gumbaz: expired, as said | 0 of 4 still waiting |
| The sixth Reel's booking moved two days later | after the Reel posted (branch) | Wed 30 Dec 18:00 | Wed 30 Dec 18:00 | Colossi: expired, as said | 0 of 4 still waiting |

So the claim holds in one of the two courses, not in general: **a Post anyway chosen on a forecast holds while every
Reel posts at its booked slot, and does not hold when the carousel's own Reel booking then moves.** In that course
the reply named a slot the carousel could no longer take, told the operator a carousel would lose its slot that
then posted, and a third carousel lost its slot without having been named. Chosen once the Reel has posted, the
slot named was the slot posted in both courses. The Reel's move was made by writing the booking's due time, as a
move does; the move function itself was not driven. One fixture, two courses: this is a measurement of those, not
a proof for every schedule. The three citations (the docstring of `acts_offered`, the comment in
`_watch_carousel_spacing`, the docstring of the lane's test) now say what was measured, and
`test_a_post_anyway_chosen_on_a_forecast_holds_only_while_the_reels_post_as_booked` keeps both courses as a test
(the forecast choice is written to the booking as the tap writes it, since the tap itself is refused).

Not offering the choice before the Reel has posted is the builder's decision on this evidence; the review noted it
as such. The operator can still act before then from the episode's page (Post now, Next free slot, Cancel booking).

## 6. Production's seven carousel days

Production has run `CAROUSEL_DAYS` = all seven days since 2026-12-20, with four carousels booked as announced:
Richat Tue 22 Dec 18:00, Voynich Thu 24 Dec 18:00, Gol Gumbaz Fri 25 Dec 11:00, Colossi Sat 26 Dec 18:00. On a
fixture of those four bookings with seven carousel days:

- `r1_p1.py`: the plan at 192 install moments (Reels on time, late, one early): 0 carousels lose a slot, 0 leave
  their window, 0 change day against the announced slots (the same script on the base: 0, 0 and 72 day changes).
- `p1_first_pass.py`: an install at 20 Dec 21:00, 21 Dec 20:00, 22 Dec 12:30 or 23 Dec 09:00: the first pass sends
  0 notices and writes 0 booking details; the loop then posts every carousel still waiting at its announced slot;
  0 notices to 27 Dec.

This is a fixture. **Run the check on the real bookings before signing** (the release check on booked posts): a
carousel that moves inside its window is not announced.

## 7. Screens (fixture, 20 Dec 14:30 ABT)

Text as the real functions return it, tags removed (`screens.py`); "[...]" marks lines left out. Run labels show
when each run was made.

Posting, before (base): no line about the load; two carousels without a slot, with no warning line and no notice
(their Reels have not posted), while the newest booking holds Tue 29 Dec.

```
2. "Gol Gumbaz" · 18 Dec 13:32 ABT
   [...]
   🖼 Carousel ⏳ waiting: no carousel slot before its deadline, Tue 29 Dec 11:00 ABT (12:00 EST audience)
3. "Colossi" · 20 Dec 03:28 ABT
   [...]
   🖼 Carousel ⏳ waiting: no carousel slot before its deadline, Wed 30 Dec 18:00 ABT (19:00 EST audience)
[...]
5. "Episode six" · 20 Dec 14:04 ABT
   [...]
   🖼 Carousel ⏳ Tue 29 Dec 11:00 ABT (12:00 EST audience) · in 8 d 20 h
```

Posting, after:

```
🗓 Posting · page 1 of 2
Next free Reel slot Sat 26 Dec 11:00 ABT (12:00 EST audience) · still to post: 5 Reels, 5 Stories posts, 6 carousels, from 6 episodes
🖼 6 carousels waiting, 5 with a slot; 1 has none before its deadline
[...]
2. "Gol Gumbaz" · 18 Dec 13:32 ABT
   [...]
   🖼 Carousel ⏳ Tue 29 Dec 11:00 ABT (12:00 EST audience) · in 8 d 20 h
3. "Colossi" · 20 Dec 03:28 ABT
   [...]
   🖼 Carousel ⏳ Wed 30 Dec 18:00 ABT (19:00 EST audience) · in 10 d 3 h
[...]
5. "Episode six" · 20 Dec 14:04 ABT
   🎬 Reel 🗓 Fri 25 Dec 18:00 ABT (19:00 EST audience) · in 5 d 3 h
   📱 Stories 🗓 Fri 25 Dec 18:45 ABT (19:45 EST audience) · in 5 d 4 h
   🖼 Carousel ⏳ waiting: no carousel slot before its deadline, Fri 01 Jan 18:00 ABT (19:00 EST audience)
   ⚠️ Won't post: its carousel has no carousel slot before its deadline, Fri 01 Jan 18:00 ABT (19:00 EST audience): the carousel of "Gol Gumbaz" · 18 Dec 13:32 ABT, whose deadline is earlier, takes its carousel slot, Tue 29 Dec 11:00 ABT (12:00 EST audience); this is the plan as booked, and it changes if the bookings do
```

Slots, after (the week of 27 Dec; before, the same three slots showed Episode six, Episode five and "free"):

```
🗓 Slots · week of Sun 27 Dec
Your time, the audience's (US Eastern) in brackets.
7 free Reel slot(s) this week.
🖼 6 carousels waiting, 5 with a slot; 1 has none before its deadline
[...]
Tue 29 Dec
  🖼 Carousel 11:00 ABT (12:00 EST) · "Gol Gumbaz" · 18 Dec 13:32 ABT
[...]
Wed 30 Dec
  🖼 Carousel 18:00 ABT (19:00 EST) · "Colossi" · 20 Dec 03:28 ABT
Thu 31 Dec
  🖼 Carousel 11:00 ABT (12:00 EST) · "Episode five" · 20 Dec 14:02 ABT
```

The sixth episode's page, after (its buttons: ⚡ Post now, ⏭ Next free slot, ⏹ Cancel booking, ← Posting):

```
🖼 Carousel · waits for its slot
  Booked: Sun 20 Dec 14:04 ABT (15:04 EST audience)
  Waiting: no carousel slot before its deadline, Fri 01 Jan 18:00 ABT (19:00 EST audience)
  The carousel of "Gol Gumbaz" · 18 Dec 13:32 ABT, whose deadline is earlier, takes its carousel slot, Tue 29 Dec 11:00 ABT (12:00 EST audience). Its deadline: Fri 01 Jan 18:00 ABT (19:00 EST audience).
  Its Reel has not posted yet: this is the plan as booked, and it changes if the bookings do. Post anyway and Let it expire are offered once it has posted.
```

The notice at booking, after (before: none):

```
⏳ Carousel without a slot

"Episode six" · 20 Dec 14:04 ABT

Its carousel has no slot before its deadline, Fri 01 Jan 18:00 ABT (19:00 EST audience): the carousel of "Gol Gumbaz" · 18 Dec 13:32 ABT, whose deadline is earlier, takes its carousel slot, Tue 29 Dec 11:00 ABT (12:00 EST audience). Its Reel has not posted yet: this is the plan as booked, and it changes if the bookings do.

Post anyway and Let it expire are offered here once its Reel has posted.
```

The notice once its Reel has posted (25 Dec 18:02; buttons ▶️ Post anyway, ⏹ Let it expire), and Post anyway's
question:

```
⏳ Carousel without a slot

"Episode six" · 20 Dec 14:04 ABT

Its carousel has no slot before its deadline, Fri 01 Jan 18:01 ABT (19:01 EST audience): the carousel of "Gol Gumbaz" · 18 Dec 13:32 ABT, whose deadline is earlier, takes its carousel slot, Tue 29 Dec 11:00 ABT (12:00 EST audience).

▶️ Post anyway: it posts at Tue 29 Dec 11:00 ABT (12:00 EST audience), after the checks every carousel passes; the carousel of "Gol Gumbaz" · 18 Dec 13:32 ABT then has no slot before its deadline, Tue 29 Dec 11:01 ABT (12:01 EST audience), and expires then unless a slot comes free.
⏹ Let it expire: it expires now and is not posted; this can't be undone. If you do nothing, it keeps waiting: it posts if a carousel slot comes free before its deadline, and expires then if none does.
```

```
The carousel posts at Tue 29 Dec 11:00 ABT (12:00 EST audience), ahead of the other waiting carousels, if its checks pass there. The carousel of "Gol Gumbaz" · 18 Dec 13:32 ABT gives up that slot and has none left before its deadline, Tue 29 Dec 11:01 ABT (12:01 EST audience): it expires then unless a slot comes free.
```

Before, on the same fixture at 25 Dec 19:00, the notices that had been sent were Gol Gumbaz's and Colossi's (each
saying that a newer carousel takes its carousel slot), each a minute after its own Reel; the sixth episode, the
newest, had its slot.

## 8. Known limits

- **A notice can be sent twice in one case.** The record "sent" is written after the send. A stop of the process
  between a send that succeeded and that write makes the next pass send again. In the clean chat this rewrites
  the same item (one key per booking); in the earlier chat it is a second message. The opposite order loses the
  notice, which the review found; there is no order that does neither. Not reproduced as a test.
- **Let it expire has no confirmation and no undo** (review R7). Out of this round by the lander's decision; it
  goes to the bot UI round. Its text says "this can't be undone".
- **Capacity is a property of the windows.** Three a week fit only with repeating weekdays (section 2); from four
  a week on three days carousels expire whatever the order, each told at booking.
- **Sensitive-topic spacing can still miss an assignment that exists**: the plan is greedy slot by slot, and the
  property run excludes spacing, feed days and priority. By reasoning, not measured.
- **Per-platform carousel days** are the next lane; with seven carousel days Facebook text posts and photo cards
  still have no day.
- **A carousel that moves inside its window at install is not announced** (section 6).
- **The 48 hours.** Commit `850790e3` (the provider's checks "only warn and are off") is reverted: its quote was
  not verified, and it left `.env.example` saying the opposite. The three places say again what they said before
  the lane; whether the provider's page says otherwise is open. `CAROUSEL_GAP_HOURS` is 48 throughout.
- **Not verified here**: Linux, pyright, CI's ruff version (0.17.5; 0.17.3 locally), the clean chat beyond the
  lane's and this round's tests, production's `.env` and database, the Reel move function in the "Post anyway"
  measurement.

## 9. Fix round 2 (part 2, the second review, 2026-12-21)

The second independent review (of `24fd15d6..4089d6b1`: fix round 1 and part 2, carousel days per platform,
`FACEBOOK_CAROUSEL_DAYS`) asked for six fixes; the lander added three of its optional items. Part 2's own record
is `docs/reviews/rc86-carousel2-2026-12-20/README.md`. The new tests are `tests/test_rc86_carousel_fix2.py`.

What changed:

1. **Unset, the slot loop calls the poster as before.** On a slot whose day is outside `CAROUSEL_DAYS` (only a
   stand-in slot is on one) the loop passed `platforms=[]`; before the setting existed it passed nothing. The
   argument is now passed only on a carousel day that is not a Facebook carousel day (`main._post_carousel_if_due`).
2. **An Instagram-only carousel holds no ledger row for Facebook.** Its rows are booked for every ledger platform
   and recorded again at its slot; the Facebook ones stayed live under a booking that read "published", so a later
   Facebook text post could be refused a fact Facebook was never shown. The rows of the platforms a carousel is
   not sent to are released at the claim, before the request is made (`main._release_unsent_rows`, called by
   `_post_photos`), and again when the daemon settles a claim its process never finished
   (`_recover_photo_claims`, at start and on every pass). The checks and the meaning of a live row are unchanged.
3. **The start line is in `pipeline.log`, and Status names a narrowed setting.** The reading of the setting keeps
   what it set aside as data (`config.facebook_carousel_days_note`) and logs nothing; the daemon says it once,
   after logging is set up (`post_schedule.log_carousel_days`, right after the time-zone line). Status shows one
   line while some carousel day is Instagram only: "Carousels on Facebook: Tue, Wed, Thu (FACEBOOK_CAROUSEL_DAYS)",
   or "Carousels go to Facebook on no day (FACEBOOK_CAROUSEL_DAYS)".
4. **A wrong separator is not read as its first day.** For this setting a place between commas is a day only when
   it is exactly three letters or a full English day name; anything else sets the whole value aside and is named
   in the start line. `CAROUSEL_DAYS` is read as before (the first three letters of each place).
5. **The restart-only recipe** no longer carries "never hides the installer's own error" (it installs nothing).
6. **"(it worked first time on production, 2026-12-20)"** is cut from `docs/deployment.md`.
7. Optional items: the retry refusal says so, and what to change, where the setting leaves no Facebook carousel
   day; the spacing notice asks `posting_view.carousel_reach` whether its slot is Instagram only; and
   `docs/deployment.md` says that removing or widening the setting later can move a waiting carousel.

Measured on 2026-12-21 on this branch with fixes 1 to 4 and the optional items in the tree, against clean exports
of `4089d6b1` ("before") and `a86b8916` (the code before the setting existed). The scripts are the second
reviewer's (`b1call.py`, `b5.py`, `b8.py`, `b8b.py`, `b12.py`, `cmp.py`, on its bench `blib.py`), run from a copy;
they are review evidence and are not in this repository. Four were changed in the copy, and only so: `b1call.py`
finds the two lines it evaluates by their text (it named them by line number); `b5.py` calls the real
`_release_unsent_rows` for the Instagram-only carousel it models, when the tree has it; `b8.py` calls the
daemon's start line after `setup_logging` and also prints Status; `cmp.py` scrubs the wall clock of these runs.

| Fix | Measure | Before | After |
|---|---|---|---|
| 1 | weekdays on which the loop passes an argument `a86b8916` did not, unset, default days (`b1call.py`) | 4 of 7 | 0 of 7 |
| 1 | `tests/test_qf68_run_cost.py::test_carousel_draws_bind_run_id`, unchanged, clock on each weekday | 3 of 7 pass | 7 of 7 pass |
| 2 | topics whose Facebook unused facts equal their value with the unsent copy's rows removed (`b5.py`, the 6 sample topics with carousel facts) | 2 of 6 | 6 of 6 |
| 2 | later runs refused their text post only by those rows (`b5.py`) | 1 | 0 |
| 3 | lines naming the setting in `pipeline.log`, started as the daemon starts, for "fri", "mon,tue", "tue,someday" with `CAROUSEL_DAYS` tue,wed,thu (`b8.py`) | 0, 0, 0 | 1, 1, 1 |
| 3 | the same, setting unset | 0 | 0 |
| 3 | Status lines naming the Facebook carousel days: "fri", "mon,tue" (narrowed); "tue,someday", unset | 0, 0; 0, 0 | 1, 1; 0, 0 |
| 4 | "tue;wed;thu", "tue wed thu", "tue-thu", "tue/wed/thu", "tue.wed.thu", "tuesday wednesday", "mon..sun", "tuex": not used, with one line in `pipeline.log` naming the value as written (`b8.py`, `b8b.py`) | 0 of 8 | 8 of 8 |
| 4 | "tue,wed,thu", " Tuesday , THU,tue ", "tue,,tue,TUE": read as before, no line (`b8b.py`) | 3 of 3 | 3 of 3 |

Unset is as before (`b12.py` and `cmp.py`, the four bookings of 20 Dec on seven carousel days, this tree with the
setting unset against `a86b8916`): 1,007 leaf outputs compared, 0 differ; the 8 requests are equal and so are the
30 ledger rows after the posts. With the setting set to tue,wed,thu after the bookings exist: the same plan
(Richat Tue 22 Dec 18:00, Voynich Thu 24 Dec 18:00, Gol Gumbaz Fri 25 Dec 11:00, Colossi Sat 26 Dec 18:00), no
row, notice or request on the first pass, 6 requests at the slots, each equal to the request of the same key
unset and on `a86b8916` (6 of 6); after the posts Gol Gumbaz and Colossi hold no Facebook ledger row.

Limits of this round:

- **A stop between a claim and its release** leaves the Facebook rows booked until the daemon settles the claim
  (its next start or pass): a test stops the process there and at the upload, and checks the rows after the
  recovery. A stop of the machine that also loses the database write is not modelled.
- **A carousel leaves booked rows for platforms it never goes to at all** (a YouTube Short's, where Shorts are
  on): older than the lane, the same on `a86b8916`, not changed here.
- **"tues", "weds", "thurs" and the like are no longer days** for this setting (they were, by their first three
  letters): the value is set aside and named, by the lander's ruling.
- **The start line is said by the daemon**, not by the `bot` command.
- The counts of the full test runs on the final commit are in the round's hand-back, not here (this file is part
  of that commit). Not verified here: production's `.env`, database and log; the PowerShell recipe was read, not run.
