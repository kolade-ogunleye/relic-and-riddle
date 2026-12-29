# Verified sources (policy, licences, pricing)

Checked 2026-10-12 against the official pages below. Re-check before relying on anything
older than about 6 months; `main.py policy` watches Meta's policies weekly.

## Meta: original content guidelines (Facebook)
https://www.facebook.com/business/help/262834734651607 (read in a browser; the page is script-rendered)

- Original: content "filmed or created by the publisher", or that the publisher has the rights to publish first.
- Third-party material can still be recommended when the publisher "meaningfully enhance[s] the content with additional educational, critical, or entertainment value". Their example: "selectively interspersing third-party clips ... showcasing relevant historical examples to add evidence for your narrative, so long as original commentary remains the focus".
- These count as *unoriginal* ("minor editorialization"):
  - borders, logos or watermarks
  - only an on-screen caption or title
  - background music
  - speed changes
  - subtitle transcripts
  - "simply describing (in text, on-screen, via voiceover or in the description) what happens in a photo or video with no other meaningful additions"
  - "basic compilations ... without adding your own narrative or new information"
  - intros or outros
- Penalties: reduced distribution, limited or lost recommendations, limited or lost monetization.

**What this means for us**
- **Our format qualifies only through its narrative.** The researched narration is the original layer: it must add information and context the pictures don't show, not describe them, and it must stay the focus from start to finish.
- **Footage and images are evidence for the narrative,** never a compilation on their own. Captions, music and borders add nothing towards originality.
- **Elements we create ourselves strengthen the case most.** Examples: maps, timelines and scale diagrams, which count as "created by the publisher".

## Pexels: retired, not used
> Footage scrapers and link downloads were removed on 2026-10-19 (eb23e470): footage is the operator's own clips
> and archive film (`src/archive_film.py`). Kept for the record only.

- Licence: https://www.pexels.com/license/
  - Videos are free to use and modify, including on social media; attribution is not required.
  - Not allowed: identifiable people shown in a bad light or offensively; implied endorsement; use in trademarks; redistribution on stock or wallpaper sites.
- API: https://www.pexels.com/api/documentation/
  - "show a prominent link to Pexels" when using the API, and "always credit our photographers when possible".
  - Limits: 200 requests per hour and 20,000 per month; working around them leads to termination.
  - Video search: `GET https://api.pexels.com/v1/videos/search` (`query`, `orientation`, `size`, `per_page` up to 80). `video_files[]` has `width/height/quality/link/fps`; `user.name/url` is the videographer.
- **For us:** credit "Footage: Pexels / <videographer>" in the caption whenever a Pexels clip is used.

## Pixabay: retired, not used
> Removed with the Pexels scraper on 2026-10-19 (eb23e470). Kept for the record only.

- Licence: https://pixabay.com/service/license-summary/
  - Free use, no attribution required, modification allowed.
  - Not allowed: standalone redistribution; immoral or illegal use; "misleading or deceptive" use; trademarks.
- API: https://pixabay.com/api/docs/
  - Show users where results come from.
  - Cache responses for 24 hours.
  - No permanent hotlinking; download instead.
  - Limit: 100 requests per 60 seconds.
  - Video search: `GET https://pixabay.com/api/videos/`, with renditions `large` (often 3840×2160, empty if unavailable), `medium`, `small` and `tiny`.
- **For us:**
  - The "misleading" clause backs the rule that a clip may only illustrate the specific site it actually shows.
  - Credit "Footage: Pixabay / <user>".

## NASA
https://www.nasa.gov/nasa-brand-center/images-and-media/
- NASA media "generally are not subject to copyright in the United States".
- The NASA insignia and logotype are *not* public domain, and nothing may imply NASA endorsement.
- Third-party material inside NASA media is not covered; clear it with the rights holder.
- **For us:** use only NASA-produced items. Skip any with logos or third-party credits. NASA is not searched since
  rc92 (one picture found in 94 searches); a photo already held keeps its rights record.

## Picture and film sources (rc92, 2026-12-24)
Measured over 60 development and 34 production episodes, 17 topic fetches and 77 line searches
(`docs/reviews/rc92-sources-2026-12-24/README.md`).
- **Wikimedia Commons** leads. **The Met** (CC0 objects, no key) is asked for what Commons leaves short.
- **Internet Archive** film: only from the film sheet's Find film, never on its own.
- **Removed:** Library of Congress (every search met a bot challenge), Art Institute of Chicago (never on; its pictures
  are too small), Openverse pictures with the Flickr check (all its pictures were Commons files), Europeana (a personal
  key's terms do not cover production), Smithsonian, NASA. No episode used a picture of their own. A picture already
  held from one of them keeps its licence, credit and checks (`tests/test_removed_sources.py`).
- Openverse **music** (`scripts/fetch_music.py`) is a separate tool, run by hand.
- **OpenAlex** (scholarly abstracts, no key): a refusal for load is logged and its wait respected
  (`src/free_evidence.py`).

## US National Archives catalogue (rc104, off by default)
https://catalog.archives.gov/ (`src/national_archives.py`, source name `nara`, setting `NATIONAL_ARCHIVES_ENABLED`)

- Built from answers saved by hand on 2026-12-28 (285 searches, 3,376 records read); no request was made while it was built.
  **Before it is switched on anywhere, run the live checks in `docs/reviews/rc104-national-archives-2026-12-29/README.md`** and
  read the Archives' own pages on reuse and on automated access: neither was opened for this build.
- Search: `GET /proxy/records/search` with `q`, `levelOfDescription=item`,
  `typeOfMaterials=Photographs and other Graphic Materials`, `availableOnline=true`, `limit=20`. No key. One request
  a search: the answer carries each record whole.
- Each record states a use restriction. In the saved answers: Unrestricted 2,830, Restricted - Possibly 433,
  Undetermined 69, Restricted - Fully 35, Restricted - Partly 8, none stated 1. Every unrestricted record stated the
  status and nothing else.
- **A record group says where a picture is kept, not who made it** (review of 2026-12-29). Agencies filed newspaper
  cartoons, studio prints, a committee's or an ally's photographs and their own posters in their records, and the
  catalogue marks those "Unrestricted" too. So a record is taken only when all of this holds:
  - a single photograph (an item, of the type photographs and no other) whose use and access are both "Unrestricted",
    in a federal record group;
  - its series is one of the 35 in `AGENCY_SERIES`: series read, in the saved records, as an agency's own photography
    of its own work. Every other series is refused, known or not. The catalogue's own description of each series
    was not opened; the reading is from titles, the unit that made the series and what its records say;
  - the file it sits in names no other origin (`OTHER_ORIGIN`: unofficial, collection, cartoon, poster, British,
    captured, committee, donated, company and their kin);
  - everyone it names as a contributor is its photographer (`CONTRIBUTOR_TYPES`: of 619 contributors in the saved
    records 574 are photographers; an artist, a publisher, an author and the rest refuse the record), and a
    photographer that is an organisation is a federal department;
  - its stock is a photograph's (`PHOTO_MEDIA`: print, negative, slide, transparency, or a digital photograph's disk
    or tape; a poster is a "Photomechanical Print", a cartoon "Paper") and its title does not call it a poster, a
    cartoon, a map, a drawing or the like (`DRAWN`). Photographs only, for now: a federal poster is refused too;
  - it is not dated more than 20 years before its series begins (a copy of an earlier picture), its own text names
    nobody else's claim and does not say its photographer is unknown;
  - it has a JPEG on catalog.archives.gov. A record with a TIFF alone is refused for now: no catalogue TIFF has
    been decoded here.
- **Refused besides:** every other status, a record with no statement, a file unit, a text record, a GIF or PDF, and a
  donated or presidential-library collection even when it is marked unrestricted (the catalogue does not say there who
  made the picture; about a quarter of the saved records, the White House Photo Office among them).
- **Measured over all 7,078 saved records** (2026-12-29): the rules before the review took 1,593, these take 517. The
  list of series refuses 840 of the difference, a TIFF alone 189, and the other rules 47. A list of words alone
  would have left 1,449 in, the Soil Conservation Service's print by a town photographer and the Signal Corps' copies
  of press and allied pictures among them: no word in their records marks them.
- **The cost:** a search reaches the whole catalogue and only these series pass, so most topics get nothing from it.
  A series is added to the list only after its records have been read as these were.
- **Size:** the size a record declares is not trusted (a third declare the placeholder 1234 or nothing): it can only
  refuse a file early. The cap that holds is the shared download's (`COMMONS_DOWNLOAD_MAX_MB`, counted as read).
- **Credit and rights record:** the record's page (`https://catalog.archives.gov/id/<identifier>`), the identifier and
  record group in the title, licence `PD-USGov`, and the basis "US federal work, 17 U.S.C. 105" with the series it
  rests on. The credit names the photographer(s) the record names, else "U.S. National Archives": never the agency a
  picture is filed under, which the catalogue does not state as its author.
- **Manners:** the client's name and purpose, no contact (the contact goes only where a policy asks for it); two
  seconds between searches; answers over 8 MB are not read; pictures pass the same download guards and size cap as
  every picture. A 429 stops the source at once and holds it (`commons.STOP_AT_429`): nothing is waited out or asked
  another way.
- A plain title search fills few topics that are not American (2 of 40 measured on 2026-12-28): it is asked only for
  what Commons leaves short, and only the keywords that name the subject admit a picture, as for The Met.

## ElevenLabs
https://elevenlabs.io/pricing
- **Free:** 10k credits, Voice Design and music, but **no commercial licence** and no music commercial use.
- **Starter:** 30k credits. Adds the commercial licence, instant voice cloning and music commercial use; Voice Design is included. The FAQ says $6/mo; the card showed a first-month promo.
- **Creator:** 121k credits, adds professional voice cloning. FAQ $22/mo.
- **For us:** narration on the Free plan is not licensed for monetized posting. Starter is required before launch (Azure Speech's free F0 tier is not a licensed alternative: its Product Terms give commercial output rights to the paid tier only; QF-127). A *designed* voice avoids any cloning-consent question.

## Voice licences (checked 2026-11-14, QF-127)
The table in `src/voice_licence.py` records, per provider and tier, whether a narration may be used commercially. Each entry and where it comes from (all pages read on 2026-11-14):
- **ElevenLabs, which plans are paid:** https://elevenlabs.io/pricing lists Free, Starter, Creator, Pro, Scale, Business and Enterprise. "Commercial License" is listed on Starter; each later plan is "Everything in" the one before, "plus". The table's allow-list is those six paid names (Starter, Creator, Pro, Scale, Business, Enterprise), the two API tier ids below, and nothing else: a plan name it does not know is not licensed until its source is added here.
- **ElevenLabs, the API's tier ids:** the table lists what the API answers as `tier`, which is an id, not always the marketing name. The pricing page's own plan buttons (https://elevenlabs.io/pricing, read 2026-11-14) link to `https://elevenlabs.io/app/subscription/creative?tier=<id>&billing_period=monthly_period` with `tier=starter` (Choose Starter), `tier=creator` (Choose Creator), `tier=pro` (Choose Pro), `tier=growing_business` (Choose Scale) and `tier=scale_2024_08_10` (Choose Business); Enterprise links to contact sales and the Free plan's button carries no tier. So `growing_business` (Scale) and `scale_2024_08_10` (Business) are licensed as the paid plans they are. Nobody read a live account on those plans; an id the table does not hold is still not licensed.
- **ElevenLabs, who may use it commercially:** https://elevenlabs.io/terms-of-use ("Last Updated: 09 October 2026"), section 1(c): a free user "may only use the Services for non-commercial purposes"; a paid user "may use the Services for commercial purposes". The terms do not say what happens to a take's rights after a paid plan ends; a take made on a paid plan is treated as licensed (the usual reading, not a quoted one).
- **ElevenLabs, what the API reports:** https://elevenlabs.io/docs/api-reference/user/subscription/get (GET /v1/user/subscription): `tier` is a string with no list of values (example "starter"); `status` is one of trialing, active, incomplete, past_due, free, free_disabled. The engine reads both, trimmed and lower case. Only `active` counts as paid: a trial, an unfinished or failed payment (section 6(a) of the terms lets ElevenLabs suspend access until payment is received) and the free states are not, and an answer without a status is not. This is the cautious reading; the API reference does not define the states further.
- **Azure Speech:** Microsoft Product Terms, Microsoft Azure, Service Specific Terms, "Text-to-Speech (TTS) Services" (https://www.microsoft.com/licensing/terms/productoffering/MicrosoftAzure/MCA; the section loads only in a browser): "For Customers of the paid tier TTS Service only, Customer may use the audio output of prebuilt neural voices generated using the TTS Service, including for commercial purposes." So the free F0 tier is not licensed. The paid Standard tier S0 is, for prebuilt neural voices only (`NARRATOR_VOICE` is one; a custom voice has other terms), and only when the operator declares it with `AZURE_SPEECH_TIER=S0` after checking the resource in the Azure portal.
- **edge-tts:** an unofficial client of Microsoft Edge's read-aloud service. No Microsoft page grants output rights for it, so it is never licensed: test runs only.

## Film clips under CC BY-SA: never used (ruling, 2026-12-25)
- ZDF's leaflet on its Creative Commons clips says a new work made with a CC BY-SA 4.0 clip must be published under CC BY-SA
  4.0 (https://presseportal.zdf.de/fileadmin/zdf_upload/Wissenswertes/210114_creative-commons-clips.pdf). That covers the
  whole video, sound included, and our voice, music and sound effects cannot go out under it.
- So `footage.clip_licence_problem` refuses such a clip and says why; no setting allows one. CC BY 4.0 clips can be used,
  with the makers always named.

## Google Veo 3.1 (Gemini API): retired, not used
> Removed from the pipeline on 2026-10-20: Google shuts down the Veo 3.1 Preview models on
> 2026-10-22. Kept as a record of what was checked.
https://ai.google.dev/gemini-api/docs/pricing
- Prices per second, with audio by default; there is no free tier:

  | Model | 720p | 1080p | 4K |
  |---|---|---|---|
  | Standard | $0.40 | $0.40 | $0.60 |
  | Fast | $0.10 | $0.12 | $0.30 |
  | Lite | $0.05 | $0.08 | not supported |

- **For us:** the motion A/B compares Lite vs Fast (vs Standard). We strip the generated audio ourselves.

## Upload-Post
- Plans: https://www.upload-post.com/pricing-comparison
  - Free: 10 uploads per month.
  - Basic: $24/mo, or $16/mo billed annually. Unlimited, within platform caps.
- Limits: https://docs.upload-post.com/guides/limit-of-uploads/
  - Instagram: 50 posts per 24 hours; Facebook: 25 per 24 hours. Only successful publishes count.
  - **It flags duplicate or similar content within 48 hours per account and network.**
- **For us:** a topic's carousel must not reuse the Reel's caption, and must go out at least 48 hours after that Reel.

## Map and graphics data
- Natural Earth (https://www.naturalearthdata.com/about/terms-of-use/): "All versions of Natural Earth
  raster + vector map data ... are in the public domain"; commercial use invited; "Crediting the
  authors is unnecessary". We use 1:50m admin-0 countries v5.1.2 (`scripts/fetch_geodata.py`) and the
  shaded relief raster SR_HR (1:10m) or SR_50M (1:50m) from naciscdn.org (`scripts/fetch_relief.py`),
  the 1:10m marine polygons (`ne_10m_geography_marine_polys`, `scripts/fetch_marine.py`: the seas the maps
  name, each only inside its own polygon: its rings densified to 1-degree edges and the North/South Atlantic and
  Pacific split at the equator, as the IHO divides them), the 1:50m Antarctic ice shelves (`ne_50m_antarctic_ice_shelves_polys`,
  `scripts/fetch_marine.py`: drawn as Antarctica's ground) and the 1:10m admin-0 map subunits
  (`ne_10m_admin_0_map_subunits`, `scripts/fetch_geodata.py --10m`: the locator close-up's land, grouped into
  the entities a map names: an admin-0 country, a map unit with its own ISO code such as Tokelau, or a
  dependency's part lying apart from the rest such as Ascension or Tristan da Cunha; the site's home is the entity
  whose polygon holds it, named by its own name field written out, accents folded), all from naciscdn.org.
- Wikidata (https://www.wikidata.org/wiki/Wikidata:Licensing): structured data is CC0. Coordinates
  (P625) are accepted only inside the topic's country (src/geo.py). API etiquette
  (https://www.mediawiki.org/wiki/API:Etiquette): identifying User-Agent, serial requests, maxlag, cache.
- Wikimedia maxlag and query-service lag (source health audit and lander ruling, 2026-12-07; `src/commons.py`
  `_get`, the one client every Wikimedia action API call goes through: Commons, Wikidata, Wikipedia):
  - **What.** Every call carries `maxlag` (5 s; a batch script may ask a longer one). Manual:Maxlag_parameter says
    non-interactive tasks should always send it, and we do: maxlag is never dropped from a first request.
  - **The exception.** Wikidata adds the Wikidata Query Service (WDQS) updater's lag to the value maxlag compares
    with. Its refusal then reads `{"error": {"code": "maxlag", "type": "wikibase-queryservice", "lag": ...}}`. On
    2026-12-07 that lag stood at about 1250 s (about 21 h behind), so every Wikidata read was refused, and the
    refusals were swallowed: photo licences lost their death-year basis, maps lost their geocoding.
  - **Why reads are asked once more without maxlag.** That lag measures how far the query service's copy trails the
    edits; it says nothing about the database replicas a `wbgetentities`, `wbsearchentities` or `action=query` read
    is served from, and a read adds nothing to the updater's backlog. So a refusal of exactly that type is asked once
    more, without maxlag, still serial, paced and with the contact User-Agent. Any other lag type (database lag) is
    waited out as before (Retry-After, bounded) and never re-asked without maxlag. Each refusal is logged once per
    run at INFO with its type and lag.
  - **No write calls exist.** The project makes no edit, upload, login or `wbedit*` call to any Wikimedia host (no
    POST at all): the exception covers reads only, and must not be extended to a write if one is ever added.
- Scale-graphic references (data/reference_facts.json): Statue of Liberty 305 ft 1 in ground to torch
  (U.S. National Park Service), drawn from an NPS public-domain photo cut-out
  (data/comparators/statue_of_liberty.png and its .rights.json: NPGallery asset, licence verbatim, credit
  "Photo: National Park Service (public domain)"); Great Pyramid original height 146.5 m (Egypt's Ministry of
  Tourism and Antiquities); Mount Rushmore head 60 ft (NPS), drawn from an NPS public-domain photo cut-out of
  Washington's head (data/comparators/mount_rushmore_washington.png and its .rights.json; the carving's 1941
  registration was not renewed); U.S. adult man 5 ft 9 in (CDC).
  Elizabeth Tower was dropped (rc85 comparators, 2026-12-20).

## Local model files (checked 2026-11-15, QF-136)
The visual critic (src/visual_critic.py) reads one face model, and its text checks shape the
bundled fonts (fonts/, licences in fonts/licenses) with Pillow's raqm layout.
- YuNet face detector, `tools/yunet.onnx` (visual critic): opencv_zoo
  `models/face_detection_yunet/face_detection_yunet_2023mar.onnx`
  (https://github.com/opencv/opencv_zoo/tree/main/models/face_detection_yunet), MIT License ("Copyright (c) 2020
  Shiqi Yu", the folder's LICENSE file). sha256 `8f2383e4dd3cfbb4553ea8718107fc0423210dc964f9f4280604804ed2552fa4`,
  232,589 bytes: the same oid and size as the repository's Git LFS pointer for that file (read 2026-11-15). The
  file is not committed (tools/ is gitignored); tests that need it say so and skip where it is absent.

## AI motion APIs (src/motion.py)
- Veo 3.1 (retired 2026-10-20, see above) (https://ai.google.dev/gemini-api/docs/veo): `POST .../v1beta/models/<model>:predictLongRunning`
  with `x-goog-api-key`; poll `GET .../v1beta/<operation>` until `done`; video at
  `response.generateVideoResponse.generatedSamples[0].video.uri`. Models `veo-3.1-generate-preview`,
  `veo-3.1-fast-generate-preview`, `veo-3.1-lite-generate-preview`. `9:16` allowed; 1080p requires 8 s;
  image-to-video `personGeneration` only `allow_adult`; audio always on (we strip it).
  Not confirmed from the REST page: the exact type of `durationSeconds` (number vs string). Check on first live call.
- Kling 3.0 (https://kling.ai/document-api/api/video/3-0-omni/image-to-video, read in a browser):
  `POST https://api-singapore.klingai.com/image-to-video/kling-3.0`, `Authorization: Bearer <key>`,
  `contents` [prompt, first_frame (URL or Base64)], `settings` {resolution 720p/1080p/4k, duration 3-15,
  audio native/off, multi_shot}, `options.watermark_info.enabled`; poll `GET /tasks?task_ids=<id>`;
  video at `data[0].outputs[type=video].url` (cleared after 30 days).
- Runway (https://docs.dev.runwayml.com): `POST https://api.dev.runwayml.com/v1/image_to_video`,
  `X-Runway-Version: 2024-11-06`, model `gen4.5`. Vertical ratio values and the task response for
  video weren't shown in the docs read on 2026-10-12, so Runway isn't wired yet (no guessed APIs).
- Local Wan 2.2 TI2V-5B (Apache-2.0): not installed; needs roughly 25-30 GB of model downloads plus
  PyTorch. Waiting for the user's OK.

## Gemini API (checked 2026-10-12 with the project's key)
- https://ai.google.dev/gemini-api/docs/pricing: Gemini 3.8 Flash input/output are free on the free tier, but
  "Grounding with Google Search" is "Not available" there. Paid tier: 5,000 free grounded search requests per
  month (shared across Gemini 3+ models), then $14 per 1,000. Veo has no free tier.
- Gemini 2.5 Flash (the last model with free-tier grounding) returns "no longer available to new users" for this key.
- So the Gemini fact-check fallback and Veo both need billing enabled on the key's Google Cloud project.

## Captions, hashtags and titles (checked 2026-10-12)
- Instagram caps hashtags at 5 per post and Reel (rolling out; reported by Social Media Today and others
  quoting Instagram's @creators announcement; Instagram says generic tags like #reels/#explore don't help
  and may hurt). We use 3-5 specific tags and none in the first comment.
- Instagram caption: 2,200 characters; about the first 125 show before "more" (we keep the first line within 125).
- Upload-Post (https://docs.upload-post.com/api/upload-video/): Instagram caption = `instagram_title`
  (falls back to `title`); Facebook Reel title = `facebook_title` (falls back to `title`; max 255 chars per
  https://docs.upload-post.com/resources/character-limits/), text = `facebook_description`. AI labels:
  `is_ai_generated` (Instagram) and `facebook_is_ai_generated` (Facebook).
- Carousels: 1080x1350 (4:5) — the tallest ratio Meta's content-publishing API has accepted for feed images
  (4:5 to 1.91:1); Instagram's app reportedly also accepts 3:4, not relied on for API posting.

## Using AI subscriptions instead of APIs (checked 2026-10-12)
- Anthropic Consumer Terms (https://www.anthropic.com/legal/consumer-terms), section 3: users may not
  "access the Services through automated or non-human means, whether through a bot, script, or otherwise",
  "except when you are accessing our Services via an Anthropic API Key or where we otherwise explicitly
  permit it". Claude Code's docs show `claude -p` for scripts and recommend an API key for scripted/CI use
  (https://code.claude.com/docs/en/headless); Pro/Max limits are 5-hour and weekly, shared with interactive use.
- Gemini CLI: secondary sources report Google ended the consumer (AI Pro) Gemini CLI backend in June 2026.
- OpenAI's terms page could not be fetched automatically (403); not verified.
- Decision: the unattended pipeline uses API keys; subscriptions remain for interactive development.
