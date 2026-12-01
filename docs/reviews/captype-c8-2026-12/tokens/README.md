# Freeze cycle 8, stream captype, item 2: type tokens enforced at render (2026-12-01)

Panel 9 class 4 (TY-R5-STAT, TY-R5-CTA, TY-D1, TY-A1 / TY-R10-MONO / TY-R1-DATA, TY-F1, TY-R3-BREAK).
Base 1a29f7ac, sub-branch `claude/freeze-captype-c8-tok`.

## Rules, by construction

1. **Token guard at render.** `brand_system.role_sizes / role_px / token_problem / check_type`, the refusal
   `brand_system.TokenRefused` (a `LayoutError`), `TOKEN_RULE`, `ROLE_COLOURS`. A renderer asks for its type by role
   (`typography.role_font(face, role, canvas, tier)`), so its size can only be a tier of TYPE / TYPE_FALLBACK (the figure:
   FIGURE_STEPS), scaled to the frame width. A size off the table is refused, not drawn. Every draw of a role font is
   checked again in `font_engine.FeaturedFont.getmask2`, the one rasteriser all still surfaces draw through. Named
   exceptions (`DECLARED_SIZES`) are the only way around it: the heading engine's recorded `off_ladder` last resort per
   display role, and the stat figure's long-span steps (140 and 120 design px).
2. **Data-label unit space.** In the data face, a figure, a space and a unit (typography's figure reader: "100 KM",
   "40 MI", "0 M") are set at `data.unit_gap` (0.25 em) of ink gap, never the fixed-pitch word space. This happens in
   `font_engine._shape`, so draw, measure, mask and box all agree. A space before a word that is not a unit
   ("2019 CC") keeps the face's word space.
3. **Carousel stack on its tokens** (multi_format `_rows` / `_set_heading`):
   - The kicker is drawn at its one token at every stack scale.
   - The stat number takes the figure steps (400 px on 1440, then FIGURE_STEPS × 4/3), one step down per stack scale.
     If no step holds the number with its unit beside it or stacked beside it, the unit goes on its own row under the
     number. Failing that, the declared long-span step is used and recorded.
   - The stack keeps out of the upper two thirds of the split's photo window (`STAT_PHOTO_KEEP`).
   - The stat heading is display_m at its fallback tier (96 design px, which is 128 on 1440).
   - The debate / CTA heading uses display_m's two tiers, never `display_m × scale`. It is bone (row 13); only the
     cover lockup keeps its gold payoff, and a stated quantity's run stays gold.
   - The share line uses the stack's body tier.
4. **Card titles and myth facts**: `design_cards.W1_STOPS` now includes `brand_system.LINE_END_CONJUNCTIONS`. W2 steps
   down the ladder or into the box column before it accepts a conjunction line end, and a myth that only sets that way
   is refused. The one place a conjunction end is still drawn is the chapter title's existing recorded last resort,
   used when no conjunction-free form sets at any allowed size or column.
5. **Cover balance**: a two-row stacked lockup under `heading.balance_min` yields to the same words set as one heading
   at the same size on two rows, when that form balances better (`cover_design._best_balance`, recorded
   `best_balance`).

## Corpus (`docs/reviews/freeze-system-2026-11-15/corpus/captype_tokens.py`)

36 dev runs, both carousel copies, real copy on a flat stand-in ground. 44 card titles and myth facts, 72 cover
lockups, 60 scale-bar labels. Full output: `corpus_base.txt` and `corpus_tip.txt`.

| measure | base 1a29f7ac | tip |
|---|---|---|
| carousel stack rows drawn off their role's token | 36 (every stat number: 225 design px, 172, 196) | 0 |
| stat numbers on the figure token steps | 0 of 36 | 28 of 28 on steps + 8 declared long-span or unit-under |
| debate / CTA heading rows drawn gold | 72 | 0 |
| card title / myth fact line ends on a conjunction | 2 (both the recorded chapter last resort) | 2 (the same, recorded) |
| scale-bar label unit space over 0.5 cap | 60 of 60 (worst 1.06 cap) | 0 of 60 (worst 0.47) |
| two-row cover lockups under balance_min with a better legal break | 0 on the corpus copy (the board's THE ROOM / STOLEN IN 36 HOURS is fixture copy) | 0 |

The tip corpus was collected before commit 685b1a33. At that point 8 Richat and Trepanation stat slides were refused,
which is why only 28 stat rows show. 685b1a33 adds the unit-under form and the declared long-span step, and the
pytest covers both cases. The corpus was not re-run after it because the machine was overloaded.

## Pairs (base | tip, half size)

`<palette>__<surface>__before_after.jpg`. `pairs_index.json` lists every rendered surface with its changed-pixel
count; 0 means pixel-identical. Default and second palettes are here. Second-colours tip renders were cut off by
machine load, so there are no second-colours pairs.

- **Stat slides** (Gol 02, Richat 05, Aswan 04, Wieliczka 03): the figure grows to its token step. The text is
  identical, and the stack top stays under the 2/3 photo-window line (Gol: base canvas y ≈ 750, tip ≈ 675).
- **Debate slides** (Richat 07, Gol 07, Aswan 07): the payoff is bone instead of gold. The text and kicker are
  identical.
- **Myth card 9:16**: the line ends no longer land on a conjunction. It now draws as IMPACT THEORY DISPROVED / WHEN
  SUSPECTED COESITE / WAS IDENTIFIED / IN 1969 AS BARITE in the box column at 72 px, against 76 px in the margin
  column at base. The type is 5 % smaller, through the ruled box-column fallback. The 16:9 card is unchanged.
- **Amber Reel cover and grid**: THE ROOM / STOLEN IN 36 HOURS (0.50) becomes THE ROOM STOLEN / IN 36 HOURS (0.69).
  The gold is the same (36 HOURS only: one gold event).
- **Scale bar labels** on the runs' own map frames: 100 KM and 40 MI are joined at the token, and the label ink still
  ends on its tick.
