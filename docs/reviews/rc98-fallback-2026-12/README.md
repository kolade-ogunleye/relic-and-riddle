# rc98: no run ends for one line no photo can show (26 December 2026)

A development run (The Island of California) was refused by the Reel's photo coverage gate after its script, voice and
music: beat 10 held beat 9's map, 9.4 s on one photograph.

## Cause

- The set was not short of time: 46.0 s need eight shots of at most 6 s; the plan had eight own photos or details on
  eight photo beats and two details, and a graphic. One line names a person and a map; no look found another photo that
  shows it, and the rules that keep a wrong picture out (no general view with an unknown view under a named subject, no
  detail chosen by looks alone, no crop beside its own photograph past 6 s) refused every filler, rightly: the maps left
  show California as the island the line says it was not.
- Every rung looked for one picture more. None asked whether the photos beside the line have time for its words. They
  had: 11.4 s of 12.

## What changed

1. `src/fewer_shots.py` (`recut`), after every rung of `settle_repeats`: the refused beat goes, the cut between the
   photos beside it moves on a word. No picture is added. A photo may stay on over the words after its line (a shot held
   on claims nothing), and may come in early only for a line the light model says it shows. The smallest change first; the
   hook, the graphics and an approved storyboard stay as they are.
2. `settle_repeats`, a third step: a closer part of the photo the check before the voice named for the line (or a look
   found right for it) when that photo stands on another beat, often the hook's. Only when a look at the part itself says
   it shows the line.

## Measured on the recorded development runs (no model, no network)

| run | refused for | rc97 today | with this |
|---|---|---|---|
| Island of California | beat 10 held 9.4 s | refused | goes on: one cut moved 1.1 s, no new picture |
| Borobudur | beat 3 the opening again | refused | goes on if the part of the opening passes its look |
| First Emperor | beat 5 the opening again | goes on with a detail (rc93) | the same; one shot fewer would do too |
| Dodecahedra | beat 8 as beat 7 | goes on with a detail (rc93) | the same |

Every photo beat of 35 finished Reels taken away in turn (251 cases, its beat holding the shot before): one shot fewer
alone settles 80 with no look at all, 117 where the looks say yes. The rest have no time left beside them (beats of about 5 s).

## Weighed and not built

- A stop before the voice when photos are fewer than beats: 31 of the 35 finished Reels showed fewer than nine own
  photos. It would have stopped good runs and saved none of the six refused ones.
- A map as "general view" of a map topic under a named line: it would show the island under "it was no island".
- Weak duplicates as details: a part of a duplicate is a part of the photo it duplicates, which may be cut already.
