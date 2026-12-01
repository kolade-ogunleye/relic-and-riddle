# QF-69b: a cancelled Stories or carousel booking never posts

Found by the independent review of the carry onto int6 (`REVIEW-carry-c8`, finding 1). Pre-existing on int6: QF-69
closed this race for the Reel only.

## Defect

- `cancel_post` (non-Reel branch) wrote "cancelled" unconditionally, with no check that an upload had begun.
- `_post_photos` never looked at the booking again before `publisher.publish_photos`, and wrote its outcome
  unconditionally, over whatever the booking had become.
- `_post_due` iterates the bookings it read at the start of the pass, and a Reel upload earlier in the same pass can
  take minutes. So a booking cancelled during the pass, or while its frames were uploading, still posted and ended
  "published", and the operator had been told "⏹ Story booking cancelled for …".
- `retry_post` had the same shape: a second Retry tap while the first was uploading sent the frame again.

## Fix (the QF-69 shape, for every photo path)

- **Claim.** Immediately before the upload, the poster claims the booking. The claim is a compare-and-set from the
  status it read to `posting` (`_photo_claim`), under the booking's own OS lock (`photo-booking:<id>`), held until the
  outcome is written. Paths covered: Stories at their slot (including the Stories a Post now re-times, which the
  scheduled pass posts), the carousel at its slot, and the Stories/carousel retry.
- **Cancel.** `db.cancel_photo_booking` is one transaction that cancels only an open booking. Once the claim is taken
  it refuses, and the operator reads `NOT_CANCELLED_PHOTOS`: "⏹ Not cancelled: its Stories upload has begun or has
  ended. Posting shows what happened." The Cancel confirmation answers the same.
- **Outcome.** The outcome is written over the claim only (`expect="posting"`), so "published" never replaces
  "cancelled".
- **Crash recovery.** A claim left by a process that ended mid-upload (its lock is free) is set to "unknown" by the
  next pass, with one Needs-you notice ("Not sure the stories posted … please check"). It is never sent again.
  - An interrupted retry is recorded as `last_retry: unknown`, so Retry refuses a blind repeat.
  - The same sweep at the end of the pass settles an upload that raised during it.
- **Consumers of the new status.**
  - Posting shows it as "📤 posting now".
  - Retention protects the run.
  - The release gate counts it as busy ("a story post is being uploaded").
  - The "already booked or posted" checks count it.
  - A cancelled carousel frees the day's carousel slot.

## Measures (`measure.py`, real coordinator and database, stub publisher)

| | base d4f77e00 | QF-69b |
|---|---|---|
| safe cases | 0 / 7 | 7 / 7 |
| uploads after a cancel (cancel before start, during pass; Stories + carousel) | 4 / 4 | 0 / 4 |
| told "booking cancelled" yet posted | 6 / 6 | 0 / 6 |
| uploads from a second Retry tap during the first | 2 | 1 |

`before.json` / `after.json` hold each case: the reply the operator read, the upload count and the final status.

## Regression tests

`tests/test_qf69b_photo_cancel.py` has 14 tests, all failing on base. With only the behaviour reverted on the tip (no
claim, a blind cancel, an unconditional outcome write), 11 fail. The other 3 guard the new recovery, release-gate
and wording parts, and fail on base.
