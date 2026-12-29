# rc103: the view of old pictures on record (28 December 2026)

**Cause.** A sentence that no photo shows gets a general view of the topic (`scene_planner._stand_in`). Only a photo whose
record says what view it is may be one. The record of a person's picture says only "A picture of Mary, Queen of Scots, by
its record", and a museum's title says no view either, so 16 unused photos were refused as "unknown", the shot was shown
twice, and the plan gate ended the run with script and voice paid for.

**Change.** The existing word rules stay and go first. Where they say nothing: (1) the likeness of the person the topic is
about, as the photo review already rated it, is a general view of that person: no new look; (2) any other photo gets one
look at 512 px, twelve to a call, at most 24 a set, light model, the answer kept in its row. A set with fewer than three
general views also has its "statues" and "panels" looked at, which a word alone had made details. The look runs when a
run chooses its topic, before the voice, and before the plan (also for a run that goes on with its voice).

**Before a run.** The photos that may stand in are counted by the same rule. With fewer than 3 the topic is passed over,
or the run ends before the voice is paid for. Three, because in 39 of the 41 development Reels whose pictures are on
record at most three photo beats had no photo of their own (the other two had four). Asking for nine would have refused
most of the sets those Reels came from (Nazca, Lalibela and the Sphinx hold 5, 8 and 6). Where a view is not known yet
(the model was down) nothing is refused.

**Replay**, real sets of this machine, stored answers only (a missing answer counts as "does not show it", which is
harder than the real run), details taken without a look:

| Plan | Before | After |
|---|---|---|
| Mary, real set (7 + 15 photos), ten sentences written for this test | refused: 16 "unknown", 2 repeats, 3 distinct | passes: 7 stand-ins, no photo twice |
| Borobudur ...1797858642, Angkor ...1798406043 | passes since rc93 and rc98 | passes |

The run folders of the three lost production runs are not on this machine, and no record of the Iron Pillar's set is.
Its plan is rebuilt in `tests/test_rc103_views.py` with records that say no view: refused before, passes after one look.
Amber Room, the Hypogeum and the Sphinx failed on inside views and details; rc88, rc96 and rc98 dealt with those.

**Not known.** How the model answers on real pictures: no model was called. One call costs about $0.015.
