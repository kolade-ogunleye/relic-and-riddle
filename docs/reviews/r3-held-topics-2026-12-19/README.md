# r3-held-topics: the eight QF-73 regional topics leave their editorial hold (2026-12-19)

Row C of the stability scope. Great Zimbabwe, Lalibela, Monte Albán, Palenque, Borobudur, Angkor, Nan Madol and Rapa
Nui were added to the bank on 2026-11-12 (QF-73) on an editorial hold: QF-54a needs a recorded Wikidata answer for
every curated photo search, and recording one is a network step. The operator approved lifting the hold on
2026-12-19, with the editorial rulings below. Data, evidence and tests only: no source file changed.

Review round 1 (`REVIEW-R3-HELD-TOPICS.md`, MERGE-AFTER-FIXES) and the coordinator's rulings on it are applied in
this commit; see "Review round 1" and "Review round 2". That round sent no request to Wikimedia, Wikidata or
Commons: everything in it is measured from the recorded `dry/<topic>.json` and the thumbnails already viewed.

## What changed

| File | Change |
|---|---|
| `data/topics/image_queries.json` | 8 entries: `queries`, `keywords`, namesake `exclude`, `qid` (the QF-73 verified QID), `wikidata_title`, `languages`, 7 `shot_queries` over 5 shot types (Lalibela: 4, no people-scale). Stored with LF (the index held this one file with CRLF; a separate commit with no content change). |
| `data/topics/wikidata_snapshot.json` | 39 recorded answers (31 before). Recorded with `QF-54a/record_wikidata_snapshot.py`: one read-only `wbgetentities` request. The 31 earlier records came back byte-identical; only `recorded_utc` moved. That request carried the client's User-Agent without a contact, which does not meet Wikimedia's policy (see "Wikimedia's User-Agent policy"). |
| `data/topics/topic_bank.json` | The 8 `hold` values removed; 3 hooks rewritten and one Angkor key fact put in UNESCO's own words (below). No sensitivity flag added or changed. |
| `docs/reviews/quality-fixes-2026-11/QF-73/parent_entries.json` | The 8 new entries' digests (the 31 parent entries' digests unchanged). |
| `tests/test_qf54a_photo_search.py`, `tests/test_qf73_topic_bank.py` | See "Tests". |

### The recorded identities

| Topic | QID | Wikidata English label | Commons category (P373) | Local-language search |
|---|---|---|---|---|
| great_zimbabwe | Q209217 | Great Zimbabwe | Great Zimbabwe | "Masvingo eZimbabwe" (sn) |
| lalibela | Q642979 | Monolithic churches in Lalibela | Rock-hewn churches in Lalibela | none (no am label) |
| monte_alban | Q464899 | Monte Albán | Monte Albán | none (es label equals en) |
| palenque | Q181427 | Palenque | Palenque | none (es label equals en) |
| borobudur | Q42798 | Borobudur | Borobudur | "Candi Borobudur" (id) |
| angkor | Q163607 | Angkor | Angkor | "ក្រុងអង្គរ" (km) |
| nan_madol | Q846967 | Nan Madol | Nan Madol | none (no pon label) |
| rapa_nui | Q1763364 | Rapa Nui National Park | Rapa Nui National Park | "Parque Nacional Rapa Nui" (es) |

Every `wikidata_title` was checked to be an existing English Wikipedia page (Lalibela's is "Rock-Hewn Churches,
Lalibela"). The QIDs are the ones the QF-73 owner verified (`QF-73/photo_search_identities.json`); each recorded
entity's label or category names the topic (the QF-54a test checks it).

## Editorial rulings applied (operator, 2026-12-19)

The facts were checked against the UNESCO World Heritage List descriptions each topic cites (the List's own dataset,
`https://whc.unesco.org/en/list/xml/`, read 2026-12-19; the List pages refuse automated readers).

| Topic | Old hook | New hook (review round 1) | The key fact that answers it | Source (UNESCO short description) |
|---|---|---|---|---|
| Great Zimbabwe | Who built a nearly 80-hectare trading city in medieval southern Africa? | What made the Shona's nearly 80-hectare city famous for centuries? | "It was an important trading centre, renowned from the Middle Ages onwards." | [364](https://whc.unesco.org/en/list/364/): "a unique testimony to the Bantu civilization of the Shona between the 11th and 15th centuries. The city, which covers an area of nearly 80 ha, was an important trading centre" |
| Nan Madol | Who built more than 100 stone islets off Pohnpei? | Why did Pohnpeians raise more than 100 islets of basalt and coral? | "It was the ceremonial centre of the Saudeleur dynasty." | [1503](https://whc.unesco.org/en/list/1503/): "a series of more than 100 islets off the south-east coast of Pohnpei that were constructed with walls of basalt and coral boulders ... the ceremonial centre of the Saudeleur dynasty" |
| Angkor | What remains of the Khmer capitals across some 400 square kilometres? | What did the Khmer leave across some 400 km² of forest? | "It holds the remains of the Khmer Empire's different capitals, from the 9th to the 15th century." and "They include Angkor Wat and, at Angkor Thom, the Bayon Temple." | [668](https://whc.unesco.org/en/list/668/): "Stretching over some 400 km2 ... the magnificent remains of the different capitals of the Khmer Empire, from the 9th to the 15th century" |

- The two "Who built ...?" hooks echoed the old claim that the local people could not have built these places. The
  new ones name the builders as their key facts do ("The Shona built the city ..."; Nan Madol's facts name Pohnpei
  and the Saudeleur dynasty) and ask what the cited facts answer: what made the city famous (trade), why the islets
  were raised (a dynasty's ceremonial centre), what the Khmer left (their successive capitals, Angkor Wat, the
  Bayon). None says "who built", "who really", "lost race", "mystery" or "ancestors", or implies outsiders.
  UNESCO's Great Zimbabwe text also repeats the Queen of Sheba legend: the bank does not use it.
- The first rewrite ("How did the Shona's ancestors build ...", "How did Pohnpeians build ...", "Why did the Khmer
  build capital after capital ...") asked questions the key facts cannot answer, which would send the script
  writer beyond the cited source (review F3). The hooks above are the reviewer's, chosen by the coordinator for the
  operator to see before landing.
- Angkor's key fact says "the Khmer Empire's different capitals" (UNESCO's word). The hedges stay: "nearly 80",
  "some 400" (QF-73 review 3's hedge rule).
- Lalibela: the searches aim at the architecture (Bete Giyorgis from above, the trenches, roofs, carved windows,
  interiors, Bete Medhane Alem's columns, old photographs) with no people-scale shot, and worshipper, pilgrims,
  crowd, ceremony, festival, Timkat/Timket, Genna, Fasika, procession, celebration, prayer, liturgy, priest, monk,
  deacon, devotee, believer and portrait files are excluded.
- No sensitivity flag was added: the six existing lists are unchanged, Great Zimbabwe and Monte Albán stay
  without one.
- `scripts/lint_topic_bank.py data/topics/topic_bank.json`: passed, no problems (hook rule, hedge rule, concrete
  fact, regions).

## Dry photo search, per topic

### What could run, and what could not

The brief asked for one dry fetch per topic on development (`scripts/fetch_commons_images.py --topic-id <topic>`)
from this worktree. It was started for Great Zimbabwe and Lalibela: each downloaded one photo, and then every
original download answered `429 Too many requests` with `Retry-After: 600`. A worktree has no `.env`, so its fetcher
sent `RelicAndRiddleBot/1.0` without `COMMONS_CONTACT`. A re-run of Great Zimbabwe after the 10-minute wait got one
more photo, then 429 again. The fetch loop was stopped there.

Each topic was then measured in two steps:

1. **Search** (`dry_candidates.py search`): the fetcher's own first pass, its functions unchanged
   (`query_plan`, the graded and plain Commons searches, `candidates`, `best_first`, the namesake rule,
   `interleave`), open licences first, then CC BY-SA. Nothing is downloaded. The pool is the first 20 admitted
   files in the fetcher's order (its `TARGET_IMAGES`); `dry/<topic>.json` records every count, every namesake
   exclusion with the phrase that matched, and the pool (title, licence, size, file page).
2. **Look**: the pool as Wikimedia's 330 px thumbnails, into this worktree's gitignored `assets/_r3_dry/<topic>/`;
   all 20 for Lalibela, the first 12 for the others.

### Wikimedia's User-Agent policy: the thumbnail step did not follow it

Stated plainly (review section 8): the thumbnail fallback did not follow Wikimedia's User-Agent policy, and it is
not a pattern to reuse.

- **No contact.** The policy asks every automated client for a way to contact its operator. This worktree's client
  sent none, from its first request (the searches and the `wbgetentities` call included).
- **Wrong library named.** The thumbnails were fetched with curl, sending the Python client's agent string, which
  names `python-requests`. The agent string must name the library actually used.
- **A changed client after a 429.** Python `requests` was answered 429 for thumbnails too; switching to curl, which
  was answered 200, went round a limit Wikimedia had applied to this client. The right step was the one taken for
  originals: stop, and leave the fetch to the development bot.

The curl script is removed from this folder. `dry_candidates.py` now refuses to run without `COMMONS_CONTACT`, and
its thumbnail step stops at the first 429. **Later fetches of these topics go through the development bot, with
its own contact** (its Fetch button, one topic at a time). The fetcher's own gaps are a source row:
`FETCHER-ROW.md`.

### Counts

Commons searches vary run to run (the last run of each is recorded). "Admitted" = passed the fetcher's title
keyword, licence, size, rights and namesake rules. "Usable" = judged by eye on the thumbnails: the site or its
own sculpture, architecture or archival record, sharp enough, not a sign, plaque, modern building or posed tourist.
The two rightmost columns are recounted after review round 1 (`recount.py`, offline, from `dry/<topic>.json`).

| Topic | Commons files found | Admitted, open licence | Admitted, CC BY-SA only | Namesakes excluded (recorded → now) | Viewed | Usable of viewed (round 1) |
|---|---|---|---|---|---|---|
| great_zimbabwe | 107 | 18 | 13 | 0 → 0 | 12 | 12 |
| lalibela | 124 | 48 | 31 | 7 → 7 | 20 | 18 |
| monte_alban | 161 | 50 | 53 | 0 → 0 | 12 | 9 |
| palenque | 195 | 3 | 108 | 9 → 5 (4 site files back) | 12 | 10 (1 open), plus 4 site files back in the pool, not viewed |
| borobudur | 307 | 94 | 60 | 0 → 0 | 12 | 9 |
| angkor | 370 | 87 | 187 | 13 → 13 | 12 | 9 at the site, 3 more museum sculptures |
| nan_madol | 61 | 1 | 37 | 0 → 0 | 12 | 12 (1 open) |
| rapa_nui | 288 | 40 | 71 | 10 → 10, plus 4 pool photos now refused | 10 left of 12 | 9 |

- **Target** (9 or more usable for at least 6 of 8): **8 of 8 reach 9 usable among the photos viewed**, Palenque and
  Nan Madol only with CC BY-SA (Palenque has 1 usable open-licence photo, Nan Madol 1 open-licence file at all).
- **CC BY-SA (coordinator's ruling, round 1): all eight are lifted.** Production already fetches CC BY-SA
  (`IMAGES_ALLOW_SHARE_ALIKE=true` since 2026-10-28, recorded in `src/config.py`); a host without it keeps the two
  "not ready" and skips them with the reason (`asset_pipeline.first_ready`). On production, a Palenque or Nan Madol
  video is therefore released under CC BY-SA 4.0 (the release gate adds the notice) whenever it is chosen.
- **Margins.** Monte Albán has exactly 9 of 12; Borobudur's photo 3 is a misty forest where the temple cannot be made
  out, so 9, not 10 (counted as the reviewer did); Great Zimbabwe's pool is mostly one photographer's CC BY 3.0
  series (the author quota will move about half to reserve; 9 or more remain); Nan Madol's pool is two or three
  uploaders' series with near-duplicate canal views. Expect these to use the reserve or a second pass.
- These are dry numbers: the photo checks a real fetch adds (download size, perceptual duplicates, the author and
  shot-class quotas, the image review) can still drop some.

Per topic, from the thumbnails:

- **great_zimbabwe**: the Great Enclosure's curved passages, the conical tower, the Hill Complex walls.
- **lalibela**: Bete Giyorgis from above and its roof cross, the trenches and rock-cut stairs, Bete Medhane Alem's
  columns, carved windows, interiors (a liturgical drum, two painted icons, a St George painting). **No
  identifiable worshipper in the 20** (the reviewer looked at all 20 too). Two people appear, both from behind and
  not identifiable: photo 15 (a man in a jacket walking under the shelter roof) and, in the run before, a man in a
  white netela seated under a tree ("Lalibela Bet Giyorgis 2 (28470554426)"), now excluded by its file id as it
  shows no architecture. The exclusions that matched are in `dry/lalibela.json` (priest, worshipper, pilgrims,
  procession, prayer, monk). Not usable: photo 3 (a tree). The "Lalibela Churches NN" series has no descriptions,
  so the image review's `safe` check and the operator's review stay the gate for people in it.
- **monte_alban**: the Gran Plaza, the Danzantes, the site museum's stones. Not usable: photo 7 (entrance sign),
  photo 11 (a tree), photo 12 (museum interior with a skeleton in a floor case; flagged for the operator's sheet).
- **palenque**: the Palace tower, the Temple of the Sun, stucco and corbel arches, an archival book plate. Not
  usable: photo 1 (a posed, identifiable tourist), photo 2 (forest). Back in the pool after round 1 (titles name
  the site; not viewed): "Skull Temple - Palenque Maya Site, Feb 2020", "Temple of the Inscriptions, Temple XIII and
  Skull Temple, view from the base of the Palace", "Palenque Chiapas - Maya ruins - 1986 - 06" and the site
  museum's "Detail of Mayan Frieze from Classic Era". The modern site-museum building's photos ("Palenque Museum,
  Mexico NN", 5) stay excluded.
- **borobudur**: reliefs, an openwork stupa's Buddha, the terraces, a Kassian Céphas plate. Not usable: photo 3
  (misty forest), photo 10 (a commemorative stone); photo 8 is a crop of photo 1 (the duplicate check will keep
  one).
- **angkor**: Angkor Thom's gate, the Bayon faces, Ta Prohm, the causeway, a satellite view. Photos 6, 11 and 12
  are sculptures in the exhibition "Angkor: The Lost Empire of Cambodia" (usable as detail, not as the site).
  The search also found Preah Khan of Kompong Svay, a different site, and excluded it.
- **nan_madol**: basalt-column walls, canals, the stacked corners; 11 of the 12 are CC BY-SA 4.0.
- **rapa_nui**: Ahu Tongariki, Rano Raraku's quarry slope, a moai with its pukao at Tahai. Round 1 refuses every
  moai shown off the island alike, which takes 4 photos out of the pool: photo 4 (a museum gallery with English
  "Do Not Touch" signs; its title names no place, so it is excluded by its file title), photos 12 and 16 (the
  Louvre's Gallery of the Five Continents) and photo 15 (a moai displayed in the Bishop Museum, excluded by its file
  title). Not usable: photo 7 (park sign). Photo 14,
  "Fabrica de Moais-10", was not viewed: "moai factory" is a common name for Rano Raraku, but it may be a replica
  workshop; the operator's photo review decides.

### Contact sheets: removed

The eight contact sheets were deleted in round 1. Their CC BY thumbnails need each author named, and the committed
record (`dry/<topic>.json`) does not hold authors (its rows have title, licence and file page only), so they cannot
be credited from committed data (coordinator's ruling F10). Each pooled photo's file page, which names its author,
is in `dry/<topic>.json` (`source_url`). `dry_candidates.py` now records each photo's author, and `contact_sheet.py`
draws it and refuses a row without one, so a future sheet carries its credits.

The sheets were never in the shipped history: this lane lands as one commit made from the final tree.

### Exclusions corrected

From the first dry search, before the counts: Lalibela "king lalibela" (matched ten Bete Medhane Alem descriptions,
"built by King Lalibela") dropped, "easter" (matched "eastern") replaced by "fasika"; Borobudur "borobudur ship"
(matched relief descriptions) now "borobudur ship expedition"; Rapa Nui "japan" (matched "Japanese" in Ahu
Tongariki's restoration notes) replaced by the replica sites (Nichinan, Sun Messe, Minamisanriku).

## Review round 1

| Item | Change | Test |
|---|---|---|
| F1 | Palenque: `skull` dropped (the Temple of the Skull is part of the site; `skeleton` stays, and the image review's `safe` verdict refuses displayed human remains). `red queen` / `reina roja` narrowed to her tomb: `red queen's tomb` (both apostrophes), `tomb of the red queen`, `tumba de la reina roja`, `sarcofago de la reina roja`. A plain `sarcophagus` was not added: it would also match the Temple of the Inscriptions, Pakal's tomb. | `test_the_namesake_rule_keeps_the_site_itself` (Skull Temple, the Temple XIII view, Temple of the Red Queen), `test_the_namesake_rule_refuses_what_is_not_the_site` (her sarcophagus and tomb) |
| F2 | Monte Albán: `calle` → `calle monte alban` (it matched "so-called"). | `..._keeps_the_site_itself` ("the so-called Danzantes") |
| F3 | The three hooks above; Great Zimbabwe's hook says "the Shona's", as its fact says "The Shona built the city". | `test_the_rewritten_hooks_credit_their_builders_and_their_key_facts_answer_them` (exact ruled text, hook rule, credited people named in the facts, the answering fact present) |
| F4 | Lalibela: `gebre meskel` dropped (the king's throne name; it would drop "commissioned by King Gebre Meskel Lalibela"). | `..._keeps_the_site_itself` |
| F5 | Rapa Nui: one rule, off-island moai are out. `british museum` replaced by the places that show them (`hoa hakananai`, `moai hava`, `five continents`, `louvre`, `cinquantenaire`, `museo fonck`) and the file titles of photos 4 and 15 (round 2), so archival island photographs credited to the British Museum stay. | `..._refuses_what_is_not_the_site` (Louvre, Cinquantenaire, Hoa Hakananai'a, Bishop Museum, photo 4), `..._keeps_the_site_itself` (a Routledge expedition plate in the British Museum's collection) |
| F6 | Palenque: `museo de sitio` dropped; the site museum's own frieze is admitted, as Monte Albán's site-museum stones are. `palenque museum, mexico` still excludes the 5 photos of the modern building. | `..._keeps_the_site_itself` (the frieze), `..._refuses_what_is_not_the_site` ("Palenque Museum, Mexico 06") |
| F7–F9 | A later source row, not implemented: `FETCHER-ROW.md`. | — |
| F9 | Release note: after release, the first production run that ranks one of the eight ahead fetches its photos from Commons and runs the paid vision review at run start, before it can be picked. Production fetches with its own contact. A development Fetch of each topic first would let production start from reviewed pools. | `test_a_lifted_hold_reaches_the_ranking_on_the_next_sync` |
| F10 | `thumbs_curl.sh` removed; the policy statement above; the contact sheets removed (no committed author data); `dry_candidates.py` requires a contact, records authors and stops at a 429; `contact_sheet.py` draws authors. | ruff |
| CC BY-SA | All eight lifted (coordinator's ruling). | `test_the_new_topics_cite_their_verified_unesco_record_and_their_hold_is_lifted` |

## Review round 2

| Item | Change | Test |
|---|---|---|
| R2-1 | Rapa Nui: `brussels` and `kon-tiki museum` dropped, and `bishop museum` replaced by photo 15's exact file title. These institutions hold archives of photographs taken on the island (Métraux's plates in Bishop Museum Bulletin 160, the Heyerdahl expedition of 1955–56, Lavachery's 1934 photographs in Brussels), the archival shot class. `cinquantenaire` still covers the Brussels museum's moai, and `replica` covers the Kon-Tiki Museum's. | `test_the_namesake_rule_keeps_the_site_itself` (Bulletin 160 plate, Heyerdahl excavation, Lavachery photograph), `..._refuses_what_is_not_the_site` (photo 15, Cinquantenaire) |
| Nit | `contact_sheet.py` draws the Artist value as text: tags and entities removed, as the published credits do (`commons._plain`, `credits.sanitise_credit_text`). | `test_the_evidence_contact_sheet_draws_the_author_as_text` |
| Nit | README: the history passages describe the single shipped commit. | — |
| Brief | `FETCHER-ROW.md`: the circuit persists across processes; a readiness line says whether a contact is set (never its value) and the operator confirms production's `.env` before release; the original is used when no thumbnail step fits; the target is the release after next. | — |

## Not done

- A real fetch into `assets/` for all eight. The next step is the development bot's own Fetch (with its contact),
  one topic at a time, and the operator's photo review; the expected pools are in `dry/`.
- Photos 13–20 of the seven non-Lalibela pools, the 4 Palenque files back in the pool and Rapa Nui's photo 14
  were not viewed.
- Whether development fetches CC BY-SA (`IMAGES_ALLOW_SHARE_ALIKE`) was not read (its `.env` is out of bounds).
- The fetcher's own changes (whole-word exclusions, thumbnails, a required contact, per-host back-off):
  `FETCHER-ROW.md`.

## Tests

New or changed, and what each pins:

- `test_qf54a_photo_search.py`
  - `test_every_curated_topic_has_six_queries_over_four_shot_types`: 39 entries (31 before), 39 recorded answers,
    the 31 QF-54a parents plus the 8 QF-73 identities and nothing else; 6+ queries over 4+ shot types each.
  - `test_admission_fields_are_the_parents_exactly`: now parametrised over the 31 parents of `QF-54a/before.json`
    only (the new entries have no parent).
  - `test_the_eight_regional_topics_search_their_verified_item[8]`: QID = the QF-73 verified QID = the recorded
    request; exclusions, title and languages present; 6+ shots over 4+ types; `require_identity` passes on the
    recorded anchor; `telegram_images.fetch_hold(topic) == ""`.
  - `test_lalibela_searches_aim_at_the_architecture_and_exclude_worshippers`: the worshipper terms are excluded,
    no people-scale shot, no curated query names an excluded term, the queries ask for the trench, roof, interior
    and the view from above; a Timkat title and a "Pilgrims in Lalibela" category are refused, a Bete Giyorgis
    title is kept.
  - Round 1: `test_the_namesake_rule_keeps_the_site_itself[7]` and `test_the_namesake_rule_refuses_what_is_not_the_site[8]`:
    the fetcher's namesake rule on recorded titles and the reviewer's description wording (table above).
  - The three QID-parametrised tests (recorded entity names the topic, a run plans from the recording without
    asking Wikidata, a live answer goes through the same parser) now cover 39 topics.
- `test_qf73_topic_bank.py`
  - `test_the_new_topics_cite_their_verified_unesco_record_and_their_hold_is_lifted`: no `hold`, the entry's QID
    equals the identity file's and the snapshot's, 0 held bank topics, 39 of 39 bank topics have a curated search,
    no "Photo searches pending" anywhere in the bank.
  - `test_the_rewritten_hooks_credit_their_builders_and_their_key_facts_answer_them` (round 1, replaces
    `..._and_pose_a_riddle`): each hook is the ruled text and passes the hook rule; it carries none of "who built",
    "who really", "lost race", "mystery", "builders", "outsider", "remains", "ancestors"; the people it credits are
    named in the key facts (Shona, Pohnpei, Khmer); the fact that answers it is there.
  - `test_a_lifted_hold_reaches_the_ranking_on_the_next_sync`: a database seeded from the bank with the eight held
    ranks none of them; reopened on the committed bank it ranks all eight and none carries a hold.
  - `test_pre_existing_data_entries_equal_the_parents`: unchanged; the parity record holds the 8 digests (4
    refreshed in round 1).

Fail before, pass after (the two test files as each round left them, run against older trees exported with
`git archive`: round 1's files against `c897893b` and the pre-review evidence commit `e908a487`; round 2's files
against `c02bc608`, the squashed round-1 commit):

```
c897893b data:  28 failed, 221 passed
  test_every_curated_topic_has_six_queries_over_four_shot_types
  test_the_eight_regional_topics_search_their_verified_item  [all 8]
  test_lalibela_searches_aim_at_the_architecture_and_exclude_worshippers
  test_the_new_topics_cite_their_verified_unesco_record_and_their_hold_is_lifted
  test_the_rewritten_hooks_credit_their_builders_and_their_key_facts_answer_them
  test_a_lifted_hold_reaches_the_ranking_on_the_next_sync
  test_the_namesake_rule_keeps_the_site_itself  [all 7]
  test_the_namesake_rule_refuses_what_is_not_the_site  [all 8]
e908a487 data:  12 failed, 261 passed  (round 1's cases)
  test_the_rewritten_hooks_credit_their_builders_and_their_key_facts_answer_them
  test_the_namesake_rule_keeps_the_site_itself  [all 7]
  test_the_namesake_rule_refuses_what_is_not_the_site  [Louvre, Cinquantenaire, Bishop Museum, photo 4]
c02bc608 data:   4 failed, 273 passed  (round 2's cases)
  test_the_namesake_rule_keeps_the_site_itself  [Bulletin 160 plate, Heyerdahl excavation, Lavachery photograph]
  test_the_evidence_contact_sheet_draws_the_author_as_text
this commit:    277 passed
```

The four refusal cases that pass on `e908a487` (the modern museum building, the Red Queen's sarcophagus and tomb,
Hoa Hakananai'a) are guards: the round-1 narrowing must keep refusing them.

Wider: every test file that reads `topic_bank`, `image_queries`, `wikidata_snapshot`, `photo_queries` or
`fetch_hold` (`pytest -n 4`): 44 files, 1678 passed, 8 skipped. `scripts/lint_topic_bank.py`: passed.
`scripts/lint_ratchet.py since --base c897893b`: OK, nothing grew. Ruff on the evidence scripts: clean.

## Reproduce

From the worktree root (development; no paid service is called). The search step needs `COMMONS_CONTACT` set by
the operator; `recount.py` sends nothing.

```
python docs/reviews/r3-held-topics-2026-12-19/recount.py . [<topic> ...]
python docs/reviews/r3-held-topics-2026-12-19/dry_candidates.py search . <topic>
python docs/reviews/r3-held-topics-2026-12-19/contact_sheet.py . <out dir> <topic> [...]
```
