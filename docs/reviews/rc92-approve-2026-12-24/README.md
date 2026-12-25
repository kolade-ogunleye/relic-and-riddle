# rc92, step 1 of the bot remodel: safe approval

Branch `claude/rc92-approve`, base `0cc485ad`. Built 2026-12-24. This is the builder's own record, not a review. The
independent review of `078cc4d6` asked for four fixes and four smaller ones; they are in, see "After the review".

## The accident this closes

On 23 December the operator approved one review; the card at once turned into the next one, and that one's **Approve &
post** stood under the finger. Undo stood somewhere else and took 44 to 96 seconds to find.

## The rules

| # | Rule | Where |
|---|---|---|
| 1 | After Approve the card stays on that episode: what was approved (by name), when and where it goes out, and Undo on the same card until 15 minutes before the post. No second message, no other page. | `ReviewPanel._approved_lines`, `_approved_rows`, `_stands` |
| 2 | A label that does nothing stands where Approve stood. The next review opens only when you tap **Next**. | `_approved_rows`, `pager` |
| 3 | Approve counts only 3 seconds after the card last changed or the bot last moved the chat. An Undo, and a reason that rejects or starts a new version, only after 1 second. | `_still`, `_approve`, `_undo_approved`, `TelegramApprovalBot._chat_moved` |
| 4 | Approve carries a number. It changes when the bot starts and when Telegram gave no answer for more than 45 seconds, before any waiting tap is read. An older number: "Not approved yet", and the card is drawn again. | `_heard_from_telegram`, `renumber` |
| 5 | A button this release does not know does nothing, says "That button is old. Nothing was done." and opens its page. It is never handed on as a typed command. | `telegram_ui.BUTTONS`, `telegram_bot.old_button` |
| 6 | Every refusal says what was not done. | `test_every_refusal_says_what_was_not_done` |

Unchanged: one tap approves, with no question; the release gate, the file and copy checks, the approval's signature,
the bookings, the worker's 10-minute wait, and Undo in the notifications. The decision and "this card is approved" are
saved in one transaction, so a refused edit, a crash or a restart cannot leave an approved run offering Approve again.

## The card, before and after (drawn by the code from the test episode; two reviews waiting, notes left out)

Before, rc89, one second after the tap: **the other review**, its Approve where the finger is.

```
🎬 Review 1 of 1
Run #2 · The 144-Foot Whispering Vault of Gol Gumbaz 🏛️
✅ Ready to approve · 6 notes to check
🗓 Slot: Fri 25 Dec 19:00 EST · review closes 05:53 EST
[ Approve & post ]
[ Edit text | Regenerate ]
[ 🎨 Covers | Reject ]
[ Script | Posts ]
[ Checks | Pictures · 2 ]
```

Now, the review, then the same card after the tap, then after its time was booked:

```
[ Approve · Gol Gumbaz ]            [ ✅ Approved ]
[ Edit text | Regenerate ]          [ ↩️ Undo · until 18:30 ]
[ 🎨 Covers | Reject ]              [ 🎨 Covers ]
[ Script | Posts ]                  [ Script | Posts ]
[ Checks | Pictures · 2 ]           [ Checks | Pictures · 2 ]
[ Next ▶ ]                          [ Next: Nazca Lines ▶ ]

🎬 Review · approved
Run #1 · The 144-Foot Whispering Vault of Gol Gumbaz 🏛️
✅ Approved · Gol Gumbaz
Goes out Fri 25 Dec 19:00 EST: Reel on Instagram and Facebook, Short on YouTube, a carousel.
Undo until 18:30 EST.          (once booked: Undo until 18:45 EST, 15 minutes before it)
```

A tap that is held back, on the card and as the tap's answer:

```
☝️ Not approved yet: the screen had just changed when you tapped. Tap Approve again if you meant it.
☝️ Not approved yet: the bot was away between drawing this button and your tap. Tap Approve again if you meant it.
```

Other states of the second row: "⏳ Booking its time" (between the 10 minutes and the booking, normally seconds),
"Undo time is over", and "↩️ Taken back · Gol Gumbaz / Nothing goes out" after an Undo of a booked time. When the voice
licence stops a post, the card says "It will not go out" and names no time; when it cannot know where the post stands,
it says "Posting shows where it stands." The card leaves 5 minutes after its
Undo has ended, and only when no other review waits; before, it left at once.

## What Telegram tells the bot, and what it does not

| Known | Not known |
|---|---|
| The data of the button that was tapped, as the phone had it. That is why Approve carries the review, its version and the number. | When the tap was made. A tap has no time of its own; the bot knows only when it arrived. |
| When Telegram accepted each of the bot's drawings, messages and deletions. | When the phone showed them. On a slow line the card on the screen is younger than the bot thinks. |
| That the bot itself was not listening (a start, more than 45 seconds without an answer). | That the phone was offline. |
| | Scrolling, and whether a finger moved. |

So these limits stay:

- **A tap made in the first 3 seconds that needs more than about 3 seconds to arrive counts as a late one.** It then
  approves the review that stood under the finger, never another one. Undo is on the card.
- **A drawing that reaches the phone late** shortens the 3 seconds on the screen by that delay.
- **Drawings above the review card do not start the wait again.** Telegram's apps keep the message on the screen in
  place. This is an assumption until seen on the phone. Messages under the card, and all deletions, do start it.
- **A run works in a process of its own**, which sends its progress panel under the review and deletes it at the end.
  Its sends and deletions start the wait again (a shared time in the database). Its redraws do not: the panel is redrawn
  every minute at about the same height, and each would hold back honest taps.
- **Approve on a Facebook text or photo card** keeps its own question and its one-use confirmation; the wait and the
  number are only on the review card.
- **The earlier review layouts** (clean chat switched off) keep their own Approve without the wait and the number. They
  are not used on production.

## Old and new buttons, tapped in both versions

`old_buttons.py` taps every button on rc89 (tag `v1.0.0-rc89`, exported, its own process) and here: a stand-in for
Telegram, the real command handler, recorders for whatever starts a run, a post or a deployment, the network closed.
200 taps on each side: the 188 codes rc89 draws or answers, the 3 new ones, and 4 typed commands as buttons; Approve and
the new ones were tapped on the review card and on another message.

| Tapped | On rc89 | Here |
|---|---|---|
| `v2.ok`, `v2.undo`, `v2.off` (new) | "Unknown command", nothing else: no decision, no booking, no run | Approve, Undo, the label |
| `rva`, `approve` (rc89's Approve) | Approves | "That button is old. Nothing was done."; the review opens |
| The other 186 rc89 codes | | The same rows changed and the same command started as on rc89, tap for tap; three say more clearly what was not done |
| `run:` | **Starts a run** | "That button is old. Nothing was done.", the Dashboard |
| `pause:` | **Pauses the schedule** | the same |
| `produce:3` | **Starts a batch** | the same |
| `deploy:` | Runs the command | the same |

**After a rollback:** a database and chat left by this version were opened by rc89. A review that waits gets rc89's own
buttons at its start. An approved card is removed; the approval, its booking and the Undo in the notifications stay.

The list of rc89's codes is frozen in `tests/fixtures/rc89_buttons.txt`. A test fails when the source draws a button that
is not in `telegram_ui.BUTTONS`, and when a new code does not start with `v2.`.

## Tests

`tests/test_rc92_safe_approval.py`: double taps, taps that arrive late, out of order and across a restart, two devices,
an edit Telegram refuses, an edit whose answer is lost, a card that is gone, the booking and its Undo, old buttons. The
file cannot run on the base (it imports the new names), so each rule was taken out of `078cc4d6` in turn. Of its 59 tests:

| Rule taken out | Tests that fail |
|---|---|
| The approved card stays | 17 |
| 3 seconds for Approve | 10 |
| The number (a restart, more than 45 seconds) | 3 |
| 1 second for Undo / for a reason | 1 / 1 |
| A late Reject, Regenerate or Edit text after Approve | 3 |
| A moved chat starts the wait again | 6 |
| Saved as approved before the card is edited | 17 |
| Old buttons do nothing | 16 |
| The booking brings Undo until 15 minutes before | 1 |
| The panel's clock draws the card again | 4 |

## After the review (25 December)

| Finding | Now |
|---|---|
| A number that could not be saved let an Approve from before the restart count | The next poll changes it; the time heard is noted only after the save |
| 30 of the bank's 39 names were cut on the button, 7 to nothing | "Approve · <name>", at most 28 characters; two waiting reviews that would read the same carry "#<run number>" |
| What a run's own process sends did not restart the 3 seconds | Sends and deletions of every process do, through the database; so does a send whose answer was lost |
| "Nothing goes out" stayed when the episode was booked again and posted | Never while a part of it is being posted, posted, unknown or held; a post that stays booked is named |
| An approved card left on another page never left | It leaves from any page |
| While Telegram refused every edit after a restart, each tap was only told to tap again | The answer and an item name **Resend for review**; a Resend replaces a card that cannot be edited |

**How often an honest tap is held back while a run goes on.** Counted from the code, not measured on the live bot. A run
of 50 minutes sends its progress panel once and deletes it once: 6 seconds of 3,000, **0.2 %** of taps. Each alert adds a
send and a deletion, 6 seconds: with four alerts in that run, 1 %. The review's worst case, an alert every minute, is
about 11 %. If the panel's redraws counted (one a minute and one a step), at least 5 % more would be held back for a
message that keeps its height.

## Unproven until tapped on a phone

1. That the label really stands where Approve stood: the bot keeps the number of button rows, but the text above them
   changes its height by a line or two.
2. That nothing on the screen moves when a card above the review is redrawn.
3. How often an honest Approve is held back by the 3 seconds. The aim is fewer than 1 in 10.
4. That Undo is found in less than 15 seconds.
