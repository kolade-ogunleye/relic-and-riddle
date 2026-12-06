# REL-LEDGER: content ledger and cross-run photo reuse (2026-12-05)

First-release additions (STATUS "RELEASE ADDITIONS"; decisions FB-TEXT-POSTS-SPEC-2026-12-05 section 3 and
POSTING-STRATEGY-2026-12-05 section 3.5). Measured on the development runs (output/run_*, read only) and a copy of
the development database. No production data was read; no API was called.

## What was built

- `src/content_ledger.py`: one ledger and one gate for every post kind and platform.
  - Table `content_ledger`, created by `db._init_db` as an additive, idempotent migration (CREATE TABLE/INDEX IF NOT
    EXISTS; no existing table is changed). One row per (post_key, platform, item, hash). Items:
    - `fact`: topic + sha256 of the normalized statement (not the fact id, which a sheet rebuild can renumber);
    - `caption`: sha256 of the normalized caption, with the normalized text kept for the near-duplicate check;
    - `photo`: sha256 + pHash + dHash of the hero, cover or card photo's original (prepared copies are followed back
      through their lineage sidecars, so a crop or face blur of a photo is the same photo).
  - Rows are `booked` (they hold while their booking is open or has posted; a cancelled, failed or expired booking
    frees them) or `published` (always hold). Dry runs record nothing.
  - `check(db, PostPlan)` -> `Verdict(ok, reasons, conflicts)`. Refuses, with the reason in plain words:
    - a fact a text or photo post (`fb_text`, `fb_photo`) would state that any post on the same platform already
      stated within `CONTENT_FACT_REUSE_DAYS` (default 0 = ever). Reels own their facts: a Reel and its Stories and
      carousel are recorded but never refused for a fact;
    - a caption identical or near-identical to another post's, on any platform (word 3-gram containment >=
      `CAPTION_NEAR_DUPLICATE`, default 0.6; caption body only: credit lines, AI disclosure, hashtags, links, emoji,
      case, punctuation and spacing are ignored). A post's own rows (same post_key) are never a repeat of it;
    - a hero, cover or card photo another post showed within `PHOTO_REUSE_DAYS` (default 90). A Reel and its own
      Stories and carousel are one family and share photos by design; a Facebook photo card of the same run is not
      family.
  - Planner API: `unused_facts(db, topic, platform)` (the next verified facts no post on the platform stated, sheet
    order, disputed only on request), `photo_in_use(db, path, run_id)`, `run_plans(run, platforms)` (a run's Reel,
    Stories and carousel plans from its records), `record`, `record_booked`, `record_published`, `backfill`.
- Wiring:
  - `main._require_release` (every live booking and post of a Reel: slot booking, Post now, retry, publish_run) calls
    `_ledger_gate`: a refusal is a `ReleaseBlocked`, so the existing blocked-booking notice shows the reason.
  - `main._schedule_run` records the Reel with its booking; `_book_followers` checks Stories (not booked when refused,
    the schedule line says why) and the carousel (held at booking with the reason, `_hold_carousel(final=True)`) and
    records each with its booking.
  - `MetaPublisher.publish_reel`, `publish_short` and `publish_photos` record what went out after a successful upload
    (the caption as sent). A ledger write error is logged and never turns a posted upload into a failure.
  - Startup (`_report_interrupted`): `content_ledger.backfill` once per database from the publication receipts
    (status published), never blocking startup.
  - Hero planner: `VisualEngine.hero_image(scene_media, avoid=)` / `hero_photo.pick(..., avoid=)` pass over a still
    another post showed within the window and take the next still of the sequence; when every still is in use none is
    passed over (the booking gate then says why).
- Config (`src/config.py`): `CONTENT_FACT_REUSE_DAYS`, `CONTENT_CAPTION_REUSE_DAYS`, `CAPTION_NEAR_DUPLICATE`,
  `PHOTO_REUSE_DAYS`.

## Measurements (dev runs, read only; script kept in the builder's scratchpad, numbers below)

34 dev runs with a verified script, 14 topics (re-runs of one topic are common in dev: these are the duplicates a
ledger exists to stop). Every run is treated as a posting candidate (dev runs are dry runs; none was published, the
dev database has 0 published receipts and 0 bookings, so the dev backfill writes 0 rows).

| Measure | Before (no ledger) | After (gate replayed in time order) |
|---|---|---|
| Caption pairs (Reel + carousel captions, different runs) compared | 2,244 | |
| Identical captions (normalized) across different runs | 32 pairs | 0 pairs in the ledger (18 caption refusals) |
| Hero photo reused by a later run (same original photo) | 5 of 10 runs with a hero record (all same-topic re-runs; 0 across topics) | 0 (7 photo refusals incl. carousel card photos) |
| Facebook text post per run picking the first undisputed fact its own run did not state | 18 of 33 repeat a fact already on the page | 0 of 21 (`unused_facts`; 2 runs had no unused fact left) |
| Runs booked / refused in the replay | 34 / 0 | 23 / 11 (every refusal names the earlier post) |

Caption threshold (word 3-gram containment), measured on the same 2,244 pairs:
- different topics: median 0.014, p99 0.15, max 0.27;
- same topic, fresh captions: median 0.13; the highest non-identical pairs score 0.48 and 0.40 (a different caption
  that quotes one fact sentence of the other word for word);
- repeats: 32 pairs at 1.0, none between 0.48 and 1.0.
0.6 sits above every fresh caption with margin and catches edited repeats that keep 60 % of the wording (tested with
a rewritten opening). Sharing one fact sentence is not refused by this check (see open items).

Fact coverage of the dev records: 8 of 34 runs carry a fact audit (`final_fact_audits`) or `sentence_trace` that
maps to their sheet; 11 runs predate a sheet rebuild (their ids are not trusted: `run_facts` reads nothing from a
sheet built after the run). Live runs carry `final_fact_audits` (all recent runs do).

Evidence: `hero_reuse_before_after.jpg` (two dev Nazca runs about an hour apart drew their covers on the same
original, `08_commons.jpg`, sha256 equal; after: the second booking is refused with the reason shown).

Lineage check: the dev heroes are prepared copies (cache/privacy, cache/text_crop); `root_photo` resolved each to
its `assets/<topic>/NN_commons.jpg` original, so cross-run comparison does not depend on crop or blur settings.

## Tests

`tests/test_rel_ledger.py` (23 tests, all fail before: the module and table do not exist on the base): migration of
an old-schema database (data kept, idempotent reopen), normalization, every gate path (identical / near / fresh
caption, own post, short caption, separate cross-post, measured threshold; fact on same platform / other platform /
Reels own facts / text vs photo card / window / cancelled booking / renumbered sheet; photo across runs / resized
copy / window / family vs photo card / lineage original), hero planner, record idempotence and promotion, backfill
(once, receipts only, kinds and platforms), the release gate through `PipelineCoordinator._ledger_gate`, and the
publisher recording the caption as sent.

## Open items

- Per-platform caption variation inside one Reel request (Facebook + Instagram share one caption today,
  `reel_fields`) belongs to the REL-BAIT lane; this gate treats one request as one post. A separate request (the
  TikTok cross-post) must pass its own post_key and is then held to its own caption.
- Sentence-level reuse (FB spec: never reuse a Reel sentence word for word in a text post) is not enforced here;
  the containment score is available for the text-post builder (QF-151) to apply per sentence.
- Carousel card photos are checked at booking (the plan's stills) and the carousel is held on a conflict; the lazy
  carousel draw does not yet swap in the next photo.
- A partial photo post (some frames posted, then unknown) is not recorded until the outcome is reconciled.
- A fact restated in different words after a sheet rebuild hashes differently (exact statement hash by design).

## Round 2 (lander rulings, 2026-12-05)

- Carousel order: the carousel's photos are checked only once its plan is sound (`carousel_lazy.plan_problem` is
  None), so a broken plan is held at its slot with its own reason (QF-81c), never as a repeat. The QF-81 test
  fixture now gives each episode its own photos.
- New versions: a booked (never published) row no longer holds when its run was superseded
  (`SUPERSEDED_RUNS`: regenerate, rejected, failed, cancelled, timeout, simulated). Make a new version also cancels
  the old bookings, which releases them anyway; Regenerate and a re-render after Reject start a new run of the same
  topic; Re-render (resume) keeps the run id, so its rows are its own. A published row always holds.
- The 11 runs the round-1 replay refused (every earlier run treated as published, the harshest case) are all
  same-topic re-runs of topics never published on dev (times_published 0):

  | Refused run | Conflict | With (dev status) |
  |---|---|---|
  | odessa_catacombs 1793098390, 1793100750, 1793159709 | caption | 1792970549 (timeout) |
  | roman_self_healing_concrete 1793163918 | caption | 1793161347 (failed) |
  | nazca_lines_runway_paradox 1793251266, 1793262388, 1793267092 | caption, photo | 1793247464 (failed) |
  | richat_structure_sahara_eye 1793474473, 1793474843 | caption | 1793468053 (failed) |
  | richat_structure_sahara_eye 1796046522, 1796358116 | photo | 1793272675 (simulated) |

  Replayed with the earlier runs only booked and carrying their dev status, 0 of 11 are refused (9 conflicts were
  with failed or timed-out runs; the last 2 with a simulated run, released since round 2). A version is refused only
  by a run that was published (in production a published topic is not re-run) or by another live, unsuperseded
  booking of the same content, which is a real duplicate.

## Round 3 (independent review F1-F4, lander ruling on errors)

- F1: a run's carousel and Stories captions are its own Reel's family and are never refused as a repeat of it (dev
  damascus pair: 0.67 Reel vs carousel). A separate request of the same kind (a TikTok cross-post) still is.
- F2: the ledger is a duplicate-content gate, not a truth or rights gate. On an internal error the post goes on
  unchecked and one Needs-you notice per run names the error (with its Posting page); an unreadable row is skipped.
- F3: the refusal reads once ("Not posted:" comes from the blocked reply), names platforms as the operator sees them,
  carries one date, and says what works: Make a new version for a caption; for a photo, the date it can be shown
  again, or cancelling the other booking.
- F4: `check` with 10 photos and 2 captions against 40,000 ledger rows (20,000 captions, 20,000 photos): 1.8 s
  (the review measured 14 s before the hashes and shingles were computed once per check). A backfill run that raised
  is tried again at the next start.
