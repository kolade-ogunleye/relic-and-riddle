# maps16 c8, round 7a: R1, R5, R2 (lander rulings on the re-review of rounds 3-6, 2026-12-02)

Scratch: `the scratch folder qf-scratch-c8\maps16\round7a\` (renders `tip\` at d23d9663 from a snapshot worktree, `base\`
at 6f5a3741 for the Hal palettes the reviewer's corpus lacks; measures `hal_measure.py`, `rmeasure.py` (the
reviewer's instrument, output path local), `ident.py`).

## R2: the site-name disc (Hal Saflieni 9:16)
Root cause: the own-ground leader (round 6b-2) moved the site's name to 114 px off the dot, while the in-fill country
search's smaller sizes may sit at COUNTRY_SMALL_LAB_SHARE (0.6) of the site name's distance, and the outside search
tested only the name's centre against COUNTRY_ANCHOR_AIR. MALTA's box sat 70.3 px from the dot (measured).

Construction (graphics.py): `MarkerLayout.own_ground` is set only when the longer leader fires; `site_name_disc` gives
the disc radius (the site name box's nearest distance + SITE_NAME_DISC_AIR = 8 px); `country_spot`,
`country_name_place`, `country_outside_place` (and the off-ground R3 path and the dark-fill re-place) keep the
country's box out of it at every size. None legal: the name is withheld with the ledger reason
"site name holds the marker's nearest place". The disc holds at every step of the home name's existing ladder
(in its fill, open water, framed closer, panned, off its ground R3); none is skipped.

`hal916_r2_ba.jpg`: 6f5a3741 (left) | d23d9663 (right), half size.

Measured on the renders (box distances from the dot, px):

| palette | site name box | nearest other label | leader | MALTA contrast (median ring / worst decile) | site rows |
|---|---|---|---|---|---|
| base default | 114.0 | MALTA 70.3 | 82.6 | - | - |
| default | 114.0 | MALTA 161.0 | 82.6 | 9.19 / 8.78 | 16.44, 16.36 |
| second | 114.0 | MALTA 161.0 | 82.6 | 9.03 / 8.58 | 16.37, 16.35 |
| second-colours | 114.0 | MALTA 161.0 | 82.6 | 9.03 / 8.58 | 16.37, 16.35 |

Base second / second-colours (6f5a3741, rendered here): site box 114.0, MALTA 70.3 (site not nearest), MALTA
6.90 / 6.45. Island covered by the name's box (probe_part.py: the `part` leader_marker receives): **0 of 35096 px
(0 %)**, also 0 px with 24 px air. Disc radius 114 + 8 = 122 px; MALTA set outside its fill on the sea with its leader
to Malta (the in-fill search refused it at every size: "small").

## No-regression (the maps the change can touch)
The disc is 0 unless the own-ground leader fires, and at 0 every path is unchanged by construction. Measured: 65
renders at d23d9663 (every corpus map with a site plate, 59, plus Hal Saflieni both ratios x 3 palettes) against
6f5a3741 (the reviewer's corpus + `base\`): **62 byte-identical** (PNG pixels and plates.json); the 3 that differ are
Hal 9:16 x 3 palettes (the fix). Reviewer measure over the 65: 482 rows, **0 under 4.5**, worst 5.27 (median ring) /
5.13 (worst decile), as the re-review's corpus. In the reviewer's 76-render corpus only Hal 9:16 logs the longer leader.

## R5 and R1
- R5: `test_a_two_row_map_name_through_place_plate_set_is_one_plate_not_stepped` (round 6b-2 module): two rows of
  different widths through place_plate_set on a ground only a held plate holds give one plate box per row with equal
  x-extents, bands meeting. With `"one_plate": False` it fails ((352, 729) vs (339, 742)).
- R1: qf135 pinned to 410 with N5's dated reason; the N5 module imports the omission ledger.

## Luxembourg (found by the local run, fixed in 6b5701f5)
d23d9663 skipped the home name's "framed closer" and "panned" steps whenever the disc was drawn. Luxembourg City also
takes the own-ground leader (pin fallback, both formats), and its fill holds LUXEMBOURG outside the disc only one step
closer, so `test_round16_review::test_luxembourg_names_its_home` failed: the name went off its ground (R3). It passes
at 6f5a3741 and at 6b5701f5, which keeps every ladder step with the disc applied. Hal and the 62 identical renders do
not reach those steps (spot found, or disc 0), so the renders above stand for 6b5701f5.

## Tests
Local, real data, at 079c565c: the 39 int6 map tests + N5 + the round 6b-2, 7a, map_marker, qf135 and round 16 modules,
**113 passed, 0 failed, 0 skipped** (`round7a\run_39b.txt`). Revert (`round7a\revert_disc.txt`): site_name_disc -> 0
fails the 2 disc tests and map_marker `[leader-9x16]`; the in-fill `max(site_disc, ...)` removed fails the smaller-size
test; F5's `"one_plate": False` fails the place_plate_set test.
