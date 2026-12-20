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
112 px wide, each also mirrored. The box is blurred only when one of the four looks finds a face at the same spot
(its box holds the candidate's centre, half to twice its width) scoring at least 0.20 (`REFIND_MIN_SCORE`). When
the detector cannot run, the box is blurred (fail closed); a cascade box (YuNet could not run) is kept as before.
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
| non-faces blurred | 436/900 | 354/900 |
| Borobudur 03 foliage blurred | 1/1 | 0/1 |
| Borobudur 19 visitors blurred | 11/11 | 11/11 |
| Borobudur 07 visitors blurred | 2/2 | 2/2 |
| rc84 dev run beat02_3 visitor blurred | 1/1 | 1/1 |
| KITLV relief 01 / 15 carved faces blurred | 17/18, 7/9 | 10/18, 6/9 |

Second-look score (best of four), over the candidates the earlier checks keep: faces min 0.288, 2nd percentile 0.43,
median 0.88; the foliage 0.147. A floor of 0.30 would have lost one face (0.288, a visitor in Whispering Gallery 29);
0.20 loses none. The 16 faces missed before and after are the same (under 0.3 % of the shorter side or under
YuNet's 0.55: QF-50's known misses).

## Open

The second look clears textures, not carvings: a carved or cast face is found again (Buddha statue in the rc84 dev
run's beat04_2: 0.87; most KITLV relief faces 0.6 to 0.9). Those stay blurred, as docs/privacy.md says, unless the
photo's record marks it as artwork, or `FACE_VERIFY_CLOUD_AMBIGUOUS` (operator setting, paid Gemini) clears the crops
in an art-like photo. A colour rule (face hue equal to the stone around it) separated the art-like candidates measured
here (faces 5.4 or more in a*b*, most carvings under 2) but cannot tell a grey-stone colour photo from a monochrome
one, where every living face has the colour of its surroundings; it was not shipped.

Files: `measure.py`, `measurements.json`, `borobudur_faces.json`, `borobudur03_before_after.jpg` (half size: the
photo and the box's surroundings, before and after), `borobudur19_visitors_still_blurred.jpg`.
Tests: `tests/test_rc85_face_found_again.py` (9; on acc59587 9 failed, on the fix 9 passed);
`tests/test_qf50_local_face_verify.py` stubs the second look (its first pass is a stub YuNet), no expected value
changed.
