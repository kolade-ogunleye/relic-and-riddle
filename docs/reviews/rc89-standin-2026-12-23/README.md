# rc89 lane: stand-in (2026-12-23)

Production, 23 Dec 14:23 UTC, `run_amber_room_heist_1797834884` on rc88 (`main.py daemon`): beat 7 ("Royal Air Force
bombing in August 1944 struck.") took a stand-in; beat 4 ("By one estimate, soldiers of Nazi Germany's Army Group North
dismantled the entire chamber within 36 hours under expert supervision.") was held, and the Reel gate failed the run:
"a photo shown again: beat 4 repeats beat 3; a photograph on screen over 6 s: beats 3-4 10.2 s. Unused photos of the
topic are left, but none may stand in ...: 10 are details or close-ups, 2 could be taken for what the line names."

Affects the production daemon (`main.py daemon`) and the development bot (`main.py bot`) alike: the scene planner is
shared. Measured on read-only copies of production's records (the run's credits, beat images' credits, picture
lines, log) and the production sample; no network, no paid call.

## Root cause (confirmed)

`scene_planner._set_names_line` decides whether a line may take an inside view of the topic's own: it is barred when
"a record of the set names something the line names". It read every picture record of the plan, the pool and the
reserve, and every field (title, photo review, look verdict, description), and any shared content word counted.

- The line's words beyond the topic's name: army, chamber, dismantled, estimate, expert, germany', group, hour, nazi,
  north, soldier, supervision.
- No record of the topic's own 18 photos shares one.
- Shared: the beat images fetched for other lines. `beat02_2.jpg` (the palace facade, fetched for beat 2) is described
  as "... German ..." ("germany'" ~ "german"), and the eight Königsberg ruin photos (beats 6 and 7) are described as
  "... Russia (former Germany)". So every inside view of the room was barred ("names": 2, the two unused inside views).
- Beat 7's line shares no word with any record, so its stand-in was allowed (11_commons).
- A look's verdict can do the same: the look that refused 15_commons for beat 4 said "... rather than German soldiers
  of Army Group North dismantling it", which repeats the line.
- The rebuilt run on 2e1bebbd (`amber_rig.py`, below) gives production's outcome exactly: beat 4 held with
  {detail 10, names 2}, beat 7 → 11_commons, gate: "beat 4 repeats beat 3", "beats 3-4 10.2 s", 8 distinct.

## What changed

| file | change |
|---|---|
| `src/scene_planner.py` `_set_names_line(line, subject, photos, places)` | Only the topic's own photos (image review tier topic or kept) count, and only what their record says the photo shows: the archive title less where and how it was taken (`_title_names`) and what the photo review saw. Never a photo fetched for a line or a context shot (tier unchecked/context), an archive's description (what befell the object), a look's verdict, a word of the topic's places, a month, or a word of how a view was taken (`_VIEW_TITLE_WORDS`: north, side, ...). `_stand_in` passes `places`. |
| `src/scene_planner.py` `_stand_in_view`, `_CLOSE_WORDS`/`_THING_WORDS`/`_CLOSE_VIEW`/`_SPACE_VIEW` | Where the photo review saw a view of a space ("view/shot of/into/across ... room/hall/chamber/...", with no thing word between), a thing it names in that space (panels, mosaic, frieze, ...) no longer makes the photo a detail; a close-up or detail word anywhere in the record still does. A view of a thing in a space ("view of the statue in the hall", "wide view of the carved reliefs in the hall") stays a detail. |
| `tests/test_rc89_standin.py` | new, 19 tests (below) |

## Measurements

### The Amber run rebuilt from production's data (`amber_rig.py`)

The plan is rebuilt from the log and the refusal tally: beat 1 02, beat 3 06 (swapped in), beat 4's own pick 15, beat
8 the timeline graphic, beat 9 01, beat 10 12; beats 2, 5, 6 photos fetched for their lines. The tally {detail 10,
names 2} leaves one more inside view shown besides 02 and 12, 01 or 18; only 01 gives beat 7 → 11, as production.

| tree | beat 4 | beat 7 | gate |
|---|---|---|---|
| 2e1bebbd | held ({detail 10, names 2}) | 11_commons | fails: beat 4 repeats beat 3; beats 3-4 10.2 s (as production) |
| lane | 17_commons ("Wide shot of the corner of the reconstructed Amber Room ...") | 04_commons ("Clear view of the reconstructed Amber Room corner and wall panels") | passes: 0 repeats, 0 long holds, 9 distinct |

With only the `_set_names_line` change (no detail change) beat 4 takes 11_commons and beat 7 18_commons; that also
passes. If the real plan showed 18 rather than 01 at beat 9, beat 4 still takes 17 and beat 7 01; the gate passes.

Pairing check: both are wide views of the reconstructed room (viewed: a room corner with the amber walls, mirrors,
sconces and clock). Beat 4's line says the soldiers dismantled "the entire chamber"; a view of the chamber, as rebuilt,
is the topic itself, the same class as the lander's accepted round-0 stand-ins. Neither names a part of the room.

### The detail class: the Amber photos it refuses

| photo | photo review | lane | why |
|---|---|---|---|
| 04 | Clear view of the reconstructed Amber Room corner and wall panels. | interior (was detail) | a view of the room; viewed: a whole room corner |
| 17 | Wide shot of the corner of the reconstructed Amber Room with mosaic panels and clock. | interior (was detail) | the review says wide; viewed: a room corner |
| 06 | Detailed view of the upper frieze and amber paneling ... | detail | "Detailed" |
| 08 | Upper wall and ceiling detail ... | detail | "detail" |
| 09 | Wall detail showing amber mosaic paneling ... | detail | "detail" |
| 10 | Amber mosaic wall panels with mirrored sconces in the reconstructed room. | detail | no view of a space said; viewed: a wall section (left as is, the evidence is not clear) |
| 13 | Upper gilded frieze and amber panels ... | detail | a frieze, no view of a space |
| 14 | View above the doorway showing gilded carvings ... | detail | a doorway is no space word; carvings |
| 15 | Florentine mosaic within amber frame and corner table ... | detail | a mosaic |
| 16 | Close-up of the ornate corner clock ... | detail | "Close-up" |
| 19 | Close-up of a reconstructed Florentine mosaic ... | detail | "Close-up" |

Across all 239 photos of the sample's 16 sets, only 04 and 17 change class.

### The 198 tries (16 sample sets, each line with and without a named subject; `tries.py`)

| | 2e1bebbd | lane |
|---|---|---|
| holds | 182 | 180 |
| newly held | | 0 |
| new stand-ins | | 2 |
| changed stand-in | | 8 |

- New stand-ins (both Amber, the line with and without a named subject): "At the Catherine Palace stood an imperial
  amber chamber that vanished during the Second World War." → 17_commons. On base the set barred it through
  "catherine"/"palace" (the topic's location name, in the photo review "... in Catherine Palace"). Not misleading: the
  line names the chamber, and 17 is a wide view of the chamber as rebuilt.
- Changed (Amber, 4 lines × 2): 12_commons → 17_commons, the wider room view now that 17 is no detail. Lines: the
  curators' dismantling attempt, "soldiers dismantled the chamber", "Official documentation ceased after August 1944
  fire-bombing.", "Yet the room remains lost.". Room views both; not misleading.

## Tests

- `tests/test_rc89_standin.py`, 19 tests. On 2e1bebbd 12 fail and 7 pass:
  - production's case, both stand-ins taken (fails before);
  - five records that show nothing the line names: a description, a look's verdict, a month, a place, a view word
    (fail before);
  - a photo fetched for a line and a context shot never count (fails before);
  - an own photo naming the line's feature still bars (Hal Saflieni's Holy of Holies, a named pilaster in a title and
    in a review): these fail on 2e1bebbd only because `_set_names_line` takes no `places` there; the old rule bars
    them too;
  - the two space views are no detail (fail before); seven close-ups and things in a space stay details (pass
    before).
- Changed test: `tests/test_rc88_reel_context_shots.py::test_the_message_says_only_details_were_left_when_that_is_why`.
  Its fixture is production's set, with the wide shot of the room's corner (17) and the view of its corner (04) as
  details. They are now inside views, so the plan it builds left one unused and beat 4's own pick was one: a stand-in
  was taken where the test wants only details left. The plan now shows both, away from beats 4 and 7
  (indices 0, 8, 9, 2, 10, 1, 3, 13); the test's claim (ten details left, the message says so) is unchanged.
- Counts, -n 2 --dist loadfile, 62 files (the new file, every test file that names scene_planner, test_qf91_docs.py,
  test_ui01f_repost.py), at 1baa3e0b: local 1420 passed, 4 skipped, 1 failed; TZ=UTC0 the same. The one failure is the
  test above, changed in the next commit; the two touched rc88/rc89 files re-run after it: see the hand-back.

## Fix round 1 (review of 94da8acd: MERGE-AFTER-FIXES; lander rulings R1-R3)

| ruling | change (file: what) | evidence |
|---|---|---|
| R1 | `src/scene_planner.py` `_SPACE_VIEW` ends with the reviewer's tested pattern: a space word followed by a possessive or by a thing word ("the room's frieze", "the vault mosaics", "the chamber wall reliefs") is a view of the thing, not of the space | the six cases are details again (they were inside views on 94da8acd); Amber 04 and 17, "View into the chamber with carved panels", "View of the room with a display case" stay inside views. Over the sample's 239 photos only Amber 04 and 17 differ from rc88, as before |
| R2 | `_feature_names`, `_NOT_A_FEATURE_HEAD`, `_set_names_line`: a single definite capitalised name of the line ("the Treasury", "the Sleeping Lady") that any record of the set carries as written (archive title, description or photo review of any photo: own, context, fetched for a line) bars an inside view, as on rc88. Not an "X of Y" name (the part rule reads those), not the topic's title words or places, not one headed by an event, force, body of water, institution or realm ("the Second World War", "the Red Army", "the Black Sea", "the British Museum"), and not a word for a kind or a people before a noun ("the German soldiers", "the Rococo summer residence": the committed tagger, `narrative_payoff.nouns`, reads the name's last word as a noun and the next word as none). A look's verdict never counts | the Treasury and the Sleeping Lady, named only by an own photo's description, a context shot or a fetched photo: barred (all six took an inside view on 94da8acd). "German", "Nazi Germany's", the Red Army, the Second World War, the Rococo residence and the Catherine Palace in the same records: not barred |
| R3 | `_set_names_line`: from an own photo's photo review only a part word or a capitalised name counts (`_part_words`, `_proper_names`); its archive title counts as before | sample lines barred by the set rule: 60 of 99 on 94da8acd, 25 now; 0 newly barred. 35 freed, 33 of them name no part. With every photo of its set unused, 31 of the 33 still get no stand-in (no exterior, plan or inside view of the topic's own allowed). Two newly get one, both Gol Gumbaz, both 14_commons ("Direct view of the whispering gallery running around the base of the great dome", viewed: the gallery inside the dome, with the pendentives below): "the central dome reached an external diameter of one hundred forty-four feet ..." and "Central Asian architectural traditions likely inspired the pendentive support system holding up the dome." The dome is the topic's own title word; the view shows the dome's inside and its pendentives. Not misleading. Before, both were barred through "central" in an own review |

Measurements at the round's tip:

- The 198 tries: against rc88 (2e1bebbd) holds 182 -> 180, 0 newly held, 2 new stand-ins, 8 changed (the Amber
  ones above); against 94da8acd 0 newly held, 0 new stand-ins, 0 changed.
- The Amber rebuild: unchanged. Beat 4 17_commons, beat 7 04_commons (or 01 if the plan showed 18); gate passes, 0
  repeats, 0 long holds, 9 distinct.
- Tests: `tests/test_rc89_standin.py` 42 (23 new). On 94da8acd 15 fail: the six R1 details, the six R2 bars, the two
  R3 ordinary-word cases and "The German soldiers took the panels." (barred there through "paneling" in an own
  review, an ordinary-word match).

What remains:

- A lowercase feature name ("the oracle hole") now bars only through an own photo's archive title, a part word, or a
  capitalised name in an own review; an own review naming it only in lowercase no longer bars. R2 covers capitalised
  names only, as ruled.
- A one-word plural people as a definite name ("the Germans", "the Romans") counts as a feature name; it bars only
  where a record carries the same word as written ("built by the Romans"). None in the sample.
- A feature name with a head in `_NOT_A_FEATURE_HEAD` ("the Lower Church" is not one; "the Great Lake" would be) is
  not read by R2.

## Fix round 2 (re-review of fafaae77: MERGE-AFTER-FIXES)

| fix | change (src/scene_planner.py `_feature_names`) | test |
|---|---|---|
| 1 | a possessive name ("the Treasury's dark", straight or curly) is a name whatever word follows; the next-word noun test applies only to a name with no possessive ending | the Treasury, carried only by a context shot's title, bars for both apostrophes (dropped on fafaae77) |
| 2 | `narrative_payoff.nouns` is called once per line, guarded as `script_engine` guards it (ImportError, OSError, ValueError, KeyError, RuntimeError): one warning, and every definite name is kept, so the line stays barred; no exception reaches the picture-line check | a raising `nouns` gives True and logs the warning (raised on fafaae77) |

Not done: an all-caps name ("THE TREASURY") is not read. `_DEFINITE_NAME` takes "The"/"the" before a capitalised
word, and the record match is case-sensitive ("Treasury" in a record); reading all caps would need a case-folded
match, which also reads a lowercase "treasury" in any record. More than a one-line change.

Follow-up (F4, from the re-review, not this lane): the topic's own exteriors are refused as stand-ins when their
archive title names only the topic's builder ("mausoleum of Mohammed Adil Shah": `_names_a_feature` (b) reads the
builder's name as another feature).

## Deviations and open risks

- The plan of the production run is rebuilt, not read: production keeps no storyboard for a failed run. The own
  photos shown are fixed by the refusal tally and beat 7's pick; the beat images of beats 2, 5 and 6 are inferred.
- A people, army or country word in an own photo's title or photo review still counts ("German soldiers" in the
  review of a historic photo of the looting). No sample record has one; a closed list of peoples was not added.
- A feature written in lowercase in the line and named in an own photo's review still counts, as before ("the oracle
  hole"). That is the 2026-12-18 ruling's direction.
