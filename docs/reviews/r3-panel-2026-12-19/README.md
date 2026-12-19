# Telegram panel, phone layout: review fixes, round 1 (2026-12-19)

The evidence for the fixes to the independent review of `claude/r3-panel` @ 60b185b5 (verdict MERGE-AFTER-FIXES).
It covers H1 (order), H2 (Later), M1 to M5 and L1 to L8. Every render is text, as the phone shows the message,
with its buttons. Nothing here called Telegram or started a bot.

## How it was measured

- **Phone height:** 32 UTF-16 units a line; a line wraps at that width. An expandable quote counts as folded
  (3 lines), and a button row counts as 2 lines. This is the same measure the tests use (`phone_height`).
  The design's budget is one screen, 30 lines.
- **Lines over 32:** lines of the shown text that wrap (any wrap is already counted in the phone height).
- **Development DB:** a read-only copy of the development database, made with SQLite's backup from a `mode=ro`
  source. It is rendered at 19 Dec 2026 03:56 UTC (18 Dec 21:56 Alberta time), the time of its last check plus
  one minute.
  - "after a scan" runs one condition scan on the copy first, as the bot does within 20 s of its start.
  - The copy's rows were written by the stability-release bot (c897893b), which kept no `due_at`.
- **Fixture:** `tests/panel_phone_data.py`, the production panel of 18 to 19 Dec, rendered at 19 Dec 03:15 UTC, plus
  sets of 1, 2, 7 and 20 failures of different topics with the same ten info items.
  - c897893b kept no deadline, so its production-fixture render has the Lycurgus Cup carousel without one.
- **Code versions:**
  - c897893b: the stability release, before the phone layout.
  - 60b185b5: the first phone-layout build, as reviewed.
  - after: this fix round.
- **Tools:**
  - `render_panel.py <code root> <db copy | fixture:N | fixture:prod> <out> <now> [sync] [view]` writes one render.
  - `fixture_sets.py` holds the fixture sets.

## Phone lines, before and after

| View | c897893b | 60b185b5 | after |
|---|---|---|---|
| dev DB, default view, before a scan | 47 | 33 | 27 |
| dev DB, default view, after a scan | (47) | 40 | **26** |
| dev DB, the gate item opened by its number | n/a | n/a | 27 |
| dev DB, Derinkuyu group page (3 members) | n/a | n/a | 11 |
| dev DB, Toxic Rivers group page (5 members) | n/a | n/a | 15 |
| fixture, production panel | 41 | 27 | **25** |
| fixture, 1 item | 35 | 16 | 16 |
| fixture, 2 items | 38 | 21 | 21 |
| fixture, 7 items | 44 | 26 | 26 |
| fixture, 20 items | 44 | 28 | 28 |

Lines over 32 units (wrapping, already counted above):

- dev DB after a scan: c897893b 9, 60b185b5 3, after 1 (the pin strip).
- fixture, production panel: 8, 3, 3.
- fixture, 20 items: 10, 2, 2.

The 12-member group page is measured in
`test_m2_a_group_page_fits_one_phone_screen_and_every_member_has_its_open[12]`: 3 pages of at most 5 members,
each at most 30 lines.

## The top item, and why

### Development DB

- **c897893b** lists by when an item was last written. "Review waiting · Underground City of Derinkuyu" happened
  to be written last, so it led.
- **60b185b5, before a scan:** "Blocked at the release gate · Roman Self-Healing Concrete" opened. This is the
  review's H1.
  - rank() put the first-seen item on top within the class, and the review row had no deadline.
  - The gate item is 21 days old.
- **60b185b5, after a scan:** the review led, but by luck.
  - The scan's text for the review differs from the stored row ("08:09 EST" against "07:09 CST (08:09 EST
    audience)"), so the row was written again with its deadline.
  - With unchanged text, 60b185b5 never gave a row its deadline.
  - `test_h1_on_the_dev_scenario_the_review_that_closes_opens_not_the_old_gate_item` covers that case, and it
    fails on 60b185b5.
- **After, before a scan:** "Review waiting · Underground City of Derinkuyu". No item has a deadline yet, so the
  newest leads.
- **After a scan:** the same item, now because it has the soonest deadline.
  - The scan sets `due_at` on the existing row without writing it again: its created_at, updated_at and text
    stay as they were.
  - Its group of three (the review and two timeouts of the same subject) shows as "🎬 Underground City · review ·
    closes 08:09 (+2)", with a "📂 All 3" button.
  - The 21-day-old gate item is listed under Also waiting, newest first among the items without a deadline.

### Fixture

- **Production panel:** "Carousel without a slot · Lycurgus Cup". It has the soonest (only) deadline.
  - It has no Later button, because a deadline can never be parked (H2).
  - c897893b led with the newest-written "A provider is unavailable".
- **Sets of 1 to 20 items:** the newest leads ("Topic number 19" of 20). 60b185b5 led with the oldest
  ("Topic number 0").

## Renders (`renders/`)

| File | What it shows |
|---|---|
| `dev-c897893b.txt` | Development DB, c897893b. |
| `dev-60b185b5-before-scan.txt` | Development DB, 60b185b5, before a scan: the reviewer's view, with the gate item on top. |
| `dev-60b185b5.txt` | Development DB, 60b185b5, after a scan. |
| `dev-after-before-scan.txt` | Development DB, this round, before a scan. |
| `dev-after.txt` | Development DB, this round, after a scan. |
| `dev-after-gate-item.txt` | The gate item opened by its number. Its own quoted body opens on 6 lines with the rest folded (M3), and the Derinkuyu group's line reads "1. ⏰ Underground · 08:09 (3)". |
| `dev-after-group-derinkuyu.txt` | The Derinkuyu group's page (M2). |
| `dev-after-group-toxic-rivers.txt` | The Toxic Rivers group's page: 5 members, one line and one Open each, 4 to a row (M2). |
| `fixture-<set>-<code>.txt` | The production fixture and the 1, 2, 7 and 20 item sets, for each code version. |

Each render file begins with:

- its phone height;
- its text lines, button rows and Telegram length;
- the lines over 32 units;
- labels over 28 and callbacks over 64 bytes (none anywhere);
- the top item and why.

## Not verified here

- No phone, Telegram Web or bot was used. Line wrapping is the 32-unit measure, not a device.
- The production database was not used. Production's panel is represented by the fixture.
- Times are shown in the project's local time (`local_time.show`) as configured on this machine, with no `.env`
  read. The zone on a deployed host was not checked.
