# rc92 graphics, releases A and B

For the Reel (9:16). The documentary and the carousel's map slide keep their drawings.

## A. Shared parts

| Rule | How it is held | Proof |
|---|---|---|
| A figure or date starts 0.1 s before its word, in within 0.3 s | `beat_cues.plan` from the beat's word times; `graphics.entrance_span` (0.25 s) | `measurements.json`: each of its six number cues starts 0.10 s before its word and is in after 0.25 s |
| The clip lasts its beat, with a timing record, no freeze | `graphics.draw_for_beats`, `clip_frames`; the push and drift run to the last frame | frame counts in `measurements.json`; `test_a_clip_is_drawn_at_its_beats_exact_length` |
| The reading budget holds | `graphic_timing.reading_end` (17 characters a second, last item rests 1.2 s), judged before the picture plan | `test_words_that_cannot_be_read_leave_the_photograph` |
| Said in the last 1.2 s, or not said in the beat: the photograph | `graphic_match.on_beat` / `carries`: the planner never gives a graphic such a beat | `test_the_planner_gives_a_graphic_no_beat_that_cannot_carry_it` |
| A hedged fact draws its hedge or is left out | `figure_gate.bind_hedge`, the narration and the fact sheet each on its own | Aswan's card read "1,090-1,168 TONNES" where the voice says "nearly"; its value is now "Nearly 1,090 to 1,168 tonnes" (checked on the run's data and in a test, not rendered again) |
| One gold statement | an earlier figure steps back to bone and stays so | `test_one_statement_is_gold` |
| No shadow greys a letter | `graphics.draw_set`: all shadows, then all letters | `test_no_shadow_greys_another_lines_letters` shows the fault and its absence |
| Three places for the words | `calm_place.calmest`: the least detail and uneven light | logged per clip |

A timeline's words fill its column, so it keeps one place.

## B. The map (`src/map_card.py`)

On `graphics.relief_base`, with its relief, lakes, neutral ground and dashed edges. The place's name large, one line, the
country lit 42 % of the way to the other land's tone, the pin, at most one sea. The view opens 1.8 times wider, closes
about the pin by 1.4 s and drifts 1.2 % a second to the last frame.

- **Contested ground:** `test_contested_ground_is_no_claimants`, two claimants each for Laayoune, Simferopol, Srinagar,
  Taipei, Stanley and the Kurils: no country lit, no claimant named, the neutral tone unchanged with that claimant lit.
- **Place kinds:** `geo.place_kind`: point, area, unknown; unknown draws no map. An area needs `extent` (`radius_km` and
  `source`) and is cut to the land; without one the pin says "Approximate location". No topic records an extent yet.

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

## What the beats are

Six of the eight map beats say the place. Odesa's and Trepanation's do not in the words the planner matches ("Odesa" for
Odessa, "Peruvian" for Peru), so the planner would give them a photograph: they are here for the drawing, not for the
match. The timeline was drawn on two joined beats to check its cues; no planned beat holds one.

## Reach

Rule 1 of the reference (only what the beat says) leaves most figures to the photograph. In 16 finished runs:

- **Numbers:** a beat carries one in 7: Borobudur, Trepanation, Odesa, Hal Saflieni, Nazca, Aswan, Voynich.
- **Timelines:** none. The two spans that are spoken (Nazca 500 BC to AD 500, Hal Saflieni 4000 to 2500 BC) are cut in two
  by the beat grid. Release C needs the planner to keep a span in one beat.
- **Scale:** none, Derinkuyu's words need 8.2 s and its beat has 5.8 s.

## Remaining defects

- **Map:** the words still touch Sardinia on Italy's map; China's and Turkey's many lakes are busy (left as the product
  has them); the lower third is quiet when the country lies high; the line under the name is 34 px, about 13 px on a phone, and the
  sea's name smaller still.
- **Number:** the darkening is still a band across the frame, not only behind the words (release D); a unit that does not
  fit beside its figure goes small under it (Aswan's TONNES).
- **Timeline:** still on its dark ground, and its first date leaves a long photograph before it (release C).
- **Scale:** two gold figures, the subject's and the landmark's.
- **Not covered:** then-and-now clips and photo labels are drawn as before. The documentary's graphics still last six
  seconds and hold their last frame on a longer cut.

Number cards have no before here: today's were not drawn again on these beats.

`before-after-*.jpg`: today's map and the new one on the same beat, at rest, half size. `strips-*.jpg`: the first six
frames, then the whole beat.
