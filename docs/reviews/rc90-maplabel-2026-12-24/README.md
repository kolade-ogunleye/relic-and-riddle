# rc90 lane "maplabel": a region map's name is no longer painted over by "APPROX. LOCATION" (2026-12-24)

Base ba5679ab (rc90 integration). Affects both modes: production's `main.py daemon` and development's `main.py bot` draw
with this code. Older than rc90: the four operator runs of the Nazca map all show it.

## Root cause

A map drawn from its region's point (no pin, a gold disc) sets the site's name over the disc and "APPROX. LOCATION" between
them. The stack was laid out from the letters' boxes with 16 px between the two. What a label paints reaches further:

| | past its letters, 9:16 | 16:9 |
|---|---|---|
| the qualifier's known ground (its reach, then its feather) | 27 px | 35 px |
| a held plate under the site's name | 21 px | 33 px |

The qualifier is drawn after the name, so its ground covered the foot of the name's letters. (It is the known ground, not a
held plate, that did it on Nazca.) The same ground hid the top of the disc's rim. In 16:9 it was worse than it looked: the
covered name read under the contrast gate at every step, so the map was **declined**, and a documentary on such a topic had
no map.

## What changed (`src/graphics.py`)

- `painted_reach`: how far a map label may paint past its ink at any step of its treatment, its ground or its held plate.
- `area_label_rows`: the qualifier stands its painted reach off the disc, and the name stands both reaches off the
  qualifier. The places do not depend on the treatment, so a boosted label stays where it was.
- The label's box now holds both rows. The other names kept clear of the site's name alone, and the qualifier is the wider.
- The home's name keeps off the whole disc. Only its upper half was kept clear, and the disc is drawn over that name; the
  new test found TURKEY's first letter under the rim.

No contrast gate, type size, colour or wording changed. On Nazca the name now stands on even ground, where the unchanged
label ladder gives it ink type with no plate.

## Measured on painted pixels

Solid letter pixels of a label that a later drawing changes by more than 3 levels, on the resting frame, real map data:

| Region map | Before | After |
|---|---|---|
| Nazca 9:16 (the run's own map) | 1,077 of 3,117 | 0 |
| Nazca 16:9 | map declined | drawn, 0 |
| Alexandria 9:16 (Abukir Bay's point) | 2,188 of 5,905 | 0 |
| Alexandria 16:9 | map declined | drawn, 0 |
| Baltic Sea 9:16 (the Bothnian Sea's point) | 1,679 of 4,853 | 0 |
| Baltic Sea 16:9 | map declined | drawn, 0 |

With the qualifier forced to its boosted step (its held plate), Nazca in both orientations: 0.

Alexandria and the Baltic Sea are the other two approximate points in the development host's place cache. No
run here drew them as region maps: those two are the renderer on real coordinates, not a shipped map.

## The same class elsewhere

The same measure on the base, every label against everything drawn after it:

- 20 pin maps of 11 places from real runs (9:16 and 16:9 for nine of them): site, region line, country, neighbours, seas,
  pin, leaders: 0 px.
- The scale (comparator) drawings of the real runs, 5 facts in both orientations: 0 px. A sixth fact is declined on the
  base for want of a comparison.
- One route, Catherine Palace to Koenigsberg Castle, 9:16: 0 px. Its 16:9 form had not finished in the time.

Not built in the time: 10 more pin maps (British Museum, Colossi of Memnon, Meybod and Tongeren, and Las Medulas and Ouadane
in 16:9). There is no distance line on a map any more (the scale bar was removed).

Nothing else overlapped, so nothing else was changed. The changed code runs only for a region's point.
Five pin maps drawn again on the branch were to confirm it; the four that finished (Great Zimbabwe, Rapa Nui, Bijapur, Xi'an) are byte-identical.

Pictures, before over or beside after, half size: `nazca_t.jpg`, `nazca_w.jpg` and the others here.

## Test

`tests/test_rc90_maplabel.py` draws a region map in 9:16 and 16:9, as planned and with the qualifier boosted, and compares
every label's solid letters with the same label drawn alone on that frame. It also checks the disc's rim, and
`painted_reach` against the pixels a label really changes. It fails on ba5679ab.
