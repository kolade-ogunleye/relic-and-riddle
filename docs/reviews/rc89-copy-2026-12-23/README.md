# rc89 lane "copy": US units in Reel scripts, the "inhabited by" gap, a trace that follows its narration (2026-12-23)

Base v1.0.0-rc88 (2e1bebbd), branch claude/rc89-copy. Measured on the committed fact sheets and scripts, the read-only
production sample (34 runs, 68 payloads, 2026-10-24 to 11-06; counts and short quotes only) and rc88's development run
of Derinkuyu. No model, network or paid call was made: what a model does with the new instructions is not measured here.
Runs in both modes: production's `main.py daemon` and development's `main.py bot` write scripts with this code.

## A. Reels in metres only

Root cause. The writer had two orders that cannot both be kept: "US units first" (the house rule, and the operator's
note) and "do not derive new figures" / "only measurements that exist in the facts" / "Do not convert units" (writer,
reviser, documentary). With a sheet in metres the safe reading is metres only: "approximately 85 meters", with a first
number card of "280 ft" refused because the narration never said 280. Two more faults sat behind it, found by applying
the rule to real payloads in code:
- "about 280 feet" for 85 m (278.9 ft) was not a faithful conversion for unit_trace ("280" may be to the ten), so the
  checking model was left to judge the arithmetic, as with the Obelisk before rc88;
- a US figure on a slide was withheld at draw time unless the narration said it too (the gate's evidence held the facts
  in metres only), and a size in inches followed by its dimension ("5.1 IN ACROSS") was read as a bare 5.1, so it was
  always withheld.

What changed
- src/unit_trace.py
  - `us_figures` / `us_figure`: each metric measure of a sheet with its US figure, or the reason there is none. The
    figure is the roundest one the fact check itself accepts, said as the fact says it ("more than 830 square miles"),
    with "about" where a flat fact's rounding needs it. A fact's own US figure ("44 meters (144 feet)") is used first.
  - `us_note`: the one rule (`US_RULE`) and the list, given to the writer, the reviser (which is also the length,
    repeat, opening and caption editor), the copy and Story editors, the graphics planner and the documentary's outline,
    acts and retitle. The three "never convert" rules in script_engine now name that list as the only converted figures.
  - `faithful`: a figure said as an approximation or a limit may be a coarser rounding (`_rounded`): correctly rounded
    at its own last digit, at most 1 % off, or 2 % inside half a step of the fact's own rounding; a limit stays true; a
    span keeps two ends. A flat "280 feet" for 85 m is still refused.
  - Read whole: number words to twelve ("two kilometres"), "16.5 centimeters by 13.2 centimeters" as two measures, a
    second span ("between 178 and 186 miles, or 287 and 300 kilometers").
  - `in_fact_units`: "about 280 feet, or 85 meters," is shown to the checker as the fact's figure once.
  - `with_us`, `in_brackets`: the draw-time evidence (figure_gate, visual_engine) holds each fact in its US figure too,
    and reads a pair said aloud as the bracketed pair it already knew (also typography.spoken_units). The hedge a cover
    borrows from the evidence still comes from what the run states first; the converted fact only when nothing else does
    (the first build broke this: "OVER 830 SQUARE MILES" was withheld, caught by tests/test_figure_hedge_gate.py).
  - A figure that needs "about" is asked for in the body only: the hedge rule (QF-16) flags it in the first sentence, the
    payoff and the loop, and its repair would have cut the "about" and left a figure the checks refuse.
  - `metric_only`: the advisory check, shown by trace_check.copy_check_note on the review card.
- src/figures.py `_dimension_ends`: "IN" before ACROSS, IN DIAMETER, or a closing WIDE / DEEP / TALL is inches.
- main.py: the documentary script's checkpoint also covers unit_trace.py (rc88 integration review, N2).

How each surface says it
| Surface | Form | Why |
|---|---|---|
| Narration | "about 280 feet, or 85 meters," once for the main measure; after that, and for lesser measures short of room, US alone | the voice drops brackets, so a bracketed metric figure would be lost |
| Captions, slides, stories, comment | "about 280 feet (85 m)", or US alone where room is short | print reads a bracket |
| Number card | "About 280 ft (85 m)" within 22 characters, else US alone | the card may say only what the narration says |
| Titles, covers | US alone, with its hedge | the headline rule |
| Scale graphic | the US number, in ft | it draws the metres itself |

Already-US facts, years, ratios, angles: no line, nothing to do. Ranges: both ends to one step. Disputed facts: the
hedge covers both figures. Temperatures: by the same rule ("about 2,200 degrees Fahrenheit" for 1,200 °C).

Measurements
- Committed sheets: 61 metric measures, 57 with a US figure and 4 with a reason (a side of "3 by 2.8 metres" and of
  "23.5 by 16.2 by 5 centimeters", "70 nanometers", a bare "720 tons").
- 2,632 generated facts (14 units, 47 values, 4 ways of saying them): every ready figure is accepted by `faithful`; the
  largest error is 2.9 % ("1.5 square miles" for 4 km², within rc88's own exact rule). 21 have no faithful figure (3
  cubic metres, 4 litres, 3 grams, 2 km/h, and their hedged forms) and say so.
- rc88's six wrong roundings stay refused in every wording tried ("", about, roughly, over, up to, nearly).
- The rule applied by code to all 34 runs' copy: 6 narrations change, by 3 to 6 words. At each run's own pace that
  is 45.2 to 51.9 s (42 s minimum, 52 s ceiling); none falls short, and the shortest margin is a 114-word draft that was
  already 50.6 s. No new finding from the number, card, headline, drawn-figure, told-story or repeat checks but one
  (the inches fault above), now fixed. Word budget and windows are unchanged; a length edit is told to cut a lesser
  measure's metric figure before any fact, and never a US figure.
- Notes: 21 of 73 payloads (68 sample, 5 committed) get a "metric only" note; each names a real metric-only measure.

Existing approvals, stamps and bookings. For all 73 payloads, base against this branch: surfaces, public_fingerprint,
review_rules_fingerprint, card text, platform captions, Reel and Short fields, card copy, fact-review problem and drift,
number findings, slide and Story figure findings, the draw-time gate's result for cover, title, number cards and slides
(withheld and hedged figures included), drawn units and parsed figures are identical. Three differences, none
stored or signed: the copy-check note (advisory), the text the checker is shown for "roughly 280 feet" (2 runs, now 85
metres), and the reason given for the headline "280 FT" on 3 Derinkuyu runs (it was refused as unsigned, it is still
refused, now for its missing hedge). No signing key is available here, so signed stamps themselves were not verified.

## B. "Inhabited by the Olmec" on a fact of influence

Root cause. A fact supported "X lived there" when it held X's name and any place word anywhere: "The Zapotec city shows
Olmec influence" has "Olmec" and "city". A second gap: a people named only as a fact's first word ("Olmec art
inspired ...") was not taken for a name, so nothing was checked.

What changed (src/trace_check.py). `_says` asks one sentence of a fact to tie the people to it: they did it, it was done
by them, the place is theirs, or its inhabitants were they. A word of contact (influence, style, trade, art, contact,
visit, resemble ...) between them, right after the name, or before a place of theirs in the clause does not count, nor
does a clause about others ("the people who built it") or a passive ("the city was built"). `_named` reads a people that
opens a fact when a contact or group word follows. Still advisory; the note's words are unchanged.

Measurements: 13 wordings of "the Olmec lived there / built it" against 16 facts of influence, trade, style or contact:
208 of 208 noted (base: the operator's case is silent). 28 facts that do name
  who lived there or built it, in other words: 26 silent; the other two are a claim that is false ("built by Celsus" for
  "in memory of Celsus by his son") and a period used as a people (see Open risks). Payloads: 0 notes on
73 (base 0), from 8 attribution sentences. As that is few, every statement, hedge and quote of the committed sheets (1,272
texts) was also read as copy against its own sheet: 0 notes.

## C. The trace kept a replaced sentence

Root cause. The length editor answers with "target": "narration_script"; `_revise_surgically` then changes the narration
field alone (by design: a search of the whole draft would rewrite payoff_sentence), so sentence_trace kept the old
sentence. The run's log fits: "Length fixed by editing the draft: 113 -> 102 words". The model's edits are not
recorded, so this is read from the code and reproduced with a stub, not seen in the run itself. The ordinary path had the
mirror fault: its text replacement did reach the trace, and left a sentence replaced by another fact under the old
fact's id. A trimmed sentence and a dropped bracket also stayed in the trace.

What changed (src/script_engine.py). `trace_following` rebuilds the trace from the writer's own rows after every surgical
edit: unchanged sentences keep their row, a changed one takes the facts of what it replaced if it still says it (a shared
figure, or half its longer words), anything else has no row. The reviser and the trim use it, `_finalize` drops brackets
from the trace as from the narration, and the caption edits' two copies of the same step are gone.

## Tests

tests/test_rc89_copy.py: 117 tests; on the base 54 of them fail (every behaviour above) and 63 pass (cases that must not
change). pytest 9.2.0, -n 3, --dist loadfile, on the committed code (de050548):

| Set | Local | TZ=UTC0 |
|---|---|---|
| 55 files: every touched test file, and the importers about scripts, facts, units, figures, copy, length, documentary, with test_qf91_docs and test_ui01f_repost | 1677 passed | 1677 passed |
| 38 more importers that reach the changed evidence, figure or unit functions (covers, cards, carousels, maps) | 1247 passed, 4 skipped | not run |

331 test files import a changed module (figures, typography and script_engine are imported nearly everywhere). The other
238 were not run to the end: about four hours on this machine beside the other lanes. Full CI covers them. Lint ratchet
OK (one B905 fewer); pyright 0 errors.

## Deviations

- tests/test_rc88_unit_trace.py: "about 2.5 km²" for 618 acres (2.501) was refused and now traces; the flat "2.5 km²" is
  still refused. This is the widening the brief asked for.
- tests/test_qf150_caption_break_lint.py: one assertion removed, as the test replaces the reviser that now moves the
  trace; the same assertion runs on the real reviser in tests/test_rc89_copy.py.
- Files outside the brief's three: figure_gate, visual_engine, typography and figures. Without them the US figure would be
  asked for and then withheld from the slides.

## Open risks

- Only a real run can show: whether the writer uses the listed figures and says both units, whether the length still
  lands in one edit, how the voice reads "or 85 meters", and how a checking model takes a bracketed pair (shown as written,
  as in rc88).
- Dimension groups ("3 by 2.8 metres"), bare tons and nanometres stay as the fact says them.
- "short tons" is exact but stiff to hear; a bare "ton" is ambiguous, so it is not offered.
- Facebook text posts (src/fb_text_post.py) have their own writer and figure rules and are not changed.
- Attribution in other forms ("this Olmec city", "ruled by the Olmec") is still not read as a claim to check.
- "The walls date from the Byzantine period of construction" no longer supports "the Byzantines built the walls": noted.
