# FX-MOTION (pre-panel-10 fixes, 2026-12-04)

Base: int6 1de47495, branch claude/fx-motion. Real inputs only: the Richat dev run (map beat 2, 3.533 s) and the
Memnon dev run's then-and-now photographs (then_0, now_0_5; unregistered pair, as on the board).

## F01: a graphic's words are read on its beat

`src/graphic_timing.py` (new). Every map, route, timeline (both renderers and the dense one), number card and
scale drawing writes `<clip>.timing.json`: each text item's start, landing and characters, and `settle_s` (the
last landing). `fit(record, seconds)` reads with the house model (`end_card.reading_need`, 17 cps from
`tok("motion.caption_cps")`) plus a 1.2 s rest after the last landing, and decides:

- as designed: the clip plays as drawn;
- retimed: only the build [0, settle_s] plays faster, by the least factor, never more than 2.0x;
- short: the planner moves the cut after the graphic later onto a word's start
  (`scene_planner.fit_graphic_beats`), while the next shot keeps MIN_BEAT and is not a graphic.

The composer applies `retime_filter` (setpts, picture only; the narration is untouched) and writes every
decision to the composition record (`graphic_timing`).

Measured on the Richat map beat (`f01_measurements.json`, `f01_richat_map_beat_before_after_half.jpg`; top: as
shipped, bottom: after; one tile every 8 frames):

| | beat | build speed | site plate fully on | scale figures on |
|---|---|---|---|---|
| as shipped | 3.533 s | 1.0 (trimmed) | 0.58 s | 0.33 s |
| after | 4.477 s (cut moved 0.944 s later, onto a word) | 1.99 | 2.99 s | 2.87 s |

At 3.533 s even a 2x build leaves the reading 0.935 s short (42 characters land together at 2.95 s), so the planner
step is needed. The next beat (photo, 4.834 s) drops to 3.890 s.

## F03 (round 2, lander ruling 2026-12-04): names up long enough to read, and a held name in every opening

The round-1 rule (hold or never appear) is replaced.

- A name the zoom cuts is drawn only when it stays up for at least its own reading time at the fastest build:
  `transient_frames` = SPEED_MAX x (characters / 17 + 0.3 s fade).
- Where no frame-drawn name holds through the zoom, the home's name, which is named at rest, is shown from the
  opening (`opening_name`). On the travel it sits at the map point of its resting place, so it moves with its own
  land and arrives exactly where it rests. It starts on the first frame from which every later travel frame keeps
  its box on the home's fill and inside the text box, at the 4.5:1 gate.
- The result is recorded in layout.json "opening_name".

Measured on four sites, 9:16, plan only (`names_measure.py` in the scratch folder):

| site | wide-view names (s up at 1x) | held through the zoom |
|---|---|---|
| Richat | none (PORTUGAL 0.40 and MALI 0.47 were under their floors of 1.57 and 1.10 s) | MAURITANIA from 0.63 s (min 5.88:1, 0 % off its fill) |
| Derinkuyu | Syria 6.0 (held) | Syria |
| Stonehenge | Ireland 1.80 (floor 1.43) | none: the home's name is set outside its fill at rest |
| Memnon | none | EGYPT from 0.63 s (min 5.48:1) |

Before 0.63 s the home's name fails the gate on the wide frames (Richat 1.16:1, Memnon 3.94:1 at 0.60 s), so it
starts there. Stonehenge is open: see the handback.

## F04: reverted (the reviewer's REJECT)

The then_now change, its crop-site registry line and its test were reverted to the base. The board labels its
unregistered stand-ins, and the band on registered pairs waits for a ruling.
## F15: the video check and islets

`video_qa.SYSTEM` now states that a map draws every island as land, so the check does not report it as a stray
mark. It is still told to report any mark that is not land, with open-ended examples that include "a bar, tick or
line standing without its words". Note: the Richat
flag ("a stray mark resembling a T or minus sign, upper-left ocean, 0:04-0:07") matches the scale bar drawing in
without its figures on that too-short beat (F01), not the islets.

## F01 round 2: one real compose_video (Richat dev run inputs, read-only; output in scratch)

The graphic clips were copied to scratch with records built from their own contrast sidecars. The planner then ran
on the real words: the map's cut moved 1.339 s later (the first word start that covers its 0.968 s shortfall), and
the number card's moved 0.153 s later. The composer then fitted (`f01_round2_compose_result.json`):

- map 4.90 s: retimed x1.52;
- timeline 5.167 s: retimed x1.65;
- number card 3.50 s: as designed.

No composer row reads "short".

Measured on the delivered master, from when each box settles (within 6 grey levels of the beat's settled frame) to
the cut (`f01_round2_compose_holds.json`):

| graphic | item | as shipped (dev master) | this render |
|---|---|---|---|
| map | site plate | 0.58 s | 2.93 s |
| map | scale figures | 0.33 s | 2.73 s |
| map | country | (with the plate) | 2.97 s |
| timeline | last event (2022, NAMED GEOLOGICAL HERITAGE SITE, 53 YEARS LATER) | 0.6 s (lands at 4.56 s of 5.153) | 2.53 s |
| number card | figure | 2.34 s | 2.67 s |
| number card | words | 2.34 s | 2.93 s |

Strip: `f01_round2_compose_map_beat_half.jpg` (the master's map beat, every ninth frame). The clip is the dev run's
own, rendered before F03.

F03 round-2 strip: `f03_round2_richat_opening_half.jpg` (Richat 9:16 re-rendered on this branch, the dev run's own site
point, frames 0-3.0 s, every sixth frame). There is no PORTUGAL or MALI flash. MAURITANIA enters at 0.43 s (min
5.36:1, 1.2 % of its box off its fill) and rides its land to its resting place. The plan-only table above used the
reviewer's site point, so its entry time (0.63 s) differs slightly.
