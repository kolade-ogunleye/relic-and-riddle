# Privacy data map

What personal data Relic & Riddle keeps, why, for how long, who processes it and how it is deleted. The
four tables below cover the four main stores that can hold personal data: the Telegram activity log (`audit_log`),
the audience tables (`audience_*`), the prepared photo copies (`cache/upscaled`, `cache/colour_balance`,
`cache/text_crop`, and `cache/privacy` from releases until rc90) and the topic photo library
(`assets/**`). Keep the retention column in step with `PipelineDatabase.RETENTION_DAYS` in `src/db.py`.

The tables do not list every place. Three smaller ones hold the operator's own data, are part of the audit trail
and are not deleted automatically (`PipelineDatabase.prune_history` leaves approvals, issues and settings alone):

- the `settings` rows named `decision_reason:<run>`: the reason and any words the operator typed with a Reject or
  Regenerate (`src/improve.py:572-577`); the words typed with a Regenerate also go into the next run's prompts
  (see the table below). The same words are filed as a finding of that run (the `findings` table, kept 365 days;
  `src/improve.py:574-575`). The words typed with a Regenerate are also in the `regenerating:<run>` setting, cut
  to 160 characters (`main.py:3080-3082`), and in `pipeline.log` (`main.py:915`);
- the operator's `/issue` reports: the issues table and the files in `docs/issues` (`src/config.py:37`);
- `approvals.decided_by`: the Telegram user id that decided a review (`src/db.py:1131`).

## People in photos

Photos are shown as published by their source. Wikimedia Commons and museum photos can show visitors and other people
who can be recognised; no photo is checked for faces and none is altered for them, in any format (owner's decision,
2026-12-24; releases until rc90 blurred faces). What is done to a photo is an upscale, a colour balance and a crop.

A Creative Commons or public-domain licence covers the photographer's copyright. It does not clear the rights of the
people shown: privacy, publicity and data-protection rights are theirs, and the source's licence page says nothing
about them. Three things lower the risk, none removes it: the pool review sets aside photos whose main subject is an
identifiable private person (`safe` in `src/image_review.py`), it ranks photos with prominent visitors last, and the
operator sees every picture before approving.

**When someone asks to be removed:**

1. **Contact line.** The request reaches the operator through the contact shown on the channel's profiles or a comment
   or message on the post. That a contact line is on every profile is the operator's to keep up [UNVERIFIED: not
   checkable from the repository]. Answer it, and note which post and which photo it is about.
2. **Pause the post.** One not yet posted: ⏹ Cancel booking on its Posting page (or `/pause`, which holds everything).
   One already posted: hide or delete it on each platform; the bot deletes nothing there.
3. **Replace the photo.** Remove it from its topic (`/photos <topic>`, then drop it: it is never fetched again), then
   make a new version of any run that shows it and approve that one. If the person asks for erasure, delete too the photo's
   Undo archive (`assets/<topic>/.photo-drop-*.zip`) and its prepared copies (table 4).

## What leaves the machine

On every run, photos, rendered frames, scripts, fact sheets and the
operator's own questions go to AI models and media services. Most calls go through `src/free_llm.py`, which asks
these keys in this order ("the model chain" below):

1. `GEMINI_FREE_API_KEY`, Google's unpaid tier, first (`src/free_llm.py:487`). A call is heavy unless its caller
   marks it light (`:576`, `:399`). Heavy calls skip the unpaid key only with `FREE_TIER_HEAVY=false` (`:444`;
   the default is `true`). Two picture calls are heavy: the scene plan (`src/scene_planner.py:592`) and the video
   check (`src/video_qa.py:500`), so with `FREE_TIER_HEAVY=false` their pictures go to the billed key and not to
   the unpaid one. The other picture calls in the table are light. A light call asks the unpaid key, except for
   10 minutes after that key refused a call (HTTP 429) when a spare or billed key can take the call instead
   (`:470-472`, `FREE_COOLDOWN_SECONDS`). A second unpaid key (`GEMINI_FREE_API_KEY_SPARE`) is asked only with
   `GEMINI_SPARE_KEY_PERMITTED=true` (off by default).
2. Groq's free plan, for light text-only calls, only with `GROQ_LIGHT_FALLBACK=true` (off by default; never
   pictures, `src/free_llm.py:256-264`).
3. The billed `GEMINI_API_KEY`, when the unpaid key refuses or is overloaded, only while the task's monthly cap
   (`PAID_FALLBACK_LIGHT_MONTHLY_USD`, `PAID_FALLBACK_HEAVY_MONTHLY_USD`) is above zero and unspent (`:267`).
4. Anthropic Claude, only with `CLAUDE_FALLBACK=true` and `CLAUDE_MONTHLY_BUDGET_USD` above zero (off by default,
   `:697-703`), then OpenAI, only with `OPENAI_FALLBACK=true`, a key and a cap (off by default, `:666-672`), for
   the calls marked "full chain" below. Pictures in such a call go with it (`src/openai_llm.py:205-222`).

With `SCRIPT_ENGINE=claude` the calls that follow the engine go to Anthropic Claude first instead of Gemini.

With Claude first on (off at install; switched in the bot, 📊 Status · 🧠 Claude first, or `SCRIPT_ENGINE=claude-first`),
the text calls below go to Anthropic Claude first, and then down the chain above
(`src/claude_first.py`, `ROUTES`). The scripts are written by the models of `CLAUDE_FIRST_WRITER` (Claude Opus 5.6, then
Opus 5.5), the rest by `CLAUDE_MODEL`. Opus 5.6 takes only requests that Anthropic may keep for 30 days, unless the
account is cleared for zero data retention. Of the pictures only the scene plan's go to Claude. The topic proposals stay with
Gemini. The second fact check follows who wrote (`src/trace_check.py`, `_second_check`): after Claude it goes to Gemini
(unpaid key, then the billed one), then to OpenAI if it is set up, and only for an episode, as the last resort, to a
Claude model that neither wrote nor traced it; such an episode's check is made again by another provider before anything
of it posts (`src/second_check.py`). A documentary's acts are traced by another provider than wrote them. In development
`/claude compare` sends scripts and their facts to Claude and Gemini to be scored (`src/claude_compare.py`).
With `WRITER_PICTURE_INVENTORY=true` (off by default) the script writer also gets one cleaned line for each photo the
video can use, its archive caption and the photo review's reason (`src/script_engine.py`, `available_pictures`); the
line check before voicing already sends the same lines. The writer also sees options supported by the checked facts,
stored map positions and approved local film. Film descriptions contain cleaned titles, relevant place or time
names, clip type and duration. No clip bytes go to the writer. Preparing this list makes no new network requests.
`/claude compare pictures` tries this in development and checks the blind scores for facts and storytelling.

Google's terms for the unpaid tier (Gemini API Additional Terms of Service, effective 23 March 2026, read
2026-12-11) say: "Google uses the content you submit to the Services and any generated responses to provide,
improve, and develop" its products; "human reviewers may read, annotate, and process your API input and output";
and "Do not submit sensitive, confidential, or personal information to the Unpaid Services." A request the unpaid
key refuses (quota) has still been sent to it. Photos in `assets/**` may show identifiable people (table 1), and they are sent as they are. Whether photos may go
to the unpaid tier at all is the operator's decision; this section records what the code does today.

| What is sent | To whom, on which key | When | Code |
|---|---|---|---|
| Pool review: every photo of a topic's pool, whole, at 768 px, as fetched, with its archive caption (which can name the photographer); before it, once per topic, the topic's title, question and key facts; after it, the lower parts of old prints taken for a person | The model chain, full chain | Whenever a topic's photos are fetched or reviewed again; no setting turns it off | `src/image_review.py:115-135` |
| Picture check: a photo fetched for one line, a reference photo, or a crop, at 512 px or more, with the search words or the narration line | Unpaid key, then the billed key; Claude with `CLAUDE_FALLBACK=true` | `PICTURE_VISION_CHECK=true` (the default) | `src/beat_images.py:143-178` |
| What counts in a photo: the photo at 1024 px, once per photo, with a fixed question (no narration line); for a map also the documentary's title; again, with the finding, when the video check found the picture wrong (at most twice) | Unpaid key, then the billed key | `PICTURE_VISION_CHECK=true` | `src/photo_focus.py` (`_ask`) |
| Crop choice: a strip of lettered crops of one photo at 1024 px, with the narration line | Unpaid key, then the billed key | `PICTURE_VISION_CHECK=true` | `src/beat_images.py:411-429`, from `src/parallax.py:160` |
| Feature locator: a whole photo at 1024 px, with the feature's name and the line | Unpaid key, then the billed key | When a line names a feature a detail crop could show | `src/picture_coverage.py:181-191` |
| Scene plan: every candidate still (512 px) with captions and the narration | The model chain, full chain | Every run without an approved storyboard for the same narration; carousels (`src/multi_format.py:2576-2590`) | `src/scene_planner.py:566-593` |
| Still check: each made still (cover, cards) at 768 px with its words | Unpaid key, then the billed key | `STILL_VISION_CHECK=true` (the default) | `src/still_vision.py:78-99` |
| Video check: one frame per beat of the rendered video, the opening frame and the cover, at 768 px, with the narration | The model chain, full chain | Every render (`main.py:4741`) | `src/video_qa.py:469-501` |
| Then/now pairs: an archive photo and recent photos of the same place, at 768 and 512 px | The model chain, full chain | When a topic has a then/now pair to verify | `src/then_now.py:67-79`, `:170-180` |
| What view a photo shows: the topic's own photos whose record does not say, whole, at 512 px, with their archive caption | The model chain, light | `PHOTO_VIEWS_LOOK=true` (off by default) | `src/photo_views.py` |
| Photo labels: whole photos and crops around a labelled point | The model chain, full chain | `CALLOUTS_ENABLED=true` (off by default) | `src/callouts.py:273-299`, `:2879-2968` |
| Facebook photo card: the one chosen photo at 768 px with its caption and the fact | The model chain, full chain | Photo cards switched on in the bot, or `FB_PHOTO_CARDS=true` where nothing was chosen (off by default) | `src/fb_photo_card.py:269-288` |
| Illustration checks: the generated illustration, and beside it its reference photos, at 1024 px | Unpaid key, then the billed key | `GENERATIVE_GAP_FILLING=true` (the default), for a line no photo shows | `src/image_quarantine.py:276`, `:401` |
| Illustration request: the prompt built from the fact sheet, and the reference photos of the subject (up to 1536 px) | Google's image model with the billed `GEMINI_API_KEY` only | `GENERATIVE_GAP_FILLING=true`, `GEMINI_API_KEY` set, and `MEDIA_MONTHLY_BUDGET_USD` above 0 with room for the request (the default is 0: nothing is sent; `src/config.py:217`) | `src/image_gen.py:259-274`, `:300-352`; the budget at `:316-321` |
| AI motion: the opening still, cropped 9:16, with the motion prompt | Kling (`api-singapore.klingai.com`) with `KLING_API_KEY` | `KLING_API_KEY` set, `MOTION_MAX_CLIPS` above 0 (the default is 1; with 2 one more still goes) and `MEDIA_MONTHLY_BUDGET_USD` above 0 with room for the clip; on dry runs only with `MOTION_IN_DRY_RUNS=true` or a run started with `--paid-motion` (`main.py:4632`, `:8818`) | `src/motion.py:187-192`, `:468-478` |
| Scripts, their research material and fetched source text; fact sheets; trace and evidence checks | The model chain, full chain (a second check may go to Claude directly, on a model that did not write the draft) | Every run | `src/script_engine.py:160-166`, `src/fact_sheet.py:306-326`, `src/trace_check.py:235-402` |
| The script (narration, captions, on-screen text, first comment) for the web-grounded second fact check | Anthropic Claude with web search first, whenever `ANTHROPIC_API_KEY` is set: on either engine and without `CLAUDE_FALLBACK` (never the model that wrote the draft). Google Gemini with `GEMINI_API_KEY` and Google Search after it, or alone when there is no Anthropic key | After the first fact check passes | `src/fact_checker.py:146-157`, `:127-143`, `src/gemini.py:102-103` |
| Topic proposals | Google Gemini with `GEMINI_API_KEY` and Google Search (Claude with web search on `SCRIPT_ENGINE=claude`) | When a proposal round runs | `src/topic_proposer.py:109-155`, `src/gemini.py:102-103` |
| Photo search terms, from the topic, its fact sheet and the narration lines | The first search terms: the unpaid key when set, else `GEMINI_API_KEY`; then Claude when `ANTHROPIC_API_KEY` is set. The searches per line: the unpaid key, Groq if enabled, then the billed key within its cap, with no Claude or OpenAI behind them (on `SCRIPT_ENGINE=claude`: Claude) | When photos are searched for | `src/shot_archetypes.py:107-138`; `src/beat_images.py:445-490` |
| The narration, for the sound plan, the music mood and the line check before voicing | The model chain, full chain | Every run | `src/sound_plan.py:89`, `src/music.py:68`, `src/prevoice_lines.py:210` |
| The narration, to be spoken | ElevenLabs or Azure Speech (the licensed voice, `VOICE_PREFER`); Microsoft's Edge read-aloud service through `edge-tts`, to measure the spoken length and as the unlicensed fallback voice | Every run | `src/audio_engine.py:147-157`, `:635`, `:681-700`, `:727` |
| The operator's `/issue` text | Unpaid key first, then Groq if enabled, then the billed key within its cap; no Claude or OpenAI behind it (on `SCRIPT_ENGINE=claude`: Claude, then OpenAI if enabled; with Claude first on: Claude, then that chain) | Each `/issue` | `src/improve.py:615-622`, from `src/control.py:5093` |
| The operator's words typed with a Regenerate ("Their words: ..."), and the reason chosen | In the writer's prompt when the reason concerns the script, and in the scene-plan prompt when it concerns the pictures: the model chain, full chain, unpaid key first | The regenerated run | Stored at `src/improve.py:572-577`; `main.py:3131-3137` (writer), `main.py:4438-4441` then `src/scene_planner.py:576,592` (scene plan) |
| Examples of a recurring problem, to draft a writing rule | The unpaid key (and the spare unpaid key if permitted); Groq's free plan with `GROQ_LIGHT_FALLBACK=true`; never a billed key | The improvement cycle, on the free engine | `src/improve.py:862-876`, `src/free_llm.py:256-264` |

Local only, nothing sent: the camera moves (`src/parallax.py` itself) and the visual critic (`src/visual_critic.py`, a
check run by hand on test renders; its face model finds text laid over a face).

## 1. Purpose

| Store | Personal data held | Purpose |
|---|---|---|
| `audit_log` (SQLite) | Telegram user id and username of the operator or anyone who wrote to the bot, the command or button pressed (approvals included), allowed/denied, time | Security: who approved, rejected or tried a command; investigating a denied or disputed action |
| `audience_*` (SQLite: `audience_metrics`, `audience_media_ids`, `audience_sources`) | None about individual viewers: per-post platform totals (views, reach, watch time, shares), the platform's id of our own post, each source's outcome with API messages (credentials redacted) | Measuring how our own videos did; the weekly digest, `/analytics` and the audit findings |
| `cache/upscaled`, `cache/colour_balance`, `cache/text_crop`, `cache/privacy` (files) | Prepared copies of photos, which show the same people as the photo; in `cache/privacy`, copies with faces blurred that releases until rc90 made (nothing writes there now) | Not preparing an unchanged photo on every run; a run, booking or paid clip made with a copy keeps using it |
| `assets/**` (files) | Third-party photos that may show identifiable people; `credits.json` with photographers' names, licences and source pages | The topic's picture pool and the attribution every licence requires |

## 2. Retention

| Store | Kept for | Enforced by |
|---|---|---|
| `audit_log` | 90 days | `PipelineDatabase.prune_history()` (the nightly improvement cycle in `main.py`) |
| `audience_*` | `audience_metrics` and `audience_media_ids` 730 days; `audience_sources` 90 days. A post older than 730 days is not measured again | `PipelineDatabase.prune_history()`; `audience.due_snapshots()` |
| `cache/upscaled`, `cache/colour_balance`, `cache/text_crop`, `cache/privacy` | While a kept run or a booked carousel names the copy; after that, until the operator runs `python -m src.retention --apply --caches`, which frees copies unchanged for `CACHE_RETENTION_DAYS` | `retention.free_caches` |
| `assets/**` | As long as the topic is in the library | Operator |

Encrypted backup snapshots (`docs/backup.md`) contain the database and `assets/`; a pruned or deleted row
stays in older snapshots until those snapshots are removed.

## 3. Processors

| Store | Processor | When | What it receives |
|---|---|---|---|
| `audit_log` | Telegram | Always (the bot is how the operator works) | The messages and button presses themselves, before they are logged here |
| `audience_*` | Meta (Instagram/Facebook Graph), Upload-Post, YouTube | When audience collection is configured | Our own post ids and access tokens; they return totals, nothing about viewers |
| `cache/upscaled`, `cache/colour_balance`, `cache/text_crop`, `cache/privacy` | As `assets/**` (next rows) | As `assets/**` | The copies a run shows are what its scene plan and checks send |
| `assets/**` | Wikimedia Commons and museum APIs (sources), the publishing platforms (frames of them in the published video) | When a topic is fetched or a video is published | Search queries; the published video |
| `assets/**` | Google (Gemini API, unpaid tier, `GEMINI_FREE_API_KEY`) | Every topic fetch and every run: the pool review always, the other picture checks by their settings | Whole photos (pool review, picture check), crops, prepared stills and rendered frames, with archive captions; see "What leaves the machine" |
| `assets/**` | Google (Gemini API, billed `GEMINI_API_KEY`) | When the unpaid key refuses or is overloaded and the monthly cap allows; always for an illustration request | The same pictures; reference photos for an illustration |
| `assets/**` | Anthropic Claude; OpenAI | Only with `CLAUDE_FALLBACK=true` / `OPENAI_FALLBACK=true` (both off by default), or `SCRIPT_ENGINE=claude` | The pictures of a call the tiers before could not answer |
| `assets/**` | Kling | With `KLING_API_KEY` set and `MOTION_MAX_CLIPS` above 0 | The opening still |
| `assets/**` | Telegram | Every review; each `/photos` review of a topic's pool | The review video, cover and cards sent to the operator's chat; for `/photos`, a contact sheet of the pool's photos as fetched (`src/control.py:3287-3312`) |
| `audit_log` | Google (Gemini API, unpaid tier first, then the billed key within its cap); Groq with `GROQ_LIGHT_FALLBACK=true`; Anthropic Claude on `SCRIPT_ENGINE=claude` | Each `/issue`; each Regenerate with typed words (there also Claude and OpenAI when their fallbacks are on) | The operator's typed report; the words typed with a Regenerate, in the next run's writer or scene-plan prompt |

## 4. Deletion

| Store | How to delete | On request from a person |
|---|---|---|
| `audit_log` | Automatic after 90 days; at once: `DELETE FROM audit_log WHERE user_id = ?` | Delete their rows by Telegram user id |
| `audience_*` | Automatic per the retention above; at once: `DELETE FROM audience_metrics WHERE run_id = ?` (and the other two tables) | Not applicable: no viewer data is stored |
| `cache/upscaled`, `cache/colour_balance`, `cache/text_crop`, `cache/privacy` | Delete the photo's copies. All but `cache/privacy` are made again from `assets/` when needed; a run or booking that names a deleted copy must be made again | Delete the photo's copies in all four, then remove the source photo from `assets/` |
| `assets/**` | Remove the photo and its `credits.json` record, or the topic folder | Remove the photo and re-render any unpublished run that used it; a published video is taken down on the platforms |
