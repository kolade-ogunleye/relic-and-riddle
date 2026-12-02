# Round 9 revert table (revert9.sh: an export of HEAD cb8cbb18 per row, one rule reverted, the 9 r9 guards run)
| rule reverted | result |
|---|---|
| none | 9 passed |
| held_window's cap (s = scale) | **3 failed** (carousel whole, Story whole, held-window test) |
| held_box: central region held instead of the whole picture | **2 failed** (carousel whole, Story whole) |
| Story whole-fit off (full-bleed window kept) | **1 failed** (Story whole) |
| THEN marker leaves 1 s after the landing | **4 failed** (guard 1 x2, guard 3 x2) |
| NOW marker enters at the wipe's start (before the landing) | **2 failed** (guard 2 x2) |
| THEN marker: 0.1 s lead, 0.3 s fade | **2 failed** (guard 3 x2) |
