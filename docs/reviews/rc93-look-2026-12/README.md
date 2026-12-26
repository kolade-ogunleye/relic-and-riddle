# rc93, step F: the look of Home, the pinned card, Queue, Status, Posting and Progress

Branch `claude/rc93-look`, on `claude/rc93-review` @ `c726a79c`. This is the builder's own record, not a review. The plan
with its inventory is `PLAN.md`. All pictures are drawn by the code of this tree on made-up topics, runs and bookings.

## One number

`notifications.need_you` says how many things need you: each open message that asks for something, and each waiting review
one. The pinned card, its bar at the top of the chat and Home show this number. No button carries a second one. A review
that comes or leaves reaches the card within three seconds (it was up to twenty).

![The pinned card](pinned.jpg)

- **Dismissed stays dismissed, and nothing is silent for good.** The same words about the same run, topic or post are not
  told again while they go on being said, for a week at most. What was not said for a day has happened again. Another matter
  is news whatever its words (each crash, each lost tap), and so is what follows a new try of yours: a tap or a typed command
  that tries a post, Short, review or start again ends the old Dismiss. A kind that names nothing can ring anew after six hours.
- **Parked stays parked** while its matter is the same, also when a new version has other words for it. It comes back when it
  grows, asks something else, or has a deadline.
- **A question only you can answer** (did it go out?) has no Dismiss: it would come back by itself and ring twice for one
  event. Later is there. An old Dismiss of rc92 does nothing and says so.
- **One failure, one message:** a run whose checks stopped it is not told again as a run that can be made again.
- **What is over leaves by itself:** booked after 2 hours, went out after 6, a version that runs after 6 (it ends "is being
  installed" at once), work done after 12, the rest after 24. A running Undo keeps its message.
- **Only a service that matters rings:** the one that writes the scripts, or the last one left. Clips without credit, and a
  fallback behind which another stands, are one quiet line on Status. What the settings do not use is not said at all.
- **The late backup** is one quiet line on Status and a line in What happened. It rings nowhere.
- "Info" is called **Can wait**. "Still true, checked at ..." is gone: it was no news, and it edited the card all day.

## Home

![Home](home.jpg)

![Home on a whole phone, 390 x 844](phone.jpg)

First what needs you, then the next post by name and time (yours alone; Posting gives the audience's), then today's video, the
queue and the next video. In the normal case it fits a phone without scrolling: 390 x 844, text of 17, under the pinned bar.
The blue button is the next useful one. Figures, money and the version stand under Status, Reviews, History and Music too.

- **Pictures that wait for your look** have their button, here and on Queue.
- **A start needs a page that stood still.** A tap that starts a run or posts counts only 1.5 seconds after its message was
  last drawn, on every page and on the pinned card (`telegram_ui.STARTS`). A tap too early says "Tap again" and starts
  nothing: it is the second half of a double tap. Approve keeps its own three seconds. Make also stands under the pages'
  buttons.
- **Make names its topic in whole words** that name the thing ("Make Earthquake Detector", "Make Unicorn Throne now"), without
  "now" where the name needs the room. Checked on all 103 titles of the next topic bank: none is cut, none is there twice.
- **"Nothing needs you" never stands over pictures that wait for your look:** then it says "Nothing urgent. 1 set waits".
- **The queue in one line:** how many are ready, what the others wait for, and those on hold apart. What the night does stands
  on Queue, counted by the night's own rules and without the topics on hold, which it never sees. The test bot has no night, and
  says so.
- **"No Reel yet for"** counts your days. A Reel past its time is said as late, and is still booked.
- **Next video** names what the next run really makes: the first topic in the run's own order whose pictures are ready, never
  one that waits for a photo. A topic you moved to the front that still waits is named as what is looked at first.
- **Home follows its facts.** It is compared with what is shown: at once when a review, a message, a step or the pause
  changed, and every minute for the rest. A page you opened is left alone.
- While Wikipedia asks us to wait, the next video is one that needs no research.
- "Make" becomes "Try" for a topic whose facts are not proven yet.

## Queue

![Queue](queue.jpg)

One line and one number for each topic, the buttons in the order of the numbers. The number opens the topic: its pictures,
move it to the front, take it out (with "Put it back"), make it. Topics set aside have their own page; a number opens the
topic there too, and "Put it back" is on its page. A Bump or Drop button of rc92 opens the topic's page and changes nothing.

## Status, All figures, Storage

![Status](status.jpg)

What is wrong stands first. "All in order" is never said while all is paused or today has no video. **All figures** is the
long page Status was. **Storage** shows the free space and, from at least five days of this computer's own readings, how
long it lasts until new videos stop. It deletes nothing. The disk rings once below 10 GB or 14 days, and once more when
videos stop.

## Posting

![Posting](posting.jpg)

What needs you, what goes out next, what follows, what went out lately. Each episode has one number, the same in every list
and in `/posts 3`. Display only: a test compares the bookings before and after. The episode's page keeps its actions and
says only what is missing; "Change time", "Change carousel time" and "Preview carousel" stand there.

## Progress

![Progress](progress.jpg)

What is made, step and time left, five lines, your words. How a run runs is said only where the card's first line does not
say it.

## Where this differs from the drawings, and why

| Drawing | Built | Why |
|---|---|---|
| Pinned card: ◀ 1 of 3 ▶ | numbers of the other messages | one tap instead of up to nine, and "1 of 3" is the second number the operator complained about |
| Posting: a button with each name | numbers; names only for what needs you | twelve booked episodes took two screens |
| Posting: Move later and Cancel on the first page | on the episode's page | "Change time" of `claude/rc93-owntime` takes that place there |
| Storage: Free 2.0 GB | no button | the plan of 24 December keeps the clean-up for later |
| Home: Make on top | under the pages' buttons | see Home: a double tap started a run |
| Cancel it? "The work is lost", Yes on top | "Keep it running" on top, then "Yes, cancel this run" | the work is kept; a double tap on Cancel would have cancelled |

## An upgrade and a step back

`releases.py`: one release draws every page on a database and dies, the other starts on it and every button is tapped.

| Drawn by | Tapped in | Buttons | Changed something | Failed | Rang at the start |
|---|---|---|---|---|---|
| rc92 | this tree | 36 | Pause, as it says | 0 | 0 |
| this tree | rc92 | 51 | Pause | 0 | 0 |
| this tree | this tree | 51 | Pause, Move to the front, Take it out | 0 | 0 |

A message dismissed in rc92 stays dismissed; rc92's "A backup is late" leaves the card for What happened. In rc92 the new
buttons (`v2.`) are unknown: they do nothing and open its dashboard.

## Not proven

- On a phone: how high the pages stand.
- How long the disk lasts: known after five days of readings.
- The bot has not run on Telegram with this code.

## How to draw the pages

    python docs/reviews/rc93-look-2026-12/screens_look.py <root of the code> <out folder>
