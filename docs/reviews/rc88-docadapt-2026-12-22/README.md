# rc88 lane: adaptive documentary length, ported onto rc87 and finished for review (2026-12-22)

Builder's evidence. Not a review: an independent review follows.

Base `v1.0.0-rc87` (40d9081c). Source: local branch `claude/doc-adaptive` (7 commits on 8f03faaa, built 20 Dec, never
reviewed). Operator ruling of 2026-12-20 (adaptive and configurable: target 8:00, floor 4-5 min, never padded; archive
film counts as picture supply; photo intake beyond the Reel's set size) and the lander's hand-back rulings Q1-Q6.

## Root cause of the hand-back finding

"No dev topic qualified even at 4:00 (max 19 usable photos = 2:49; 4:00 needs 29, 8:00 needs 61)." The length is
`min(cap, facts / 4.5, picture-seconds / 60)` with picture-seconds = approved photos x 7.5 s + 3 planned graphics x 9 s.
Pools are filled to the Reel's size (fetch target `MAX_PHOTOS` 24, refresh only below 12 usable): no topic can reach
29 usable photos by the Reel's intake. The class fix is the source branch's: a documentary candidate's nightly refresh
aims at what `DOC_TARGET_MINUTES` needs (photo_target). That fix was unbounded across topics and did not stop on a
429; both are closed here (below). It also cannot help production today: documentaries are paused there
(`VIDEO_FORMATS=reel`), so no topic is a candidate, and no topic anywhere has a deep sheet until a documentary run
builds one (Q4: deep sheets in prebuild are priced below, not enabled).

## Port (7 commits, cherry-picked in order)

| # | Source | Ported | Conflicts and resolution |
|---|---|---|---|
| 1 | 9e94ac4e doc-S1 heading never fails the run | 8803be40 | `src/trace_check.py` x2. rc87 restructured `check()` (edit-scoped `only`, `pairs`, `_claim_free`, `Findings`) and `evidence_check()` (edit context). Kept rc87's code and added the heading context inside rc87's `if pairs or only is None` branch, and after rc87's edit context in `evidence_check` (renamed the walrus to `heading` so rc87's `context` is not shadowed). |
| 2 | 604cecb3 writer's chapter list | 9f1fc27b | none |
| 3 | 38eb7b10 lint ratchet | 2a451a9b | none |
| 4 | 789ae74f one timed chapter list | 4bf02eb2 | none |
| 5 | 526f40d8 doc-S2 deep sheet, length by evidence | 4762623b | `src/trace_check.py` `check_act`: rc87 added the disputed-readings findings; kept them and returned `(not findings, findings, traced)` (the source returned `len(bad) == 0`, which would have dropped rc87's readings). |
| 6 | 498622cf words under the floor | 11d4f854 | none |
| 7 | d58413f1 doc-adaptive | c125d7ee | `PROJECT.md` (rc87's `edit_refusal.py` row and the new `documentary_length.py` row: both kept, alphabetical). `src/control.py` `images_text`: rc87 added `held`/`holds` (approved but held); kept them and added the source's `documentary` list. |

Builder fixes after the port: 8353bb87, c2bb7beb, 489392ff (and this note).

## What changed in the builder fixes (file: what)

- `tests/test_doc_s2_depth.py`: the Reel's fact-sheet request digest was recorded on 789ae74f; rc86/rc87 changed the
  Reel prompt. Measured with the test's own stubs on a clean export of rc87 and on this branch: the same digest
  `36a59348ea97...`. The constant now names rc87.
- `src/documentary_length.py`: pyright error in the new module (`reportOptionalOperand`) fixed; `MIN_ACTS` 5 -> 3
  (Q5: acts scale with length, min 3: 4:00 = 3 acts of ~187 words, 8:00 = 5, 12:00 = 8).
- `src/asset_pipeline.py`:
  - `documentary_refresh_pick` (Q3): the nightly pass aims **one** topic's refresh at its documentary, the first
    candidate among the next three whose documentary search is due; none without `COMMONS_CONTACT` (Wikimedia's
    User-Agent policy: the contact is sent only from the bot's environment at runtime) or while a 429 is held.
    `ensure_pool(documentary=...)` carries it; the source aimed every candidate among the three.
  - `_fetch`: a search the fetch script ends with `RATE_LIMITED_EXIT` holds every later photo search of the process
    for `RATE_LIMIT_HOLD` (600 s); `_ensure_pool` ends its passes, and does not stamp `pool_doc_fetched_at` (the
    documentary search is made another night, not 90 days later and not round the 429).
  - `documentary_film_intake`: at most one search a night (`limit=1`); a search archive.org stopped with 429 is not
    recorded and no other is made.
- `src/commons.py` (shared): `_get` raises `RateLimited` (an `HTTPError`, so every existing handler still applies)
  on a 429 it does not wait out within `max_wait`, and holds the host for 600 s or its Retry-After: no later request of
  the process goes to it. Before, the fetcher's next file, query or topic asked the same host again after a 429 (its
  per-candidate `except Exception: continue`). The existing Retry-After wait inside `max_wait` is unchanged.
- `scripts/fetch_commons_images.py` (shared): stops before the next topic once a host is held and exits
  `RATE_LIMITED_EXIT` (76) with one line saying so.
- `src/archive_film.py`: archive.org's 429 holds it (600 s or Retry-After) and ends the whole Find film search (it
  used to stop one request and go on with the next query, film and Europeana).
- `main.py`: the nightly pass calls `documentary_refresh_pick` once and passes `documentary=` per topic; docstring
  "3-8 acts". `src/models.py`: docstrings "3-8 acts".
- `docs/documentary-rebuild.md`: the adaptive paragraph had split the settings table (moved after it); goal and
  acceptance criterion now 4-12 minutes, 8 preferred, acts 3-8 (Q5); one candidate a night, contact, 429.
- `.github/ruff_baseline.json` (shared): `src/control.py` E501 156 -> 155 after the conflict resolution.
- `tests/conftest.py` (shared): an autouse teardown clears the three 429 holds after each test. Without it,
  `test_rc87_ovconfirm.py`'s real-`_get` 429 (Retry-After 3600) held commons.wikimedia.org for the worker, and
  `test_image_ranking.py::test_api_calls_follow_wikimedia_etiquette` after it failed (shown with `--noconftest`:
  1 failed, 1 passed; with it: 2 passed).

Tests that fail before and pass after (run on an export of 8353bb87, the port with only the digest/pyright fix):
`tests/test_rc88_docadapt.py` 9 of 9 then failed (the 10th, acts from 3, was added with 489392ff and fails on any
tree with `MIN_ACTS = 5`); `tests/test_doc_adaptive_length.py` Reel-decision and nightly tests failed there on the
`documentary` argument. The previously skipped case (a candidate's nightly refresh) now runs: a candidate that is not
the night's pick decides exactly as the Reel's pool.

## Settings (step 2)

`DOC_TARGET_MINUTES=8.0`, `DOC_FLOOR_MINUTES=4.0`, `DOC_MAX_MINUTES=12.0` are in `.env.example` section 3 next to
`VIDEO_FORMATS` (the formats and YouTube block), and in `src/config.py` under their own names, so `src/env_sync`
reads their running values directly (no `RUNNING_AS` entry needed) and adds them as "already in effect" on an
environment that lacks them. `tests/test_rc87_settings_template.py`, `test_settings_inventory.py`,
`test_env_reconcile.py`, `test_env_sync_repeated_2026_10_28.py`, `test_env_file_not_read.py`: 89 passed.

## Measurements: the length each topic would get (step 3)

Read-only production sample (pulled 2026-11-08: the newest production data available to a worktree; today's sets may
differ), evaluated with today's code (`image_review.usable_photos`, including rc86's rights gate), `MAX_GRAPHICS` 3.
Clips: approved files in `assets/<topic>/footage/` (none in the sample). Facts: the shipped Reel sheet (no topic has a
deep sheet: documentaries are paused on production). "Pictures allow" is the length with facts not limiting.

| Topic | Photos | Usable | Reel ready | Clips | Reel-sheet facts | Pictures allow | Photos short of 4:00 | Photos short of 8:00 |
|---|---|---|---|---|---|---|---|---|
| amber_room_heist | 18 | 16 | yes | 0 | 12 | 2:27 | 13 | 45 |
| antikythera_mechanism | 20 | 7 | no | 0 | 15 | 1:19 | 22 | 54 |
| damascus_steel_nanotubes | 9 | 9 | yes | 0 | 13 | 1:34 | 20 | 52 |
| derinkuyu_underground_city | 20 | 1 | no | 0 | 15 | 0:34 | 28 | 60 |
| gobekli_tepe_enclosure_d | 20 | 10 | no | 0 | 13 | 1:42 | 19 | 51 |
| gol_gumbaz_whispering_gallery | 10 | 9 | yes | 0 | 15 | 1:34 | 20 | 52 |
| kailasa_temple_monolith | 20 | 19 | no | 0 | 15 | 2:49 | 10 | 42 |
| lycurgus_cup_nanotech | 11 | 10 | yes | 0 | 13 | 1:42 | 19 | 51 |
| nazca_lines_runway_paradox | 7 | 6 | no | 0 | 13 | 1:12 | 23 | 55 |
| odessa_catacombs | 12 | 0 | no | 0 | 11 | 0:27 | 29 | 61 |
| richat_structure_sahara_eye | 19 | 19 | yes | 0 | 13 | 2:49 | 10 | 42 |
| roman_self_healing_concrete | 20 | 7 | no | 0 | 12 | 1:19 | 22 | 54 |
| trepanation_miracle | 15 | 0 | no | 0 | 14 | 0:27 | 29 | 61 |
| unfinished_obelisk_aswan | 9 | 9 | yes | 0 | 13 | 1:34 | 20 | 52 |
| voynich_manuscript | 18 | 16 | yes | 0 | 16 | 2:27 | 13 | 45 |
| wieliczka_salt_mine | 11 | 7 | no | 0 | 15 | 1:19 | 22 | 54 |

- **0 of 16 reach the 4:00 floor.** Every topic's decision today is Reel-only. The closest (19 usable) need 10 more
  usable photos for 4:00 and 42 more for 8:00.
- Supply needed from zero: 4:00 = 29 usable photos and 18 verified facts; 8:00 = 61 photos and 36 facts; 12:00 =
  54 facts (and pictures for 12:00). The Reel sheets hold 11-16 facts (2:26-3:33 of facts): the facts are a second
  wall, which only a deep sheet (35-60 facts asked) can pass.
- On production no topic is a candidate (`VIDEO_FORMATS=reel` makes `photo_target` None), so nothing in the nightly
  pass changes there.

## Short path unchanged (step 4)

Method: decision identity on recorded inputs, before (a clean export of rc87, 40d9081c) and after (this branch).

1. The Reel's fact-sheet request (system prompt, prompt, research arguments, file): same SHA-256 on both trees under
   the test's stubs (`36a59348...`); asserted by `test_the_reels_fact_sheet_request_is_byte_for_byte_unchanged`.
2. The Reel's pool decisions: the six recorded scenarios (`REEL_DECISIONS`) decide the same on the rc87 export and on
   this branch (6 passed on both), for a non-candidate and for a candidate that is not the night's pick.
3. The copy check's inputs on real production copy: for all 68 payloads of the sample's 34 runs
   (`verified_script.json`, `script_metadata.json`), the review rules fingerprint, every public fingerprint and every
   caption/description surface the number check reads are identical on both trees (0 differences). This covers the
   widened navigation stripping (`trace_check._public_prose`, doc-S1), which is shared with the Reel's caption.
4. Code: every `main.py` hunk is in `compute_act_chapters`, `_audit_documentary`, `produce_deep_dive` or the nightly
   pass; `chapter_fit_problems`, `check_chapter_fields`, `public_description` are called only from
   `produce_deep_dive`; no stories, carousel or Reel renderer file is in the diff. The fetcher's original/rendition
   choice is unchanged, so a Reel photo fetched after this change is fetched as before.

## Cost and timing of the nightly intake (step 5)

- **Production: 0 extra requests and 0 extra time a night** (no candidate while documentaries are paused).
- With documentaries on (development today, production later), whatever the topic count (the pass looks at the next
  three): at most **one** documentary photo search and **one** archive film search a night.
  - Photo search for the picked topic: up to `PHOTO_POOL_FETCH_PASSES` (3) fetch/review passes, each ended at the first
    pass that adds nothing or by a 429. Per pass: 2 Commons search calls per query (the specs hold 1-10 queries, median
    3, plus up to 3 identity searches and the curated shot queries), at most 2 category calls, then one download per
    candidate until the pool reaches its target (two candidates per photo the documentary lacks, at most
    2 x photo_target: 122 for 61), diversity rejects included. Paced one at a time with a 1 s pause. Upper bound from
    a 12-photo pool: about 40 API calls a pass; downloads at most 40 originals a night in all (round 2, ruling 5).
    Vision review: 12 photos a call, so at most 4 calls a night on the configured review model (free tier on
    development).
  - Archive film for one candidate: up to 4 queries x (1 search + up to 6 item records + 1 ask search) on
    archive.org with a 1 s pause, no Europeana without `EUROPEANA_KEY_KIND=project` (fix rounds 1-2), at most 2 films
    waiting per topic (fix round 1, R2; each download at most `ARCHIVE_FILM_MAX_MB`) into `footage/pending/`. Each
    candidate once per `PHOTO_POOL_REFRESH_DAYS` (90).
- When: the nightly job runs at 03:00 in `DEFAULT_TIMEZONE` (ABT on production) under its busy lease. Worst case
  added by the documentary: 3 x `FETCH_TIMEOUT` (30 min) = 90 min of photo search plus about 25 min of film search
  (4 queries x 8 requests x 41 s timeouts). Fix round 1 (D) bounds it by construction: documentary work starts only
  until 2 h before the daily run (`SCHEDULE_DAILY_RUN_TIME`; 05:00 for 07:00), and each photo pass (fetch and review:
  30 min + 10 s a downloaded photo, round 2) or film search (30 min) only if it ends before the run; a pass the scheduler's 6 h misfire grace starts late does the
  Reel's refresh only. No posting slot falls between 03:00 and 07:00 in the shipped defaults (`REEL_POST_TIMES`
  12:00,19:00, `FB_TEXT_POST_TIME` 09:00).
- Deep fact sheet in prebuild (Q4, priced, not enabled): one deep sheet is one writer call of about 49,000 characters
  of input (system 5,364 + prompt 43,530 with 200 quotes of ~165 characters, measured with the stubs; about 12,000
  tokens) and up to 32,000 output tokens (35-60 facts, typically far fewer), against about 22,600 characters and
  12,000 output tokens for the Reel's; plus up to 12 cited pages read (Wikipedia: the bot's contact header applies) and
  the same relevance and card checks. Multiply by the writer model's current list price; on the free tier it is quota,
  not money. Nothing here enables it.

## Review fix round 4 (round 3 check of a8813a13: MERGE-AFTER-FIXES; R3-1)

| Item | Change | Test |
|---|---|---|
| R3-1 a fetch cut by a hold is not an empty search | `_fetch` notes an exit 76 (`_fetch_rate_limited`). `_ensure_pool` then records the search (`pool_fetched_at`, `pool_fetch_added`) only if it added photos. A 76 that added nothing leaves the last record as it was, so `searched_empty_recently` does not hold the pool for `PHOTO_POOL_RETRY_HOURS` after a 10-minute hold, and it does not count as the documentary's made search. The stored hold then ends the call's passes (`rate_limit_hold`), so the held host is not asked again in that call. Reel and documentary alike; the Reel's command line is unchanged. | `test_a_fetch_cut_by_a_hold_that_added_nothing_is_not_an_empty_search[False/True]` (one run, the earlier `pool_fetched_at` and `pool_fetch_added` 4 unchanged, not empty-recently, not stamped, the hold kept): fails on a8813a13; `test_a_fetch_cut_by_a_hold_that_added_photos_stays_recorded[False/True]` (2 added: recorded now, not stamped): passes on both, as it should |

## Review fix round 3 (re-review of 257f29d1: MERGE-AFTER-FIXES; R2-1 and the lander's items 2-5)

Each row: the change, and its test in `tests/test_rc88_docadapt.py`. On 257f29d1 these fail: 9 failed (the existing
full-disk test only by the derived floor's figure, 7.7 GB not 8 GB), 35 passed. The positive guard
`test_a_made_documentary_search_that_ends_on_its_own_is_recorded` passes on both, as it should.

| Item | Change | Test |
|---|---|---|
| 1 (R2-1) stamp only after a made search | `_ensure_pool` keeps `doc_made`, set when a documentary `_fetch` returns a made search. `pool_doc_fetched_at` is written only with it, both where the target is met and where the passes end on their own: a busy pool (`POOL_BUSY_EXIT`) or a pass skipped by `searched_empty_recently` is no search. | The reviewer's two probes: `test_a_busy_pool_is_not_recorded_as_a_documentary_search`, `test_a_pass_that_makes_no_search_is_not_recorded_as_a_documentary_search`; the guard above |
| 2 a hold from another process stops the fetch script as rate limited | `commons.wikimedia_held()` (this process's held Wikimedia hosts, plus the shared hold another process met) and `commons.wikimedia_hold_ends()` (the later end of both). The fetch script's topic stop and its exit-76 check use them. A `RateLimited` raised under that hold is "stopped", not "Commons request failed", and the topic is not counted as short. The script prints the rate-limit wording and `HOLD_UNTIL_LINE`, and exits 76. The hold is kept and the documentary is not stamped; in round 3, `_fetch` still counted a 76 as a made search, so a 76 that added nothing was recorded as an empty search (R3-1, fixed in round 4). | `test_a_shared_hold_stops_the_fetch_script_as_rate_limited[Reel/documentary]` (the hold already in force: no topic searched); `test_a_shared_hold_met_mid_search_exits_rate_limited_not_failed[Reel/documentary]` (the reviewer's race: the hold lands during topic a; before, exit 2 and "Commons request failed" for a and b) |
| 3 headroom from the caps | `documentary_space_headroom_gb()` = (`DOC_DOWNLOADS_PER_NIGHT` x `COMMONS_DOWNLOAD_MAX_MB` + `FILM_PENDING_MAX_MB` + `ARCHIVE_FILM_MAX_MB`) / 1024. That is 2.69 GiB at the defaults (40 x 50 + 500 + 250 MB), so the floor is 7.7 GB. `DOC_SPACE_HEADROOM_GB` is gone. | `test_the_disk_headroom_follows_the_caps` (defaults; then 20 x 100 MB and a 1000 MB film: 3.42 GiB, so 8.0 GB free is short); `..._full_disk_skips_the_documentary_intake` (7.6 short, 7.8 not) |
| 4 hold read | `_stored_hold` reads the setting over a read-only sqlite connection (`mode=ro`), with `HOLD_READ_TIMEOUT` 1 s, not the 30 s busy timeout. A missing database is no hold. An unreadable or locked one is no hold, warned once per process. Writes still go through `PipelineDatabase`. | `test_an_unreadable_hold_database_is_no_hold_said_once` (5 reads, 1 warning); the round-2 hold tests (a stored hold is still read by a fresh process) |
| 5 wording | `docs/documentary-rebuild.md` names the processes that share the hold: those started through `main.py` (the daemon, its Telegram Fetch, every run) and the photo fetch script. It also names the operator's one-off scripts that keep only their own in-process hold. The test wording on `EUROPEANA_KEY_KIND` is corrected. | - |

Follow-up (not changed here): `src/footage.py:92` and `src/image_gen.py:800` call `requests.get` on Wikimedia
directly (both already in rc87), so they bypass `commons._get` and its hold, the shared hold included. They should
go through `commons._get`, or at least check `commons.wikimedia_held()`.

## Review fix round 2 (re-review of 2272e53c: MERGE-AFTER-FIXES; lander rulings 1-7)

Each row: the change, and its test in `tests/test_rc88_docadapt.py`. On 2272e53c these fail: 12 failed (the two
Europeana harness cases and the env_sync test only by the setting's new name), 23 passed.

| Ruling | Change | Test |
|---|---|---|
| 1 one shared hold | `commons.share_holds(store, reader)`, registered by `asset_pipeline.register_holds` (at import, and called by `main.main` and the fetch script's `main`): a Wikimedia 429 set by `commons._get` in any process (the daemon's Telegram Fetch, a run's beat images, Wikipedia/Wikidata reads, the fetch script) is written to `wikimedia-rate-limit-until` (later end wins), and `_get` asks no Wikimedia host while it lasts. The database is opened once per path for it. | The reviewer's probe: `test_a_429_met_in_process_is_held_by_every_process` (in-process 429, Retry-After 3600; a process without that memory and a reloaded module hold it; commons, upload and Wikipedia are not asked) |
| 2 Wikimedia only | `commons.is_wikimedia`; `hold_ends`, `held_hosts(wikimedia=True)`, the shared store and read and the fetch script's exit 76 and its topic stop cover Wikimedia hosts only (`WIKIMEDIA_HOSTS`: wikimedia, wikipedia, wikidata, wikisource, wikivoyage). A museum host's 429 holds only that host in its process; "Wikimedia asked us to slow down" appears only for a Wikimedia hold. | `test_a_museum_hosts_429_holds_only_that_host` (Library of Congress 429: that host held, Wikimedia asked, nothing stored, the fetch script searches every topic and does not exit 76) |
| 3 window and budget | `_ensure_pool` checks `documentary_window()` before the first documentary pass and `documentary_step_fits(documentary_pass_seconds(...))` before each: `FETCH_TIMEOUT` (30 min) + the night's remaining downloads x `REVIEW_SECONDS_PER_PHOTO`. The review time per photo is not separable in the logs (they record a fetch and its review together: 5-7 min for a 16-20 photo pool, dev 2026-12-07..19), so a conservative 10 s a photo is used (a 12-photo call at 2 min); at 40 downloads a pass is budgeted 36 min 40 s. | The reviewer's 06:20 probe: `test_no_documentary_pass_starts_after_the_window` (picked at 03:00, its turn at 06:20: no fetch, no review); `..._refresh_stops_before_the_run` (05:00 pass made, 06:30 pass not) |
| 4 the 90-day stamp | `pool_doc_fetched_at` is written only when the documentary passes end on their own (its target met, a pass that adds nothing, or its passes used), never when cut by the window, the nightly download cap or a 429 (the pick already skips on a full disk). | `..._refresh_stops_before_the_run`, `..._downloads_at_most_40_a_night`, `test_after_a_429_...` (not stamped); `test_doc_adaptive_length.py` (stamped after its passes) |
| 5 originals, 40 a night | The rendition path is removed (`commons.candidates` and the search request are as in rc87). The documentary's fetch passes `--max-downloads` (what is left of `DOC_DOWNLOADS_PER_NIGHT` = 40); the fetch script counts every picture it tries to download across its passes, stops there and prints `commons.DOWNLOADS_LINE`, which `_fetch` reads. The Reel's fetches pass neither. | `..._downloads_originals_as_every_fetch_does`, `test_the_fetch_script_downloads_at_most_its_cap` (3 of 10; the Reel's call 10), `..._downloads_at_most_40_a_night` (passes allowed 40 then 10, no third), `..._only_the_documentarys_fetch_asks_for_the_documentary_mode` |
| 6 parked until Q4 | Documented (below and `docs/documentary-rebuild.md`): no code. | - |
| 7 key kind | `EUROPEANA_KEY_KIND`, personal or project (default personal; any other value is personal; `config.europeana_project_key()`); `EUROPEANA_PROJECT_KEY` and `env_sync.NOT_SECRET` are gone (`env_sync.py` is as at 189ff29a). | `test_the_key_kind_is_a_setting_that_changes_nothing` (missing line: already in effect; `project`: a change), the Europeana harness cases |

Ruling 6, plainly: **with C, the nightly photo and film intake cannot start on any host, production or development,
until Q4.** A topic is a candidate only with a deep sheet; a run builds a deep sheet only once the pictures reach the
floor (29 usable photos at 3 graphics), and the Reel's own intake stops a pool at `MAX_PHOTOS` 24, so no pool grows
to the floor without the documentary intake, which needs the deep sheet first. Only a deep sheet already on disk (60
days) or the operator's own uploads get a topic in. Building deep sheets in the nightly prebuild (Q4) is to be priced
to the operator (estimate in "Cost and timing" above); candidacy is not reworked here.

## Review fix round 1 (review record: MERGE-AFTER-FIXES; lander rulings R1-R3, A-G; A and the setting's name
superseded by round 2)

Each row: the change, and its test in `tests/test_rc88_docadapt.py` (every one fails on 189ff29a: 22 failed there,
the Reel-only inert case passing as it should; run from an export with the clock shims made optional).

| Ruling | Change | Test |
|---|---|---|
| R1 Europeana off by construction | `EUROPEANA_PROJECT_KEY` (default false; `.env.example` beside `EUROPEANA_API_KEY`; `env_sync.NOT_SECRET` so a missing line is "already in effect", not a credential). The nightly film search passes `europeana=` it to `archive_film.find`; the documentary photo refresh runs the fetch script with `--documentary`, whose museum searches use `museum_sources.pool_sources(True)` (no Europeana without it). The operator's Fetch and Find film, the Reel's fetches and a run's line search are unchanged. | `..._film_search_asks_europeana_only_with_a_project_key[False/True]` (the reviewer's harness: documentary on, personal key, setting absent: no `api.europeana.eu` request), `..._photo_search_asks_europeana_only...`, `..._switch_is_a_setting_that_changes_nothing` |
| R2 disk floor, film cap | `documentary_space_short`: the pre-flight minimum (`ops.PreFlightHealthChecker().min_disk_gb`, 5 GB) plus 3 GB for one night (122 candidates x 20 MB; production's largest photo 16.9 MB; film within its cap) where the assets are kept. Under it the pick and the film search skip; `documentary_space_notice` (nightly) logs one line a night and sends one Needs-you notice ("Disk nearly full", key `documentary-space-short`) until there is room, then closes it. Film: a topic with 2 films or 500 MB waiting is passed over (not recorded, searched once they are chosen or dropped); a search asks for at most the clips left and stops at 500 MB (one segment may pass it); no film past the cap is downloaded. | `..._full_disk_skips_the_documentary_intake`, `..._full_disk_is_said_once_until_it_has_room`, `test_pending_film_is_capped_per_topic`, `..._film_search_stops_at_the_pending_cap` |
| R3 one hold for the process tree | The fetch script prints the hold it applied (`commons.HOLD_UNTIL_LINE`, Retry-After whole); `_fetch` keeps the later of that and any earlier hold as the database setting `wikimedia-rate-limit-until` (a run subprocess and a restarted daemon hold it), with an in-process copy should the database refuse it. `rate_limit_hold` is the later of that and this process's own commons hold (`commons.hold_ends`), and the pick, `_fetch`, the passes and the operator's Telegram Fetch (in the daemon's process) all respect it. | The reviewer's two scenarios: `..._429_this_process_met_holds_the_nightly_search_too`, `..._hold_the_fetch_script_applied_is_kept_whole_and_survives_a_restart`; `..._operators_fetch_waits_out_a_hold...`; the fetch-script test checks the printed hold (Retry-After 900) |
| A renditions | `commons.candidates(rendition=True)` takes Commons' 2880 px-tall rendition (`RENDITION_HEIGHT`, the `iiurlheight` every search already asks for: no extra request) of any file taller than it, judged on the rendition's own size; the fetch script's `--documentary` passes it. The Reel's fetches pass nothing: original as before. | `..._documentary_takes_commons_rendition_the_reel_the_original`, `..._only_the_documentarys_fetch_asks_for_the_documentary_mode`, the fetch-script test (`--documentary` reaches `fetch_topic`; the plain call is unchanged) |
| C pictures first | `ScriptEngine.documentary_length` checks `documentary_length.pictures_reach_floor` first; if the pictures cannot reach the floor no deep sheet is built (no model call) and the plan says "no deep sheet built" (`facts_known` False; a sheet already on disk still gives its facts). | `test_no_deep_sheet_is_built_when_the_pictures_cannot_reach_the_floor` |
| D the night window | `documentary_window` / `documentary_step_fits` (above, "When"); main's job hour is `asset_pipeline.NIGHTLY_HOUR`. | `..._starts_by_0500_and_ends_before_the_0700_run` (05:01, 08:00 misfire, 02:30, 23:00: none), `test_no_documentary_work_after_the_window`, `..._refresh_stops_before_the_run` |
| E | The reviewer's Reel-only inert harness, adapted (requests, sessions and subprocess recorded, the assets tree hashed). | `..._reel_only_hosts_nightly_intake_asks_nothing_and_writes_nothing` |
| G | `trace_check._public_prose`: a line's opening "3." / "4)" is navigation only in a numbered list (a line opens with the number before or after it) or before a timestamp or act label. | `..._caption_that_opens_with_a_bare_figure_keeps_it...`; the 68 production payloads: rules fingerprint same, 0 public-fingerprint and 0 caption/description surface differences against rc87 (re-measured) |

B and F (documented, no code):

- B. The intake reaches production only after Q4: a topic is a documentary candidate only with a deep sheet, and the
  nightly pass builds none (Q4: deep sheets in prebuild, priced above, not enabled). A deep sheet expires after 60 days
  while a candidate is searched once per 90-day refresh period, so even then a candidate may lose its sheet between
  two searches. Until Q4 is decided, production's nightly documentary intake does nothing, documentaries on or not.
- F. The commons per-host 429 hold now applies to every Wikimedia read made through `commons._get` in a process
  (searches, downloads, licence lookups, beat images), not only the pool fetch: intended, as the rule is to stop on a
  429. Shared files this lane touched also include the ruff baseline counts lowered for `src/footage.py` and
  `src/script_engine.py` (cherry-picked fixes).

## Tests

Fix round 4 (-n 3, local, no time limit): the lane's tests and every test file importing asset_pipeline, 20 files:
775 passed. Lint check OK (7774 known); pyright 0 errors.

Fix round 3 (-n 4; the machine shared with other lanes' runs):

- Local, 46 files (the lane's tests and every test file importing asset_pipeline, commons or the fetch script): 1551
  passed. TZ=UTC0, the same 46 files: 1551 passed.
- The broader 191-file set was started twice and stopped by its own 50-minute timeout at 20-25% (no failure before
  it); CI's shards should run it.
- Lint check OK (7774 known, baseline equals the tree); pyright 0 errors. trace_check is unchanged since round 1.

Fix round 2 (on a3d9f815's code; -n 4):

- Local, 185 files (every test file naming asset_pipeline, trace_check, commons, the fetch script, env_sync,
  museum_sources or telegram_images, the touched tests among them): 5265 passed, 6 skipped, 0 failed.
- TZ=UTC0, 65 files (round 1's set): 1822 passed.
- Lint check OK (7774 known, baseline equals the tree); pyright 0 errors. trace_check is unchanged since round 1 (the
  68-payload copy check stands).

Fix round 1 (on 7c7c7031's code; -n 4, the machine shared):

- Local, 266 files (the reviewer's 172 plus every test file naming asset_pipeline, commons, archive_film,
  museum_sources, env_sync, documentary_length, script_engine, telegram_images, trace_check, the fetch script or the
  nightly pass): 7675 passed, 17 skipped, 3 failed. The three (`test_qf54a_photo_search.py`, two in
  `test_image_ranking.py`) were stubs of `search_all` taking two arguments: the Reel's call now passes exactly the two
  it did (7c7c7031). Those files, the lane's and the museum tests again: 320 passed; the 18 files importing the fetch
  script: 623 passed.
- TZ=UTC0, 65 files (the reviewer's 62 plus the lane's, the museum, settings and chapter tests): 1817 passed.
- Copy check on the 68 production payloads after G: rules fingerprint same, 0 public, 0 caption/description diffs.
- Lint check OK (7774 known, baseline equals the tree); pyright 0 errors.

Round 0 (the first hand-back):

- Local, 123 files (every touched test file, and every test file importing asset_pipeline, archive_film, commons,
  card_composition, trace_check, fact_sheet, free_evidence, documentary_length, footage, delivery_profiles, the fetch
  script or prepare_validation, or exercising the nightly pass, produce_deep_dive or the photo screens):
  3865 passed, 9 skipped, 1 failed. The failure (`test_rc87_ovconfirm_job.py::test_r5_...`) was the 429 hold leaking
  between tests: the run started before the conftest teardown was committed. With it, those files and their
  neighbours (`test_rc87_ovconfirm.py`, `test_rc87_ovconfirm_job.py`, `test_image_ranking.py`,
  `test_rc88_docadapt.py`, `test_doc_adaptive_length.py`): 116 passed.
- TZ=UTC0, 61 files (touched tests and importers of asset_pipeline, archive_film, commons, documentary_length, the
  fetch script, the nightly pass): 1755 passed (the session's QF-111 guard then flagged this README, edited during
  the run, not a test); the three leak files again under TZ=UTC0: 75 passed.
- Not run: the whole suite (729 files; `src/config` and `main` are imported by nearly all). It was started and
  stopped at 3% after 25 minutes on a machine at 100% CPU shared with the other rc88 lanes; CI's shards should run it.
- Lint: `scripts/lint_ratchet.py check` OK (7774 known, the baseline equals the tree); `pyright` on the new-module
  list: 0 errors.

## Deviations

- The brief's "7 commits on 498622cf": the 7 commits are 9e94ac4e..d58413f1 on 8f03faaa (498622cf is the 6th).
- Renditions: round 1 took a 2880 px-tall rendition; round 2 (ruling 5) reverted it. A height-bound rendition's width
  varies per file, so it is not one of Wikimedia's listed thumbnail steps the 2026-12-19 fetcher brief requires, and
  that cannot be checked offline here. The documentary downloads originals, as every fetch does, at most 40 a night;
  renditions for every fetch stay the fetcher row's.
- Q1 kept: footage counting stays off (`FOOTAGE_IN_DOCUMENTARY = False`); approved clips are listed as not counted.
  Film intake still runs (one a night) and only fills `pending/` for the operator.

## Open risks

1. Parked until Q4 (ruling 6): no topic has a deep sheet and none can become a candidate on any host, so the nightly
   documentary intake does nothing until deep sheets are built in prebuild (priced to the operator first).
2. Originals, not renditions: up to 40 original downloads a night for the one picked topic (each up to 35 MB, or
   `COMMONS_DOWNLOAD_MAX_MB`), against Wikimedia's preference for listed thumbnail steps; the fetcher row decides
   renditions for every fetch.
3. The review budget per photo (10 s) is a conservative figure, not a measurement: the logs do not time a review apart
   from its fetch.
4. The disk floor is measured where the assets are kept, once a night. One night's intake is bounded by its caps
   (2.69 GiB at the defaults), not by a byte counter during the fetch.
5. The shared hold is read from the database at each Wikimedia request (a read-only query with a 1 s timeout,
   beside the 1 s pause each request already takes). A process that never imports `asset_pipeline` does not share
   its holds: the operator scripts named in `docs/documentary-rebuild.md`. `src/footage.py:92` and
   `src/image_gen.py:800` read Wikimedia without `commons._get` (rc87, follow-up above).
6. Shared files: `src/commons.py`, `scripts/fetch_commons_images.py`, `src/museum_sources.py`, `src/telegram_images.py`,
   `src/config.py`, `.env.example`, `main.py`, `tests/conftest.py` (round 0), `.github/ruff_baseline.json` (round 0).
