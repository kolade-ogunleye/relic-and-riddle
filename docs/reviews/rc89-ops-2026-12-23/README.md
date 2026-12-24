# rc89 ops lane: the Short on Posting, Wikimedia hold gaps, a false CI failure, the pins, a notice that came back

Builder's evidence, 2026-12-23. Not a review: an independent review follows. Base `v1.0.0-rc88` (2e1bebbd). No
network, no paid call, no bot or production action. The production sample holds no publication payloads, settings or
notifications, so items 1, 4 and 7 are proved on rows shaped as the code of rc87/rc88 writes them, not on
production's own rows.

## 1. The YouTube Short on Posting

**Root cause.** Posting lists `scheduled_posts` rows. A Short has none: it is uploaded inside its Reel's
`publish_run` and leaves only `publications` rows (channel `youtube-shorts`), which the list never read. The card read
them, but for a failure it said a fixed sentence, without the reason or the retry time rc88 stores.

**Change** (`src/posting_view.py`). `short_state` gives one answer for the list and for the card of a Reel not yet
posted; `_short_open_line` words a sent, unsettled Short on the card.

| Rows | List |
| --- | --- |
| published | ✅ posted (its link is with the Reel's on the card; one without says no link was kept) |
| a row before a POST whose sender lives; a retry whose action renews its lease; a posted Reel whose booking is still open | 📤 sending now |
| failed, `retry_after` ahead | ❌ failed: YouTube's daily upload limit; retry after 15:00 ABT on 23 Dec |
| failed, `retry_after` passed | ❌ failed: YouTube's daily upload limit, which has reset since |
| failed, another reason | ❌ Upload-Post says it failed: (its reason, 80 characters at most, cut at a word) |
| unknown | ❓ not found yet: check YouTube |
| none, Reel booked | 🗓 goes with the Reel |
| none, Reel failed or unknown | • not sent: it goes with the Reel |
| none, Reel posted | ⚠️ not posted |
| none, Reel cancelled, Shorts off or a documentary | no line |

Rows from before rc88 have no `said` or `retry_after`, and their `error` holds Upload-Post's whole answer, the
account's e-mail address included. Only the daily limit's code is read from such an answer; none of it is shown.

The Short is **not** counted in "still to post". That line counts bookings, and the Short goes with a Reel that is
counted already.

Before and after, the same database (an episode whose Short failed twice for the daily limit):

    4. Episode A                               4. Episode A
       🎬 Reel ✅ posted                           🎬 Reel ✅ posted
       📱 Stories ✅ posted                        ▶️ YouTube Short ❌ failed: YouTube's daily upload limit; retry
       🖼 Carousel ✅ posted                          after 15:00 ABT on 23 Dec
                                                   📱 Stories ✅ posted
                                                   🖼 Carousel ✅ posted

A page of five episodes with the longest reasons stays under Telegram's 4,096 characters (test).

## 2. A sending card at the tap

**Root cause.** The bot drew nothing until the handler returned, and the handler checks the confirmation, asks
Upload-Post (up to 30 s), sends and waits for the outcome (up to 15 min).

**Change** (`src/telegram_bot.py`). For the two actions that upload a Short with a confirmation (`shnot`, and
`ytshort`, the same class) the card is replaced first: "Sending the YouTube Short", with ← and 🏠 only. If it cannot
be drawn, the buttons are stripped and the action still runs, once. The one-use confirmation, the lease and the
re-post rule are untouched: a second tap already on its way answers "Nothing was sent".

## 3. Wikimedia requests that went past the hold

**Root cause.** The shared hold lives in `commons._get`. Three callers used `requests` directly:

- `image_gen._download_reference` (named in the brief);
- `footage.download` (named in the brief);
- `free_evidence.page_text`, found in the inventory. Its skip list leaves out Wikipedia and Wikimedia links, but not
  Wikisource, Wikidata or Wikivoyage, nor a redirect into any of them.

**Change.** `commons.get`: a Wikimedia host goes through `_get`, any other host through `requests.get` as before.
It decides per redirect hop. A museum's 429 is left to its caller and holds nothing of Wikimedia's.

## 4. The longest hold

**Cap: 86,400 s (24 h)** (`commons.RATE_LIMIT_HOLD_MAX`), from 600 s up. It was 3,600 s until fix round 1.
Wikimedia asks clients to honour Retry-After and names no maximum, so any wait it can mean is kept whole, and only a
faulty header is cut. A longer header is logged. The first version said that Wikimedia's own waits are "minutes to an
hour": that claim came from the brief and has no source, so it is withdrawn.

- The cap applies in the process, in the shared setting, and to the line the fetch script prints.
- archive.org's in-process hold took any header too and uses the same function.
- An over-long value already stored ends 24 hours after it was **written** (the setting's `updated_at`). Counted
  from the reading, it would move at every read and never end. `main.main` rewrites it at a start; readers cap it
  regardless.

## 5. The false CI failure

**Root cause.** The child wrote the status file in place; the parent polled for its existence, and read an empty file
as exit 1. **Change** (`.github/windows-ci/as_basic_user.py`): written as `status.part`, then `os.replace`; an empty
or unreadable file is "not yet", bounded by the existing timeout.

Measured, one writer beside one reader for 20 s: in place 1,010 empty of 7,301 reads; atomic 0 of 3,311.

## 6. Installed packages against the pins

`scripts/check_installed.py`, offline, environment markers respected. By hand it exits 1 on a difference and names the
command. In `scripts/release_check.py` it **reports and never fails**, on production too: what is installed is the
host's state, and a release that changes no requirement installs none, so failing would refuse every tag, the one
that repairs it included. A difference that breaks something fails the native, imports or tests step by name.

## 7. The dismissed notice that came back

**Root cause.** `main.warn_shipped_changes` posted under the key `shipped-changed` whenever the files differed, and
`notifications.post` opens a new item when the key's last one is closed. Nothing recorded what was dismissed.

**Where it runs.** At the start of every run (`run_cycle`: daily, manual, batch, regeneration), in the run's process.
Not at an install, nor at the daemon's start.

**Change** (`src/host_state.py`, `main.py`). The setting `shipped-changes-said` keeps each file the notice named with
the digest of the version shipped then, and what a Dismiss of it dismissed. The next notice names only files not
dismissed at the version shipped now. Undo or Restore takes the dismissal back. A notice that resolved itself is no
dismissal.

- A file that leaves the set and returns unchanged stays dismissed.
- A notice dismissed before this release has no record, so it is said **once more** after the install.

## Which process each change affects

`main.py daemon` (production) and `main.py bot` (development) both draw 1 and 2. Items 3, 4 and 7 act in the daemon, the
runs and the fetch script. Item 5 is CI only. Item 6 is the release check and by hand.

## Tests

New: `tests/test_rc89_short_on_posting.py`, `test_rc89_wikimedia_hold.py`, `test_rc89_ci_status_and_pins.py`,
`test_rc89_shipped_dismissal.py`: 73 tests. On a clean copy of 2e1bebbd, 67 of them
fail and 6 pass; some of the 67 fail because the function they call does not exist there.

| Run (`-n 3` or fewer, finished) | Files | Result |
| --- | --- | --- |
| Touched files and closest importers, local zone | 60 | 2,020 passed, 0 failed |
| The same, TZ=UTC0 | 60 | 2,015 passed, 3 failed, 2 errors; all pass on a re-run (below) |
| Further importers, local zone | 73 | 3,053 passed, 2 skipped, 0 failed |

The UTC0 failures: two test stand-ins that differed from the live objects, corrected
(`test_contact_only_where_required.py`, `test_tg_g11_status_receipts.py`: 64 passed under UTC0), and one test of
`test_ui01f_repost.py` whose thread outlived its 10 s join on the loaded machine, with the two errors it caused in the next tests (the file alone: 50 passed under UTC0).

**Not run:** 232 of the 358 test files that import a changed module, nearly all through `main` or `telegram_bot`
only; and the 73 further files under UTC0. The machine was shared and the time box ended. CI's full suite covers them.

## Fix round 1 (after the independent review of b9afaf77)

- **R1, Retry-After honoured up to 24 h** (item 4 above). A wait can now end tomorrow, so the operator's Fetch says its
  day then ("Thu 24 Dec 09:10 ABT"), also for a 429 that Fetch meets itself. A hold of more than one hour is one
  Needs-you item, "Photo searches are paused", with the time it ends (`notice_conditions._photo_hold`). It rings once
  per hold and resolves itself when the hold ends. It is a condition of the panel, so any process's hold shows,
  the fetch script's included.
- **O2, a restart while sending.** The send is recorded with its process. The next start says once, as a notice, what
  Posting knows and offers 🔎 Check YouTube Short. The start's dashboard replaces the old card.
- **O3** The response of the Wikimedia check in `free_evidence.page_text` is closed.
- **O5, rows from before rc88.** The reset is read from Upload-Post's stored text (`publisher.with_reset`), so Posting
  says it, and "Not there, post it" waits for it as for a newer row.
- **O6, a late result.** It is drawn only while the panel is at the sending card's revision (`update_navigation_target`,
  as a job's result). Otherwise it is a notice under the Short's own key: Needs you while the Short is unsettled, else
  Info.
- **Left as they are, by the lander's ruling:** O1 (`posting_panel` has no length guard, safe at today's 5 episodes a
  page, not by construction at 10) and O4 ("not posted" follows today's Shorts setting, not the one in force when the
  Reel posted).

Tests of this round (`-n 2`): the touched files and the posting, Short, commons and fetch files, 48 files, 1,481 passed
and 0 failed in the local zone and again under TZ=UTC0. Lint ratchet and pyright pass. The other importers were not run
again; CI's full suite covers them.

A hold stops every Wikimedia read, not only photo searches: Wikipedia and Wikidata reads wait too, now for up to a day.
The notice says so.

## Fix round 2 (after the re-review of 2f08bf90)

- **R2, a hold never fails a run or sets a topic aside.** Root cause: the free engine's research asks Wikipedia first,
  and `commons.RateLimited` is no outage, so `run_cycle`'s last `except` read it as a content failure.
  - `fact_sheet.ensure` raises `ResearchHeld` (with when the hold ends) for research a hold keeps from being made.
  - The pick puts topics that need no research first while a hold runs (`needs_research`: a saved sheet that is
    fresh, dense enough and on its subject), each order kept.
  - A 429 the research meets itself: the topic goes back to `queued`, the progress card ends in one line, and the run
    moves on to the next topic that needs no research.
  - None can be made: one Needs-you item, "This run waits for Wikimedia", with the time. **The code has no retry of a
    scheduled run** (only the daily trigger and its one-hour misfire grace), so none was added: the notice says the
    next daily run makes it.
  - A named topic, a new version, a Re-render, a batch and the documentary follow the same rule in their own words. No
    other topic is made in place of one someone named. A batch stops, with one item. Jobs lists a run that never started.
  - The nightly pass leaves out the sheets that need research, with one log line.
  - Another engine's research is not Wikipedia's, so it is not held.
- **R3** The stand-in of `test_qf40_tier_gated_corroboration.py` has a `close()`, as every response does.
- **R4** The general restart notice leaves out the two Short-send buttons. One cut off before its send began has no item
  of its own, so the notice sends the operator to 🔎 Check YouTube Short, never to a second tap.
- **R5** A beat's museums are asked while Commons is held.

`main.py` hunks (claude/rc89-mapcheck changes 5248-5700 and an import; none overlap): the imports and `RESEARCH_WAIT`;
`RUN_COMPLETED_STATUSES`; `run_cycle` (signature, the choice of a topic, the documentary branch, the fact-starved
advance, `except ResearchHeld`, the dual documentary); three new methods before `_inherit_graphics_data`; one `except`
each in `produce_deep_dive` and `resume_run`; `reserve_batch`, `BATCH_STOPS` and `batch_step`; `prebuild_sheets` (moved
out of the daemon's nightly pass); the `run` and `facts` commands; the daemon's outcome branch.

Tests of this round (`-n 2`), 96 files: 2,890 passed, 1 skipped, 0 failed in each zone (local and TZ=UTC0). In the local run
one source-reading test (`test_doc_adaptive_length.py`) failed on the moved pre-build loop; its marker was corrected and
the file passes. Left for CI: 12 render-heavy files that import `fact_sheet` or call
`run_cycle` (design cards, card fields, picture checks and coverage, captions, geo data), and the other importers of
`main`. Not run: a real hold on a host, or a real daemon run.

## Fix round 3 (after the re-review of 4a6b6c20)

- **R6, a run that waited is no failure.** Its row's status is `waiting_research` (`control.WAITED`), outside `STOPPED`, and its
  findings are collected without an error. Every reader of `runs.status` was read; those that changed:
  - Health line and weekly digest count it apart ("waited for Wikimedia"); the ledger files nothing for it.
  - Status shows ⏳ and the words; the dashboard no "Last run failed"; a run's page says it waited and did not fail.
  - `newer_run`, `rerenderable_runs`, `stale_topics` and `retention.remake_reuses` pass over it: it made nothing, so it never
    stands in for an earlier run of its topic (whose Re-render was refused, and its clips freed, otherwise).
  - Review history lists no run that stopped before a video, so it lists none of these either.
  - **Rollback:** rc88's own code was run on a database with such rows (health, dashboard, Status, Queue, History, a run's
    page, digest, retention, the panel's conditions, putting the topic back): nothing breaks and the topic is not blocked. Its
    screens show the raw word, and it keeps such a run's folder.
- **R7, a new version that waits.** The item is the sent-back run's own and carries 🔁 Make the new version, the same
  Make again as everywhere: the reason and note stay recorded for that run, and are read again when it starts.
  - The try counts no new version. The topic keeps its place as that version's: Queue says it waits for Wikimedia, the
    10-minute reconcile does not release it, the panel does not also say "Regenerate did not start", and the queue's next
    pick does not make it without the reason.
  - Tapped while the hold runs, it answers with the time and changes nothing. So does Make a new version of a blocked
    booking, before its bookings are touched.
  - A Re-render that waits has its own button, and leaves its run, its topic and its outage record as they were.
- **R4 nit** The restart notice leaves out only the very tap whose send had begun, matched by its Telegram update.

Tests (`-n 2`), 67 files (run status readers, regeneration, batch, retention, the ledger and this lane's): TZ=UTC0 on the
final code 1,428 passed, 1 skipped, 0 failed. Local zone 1,427 passed, 1 skipped, 1 failed: a stand-in coordinator without
the new method, which became a plain function; the 15 files that use what changed then passed in the local zone (451).

## Fix round 4 (after the check of 3c0c4ea1)

- **R8.** The item of a waiting version holds only while its topic is as it was when the item was posted
  (`notifications.version_waits`, the one rule every reader asks). A requeue, a drop or any other change of the topic's
  status closes it, at once where the change goes through `db`, else at the panel's next scan. The queue's pick leaves
  out only a topic still in production for that version; when it is the only one left, the run says so.
- **Note 1.** A resumed run is never marked as waiting: its own status, error, outage record and place in its chain are
  written back before the progress card and the findings.
- **Note 2.** `docs/deployment.md` says what to do after going back to rc88.

- **Found while testing (item 5).** One run of `test_the_parent_waits_past_an_empty_status_file` hung: Windows refuses
  `os.replace` while a reader has the target open, the write failed once and the status was lost. In CI the file does not
  exist beforehand, but a scanner could hold either file, so `write_status` now tries again for up to 10 s.

Tests (`-n 2`), 73 files, on the final code: 1,647 passed, 1 skipped, 0 failed in the local zone and under TZ=UTC0.

## Deviations

- `SHORT_SAID_FAILED` is gone (superseded); `test_posting_panel.py` checks the new words.
- `footage` no longer imports `requests`; `test_footage.py` patches `requests` itself.
- `ytshort`, `free_evidence.page_text` and archive.org's hold were not named in the brief: the same classes.
