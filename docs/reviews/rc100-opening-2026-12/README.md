# rc100: the photo a Reel opens on

`openings_old_new.jpg`: for each pair of photos that changes, the first frame by the rc99 rule and by the rc100 rule
(half size). The rule is in `src/opening_shot.py`.

## What was wrong

The opening went to the photo whose record names the widest view, whatever a 9:16 frame shows of it. A run on Monte
Albán (27 December 2026) opened on a landscape between black bars, its pyramid on 7 % of the screen.

## The rule

A photo opens a Reel only if it fills the 9:16 frame, its own 9:16 crop is 1080 px wide or more (never an enlarged copy),
and its subject takes a fifth of the frame or more and is not cut. The window that is judged is the one that is rendered.

- A planned photo that does all this stays, unless a wider view shows its subject as large. Past 60 % of the frame
  (`LARGE`) both subjects are large, and the wider view wins.
- A planned photo that does not gives way to the widest one that does, then to any other that does.
- A map or a scanned sheet comes last and never replaces a planned photograph.
- With none that opens well, or where nobody could look at the planned photo, the planned one stands.

## Method

Every run in the development output folder that has a log was read (76); 60 name the photo they opened on. For each, both
rules were given the same planned photo and the topic's approved photos as they are in the folder today, with no model
call. The share of the frame is measured in the first window of the camera's move.

**The subject boxes were drawn by hand.** The pipeline asks a model where the subject of a photo is and keeps the answer;
such answers existed for a few of these photos only (Monte Albán, Angkor, the maps of California). For the others one
person drew the box on a grid, by eye, and knew what the rule does with it. A live run asks the model and may get other
boxes. Where a photo had no box the case counts as "nobody could look", so its opening does not change.

## Measurements

| | runs |
|---|---|
| with a recorded opening | 60 |
| opening changes against rc99 | 24 (10 pairs of photos) |
| of these, the rc99 photo was under the resolution floor | 14 (Nazca 13, Gol Gumbaz 1) |
| the rc99 photo showed its subject under a fifth of the frame | 5 (Monte Albán, Sphinx, obelisk 3) |
| both open well, the planned photo now stays | 5 (Derinkuyu, Colossi, Emperor 3) |

Before the 60 % limit three more changed: the yakhchals (63 % of the frame against 77 %) and the Richat twice (79 %
against 83 % and 100 %). They keep the wider view again.

Gol Gumbaz has no photo of 1080 px: the planned one stands.

## Limits

- Topics whose photo folders were numbered again since then are compared on today's photos. The old Nazca frames are cut
  from the finished videos, captions included, since that photo is no longer in the folder.
- A larger subject is not always the better picture. To the eye the old opening of Derinkuyu (the rolling stone door,
  whole, 40 % of the frame) is stronger than the planned passage that now stays (71 %, cut by the frame). An option for
  this, a whole subject before a cut one (`WHOLE_BEATS_CUT`), is off until it is tried on the model's own boxes: here
  the boxes are drawn by hand, and who drew them knew what the rule does with them.
- The floor of a fifth was set by looking at these photos, not on watch time.
