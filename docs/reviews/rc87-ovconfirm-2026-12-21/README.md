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

Fix round 1 changed two of these (F2, F3, below): the record's licence link and an author its credit already prints
are kept as stored, and what the source's statement replaced is kept in `license_verification_replaced`.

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

Superseded by fix round 1 (F4, below): that statement described a regression (a ready set the review had approved
lost its readiness), and was only true when the source worded the author as the record did.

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

## Fix round 1 (independent review of 02b40b4c: merge after fixes)

The review found that the lane as built would confirm none of the held photos (the API's file address carries a
query), opened one rights path (a release's withdrawal no longer reached a confirmed photo) and one readiness
regression (a ready set lost its approval). Six commits, one per fix; tests in `tests/test_rc87_ovconfirm_fix1.py`
(F), with the changed assertions in the two files of the build.

### Fix -> tests (red on 02b40b4c: 36 of the file's 50; the other 14 are guards, green on both)

| Fix | What changed | Tests |
| --- | --- | --- |
| F1 | `museum_sources._commons_file`: for a held photo the two addresses are the same file when scheme, host and path are equal (`commons.without_query`, also used by `beat_images._source_names`). A new search compares the whole address, as before. | `test_f1_the_apis_address_with_its_query_is_the_same_file`, `test_f1_a_query_on_the_records_side_is_ignored_too`, `test_f1_a_page_named_by_title_is_compared_the_same_way`, `test_f1_one_stripping_for_the_line_search_and_the_re_confirm`; guards `test_f1_another_path_host_or_scheme_is_another_file` (4), `test_f1_a_new_search_still_compares_the_whole_address` (2) |
| F2 | `credits._confirmation_stands` (read by `with_shipped_attribution`); `_record_confirmation` keeps what it replaced; `museum_sources.unconfirmed` leaves a withdrawn record alone. | `test_f2_a_releases_withdrawal_reaches_a_photo_this_host_confirmed` (3 withdrawals x 2 source wordings), `test_f2_a_photo_the_release_withdrew_is_never_asked_about` (3), `test_f2_the_three_withdrawals_read_as_before_on_a_confirmed_entry`, `test_f2_a_shipped_entry_changed_since_reads_as_the_release_states` (3), `test_f2_an_unchanged_shipped_entry_still_reads_as_the_source_states` |
| F3 | `_record_confirmation`: the record's licence link stays as stored where the source states the same licence; the author stays as stored where the source names the author the credit already prints (`credits.named_author`). | `test_f3_a_source_stating_the_same_author_and_licence_rewords_no_credit_line` (through `multi_format.carousel_credits` and `story_credit_report`), `test_f3_another_licence_or_author_is_still_the_sources`, `test_f3_an_author_the_credit_already_prints_is_kept_as_stored` |
| F4 | `reconfirm_held`: a set with a photo confirmed also loses its `review_fingerprint`, so `image_review.review_pool` decides on it again where it decides after a fetch. | `test_f4_the_nightly_pass_leaves_a_ready_set_ready_and_so_does_the_next_run_start` (2 wordings), `test_f4_no_run_in_progress_is_stopped_before_the_voice` (2), `test_f4_both_wordings_of_the_author_end_the_same`, `test_f4_a_set_the_review_held_is_judged_again_as_after_a_fetch`, `test_f4_only_the_automatic_reviews_own_decision_approves`, `test_f4_after_the_bots_fetch_a_set_the_review_approved_is_judged_at_the_next_run_start`; guards `test_f4_the_automatic_path_never_reaches_an_operators_set` (3), `test_f4_after_the_bots_fetch_an_operators_set_waits_for_the_operator_and_is_told` |
| F5 | `reconfirm_openverse` counts as confirmed only a photo that ends with no `rights_gap`; its outcome also carries `unchecked` and `other_hold`; `telegram_images.held_licences_text` and the fetch's printed line say them. | `test_f5_a_photo_another_rights_check_still_holds_is_not_counted_and_keeps_the_sets_approval`, `test_f5_photos_that_could_not_be_checked_are_said_so`, `test_f5_a_source_that_answers_for_the_file_and_refuses_did_not_confirm`, `test_f5_the_result_line_says_why_each_photo_is_still_held` (7) |
| F6 | `credits.unconfirmed_at_source`: the one predicate of `_evidence_gap` and `museum_sources.unconfirmed`. | `test_f6_the_hold_and_the_re_confirmation_share_one_predicate` |
| F7 | The tests the review found missing are those of F4 (a vision-approved set through `_ensure_pool` and `review_pool`), F1 (the API's address) and F2 (a shipped withdrawal). | as above |

### The rule of F2

What the source stated (author, licence, licence link) stands over the shipped entry of the same photo only while
that entry, not itself confirmed at the source, still states an accepted licence and exactly what the record stated
when the photo was confirmed; any shipped entry changed since reads as it did before this lane: the release's
attribution, whole.

How it is kept: a confirmation writes `license_verification_replaced`, the record's values in the fields the source's
statement replaced (the record this host reads is the shipped entry's attribution, so these are the shipped
values). A confirmation that replaced nothing writes no such key, and then the shipped entry is read, as before. A
record that states no licence or a refused one is withdrawn (`withdrawn_credit`'s rule) and is never asked about at
its source, so a Fetch after a withdrawal does not confirm it again.

Every way a photo this host confirmed can read differently from its shipped entry:

1. Author, licence, licence link: the source's, only while the shipped entry is exactly what it was at the
   confirmation (and its licence accepted) and the source stated otherwise then.
2. The rights hold: the shipped entry alone (Openverse, no stamp) is held for "licence not confirmed at source";
   with this host's stamp it is not. This is the lane's purpose. The stamp is this host's and is kept when the
   shipped entry changes, as any stamp was before this lane (`license_verified_at` is not an attribution field): a
   shipped entry later changed to another accepted licence reads usable under that licence. Not changed here; see
   "Not proven".

### The approval rule, corrected (F4)

A confirmed photo is a photo the set gained by a fetch. `reconfirm_held` sets `reviewed` false and removes
`review_fingerprint` (the set is no longer the one the last automatic review judged), only when a photo ended with no
rights gap. Then:

- A set the automatic review approved or held: `asset_pipeline._ensure_pool` calls `review_pool` right after its
  fetch, as it always did. With no fingerprint the review does not answer "unchanged since last review": it decides
  from each photo's stored verdict (a model is asked only about a photo with no verdict for its bytes) and approves
  the set when it would approve it. The base answered by a coincidence: an author worded differently changed the
  fingerprint and the set was approved again; the same wording left it unapproved.
- A set the operator approved: the automatic path never fetches it, so it is never confirmed there. After the bot's
  Fetch it is not approved, the result says "review them before a video uses them", and `review_pool` leaves it
  ("operator decision stands").
- The bot's Fetch runs no review (as after a fetch that adds a photo): the set waits, and the automatic review
  decides at the next run start unless the operator did.

### What the result says (F5)

`confirmed`: photos that ended with no rights gap. Still held, by reason: `unchecked` (nothing answers for that file:
no Flickr key, another aggregator, a file at another address than its page's): "could not be checked at their
source"; `other_hold` (confirmed at the source, stamped, and held by another rights check such as "no licence link"):
"the source confirmed their licence, and another rights check still holds them"; the rest (the source answered for
that file and refused, or the page is gone): "the source did not confirm their licence". Several reasons are said
with their counts. A stopped asking is said as before.

### Measurements (fixtures; nothing asked any source)

| Measure | 02b40b4c | this tip |
| --- | --- | --- |
| Held records confirmed when the answer's address is the record's plus the API's query | 0 of 12 | 12 of 12 |
| The same with another path, folder, host or scheme | 0 of 12 | 0 of 12 (4 of 4 cases) |
| Withdrawals (no licence, CC BY-NC 4.0, all rights reserved) that read "licence not accepted" and withdrawn at post | 0 of 3 | 3 of 3, for both source wordings |
| Credit lines changed at post time, source stating the same author and licence (4 licence shapes, 3 wordings) | 12 of 12 | 0 of 12; 12 of 12 Story frames still credited |
| Ready vision-approved set, 9 usable + 3 held: nightly pass, next run start, gate before the voice (12 beats) | 0 of 3 | 3 of 3; 0 gate failures |
| The two author wordings end the same | no (False / True) | 2 of 2 |
| Operator-approved ready set: automatic fetches | 0 in 3 entries | 0 in 3 entries |
| Requests for 1, 12, 31, 50, 51, 120 held records | 1, 1, 1, 1, 2, 3 | unchanged (the build's test) |
| Tracked `assets/*/credits.json` read by base code and by this tip, no re-confirm: records whose author, licence, link or rights gap differ | | 0 of 463 (30 sets) |

### Test runs (builder's)

- The review's 87 touched files plus the new file, two workers, at the F6 commit: 2626 passed, 0 failed, 0 skipped
  (2577 before, plus the new file's 49). The session's exit status was failed by the tracked-files guard (QF-111),
  which named this README: the builder edited it while the run was going. No test wrote it.
- After the last test was added, a clean session of the three lane files and ten of the files nearest the change
  (credits, museum sources, image rights, rights readiness, CC BY credits, image review, asset pipeline, tracked
  writes, the line search, the operator fixes): 429 passed, 0 failed, exit 0. The full list was not run again on
  the final tip.
- `scripts/lint_ratchet.py check`: no new findings.

### Not proven (fix round 1)

- That the live API states the query today (inferred by the review from stored addresses). The comparison no longer
  depends on it either way.
- The review's measures on the production sample (42 of 43 real records, 0 of 2000 records differing) were not run
  again by the builder: only the tracked sets were compared (463 records, 0 differ).
- A shipped entry changed after the confirmation to another accepted licence reads usable under the release's
  licence with this host's stamp (point 2 above). Holding it until the source is asked again would need the stamp to
  be tied to the licence it confirmed; not done, for the lander to rule.
- A photo whose source page answers with a file over the download limit (Commons then offers a rendition) is
  compared by the original's and the rendition's address; no fixture has such a file.
- Telegram delivery of the result line, production's bookings, Flickr with a key against the live service, and live
  public-domain lookups: as in the build.

## Fix round 2 (second independent review of c10b0474: merge after fixes)

The review closed the four findings of round 1 and found two holes in the rule of F2, both in
`credits._confirmation_stands`. Two commits, one per fix; tests in `tests/test_rc87_ovconfirm_fix2.py`.

### Fix -> tests (red on a clean c10b0474: 16 of the file's 18; the other 2 are the guard the brief asked for)

| Fix | What was wrong | What changed | Tests |
| --- | --- | --- | --- |
| 1 | The source's statement lived only in the record's attribution fields. While a later release's changed entry was installed, any save wrote that release's values into them; when a further release put the first entry back, the rule stood on the middle release's values. | `_record_confirmation` also writes `license_verification_stated` (`credits.STATED_AT_SOURCE`); `_confirmation_stands` compares the shipped entry with what it stated at the confirmation and reads no attribution field of this host; `with_shipped_attribution` takes the standing values from the kept statement. | `test_fix1_changed_and_changed_back_reads_as_right_after_the_confirmation` (4 sequences, each without and with a save), `test_fix1_the_statement_is_written_under_its_own_key_once_and_only_when_it_differs`, `test_fix1_the_standing_values_are_read_from_the_key_never_from_the_ordinary_fields`, `test_fix1_a_record_that_does_not_keep_the_statement_reads_as_the_release_states` (4 shapes) |
| 2 | A field the shipped entry no longer has was skipped, so a release that removed the `artist` or the `license_url` key of a confirmed photo still read this host's values, with no rights gap. | `_confirmation_stands` compares every source-stated field, a missing key as no value. | `test_fix2_a_release_that_removes_a_key_reads_as_the_release_states` (2, through `load_credits`), `test_fix2_the_merge_reads_a_removed_key_as_a_changed_entry` (4, the review's rows), `test_fix2_a_key_the_release_never_had_keeps_the_sources_statement` (2, the guard: green on c10b0474 too) |

### How the statement is kept now (this replaces "How it is kept" in "The rule of F2")

The rule is unchanged: the source's statement stands over the shipped entry of the same photo only while that entry,
not itself confirmed at the source, still states an accepted licence and exactly what it stated when the photo was
confirmed. What changed is where each side of that comparison is read from.

- One writer. A confirmation whose statement differs from the record writes two keys, once:
  `license_verification_replaced` (as in round 1: what the record stated before, in the fields the statement
  replaced) and `license_verification_stated` (author, licence and licence link as the record reads right after the
  confirmation). A confirmation that states the same author and licence writes neither. Neither key is an
  attribution field, so the merge never takes it from a release, and a save writes it back as it read it.
- One reader. `_confirmation_stands` rebuilds the shipped entry of the confirmation from the two keys (the replaced
  value where a field was replaced, the kept statement elsewhere) and compares all three fields with today's shipped
  entry; a key the entry had then and has no more is a change, a key it never had and still has not is none. While
  it stands, `with_shipped_attribution` reads the three fields from the kept statement. This host's attribution
  fields are whatever the last save left and are not read for a photo the shipped record lists.
- No fallback. A record with `license_verification_replaced` and no kept statement (the shape round 1 wrote; no such
  record exists anywhere) reads as the release states, as on the base.

Deviation from the ruling's wording, for the lander to confirm: the ruling describes the new key as holding only the
fields that differed. It holds all three. With only the differing fields, the fields the confirmation left as stored
have to be compared with this host's attribution fields, which a save rewrites: for a confirmation that replaced the
author only, a release that changes the licence and one save make the rule stand over the changed entry (the
source's author printed with the changed licence), and the entry put back reads the release's author. Measured with
the letter's rule patched in: wrong at both steps; with the key as built: right at both. It is the fourth sequence
of the first test.

### Measurements (fixtures; nothing asked any source)

| Measure | c10b0474 | this tip |
| --- | --- | --- |
| Changed and changed back, a save while the middle release is installed: reads the author, licence and link it read right after the confirmation (the review's 3 sequences, real `reconfirm_held`, `load_credits`, `save_credits`) | 0 of 3 | 3 of 3 |
| The same, reading a value neither the installed release nor the source states | 3 of 3 | 0 of 3 |
| The same without the save | 3 of 3 | 3 of 3 |
| While the middle release is installed: its entry, whole (the withdrawal reads "licence not accepted" and withdrawn), before and after the save | 3 of 3 | 3 of 3 |
| Fourth sequence (the middle release changes a field the confirmation left as stored), with the save | reads the first release's author | as after the confirmation |
| A release removes the `artist` / `license_url` key: reads as the base ("author unknown" / "no licence link"), through `load_credits` | 0 of 2 | 2 of 2 |
| The review's rows S8 and S9 on the two confirmed entries equal to the base | 0 of 4 | 4 of 4 |
| An entry that never had the key, and still has none, keeps the source's statement | 2 of 2 | 2 of 2 |
| The review's 190 rows (10 host entries x 19 shipped entries) equal to the base, the confirmed entries as this tip's confirmation writes them and the hand edit copying its claim into the new key | 169 | 175 |
| The 169 rows equal to the base at c10b0474 | | 169 still equal |
| The 10 rows "unchanged entry, or changed in a field the source did not state" | the source's | the source's, each as at c10b0474 |
| The same 190 rows with the host entries as round 1 wrote them (no kept statement) | 169 | 190 (no fallback) |
| Tracked `assets/*/credits.json` (31 files; 278 photos and 185 rejections) read by base code and by this tip, no re-confirm: records that differ in any key, rights gap or credit line | | 0 of 463, as shipped and merged with themselves |

The 15 rows that differ from the base are the 10 intended ones and 5 of the hand-edited entry (a hand edit that adds
a stamp and both keys; the review's report-only case, 7 rows before). Against c10b0474 itself, 6 of the 190 rows
read differently: the removed-key rows of the two confirmed entries and of the hand edit.

### Changed assertions in existing tests

- `tests/test_rc87_ovconfirm.py`, `test_r2_a_held_record_takes_what_its_source_states_and_becomes_usable`: the new
  key joins the keys a confirmation may add, and its content is asserted (fix 1: the statement under its own key).
- `tests/test_rc87_ovconfirm_fix1.py`, `test_f2_the_three_withdrawals_read_as_before_on_a_confirmed_entry`: the
  hand-built confirmed entry carries the kept statement, as a confirmation writes it (fix 1: no fallback for a
  record without it). No assertion of that test changed.

### Not proven (fix round 2)

- That every writer of a set's record carries a row's unknown keys through a save. The tests save through
  `load_credits` and `save_credits` (as the review did); the same holds for `license_verification_replaced` and for
  every review field, and no writer was read for this.
- A confirmed photo whose shipped entry is replaced by an entry of another photo at the same source link, a host
  copy edited by hand, and a shipped record that itself carries either key: not tried.
- How often a release removes a key or puts an entry back (the review's likelihood: low).
- The review's measures on the production sample were not run again by the builder: only the tracked sets.
- The test runs of this round are in the builder's hand-back: they were made after this section was committed, on a
  quiet tree.
