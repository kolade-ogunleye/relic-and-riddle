# Relic & Riddle: project map

The quick orientation for a new contributor or agent: the stack, how to build and test, and where each part of the
pipeline lives. `README.md` is the operator's guide; `AGENTS.md` holds the environment boundaries every change must
respect; `docs/` has the deployment, runtime and design records.

## Stack

- Python 3.11 (`pyproject.toml` `requires-python`), Windows on the workstation and the production VM; CI on Linux.
- Dependencies: exact pins in `requirements.txt`, locked with hashes in `uv.lock` (uv 0.13.8); production installs
  `requirements.lock`, the hashed export, with `--require-hashes --no-deps` (QF-76). Licences:
  `THIRD_PARTY_NOTICES.md`; local models and binaries: `tools/MANIFEST.json` (QF-90).
- Media: FFmpeg 8.1 with libass, HarfBuzz and FriBidi (`scripts/check_ffmpeg.py`), Pillow with raqm, OpenCV,
  ONNX Runtime (DirectML on Windows).
- Services: Telegram (operator review and approval), Gemini or Claude (writing and fact checks), ElevenLabs or Azure
  Speech (voice), Upload-Post or the Graph API (publishing). Every paid call is capped; dry runs are not free.

## Build and run

```bash
python -m venv .venv && .venv\Scripts\activate
pip install --require-hashes --no-deps -r requirements.lock     # what production installs
python main.py health                                            # local checks; --live also probes the services
python main.py test <topic_id>                                   # one dry run, no posting
```

Production is installed by the signed-release deployer (`docs/deployment.md`); development runs through
`scripts/windows_runtime.ps1`.

## Test targets

- `pytest -q -n 4`: the whole suite, network-blocked (a test that opens a real connection fails). The README's count
  equals `pytest --collect-only -q` on CI's Linux runner (CI: `scripts/test_count.py`).
- CI (`.github/workflows/tests.yml`): 8 shards; shard 1 also runs the repository checks
  (`scripts/check_lock.py`, the `requirements.lock` export diff, `scripts/third_party_notices.py --check`, the README
  test count, the topic-bank lint, the launcher adapter tests). The shards run with the Natural Earth map data
  (the `map data` job fetches and caches it, pinned in `.github/geodata.sha256`); no test file may skip more than its
  baseline in `.github/ci_shard_timings.json`, and the baselines only ratchet down (QF-75).
- CI `lint` job: ruff fails on a new finding only (`scripts/lint_ratchet.py`, `.github/ruff_baseline.json`, which
  equals the tree and only shrinks; findings, baselines and the legacy list are compared with the merge base with
  the landing branch, `LANDING_BRANCH` in the workflow); pyright basic on modules not in `.github/pyright_legacy.txt` (QF-27). `.pre-commit-config.yaml` runs
  the same ratchet locally.
- CI `windows` job (windows-latest): the msvcrt and ctypes (DXGI, secret-file DACL) paths and the backup and lock suites, the launcher
  adapter tests, and the Pester suites in `deployment/windows/tests` and `deployment/windows/runtime/tests/unit`.
- Each quality-fix row's metric: `python docs/reviews/quality-fixes-2026-11/<ID>/measure.py <repo root>`; the ledger is
  `docs/reviews/quality-fixes-2026-11/STATUS.md`.

## Architecture index

`main.py` is the pipeline coordinator and CLI (`PipelineCoordinator`, `health`, `test`, `daemon`). Every module in
`src/`, with the first sentence of its own docstring (`tests/test_qf91_docs.py` fails when one is missing here):

| Module | What it does |
| --- | --- |
| `src/accounts.py` | Are the publishing accounts actually usable? A key being present is not enough: the Upload-Post profile can have no Instagram connected, and a Meta token... |
| `src/ai_label.py` | Whether a post carries the platforms' AI label, derived from the media it actually publishes (QF-65a). |
| `src/anniversaries.py` | Verified anniversary dates per topic (two independent sources by provenance), flagged ahead for a Reel slot or an on-this-day text post. |
| `src/archive_film.py` | Real archive film for a topic, found where its rights are stated, held for the operator's approval (operator, 2026-10-28: Archive.org as a footage source; real film over AI motion). |
| `src/art_direction.py` | Art direction for the graphics (quality step 2, operator 2026-10-24): one look per topic, derived rather than hand-picked, and one grammar for every graphic... |
| `src/asset_names.py` | Assets named as the operator knows them on every operator screen: a topic photo by its /photos sheet name, a file the run made by its plain name, never a file name or a host path (r5). |
| `src/asked_pictures.py` | What a topic asks to see (the two tones, the bright weapons): searched first, and waited for. |
| `src/asset_pipeline.py` | Gets a topic's photo pool ready without waiting for a person: fill it from the licensed sources if it is short, then have the vision review approve it on... |
| `src/atomic_files.py` | Atomic replacement of small application metadata files. |
| `src/audience.py` | How the published videos actually did, measured where the platforms measure it. |
| `src/audience_chart.py` | The audience chart sent to Telegram: views 7 days after posting for the last six Reels, one row per Reel (newest on top), one marker per platform... |
| `src/audio_engine.py` | Narration and ambient bed. |
| `src/audio_provenance.py` | Record audio generation and source evidence without inferring licenses from filenames. |
| `src/audio_qa.py` | Objective sound checks on a delivered master, for the release gate (QF-11). |
| `src/autopilot.py` | Work by itself (rc98): what the daemon starts without a tap, within which limits, and what stops it. |
| `src/backup.py` | Stage deliverables locally or queue an encrypted API recovery snapshot. |
| `src/backup_checkpoints.py` | Hourly SQLite recovery points, local spool retention and the worker's redacted status receipt. |
| `src/backup_crypto.py` | Streaming authenticated backup encryption |
| `src/backup_health.py` | Recovery freshness as the pipeline sees it: the backup worker's redacted status receipt, never its spool or keys. |
| `src/backup_runtime.py` | Durable backup jobs: staging is local, cloud completion requires read-back proof. |
| `src/booked_version.py` | Hold a Reel and its companions while the operator reviews a replacement. |
| `src/booking_transfer.py` | Transfer existing appointments and content records together after a new approval. |
| `src/bot_identity.py` | The numeric Telegram bot each environment runs as; the manual bot and daemon entry points refuse another. |
| `src/backup_snapshot.py` | Portable, encrypted application snapshots and isolated, authenticated restores. |
| `src/bait_check.py` | Engagement bait and clickbait in the copy we post: one detector for every text, safe removal, the rest to the copy edit (release, 2026-12-05). |
| `src/band_edge.py` | The one band / plate edge (design-freeze cycle 0 round 7, panel F8 and F17). |
| `src/beat_images.py` | Per-beat image sourcing, so the picture matches what the narrator is saying. |
| `src/brand.py` | The channel's colour tokens, in one place (visual overhaul, 2026-10-29). |
| `src/brand_system.py` | The design SYSTEM on QF-35a's role tokens (design-freeze cycle 0, 2026-11-15): the type scale, heading and accent rules, masthead, plates / scrims / halos,... |
| `src/claude_compare.py` | `/claude compare` in the development bot: the same scripts by Claude and Gemini, scored blind by two models that wrote none of them. |
| `src/claude_first.py` | Claude first: Claude writes, checks and plans under its own cap, Gemini takes over by itself; which task goes where, the money, the rests, its screen. |
| `src/cost_ledger.py` | What a Gemini call is held at before and booked at after (thinking, searches, unusable answers), and whose bill a row belongs to. |
| `src/fb_gallery.py` | A carousel's Facebook gallery on a later free day (rc99), when the carousel went to Instagram alone for its day: which are owed, their days planned together, the checks and the claim before the one upload. |
| `src/job_names.py` | Whom a background job is about: the topic, run or typed words its panel, result and buttons name. |
| `src/line_rewording.py` | One sentence said again, once in a run, toward a photo the topic has, before the run is given up for that line; the same facts, or not taken (rc100). |
| `src/lost_videos.py` | Why finished attempts did not become an approved video: six short lines on /digest and one silent message after a release (rc103). |
| `src/opening_shot.py` | Whether a photo may open a Reel: it fills the 9:16 frame at its own resolution with its subject large (rc100). |
| `src/meta_token.py` | One Meta token for everything (rc99): the Page's token derived from it and kept in memory, renewed when refused, and the daily check of what it reaches. |
| `src/number_words.py` | The numbers a text says in words ("over one hundred", "half a million"), for the number check. |
| `src/own_lettering.py` | Lettering that belongs to what a picture shows: an old map's place names, a coin's legend. |
| `src/own_quotes.py` | A sentence compared with the quotes of its fact sheet: it fits, or what it says more and how it would be right (rc102). |
| `src/own_time.py` | A post at the operator's own day and time (rc93): Instantly, the plan's next free times, or typed words; what it does to the other posts; its Undo. `approve_effect` says the same of an approval. |
| `src/operator_copy.py` | What the operator corrected with Edit text, carried into a new version that keeps the script (rc93). |
| `src/slide_words.py` | The words of a carousel's slides as fields of Edit text (rc102): their labels, reading what was typed, what does not fit its slide. |
| `src/slide_fix.py` | Correct the slides (rc102): an approved carousel that waits gets new words. Checked, drawn again and used only after the operator's own tap; the carousel is held until then, its Reel untouched. |
| `src/slide_evidence.py` | A corrected slide says what was checked (rc102): which checked sentences sign their own figures, what the figure gate would still take off, and the drawn words against the saved ones. |
| `src/cadence.py` | One or two Reels a day (rc92): two start by themselves while enough topics are ready, and the weeks of each are compared. |
| `src/callouts.py` | Labelled photos: a real photo of the site with animated callouts naming the features the narration talks about ("ventilation shaft", "rolling stone door"). |
| `src/camera_motion.py` | The shared camera (QF-22): one fractional sampler and the time curves every push, pull and drift uses. |
| `src/caption_band.py` | Whether a graphic's own text, mark or panel enters the band between the graphics' floor and the captions: from the boxes its record keeps and the words read on the rendered frames, never the picture's brightness (rc89). |
| `src/caption_construct.py` | Freeze cycle 8, stream captype (panel 9 class 3; brief STREAMS_CYCLE8 "Stream captype" item 1): the 9:16 caption breaker builds PHRASES FIRST, so a row fault is never formed (operator decision 2026-12-01: redesign by construction). |
| `src/card_composition.py` | Bind reviewed design cards to their source fields and actual scene intervals. |
| `src/card_fields.py` | Card fields on a fact sheet (operator decision, 2026-11-03): the design cards (src/design_cards.py) draw only these, never free text, a headline or words... |
| `src/card_ledger.py` | Every operator-facing card a run sends is kept with the run (cards.jsonl in its folder), and when the run ends each card is checked against the run's own... |
| `src/carousel_lazy.py` | Carousels drawn only when they are previewed or take a carousel slot (QF-81). |
| `src/checkpoints.py` | Atomic stage records: reuse requires matching inputs and intact outputs. |
| `src/check_call.py` | How the source check asks a model: one that did not write what it checks, inside a limit of money and time, never hanging (rc102). |
| `src/claim_words.py` | What a wording says more than its quotes, read by code: numbers, names, superlatives, proofs, causes, lost doubt (rc102). |
| `src/clips.py` | Cuts one hand-picked film clip for a topic: a stated part and window of a file on disk, silent, checked, with its whole rights record for the film sheet. |
| `src/colour_balance.py` | A gentle, automatic colour and brightness balance when a photo is prepared for the video (operator, 2026-10-29). |
| `src/colour_vision.py` | Colour-vision-deficiency (CVD) legibility of the published graphics (QF-88). |
| `src/commons.py` | Wikimedia Commons search and download with licence, relevance and resolution filters. |
| `src/commons_pause.py` | Shares a pause for Commons picture requests across workers and keeps the manual switch separate from server holds. |
| `src/content_ledger.py` | What has been posted or booked (caption, facts, photos) across runs and platforms, so a repeat is refused before it posts; fails open on its own errors. |
| `src/config.py` | Centralized configuration for the Autonomous Meta Content Creation Pipeline. |
| `src/control.py` | Operations over Telegram: slash commands, the daily heartbeat, and the dead-man's-switch ping. |
| `src/cover_design.py` | Photograph-first art direction for the existing Reel cover variants. |
| `src/cover_fit.py` | The cover copy's fit, checked before render with the renderers' own rule (design-freeze cycle 0 round 8, lander ruling on the floors): a YouTube or Reel... |
| `src/cover_selector.py` | Which cover style a Reel goes out in: the fixed style while cover selection is frozen (QF-82, 2026-11-11). |
| `src/credits.py` | Licence and review tracking for fetched scene images. |
| `src/credits_page.py` | The public credits page of each episode, which lets its captions carry one short credit line (rc91): made from the run's ledger, published to a shared site, read back over HTTPS. |
| `src/github_branch.py` | This channel's section of that site's branch, read and written through GitHub's API with one token (rc92): one commit a publishing, never forced, no git. |
| `src/db.py` | SQLite persistence layer (WAL mode) and the single source of truth for topics, runs, approvals and publications. |
| `src/daily_message.py` | The day in one message (rc98): what was made, what waits for you, what is stuck and what the bot does about it; from the records alone. |
| `src/day_worker.py` | The waiting topics brought on by day (rc98): one step every ten minutes, a look at pictures, a search or a fact sheet, within a day's limits. |
| `src/delivery_profiles.py` | Formal delivery profiles replacing scattered ad-hoc assumptions across platforms. |
| `src/design_cards.py` | Four new design types (build spec 2026-11-03, "design-cards-1"): the hook frame (frame 0 of a Reel, which doubles as its cover), the chapter card, the... |
| `src/number_card.py` | The Reel's number (rc92): one figure as the voice says it, its hedge above and what it counts below, stacked on one left edge; every doubt is said once. |
| `src/review_state.py` | Where each waiting review stands (rc99): ready, one step of yours first, or only a new version: one answer for the pinned card, Reviews, Home and the count. |
| `src/second_check.py` | The second fact check of what Claude wrote, when only Claude could give it: asked again by itself, nothing posts before. |
| `src/short_cover.py` | A YouTube Short's cover, set by itself a few minutes after the Short is out (rc99), with a few spaced tries and one notice if YouTube never takes it. |
| `src/span_card.py` | The Reel's span of time (rc92): two dates said together with one bar between them, and in gold how long that is, reckoned from the two signed dates. |
| `src/documentary_length.py` | How long a 16:9 documentary may be, from what the topic can supply: the least of DOC_MAX_MINUTES, its deep sheet's facts and its pictures, never padded; under DOC_FLOOR_MINUTES Reel-only, under DOC_TARGET_MINUTES it says what would reach it. |
| `src/edit_refusal.py` | An Edit text the fact check refused, kept with its run and said whole (rc87). |
| `src/encoded_audio.py` | Measure the delivered AAC, including codec overshoot, before certifying a master. |
| `src/encoding.py` | Shared encoder detection with a tested CPU fallback. |
| `src/end_card.py` | The 9:16 Reel ends on the loop bridge (loop_bridge, below) |
| `src/engagement_learning.py` | Which share-and-follow ask and which audience question a Reel is written with, learned from what its viewers did (2026-11-01). |
| `src/env_sync.py` | Keeps an environment's .env up to date with .env.example, without showing a secret (operator, 2026-10-27). |
| `src/feed_switch.py` | Facebook text posts and photo cards switched on and off in the bot (📘 Facebook posts, from The week): and how many text posts a week (Two a week, Every day): the stored choice wins over `FB_TEXT_POSTS`, `FB_PHOTO_CARDS` and `FB_TEXT_POST_DAYS`, the starting values; the one reader of all of them |
| `src/fb_text_post.py` | Facebook text posts, one every day (QF-151, rc100): five formats, the facts each needs, the writer and its rules, the checks, the review card, booking and posting via upload_text; the lane machinery the photo card shares. |
| `src/fb_text_supply.py` | Which published episode, or which date in history, gives a day's post its facts: topics in turn, nothing told twice, sensitive ones a clear day apart. |
| `src/fb_text_week.py` | 📝 Facebook week: the next days' text posts and photo cards on one screen, each word for word; Approve all (one confirmation bound to the exact posts), Edit, Skip, Swap. |
| `src/fb_post_report.py` | What the text posts and photo cards bring: their own numbers 1, 3, 7 and 28 days on, the formats compared after four weeks, and the Reels before and since. |
| `src/fb_caption_check.py` | After each Reel, its text read back from Facebook once: a quiet line when the credit line is missing or cut there (rc103). |
| `src/feed_budget.py` | What the daily Facebook posts may ask of the models: the weekly limit, the back-off after an outage, the written draft kept for the missing check. |
| `src/feed_facts.py` | Corrected facts and second sources for the daily Facebook posts (data/feed_facts.json), laid over an episode's sheet in memory. |
| `src/feed_faults.py` | What the daily Facebook posts could not read (a sheet, a record, a date): left out, said once. |
| `src/feed_reader.py` | The second reader of a Facebook post: scores it on five things and confirms that its lines without a fact state none. |
| `src/history_dates.py` | "Today in history": the calendar of fact-checked dates (data/history_dates.json), its rules and its loader. |
| `src/fb_photo_card.py` | Facebook photo fact card (QF-151 P1, Sat/Sun at the Reel's other time): a reviewed real photo of the fact's subject, one signed fact line and the photo's credit drawn by the carousel's immersive slide, checked caption, contrast and AI label, publish via upload_photos. |
| `src/fact_checker.py` | Search-grounded claim verification. |
| `src/fact_descriptions.py` | QF-61b: a number-free description per counted fact, so an illustration is not lost to the number-sentence rule. |
| `src/fact_evidence.py` | Bind a successful factual review to the exact public copy and research file. |
| `src/fact_quantities.py` | Structured counts and measures on a checked fact (QF-61, operator decision 2026-11-12, answer A: structured counts only). |
| `src/fact_scope.py` | Check public copy for known factual errors and preserve the regions and period covered by annual production estimates. |
| `src/fact_sheet.py` | Verify first, then write. |
| `src/fewer_shots.py` | The last rung before a Reel's plan is refused (rc98): a line no photo can show gives its words to the photos beside it, one shot fewer, within the hold limit. |
| `src/figure_gate.py` | The drawn-figure release gate (design-freeze cycle 0 round 8, lane TRUTH) |
| `src/figures.py` | The one figure rule (design-freeze cycle 0 round 8, lane TRUTH) |
| `src/foley_engine.py` | Pillar I: Beat-Accurate Diegetic Foley Engine. |
| `src/font_assets.py` | Caption faces derived locally from the bundled, licensed sources (QF-87). |
| `src/font_engine.py` | OpenType inspection and one shaped glyph run for measured, tracked and featured text (QF-21). |
| `src/font_evidence.py` | Read licensing metadata from bundled TrueType files and verify local notices. |
| `src/footage.py` | Real footage as supporting cuts, from clips an operator supplies (Telegram: send the video file with the caption "/footage <topic>"). |
| `src/foreground.py` | Checks that a shot can exclude a visitor, shadow or vehicle while retaining the subject and its original credit. |
| `src/free_evidence.py` | Evidence for fact sheets at no cost: the topic's Wikipedia article (free MediaWiki API, plain-text extract) plus a few of the external pages that article... |
| `src/free_llm.py` | Zero-cost text model for script research, writing and fact checks: Gemini on the free tier. |
| `src/gemini.py` | Minimal client for Google's Gemini Interactions API (v1beta/interactions), used as the free, independent fallback for the second fact check. |
| `src/geo.py` | Where a topic is, for the locator-map graphic. |
| `src/graph_watch.py` | The Graph token's expiry and the Graph API version's sunset, watched (QF-34) |
| `src/provider_watch.py` | Upload-Post pre-flight probe, weekly Gemini model-id check, narrator provider change (QF-77) |
| `src/graphic_log.py` | Records which graphics appeared or were omitted in the final cut and totals them for the weekly digest. |
| `src/graphic_match.py` | Which narration a graphic belongs to. |
| `src/graphic_repair.py` | A repair pass never re-renders a span it could not change: each flagged span checked against the next plan, the loop stopped and the review card told (D-16). |
| `src/graphic_timing.py` | A graphic's words read on its beat: each graphic's text timing recorded beside its clip, and whether the beat reads it (FX-MOTION F01); a route alone is still drawn faster on a short beat. |
| `src/best_pass.py` | The best pass of a Reel goes on, with all its files and records; an error in a repair never costs it. |
| `src/beat_cues.py` | rc92: what a graphic shows on its beat and when: only figures and dates the beat says, each 0.1 s before its word, in within 0.3 s; a beat that says them too late, or is too short to read them, keeps its photograph. `graphics.draw_for_beats` draws each at its beat's exact length. |
| `src/calm_place.py` | rc92: the calmest of up to three places for a graphic's words. |
| `src/map_card.py` | rc92: the Reel's map: the place's name, one line, the lit country and the pin, on `graphics.relief_base`. The documentary and the carousel slide keep `graphics.render_locator`. |
| `src/graphics.py` | Original animated graphics made by the channel itself: a locator map, a timeline and a scale comparison. |
| `src/groq.py` | Second free model for LIGHT, TEXT-ONLY tasks (sound plan, issue sorting, rule drafting, callouts, image search terms) when the free Gemini quota is... |
| `src/heading.py` | The one heading-break engine (design-freeze cycle 0 round 7, preview panel F1, F5, F10, F18, F21). |
| `src/hero_photo.py` | Which photograph a run's cover and graphics are built on (2026-11-01). |
| `src/hero_window.py` | The hero-window rule (design-freeze cycle 0 round 7, panel F9): no delivered crop of a photograph contains a panel seam or a printed banner row. |
| `src/hold_advice.py` | What a hold reason tells the operator to do, phrased from the actions the surface it is read on offers (UI-01h). |
| `src/home_page.py` | 🏛️ Home: the one number, today, the next post, the queue in two lines, the next useful button |
| `src/host_state.py` | This host's own copies of tracked files the runtime changes, under `data/host/`: read first, written instead of the shipped file (QF-111). |
| `src/hook_learning.py` | Which kind of opening a Reel's narration is written with, learned from how its first three seconds did (2026-11-01). |
| `src/idea_pool.py` | Proves topic ideas before they are offered (pictures, facts, repeats) and adds the proven ones in one go (rc93). |
| `src/ideas.py` | The Ideas pages: add every idea that passed in one tap, the list, Keep the queue full, and one by one (rc93). |
| `src/illustration_elements.py` | What a checked fact's prose may and may not give an illustration (QF-61, operator decision 2026-11-12: structured counts only). |
| `src/image_gen.py` | The illustration tier: a labelled, topic-specific illustration for a narrated line no authoritative photo shows (2026-11-02, panel of archival producer,...) |
| `src/image_presentation.py` | Explicit essential-photo exceptions, bound to bytes and inherited by derivatives. |
| `src/image_quarantine.py` | Pre-render quarantine for generated illustrations (the illustration tier, src/image_gen.py). |
| `src/image_review.py` | Merit-based review of a topic's photo pool, so an unavailable operator never blocks production. |
| `src/fitting.py` | rc104: whether a picture of a set counts toward a video (no extremist symbol, nudity, gore or cartoon, clear at a glance) and whether one can open it. |
| `src/image_rights.py` | Recorded image-rights bases |
| `src/image_upload.py` | Durable, per-operator image upload prompts. |
| `src/improve.py` | Continuous audit and improvement. |
| `src/label_frames.py` | Whether a master shows AI-GENERATED or RECONSTRUCTION on every frame of a picture that needs it, read from the frames themselves. |
| `src/layout_repost.py` | The clean chat's layout over time (UI-01f, design docs/design/telegram-clean-chat-2026-11-11.md §5.2, §5.3, §5.5, §6.3 path B, §7.2, §7.3, §7.5, §13) |
| `src/learning.py` | One explore-then-learn rule for every choice the audience's numbers decide (cover styles, hook forms). |
| `src/line_policy.py` | The ONE line-breaking policy of every drawn text surface (design freeze cycle 5, TEXT stream). |
| `src/lineage.py` | Source identity for transformed assets |
| `src/llm.py` | Thin wrapper around the Anthropic SDK. |
| `src/local_time.py` | Times shown to the operator, in DEFAULT_TIMEZONE. |
| `src/main_subjects.py` | rc95: what a topic is about (its main persons, things, places and events), decided once from its own record and kept with its photo set; the photo review (`src/image_review.py`) rates against it. |
| `src/maintenance.py` | Dependency maintenance: finds outdated and vulnerable pinned packages, and applies approved updates safely. |
| `src/map_geometry.py` | GEOS geometry and PROJ projections for map ground, clipping and placement. |
| `src/map_layers.py` | Hash-bound Natural Earth water and neutral ground for the map renderer. |
| `src/masthead.py` | The masthead, one treatment for every surface that carries it (design-freeze cycle 0, src/brand_system.py): the gold diamond with its INK edge, then the... |
| `src/media_budget.py` | Spend guard for pay-per-use media APIs (AI motion clips, AI illustrations) |
| `src/message_table.py` | Every message the bot starts by itself, how loud it is and on which page it stands (rc92). |
| `src/models.py` | Typed contracts shared by the script engine, fact checker, and renderers. |
| `src/motion.py` | AI motion for a still that opens the video (plan item 7): a few seconds of subtle, realistic movement generated from a REAL verified photo. |
| `src/moving_text.py` | Text and sprites that move, at a fraction of a pixel: a moving word is its resting pixels under one transform, so it glides, stays crisp and runs into its rest without a step (rc90). |
| `src/multi_format.py` | Companion assets derived from the Reel's script package: a 7-slide 4:5 carousel, posted on its own schedule, and companion_posting.json. |
| `src/museum_sources.py` | The Metropolitan Museum of Art, the one picture source asked beside Wikimedia Commons, and the licence re-check of the Openverse photos a set already holds. |
| `src/music.py` | Background music for each Reel, best source first: ElevenLabs Music on a paid plan, then an approved CC0 / CC BY library track, else the synthesized drone; rotation counts published uses only. |
| `src/narrative_hedges.py` | The hedge rule's lexical parts (QF-16): one quantity matcher, the uncertainty markers, the automatic hedge's scope. |
| `src/narrative_payoff.py` | Offline noun continuity between the opening and the stated payoff (QF-15). |
| `src/narrator_manifest.py` | The narrator's identity, read from the versioned voice manifest (QF-78). |
| `src/notice_conditions.py` | The notifications panel's condition items (UI-01, design §6.1.2): derived from the state on every sync, not written by a sender. |
| `src/notifications.py` | The pinned notifications panel's items (UI-01, design docs/design/telegram-clean-chat-2026-11-11.md §6.1, §8, §9). |
| `src/onedrive_backup.py` | Personal OneDrive transport: delegated MSAL auth, resumable uploads, read-back verification. |
| `src/onnx_session.py` | DirectML adapter selection for the ONNX image models. |
| `src/openai_llm.py` | OpenAI, the last model tier (rc-openai): takes a structured call the Gemini and Claude tiers could not, within its own monthly cap (off by default). |
| `src/operator_jobs.py` | Cooperative operator jobs. |
| `src/operator_photos.py` | Places an operator’s chosen photo on the spoken line, checks the source through the final cut and requires video review. |
| `src/ops.py` | Operations & maintenance suite for the Autonomous Meta Content Pipeline. |
| `src/parallax.py` | Camera moves for still images: a subpixel pan-and-zoom (Ken Burns), rigid, so stone and architecture never bend. |
| `src/photo_fitness.py` | Is a photograph fit for the window it is put in? One measure, used by every picker and cropper (design-freeze cycle 5, PHOTO stream). |
| `src/photo_focus.py` | What counts in a photograph (heads, faces, named parts) and the 9:16 window that keeps it whole. |
| `src/photo_views.py` | rc104: which view each photo shows (the whole, inside, a plan, a part): by the likeness its review found, by your word on the picture page, and by a model's look that is off until it was measured. |
| `src/photo_grade.py` | The photo grade for photo layers drawn inside graphics (QF-86). |
| `src/photo_hygiene.py` | Deterministic photo hygiene: caption strips printed along a photograph's edge. |
| `src/photo_orientation.py` | Photos stored turned over are put upright before a run uses them. |
| `src/photo_pool.py` | Deterministic photo diversity checks, independent of the model's verdicts. |
| `src/photo_quality.py` | Byte-bound technical measurements |
| `src/photo_queries.py` | Structured shot searches anchored to an explicitly selected Wikidata item. |
| `src/photo_subject.py` | Where is a photograph's subject? A derived subject box, kept as data beside the photograph (design-freeze cycle 6, SUBJECT stream). |
| `src/photo_directions.py` | Keep the chosen picture bytes with the operator’s exact sentence during upload and regeneration. |
| `src/photo_views.py` | Finds distinct, approved general views of the subject that meet the rights and image checks. |
| `src/picture_card.py` | A topic's pictures in the navigator: on and off by tapping, questions one at a time (rc93). |
| `src/picture_coverage.py` | Every narrated line has a planned, honest visual (2026-11-02). |
| `src/picture_checks.py` | Checks each planned still against all the words spoken over it and records the decision for that file. |
| `src/picture_match.py` | Checks the archive description and photo review for the precise frame shown under a sentence. |
| `src/picture_qa.py` | Objective picture checks on a delivered master, for the release gate (QF-10). |
| `src/picture_sentence.py` | Finds the complete spoken sentences under each picture using the recorded word offsets. |
| `src/picture_sources.py` | Verifies that a picture named in a script still has usable pixels and current rights, including reserve and search results. |
| `src/picture_supply.py` | Checks that the script has enough usable pictures before a voice is recorded. |
| `src/picture_set.py` | A topic's pictures and the state of each: used, off, a question, not usable (rc93). |
| `src/platform_copy.py` | Each platform's own caption for one post, derived from the reviewed one; identical texts across platforms are not sent (release, 2026-12-05). |
| `src/plate_form.py` | The ground text stands on over a photograph: the shipped bands ("base") or the block family ("block"). |
| `src/policy_watch.py` | Weekly watch for Meta policy changes that affect this channel. |
| `src/post_schedule.py` | When each kind of post goes out (POST_TIMEZONE, US Eastern by default). |
| `src/posting_page.py` | 🗓 Posting: what needs you, what goes out next, what follows, what went out; display only |
| `src/posting_view.py` | The Posting screens (the review of 2026-10-25): every booked or posted episode as a numbered list, each post on its own line |
| `src/prevoice_lines.py` | Each narration sentence against the photos the video can show, before the paid voice (audit 2026-10-28). |
| `src/note_check.py` | Carry a wording request through script edits and check the final copy before recording. |
| `src/render_note.py` | Bind the note from a named render to its worker and keep it with the same run on resume. |
| `src/process_state.py` | Read-only worker identity checks |
| `src/progress_page.py` | ⏳ The progress card and /progress: step, time left, five lines, your words |
| `src/prompt_fence.py` | Quoted material (web evidence, research notes, archive captions) reaches a model as data, never as instructions. |
| `src/provider_status.py` | Which paid providers are shut right now (an account usage limit, a monthly cap), from the error that said so, kept in data/provider_status.json so the... |
| `src/publication_lock.py` | OS-owned publication locks: process exit releases ownership, never a timer. |
| `src/publishable.py` | What one Approve publishes, as the exact strings each platform receives (QF-43). |
| `src/publisher.py` | Reel publishing with safe failover. |
| `src/reel_history.py` | Checks the original Facebook and Instagram Reel upload for a late receipt. It never resends the Reel or changes the publishing decision. |
| `src/queue_page.py` | 📋 Queue, a topic's page, Set aside; what the waiting topics wait for and what the next night does |
| `src/raster.py` | One antialiased path for drawn geometry (QF-26): land and borders, scale silhouettes, strata, bars and rules. |
| `src/reconstruction.py` | A reconstruction exception requires a structured pre-voice verdict for the sentence the beat is spoken in, placed on the beat by word position. |
| `src/record_signing.py` | Signed fact-check records (operator decision A, 2026-11-03). |
| `src/reference_facts.py` | Source-backed scale references shared by rendering and factual review. |
| `src/standstill.py` | Whether the channel is about to stand still, whatever the reason (rc98): one ring a day while no Reel is booked and none is coming. |
| `src/stock.py` | A stock of finished videos (rc98): how many are ahead, whether another run is wanted, and which reviews are kept open. |
| `src/variety.py` | rc104: what each topic is about (eight categories) and an order of the queue that mixes them. |
| `src/recovery.py` | What becomes of a topic whose run failed (rc98): one retry rule for each cause, so nobody has to put it back. |
| `src/refusal.py` | The one refusal type (design-freeze cycle 0 round 8, operator ruling 6): every renderer that cannot draw a surface as designed, without cutting checked... |
| `src/rehearsal.py` | rc98: every post is rehearsed with its slot's own code before its review and each night of the week before; nothing is sent or changed. |
| `src/release.py` | Measured, evidence-backed release checks shared by production and publishing. |
| `src/release_info.py` | Which release this checkout is running, for the dashboard ("PRODUCTION (v1.0.0-rc11)"). |
| `src/resume_points.py` | When a failed run is worth making again in place, and what that keeps (operator, 2026-10-25: "establish when it is worth it to be able to re-render and not ...) |
| `src/retention.py` | What may be freed from disk, and the supported clean-up command (QF-110, with QF-100's prepared-image caches). |
| `src/review_card.py` | What a review says: the blocks of its card, its verdict and what fixes it (rc93). |
| `src/review_evidence.py` | Validates the release gate and posting copy for Telegram review cards and decisions. |
| `src/review_order.py` | Which review is number 1, and which closes first (rc93). |
| `src/review_panel.py` | The open review in the navigator: its card, its video with the decisions, their taps and states (rc93, docs/reviews/rc93-review-2026-12). |
| `src/run_cost.py` | Per-run context propagation, stage cost accounting and monthly ledger reconciliation. |
| `src/safe_zones.py` | Where each platform draws its own interface over our pictures, and the box our text and figures must stay inside for every deliverable (operator,...) |
| `src/scene_planner.py` | Matches pictures to what is being said. |
| `src/script_edits.py` | Edits the narration by position and makes the repairs code does alone: closing the last sentence, dropping a spare one, and what an edit must keep (the rejected claims gone, the hedges and the headline's promise there). |
| `src/script_engine.py` | Produces the complete script package for one Reel: the 5-beat narration, all on-screen copy and Meta metadata, and the Stage 2.5 guardrail, from the configured writer or a curated script (no template fallback). |
| `src/script_library.py` | Research and scripts already paid for, reused instead of being bought again. |
| `src/sentence_ends.py` | Recognizes initials, titles, abbreviations and dates so captions keep names and figures together across line and timing breaks. |
| `src/short_upload.py` | The YouTube Short, private first (rc90, SHORTS_PRIVATE_FIRST): uploaded early as private, made public once its Reel has posted. |
| `src/service_runtime.py` | Application-owned v1 interface for an external OS task/service supervisor. |
| `src/sfx_palette.py` | The licensed sound-effect palette: one table read by the sound plan (what the model may choose), the ambient bed (word cues, gains, the synthesized stand-in...) |
| `src/short_caption.py` | A post's caption at the length the platforms recommend, with one credit line (rc91): whole sentences of the reviewed caption only. |
| `src/shot_archetypes.py` | Documentary Shot Decomposition Engine. |
| `src/slowdown.py` | Why a run is slower than usual right now, in plain words, for its progress card: the free model retrying, the billed key standing in, Telegram's flood control. |
| `src/sound_plan.py` | Sound that follows the story. |
| `src/source_eval.py` | `/sources check <name>` in the development bot: the comparison measured on a list; `scripts/eval_sources.py` says its price without a key (rc102). |
| `src/source_policy.py` | Sources no asset may come from, whatever licence a record states (QF-126) |
| `src/source_warn.py` | Before a review opens, the episode's sentences against their sources: a warning on the card, nothing changed; switched in the bot, off at first (rc102). |
| `src/stage_timer.py` | Per-stage wall-clock timings for a run, logged and kept in <run_dir>/timings.json. |
| `src/status_page.py` | 📊 Status: what is wrong first, a line for each part; the doors to the records |
| `src/stem_composer.py` | Pillar II: Adaptive 4-Stem Dynamic Scoring. |
| `src/still_camera.py` | The composer's camera on a still photograph or an AI hook clip (QF-22), through the shared camera_motion sampler. |
| `src/still_layout.py` | The measured layout of each still (Reel cover, carousel slide), checked after it is drawn (still-layout audit, 2026-10-28: production...) |
| `src/still_vision.py` | A look at each rendered carousel slide before it reaches the review card (quality step 5, 2026-10-25). |
| `src/storage.py` | 💽 Storage: free space, its pace from this computer's own days, the one disk message |
| `src/story_retired.py` | Story images are retired (2026-12-24): what an episode an earlier release made still needs (its signatures, its open bookings cancelled once). |
| `src/storyboard.py` | Script-First Storyboard Generator & Beat Synchronizer. |
| `src/subject_region.py` | One subject region per photograph and the one placement rule every overlay on it follows (design-freeze cycle 8, LAYOUT stream). |
| `src/substrate_compositor.py` | Physical Substrate Compositor for Era-Conditioned Historical Illustrations. |
| `src/telegram_bot.py` | Human-in-the-loop approval. |
| `src/telegram_commands.py` | Public operator commands (the "/" menu and Help), grouped by what the operator is doing. |
| `src/telegram_images.py` | Topic-specific image ingestion |
| `src/telegram_layout.py` | The clean chat's layout (UI-01, design docs/design/telegram-clean-chat-2026-11-11.md §4, §5, §7, §9): the pinned notifications panel at the top, the... |
| `src/telegram_pages.py` | Persistent pages for long text panels |
| `src/telegram_presentation.py` | One presentation style for HTML panels, media captions and notifications. |
| `src/telegram_state.py` | Durable Telegram transport references and at-most-once update admission. |
| `src/telegram_ui.py` | One look for every operator screen (the 2026-10-25 overhaul). |
| `src/then_now.py` | "Then and now": an old photograph of the site (1960 or earlier) and a recent one (2000 or later), revealed with a wipe, each labelled with the year its own... |
| `src/timeline_dense.py` | Five-event timelines retain dates and words inside the existing safe box. |
| `src/today.py` | Today's video, or why there is none, and whether everything is in order (rc92): one answer for Home, Status and the pinned card. |
| `src/token_mask.py` | What is kept of a Meta refusal: its numbers alone, and anything of the form of a Meta token masked whole before it is cut, logged, shown or stored. |
| `src/topic_engine.py` | Topic rotation and status tracking, backed by the SQLite database (src/db.py). |
| `src/topic_intake.py` | The queue's gate (rc92): a topic is made once it has 9 usable, approved pictures and 6 proven facts; what every other one waits for, and the nightly search for its pictures. |
| `src/topic_names.py` | A topic's name in little room (rc99): the part of its title that holds its proper name and that no other topic shares. |
| `src/topic_policy.py` | The topic bank's editorial policy (QF-73): sourced intake, hook and fact readiness, region balance, holds, and spacing between editorially sensitive topics. |
| `src/topic_proposer.py` | Keeps the topic queue full. |
| `src/topic_store.py` | Serialize topic-bank mutations and recover interrupted metadata commits. |
| `src/topic_updates.py` | Checked records for topics that still wait in the queue, sent to the bot as a file: every record checked, the change shown, nothing changed before the button (rc103). |
| `src/topic_subject.py` | What a topic is about, as words, and whether research and scripts stay on it: the sheet-relevance gate and the review card's off-subject warning. |
| `src/trace_check.py` | The first fact check when a topic has a verified fact sheet (src/fact_sheet.py): every claim in everything that gets published must trace to a fact on the... |
| `src/trusted_image.py` | Decoding our own large rasters (the Natural Earth relief, a 4x upscale) past Pillow's decompression-bomb limit without touching ``Image.MAX_IMAGE_PIXELS``. |
| `src/typography.py` | Shared font loading and text fitting for every still-image renderer. |
| `src/unesco.py` | Automated ingestion and querying of the official UNESCO World Heritage Open Dataset. |
| `src/unit_trace.py` | A figure the copy gives in another unit than its fact (feet for metres): decided in code whether it is a faithful conversion, for the fact check and the number check. |
| `src/upscale.py` | Source-image quality gate and local AI super-resolution engine. |
| `src/url_guard.py` | Server-side request forgery guard for URLs that come from untrusted data (QF-44): the pages a Wikipedia article cites (src/free_evidence.page_text) and the... |
| `src/video_composer.py` | FFmpeg assembly embodying the locked production standards: running-speech captions on an INK plate, Ken Burns motion through lossless intermediates, voice cleanup, ducking and two-pass -14 LUFS mastering. |
| `src/video_qa.py` | Automated look at the finished video before it reaches the human reviewer. |
| `src/visual_critic.py` | QF-136: the visual critic, an ADVISORY check on design render sets before a freeze panel looks at them. |
| `src/visual_engine.py` | Scene sequencing and the delivered cover engine. |
| `src/version_review.py` | Return the previous cut to review when its requested replacement fails before delivery. |
| `src/voice_licence.py` | The recorded commercial-licence status of each voice provider and tier (QF-127). |
| `src/voice_prosody.py` | Pillar III: Neural TTS Prosody & Directed Narrative Pacing Engine. |
| `src/window_repeats.py` | Compares the visible portions of photos in sampled video frames and flags repeated views for repair. |
| `src/worker_deadline.py` | The run deadline (QF-74). |
| `src/writer_visuals.py` | Builds a list of available images, maps and film clips for the script writer. |
| `src/youtube_analytics.py` | YouTube's own audience-retention curve for a posted Short (2026-11-01). |
| `src/youtube_thumbnail.py` | The 16:9 YouTube thumbnail (2026-11-01 design review: 4.5/10 before). |

Other trees: `scripts/` (tools and checks, each classed in `scripts/README.md`), `deployment/windows/` (the release
deployer, launcher and promotion procedure), `data/` (topic bank, fact sheets, music and voice records, the offline
NLP model), `fonts/` (bundled fonts and their licences), `tests/` (the suite), `docs/` (records and reviews).
