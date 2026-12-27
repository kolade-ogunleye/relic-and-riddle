# rc98: a detail is shown only where there is something to see

35 finished development Reels show 37 details cut from their photos in 22 videos. The one look a detail gets asked only
"is this part of the topic". This is what the same look now answers too, in the same call: is there something to see,
does it go with the line, is something cut off (`picture_coverage.crop_question`, `beat_images.DetailVerdict`).

The verdicts below are the author's own, by eye, in place of the model's: no model was asked. What follows each is
computed on the recorded plans: a general view by the planner's own rule, one shot fewer by the voice's own times.

| verdict | details | what comes instead |
|---|---|---|
| good: stays | 5 | - |
| only allowed | 16 | 3 a general view; 4 one shot fewer; 4 the same if a look says yes; 5 stay |
| refused | 16 | 3 a general view; 1 one shot fewer; 4 the same if a look says yes; 8 the next detail, else a held shot |

Refused: nothing clear to see 10 (bare ground, a slope, a dark wall, twigs, plaster, glare); no part of the topic 2 (a
crowd, a tree); against its line 2; cut off 2 (the Sphinx without its head).

Of the eight, the next details looked at by eye: three have one that would pass; five have none (Derinkuyu, the pit of
the terracotta army, the ice house, "Excavations at Pompeii" over the Pantheon, the Sphinx's nose). There the shot before is held, and where the plan gate
refuses that the run waits for pictures with its script and voice instead of showing a poor one.

A general view gets no look of its own: one of the six is a bare desert (Nazca).

## What refuses, and what is only noted (after the review)

The table above is the strict reading. By it 8 of 34 finished Reels would have no way out if every other picture for the
beat were refused too. So the first release refuses only for good reasons: no part of the topic, text in the photo,
against its line, cut off. "Nothing clear to see" is noted (`picture_coverage.DULL_DETAILS = "note"`): such a detail is
the first to give way to another detail, film, the map, a general view or one shot fewer; else it stands, and the card says
that it shows little. With `"refuse"` one a video may still stand, before its plan would be refused.

| of 34 finished Reels, by the author's verdicts | would stop |
|---|---|
| noted, and no other picture for the beat either (the worst case) | 5 |
| noted, with the general views and next details that are there | 1 (concrete: "Excavations at Pompeii" over the Pantheon) |

A run that stops waits for pictures with its script and voice (src/recovery.py). Every answer of the look is in the run's
record (`picture_fit.crop_check`: `grade`, `look`), to measure the model on the next videos.
