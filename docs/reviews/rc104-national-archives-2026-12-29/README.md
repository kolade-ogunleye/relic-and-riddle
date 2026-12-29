# US National Archives catalogue as a picture source (rc104)

Built on 2026-12-29 from answers saved by hand on 2026-12-28. **No request was made to the Archives while this was
built or tested.** The source is off (`NATIONAL_ARCHIVES_ENABLED=false`) and must stay off until the live checks below
pass on the development bot. What it takes and refuses: `docs/sources.md`, "US National Archives catalogue".

## Review of 2026-12-29: in a record group is not made by the government

The first rules took any unrestricted photograph in a federal record group and recorded it as a US federal work
credited to the agency whose series it was filed in. Over all 7,078 saved records (474 files) that took 1,593, among
them Berryman's newspaper cartoons (Senate records), 55 prints of the "American Unofficial Collection of World War I
Photographs" (commercial studios), Lewis Hine's photographs for the National Child Labor Committee, the Henry Peabody
Collection, British photographs of World War I, foreign and federal posters. The rules now, each one read from the
saved records:

| Rule | What the saved records showed |
|---|---|
| Series on a list (`AGENCY_SERIES`, 35 series) | 173 series-and-creator pairs held the 1,593. Titles do not sort them: the Soil Conservation Service's "General Photographic File" holds a print by "Al Carter, Clayton, New Mex."; the Signal Corps' main file (111-SC) holds 1906 studio prints, a "British Sopwith Camel", press pictures of the 1932 Bonus Army and plates "copied from" a book; the Bureau of Ships' "Naval History Photographs" a shipbuilder's; the Forest Service's file the Smokey Bear campaign; "Photographs of Puerto Rico" a print signed "A. Arguinzoni Foto". No word list refuses those. |
| File titles (`OTHER_ORIGIN`) | Words that marked another origin in a series or file title: unofficial (55 records), collection or collected (73), cartoon (8), posters (28), British (4), committee (22), papers (10), scrapbooks (7), evidence (1), company (1), Library of Congress (4), artwork (3). German, Japanese, captured, seized, donated and gift are their kin and were in no saved title. "Foreign" alone is not one: the Army Air Forces' "Airscapes of American and Foreign Areas" and the State Department's "Foreign Affairs Day" are the agency's own. |
| Contributor types (`CONTRIBUTOR_TYPES`) | 619 contributors: Photographer 574 (518 people, 56 organisations), Author 13, Artist 9, Publisher 8, Signer 4, Correspondent 4, Producer 3, Distributor 2, Honoree 1, Inventor 1. Only the photographer is taken. Organisations named as photographer: National Park Service 45, Truman Library 5, Associated Press 2, New York Times 1, Newsweek 1, Brady's gallery 1, Department of the Navy 1: only a federal department passes. Only 266 of the 1,593 named anyone, so this rule cannot stand alone. |
| Photographs only (`PHOTO_MEDIA`, `DRAWN`) | The field is `physicalOccurrences > mediaOccurrences > specificMediaType`. All 28 posters are "Photomechanical Print", the cartoons and printed sheets "Paper" (28), the poster painting "Artwork", a police card "Cards". Taken: Photographic Print, Negative, Slide, Transparency and the disks and tapes of digital photographs. The armed services' digital file also holds paintings and billboard posters on disk ("Artwork: ... Artist: George Guzzi"), so a title that names a drawn work refuses too. |
| Older than its series | The armed services' digital file (1982-2007) holds three pictures of San Francisco in 1906, one "Scene Camera Operator: San Francisco Examiner". A record dated more than 20 years before its series begins is refused; the widest gap among the agency's own was 15 years. |
| Unknown photographer | 23 records of that file say "Scene Camera Operator: Unknown": refused. |
| TIFF alone | 294 of the 1,593 had no JPEG. Refused for now: no catalogue TIFF has been decoded here. |

**Before 1,593, after 517.** Newly refused, by the first rule that applies: series not on the list 840, a TIFF alone
189, photographer unknown 21, a drawn or printed work 14, typed as text as well 6, another claim in its text 3, older
than its series 3. Each rule on its own over the 1,593: series 846, title words 143, contributors 9, stock 58, a
title naming a drawn work 36, a TIFF alone 294. The title words and contributor rules alone would have left 1,449.

**The trade.** The list takes 517 where a word list would take about 1,449, and a live search reaches every series of
the catalogue, so most searches will bring nothing from it. That is the price of "unknown is not safe": a series is
taken because its records were read, not because nothing in its title looked wrong.

**Series left out on purpose** (each needs a rule for who made the single picture before it could be taken): the
Signal Corps' main file 111-SC (207 records), the Forest Service's photographs (98: Smokey Bear campaign material),
the Bureau of Public Roads' historical file (71), the 1964 Alaska Earthquake photographs (56: press captions among
them), America's Byways (28: "Photo by" contributors), DOCUMERICA (16) and FEMA (8: photographers on hire, not
staff), the Manhattan Project files (9: contractors' pictures), NOAA's Pribilof file (10), the Eklutna project (15:
photographers named, not their employer), the Bureau of Indian Affairs' agency photographs (16), every "historical",
"general", "reference" and "collected" file, every court, case, personnel and committee file.

**The credit.** No agency is printed as an author any more. A record that names its photographer(s) is credited to
them (46 of the 517); the rest read "U.S. National Archives", and the title carries the identifier and the record
group, which is where the picture is held.

**Sample.** 60 of the 517, drawn with `random.Random(104).sample`, were read one by one: every one is in a listed
series, and none names an outside maker.

**Not verified by this review either:** the catalogue's own description of each of the 35 series (not opened: no
request was made), and that a live answer carries `physicalOccurrences` and `contributors` as the saved ones do. If
it does not, every record is refused ("its stock is not a photograph's"): the rule fails closed.

## What the saved answers showed (285 searches; 3,376 records read from the 165 answers under 3 MB)

| Measured | Result |
|---|---|
| Use status | Unrestricted 2,830; Restricted - Possibly 433; Undetermined 69; Restricted - Fully 35; Restricted - Partly 8; none 1 |
| An unrestricted status with a note or a specific restriction beside it | 0 |
| Level | item 2,254; file unit 1,122 |
| Top ancestor | record group 2,582; collection 794 |
| Picture files (first three of each record) | JPEG 3,895; TIFF 1,196; GIF 240; PDF 501 |
| Host of every file address | catalog.archives.gov |
| Answer size, items only, 20 results (5 answers) | median 0.2 MB, largest 3.6 MB |
| Answer size, items and file units, 50 results (280 answers) | largest 37 MB |
| File size stated as the placeholder 1234 | seen often: a stated size cannot be trusted |

## Not verified without a live request

1. The search still answers in the saved shape, with the item and photograph filters, without a key.
2. What the catalogue answers to this client's User-Agent (a refusal, a bot challenge, a 429 and its Retry-After).
3. Whether a picture file is served from catalog.archives.gov itself or through a redirect to another host. A redirect
   off that host is refused by design; if the files moved, every download fails and nothing is taken.
4. Real pixel sizes: the catalogue states bytes only, and 426 of the 1,593 first taken stated the placeholder 1234.
   A stated size is never what lets a file through: it can only refuse one early. The size floors are applied to
   the downloaded file, and the download stops at `COMMONS_DOWNLOAD_MAX_MB` (50 MB) counted as it is read.
5. That a TIFF from the catalogue decodes here (Pillow) within the 50 MB cap. Until one has, a record with a TIFF
   alone is refused (189 of the records in the listed series; 294 of the 1,593).
6. The Archives' own pages on reuse of catalogue pictures and on automated access. Neither was opened.
7. The record page address `https://catalog.archives.gov/id/<identifier>` opens the record.

## Live checks to run through the development bot, in this order

Set `NATIONAL_ARCHIVES_ENABLED=true` in development only, restart the bot, and stop at the first failure.

1. Read the Archives' pages on copyright and reuse and on automated access to the catalogue. Stop if either asks
   for a key, a contact or a slower pace than one search every three seconds.
2. Fetch photos for one American topic Commons leaves short (the saved notes name Washington Monument). The log's
   "Museum sources for <topic>" line must show `nara: <n> found / <m> kept` and no "failed".
3. In the photo set, open two National Archives pictures' source links: each opens its record, and the record page
   itself says "Unrestricted" under use.
4. Check each kept picture's credit line: the photographer the record names or "U.S. National Archives" (never an
   agency), the title ending "(National Archives <id>, Record Group <n>)", `PD-USGov`, the record link. Check the same
   on a draft credits page. Open each kept picture's record and its series page: the series must describe the
   agency's own photographs. Stop if one does not, and take that series off `AGENCY_SERIES`.
5. Confirm the downloaded files are at least 1,350 px wide in a 9:16 crop. A TIFF-only record is refused for now.
6. Fetch a non-American topic: the log shows few or no pictures kept, and none off the subject reaches the sheet.
7. Read the log for any HTTP status other than 200 from catalog.archives.gov. On a 429 the log says nothing more is
   asked of it; confirm `cache/national_archives_hold.json` holds the end time and the next fetch asks nothing.
8. Render one dry run with a National Archives picture: its rights status is "verified" in the release report.
9. Ideas set aside for "too few pictures" are looked at again when a picture source is new
   (`idea_pool.resting`), so switching this on wakes every one of them at once. They are not searched in one burst:
   a night looks at 12 ideas at most (`NIGHT_IDEAS`), one at a time, and Check some now does the same. Expect the
   woken ideas to take the nights that follow, each with its searches of the catalogue (one a search, 3 s apart);
   count them first on the Ideas page, and read the first night's log for the catalogue's answers before leaving it
   on. Switching it off again does not put them back to rest.

## Open decisions

- Collections (presidential libraries, donated papers) are refused even when unrestricted: about a quarter of the saved
  records, the White House Photo Office among them. Taking them needs a rule for who made each picture.
- The licence is recorded as `PD-USGov` on the catalogue's "Unrestricted" status plus a series read as the agency's
  own photography. The catalogue does not state "work of a federal employee" for a single photograph, and the
  series descriptions were not opened: live check 4 is where that is confirmed.
- DOCUMERICA, FEMA and the Manhattan Project files are left out because their photographers were on hire or worked
  for contractors. Whether such pictures count as federal works here is a decision, not a measurement.
- With the list, a search brings little. Widening the search (more than 20 results, or asking by series) was not
  tried: it needs a live request.
- The 429 hold is shared between processes for searches only; a picture download in another process meets the 429
  once and then stops.
