# QF-151 P1 Facebook photo fact card: evidence (2026-12-06)

Each image is a half-size JPEG (720 x 900) of a card drawn by `src/fb_photo_card.render` at 1440 x 1800 from a real dev
run: its topic's licensed photos (assets/<topic>/credits.json), its fact sheet (data/fact_sheets) and its run's
script metadata (the facts its Reel, Stories and carousel stated, its cover and carousel photos, the kicker's subject).
The overlay is the sheet's own statement of the first spare fact of at most 20 words that has a photo of its subject;
no copy was written for these renders (the writer is not called). Single cases, never a board. Measurements:
`measurements.json`.

| Card | Run | Fact (spare) | Photo (subject words shared) | Credit | Contrast delivered (after platform re-encode) | AI label |
|---|---|---|---|---|---|---|
| amber_room_heist.jpg | run_amber_room_heist_1792805842 | amber-room-location, 16 words | 05_commons.jpg (amber, catherine, palace, petersburg, room, saint, selo; 5 not topic-common) | public domain: none needed | kicker 9.54 (6.32), fact line 15.00 (7.77) | off (assess_photos: real, credited) |
| unfinished_obelisk_aswan.jpg | run_unfinished_obelisk_aswan_1793056896 | fact-1, 17 words | 10_commons.jpg (aswan, egypt, obelisk, unfinished; 1 not topic-common) | CC BY 2.0: set as the caption's first line (too long to set whole under the line) | kicker 9.56 (5.82), fact line 15.00 (7.33) | off |

Gate: every drawn element's delivered ratio >= 4.5 (still_layout problems: none on both). The re-encode figures are the
system's advisory `contrast_platform`.

Skips measured on the same real runs (selection only, nothing drawn):
- richat (run 1796358116), roman (1795857682): no spare fact (the Reel stated every undisputed, non-contested fact).
- hal_saflieni, odessa, voynich, nazca, greek_fire: no spare fact with a photo naming two of its words.
- tunguska: 1 fitting photo in the main checkout's pool (the spec's named skip case; < 2 -> no card).
- Earlier, a Hal Saflieni card drew its CC BY 2.0 credit on the image (4 lines at the 32 px credit token, 8.0:1
  delivered, 3.29:1 advisory after re-encode) and exposed a credit-check defect (an address broken across lines),
  fixed in 63faf0d8; that card is no longer selected under the two-word subject rule.
