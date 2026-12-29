# rc104: ready means fitting, contradictions stop, variety, a stock of videos (28 December 2026)

## How it was (measured on f4ddf25b)

**Ready.** `topic_intake.pictures` asked `asset_pipeline.pool_readiness`: the set is approved and `usable_photos` counts
nine. It counts photos rated "topic", those kept by the operator, at most 2 of the setting ("context") and at most 4
portraits. An approved set that was short but had photos **nobody had looked at** was "pending", and pending counted as
ready.

**One picture.** `image_review` sends twelve pictures to a call (768 px, light model, medium effort) and asks: does it
show a main subject (yes, partly, no), is it usable, safe, a duplicate. "Safe" named human remains and private people.
Nobody asked about nudity, extremist symbols, cartoons, or whether a viewer can tell what it shows. A cartoon of a
T. rex clearly shows a T. rex, so it was "topic". `photo_pool` adds near-duplicates by picture hash; 36 black tiles of
one painting have 36 different hashes. `photo_fitness` judges crops of a cover or slide, not what a picture shows.

**A line's picture.** `scene_planner.fit_to_lines` asks one look a beat at the **whole** photo (512 px): fits or not. The
tiers in `beat_coverage.json`: "exact" the look said it fits; "same_kind" a photo whose record names what the line
names, no look; "stand_in" a declared general view, no look; "unjudged" the opening and what a stopped check left. The
viewer sees a tall crop that nobody looked at.

**Cost.** From the development database: a light call costs $0.0026 on average (3,061 calls, 1,932 tokens in, 313 out).
A look at one line is one such call. The review costs about $0.02 for twelve pictures, $0.002 a picture (computed from
the token prices, not measured apart: the database does not name the task). Gemini's prices double on 1 January 2027.

**Why the four sets passed**

| Set | Rated topic + context | Not looked at | Why it was ready |
|---|---|---|---|
| T. rex | 8 + 0 | 3 | pending; 4 of the 8 are cartoons or computer pictures |
| Baiae | 7 + 2 | 5 | nine; two are bare seabed, none can open a video |
| Cleopatra | 20 + 0 | 4 | nudity was never asked about |
| Pearl | 6 + 3 | 4 | pending; the four are black tiles |

The goalkeeper of Baiae and 36 of the pearl's 40 tiles lie in the folder but were not in the set any more.

## 6. Ready means fitting

Six questions more in the same look (`src/fitting.py`): extremist symbol, nudity, gruesome sight, a cartoon or picture
imagined in our time, nobody can tell what it shows, can it open the video. A picture with one of the first five does not
count and is not used; you may keep any but an extremist symbol. The topic's own work may be a nude. **Ready** now needs
nine counted pictures that were looked at, one of which can open the video.

Sets judged before get one small look for these six alone: twelve to a call at 512 px, light model, low effort, at most
36 pictures, the answer kept. About $0.015 a call. The day worker takes the topics that stand first; a run that chooses
its topic asks before it starts and passes over a set nobody could look at. Until its look such a set is still listed as ready. When this look leaves a set short, its
pictures are searched for once more without the month's rest, also for a set you approved.

Calibration on the nine sheets. The six answers are a person's reading of the sheets in the model's place: **the model
itself was not asked** (no model calls in this work), so its error rate is not known.

| Set | Counted before | Counted now | Can open | Ready |
|---|---|---|---|---|
| Nebra | 10 | 10 | yes | yes |
| Iron Pillar | 17 | 17 | yes | yes |
| Mummies | 0 (12 not looked at) | 11 | yes | yes, once looked at |
| Enigma | 12 | 16, the flag never | yes | yes |
| Mary | 10 | 11 | yes | yes |
| T. rex | 8 | 7 | yes | no |
| Baiae | 9 | 8 | no | no |
| Cleopatra | 20 | 8 | yes | no |
| Pearl | 8 | 8 | yes | no |

**Which set these are.** "Counted" is the *used* set: the pictures on the topic's contact sheet that a video may take
from, by `usable_photos`. The folder holds more (the pearl's 40 tiles, the diver with the goalkeeper), which no video
uses and no count includes. The first list of 28 December mixed the two.

**Copies.** Two pictures of the whole of one painting, print or page count once, also in other colours; a detail does
not count as a copy. The model says so among the twelve pictures of one call. Two copies in different calls are found
only when their hashes are close.
