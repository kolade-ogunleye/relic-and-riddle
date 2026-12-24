# rc90-shorts: the YouTube Short, private first

Base 5618fc53 (the rc89 candidate). Switch: `SHORTS_PRIVATE_FIRST`, default `false`.

## Root cause

A Short was uploaded when its Reel posted (11:00 or 18:00 ABT). YouTube limits how many videos all of Upload-Post's
customers upload together each day. That limit resets at midnight Pacific Time and is used up during the day, so the
upload was refused: 22 Dec 17:05Z and 20:46Z, 24 Dec 00:05Z. The one try soon after a reset (23 Dec 08:13Z) worked.
rc88 and rc89 report the refusal; they do not prevent it.

## What changed

The approved Short is uploaded as a **private** video soon after the reset. That same video is made public with one
short call once its Reel has posted. `youtube_publish_at` is not used: YouTube would publish by itself after a crash, a
pause or a held Reel. Without a call from us, a private video stays private.

| File | What |
|---|---|
| `src/short_upload.py` (new) | the window, the table `short_uploads`, the upload, the release, the first comment, the words on screens |
| `src/publisher.py` | `short_request` builds the upload's fields (split out of `publish_short`, unchanged when off); a refusal keeps the answer it came from |
| `main.py` | two jobs, each every minute on its own (upload, release); the slot's part; notices; `_require_release(recheck=False)` |
| `src/posting_view.py`, `src/telegram_bot.py` | where the Short stands, spare private copies, the receipt's "later" row, the review card's line |
| `scripts/release_gate.py` | a Short being uploaded is busy |
| `src/config.py`, `.env.example`, `docs/deployment.md`, `PROJECT.md` | the switch and how to use it |
| `tests/test_daemon_wiring.py` | a race in the test (below) |

Both `main.py daemon` (production) and `main.py bot` (development) run the two jobs, only while the switch is on or a
copy is still being made public.

## The rulings

1. **Private uploads repeat by themselves**, once per daily limit. The 19 Dec 2026 rule is untouched: a run with any
   `youtube-shorts` record is never touched by this path
   (`test_a_run_with_a_public_flow_record_is_never_touched`; `tests/test_short_repost_2026_12_19.py` is unchanged).
2. **Off is rc89.** One probe ran on this tree and on a checkout of 5618fc53, with sockets blocked: 96 Shorts (4
   outcomes x 3 privacy settings x captions x AI label x first comment). It compared the whole request (address, headers,
   fields in order, file hashes, timeout), the result, the publication rows, Posting's page before and after, the
   Short's words for 5 booking states, and the review card's list. The clock times were masked. Both files are byte for
   byte the same. `test_off_sends_the_earlier_releases_request` keeps the request fixed. No table and no job is made
   while off.
3. **A failed release repeats** for the same video id: after 1, 2, 4, 8, 15, then every 30 minutes, with no end. After 3
   hours it becomes one Needs-you item. A used-up allowance for changes is said as that, and the next try waits for its
   reset (the item still comes after 3 hours).
4. **Read back.** A Short counts as public only when a read shows it public on our own channel (its channel id is
   compared with the connected channel's). An edit's own answer records nothing: Posting says "Upload-Post says it is
   public; YouTube has not confirmed it yet", later passes only read, and after 3 hours a notice of its own asks you to
   look. The AI declaration is sent again with the change, because Upload-Post echoes the status only for fields sent
   beside the privacy, and YouTube gives this flag in no other answer. If the echo is missing or false when the Short
   needs the label: Needs you.
5. **Spare copies** are counted and named (video id, upload time) on the episode's Posting page, with a button to
   YouTube Studio. Nothing here deletes a video.
6. **Slots never wait.** The early upload holds a lock of its own (`short-upload`), never the posting lock or the run's
   upload lock (`test_an_upload_never_keeps_a_slot_waiting` takes both during an upload). At the slot there are a few
   short calls (four in the usual case: a read, the change, a read, whose channel it is), never an upload. Nothing is sent while posting is paused or `Pipeline.hold` exists.
7. **Dry run.** Without a key, or on a dry-run service for a run you did not promote, the three requests are built and
   logged, and nothing is sent.
8. **`tests/test_daemon_wiring.py`:** a thread was recorded before its `start()` had returned, so one that another
   thread was still starting could be joined too early; and the test joined threads it does not name. It now records
   after `start()` and joins only its three loops.

## Why nothing public goes up twice

`src/short_upload.py` opens with its six rules and `MOVES`, the one table of states and what may follow each. Every
write goes through it, and `test_every_state_and_event_of_the_table` walks all of it. Every upload asks for private. One
database index allows a single `releasing`, `public` or `missing` copy per run. Before a copy is made public or another
is uploaded, every known copy is read; one already public is the Short.

## Independent review, round 1

The review of 0ba78abf found four ways to a second public Short and ten smaller faults. Each has tests that fail there.

| | Fault | Now | Test (`tests/test_short_private_first.py`) |
|---|---|---|---|
| F1 | "not shown" right after a change counted as gone; one tap uploaded another | never after a change that worked or had no clear answer; three reads in a row otherwise; only your "Not there" uploads again | `test_f1_*` (4) |
| F2 | switch on after a cut-off public upload: a second one | the mark is written with the claim of the slot (`db.claim_publication(settings=)`); no mark and no copy is the public flow's | `test_f2_*` (2) |
| F3 | rollback while being made public, then upgrade: a second one | any other record of a Short stops the copy; installs wait while one is being made public | `test_f3_*` |
| F4 | no read after the upload; a wrong id was recorded | read on our channel before it is ready, before another upload and before a release | `test_f4_*` (6) |
| F5 | an edit's echo recorded as posted | only a read records (ruling 4 above) | `test_f5_*` (2) |
| F6 | a lost mark left the copy private for ever | the mark cannot be lost; one without it is derived by asking Upload-Post for the public flow's key | `test_f6_*` |
| F7 | an unusual answer left it "sending" | every end of an upload is an outcome; one this process no longer makes is ended | `test_f7_*` (2) |
| F8 | ten refusals, no notice | the reason at once, once; tried again each night (private, so harmless) | `test_f8_*` (2) |
| F9 | a late release skipped the release gate | the full gate whenever the slot did not check in the same pass | `test_f9_*` |
| F10 | an earlier version stayed "ready" until the slot | compared and read every 30 minutes; the new one goes up before the slot | `test_f10_*` |
| F11 | the first comment was the upload's | the one approved at the release | `test_f11_*` |
| F12 | an error left `publish_run` after the Reel posted | nothing raises | `test_f12_*` |
| F13 | far-off times broke Posting and the next try | a time an answer names counts only within 2 days | `test_f13_*` (2) |
| F14 | the calls did not check for a recovery copy | they do | `test_f14_*` |

Also simpler: one try for the first comment, a dry run keeps only its log line, and a long reason is cut to 120
characters on a screen.

## Independent review, round 2

The second review of 0eae4cc9 ran the real slot (`main.publish_run`) and found that a run could still fall through to the
public upload. Round 2's tests run that slot too. All of these fail on 0eae4cc9.

| | Fault | Now | Test |
|---|---|---|---|
| N1 | a Short public before its Reel, or your "It's on YouTube" before it: the slot uploaded a second one | a run with copies is uploaded in public only after its records and its copies were read (`before_public`), whatever the switch says; any record sends it to 🔎 Check YouTube Short | `test_n1_*` (4) |
| N2 | a public upload cut off before it was recorded, then the switch on or an upgrade: a second one | outside the slot's own call, every pass, and Post Short now for a run with copies, first asks Upload-Post for the public flow's key | `test_n2_*` (3) |
| N3 | "two public" beside an upload that never went up | two only when the other record is published; else ours is the Short, and beside one of unknown outcome you are asked to look for a second | `test_n3_*` |
| N4 | not public for days, and no notice | every private-first Short not public 3 hours after its Reel is said once, unless a notice covers it; the nightly limit after 3 days | `test_n4_*` (3) |
| N5, N6 | a public upload nobody recorded read "sending now" for ever, or was missed when only the history knew it | the history is asked too; found, it is recorded as unknown and settled as any other | `test_n5_n6_*` |
| N7 | the Undo of "It's on YouTube" handed the private upload to the public re-check | the question comes back, and nothing is recorded | `test_n7_*` |
| N8 | one unreadable video stopped every early upload | each run on its own, one try per half hour | `test_n8_*` |
| | that Reel's booking could not be cancelled | it can: the record says `early` | `test_a_reel_whose_short_is_public_early_can_still_be_cancelled` |

The crash matrix and the races of the review were extended with these cases: a Short public early, "It's on YouTube", a
cut-off public upload, the switch off and on, and a rollback and upgrade. Every database write and request was stopped
before and after it, by a kill and by a locked database: 820 points, no second public Short made here. The same matrix
finds the doubles of N1 on 0eae4cc9.

Simpler: no stop after three refusals, one log line for a dry run, one helper for refusals, shorter lines for spare
copies, and what you were told is kept in one setting per run instead of on its copies.

## Independent review, round 3

| | Fault on fe6afadd | Now | Test |
|---|---|---|---|
| R1 | switched off, one database error in the slot's Short step uploaded a second public Short | uploaded only when the run is known to have no copies | `test_r1_*` (2) |
| R2 | switched off, a copy YouTube did not show counted as read | every known copy must read as private, at the slot and for Post Short now | `test_r2_*` |
| R3 | a postponed Short that came and then stuck was silent | the postponed time goes when the video is named, and counts only without a video | `test_r3_*` (2) |
| R4 | a public upload cut off with the switch off was never asked about after it was on again | asked about by the release pass, and said, from 3 hours after its slot (no upload runs that long) | `test_r4_*` |
| R5 | the late notice could ask for a second public one | when Upload-Post cannot be asked, you look for a public one first | `test_r5_*` |
| R6 | the AI-label notice was dropped with the switch off | kept | `test_r6_*` |
| R7, R8 | two programs with different switches; a public upload is not "busy" | the steps in `docs/deployment.md` | |

The last small round: with the switch off, a spare copy you deleted stops nothing, and a ready copy YouTube does not
show waits for your "Not there", which then goes on to the public upload (`test_t1_*`); an upload this process is making
is never taken for a lost one (`test_t2_*`); an answer that is not the documented record is a Short of unknown outcome,
with its receipt finished (`test_t3_*`, a fault rc89 had too: the one change to the switched-off path, for such answers
only); and Upload-Post is asked about a lost upload every 10 minutes at most (`test_t4_*`).

The final check, a fault production had too: Post Short now, typed as a command, put a Short up before its Reel. It is
refused until the Reel has posted, with when that is; a Reel that failed, or whose booking you cancelled because you
posted it by hand, leaves its Short to you, and a Reel posted later never adds a second one (`test_u1_*`). "Not there"
says when it was not noted (`test_u2_*`), and the Check screen says when the Short goes up (`test_u4_*`).

## Tests

- `tests/test_short_private_first.py` (new): 252 tests. In round 1, of the 65 cases written for round 1's findings, 52 fail on
  0ba78abf, at least one for each of F1 to F14 (its missing names were stubbed so that the file could be collected).
  The other 13 are variants that already held there.
- The reviewer's probes ran again on this code. No double in the crash matrix, one public Short in P1, P2, P5, P8 and P9;
  P3 with the change already made keeps the two that the earlier release caused, and says so. Their switch-off probe
  (84 cases, 137 requests) and ours (96 uploads) are both byte-identical to 5618fc53.
- The 70 nearest files, local time and `TZ=UTC0`: 3,162 passed, 1 failed, 1 skipped each time. The failure was one new
  test that read the real clock: inside the upload window a Short found at night waits for the next audience hour, as
  ruled. The file now has a clock of its own, and passes at 7 hours of the day, two of them inside the window.
- Most of the suite imports a touched file (`src/config.py`, `main.py`). The files beyond those 110 are for CI or a
  later run; no result is claimed for them here.
- Lint ratchet: no new finding. Pyright: 0 errors.

## Not proven here

No call was made to Upload-Post or YouTube; the fake answers follow docs.upload-post.com. The first Short with the switch
on must show: that our YouTube connection may change a video's privacy, that the AI label is echoed, and that captions
stay. If the label is not echoed, each Short raises the AI-label item.

## Known limits

- **Rollback while a Short says "not public yet":** an earlier release does not know that copy and could upload another
  public one. Finish it first, or look in YouTube Studio (`docs/deployment.md`). An install does not start meanwhile, for
  up to 6 hours.
- If someone publishes from the command line with no daemon or bot running, a Short that is not public at once waits
  until one runs.
- An upload whose answer never came is counted as one that may have left a private copy; the page says "may".
