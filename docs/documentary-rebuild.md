# 16:9 documentary: work in progress

**Status (2026-10-23):** paused in production and being rebuilt in development. Reels, and their
YouTube Shorts, are what the channel publishes in the meantime.

## How the pause works

The formats that run are set in `.env`, not in code:

| Setting | Values | Production | Development |
|---|---|---|---|
| `VIDEO_FORMATS` | `reel`, `documentary` or `reel,documentary` (default `reel`) | `reel` (leave unset or set it to `reel`) | `reel,documentary` |
| `YOUTUBE_SHORTS` | `true` / `false` (default `true` since QF-83) | on (an explicit `false` turns it off) | `true` |
| `DOC_TARGET_MINUTES` | minutes (default `8.0`, the mid-roll length): preferred whenever the supply allows it | default | default |
| `DOC_FLOOR_MINUTES` | minutes (default `4.0`): under it the topic stays Reel-only | default | default |
| `DOC_MAX_MINUTES` | minutes (default `12.0`): the cap | default | default |
| `YOUTUBE_SHORTS_PRIVACY` | `public`, `unlisted`, `private` (default `YOUTUBE_PRIVACY`) | `unlisted` to start | `unlisted` |

The documentary's length is adaptive (operator ruling 2026-12-20, `src/documentary_length.py`): the least of the cap,
what its deep fact sheet's facts support and what its pictures can show (approved photos, the planned graphics, and
approved archive film once the 16:9 cut shows it), never padded. A documentary under the target says on its progress
card why and what would reach it ("4:40, limited by pictures: 8:00 needs 26 more photos"). Topics with a deep fact sheet
are documentary candidates: one candidate a night has its photo refresh aim at the photos the target needs, and one
has its archive film searched for (each once per refresh period; film waits in `footage/pending/` for the operator),
only from the daemon with `COMMONS_CONTACT` set, and Wikimedia's HTTP 429 stops the search (rc88). That intake
downloads originals, at most 40 a night (renditions are the fetcher row's decision, for every fetch); asks Europeana
only with `EUROPEANA_KEY_KIND=project`; starts by two hours before the daily run (05:00 for 07:00), each pass only if
its fetch and review end before the run; is skipped, said once, when the disk holds less than the pre-flight minimum
plus one night's caps (40 downloads at `COMMONS_DOWNLOAD_MAX_MB`, the 500 MB film cap and one film); and holds at most
2 films (500 MB) waiting per topic. A Wikimedia 429's hold (its Retry-After whole) is kept in the database and held
by every process started through `main.py` (the daemon, its Telegram Fetch, every run) and by the photo fetch script.
The operator's one-off scripts (`download_validation_assets.py`, `recheck_pd_bases.py`, `seed_anniversaries.py`,
`tools/stress/realism.py`) keep only their own in-process hold. A run decides
on pictures first: when they cannot reach the floor, no deep sheet is built.

**Not started anywhere yet.** A topic becomes a documentary candidate only with a deep fact sheet, and no deep sheet is
built until its pictures reach the floor (29 usable photos at 3 graphics) while the Reel's intake stops a pool at 24.
So the nightly photo and film intake cannot start on any host (production or development) until deep sheets are built
in the nightly prebuild (lander ruling Q4: priced to the operator first, not enabled). A deep sheet already on disk
(valid 60 days) or the operator's own uploads are the only ways in until then. The photo screens show "documentary: N
of M photos". Its acts scale with its length: 3 at 4:00, 5 at 8:00, 8 at 12:00.

- A format not listed in `VIDEO_FORMATS` is declined on every route before anything is spent: the
  Telegram queue (its "Reel + 16:9 documentary" button is hidden, and an older copy of the button
  starts nothing), `main.py run --format deep-dive|dual`, and any direct call to `produce_deep_dive`.
- The daemon's daily run asks for every format and is narrowed to `VIDEO_FORMATS`. With `reel` it makes
  a Reel, exactly as before. With both, it makes a Reel and then its documentary.
- A Short is a separate upload, made after the Reel's Facebook and Instagram post (or simulated in a dry
  run). It is recorded as channel `youtube-shorts`, and its outcome never changes the Reel's.

Re-enable the documentary in production only after the acceptance criteria below are met and the
operator approves it. That means adding `documentary` to production's `VIDEO_FORMATS` through the
normal promotion procedure (`docs/deployment.md`).

## Goal

A documentary of 4–12 minutes, 8 preferred (`DOC_FLOOR_MINUTES` to `DOC_MAX_MINUTES`, `DOC_TARGET_MINUTES`;
operator ruling 2026-12-20: as long as its facts and pictures support, never padded) that:
- hooks in its first 30 seconds;
- keeps viewers watching (chapters, each act with a turn or question, no static stretches);
- starts conversation (a sourced open question, pinned first comment);
- qualifies for the YouTube Partner Program. Each video must add clear original value, so it is not
  "inauthentic" (mass-produced or templated) content.

## Where it stands (Richat test run, 2026-10-23)

What works:
- Every act is fact-checked and rewritten up to 3 times.
- A progress card and a failure card.
- Mastering at −14 LUFS.
- QA scored it 100/100.
- Captions in SRT and VTT.
- A YouTube upload with the synthetic-media disclosure.

What falls short:
1. **Length:** 3 min 16 s. Mid-roll ads need 8 minutes or more; the target is 8–15.
2. **Pictures:** 21 shots of about 9 s each from 20 Commons stills with slow zooms. It reads as a
   narrated slideshow.
3. **Scene matching:** the step that matches pictures to the narration can fail. On free-quota
   exhaustion, or a billed vision timeout, the photos fall back to file order and no longer follow the
   narration. It should degrade to text-only matching (photo captions against the narration), not to
   filename order.
4. **Original graphics:** one (a locator map). A flagship needs one or more per act: timeline, scale
   comparison, cross-section or diagram, labelled photo callouts. These are the clearest originality
   signal for the Partner Program.
5. **Motion:** add 2.5D parallax on suitable photos, licensed archive footage where it exists, and
   act-transition sequences.
6. **Voice:** a licensed, more expressive voice with pacing changes by act.
7. **Structure:** a cold open, a chapter card per act, a mid-video re-hook, and an end screen with a
   subscribe prompt and a linked Reel or Short.
8. **Thumbnail:** one 16:9 image. YouTube's "Test & Compare" (up to 3 thumbnails) works only in YouTube
   Studio, so 3 strong 16:9 options are made for manual testing.
9. **Topic-specific code left over:** Derinkuyu-specific fallback act titles in
   `generate_deep_dive._build_fallback`.

Rejected for now: an AI-generated on-camera presenter (avatar). It costs money per minute, needs the
synthetic-content disclosure, and is a pattern YouTube's reviewers associate with mass-produced
channels. It also doesn't fix gaps 2–4, which are the real reasons the video feels static.

## Acceptance criteria (for re-enabling in production)

- 4–12 minutes of narration as its supply allows, 8 preferred (lander ruling Q5, 2026-12-20), with its acts scaled
  to the length (3–8). Every factual sentence is still traced to the fact sheet, as now.
- At least one original graphic per act. No still shown longer than 12 seconds without motion.
- A scene plan that follows the narration even when the vision model is unavailable.
- An operator review of three consecutive dev documentaries on different topics, all approved without
  edits.
- A simulated YouTube publish, then one unlisted real upload, approved explicitly.
