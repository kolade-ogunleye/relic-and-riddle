# rc89 privacy: small, dim and very large faces the blur missed

Defect (known since rc85's review): `src/privacy.py`'s first detection pass never proposes some faces of a crowd,
and loses a face when the photo or the face is dark. Both were published unblurred.

## Ground truth

Every photo of the read-only production sample (333: 251 pool photos, 82 beat images; 36 are artwork by their own
record and are never checked, leaving 297) and the 26 committed photos and fixtures. Each photo was viewed as a
thumbnail; on the photos with people, every box that any of seven detector passes (full size, half size, twice the
size, light evened, both, CLAHE, rc88's own) proposed at 0.45 or more was viewed close up and labelled. `photos.json`
holds the result as numbers and file names only: each face's box and mean brightness. **386 faces in 53 photos**: 25
under 11 px wide, 158 of 11 to 19, 143 of 20 to 39, 37 of 40 to 63 and 23 of 64 or more; mean grey level under 40 for
64, 40 to 79 for 149, 80 to 119 for 131 and 120 or more for 42. `other` holds heads turned away and faces in printed
photos on a wall: blurring them is neither a hit nor a false blur. No picture of anyone was committed or sent.

Two limits: a face that no pass proposed is not in the list, so the shares below are of the faces some pass can see;
and 26 faces were added after viewing the boxes of rc88 and of trial versions of this change.

## Root cause, with numbers

1. **A cap of 50 boxes, counted before overlapping boxes are merged.** `FaceDetectorYN.create(..., top_k=50)` keeps the
   50 best raw boxes, and YuNet gives about three a face. On the unfinished obelisk's visitors (photo 14, 12 MP) rc88
   blurred 12 of the 42 faces it finds without the cap; photo 12: 12 of 35; Kailasa 15: 10 of 21; the Pantheon beat
   images: 17 of 21 and 14 of 17. This is most of the defect, and it costs nothing to lift.
2. **The score falls with the light.** Of the 217 faces rc88 blurs, it keeps 206, 197, 182 and 156 in copies at 80, 65, 50 and
   35 % brightness.
3. **The score falls with size and focus, both ways.** Small soft heads score 0.25 to 0.54 under the 0.55 floor; a
   62 to 94 px face in noise (Pantheon, Wieliczka) scores 0.3 at full size and 0.85 at half size; a face that fills a
   26 MP portrait (1,781 px) is not found at full or half size at all, and scores 0.94 with the photo 640 px long.

Tiling at full size is not a fix: YuNet already runs at the photo's full size.

## Fixes compared

On the 85 photos labelled close up at that point (329 faces of 11 px or more, 766 other boxes some pass proposes):

| what is blurred | faces | false |
|---|---|---|
| rc88 (cap 50, score 0.55, second look) | 190 | 55 |
| the cap lifted | 250 | 80 |
| the cap lifted, and tiles at twice the size (four times the detection time) | 281 | 170 |
| the cap lifted, and the light evened | 258 | 107 |
| the cap lifted, and CLAHE | 261 | 112 |
| the cap lifted, and half size at 0.65 | 260 | 90 |
| every pass at 0.55 | 309 | 352 |
| **weak boxes (0.25) of the cheap passes, confirmed by the closer look at 0.55** | **285** | **54** |

No threshold of a single pass separates faces from textures; repeating the look at several small sizes does: a face
is found again, a texture is not. Chance that a random face ranks above a random other box: 0.89 by YuNet's best score
over all passes, 0.95 by its mean over eight small looks, 0.96 with the colour's distance from the surroundings.
The shipped rule adds a stricter bar for a box alone and a lower one beside a sure face, chosen on the same photos so
that false boxes do not rise. A fit of eight features cut the false boxes further, but by the box's colour saturation
and size, which fits this sample's amber room: skin under a coloured lamp is saturated too. Not used.

## What changed

`src/privacy.py`:
- `_further_faces` (new): after rc88's first pass, which is unchanged, three passes propose every box of 0.25 or more
  without the cap (`_further_passes`: half size, and light evened in 1,280 px tiles; `_whole_pass`: 640 px long),
  on the photo with its brightest parts brought to white (`_full_range`). A box is a face when its likeness is 0.90 (0.70 when YuNet scored
  it 0.80). Around those sure faces the 640 px tiles are looked over at twice the size (`_crowd_pass`), and a small
  box beside one (20 of its widths, alike in size) needs 0.55 (0.50 when YuNet scored it 0.55).
- `_likeness` (new): the mean score of eight looks with the box 12, 18, 26 and 38 px wide, each also mirrored, plus
  0.03 per unit of a*b* distance from the surroundings (8 at most). Many boxes share one sheet, aligned to YuNet's
  32 px stride so that a look scores the same wherever it lies.
- `_local_verdict`: a first-pass box with a likeness under 0.25 is no face, unless it is 64 px wide or more and found
  again at 0.50 (`REFIND_SURE_SCORE`). This pays for the new boxes: textures rc88 blurred are cleared.
- A failure in a later pass keeps what was found, blurs it for this run and does not cache it (fail closed).
- `_cache_path`: keyed by the photo's path and SHA-256 (`lineage.source_key`), the algorithm and the verifier.
  `ALGORITHM_VERSION` is `v11_likeness`. A complete check that finds no face leaves an empty `.nofaces` file under the
  same key, so a clean photo is checked once and not on every run. The blurred copy is written whole or not at all.

`docs/privacy.md`: the face rules, the cache's key and content. Tests: `tests/test_rc89_faces_in_crowds.py` (18) and
`tests/test_rc89_privacy_cache.py` (6), stand-ins for the model, no real face; 21 of the 24 fail on rc88.

## Result (`measure.py`, both versions run by it on the same photos; `rc88.jsonl`, `rc89.jsonl`)

| 297 production-sample photos | rc88 | rc89 |
|---|---|---|
| faces blurred, of 386 | 217 | 346 |
| of the 361 at least 11 px wide | 209 | 328 |
| faces rc88 blurs that rc89 does not | | 0 |
| false boxes (statues, carvings, drawings, textures, hands and clothes) | 187 | 175 |
| heads turned away, printed photos | 33 | 86 |
| kept in a copy at 80 % brightness, of those found at full | 206 of 217 | 340 of 346 |
| kept in a copy at 65 % brightness, of those found at full | 197 of 217 | 342 of 346 |
| kept in a copy at 50 % brightness, of those found at full | 182 of 217 | 341 of 346 |
| kept in a copy at 35 % brightness, of those found at full | 156 of 217 | 340 of 346 |

### Faces of 11 px or more still missed (33)

| photo | box x, y, w, h; grey level | why |
|---|---|---|
| derinkuyu_underground_city/01_commons.jpg | 3121, 927, 26, 34; 195 | blown out by the light behind |
| gol_gumbaz_whispering_gallery/14_commons.jpg | 2064, 423, 29, 36; 52 | dim gallery, out of focus, noise |
| gol_gumbaz_whispering_gallery/14_commons.jpg | 2600, 471, 22, 28; 46 | dim gallery, out of focus, noise |
| gol_gumbaz_whispering_gallery/14_commons.jpg | 2698, 462, 20, 25; 53 | dim gallery, out of focus, noise |
| kailasa_temple_monolith/01_commons.jpg | 2874, 3235, 104, 106; 70 | the box lies on his ear: the same man's face has its own box and is blurred |
| kailasa_temple_monolith/04_commons.jpg | 1036, 1341, 13, 16; 85 | profile, 13 px |
| kailasa_temple_monolith/06_commons.jpg | 3303, 2773, 12, 15; 74 | head turned or half behind another, 11 to 12 px |
| kailasa_temple_monolith/06_commons.jpg | 3494, 2769, 11, 14; 51 | head turned or half behind another, 11 to 12 px |
| kailasa_temple_monolith/07_commons.jpg | 2241, 1675, 16, 19; 4 | head bent, in black shade (grey level 4) |
| kailasa_temple_monolith/13_commons.jpg | 1828, 1564, 14, 18; 64 | profile against the carving behind her |
| kailasa_temple_monolith/15_commons.jpg | 628, 1688, 23, 31; 26 | half behind an arm, in shade |
| kailasa_temple_monolith/17_commons.jpg | 1380, 1593, 29, 40; 12 | backlit, black (grey level 12) |
| roman_self_healing_concrete/08_commons.jpg | 2479, 2415, 22, 29; 133 | **clear face at the very bottom edge**: 40 face widths from the nearest sure face, so not looked over again |
| roman_self_healing_concrete/08_commons.jpg | 2510, 2408, 34, 42; 215 | **clear face at the very bottom edge**: 40 face widths from the nearest sure face, so not looked over again |
| roman_self_healing_concrete/15_commons.jpg | 5106, 2631, 13, 16; 92 | head bent, turned away |
| roman_self_healing_concrete/17_commons.jpg | 2645, 2416, 11, 12; 50 | turned away or bent, 11 px |
| roman_self_healing_concrete/17_commons.jpg | 4541, 2486, 11, 15; 148 | turned away or bent, 11 px |
| unfinished_obelisk_aswan/10_commons.jpg | 276, 824, 17, 22; 73 | behind a camera, or turned away |
| wieliczka_salt_mine/04_commons.jpg | 4479, 1913, 65, 90; 34 | a second box on a woman whose face is blurred |
| run_gol_gumbaz_whispering_gallery_1793797514/beat_images/beat02_2.jpg | 714, 1843, 13, 15; 103 | **face in the shade of a white cap**, facing the camera, 13 px |
| run_odessa_catacombs_1793970685/beat_images/gap07_2.jpg | 1664, 1515, 51, 79; 76 | archival, under a helmet, black |
| run_roman_self_healing_concrete_1793019615/beat_images/beat04_1.jpg | 2342, 3810, 30, 46; 87 | behind a cap, hair or another head, or black |
| run_roman_self_healing_concrete_1793019615/beat_images/beat04_1.jpg | 2348, 3790, 16, 19; 45 | behind a cap, hair or another head, or black |
| run_roman_self_healing_concrete_1793019615/beat_images/beat04_1.jpg | 2583, 4044, 28, 38; 20 | behind a cap, hair or another head, or black |
| run_roman_self_healing_concrete_1793019615/beat_images/beat04_2.jpg | 1303, 3422, 21, 27; 31 | behind a cap or another head, black |
| run_roman_self_healing_concrete_1793019615/beat_images/beat04_2.jpg | 1956, 3458, 12, 17; 31 | behind a cap or another head, black |
| run_roman_self_healing_concrete_1793019615/beat_images/beat04_2.jpg | 1310, 3448, 27, 37; 43 | behind a cap or another head, black |
| run_roman_self_healing_concrete_1793024565/beat_images/beat04_3.jpg | 1982, 4324, 34, 44; 62 | grey hair, turned away, noise |
| run_roman_self_healing_concrete_1793024565/beat_images/gap09_1.jpg | 1318, 3193, 13, 17; 36 | soft, in shade, 13 px |
| run_wieliczka_salt_mine_1793538298/beat_images/beat10_2.jpg | 2929, 1755, 17, 22; 131 | profile or bent head in noise |
| run_wieliczka_salt_mine_1793538298/beat_images/beat10_2.jpg | 978, 2256, 41, 54; 91 | profile or bent head in noise |
| run_wieliczka_salt_mine_1793538298/beat_images/beat10_2.jpg | 4082, 2910, 25, 33; 120 | profile or bent head in noise |
| run_wieliczka_salt_mine_1793538298/beat_images/beat10_2.jpg | 3138, 3198, 34, 44; 57 | profile or bent head in noise |

### New false boxes (30; of rc88's 187 boxes, 145 remain)

| photo | boxes | on |
|---|---|---|
| amber_room_heist/10_commons.jpg | 1 | a visitor's cap and blue sleeve |
| gobekli_tepe_enclosure_d/05_commons.jpg | 1 | stones |
| kailasa_temple_monolith/07_commons.jpg | 1 | a visitor's shoulder |
| kailasa_temple_monolith/15_commons.jpg | 2 | visitors' hands and clothes |
| kailasa_temple_monolith/17_commons.jpg | 1 | an arm |
| odessa_catacombs/16_commons.jpg | 5 | figures in wall posters, in masks |
| richat_structure_sahara_eye/01_commons.jpg | 1 | satellite view |
| unfinished_obelisk_aswan/12_commons.jpg | 5 | visitors' arms, a leg, a chest |
| unfinished_obelisk_aswan/14_commons.jpg | 4 | visitors' chests, a hand with a camera, arms |
| wieliczka_salt_mine/03_commons.jpg | 1 | dark wood |
| run_roman_self_healing_concrete_1793019615/beat_images/beat04_2.jpg | 1 | a visitor's body or a texture beside faces |
| run_roman_self_healing_concrete_1793024565/beat_images/beat04_3.jpg | 1 | a visitor's body or a texture beside faces |
| run_roman_self_healing_concrete_1793331048/beat_images/beat04_1.jpg | 2 | a drawing with people |
| run_wieliczka_salt_mine_1793538298/beat_images/beat07_2.jpg | 1 | a stain |
| run_wieliczka_salt_mine_1793538298/beat_images/beat10_2.jpg | 2 | a lit statue; a floor lamp |
| run_wieliczka_salt_mine_1793541015/beat_images/beat05_1.jpg | 1 | a stone statue's face |

### Dimmed copies

The table's last four rows. rc89 loses 4 to 6 of its 346 faces in each dimmed copy, ten different faces in all; rc88
loses 11 to 61 of its 217. Nine of the ten rc88 never found at any brightness, and one is a second label on a man
whose face has its own box. They sit at a threshold (a score of 0.25, a likeness of 0.55 or 0.90), and rounding to 8
bits moves them, mostly by about 0.02. So "a dimmed copy loses none" is met for all but these, not in full.

## Time

CPU time a photo, 24 photos drawn at random from the sample (13.6 MP on average), six OpenCV threads, on a shared
machine at full load: rc88 8.1 s, rc89 29.4 s (3.6 times). The passes: rc88's own a quarter, the light evened a third,
the closer looks a quarter to a third, crowds the rest.

A production run prepares 23 photos in the middle case and 41 at most (34 runs of the sample; its `image_prep` stage
takes 101 s in the middle case, 315 s at most). With six logical processors that is an estimated 1.5 to 3 minutes
more for the middle case and 3 to 5 for the largest, on a run of 30 to 50 minutes, the first time each photo is seen;
a slower processor stretches it. It was **not** measured on the production host. After that nothing is looked at
again: rc88 checked every photo without faces on every run, about two thirds of them, and now the `.nofaces` mark
answers for them (0.2 s for two photos, against 35 s the first time). Memory stays bounded: the new passes work on
half-size, 640 px and tile-sized pictures.

## Cached results and booked posts

- A copy made by rc88 has another key: every photo is checked again on its next use, and the new copy is written
  beside the old one. Nothing rewrites, moves or removes an old copy.
- A booked carousel is drawn at its slot from the files its plan records (path and SHA-256); a booked Reel, Story and
  cover are finished files. None of them goes through `src/privacy.py` again, so none changes and none is held
  (`test_a_booked_carousel_keeps_the_copy_it_was_approved_with`: the plan's photo check passes after the new detector
  ran). The other side of this: a booked post in which rc88 missed a face still goes out as approved. Only a new
  render blurs it.
- A Regenerate or a re-render whose opening photo has blurred faces gets a new copy, so an AI motion clip bought for
  the old copy is not reused (it is matched by the picture's path) and one new clip may be bought. That is right when
  a face was missed; it also happens when the faces are the same.

## Deviations and open points

- The labels were made by the builder, and the thresholds were chosen on the same photos. The development
  checkout's photos (QF-50's labels, and the three development photos of `scripts/check_real_small_faces.py`) were
  not read from this worktree; its three production photos pass. They are the natural holdout for the reviewer.
- Not every clear face is found: the two at the bottom edge of the Pantheon photo and the man in the white cap
  (table above). Looking the whole photo over at twice the size finds the first two, at four times the detection time
  and three times the false boxes.
- **For the operator: archival portraits.** Three archival photos of men in a Voynich run (`line05_1` to `line05_3`,
  found for a narration line) had no blur at rc88, because their faces were too large for the detector. They are
  blurred now, as the standing rule says (archival photos are blurred like any other), so a picture meant to show who
  someone was shows a blurred face. If named historical people should stay visible, that is a new rule to decide.
- `is_artwork` skips the whole check when a photo's record contains a word such as "manuscript" or "miniature". Two
  of the 36 photos it skips here are photographs of buildings (a Gol Gumbaz beat image and the Beinecke Library), and
  the library one shows a person 8 px wide. A larger visitor in such a photo would not be blurred. Not changed here.
- `src/fb_photo_card.py` (off by default) draws the original photo and never calls `src/privacy.py`: its visitors
  would be posted unblurred. To fix before `FB_PHOTO_CARDS` is turned on. Not changed here (another lane's file).
- Statues, mannequins and posters that look like faces are still blurred (rc85's open point).
- With `FACE_VERIFY_CLOUD=true` nothing changes but the cache key: the further passes run only on this machine's own
  check. With `FACE_VERIFY_CLOUD_AMBIGUOUS=true` the faces they add in an art-like photo are asked about too, so a
  crowd costs more calls. Both are off.
