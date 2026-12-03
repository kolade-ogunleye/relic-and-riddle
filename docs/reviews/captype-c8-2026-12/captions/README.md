# Captype c8, item 1: the caption breaker by construction (2026-12-01)

Panel 9 class 3 (TY-C1 / TY-R7-CAPBREAK, MO-C1 S2, the motion lens's short bursts, TY-R7-ACCENT).
Code: `src/caption_construct.py` (new), `src/video_composer.py` (`CAPTION_PHRASE_FIRST`, `_construct_reel`, the 16:9
branch of `caption_phrases`, `accent_plan`, `reel_line_defect`). Corpus proof:
`docs/reviews/freeze-system-2026-11-15/corpus/captype_captions.py`. Tests: `tests/test_captype_c8_captions_2026_12_01.py`.

## Rule
Every word boundary is classed once (HARD bond, SEAM ruled row seam, GLUE closed word before its phrase, WEAK inside a
noun/verb phrase, FREE phrase boundary). Bursts are chosen per sentence by one dynamic programme over those boundaries,
lexicographic in: bonds parted (a cut weighs 2, a name on two rows 1), closed words ending a burst, bursts under 0.8 s,
one-word rows, phrases parted across bursts, steps under the clip size, then a soft cost. A burst's form is one line,
else two rows broken at a phrase boundary with two words or more on each row, else one rung under the clip's size
(at most 2 a clip). A row never ends on a closed word (the ruled hedge row aside). A one-word row is built only where
every construction without it leaves a burst under the dwell or parts a bond; it is recorded
(`clip_size.construct.lone_row_for_dwell`). The clip's one size is the largest rung fault-free for 9 bursts in 10,
else the rung with the fewest faulted bursts. 16:9 uses the same classes and programme, one line a burst.

## Corpus (37 dev runs, caption files as production writes them; judge = this tree's vocabulary)

| measure (9:16) | base 1a29f7ac | tip |
|---|---|---|
| bursts | 1223 | 1214 |
| two-row bursts | 813 | 480 |
| one-word rows | 588 | 96 (all recorded, all content words, all for the dwell) |
| rows ending on a closed word | 19 | 0 |
| composer_line_defect | 20 | 0 |
| bursts under 0.8 s (delivered, after cut snap) | 23 | 3 (recorded) |
| bursts ending mid-sentence on a closed word | 12 | 14 (recorded in construct.parted) |
| noun phrase cut across bursts | 158 | 59 (recorded) |
| clip size 80 / 74 / 66 px | 27 / 6 / 4 | 0 / 2 / 35 |

| measure (16:9) | base | tip |
|---|---|---|
| bursts | 919 | 895 |
| bursts under 0.8 s | 4 | 0 |
| ending on a closed word | 1 | 0 |
| noun phrase cut across bursts | 47 | 4 |

Proof run: base `FAIL 617` (the cycle 1-7 builder has no construction records), tip `PASS 0`.

## The trade made (decided by the trade-off order, recorded)
1. **Type size.** With the 640 px measure, rows of two words or more do not fit at 80 px for most narration (at 80 the
   construction needs 216 one-word rows and 178 bursts a rung under). The brief's order (one line, then step down the
   ladder, then a phrase-boundary break) therefore takes 35 of 37 clips to 66 px, the ruled ladder floor. This is the
   largest visible change of the item. Measured alternative for the lander: the caption measure widened to the full
   Reel box ink (679 px, a layout decision, not taken here) gives 27 / 9 / 1 clips at 66 / 74 / 80 and 59 one-word
   rows.
2. **One-word rows vs the dwell.** Forbidding every one-word row leaves 93 bursts under 0.8 s (a burst too short to
   read is a legibility failure; a lone row is rhythm). So a one-word row is built only for the dwell: 96 rows, 0
   function words, against 588 at base.
3. **Lone rows rank before noun-phrase cuts** (the brief's emphasis): 96 lone rows / 59 phrase cuts; the reverse order
   measured 115 / 22.
4. **WITH OVER / 13,000 POUNDS** (a closed one-word hedge led in by a preposition) is the ruled hedge row (round 2 rule
   2, lead-in follow-up 2026-11-27); `reel_line_defect` now reads `_hedge_line_legal` so the record agrees with the
   ruling. The alternative was a figure parted from its unit across bursts.
5. **Unavoidable at 640 px** (recorded, not hidden): WHEN KÖNIGSBERG CASTLE is 663 px at 66, so the Amber case draws
   WAS MOST LIKELY / INCINERATED WHEN | KÖNIGSBERG CASTLE / WAS BOMBED (a closed word ending a burst, recorded) instead
   of WHEN alone on a row. CRYPTOGRAPHERS FROM | BOTH WORLD WAR ONE (Voynich) likewise.

## Accent (R8-8, TY-R7-ACCENT)
A key term's capitalised name word is gold at every mention, the name alone included (KÖNIGSBERG. after KÖNIGSBERG
CASTLE). Colours are unchanged, so the gold contrast gate is untouched.

## Pairs (half size; base left, tip right; caption band, one row per time)
`amber_*.jpg` (the panel run, its own beat image), `amber_white_*.jpg` (near-white worst ground), `voynich_*`, `gol_*`,
`tunguska_*`, each for default, second and second-colours. Every narration word is drawn once, in order (the construction raises otherwise); plate and caption colours are
unchanged.
