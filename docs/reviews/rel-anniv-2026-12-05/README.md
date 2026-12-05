# Anniversary calendar (first release, 2026-12-05)

Approved for the first release on 2026-12-05 (FIRST-RELEASE decision, "Operator approvals"). The evidence behind it
(TREND-SIGNALS-CHECK, 2026-12-05): 5 of 14 known anniversaries drew 2.7 to 14x their usual Wikipedia attention on
the day, and heritage-listing dates drew none. Wikidata gave the Antikythera discovery year as 1901, but our fact
sheet says 1902, so every date is checked against its source before it is used.

## What was built

- **Records** (`data/topics/topic_bank.json`, `anniversaries` per topic). Each record has `event`, `month_day`,
  `year`, `source`, `verified`, `how`, `conflict`, `use` (`reel`, `text` or `skip`), `checked` (every URL that
  agreed) and an optional curator `note`. The bank lint (`topic_policy.lint_bank`) refuses a malformed record.
- **Seeding** (`scripts/seed_anniversaries.py`):
  - Reads Wikidata with one `wbgetentities` call for all 39 items and one call for the labels of significant
    events. For each topic with a Wikidata date, it then reads the item's English Wikipedia article as a second
    source (5 calls).
  - Every request goes one at a time through `src.commons._get`. That means the Wikimedia contact header
    (`headers_for`), a 1 s pause before each request, a retry that waits on `maxlag`, and honouring `Retry-After`.
  - `maxlag` is 30 s, not 5. All day on 5 Dec the replica lag stayed above 5 s: the first run was refused for 4
    minutes and stopped cleanly. The trend check measured the same thing.
  - It also reads our fact sheets, offline.
  - It writes what it read to `wikimedia_answers.json`: the dated statements without their references, and only
    the article paragraphs that contain dates. `--offline` rebuilds the records from that file with no network
    call. A re-run keeps the curated `event`, `use` and `note` for the same date (checked: offline re-seed after
    curation gives a byte-identical bank).
- **The rule** (`src/anniversaries.py`, `reconcile` and `usable`). A date is used only if:
  - a fact-sheet statement gives it and its own evidence quote gives the same day, month and year (a date written
    in a quote counts only when the statement names that year and gives no day of its own, so bylines and side
    mentions do not count); or
  - Wikidata gives it and a second source (the fact sheet, or the item's Wikipedia article) gives the same date.

  These dates are never used:
  - a disputed fact;
  - a date from Wikidata alone;
  - a day the source gives as "one of two" (for example "1 or 2 February 1959");
  - any case where another source gives the same day with a different year (a conflict: both dates are recorded,
    and neither is used).

  Heritage-designation dates (P1435) are excluded by rule. Julian-calendar values are skipped (none occurred).
- **Selection** (`db.ranked_topics`). A topic whose own verified anniversary (`use: reel`) is 7 to 14 audience days
  ahead (POST_TIMEZONE) sorts first, sooner dates before later ones. Only an operator's Bump goes before it. Holds,
  sensitive-topic spacing and the image gate still apply.
- **Booking** (`topic_policy.next_safe_slot`, used by Approve and by the review card's slot line). An approved Reel
  of such a topic books the anniversary day's own slot, if that slot is free, still ahead and allowed by the
  spacing rule. Otherwise it books the first safe slot, as before.
- **F5 text posts** (`anniversaries.on_this_day(topics, day)` and `text_post_plan(topics, now, horizon)`). These
  give the candidates due on each day, for both `reel` and `text` dates. Each candidate has `topic_id`, `title`,
  `date`, `days`, `years`, `event`, `year`, `month_day`, `use`, `source` and `how`. The text-post product consumes
  these records. The text-post product is built elsewhere and has no scheduler here, so nothing is stored.
- **Telegram** (the Queue's topic lines and the dashboard's "Next up"). A flagged topic shows
  `📅 <b>Anniversary in N days:</b> 30 Jun 1908 (119 years)` (style rule 3). There are no new screens or buttons.

## Counts (the real bank, seeded 2026-12-05)

`counts.json` has the full breakdown.

| Measure | Count |
|---|---|
| Bank topics | 39 |
| Topics with a Wikidata item | 39 (31 from the snapshot, 8 from the QF-73 verified identities) |
| Wikidata day-precision event dates | 6 |
| Heritage-listing dates excluded by rule | 8 (Göbekli Tepe 1, Flannan 1, Wieliczka 1, Gorgan 1, Monte Albán 1, Palenque 1, Nan Madol 2) |
| Records written | 11 |
| Verified and usable | **5**: 1 Reel anniversary and 4 text-only dates |
| Verified but curated out (`skip`) | 1 |
| Conflicts (recorded, never used) | 3 |
| Unverified (one source only) | 2 |
| Topics with a usable date | 3 |
| Usable dates per year | **5**: 1 Reel and 4 F5 text posts. There is no 29 February date, so a leap year also has 5 |

Verified dates per topic:

| Topic | Date | Status | Use | How |
|---|---|---|---|---|
| tunguska_event_1908 | 30 Jun 1908 | verified | reel | Fact-sheet statement tunguska-date-02, with Wikidata P585 agreeing |
| amber_room_heist | 14 Oct 1941 | verified | text | Fact-sheet evidence quote (statement says "In 1941") |
| odessa_catacombs | 3 Jul 1941 | verified | text | Fact-sheet statement fact_10 (note: Soviet-wide partisan history) |
| odessa_catacombs | 29 Jul 1941 | verified | text | Fact-sheet statement fact_9 (same note) |
| odessa_catacombs | 30 May 1942 | verified | text | Fact-sheet statement fact_11 (same note) |
| damascus_steel_nanotubes | 4 Nov 1894 | verified, **skip** | none | Curator: the legend it debunks is about killing enslaved people, so it is not an on-this-day post |
| antikythera_mechanism | 17 May 1901 / 1902 | **conflict** | none | Wikidata P575 says 1901. The fact sheet (disputed) and Wikipedia say 1902 |
| dyatlov_pass_incident | 2 Feb 1959 | **conflict** | none | Wikidata P585 says 2 Feb. The article says "1 or 2 February 1959" |
| voynich_manuscript | 7 Oct 1915 | unverified | none | Wikidata P793 (an art exhibition) only |
| rapa_nui | 16 Jan 1935 | unverified | none | Wikidata P571 of the national-park item only |

The F5 calendar for 2027, from `text_post_plan(bank, 2027-01-01, 364)`:

| Date | Topic | Use | Event |
|---|---|---|---|
| 30 May | odessa_catacombs | text | The Central Headquarters of the Partisan Movement is set up |
| 30 Jun | tunguska_event_1908 | reel | The Tunguska explosion over Central Siberia |
| 3 Jul | odessa_catacombs | text | A radio speech calls for partisan war behind enemy lines |
| 29 Jul | odessa_catacombs | text | Soviet directives order partisan units formed |
| 14 Oct | amber_room_heist | text | The looted Amber Room reaches Königsberg |

**Reading:** the trend check estimated 8 to 12 usable dates a year. The source rule gives 5, and only 1 of them is
a Reel anniversary. Of the measured high-lift dates:
- Tunguska is in.
- Antikythera (2.97x) is held by a real year conflict.
- Louvre and Stonehenge are not bank topics.
- Easter Island is not covered: the verified identity for `rapa_nui` is the national-park item, not the island.

Ways to raise the yield without lowering the bar:
- a reviewed correction of the Antikythera Wikidata year, or an operator ruling on that conflict;
- fact sheets for the 19 topics that have none;
- adding new topics with known event dates.

## Before and after (the real bank in a scratch database, audience day 21 Jun 2027)

The text is produced by `make_command_handler(...)("qrefresh")` and `dashboard_text_and_buttons`. The "before"
state is the same bank with the records removed, which is the behaviour before this change.

```
before  🎯 <b>Next:</b> 11. The Piri Reis Map of 1513
            <b>🔵 Script Ready</b>
        ➡️ Next up: <b>The Piri Reis Map of 1513</b>

after   🎯 <b>Next:</b> 22. The Tunguska Event of 1908
            <b>🔵 Script Ready</b>
            📅 <b>Anniversary in 9 days:</b> 30 Jun 1908 (119 years)
        ➡️ Next up: <b>The Tunguska Event of 1908</b>
        📅 <b>Anniversary in 9 days:</b> 30 Jun 1908 (119 years)
```

The change is in Telegram text, not in an image, so there is no JPEG pair. The text above is the evidence.

## Files

- `counts.json`: the counts above, per topic.
- `wikimedia_answers.json`: the Wikidata statements and article paragraphs the seeding read. CC0 (Wikidata) and
  short CC BY-SA excerpts from English Wikipedia, used for verification.
