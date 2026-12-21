# rc85: face privacy, a second look before a blur

## Defect

Production Borobudur run 57 (`review_proxy.mp4`, 0:29 to 0:33): a soft blurred smear on tree foliage in a misty
jungle photo. The automated video check called it "an unnatural blur patch on the foliage ... likely an artifact of
an automated face-blur filter". The photo is the pool's `Borobudur, Indonesia (26161201276).jpg` (dev pool photo 3,
"Sunrise at Borobudur"; its record names no art).

## Root cause

With `FACE_VERIFY_CLOUD=false` (the default since QF-50) a YuNet box is blurred when its score is at least 0.55, it
is not too small or too large for its score, and it is not a printed letter (`privacy._local_verdict`). On photo 3
YuNet proposes one box, 203 x 251 px on the tree at (1000, 1847), score 0.734 and 3.8 % of the shorter side: every
check passes, and `detect_human_faces` returns it. Re-running the rc84 code on the photo reproduces the production
smear (`borobudur03_before_after.jpg`, left). Nothing in the local check asks whether the box looks like a face
anywhere but at the one scale YuNet happened to see it.

## Fix

`privacy._found_again`: the box and one box size around it are looked at again by YuNet with the box 64 px and
112 px wide, each also mirrored. A box at least 64 px wide (`REFIND_MIN_WIDTH`) is blurred only when one of the
four looks finds a face at the same spot
(its box holds the candidate's centre, half to twice its width) scoring at least 0.20 (`REFIND_MIN_SCORE`). A
narrower box is not looked at again and stays blurred, as in rc84 (review round 1, below). When the detector cannot
run, the box is blurred (fail closed); a cascade box (YuNet could not run) is kept as before.
`ALGORITHM_VERSION` is now `v10_found_again`, so the blurred copies cached under rc84 (the foliage one included) are
made again. The cloud verifier (`FACE_VERIFY_CLOUD=true`) is unchanged.

## Measurements (`python measure.py <repo root> <photos root>`)

Every labelled YuNet candidate on the development photos (QF-50's `dev_faces.json`, 291 photos with YuNet boxes,
plus `borobudur_faces.json`: 15 Borobudur photos, 59 candidates, labelled by viewing each crop). 306 of 306 photos
present with matching SHA-256. Real `detect_human_faces`, first pass replayed, second look on the real model.
"before" = this code with `REFIND_MIN_SCORE = 0` (the rc84 behaviour).

| | before (rc84) | after |
|---|---|---|
| faces blurred | 320/336 | 320/336 |
| non-faces blurred | 436/900 | 395/900 (354 without the 64 px gate) |
| Borobudur 03 foliage blurred | 1/1 | 0/1 |
| Borobudur 19 visitors blurred | 11/11 | 11/11 |
| Borobudur 07 visitors blurred | 2/2 | 2/2 |
| rc84 dev run beat02_3 visitor blurred | 1/1 | 1/1 |
| KITLV relief 01 / 15 carved faces blurred | 17/18, 7/9 | 11/18, 7/9 |

Second-look score (best of four), over the candidates the earlier checks keep: faces min 0.288, 2nd percentile 0.43,
median 0.88; the foliage 0.147. A floor of 0.30 would have lost one face (0.288, a visitor in Whispering Gallery 29);
0.20 loses none on this set, but see review round 1: this set is mostly raw photos, not the upscaled, colour-balanced
beat images production blurs.

## Review round 1: small faces are not looked at again

The first version cleared real visitors' faces 11 to 38 px wide in production and development beat images
(Pantheon crowd, Wieliczka, Gol Gumbaz: second look 0.00 to 0.18). The look upsampled them 2 to 10 times, and a
soft, dark, noisy head scaled up is not found again. On the labelled faces, darkened to 35 %, at half contrast or as
JPEG quality 35, 19 faces fell under 0.20 in at least one (14, 13 and 4): all 10 to 38 px wide but one of 56 px. Fix: a box narrower than the
first look (`REFIND_MIN_WIDTH = REFIND_WIDTHS[0]`, 64 px) is not looked at again, so its blur is rc84's. Labelled
faces 64 px and wider (59): second look at least 0.537 on the photo, 0.235 darkened, 0.269 at half contrast, 0.562
as JPEG q35 and 0.59 at half size.

Full scan (`full_scan.py`, `full_scan.json`): every photo the pipeline may blur, with the real model and local
verification: 1,249 photos (625 development assets, 264 production-sample assets, 217 development and 143
production-sample beat images; the review's 630 plus the other 619, the same code). rc84 blurs 1,903 boxes there.

| | first version (4b295b18) | now |
|---|---|---|
| rc84 boxes cleared | 216 | 99 (76 to 606 px wide) |
| of them real faces | at least 10 (11 to 32 px) | 0 |
| beat-image boxes cleared (dev / production sample) | 33 / 36 | 12 / 8 |
| Borobudur 03 foliage (203 px, 0.147) | cleared | cleared |

All 99 cleared boxes were checked by eye: desert and rock textures, Pantheon coffers and Roman brick walls, gilded
and amber ornaments, manuscript and map pages, the Borobudur reliefs (carved), a painted icon, glass, flowers, a
lamp-lit floor (its 14 to 18 px visitors keep their own blurs), the foliage. None is a face.

Variants: every box 64 px or wider that rc84 blurs (527) was looked at again on the photo darkened to 35 %, at half
contrast, as JPEG q35 and at half size. 92 looks (55 boxes) fall under 0.20 where the photo itself keeps the box.
One is a real face: a visitor reflected in an Amber Room mirror (development and production asset 08, 144 px,
0.73 on the photo). For each, the whole photo was transformed and the real `detect_human_faces` run on it: rc84
itself blurs the spot in 6 of the 101 variant photos (a Derinkuyu rock arch twice, an amber ornament, desert, roof
tiles, a paper sign), and rc85 clears those 6; in the others, the mirror face included, rc84's first pass does not
find the spot at all. Faces lost against rc84: 0, on the photos and on their variants.

`beat_faces.json` adds the beat images to the labelled set: the 11 small visitors' faces named by the review (all
blurred now), the 20 beat-image boxes still cleared (none a face), and the mirror face. The 16 faces missed before and after are the same (under 0.3 % of the shorter side or under
YuNet's 0.55: QF-50's known misses).

## Open

The second look clears textures, not carvings: a carved or cast face is found again (Buddha statue in the rc84 dev
run's beat04_2: 0.87; most KITLV relief faces 0.6 to 0.9). Those stay blurred, as docs/privacy.md says, unless the
photo's record marks it as artwork, or `FACE_VERIFY_CLOUD_AMBIGUOUS` (operator setting, paid Gemini) clears the crops
in an art-like photo. A colour rule (face hue equal to the stone around it) separated the art-like candidates measured
here (faces 5.4 or more in a*b*, most carvings under 2) but cannot tell a grey-stone colour photo from a monochrome
one, where every living face has the colour of its surroundings; it was not shipped.

Files: `measure.py`, `measurements.json`, `borobudur_faces.json`, `beat_faces.json`, `full_scan.py`,
`full_scan.json`, `borobudur03_before_after.jpg` (half size: the photo and the box's surroundings, before and
after; trees only). The visitor results (Borobudur 19's 11 faces, and the small visitors of review round 1) are
recorded as counts, paths-free box sizes and scores, not as pictures: no crop of a real person's face is committed,
and the production sample never is (its photos appear in `beat_faces.json` and `full_scan.json` only as
"production sample" and a SHA-256 prefix).
Tests: `tests/test_rc85_face_found_again.py` (16; on acc59587 the first 9 fail; on 4b295b18 the 7 round-1 tests
fail: the stub small box, and the six real beat-image visitors, which run where `RR_FIXTURE_REPO` names the
development checkout and the production sample and skip elsewhere);
`tests/test_qf50_local_face_verify.py` stubs the second look (its first pass is a stub YuNet), no expected value
changed.
