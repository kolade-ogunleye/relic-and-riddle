# Brief: Commons fetcher, polite and exact (source row from the r3-held-topics review, 2026-12-19)

From `REVIEW-R3-HELD-TOPICS.md` F7, F8 (pool margins) and F9 and its section 8, as the coordinator ruled them for a
later row. Not implemented on `claude/r3-held-topics` (a data-only branch). Source change, so it goes through the
normal build, independent review and release.

## Root cause (evidence)

1. **Substring exclusions.** `scripts/fetch_commons_images.py` `namesake()` (`any(x in text for x in exclude)` over
   `normalize(title + description + categories)`) matches inside words. Measured on committed descriptions:
   `sunken_city_of_heracleion` `"crete"` hits "concrete"; `wieliczka_salt_mine` `"court"` hits "Courtois" and
   "courtyard"; Monte Albán's former `"calle"` hit "so-called"; Palenque's former `"skull"` dropped the Temple of
   the Skull. Some lists rely on the substring on purpose: "worshipper" → "worshippers", "replica" → "replicas",
   "procession" → "processional".
2. **Originals, not thumbnails.** `commons.candidates` downloads the original file whenever it is 35 MB or less.
   On 2026-12-19 Wikimedia answered 429 (`Retry-After: 600`) to originals and asked clients to use its listed
   thumbnail sizes.
3. **Contactless requests are allowed.** `commons.HEADERS` leaves the contact out when `COMMONS_CONTACT` is empty,
   so the client runs without one. Wikimedia's User-Agent policy needs a contact, and clients without one "may be
   blocked without notice".
4. **Back-off per request, not per host.** `_get` gives up once `Retry-After` exceeds `max_wait`, but
   `_fetch_pass_locked`'s loop moves on to the next candidate and asks again at once (one request per candidate,
   1 s apart). Each of those also gets 429.

## Scope (Specific)

- **Whole-word namesake rule.** An exclusion matches whole words of the normalized text (word boundaries on
  letters and digits). A trailing `*` asks for a prefix (`worshipper*`, `replica*`, `procession*`). Convert every
  list in `data/topics/image_queries.json` where a prefix is meant. Any change to a list's behaviour is shown in
  the evidence table.
- **Thumbnails.** Ask for a standard Wikimedia thumbnail step: the smallest listed `iiurlwidth`/`iiurlheight`
  that still meets the fetcher's floors (`MIN_PIXELS` 1.5 MP, `MIN_HEIGHT` 1000, and a native 9:16 crop of
  `NATIVE_VERTICAL_CROP` 1350 px, about 2400 px of height). Wikimedia does not serve a step wider than the
  original, so when no listed step lies between the floor and the original's size, the fetcher takes the original
  (as it does on the essential-image path, `preserve_source`).
- **Contact required.** `commons._get` and `download_jpeg` refuse any Wikimedia request while `COMMONS_CONTACT` is
  empty. The topic is held with `fetch_held = "set COMMONS_CONTACT"`, shown by `asset_pipeline.not_ready_reason`.
  Non-Wikimedia hosts are unaffected (`PLAIN_HEADERS`). A startup or readiness line says whether a contact is set
  ("Commons contact: set" / "not set"), never its value.
- **Per-host circuit.** A 429 or 503 whose `Retry-After` is longer than the wait opens a circuit for that host
  until the given time. The pass stops with no further request to that host, and the topic's credits record
  "rate limited until HH:MM (host)". The reopening time is persisted (host state on disk, or the topic's credits)
  and read by every process: the daemon's Fetch runs in its own process (`commons.begin_run`), so an in-memory
  circuit would not survive to the next pass.
- **Truthful agent.** The agent string names the library and version actually used. No script sends another
  client's string.

## Acceptance (Measurable)

1. **Whole words.** Over all 39 topics' exclusions and every committed `assets/*/credits.json` description and
   category, and each `dry/<topic>.json` title in `docs/reviews/r3-held-topics-2026-12-19/`:
   - 0 hits where the term is inside a longer word, unless the term carries `*`;
   - "crete" ⊄ "concrete", "court" ⊄ "courtyard"/"Courtois", "calle" ⊄ "so-called";
   - every hit the current rule makes and a `*` term keeps is listed and unchanged.
   Test: a table of at least 20 (term, text, expected) cases.
2. **Thumbnails.** For a non-essential candidate, the URL that `candidates` yields is a thumbnail. Its long edge is
   one of Wikimedia's listed steps and is ≥ the floor above. Tests:
   - a mocked search of 50 files yields 0 original-file URLs outside the essential titles, apart from those whose
     original is smaller than the smallest step that meets the floor;
   - such a file (for example 2600 px tall, where the next listed step that meets the floor is wider than the
     original) yields its original URL, and is not refused.
3. **Contact.** With `COMMONS_CONTACT` empty: 0 requests reach a mocked `requests.get` for any Wikimedia host, and
   the topic records `fetch_held`. With it set: the User-Agent matches `RelicAndRiddleBot/<v> (<contact>; ...)
   python-requests/<installed version>`. The readiness line reads "set" or "not set" and never contains the
   contact's value (test with a sample contact).
4. **Back-off.** In a mocked pass of 20 candidates where the first download answers 429 with `Retry-After: 600`:
   - exactly 1 request is sent to that host;
   - the pass ends within 5 s of wall time (sleeps mocked);
   - credits record the reopening time;
   - a second pass started 1 minute later **in a new process** (the state re-read from disk, not from memory) sends
     0 requests to that host;
   - a pass started after the reopening time sends requests again.
5. **No regression.**
   - The QF-54a, QF-73, photo-pool and fetcher suites pass (`pytest -n 4` or fewer workers).
   - `lint_ratchet since --base <base>` shows no growth.
   - One development Fetch of a committed topic, run by the development bot with its contact, admits a pool
     within ±2 photos of its last committed pool. Its review then runs at the new image size, with the size
     recorded.

## Constraints (Achievable / Relevant)

- Topic-agnostic code only; data changes limited to the `*` conversions.
- No production change in this row, and no request without a contact.
- **Production readiness.** With "contact required", a production `.env` without `COMMONS_CONTACT` would hold every
  fetch after release. Agents may not read production's `.env`, so before the release the operator confirms that
  `COMMONS_CONTACT` is set there, and checks the readiness line after the restart ("Commons contact: set").
- The pool quality floors stay where they are: moving to thumbnails must not lower `MIN_PIXELS`, `MIN_HEIGHT` or
  the crop floors.
- The image-review cost is unchanged, as is its input size: thumbnails at or above the floor are what it sees today
  after resizing. Record the measured file size before and after.
- The evidence goes in `docs/reviews/<row>-<date>/`, with the list-behaviour table and the request counts from the
  mocked passes.

## Time box (Time-bound)

- Target: **the release after next** (the next release carries the held-topics data without this row).
- One builder session of 4 h or less, plus an independent review.
- If the thumbnail floor cannot be met by a listed step for more than 10 % of the current pools, stop. Report the
  measured share before changing any floor.
