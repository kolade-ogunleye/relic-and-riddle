# rc91: photos as their source published them

Owner's decision, 2026-12-24: the face blur is retired, not switched off. Counts only; no picture of a person is here.

## Every format shows the photo unblurred

Compared three ways on real development pools: this tree, the tree before it with its blur setting off (what an
unblurred photo is), and the tree before it as it ran.

| Compared | This tree equals unblurred | Changed by the old blur |
|---|---|---|
| Prepared stills, six pools (pixels) | 99 of 99 | 36 of 99 |

One topic's four photos with prominent visitors, rendered in each format (file bytes, or the hash of every decoded
frame for the two masters):

| Format | Files | Equal to unblurred |
|---|---|---|
| Cover and profile tile | 2 | 2 |
| YouTube thumbnail | 1 | 1 |
| Carousel | 7 | 7 |
| Facebook gallery | 7 | 7 |
| Facebook photo card | 4 | 4 |
| Motion clip's source frame | 4 | 4 |
| Reel scene clips | 4 | 4 (the old blur changed 3) |
| Reel master | 1 | 1 (the old blur changed it) |
| 16:9 documentary master | 1 | 1 |

Then-and-now, photo callouts and comparators never called the blur, before or now.

## Upgrade

- 89 runs of a copy of the development database: review evidence, approval state and the photos each carousel plan
  loads are the same in both trees (0 differ). 24 plans name blurred copies.
- One of those carousels drawn by both trees (the photo match fixed, no model asked): 14 of 14 slides have the same
  bytes; 7 of its photos are blurred copies.
- Paid motion clip: a clip made from a blurred copy is placed on the still that copy was made from, on a resume and on
  a new version. Synthetic tests; none of the clip records in the development runs names a blurred copy. It still shows the faces blurred.
- The cache clean-up now also keeps a still that only a paid clip's record names (a run stopped before its provenance).

## Time

`image_prep` for the six pools (99 photos), on a workstation busy with other work, so read the differences:

| | Seconds |
|---|---|
| Old tree, blur off | 163 |
| Old tree, photos never checked before | 1353 |
| Old tree, photos checked before | 182 |
| This tree | 123 |

That is about 200 s less for a pool of 16 photos on its first run, and about 3 s less afterwards. The stage runs
beside the
music bed, so the run itself gets shorter by less than that when the music takes longer.

## What stayed

- `tools/yunet.onnx` and the visual critic's face check (text laid over a face): its only user. No production framing
  or crop reads face positions. No longer required by the release check.
- `people_prominent`: photos with prominent visitors still rank last and stay off the hook, because visitors draw the
  eye.
- For what earlier releases made: the `face_blur` lineage name (`image_presentation.py`, `motion.py`, `video_qa.py`),
  the
  retired finding class (`improve.py`) and `privacy` in the cache clean-up (`retention.py`).
- `video_composer.py` keeps the words "a privacy edit" in one docstring: the file's hash is part of every master's
  cache key.

## Tests removed

| Tests | Protected | Now |
|---|---|---|
| `test_privacy`, `test_privacy_blur_2026_10_28`, `test_rc85_face_found_again`, `test_rc89_faces_in_crowds` | finding and blurring faces | gone with the blur |
| `test_qf50_local_face_verify` | local and cloud face checks; the data map; audience pruning | last two moved to `test_rc91_photos_as_published` |
| `test_rc89_privacy_cache` | the blur's cache; a booked carousel keeps its copies | the booking test moved there |
| parts of `test_concurrency`, `test_concurrency_safety`, `test_qf68_run_cost` | the face step's threads, retries and cost rows | gone; the shared context helper keeps its own tests |
| parts of `test_integrity_gates`, `test_qf41_injection_fence` | key in a header, task as system text, for the face call | gone; the other Gemini calls keep theirs |
| parts of `test_qf13_lossless_intermediates`, `test_operator_navigation`, `test_text_crop_2026_10_28` | the blurred copy's pixels; artwork left alone | no copy is made; the crop test now checks the credit |
| parts of `test_qf90_third_party_notices`, `test_release_check` | a missing face model | gone; the required-file rule is tested on a made-up manifest |
