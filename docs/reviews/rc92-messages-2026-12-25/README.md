# rc92, steps 2 and 3 of the bot remodel: messages, and replies where you type

Branch `claude/rc92-messages`, on top of step 1. Built 2026-12-25. This is the builder's own record, not a review.

## Step 2: clear and fewer messages

| Rule | Where | Proof |
|---|---|---|
| Every card starts with LIVE or TEST, from the token the bot uses. A bot of neither identity claims none (it is refused at its start) | `bot_identity`, put on where a card leaves for Telegram (`_with_first_line`); the pinned card and the ringing line carry the short form | every kind of send and edit, both bots, the worker's own progress card |
| How loud a message is stands in one table, read when the message is written | `src/message_table.py`, `notifications.post` | a test reads the source: a message whose key is not in the table fails; so does a row nobody sends, and a message sent past the cards listed there |
| One matter, one message; it rings again only when what you must do has changed | the `matter` of an item | same fault 7 hours later: silent; another alert, another day without a video: rings |
| Silent messages stand in What happened for 90 days | `_noted`, `notices_screen` | every line is reached, 10 a page, and opens whole |
| Today's video on Home and Status, with the reason when there is none | `src/today.py` | made, waits, being made, stopped, cancelled, not started, paused, not due yet |
| What is wrong stands first on Status; never "All in order" while paused or without a video | `control.wrong_lines`, `today.not_in_order` | Status, Home and the pinned card |
| The bot was off when the video was due, or stopped while it was being prepared: "No video today" rings. Nothing missed: "Back online" only waits | `today.missed_start`, `layout_repost.back` | off over it, lost 5 s to 70 min after the start, refused, paused, another video of that day |
| The daily run that ends before it has a record: "No video today" rings with the reason | `say_run_not_begun` | failed, refused, the process could not start, the topic before it set aside |
| Another run still going when the daily run is due: it waits, and starts when that one ends. Too late for its slot: rings | `start_waiting_daily`, `today.start_until` | started, once; the other made the day's video; a new version did not; over a restart |
| The queue running empty rings, and once more when none is ready | `notice_conditions._queue` | 2, 1, none: two rings |
| An agent marks its session with `/activity agent on`; it ends by itself after 60 minutes | `control.agent_session` | its taps are written as "agent" |

No new setting in `.env`. No new button code: What happened uses its own code with a page or line number, which an earlier
release answers with the first page.

### Where the approved table did not fit the code

| Row | What the code does | Built |
|---|---|---|
| "Waits for Wikipedia: goes on by itself" | It does not: a new version waits for your tap, and the day has no video | Both ring |
| "Rejected: the card shows it" | Undo stands only on that message | Waits on the pinned card |
| "Too few facts" rings | Mostly the next topic starts at once | Rings only when none starts |
| "Facts not found at night", "updates not installed": only in What happened | They rang until now | Wait on the pinned card |
| "The topic you named has too few pictures" | It is found out minutes later, by another process | Step 3: on the page where you asked, and on the pinned card |
| (missing) | The credits page that is not up, since rc91 | Added; unchanged |

### No fault is heard of later

`fault_paths.py` tells every fault with the release's own senders: at once, 7 hours later, and the next day. In a process
of its own for each release. "Card": it stands on the pinned card.

| Fault | Before (at once / +7 h / next day) | Now | Heard later? |
|---|---|---|---|
| a check stops every run (a tool, a key, the voice) | rings / rings / rings | rings / card / rings | no: rung once, stands on the card |
| no topic is ready when the run is due | rings / rings / rings | rings / card / rings | no: rung once, stands on the card |
| every topic waits for a timed-out review | rings / rings / rings | rings / card / rings | no: rung once, stands on the card |
| another run was still going | rings / rings / rings | card / card / card | by the approved rule: pinned card: the daily run starts when that one ends; too late for it rings |
| another run went on until it was too late for today's video | rings / rings / rings | rings / card / rings | no: rung once, stands on the card |
| the daily run ended before it had a record | nothing / nothing / nothing | rings / card / rings | no |
| a run you asked for ended before it had a record | nothing / nothing / nothing | rings / card / card | no |
| power lost just after the daily run's start | rings / card / card | rings / card / card | no |
| Wikipedia asked us to wait, no video | rings / rings / rings | rings / card / rings | no: rung once, stands on the card |
| a new version waits for Wikipedia | rings / rings / rings | rings / card / card | no: rung once, stands on the card |
| the bot was off when the video was due | rings / card / card | rings / card / card | no |
| the bot was off, nothing was missed | rings / card / card | card / card / card | by the approved rule: pinned card; what was missed has its own ring |
| a run failed | rings / card / card | rings / card / card | no |
| a run failed after its video was made | rings / card / card | rings / card / card | no |
| a new version did not start | rings / card / card | rings / card / card | no |
| a run passed its time | rings / card / card | rings / card / card | no |
| the process of a run crashed | rings / rings / rings | rings / rings / rings | no |
| a run was cut off by a restart | rings / rings / rings | rings / card / card | no: rung once, stands on the card |
| the checks stopped a video | rings / rings / rings | rings / card / card | no: rung once, stands on the card |
| a real run has no licensed voice | rings / rings / rings | rings / card / card | no: rung once, stands on the card |
| a re-render could not start | rings / rings / rings | rings / card / card | no: rung once, stands on the card |
| a batch stopped after two equal failures | rings / rings / rings | card / card / card | by the approved rule: pinned card; each failed episode has rung |
| a batch stopped, no episode of it had a record; a new batch each time | rings / rings / rings | rings / rings / rings | no |
| an episode of a batch failed before it began | card / card / card | rings / card / card | no |
| the topic you asked for has too few pictures | rings / rings / rings | card / card / card | by the approved rule: answered on the page where you asked (step 3), and pinned card |
| few topics are ready | rings / card / card | rings / card / card | no |
| two topics are ready, seven hours later none | rings / card / card | rings / rings / card | no |
| the next topics need pictures | rings / rings / rings | rings / card / card | no: rung once, stands on the card |
| the facts of a topic were not found at night | rings / rings / rings | card / card / card | by the approved rule: pinned card; its run looks again and rings if it stops |
| a service is shut or at its limit | rings / card / card | rings / card / card | no |
| the voice licence is not checked | rings / rings / rings | rings / card / card | no: rung once, stands on the card |
| the voice is not the approved one | rings / rings / rings | rings / card / card | no: rung once, stands on the card |
| the Facebook sign-in ends in 14 days | rings / card / card | rings / card / card | no |
| a writing model is retired | rings / card / card | rings / card / card | no |
| a platform name in the settings is wrong | rings / rings / rings | rings / card / card | no: rung once, stands on the card |
| a backup is late | rings / card / rings | rings / card / card | no: rung once, stands on the card |
| the disk is nearly full | rings / card / card | rings / card / card | no |
| a Meta rule asks you to act | card / card / card | rings / card / card | no |
| a program part has a security flaw | card / card / card | card / card / card | no |
| updates were not installed | rings / rings / rings | card / card / card | by the approved rule: pinned card (test bot only: production cannot install them) |
| the search for fixes stopped | card / card / card | card / card / card | no |
| a version changed files this computer keeps | rings / rings / rings | record / record / record | by the approved rule: What happened; it is for the repairer |
| a tap that does something was lost | rings / card / card | rings / card / card | no |
| a tap that only opened a page was lost | rings / card / card | record / nothing / nothing | by the approved rule: What happened; nothing was changed by it |
| posting met an error | rings / card / card | rings / card / card | no |
| a post is held | rings / rings / rings | rings / rings / rings | no |
| a post missed its time | rings / rings / rings | rings / rings / rings | no |
| a post failed | rings / rings / rings | rings / rings / rings | no |
| a carousel is held | rings / rings / rings | rings / rings / rings | no |
| a Reel failed on a platform | rings / rings / rings | rings / card / card | no: rung once, stands on the card |
| nobody knows whether it was posted | rings / rings / rings | rings / rings / rings | no |
| a YouTube Short failed | rings / rings / rings | rings / rings / rings | no |
| a voice without a licence was blocked | rings / rings / rings | rings / rings / rings | no |
| TikTok was not booked | rings / rings / rings | rings / rings / rings | no |
| the check for repeats was skipped | rings / rings / rings | rings / rings / rings | no |
| the credits page is not up | rings / rings / rings | rings / rings / rings | no |
| a review could not be sent | rings / rings / rings | rings / rings / rings | no |
| approved although it was blocked | rings / rings / rings | rings / rings / rings | no |
| no more new versions | rings / rings / rings | rings / rings / rings | no |

59 fault paths; heard later without an approval: 0.

### How many rings remain

`rings.py` reads a file of counts (kinds only, no texts) and looks each kind up in the table. The counts of the live bot
are not kept here; the result is in the hand-back. It is a range, because the counts do not say what three kinds were.

### Upgrade and step back

`versions.py`: a database left by rc89 and by rc91 opened by this release, and the reverse. Nothing rings by the change
alone, no message is lost, every page opens, and no button starts anything. What an earlier release left ringing takes
its new place at the first start.

### The pages, before and after (made-up records)

`drawn.py`. Before, rc91:

```
--- The pinned card after the bot was off over the daily run, with a review waiting
🎬 Nazca Lines · review · run 1 · closes Fri 10:20

🔔 3 need you

Closes at Fri 25 Dec 10:20 ABT (11:20 EST audience).
10:20

Also waiting
2. 🖼 Photo sets not ready
3. 🟢 Back online
[ 🎬 Reviews ]
[ 2 | 3 ]

--- What the lock screen shows
🔔 3 need you · newest: Photo sets not…

--- Home
🏛️ Relic & Riddle · PRODUCTION · 📡 LIVE posting

Production
▶️ Schedule active · next run Fri 25 Dec 09:00 ABT
📋 Queue: 3 topics · 1 with photos ready
➡️ Next up: 1. The Gol Gumbaz: A Whispering Vault
🖼 No topic has its photos ready to render
🗓 Posting: next free Reel slot Fri 25 Dec 18:00 ABT (19:00 EST audience) · nothing waiting to post

This month
💳 billed AI light $0.00/$0.00, heavy $0.00/$0.00 · AI motion $0.00/$0.00 · AI images $0.00 (same $0.00 media cap)

Last 7 days
🩺 1 run(s) · 1 reached review · 0 failed · card checks: no runs ended
💓 Last heartbeat Fri 03:23 ABT
[ 🎬 Reviews (1) ]
[ 📋 Queue | 🗓 Posting ]
[ 🖼 Pictures | 🎵 Music ]
[ 📊 Status | ❓ Help ]
[ ⏸ Pause ]

--- Status
📊 Status

▶️ Schedule active

Production
• Next run: Fri 25 Dec 09:00 ABT
• Next topic: 1. The Gol Gumbaz: A Whispering Vault
• Waiting for your review: 1
   ◦ "Nazca Lines" (X) · 23 Dec 10:20 ABT

Recent runs
🎬 Waiting for you · "Nazca Lines" (X) · 23 Dec 10:20 ABT

Topics · 3 queued · 0 published · 3 total

…
[ 📈 Audience | 🔗 Accounts ]
[ 🗒️ Notices | 🛡 Activity ]
[ 🧭 Improvements | 📰 Digest ]
[ 🧰 Jobs ]
[ 🏠 Dashboard ]

--- What happened (Notices before)
🗒️ Notices

The last 90 days, newest first: what the pinned panel showed, dismissed items included.

🎙 Fallback voice unavailable
Thu 24 Dec 10:20 ABT · in the panel

⏸ Scheduled run skipped
Thu 24 Dec 10:20 ABT · in the panel

🖼 Photo sets not ready
Thu 24 Dec 10:20 ABT · in the panel

🎬 Review waiting · Nazca Lines
Thu 24 Dec 10:20 ABT · in the panel

🟢 Back online
Thu 24 Dec 10:20 ABT · in the panel
[ ← Status | 🏠 Dashboard ]

--- The pinned card when nothing needs you
🔔 Nothing needs you

ℹ️ 1 info
[ ℹ️ Info (1) ]
```

Now:

```
--- The pinned card after the bot was off over the daily run, with a review waiting
🔴 LIVE · 3 need you

🎬 Nazca Lines · review · run 1 · closes Fri 10:20

Decide by Fri 25 Dec 10:20 ABT (11:20 EST audience).
10:20

Also waiting
2. 📋 The queue is running empty
3. ⛔ No video today

ℹ️ 1 info
[ 🎬 Reviews ]
[ 2 | 3 ]
[ ℹ️ Info (1) ]

--- What the lock screen shows
🔴 LIVE · 🔔 The queue is running empty, and 2 more

--- Home
🔴 LIVE BOT · posts for real

🏛️ Relic & Riddle

⛔ No video today. The bot was off from 08:50 ABT to 10:20 ABT.

Production
▶️ Schedule active · next run Fri 25 Dec 09:00 ABT
📋 Queue: 0 ready · 3 waiting
➡️ Next up: 1. The Gol Gumbaz: A Whispering Vault
🖼 No topic has its photos ready to render
🗓 Posting: next free Reel slot Fri 25 Dec 18:00 ABT (19:00 EST audience) · nothing waiting to post

This month
💳 billed AI light $0.00/$0.00, heavy $0.00/$0.00 · AI motion $0.00/$0.00 · AI images $0.00 (same $0.00 media cap)

Last 7 days
🩺 1 run(s) · 1 reached review · 0 failed · card checks: no runs ended
💓 Last heartbeat Fri 08:18 ABT
[ 🎬 Reviews (1) ]
[ 📋 Queue | 🗓 Posting ]
[ 🖼 Pictures | 🎵 Music ]
[ 📊 Status ]
[ ⏸ Pause | ❓ Help ]

--- Status
🔴 LIVE BOT · posts for real

📊 Status

1 thing needs a look
⛔ No video today. The bot was off from 08:50 ABT to 10:20 ABT.

▶️ Schedule active

Production
• Next run: Fri 25 Dec 09:00 ABT
• Next topic: 1. The Gol Gumbaz: A Whispering Vault
• Waiting for your review: 1
   ◦ "Nazca Lines" (X) · 23 Dec 10:20 ABT

Recent runs
🎬 Waiting for you · "Nazca Lines" (X) · 23 Dec 10:20 ABT
…
[ 📈 Audience | 🔗 Accounts ]
[ 🗒️ What happened | 🛡 Activity ]
[ 🧭 Improvements | 📰 Digest ]
[ 🧰 Jobs ]
[ 🏠 Dashboard ]

--- What happened (Notices before)
🔴 LIVE BOT · posts for real

🗒️ What happened

Kept for 90 days, newest first

Thu 24 Dec
1. 10:20 ABT 🎙 Fallback voice unavailable
2. 10:20 ABT ⏸ Scheduled run skipped
3. 10:20 ABT 📋 The queue is running empty
4. 10:20 ABT 🎬 Review ready · Nazca Lines
5. 10:20 ABT 🟢 Back online
6. 10:20 ABT ⛔ No video today
[ 1 | 2 | 3 | 4 | 5 ]
[ 6 ]
[ ← Status | 🏠 Dashboard ]

--- The pinned card when nothing needs you
🔴 LIVE · nothing needs you

⛔ No video today. The bot was off from 08:50 ABT to 10:20 ABT.

Can wait
✅ Posted: Gol Gumbaz
[ ℹ️ Info (1) ]
```

## Step 3: replies where you type

| Rule | Where | Proof |
|---|---|---|
| The answer to a typed word, a refusal too, stands under it. When a review, a progress card or a text of yours stands below the navigator, the navigator is sent again as the last message and its old copy goes | `come_down`, `answer_typed` | done, unknown, refused, not understood: one answer, below what was typed, none elsewhere |
| A command is a command, also while a page waits for words. Its page says that nothing was sent to the one that waits, and so does that one | `_passed_by`, `ReviewPanel.passed_by` | the review's text prompt, a bare /ask |
| Nothing typed is lost: what the bot cannot use, a refused command, an edit that did not pass, a report that was not saved, and what you sent while it was off stay in the chat until `/clear` | `keep_words`, `_settling_words` | each of them, and the sweep of old messages leaves them |
| A Render that is refused minutes later, by the run's own process, is answered on the page where you asked, unless you have opened another; it stands on the pinned card either way | `answer_asked` | both cases |

```
Typed: /photos 999                          Typed: /queue, while the review waits for your text
🧪 TEST BOT · runs aren't posted            🧪 TEST BOT · runs aren't posted

🤔 Unknown topic number                     ✋ The review was waiting for your words. Nothing was sent to it.
Nothing was done.                           It still waits.

                                            📋 Queue · 19 queued …
```

**A cost:** while a review is open, each typed command sends one message and deletes one. That starts Approve's three
seconds again, as any message under the review does. A tap moves nothing.

**The first line's room:** Telegram allows 1,024 characters under a video. The line takes 34 of them, so a page of the
review holds about 20 characters fewer than before; what does not fit goes to the next page, as before.

## After the independent review

| Point | Fixed |
|---|---|
| B1, M3 | A lost start is any start time without a run or a recorded refusal, from two hours before the bot went off (the checks, the pictures and a wait for Commons come before the run's record). Looked for first at every start, also after a short one. Not when that day already has a video |
| B2 | Merged with `claude/rc92-gate`; its message rings again when none is ready |
| B3 | A run without a record is listed and rings |
| B4 | Nine tests read the earlier chat; the code was right each time. Reasons in the commit |
| B5 | The daily run waits for its turn. The latest start is the slot it was for less a run of full length, and never into the next day |
| M1 | A stop is written over the last failure; a new batch answers the last one's message |
| M2 | A refusal that is an answer like any other is read by the handler's own word, its sign, or its first lines. When in doubt the command stays |
| B6 (phone test) | A deleted ring leaves nothing on the lock screen, so the ring line stays until its matters are opened, decided, put away or solved, or a newer ring replaces it. One stands at a time and names the newest and how many others still wait. It is on record, so a restart still takes it away; before Telegram's 48 hours are over it is sent again without a sound, and one that can no longer be deleted becomes "✅ Opened or done". `PUSH_ALERT_SECONDS` is gone |
| Second round | A daily run that waited is lost by the time it really started, not by its timetable. Only this day's wait still comes; one of another day rings with its own day, also beside today's. A Pause keeps the wait. The waiting line goes whenever the wait ends. A reminder's ring line stands although the review was opened before; a line that Telegram did not delete at once is tried again each minute; `/clear` leaves the line of an open matter |
| L1 to L4 | The caption without the bot's lines; a changed message is answered; "runs aren't posted"; a long plain text goes in two |

The rings of the forecast do not hold the two new ones (a run without a record, the queue at none): the live bot's
counts do not name them. Each is a day that ended in silence before.

**A cost of B6:** the line goes when the review is opened, and that moves the chat under it, so Approve waits its three
seconds from then, as after any message under the review.

## Unproven until seen on a phone

1. That the first line reads well above every page, and that a ring shows LIVE or TEST on the lock screen.
2. How the chat moves when the navigator comes down below an open review.
3. The forecast of the rings: the counts of the live bot 16 days after this release settle it.
4. The earlier review layouts (clean chat switched off) carry the first line on the video, not on the rich card under it.
