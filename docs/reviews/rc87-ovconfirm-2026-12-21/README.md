# rc87 "ovconfirm": held Openverse licences are read again at their source

Builder's record. Base: `60192023` (v1.0.0-rc85). This note says what was found, what changed and what the tests
prove; it is not a review.

## Root cause

- `credits._evidence_gap` holds any record with provider `openverse` and no `license_verified_at` ("licence not
  confirmed at source"). The rule is right and is unchanged.
- `license_verified_at` was written only when a new Openverse search result was checked at its source
  (`museum_sources.openverse_search` -> `_verify_openverse_source`). A photo fetched before that check existed never
  got it, and nothing asked again: 31 photos in 4 production topics were held for good (read-only evidence,
  2026-12-21).
- Every one of those records names its Commons page by id (`https://commons.wikimedia.org/w/index.php?curid=<id>`,
  the landing link Openverse gives). `_verify_openverse_source` read a Commons page only as `/wiki/File:<title>`, so
  the same check, run again, would have refused them all.
- Two further causes were found in the code (not in the brief), each of which would have left the 31 held even with
  the page-id form read:
  1. `_verify_openverse_source` reads the file page with `commons.candidates(pages, [])`, whose `allow_sa` defaults to
     false: a CC BY-SA file is never confirmed, whatever `IMAGES_ALLOW_SHARE_ALIKE` says. The 31 records are
     CC BY-SA 4.0, 3.0 and 2.0 and CC BY 2.0.
  2. `commons.candidates` also applies a search's size floors (pixels, height, 9:16 crop width). A photo already in a
     set was sized when it was fetched; an older photo under today's floors would stay held for a reason that is not
     its rights.
- A third: a host's record is read through `credits.with_shipped_attribution`, which takes `artist`, `license` and
  `license_url` from the shipped `assets/<topic>/credits.json` for the same photo. The shipped records list these
  photos, so what the source stated would have been written to this host's record and then read back as the shipped
  (unconfirmed) values, under a confirmation that vouched for something else.

## What changed

| File | Change |
| --- | --- |
| `src/museum_sources.py` | `_commons_page_id` reads the `?curid=<id>` landing forms. `_commons_pages` is the one Commons file query (titles or page ids), through `commons._get`. `_commons_file` is the one reading of what Commons states for an exact file (`commons.candidates`, matched on the download URL). `_verify_openverse_source` uses them for both landing forms; its `/wiki/File:` behaviour and the Flickr branch are as they were. New: `unconfirmed`, `_record_confirmation`, `reconfirm_openverse` (the one re-confirm function). |
| `src/commons.py` | `candidates` takes `min_crop_width` (default `MIN_VERTICAL_CROP`, so every search is as before); the re-confirm passes 0 for the three size floors. |
| `src/credits.py` | `with_shipped_attribution`: a photo whose licence this host confirmed at its source keeps the source's `artist`, `license`, `license_url` (`SOURCE_STATED_FIELDS`) unless the shipped entry carries a confirmation too. Every other field, and every unconfirmed photo, merges as before. |
| `scripts/fetch_commons_images.py` | `reconfirm_held(topic, assets_dir)`: the job step (pool lock, `load_credits`, `reconfirm_openverse`, `save_credits`, one printed line). `main()` calls it before `fetch_topic`. |
| `src/telegram_images.py` | `fetch_images` calls `reconfirm_held` before `fetch_topic` and returns its outcome as a third value; `held_licences_text` words it. |
| `src/control.py` | The `fetchimages` result adds that one line when the set held such photos. |
| `src/asset_pipeline.py` | `_fetch` relays the child's "Held photo licences for ..." line to the pipeline log, beside the museum summary. |

Not changed: `_evidence_gap`, `rights_gap` and their wording; `MUSEUM_OPENVERSE_ENABLED`; the Flickr checks; every
other provider's search and records; review marks, hashes, file names, order; `telegram_ui` (no screen, button or
command is new).

### What a confirmation writes

For a record the source confirms: `license`, `license_url`, `artist` and `worldwide_basis` as the source states them,
then `license_verified_at` and `license_verification_source`. Two cases keep the record's own value, because the
source states nothing there: the author when the source names nobody (public domain or CC0 only: a CC BY file with no
named author is not confirmed), and the licence link when the source gives none for the same licence. A basis the
source no longer supports is removed. Title, files, hashes and review marks are not touched. A record that is not
confirmed is not touched at all, and a set with nothing confirmed is not written.

### Refusals (the record stays held, unstamped)

A request that fails, or an answer that cannot be read, stops the asking (the photos not yet answered stay held;
the fetch goes on). Otherwise: the page is gone; the page states another file than the record's `download_url`
(exact match, per record, against its own landing page); the file is not a JPEG or PNG; a CC BY licence with no named author; a source on the excluded
list; a licence `license_allowed` refuses (share-alike by the setting); a public-domain mark with no worldwide basis
(`recorded_basis_ok`).

## Where it runs (R5)

- Bot: `/photos N fetch` or the Fetch button -> `telegram_commands.PHOTO_VERBS["fetch"]` -> `control` handler
  `fetchimages` -> `telegram_images.fetch_images` (topic lock, producing check, curated search check) ->
  `fetch_commons_images.reconfirm_held` -> `fetch_commons_images.fetch_topic` -> `image_review.screen_unchecked`.
- Automatic: `asset_pipeline.ensure_pool` -> `_ensure_pool` -> `_fetch` (a child process running
  `scripts/fetch_commons_images.py --topic-id ... --out-dir ...`) -> `main()` -> `reconfirm_held` -> `fetch_topic`;
  then `_ensure_pool` reloads the set, records the fetch and calls `review_pool`, and takes readiness.

`reconfirm_held` is a step of the job beside `fetch_topic`, not inside it: `fetch_topic` is replayed by tests on
copies of the real sets with only its searches replaced (`tests/test_qf53b_real_pools.py`), and a request made inside
it would have reached Wikimedia from the suite. It runs before the search and whatever the set's size, so a full set
(20) is re-confirmed although the fetch then adds nothing. A set with no such photo is not asked, locked or written.

The automatic fetch is only made when `_ensure_pool` decides to search: never for a set the operator decided
(`reviewed_by == "operator"`), and not within `PHOTO_POOL_RETRY_HOURS` of a search that added nothing. For those sets
the bot's Fetch is the way.

## Approval (R7)

The existing rule for a set that gains a photo is `credits["reviewed"] = False` (`_fetch_pass_locked`: "new images
always need a fresh look"; `telegram_images.add_image` does the same). `reconfirm_held` applies it when at least one
photo was confirmed; `reviewed_by` is left as it is. A set with nothing confirmed keeps its approval. An approval
card drawn before is stale (`review_digest` covers the record).

Consequence for a set the vision review approved: `image_review.review_pool` leaves an unapproved set alone when it
has no unjudged photo and its fingerprint is unchanged, so such a set also waits for the operator's review. Nothing
approves it on its own.

## R -> tests

Red on the base means: run against an export of `60192023` with only the two new test files added: 57 of their 65
cases fail there and 8 pass (the guards listed under the table); all 65 pass on the branch.
`tests/test_rc87_ovconfirm.py` (A) holds the reading, `tests/test_rc87_ovconfirm_job.py` (B) the job. The one
existing test changed is `tests/test_telegram_operator_fixes.py::test_fetch_is_topic_specific_and_does_not_widen_licences`
(`fetch_images` returns a third value).

| R | Tests |
| --- | --- |
| R1 | A `test_r1_a_landing_link_by_page_id_is_read_and_holds_to_the_exact_file` (both forms; mismatched file URL) |
| R2 | A `test_r2_a_held_record_takes_what_its_source_states_and_becomes_usable`, `test_r2_without_a_confirmation_the_record_is_left_exactly_as_it_is` (deleted page, another file, not a picture, no author), `test_r2_a_file_another_page_of_the_same_request_states_confirms_nothing`, `test_r2_a_photos_size_is_not_judged_again`, `test_r2_a_public_domain_mark_is_confirmed_with_its_worldwide_basis`, `test_r2_only_held_openverse_records_are_read`, `test_r2_a_flickr_photo_is_confirmed_where_a_key_is_set` |
| R3 | A `test_r3_a_refused_licence_or_a_mark_without_a_basis_stays_held_and_unstamped` (NC, ND, all rights reserved, share-alike off, bare mark), `test_r3_the_refusals_hold_whatever_reads_the_source` |
| R4 | A `test_r4_page_ids_are_asked_fifty_to_a_request` (1, 12, 31, 50, 51, 120), `test_r4_a_failed_request_stops_the_whole_re_confirm` (the second of three batches), `test_r4_any_request_error_stops_it`, `test_r4_an_api_error_answer_stops_it`, `test_r4_an_answer_that_cannot_be_read_stops_it_and_never_fails_the_fetch`, `test_r4_the_request_is_commons_get_with_its_contact_maxlag_and_retry_after`, `test_r4_a_flickr_failure_stops_it_too` |
| R5 | B `test_r5_the_bots_fetch_re_confirms_first_even_when_the_set_is_full`, `test_r5_the_automatic_fetch_re_confirms_before_its_search`, `test_r5_the_pipeline_log_carries_the_automatic_fetchs_line`, `test_r5_a_set_without_a_held_photo_is_not_asked_locked_or_written`, `test_r5_a_set_whose_record_cannot_be_read_is_left_to_the_fetch` |
| R6 | B `test_r6_the_result_line_in_plain_words`, `test_r6_the_fetch_result_tells_the_operator_only_when_there_were_held_photos` |
| R7 | B `test_r7_a_set_with_a_photo_confirmed_waits_for_review_like_a_set_that_gained_one`, `test_r7_a_set_with_nothing_confirmed_keeps_its_approval` |
| R8 | B `test_r8_the_confirmation_goes_to_this_hosts_record_and_reads_back_as_the_sources`, `test_r8_a_shipped_entry_confirmed_at_its_source_still_corrects_the_credit`, `test_r8_a_failed_write_leaves_the_old_record` |
| R9 | B `test_r9_a_second_run_asks_nothing_and_changes_no_file`; A `test_r9_only_the_photos_still_held_are_asked_again` |
| Downstream | B `test_the_count_the_sheet_the_caption_credit_and_the_ledger_read_the_confirmed_record` |

Guards that are green on the base too, by design (they say what must not change): A
`test_r1_any_other_link_names_no_page_and_asks_nothing` (6 links), `test_r1_a_search_still_answers_none_when_the_request_fails`,
`test_a_search_reads_size_and_share_alike_as_before[by title]`.

## Measurements

Requests to Commons for one topic's held photos (counted in `test_r4_page_ids_are_asked_fifty_to_a_request`; every
photo's landing link by page id, none public domain):

| Held photos | Requests |
| --- | --- |
| 1 | 1 |
| 12 | 1 |
| 31 | 1 |
| 50 | 1 |
| 51 | 2 |
| 120 | 3 |

Added to that: one request for each page that carries a public-domain mark (its templates and categories, which the
batch does not ask for: 50 file pages' templates do not fit one answer), and whatever `image_rights.commons_basis`
asks for a life-term basis, as for any Commons photo. A Commons page named by title, and a Flickr photo, are asked
one at a time as a new search asks them (one request, and two). A second run asks nothing for a confirmed photo; a
photo still held is asked again at each fetch of its topic (one request per topic).

The shipped record of the topic with the most such photos (13 held, all by page id), with a stand-in source that
states what each record states: 1 request, 13 confirmed, usable photos by `image_review.readiness` 0 -> 13, "held
back for rights" 13 -> 0. No request was made for this; it shows the request count and the downstream count on the
real record shape, not what Commons says today.

## Downstream and timing

Every reader goes through `credits.load_credits` / `credits.pool_record`, which read this host's record, a file
`host_state.write_json` replaces whole (`os.replace` of a flushed, synced temporary file): a reader sees the record
before or after, never part of it. The writer holds `credits.pool_lock`, as the fetch does.

| Consumer | Function | When on production |
| --- | --- | --- |
| The fetch job's own count | `telegram_images.fetch_images` -> `fetch_topic` (`load_credits`), after `reconfirm_held` returned | in the job |
| Readiness, the run's pre-check, the queue | `asset_pipeline.pool_readiness` / `not_ready_reason` -> `image_review.readiness` -> `usable_photos` -> `credits.rights_gap` | each screen draw; each run start and the nightly pass (`ensure_pool`) |
| The photo sheet | `control.review_caption` (the held line, "A video can use N", the licences line by `credits.needs_attribution`) | when the sheet is opened |
| The video's photos | `scene_planner` and `visual_engine` (`usable_photos`, `rights_gap`) | at render |
| Caption credits | `credits.caption_credit_line`, `credits.asset_attribution` (author by `author_name`) | at render, into the run's payload |
| Provenance ledger | `credits.generate_provenance_ledger` (`rights_status` by `rights_gap`; records `license_verified_at`) | at render, into the run's folder |
| Posting | the run's ledger; `credits.withdrawn_credit` reads today's record for licence and excluded source only | at post time |

The downstream test drives the count, the sheet, the caption credit and the ledger on one set before and after.

## Not proven

- Nothing here asked Wikimedia, Openverse or Flickr. The fixtures have the action API's shape for a page-id query as
  the existing `/wiki/File:` test has it (pages keyed by id, `imageinfo` with `extmetadata`, a missing page as
  `{"pageid": n, "missing": ""}`); that Commons answers the 31 real page ids this way, and that each `download_url`
  equals the API's `url` character for character (percent-encoding included), is for the one live confirmation.
- Whether production has `IMAGES_ALLOW_SHARE_ALIKE` on. The evidence implies it (the CC BY-SA records are held for
  "licence not confirmed at source", which `_evidence_gap` reaches only after `license_allowed` passes); with it off
  they stay held, for "licence not accepted".
- A batch answer the API cuts short (its `continue`) is not followed: a page that came back without `imageinfo`
  stays held. 50 pages of `imageinfo` are far below the API's answer size limit; not measured live.
- A failed lookup inside `image_rights.commons_basis` (a public-domain file's creator or death year) fails that file
  closed, as for any Commons photo, without stopping the re-confirm: those lookups do not report a failure upward.
- Photos in `diversity_reserve` or `rejected_by_review` are not asked; a reserve photo a later fetch brings back into
  the set is asked at the fetch after that.
- Whether a booked post shows a photo that is held today was not checked (no production access from this lane). The
  release gate holds a video whose photo is unverified, so none should; if one does, its post-time credit check would
  read the corrected record.
