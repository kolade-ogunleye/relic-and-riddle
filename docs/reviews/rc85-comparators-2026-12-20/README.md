# rc85 comparators: photo cut-out landmarks on the scale graphic (2026-12-20)

Operator-approved comparators plan (2026-12-19, extended 2026-12-20). Branch `claude/rc85-comparators` from
v1.0.0-rc84 (`acc59587`).

## 1. Mount Rushmore copyright: registered 1941, not renewed (lander ruling: proceed)

`COPYRIGHT_SEARCH.md` is the full search record (queries, volumes, hits, links, coverage gaps, the ruling).
`cce_1941_entry.jpg` is the entry, read from the page image.

- **Registration found.** Catalog of Copyright Entries, Part 4 (Works of Art), vol. 36, 1941, Class G, printed
  p. 408, entries 15853-15856: "Borglum (Lincoln) / Borglum (Gutzon): Jefferson (Thomas) — Lincoln (Abraham) —
  Roosevelt (Theodore) — Washington (George) © Nov. 10, 1941; G 38930-38933".
  Link: https://archive.org/details/catalogofcopyrig364libr/page/n459/mode/1up
  - Lincoln Borglum is the proprietor and Gutzon Borglum the artist.
  - The entry has no "1 c." copy-deposit mark. That suggests an unpublished-work registration, but this is an
    inference.
  - It does not name Rushmore. The match rests on the four subjects, the two names, and the date: carving stopped on
    31 Oct 1941, ten days before.
- **No renewal found.** The 1968, 1969 and 1970 Works of Art volumes contain the renewal window (Nov 1968 to Nov 1969).
  Searches for "Borglum", "G38930" and "Jefferson" there returned no renewal of these works. Control names did return
  1969 renewal entries, so the search reaches renewals. The 1955-1967 volumes also have no Borglum or Rushmore
  renewal.
- **First action.** The brief said stop on any registration, so the Rushmore part stopped and was reported.
- **Lander ruling (2026-12-20): proceed.** Under the 1909 Act, a work registered in 1941 and not renewed in its 28th
  year (1968-69) entered the public domain at the end of that term; the 1992 automatic renewal covers only 1964-1977
  works. The sculpture is public domain by non-renewal.
- **Confirming check (Copyright Office Virtual Card Catalog, renewal cards for Borglum, Lincoln, 1968-69): not
  possible.** `vcc.copyright.gov` redirects to `copyright.gov/vcc/vcc-offline.html`, which returns 404. No other
  client was tried.
- **Residual risk.** The negative rests on OCR full-text search of archive.org scans (a garbled entry could be
  missed); HathiTrust full-text returned 403; the card catalog is offline. A Copyright Office search, or the card
  catalog once it is back, would close it. No site returned HTTP 429.

## 2. Photos (NPGallery; licence re-checked at download, 2026-12-20T17:10Z)

| Use | NPGallery asset | Title | Constraint (verbatim) | Photo credit field |
|---|---|---|---|---|
| Statue of Liberty: **wired** | 3454fd91-1dd8-b71b-0b21-a93398840c35 | The Statue of Liberty on Liberty Island (4211x2749) | Public domain:Full Granting Rights | NPS Photo |
| Mount Rushmore, Washington's head: **wired** | f4e0ced6-155d-4519-3e34-d86ac510e7e2 | Full view of Mount Rushmore (2592x1944) | Public domain:Full Granting Rights | NPS Photo |
| Lincoln statue (19 ft): blind pack | d14b3a82-4d04-46a4-8007-1c9ac00d7810 | 59th Presidential Inauguration Support on Park Land (3840x2160) | Public domain:Full Granting Rights | NPS / Stephanie Roulett |
| Lincoln Memorial (99 ft): blind pack | ba7ffb15-70b9-4cf2-b808-1d8defd6cd43 | Lincoln Memorial at Dusk (3000x2176) | Public domain:Full Granting Rights | Carol M. Highsmith's America, Library of Congress, Prints and Photographs Division |

- **Liberty candidates rejected.**
  - 2A2FD0C6: strong low-angle distortion.
  - 552a7fa3: an excavator in frame.
  - 553dbf3e: too distant, with a pier in the foreground.
- **Rushmore candidates.** f4e0ced6 and f4e75a00 (both NPS photos, public domain). The four chins are not level
  (Lincoln's sits about 0.9 head-heights below Washington's), so no cut-out of all four faces can stand on the ground
  line with the 60 ft figure as its height. The reference is Washington's head alone, chin to crown, from f4e0ced6:
  the nearest, sharpest view of his head, with sky behind its crown.
- **Credit for the Memorial photo.** It is Highsmith's (Library of Congress). NPGallery marks it public domain, but
  its credit line names her, not the NPS.

## 3. Cut-outs

- **Method.** BiRefNet general lite (MIT), the rembg ONNX export, run locally with no paid API. A mask is applied to
  the original photo, eroded 1 px against sky fringe, and alpha under 24 is cleared. The image is cropped to the
  object, and its last row is the ground. Scripts: `scripts/seg.py` and `scripts/cutout.py`.
- **Why BiRefNet.** All three models in the freeze-system subject corpus (SOURCES.md) were run on each photo:
  U2-Net and IS-Net, which `src/photo_subject.py` uses, and BiRefNet.
  - BiRefNet gave the cleanest masks.
  - IS-Net dropped the Statue of Liberty's fort and foundation, and the Lincoln statue's chair.
  - U2-Net bled into the trees.
  - None of the three separates Rushmore's heads from the mountain (below).
- **Statue of Liberty asset.** `data/comparators/statue_of_liberty.png` is 568 x 1575 RGBA. Its provenance is
  `data/comparators/statue_of_liberty.png.rights.json`:
  - source URLs and sha256 values
  - the licence fields, verbatim
  - the credit "Photo: National Park Service (public domain)"
  - no NPS arrowhead in frame, and no endorsement implied
- **Liberty crop.**
  - Crop box in the original: (1716, 517, 2284, 2092). The ground is the foot of Fort Wood's walls at the walkway,
    row 2092, which is just above the crowd's heads.
  - Below row 1862 (the foundation's lower step and the fort walls), the cut-out is kept to 0.36 of the height across.
    That is centred on the pedestal and is the width the drawn statue declared. The first cut, 0.565 wide with the
    whole fort front, made the layout shrink the drawing, and the carousel lost the landmark's figure for Derinkuyu.

- **Mount Rushmore asset.** `data/comparators/mount_rushmore_washington.png` is 571 x 549 RGBA, with
  `data/comparators/mount_rushmore_washington.png.rights.json` (the same fields as Liberty's, plus the copyright
  basis). No model separates a carved head from its own mountain, so: the sky is removed by colour (blue over red and
  green, above row 760), and the head's outline against the rock (the wig's back, the jaw, Jefferson's side) is a traced
  polygon, feathered 1.5 px (`scripts/rushmore_cut.py`, `scripts/rushmore_polygon.json`). Crop box in the original:
  (412, 436, 983, 985); the last row is the chin, the first the crown.
- **Code.** The drawn Rushmore head (`_draw_rushmore`, the moai the video check saw) is deleted with its width and crown
  tables; `INACTIVE` is now empty.
- **Crown reach.** A photo's figure tick starts beyond the widest opaque pixel of its top 0.5 % (the rows the hairline
  covers); the figure and note keep off the photo by its mask. Measured over the top 3 % (the hand under Liberty's
  flame), the reach pushed the 9:16 free-side note into the ruler and the board's Aswan obelisk (about 138 ft, a
  pinned test) lost its "STATUE OF LIBERTY, GROUND TO TORCH TIP" note.

## 4. Gates

### Proportion (measured on the cut-outs against NPS figures)

| Landmark | NPS figure | Measured | Error |
|---|---|---|---|
| Statue of Liberty, ground to torch | 305 ft 1 in | the cut-out's full height (by construction) | 0 (ground row ±15 px, about ±3 ft) |
| Statue of Liberty, copper statue share | 151 ft 1 in / 305 ft 1 in = 0.495 | lowest copper row at 0.535 of the height (163 ft) | **+8 %** for the statue, about -8 % for the pedestal and foundation |
| Lincoln statue, width / height | 19 ft / 19 ft = 1.00 | 1.08 (head top to the statue's base, above the 1 ft 7 in plinth) | +8 % (a close, low camera) |
| Lincoln Memorial, height | 99 ft above grade at foot of terrace walls | 95.7 ft on the colonnade's 44 ft scale | -3.3 % |
| Lincoln Memorial, width | 201 ft 10 in at the bottom step | 199.7 ft | -1 % |
| Mount Rushmore, Washington's head | 60 ft chin to crown | the cut-out's full height (by construction) | 0 (chin row about ±25 px, ±2.7 ft) |
| Mount Rushmore, nose | 21 ft | 17.8 ft (rows 595-758 of 436-985) | **-15 %**: a three-quarter view from below; a cross-check only |

- **Source for the Lincoln figures:** NPS "Lincoln Memorial Building Statistics",
  https://www.nps.gov/linc/learn/historyculture/lincoln-memorial-building-statistics.htm
- **The Liberty statue split.** The +8 % is measured as the lowest row where copper green outweighs red. Part of it
  may be the green plinth band counted as statue. It is recorded, not corrected. `tests/test_rc85_comparators.py`
  fails if the split moves beyond 10 %.

### Likeness: NOT RUN

`scripts/likeness.py` asks the video check's scale-still question (`video_qa.review_scale_still`) on six "after"
stills, on the free tier only. It ran before Rushmore was wired; the three Colossi stills (Rushmore) need the same
question.

- Every call returned HTTP 429: the free Gemini quota is used up. Per the rate-limit rule, it stopped there and did not
  switch clients.
- It needs a re-run after the quota resets, or a priced Claude call: 9 calls (6 Liberty, 3 Rushmore), about 1.2k
  tokens in and 0.3k out each. Rushmore's drawing was put out of use for failing this question, so its photo must
  pass it before release.

### Contrast

The render harness writes each render's contrast sidecar, measured on the ungraded last frame. These are not
production's graded numbers.

- For every render, the count of elements under target is the same as or lower than the drawn statue's: lower on 3
  carousel renders, never higher.
- The landmark's notes moved between -0.42 and +1.66 in ratio. The before and after sidecars are in the scratch
  renders.
- Colossi (Rushmore photo against the deleted Rushmore drawing, rendered with rc84 code and Rushmore forced active):
  the same element count and the same count under target in each format (9:16 5 of 6, 16:9 3 of 9, carousel 3 of 3);
  the omissions are identical too.

## 5. Renders (`sheets/`, half size, before | after)

These are real fact-sheet and production facts: the Colossi of Memnon 60 ft, Kailasa Temple 107 ft, the Unfinished
obelisk 138 ft long, the Mausoleum of Mohammed Adil Shah 178 ft, Derinkuyu about 280 ft deep (production) and the
Pharos about 330 ft.

- Formats: `sheet_916.jpg` (9:16), `sheet_169.jpg` (16:9) and `sheet_carousel.jpg` (the carousel drawing, 1296 x 1100,
  drawing_floor).
- **Colossi of Memnon (first row): a gain.** Before, the scale graphic declined (no landmark in 1/3x-3x); after, it
  draws against Washington's head at 60 ft in all three formats. Like the old drawing, the 16:9 and the carousel omit
  the landmark's name and figure (no clear place beside the head; the 16:9 carries it in its side text), and the 9:16
  omits the referent note.
- **The window under the head (a sweep, 9:16).** A subject of 20, 25, 30 or 40 ft is drawn against the head
  without the subject's name over its bar (recorded on the ledger: no clear place beside the wide head); 50 ft keeps
  it. On rc84, 24-40 ft declined the graphic outright, and 20-23 ft drew the U.S. adult man with the name: those four
  feet now trade the person for the head (the selection rule, unchanged, takes the taller landmark first).
- Omissions on the ledger (`render_log_before.json`, `render_log_after.json`) are otherwise the same, except one gain:
  the 138 ft obelisk's carousel now draws the Liberty referent note.
- The renders carry no narration and no evidence, so the derived ratio is withheld on both sides alike.

## 6. Blind pack

This is kept outside the repository: the hand-back names the folder, and its key is in `key/KEY.json`. It draws a
60 ft subject (the Colossi fact) against A, B or C (a seeded shuffle of the Rushmore head, the Lincoln statue and the
Lincoln Memorial), in 9:16, 16:9 and carousel.

- The Lincoln statue is 19 ft, a ratio of 3.16, outside the 1/3x-3x window; it was drawn by forcing the reference.
  The Memorial (99 ft) is inside it, but production would pick the Rushmore head first.
- Winning arms would still need their rights files and reference rows written.
