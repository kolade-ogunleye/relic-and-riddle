# rc104: the view a picture shows (29 December 2026)

**Cause.** A sentence that no photo shows gets a general view of the topic (`scene_planner._stand_in`). Only a photo whose
record says what view it is may be one. The record of a person's picture says only "A picture of Mary, Queen of Scots, by
its record", and a museum's title says no view either, so 16 unused photos were refused as "unknown", the shot was shown
twice, and the plan gate ended the run with script and voice paid for.

**Change.** The existing word rules stay.

1. The likeness of the person the topic is about, as the photo review rated it, is a general view of that person. No new
   look. It stands in only while fewer than half of the shots are such likenesses (four at least): portraits beyond the
   four a set counts do reach the plan, through the reserve (`image_review.reserve_photos`).
2. Your word: *What each shows* on the page of a topic's pictures gives each its view, and a tap changes a wrong one.
3. A look by the model is written and **off** (`PHOTO_VIEWS_LOOK`, default false): 512 px, twelve to a call, at most 24 a
   set. It has never been asked. Before it is switched on, its answers are to be measured on at least 60 labelled
   pictures of sites, objects and people, against a pass mark set first.

A view is no part of the set: the digest that says "the pictures changed since you looked" leaves it out.

**Nothing is refused for want of general views.** The count is logged when a run chooses its topic. Measured with the
look off, on every set of this machine and of the production sample (read only):

| | Sets with pictures | Under 3 general views | Of those, ready for a video |
|---|---|---|---|
| Development | 40 | 23 | 5 of 19 ready sets |
| Production sample | 16 | 9 | 3 of 7 ready sets |

The ready ones, each with no general view on record: Antikythera, Damascus steel, Island of California, Lycurgus cup,
Voynich (development); Damascus steel, Lycurgus cup, Voynich (production). Refusing them would have been wrong: finished
runs exist for Damascus steel, Island of California, Lycurgus cup and Voynich. The other sets under 3 are short of
pictures, or not approved, and wait for that anyway. Of 41 development Reels 14 needed no general view and 39 at most
three, so 3 is the most one was seen to need, not what a set must have.

**Mary's set, replayed** (7 photos and 15 in reserve, ten sentences written for this test, every one taken as not shown
by any photo, which is harder than a real run). Refused before; with the likeness rule alone it passed with 7 stand-ins;
**with the limit on one face it is refused again**: 6 different photos where 9 are needed, because all but a few of its
pictures are portraits of her. Such a set needs more pictures of other things (her letters, her prisons).

**Not known.** The run folders of the three lost production runs, and the Iron Pillar's set, are not on this machine; the
Pillar's plan is rebuilt in `tests/test_rc104_views.py` and passes only after a look, or your word.
