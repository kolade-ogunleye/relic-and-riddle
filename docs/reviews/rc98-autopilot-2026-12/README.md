# Work by itself (rc98)

Changes 1 to 5 of plan A (stock and recovery). One switch, 📊 Status → 🤖 Work by itself, on as installed.
It works only in the daemon that posts for real: never in the test bot or a dry run. ⏸ Pause stops it with everything else.
A finished video still needs your approval; nothing here decides, books or posts.

## 1. Recovery

`src/recovery.py` (what becomes of a topic), `src/autopilot.py` (what starts, limits, stop), `own_start` in `main.py`
(asked after every run and every 10 minutes). It reads the records each time, so a restart changes nothing.

| Cause | The topic | The day |
|---|---|---|
| A service out, a quota, Wikimedia | again after 1 h, 6 h, then daily, 7 times; one with its script made goes on in place | waits until that service is asked again |
| Too few pictures | back in the queue, where the gate holds it until it has more | next topic at once |
| Enough pictures, but not for its story | when the set has changed, or after a release | next topic at once |
| Pictures, and the run has its voice | never made anew: the same run goes on, with its script and voice, when the set has changed or after a release; more are looked for that night and each week | next topic at once |
| Too few facts | after a week, twice | next topic (as before) |
| A check refused the script, or anything unknown | once the next day; the same failure again: once after each of the next 2 releases | next topic at once |
| Crash, deadline | once the next day, then after a release | next topic |
| Rejected or cancelled by you | never | nothing more that day |

- At most 3 starts a day (`AUTOPILOT_STARTS_PER_DAY`), the daily run among them. **No start while $2 more would pass $5 on
  a day without a finished video (`AUTOPILOT_NO_VIDEO_USD`), or $8 on one with it (`AUTOPILOT_DAY_USD`).** The month's
  caps and the voice plan are asked as for a second episode.
- **The stop** ends the extra starts, never the daily run, which goes on as one probe a day. It comes after 5 failures of
  our own checks or 2 crashes in a row. A provider that is out, too few facts and missing pictures never count. It rings
  once and ends with a finished video (by when it first reached your review), a new version or ▶️ Start again.
- **A standstill rings whatever its reason** (`src/standstill.py`): once a day between 08:00 and 20:00 your time, while a
  Reel slot of the next 36 hours is not booked and either no video reached your review for 24 hours or finished ones
  have waited for 20 and you decided on none for 36 (one left standing, or deciding each morning, never rings). It names
  the reason and has the button that helps. A run being made is waited for; a pause rings when it begins to matter and
  every third day.
- A failed run rings only when the bot does not go on with it by itself; else it waits on the pinned card, with ✋ Leave.
- Nothing is started for a topic whose last run you cancelled, nor beside an open review of it.
- One parked topic a day comes back after a release. **Topics that failed before this version count as parked: Sanxingdui
  and the Amber Room come back by themselves after the install.** A rollback is no new version.
- A new version you asked for that fails is made again with your reason, never as a fresh video.
- `ANTHROPIC_API_KEY` set with `CLAUDE_MONTHLY_BUDGET_USD=0` ("no cap"): only the daily run starts; the page says why.

## 2. Day worker

`src/day_worker.py`, `day_work` in `main.py`: every 10 minutes one step for one waiting topic: a look at pictures no one
has judged, else a search, else a fact sheet. The night goes on as before.

- A day: 24 searches, 5 fact sheets, $1.50 (`DAY_WORKER_*`), inside the $8. Nothing once 14 topics are ready.
- It waits for a run, a version to install, Pause, the switch, the night's and other jobs, Wikimedia's hold, a full disk,
  a used-up cap. A search ends within seconds when a run or a version comes. Nothing starts that could reach into the
  30 minutes before the daily run or the nightly pass.
- While Commons' search rests it lists categories instead; a search that a busy Commons cut short costs no share, and a
  topic is asked for at most twice a day. A 429 ends the day's searches.
- A topic is given one fact sheet a day, so one that yields nothing never takes the others' share.
- What the day has had is written before each step: a restart repeats nothing.

## 3. A set without the picture its topic asks about

rc97 (`src/asked_pictures.py`) answers it from the review's own record: such a topic is MISSED, not ready, and no start by
itself takes it. No second look at the set was built. The day worker searches for one such topic a day at most, and the
day's message names them. Not covered: a set approved before rc97, until its pictures are judged again.

## 4. A stock of finished videos

`src/stock.py`. **Ahead = reviews that wait for you and could be approved + approved Reels with a slot (or in their first
hour, before the booking).** A review a check blocks and an approval without a slot count for nothing. While fewer than the target
are ahead a run starts by itself, within the same 3 starts, money and stop; when they are, the daily run rests and Home says
so. Target 3 as installed; 🤖 Work by itself has One a day and 3. "One a day" is exactly as before.

- What is made next is unlike what is ahead (region, theme), and of the sensitive topics at most one stands
  there; your own order goes before both.
- A review does not run out: 90 minutes before it closes it is recorded anew, silently, which puts it to the release's
  checks as they are now; after an install each is recorded anew once. **One that passed and no longer does rings, with
  Make a new version** (it opens the review, where New version is). A video older than 14 days is left to close.
- While a review is recorded anew its checks have no answer for a moment: its last one stands for 30 minutes. A renewal
  waits while the review's page waits for your words, and one that failed is tried again after 30 minutes.
- **Two videos you reject in one day end that day's extra runs**; the daily run goes on.
- No video is made ahead with under 10 GB free. The day's second episode (Reels a day) rests while the stock is on.
- Filling takes 2 to 3 days: at most 3 starts a day. While you approve nothing, no more than the target are made.

## 5. The day in one message

`src/daily_message.py`, sent at the heartbeat (08:00), once a day, silently, in place of the last one: what was made since
the last message (by when each run ended), what waits for you, what is stuck and what the bot does about it, the next post, the topics ready, the money
of yesterday and of the month. Read from the records, no model. A stop of the runs rings by its own message.

## A week on a moved clock

`week.py`: the real daemon wiring, queue, records and limits; the making of a video and every service are stand-ins.

| The week | Videos made, Mon to Sun | Runs started | Cost each day, $ | First ring | Rings | Days without a post from Tuesday on, with a stock | Topics given back by themselves | Decided, booked or posted by the bot |
|---|---|---|---|---|---|---|---|---|
| all in order | 1 1 1 1 1 1 1 | 1 1 1 1 1 1 1 | 1.65 1.65 1.65 1.65 1.65 1.65 1.65 | never | none | - | 0 of 0 | 0 |
| a service is out for 30 hours from Tuesday 06:00 | 1 0 1 1 1 1 1 | 1 3 3 1 1 1 1 | 1.65 3.00 3.65 1.65 1.65 1.65 1.65 | Tue, day 2 | standstill ×2 | - | 2 of 2 | 0 |
| the same, its script kept | 1 0 1 2 1 1 1 | 1 3 3 2 1 1 1 | 1.65 3.00 3.65 3.30 1.65 1.65 1.65 | Tue, day 2 | standstill ×3 | - | 2 of 2 | 0 |
| a bug fails every topic; the next version on Thursday 12:00 | 0 0 0 1 1 1 1 | 3 2 1 2 1 1 1 | 3.00 2.00 1.00 2.65 1.65 1.65 1.65 | Mon, day 1 | standstill ×4, autopilot-stopped ×1 | - | 4 of 4 | 0 |
| a bug fails every topic, each in other words; the next version on Thursday 12:00 | 0 0 0 1 1 1 1 | 3 2 1 2 1 1 1 | 3.00 2.00 1.00 2.65 1.65 1.65 1.65 | Mon, day 1 | standstill ×4, autopilot-stopped ×1 | - | 4 of 4 | 0 |
| a bug fails two topics; the next version on Thursday 12:00 | 1 1 1 1 1 1 1 | 3 3 1 1 1 1 1 | 3.65 3.65 1.65 1.65 1.65 1.65 1.65 | never | none | - | 2 of 2 | 0 |
| no topic is ready until Wednesday 14:00 | 0 0 1 1 1 1 0 | 0 0 1 1 1 1 0 | 0.00 0.00 1.65 1.65 1.65 1.65 0.00 | Mon, day 1 | queue-empty ×4 | - | 0 of 0 | 0 |
| the voice service cannot be reached on Monday 07:00 to 09:00 | 1 1 1 1 1 1 1 | 3 1 1 1 1 1 1 | 3.65 1.65 1.65 1.65 1.65 1.65 1.65 | Mon, day 1 | standstill ×1 | - | 1 of 1 | 0 |
| three topics have too few facts | 0 1 1 1 1 1 1 | 3 1 1 1 1 1 1 | 3.00 1.65 1.65 1.65 1.65 1.65 1.65 | Mon, day 1 | standstill ×1 | - | 0 of 3 | 0 |
| pictures missing after the voice; more arrive on Wednesday 12:00 | 1 1 2 1 1 1 1 | 2 1 2 1 1 1 1 | 2.65 1.65 1.65 1.65 1.65 1.65 1.65 | never | none | - | 1 of 1 | 0 |
| a service is out for 21 days | 0 ×21 | 3 ×2, 1 ×3, 2 ×1, 1 ×3, 3 ×1, 1 ×3, 2 ×2, 1 ×3, 3 ×1, 1 ×2 | 3.00 ×2, 1.00 ×3, 2.00 ×1, 1.00 ×3, 3.00 ×1, 1.00 ×3, 2.00 ×2, 1.00 ×3, 3.00 ×1, 1.00 ×2 | Mon, day 1 | standstill ×21, fail ×3 | - | 2 of 3 | 0 |
| a stock of 3, one run in three fails | 2 2 1 1 1 1 1 | 3 3 1 2 1 2 1 | 4.30 4.30 1.65 2.65 1.65 2.65 1.65 | never | none | 0 | 4 of 4 | 0 |
| a stock of 3, and for 14 days nobody decides | 3 ×1, 0 ×13 | 3 ×1, 0 ×13 | 4.95 ×1, 0.00 ×13 | Tue, day 2 | standstill ×13 | 13 | 0 of 0 | 0 |
| the bot is restarted after every failure | 1 1 1 1 1 1 1 | 3 3 1 1 1 1 1 | 3.65 3.65 1.65 1.65 1.65 1.65 1.65 | never | none | - | 0 of 2 | 0 |
