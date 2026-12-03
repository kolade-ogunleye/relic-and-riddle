# QF-153: the notifications panel's item page (2026-12-03)

Operator-approved changes to the pinned panel's opened-item page (`src/notifications.py`, `_item_page`):

- **A.** The position line (`<i>Needs you · N of M</i>` / `<i>Info · N of M</i>`) is gone. The page is the header,
  a blank line, then the item. The pin strip reads "🔔 2 need you · ⛔ Blocked at the release gate…".
- **B.** ◀ / ▶ in the "← Back to list" row, in the list's order (Needs you newest first, then Info newest first,
  across the sections), only where they lead somewhere, no ⏮/⏭. A step is the list's own `n:<item>` tap.
  "← Back to list" opens the list page that holds the item shown (`page_of`, from `pages()`), and opening an item
  records that page in the view, so Dismiss or a done action also returns there.

## How these were made

`render_ev.py` (this folder) posts 1, 2, 3 and 7 open items into a fresh database in a temporary folder and draws each item page with
`notifications.render`, run from the repository root before (integration tip `1cd045e1`) and after the change.
The item titles are the panel's own kinds (release gate, timed-out review, failed run, posted, backup); no run
data is involved. A `<tg-time>` entity's fallback text is shown as `HH:MM` (the clock depends on the zone).
Each button is shown as `[ label ] (callback_data)`; `-> item k` names the list position an arrow opens.

With 7 items the list packs 5 on page 1 and 2 on page 2, so item 6 shows Back to page 2 even when it was
reached from item 5 on page 1.

## Revert table

Each change reverted alone, then `tests/test_qf153_item_nav_2026_12_03.py` run (17 tests, all pass unreverted):

| Reverted | Result | Failing tests |
|---|---|---|
| A: position line restored | 6 failed | the_item_page_has_no_position_line (5 cases), the_pin_strip_reads_header_then_the_item |
| B1: no arrows (Back only) | 7 failed | first_middle_and_last_of_three, two_items_first_and_last, arrows_follow_the_list_order…, back_opens_the_page…, stepping_from_the_fifth_to_the_sixth…, a_neighbour_that_closed…, a_neighbour_that_is_gone… |
| B2: Back uses the page it was opened from | 1 failed | back_opens_the_page_that_holds_the_item_shown |
| B3: arrows within the section only | 6 failed | first_middle_and_last_of_three, two_items…, arrows_follow_the_list_order…, back_opens_the_page…, stepping_from_the_fifth…, a_neighbour_that_closed… |
| B4: ⏭ added on items | 5 failed | no_arrow_in_an_action_row_and_no_skip_arrows, first_middle_and_last_of_three, two_items…, arrows_follow_the_list_order…, back_opens_the_page… |
| B5: a step keeps the old page in the view (handler) | 1 failed | stepping_from_the_fifth_to_the_sixth_by_tap_and_back_goes_to_page_two |
| S3-1a (fix round): Dismiss returns to the page stored at opening | 1 failed | dismiss_returns_to_the_page_that_holds_the_item_when_it_closes |
| S3-1b (fix round): a done action returns to the page stored at opening | 1 failed | a_done_action_returns_to_the_page_that_holds_the_item_when_it_closes |

Fix round (review S3-1): Dismiss and a done action take the page that holds the item just before it closes
(`_item_home`), so an item pushed to page 2 by a new Needs you item while its page was open returns to page 2.
`render_ev.py` removes its temporary folders (S3-3).

## Before

### 1 open: item 1 of the list (Blocked at the release gate), opened from page 1

```text
🔔 <b>1 needs you</b>
<i>Needs you · 1 of 1</i>

⛔ <b>Blocked at the release gate</b>
Not approved: one picture's licence can't be confirmed.
<i><tg-time unix="1000000" format="r">HH:MM</tg-time></i>
```

```text
[ Back to the queue ] (n:1:96eeba) [ Dismiss ] (n:1:x)
[ ← Back to list ] (np:1)
```

### 2 open: item 1 of the list (Review timed out), opened from page 1

```text
🔔 <b>2 need you</b>
<i>Needs you · 1 of 2</i>

⏰ <b>Review timed out</b>
Nothing was posted; the render is kept.
<i><tg-time unix="1000001" format="r">HH:MM</tg-time></i>
```

```text
[ Resend for review ] (n:2:9fd29b) [ Dismiss ] (n:2:x)
[ ← Back to list ] (np:1)
```

### 2 open: item 2 of the list (Blocked at the release gate), opened from page 1

```text
🔔 <b>2 need you</b>
<i>Needs you · 2 of 2</i>

⛔ <b>Blocked at the release gate</b>
Not approved: one picture's licence can't be confirmed.
<i><tg-time unix="1000000" format="r">HH:MM</tg-time></i>
```

```text
[ Back to the queue ] (n:1:96eeba) [ Dismiss ] (n:1:x)
[ ← Back to list ] (np:1)
```

### 3 open: item 1 of the list (Review timed out), opened from page 1

```text
🔔 <b>2 need you</b> · 1 info
<i>Needs you · 1 of 2</i>

⏰ <b>Review timed out</b>
Nothing was posted; the render is kept.
<i><tg-time unix="1000001" format="r">HH:MM</tg-time></i>
```

```text
[ Resend for review ] (n:2:9fd29b) [ Dismiss ] (n:2:x)
[ ← Back to list ] (np:1)
```

### 3 open: item 2 of the list (Blocked at the release gate), opened from page 1

```text
🔔 <b>2 need you</b> · 1 info
<i>Needs you · 2 of 2</i>

⛔ <b>Blocked at the release gate</b>
Not approved: one picture's licence can't be confirmed.
<i><tg-time unix="1000000" format="r">HH:MM</tg-time></i>
```

```text
[ Back to the queue ] (n:1:96eeba) [ Dismiss ] (n:1:x)
[ ← Back to list ] (np:1)
```

### 3 open: item 3 of the list (Posted to YouTube), opened from page 1

```text
🔔 <b>2 need you</b> · 1 info
<i>Info · 1 of 1</i>

📮 <b>Posted to YouTube</b>
The video is live.
<i><tg-time unix="1000002" format="r">HH:MM</tg-time></i>
```

```text
[ Dismiss ] (n:3:x)
[ ← Back to list ] (np:1)
```

### 7 open: item 1 of the list (Run failed), opened from page 1

```text
🔔 <b>3 need you</b> · 4 info
<i>Needs you · 1 of 3</i>

❌ <b>Run failed</b>
The voice step stopped.
<i><tg-time unix="1000004" format="r">HH:MM</tg-time></i>
```

```text
[ Try again ] (n:5:d9e350) [ Dismiss ] (n:5:x)
[ ← Back to list ] (np:1)
```

### 7 open: item 5 of the list (Posted to Instagram), opened from page 1

```text
🔔 <b>3 need you</b> · 4 info
<i>Info · 2 of 4</i>

📮 <b>Posted to Instagram</b>
The reel is live.
<i><tg-time unix="1000005" format="r">HH:MM</tg-time></i>
```

```text
[ Dismiss ] (n:6:x)
[ ← Back to list ] (np:1)
```

### 7 open: item 6 of the list (Posted to Facebook), opened from page 2

```text
🔔 <b>3 need you</b> · 4 info
<i>Info · 3 of 4</i>

📮 <b>Posted to Facebook</b>
The video is live.
<i><tg-time unix="1000003" format="r">HH:MM</tg-time></i>
```

```text
[ Dismiss ] (n:4:x)
[ ← Back to list ] (np:2)
```

### 7 open: item 7 of the list (Posted to YouTube), opened from page 2

```text
🔔 <b>3 need you</b> · 4 info
<i>Info · 4 of 4</i>

📮 <b>Posted to YouTube</b>
The video is live.
<i><tg-time unix="1000002" format="r">HH:MM</tg-time></i>
```

```text
[ Dismiss ] (n:3:x)
[ ← Back to list ] (np:2)
```

## After

### 1 open: item 1 of the list (Blocked at the release gate), opened from page 1

```text
🔔 <b>1 needs you</b>

⛔ <b>Blocked at the release gate</b>
Not approved: one picture's licence can't be confirmed.
<i><tg-time unix="1000000" format="r">HH:MM</tg-time></i>
```

```text
[ Back to the queue ] (n:1:96eeba) [ Dismiss ] (n:1:x)
[ ← Back to list ] (np:1)
```

### 2 open: item 1 of the list (Review timed out), opened from page 1

```text
🔔 <b>2 need you</b>

⏰ <b>Review timed out</b>
Nothing was posted; the render is kept.
<i><tg-time unix="1000001" format="r">HH:MM</tg-time></i>
```

```text
[ Resend for review ] (n:2:9fd29b) [ Dismiss ] (n:2:x)
[ ← Back to list ] (np:1) [ ▶ ] (n:1 -> item 2)
```

### 2 open: item 2 of the list (Blocked at the release gate), opened from page 1

```text
🔔 <b>2 need you</b>

⛔ <b>Blocked at the release gate</b>
Not approved: one picture's licence can't be confirmed.
<i><tg-time unix="1000000" format="r">HH:MM</tg-time></i>
```

```text
[ Back to the queue ] (n:1:96eeba) [ Dismiss ] (n:1:x)
[ ◀ ] (n:2 -> item 1) [ ← Back to list ] (np:1)
```

### 3 open: item 1 of the list (Review timed out), opened from page 1

```text
🔔 <b>2 need you</b> · 1 info

⏰ <b>Review timed out</b>
Nothing was posted; the render is kept.
<i><tg-time unix="1000001" format="r">HH:MM</tg-time></i>
```

```text
[ Resend for review ] (n:2:9fd29b) [ Dismiss ] (n:2:x)
[ ← Back to list ] (np:1) [ ▶ ] (n:1 -> item 2)
```

### 3 open: item 2 of the list (Blocked at the release gate), opened from page 1

```text
🔔 <b>2 need you</b> · 1 info

⛔ <b>Blocked at the release gate</b>
Not approved: one picture's licence can't be confirmed.
<i><tg-time unix="1000000" format="r">HH:MM</tg-time></i>
```

```text
[ Back to the queue ] (n:1:96eeba) [ Dismiss ] (n:1:x)
[ ◀ ] (n:2 -> item 1) [ ← Back to list ] (np:1) [ ▶ ] (n:3 -> item 3)
```

### 3 open: item 3 of the list (Posted to YouTube), opened from page 1

```text
🔔 <b>2 need you</b> · 1 info

📮 <b>Posted to YouTube</b>
The video is live.
<i><tg-time unix="1000002" format="r">HH:MM</tg-time></i>
```

```text
[ Dismiss ] (n:3:x)
[ ◀ ] (n:1 -> item 2) [ ← Back to list ] (np:1)
```

### 7 open: item 1 of the list (Run failed), opened from page 1

```text
🔔 <b>3 need you</b> · 4 info

❌ <b>Run failed</b>
The voice step stopped.
<i><tg-time unix="1000004" format="r">HH:MM</tg-time></i>
```

```text
[ Try again ] (n:5:d9e350) [ Dismiss ] (n:5:x)
[ ← Back to list ] (np:1) [ ▶ ] (n:2 -> item 2)
```

### 7 open: item 5 of the list (Posted to Instagram), opened from page 1

```text
🔔 <b>3 need you</b> · 4 info

📮 <b>Posted to Instagram</b>
The reel is live.
<i><tg-time unix="1000005" format="r">HH:MM</tg-time></i>
```

```text
[ Dismiss ] (n:6:x)
[ ◀ ] (n:7 -> item 4) [ ← Back to list ] (np:1) [ ▶ ] (n:4 -> item 6)
```

### 7 open: item 6 of the list (Posted to Facebook), opened from page 2

```text
🔔 <b>3 need you</b> · 4 info

📮 <b>Posted to Facebook</b>
The video is live.
<i><tg-time unix="1000003" format="r">HH:MM</tg-time></i>
```

```text
[ Dismiss ] (n:4:x)
[ ◀ ] (n:6 -> item 5) [ ← Back to list ] (np:2) [ ▶ ] (n:3 -> item 7)
```

### 7 open: item 7 of the list (Posted to YouTube), opened from page 2

```text
🔔 <b>3 need you</b> · 4 info

📮 <b>Posted to YouTube</b>
The video is live.
<i><tg-time unix="1000002" format="r">HH:MM</tg-time></i>
```

```text
[ Dismiss ] (n:3:x)
[ ◀ ] (n:4 -> item 6) [ ← Back to list ] (np:2)
```
