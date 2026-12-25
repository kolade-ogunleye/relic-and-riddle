# rc92 graphics: word cues, the map, the number, the span

For the Reel (9:16). The documentary keeps its drawings; the carousel's map slide draws the locator for itself.

## A. Shared parts

| Rule | How it is held | Test |
|---|---|---|
| A figure meets its word | a number is in on it over eight frames; a date or a drawing starts 0.1 s before it and is in after 0.25 s (`beat_cues.plan`) | `test_the_figure_is_in_on_its_word_and_stands_two_seconds` |
| A figure is cued only where its own fact is said | its unit follows the number, or a telling word of its label is in the sentence (`beat_cues.said_at`) | `test_a_figure_is_cued_only_where_its_own_fact_is_said` |
| The clip lasts its beat, no freeze | `graphics.draw_for_beats`, `clip_frames` | `test_a_clip_is_drawn_at_its_beats_exact_length` |
| Read in time, or the photograph stands | `graphic_timing.reading_end`; a card's line is shortened first; the review card names a lead figure left out | `test_a_card_is_read_as_it_is_drawn...`, `test_the_review_card_names_a_lead_figure...` |
| An approved storyboard's graphic stays | `plan_scenes`; the review card says what cannot be read there | `test_an_approved_graphic_stays...` |
| An uncertain figure is drawn as one | `figure_gate.bind_hedge`: also perhaps, may be, said to be, probably, as early as; a disputed fact's figure is never bare | `test_an_uncertain_word_reaches_the_card` |
| Drawn whole once | before the plan a Reel's graphic is its resting frame; only what is shown is drawn whole | `test_before_the_plan_a_reels_graphic_is_its_resting_frame...` |

## B. The map (`src/map_card.py`)

The place the line names, large, its country under it at up to 62 % of the name's size, the country lit in the brand's
gold, the pin growing on its own spot, at most one sea and two neighbours small. The words stand at sea or wholly on the
lit country in ink; the framing is chosen for that by the land alone, before any map is drawn. The view closes in from
1.5 times wider (1.12 with the words on the country) and pushes 3.5 % a second to the last frame.

- **The place is the one the line names** (`beat_cues.place_said`): "Damascus", not "Damascus Old City"; "Odesa" as the
  voice has it; never "Damascus steel" nor "Peruvian surgeons". A country named alone is shown whole, without a pin.
- **Contested ground:** no country lit, no claimant named (`test_contested_ground_is_no_claimants`).
- **A country too small to see** opens the view until land and sea tell where it is. A name in another script, or of nine
  words, gives way to the next wider one.

## C. The span (`src/span_card.py`)

Two dates said in one sentence: one bar from the first word to the second, one gold statement, the time between them,
reckoned by `figures.elapsed`. No cut falls inside a spoken span (`scene_planner.spoken_wholes`). Where the beat is too
short for the dates' labels, the dates and the interval stand alone.

## D. The number (`src/number_card.py`)

One figure, stacked on one left edge: its hedge on a line of its own, digits 170 to 300 px high with the unit on their
baseline, and what is counted, in the facts' own words, at 54 to 56 px. Each doubt is said once, and the sheet's is never
dropped. The photograph is whole until the figure; its own light then falls behind the words. The figure comes in over
eight frames and is in on its word, the unit four and the phrase eight frames later; it stands 2.2 s or more, or the
photograph stands. The block moves between y 320 and 980 for the picture; the number is not made smaller for it.

What the fact sheets give, against the cards:

| Topic | Fact sheet | Card |
|---|---|---|
| Odesa, 73 days | "by one estimate" | By one estimate / 73 DAYS |
| Voynich, 20 to 25 | "by one estimate" | By one estimate / 20 to 25 |
| Nazca, 30 miles | "by one estimate" | Up to / 30 MILES / Longest line, by one estimate |
| Derinkuyu, 280 feet | "approximately 85 metres" | About / 280 FEET / Depth of Derinkuyu Underground City |
| Hal Saflieni, 7,000 | "the remains of approximately 7,000 individuals" | About / 7,000 / Remains of individuals |
| Borobudur, 72 | no doubt stated | 72 |
| Gol Gumbaz, 144 feet | "by one estimate", an external diameter | none on the line about a whisper crossing the dome |

## Rounds

**Round 1**
1. The sea off China was drawn as land: Chile, opposite on the globe, ringed the whole view. Fixed in `geo.polar_polygons`.
2. Every contested ground of the world framed Laayoune's view. Now the site's own alone.
3. Turkey ran out of the frame from the Golden Horn. The pin moves aside and the view opens until 90 % is in.
4. The shade behind the words read as a dark cloud. It now takes only the depth the ground needs.
5. Borders too heavy against the base's scale.
6. A straight apostrophe in XI'AN.
7. The pin small against a lit China.

**Round 2**
1. Borders ran through the letters (Damascus). They were blurred there, then the blur
   smeared the Caspian's coast (Meybod): now the lines alone are taken out behind the words and the coasts stay sharp.
2. The sea's name stood on the title like a kicker (Borobudur). Kept 70 px further off.
3. The title covered Sardinia and the tip of India. Lit country under the words now counts against a place.
4. The title's ink stood 5 px in from the line under it. Both now start on the margin.
5. On a number, "80 %" had a word's gap. Closed.
6. "Nearly" was missing from Aswan's weight (truth). Fixed as above.
7. A scale showing 280 FEET came in on "85 meters". A drawing is now cued only by the unit it leads with.

**Round 3**
1. "Lazio, Italy" says less than Rome: the city now stands before the region where the name does not hold it.
2. A topic whose place cannot be found stopped the render step. It keeps its clip.
3. A name too long for three rows (Port-aux-Francais) lost its map. It breaks after a hyphen, and one very long word
   takes the place labels' face.
4. Nothing else seen on the eight maps, at full size, at 400 px and through their strips, that a change to this form
   would mend; what is left is below. These are the author's own eyes, not an independent rating.

**After the blind rating and the code review**
1. Gold brighter, the second line about twice as large, neighbours named, the pin no longer falls in.
2. Words lay on Sardinia, Mongolia and Ukraine's edge. A neighbour's land and any touch of a coast now cost a place most.
3. Damascus and the Golden Horn had no free place: the framing now tightens until the name fits on the country, in ink.
4. A dark cloud behind bone letters on the gold: gone with the ink. On open sea nothing is darkened.
5. Borobudur's view was filled by Australia: a view that cannot hold the country no longer opens.
6. The number's slab, then a round ink stain in its place: now the photograph's own light, taken down.

7. The number's second rating: too small, the hedge beside it. Now stacked, with the light close to the words.

## A length is never set against a height

The operator's point on the Aswan episode of 25 December: the obelisk lay on the ground line beside a standing Statue of
Liberty with a vertical ruler. A length, width or diameter now draws no scale graphic (`graphics.lies`); it is a number
card on the topic's photograph, or the photograph, and the review card says which. Heights and depths keep their scale.
Of the topics with a scale here only the Unfinished Obelisk changes: Derinkuyu and Wieliczka give depths, Memnon a height.
A run made before keeps its drawings, its carousel slide too.

For the next release, not now: a comparison for lengths needs a horizontal ruler and things that really lie (a row of
city buses, an airliner), tested blind first; for a thing made to stand, "if it had stood" upright beside a landmark.

## What twenty-one finished runs get

Planned again without the model, on their own narration (kinds of graphic that a beat can carry):

- **Numbers:** 11 runs. **Spans:** Nazca and Hal Saflieni. **Maps:** 19 runs; Trepanation and Voynich name no place as one.
- **No graphic for a lead figure:** Amber Room (36 hours, said 1.0 s before the cut), Tunguska (10 to 15 megatons), and
  Trepanation (80 %, its long phrase cannot be read in 4.7 s). The review card says so, except where the voice's own line
  is not about that measure (Gol Gumbaz).

## Remaining defects

- **Number:** on a flat, bright picture (Borobudur's sky, Damascus's blade) the fall of light can be seen as a soft
  darker field. "Openwork stupas" crosses the temple's spire: the block is already at its highest place.
- **Number, words:** a label the script writes poorly stays ("Historical Rockwell hardness", "Characters in alphabet").
- **Map:** "Pantheon" stands between Sardinia and the mainland, so the light is taken down on both coasts. In the first
  half second, while the view closes in, "The Golden Horn" crosses Romania's coast. "The Golden Horn" says Turkey, not Istanbul: the topic records no city. Neighbours and seas are 26 px.
- **Span:** Hal Saflieni's words need 3.31 s and its beat has 3.16 s.
- **Scale:** two gold figures, the subject's and the landmark's.

`before-after-*.jpg`: today's drawing and the new one on the same beat. `strips-*.jpg`: the first frames, the entrance,
then the beat to its last frame. Gol Gumbaz, Damascus's number and Rome's have no drawing from before on that beat.
Aswan's digits are 176 px here and 170 px in the code, to keep the block above y 980.
