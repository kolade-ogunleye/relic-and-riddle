# Privacy data map

What personal data Relic & Riddle keeps, why, for how long, who processes it and how it is deleted. The
four tables below cover every store that can hold personal data: the Telegram activity log (`audit_log`),
the audience tables (`audience_*`), the face-privacy cache (`cache/privacy`) and the topic photo library
(`assets/**`). Keep the retention column in step with `PipelineDatabase.RETENTION_DAYS` in `src/db.py`.

## Faces in photos

Photos from Wikimedia Commons and museum collections can show living visitors. Before any render, every
photo that is not artwork (`privacy.is_artwork`) goes through `src/privacy.py`:

- **Default, `FACE_VERIFY_CLOUD=false`:** everything runs on this machine. YuNet (OpenCV) proposes faces,
  face geometry trims each box to a head, and a box is blurred when YuNet's score is at least 0.55, the face
  is at least 0.3 % of the photo's shorter side (smaller, it is at most 9 px across in any frame: not
  identifiable), a box over a tenth of the shorter side scores at least 0.70, and it is not a printed letter
  on a light page. Skin tone is not used, and a monochrome photo is judged like a colour one, so archival
  photos are still blurred. The cascade detector stands in only when YuNet cannot run. The check cannot tell
  a carved, painted or stained-glass face from a living one: those are blurred too unless the photo's source
  record marks it as artwork. The face check itself sends no photo or face crop off the machine unless one of the
  next two settings is on. That holds for the face check only: other checks send photos to AI models on every
  run, on Google's unpaid tier first (see "What leaves the machine besides the face check").
- **`FACE_VERIFY_CLOUD_AMBIGUOUS=true` (with `FACE_VERIFY_CLOUD=false`; off by default):** in an art-like
  photo (its source record names a relief, carving, statue, stained glass, gilding and the like:
  `privacy.looks_like_art`), each face the local check keeps is one it cannot tell from a carved or painted
  face. Only those face crops (the padded face box, never the whole photo) are sent to Google Gemini with
  `GEMINI_API_KEY`, and only Gemini is asked (no Claude fallback). The face check never reads
  `GEMINI_FREE_API_KEY`, but the code cannot tell which tier a key is on: turn this on only once the operator has
  confirmed that the project of `GEMINI_API_KEY` has billing on (Google's paid tier). When the setting is off, the
  key is missing, or the call fails, the face is blurred and nothing is sent (fail closed). Every request that went
  out is recorded in `llm_usage` (task `privacy:ambiguous-face`, model `<GEMINI_MODEL> (face check)`, tokens and
  cost in USD), and each photo's count and cost are logged with the photo, so a run's photo set adds up to the
  run's cost.
- **`FACE_VERIFY_CLOUD=true`:** the whole photo (up to 3072 px) and each candidate face crop are also sent
  to Google Gemini with `GEMINI_API_KEY` (the face check never reads `GEMINI_FREE_API_KEY`; that the key's
  project is on the paid tier is the operator's to confirm, the code does not check it) and, if Gemini
  cannot answer, to Anthropic Claude with `ANTHROPIC_API_KEY`. Both are processors under their API terms and data
  processing addenda. Turn this on only once both are accepted for this account.

Google's terms say paid-tier prompts and responses are processed under its Data Processing Addendum for
Products Where Google is a Data Processor. Accepting that addendum (and Anthropic's, for
`FACE_VERIFY_CLOUD=true`) for this account is the operator's responsibility; whether it is in place
[UNVERIFIED: not checkable from the repository].

Every face that is kept is blurred (soft focus, its detail destroyed) before composition; the blur itself
always runs locally. `FACE_PRIVACY_ENABLED=false` turns the whole step off.

## What leaves the machine besides the face check

The face check is one model call among many. On every run, photos, rendered frames, scripts, fact sheets and the
operator's own questions go to AI models and media services. Most calls go through `src/free_llm.py`, which asks
these keys in this order ("the model chain" below):

1. `GEMINI_FREE_API_KEY`, Google's unpaid tier, first (`src/free_llm.py:487`). Heavy text tasks skip it only with
   `FREE_TIER_HEAVY=false` (`:444`); light tasks, which include every picture check, always try it. A second
   unpaid key (`GEMINI_FREE_API_KEY_SPARE`) is asked only with `GEMINI_SPARE_KEY_PERMITTED=true` (off by default).
2. Groq's free plan, for light text-only calls, only with `GROQ_LIGHT_FALLBACK=true` (off by default; never
   pictures, `src/free_llm.py:256-264`).
3. The billed `GEMINI_API_KEY`, when the unpaid key refuses or is overloaded, only while the task's monthly cap
   (`PAID_FALLBACK_LIGHT_MONTHLY_USD`, `PAID_FALLBACK_HEAVY_MONTHLY_USD`) is above zero and unspent (`:267`).
4. Anthropic Claude, only with `CLAUDE_FALLBACK=true` and `CLAUDE_MONTHLY_BUDGET_USD` above zero (off by default,
   `:697-703`), then OpenAI, only with `OPENAI_FALLBACK=true`, a key and a cap (off by default, `:666-672`), for
   the calls marked "full chain" below. Pictures in such a call go with it (`src/openai_llm.py:205-222`).

With `SCRIPT_ENGINE=claude` the calls that follow the engine go to Anthropic Claude first instead of Gemini.

Google's terms for the unpaid tier (Gemini API Additional Terms of Service, effective 23 March 2026, read
2026-12-11) say: "Google uses the content you submit to the Services and any generated responses to provide,
improve, and develop" its products; "human reviewers may read, annotate, and process your API input and output";
and "Do not submit sensitive, confidential, or personal information to the Unpaid Services." A request the unpaid
key refuses (quota) has still been sent to it. Photos in `assets/**` "may show identifiable people before
blurring" (table 1), and the pool review and the picture check send them before the blur. Whether photos may go
to the unpaid tier at all is the operator's decision; this section records what the code does today.

| What is sent | To whom, on which key | When | Code |
|---|---|---|---|
| Pool review: every photo of a topic's pool, whole, at 768 px, as fetched (before any blur), with its archive caption (which can name the photographer) | The model chain, full chain | Whenever a topic's photos are fetched or reviewed again; no setting turns it off | `src/image_review.py:115-135` |
| Picture check: a photo fetched for one line, a reference photo, or a crop, at 512 px or more, before the blur, with the search words or the narration line | Unpaid key, then the billed key; Claude with `CLAUDE_FALLBACK=true` | `PICTURE_VISION_CHECK=true` (the default) | `src/beat_images.py:143-178` |
| Crop choice: a strip of lettered crops of one photo at 1024 px, with the narration line | Unpaid key, then the billed key | `PICTURE_VISION_CHECK=true` | `src/beat_images.py:411-429`, from `src/parallax.py:160` |
| Feature locator: a whole photo at 1024 px, with the feature's name and the line | Unpaid key, then the billed key | When a line names a feature a detail crop could show | `src/picture_coverage.py:181-191` |
| Scene plan: every candidate still (512 px; on a run, the blurred copies) with captions and the narration | The model chain, full chain | Every run without an approved storyboard for the same narration; carousels | `src/scene_planner.py:566-593`; blur first at `main.py:4134` |
| Still check: each made still (cover, cards) at 768 px with its words | Unpaid key, then the billed key | `STILL_VISION_CHECK=true` (the default) | `src/still_vision.py:78-99` |
| Video check: one frame per beat of the rendered video (after the blur), the opening frame and the cover, at 768 px, with the narration | The model chain, full chain | Every render (`main.py:4741`) | `src/video_qa.py:469-501` |
| Then/now pairs: an archive photo and recent photos of the same place, at 768 and 512 px | The model chain, full chain | When a topic has a then/now pair to verify | `src/then_now.py:67-79`, `:170-180` |
| Photo labels: whole photos and crops around a labelled point | The model chain, full chain | `CALLOUTS_ENABLED=true` (off by default) | `src/callouts.py:273-299`, `:2879-2968` |
| Facebook photo card: the one chosen photo at 768 px with its caption and the fact | The model chain, full chain | `FB_PHOTO_CARDS=true` (off by default) | `src/fb_photo_card.py:269-288` |
| Illustration checks: the generated illustration, and beside it its reference photos, at 1024 px | Unpaid key, then the billed key | `GENERATIVE_GAP_FILLING=true` (the default), for a line no photo shows | `src/image_quarantine.py:276`, `:401` |
| Illustration request: the prompt built from the fact sheet, and the reference photos of the subject (up to 1536 px) | Google's image model with the billed `GEMINI_API_KEY` only | `GENERATIVE_GAP_FILLING=true` and `GEMINI_API_KEY` set | `src/image_gen.py:259-274`, `:300-352` |
| AI motion: the opening still, cropped 9:16, with the motion prompt | Kling (`api-singapore.klingai.com`) with `KLING_API_KEY` | `KLING_API_KEY` set and `MOTION_MAX_CLIPS` above 0 (the default is 1); on dry runs only with `MOTION_IN_DRY_RUNS=true` | `src/motion.py:187-192`, `:468-478` |
| Scripts, their research material and fetched source text; fact sheets; trace and evidence checks | The model chain, full chain (a second check may go to Claude directly, on a model that did not write the draft) | Every run | `src/script_engine.py:160-166`, `src/fact_sheet.py:306-326`, `src/trace_check.py:235-402` |
| The script for a web-grounded fact check; topic proposals | Google Gemini with `GEMINI_API_KEY` and Google Search (Claude with web search on `SCRIPT_ENGINE=claude`) | When that check or a proposal round runs | `src/fact_checker.py:127-143`, `src/topic_proposer.py:109-155`, `src/gemini.py:102-103` |
| Photo search terms, from the topic, its fact sheet and the narration lines | The unpaid key when set, else `GEMINI_API_KEY`; then Claude when `ANTHROPIC_API_KEY` is set | When photos are searched for | `src/shot_archetypes.py:107-138`; the model chain for `src/beat_images.py:445-490` |
| The narration, for the sound plan, the music mood and the line check before voicing | The model chain, full chain | Every run | `src/sound_plan.py:89`, `src/music.py:68`, `src/prevoice_lines.py:210` |
| The narration, to be spoken | ElevenLabs or Azure Speech (the licensed voice, `VOICE_PREFER`); Microsoft's Edge read-aloud service through `edge-tts`, to measure the spoken length and as the unlicensed fallback voice | Every run | `src/audio_engine.py:147-157`, `:635`, `:681-700`, `:727` |
| The operator's `/ask` question with the run's or the studio's records (up to 60,000 characters) | Unpaid key first, then Groq if enabled, then the billed key within its cap; no Claude or OpenAI behind it (on `SCRIPT_ENGINE=claude`: Claude, then OpenAI if enabled) | Each `/ask` that is not a plain count | `src/probe.py:353-363` |
| The operator's `/issue` text | As `/ask` | Each `/issue` | `src/improve.py:615-622`, from `src/control.py:5093` |
| Examples of a recurring problem, to draft a writing rule | The unpaid key only | The improvement cycle, on the free engine | `src/improve.py:862-876` |

Local only, nothing sent: the face detector and the blur (default settings), the camera moves (`src/parallax.py`
itself) and the visual critic (`src/visual_critic.py`).

## 1. Purpose

| Store | Personal data held | Purpose |
|---|---|---|
| `audit_log` (SQLite) | Telegram user id and username of the operator or anyone who wrote to the bot, the command or button pressed (approvals included), allowed/denied, time | Security: who approved, rejected or tried a command; investigating a denied or disputed action |
| `audience_*` (SQLite: `audience_metrics`, `audience_media_ids`, `audience_sources`) | None about individual viewers: per-post platform totals (views, reach, watch time, shares), the platform's id of our own post, each source's outcome with API messages (credentials redacted) | Measuring how our own videos did; the weekly digest, `/analytics` and the audit findings |
| `cache/privacy` (files) | Blurred copies of photos (faces already de-identified); with `FACE_VERIFY_CLOUD=true`, a face crop exists for seconds while Claude is asked, then is deleted; an ambiguous crop sent with `FACE_VERIFY_CLOUD_AMBIGUOUS=true` is never written to disk | Not re-checking an unchanged photo on every run |
| `assets/**` (files) | Third-party photos that may show identifiable people before blurring; `credits.json` with photographers' names, licences and source pages | The topic's picture pool and the attribution every licence requires |

## 2. Retention

| Store | Kept for | Enforced by |
|---|---|---|
| `audit_log` | 90 days | `PipelineDatabase.prune_history()` (the nightly improvement cycle in `main.py`) |
| `audience_*` | `audience_metrics` and `audience_media_ids` 730 days; `audience_sources` 90 days. A post older than 730 days is not measured again | `PipelineDatabase.prune_history()`; `audience.due_snapshots()` |
| `cache/privacy` | Until the photo, the detector version or the verifier changes (then a new copy is made); stale copies until the cache is cleared. Ambiguous face crops sent to Gemini: held in memory only for the request here; at Google, on the paid tier, "logged for a limited period of time" for abuse monitoring only and not used to improve Google's products (Gemini API Additional Terms, Paid Services, read 2026-11-05; no number of days is stated) | Cache key in `privacy._cache_path`; Google's terms for the crops |
| `assets/**` | As long as the topic is in the library | Operator |

Encrypted backup snapshots (`docs/backup.md`) contain the database and `assets/`; a pruned or deleted row
stays in older snapshots until those snapshots are removed.

## 3. Processors

| Store | Processor | When | What it receives |
|---|---|---|---|
| `audit_log` | Telegram | Always (the bot is how the operator works) | The messages and button presses themselves, before they are logged here |
| `audience_*` | Meta (Instagram/Facebook Graph), Upload-Post, YouTube | When audience collection is configured | Our own post ids and access tokens; they return totals, nothing about viewers |
| `cache/privacy` | Google Gemini (billed key) and Anthropic Claude | Only with `FACE_VERIFY_CLOUD=true` | Whole photos and face crops for face detection and verification |
| `cache/privacy` | Google (Gemini API, paid tier, billed `GEMINI_API_KEY`) | Only with `FACE_VERIFY_CLOUD_AMBIGUOUS=true` and `FACE_VERIFY_CLOUD=false` | The face crops the local check cannot tell from art, in art-like photos; never the whole photo |
| `cache/privacy` | None | Default (`FACE_VERIFY_CLOUD=false`) | Nothing from the face check: its detection, verification and blur run locally. The blurred copies are what the scene plan sends (next rows) |
| `assets/**` | Wikimedia Commons and museum APIs (sources), the publishing platforms (blurred frames in the published video) | When a topic is fetched or a video is published | Search queries; the published video |
| `assets/**` | Google (Gemini API, unpaid tier, `GEMINI_FREE_API_KEY`) | Every topic fetch and every run: the pool review always, the other picture checks by their settings | Whole photos before the blur (pool review, picture check), crops, blurred stills and rendered frames, with archive captions; see "What leaves the machine besides the face check" |
| `assets/**` | Google (Gemini API, billed `GEMINI_API_KEY`) | When the unpaid key refuses or is overloaded and the monthly cap allows; always for an illustration request | The same pictures; reference photos for an illustration |
| `assets/**` | Anthropic Claude; OpenAI | Only with `CLAUDE_FALLBACK=true` / `OPENAI_FALLBACK=true` (both off by default), or `SCRIPT_ENGINE=claude` | The pictures of a call the tiers before could not answer |
| `assets/**` | Kling | With `KLING_API_KEY` set and `MOTION_MAX_CLIPS` above 0 | The opening still |
| `assets/**` | Telegram | Every review | The review video, cover and cards sent to the operator's chat |
| `audit_log` | Google (Gemini API, unpaid tier first, then the billed key within its cap); Groq with `GROQ_LIGHT_FALLBACK=true`; Anthropic Claude on `SCRIPT_ENGINE=claude` | Each `/ask` and `/issue` | The operator's typed question or report; for `/ask`, the run's or studio's records with it |

## 4. Deletion

| Store | How to delete | On request from a person |
|---|---|---|
| `audit_log` | Automatic after 90 days; at once: `DELETE FROM audit_log WHERE user_id = ?` | Delete their rows by Telegram user id |
| `audience_*` | Automatic per the retention above; at once: `DELETE FROM audience_metrics WHERE run_id = ?` (and the other two tables) | Not applicable: no viewer data is stored |
| `cache/privacy` | Delete the folder; it is rebuilt from `assets/` on the next run | Delete the folder, then remove the source photo from `assets/` |
| `assets/**` | Remove the photo and its `credits.json` record, or the topic folder | Remove the photo and re-render any unpublished run that used it; a published video is taken down on the platforms |
