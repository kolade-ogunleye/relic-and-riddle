# rc90 faces: who is blurred, measured on the pictures a viewer sees

Defect (owner, 24 Dec 2026): a photograph of a carved relief went out with ten stone faces blurred, and five of six blurs
of a cave episode were rock. rc88 did the same.

**The owner decided:** the narrow rule below, and an off switch in the bot.

## Part 1: what rc89's check does to delivered pictures

Every finished run of the read-only production sample and of the development output: 99 runs. Each still and each shot of
each video was matched to its original photo by content (SIFT features and a similarity transform), so the crop and the
zoom are the delivered ones; the boxes of rc89's check on the original were carried into the picture. 2,033 pictures of
341 originals. Every distinct box and labelled face (591) was looked at close up. The videos themselves were made by
older releases.

**Recognisable** means a living face at least 20 px wide on the 1080 px picture, not hidden and not turned away: the
"recognise" grade of IEC/EN 62676-4, 125 px per metre, on a face about 0.16 m wide. The standard is quoted from memory (no
outside request in this lane); its "identify" grade would be 40 px.

| picture | pictures | with a blur | recognisable living person | too small or turned | archival people | art, stone | nothing | recognisable, NOT blurred |
|---|---|---|---|---|---|---|---|---|
| Reels | 1,035 | 186 | 65 | 728 | 44 | 160 | 110 | 0 |
| 16:9 videos | 66 | 6 | 0 | 2 | 0 | 0 | 5 | 0 |
| Stories | 197 | 51 | 20 | 140 | 0 | 35 | 23 | 0 |
| carousel, both copies | 636 | 151 | 37 | 520 | 106 | 191 | 117 | 4 |
| covers | 99 | 24 | 0 | 10 | 0 | 53 | 18 | 0 |
| all | 2,033 | 418 | 122 | 1,400 | 150 | 439 | 273 | 4 |

Of 2,384 blurs, 5 % are on a person who could be recognised. 385 of the 418 blurred pictures show none.

Not matched: 295 stills and the video stretches without a photo. They were looked through: maps, cards, plain rock and
sky, and photos matched elsewhere, some with the obelisk's small crowd. Moving film and AI clips are not checked.

## Root cause

The check asked "is there a face anywhere in the full photo?", not "can a viewer recognise a living person in the
picture we show?". It judged a 24-megapixel original at 0.3 % of its shorter side, about 9 px in a frame, and had been
widened twice so as to miss nobody. YuNet finds carved, painted and printed faces as readily as living ones, and the
colour of the stone was asked about only for some boxes, in photos whose record held one of a list of words.

## The rule

`docs/privacy.md` has it in full. In short:

1. Artwork, and an archival photo (75 years old by its record and in one tone), is never looked at.
2. A face under 20 px at the deepest zoom of its format is left alone. YuNet's box is narrower than the face, 0.85 of it
   or more on three faces of four (measured on 111 labelled ones), so the limit on the box is 17 px.
3. The others must look like a face in eight small looks, or be found for sure in a second look near a portrait's size;
   have another colour than what is around and under them; and hold more than one ink. A box the second look hardly finds
   is no face, however much the small looks like it: that is stone.
4. Beside two such faces, a weaker one is blurred too, if the second look finds something there.

## Round 2: what the independent review found, and what changed

- **A word in the title exempted a photo (F1).** Three real photos of people, titled "At the relief wall", "Aswan, the
  unfinished statue" and "My friend wearing a mask", went out unblurred. The exemption by the record's words is gone; it
  saved one box on the 23 photos it covered. The three photos under four titles each: 12 of 12 blurred now.
- **Carved stone was blurred (F2).** Two stones of a temple wall, because two visitors stood beside them. The first note
  had measured that pool on copies 3,000 px wide, where they do not appear. Everything below is measured on the photos
  at their real size.
- **Side views were missed more often than others (F3):** 8 of 33 profiles against 1 of 81. Causes: YuNet proposes a
  profile at some sizes and not at others (the photo is looked at in four sizes now, the first as large as it is shown),
  and only boxes of 64 to 192 px had the second look (all up to 192 px have it now).
- A run takes the switch's value when it starts, not at its first picture (F4). Settings that cannot be read mean
  blurred (F5). A face labelled 20 to 23 px is no longer dropped for its narrower box (F6). A colour photo is not
  archival by its year, and a later year in the title or a category cancels the undated case (F7).

## Result

**The reviewer's labelled faces** (photos outside the ones first measured, 20 px or more at the deepest zoom):

| | faces | rc89 misses | first version misses | now misses |
|---|---|---|---|---|
| all | 113 | 3 | 9 | 4 |
| profile | 32 | 3 | 8 | 3 |
| front and three-quarter | 81 | 0 | 1 | 1 |
| darker skin | 8 | 0 | 2 | 1 |
| glasses | 23 | 0 | 2 | 1 |
| hat or head covering | 15 | 1 | 2 | 1 |
| mask or hand over the face | 4 | 1 | 2 | 2 |

(The review counts 114 faces and 33 profiles; one of them is 19.8 px by this script's arithmetic. It is blurred.) No face
the first version blurred is lost. Three of the four missed are missed by rc89 too; the fourth wears a mask and dark goggles,
36 px wide. Wrong boxes on the reviewer's 56 photos without people: rc89 84, first version 6, now 5.

**The pools at real size**, every box looked at:

| pool | photos | boxes | on visitors | wrong |
|---|---|---|---|---|
| Borobudur | 20 | 15 | 15 | 0 |
| Colossi of Memnon | 20 | 19 | 19 | 0 |
| Gol Gumbaz | 30, and 7 of production | 5 | 3 | 2 (one turret against the sky, in both copies of one photo) |
| Great Zimbabwe | 2 | 0 | 0 | 0 |

The Monte Alban pool has no photo on this machine.

**The same 2,033 delivered pictures and labels as in Part 1:**

| on delivered pictures | rc89 | first version | now |
|---|---|---|---|
| pictures with a blur | 418 | 109 | 149 |
| recognisable living people rc89 blurs that are missed | | 0 | **0** |
| blurs on art, stone, archival people and nothing | 862 | 34 | **58 (93.3 % fewer)** |
| blurs on people too small or turned | 1,400 | 422 | 624 |

What is still blurred wrongly: a poster's face (10 pictures of one photo) and a mannequin in a gas mask (10, the
same photo), the painted figures of a diorama (8), amber, gilding and a carved medallion (15), knobs of a bronze
dodecahedron (5), a painted wooden Madonna (2), a turret (2), roofs (2) and four single ones.

**The trade-off, decided.** Finding side views as often as rc89 costs wrong boxes. Three settings on the same data:

| setting | profiles missed, of 32 | others missed, of 81 | wrong, 56 photos without people | rc89's own faces lost | wrong blurs, delivered pictures |
|---|---|---|---|---|---|
| no second look for a doubtful box | 5 | 1 | 5 | 34 | 42 |
| second look, box of 18 px or more | 3 | 1 | 5 | 32 | 49 |
| **second look, box of 17 px or more (shipped)** | **3** | **1** | **5** | **29** | **58** |

The ruling was 18 px, unless one of the three faces that only 17 px finds is a person a viewer could recognise. All three
were looked at, at the size of a Reel's deepest zoom:

| face | there | in the pictures made so far | recognisable |
|---|---|---|---|
| a man in a crowd | 21 px, turned away, in shade | none matched | no |
| a man taking a photo | 21 px, cap, dark glasses, hands before his mouth | 17 px at most | no |
| a man with a phone | 20 px, facing the camera, nothing hidden | 11 px, carousel slides | **yes, in a Reel** |

So the limit stays at 17 px. At 18 px a Reel of the third photo could show his face. Keeping 17 px
costs about 9 more wrong blurs on the 2,033 pictures.

**Known limits.** The second look adds four wrong blurs that come back in several pictures: one diorama figure (8 pictures),
an amber flower (5), a carved medallion (2) and a carved crucifix (1). The rule is not tuned for them.

**rc89's own labelled faces**, 20 px or more at a Reel's deepest zoom, in whole photos that are not archival: 25 of the 388 rc89
finds are not blurred any more (44 in the first version). Four are an undated sepia family portrait about a hundred years old and
one an old studio portrait. The others: masked faces (38 and 70 px), black profiles or faces in shade
(31 to 84 px), and faces half hidden by others or out of focus. (The table above counts 29 of 395 with the same
rule on another list: it still holds the seven archival faces.)

**Speed.** 16 photos, one after the other: rc89 105 s (258 s of CPU), now 37 s (95 s of CPU).

The thresholds were set on the reviewer's set, rc89's labels and the pools together, at values where neighbouring ones give
the same counts; all of these photos have now been used, so none of them is an unseen test any more.

## What changed

- `src/privacy.py`: the rule. One detector, four looks from the delivered size down; the further passes, tiles, evened light,
  `FACE_THOROUGH_CHECK` and the first pass's own verdict are gone. The number of blurred faces is in the copy's lineage.
- `src/face_blurring.py` (new), `src/control.py`, `src/telegram_ui.py`: Status, "Face blurring: on/off".
- `main.py`, `src/telegram_bot.py`: the review card's line ("Faces blurred: 3 in 2 pictures" or "Face blurring off"); the
  16:9 video asks for its own frame; a reserve photo without a blur is taken first.
- `src/picture_coverage.py`: a punch-in is checked as the picture it becomes. `src/then_now.py`: the then-and-now graphic
  drew both photos unchecked; it blurs them now.
- `scripts/check_real_small_faces.py` and the tests of the removed passes are deleted.

## What is made again

- Booked and approved posts: nothing. Their copies stay where they are and are drawn by path and SHA-256.
- The blurred copies: every photo a new run uses is looked at once more (`v13_second_look`).
- A paid motion clip is used again only when its photo's copy is the same picture. A clip made from a copy with a blur
  this rule drops is not: a regeneration of that run buys it again (about $0.84 each).

## Limits

- **Another crop or photo instead of a blur:** only the reserve photos are ordered so. The scene plan does not know which
  candidates carry a blur; telling it would change its choices for every run and needs its own measurement.
- The blur is made before the crop is chosen, so the size is reckoned at one zoom, 1.485: a photo shown again, at the end of
  its push. The review found 77 of 1,035 Reel shots tighter than that, 14 of them punch-ins (checked as their own
  picture), most of the others by less than a quarter. A face of 16 to 20 px at 1.485 can pass 20 px there and is not
  blurred.
- An undated colour or sepia photo is checked like a new one, however old it looks.
- Colour cannot tell in a black-and-white photo: statues in one that is dated after 1951 are blurred.

Counts only: the boxes, labels and photo names stay out of the repository, and no picture is committed.
