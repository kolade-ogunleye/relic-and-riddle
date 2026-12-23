# rc88 lane qf81hang: the carousel test's runaway under pytest-xdist (2026-12-23)

Base v1.0.0-rc87 (40d9081c). Branch `claude/rc88-qf81hang`.

## Symptom

`tests/test_qf81_lazy_carousels.py::test_a_carousel_drawn_at_its_slot_by_the_real_renderer_never_shows_an_ai_made_photo`
passes alone in about 100 s. Under pytest-xdist's default (load) distribution one worker sat on it for over 15 minutes
climbing to about 12 GB (rc88 queued lane), and a full-suite run (planner lane) stalled at 97% with one worker at 31 GB
for 1.5 h. `--dist loadfile` runs completed.

## Root cause (evidence)

Two halves, both needed for the runaway:

1. **Bot mode's background loops outlived the bot loop that started them (product).** In `main.main(["bot"])` the
   scheduled-posting ticker (`start_post_ticker`: `while True: time.sleep(60)`) and the review sweep
   (`sweep_reviews`: `while True: time.sleep(120)`) had no end, and the account rechecks
   (`start_account_rechecks(db)`) waited on a stop event nobody set. When `main()` returned, all three kept running.
   Production never starts these loops (it runs `main.py daemon`; `main.py bot` is the development bot), and there the process exits with the loop, so they died with it; in the test suite every test that runs
   `main(["bot"])` (test_daemon_wiring, test_b1209_l3_batch_slot, test_rc_regenqueue, test_tg_g6_2026_12_05) could leave one
   sweep and one rechecks thread in its worker for the rest of the session.
2. **A test's stand-in for `time.sleep` replaced the process's one `time.sleep` (tests).** The carousel test's
   `_planner` helper stubs the planner's retry wait with `monkeypatch.setattr(scene_planner.time, "sleep",
   waits.append)`; `scene_planner.time` is the `time` module, so every thread's `time.sleep` returned at once for the
   whole test. 34 such stand-ins exist in 24 test files.

A stranded sweep that woke during the carousel test (it sleeps 120 s; the test runs 100+ s) called the stand-in, which
returned at once, so it turned without a pause: each turn appended to `waits` and logged
`Could not resume review waits: 'types.SimpleNamespace' object has no attribute '_conn'` (the stranded loop's database
is test_daemon_wiring's stand-in) into the running test's log capture. Memory grew with every turn, and the spinning
thread took the GIL from the test, so the test ran longer and the window grew.

Evidence:

- The queued lane's hung run (verbose log, 1850 items, LoadScheduling): worker gw0 started the carousel test after 383
  tests that included 34 from test_daemon_wiring, and never reported again.
- Replaying gw0's exact 384-test sequence in one process with a per-test thread recorder: at the carousel test's start
  12 threads were alive besides the main one, six `review-sweep` threads all in `main.py:10566 time.sleep(120)` and six
  `account-rechecks` threads in `stop.wait`. All were started by test_daemon_wiring's bot-mode tests (the recorder's
  first test with threads: `test_bot_run_books_slots_when_scheduling_is_on[True]`).
- The planner lane's stalled full-suite log ends, after its 97% line, with 63 lines of
  `Could not resume review waits: 'types.SimpleNamespace' object has no attribute '_conn'`: the stranded sweep's
  warning, turning.
- Deterministic reproduction (one process, no xdist): the two `test_bot_run_books_slots_when_scheduling_is_on` cases,
  then an 80 s real wait (a scratch test, so the sweep wakes inside the next test), then the carousel test.

  | tree | carousel test | process memory |
  |---|---|---|
  | 40d9081c | still running after 18.5 min (stopped by the 20 min timeout) | 0.10 GB -> 2.49 GB, rising linearly |
  | this branch | passed in 104.8 s (4 passed in 208 s) | 0.48 GB peak |

  The hung worker had six stranded sweeps where this reproduction has two, and a loaded machine; the growth rate
  scales with both.
- Why the order looked random: under load distribution a worker gets the carousel test only sometimes after a bot-mode
  test, and the sweep must wake (120 s cycle) inside the 100 s test. `--dist loadfile` keeps test_daemon_wiring's tests
  on one worker and usually away from the carousel file, so its runs completed.
- The "1 failed, 94 passed" one-process sequence in the brief came from an exported tree without the checkout's
  untracked data; on this worktree the same 95 tests (test_covers, test_qf126_cc_by_credits, test_qf152_tiktok, the
  carousel test) passed in one process on 40d9081c, and so did the full 180- and 213-test sequences. No order
  dependence of the carousel test on those files was found.

**Product defect, yes.** A loop whose only pause is `time.sleep` and whose only end is process exit is a loop that can
spin (any sleep that returns early turns it without a bound) and that outlives the service it belongs to. Bot mode's
three loops now wait on one `threading.Event` (`Event.wait`, which a `time.sleep` stand-in never reaches) that is set
in a `finally` when the bot loop ends, however it ends.

## What changed

- `main.py`: bot mode creates `services = threading.Event()`; everything from the posting ticker's start to the end
  of the poll loop runs in `try: ... finally: services.set()` (re-indented, no other change). `start_post_ticker`
  takes `stop` (`while not stop.wait(60)`); the review sweep is `while not services.wait(120)`;
  `start_account_rechecks(db, services)`.
- `tests/conftest.py`: `MonkeyPatch.setattr` wraps a stand-in for `time.sleep` (module-attribute or import-path form)
  in `sleep_for_this_test`: the thread that sets it and threads started while it is set get the stand-in; threads
  already running sleep for real. This closes the class for every stand-in and every stranded thread, not only the
  carousel test and the sweep.
- `tests/test_daemon_wiring.py`: new test (below); `start_post_ticker` stand-in accepts `stop`.
- `tests/test_b1209_l3_batch_slot.py`, `tests/test_rc_regenqueue.py`, `tests/test_tg_g6_2026_12_05.py`: their
  `start_post_ticker` stand-ins accept `stop`.
- `tests/test_qf10b_old_master_note.py`: its hand-written "a thread an earlier test left sleeps as it would" check
  is removed; the conftest now does it for every test (the same class, met there before).
- `tests/test_rc88_sleep_stand_ins.py`: new test of the conftest rule.

## Tests that fail before and pass after

- `test_daemon_wiring.py::test_the_bot_loop_s_background_loops_end_with_it_and_never_turn_on_a_sleep_that_returns_at_once`:
  runs `main(["bot"])` with the real ticker, sweep and rechecks and a `time.sleep` stand-in that returns at once;
  asserts all three started, ended within 5 s of `main` returning, and never called the stand-in. On 40d9081c it fails
  and does not finish: the ticker and the sweep spin (faulthandler dump: `sweep_reviews -> resume_reviews ->
  log.warning`, `tick -> say_posting_error`), the process grew 0.08 -> 0.42 GB in 200 s. On this branch: passes (test_daemon_wiring: 40
  passed in 25 s).
- `test_rc88_sleep_stand_ins.py` (2 cases): a thread already running when the stand-in is set sleeps 0.2 s for real;
  the test's own thread and a thread it starts later get the stand-in. On 40d9081c: 2 failed (`0.0 >= 0.15`). On this
  branch: 2 passed.

## Measurements

Memory is each process's working set, sampled every 10-12 s; "worker" is a pytest-xdist worker.

Proof runs on this branch (`a57c07d0` + `8c521b65`):

| run | result | peak memory |
|---|---|---|
| stranded-sweep reproduction (bot-mode tests, 80 s wait, carousel test), one process | 4 passed in 208 s; carousel test 104.8 s | 0.48 GB |
| the same on 40d9081c | carousel test still running at 18.5 min, stopped by the 20 min timeout | 0.10 -> 2.49 GB, linear |
| the same on 40d9081c's main.py with only this branch's conftest | 4 passed in 263 s; carousel test 146.7 s | 0.52 GB |
| test_covers, test_qf126_cc_by_credits, test_qf126b_credits_fit, test_qf126c_story_tasl_credit, test_qf152_tiktok, test_qf81_lazy_carousels; `-n 4`, default (load) distribution, run 1 | 180 passed in 551.6 s | worker max 0.59 GB |
| run 2 | 180 passed in 602.3 s | worker max 0.53 GB |
| run 3 | 180 passed in 521.0 s | worker max 0.48 GB |
| the brief's sequence in one process (`-p no:xdist`): test_covers, test_covers_carousel_round2, test_qf126*, test_qf152_tiktok, test_qf81_lazy_carousels | 213 passed in 1681.6 s | 0.73 GB |

The third row shows the conftest rule alone stops the runaway; the first shows the two halves together.

Tests (this branch):

- Touched files plus every test file that stubs `time.sleep` (31 files): 688 passed (`-n 4`; run before the commit, whose
  only later changes moved the conftest's new imports to the top and dropped an unused attribute).
- Touched files plus every test file that imports `main` (203 files), local time: not completed. 5,040 passed and 0 failed
  (about 82% of the collection) when all four workers of this run and of the UTC run below went down at the same
  moment (`node down: Not properly terminated`, then `OSError: [Errno 22]` as xdist tried to restart them). An earlier
  pair of the same runs went down the same way, both at once, at about 46%. Both times the machine was at 100% CPU
  with other lanes; the first time, a one-process run of mine beside them survived. Most likely cause: the time limit of the script
  that ran them (review: the same limit on a two-worker dummy suite gives the same output); the logs hold no exit line.
- The same under `TZ=UTC0`: not completed. 4,968 passed and 0 failed (about 81%) when its workers went down with the
  local run's. The earlier UTC attempt showed one `F` at 46%, 24 tests before its first worker went down; the session
  ended before its summary, so the test is not named (see open risks).
- `python scripts/lint_ratchet.py check`: no new ruff findings. `python scripts/lint_ratchet.py pyright`: 0 errors (no
  new src module).
- `git diff --check` clean; no CR in the touched files.

On 40d9081c, the one-process sequences of 95 (test_covers, test_qf126_cc_by_credits, test_qf152_tiktok, the carousel
test), 180 and 213 tests all passed, and gw0's 384-test replay passed in one process (the sweeps slept through the
carousel test there): the runaway needs a sweep to wake inside the carousel test, which the reproduction above forces.

## Deviations and open risks

- The evidence folder is dated 2026-12-23 as the brief names it (the shared gates name 2026-12-22).
- The conftest rule first used pytest's private `_pytest.monkeypatch` names, tested on a local pytest 9.0.3. The project
  pins 9.2.0, where `notset` is gone, so the first full CI run failed at collection on every shard. It now uses only
  pytest's public `MonkeyPatch.setattr` signature; checked on 9.2.0 and 9.0.3.
- A test that starts its own thread and only then sets a sleep stand-in now gets the real sleep in that thread. None of
  the 24 files with stand-ins does (all pass).
- Other threads that outlive their test still exist (review-wait threads of `follow_review`, progress tickers that
  sleep a day); with the conftest rule a stand-in no longer reaches them, but they are not ended. Not in this lane.
- The importer runs (local and `TZ=UTC0`) did not complete (Measurements); one `F` in an earlier, interrupted UTC
  attempt is not named. CI's shards run the whole suite on both platforms.
- `_planner` in test_qf81_lazy_carousels still stubs the process-wide name; the conftest scopes it, so the helper was
  left as is.
