# rc88 lane: planner (2026-12-22)

Three defects that set topics aside on production: a faithful unit conversion refused by the fact checker
(Unfinished Obelisk of Aswan, 21 Dec), a held shot the Reel gate refuses while unused photos of the topic were left
(Amber Room, 22 Dec; Hal Saflieni and Borobudur the same class), and a short Wikidata name that
polluted the photo search (Baiae, 22 Dec). Base v1.0.0-rc87 (40d9081c). One commit per defect.

## A. Fact checker refuses faithful unit conversions

### Root cause

- The writer is told to convert: `src/script_engine.py:86` (SYSTEM) "give measurements in US units first with metric
  in parentheses", and `:301` (graphics) "US units first". The copy said "between roughly 137 feet and 138 feet"
  (narration), "roughly 137-138 ft" (slide, scale graphic) for a fact of "between roughly 41.75 metres and 42 metres".
- The deterministic layer already allows a conversion: `src/fact_sheet.py:253` `_number_supported` (metric/imperial,
  +-3%), so `trace_check.untraced_numbers` passed 137 and 138.
- The model layer judged the arithmetic: `src/trace_check.py:401` sends the published text as it is
  (`package = _package(pairs)`) to the checker (`:424`), whose instructions (`SYSTEM`, `:44-64`) say nothing of
  conversions and, for headlines, "never a rounded or derived figure the facts do not state". It refused the
  conversion as "a derived/rounded figure in feet ... not stated in the fact sheet". An earlier Obelisk run in the
  production sample carries the same figures ("137 feet (41.75 m) and 138 feet (42 m)", graphic "roughly 137-138
  ft"): the verdict on a conversion was the model's, run to run.

### Decision

Keep the writer's US-units-first instruction (the audience is primarily the United States: `script_engine.py:86`) and
take the conversion away from the model: a conversion is decided in code.

### What changed

- `src/unit_trace.py` (new): `measures` (a figure with its unit; spans "137-138 ft", "137 to 138 feet", "between 41.75
  and 42 metres", "137 feet and 138 feet"), `faithful` (the rule below), `in_fact_units` (the copy with each faithful
  conversion written as its fact's figure, in the fact's own words), `as_published` (a reported claim in the
  published words again). Kinds: length, area, volume, mass, temperature, speed; any two units of one kind. Never a
  bare "ton" (short or metric is not said), "in", "l" or "g".
- `src/trace_check.py`: `check`, `check_act` and `evidence_check` show the checker the copy in the fact's units and
  report claims as published (`_as_published`). The checkers' instructions are unchanged, so
  `fact_evidence.review_rules_fingerprint` is unchanged and no review stamp is invalidated.

Rule (`faithful`, as amended in fix round 1): same kind, another unit, as many ends as the fact (a span for a span);
each end equals the fact's end converted, rounded to the copy's step (an integer's trailing zeros read as possibly
no digits: "140" may be to the ten); the copy's step (its coarsest end) is no coarser than the fact's step converted
(a span is stated to its coarsest end); and no end has more than one significant digit more than its fact's end.

| copy | fact | traced | why |
|---|---|---|---|
| between roughly 137 feet and 138 feet | 41.75-42 m | yes | 136.98 -> 137, 137.80 -> 138; step 1 ft <= 1 m (3.28 ft) |
| roughly 137-138 ft (slide, graphic) | 41.75-42 m | yes | the same |
| 140 feet / roughly 140 ft | 41.75-42 m | no | one figure for a span |
| 137-140 ft | 41.75-42 m | no | far end 137.80, not 140 |
| 130-140 ft | 41.75-42 m | no | over-rounded: a 10 ft step |
| 150 feet | 41.75-42 m | no | wrong |
| 137 feet | 41.75 m alone | no | stated to the centimetre; 136.98 feet traces |
| 2,192 °F | 1,200 °C | yes | |
| 280 feet | 85 m | no | 278.9 ft (the paired form "280 feet (85 m)" is left as written: the fact's figure is there) |
| 137.8 feet / 137.795 feet | 42 m | no | finer than the fact (fix round 1, R2); 138 feet traces |
| 328.08 feet / 1.6093 km | about 100 m / 1 mile | no | finer than the fact; 328 feet / 1.6 km trace |

### Tests

`tests/test_rc88_unit_trace.py` (36). With a checker that refuses any figure in feet (production's verdict), on the
base tree `check` fails with production's two refusals of the narration and slide, and `check_act` with the act's;
both pass on the lane. The wrong conversions (140 ft, 150 ft) stay refused on both.

## B. A held shot the Reel gate refuses while unused photos were left

### Root cause

`src/scene_planner.py` (base line numbers): when no photo shows a line and holding the previous shot would be refused
by the Reel gate (`_hold_refused`, `:1096`), a declared stand-in is asked for (`_stand_in`, `:1040`, `:1414`). For a
named-subject line or one of unknown class it admits only an exterior view or a plan (`:1438`, the 2026-12-18
ruling: never an inside view that could pass for the very thing named). Otherwise the previous shot is held
(`:1056-1060`, "the previous shot ... is held") and the gate (`reel_photo_coverage`, also run by
`graphic_repair.passes_gate`) refuses the plan: a repeat and a hold over `REEL_PHOTO_HOLD_MAX`.

The Amber Room is a room. Its 18 photos (the read-only production sample's set, records read with
`_stand_in_view`) are 6 inside views and 12 details; none an exterior or a plan, so no stand-in could exist for
"soldiers of Nazi Germany's Army Group North dismantled the entire" or "Royal Air Force bombing in August 1944
struck": two holds, two repeats, the run failed. Neither line names anything the set's photos show.

### What changed

- `_stand_in`: for a named-subject or unknown line an inside view of the topic's own may stand in too, ranked after
  every exterior view and plan, when no record of the photo set names anything the line names beyond the topic's own
  name (`_set_names_line`: title, photo-review reason, look, description, against `line_names`). An inside view can
  then pass for no feature of the site. A line that names one keeps the 2026-12-18 rule (Hal Saflieni: "the Holy of
  Holies" is named by the set's own records, so no inside view stands in; `test_stab_standin` unchanged). Details,
  unknown views, text in the picture, rights gaps, another named feature or structure: never, as before.
- `_stand_in(kept_for=...)`: a photo fetched for another beat's line (`line_beat`) is never taken as a stand-in (the
  wider allowance first took one in `test_stab_standin`'s fruitless-beats test; the fix covers the exterior case too).
- A hold the gate will refuse is marked on its `unshown` row (`hold_refused`: `thin` when no unused rights-clean photo
  of the topic is left, `no_stand_in` when some are left but none may stand in; `_unused_own`).
- `coverage_refusal(gate, fit, held)`: the run's failure says why. `main.py` raises it in place of the inline
  message (one line). `hold_for_short_pool`'s report carries `available`.

Messages: unchanged when no hold was refused. Thin set: "Reel photo coverage: ... The photo set is too thin (5
distinct photos for 8 photo beats): no unused photo of the topic was left for “...”. Add distinct photos or revise
the storyboard before rendering." Otherwise (fix round 1, R4) what the photos left are: "Unused photos of the topic
are left, but none may stand in for “Sunlight during the winter solstice illuminated the facade…”: 2 show text, 1 is
a detail or close-up, 1 could be taken for what the line names, 1 is an inside view, and the line names a part of
the site."

16:9: no plan gate (`_hold_refused` is False), so no stand-in is asked for and the previous shot is held as before;
a short pool's repeats are joined by `hold_for_short_pool`. Unchanged (`test_a_landscape_video_is_unchanged`).

The gate is unchanged. The stand-in is the declared `STAND_IN` tier: the card says "general view in place of a
matching photo", the video check is told and still blocks a finding that it could be taken for what the line names.

### Measurements

Production's Amber set (18 photos; plan taken as the set's first 8 photos, as production's own plan is not in the
sample): beat 4 takes photo 11 in the set's order, "Reconstructed Amber Room IMG 6182 15", and beat 7 photo 10,
"20230518 Reconstructed Amber Room 02" (both inside views), for a named subject and for an unknown class alike; `_set_names_line` is False for both
lines.

### Tests

`tests/test_rc88_reel_context_shots.py` (8): the Amber-shaped plan (8 photo beats and a graphic, 18 photos, two
unmatched lines; named subject and unknown) passes `reel_photo_coverage` with 0 repeats and 0 long holds; a 5-photo
set for 8 beats still fails, with the thin-set message; Hal's line keeps the ruling and its failure says photos were
left; an exterior view still comes first; 16:9 unchanged. 7 of 8 fail on the base (the 16:9 test passes on both).

## C. Ambiguous Wikidata names pollute the photo search

### Root cause

`src/photo_queries.py` (base): `_page_names` (`:518`) takes the item's English label first, then the page, then the
native and official names. For the page "Baiae" production's label was "Baia" (subject_derived names ["Baia",
"Baiae"]): "Baia" was searched first, and `subject_keywords` (`:398`) drops a keyword that contains another, so the
keyword "baiae" gave way to "baia". The proposal's own keyword "baia" did the same through `:394` even with the
label "Baiae" (measured below). A title keyword is a substring test: "baia" admits Baia Mare, Baia Sprie, Santa
Baia, Vitor Baia, Baia do Sancho.

### What changed

`photo_queries.truncation(text, names)`: one word that begins a longer word of the subject's names and is shorter
than a stem may be (`STEM_MIN`, 6 letters: the rule the stems already keep, "trepan", "dodecahedr"). Such a name is no
name of the subject (`_page_names`; the page itself always is), is never searched bare (`_named_spec`), and a
proposed keyword that is one is not kept (`subject_keywords`). Qualified searches that hold it ("Parco archeologico
sommerso di Baia") stay. `/photos N subject` re-derives a stored spec, so production's Baiae spec is cleaned by the
operator's command (`with_subject_page`; tested).

Deviation from the brief: the page title is not put before the label in general. The label stays first where it is
specific: it is often the article's real title where the page given is a redirect ("Mausoleum of Qin Shi Huang" for
"Mausoleum of the First Qin Emperor", whose first search and shot plan `test_b1209_photo_search` pins). Dropping the
non-specific name makes the page first exactly where it matters (Baiae).

### Measurements

Offline re-spec (`new_topic_spec` with recorded Wikidata answers) of the 23 operator-approved sets
(`tests/fixtures/b1209_l5_photo_sets.json`) and the rc87 production shapes, base vs lane (names, every query,
keywords, first shot, kept titles admitted):

| specs | unchanged | changed |
|---|---|---|
| 23 approved sets | 23 | 0 (304 kept titles: admitted counts identical) |
| Iron pillar of Delhi | 1 | 0: queries "Iron pillar of Delhi", "Qutb Minar iron pillar"; keywords pillar of delhi, iron pillar, qutb |
| Las Médulas | 1 | 0: queries "Las Médulas", "Ruina montium gold mine Spain"; keywords medulas, ruina montium |
| Baiae (label "Baiae") | 0 | keywords baia -> baiae |
| Baiae (label "Baia", production) | 0 | names Baia, Baiae -> Baiae; first query Baia -> Baiae; keywords baia -> baiae; shot plan "Baia overview" -> "Baiae overview" |

Names dropped across the 23 sets: none (every label, native and official name kept). Dropped: "Baia" only. No
correct subject term lost in the sets; for Baiae a Commons file titled with the Italian "Baia" alone (no "Baiae") is
no longer admitted by keyword (open risk below).

### Tests

`tests/test_rc88_photo_aliases.py` (12; 11 fail on the base, the 23-set guard passes on both).

## Fix round 1 (independent review: MERGE-AFTER-FIXES; the lander's rulings R1-R7)

| ruling | change (file: what) | evidence |
|---|---|---|
| R1 | `src/trace_check.py`: `check` shows the writer's sentence trace, and `_edit_context` (the `<checked_copy>` of an edit check and of `evidence_check`) the unchanged copy, in the fact's units (`unit_trace.in_fact_units`) | the reviewer's probe (`st_probe.py`): the sentence trace said "137 feet and 138 feet" -> now "41.75 metres and 42 metres"; tests with a sentence trace and an edit check whose fake checker refuses feet anywhere in the prompt: fail on 9f7f9667, pass |
| R2 | `src/unit_trace.py` `faithful`: no end with more than one significant digit more than its fact's end; `over_precise` names such a figure | "137.8 ft", "137.795 ft" (42 m), "328.08 feet" (about 100 m), "1.6093 km", "1.609 km" (1 mile), "6,614 pounds" (3 tonnes) no longer trace; 138 ft, 328 ft, 1.6 km, 6,600 lb do |
| R3 | `src/trace_check.py` `untraced_numbers` reads `unit_trace.number_verdicts`: a faithful conversion is in the sheet in every kind; a figure finer than its fact is refused ("... is stated more finely than the fact sheet states it") | reviewer's cases end to end (`check`): 10,764 sq ft for 1,000 m² passes; 6,614 lb for 3 tonnes is refused as finer than the fact (R2; 6,600 lb passes); 2,192 °F, 26.4 gal, 40.2 km/h pass; 137.8 ft refused. Real data: the number check's findings on the 34 sample runs (committed sheets plus reference facts) are identical before and after (6 findings) |
| R4 | `src/scene_planner.py`: `_stand_in(why=...)` counts why each unused rights-clean photo of the topic's own was refused (`STAND_IN_REFUSALS`: a detail or close-up, no view on record, text in it, a plan, an inside view while the line names a part of the site, could be taken for what the line names, found for another beat's line); `coverage_refusal` says them (`_refusals`) | the reviewer's case (plan shows every inside view, only details left): "...: 11 are details or close-ups; nor for “Royal Air Force bombing ...”: 12 are details or close-ups."; counts equal `_unused_own` |
| R5 | `src/scene_planner.py` `_line_names_a_part`: an inside view stands in only when the line itself names no part of the site: no part word (`_PART_WORDS`, closed: chamber, shrine, hall, gallery, room, ...; a word of the topic's own name excepted) and no part by name ("the Holy of Holies", a quoted name), as well as no set record echoing what it names | the reviewer's Hal probe (no record names the Holy of Holies, one generic inside view left, no exterior or plan): held, the refusal says "an inside view, and the line names a part of the site"; fails on 9f7f9667. "Its builders left no written record." still takes the inside view. Sample re-run (16 sets, 198 tries, the reviewer's `standin_sets.py`): 6 change against base, all Amber (8 before R5: "soldiers dismantled the chamber" now holds), all "Reconstructed Amber Room IMG 6182 15" |
| R6 | `src/photo_queries.py` `_named_spec`: the page's own name is always searched (`q == page or not truncation(q, names)`) | Ur (native "Urim"): queries ['Ur', 'Urim', 'Ur ruins'] as on base (9f7f9667: ['Urim', 'Ur ruins']); Troy/Troya the same |
| R7 | `src/unit_trace.py` `measures`: a sign is read ("-30 °C", "−30 °C"; a span's dash is not one); a figure in two units ("7 ft 2 in", "5 feet, 9 inches"), a fraction ("1/3 feet", "1½ feet"), a dimension pair ("33 x 66 ft", "10 by 20 m") or a rate ("10 m per second", "5 km/day") is no measure, so it goes to the checker as written. Numbers are read by `figures._value` | the reviewer's garbled cases ("2 m 2 in", "1/1 m", "30 °C" for −30 °C) are no longer shown; "-22 °F" traces to "−30 °C" with its sign |

Deviations, said plainly:

- R3, "exactly": for the kinds the old +-3 % check already covered (ft/m, kg/lb, km/mi), a coarser rounding that is
  not faithful ("about 140 ft" for 42 m, a comparator's "93 M" for 92.99 m) still passes the number check and goes to
  the model as before; only a finer figure is refused. Measured: removing the +-3 % for every unit-bearing number
  would newly refuse 8 figure ends in 6 of the 34 sample runs (3 topics), among them code-drawn comparator lines
  (`reference_facts.measurement_text`, drawn at `figures.CONVERT_TOL`, 2 %: Derinkuyu "Statue of Liberty ... ABOUT
  305 FT (93 M)", Wieliczka "Great Pyramid ... ABOUT 481 FT (146 M)") and the writer's paired form "138 feet (42
  m)". Those runs would fail in code where the model passes them today. For the other kinds (area, volume, tonnes,
  temperature, speed) the number check now accepts exactly what `faithful` traces.
- R7: `faithful` is not built on `figures.parse`. figures' unit vocabulary is `typography._UNITS`, the rendering
  table that decides the gold scope on every figure surface; it has no volume, temperature or speed units, no
  hectares or acres, and reads "tons" as a count. Moving unit_trace onto it means widening that table, a render
  change outside this lane. Shared now: the number reader (`figures._value`). Left: one unit table for figures and
  unit_trace, in a row that can judge the render side.

Notes (no code):

- C, recall: with keywords ['baiae'] only, Italian-titled Commons files that say "... di Baia" without "Baiae" are no
  longer admitted by keyword, though the qualified search "Parco archeologico sommerso di Baia" still runs
  (`commons.candidates` admits by title substring). A qualified Italian keyword ("sommerso di baia") would keep them;
  the operator may want to see this.
- Release note: `main.py:1359-1361` keys the deep-dive script checkpoint on the raw hash of `src/trace_check.py`
  (and script_engine.py, the fact sheet). Every rc88 lane changes trace_check.py, so after installation a
  documentary run resumed or re-rendered from before the release rewrites its script once: one deep-dive writer call
  plus the act checks (up to 3 drafts) on production's providers, and a new script for the operator to review.

## Fix round 2 (re-review of 0a617df2: MERGE-AFTER-FIXES; R3 and R7 deviations accepted)

| fix | change (file: what) | evidence |
|---|---|---|
| 1 | `src/unit_trace.py` `_fact_measures`: a fact's hedge is read like its statement (a disputed fact's signed form; `figure_gate.evidence_texts` reads both) | the committed Obelisk sheet: fact-3 is disputed, "around 41.75 metres" in its statement, the span in its hedge. The reviewer's `obelisk_e2e.py` (committed sheet, production's narration, slide and graphic, a sentence trace, a checker refusing feet): 0 conversions and production's two refusals on 0a617df2; now 3 conversions, no feet anywhere in the prompt, `check()` passes, number check empty. Test on that sheet and on a disputed fact with the span in its hedge |
| 2 | `src/unit_trace.py` `faithful`: each end also within the number check's tolerance (`TOLERANCE`, the +-3 % of `fact_sheet._number_supported`; `over_precise` reads the same) | the reviewer's five wrong roundings ("2 km" for 1 mile, "2,000 pounds" for 1 tonne, "2 acres" for 1 hectare, "3 feet" for 1 metre, "7 feet" for 2 metres) no longer trace and the number check refuses each ("... is not in the fact sheet"), as on base. The 17 faithful matches of the 34 sample runs (`defin.py`, statements and hedges) all still trace |
| 3 | `src/scene_planner.py` `_line_names_a_part(line, subject, places)`: "the <Name>" names a part only when it holds a part word ("the Hall of Mirrors") or is an "X of Y" name not headed by an event, a body of water or land, a realm, an institution or a title (`_NOT_A_PART_HEAD`: "the Battle of Actium", "the Bay of Naples"); a quoted name as before. Never the topic's own title words or its places; part words of the topic's own kind are its own (`_PART_KINDS`: room/chamber/hall, temple/shrine/sanctuary, ...) | "the Second World War", "the Red Army", "the Black Sea", "the British Museum" name no part; with the Amber set such a line takes an unused inside view and the gate passes (tests). Narration lines of the sample naming a part (`partwords.py`): 29 of 99 -> 18 of 99. The 198 tries (`standin_sets.py` shape, with the refusal reasons): newly held 0 against base and 0 against round 0; 8 newly take an inside stand-in against base (Amber), as in round 0 before R5. Every lane hold's reasons add up to the unused photos of the topic (182 holds, 36 with none left, 0 mismatches), and "an inside view, and the line names a part of the site" is given only for the 6 lines that name one (amber panels, a mosaic, a tomb, a dome, chapels and statues) |

Left as is: "dome" is not tied to a topic titled "Structure" (Richat): that needs a topic's name or a geology vocabulary
in the rule. It changes nothing in the sample: Richat's set has no inside view, so "dome" never refuses one; its dome
line holds on base as on the lane, and the refusal says why (9 have no view on their records, 2 are details, 1 could
be taken for what the line names).

## Fix round 3 (re-review of 9f7781d4: MERGE-AFTER-FIXES, one fix)

| change (file: what) | evidence |
|---|---|
| `src/scene_planner.py` `_part_by_name`: an "X of Y" name ("the <Name> of <Name>", now also "of the") names a part only when its head (the last word before "of") is a part word ("the Hall of Mirrors", "the Court of the Myrtles") or the name repeats its head ("the Holy of Holies"). The deny list of heads (`_NOT_A_PART_HEAD`) is removed, and so is the definite-name part-word clause, which only repeated the line's own part-word check | the reviewer's lines, events ("the Eruption of Mount Vesuvius", "the Burning/Destruction of Konigsberg", "the Conquest of Mexico", "the Reign of Terror"), institutions ("the Church of England", "the Knights of Malta", "the House of Wisdom", "the Royal Collection of Art"), titles ("the Sultan of Delhi", "the Pharaoh of Egypt", "the Marquis of Brandenburg") and "the Catherine Palace of Tsarskoye Selo", name no part with the Amber and the Hal Saflieni subjects (26 of them named one on 9f7781d4); "the Book of the Dead" and "the Spanish Conquest of the Inca" name none by the rule, no longer by the regex stopping at "of the". "the Holy of Holies", "the Hall of Mirrors", "the Court of the Myrtles" name one. The 198 tries: 0 newly held, 0 newly stand in against round 2 and round 0, 0 newly held against base; no `_line_names_a_part` result and no refusal tally changed. The sample's 99 lines: 14 name a part, as in round 2 (`scr/partwords.py`) |

Fix round 4 (re-review of cf1cb4e9): `src/scene_planner.py` `_part_word`/`_part_words` read a part word in any written form before the lookup (either apostrophe, 's and s', -ies -> y, -es after ch/sh/x/s; only a form ending on a part word is read, so "glass", "series", "Moses" keep theirs), for the line, the topic's title and places (its own kind stays its own: "the room's amber" for the Amber Room) and an "X of Y" head; `_words` is unchanged for other callers. "the Shrine's gold", "the Hall's mirrors", "Upper Galleries", balconies, sanctuaries, arches, porches now name a part. Sample lines: 2 newly name one (Wieliczka's "underground galleries", in two runs), no other verdict changed. The 198 tries: 0 newly held and 0 newly stand in against round 3, 0 newly held against base; 182 holds; two Wieliczka holds now give "inside" for the reason they gave as "names".

## Tests run (lane tip)

Fix round 1, at 8dd1f020: the 93 test files that name a module the round changed (unit_trace, trace_check,
scene_planner, photo_queries; the three rc88 files among them), -n 4: local time zone 2573 passed, 4 skipped, 0
failed; TZ=UTC0 2573 passed, 4 skipped, 0 failed. main.py is unchanged in the round. The new tests on 9f7f9667 (the
round's base): 50 fail, 66 pass (the passing ones are the earlier acceptance tests and the whole-topic line).

Before the round: every touched test file and every test file that names a changed module (photo_queries,
scene_planner, trace_check, unit_trace) or imports `main`: 242 files.

- TZ=UTC0, all 242 files at the lane tip 16bfe9b5: 7352 passed, 4 skipped, 0 failed (2 h 11 min, -n 8).
- Local time zone, the 55 files that name scene_planner (with defect B in the tree): 1219 passed, 4 skipped.
- Local time zone, the 7 files that call `main.resume_reviews`: 214 passed.
- Local time zone, the 40 files that name photo_queries, trace_check or unit_trace: 1414 passed.
- The UTC0 run and the 40-file run each print the QF-111 session guard ("the test run changed release-owned files:
  this README"), and the 40-file run exits 1 on it. The guard fired because this README was written while those runs
  were going. No test failed.
- Local time zone, the full 242-file run did not finish. It reached 97% with no failure, then one xdist worker grew
  to 31 GB and spent 1.5 h at 97%, so it was stopped. The same files finished green under TZ=UTC0. Which test it
  was is not known (-q output names no test). Left for CI.
- Defect tests on the base tree (40d9081c): A 2 of the 5 integration tests fail (the module tests cannot import);
  B 7 of 8 fail; C 11 of 12 fail.

## Open risks

- A: a conversion is rescued only when exact at the copy's precision; a writer's natural rounding of a single precise
  figure ("about 280 feet" for 85 m, "137 feet" for 41.75 m alone) is still the model's to judge, as before. The
  number check still passes "140 ft" for 42 m (+-3 %, R3 deviation); the model judges it as written.
- A: an integer's trailing zeros are read as possibly no digits, so "40 km/h" for 25 mph or "100 °C" for 212 °F does
  not trace (the model judges them); an exact definitional conversion of a one-digit fact ("5,280 feet" for "1
  mile") is finer than the fact and the number check refuses it unless the sheet states 5,280.
- A: a run resumed mid deep-dive re-writes its script once (its checkpoint keys on `src/trace_check.py`; release note
  above).
- B: an inside view now stands in where the strict stand-in found none, only for a line that names no part of the
  site; the video check still judges it, and a finding that it could be taken for what the line names still blocks.
  The part vocabulary is closed and strict: a line with "panel", "level", "wall" or any "the <Name>" ("the Red
  Army") keeps the hold, and may fail the gate where an inside view would have been harmless (said in the failure).
- B: the reviewer's note stands: under "Yet the room remains lost." or "the amber ... beginning to crumble" an intact
  reconstruction is shown as a declared stand-in (the lander accepted this for lines about the topic as a whole).
  Whether production's Amber plan leaves an unused clean inside view is not in the sample.
- B: Borobudur's and Hal Saflieni's production records were not re-run here; Hal's line keeps the 2026-12-18 rule by
  design and will still fail, now saying why. Whether an inside view may stand in for a line naming a site feature
  is the operator's ruling to change, not this lane's.
- C: production's Baiae spec keeps "baia" until `/photos N subject Baiae` is run again. Commons files titled only
  "Baia" (the modern Italian name) are no longer admitted by keyword (the title still admits "Baiae" and the
  qualified search "Parco archeologico sommerso di Baia" still runs).
