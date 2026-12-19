# Telegram panel, phone layout: review fixes (2026-12-19)

This folder is the evidence for the review rounds of `claude/r3-panel`.

| Round | Commit | Review finding | What it covered |
|---|---|---|---|
| Fix round 1 | 4016681d | MERGE-AFTER-FIXES on 60b185b5 | H1, H2, M1 to M5, L1 to L8 |
| Polish round 2 | 6c73fbfb | MERGE-OK on ad6c3752 | R1 to R5 |
| Round 3 | 2f18ee6c | operator approved, 2026-12-19 | runs a newer run replaced go to Info; group pages show each member's own buttons |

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
