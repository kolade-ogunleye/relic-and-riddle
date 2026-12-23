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

Rule (`faithful`): same kind, another unit, as many ends as the fact (a span for a span); each end equals the fact's
end converted, rounded to the decimals the copy writes; and the copy's step (its last written digit, its coarsest
end) is no coarser than the fact's step converted (a span is stated to its coarsest end).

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
the storyboard before rendering." Otherwise: "Unused photos of the topic are left, but none may stand in for “...”:
each could be taken for something its line names."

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

## Tests run (lane tip)

Every touched test file and every test file that names a changed module (photo_queries, scene_planner, trace_check,
unit_trace) or imports `main`: 242 files.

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
  number check (`untraced_numbers`, +-3%) still passes "140 ft" for 42 m; the model judges it as written.
- A: a run resumed mid deep-dive re-writes its script once (its checkpoint keys on `src/trace_check.py`).
- B: an inside view now stands in where the strict stand-in found none; the video check still judges it, and a
  finding that it could be taken for what the line names still blocks. A line naming only common words that a record
  happens to share (e.g. "panels") keeps the stricter rule (held).
- B: Borobudur's and Hal Saflieni's production records were not re-run here; Hal's line keeps the 2026-12-18 rule by
  design and will still fail, now saying why. Whether an inside view may stand in for a line naming a site feature
  is the operator's ruling to change, not this lane's.
- C: production's Baiae spec keeps "baia" until `/photos N subject Baiae` is run again. Commons files titled only
  "Baia" (the modern Italian name) are no longer admitted by keyword (the title still admits "Baiae" and the
  qualified search "Parco archeologico sommerso di Baia" still runs).
