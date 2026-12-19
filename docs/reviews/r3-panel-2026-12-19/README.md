# Telegram panel, phone layout: review fixes (2026-12-19)

This folder is the evidence for the review rounds of `claude/r3-panel`.

| Round | Commit | Review finding | What it covered |
|---|---|---|---|
| Fix round 1 | 4016681d | MERGE-AFTER-FIXES on 60b185b5 | H1, H2, M1 to M5, L1 to L8 |
| Polish round 2 | 6c73fbfb | MERGE-OK on ad6c3752 | R1 to R5 |
| Round 3 | 2f18ee6c | operator approved, 2026-12-19 | runs a newer run replaced go to Info; group pages show each member's own buttons |
| Fix round 4 | ba957bcf, f9f2f2fb | MERGE-AFTER-FIXES on cffd69b1 (REVIEW-R3-PANEL-3), operator rulings 2026-12-19 | M1 to M4, L1, L2, L4 to L7; L3 accepted |
| Round 4 re-review | 32ee24f5 | MERGE-AFTER-FIXES on 7b49bd52 | N1, N2; N3 to N5 accepted |

Every render is text, as the phone shows the message, with its buttons. Nothing here called Telegram or started a
bot.

## How it was measured

- **Phone height:** 32 UTF-16 units a line; a line wraps at that width. An expandable quote counts as folded
  (3 lines), and a button row counts as 2 lines. This is the same measure the tests use (`phone_height`). The
  design's budget is one screen, 30 lines.
- **Lines over 32:** lines of the shown text that wrap. Any wrap is already counted in the phone height.
- **Development DB:** a read-only copy of the development database, made with SQLite's backup from a `mode=ro`
  source.
  - It is rendered at 19 Dec 2026 05:27 UTC (18 Dec 23:27 Alberta time), the time of its last check plus one minute.
  - Times are in the operator zone dev uses (`DEFAULT_TIMEZONE=America/Regina`, given in the process environment;
    no `.env` was read). The review body reads "07:09 CST (08:09 EST audience)", as it does on dev.
  - "after a scan" runs one condition scan (`notice_conditions.sync`) on the copy first, as the bot does within
    20 s of its start.
  - In this worktree the scan also raises "8 reviews timed out", because the worktree lacks dev's untracked data.
    That is why a render after a scan says 21 need you where the stored panel says 20.
- **Fixture:** `tests/panel_phone_data.py`, the production panel of 18 to 19 Dec, rendered at 19 Dec 03:15 UTC.
  It is joined by sets of 1, 2, 7 and 20 failures of different topics, with the same ten info items.
  - c897893b kept no deadline, so its production-fixture render has the Lycurgus Cup carousel without one.
- **Code versions:**

  | Version | What it is |
  |---|---|
  | c897893b | the stability release, before the phone layout |
  | 60b185b5 | the first phone-layout build |
  | ad6c3752 | after fix round 1 |
  | 6c73fbfb | after polish round 2 |

- **Tools:**
  - `render_panel.py <code root> <db copy | fixture:N | fixture:prod> <out> <now> [sync] [view]` writes one render.
  - `fixture_sets.py` holds the fixture sets.
  - `dev_counts.py <code root> <db copy> [now]` prints the counts and the replaced items, reading only through
    `mode=ro`.

## Phone lines

| View | c897893b | 60b185b5 | ad6c3752 | 6c73fbfb |
|---|---|---|---|---|
| dev DB, default view, before a scan | 47 | 33 | 27 | 27 |
| dev DB, default view, after a scan | n/a | 41 | 27 | **27** |
| dev DB, a Derinkuyu timeout opened alone from its group page | n/a | n/a | 32 | **28** |
| dev DB, a Nazca timeout opened alone from its group page | n/a | n/a | 32 | **28** |
| dev DB, the gate item opened by its number | n/a | n/a | 27 | 27 |
| dev DB, Derinkuyu group page (3) | n/a | n/a | 11 | 11 |
| dev DB, Nazca group page (2) | n/a | n/a | 9 | 9 |
| dev DB, Toxic Rivers group page (5) | n/a | n/a | 15 | 15 |
| fixture, production panel | 41 | 27 | 25 | 25 |
| fixture, 1 / 2 / 7 / 20 items | 35 / 38 / 44 / 44 | 16 / 21 / 26 / 28 | 16 / 21 / 26 / 28 | 16 / 21 / 26 / 28 |

Lines over 32 units (wrapping, already counted above):

- dev DB after a scan: 60b185b5 4, then 2 and 2. The 6c73fbfb lines over 32 are the pin and the open body.
- fixture, production panel: 8, 3, 3, 3.

The 12-member group page is measured in
`test_m2_a_group_page_fits_one_phone_screen_and_every_member_has_its_open[12]`: 3 pages of at most 5 members,
each at most 30 lines.

## Polish round 2: what the renders show

- **R1.** A deadline's list line uses the ⏳ mark, and keeps "closes <time>" whole with its verb. When room is
  short, the count goes first, then the kind, then the subject's tail words.
  - In the gate-item view (6c73fbfb), Derinkuyu's line reads "⏳ Underground · closes 07:09".
  - ⏰ stays the mark of a timed-out review.
- **R2.** A timed item's pin keeps its deadline.
  - The default view's pin reads "🎬 Underground City · review · closes 07:09 (+2)".
  - The production fixture's pin reads "⏳ Lycurgus Cup · no slot · closes Thu 19:00" (its deadline in the
    operator zone).
- **R3.** A member opened alone fits in 28 lines (32 before).
  - Its own verbs come first: "Resend for review | Details", then "Dismiss | Later", each label whole on a phone.
  - "← Group | ▶ | ℹ️ Info (1)" share one row.
- **R4 and R5:** not visible in a still render. They are covered by
  `test_r4_an_item_back_for_a_booking_stays_out_of_later_when_the_booking_leaves`, and by the refusal reasons in
  `test_h2_later_is_not_offered_on_a_deadline_a_booked_slot_or_the_reviews`.

## Round 3: replaced runs and group pages (2f18ee6c)

These renders use a second fresh read-only copy of the development database, rendered at 19 Dec 05:42 UTC (its
last check plus one minute). They compare 9dcdee1c (the polish code) with 2f18ee6c.

### The replaced-run rule

A Needs-you item is "replaced" when a newer run of the same topic exists in a state where a render exists and is
still in play: pending_approval, approved, scheduled, publishing, published or publish_unknown. "simulated" also
counts, but only off production (production has no dry run).

- **Where it shows:** in Info, as "replaced by run <N>" (or "→ run <N>" where the line is short), with its own
  buttons kept.
- **How it is read:** live from the runs table at each draw, so nothing is stored.
- **When it comes back:** as soon as the newer run fails, is rejected or cancelled.

| Stored panel (before a scan) | 9dcdee1c | 2f18ee6c |
|---|---|---|
| need you | **20** | **13** |
| phone lines | 27 | 25 |

These counts come from running the code on the copy, not from a query: `needs_count` 13, the panel's Needs-you list
13, Info 8. After a scan the panel says 14, because the worktree's scan raises "8 reviews timed out".

The 7 items that moved to Info:

| Topic | Items | Replaced by |
|---|---|---|
| Underground City of Derinkuyu | 107, 110 (runs 68 and 72, timed out) | run 73, waiting for review |
| Toxic Rivers | 81, 85, 89 (failed) | run 65 (timed out, its render kept) |
| Roman Dodecahedra | 75 (failed) | run 62 |
| Nazca Lines | 42 | run 69 |

What stays in Needs you:

- **Roman Dodecahedra:** the timed-out run 62 stays. Its newest run, 66, failed, so nothing replaces it.
- **Groups:** two remain, Toxic Rivers (2) and Roman Dodecahedra (2). Derinkuyu's review stands alone.

### Group pages with each member's own buttons

Each member gets one line, and its buttons are led by its number (① Re-render, ② Resend for review). They are
packed at most 4 to a row, and ← Back follows. This applies where the page fits one phone screen (30 lines);
otherwise the page falls back to the numbered list with ① Open.

| Group page (dev) | Phone lines |
|---|---|
| Roman Dodecahedra (2) | 15 |
| Toxic Rivers (2) | 16 |
| Toxic Rivers on 9dcdee1c (5 members, ① Open list) | 15 |

### Round-3 renders

| File | What it shows |
|---|---|
| `dev-9dcdee1c-before-scan.txt` | the stored panel on the polish code |
| `dev-2f18ee6c-before-scan.txt` | the stored panel with the rule applied |
| `dev-2f18ee6c.txt` | after a scan |
| `dev-2f18ee6c-info-list.txt` | the Info list, with the seven replaced items |
| `dev-2f18ee6c-replaced-item.txt` | a replaced item's own page: "⏰ Underground · timed out · replaced by run 73", why, and its own buttons |
| `dev-2f18ee6c-group-*.txt` | the two group pages with members' buttons |
| `dev-9dcdee1c-group-toxic-rivers.txt` | the 5-member list it replaces |

## Fix round 4 (REVIEW-R3-PANEL-3)

The renders use a third fresh copy of the development database: SQLite's backup from a `mode=ro` source, then given
its schema on a work copy. `dev_counts.py` reads it through a `mode=ro` URI only. Both are rendered at 19 Dec 2026
07:18:56 UTC (`now` 1797667136, the copy's last check plus one minute). The `dev-r4-cffd69b1-*` and
`dev-r4-f9f2f2fb-*` files are the same copy, the same `now` and the same views, on the code before and after.

### What changed, by finding

| Finding | Change | Test (`tests/test_r3_panel_phone_2026_12_19.py` unless named) |
|---|---|---|
| M1, L4 | `replaced_by` moves only an item about a render. It never moves an item with a deadline or a booked slot it holds up (`timed`), a publication outcome (`post-failed:`, `unconfirmed:`, `cond:unconfirmed:`, `cond:notposted:`, `cond:booking-unknown:`), or the reviews waiting. One test serves `panel_items`, `needs_count`, `pending_pushes` and `_retain`. | `test_m1_a_timed_or_publication_item_is_never_replaced` (8 cases); `test_m1_resending_a_replaced_review_then_approving_the_newer_run_keeps_the_review_in_needs_you`; the two ui01g carousel tests again expect "1 needs you" |
| M2 | An inline group page has a row of member numbers ① ②, each opening its member alone (`n:<id>:o`), with its text, its parts and ← Group. | `test_m2_an_inline_group_pages_number_opens_its_member_alone_with_its_text`; `test_rg_…` and `test_p7_…` expect the row |
| M3 | A replaced line and the replaced page's heading name the item's own run: "run 68 → 73", or "68 → 73" where that keeps more of the subject. The subject is cut at whole words to a name no other open topic starts with, or else to its distinct words. | `test_m3_a_replaced_line_names_its_own_run_…` (3 cases); `test_m3_on_the_dev_shape_…`; `test_rr_derinkuyu_…` |
| M4 | `.github/ruff_baseline.json`: `src/notifications.py` E501 15 → 13 (`lint_ratchet.py update`); `check` exits 0. | `scripts/lint_ratchet.py check` |
| L1 | Nothing is written for a replaced item. It is left out of the alert at send time only, and rings once it is back. | `test_rr_a_replaced_item_does_not_ring_while_replaced_and_rings_when_it_comes_back` |
| L2 | `notifications.snapshot`: the runs and slots read once per draw, and passed to the count (`SEEN_NEEDS`), the render (list and pin) and the push alert. | `test_l2_the_count_and_the_header_agree_when_the_runs_change_between_them` |
| L3 | Accepted as is (operator ruling): while the newer run is sent to Regenerate, the old items are back in Needs you until its next version reaches review. | none (no change) |
| L5 | `pack` makes its rows as even as the same number of rows allows: four verbs 2 + 2. A label too long to share a row of two ("② Resend for review", 19 units) gives 1 + 3. | `test_l5_four_verbs_pack_two_and_two`; `test_rg_…` |
| L6 | `timed` is a deadline or a booked slot only. The refusal names the deadline first, then the booking. The reviews condition with neither may go Later. | `test_l6_later_is_refused_for_a_deadline_or_a_booking_only`; `test_h2_…` gives its reviews item a deadline |
| L7 | Replaced items take no room in `_retain`, nor in Restore's full-panel check. | `test_l7_a_replaced_item_takes_no_room_from_info_nor_from_restore` |

### Development DB counts (`dev_counts.py`, read-only)

20 open Needs-you items. `needs_count` 13, the panel's Needs you 13, Info 8 (1 info + 7 replaced), Later 0, 11
entries, 0 alerts waiting. This is the same 13 as round 3. No dev item that a newer run of its topic is in play for
has a deadline, a booked slot or a publication outcome, so M1 moves none back:

- The Derinkuyu review's run is 73 itself, the newest.
- The 7 replaced items are 5 "Review timed out" and 2 "Test run failed" items about renders.

| Item | Own run → newer run |
|---|---|
| 110, 107 Underground City of Derinkuyu, timed out | 72 → 73, 68 → 73 |
| 89, 85, 81 Toxic Rivers of China's First Emperor, failed | 64 → 65, 63 → 65, 61 → 65 |
| 75 Roman Dodecahedra, failed | 59 → 62 |
| 42 Nazca Lines, timed out | 52 → 69 |

### Phone lines (same copy, same `now`)

| View | cffd69b1 | f9f2f2fb |
|---|---|---|
| default view, before a scan | 25 | 25 |
| default view, after a scan | 25 | 25 |
| Info list | 16 | 16 |
| a replaced item's page (107, 110) | 17, 17 | 17, 17 |
| Roman Dodecahedra group page | 15 | **17** (the ① ② row) |
| Toxic Rivers group page | 16 | **18** (the ① ② row) |
| Roman member alone (① from its page) | 27 | 27 |
| Toxic member alone | 28 | 28 |
| production fixture (`fixture-prod-f9f2f2fb.txt`) | 25 | 25, identical to 6c73fbfb |

All are within one screen (30). Labels over 28: none. Callbacks over 64 bytes: none.

### What the renders show

- **Info list.** Before, the list had duplicate lines: "2. ⏰ Underground City · → run 73" twice, "❌ Toxic Rivers · → run 65"
  three times, and "7. ❌ Roman · replaced by run 62". After:
  - "⏰ Underground City · 72 → 73" and "· 68 → 73";
  - "❌ Toxic Rivers · run 64 → 65", "· run 63 → 65" and "· run 61 → 65";
  - "❌ Roman Dodecahedra · 59 → 62": the subject whole, as "Roman" alone is also the start of the open "Roman
    Self-Healing Concrete";
  - "⏰ Nazca Lines · run 52 → 69".

  "68 → 73" (without "run") is used only where it keeps more of the subject.
- **A replaced item's page.** Item 107's heading reads "⏰ Underground City · timed out · run 68 → 73", and item 110's
  "· run 72 → 73" (both were "⏰ Underground · timed out · replaced by run 73"). Its line says "Run 73, a newer run of
  this topic, replaced run 68".
- **Group pages.** Each member's four verbs pack 2 + 2: "[① Re-render | ① Details]" then "[① Dismiss | ① Later]". "②
  Resend for review" is alone and its three others share a row (1 + 3). Then "[①] | [②]" and "[← Back]".
- **Before a scan,** the stored Derinkuyu review row has no deadline yet (it was written before deadlines were kept).
  So under L6 its view offers Later until the first scan, within 20 s of the bot's start, gives it its 07:09 deadline.
  After a scan, Later is not offered (`dev-r4-f9f2f2fb-after-scan.txt`).

| File | What it shows |
|---|---|
| `dev-r4-<version>-before-scan.txt`, `-after-scan.txt` | the default view, without and with one condition scan |
| `dev-r4-<version>-info-list.txt` | the Info list with the seven replaced items |
| `dev-r4-<version>-replaced-item-107.txt`, `-110.txt` | the two Derinkuyu timeouts' own pages |
| `dev-r4-<version>-group-*.txt` | the two group pages |
| `dev-r4-<version>-alone-*-member.txt` | a member opened alone, as ① or ② opens it |
| `fixture-prod-f9f2f2fb.txt` | the production fixture (no runs rows, so nothing is replaced) |

The round-3 section above describes "replaced by run <N>" and "→ run <N>" lines. Round 4 replaced both with the
item's own run (M3).

## Round 4 re-review (N1 to N5)

| Finding | Change, or why it is accepted | Test (`tests/test_r3_panel_phone_2026_12_19.py`) |
|---|---|---|
| N1 | No newer run replaces an item whose own run is `publishing`, `published` or `publish_unknown` (`POSTING_RUNS`). `_replaced` reads the old run's status, so the whole class is closed whatever the key: `short:`, `tiktok-not-booked:`, `posted:` ("posted with problems"), the Facebook text and photo lanes' items, and the worker deadline's `fail:<run>` for an upload of unknown outcome. `OUTCOME_KEYS` stays for the booking keys. | `test_n1_an_item_whose_own_run_is_posting_or_posted_is_never_replaced` (7 cases; a failed run's item in the same topic is still replaced, as the control) |
| N2 | `Layout.tick` takes one snapshot and passes it to `draw_notifications` and `push`, so the alert's count is the pin's. Each still reads its own snapshot when it is called alone. | `test_n2_one_tick_draws_and_rings_from_one_snapshot` |
| N3 | Accepted. In a snapshot read with `items=None`, an item written between the run list's read and the items' read counts as not replaced for that one read, so it can ring once. The window is milliseconds and the next read corrects it. | none |
| N4 | Accepted. One Info list can mix "72 → 73" and "run 64 → 65": each line takes the form that keeps more of its own subject, and each reads clearly on its own. | none |
| N5 | Accepted. Two open subjects that differ only in their last words fall back to the distinct tail, which can be one word. The panel's subjects are run names, and the live data never showed this. | none |

Development DB (a fourth fresh read-only copy, `dev_counts.py`, `now` 1797670912): 20 open Needs-you items, needs_count
13, Needs you 13, Info 8 (1 info and 7 replaced), Later 0, 11 entries. The same 7 items are replaced, with the same
runs. None of dev's open Needs-you items belongs to a run in a posting state: their runs are failed (7) or
pending_approval (9), so N1 moves none of them.

## The top item, and why

### Development DB

- **c897893b** lists by when an item was last written.
- **60b185b5, before a scan:** "Blocked at the release gate · Roman Self-Healing Concrete" opened, a 21-day-old
  item. That is the review's H1: rank() put the first-seen item on top, and the review row had no deadline.
- **From ad6c3752 on, before a scan:** the newest item leads, "Review waiting · Underground City of Derinkuyu".
- **From ad6c3752 on, after a scan:** the same item, now because it has the soonest deadline.
  - The scan sets `due_at` on the existing row without writing it again.
  - Its group of three (the review and two timeouts of the same subject) shows "(+2)" and "📂 All 3".

### Fixture

- **Production panel:** "Carousel without a slot · Lycurgus Cup", which has the soonest (only) deadline and no
  Later (H2). c897893b led with the newest-written "A provider is unavailable".
- **Sets of 1 to 20 items:** the newest leads. 60b185b5 led with the oldest.

## Renders (`renders/`)

Each file name is `dev-<version>[-<view>].txt` or `fixture-<set>-<version>.txt`.

| Name part | What it shows |
|---|---|
| `before-scan` | the stored panel, before a condition scan |
| no view | the default view after one condition scan |
| `alone-derinkuyu-member`, `alone-nazca-member` | a member opened alone from its group's page |
| `group-<subject>` | a group's page |
| `gate-item` | the gate item opened by its number |
| `fixture-<set>-<version>` | the fixture sets: prod, 1, 2, 7 and 20 |

Each file begins with:

- its phone height;
- its text lines, button rows and Telegram length;
- the lines over 32 units;
- labels over 28 and callbacks over 64 bytes (none anywhere);
- the top item and why.

## Not verified here

- No phone, Telegram Web or bot was used. Wrapping is the 32-unit measure, not a device.
- Button widths: `ROW_ROOM` (a label of at most 30, 18, 12 or 9 units in a row of 1, 2, 3 or 4) is an estimate of
  what a phone shows whole. It has not been checked on a device.
- The production database was not used. Production's panel is represented by the fixture.
