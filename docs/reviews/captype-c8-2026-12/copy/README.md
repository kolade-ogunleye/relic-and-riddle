# Cycle 8, stream captype, item 3: copy and system fixes (2026-12-01)

Base 1a29f7ac (claude/freeze-int6). Branch claude/freeze-captype-c8-copy. Corpus: every dev run in the dev checkout
(read-only). Corpus script: `docs/reviews/freeze-system-2026-11-15/corpus/captype_copy.py --dev <checkout> [--tree]`
(cheap, no render; exits 1 on a violation that is neither fixed nor recorded). Base exits 1, tip exits 0.

## Rules

| rule | where | what |
|---|---|---|
| REFERENT_RULE | `figures.figure_referent`, `figures.stat_referent`, `cover_design._dimension_near` / `_signed_dimension`, `multi_format._rows` | a drawn length names what it measures with the signed text's own dimension word from the figure's clause; never invented; none signed: recorded (`stat_figure.referent_missing`, the hero's figure-check reason, the thumbnail's `referent_missing`) |
| UNIT_FORM_RULE | `typography.house_units` inside `spoken_units` (the one path every still's figure copy takes) | an abbreviation variant (LBS) draws as the unit table's one abbreviation (LB), in the drawn case; spelled prose units and captions (narration, truth) out of scope |
| BADGE_FORM_RULE | `video_composer.recon_badge_geometry` | one AI badge form per format: one line, on its plate, in either corner; a corner whose one-line plate is not free yields (RECON_BADGE_RULE) |
| WORDMARK_FORM_RULE | `masthead.WORDMARK_FORMS`, `surface_form`, `hook_form`; `youtube_thumbnail` | one wordmark form per surface type (all hook surfaces: one line); a hook ratio over its token is recorded at its ceiling |
| BC-MT1 | `brand_system` tokens `motion.bell_at`, `motion.landscape_push`, `motion.loop_dim`, `motion.hook_seconds`, `motion.caption_clear`; `design_cards` REVEAL reads `motion.reveal` | values unchanged; module constants removed, served from tokens; each new token has a renderer probe (`tests/test_brand_system.py` TOKEN_PROBES) |

## Corpus counts, base -> tip

| measure | base | tip |
|---|---|---|
| drawn length figures | 21 | 21 |
| unnamed (stat slides + hero) | 11 (7 stat, 4 hero) | 3 (2 stat, 1 hero), all recorded |
| runs drawing two abbreviations of one unit on stills (LBS/LB) | 1 (amber 1792790550) | 0 |
| runs with a spelled prose unit beside an abbreviation (reported, not a fail) | 11 | 11 |
| AI badge forms, 9:16 / 16:9 | 2 (1 and 2 lines) / 1 | 1 / 1 |
| wordmark forms per hook surface type | 2 each (line, stacked) | 1 each (line) |
| BC-MT1 motion module constants | 6 | 0 |

Unnamed at tip (no dimension word in the signed clause): Nazca "condor spans 134 meters" (stat), Nazca hero "6 IN",
Wieliczka "descend to 327 meters below the surface" (stat).

Badge, forced over every 9:16 graphic clip of the corpus (69 clips, the board's forced case; no dev run has a real
reconstruction interval): base 144 s top-left one line, 24 s top-right TWO lines (4 timelines), 246 s yielded; tip
144 s top-left one line, 270 s yielded. The 24 s that stood beside a graphic in the second form now yield by
RECON_BADGE_RULE (in production the badge only reaches a graphic for half a crossfade; the illustration's own beat is
disclosed whole).

Wordmark, carousel covers the dev runs keep recipes for (cover decides alone): Nazca x3 stacked -> line (one-line
ratio 1.39 over the 0.78 token, recorded at its ceiling); others unchanged.

## Pairs (base | tip, half size)

- `carousel_gol_gumbaz_slide02_{default,second,second-colours}_before_after.jpg`: ESTIMATED 44 M -> ESTIMATED 44 M
  EXTERNAL DIAMETER (the dimension slot after the unit, bone); text otherwise identical, photo window unchanged.
- `youtube_unfinished_obelisk_aswan_1792993374_{default,second-colours}`, `..._1793056896_*`,
  `youtube_richat_structure_sahara_eye_1792737039_short_*`: the figure gains its dimension word under the unit
  (LENGTH, ACROSS). `..._1792993374_second_before_after.jpg`: unchanged (the second brand's wider face leaves no room
  for LENGTH under FT at the figure's feed floor: recorded `referent_missing`, never a refusal).
- `youtube_wieliczka_wordmark_{default,second-colours}`: stacked -> one line.
- `carousel_cover_nazca_wordmark_default_before_after.jpg`: stacked -> one line.

Mean abs pixel change (YouTube, 0-255): Aswan 10.1-11.5, Richat 4.5, Aswan second 0.0.
