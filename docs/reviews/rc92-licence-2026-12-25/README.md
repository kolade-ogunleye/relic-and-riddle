# rc92: what we offer under CC BY-SA 4.0, and what we do not

"This video is licensed CC BY-SA 4.0" promised the voice, music and effects as well. The terms of our voice and music
providers let us use them, not pass them on under a wider licence. This is a reading of licence texts, not legal advice.

## The sentences

- **Full captions and the YouTube description** (`credits.SHARE_ALIKE_NOTICE`):
  "🎬 Our edit of the pictures: CC BY-SA 4.0, sound not included: https://creativecommons.org/licenses/by-sa/4.0/".
  "Our edit" because the other photos in the same video keep their own licences.
- **The short line**: "📷 A, B (CC BY / BY-SA, cropped; picture edit BY-SA 4.0). Credits: ...". "Picture" leaves the sound out
  in 24 characters; "our edit BY-SA 4.0, not sound" took 31.
- **The credits page** (`credits_page.SHARE_ALIKE_WORDS`): "Our edit of the pictures in this video (crops, movement, layout,
  maps and text) is licensed CC BY-SA 4.0. The slides of its picture posts are licensed the same way. Each photo and clip
  keeps its own licence, listed below. The voice, music and sound effects are not covered by this licence and keep their
  own terms. Our name and logo are not covered either." The page is refused when any of these words is wrong, not only
  when the link is missing.
- **The slides** keep their sentence: they have no sound.

## What was approved before

Both sentences are recognised wherever credit lines are read. A post approved or booked with the earlier one goes out word
for word; the release gate accepts it there and nowhere else. A review that still waits with the earlier sentence is held
with "Resend this review": the resent card has today's sentence, in the same place. Any Edit and a new version write it
too. A short caption approved before its line had the new words is accepted as it was. A copy whose video has no
share-alike picture keeps neither sentence.

An older release does not know today's sentence: after a rollback to rc91 or rc89 it refuses the share-alike posts approved
on this one (`docs/deployment.md`, "Recovery and rollback"; `main.py credits-pages share-alike` lists them).

## Lengths

Against the base (2818896b), on the same runs.

| | Base | Now |
| --- | --- | --- |
| Facebook captions at most 400, 20 samples | 18 | 16 |
| Median and longest of the 20 | 378, 473 | 390, 497 |
| Facebook captions at most 400, all 90 runs | 82 | 75 |
| Runs that keep a sentence | 15 | 7 |
| Median credit line | 145 | 161 |

## Which photos are taken

Runs with the share-alike setting on. A photo counts as free when the vision review said it shows the topic, its rights
verify and the run did not use it. The pools are today's, not the ones the runs saw, so the figures are approximate.

| | Development (61 runs) | Production sample (34 runs) |
| --- | --- | --- |
| Different share-alike photos used | 190 | 68 |
| ... taken from the topic's own pool | 56, in 10 runs | 27, in 11 runs |
| Runs of these with a free open photo of the topic | 10 of 10 | 8 of 11 |
| Share-alike photos an open one could have replaced | 10 | 20 |

The others came from a line's own search, which already tries open pictures first, or from a pool changed since. A change
that took share-alike photos only to make up nine was built and taken out again after review: the step that refills a set
read the whole pool again, and where such photos stayed the order changed for nothing. Whether they are used at all is the
owner's decision; the plain exclusion is prepared on `claude/rc92-nosharealike`.

## Posts that are out with the earlier sentence

Prepared, not sent. The rule: replace the earlier sentence with today's in its place, in the caption and the YouTube
description; change nothing else (`credits.rewrite_share_alike`).

- Development: 39 runs carry it, in caption and description both. Whether any was ever posted was not looked up.
- Production sample (24 October to 6 November): 14 runs carry it; 3 of them are recorded as posted. Later posts are not in
  the sample.
- The sentence is 23 characters longer. No posted caption passes 2,200 characters with it; three unposted development
  captions would by up to 15, and their photo credits are then written in the compact form.
- The credits pages come first, so that a corrected caption never names a page with the old words.

## Not shown

Whether a court would accept that the share-alike stops at the pictures. Whether the rights in every drawn element let us
offer it (the page names maps and text, not drawings). Anything live: no page, caption or post was changed.
