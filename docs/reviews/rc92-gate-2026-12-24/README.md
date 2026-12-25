# The intake gate: a topic is queued only when it can be made (2026-12-24)

A topic is in the queue with at least 9 usable, approved pictures (`asset_pipeline.pool_readiness`, unchanged) and a fact sheet
of at least 6 proven facts, whatever the sheet's age. Every other topic waits, with its reason, and joins by itself.
The answer is worked out each time (`src/topic_intake.py`); no status, table or setting is added.

## Where the specification was wrong, checked in the code

| Statement | What the code or data says | What was built |
|---|---|---|
| Opening the topics' declared pages may give 5 of the 7 Wikipedia-only sheets an authority | All seven declare one source, and it is Wikipedia. **0 of 7 can gain**, even with every page answering | The pages are opened (12 other shipped topics have one that was never read); the label stays shown, not required |
| At run start, at most 3 waiting topics are searched | Today every ranked topic is tried until one is ready. A limit of 3 could lose a day today's code would not | No limit at run start: the order changes, no topic leaves the list |
| Held-for-rights sets wait for "the existing licence re-check" | That check runs only inside a picture search | They are searched again after 30 days, like short sets |
| Fewer than 9 usable after a search is "short" | A set whose review could not run has unchecked pictures, not too few | It says "Its pictures are not checked yet" and gets the review first |
| A bumped topic goes first "as today" | `demote_thin` moved a bumped thin topic behind the others | Bumped topics go first |
| (not named) | After a topic was set aside for its facts, the next one was started by its place alone, without looking at its pictures | It is chosen, and its pictures looked for, as any next topic |

## Measured

Development (private copy, pictures read in place; share-alike allowed): of 39 shipped topics 16 pass, 4 have enough
pictures and lack only the approval, 3 were never searched, 2 are held for rights, 14 are short. This matches the
specification. Of the 19 queued, 1 is ready. Judging all 43 topics takes 1.7 s with the picture hashes kept, 61 s cold.

Production sample (8 November, counts only; its database was reset since): 9 of 39 pass and 4 of those were posted or
booked by then, so about 5 were left. **Expect 0 to 5 ready topics and the early warning on the first day**, not 14.

**Can the daily episode stop because of the gate? No.** The run tries exactly the topics it tried before, in this order:
bumped, in the queue, pictures ready with facts to research, waiting for approval, never searched, short, held (facts whose research failed: before
any picture search). A test
checks over 50 random queues that no topic is dropped, and another that the last topic of the list is still reached.

## Limits for a night (constants, no setting)

- 4 waiting topics, one after the other, and none that could run into the daily run. On 3 December ten thin sets took
  24 minutes in one pass, so four take about ten. A topic has 1 to 10 curated searches (median 3), two requests
  each, and a full set is 20 pictures, with the existing one-second pause.
- 1 more fact sheet. The free quota falls through to the billed key.
- 2 sets with unchecked pictures are shown to the model, apart from the four searches; another two the next night.
- A topic left short by a complete search rests 30 days, at run start too once a search added nothing. A search cut by a pause, a timeout or no network is not
  complete, so the topic is tried another night.

## Queue page, development's queue

Before:

    📋 Queue · 19 queued · page 1 of 4

    🎯 Next: 27. The Red Snake: The Great Wall of Gorgan [🚀 Priority #1]
        🟡 Needs image review

    Other queued topics
      7. Camp Century: The Nuclear City Under the Ice
        🔵 Script Ready
      11. The Piri Reis Map of 1513
        🟡 Needs image review

After:

    📋 Queue · 1 ready · 18 waiting · page 1 of 4

    🎯 Next: 27. The Red Snake: The Great Wall of Gorgan [🚀 Priority #1]
        ⏳ Has 2, needs at least 9 usable pictures

    In the queue · 1
      42. Ancient Persian Yakhchāls: Desert Refrigerators Powered by the Night Sky [🚀 Priority]
        ⏸ Held: its review waits for your decision (Reviews)

    Waiting · 18
      7. Camp Century: The Nuclear City Under the Ice
        ⏳ Has 0, needs at least 9 usable pictures
      32. Great Zimbabwe
        ⏳ Pictures not looked for yet
      33. Lalibela
        ⏳ Enough pictures: waiting for approval

What needs you, from three ready topics down until six are ready: "The queue is running empty. Only 1 topic is ready to be made (1 held:
Queue says why). One episode is made a day. Queue says what each waiting topic needs." No waiting topic has a message.

## Upgrade and rollback

No database change. A set's `credits.json` may gain `pool_search_complete_at`, which older releases keep and ignore. An
open "Photo sets not ready" item closes on the first check; after a rollback the older release closes the new one.
`TOPIC_MIN_AUTHORITATIVE_IMAGES` is gone; a line left in an environment has no effect.

## Not proven

No live search, model call or bot was used. Production's queue today was not read. How often the declared pages answer a
reader is unknown: publishers and some official sites refuse one, and the page is then left out as before.

## After the review (2026-12-25)

- A declared page gives only the sentences that name the subject. A guide page had brought in other sights and a parking
  price as tier 1 facts. **The same fault, older, is still in three readers**: the pages a Wikipedia article cites and the
  article itself (any sentence with a number), and scholarly abstracts (the first three sentences of a paper that shares
  one word with the topic, at tier 1). In the stored sheets 12 of 54 facts from cited pages do not name the subject; those
  read by hand were about it ("the complex", "the shaft"). Changing them would change every sheet, so it is left to its own
  decision.
- No idea search runs by itself, and the four settings that timed it are gone. The Ideas button's calls are in `llm_usage`
  and stop at the monthly cap for heavy tasks. One press is two or three calls: about $0.05 to $0.10 (an estimate from
  the listed prices, not measured), about double from 1 January 2027.
- A fault in the gate keeps production's own order. Stuck sets take no search's place. A failed read neither closes nor
  rings the warning. After a run that looked, the reasons are those that hold then. A page is read for a minute at most.
- Too few facts rests a topic for a week, not two months: a page may not have answered that night.
- Commons' search answering "too busy" is a search cut short: no rest for the topic, the night's searches stop, and a run
  that meets it goes on to the topics that need no search.

The reviewer's 14-day simulation, run again on the merged code (35 synthetic queues, the same as the base's):

| | Base | Gate |
|---|---|---|
| Episodes made | 102 | 103 |
| Runs started without pictures | 20 | 0 |
| Picture searches, night + run start | 716 + 840 | 367 + 635 |
| Messages in Needs you | 240 | 4 |
| Queues where the gate falls behind on an empty day | | 0 |

## Waiting for a search that is too busy: the limit on the daily run's time

A day with nothing ready waits for Commons' search at most 35 minutes, and research waits once more, at most 10, when
Wikipedia's search for the subject's own article is too busy: 45 minutes together, before about 90 minutes of production
and the review. Production starts at 9:00 Eastern, which leaves the noon slot. **A daily run set later than about 9:55
Eastern could miss noon on such a day**; the episode would then take the next free slot.
