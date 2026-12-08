# The map scale bar removed (lander ruling, 2026-12-08)

Branch `claude/rc-maps`, based on `72364944`. This replaces the two earlier rounds of this folder (the bar rebuilt as
a two-sided ruler, D-14), which the lander withdrew.

## Why

- The bar was our own addition in the brand overhaul of 2026-10-29. No operator or platform asks for it.
- A viewer of a 50-second short has about four seconds on a locator map and does not read a ruler. The home's fill,
  the place's name and the zoom from the wide view already say where the place is.
- At continent zoom a bar holds true at one latitude only.
- It blocked every map run through the video check (the Nazca dev run of 2026-12-07 read "200 KM = 60 MI" three
  times), and after three rounds it still needed omissions and fallbacks.
- Where a distance matters, the narration says it.

## What changed

- `render_map` and `render_route` draw no bar, measure no bar figures and write no `.scale.json`. Their `narration`
  argument chose only the bar's unit, so it is gone too. The route's layout search tries the globe's corners and
  sizes only.
- Every function, constant and record that only served the bar is deleted (the list is in the commit message). Kept:
  `_km_per_deg` (the route's great-circle reach), `typography.spoken_system` (the figure gate) and the figure gate's
  `scale`/`scale_secondary`/`scale_bar` names (older runs' contrast records still carry them).
- Old runs' `.scale.json` files stay on disk; nothing reads them.
- D-16 stays, general: a graphic is never dropped whole, a redraw that changes nothing takes its fix back, the
  withheld parts are cleared when the render loop ends, and a repair pass never renders an unchanged span again. The
  scale bar was its only known fix, so `GRAPHIC_FIXES` is empty today.

## Before and after (real run data)

Each topic's latest run: its place, rendered with `72364944` (before) and with this branch (after). The last frame is
shown at half size; the before bar is boxed.

| frame/topic | run | before | after |
|---|---|---|---|
| 9:16 Nazca | `run_nazca_lines_runway_paradox_1796698298` | 200 KM / 60 MI, keepoff-ul (labels from the zero end) | no bar, no `.scale.json` |
| 9:16 Trepanation | `run_trepanation_miracle_1792995462` | no bar (omitted, recorded) | no bar, no `.scale.json` |
| 9:16 Richat | `run_richat_structure_sahara_eye_1796358116` | 200 KM / 60 MI, ul | no bar, no `.scale.json` |
| 16:9 Amber | `run_amber_room_heist_1792805842` | 100 KM / 40 MI, keepoff-ll | no bar, no `.scale.json` |

The longest horizontal run of the bar's line colour (`brand.SCALE_LINE`, within 10 per channel) on the last frame
goes from 95, 89 and 192 px (Nazca, Richat, Amber) to 30, 29 and 29 px: those are glyph strokes, not a line.
Trepanation measures 27 px before and after, as it had no bar. Every record is in `measurements.json`.

## Files

- `916_<topic>.jpg`, `169_amber_room_heist.jpg`: the before/after pairs.
- `measurements.json`: each run, the before bar and box, whether a `.scale.json` was written after, and the line-run
  measure.
