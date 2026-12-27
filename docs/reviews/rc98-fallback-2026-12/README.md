# rc98: no run ends for one line no photo can show (26 December 2026)

A development run (The Island of California) was refused by the Reel's photo coverage gate after its script, voice and
music: beat 10 held beat 9's map, 9.4 s on one photograph.

## Cause

- The set was not short of time: 46.0 s need eight shots of at most 6 s; the plan had ten (seven photos, two details, a
  graphic) on eleven beats. One line names a person and a map; no look found another photo that
  shows it, and the rules that keep a wrong picture out (no general view with an unknown view under a named subject, no
  detail chosen by looks alone, no crop beside its own photograph past 6 s) refused every filler, rightly: the maps left
  show California as the island the line says it was not.
- Every rung looked for one picture more. None asked whether the photos beside the line have time for its words. They
  had: 11.4 s of 12.

## What changed

`src/fewer_shots.py` (`recut`): the refused beat goes and the cut between the photos beside it moves, on a word. No
picture is added. A photo may stay on over the words after its line (a shot held on claims nothing), and may come in
early only for a line the light model says it shows, or for at most 1.5 s when nobody could look; never against a no.
The smallest change comes first; the hook, the graphics and an approved storyboard stay as they are.

The order in `main._settle_repeats` is now: a general view of the topic, then this, then a detail of another photo.

## Measured on the recorded development runs (no model, no network; a detail's look answered yes)

| run | refused for | rc97 | with this |
|---|---|---|---|
| Island of California | beat 10 held, 9.4 s | refused | goes on: one cut moved 1.1 s |
| First Emperor | beat 5 the opening again | goes on with a detail: a block of earth | goes on, one shot fewer, no detail |
| Dodecahedra | beat 8 as beat 7 | goes on with a detail | the same: no time beside it |
| Borobudur | beat 3 the opening again | refused | refused: no time beside it |

Every photo beat of 36 finished Reels taken away in turn (260 cases, its beat holding the shot before): this alone
settles 85 with no look at all, 126 where the looks say yes. The rest have no time left beside them (beats of about 5 s).

## Weighed and not built

- A stop before the voice when photos are fewer than beats: 31 of 35 finished Reels showed fewer than nine own photos.
  It would have stopped good runs.
- A closer part of the photo that shows the line but opens the video. Built, looked at, taken out: for Borobudur the only
  part unlike the opening is a tree, a lawn and a chain.
- An old map as "general view" of a map topic under a named line: the maps left show the island under "it was no island".
- Weak duplicates as details: a part of a duplicate is a part of the photo it duplicates, which may be cut already.
