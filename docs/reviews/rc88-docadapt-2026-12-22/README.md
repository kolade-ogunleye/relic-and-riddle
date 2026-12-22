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
    a 12-photo pool: about 40 API calls + up to ~110 downloads in the first pass; in practice bounded by what the
    searches return (the dev hand-back's best pool held 19 usable). Vision review: 12 photos a call, so up to ~10
    calls a pass on the configured review model (free tier on development).
  - Archive film for one candidate: up to 4 queries x (1 search + up to 6 item records + 1 ask search) on
    archive.org with a 1 s pause, one Europeana search per query, at most 4 film downloads (each at most
    `ARCHIVE_FILM_MAX_MB`) into `footage/pending/`. Each candidate once per `PHOTO_POOL_REFRESH_DAYS` (90).
- When: the nightly job runs at 03:00 in `DEFAULT_TIMEZONE` (ABT on production) under its busy lease. Worst case
  added by the documentary: 3 x `FETCH_TIMEOUT` (30 min) = 90 min of photo search plus about 25 min of film search
  (4 queries x 8 requests x 41 s timeouts), so it ends by about 05:00, before the 07:00 ABT daily run; no posting slot
  falls between 03:00 and 07:00 in the shipped defaults (`REEL_POST_TIMES` 12:00,19:00, `FB_TEXT_POST_TIME` 09:00).
  A daily run that still met the fetch would pass over that topic (its pool lock is held), never stop.
- Deep fact sheet in prebuild (Q4, priced, not enabled): one deep sheet is one writer call of about 49,000 characters
  of input (system 5,364 + prompt 43,530 with 200 quotes of ~165 characters, measured with the stubs; about 12,000
  tokens) and up to 32,000 output tokens (35-60 facts, typically far fewer), against about 22,600 characters and
  12,000 output tokens for the Reel's; plus up to 12 cited pages read (Wikipedia: the bot's contact header applies) and
  the same relevance and card checks. Multiply by the writer model's current list price; on the free tier it is quota,
  not money. Nothing here enables it.

## Tests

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
- "Thumbnails": not changed. The fetcher downloads originals by design (Commons' 2880 px rendition measured 32-37 dB
  PSNR against the original at frame size, `src/commons.candidates`), and the documentary's photos are the Reel's pool:
  switching would change Reel photo quality, which step 4 forbids here. Left for the fetcher row (see open risks).
- Q1 kept: footage counting stays off (`FOOTAGE_IN_DOCUMENTARY = False`); approved clips are listed as not counted.
  Film intake still runs (one a night) and only fills `pending/` for the operator.

## Open risks

1. Originals, not thumbnails, are downloaded by the documentary search (up to ~110 a night for one topic); a lander
   ruling or the fetcher row should decide a rendition for bulk documentary intake.
2. Disk: a pool aiming at 61 usable photos holds up to ~122 files; the production VM disk was reported near full. No
   effect while documentaries are paused there.
3. Facts are the second wall: no topic has a deep sheet, and the Reel sheets hold 11-16 facts (under the 18 the floor
   needs). Until deep sheets are built (Q4, priced above), photo_target is None everywhere and the nightly
   documentary intake does nothing.
4. The 429 hold is per process (600 s or Retry-After). A daemon restart forgets it; the fetch subprocess and the film
   search stop at once either way.
5. The Europeana film search runs with whatever key the environment has; the personal key is non-production only
   (photo-source terms 2026-12-21). Production makes no film search while documentaries are paused.
6. `src/commons.py`, `scripts/fetch_commons_images.py`, `tests/conftest.py` and `.github/ruff_baseline.json` are
   shared with other lanes.
