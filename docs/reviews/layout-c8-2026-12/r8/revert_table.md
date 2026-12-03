# Layout c8 r8 revert table (C:\tmp\qf-scratch-c8\layout\r8\revert8.sh, revert8.log)
tests/test_layout_c8_r8.py (8 tests) in a scratch export of HEAD c29e2dd2, each src file reverted alone to 0e7df6bc (r7).

| rule | reverted alone | result |
|---|---|---|
| none | - | 8 passed |
| split zone rule (_split_zoned / _zone_edge, SPLIT_GAP, ZONE_LADDER) | src/multi_format.py @0e7df6bc | **7 failed**, 1 passed (the place-search test) |
| place search deleted | src/then_now.py @0e7df6bc | **1 failed** (test_the_then_and_now_place_search_is_gone), 7 passed |
