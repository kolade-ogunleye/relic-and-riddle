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

## 8. Contradictions stop before the render

`src/contradiction.py` looks at the finished plan of a Reel once more, each photo as the tall piece that will stand on
screen, with its sentence: *fits*, *neutral* (the topic or its setting) or *other*. "Other" gives way to a general view
of the topic, another photo of it, or one of our graphics, each looked at first. With none left the run stops there,
says the sentence and what was to be seen, after one search for a picture; a line may be said again toward a photo there
is, as for a line without one. A picture that still shows the topic never stops a run. No answer from the model stops
nothing. A storyboard you approved is left alone. About ten looks a plan, $0.0026 each, at most 18; answers are kept, and
a photo seen almost whole that is known to fit is not asked again.

**False stops, measured** on the 41 past development runs that recorded their pictures (228 photo beats, 140 with a
stored answer): 29 beats stood over a picture whose stored answer was "does not show the line". Every one of the 29
answers describes the topic itself (the Nazca tree under "surveying equipment"). To stop on that answer would have ended
7 of the 41 runs, all wrongly. Hence the third answer and the rule that the topic never stops a run: by those reasons, 0
of 29 would stop. Not measured: how often the model says "other" wrongly (no model calls here), and the 88 beats without
a stored answer.

**A picture that is kept** over other words, because it shows the topic and nothing better was found, stands on the
review card as a warning of its own with the sentence and what is to be seen, beside Approve and under Facts and checks.

**Black bands.** The bar check left out the stretch "where an essential photo is shown whole: its black border is by
design". In a Reel that no longer holds: a photo that does not fill the frame (an essential one, or a head no upright
window can hold) stands on its own picture, blurred and darkened, and the check looks at it like at any other. 16:9
keeps its black. A film clip drawn as a window keeps the plain dark ground of the earlier ruling and its exemption.
Videos made before this version keep the record they were made with, so none that is booked is blocked by it. Tried on
one real photo and one object on black through the real filter and the real check: no bars.

## 12. Variety

Each topic has one of eight categories: people, art, objects, codes, nature, myths, places, events. Source: the field of
the list of ideas (now kept with a new topic; older ones are found in the list), else the words of its theme, title and
question. No model. Words alone are weak where a topic has no theme: against the 389 ideas with a field they were right
149 times, which is why the field goes first; the 103 topics of the bank all have a theme and were read through by eye.

Inside each group of the queue (ready, facts to prove, waiting) no two of one category follow each other and any five
hold three, from the last four episodes on, as far as the group allows. Your "move to front" is untouched. An
anniversary may slip a place or two behind a topic of another category.

## 13. Finished videos ahead

A stock existed (rc98): three ahead, or one a day. It is now 5 unless you tapped a number before, with taps for one a
day, 3, 5 and 8. The bot starts the next video while reviews are open until that many can be approved or are booked. The
brakes stay: Pause, the daily run first, 3 starts a day, the day's money, the voice plan, no run that would end after
midnight, two videos rejected in a day, two crashes or five failures in a row.

**Why /produce waited for each decision.** First because the review held the one run slot; that ended on 9 December
2026. After that your decision was the only brake on the money, on a fault that only you see, and on a pile of reviews.
Now the next video starts once the last one is with you, and each of the three has its own brake: the day's money and
voice plan, two rejections today, and as many finished videos as are to be kept ahead (5 where none are). Where one
holds, the batch waits for your decision as before, and is asked again every ten minutes.

**A crashed topic** goes last until the next day; the crash is now noted before the next run chooses (a batch could
choose first), and for 12 hours also where the bot does not work by itself.

Nothing here approves, books or posts: every video waits for your yes.

**What counts as ahead** is a review that can be approved and a booked Reel. A review the checks block, or one that
closed, is no video ahead and holds nothing back.

**When nothing passes.** Where the checks blocked both of the newest two finished Reels, no further one is made on top
of the daily run, by the bot or by /produce, and Status says why. A Reel that passes, or your decision on a blocked one,
ends it. A review that needs only a step of yours passed.
