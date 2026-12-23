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
  largest error is 2.9 % ("about 1.5 square miles" for 4 km²; a flat figure is within 1 %). 8 have no faithful figure
  (3 cubic metres, 4 litres, 3 grams, 2 km/h, flat or "about") and say so.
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

## Review round 1 (2026-12-23)

Where a number above differs, this section is the later one.

- R1. "nearly" and "almost" are now ceilings (`_BOUNDS`), and the 0.1 % slack on limits is gone: said with a limit word,
  a coarser rounding must be on the word's side of the fact. "nearly 10,000 feet" for 3,060 m, "almost 5 miles" for 8.1
  km, "nearly 200 feet" for 61 m and "almost 101 feet" for 30.8 m are refused, and the checker reads them as written;
  "over", "more than", "at least", "up to" and "just under" are held the same way. A conversion as fine as its fact stays
  within the fact's own rounding, as on rc88. `us_figure` offers a limit word only where it is strictly true. To keep a
  limit true it may use a third digit ("over 19.6 feet" for over 6 metres).
- R2. Root cause as the review found it: a Story's kicker and lines run into its body, and an adjective or a group before
  the verb was read as a people. `_CAPITALS_RUN` drops a run of capitals before the sentence, clauses after a colon are
  read alone, and `_people` drops all-caps words, adjectives and group words from a name. On 202 payload files (68
  production, 134 development, each against every sheet of its topic): 0 notes. The same scan on 0598a8d6 finds the
  review's 3 runs (6 files). 208 of 208 influence cases are still noted.
- R3. `_same_claim`: a shared figure counts only as a measure (in either unit) or as two numbers, and only beside a shared
  real word; else half of the new sentence's words, and no other figure in place of the old one. In doubt, no row.
- R4. A flat ready figure is within 1 %; otherwise it is said with "about" ("about 1,600 feet" for 0.5 km: 1,640 would be
  finer than the fact allows).
- One unit style: a fact's own "25 mi" or "2.6-inch" is given as "25 miles", "2.6 inches".

Ready figures that changed on the committed sheets (none was a flat figure more than 1 % off):

| Fact says | Was | Is | Why |
|---|---|---|---|
| more than 10 meters | more than 33 feet | more than 32.8 feet | R1 |
| slightly over 33 centimeters | slightly over 13 inches | slightly over 12.9 inches | R1 |
| almost 50 kilometres | almost 31 miles | almost 31.1 miles | R1 |
| nearly 1,090 tonnes | nearly 1,200 short tons | nearly 1,210 short tons | R1 |
| nearly 1,090 tonnes to 1,168 tonnes | nearly 1,200 to 1,300 short tons | nearly 1,210 to 1,290 short tons | R1 |
| over two kilometres | over 6,500 feet | over 1.24 miles | R1, a third digit |
| 40 kilometres (25 mi) | 25 mi | 25 miles | style |
| 6.5-centimeter (2.6-inch) | 2.6-inch | 2.6 inches | style |

The 73-payload comparison with the base is unchanged: fingerprints and every published or drawn field identical, the same
three differences.

Tests on 9b769fcc (-n 2, --dist loadfile): the 55 core files, 1706 passed locally and 1706 with TZ=UTC0. The 38 further
importers above were not run again after these fixes, and 238 are still left to CI. Lint ratchet OK, pyright 0 errors.

## Round 2 (2026-12-23): figures that are said aloud

Ruling: "over 19.6 feet" is true but nobody says it. The third-digit exception of round 1 is removed. For a fact with a
limit word `us_figure` offers, in order: a two-digit figure strictly true of the word ("more than 830 square miles"); the
two-digit figure with "about" ("about 20 feet" for over 6 metres); only then more digits ("nearly 174 square miles").
The metric half keeps the fact's words: "about 20 feet, or just over 6 meters". The checker is shown the fact's own limit
for such an "about" figure; "over 20 feet" (19.7) is shown as written, and the draw-time gate withholds it
(`false_limit`), as its evidence now signs "about 20 feet". A metric half said flat ("or 6 meters") is left for the
checker.

| Fact says | Round 1 | Round 2 |
|---|---|---|
| more than 10 meters | more than 32.8 feet | about 33 feet |
| slightly over 33 centimeters | slightly over 12.9 inches | about 13 inches |
| almost 50 kilometres | almost 31.1 miles | about 31 miles |
| nearly 1,090 tonnes | nearly 1,210 short tons | about 1,200 short tons |
| nearly 1,090 tonnes to 1,168 tonnes | nearly 1,210 to 1,290 short tons | about 1,200 to 1,300 short tons |
| at least 30 kilometres | at least 18.6 miles | about 19 miles |
| over two kilometres | over 1.24 miles | over 6,500 feet |

Deviation: the ruling's "about 1.2 miles" for over 2 km is 3.4 % off (1.243 miles), past the 2 % for "about" and past
the 3 % number check, so a script saying it would be refused. "over 6,500 feet" is a true two-digit limit.

One limit word may cover both figures ("more than 6.6 short tons, or 6 tonnes").

Measured again: the 73 payloads as before (both fingerprints and every published or drawn field identical; the same three
differences); 0 who-lived-there notes on 202 payload files; 2,632 generated facts, 0 bad figures, 16 with none (3 cubic
metres, 4 litres, 3 grams, 2 km/h, each said four ways). The rule applied by code to the 34 runs brings no new finding;
the Obelisk narration now gains 7 words (6 before), an estimated 49.3 s.

Tests on 93b5b7f2 (-n 2, --dist loadfile): the 55 core files, 1714 passed locally and 1714 with TZ=UTC0. The 38 further
importers were last run on the first build. Lint ratchet OK, pyright 0 errors.

## Round 3 (2026-12-23): a limit is true of its fact everywhere

- R5. `faithful` asks `_true_side` of every conversion, the exact ones too. "over 6,600 feet" for over 2 km (6,562),
  "more than 3,300 feet" for more than 1 km (3,281), "over 3,300 feet" for 1 km and "more than 33 feet" for more than 10
  m (32.8) are no conversion: the checker reads them as written, and slides, cards, covers and headlines refuse them.
- R6. `untraced_numbers` (every published surface, the acts of a documentary too) refuses a limit that is false of a fact
  (`false_limits`) and names what to say: "narration: over 20 feet is not true of the fact (over 6 metres); say about 20
  feet instead". One test per surface kind and case, and the figure asked for passes at once. The headline rule says it too.
- The refusal has a margin, `LIMIT_SLACK` (0.25 %). Without it the check refused two real Reels (4 of 202 payload files):
  "almost 31 miles" for almost 50 km, which is 31.07, 0.2 % off. Such a figure is not refused by code and not rewritten
  for the checker, and `us_figure` never offers it. The smallest named case (6,600 for 6,562) is 0.58 % off.
- A word that points the other way ("up to 20 feet", "nearly 20 feet" for over 6 metres) is false on every surface.
- "about 6.6 short tons, or 6 tonnes" for over 6 t is shown as "about 6 tonnes, or 6 tonnes": its flat half never looks as
  if it kept the limit.
- CI's failure on 0a0fa8a8 was a test that read the source of the two graphics-planning calls. Both do carry the hedges
  (followed by the units block); the test now reads the prompt that reaches the planner, on either writer and either path.

Proof that nothing real is refused: 202 payload files (68 production, 134 development, each against every sheet of its
topic), 147 limit figures read, 0 refused, 0 headline findings. Every ready figure of every committed sheet, alone, with
the fact's words aloud and in brackets: 0 refused (tests/test_rc89_copy.py).

The 73-payload comparison with the base is as before; 2,632 generated facts: 0 bad figures, 16 with none.

Tests on 409391d4 (-n 2, --dist loadfile):

| Set | Local | TZ=UTC0 |
|---|---|---|
| 55 core files | in the row below | 1789 passed |
| the same with 14 more figure, card and Story files | 2139 passed | not run |
| the 312 tests in 153 files that read source text (getsource, or a .py file opened) | 345 passed, 6 skipped | not run |

The rest is left to CI. Lint ratchet OK, pyright 0 errors.
