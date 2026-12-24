# Privacy data map

What personal data Relic & Riddle keeps, why, for how long, who processes it and how it is deleted. The
four tables below cover the four main stores that can hold personal data: the Telegram activity log (`audit_log`),
the audience tables (`audience_*`), the face-privacy cache (`cache/privacy`) and the topic photo library
(`assets/**`). Keep the retention column in step with `PipelineDatabase.RETENTION_DAYS` in `src/db.py`.

The tables do not list every place. Three smaller ones hold the operator's own data, are part of the audit trail
and are not deleted automatically (`PipelineDatabase.prune_history` leaves approvals, issues and settings alone):

- the `settings` rows named `decision_reason:<run>`: the reason and any words the operator typed with a Reject or
  Regenerate (`src/improve.py:572-577`); the words typed with a Regenerate also go into the next run's prompts
  (see the table below). The same words are filed as a finding of that run (the `findings` table, kept 365 days;
  `src/improve.py:574-575`), and an `/ask` about that run sends its findings with the question
  (`src/probe.py:232-235`). The words typed with a Regenerate are also in the `regenerating:<run>` setting, cut
  to 160 characters (`main.py:3080-3082`), and in `pipeline.log` (`main.py:915`);
- the operator's `/issue` reports: the issues table and the files in `docs/issues` (`src/config.py:37`);
- `approvals.decided_by`: the Telegram user id that decided a review (`src/db.py:1131`).

## Faces in photos

Photos from Wikimedia Commons and museum collections can show living visitors. Before any render `src/privacy.py`
looks for the faces of living people **a viewer could recognise in the delivered picture**, and blurs those. The same
check runs on a Facebook photo card's photo (`src/fb_photo_card.py`), on a punch-in cut from a photo
(`src/picture_coverage.py`) and on the two photos of a then-and-now graphic (`src/then_now.py`). Moving film and AI
clips are not checked.

**On or off.** The bot's switch is on Status, "Face blurring". `FACE_PRIVACY_ENABLED` in `.env` is the starting value:
it decides until the switch is used once; from then on the switch decides, across restarts and releases
(`src/face_blurring.py`; the `settings` row `face_blurring`). The screen says which of the two decides. A change counts
from the next run, without a restart. A run takes its value when it starts and keeps it (`face_blurring_run:<run>`), so
its video, Stories and carousel are alike, and a finished or booked video stays as it is. While it is off nothing is looked for,
blurred or cached, and passers-by are shown as they are; a copy made while it was on is not used. When the
setting cannot be read, faces are blurred. The review card says "Face
blurring off", or how many faces are blurred in how many of the video's pictures.

**What is left alone** (`privacy._left_alone`, read from the photo's own source record):

- artwork (`privacy.is_artwork`). A dated photograph whose record only mentions an artwork ("a man with some
  manuscripts") is not artwork;
- an archival photo: its record's year is 75 years ago or earlier **and** it is in one tone (black and white, sepia); or
  its record has no year, it is black and white and in the public domain, and neither its title nor a category names a
  later year. Still checked: a colour photo whatever its year, every photo with a later year, and an undated one in
  colour or under another licence.

A record that names a statue, a relief or a mask exempts nothing: visitors stand before those.

**What is blurred** in the others, on this machine by default (`FACE_VERIFY_CLOUD=false`). YuNet (OpenCV) proposes
faces at four sizes. A face is blurred when all of these hold:

- it is at least 20 px wide in the delivered picture (1080 x 1920, or 1920 x 1080 for the 16:9 video) at the deepest
  zoom a video usually gives a photo (`RECOGNISABLE_PX`). The size is the "recognise" grade of IEC 62676-4 for video
  surveillance, 125 px per metre, on a face about 0.16 m wide. YuNet's box is narrower than the face (0.85 of it or more
  on three faces of four), so a box of 17 px is enough. A smaller face is not blurred;
- it is found again in eight small close-ups (`_likeness`), or, when those doubt it (a profile, a mask, a veil), for sure
  in a second look near a portrait's size (`_found_again`): a texture is not;
- its colour is not that of what surrounds it, nor of what is under it: a carved or cast head has the colour of its
  wall and of its own body, a person has clothes. Colours are compared at one brightness; no skin tone is looked for;
- it holds more than one ink: a poster or a printed photo on a wall is left alone.

Beside two such faces a weaker one is blurred too (half hidden, soft), if the second look finds something there. In a
black-and-white photo the colour tests are not used. If YuNet or the closer looks cannot run, what was proposed is
blurred for that run and nothing is cached.

**The zoom it allows for.** The blur is made before the crop is chosen, so the size is reckoned at one zoom:
1.485, a photo shown a second time at the end of its push. Some shots are tighter (a photo framed at 1.25 and then shown
again; 77 of 1,035 Reel shots in the measured runs, most by less than a quarter): a face of 16 to 20 px at 1.485 can
be 20 px or more there and is not blurred. A punch-in is checked as its own picture.

**What it gets wrong** (measured in `docs/reviews/rc90-faces-2026-12-24`): it misses some faces in strict profile,
behind a mask, and in the shade; it still blurs a few painted statues, posters in several colours, mannequins and round
objects. The review card asks the operator to look at each picture that carries a blur. The face check itself sends no
photo or face crop off the machine unless one of the next two settings is on. That holds for the face check only: other
checks send photos to AI models on every run, on Google's unpaid tier first (see "What leaves the machine besides the
face check").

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
always runs locally.

## What leaves the machine besides the face check

The face check is one model call among many. On every run, photos, rendered frames, scripts, fact sheets and the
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
| Scene plan: every candidate still (512 px; on a run, the blurred copies) with captions and the narration | The model chain, full chain | Every run without an approved storyboard for the same narration; carousels (`src/multi_format.py:2576-2590`; whether a carousel's stills are the blurred copies was not traced) | `src/scene_planner.py:566-593`; on a run the plan's candidates are blurred first at `main.py:3457` and `:4418`, the reserve stills at `:4134` |
| Still check: each made still (cover, cards) at 768 px with its words | Unpaid key, then the billed key | `STILL_VISION_CHECK=true` (the default) | `src/still_vision.py:78-99` |
| Video check: one frame per beat of the rendered video (after the blur), the opening frame and the cover, at 768 px, with the narration | The model chain, full chain | Every render (`main.py:4741`) | `src/video_qa.py:469-501` |
| Then/now pairs: an archive photo and recent photos of the same place, at 768 and 512 px | The model chain, full chain | When a topic has a then/now pair to verify | `src/then_now.py:67-79`, `:170-180` |
| Photo labels: whole photos and crops around a labelled point | The model chain, full chain | `CALLOUTS_ENABLED=true` (off by default) | `src/callouts.py:273-299`, `:2879-2968` |
| Facebook photo card: the one chosen photo at 768 px with its caption and the fact | The model chain, full chain | `FB_PHOTO_CARDS=true` (off by default) | `src/fb_photo_card.py:269-288` |
| Illustration checks: the generated illustration, and beside it its reference photos, at 1024 px | Unpaid key, then the billed key | `GENERATIVE_GAP_FILLING=true` (the default), for a line no photo shows | `src/image_quarantine.py:276`, `:401` |
| Illustration request: the prompt built from the fact sheet, and the reference photos of the subject (up to 1536 px) | Google's image model with the billed `GEMINI_API_KEY` only | `GENERATIVE_GAP_FILLING=true`, `GEMINI_API_KEY` set, and `MEDIA_MONTHLY_BUDGET_USD` above 0 with room for the request (the default is 0: nothing is sent; `src/config.py:217`) | `src/image_gen.py:259-274`, `:300-352`; the budget at `:316-321` |
| AI motion: the opening still, cropped 9:16, with the motion prompt | Kling (`api-singapore.klingai.com`) with `KLING_API_KEY` | `KLING_API_KEY` set, `MOTION_MAX_CLIPS` above 0 (the default is 1; with 2 one more still goes) and `MEDIA_MONTHLY_BUDGET_USD` above 0 with room for the clip; on dry runs only with `MOTION_IN_DRY_RUNS=true` or a run started with `--paid-motion` (`main.py:4632`, `:8818`) | `src/motion.py:187-192`, `:468-478` |
| Scripts, their research material and fetched source text; fact sheets; trace and evidence checks | The model chain, full chain (a second check may go to Claude directly, on a model that did not write the draft) | Every run | `src/script_engine.py:160-166`, `src/fact_sheet.py:306-326`, `src/trace_check.py:235-402` |
| The script (narration, captions, on-screen text, first comment) for the web-grounded second fact check | Anthropic Claude with web search first, whenever `ANTHROPIC_API_KEY` is set: on either engine and without `CLAUDE_FALLBACK` (never the model that wrote the draft). Google Gemini with `GEMINI_API_KEY` and Google Search after it, or alone when there is no Anthropic key | After the first fact check passes | `src/fact_checker.py:146-157`, `:127-143`, `src/gemini.py:102-103` |
| Topic proposals | Google Gemini with `GEMINI_API_KEY` and Google Search (Claude with web search on `SCRIPT_ENGINE=claude`) | When a proposal round runs | `src/topic_proposer.py:109-155`, `src/gemini.py:102-103` |
| Photo search terms, from the topic, its fact sheet and the narration lines | The first search terms: the unpaid key when set, else `GEMINI_API_KEY`; then Claude when `ANTHROPIC_API_KEY` is set. The searches per line: the unpaid key, Groq if enabled, then the billed key within its cap, with no Claude or OpenAI behind them (on `SCRIPT_ENGINE=claude`: Claude) | When photos are searched for | `src/shot_archetypes.py:107-138`; `src/beat_images.py:445-490` |
| The narration, for the sound plan, the music mood and the line check before voicing | The model chain, full chain | Every run | `src/sound_plan.py:89`, `src/music.py:68`, `src/prevoice_lines.py:210` |
| The narration, to be spoken | ElevenLabs or Azure Speech (the licensed voice, `VOICE_PREFER`); Microsoft's Edge read-aloud service through `edge-tts`, to measure the spoken length and as the unlicensed fallback voice | Every run | `src/audio_engine.py:147-157`, `:635`, `:681-700`, `:727` |
| The operator's `/ask` question with the run's or the studio's records (up to 60,000 characters) | Unpaid key first, then Groq if enabled, then the billed key within its cap; no Claude or OpenAI behind it (on `SCRIPT_ENGINE=claude`: Claude, then OpenAI if enabled) | Each `/ask` that is not a plain count | `src/probe.py:353-363` |
| The operator's `/issue` text | As `/ask` | Each `/issue` | `src/improve.py:615-622`, from `src/control.py:5093` |
| The operator's words typed with a Regenerate ("Their words: ..."), and the reason chosen | In the writer's prompt when the reason concerns the script, and in the scene-plan prompt when it concerns the pictures: the model chain, full chain, unpaid key first | The regenerated run | Stored at `src/improve.py:572-577`; `main.py:3131-3137` (writer), `main.py:4438-4441` then `src/scene_planner.py:576,592` (scene plan) |
| Examples of a recurring problem, to draft a writing rule | The unpaid key (and the spare unpaid key if permitted); Groq's free plan with `GROQ_LIGHT_FALLBACK=true`; never a billed key | The improvement cycle, on the free engine | `src/improve.py:862-876`, `src/free_llm.py:256-264` |

Local only, nothing sent: the face detector and the blur (default settings), the camera moves (`src/parallax.py`
itself) and the visual critic (`src/visual_critic.py`).

## 1. Purpose

| Store | Personal data held | Purpose |
|---|---|---|
| `audit_log` (SQLite) | Telegram user id and username of the operator or anyone who wrote to the bot, the command or button pressed (approvals included), allowed/denied, time | Security: who approved, rejected or tried a command; investigating a denied or disputed action |
| `audience_*` (SQLite: `audience_metrics`, `audience_media_ids`, `audience_sources`) | None about individual viewers: per-post platform totals (views, reach, watch time, shares), the platform's id of our own post, each source's outcome with API messages (credentials redacted) | Measuring how our own videos did; the weekly digest, `/analytics` and the audit findings |
| `cache/privacy` (files) | Blurred copies of photos (faces already de-identified), and an empty `.nofaces` file for each photo in which no face was found; with `FACE_VERIFY_CLOUD=true`, a face crop exists for seconds while Claude is asked, then is deleted; an ambiguous crop sent with `FACE_VERIFY_CLOUD_AMBIGUOUS=true` is never written to disk | Not re-checking an unchanged photo on every run |
| `assets/**` (files) | Third-party photos that may show identifiable people before blurring; `credits.json` with photographers' names, licences and source pages | The topic's picture pool and the attribution every licence requires |

## 2. Retention

| Store | Kept for | Enforced by |
|---|---|---|
| `audit_log` | 90 days | `PipelineDatabase.prune_history()` (the nightly improvement cycle in `main.py`) |
| `audience_*` | `audience_metrics` and `audience_media_ids` 730 days; `audience_sources` 90 days. A post older than 730 days is not measured again | `PipelineDatabase.prune_history()`; `audience.due_snapshots()` |
| `cache/privacy` | Until the photo's content or path, the detector version or the verifier changes (then the photo is checked again and a new copy is made beside the old one, which an already booked post keeps using); stale copies until the cache is cleared. Ambiguous face crops sent to Gemini: held in memory only for the request here; at Google, if the project of `GEMINI_API_KEY` is on the paid tier (the code does not check it), "logged for a limited period of time" for abuse monitoring only and not used to improve Google's products (Gemini API Additional Terms, Paid Services, read 2026-11-05; no number of days is stated); on an unpaid project the unpaid-tier terms quoted above apply instead | Cache key in `privacy._cache_path`; Google's terms for the crops |
| `assets/**` | As long as the topic is in the library | Operator |

Encrypted backup snapshots (`docs/backup.md`) contain the database and `assets/`; a pruned or deleted row
stays in older snapshots until those snapshots are removed.

## 3. Processors

| Store | Processor | When | What it receives |
|---|---|---|---|
| `audit_log` | Telegram | Always (the bot is how the operator works) | The messages and button presses themselves, before they are logged here |
| `audience_*` | Meta (Instagram/Facebook Graph), Upload-Post, YouTube | When audience collection is configured | Our own post ids and access tokens; they return totals, nothing about viewers |
| `cache/privacy` | Google Gemini (`GEMINI_API_KEY`; the code checks only that the key is set, not its tier: `privacy._detect_faces_cognitive_gemini`, `privacy._is_living_human_candidate`) and Anthropic Claude | Only with `FACE_VERIFY_CLOUD=true` | Whole photos and face crops for face detection and verification |
| `cache/privacy` | Google (Gemini API, `GEMINI_API_KEY`; the paid tier only if the operator has confirmed billing on its project, the code does not check: `privacy._ambiguous_cloud_verdict`) | Only with `FACE_VERIFY_CLOUD_AMBIGUOUS=true` and `FACE_VERIFY_CLOUD=false` | The face crops the local check cannot tell from art, in art-like photos; never the whole photo |
| `cache/privacy` | None | Default (`FACE_VERIFY_CLOUD=false`) | Nothing from the face check: its detection, verification and blur run locally. The blurred copies are what the scene plan sends (next rows) |
| `assets/**` | Wikimedia Commons and museum APIs (sources), the publishing platforms (blurred frames in the published video) | When a topic is fetched or a video is published | Search queries; the published video |
| `assets/**` | Google (Gemini API, unpaid tier, `GEMINI_FREE_API_KEY`) | Every topic fetch and every run: the pool review always, the other picture checks by their settings | Whole photos before the blur (pool review, picture check), crops, blurred stills and rendered frames, with archive captions; see "What leaves the machine besides the face check" |
| `assets/**` | Google (Gemini API, billed `GEMINI_API_KEY`) | When the unpaid key refuses or is overloaded and the monthly cap allows; always for an illustration request | The same pictures; reference photos for an illustration |
| `assets/**` | Anthropic Claude; OpenAI | Only with `CLAUDE_FALLBACK=true` / `OPENAI_FALLBACK=true` (both off by default), or `SCRIPT_ENGINE=claude` | The pictures of a call the tiers before could not answer |
| `assets/**` | Kling | With `KLING_API_KEY` set and `MOTION_MAX_CLIPS` above 0 | The opening still |
| `assets/**` | Telegram | Every review; each `/photos` review of a topic's pool | The review video, cover and cards sent to the operator's chat; for `/photos`, a contact sheet of the pool's photos as fetched, not blurred (`src/control.py:3287-3312`) |
| `audit_log` | Google (Gemini API, unpaid tier first, then the billed key within its cap); Groq with `GROQ_LIGHT_FALLBACK=true`; Anthropic Claude on `SCRIPT_ENGINE=claude` | Each `/ask` and `/issue`; each Regenerate with typed words (there also Claude and OpenAI when their fallbacks are on) | The operator's typed question or report; for `/ask`, the run's or studio's records with it; the words typed with a Regenerate, in the next run's writer or scene-plan prompt |

## 4. Deletion

| Store | How to delete | On request from a person |
|---|---|---|
| `audit_log` | Automatic after 90 days; at once: `DELETE FROM audit_log WHERE user_id = ?` | Delete their rows by Telegram user id |
| `audience_*` | Automatic per the retention above; at once: `DELETE FROM audience_metrics WHERE run_id = ?` (and the other two tables) | Not applicable: no viewer data is stored |
| `cache/privacy` | Delete the folder; it is rebuilt from `assets/` on the next run | Delete the folder, then remove the source photo from `assets/` |
| `assets/**` | Remove the photo and its `credits.json` record, or the topic folder | Remove the photo and re-render any unpublished run that used it; a published video is taken down on the platforms |
