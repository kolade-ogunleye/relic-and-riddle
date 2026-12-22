# rc87 lane: photo identity (2026-12-21)

A topic's photos are checked against its subject: an exact English Wikipedia page (Wikidata item) and title
keywords that name the subject. Production evidence (20-21 Dec): three new topics carried a display title as their
page, and a museum admitted photos of other things by a generic keyword.

## Root cause

**A. A display title taken for the subject page.** `topic_proposer._wikipedia_title` returned the English Wikipedia
page a proposal cites, else `p.title`: the proposal's display (hook) title. `new_topic_spec` then made it
`spec.wikidata_title`, a subject name and so the first photo search, and a source of title keywords. Three of ten
new production topics cite no en.wikipedia page (`rust_proof_iron_pillar_of_delhi`, `baiae_sunken_roman_resort`,
`ruina_montium_las_medulas`). Reproduced on the base (0c5bb150) with those proposals' shapes
(`proposer_before_after.py` below):

| topic | base: page and first search | lane: page and first search | Wikidata asked (lane) |
|---|---|---|---|
| rust_proof_iron_pillar_of_delhi | The Rust-Proof Iron Pillar of Delhi | Iron pillar of Delhi | Iron pillar of Delhi |
| baiae_sunken_roman_resort | Baiae: The Sunken Roman Resort | Baiae | Baiae |
| ruina_montium_las_medulas | Ruina Montium: Rome's Mountain-Wrecking Gold Mine | Las Médulas | Ruina montium gold mine Spain (missing), Las Médulas |

The hook title also leaked generic keywords on the base: "pillar" and "mine" (capitalised in the hook, so taken
for proper names). The lane writes none.

**B/C. A word of the subject's kind admitted as a proper name.** `photo_queries.proper_words` counted every
capitalised word of the subject's names as a proper name, so a common word such as "Tunnel" in "Tunnel of
Eupalinos" passed `specific_keyword` and the proposed keyword "tunnel" was kept. The museum filter
(`museum_sources._names_subject`) admits any object whose title, description or tags contain a keyword, and a
museum's text search answers every object with a word of the query: Met photos of the Sutro Tunnel and a railway
tunnel at Vienne were admitted for the Tunnel of Eupalinos. A "vague group item" (an object of the subject's
class, not the subject) is the same class: "cup" for the Lycurgus Cup admits every cup.

## What changed

- `src/topic_proposer.py`: `_subject_pages(p)` replaces `_wikipedia_title`: the cited en.wikipedia pages, then the
  proposal's own searches, never its title. `add()` passes them as candidates. `set_subject_page()` stores an
  operator-named page in a host topic's spec (under the topic-store lock; a release's spec is refused).
- `src/photo_queries.py`:
  - `subject_page(candidates)`: the first exact, non-disambiguation page (at most 4 candidates looked up, plus one
    parts lookup for the page that resolves: up to 5 HTTP calls; stops at a Wikidata outage, whose candidate is
    then verified at fetch as before).
  - `new_topic_spec(..., candidates=...)`: without an exact page the spec says so (`subject_unresolved`), carries
    no `wikidata_title`, and its first search and keyword name are the subject's bare name (its first search).
    `require_identity` holds the fetch and now names `/photos N subject`.
  - `with_subject_page(spec, page, found, ...)`: the operator's page and its names lead the searches, keywords are
    derived again, a generated shot plan is redrawn, a curated QID gives way, and the page is stored as Wikipedia
    writes it when Wikidata normalised the title typed (`subject_names` returns it as `page`). Fix round 1 (review
    R1): everything the earlier page put in leaves the spec: its names, native and official names and parts leave
    the searches, their keyword cores and stems the keywords, the languages it added the languages. A spec records
    them (`subject_derived`, written by `_named_spec`); for a spec written before the record, the command asks the
    earlier page's names on Wikidata before the topic store is locked (refused with "try again" when Wikidata does
    not answer), else the earlier title alone leaves. Reviewer's repro (a wrong page "Qutb Minar" with the Hindi
    native name "कुतुब मीनार", corrected to "Iron pillar of Delhi"): before the fix the corrected spec still searched
    "कुतुब मीनार", kept it as a keyword and kept the language `hi`; after, none of the three.
  - `kind_words(names)`: the common English words of a multi-word name (X's words in "X of Y") say what kind of
    thing it is; `proper_words` never counts them as proper names. `naming_part` keeps its own whole-name reading.
  - `naming_keywords(spec)`: the spec keywords that name the subject (specific, or a multi-word proper name).
- `scripts/fetch_commons_images.py`: museums are asked with `naming_keywords(spec)` only, and not at all when
  none (an empty list would admit every object). Commons admission is unchanged.
- `src/telegram_commands.py`: `/photos N subject <page title>` (verb `subject` -> `photosubject`), help form.
- `src/control.py`: the `photosubject` handler (checks the page on Wikidata before any lock, then stores it);
  the topic photo card shows `📖 Subject page: ...` and a `📖 Set the subject page` copy button for host topics;
  the typed reference check covers it.
- `src/telegram_images.py`: `subject_line()` for the card. `src/topic_store.py`: `shipped_ids()`.
- `src/telegram_ui.py`: `photosubject` registered in `SCREENS` (parent Photo sets) and `NOT_REPLAYABLE`.
- `src/telegram_bot.py`: `photosubject` is a slow command (a job: it asks Wikidata), with its job title and parent.

## Measurements

**Museum records (committed assets and the read-only production sample of 2026-11-08):** 80 distinct
museum-provider records over 12 topics (54 Openverse, 23 Met, 3 Europeana), each read against its topic's shipped
spec, before (`spec.keywords`) and after (`naming_keywords(spec)`):

| | before | after |
|---|---|---|
| kept in a set (`images`) | 51 admitted | 51 admitted |
| dropped by the review (`rejected_by_review`) | 29 admitted | 29 admitted |
| flips | | 0 |
| correct subject photos lost | | 0 |

None of the sample's records was admitted by a generic keyword alone (wrong-before through a keyword: 0): its
topics have curated specs. The one shipped keyword the museum filter drops is "baths of" (Roman concrete); no
record relied on it (its Met baths prints are named by "caracalla"). The 29 review drops all name their subject;
they were dropped for what the picture shows, which a keyword cannot judge.

**The production defect's shape (fixture, tests/test_rc87_photo_identity.py):** the Eupalinos spec as production
wrote it (keywords eupalinos, eupalinian, tunnel) against five Met-shaped objects: before 5 of 5 admitted (3 other
tunnels: wrong); after 2 of 5 (the 3 other tunnels rejected, the 2 that name Eupalinos kept). Vague group: a
Lycurgus Cup spec with "cup": 3 objects admitted before, 1 (the Lycurgus Cup) after. A new spec made from the
same proposal keeps no "tunnel" or "cup".

**The 23 operator-approved photo sets (tests/fixtures/b1209_l5_photo_sets.json), re-specced offline:** keyword
lists identical before and after for 23 of 23; kept titles admitted 296 of 304 before and after; the museum's
naming keywords admit 296 of 304 too.

## Tests

- New: `tests/test_rc87_photo_identity.py` (25; the 3 of fix round 1 fail on 983c6195). The first 22 fail on the base tree (0c5bb150, exported with
  `git archive`): the base takes the display title as the page and first search, keeps "tunnel", and has no
  subject command.
- Changed: `tests/test_qf55_category_anchor.py` (the proposer test asserted the old fallback to the display title;
  it now asserts the candidates and that the title is never one); `tests/test_b1209_photo_search.py` (a search,
  "Pantheon Rome dome interior", was passed as a name; a search is no name: it is passed as a search, and the
  single-word name "Pantheon" as a name); `tests/test_r5_item_openers_partition.py` (`photosubject` sorted as an
  action); `tests/test_topic_proposer.py` (its Add test reached the keyword "dodecahedr" through the display title
  "Roman Dodecahedron" taken for a name; the proposal's own first search now names the subject).
- Measurement scripts (run outside the repository against the base and the lane trees; not committed):
  `museum_measure.py`, `sets_measure.py`, `proposer_before_after.py`.

## Deviations

- The production specs of the three topics and the six Met records were not available offline (the read-only
  production sample predates them, and the gates forbid production access): the tests use proposal and record
  shapes built from the brief's evidence; the Wikidata answers are shapes with placeholder QIDs.
- Museum filter only, as briefed: Commons admission still uses the spec's keywords (a spec written before this
  change can still hold "tunnel" for Commons; `/photos N subject` re-derives its keywords). The line search
  (`museum_sources.cached_search`, keyed by a beat's own keywords) is unchanged.

## Open risks

- A proposal whose first search is the exact page of something else (a technique, a region) resolves to it; the
  card now shows the page so the operator can see it and set the right one with `/photos N subject`.
- Existing production topics keep their stored page (three carry their display title) until the operator sets
  it; nothing migrates them.
- Add makes up to 5 Wikidata HTTP calls under the topic-store lock (4 candidate lookups and the resolved page's
  parts lookup; before, up to 2); a rate limit is waited out once and the remaining candidates are not asked.
  `/photos N subject` on a spec written before the record makes one more lookup (the earlier page), outside the
  lock.
