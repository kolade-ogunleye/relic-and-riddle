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
4. **Read back.** A Short counts as public only when a read shows it. If that read gives no answer, the change's own
   echo of YouTube's record is accepted. The AI declaration is sent again with the change, because Upload-Post echoes the
   status only for fields sent beside the privacy, and YouTube gives this flag in no other answer. If the echo is missing
   or false when the Short needs the label: Needs you.
5. **Spare copies** are counted and named (video id, upload time) on the episode's Posting page, with a button to
   YouTube Studio. Nothing here deletes a video.
6. **Slots never wait.** The early upload holds a lock of its own (`short-upload`), never the posting lock or the run's
   upload lock (`test_an_upload_never_keeps_a_slot_waiting` takes both during an upload). At the slot there are only two
   short calls, never an upload. Nothing is sent while posting is paused or `Pipeline.hold` exists.
7. **Dry run.** Without a key, or on a dry-run service for a run you did not promote, the three requests are built,
   logged and kept once, and nothing is sent.
8. **`tests/test_daemon_wiring.py`:** a thread was recorded before its `start()` had returned, so one that another
   thread was still starting could be joined too early; and the test joined threads it does not name. It now records
   after `start()` and joins only its three loops.

## Why nothing public goes up twice

Every upload asks for private. One database index allows a single `releasing`, `public` or `missing` copy per run, and
only that video id is ever made public. The tests end the program, the connection or the answer at each step of the
upload and of the release, and then count the public videos on a fake channel: always one.

## Tests

- `tests/test_short_private_first.py` (new): 76 tests. None can pass on 5618fc53, which has no such module.
- The 110 test files closest to the change, in local time and again under `TZ=UTC0`: 4,233 passed, 1 failed, 3 skipped
  each time. The failure was ours: the QF-127 guard lists every place that uploads a master's audio, and it did not
  know the new one. The licence gate is now called in the function that uploads (`PrivateShorts._upload`), and the
  guard lists it. The guard's file and the new one then passed.
- Most of the suite imports a touched file (`src/config.py`, `main.py`). The files beyond those 110 are for CI or a
  later run; no result is claimed for them here.
- Lint ratchet: no new finding. Pyright: 0 errors.

## Not proven here

No call was made to Upload-Post or YouTube; the fake answers follow docs.upload-post.com. The first Short with the switch
on must show: that our YouTube connection may change a video's privacy, that the AI label is echoed, and that captions
stay. If the label is not echoed, each Short raises the AI-label item.

## Known limits

- **Rollback while a Short says "not public yet":** an earlier release does not know that copy and could upload another
  public one. Finish it first, or set it to Public in YouTube Studio (`docs/deployment.md`).
- If someone publishes from the command line with no daemon or bot running, a Short that is not public at once waits
  until one runs.
- Upload-Post's "failed" (not the daily limit) and an answer that never came are counted as uploads that may have left
  a private copy; the page says "may".
