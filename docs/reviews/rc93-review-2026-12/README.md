# rc93, steps 4 and 5 of the bot remodel: the review in the navigator, and pictures by tapping

Branch `claude/rc93-review`, base `c1f7accc` (rc92). This is the builder's own record, not a review.

## The plan

### What the operator sees

- **No review lies in the chat by itself.** A new one rings and stands on the pinned card. It opens from there, from
  Home, from Reviews and from the button on the ring line.
- **An open review is two messages:** its video, then the navigator as one card. In this order: LIVE or TEST, title,
  verdict, the narration, cover and pictures, facts and checks, posts, cost, **the verdict once more**, the buttons.
  Nothing is cut and nothing is on another page. On the phone the card opens at its bottom, so what you read first is
  the verdict above Approve.
- **Edit text, the reasons for a new version or a rejection, your own words** are pages of the same card. The video
  stays above them.
- **After a decision** the card stays on that episode: a dead label stands where Approve stood, Undo is on the card.
  The next review comes only with Next.
- **Leaving** (Home, any other page, a typed command, 15 minutes without a tap, a restart) takes the video away. Opening
  it again shows it where it stands.
- **The bot itself never takes away a card whose Undo still runs:** after 15 minutes, a restart or the daily re-post only
  its video goes. When you leave it yourself, the pinned card holds the same Undo.

### States of the review card

```
 [closed] --open (pinned card, Home, Reviews, ring, Next)--> [opening: video, then card]
    ^                                                          |                 |
    |                                                          | shown           | the video could not be sent
    |                                                          v                 v
    |        +--Edit text--> [edit] --words--> [checking]   [WAITS] <--send--  [no video: no Approve]
    |        |                 | Cancel          |             |
    |        |                 v                 v             |-- 5 min, a message must go out --> [asleep:
    |        +<----------------+-----------------+             |      "Show Approve again"] --tap--> [WAITS]
    |                                                          |
    |   blocked / checks missing / copy missing: [WAITS] with the way out in Approve's place, never Approve
    |                                                          |
    |                                   Approve (3 s still, the number of this start, the revision on the button)
    |                                                          |--------------> [approved] --Undo--> [WAITS]
    |                                   Reject / New version   |
    |                                      -> [reason] --reason--> [note?] --> [rejected | new version] --Undo--> [WAITS]
    |                                           | keep / 5 min                  (Undo: rejected only, as today)
    |                                           v
    |                                        [WAITS]
    |                          time over: [late] --Open it again--> [WAITS, new window]
    +---- Home, another page, a typed command, 15 min without a tap, /start, the daily re-post ----- any state
```

A decision needs all of these, as before: the open run, the revision and the question on the button, the bound message,
the files as they were when the video was shown, the release gate, and for Approve the number and the 3 seconds.

### What is stored

| Where | What |
|---|---|
| setting `v2-review` | the open review: run, message of the card, message of the video, page, revision, prompt, note |
| `telegram_transport` `review-panel` | each review's record, in the form of rc89 to rc92, so those releases can show it |
| `push-alerts` | the video, with an end 20 minutes ahead that is moved on while it is open: an earlier release, after a step back, deletes it then |
| setting `review-panel-redraw` = `draw` | while a review waits; this release never reads it. After a step back the earlier release sends its own panel at its first round |

An upgrade takes the panel of rc89, rc91 or rc92 out of the chat at the first start; its reviews wait as before, and a
note that was typed stays.

### What is deleted, in the same commits

| Gone | Instead |
|---|---|
| The separate review message, its tabs, their pages, the pager and all text that was shortened to fit 1,024 characters | one card |
| The review cards of the layouts before the clean chat: the album card and its reply "In full", the video-and-card pair | the same card, also with the clean chat switched off |
| Their buttons, reason cards and "Decision: APPROVED" receipts | an old button says "That button is old. Nothing was done." and opens its review |
| The review's place in the daily re-post of the cards | nothing: a review is closed or stands in the navigator |
| Step 5: "Copy drop command", "Copy keep command", two of the three picture lists, the numbered contact sheet with its number buttons, the dropped photos' page | one list, and one page for each topic |

### Conditions set when the plan was accepted (25 December)

1. Leaving by any way, a restart included, takes the video, and never a card whose Undo still runs.
2. The silent upload waits as said under Risks, 2.
3. Nothing that rings today rings later or not at all, and from the ring line to the open review is one tap.
4. The step back is the previous release. It is tested with the code of rc89, rc91 and rc92 itself: an open review, a typed
   edit half done, an approval inside its Undo time and a booked episode.

### Risks

1. The navigator is one message that many parts of the bot draw. Every draw on it goes through one place, which closes
   the review; tests go through each way of leaving.
2. The video is uploaded once, silently, and removed, so that opening is quick. That moves the chat once for each new
   review: never within 2 minutes of a tap or a word of yours, never while an Approve is on the screen. If it fails, the
   review still opens and says so.
3. Many tests describe the old cards. They are changed or removed with them, each named in its commit.
4. Seen on a phone only for the drawn test cards, not for the bot.
