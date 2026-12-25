# No share-alike photos in new videos (rc92, 2026-12-25)

The owner's decision: new videos use no CC BY-SA photos. A video with one has to offer our edit of the pictures to everyone
under CC BY-SA 4.0.

## The rule

- It is code (`credits.retired_licence`), not a setting. `IMAGES_ALLOW_SHARE_ALIKE` and its old name are gone from the code
  and the template, so a line for them in an environment's `.env` does nothing and the file needs no edit.
- A new episode has none: pool, reserve, line search (Commons and museums), then/now, references of an illustration, cover,
  carousel (both chosen from the run's photos), documentary, film clips, and the photo card. Text posts show no photo.
- The set's nine photos are counted without them, and every screen says why: "13 pictures have a licence we no longer use".
- A film clip follows its own rule (`footage.clip_licence_problem`): only CC BY, CC0 or public domain, whatever the run.
- Fetch takes none and does not count those a set has: a set of 13 share-alike photos answered "already has 13 images".
- An episode that has such a picture, with its rights verified in its `provenance.json`, keeps it: bookings and approved
  posts go out as they are, and its Re-render has the same photos to choose from. Regenerate is a new run, so it has none.
  A run that stopped before its `provenance.json` was written counts as a new episode when it is continued: its photos
  are chosen again, without share-alike ones.
- A set that only this rule left short is looked for at the next nightly check, without the month's rest; after one search
  that ran to its end it rests like the others. This holds for a set you approved too: found pictures are looked at and
  added, and your approval and your pictures stay as they are.
- The first nightly check after the install names, once and quietly, the topics that were ready and wait now.
- An upload is no exception: neither way of uploading takes one, and says which licences we take. The button of a card an
  older release sent answers in the same words.

## What it takes away (read only)

| Topic sets | Development (31) | Production sample (16) |
|---|---|---|
| nine or more photos in the record, all / without share-alike | 18 / 16 | |
| nine or more a video may use, all / without | 14 / 13 | 11 / 9 |

On development two sets have such photos: one goes from 20 photos to 4 (usable 11 to 2), one from 13 to 0 (usable 0 before
too: their licence was never confirmed at its source).

| Finished runs | Development (61) | Production sample (34) |
|---|---|---|
| scenes with a credited picture | 588 | 302 |
| share-alike scenes a line's search brought in | 48 in 25 runs | 24 in 8 runs |
| for these, another open picture was found for the same line | 1 | 1 |
| an unused open photo of the topic's set is left | 29 | 12 |
| nothing of the topic's own is left | 18 in 10 runs | 11 in 3 runs |
| share-alike scenes from the topic's set as it is now | 112 | 50 |
| share-alike scenes in neither record (the set changed since) | 65 | 1 |

The unused photo is counted, not judged: whether it fits the line was not looked at, and the scenes of the last two rows
need replacing from the same set. So 18 is the least number of lines without a photo of their own. A new search may also find
an open picture where the share-alike one was taken before.
