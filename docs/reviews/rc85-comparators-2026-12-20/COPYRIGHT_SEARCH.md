# Mount Rushmore sculpture: US copyright registration and renewal search record

Searched on 2026-12-20, within a 60-minute time box. All sources were public web pages. No bulk downloads were made. Three single page images were fetched so that key entries could be read directly; they are listed at the end of this file.

## Verdict

- **A registration was found, and it is very probably the Rushmore heads.** The 1941 Catalog of Copyright Entries (CCE), Class G (works of art), has this entry:
  - **Proprietor:** Borglum (Lincoln)
  - **Artist:** Borglum (Gutzon)
  - **Titles:** "Jefferson (Thomas) — Lincoln (Abraham) — Roosevelt (Theodore) — Washington (George)"
  - **Date and numbers:** © Nov. 10, 1941; G 38930-38933
  - **Entry numbers:** 15853-15856

  The entry never says "Rushmore", "mountain", "model" or "memorial". Its identification with the mountain carving, or with its studio models, is an inference. It rests on three facts: the four subjects, the artist and proprietor pair, and the date. Carving on the mountain stopped on 31 October 1941, and the registration is dated 10 days later.
- **No renewal was found.** Under the 1909 Act, a registration dated 10 Nov 1941 had to be renewed in the 28th year: about 10 Nov 1968 to 10 Nov 1969. The 1968, 1969 and 1970 Works of Art volumes (CCE Third Series, Parts 7-11A, which carry the renewal sections) have no Borglum renewal. They also have no renewal citing G38930 and no renewal titled Jefferson, Lincoln, Roosevelt or Washington. All Borglum hits in those volumes are new 1968-1970 registrations of works by Solon H. Borglum, Gutzon's brother. The searches demonstrably reach renewal entries: the control queries "Klevgaard" and "Phillips" found 1969 renewal entries with R numbers.
- **No other registration of the sculpture or its design was found for 1927-1940.** Every other Rushmore hit in 1927-1942 is a registration by someone else: photographs (Class J), prints (K/KK) or third-party art (G). The same holds for the 1955-1970 hits.

**Overall:** the sculpture (or its four heads) was registered once, on 10 Nov 1941, by Lincoln Borglum, as far as the indexed searches show. No renewal appears in the CCE for the renewal window. This rests on OCR full-text search, so it is strong but not conclusive (see the coverage gaps). The legal effect, such as expiry at the end of the 28-year term or questions about publication, is outside this search record.

## Tools and method

- **Volume discovery:** the archive.org advanced search API, `https://archive.org/advancedsearch.php`, using title queries.
- **Full-text search inside each volume:** the archive.org BookReader search-inside endpoint:
  `https://<server>/fulltext/inside.php?item_id=<id>&doc=<id>&path=<dir>&q=<term>`
  - The `<server>` and `<dir>` values come from `https://archive.org/metadata/<id>`.
  - Page numbers below are the endpoint's `page` index, not the printed page number.
- **Visual check:** `https://archive.org/download/<id>/page/n<k>_w1200.jpg`. The endpoint's page index P matched image n(P-1).
- **Sensitivity check:** in the 1927 volume, the control query "Lindbergh" returned 126 matches. This confirms that the endpoint searches the OCR text.
- **HathiTrust full-text search:** `https://babel.hathitrust.org/cgi/ls?q1=Borglum+Rushmore&anyall1=all&lmt=ft&a=srchls` returned **HTTP 403 Forbidden**. Following the rules, I did not retry it with another client.
- **Copyright Office Virtual Card Catalog:** `https://vcc.copyright.gov/` returned a 302 redirect to `https://www.copyright.gov/vcc/vcc-offline.html`, and that page returned **HTTP 404**. The VCC is offline, so it was not searched.
- **Rate limits:** no site returned HTTP 429.

## Part A: original registrations, 1927-1942

The volumes searched are CCE New Series, Part 4: Works of Art. They cover Classes G (works of art; models or designs for works of art), H (reproductions of works of art), I (scientific/technical drawings or plastic works), J (photographs) and K/KK (prints, pictorial illustrations, commercial prints and labels).

| Year | Volume | IA identifier | Hits: "Borglum" | Hits: "Rushmore" |
|---|---|---|---|---|
| 1927 | v.22 | catalogofcopyrig224libr | 0 | 0 |
| 1928 | v.23 | catalogofcopyrig234libr | 0 | 0 |
| 1929 | v.24 | catalogofcopyrig267libr | 1 | 0 |
| 1930 | v.25 | catalogofcopyrig254libr | 0 | 3 |
| 1931 | v.26 | catalogofcopyrig264libr | 0 | 0 |
| 1932 | v.27 | catalogofcopyrig274libr | 3 | 4 entries (11 occurrences) |
| 1933 | v.28 | catalogofcopyrig284libr | 0 | 0 |
| 1934 | v.29 | catalogofcopyrig294libr | 0 | 0 |
| 1935 | v.30 | catalogofcopyrig304libr | 0 | 0 |
| 1936 | v.31 | catalogofcopyrig314libr | 0 | 6 |
| 1937 | v.32 | catalogofcopyrig324libr | 0 | 1 |
| 1938 | v.33 | catalogofcopyrig334libr | 0 | 2 |
| 1939 | v.34 | catalogofcopyrig344lib | 0 | 2 |
| 1940 | v.35 | catalogofcopyrig354libr | 0 | 0 |
| 1941 | v.36 | catalogofcopyrig364libr | 3 | 3 |
| 1942 | v.37 | catalogofcopyrig374libr | 1 | 3 |

Links take the form `https://archive.org/details/<identifier>`.

### Relevant hits

**1941 (v.36, no. 11, Class G, printed p. 408, search page 460)**

Link: https://archive.org/details/catalogofcopyrig364libr/page/n459/mode/1up

I read this page from the page image. The quotations below are verbatim from the image.

- **The sculpture itself (key hit):**
  > Borglum (Lincoln) 15853-15856 / Borglum (Gutzon): Jefferson (Thomas) — Lincoln (Abraham) — Roosevelt (Theodore) — Washington (George) © Nov. 10, 1941; G 38930-38933.

  - The class header (image n458, printed p. 407) reads "CLASS G — WORKS OF ART; MODELS OR DESIGNS FOR WORKS OF ART".
  - The class note says: "An asterisk (*) after the proprietor's name indicates that the artist and copyright proprietor are the same." Lincoln Borglum's name has no asterisk, so Lincoln was the proprietor and Gutzon was the artist.
  - The entry has no "1 c." (one copy deposited) notation. Many neighbouring entries have one. This is consistent with registration as an unpublished work, but that reading is an inference.
  - The volume's index also lists "Borglum (Lincoln) 15853-15856" at search page 553.
- **Third-party work of art:**
  > Christman (Claude Raymond)* 15891, 15892 — Borglum's Shrine of democracy, Mt. Rushmore, South Dakota. © Aug. 15, 1941; G 38953.

  The asterisk means Christman was both artist and proprietor. This is his own artwork depicting the memorial.
- **Third-party print:** search page 125, "Black Hills, S. D., Mt. Rushmore memorial", in a series dated © Mar. 8, 1941; K 48976-48987. The OCR reads "K 48976-43987". The claimant is not shown in the snippet.
- **Third-party commercial print or label:** search page 480, "Mt. Rushmore memorial", © Nov. 3, 1941; KK 10144.

**1942 (v.37)**

- **Validation hit for Borglum's other works:** search page 9, "Committee for constitutional government, inc. … Borglum (Gutzon): Lincoln. © 1c. Jan. 20, 1942; G 39301." The proprietor is the Committee and the artist is Gutzon Borglum. This is not Rushmore.
- **Rushmore hits, all third party:**
  - K 50226-50237 (Feb. 5, 1942), a print series that includes "Rushmore (Mt.)".
  - "Rushmore memorial, Black Hills, S. D." (Mar. 4, 1942), J 34046-34080, a photograph series.
  - K 50316, a policy blank for the Rushmore Mutual Life Insurance Co. This is unrelated to the memorial.

**1939 (v.34)**

- **Third-party photograph:** "Mount Rushmore national memorial. © Feb. 22, 1939; J 26925."
- **Third-party work of art:** "Rushmore national memorial. © 1c. July 13, 1939; G 33004." The OCR reads the year as "1989". The proprietor heading is not visible in the snippet. "Swedenhjelm, H. A." follows the entry and is probably the next proprietor heading.

**1938 (v.33)**

- **Third-party work of art:** "National memorial Mt. Rushmore, Black Hills, S. D. © 1c. Aug. 11, 1938; G 30172." The proprietor is not shown in the snippet. It is published ("1c.") and does not name Borglum.
- **Photograph listing:** search page 108, "Rushmore (Mt.), Washington, Jefferson, Lincoln, T[...]".

**1937 (v.32)**

- **Unrelated:** "Petrified woods between Rapid City and Rushmore", © 1c. Oct. 21, 1937; G 212xx. The registration number is truncated in the OCR.

**1936 (v.31)**

- **Third-party Class I and J items, all from the same block:**
  - "Rushmore memorial, Washington, Jefferson, Roosevelt and Lincoln, 675. © Aug. 24, 1936; I 15011."
  - "Rushmore (Mt.) from Pigtail bridge, P-2 … J 15259."
  - "Every Rushmore highway tunnel forms perfect frame for national memorial."
- **Unrelated:** "Rushmore (Ralph)", a personal name, at search pages 252 and 297.

**1932 (v.27)**

- **Third-party photographs, Class J:**
  - Search page 101: a series of views titled "Badlands, S. D." The series includes "Borglum (Gutzon) and supt. inspecting work on face of Washington, Mt. Rushmore", plus moonlight, drilling and studio-model views. Registered © May 2, 1932 (OCR "19382"); J 11502-11542 (several sub-ranges).
  - Search page 152: further views, © June 1, 1932; J 11753-11798.
  - Search page 50: "Rushmore (Mt.) J 10776".
- **Index entries:** "Borglum (Gutzon) 4448, 4961-4963", at search pages 118 and 212. These are index pointers to the photograph entries, in which Borglum is the subject.
- **Claimant:** not visible in the snippets.

**1930 (v.25)**

- **Third-party photographs:**
  - "Rushmore (Mt.) through telescope at Rushmore View park, view. July 16, 1930 … JO 6744."
  - "Washington, head of, on Rushmore Mountain, Black Hills. © July 5, 1930; JO 6499."

**1929 (v.24, search page 245)**

- **Validation hit for Borglum's other works:** third-party photographs ("J O-" numbers) of works by Gutzon Borglum:
  - "Lincoln (Abraham) bust by Gutzon Borglum, Capitol, Washington, D.C."
  - "Lincoln (Abraham) statue by Gutzon Borglum, Newark, N.J."
  - Neighbouring entries in the same block: "Old market woman" and "Singing Tower".

  The registration numbers are garbled in the OCR. These are photographs, not registrations of the sculptures.

## Part B: renewals, 1955-1970

The volumes searched are CCE Third Series, Parts 7-11A: Works of Art. Each has a "Renewal Registrations" section and a title index that marks renewals "(R)".

| Year | IA identifier | Hits: "Borglum" | Notes |
|---|---|---|---|
| 1955 | catalogofcopyrig39711libr | 2 | JP3257: photo of Mount Rushmore, "sculpture by Gutzon Borglum", © Thomas J. Binek, 15Dec54. New registration, third party. |
| 1956 | catalogofcopyrig310711lib | 0 | |
| 1957 | catalogofcopyrig311711lib | 0 | |
| 1958 | catalogofcopyrig312711lib | 2 | "Mt. Rushmore replica. [4 heads in relief] By Gutzon Borglum. Plaster work. © Jack D. Mann", plus a cross-reference. New registration, third party. The registration number is cut off in the snippet. A "Rushmore" query (6 hits) also found third-party items: K51031 (Thos. D. Murphy Co., 2Dec57), GP18835 (Eden Plastics, 1Mar58) and a Barlow (C. V.) entry, GP1605. |
| 1959 | catalogofcopyrig313711lib | 0 | |
| 1960 | catalogofcopyri314711libr | 0 | |
| 1961 | catalogofcopyrig315711lib | 0 | |
| 1962 | catalogofcopyri316711libr | 0 | |
| 1963 | catalogofcopyri317711libr | 0 | |
| 1964 | catalogofco1964318711libr | 5 | K71929: "Mount Rushmore National Memorial [designed & supervised by Gutzon Borglum…]", © Brown & Bigelow, 2Dec63 (third-party print). GU37625: Lincoln Borglum, "Christ on the mountain" (plaster statue), 13Jul64 (his own new work). |
| 1965 | catalogofco1965319711libr | 0 | |
| 1966 | catalogofco1966320711libr | 3 | "America's Shrine of Democracy", Lincoln Borglum, 40 fr. color 35 mm filmstrip, © Lincoln Borglum, 1Apr66, JP9744. New registration of a filmstrip, not the sculpture. |
| 1967 | catalogofco1967321711libr | 0 | |
| **1968** | catalogofco1968322711libr | 9 | All are Solon H. Borglum works: [Bear no. 1] GU43059 and [Bear no. 2] GU43058, 26Dec68, claimants Harriet M. Borglum and Monica B. Davies (new registrations), plus cross-references. **No Gutzon or Lincoln Borglum renewal.** "Rushmore": 7 hits, all third party, including GP56881 and K83153, and a gypsum "Model of Mt. Rushmore memorial" by Superior Models, Inc. "Jefferson": 21 hits, none of them renewals. |
| **1969** | catalogofco1969323711libr | **0** | "Rushmore": 5 hits, all third-party 1968-69 items (K85278 Dexter Press, GP64947, GP63688). "Jefferson": 17 hits, none of them renewals. "G38930": 0 hits. "10Nov41": 0 hits. |
| 1970 | catalogofco1970324711libr | 16 | All are Solon H. Borglum works, as new registrations: GU45020, GU45081, and GU45082, which cites prior registration G61425 of 23Nov20. Also GU45114, a "Borglum" oil painting with MacGilvra as claimant. **No Gutzon or Lincoln renewal.** "Jefferson": 10 hits, none of them renewals. |

The table has no links. Each volume is at `https://archive.org/details/<identifier>`.

**Sensitivity check on the 1969 renewal section:**

- "renewal" returned 36 hits, including "RENEWAL REGISTRATIONS" headings.
- "Klevgaard" found the renewal entry for G39889 (© 28Mar42), renewed as R461448 on 13May69.
- "Phillips" (38 hits) found the renewals of G37383 and G37852 (1941 works, renewed 7Feb69 as R454767 and R454768).

So name and title queries do reach 1941-work renewals in this volume. The date token "Nov41" returned 0 hits even though other 1941-dated renewals exist. Date-token searches are therefore unreliable, and the negative relies on the name and title queries.

## Distinction summary

- **Registration of the sculpture or design itself:** only G 38930-38933 (10 Nov 1941; proprietor Lincoln Borglum; artist Gutzon Borglum). No renewal was found.
- **Third-party photographs, prints and postcards of Rushmore:** 1930 JO 6499 and JO 6744; 1932 J 10776, J 11502-11542 and J 11753-11798; 1936 I 15011 and J 15259; 1939 J 26925; 1941 K 48976-48987 and KK 10144; 1942 J 34046-34080 and K 50226-50237; 1955 JP3257; 1957 K51031; 1963 K71929. These protect only the photographers' and publishers' own contributions, not the sculpture.
- **Third-party artworks depicting Rushmore:** 1938 G 30172; 1939 G 33004; 1941 G 38953 (Christman); 1958 Jack D. Mann replica relief and Eden Plastics GP18835; 1968 Superior Models gypsum model.
- **Other Borglum works found (validation):** 1929 photos of Gutzon Borglum's Lincoln bust and Newark Lincoln; 1942 G 39301 "Lincoln" (Gutzon Borglum, artist); 1964 GU37625 (Lincoln Borglum, own statue); 1966 JP9744 (Lincoln Borglum, filmstrip); 1968-1970 Solon Borglum bronzes.

## Coverage gaps

1. **OCR only:** every result comes from archive.org OCR search. A garbled "Borglum" or "Rushmore" (split across lines, misread letters) could be missed. Mitigations:
   - Cross-checks used the names, titles and registration number.
   - The key 1941 entry was confirmed by reading the page image.
   - The sensitivity controls were positive.
2. **HathiTrust was not searched:** it returned HTTP 403.
3. **The Copyright Office Virtual Card Catalog was not searched:** it is offline (redirect to a 404 page). The card catalog could hold assignment or renewal cards that the printed CCE lacks, and the CCE pages carry the disclaimer "These entries alone may not reflect the complete Copyright Office record". A definitive answer would need a Copyright Office search (a paid search report) or the VCC once it is back online.
4. **Volumes not searched:**
   - 1925-1926 and earlier (Stone Mountain era): before the carving period.
   - Part 1 (books), so writings by or about Borglum were not covered.
   - The alternative 1933 scan, bub_gb_Ew5hAAAAIAAJ.
   - Third Series volumes after 1970. A late renewal would be invalid in any case.
5. **What the key entry depicts:** G 38930-38933 gives only the four presidents' names. It cannot say whether the works deposited were the mountain carving, the studio models or busts. Resolving that would need the Copyright Office deposit or application record.
6. **Claimants of the 1932 and 1938-1939 entries:** the proprietor headings for these third-party photo and art entries were not read. That does not affect the sculpture question.

## Page images fetched (single pages, for verification)

Each image is a single page, saved beside this record as cce_1941_entry.jpg (the entry only).

- `p1941_n458.jpg`: 1941, printed p. 407 (Class G header)
- `p1941_n459.jpg`: 1941, printed p. 408 (the Borglum entry)
- `p1941_460.jpg`: 1941, printed p. 409
- `p1969_n142.jpg`: 1969, Renewal Registrations, printed p. 125
- `p1969_n145.jpg`: 1969, title index, printed p. 128

## Secondary source

A general web search ("Mount Rushmore sculpture copyright Borglum registered public domain") found no secondary source that cites a registration or renewal record for the carving. The National Park Service's Borglum page, https://www.nps.gov/moru/learn/historyculture/gutzon-borglum.htm, confirms two facts: Lincoln Borglum continued the work after Gutzon's death in March 1941, and the work ended in October 1941.

## Lander ruling and confirming check (2026-12-20, ~18:05 UTC)

- **Lander ruling:** PROCEED. A work registered on 10 Nov 1941 under the 1909 Act had to be renewed in its 28th year
  (1968-69). Without that renewal it entered the public domain at the end of the first term, and the 1992 automatic
  renewal covers only works from 1964-1977. No renewal was found in the 1968-1970 Works of Art volumes, so the
  sculpture is in the public domain by non-renewal.
- **Confirming check of the Copyright Office Virtual Card Catalog (renewal cards for Borglum, Lincoln, 1968-1969):**
  not possible. `https://vcc.copyright.gov/` and `https://vcc.copyright.gov/browse` both return a 302 redirect to
  `https://www.copyright.gov/vcc/vcc-offline.html`, which returns HTTP 404. The catalog is still offline, and no
  other client was tried.
- **Residual risk:**
  - The negative result rests on OCR full-text search of the archive.org scans of the printed CCE, so a garbled entry
    could be missed.
  - HathiTrust full-text search returned HTTP 403.
  - The card catalog was offline.
  - Not searched: the 1925-26 volumes, the alternative 1933 scan, and the volumes after 1970. A renewal filed late,
    outside the 28th year, would have been invalid under the 1909 Act anyway.
  - A paid Copyright Office search (or the card catalog, once it is back online) would close the remaining gap.
