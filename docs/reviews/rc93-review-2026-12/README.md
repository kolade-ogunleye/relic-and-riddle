# rc93, steps 4 and 5 of the bot remodel: the review in the navigator, and pictures by tapping

Branch `claude/rc93-review`, on `claude/rc92-int` (rc92). This is the builder's own record, not a review.

## Step 4: the review

![The review as it opens, on 640 and 700 points of chat](as-it-opens.jpg)

- **No review lies in the chat by itself.** A new one rings and stands on the pinned card. It opens in one tap from there,
  from Home, from Reviews and from the button on the ring line.
- **An open review is two messages.** Above, the navigator with all the review is made of: title, narration, cover and
  pictures, facts and checks, posts, cost. Below, last in the chat, its video with a few words and every button. So what
  you see when it opens is the video, the verdict and Approve (chosen by the operator on 25 December).
- **Edit text, the reasons for a new version or a rejection, your own words** are pages of the same two messages.
- **After a decision** the card stays on that episode: a dead label stands where Approve stood, Undo is on the card. The
  next review comes only with Next.
- **Leaving** (Home, any page, a typed command, 15 minutes without a tap, a restart) takes the video away.
- **The bot itself never takes away a card whose Undo runs:** only its video goes. When you leave it yourself, the pinned
  card holds the same Undo.
- **If the video cannot be sent**, the card carries the verdict and the buttons, says so, and has no Approve.

![Its pages](sheet-video-last.jpg)

### Numbers: the newest review is 1

`src/review_order.py` numbers the open review, the Reviews list, `/reviews N`, Home and the pinned card. Newest is when the
review first came: opened again or with a corrected caption it keeps its place, a new version is a new review. While an
older one closes before number 1 does, the list, the open card and the pinned card say so ("Closes first: 3 · Aswan · Sat
06:49"), and the reminder opens exactly that one. A button is bound to its run, never to a number; a typed number names
the review it means and opens it with one button.

### Until when it can be decided

`post_schedule.review_closes`, in the audience's zone, from the slots of the settings:

| The review comes | It closes |
|---|---|
| up to four hours before the day's last Reel slot (14:00 ABT today) | half an hour before that slot (17:30 ABT) |
| later | half an hour before the next day's first slot (10:30 ABT) |

Never in less than three hours. It rings once, an hour before. Then it leaves without a card or a ring: one line in What
happened, and it stands under **Older reviews** for seven days, each with "Open again". That shows the same video at once,
runs its checks anew and puts Approve on the same card. Its topic is held for those seven days. The day is the audience's:
a review that comes after 23:00 ABT belongs to the next day. `APPROVAL_TIMEOUT_SECONDS` is gone; a value still set does
nothing. An open review never holds up a daily run: its worker hands the wait over (`review_hand_off_at`).

### States

```
 [closed] --open (pinned card, Home, Reviews, ring, Next)--> [opening: card, then video]
    ^                                                          |                 |
    |                                                          | shown           | the video could not be sent
    |                                                          v                 v
    |        +--Edit text--> [edit] --words--> [checking]   [WAITS] <--send--  [no video: no Approve]
    |        |                 | back            |             |
    |        |                 v                 v             |-- a message must go out --> [asleep:
    |        +<----------------+-----------------+             |      "Show Approve again"] --tap--> [WAITS]
    |                                                          |
    |   blocked / checks missing / copy missing: [WAITS] with the way out in Approve's place, never Approve
    |                                                          |
    |                                   Approve (3 s still, the number of this start, the revision on the button)
    |                                                          |--------------> [approved] --Undo--> [WAITS]
    |                                   Reject / New version   |
    |                                      -> [reason] --reason--> [note?] --> [rejected | new version] --Undo--> [WAITS]
    |                                           | keep / 5 min                  (Undo: rejected only)
    |                                           v
    |                                        [WAITS]
    |                          time over: [Older reviews, 7 days] --Open again--> [WAITS, new time]
    +---- Home, another page, a typed command, 15 min without a tap, /start, the daily re-post ----- any state
```

**One run on the card and below it.** The review is two messages, so an edit can go through on one and be refused on the
other. When they would then name two runs, two texts, or a verdict and an Approve that do not agree, no message decides
anything, the buttons under the video go, and two new messages take their place, at once or at a later round.

**A topic never goes out twice.** A review whose topic was made again since cannot be opened again or approved, and the
booking and the slot look once more (`db.made_again`). A remake of an episode that went out before is no such case.

**Times are those of now.** The slot is worked out when the review is drawn and when it is approved. An approval keeps the
slot it named until it is booked, so a second review shows and takes the next one. When a review closes is one record
(`approvals.expires_at`); an Undo keeps it.

**A new version is looked at first.** If its topic has too few pictures for a video, the card says how many there are and
offers to look for more; the review stays.

A decision needs all of these, as before: the open run, the revision and the question on the button, the bound message,
the files as they were when the video was shown, the release gate, and for Approve the number and the 3 seconds. After an
edit that was cut off, nobody knows which video a message shows: the review is sent as two new messages.

### What is stored

| Where | What |
|---|---|
| setting `v2-review` | the open review: run, its two messages, page, revision, question, note |
| setting `v2-review-closing`, `review-reminded:<run>` | the line that rings before a review closes with its button; that it rang for this delivery |
| `telegram_transport` `review-panel` | each review's record, in the form of rc89 to rc92, so those releases can show it |
| `push-alerts` | the video, with an end 20 minutes ahead that is moved on while it is open: an earlier release, after a step back, deletes it then |
| setting `review-panel-redraw` = `draw` | while a review waits; this release never reads it. After a step back the earlier release sends its own panel at its first round |

### What is deleted

| Gone | Instead |
|---|---|
| The separate review message, its tabs, pages and pager, and all text shortened to fit 1,024 characters | the card |
| The cards of the layouts before the clean chat: the album card and its reply "In full", the video-and-card pair | the same review, also with the clean chat switched off |
| Their buttons, reason cards and "Decision: APPROVED" receipts | an old button says so and opens its review |
| "Review timed out" as a card that needs you, its condition and its count | Older reviews |
| The timeout setting, its 12-hour floor, the reminder half an hour after the review came | one rule, one reminder |

## Step 5: pictures by tapping

![The list, a topic's pictures, the questions and the states](sheet-pictures.jpg)

- **One list.** Topics that need you, soonest first; "Any topic" shows all. It took the place of Pictures, Photo sets and the
  review picker.
- **One page for a topic.** Two pictures side by side, a switch under each. One that is off is dark. Eight to a page.
- **A switch belongs to its picture.** The button carries a digest of the picture's bytes. A search that adds, removes,
  renames or replaces files while you choose never makes it switch another one; if the picture is gone, it says so.
- **Off keeps the file and its place**, so no number moves and a tap brings it back. rc92 leaves it out too, and lists it
  among its dropped pictures.
- **Questions one at a time**, large: people of today who stand out ("Use it" or "Leave it out"), and a doubtful licence,
  which can only be left out. Without an answer a picture with people stays out of an automatic video too, unless a
  picture would else be shown twice, or the others are too few for a video; the page says which. "Use these N pictures"
  switches them off.
- **A switch says what it does.** Its button carries "on" or "off", so a second tap on it changes nothing.
- **How many a video needs** is said in one place, `image_review.required_photos`.
- **"Use these N pictures" is bound to the set as shown.** If it changed, nothing is approved and the page is drawn anew.
- No command to copy. `/photos 31 drop 8 9`, `keep`, `unkeep` and `restore` work with the numbers of the page as you last
  saw it; if they moved since, the page is shown first and nothing changes.
- The numbers are the ones every other message uses ("photo 3, ..."): `credits.set_rows`.

Deleted: the numbered contact sheet with its approve and copy buttons, the page of dropped pictures, the topic menu, two
of the three lists. Every old button opens the page and changes nothing. `/photos N drop` still removes the file, with its
Undo, as before.

## Checks

`versions.py` runs the code of rc89, rc91, rc92 (`5d8f578c`) and this tree, each in its own process, on one database and one
chat: a review that is open, a typed text still checked when the process dies, an approval inside its Undo time and a
booked episode. Then every button left in the chat is tapped, the Undo is used, and each review is approved.

| From | To | Lost or decided by itself | First needs "Open it again" |
|---|---|---|---|
| rc92 | this tree | nothing | no |
| rc91 | this tree | nothing | no |
| rc89 | this tree | nothing | the three reviews that wait or can be undone |
| this tree | rc92 | nothing | no |
| this tree | rc91 | nothing | no |
| this tree | rc89 | nothing | the three reviews that wait or can be undone |

Each of the six ran twice: with a text still being checked, and without.

The row's own tests, on a stand-in that keeps the chat as Telegram does (`tests/telegram_stand_in.py`, with its limits):
`test_ui01e_review_panel` (55), `test_rc93_pictures` (29),
`test_rc93_review_close` (25),
`test_rc93_review_safety` and `test_rc93_undo` (what the independent review found); the rules of rc92 stay in `test_rc92_safe_approval` (77). The code they test is
not in rc92, so they fail there. Older tests that read the old cards read the new pages now; those of deleted code are deleted
with it. The whole suite runs on CI, on Linux and Windows.

## Not proven

- On a phone: how high Telegram draws the video with these words; that opening shows the video and Approve without
  scrolling; the folded lines ("Credits · 9"); the switches under two pictures with real sizes and in dark mode.
- How much the chat moves when the files go up silently and are removed.
- That a dark picture reads as "off" to the operator.
- The bot has not run on Telegram with this code.

## How to draw the screens

`draw.py`, `screens_review.py` and `screens_pictures.py`, on copies of the development database, two runs and four topics.
