# US National Archives catalogue as a picture source (rc104)

Built on 2026-12-29 from answers saved by hand on 2026-12-28. **No request was made to the Archives while this was
built or tested.** The source is off (`NATIONAL_ARCHIVES_ENABLED=false`) and must stay off until the live checks below
pass on the development bot. What it takes and refuses: `docs/sources.md`, "US National Archives catalogue".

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
4. Real pixel sizes: the catalogue states bytes only. The size floors are applied to the downloaded file.
5. That a TIFF from the catalogue decodes here (Pillow) within the 50 MB cap.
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
4. Check each kept picture's credit line: the photographer or agency, the title ending "(National Archives <id>)",
   `PD-USGov`, the record link. Check the same on a draft credits page.
5. Confirm the downloaded files are at least 1,350 px wide in a 9:16 crop, and that one TIFF-only record downloads.
6. Fetch a non-American topic: the log shows few or no pictures kept, and none off the subject reaches the sheet.
7. Read the log for any HTTP status other than 200 from catalog.archives.gov. On a 429 the log says nothing more is
   asked of it; confirm `cache/national_archives_hold.json` holds the end time and the next fetch asks nothing.
8. Render one dry run with a National Archives picture: its rights status is "verified" in the release report.

## Open decisions

- Collections (presidential libraries, donated papers) are refused even when unrestricted: about a quarter of the saved
  records, the White House Photo Office among them. Taking them needs a rule for who made each picture.
- The licence is recorded as `PD-USGov` on the catalogue's "Unrestricted" status plus the federal record group. The
  catalogue does not state "work of a federal employee" for a single photograph.
- The 429 hold is shared between processes for searches only; a picture download in another process meets the 429
  once and then stops.
