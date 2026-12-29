# Coverage measurement: the plan

Status: a design. Nothing here is installed or switched on; `requirements.txt`, `pyproject.toml`, the lock files
and the workflow are unchanged. It answers the audit's finding (2026-12-29, tests-6): with about 12,000 tests the
project still cannot say which lines and branches of `main.py` or the bot no test runs.

## What is measured, and what it is for

- Line and branch coverage of the application: `src/` and `main.py`. Not `tests/`, not `scripts/`, not `docs/`.
- The result is a table per module and per subsystem (`.github/architecture_layers.json`), used to find code no
  test runs. It is not a gate at first: a percentage target invites tests written for the number.
- It is measured on the Linux shards of the full suite. A subset says little, because most modules are reached
  from many test files.

## Tools (not installed today)

`coverage` and `pytest-cov`, pinned to exact versions in `pyproject.toml`'s `dev` group and locked with hashes in
`uv.lock`, the same way as ruff. Production does not get them: `requirements.lock` is exported without the dev
group. Adding them is one reviewed change that also re-exports the lock and `THIRD_PARTY_NOTICES.md` (CI checks
both). `pytest-cov` is wanted, and not bare `coverage run`, because the shards run under pytest-xdist and
`pytest-cov` collects every worker's data and combines it at the end of the session.

Settings, to go into `pyproject.toml` in that same change:

```toml
[tool.coverage.run]
branch = true
source = ["src", "main"]
relative_files = true      # paths as "src/graphics.py", so data from different runners combines

[tool.coverage.report]
skip_empty = true
show_missing = false
```

`relative_files` is what makes the combining below work: without it each data file holds the runner's absolute
paths.

## Where it runs

A workflow of its own, `.github/workflows/coverage.yml`, started once a week (`schedule`) and by hand
(`workflow_dispatch`) on the integration branch. Not on every push: tracing slows the suite, a push already starts
42 jobs, and the per-push `test` check must keep proving that every test ran exactly once on an untraced run.
The coverage run proves nothing about pass or fail and is never a required check.

## The shard jobs

The same matrix, set-up steps and plan as the `shard` job in `tests.yml` (same FFmpeg, map data, hashed lock,
`scripts/ci_shards.py plan`), so every test runs exactly once across the shards. Only the test step differs:

```yaml
      - name: Test suite with coverage, this shard's units
        env:
          COVERAGE_FILE: ${{ runner.temp }}/shard/coverage.shard-${{ matrix.shard }}
        run: |
          python -m pytest -q -n 4 --dist worksteal \
            --cov --cov-branch --cov-report= \
            "@$RUNNER_TEMP/shard/files.txt" || true
      - uses: actions/upload-artifact@v4
        with:
          name: coverage-shard-${{ matrix.shard }}
          path: ${{ runner.temp }}/shard/coverage.shard-*
          if-no-files-found: error
```

- `--cov` with no value takes `source` from the settings; `--cov-report=` prints no table per shard.
- `COVERAGE_FILE` names the shard's data file without a leading dot. `upload-artifact@v4` leaves hidden files out
  unless told otherwise, and the default name `.coverage` is hidden.
- `|| true`: a failing test must not lose the shard's data. Whether the suite passes is the `test` check's
  business, on the same commit.
- A shard's time limit is raised for this workflow. How much slower the traced suite is on Python 3.11 is not
  known for this code; the first run measures it, shard by shard, against `.github/ci_shard_timings.json`.

## Combining

One job after the shards, which installs only `coverage` (pinned) and checks the commit out, so that the report
can read the source:

```yaml
      - uses: actions/download-artifact@v4
        with:
          pattern: coverage-shard-*
          path: ${{ runner.temp }}/coverage
          merge-multiple: true
      - run: |
          python -m coverage combine --keep "$RUNNER_TEMP"/coverage/coverage.shard-*
          python -m coverage json -o "$RUNNER_TEMP/coverage.json"
          python -m coverage html -d "$RUNNER_TEMP/coverage-html"
          python -m coverage report --sort=miss | tee "$RUNNER_TEMP/coverage.txt"
          python scripts/coverage_table.py "$RUNNER_TEMP/coverage.json" >> "$GITHUB_STEP_SUMMARY"
```

`coverage combine` adds the shards' data files into one `.coverage`; the union is the suite's coverage because the
shards together ran every test once. The job fails when fewer data files arrive than there are shards (a missing
shard would show its code as untested). `coverage.json`, `coverage.txt` and the HTML report are uploaded as the
run's artifacts and kept 30 days.

`scripts/coverage_table.py` is the one new script: it reads `coverage.json` and the layer mapping and prints, per
subsystem and per module, statements, missed statements, branches, partly taken branches and the percentage, with
the largest absolute gaps first (a 14,000-line file at 80% hides more untested code than a small file at 40%). It
is written with the change that adds the tools, with tests on a made-up `coverage.json`.

## What the number will not include, said on the report

- **Windows-only code.** The `msvcrt`, `ctypes` and Redirection Guard paths run only on the Windows shards and
  show as missed in a Linux-only number. Second step, once the Linux run is steady: the Windows shards write data
  files the same way, and `[tool.coverage.paths]` maps the Windows checkout's path onto `src/` so that both
  combine. Until then the table marks those modules "Windows paths not measured".
- **Child processes.** Code a test starts as a separate Python process (the service entry points, some scripts)
  is not traced unless coverage is started in the child. Coverage has a setting for it; it is left off at first
  and the handful of modules concerned is listed on the report.
- **Modules loaded by name.** They are measured like any other once imported; a module no test imports at all
  appears with 0%, because `source` lists the folders and not what happened to be imported.
- **What a test asserts.** A line that ran is not a line that was checked. The table finds code no test touches;
  it does not grade the tests.

## Known risks

- Tests that depend on speed or on threads finishing in time (the audit's tests-9) may fail under tracing. They
  do not fail the coverage run (see `|| true`); they are listed from its junit output as candidates for the
  injected clock.
- The data file per shard is a few megabytes with branch data; recording which test ran each line
  (`--cov-context=test`) multiplies that and stays off until there is a question it answers.

## Locally

The whole suite takes hours on the workstation and is not run there for coverage. One subsystem's fast tier is
enough to look at one module while working on it, once the tools are installed:

```
python -m pytest $(python scripts/tests_for.py publishing --fast) --cov=src --cov-branch --cov-report=term-missing
```

The percentage from such a run is only a lower bound for that subsystem.

## Later: a floor that only rises

After three weekly runs that agree with each other to within a point per subsystem, a floor per subsystem can be
committed (`.github/coverage_baseline.json`) and held by a ratchet like the lint, size and layer ones: the weekly
run fails when a subsystem falls more than one point below its floor, and the floor is raised by hand, never
lowered without a stated reason. A per-push coverage gate is not planned.

## Steps, in order

1. Add the pinned tools to the dev group, the settings above, the lock exports and notices (one change).
2. Add `scripts/coverage_table.py` with its tests, and `coverage.yml` with the shard and combine jobs.
3. Run it by hand once; record the slowdown per shard and set the time limits; fix what tracing breaks.
4. Switch on the weekly schedule; put the subsystem table in the release notes of each release.
5. Windows data, then the floor.
