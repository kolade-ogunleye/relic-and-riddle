# maps16 round 6a (lander rulings on round 5v, items a, b, c), 2026-12-02

Base 114d9d69, tip 071b707f (render code). Each pair is half size, base | tip, default palette. Scratch and scripts:
`the scratch folder qf-scratch-c8\maps16\round6a\`.

## What changed
- **(a) Microstates** (Vatican, San Marino, Liechtenstein, Andorra, Macao, Monaco): a home that cannot hold its own
  name has it off-ground on a held plate in the home's gold, with a leader to its own ground, open water within the
  leader's reach ranked first. `geo_truth.offground_faults` restates round 15's "an outside home name never over other
  land" with a dated ruling (plate, leader to own ground within 6 px, covers no other label or marker).
- **(b) Long home names on 9:16** (Bosnia and Herzegovina, DR Congo): a phrase-broken two-row name in the fill,
  tried only after no framing holds one row; its rows are read as one label family by the delivered check.
- **(c) Svalbard 9:16:** no void. The test's row-mean check tripped on the scale bar's own 3 px rule; the bar's
  recorded box is now left out of that measure.

## Pairs
| file | what to see |
|---|---|
| `place__vatican__169__default.jpg` | VATICAN on a held gold plate with a leader, clear of the site label |
| `place__sanmarino__916__default.jpg` | SAN MARINO off-ground on a plate, leader to its own ground |
| `place__macao__916__default.jpg` | MACAO on a plate over the water first |
| `place__andorra__169__default.jpg` | ANDORRA off-ground on a plate |
| `place__svalbard__916__default.jpg` | unchanged render; only the test's measure changed |
| `place__bosnia__916__default.jpg` | base declined; tip BOSNIA AND / HERZEGOVINA on two rows in the fill (worst 5.93) |
| `place__drcongo__916__default.jpg` | base declined; tip DEMOCRATIC REPUBLIC / OF THE CONGO on two rows (worst 5.76) |
| `place__bosnia__169__default.jpg` | byte-identical to base: one row in the fill, no neighbour withheld |

## Verification (finished in round 6b-1)
- **int6 map tests at 071b707f:** the 39 named tests 39/39 pass, plus the 8 round-6a unit tests and 105
  `test_brand_system_r3` tests: 152 passed, 0 skipped, 50 min on 3 workers (`round6a\run_39f.txt`).
- **Revert table** (`round6a\revert6a.json`): each of the 8 rules fails at least one of its tests when reverted alone
  (a1, a2, a3, a4, b2, c1: every test fails; a3r fails the Vatican 16:9 directive test, its unit test and the
  Andorra 9:16 sweep pass; b1 fails both sweep tests, its synthetic unit test passes). Tree clean after: True.
- **Bosnia / DR Congo and the controls:** rendered at 8aae9e8e (round 6b-1; its only render change is the
  dot leader, which none of these maps reaches), with 0 declined, 0 under 4.5, and only CYPRUS (Damascus 16:9)
  withheld. Bosnia 9:16 5.93, DR Congo 9:16 5.76 (two rows); Bosnia 16:9 5.98 and DR Congo 16:9 5.96, both PNG and
  plates byte-identical to base 114d9d69. AUSTRIA on Bosnia 16:9 is handled exactly as at base (the log's "no place on
  its land holds its ring" line, the same name set), so aee7ac27's contrast-withheld AUSTRIA is gone; it is not a
  drawn label at base or tip. The 10 controls are byte-identical to corpus_r5 (PNG and plates.json); layout.json
  differs only by the 3 new country keys (`offground`, `plate`, `leader_lonlat`).
- **CI:** 46877466726 (071b707f): all 8 shards green, but the `test` job failed its skip gate: the 4 restated
  `offground_faults` tests skipped in CI (no Natural Earth download) against a baseline of 0. Round 6b-1 (d910b719)
  makes them data-free (Vatican City's extent as one polygon). CI_RESULT
