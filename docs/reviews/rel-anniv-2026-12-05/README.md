# Anniversary calendar (first release, 2026-12-05)

Approved for the first release on 2026-12-05 (FIRST-RELEASE decision, "Operator approvals"). The evidence behind it
(TREND-SIGNALS-CHECK, 2026-12-05): 5 of 14 known anniversaries drew 2.7 to 14x their usual Wikipedia attention on
the day, and heritage-listing dates drew none. Wikidata gave the Antikythera discovery year as 1901, but our fact
sheet says 1902, so every date is checked against its sources before it is used.

Round 2 (after review REL-ANNIV) applied the lander's ruling, truth first: **every date, Reel and text, needs two
independent agreeing sources**. A date with one source is unverified and never used.

## Round 3 (lander ruling N1 and review R2-1): the current state

**Ruling N1 (truth first): "independent" means independent provenance.**
- A Wikidata date counts as a second source only when its statement carries a reference outside Wikimedia: a
  reference URL (P854) on a non-Wikimedia site, or a stated-in work (P248) that is not a Wikimedia project. Work
  labels are read; an unknown label fails closed.
- An unreferenced Wikidata statement, or one imported from Wikipedia (P143), counts as one source together with the
  Wikipedia article.
- The seeding record now keeps each date statement's reference snaks (P854, P248, P143) and the labels of the cited
  works. `--fetch-references` added them to the stored record: 1 `wbgetentities` call for the 12 dated items, plus
  1 call for the labels of the cited works, through `commons._get` with the existing Wikimedia header. An
  `--offline` build refuses a record that has no references.

**What the stored references show:**

| Item | Statement | References |
|---|---|---|
| Tunguska event | P585 30 Jun 1908 | none |
| Tunguska event | P575 30 Jun 1908 | P143 (imported from Wikipedia) only |
| Dyatlov Pass incident | P585 | none |
| Antikythera mechanism | P575 | none |
| Voynich manuscript | P793 1915 exhibition | a Google Books URL (the Bulletin of the Art Institute of Chicago). This date is still single-source: no article or fact sheet gives it |

**R2-1: Russian date forms.**
- "One of two" forms are now uncertain: или, и, либо, по, and "с N по M".
- "до н. э." (with or without "г."/"года") is a BC year.
- Old Style markers are skipped, the same way Wikidata's Julian days are: "[ст. ст.]", "[по ст. ст.]",
  "(по старому стилю)", "(O.S.)" and "[Old Style]".
- "30 June [O.S. 17 June] 1908" is still read as 30 June, because the bracket names the other day.

**Counts after round 3** (offline re-seed with references, then curation, then an idempotent re-seed;
`lint_topic_bank` passes):

| Measure | Round 2 | **Round 3** |
|---|---|---|
| Records | 10 | 10 |
| Usable | 2 | **1** |
| Usable Reel dates | 1 (Tunguska) | **0** |
| Usable text dates | 1 (Odesa 3 Jul) | 1 (Odesa 3 Jul 1941: enwiki + histrf.ru) |
| Conflicts | 3 | 3 |
| Unverified | 5 | 6 |
| **Usable dates per year** | 2 | **1** |

**Dates that fell out, and the second source each needs.** Each needs one source of independent provenance that
gives the same day, month and year. That means a non-Wikimedia page (an encyclopaedia, archive, academic or official
page) in the fact sheet's evidence, or a reference outside Wikimedia added to the Wikidata statement. The record's
`note` says this for each date.

| Date | Now | Second source needed |
|---|---|---|
| **Tunguska, 30 Jun 1908 (Reel)** | enwiki only (Wikidata P585 is unreferenced; P575 is imported from Wikipedia) | A non-Wikimedia page giving 30 June 1908 in tunguska-date-02's evidence, or a reference on Wikidata P585 |
| Amber Room, 14 Oct 1941 | enwiki only | A non-Wikimedia page giving 14 October 1941 for the room's arrival in Königsberg |
| Odesa, 30 May 1942 | enwiki only | A non-Wikimedia page giving 30 May 1942 for the Central Headquarters of the Partisan Movement |
| Odesa, 29 Jul 1941 | enwiki only, and probably 29 **June** | First settle the month, then a second source for the corrected day |
| Antikythera, 17 May 1901/1902 | conflict | A reviewed fix of the Wikidata year, plus a source outside Wikimedia giving 17 May 1902 |
| Dyatlov, 2 Feb 1959 | conflict (the day is "1 or 2 February") | None can fix it: the day itself is uncertain |

## What was built

- **Records** (`data/topics/topic_bank.json`, `anniversaries` per topic). Each record has `event`, `month_day`,
  `year`, `source`, `verified`, `how`, `conflict`, `use` (`reel`, `text` or `skip`), `checked` (every URL that
  agreed) and an optional curator `note`. The bank lint (`topic_policy.lint_bank`) refuses a malformed record.
- **Seeding** (`scripts/seed_anniversaries.py`):
  - Reads Wikidata with one `wbgetentities` call for all 39 items and one call for the labels of significant
    events. For each topic with a Wikidata date, it then reads the item's English Wikipedia article (5 calls).
  - Every request goes one at a time through `src.commons._get`: the Wikimedia contact header (`headers_for`), a
    1 s pause before each request, a retry that waits on `maxlag`, and `Retry-After` honoured.
  - `maxlag` is 30 s, not 5. All day on 5 Dec the replica lag stayed above 5 s: the first run was refused for
    4 minutes and stopped cleanly. The trend check measured the same thing.
  - It also reads our fact sheets, offline.
  - It writes what it read to `wikimedia_answers.json`: the dated statements without their references, and only
    the article paragraphs that contain dates.
  - `--offline` rebuilds the records from that file with no network call. A re-run keeps the curated `event`,
    `use` and `note` for the same date. Checked: an offline re-seed after curation gives a byte-identical bank.
- **The rule** (`src/anniversaries.py`, `reconcile` and `usable`). A date is verified only when at least **two
  independent sources** give the same day, month and year. Sources are counted by site, so two Wikipedia pages
  (any language) count as one. The possible sources are:
  - each evidence URL of an undisputed fact-sheet fact;
  - Wikidata;
  - the item's Wikipedia article.

  How a fact-sheet URL backs a date:
  - **A date in a statement** counts for a URL when that URL's quotes give its day, month and year, not as one of
    two days.
  - **A date in a quote** counts only when the statement names that year and gives no day of its own. This keeps
    bylines and side mentions out.
  - **Russian month names** (the genitive forms dates are written in) are read too, so a Russian source can be the
    second source.

  These are conflicts. Each is recorded on every date involved, and none is ever used:
  - the same day and month in another year;
  - Wikidata and the fact sheet giving days within 7 days of each other in the same year (one event, two days);
  - the article giving the day as one of two ("1 or 2 February 1959"), wherever that appears, even if an exact
    mention appears elsewhere.

  Heritage designations are excluded by rule:
  - P1435;
  - P793 events naming a designation, such as "World Heritage in Danger";
  - the inception (P571) of a designated item, such as a national park.

  P571 is never a Reel event. Julian-calendar values are skipped (none occurred).
- **Selection** (`db.ranked_topics`). A topic whose own verified anniversary (`use: reel`) is 7 to 14 audience days
  ahead (POST_TIMEZONE) sorts first, sooner dates before later ones. Only an operator's Bump goes before it. Holds,
  sensitive-topic spacing and the image gate still apply.
- **Booking** (`topic_policy.next_safe_slot`). Approve, the review card's slot line, Move and rescheduling all go
  through this function. A Reel of such a topic books the anniversary day's own slot if that slot is free, still
  ahead and allowed by the spacing rule. Otherwise it books the first safe slot, as before.
  - **Why it says so:** the review card's slot line, the review panel's "Posts …" line and the approval receipt add
    "(the anniversary: 30 Jun 1908)" when the slot is the anniversary.
  - **No false missed-slot notice** (`worker_deadline.missed_slot_notice`). It now judges a booking by the same rule
    (`next_safe_slot`). A Reel booked on its anniversary, or pushed by sensitive-topic spacing, no longer gets
    "Missed today's slot". Before round 2, int6 already sent that false notice for a spacing push.
  - **Move and Bump:**
    - *Move.* A Reel booked before its anniversary, because the day was taken, moves to the anniversary day once
      that day is free, not to the next free day. A Reel already on its anniversary moves to the day after, as
      before. The confirmation names the real slot.
    - *Bump, or making the topic by name.* If you Bump an anniversary topic, or make it by name, inside its 14-day
      window, its approved Reel books the anniversary day, not the next slot.
    - *Post now* is unaffected.
- **F5 text posts** (`anniversaries.on_this_day(topics, day)` and `text_post_plan(topics, now, horizon)`). These
  give the candidates due on each day, for both `reel` and `text` dates. Each candidate has `topic_id`, `title`,
  `date`, `days`, `years`, `event`, `year`, `month_day`, `use`, `source`, `how`, the curator's `note`, and the
  topic's `sensitivity` and `hold`, so the text-post product can apply `topic_policy`. That product is built
  elsewhere, so nothing is stored here.
- **Telegram** (the Queue's topic lines and the dashboard's "Next up"). A flagged topic shows
  `📅 <b>Anniversary in N days:</b> 30 Jun 1908 (119 years)` (style rule 3). There are no new screens or buttons.

## Counts in round 2 (superseded by the round 3 counts above)

`counts.json` has the full breakdown.

| Measure | Round 1 | **Round 2** |
|---|---|---|
| Bank topics | 39 | 39 |
| Topics with a Wikidata item | 39 | 39 |
| Wikidata day-precision event dates | 6 | 5 (the park's founding is now a designation) |
| Designation dates excluded by rule | 8 | 9 |
| Records written | 11 | 10 |
| Verified and usable | 5 | **2**: 1 Reel and 1 text |
| Conflicts (recorded, never used) | 3 | 3 |
| Unverified (one source, or curated out) | 2 + 1 skip | 5, including the Damascus `skip` |
| Topics with a usable date | 3 | 2 |
| **Usable dates per year** | 5 | **2**: no 29 February date, so a leap year also has 2 |

Dates per topic:

| Topic | Date | Status | Use | Sources |
|---|---|---|---|---|
| tunguska_event_1908 | 30 Jun 1908 | **verified** | reel | Fact sheet (enwiki) and Wikidata P585. The article agrees too, but it is the same site as the fact sheet's URL |
| odessa_catacombs | 3 Jul 1941 | **verified** | text | Fact sheet fact_10: enwiki and histrf.ru ("3 июля 1941 г."). Note: Soviet-wide partisan history |
| odessa_catacombs | 29 Jul 1941 | unverified | text | enwiki only. Note: the directive is widely dated 29 June 1941, as the fact sheet's own histrf.ru source title says (review F3) |
| odessa_catacombs | 30 May 1942 | unverified | text | enwiki only |
| amber_room_heist | 14 Oct 1941 | unverified | text | enwiki only (fact-sheet quote) |
| damascus_steel_nanotubes | 4 Nov 1894 | unverified, skip | none | enwiki only. Curator: the legend it debunks is about killing enslaved people |
| antikythera_mechanism | 17 May 1901 / 1902 | **conflict** | none | Wikidata P575 says 1901. The article and the (disputed) fact sheet say 1902 |
| dyatlov_pass_incident | 2 Feb 1959 | **conflict** | none | Wikidata P585 says 2 Feb. The article says "1 or 2 February 1959" |
| voynich_manuscript | 7 Oct 1915 | unverified | none | Wikidata P793 (an art exhibition) only |

`rapa_nui`'s 16 Jan 1935 (the national park's P571) is now excluded as a designation and is no longer a record.

The F5 calendar for 2027 has two dates: **30 Jun** (Tunguska, reel) and **3 Jul** (Odesa, text).

**Reading.** The two-source rule leaves one Reel anniversary and one text date a year. The three Odesa and Amber
Room dates are single-source enwiki dates. Each would come back with one more independent source that gives the
same day, which is a fact-sheet evidence pass, not a code change. Antikythera (2.97x attention on the day) needs an
operator ruling or a reviewed Wikidata correction. The other ways to raise the yield are fact sheets for the 19
topics that have none, and new topics with known event dates.

## Before and after (round 2 bank, audience day 21 Jun 2027; in round 3 the real bank has no Reel anniversary, so the card shows no line until Tunguska gets a second source)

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

Round 2 slot line and receipt, for an approval on 20 Jun 2026. These come from
`test_the_card_and_the_receipt_say_why_a_reel_is_booked_days_out` and
`test_approving_an_anniversary_reel_books_its_day_without_a_missed_slot_notice`:

| | Card slot line / receipt | Missed-slot notice |
|---|---|---|
| Before | `🗓 Slot: Tue 30 Jun 19:00 EDT` | `⏰ Missed today's slot (Sat 20 Jun 19:00 EDT): "Topic 3" … booked for Tue 30 Jun 19:00 EDT.` (false) |
| After | `🗓 <b>Slot:</b> Tue 30 Jun 19:00 EDT (the anniversary: 30 Jun 1908) · <b>review closes</b> Sat 20 Jun 23:00 EDT` (real output, `publishable.schedule` + `_schedule_line`) | none |

The change is in Telegram text, not in an image, so there is no JPEG pair. The text above is the evidence.

## Files

- `counts.json`: the counts above, per topic.
- `wikimedia_answers.json`: the Wikidata statements and article paragraphs the seeding read. CC0 (Wikidata) and
  short CC BY-SA excerpts from English Wikipedia, used for verification.
