# Picture sources removed (rc92, 2026-12-24)

Owner ruling, 2026-12-24: sources that do not serve the project go, and Wikimedia Commons leads. The code of six
searches is deleted, not switched off. Counts only: no production names or files are in this note. Real data was read
only: 60 development runs and 33 of the 34 runs of the production sample (one has no master video).

## Where pictures come from now

| Source | Now |
| --- | --- |
| Wikimedia Commons | asked first, for every set and every line |
| The Met | for a set: once, for what Commons' open licences leave short of the target, before Commons' share-alike pictures (lander ruling, 25 December), so none takes the place of a CC0 one. For a line: as before, when Commons has nothing |
| Internet Archive film | only the film sheet's Find film |
| Library of Congress, Art Institute, Europeana (pictures and film), Smithsonian, NASA, Openverse pictures and the Flickr check | gone |

## Pictures already held: before and after

Release rc91 and this branch read the same files, with share-alike pictures allowed.

| Checked | Count | Same |
| --- | --- | --- |
| Records of photo sets, kept, set aside or dropped: rights result, credit line, credits page entry, exclusion, "ask again" | 1,169 (90 Openverse, 51 Met, 5 Europeana, 1 NASA) | 1,169 |
| Sets: caption line, approval signature, readiness | 69 | 69 |
| Runs' credits and credits page records | 94 | 94 |
| Approved archive clip: credit and rights | 1 | 1 |
| Fact review signature | 93 | 93 |
| Review signature an approval and a booking are bound to | 92 | 92 |
| Reel request, every field and file (23 send, 69 refused with the same words) | 92 | 92 |
| YouTube Short request (23 send, 69 refused with the same words) | 92 | 92 |
| Carousel request (25 send, 36 refused with the same words) | 61 | 61 |
| Licence re-check of held Openverse pictures: the requests to Commons, and the records after | 90 pictures, 18 requests | all |

The refusals are the same rules on episodes that were never booked under today's copy, not faults of this change.

**One thing differs.** A Europeana picture can no longer be downloaded again (5 records: 4 dropped, 1 set aside). Only
the repair of photos stored sideways downloads a held picture again, and photos have been stored upright since
25 October, before the first Europeana picture. The same holds for the Library of Congress and the Art Institute. The
hosts of The Met, Openverse, NASA and the Smithsonian stay for that repair.

**Rollback.** rc89 and rc91 read a photo set this branch fetched, and the World Heritage List it saved (1,273 sites, no
field different but the coordinates, which they now find for 784). Nothing in the database or the records has a new form.

**Settings.** Old lines in `.env` do nothing: `MUSEUM_LOC_ENABLED`, `MUSEUM_ARTIC_ENABLED`, `MUSEUM_OPENVERSE_ENABLED`,
`EUROPEANA_KEY_KIND` and the keys of Europeana, the Smithsonian and Flickr. The three keys are still read for one
purpose: a log line never shows them. Once both environments have deleted them, the three config lines and their
places in `SecretMasker.SECRET_NAMES` (`src/ops.py`) can go.

## Fetch time for one topic

Time spent on museums, on a virtual clock, with the answers of the 17 fetches logged in December. No live request.
Medians; the longest in brackets. Commons' own time is the same before and after and is not in the figures.

| One fetch | Before | After | Saved |
| --- | --- | --- | --- |
| Commons' open licences fill the set | 85 s (161 s) | 0 s | 85 s |
| They leave it short | 85 s (161 s) | 52 s (129 s) | 32 s |
| Short, and share-alike pictures allowed (two passes) | 169 s (321 s) | 52 s (129 s) | 116 s |

Most sets are still under the target of 20 (47 of 53), so the second and third rows are the usual ones. A line search
that reaches the museums saves up to 3 requests, about 3 seconds.

## What the audit had wrong, or did not see

- **Europeana is in a photo set.** One picture is set aside in a set's reserve, and a later fetch could take it from
  there. The audit counted only pictures in use. It stays usable.
- **The Internet Archive was asked automatically in one place:** the nightly pass, for documentary candidates (at most
  one topic a night). That search, its caps and its notice are gone. Nothing else asks it on its own.
- **The daemon's check for new keys** (every two minutes, `env_sync.pick_up_credentials`) served only the Europeana and
  Smithsonian keys. It is gone too: every key now needs a restart, and the runbook says so.
- **`--documentary`** of the fetch script only left Europeana out. It is gone; the nightly cap on downloads stays.
- **The Met was asked in both passes** of a fetch, so its cost doubled where share-alike pictures are allowed.
- **The World Heritage List had lost its coordinates.** The old address had moved them to a part of the file nothing
  read: 0 of 1,273 sites had any.

## The two repairs

- **OpenAlex.** A refusal for load is logged and holds OpenAlex for every process of the host, apart from Wikimedia's
  hold. A process waits out one refusal in its life (at most 107 seconds in all); any other holds it for the wait it
  asks, at least 10 minutes. The refusal of 24 December is in the test.
- **World Heritage List.** Left as it was. UNESCO's open data service answered well in a trial, but its `robots.txt`
  asks software to leave `/api/` alone, so it is not used; the saved copy stays when a refresh fails.

## Tests that went

Deleted with their code: `test_loc_rights_2026_11_02.py`, `test_europeana.py` (its licence test moved to
`test_museum_sources.py`), 5 of `test_museum_sources.py`, 4 of `test_picture_coverage_2026_11_02.py`, the Openverse
search and Flickr cases of `test_qf57_image_rights.py`, `test_image_ranking.py` and `test_rc87_ovconfirm*.py`, the
nightly film cases of `test_rc88_docadapt.py` and `test_doc_adaptive_length.py`, the key pickup cases of
`test_qf77_provider_watch.py` and `test_env_reconcile.py`. The rules for a source that fails or answers with a bot
challenge are tested on The Met and a stand-in. New: `test_removed_sources.py`, four Met cases in
`test_image_ranking.py`, three OpenAlex cases in `test_free_engine.py`.

## Not proven

- Production after 6 November: which of its records name a removed source, and its switches.
- That Commons finds again the pictures that came through Openverse, or The Met's. No Wikimedia request was made. The
  pictures already held do not depend on it; a set that lost them would.
- The open data service's answer to a request for the whole list: only single-site answers are on record. The first
  refresh is due around 6 January; a failure keeps the old copy.
- Real clock time of a fetch. The figures count one second for each request, the client's own pause.

## After the independent review (25 December)

- **A failed Commons request cost a set The Met's pictures.** A 429 or a lost connection after the first searches ended
  the fetch before The Met was asked: fewer pictures than rc91 in 31 of the reviewer's 71 cases. The Met is now asked,
  the set saved, and the error raised as before, so its exit code and
  hold follow. In the same 71 cases the set now never has fewer pictures than with rc91.
- **A set another writer holds at the second pass** has had The Met: it is asked in the first.
- **A search says when it was cut short:** a Commons picture no answer came for, the download cap, a busy second pass.
