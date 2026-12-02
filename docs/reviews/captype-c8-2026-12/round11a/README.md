# Captype c8, rounds 10 and 11a (2026-12-02): hedge and figure, measure and dimension word, prepositions bond forward

Round 10: c8ff1e88 (type and masthead) and 57a566b5 (captions). Round 11a (lander rulings on round 10): 9ef579b3
(code) and 3f6f74f4 (one test restated). No .env, no spend, no network except the CI push and `gh`. LF only, no stash.
All measurements come from the reviewer's own collector and judge (`rr_collect.py` with graphic_clips, `rr_judge.py`)
plus round 10's `extra10.py`, over 37 dev runs in both ratios. Files: `judge_tip_*.txt`, `extra_tip_*.txt` (round
11a), `r10.judge916.txt`, `r10.extra916.txt` (round 10). The corpus counters are in `ends.py` and `lead.py` (the guard
test's own count over the committed corpus fixture).

## Round 10 (summary; the full table is in queue/HANDBACK-captype-c8.md)
- **Hedge and figure are one bond** (`video_composer.hedge_figure_links`, ranked like a unit): Hal Saflieni 9:16
  went from `contained the remains | of approximately` / `7,000 individuals` (the hedge on screen alone, then its
  figure) to the ruled hedge row `of approximately / 7,000 individuals` (both rows at once).
- **A measure keeps its dimension word** (`dimension_after_measure`): Richat long 9:16 went from `at 40 kilometres |
  across,` (a closed one-word burst ACROSS,) to `at 40 kilometres / across,`. That is the ruled trade: one-word rows
  94 -> 95.
- **One closed-word list** (`caption_closed_end`), now holding the one-word hedges.
- Masthead light variant: the least lift that reaches 5.6 as drawn (5.61-5.62 in every palette).

## Round 11a
### 1. CI 46889273747 (shards 1, 3 and 7 red): causes
| failure | cause | fix |
|---|---|---|
| capfollow `row_fault_key(roughly / 280 feet)[2]`; lane C c1 `from nearly / 1,090 tonnes` (record, `_line_break_defect`); lane C c3 `nearly two \| thousand years`, `nearly three \| thousand years old,` (figure group cut); freeze_captions Aswan dwell and HEAD gate (`from\|nearly`, `length\|between`, `tonnes\|to`) | Round 10 put the one-word hedges into `caption_closed`, so `never_end_end(NEARLY)` became true. Each row-level rule that had read a pure hedge above its figure as the qualifier form now read it as a closed row end: `_hedge_break`, `_hedge_seam`, `_break_faults`, `row_fault_detail` and the cycle 1-7 builder that these tests pin (`CAPTION_PHRASE_FIRST = False`). | `hedge_above_quantity(shown, k)`: a pure hedge (in CAPTION_HEDGE_WORDS but not a preposition or function word: NEARLY, ROUGHLY, APPROXIMATELY, ALMOST, AROUND, CIRCA, PERHAPS) directly above a quantity keeps the rank it had before. The list stays one list for burst ends. No test restated. |
| brand_system_r4 `masthead:_light_full_lift` declared but never observed | Round 10 declared the site, but the default palette skips the derivation (it is held by the corpus proof), so no observed render reaches it | a `youtube_thumbnail.render` branch under a palette with its own INK (`surface_registry._youtube_second_palette`), the input that reaches it |

The trace that located the cycle 1-7 sites is a `caption_closed` wrapper. With the fix, the cycle 1-7 builder gives
`after nearly two thousand years.` and `nearly three thousand years`, `old,` as at base c8ff1e88.

### 2. Closed-word burst ends: prepositions bond forward by construction
**Root cause.** `throughout the chambers.` is 732 px at 66 px, and `inside the Catherine Palace,` is 763 px, against
a 640 px line budget. The construction then had no form for the prepositional phrase in one burst. A row may not end
on a closed word, and a closed word may not stand alone on a row. So the only legal option left was a burst cut after
the preposition (glue).

**Construction** (`caption_construct`, tier `lead_rows`, ranked just under `glue` and over every other fault). Where a
burst has no other form, it may end row 1 (two words or more) on a preposition. Row 2 is then that preposition's noun
phrase, running to the burst's end (`video_composer.lead_in_row_legal`). The preposition and its noun phrase are on
screen together. An article never ends row 1, so an article is never parted from its noun. Each lead row is recorded
in `construct.lead_rows` with `why_kept`. `reel_line_defect` reads the form as legal on the construct path only.

| case (9:16) | round 10 | round 11a | why_kept |
|---|---|---|---|
| Amber 1792801257 6.3 s | `Housed inside \| the Catherine Palace,` | `Housed inside / the Catherine Palace,` | other constructions are worse at a higher rank: figure 0 -> 2 |
| Hal 1792949304 39.2 s | `echo that carries / sound throughout \| the chambers.` | `... \| sound throughout / the chambers.` | glue 0 -> 1 |
| Memnon 1792952878 12.4 s | `famous throughout \| the ancient world` | `famous throughout / the ancient world` | no construction has fewer lead rows |

These are the only three lead rows in the corpus (`lead.py`); 16:9 has none.

**Closed-word burst ends on the one shared list** (the guard, 37 runs, 9:16): 8 -> **5**. None of them ends on an
article. The 5 are COULD NOT | BE, 94 AND | 104, NEAR | THE PODKAMENNAYA, WOULD HAVE | BEEN and THE MOST | COMMON. On
16:9 the count is 0. The reviewer's collector (`extra10.py`, with graphic_clips) shows 12 raw. Seven of those are not
closed ends in the words: five Nazca `beneath.` and the Nazca `that,` lose their punctuation in the ASS read, and
Richat `30 miles across` is a dimension word. That leaves the same 5.

## No-regression (reviewer's collector and judge, 37 dev runs; 9:16, with 16:9 noted)
| measure | mark | round 10 | round 11a |
|---|---|---|---|
| bursts under 0.8 s | 0 | 0 | 0 (16:9 0) |
| figure/unit splits | 0 | 0 | 0 (16:9 0) |
| hedge/figure splits (bursts) | 0 | 0 | 0 |
| figure_split (composer record) | <= 4 | 4 | 4 |
| composer_line_defect | 0 | 0 | 0 |
| closed-word row ends (judge list; ruled hedge rows apart) | 0 | 0 (1 raw: BEEN NEARLY / ONE-THIRD) | 0 (same 1 raw) |
| lead rows (shared list, a preposition above its noun phrase) | - | 0 | 3 (above; INSIDE and THROUGHOUT are not on the judge's list) |
| one-word closed bursts | 0 | 0 | 0 |
| one-word rows | <= 95 | 95 | 95 |
| one-word bursts | <= 43 | 43 | 43 |
| words alone | <= 137 | 138 raw / 137 | 138 raw / 137 (the same one sentence-level word as round 10) |
| words late by more than one frame | 0 | 0 | 0 |
| words unseen | 0 | 0 | 0 |
| closed-word burst ends, shared list (guard) | <= 5, 0 articles | 8 | **5, 0 articles** |

Bursts: 1191 -> 1189 (9:16). Each of the 3 lead rows replaces two bursts with one. Words in order: 37/37, mismatch 0.

**Recorded trade (for the lander).** A lead row ends row 1 on a preposition. On the shared list, that is a closed
row end. The builder ranks it under a closed burst end by the trade-off order: truth first. A burst end parts the
preposition from its noun phrase in time, while a lead row shows both at once. This follows the ruled hedge row (round
2 rule 2), which is counted apart in the same way. The form needs the lander's ruling. Reverting it restores the
three burst ends (8).

## Strips (`strips/`; delivery encode, every frame, caption band, half size)
| pair | before | after |
|---|---|---|
| Hal hedge, 27.6-30.0 s | `hal_hedge_before_rereview.jpg` (re-review tip) | `hal_hedge_after_r11a.jpg` |
| Hal THROUGHOUT \| THE, 39.1-41.7 s | `hal_throughout_before_r10.jpg` | `hal_throughout_after_r11a.jpg` |
| Richat long ACROSS, 20.9-23.9 s | `richat_across_before_rereview.jpg` (re-review tip) | `richat_across_after_r11a.jpg` |
| Amber INSIDE \| THE, 6.3-8.5 s | `amber_inside_before_r10.jpg` | `amber_inside_after_r11a.jpg` |
| Memnon THROUGHOUT \| THE, 12.3-14.5 s | `memnon_throughout_before_r10.jpg` | `memnon_throughout_after_r11a.jpg` |
The grounds are each run's own images: thumbnail_cover for Hal and Richat, beat02_1 for Amber and Memnon.
