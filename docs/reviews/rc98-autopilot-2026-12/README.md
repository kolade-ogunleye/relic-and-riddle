# Work by itself (rc98)

Changes 1, 2 and 5 of plan A (stock and recovery); its set check (3) and stock (4) follow. One switch, 📊 Status → 🤖 Work by itself, on as installed.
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
| Too few facts | after a week, twice | next topic (as before) |
| A check refused the script, or anything unknown | once the next day; the same failure again: once after each of the next 2 releases | next topic at once |
| Crash, deadline | once the next day, then after a release | next topic; 2 crashes in a row stop the starts |
| Rejected or cancelled by you | never | nothing more that day |

- At most 3 starts a day (`AUTOPILOT_STARTS_PER_DAY`), the daily run among them, and none once $8 (`AUTOPILOT_DAY_USD`)
  would not hold another episode. The month's caps and the voice plan are asked as for a second episode.
- The same failure on 3 topics, with no finished video between, stops every start, the daily run too. It rings once; a
  new version or ▶️ Start again ends it.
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
- A topic whose run failed although it had enough pictures gets another search once a day; it comes back when its set
  has changed.
- What the day has had is written before each step: a restart repeats nothing.

## 5. The day in one message

`src/daily_message.py`, sent at the heartbeat (08:00), once a day, silently, in place of the last one: what was made since
yesterday, what waits for you, what is stuck and what the bot does about it, the next post, the topics ready, the money
of yesterday and of the month. Read from the records, no model. A stop of the runs rings by its own message.

It does not say how many days are covered yet: that comes with the stock of finished packages (change 4).

## A week on a moved clock

`week.py`: the real daemon wiring, queue, records and limits; the making of a video and every service are stand-ins.

| The week | Videos made, Mon to Sun | Runs started | Rang | Topics given back by themselves | Decided, booked or posted |
|---|---|---|---|---|---|
| all in order | 1 1 1 1 1 1 1 | 1 1 1 1 1 1 1 | nothing | 0 of 0 | 0 |
| a service is out for 30 hours from Tuesday 06:00 | 1 0 1 1 1 1 1 | 1 3 3 1 1 1 1 | nothing | 2 of 2 | 0 |
| the same, its script kept | 1 0 1 2 1 1 1 | 1 3 3 2 1 1 1 | nothing | 2 of 2 | 0 |
| a bug fails every topic; the next version on Thursday 12:00 | 0 0 0 1 1 1 1 | 3 0 0 1 1 1 1 | autopilot-stopped | 3 of 3 | 0 |
| a bug fails two topics; the next version on Thursday 12:00 | 1 1 1 1 1 1 1 | 3 3 1 1 1 1 1 | nothing | 2 of 2 | 0 |
| no topic is ready until Wednesday 14:00 | 0 0 1 1 1 1 0 | 0 0 1 1 1 1 0 | queue-empty, queue-empty, queue-empty, queue-empty | 0 of 0 | 0 |
| the bot is restarted after every failure | 1 1 1 1 1 1 1 | 3 3 1 1 1 1 1 | nothing | 0 of 2 | 0 |
