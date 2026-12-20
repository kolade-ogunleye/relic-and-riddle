# First release: installing on production by the elevated procedure

The operator's procedure for the first release (the reviewed commit of `claude/first-release`). It uses the
elevated procedure (`deployment/windows/Promote-ContentRelease.ps1` and `Update-ContentReleaseTree.ps1`), not the
automatic deployer: production's tree is at `v1.0.0-rc78-14-gb85bf5e`, which is not a release tag, and the
deployer pauses on such a tree (`Invoke-ContentReleaseDeployer.ps1:175-177`).

Written from the scripts and `docs/deployment.md` as they are in this release. No step of it was run on
production; the facts about the VM in section 2 were read there on 2026-12-11 without writing anything. The
commands were rehearsed on the development workstation under Windows PowerShell 5.1, on a scratch copy of the
repository holding production's own files from the read-only sample of 8 November; section 14 records what was
run and what came out. A step marked **UNVERIFIED** could not be confirmed there or from the code; section 12
lists each one with who can close it and how.

**Superseded for later releases (18 Dec 2026).** From the stability release on, `Update-ContentReleaseTree.ps1`
runs the release check (`scripts/release_check.py`, at most 20 minutes; `docs/deployment.md`, "The release check")
instead of the whole suite in the window. Where this document says the suite runs in the window, takes 7 to 9 hours,
needs `-WaitMinutes 720` or leaves 3.9 GB of temporary files, that holds for this first release's procedure only;
the window of a later release is under an hour and `-WaitMinutes 60` covers it. Run the release's own copy of the update script: the
copies from this release (the running tree's, `relic-release`, `relic-stage\scripts`) still run the whole suite
(`docs/deployment.md`, "Which copy of the update script").

How this document is laid out: the run sheet below is the operator's front page; sections 0 to 9 are the
procedure; sections 10 to 14 are decisions, findings and the record of what was rehearsed; appendix A holds the
reasons and the history of the window's steps, which were taken out of section 6 so that the window can be
followed in one sitting.

## Run sheet (the operator's front page)

Every row is one step, in order, with where it is written out. Follow the rows; open the section for the
commands. The window itself is rows 12 to 23: step 8 on the day (row 12), section 6 (rows 13 to 19), which
holds commands and stop conditions only (the reasons are in appendix A), and section 7 (rows 20 to 23). A
**stop** before row 13 costs nothing: production is still running.

**Before the window** (days before; nothing here stops production)

| # | Do | Where | Stop if |
|---|---|---|---|
| 1 | Both domain controllers up and expected to stay up | Section 0 | It cannot be confirmed |
| 2 | The third rehearsal is run (section 1; required, after rows 4 to 8 for its commit) and its result is filled in: the final product code, beside the `.env` copy, 0 failed, no `REAL STATE CHANGED` | Section 1; section 14, "The third rehearsal"; the gate of section 0 | It still reads `RESULT PENDING`, or it failed |
| 3 | The release commit is the commit of that rehearsal, or differs from it only under `tests/`, `docs/` and in `README.md` as section 14 ("The third rehearsal") records; CI green, approved; `<operator-home>` is written down | Step 1 (section 4); section 0, the gate's item 3 | It differs from the rehearsed commit in any other file (`git diff --stat fe785feb <release-commit>`); the path is not known |
| 4 | Build the stage, copy it to the VM | Step 2 | The wheel count or a hash differs |
| 5 | Fetch the commits, second worktree | Step 3 | `rev-parse` is not the commit |
| 6 | Read-only checks, the session's variables, the record check, the route check | Step 4 | Free space low; a variable named in the listing; the record check short of `12000` and `2` |
| 7 | Marine map files | Step 5 | `map files not as listed` is not 0 |
| 8 | FriBiDi in `ContentRuntime\bin` | Step 6 | `Test-Path` is not `True` |
| 9 | List production's own files, and every other file git reports | Step 7 | A file no list holds: settle it with the lander now |
| 10 | `.env`: add the two settings, fix or remove the Azure lines, set the voice id, rename the share-alike line | Section 5 | |
| 11 | The suite's pre-checks: two photos, script library line endings, ruff | Step 8, last block | A photo hash that is not listed; a count that is not 0 |

**The window**

| # | Do | Where | Stop if |
|---|---|---|---|
| 12 | Both domain controllers up and staying up; bot idle, nothing booked; verified backup; deployer `Disabled`; legacy tasks decided; step 7's two blocks run again today | Step 8; section 0 | The controllers cannot be confirmed; anything open or booked; a file no list holds |
| 13 | Elevated: start the promotion (it stops the pipeline and waits) | Step 9 (section 6) | No `Pipeline stopped.` |
| 14 | SSH: move production's files to `data\host` | Step 10 | `tracked files still modified` is not 0 |
| 15 | SSH: the session's variables (expect none), copy the database, note the start | Step 11a | It throws (a variable is set: clear it and run 11a again); 0 files copied |
| 16 | SSH: the `PIP_` lines, the suite's own record (`PYTEST_ADDOPTS`), the update in a child process with all it prints kept in `before-suite\update.log`, and the end note, pasted as one | Step 11b | |
| 17 | **Touch nothing until it ends** (section 3 for how long). No `.env` edit, no database tool, session kept alive | Step 11c | The session drops: row 26 |
| 18 | Read the `ready` line and the settings line | Step 11, the table at its end | `ready <previous-commit>`: row 25 |
| 19 | The elevated window finishes by itself: new worker, probe | Step 12 | `new worker recorded: False`; a probe line not passed |
| 20 | Health check | Section 7, first block | Not `exit 0` |
| 21 | What the suite wrote: usage rows and files written during the suite | Section 7, second block | A usage row; a file outside `cache\` other than the two named in section 7 |
| 22 | The table of checks, and `recheck_pd_bases.py` | Section 7 | Exit 1: decide those photos before any run |
| 23 | The operator picks the first topic; the scheduler stays paused until he resumes it | Section 7 | |

**If it goes wrong**

| # | Case | Where |
|---|---|---|
| 24 | A stop condition of rows 1 to 12 | Do not open the window. Nothing has changed on production |
| 25 | The update failed (`ready <previous-commit>`): put the files back at once, check the four package versions, then "What the suite wrote", then read why in `before-suite\update.log` and `before-suite\suite-junit.xml` | Section 9, "The update failed" |
| 26 | The SSH session dropped: look for the running update first; never start a second one beside it; if it finished by itself, write the end note from the flag's time | Section 9, "The SSH session dropped" |
| 27 | The promotion window timed out or was closed | Section 9 |
| 28 | The controllers went down: leave the sessions open, let step 11 finish | Section 0, item 3 |
| 29 | A later rollback: items 1 to 8 in order; item 7 (`.env` blocks) before item 5 | Section 8 |
| 30 | A step says "tell the lander": note what was seen and go on, unless the same sentence says stop | Section 6, opening |

## 0. First of all: both domain controllers up, and staying up

**Do not open a window, and do not start the rehearsal of section 1, unless both of the lab's domain controllers
are up and will stay up until the last step is done.** Check it before the window starts, not during it.

What was seen on 2026-12-11 (by the lander, read-only; reported here, not reproduced by the writer):

- Both domain controllers shut themselves down about an hour after each start.
- The cause, as found in the lab that day: the controllers run evaluation media and their evaluation licences had
  expired; a server whose evaluation has expired shuts itself down every hour. They were re-armed on 2026-12-11.
  That was the last re-arm the media allows, and it lasts about 180 days (into June 2027). After that the hourly
  shutdowns return unless the lab licenses or replaces the servers: the lab's matter, noted here because every
  window, and every rollback, needs the controllers for hours on end.
- While they are down, the jump host resolves no lab name and the VM refuses domain logins.
- The managed tasks run as domain service accounts (`LAB\rr-pipeline$`, `LAB\rr-backup$`; AGENTS.md).

Why this comes first: the window is 8 hours or more by the figures of section 3, far longer than an hour, and
three things in it need the domain. What the operator would see if the controllers went down inside the window:

| What | What happens | Basis |
|---|---|---|
| An SSH session that drops | It cannot be opened again until the controllers are back: no lab name resolves and the VM refuses the login. Whatever the session was doing has stopped (section 9, "The SSH session dropped"). The pipeline stays down, with the stop file in place, for as long as that takes | Seen on 2026-12-11 for new connections |
| An SSH session that is already open | Whether it survives the controllers going down is **UNVERIFIED**. The suite itself asks nothing of the domain: it runs as a process of the logged-in user, every test blocks network connections (`tests/conftest.py:226-230`) and no test starts a scheduled task. So a session that stays open should finish steps 10 and 11 and write `ready`; that it does stay open is the unknown | Read from the code; the lander's rehearsal (section 14) runs inside an open session |
| The elevated window | Whether it stays usable is **UNVERIFIED**: these notes do not know how the operator reaches it or under which account | Not known here |
| The restart of the managed task (step 12) | `Start-ScheduledTask` starts `RelicAndRiddle-Production-Unattended`, which runs as `LAB\rr-pipeline$`. Whether Windows can start a task under a domain service account with no controller reachable is **UNVERIFIED**; do not count on it. The script waits 4 minutes for a new worker record, then prints `new worker recorded: False` with a warning and goes on (`Promote-ContentRelease.ps1:120-134`): it does not stop, and it has already removed the stop file | Read from the script |
| The probe (step 12) | It registers and starts a one-time task as `LAB\rr-pipeline$` (`Promote-ContentRelease.ps1:140-167`); with no controller, expect the registration or the start to fail, or `The probe produced no report within 10 minutes`. **UNVERIFIED** | Read from the script |
| The backup task | It runs as `LAB\rr-backup$`; the same unknown | AGENTS.md |

So, before step 9 (and before the rehearsal's SSH session is opened):

1. Both controllers are up. How that is checked is the lab's own procedure and is **UNVERIFIED** here: these
   notes do not describe lab internals. Since the re-arm of 2026-12-11 the hourly shutdown has a known cause and
   should not recur for about 180 days; that the controllers have in fact stayed up for 10 hours or more since then
   is for the operator to confirm in the lab, not something these notes have seen. A new SSH session to the VM
   that opens shows only that a controller answered at that moment.
2. The operator is satisfied that they will stay up for the whole window: the stop (step 9), the suite (step 11),
   the restart and the probe (step 12) and the checks of section 7. If that cannot be said, do not open the
   window: a pipeline that is stopped and cannot be restarted, behind a VM that cannot be logged in to, is the
   worst state this procedure can reach.
3. If they go down inside the window all the same: leave every open session open and let step 11 finish; bring
   the controllers back by the lab's procedure; then look at what step 12 printed. If it printed
   `new worker recorded: False`, read the pipeline's log and start the task again once the controllers are up
   (elevated: `Start-ScheduledTask -TaskName 'RelicAndRiddle-Production-Unattended'`); the stop file is already
   gone, so nothing else holds it. If the promotion window itself was lost, section 9, "The promotion window
   timed out or was closed".

**No window while a result is pending.** Three things in this document are filled in before a window and
nothing else checks them, so check them here, before step 9:

1. Section 14, "The third rehearsal": its first line no longer begins `RESULT PENDING`, and what replaced it
   says 0 failed, no `REAL STATE CHANGED`, on the final product code, beside the `.env` copy.
2. `<release-commit>` is known, and is the commit that rehearsal ran or differs from it only under `tests/`,
   `docs/` and in `README.md`, as that section records (step 1).
3. `<operator-home>` is known: the full path of `$HOME` in the operator's SSH session.

If any of the three cannot be said, do not open the window.

Nothing in this procedure ships development's `.env`, database, usage counters, approvals or posting queue. Only
the operator reads or edits production's `.env` (section 5); the application itself may add missing settings to
it at its first start (section 5, last paragraphs). The release's tests do not read it (section 5).

Names used below:

| Name | Meaning |
|---|---|
| `<release-commit>` | The 40-character commit the operator approved for this release (passed CI and the development test). **A placeholder, to be filled in:** wherever it stands in a command, type the 40 characters in its place, without the angle brackets. It stands bare in four blocks (section 1's build block, step 2, step 3, and the block of section 8, item 3) and inside a quoted string in two (step 11b; section 9's `Set-Content` line). Left as printed, PowerShell refuses a bare one (`<` is a reserved operator) and `cmd` reads the one of step 11b as a redirection; lines pasted after a refused line may still run |
| `<previous-commit>` | `b85bf5ed3de5cf3b17c496b2bb998c9b028bdcad`, what production runs today (`v1.0.0-rc78-14-gb85bf5e`) |
| `$HOME\relic-and-riddle` | The application tree on the VM (`launch.json` `app_root`), "the production tree" |
| `$HOME\relic-stage` | The staging folder `Update-ContentReleaseTree.ps1` reads (its `-Stage` default) |
| `$HOME\relic-release` | A second worktree of the release, for its scripts (step 3) |
| `$HOME\relic-rehearsal` | A separate clone, environment and temporary folder for the rehearsal (section 1) |
| `$HOME\relic-promote.flag` | The hand-off flag both scripts use |
| `<operator-home>` | The full path of `$HOME` in the operator's SSH session, typed out for the elevated window |

`$HOME` must hold no space: the staged wheel folder is given to pip in a variable that splits on spaces, and the
update's command line and the junit file's path are written without quotes (step 11b).

## 1. Rehearsal before the window (no downtime)

Run the release's full test suite on the VM once, in its own folder, before any window is opened. The pipeline
stays as it is (running, scheduler paused). **It is required, not optional:** section 0 opens no window without
the result of a rehearsal of the release commit (run sheet, row 2), because both rehearsals so far failed, the
final commit has never run on the VM, and the install is rolled back if the suite fails inside the window. What
remains the operator's own decision is the copy of production's `.env` that the rehearsal runs beside (below).

**Since the first window (2026-12-15) the rehearsal tree must hold what production's tree holds** (run folders,
photos, caches, music audio, `data\host`): the three failures and the one loss of that window came from files a bare
clone does not have. Section 14, "The first window", says what is copied in and what is compared afterwards.

**What it answers.** How long the suite takes on the VM (section 3 has the figures), and
whether it passes with the VM's Python, Windows build, processors, ffmpeg, FriBiDi library and map data. Two
tests are already known to depend on files of the machine (steps 5 and 6); the rehearsal is how any other is
found without a rolled-back window.

**What it does not answer. A pass here is not yet a pass in the window.** The run inside the window differs in
these conditions:

- **Production's `.env` on disk. Closed in the tests from round 6; shown on the VM only by the third rehearsal.**
  Up to round 5 the application loaded `<tree>\.env` in every test process and passed its values to every
  child process, and a rehearsal tree has no `.env`, as in CI. The second rehearsal, beside a copy of
  production's `.env`, failed 80 tests and errored in 5 that pass without the file (section 14). From round 6 a
  test run does not read the tree's `.env` at all (section 5, last part; appendix A, step 11), and CI runs the
  suite beside a made-up `.env` with every setting changed. **The third rehearsal runs the final commit beside
  the copy of production's `.env` again:** it is the only run before the window that shows this on the VM, and
  the window does not open without its result (section 0). The tests blank every credential and block every
  network connection in their own process, and from round 6 no child process of a test receives a value of the
  copy either; it is deleted with the folder. Making the copy was, and stays, the operator's decision.
- Production's other files under `tools\`. Closed here: the build block copies production's whole `tools` folder,
  so the tests that run only where those files exist run in the rehearsal too
  (`tests/test_qf90_third_party_notices.py:95-104` compares each present model file with its hash in
  `tools/MANIFEST.json` and fails on a different copy; `tests/test_qf136_visual_critic.py:251-262` runs the face
  model).
- Production's untracked files in `assets`, `data` and `output`. Not in the rehearsal tree. One test reads every
  `output/run_*/words.json` (`tests/test_lane_c_captions_cycle3.py:279-283`); the reviewer ran it on the 34 such
  files of the production sample and it passed. Low risk, not closed.
- Production's own records in the tree. The rehearsal tree is a clean checkout. Step 10 leaves the production
  tree in the same state for the tracked files; the files production has besides (photos, `.picture_text.json`)
  are not in the rehearsal tree. On the workstation, the 40 test files that walk those folders passed with the
  sample's files in place (section 14).
- Variables of the SSH session. A `RELIC_`, `PIP_`, `PYTHON` or `PYTEST_` variable, or a variable with the name
  of one of the application's settings (`FONT_SIZE` typed into a session is read by the tests like any other
  environment value), set in one session and not the other changes what runs (`RELIC_APP_ROOT` would point the
  rehearsal's configuration at the production tree, `src/config.py:25`). The run block below, step 4 and step
  11a list their names, the settings' names taken from the release's `.env.example`; expect none. Read on the
  VM on 2026-12-12 (read-only): no `RELIC_*`, `PIP_*` or `PYTHON*` variable is set there at user or machine
  level, so a new session starts without one; the settings' names were not looked for then.
- **Production's database.** A rehearsal tree has no `data\pipeline.db` of production's. Up to and including
  `d136040e` the tests opened and wrote the database of the tree they ran in (appendix A, step 11, has the fact
  and the figures): both rehearsals so far wrote their own tree's `data\pipeline.db`, and production's was not touched
  by them (checked read-only on the VM on 2026-12-12). From the next commit the tests cannot open it and the run
  fails if it changes. What no rehearsal can show is a test that reads production's own rows; after that
  change no test can.
- The suite under `LAB\rr-pipeline$`. Both this run and the window's run are the operator's user.

**What it needs.**
- Steps 1 to 6 of section 4 done first (the stage, the fetch, the read-only checks, the marine map files, the
  FriBiDi library). None of them stops the running pipeline.
- An SSH session that stays open for the whole run (`ssh -o ServerAliveInterval=60`, a workstation that does not
  sleep). **Keep it open; do not count on a run outliving its session.** The first rehearsal did outlive one:
  its session was closed from the workstation's end, the test processes kept running on the VM and the log kept
  advancing to the end. Why it survived is not established, so it may not happen again, and inside a window it
  must not be relied on. If the session drops: open a new one and look before doing anything else, with
  `Get-CimInstance Win32_Process -Filter "Name='python.exe'" | Select-Object ProcessId, CreationDate, CommandLine`
  (are the `pytest` processes still there?) and `Get-Item $HOME\relic-rehearsal\suite.log | Select-Object Length, LastWriteTime`
  twice, a minute apart (is the log still growing?). Still running: leave it and read the log's end when the
  processes are gone; the lines after the pytest line of the run block were not run, so the minutes are
  the log's first and last write times. Gone, with no final pytest line in the log: the run ended with the
  session; nothing needs cleaning up, start the second block again.
- Both domain controllers up for as long as the session is needed (section 0): a session that drops while they
  are down cannot be opened again until they are back.
- Four test workers on the VM's 10 logical processors, beside the idle pipeline. Do not start a production run
  while it runs. The VM's memory is **UNVERIFIED** (step 4 prints it); if a worker is killed for memory, the run
  fails and says so.
- Disk, of the 18.9 GB free before the first rehearsal (11.3 GB afterwards, with its folder still in place):

| Item | Size | Basis |
|---|---|---|
| The stage: bundle, 131 wheels, model, marine files (step 2) | 0.63 GB | Measured on the workstation: 0.35 + 0.21 + 0.07 GB |
| Commits fetched into the production repository, and `$HOME\relic-release` (step 3) | about 0.9 GB | 0.35 GB of objects, a 0.5 GB checkout |
| The rehearsal clone's own repository (`--no-hardlinks`) | about 0.6 GB | The development repository is 0.5 GB packed; production's is **UNVERIFIED** (`git count-objects -vH`) |
| The rehearsal checkout | 0.5 GB | Measured |
| The rehearsal environment | 0.9 GB | Measured: 874 MB for the 111 wheels installed |
| The copy of production's `tools` folder, and the model | 0.3 GB or more | `SR_HR.tif` is 233 MB, the outlines 17 MB, the model 67 MB; what else production's `tools` holds is **UNVERIFIED** (the build block prints the size) |
| The suite's temporary files (`$HOME\relic-rehearsal\tmp`) | 3.9 GB | Measured on the VM for the full run of 2026-12-11/12; the last two lines of the run block print the folder's size and the free space |
| **Total** | **about 8.2 GB: 1.5 GB for the stage and the release worktree, 6.7 GB for the rehearsal folder** | The 6.7 GB is the measured size of the whole rehearsal folder after the full run (repository, checkout, environment, `tools`, temporary files) |

  Stop if step 4 shows less than 9 GB free before a rehearsal: its folder alone grows to 6.7 GB.

**Build it (SSH session, no elevation).** `<release-commit>` in the seventh line is a placeholder: put the 40
characters of the commit to rehearse in its place before pasting.

```powershell
$stage = "$HOME\relic-stage"
$r = "$HOME\relic-rehearsal"
if (Test-Path -LiteralPath $r) { throw "$r exists already: remove it first" }
New-Item -ItemType Directory -Path $r | Out-Null
git clone --quiet --no-hardlinks --no-checkout $HOME\relic-and-riddle $r\tree
git -C $r\tree fetch --quiet $stage\rr-release.bundle release-stage
git -C $r\tree checkout --quiet --detach <release-commit>
git -C $r\tree rev-parse HEAD                              # must print <release-commit>
$base = & $HOME\relic-and-riddle\.venv\Scripts\python.exe -c "import sys; print(sys.base_prefix)"
& "$base\python.exe" -m venv $r\venv
& $r\venv\Scripts\python.exe -m pip install --quiet --disable-pip-version-check --require-hashes --no-deps --only-binary=:all: --no-index --find-links $stage\wheels -r $r\tree\requirements.lock
"hashed offline install: exit $LASTEXITCODE"
$from = (Resolve-Path -LiteralPath $HOME\relic-and-riddle\tools).Path
$copied = 0
foreach ($file in Get-ChildItem -LiteralPath $from -Recurse -File -Force) {
    $to = Join-Path "$r\tree\tools" $file.FullName.Substring($from.Length + 1)
    if (Test-Path -LiteralPath $to) { continue }               # a file the release ships stays as shipped
    New-Item -ItemType Directory -Force -Path (Split-Path $to) | Out-Null
    Copy-Item -LiteralPath $file.FullName -Destination $to
    $copied += $file.Length
}
"copied from production's tools folder: {0:n2} GB" -f ($copied / 1GB)
New-Item -ItemType Directory -Force -Path $r\tree\tools\models | Out-Null
Copy-Item -LiteralPath $stage\realesrgan_x4plus.onnx -Destination $r\tree\tools\models -Force
Get-FileHash $r\tree\tools\geo\*.geojson, $r\tree\tools\geo\relief\*.tif | Format-Table Hash, Path
```

- The clone has its own repository, so nothing the tests do with git can reach production's. `--no-hardlinks`
  makes real copies of the objects.
- The environment is new and is filled from the staged wheels only, each checked against its hash: the same
  install the window does, into another folder. Expect `hashed offline install: exit 0`.
- Production's whole `tools` folder is copied (read-only on production), every file the release does not ship
  itself: the map data (after step 5 it holds the marine files), the face model, the upscaler's files and
  whatever else is there. So the suite runs on production's own files, as it will in the window. The model is
  then placed from the stage, as the update script does (`Update-ContentReleaseTree.ps1:84-86`). The last line
  prints the map files' hashes: compare with step 5's list.
- Nothing is copied from production's database, `assets`, `data` or `output`. The copy of `.env` is the
  operator's own decision ("What it does not answer"); for the third rehearsal it goes to `$r\tree\.env` after
  this block and before the run block, and nowhere else. The tests do not read it; it is there so that the run
  shows that.

**Run it.**

```powershell
$r = "$HOME\relic-rehearsal"
Set-Location $r\tree
$names = @(Select-String -LiteralPath .env.example -Pattern '^#?\s*([A-Z][A-Z0-9_]*)=' -CaseSensitive | ForEach-Object { $_.Matches[0].Groups[1].Value } | Sort-Object -Unique)
$set = @(Get-ChildItem Env: | Where-Object { $_.Name -match '^(RELIC_|PIP_|PYTHON|PYTEST_)' -or $names -contains $_.Name } | ForEach-Object { $_.Name })
"setting names in the template: $($names.Count); set in this session, of them or of the RELIC_, PIP_, PYTHON and PYTEST_ names: $($set.Count) $($set -join ', ')"    # expect 0 and no name
$env:PATH = 'C:\ProgramData\HNSHL\ContentRuntime\bin;' + $env:PATH
$env:PYTEST_ADDOPTS = "--junitxml=$($r -replace '\\', '/')/suite-junit.xml --durations=50"
$started = Get-Date
cmd /c "$r\venv\Scripts\python.exe -m pytest -q -p no:cacheprovider -n 4 --basetemp $r\tmp 2>&1" | Tee-Object -FilePath $r\suite.log
"exit $LASTEXITCODE after $([int]((Get-Date) - $started).TotalMinutes) minutes" | Tee-Object -FilePath $r\suite.log -Append
Remove-Item Env:PYTEST_ADDOPTS
"{0:n1} GB under {1}" -f ((Get-ChildItem -LiteralPath $r -Recurse -File -Force | Measure-Object -Property Length -Sum).Sum / 1GB), $r
Get-PSDrive C | Select-Object Used, Free
```

- This is the window's command (`Update-ContentReleaseTree.ps1:91`) with the same `PATH` line (`:90`, which is
  also how the FriBiDi library of step 6 is found), plus
  `--basetemp` so the temporary files land in the rehearsal folder and can be measured and deleted.
- **The record, written outside the tree, as in the window (step 11b).** `PYTEST_ADDOPTS` makes pytest itself
  write `$HOME\relic-rehearsal\suite-junit.xml` (every test with its result and time, and the whole text of each
  failure) and print the 50 slowest tests before its summary (`--durations=50`); `cmd /c "... 2>&1"` joins the
  program's two output streams before PowerShell sees them, and `Tee-Object` writes every line to
  `$HOME\relic-rehearsal\suite.log` as it shows it. Both files are beside the tree, not in it, so the suite's
  own checks of the tree (untracked files, real state) see nothing of them. The path in `PYTEST_ADDOPTS` is
  written with forward slashes: pytest reads that variable like a command line and would drop backslashes.
- Expect `setting names in the template: 208` and `... names: 0`. If a name is printed, clear that variable
  first (`Remove-Item Env:<name>`) or use a new session: the window's run must not differ from this one by a
  session variable.
- Expect the last pytest line to read `... passed, ... skipped` with no `failed` or `error`, and `exit 0`.
  Beside a `.env` copy, expect just above it the line
  `settings: the code's defaults; .env was not read (present); set in the real environment: none`.
- Note the minutes. Section 3 and the `-WaitMinutes` of step 9 are planned from this figure.
- If it fails: send `$HOME\relic-rehearsal\suite-junit.xml` and the last 200 lines of
  `$HOME\relic-rehearsal\suite.log` (`Get-Content -Tail 200`) to the lander. No window until the cause is
  understood. Section 14, "The third rehearsal", says what a failure of two known tests means.

**What it writes.** Only `$HOME\relic-rehearsal`, and pip's and pytest's usual files in the user's profile and
`%TEMP%`. It writes nothing into the production tree, its `.git`, its `.venv` or `ContentRuntime`. It reads from
the production tree: the repository (to clone), the path of the base Python, and the `tools` folder.

**Remove it** when the result is noted: `Remove-Item -Recurse -Force $HOME\relic-rehearsal`.

**UNVERIFIED:** these two blocks have not been run on the VM as written. Both ran on the workstation under
Windows PowerShell 5.1 against the scratch copy, the run block with two test files instead of the whole suite
(section 14); the copy of the whole `tools` folder was run there on a made-up folder only. The run block's
record lines (`PYTEST_ADDOPTS`, `cmd /c`) are from round 7 and were run on the workstation with a few test files
(section 14, "Round 7"); the third rehearsal is their first run on the VM and over SSH.

**Two rehearsals were run by the lander (2026-12-11/12), both of `a4dd6caf`, both failed.** Neither was these
blocks to the letter: each was in the daily user's own folder on the VM, cloned from the public repository, with
the hashed install taken from PyPI instead of a stage, a copy of production's whole `tools` folder plus the
marine files, and the FriBiDi library supplied in the rehearsal folder. The first, with no `.env`: 433 minutes,
**8 failed**. The second, beside a copy of production's `.env`: 479 minutes, **87 failed and 5 errors**. Each
failure would have rolled an install back. Section 14 has the results and the causes; all are faults of the
tests, corrected after `a4dd6caf`, so **`a4dd6caf` must not be the commit of a window**. A third rehearsal, of
the final commit beside the `.env` copy, is still to be run; section 14 has the place for its result and
section 0 makes it a condition of the window.

## 2. Production today (checked read-only on 2026-12-11)

- Windows PowerShell 5.1 only, no PowerShell 7. Every command below is written for 5.1. The execution policy is
  `RemoteSigned`.
- 10 logical processors (an earlier note said 6). 18.9 GB free of 98.6 GB.
- Python 3.11.9 is the base interpreter. git 2.56.
- The VM reaches `pypi.org` and `github.com`.
- Production's git remote is a local bundle file, not a network address: the tree does not fetch from GitHub by
  itself. Step 3 brings the release in from a bundle in the same way.
- The scheduler is paused (`scheduler_paused=true`) and there is no open booking: reel 18 and story 19 were
  cancelled by the operator on 2026-12-11. 45 runs, the last on 6 November; 6 topics queued.
- The tree is at `<previous-commit>` with 37 tracked files modified in place (asset credits and storyboards,
  fact sheets).
- `.env` (names only were read): no `FACT_RECORD_KEY`, no `TELEGRAM_CLEAN_CHAT`, no `FB_TEXT_POSTS`,
  `FB_PHOTO_CARDS` or `TIKTOK_POSTS`. `AZURE_SPEECH_KEY` is set, and Azure rejects it (HTTP 401 at the pre-flight
  health check). `ELEVENLABS_VOICE_ID` is set; its value is not known. `YOUTUBE_SHORTS` is set. Read again on
  2026-12-12 (names and the file's date only): 92 names; last written on 2026-10-29;
  `BEAT_IMAGES_ALLOW_SHARE_ALIKE` is there under its old name and `IMAGES_ALLOW_SHARE_ALIKE` is not;
  `FREE_LIGHT_MODEL` is there and empty (section 5 for both).
- No `RELIC_*`, `PIP_*` or `PYTHON*` variable is set at user or machine level (read on 2026-12-12).
- `tools/geo` holds the two outline files (the 1:10m subunits and the 1:50m countries) and `SR_HR.tif`, and no
  marine file. Their hashes were not compared (step 5 does).
- The lab's two domain controllers stopped by themselves about an hour after each start: expired evaluation
  licences, re-armed that day for about 180 days with no re-arm left (section 0).
- No FriBiDi library on the VM (found by the rehearsal, section 14): step 6 is needed.
- Not known: whether the automatic deployer is installed, which launcher copy is in
  `C:\ProgramData\HNSHL\ContentRuntime\tools`, and whether the two legacy interactive tasks still exist (the daily
  user cannot read those folders or the tasks).

## 3. Time and space

| Part | Time | Basis |
|---|---|---|
| Staging on the workstation and copying to the VM (step 2) | 15 to 40 minutes | 0.63 GB to copy. Building it took 14 minutes on the workstation, downloads included |
| Fetch, checks, map files, lists (steps 3 to 7) | 30 to 45 minutes | Read-only commands and two small copies |
| The rehearsal (section 1) | 7 to 9 hours, unattended | See below |
| Stop (step 9) | Up to 5 minutes | `Promote-ContentRelease.ps1:98-100` |
| Production's files, checkout, hashed install, model (steps 10 and 11) | 10 to 20 minutes | The install of the lock over the old packages took 3 minutes on the workstation; **UNVERIFIED** on the VM |
| Test suite inside the window (step 11) | **7 to 9 hours; plan on about 8** | See below |
| Restart, legacy-task step and probe (step 12) | Up to 15 minutes | 4 minutes for a new worker, 10 for the probe (`Promote-ContentRelease.ps1:125,152`) |
| Checks after the install (section 7) | 30 to 60 minutes | |

The suite time: `Update-ContentReleaseTree.ps1:91` runs the whole suite with `-n 4` and no time limit while the
pipeline is stopped. This paragraph is the one place the figure is worked out; the rest of the document refers
here. Measured on the VM, both times `a4dd6caf` with 4 workers on the VM's 10 logical processors and the
pipeline idle beside it (section 14):

| Run | Minutes | Note |
|---|---|---|
| First rehearsal, no `.env` | 433 (7 h 13 min) | 15,985 tests; 8 failed |
| Second rehearsal, beside the `.env` copy | 479 (7 h 59 min) | 87 failed and 5 errors, among them one child process that ran into its 25-minute limit |

Neither run had the real-state guard, which came after `a4dd6caf`. The guard makes the tests about a tenth
slower: measured on the workstation, 1,327 s to 1,461 s on 120 test files (the builder) and 177 s to 195 s on 13
(the fourth fixes review, which traced it to the hook normalising the path of every file a test opens). Round 6
no longer normalises a path that is only read, unless its name could be the database's or a `.env` file's;
what that gives back was not measured on a full run. So **plan on about 8 hours for the suite** (433 minutes
and a tenth: about 480), **7 to 9 hours as the range, and 8 to 10 hours for the whole stop** (stop, files,
install, suite, restart and probe: the rows above). The third rehearsal took 389 minutes (6 h 29 min) on the
final product code, and the two full runs before it 366 and 493 minutes (section 14): the plan of about 8
hours stays. For comparison, CI run 48339159203 ran the same suite as 18 shard jobs of 16.8 to 32.3 minutes
each on 4 Linux workers, 414 minutes in all with set-up, and one full run on the development workstation took
2 h 44 min.

The wait of step 9: `-WaitMinutes 720` (12 hours) stays. It has to cover the stop (up to 5 minutes), steps 10 and
11 before the suite (10 to 20 minutes) and the suite: about 505 minutes with the figure above, which leaves
about 215 minutes, more than two fifths as much again, for a slower run. The default of 60 would end in the
suite's first hour. A long wait costs nothing: the promotion continues as soon as the update writes `ready`.
Every hour of the stop is an hour the domain controllers must stay up (section 0).

Disk inside the window: the stage and the second worktree (1.5 GB) are already counted in section 1. The install
adds 30 packages to production's environment and raises five (the release's packages alone take 0.9 GB installed,
measured on the workstation; the old ones they replace are freed). The suite's temporary files go to
`%TEMP%\pytest-of-<user>`: **3.9 GB for one full run, measured in the rehearsal**. So the window itself needs
about 5 GB free at step 9, and step 4 asks for 8 (not enough by itself: shadow copies of the drive took a further
9 GB in the second window; section 14, "The second and third windows"). The VM had 18.9 GB free before the first
rehearsal and 11.3 GB
after it, with the 6.7 GB rehearsal folder still there: remove the rehearsal folders before the window (section
1), which returns that space. pytest keeps the last three runs there
and removes older ones only when a new run starts, so after a failed window delete that folder before the next
attempt (`Remove-Item -Recurse -Force $env:TEMP\pytest-of-$env:USERNAME`; pytest's default naming, not checked
on the VM).

## 4. Before the window: stage the release

Nothing in this section stops the running pipeline. Step 5 adds two map files the running code does not read;
nothing else in the production tree's working files changes.

**Step 1. Confirm the release commit (workstation).** `<release-commit>` passed the full suite in CI and the
development test, and the operator has approved it for install. Changes nothing.

**Step 2. Build the stage (workstation) and copy it to the VM.** In Windows PowerShell or PowerShell 7, with
Python 3.11's `pip` on the path, from a checkout at `<release-commit>`, in an empty folder for the output
(`<release-commit>` in the first line is a placeholder: put the 40 characters in its place):

```powershell
git branch -f release-stage <release-commit>
git bundle create rr-release.bundle b85bf5ed3de5cf3b17c496b2bb998c9b028bdcad..release-stage
pip download --require-hashes --no-deps --only-binary=:all: --platform win_amd64 --python-version 3.11 -d wheels -r requirements.lock
git show b85bf5ed3de5cf3b17c496b2bb998c9b028bdcad:requirements.txt | Set-Content -Encoding ASCII requirements-b85bf5e.txt
pip download --only-binary=:all: --platform win_amd64 --python-version 3.11 -d wheels -r requirements-b85bf5e.txt
(Get-ChildItem wheels -Filter *.whl).Count                      # 131 on 2026-12-11
Get-FileHash tools\models\realesrgan_x4plus.onnx                # 1DD781A70B7E849B473BF8CDB801F8CF1ABFC42438DE313048227691A854A3D3
python scripts\fetch_marine.py                                  # only if tools\geo lacks the two marine files
Get-FileHash tools\geo\ne_10m_geography_marine_polys.geojson, tools\geo\ne_50m_antarctic_ice_shelves_polys.geojson
Get-FileHash (Get-Command libfribidi-0.dll).Source               # 4C775E98B38991C93AFFAF71F088306B37FD2C0D94FF8A90C4906DB4669746C9
```

Copy to `$HOME\relic-stage` on the VM: `rr-release.bundle`, the `wheels` folder, `requirements-b85bf5e.txt`,
`realesrgan_x4plus.onnx`, the two marine files in a folder `geo`, and `libfribidi-0.dll` in a folder `fribidi`
(the names `Update-ContentReleaseTree.ps1:7-11,70,86` and steps 4 to 6 expect).

- **The release's wheels: 111.** `requirements.lock` has 112 pins; one (`onnxruntime ; sys_platform != 'win32'`,
  `requirements.lock:504`) is not for Windows, so the download and the install skip it. Stage all 111, not only
  "the wheels the release adds": production's packages are from before the lock, the release adds 30 packages
  and raises pillow, pydantic, soundfile and pytest. The install has no PyPI fallback: one missing or mismatched
  wheel stops the update and rolls it back (`Update-ContentReleaseTree.ps1:69-70`).
- **The old pins too (finding F3).** The fifth line stages the wheels of `<previous-commit>`'s
  `requirements.txt` and what they depend on (no `--no-deps`: that file is not a full lock). Both ways back
  install that file (section 9), and with these wheels in the stage neither needs a route to PyPI. The extra
  versions do not disturb the hashed install, which pins every version and hash. On 2026-12-11 this added 20
  wheels (131 in all, 0.21 GB).
- **The model** is required even if production already has it: the script copies it from the stage every time
  (`:86`) and fails without it. `tools\models` is not in the repository (gitignored), so a fresh checkout has no
  model: take the file from the development checkout's `tools\models`, or build it as `docs/upscaler.md` says.
  The hash above is the one the script checks.
- **The marine files (finding F4)** are public Natural Earth data. Their hashes must be the two listed in
  `.github/geodata.sha256` (`e3de8529...` and `67b7ae8e...`); step 5 checks them again on the VM.
- **The FriBiDi library** is the file the development workstation uses (`docs/HANDOVER-design.md`, operator
  decision of 2026-11-05: `libfribidi-0.dll` 1.0.18 from MSYS2's UCRT64 package, on the user's `PATH`). Step 6
  says why it is needed and checks whether the VM already has one.
- The VM's base interpreter is Python 3.11.9 (read on 2026-12-11), which is what the wheels are downloaded for.
  Step 4 prints the version of the environment's own interpreter before the wheels are trusted.
- Changes: files in the operator's profile on the VM only. Verify: the six items are in `$HOME\relic-stage`.

**Step 3. Bring the release's commits and scripts onto the VM (SSH session, no elevation).** `<release-commit>`
in the last line is a placeholder: put the 40 characters in its place before pasting.

```powershell
Set-Location $HOME\relic-and-riddle
git bundle verify $HOME\relic-stage\rr-release.bundle
git fetch $HOME\relic-stage\rr-release.bundle release-stage:refs/remotes/stage/release
git rev-parse refs/remotes/stage/release          # must print <release-commit>
git worktree add --detach $HOME\relic-release <release-commit>
```

- Why the second worktree: the two scripts must be this release's copies. The copies in the running tree are
  from `<previous-commit>`: its update script has no hashed install, and its promotion script has a fixed
  hand-off path and no `-KeepLegacyTasks`. `scripts/fetch_marine.py`, `scripts/fetch_relief.py` and
  `scripts/recheck_pd_bases.py` exist only in the new tree.
- Changes: git objects, one ref and one worktree record in the production repository; about 0.5 GB in
  `$HOME\relic-release`. The production tree's working files are not touched. Time: a few minutes.
- Verify: `git -C $HOME\relic-release rev-parse HEAD` prints `<release-commit>`; `git status` in
  `$HOME\relic-and-riddle` still shows `HEAD detached at b85bf5e` (or its branch) with the same 37 modified files.
- Then copy the two scripts into the stage, where they outlive the worktree (the rollback uses them):
  `New-Item -ItemType Directory -Force $HOME\relic-stage\scripts; Copy-Item $HOME\relic-release\deployment\windows\Update-ContentReleaseTree.ps1, $HOME\relic-release\deployment\windows\Promote-ContentRelease.ps1 $HOME\relic-stage\scripts`

**Step 4. Read-only checks on the VM (SSH session).**

```powershell
Set-Location $HOME\relic-and-riddle
$stage = "$HOME\relic-stage"
$python = "$HOME\relic-and-riddle\.venv\Scripts\python.exe"
& $python -V                                           # expect Python 3.11.x
& $python -m pip --version                             # 23.1 or later for --dry-run below
Get-ExecutionPolicy -List | Out-String
"{0:n1} GB free on C:" -f ((Get-PSDrive C).Free / 1GB)
"{0:n1} GB of memory, {1} logical processors" -f ((Get-CimInstance Win32_ComputerSystem).TotalPhysicalMemory / 1GB), $env:NUMBER_OF_PROCESSORS
@(Get-ChildItem $stage\wheels -Filter *.whl).Count     # 131 when built as in step 2 (111 for the lock, 20 more for the old pins)
& $python -m pip install --dry-run --quiet --disable-pip-version-check --require-hashes --no-deps --only-binary=:all: --no-index --find-links $stage\wheels -r $HOME\relic-release\requirements.lock
"the release's lock from the stage: exit $LASTEXITCODE"
& $python -m pip install --dry-run --quiet --disable-pip-version-check --no-index --find-links $stage\wheels -r $stage\requirements-b85bf5e.txt
"the old pins from the stage: exit $LASTEXITCODE"
(Get-FileHash $stage\realesrgan_x4plus.onnx).Hash      # 1DD781A70B7E849B473BF8CDB801F8CF1ABFC42438DE313048227691A854A3D3
& $python -m pip freeze --disable-pip-version-check | Set-Content -LiteralPath $stage\freeze-before.txt -Encoding ASCII
"packages recorded in freeze-before.txt: $(@(Get-Content $stage\freeze-before.txt).Count)"
```

Then the variables of this session, by name only, and the check that the window's record keeps a long output:

```powershell
$stage = "$HOME\relic-stage"
$python = "$HOME\relic-and-riddle\.venv\Scripts\python.exe"
$names = @(Select-String -LiteralPath $HOME\relic-release\.env.example -Pattern '^#?\s*([A-Z][A-Z0-9_]*)=' -CaseSensitive | ForEach-Object { $_.Matches[0].Groups[1].Value } | Sort-Object -Unique)
$set = @(Get-ChildItem Env: | Where-Object { $_.Name -match '^(RELIC_|PIP_|PYTHON|PYTEST_)' -or $names -contains $_.Name } | ForEach-Object { $_.Name })
"setting names in the template: $($names.Count); set in this session, of them or of the RELIC_, PIP_, PYTHON and PYTEST_ names: $($set.Count) $($set -join ', ')"    # expect 0 and no name
$probe = @'
import sys
sys.stderr.write("standard error, first\n")
for i in range(12000):
    print("standard output line", i)
sys.stderr.write("standard error, last\n")
'@
Set-Content -LiteralPath $stage\record-check.py -Value $probe -Encoding ASCII
Set-Content -LiteralPath $stage\record-check.ps1 -Value "`$ErrorActionPreference = 'Stop'; & '$python' '$stage\record-check.py'; Write-Host `"exit `$LASTEXITCODE`"" -Encoding ASCII
cmd /c "powershell -NoProfile -File $stage\record-check.ps1 2>&1" | Tee-Object -FilePath $stage\record-check.log | Select-Object -Last 1
"the record holds {0} of 12000 lines and {1} of 2 error lines" -f @(Select-String -LiteralPath $stage\record-check.log -Pattern '^standard output line \d+$').Count, @(Select-String -LiteralPath $stage\record-check.log -Pattern '^standard error, (first|last)$').Count
```

- Expect Python 3.11.x (3.11.9 was read as the base interpreter); at least 8 GB free for the window, 9 GB if a
  rehearsal is still to be run (18.9 GB on 2026-12-11; 11.3 GB after the first rehearsal, its folder in place);
  131 wheels; both `exit 0` lines; the model hash of step 2.
- `freeze-before.txt` is the only exact record of production's packages as they are today. `<previous-commit>`'s
  `requirements.txt` is not a full lock: installing "the old pins" from the stage resolves what it does not pin
  to the versions staged on the day (the reviewer saw certifi, filelock and cachecontrol come out newer than
  today's). So after either way back the environment is close to today's, not equal to it; compare a later
  `pip freeze` with this file to see the difference.
- **The session's variables (second block, its third and fourth lines).** The listing prints the names, never a
  value, of every variable of this session that would change what Python, pip, pytest or the application do: the
  `RELIC_`, `PIP_`, `PYTHON` and `PYTEST_` names, and every setting name of the release's `.env.example` (208
  names, commented lines included: the same names the test run itself looks for, `tests/conftest.py:22-24`).
  Expect `setting names in the template: 208` and `... names: 0`. A setting's name matters because the suite no
  longer reads `.env` but still reads the real environment: `FONT_SIZE` typed into this session would reach the
  tests exactly as the `.env` line used to. `RELIC_APP_ROOT` set for the user would point the rehearsal's
  configuration at the production tree (`src/config.py:25`); a `PIP_` variable would change every install. If one
  is listed, find where it is set before going on. No `RELIC_*`, `PIP_*` or `PYTHON*` name is set at user or
  machine level (read on 2026-12-12), so such a name listed here was set in this session. **The same listing is
  run again in the window's own session** (step 11a, which stops on a name) and in the rehearsal's run block.
- Two names never belong on production. `RELIC_IGNORE_ENV_FILE` is set by the test suite alone, in its own
  process: if it ever names the application's own `.env` in a session that starts the application, the bot, the
  daemon and the service entry point refuse to start and say so by name (`RELIC_IGNORE_ENV_FILE names this
  application's .env ... nothing was started`; the service entry point reports the type `RelicIgnoreEnvFileSet`;
  round 7). **Not so under the managed task:** the installed launcher (`runtime/content_runtime.py`) reads the
  token itself before `main.py` is ever started and does not have the named refusal, so under
  `RelicAndRiddle-Production-Unattended` the same mistake reads `error_type: ValueError` from
  `content_runtime.py` (`Production identity mismatch`: the skipped file left the token empty). Nothing starts
  either way; the named refusal is what `main.py bot` or `daemon` run directly and `scripts/service_runtime.py`
  show (sixth fixes review, C2; the launcher's own message is backlog). `RELIC_TESTS_BESIDE_A_RUNNING_BOT` is for a development checkout whose own bot is running: naming
  the production tree it would turn the suite's `REAL STATE CHANGED` failure into a report. The listing shows
  both.
- **The record check (the rest of the second block).** Step 11b keeps everything the update prints by running
  it in a child process whose two output streams are joined (`cmd /c "... 2>&1"`) and written line by line to
  `before-suite\update.log` (`Tee-Object`). The check sends 12,000 lines of standard output and two of standard
  error through the same construction, from a stand-in script that stops on errors as the update script does.
  Expect `exit 0`, then `the record holds 12000 of 12000 lines and 2 of 2 error lines`. Anything less: tell the
  lander before the window; the junit file of step 11b is then the only whole record of the suite. **UNVERIFIED**
  on the VM and over SSH; as expected on the workstation (section 14, "Round 7"). It replaces the
  `Start-Transcript` check of round 6: a transcript takes a program's output from the console's screen buffer
  when the command ends, so after hours of output it holds only the tail (the fifth fixes review measured 26 of
  200 lines kept with a 31-line buffer).
- The two `pip install --dry-run` lines install nothing. The first fails if a wheel of the release is missing,
  has the wrong hash or does not fit this Python; the second fails if the old pins could not be installed from
  the stage alone. `--dry-run` needs pip 23.1 or later; the VM's pip version is **UNVERIFIED** (the
  `pip --version` line prints it). With an older pip, compare the count with 131 and rely on the rehearsal of section 1, which does
  the hashed install for real into its own folder.
- The execution policy must let a local script run (`RemoteSigned`, `Unrestricted` or `Bypass` in the effective
  scope). `RemoteSigned` was read on 2026-12-11 in the daily user's session. If it is `Restricted` or `AllSigned`,
  say so before the window: the scripts are not signed. The elevated window may run under another account: run
  `Get-ExecutionPolicy -List` there too before step 9 (**UNVERIFIED** for that session).

Then check whether the VM reaches PyPI. Read-only: two HTTP `HEAD` requests and one index query by pip.

```powershell
$python = "$HOME\relic-and-riddle\.venv\Scripts\python.exe"
[Net.ServicePointManager]::SecurityProtocol = [Net.SecurityProtocolType]::Tls12
$route = @(foreach ($url in 'https://pypi.org/simple/pip/', 'https://files.pythonhosted.org/') {
    try { $status = [int](Invoke-WebRequest -Uri $url -Method Head -UseBasicParsing -TimeoutSec 20).StatusCode }
    catch { $status = if ($_.Exception.Response) { [int]$_.Exception.Response.StatusCode } else { 0 } }
    if ($status) { "$url answered (HTTP $status)" } else { "$url NO ROUTE" }
})
$null = & $python -m pip index versions pip --disable-pip-version-check 2>$null
$route += "pip index versions pip: exit $LASTEXITCODE"       # 0 when pip itself reaches PyPI
$route
Set-Content -LiteralPath $HOME\relic-stage\pypi-route.txt -Value $route -Encoding ASCII
```

- A route exists when the first two lines say `answered` (any HTTP status) and the third says `exit 0`.
  Otherwise there is none. The answer is kept in `$HOME\relic-stage\pypi-route.txt` for section 9.
- On 2026-12-11 the VM reached `pypi.org` and `github.com`; `files.pythonhosted.org`, where the wheels
  themselves come from, was not among the hosts reported, so run the block all the same.
- This procedure does not depend on the answer: step 11 and the rollback make pip read the stage only. The
  answer decides what a failure does if those two lines are ever left out (section 9).

**Step 5. Place the marine map files and check all the map data (SSH session). Required.**

```powershell
$app = "$HOME\relic-and-riddle"
$want = @{}
Get-Content $HOME\relic-release\.github\geodata.sha256 | Where-Object { $_.Trim() -and $_ -notmatch '^#' } | ForEach-Object { $hash, $path = $_.Trim() -split '\s+', 2; $want[$path] = $hash.ToUpper() }
foreach ($name in 'ne_10m_geography_marine_polys.geojson', 'ne_50m_antarctic_ice_shelves_polys.geojson') {
    $staged = "$HOME\relic-stage\geo\$name"
    if ((Get-FileHash -LiteralPath $staged).Hash -ne $want["tools/geo/$name"]) { throw "$name in the stage does not match .github/geodata.sha256; nothing placed" }
}
foreach ($name in 'ne_10m_geography_marine_polys.geojson', 'ne_50m_antarctic_ice_shelves_polys.geojson') {
    Copy-Item -LiteralPath "$HOME\relic-stage\geo\$name" -Destination "$app\tools\geo\$name"
}
$bad = 0
foreach ($path in ($want.Keys | Sort-Object)) {
    $file = Join-Path $app $path
    $state = if (-not (Test-Path -LiteralPath $file)) { 'MISSING' } elseif ((Get-FileHash -LiteralPath $file).Hash -eq $want[$path]) { 'ok' } else { 'DIFFERENT' }
    if ($state -ne 'ok') { $bad++ }
    "{0,-10} {1}" -f $state, $path
}
"map files not as listed: $bad"                                 # expect 0
```

- Without the two marine files a map test fails and the install is rolled back after the suite
  (`tests/test_freeze_c7_maps.py:786-793`: it is skipped only when the outlines, the relief or the subunits are
  missing, `:274`, and it needs the sea's name, which comes from the marine file). Reproduced on the workstation
  in the VM's configuration: 1 failed, 495 passed without them; it passes with them.
- The block refuses to place a file whose hash is not the one in the release's `.github/geodata.sha256`, then
  lists all five map files of that list. Expect five `ok` lines and `map files not as listed: 0`.
- The code at `<previous-commit>` does not read the marine files (`git grep MARINE_FILE b85bf5e` finds
  nothing), so placing them early changes nothing for the running pipeline.
- `SR_HR.tif` and the two outline files were seen on the VM on 2026-12-11, and no marine file; so expect the
  first loop to place two files and no `MISSING` line. Should `MISSING tools/geo/relief/SR_HR.tif` appear all the
  same: the old code reads only that file (`b85bf5e:src/geo.py:27`); stage it from the workstation's
  `tools\geo\relief` (233 MB, hash in the list) and copy it in, or the map tests skip and the first maps render
  flat.
- `DIFFERENT` for an outline file or the relief: stop and tell the lander. The suite has not been run on other
  files. That the VM's three files have the listed hashes is **UNVERIFIED** (they were seen, not hashed).
- Changes: two files added under `tools\geo` (gitignored). Time: seconds.

**Step 6. FriBiDi for Pillow's text layout (SSH session to check, elevated window to place). Required: without
the file in `ContentRuntime\bin` the window is not opened.**

```powershell
Test-Path -LiteralPath 'C:\ProgramData\HNSHL\ContentRuntime\bin\libfribidi-0.dll'      # the condition: True
$env:PATH = 'C:\ProgramData\HNSHL\ContentRuntime\bin;' + $env:PATH
& $HOME\relic-and-riddle\.venv\Scripts\python.exe -c "from PIL import features; print('raqm', features.check('raqm'), 'fribidi', features.version('fribidi'))"
```

- **The condition is the first line: `True`.** The second check must then print `raqm True fribidi 1.0.18` (or
  another 1.0 version). The second check alone is not enough: it prepends `ContentRuntime\bin` to the operator's
  own `PATH`, so it prints `raqm True` also when Pillow found the library in some other folder of that `PATH`,
  where the pipeline's worker will not find it. If the daily user cannot read that folder, `Test-Path` prints
  `False` for a file that is there: run the line in the elevated window (**UNVERIFIED** which it is).
- Why it is required. This release lays out all text with Pillow's raqm engine, which loads `fribidi.dll`,
  `fribidi-0.dll` or `libfribidi-0.dll` at run time through the normal search for libraries, `PATH` included.
  **Without the library the release does not start at all** (reproduced by the reviewer on the workstation with
  the library's folder taken off the `PATH`):
  - `import src.video_composer`, which `main.py:57` does when it is loaded, fails with
    `KeyError: 'setting text direction, language or font features is not supported without libraqm'`
    (`src/video_composer.py:587`, `:581`, `src/font_engine.py:101`). So the pipeline's worker does not start,
    `main.py health` fails, and the warning written for this case (`main.warn_missing_raqm`,
    `main.py:279-291`) is never reached. There is no fallback to a basic layout in this release. It fails closed
    for content: no text is ever drawn with the wrong layout.
  - Most of the suite fails when its tests are collected (every test that imports `main`;
    `tests/test_raqm_layout_2026_11_05.py:5` among them), so the install is rolled back after the suite. CI's
    Windows job cannot show this (its image lacks the library and one test is deselected for it).
- `<previous-commit>` did not need it (nothing in its code, tests or documents names FriBiDi or raqm), so that
  production runs today says nothing about whether the VM has the library.
- To place it, in an elevated window:

  ```powershell
  $dll = '<operator-home>\relic-stage\fribidi\libfribidi-0.dll'
  if ((Get-FileHash -LiteralPath $dll).Hash -ne '4C775E98B38991C93AFFAF71F088306B37FD2C0D94FF8A90C4906DB4669746C9') { throw 'not the expected FriBiDi library; nothing placed' }
  Copy-Item -LiteralPath $dll -Destination 'C:\ProgramData\HNSHL\ContentRuntime\bin'
  ```

  Then run both checks above again. `ContentRuntime\bin` is first on the `PATH` of the pipeline's worker
  (`runtime/Start-ContentVmWorkload.ps1:37`), of the suite inside the window (`Update-ContentReleaseTree.ps1:90`),
  of the probe's task (`Promote-ContentRelease.ps1:145`) and of the rehearsal, so one copy there serves all four.
- **It must be that folder.** The worker's `PATH` gets `ContentRuntime\bin` and nothing of the operator's. With
  the library in another folder on the operator's `PATH` the suite would pass, `ready` would be written, the
  promotion would restart the pipeline, and the worker could not be loaded. Nothing in the promotion catches
  that: the probe has no layout check (`scripts/runtime_probe.py`) and "new worker recorded" is written by the
  launcher, not by the application. The health check of section 7 is what would show it.
- That folder belongs to the runtime the lab provisions. Whether the operator adds the file there himself or
  through the lab's own automation is his to decide; **UNVERIFIED** here. FriBiDi is LGPL-2.1-or-later: placing
  it on the operator's own VM is use, not distribution; keeping the package's licence file beside it is good
  practice.
- The old code does not ask for raqm by name, but Pillow uses it by default when the library is found. So a
  process of the old code started after this step (a restart, a rollback) lays its text out slightly differently
  from October's, and the old suite in a rollback also runs with raqm: the list of seven expected failures in
  section 8 was measured on the workstation, which has the library, and never on the VM. The process running
  now is not affected, and nothing renders while the scheduler is paused.
- The VM has no FriBiDi library today (the rehearsal of 2026-12-11/12, section 14: Pillow found none there, and
  the rehearsal ran with a copy in its own folder). Whether `ContentRuntime\bin` holds one is still what the
  check above answers; expect `False` until it is placed.

**Step 7. List production's own files (SSH session, read-only).**

Production's tree holds files the old code changed in place. Two things go wrong if they stay there:

- `Update-ContentReleaseTree.ps1:58-64` stops, and rolls back, when production changed a tracked file that the
  release also changes and the two differ. `git checkout` also refuses when the release adds a file that already
  exists untracked.
- The suite inside the window reads the records in the tree, and fails on production's (finding F1):
  `tests/test_qf53b_real_pools.py:180-193` replays a refill on every `assets/*/credits.json` and fails on a pool
  production changed, even one the release does not touch. Seven more test files read every
  `data/fact_sheets/*.json`, one against an exact expected result (`tests/test_b1209_l2_subject_first.py:142-152`).

So **every** modified tracked file, and every untracked pool record or fact sheet, moves to `data\host` in step 10
and the committed copy comes back, not only the files that collide. List them now:

```powershell
Set-Location $HOME\relic-and-riddle
$stage = "$HOME\relic-stage"
$target = 'refs/remotes/stage/release'
# The kinds of tracked file this release reads from data\host (the table below). Anything else is "other".
$kinds = '^(assets/[^/]+/(credits|storyboard)\.json|data/fact_sheets/[^/]+\.json|data/music/library\.json|data/geo_cache\.json|data/topics/(topic_bank|image_queries)\.json)$'
$modified = @(git -c core.quotepath=false status --porcelain --untracked-files=no | ForEach-Object { $_.Substring(3) })
$keep = @($modified | Where-Object { $_ -match $kinds })
$other = @($modified | Where-Object { $_ -notmatch $kinds })
$records = @(Get-ChildItem assets -Directory | ForEach-Object { "assets/$($_.Name)/credits.json"; "assets/$($_.Name)/storyboard.json" })
$records += @(Get-ChildItem data\fact_sheets -Filter *.json | ForEach-Object { "data/fact_sheets/$($_.Name)" })
$untracked = @($records | Where-Object { (Test-Path -LiteralPath $_) -and -not (git ls-files -- $_) })
$added = git -c core.quotepath=false diff --name-only --diff-filter=A HEAD $target
$inTheWay = @($added | Where-Object { (Test-Path -LiteralPath $_) -and ($untracked -notcontains $_) })
"modified: $($modified.Count) (to data\host: $($keep.Count); other kinds: $($other.Count)); untracked records to data\host: $($untracked.Count); other untracked files in the way: $($inTheWay.Count)"
Set-Content -LiteralPath $stage\keep.txt -Value $keep                 # each list is written even when empty
Set-Content -LiteralPath $stage\untracked.txt -Value $untracked
Set-Content -LiteralPath $stage\other.txt -Value $other
Set-Content -LiteralPath $stage\in-the-way.txt -Value $inTheWay
```

- Expect `modified: 37`. Read the four lists in `$HOME\relic-stage`.
- `keep.txt` and `untracked.txt`: production's own state (photo reviews, approvals, rebuilt fact sheets). Step 10
  keeps every one of them; nothing is discarded.
- If `keep.txt` lists `data/music/library.json`, tell the lander before the window: the release changes that
  file, and production's whole copy in `data\host` hides the release's version of it (`src/music.py:84-87`;
  the run-start warning of step 10 names it).
- `other.txt` and `in-the-way.txt` should be empty. A file there is of a kind this release does **not** read
  from `data\host` (see the table), or an untracked file the release adds that is not a pool record or fact
  sheet. Tell the lander which files before the window. Step 10 sets them aside in `$HOME\relic-stage\kept`,
  where nothing reads them, and puts the committed copy in the tree.
- Changes: four text files in the stage. Verify: the counts printed.

Then list every file git reports that none of the four lists holds (read-only). Step 10 needs
`git status --porcelain --untracked-files=all` to print nothing once the listed files are moved; a file found
only then would be found with production down:

```powershell
Set-Location $HOME\relic-and-riddle
$stage = "$HOME\relic-stage"
$listed = @(Get-Content $stage\keep.txt) + @(Get-Content $stage\untracked.txt) + @(Get-Content $stage\other.txt) + @(Get-Content $stage\in-the-way.txt)
$unlisted = @(git -c core.quotepath=false status --porcelain --untracked-files=all | ForEach-Object { $_.Substring(3).Trim('"') } | Where-Object { $listed -notcontains $_ })
$unlisted
"files git reports that no list holds: $($unlisted.Count)"            # expect 0
```

- Expect `0`. A file printed here is production's own, untracked and not ignored, and of a kind the first block
  does not look for (an `archive\reset-*` folder that is not ignored, a file under `data\scripts` or
  `data\script_library`, a `*.jpeg` or `*.webp` beside the photos). Settle it with the lander now: add its name
  to `other.txt`, so that step 10 sets it aside in `$HOME\relic-stage\kept`, or decide otherwise. An untracked
  file by itself does not fail the suite (only a change during the run does), but it is also what makes
  `git checkout` refuse when the release adds the same path.

What this release reads from `data\host`, checked in the code (`src/host_state.py` and every caller):

| Kind of file | Read from `data\host`? | How (code) |
|---|---|---|
| `assets/<topic>/credits.json` (photo pool record) | Yes, first | Every reader goes through `credits.pool_record` (`src/credits.py:1683-1694`) or `host_state.exists/current`: `load_credits` (`:1562-1568`), `pool_images` (`:1720-1730`), the privacy, video-check, scene-plan, label and card readers. The attribution fields of a photo come from the committed record when it lists the same photo by `source_url`, so a credit correction in the release still arrives |
| `assets/<topic>/storyboard.json` | Yes, first | `storyboard.load_storyboard` (`src/storyboard.py:41-52`), `src/scene_planner.py:548-551`. The whole copy is used; the committed one is not read while a copy exists |
| `data/fact_sheets/<topic>.json` | **Not simply first** | `fact_sheet.chosen` (`src/fact_sheet.py:472-489`) takes the usable one of the two: built under today's evidence rules (`RULES_VERSION`, 2 at both commits) and at most 60 days old; the newer when both are usable. So a sheet production rebuilt is used when it is the newer usable one, and the release's research wins when production's is stale. A sheet that is unusable in both places is researched again at the topic's next run, exactly as it would be if left in the tree. Nothing is lost either way: the copy stays in `data\host` |
| `data/music/library.json` | Yes, first | `src/music.py:84-87`; a whole copy |
| `data/geo_cache.json` | Yes, merged | `src/geo.py:419-423`: the copy's lookups with the committed cache's entries over them |
| `data/topics/topic_bank.json`, `image_queries.json` | Yes, merged | `src/topic_store.py:54-81`: the committed bank and searches, then the topics and searches only the copy has. An edit production made to a topic the release also ships is **not** read: the release's version of that topic is used |
| Anything else (code, configuration, other data files) | **No** | Nothing reads `data\host` for it. It is listed in `other.txt` and set aside, not kept in use |

Also checked: the tests never read `data\host` (`tests/conftest.py:403` points every test at its own folder), so
production's copies there cannot fail the suite; `data\host` is gitignored (`.gitignore:13`); backups take the
whole `data` folder (`src/backup_snapshot.py:20`). Development tools that read the committed files directly
(`scripts/export_script_library.py`, `scripts/seed_anniversaries.py`, `scripts/migrate_legacy_pd_records.py`) are
not part of a production run.

**Step 8. The day of the window: production idle, a backup, the tasks, and the suite's pre-checks (operator).**

- In the production bot: the scheduler is paused, no review is open or approved and waiting, and nothing is
  booked. The promotion script itself refuses only while a run is `producing`
  (`Promote-ContentRelease.ps1:78,92`); it does not look at approved runs or bookings, so this check is the
  operator's. The read-only list of section 8, item 1, shows the same from the database.
- Both domain controllers are up and will stay up for the whole window (section 0). Without that, stop here.
- **Run both blocks of step 7 again today** (SSH session, read-only; they rewrite the four lists in the stage).
  The lists were made days ago and step 10 uses them with production down: a run started by hand since then, or
  a photo review, may have changed another file. Expect the same counts as on the day they were first made and
  `files git reports that no list holds: 0`; a new name in `other.txt`, `in-the-way.txt` or the unlisted files
  is settled with the lander now, before step 9.
- A verified backup snapshot exists from after the last change (`docs/deployment.md`, "Recovery and rollback";
  `docs/backup.md`). The backup runs under `LAB\rr-backup$`; how the operator triggers and verifies one today is
  **UNVERIFIED** here. The backup task must not be running when the window opens. It stays scheduled during
  the window and may run then: it opens the database read-only and writes nothing the suite compares, so it
  does no harm (checked by the fourth fixes review on made-up trees); do not stop it and do not worry about it.
- **Legacy tasks: decide before the window** (section 11). In an elevated window, read-only:
  `Get-ScheduledTask -TaskName 'RelicAndRiddle-Production', 'RelicAndRiddle-ProductionBackup', 'RelicAndRiddle-ReleaseDeployer-Unattended' -ErrorAction SilentlyContinue | Select-Object TaskName, State`
- **The automatic deployer stays disabled** (section 10). If the line above lists
  `RelicAndRiddle-ReleaseDeployer-Unattended` in any state but `Disabled`, in the same elevated window:
  `Disable-ScheduledTask -TaskName 'RelicAndRiddle-ReleaseDeployer-Unattended'`
- **Three things the suite depends on, read-only (SSH session, after steps 3 and 4; they can be read days
  before, and again today):**

  ```powershell
  Set-Location $HOME\relic-and-riddle
  $stage = "$HOME\relic-stage"
  foreach ($photo in 'assets\kailasa_temple_monolith\03_commons.jpg', 'assets\richat_structure_sahara_eye\05_commons.jpg') {
      if (Test-Path -LiteralPath $photo) { "{0}  {1}" -f (Get-FileHash -LiteralPath $photo).Hash, $photo } else { "absent  $photo" }
  }
  "script library files the release checks out without LF endings: $(@(git -C $HOME\relic-release ls-files --eol data/script_library | Where-Object { $_ -notmatch '\sw/lf\s' }).Count)"
  "ruff in production's environment: $(@(Select-String -LiteralPath $stage\freeze-before.txt -Pattern '^ruff==' | ForEach-Object { $_.Line }).Count)"
  ```

  - The two photos. Two tests run only where these files exist, and then assert exact measurements on them
    with no check of which file it is: the face boxes of `tests/test_privacy.py:62-76` and the contrast figures of
    `tests/test_freeze_cards_2026_11_04.py:1379-1391`. Both were skipped in the rehearsals (a rehearsal tree has
    no photos) and run in the window. Expect, for each, `absent` or development's hash:
    `EFF7B53529C7FA8784EFEF048C0F625F2E3839FC82C096237AA6339DFF2DD369` for the Kailasa photo and
    `4BE11F17D8F9003A98501B7DD2F2A21A958A6E30841F390F33E852FCD7633C52` for the Richat photo (the development
    checkout's files on 2026-12-12; production's read-only sample of 8 November held the same two). Another hash:
    tell the lander before the window; the test was never run on that file. With both present and equal, expect
    two fewer skipped tests in the window than in a rehearsal (section 14).
  - The script library: expect `0`. `tests/test_script_library.py:174` compares the shipped fact sheets byte for
    byte and fails on a CRLF checkout. The release's `.gitattributes` asks for LF everywhere; the line checks the
    second worktree, which production's own git configuration checked out.
  - ruff: expect `0`. `<previous-commit>`'s `requirements.txt` has no ruff, so production's environment should
    hold none, and the six tests that run ruff skip (section 14). With some ruff installed they run, against
    that version and not the 0.17.5 the baseline was made with: uninstalling it is then the operator's to decide
    with the lander before the window.

## 5. The `.env` changes (operator only, before the window)

Edit production's `.env` on the VM before step 9. The running process read `.env` when it started, so the edits
take effect at the restart in step 12. The code at `<previous-commit>` does not read `FACT_RECORD_KEY` or
`TELEGRAM_CLEAN_CHAT`, so adding them early changes nothing there. Note the lines you change (on the VM, kept
private) so a rollback can restore them. Finish the edits before step 9: during the suite of step 11 the file
must not be saved again, not even unchanged (step 11c).

| Setting | Change | Why |
|---|---|---|
| `FACT_RECORD_KEY` | Add: a random secret of at least 32 bytes, for example the output of `.\.venv\Scripts\python.exe -c "import secrets; print(secrets.token_urlsafe(48))"` | Production refuses to write a script without it and nothing publishes (`src/fact_evidence.py:161-166`, `src/config.py:1090-1098`, `src/record_signing.py:63`). Keep it: changing it later makes every signed record untrusted until re-checked |
| `TELEGRAM_CLEAN_CHAT` | Add `TELEGRAM_CLEAN_CHAT=true` | The default is `false` (`src/config.py:470`): without it production gets the legacy chat, which the device tests did not cover and whose Approve acts at once with no Undo window |
| `AZURE_SPEECH_KEY` / `AZURE_SPEECH_REGION` | Fix the key and region, or remove both lines | Azure answers HTTP 401 today. In this release a rejected Azure key is only a note while ElevenLabs can voice the run, but it blocks the run when ElevenLabs cannot (`src/ops.py:347-354`). On the old code it stopped the daily runs of 5 to 7 December |
| `ELEVENLABS_VOICE_ID` | Set to `Lw3t0NVPjUgkx9YLkoH0` | The narrator of `data/voice/voices.json`. Any other value fails every real run's pre-flight (`src/ops.py:241-242,247-252`, `src/narrator_manifest.py:50-67`). Set it explicitly rather than removing it: unset, this release uses the narrator, but the old code falls back to a different voice (`pNInz6obpgDQGcFmaJgB`), which matters after a rollback |
| `YOUTUBE_SHORTS` | Leave as the operator wants it; it is set today | The default changed from `false` to `true` (`src/config.py:204`); a set value wins either way. Production posted Shorts in October, so it is probably `true` |
| `BEAT_IMAGES_ALLOW_SHARE_ALIKE` | **Rename the line to `IMAGES_ALLOW_SHARE_ALIKE`, value unchanged** (the line is there under its old name; read on 2026-12-12, names only) | The old name is still honoured while the new one is absent (`src/config.py:788`), so nothing changes by itself. The trap is the settings sync at the first start (last paragraph of this section). If the line says true: the bot lists `IMAGES_ALLOW_SHARE_ALIKE` under "Yours to decide" and suggests `scripts/env_reconcile.py --apply --include-changes`, which would write `IMAGES_ALLOW_SHARE_ALIKE=false`; the new name wins, so share-alike photos would be switched off without anyone having decided it. If it says false and the account can write `.env`: the sync adds the new name and the old line stops counting. Renamed, neither happens. The old code reads the new name too (`b85bf5e:src/config.py:333`, the same two-name read; `src/env_sync.py:49` at both commits), so the rename holds after a rollback |
| `FREE_LIGHT_MODEL` | Leave as it is (present and empty; read on 2026-12-12) | Empty is the code's default (`src/config.py:257`) |
| `FB_TEXT_POSTS`, `FB_PHOTO_CARDS`, `TIKTOK_POSTS` | Leave absent | They default to off (`src/config.py:560,567`, `tiktok_settings`); the new posting kinds stay off for the first release |
| `FONT_SIZE` | The operator's choice for production. **Not needed for the suite any more** (below) | If the file holds a `FONT_SIZE=` line whose value is not 80, Reel captions draw at that size instead of the approved 80 (`src/config.py:826`, the warning at `main.py:451-453`; go-live list in `docs/HANDOVER-design.md`). 72 was the default until 2026-11-03, and the application writes its defaults into `.env` (last paragraphs), so such a line may be there without anyone having typed it. Removing it gives the approved size; after a rollback the old code then uses its own default (section 8, item 7) |

Two things to look at while the file is open: a `REEL_POST_TIMES` slot at 22:00 or later stops the application
at import, even with TikTok off; a `TELEGRAM_TOPIC_*` value that is not a number does the same (both from the
release review, minor).

Verify: after step 12, the health check in section 7 passes. Whether the value of `ELEVENLABS_VOICE_ID` already
matches is **UNVERIFIED** (only the operator can read it).

### The test suite no longer reads this file (round 6)

Up to round 5 this section asked for more: a names-only listing of every line the suite could see (step A), a
decision on each (step B: remove it, or hide it in step 11 with a session variable), and the removal of
`FONT_SIZE`, `RR_CAPTION_REEL_MEASURE` and `RELIC_ENVIRONMENT` lines for the suite's sake. **Those steps are
removed: they are not needed any more.** The suite of step 11 still runs in the production tree, beside
production's `.env`, but a test run no longer reads that file: `tests/conftest.py` names it as not to be read
before the application is first imported, nothing of it enters the process environment, and no test or child
process of a test gets a value from it (appendix A, step 11, has the mechanism; section 14, round 6, the proof
and the second rehearsal that showed the need). So no line of production's `.env` has to be removed, renamed or
hidden for the suite to pass, whatever it says.

What is left for the operator in this file is the table above, and that is for the release, not for the tests.

What still reaches the suite from outside the release is a variable set in the SSH session itself, a setting's
own name included (`FONT_SIZE` set in the session is read like any environment value). Step 4 lists the
`RELIC_`, `PIP_`, `PYTHON` and `PYTEST_` names and every setting name of the release's template; step 11a runs
the same listing in the window's session and stops on a name; expect none. The run itself prints, beside its
summary, the names of any setting it found in the real environment (`settings: the code's defaults; .env was
not read (present); set in the real environment: none`); step 11b says what to do if that line names one.

The application also writes this file, once: at each start the daemon adds settings that are missing, each with
the value the code already uses, after making a backup copy (`src/env_sync.py:225-250`; the old code has the same
module). It adds only non-secret names and changes no existing line. If the pipeline account cannot write the
file it says so and changes nothing. Two effects to know: today's defaults (for example `FB_TEXT_POSTS=false`,
and `FONT_SIZE=80` where the file has no such line) become lines in production's `.env`; and a default written
this way by older code stays as a line when the code's default changes later, which is how an old `FONT_SIZE`
line can be there (the table above). The first effect matters for a rollback: section 8, item 7.

What to expect on production, read on 2026-12-12 (names and the file's date only): `.env` has 92 names and was
last written on 2026-10-29. `GENERATIVE_GAP_FILLING=true` entered the template on 2026-10-31 (`ac900809`, before
`<previous-commit>`) and is not in production's file, so the old code's sync did not write at its starts since
then. The likely reason is that the pipeline account cannot write `.env`: then the release's first start changes
nothing either and sends "Not in .env, already in effect", with the optional `scripts/env_reconcile.py --apply`.
**This is an inference from the file's date, not something seen on the VM.** `GENERATIVE_GAP_FILLING` and
`FACE_PRIVACY_ENABLED` being absent needs no change: both default to true at both commits.

## 6. The window

Two sessions on the VM: an **elevated** window for the promotion script and the operator's ordinary **SSH
session** for the update. The pipeline is down from step 9 until step 12, for the hours of the suite (section 3).

This section is the procedure: what to type, what to expect, when to stop. Why each step is as it is, and what
was found on the way, is in appendix A under the same step numbers.

**"Tell the lander" inside the window** never means wait: the window goes on unless the same sentence says
stop. Note what was seen (a file name, a line of output) and pass it on at the next chance; the copies this
procedure keeps in `$HOME\relic-stage` are what he will ask for.

**Step 9. Elevated window: stop the pipeline and wait.**

```powershell
& '<operator-home>\relic-release\deployment\windows\Promote-ContentRelease.ps1' -HandoffFlag '<operator-home>\relic-promote.flag' -WaitMinutes 720
```

- Add `-KeepLegacyTasks` to the line if that is the decision of section 11.
- Do not try the line with `-WhatIf` first (appendix A).
- **Expect** `Pipeline stopped.` and `Waiting up to 720 min ...`. Leave the window open.
- **Stop if** it does not print `Pipeline stopped.`: nothing has changed yet; read its message.
- From here until step 12 has finished, the domain controllers must stay up (section 0).

**Step 10. SSH session: move production's own files to `data\host`.**

If `other.txt` or `in-the-way.txt` of step 7 is not empty, first set those files aside (the application will not
read them from there):

```powershell
Set-Location $HOME\relic-and-riddle
$stage = "$HOME\relic-stage"
foreach ($file in @(Get-Content $stage\other.txt) + @(Get-Content $stage\in-the-way.txt)) {
    if (-not $file) { continue }
    $aside = Join-Path "$stage\kept" $file
    New-Item -ItemType Directory -Force (Split-Path $aside) | Out-Null
    Copy-Item -LiteralPath $file -Destination $aside -Force
    if (git ls-files -- $file) { git checkout -- $file } else { Remove-Item -LiteralPath $file }
}
Set-Content -LiteralPath $stage\other.txt -Value @()
Set-Content -LiteralPath $stage\in-the-way.txt -Value @()
```

Then:

```powershell
Set-Location $HOME\relic-and-riddle
$stage = "$HOME\relic-stage"
if ((Get-Content $stage\other.txt) -or (Get-Content $stage\in-the-way.txt)) { throw 'other.txt or in-the-way.txt is not empty: set those files aside first (the block above).' }
function Write-ShippedNote([string]$File, [string]$Copy) {
    # What the application writes beside its own copies: the SHA-256 of the committed file with CRLF read as LF.
    $sha = 'null'
    if (Test-Path -LiteralPath $File) {
        $latin = [Text.Encoding]::GetEncoding(28591)
        $bytes = $latin.GetBytes($latin.GetString([IO.File]::ReadAllBytes((Resolve-Path -LiteralPath $File).Path)).Replace("`r`n", "`n"))
        $sha = '"' + ([BitConverter]::ToString([Security.Cryptography.SHA256]::Create().ComputeHash($bytes)) -replace '-', '').ToLower() + '"'
    }
    Set-Content -LiteralPath "$Copy.shipped.json" -Value "{`"sha256`": $sha}" -Encoding ASCII
}
foreach ($list in 'keep.txt', 'untracked.txt') {
    foreach ($file in Get-Content $stage\$list) {
        $copy = Join-Path 'data\host' $file
        $original = Join-Path "$stage\kept-original" $file
        if (Test-Path -LiteralPath $copy) { Write-Warning "data\host already holds $file; nothing done for it, look at it"; continue }
        New-Item -ItemType Directory -Force (Split-Path $copy), (Split-Path $original) | Out-Null
        Copy-Item -LiteralPath $file -Destination $original -Force       # production's file as it is now, outside the tree
        if ($list -eq 'keep.txt') {
            Copy-Item -LiteralPath $file -Destination $copy
            git checkout -- $file
            if ($LASTEXITCODE) { throw "git could not restore $file" }
        } else {
            Move-Item -LiteralPath $file -Destination $copy
        }
        if ($file -match '^(assets/|data/music/)') { Write-ShippedNote $file $copy }
    }
}
"tracked files still modified: $(@(git status --porcelain --untracked-files=no).Count)"    # expect 0
"files git still reports: $(@(git status --porcelain --untracked-files=all).Count)"          # expect the files of data\host and no other
"of them outside data\host: $(@(git status --porcelain --untracked-files=all | Where-Object { $_ -notmatch '^\?\? "?data/host/' }).Count)"    # expect 0
```

- Nothing of production's is deleted: an untouched copy of each file goes to
  `$HOME\relic-stage\kept-original`, production's copy to `data\host`, and the tracked file back to the
  committed copy.
- **Expect** `tracked files still modified: 0` and `of them outside data\host: 0`. `files git still reports`
  is the number of files this step put under `data\host` (85 in the first window): the tree is still at the old
  commit, whose ignore rules do not know that folder; the release's do. The first window showed this; these
  notes said `0` there, wrongly.
- A warning `data\host already holds ...`: a copy was there before this step and nothing was done for that
  file. Look at it before going on.
- **If the last line is not 0:** `git status --porcelain --untracked-files=all` lists the files (leave out those
  under `data/host/`). They are
  production's own and of a kind step 7 did not list (step 7's second block was there to find them before the
  window). Set each aside in `$HOME\relic-stage\kept` as the first block of this step does (put the names in
  `other.txt` and run that block again), until the line prints `0`. Go on; tell the lander which files they were.
- **Stop if** `tracked files still modified` is not `0` after that: do not start step 11. The way out is
  section 8, item 4 (files back), then item 5 with `<previous-commit>`.

**Step 11. SSH session: update the tree.** Three blocks, then hours of waiting.

*11a. The session's variables, then copy the database and note the time.* After step 10, before anything else:

```powershell
Set-Location $HOME\relic-and-riddle
$names = @(Select-String -LiteralPath $HOME\relic-release\.env.example -Pattern '^#?\s*([A-Z][A-Z0-9_]*)=' -CaseSensitive | ForEach-Object { $_.Matches[0].Groups[1].Value } | Sort-Object -Unique)
$set = @(Get-ChildItem Env: | Where-Object { $_.Name -match '^(RELIC_|PIP_|PYTHON|PYTEST_)' -or $names -contains $_.Name } | ForEach-Object { $_.Name })
if ($names.Count -lt 200 -or $set) { throw "template names read: $($names.Count); set in this session: $($set -join ', '). Clear each (Remove-Item Env:<name>), then run this block again" }
$keep = "$HOME\relic-stage\before-suite"
if (Test-Path -LiteralPath $keep) { throw "$keep exists already (an earlier attempt): move it away first" }
New-Item -ItemType Directory -Path $keep | Out-Null
$files = @(Get-ChildItem -LiteralPath data -File -Force | Where-Object { $_.Name -like 'pipeline.db*' })
$files | Copy-Item -Destination $keep
$state = @($files | Sort-Object Name | ForEach-Object { "{0}  {1,12}  {2}" -f (Get-FileHash -LiteralPath $_.FullName).Hash, $_.Length, $_.Name })
Set-Content -LiteralPath $keep\database-before.txt -Value $state -Encoding ASCII
$state
Set-Content -LiteralPath $keep\suite-started.txt -Value (Get-Date).ToUniversalTime().ToString('yyyy-MM-ddTHH:mm:ss') -Encoding ASCII
"copied $($files.Count) file(s) to $keep; suite starts (UTC) $(Get-Content $keep\suite-started.txt)"
```

- **Expect** one line per file with its SHA-256 and size, then `copied 1 file(s)` (up to 3 with a `-wal` and
  `-shm`).
- **If it throws `set in this session: ...`:** nothing was copied or changed. It is step 4's listing, run in the
  session that will run the suite: a variable of one of those names would reach the tests, and the settings
  line that shows it comes only at the suite's end, hours later. Clear each name it printed
  (`Remove-Item Env:<name>`) and run the block again. This costs a minute; the pipeline is already stopped, so
  do not stop here for it. (`template names read:` under 200 means the release's `.env.example` was not found
  in `$HOME\relic-release`: step 3.)
- **Stop if** it throws for another reason, or copied 0 files.
- The copy is the state to compare with and the evidence if anything goes wrong. It is **not** to be copied
  back over a database the restarted pipeline has since written (section 8, item 6). It holds production's
  data: it stays in `$HOME\relic-stage` on the VM.

*11b. Run the update.* Paste the eight lines together, so each runs the moment the one before it returns:

```powershell
$keep = "$HOME\relic-stage\before-suite"
$env:PIP_NO_INDEX = '1'                                # every pip call of this session reads the stage only,
$env:PIP_FIND_LINKS = "$HOME\relic-stage\wheels"       # the script's own failure path included (section 9)
$env:PYTEST_ADDOPTS = "--junitxml=$($keep -replace '\\', '/')/suite-junit.xml --durations=50"    # pytest's own record, outside the tree
cmd /c "powershell -NoProfile -File $HOME\relic-release\deployment\windows\Update-ContentReleaseTree.ps1 -Commit <release-commit> 2>&1" | Tee-Object -FilePath $keep\update.log
Set-Content -LiteralPath $keep\suite-ended.txt -Value (Get-Date).ToUniversalTime().ToString('yyyy-MM-ddTHH:mm:ss') -Encoding ASCII
"update: exit $LASTEXITCODE" | Tee-Object -FilePath $keep\update.log -Append
Remove-Item Env:PYTEST_ADDOPTS
```

- The script: refuses unless the flag says `stopped`; checks out `<release-commit>`; installs
  `requirements.lock` from the stage with every hash checked; copies the model; runs the whole suite
  (`pytest -q -p no:cacheprovider -n 4`); writes `ready <release-commit>`. On any failure it returns the tree
  to `<previous-commit>`, reinstalls that commit's packages from the stage, writes `ready <previous-commit>`
  and exits 1.
- **The record, both parts outside the production tree** (in `$HOME\relic-stage\before-suite`, so the suite's
  checks of the tree see neither):
  - `update.log`: every line the update and the suite print, standard output and standard error together,
    written as it is shown. This is where a `REAL STATE CHANGED` block and the settings line are.
  - `suite-junit.xml`: written by pytest itself when the suite ends: every test with its result and its time,
    and the whole text of each failure. It does not depend on the console or on the session's output at all.
    It does not hold the `REAL STATE CHANGED` block (pytest prints that outside any test).
  - `--durations=50` adds the 50 slowest tests to the output, before the summary.
- **Type the fifth line exactly as written** (with the 40 characters in place of `<release-commit>`). The update runs in a child PowerShell whose two output streams
  are joined by `cmd` before this session sees them. Do **not** shorten it to
  `& ...\Update-ContentReleaseTree.ps1 ... 2>&1 | Tee-Object ...` or `*>&1`: the script stops on errors, and
  with its error stream redirected inside the same PowerShell the first line any program writes to standard
  error (a pip notice, a Python warning) ends the update and rolls the install back. It is worse than a
  rollback: the rollback's own programs write to standard error too, and the script can then die inside its
  rollback before any `ready` line is written (the sixth fixes review's stand-in: no `ready`, no exit code),
  which would leave the tree part-way back and the flag at `stopped`. Reproduced with a stand-in
  under Windows PowerShell 5.1 (section 14, "Round 7"). Calling the script with `&` and nothing after it is
  safe and is the fallback if the line cannot be used; the record is then the junit file and the console's
  scrollback.
- Beside its summary at the end, the suite prints where its settings came from: expect
  `settings: the code's defaults; .env was not read (present); set in the real environment: none`.
- **If that line names a setting** (it can be read only now, at the end; 11a is what keeps it from happening):
  the name is a variable that was set in this session and reached the tests in place of the code's default.
  - With `ready <release-commit>`: the install stands. The suite passed with that value, and the pipeline does
    not inherit this session's variables. Note the name, tell the lander, clear it (`Remove-Item Env:<name>`).
    No second run.
  - With `ready <previous-commit>`: section 9, "The update failed". The name is the first suspect: say so when
    sending the record, and clear the variable before the second attempt (11a checks it again).

*11c. Touch nothing until it ends (section 3 for how long).*

- No edit of `.env`. No tool that opens `data\pipeline.db` for writing. Nothing written under `data\host`.
  The suite compares all three at its end with its start, and a change made by anyone fails the run. Reading
  is harmless; the backup task may run (it only reads the database).
- Do not run the "what the suite wrote" block of section 7 while the suite runs.
- Keep the SSH session alive (`ssh -o ServerAliveInterval=60`, a workstation that does not sleep).
- **If the session drops:** section 9, "The SSH session dropped". Do not start a second update.

*When it has ended,* read the script's last line, the one just above `update: exit ...` (the whole output is
in `before-suite\update.log`):

| The script's last line | Then |
|---|---|
| `[time] ready <release-commit>`, then `update: exit 0` | Step 12 is already under way in the elevated window |
| `[time] ready <previous-commit> (rolled back; ...)`, then `update: exit 1` | The install was rolled back and the old version restarts by itself. **Section 9, "The update failed", at once** |
| Neither (an error before the checkout, a dropped session) | Section 9 |

**Step 12. Elevated window: the promotion finishes by itself.**

- It removes the stop file, starts `RelicAndRiddle-Production-Unattended` and waits up to 4 minutes for a new
  worker record. Then the legacy-task step (section 11), then the probe as `LAB\rr-pipeline$`.
- **Expect** `new worker recorded: True`, every probe line `passed=True` (or `(info)`), and
  `Promotion finished.`
- `new worker recorded: False` comes with a warning and the script goes on: read the pipeline's log. `True`
  does not yet say the application could be loaded: the health check of section 7 does. Run it next.
- The probe fails to register or start: `-SkipProbe` on a second try is acceptable; the health check of
  section 7 is then the check.

**After step 12: section 7, in its order.** The health check first, then "What the suite wrote", then the
table. The scheduler stays paused and the first topic is the operator's to pick.

## 7. After the install

**The scheduler stays paused.** Do not resume it as part of this procedure. The pause survives the install
(`scheduler_paused` is the same setting at both commits: `src/control.py:41`, `b85bf5e:src/control.py:36`).
While paused there is no scheduled run and no posting pass (`main.py:9390-9394`, `:9565-9566`).

**The operator picks the first topic.** After the first start the queue holds 15 topics, 9 of them new, and the
first in line may be one nobody reviewed. Open the queue in the production bot (`/queue all` lists every queued
topic), choose the topic, and start one run on it by hand. Read its review card against the topic before any
approval: the off-subject gate is word matching, and the first approval is also the first real booking and
upload on this code. When to resume the scheduler, and any post, are the operator's own decisions.

Run the health check before anything else (SSH session). It fails at once, at import, if the FriBiDi library of
step 6 is not where the worker looks for it:

```powershell
powershell -NoProfile -Command '$env:RELIC_ENVIRONMENT = ''production''; $env:PATH = ''C:\ProgramData\HNSHL\ContentRuntime\bin;'' + $env:PATH; Set-Location $HOME\relic-and-riddle; .\.venv\Scripts\python.exe main.py health --live; exit $LASTEXITCODE'
"health check: exit $LASTEXITCODE"
```

- Expect every required line to pass and `health check: exit 0`. It makes light real calls and generates nothing
  (`src/ops.py:296-299`). It runs as the operator's user; the probe in step 12 is the check under the pipeline
  identity.
- It runs in a child process on purpose: `RELIC_ENVIRONMENT` is set there and is gone when it ends, so a suite
  run later in this session (step 11 again, a rollback's suite) does not inherit it. What that variable does to
  the suite was not measured. The child still inherits this session's other variables: the two `PIP_` lines of
  step 11, which it does not use.
- A traceback ending in `not supported without libraqm`: the library is missing from `ContentRuntime\bin`
  (step 6), and the worker cannot be loaded either. Place the file, then start the task again.

**What the suite wrote (SSH session, read-only), after the health check and before any run.** Not while the
suite is still running: the block opens the database (read-only) and leaves a `-shm` and an empty `-wal`
beside it and beside the kept copy.

```powershell
Set-Location $HOME\relic-and-riddle
$keep = "$HOME\relic-stage\before-suite"
if (-not (Test-Path -LiteralPath $keep\suite-ended.txt)) { throw 'No end note (suite-ended.txt): the session of step 11b did not reach its sixth line. Section 9, "The SSH session dropped", says how to write it; then run this block again.' }
$from = Get-Content -LiteralPath $keep\suite-started.txt -TotalCount 1
$to = Get-Content -LiteralPath $keep\suite-ended.txt -TotalCount 1
$check = @'
import sqlite3, sys
live = sqlite3.connect(f"file:{sys.argv[1]}?mode=ro", uri=True)
kept = sqlite3.connect(f"file:{sys.argv[2]}?mode=ro", uri=True)
start, end = sys.argv[3], sys.argv[4] + "~"
total = 0
for table in ("media_usage", "llm_usage"):
    rows = live.execute(f"SELECT * FROM {table} WHERE created_at >= ? AND created_at <= ? ORDER BY id", (start, end)).fetchall()
    total += len(rows)
    for row in rows:
        print(table, *row, sep=" | ")
print("usage rows written while the suite ran:", total)
count = lambda db, table: db.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0]
tables = lambda db: {row[0] for row in db.execute("SELECT name FROM sqlite_master WHERE type = 'table'")}
for table in sorted(tables(kept) | tables(live)):
    before = count(kept, table) if table in tables(kept) else "none"
    now = count(live, table) if table in tables(live) else "none"
    if before != now:
        print(f"rows in {table}: {before} before the suite, {now} now")
'@
$file = Join-Path $env:TEMP 'rr-suite-writes.py'
Set-Content -LiteralPath $file -Value $check -Encoding ASCII
& .\.venv\Scripts\python.exe $file data\pipeline.db $keep\pipeline.db $from $to
Remove-Item -LiteralPath $file
$start = [datetime]::ParseExact($from, 'yyyy-MM-ddTHH:mm:ss', [Globalization.CultureInfo]::InvariantCulture)
$end = [datetime]::ParseExact($to, 'yyyy-MM-ddTHH:mm:ss', [Globalization.CultureInfo]::InvariantCulture).AddSeconds(1)
$root = (Get-Location).Path
$tracked = @{}
git -c core.quotepath=false ls-files -- assets output logs cache data | ForEach-Object { $tracked[$_.Replace('/', '\')] = $true }
$written = @(foreach ($folder in 'data\host', 'logs', 'output', 'assets', 'cache') {
    if (-not (Test-Path -LiteralPath $folder)) { continue }
    Get-ChildItem -LiteralPath $folder -Recurse -File -Force | Where-Object { $_.LastWriteTimeUtc -ge $start -and $_.LastWriteTimeUtc -le $end } | ForEach-Object { $_.FullName.Substring($root.Length + 1) } | Where-Object { -not $tracked.ContainsKey($_) }
})
$settings = Get-Item -LiteralPath .env -Force
if ($settings.LastWriteTimeUtc -ge $start -and $settings.LastWriteTimeUtc -le $end) { $written += '.env' }
$written | Where-Object { $_ -notlike 'cache\*' }
"files written while the suite ran that git does not track: $($written.Count), of them outside cache\: $(@($written | Where-Object { $_ -notlike 'cache\*' }).Count)"
```

- **Expect** `usage rows written while the suite ran: 0` and `... outside cache\: 0`. Since round 10 (section 14,
  "The first window") no test can write or remove anything under the tree's real `output\`, and a change there
  fails the suite. Before that the line read `2`, the two being
  `output\review\cards.jsonl` and `output\run_stone\cards.jsonl`: the third rehearsal showed that tests write
  these two records of made-up cards into the tree's own `output` folder (section 14). No run has either name,
  and nothing in the application lists a folder that holds only this file. They can stay, or be removed with
  the pipeline stopped. Any other file outside `cache\` is a stop, as before. Both parts look only at
  the time between the two notes of step 11, when the pipeline was stopped: nothing but the update ran then, so
  the worker's own writes after the restart are not counted. Files git tracks are left out: the update's own
  checkout rewrites them inside that time (27 under `assets\` for this release).
- **If it throws `No end note`:** the update ended without the session that started it (a dropped session
  whose update finished by itself). Nothing was read. Write the note as section 9, "The SSH session dropped",
  says, from the time the flag was written, and run the block again.
- The `rows in ...` lines compare the copy with the database as it is now, after the restart. After a
  successful install expect the first start's own changes and no other: new tables listed as `none before`,
  `topics: 30 before the suite, 39 now` (or production's own counts, 9 more), the ledger backfill ("First
  start" below). After a failed install the old worker has restarted and may have written rows of its own
  since; there, the line that counts is `usage rows written while the suite ran`.
- **If a usage row is printed:** it is a made-up row of a test (the pipeline was stopped; no real call was
  made then), the run's output in `before-suite\update.log` also holds `REAL STATE CHANGED`, and the install
  was rolled back. Tell the lander, with the output. It does not count against the media cap
  (`src/run_cost.py:42-43`, reported by the third fixes review) and does show in reported spend. Removing it is
  the operator's decision and a write to production's database: with the pipeline stopped again, exactly
  `DELETE FROM media_usage WHERE id IN (<the ids printed>)` and the same for `llm_usage`, nothing wider. The
  migration and the topic-bank sync that came with such an open are what the first start does in any case and
  are not undone; the old code reads a migrated database (rehearsed on 2026-12-11).
- **If a file outside `cache\` is printed:** tell the lander which. Under `data\host` it is production's own
  state and the copy of step 10 in `$HOME\relic-stage\kept-original` is the original. Files under `cache\` are
  derived and re-creatable; they are counted, not listed.
- After a failed install do section 9, "The update failed", first: its item 1 moves `data\host` away, and this
  block then skips that folder and still does everything else.

**First start.** When the worker starts on the new code it brings the database up to date by itself: the
migration (new columns and tables) and the topic-bank sync. With the tests unable to open the real database
(appendix A, step 11), this start is the first time the release's code touches it; the suite before it leaves it
byte for byte as the copy of step 11a. So the order in a successful window is: copy, suite (database unchanged),
`ready`, restart, then the migration and the sync below, with the scheduler still paused and the first topic
the operator's to pick. In a failed window the old code restarts on an unchanged database. This was rehearsed
on a copy of production's real database on 2026-12-11 (read-only pull, 45 runs, integrity ok):

- The release opened it in 0.25 seconds. Every old row in runs, approvals, publications, bookings, alerts, the
  activity log, findings, usage and the audience tables was identical afterwards. Only new columns and five new
  tables were added.
- Nothing became actionable: no pending approval, no open booking, no run to resume. The one-time stamping of
  earlier approvals (`migration:review-copy-digest`, `src/publishable.py:454`) stamped none and held none. The
  ledger backfill wrote 47 rows.
- The old code reopened the migrated copy with nothing for it to post.
- **The topic bank changes at the first start.** The release's topic-bank sync adds 9 queued topics (6 become
  15) and rewrites hook and hashtags on the 30 existing topics (`src/db.py:346-386`). In the rehearsal "next
  topic" became a topic nobody had reviewed. This is why the scheduler stays paused.
- Not rehearsed: a posting pass with the publishers stubbed, what the daemon logs and notifies at its first
  start, and the timing on the VM.

With `TELEGRAM_CLEAN_CHAT=true` the clean chat moves any waiting review on its first start; none is waiting.

Then these checks:

| Check | Command or place | Expect |
|---|---|---|
| Version | SSH: `git -C $HOME\relic-and-riddle rev-parse HEAD` | `<release-commit>` |
| Production's files kept | SSH: `git -C $HOME\relic-and-riddle status --porcelain --untracked-files=no` | No line: no tracked file is modified. Every file of `keep.txt` and `untracked.txt` exists under `data\host` |
| Bot identity | The production chat: the dashboard or `/status` | The reply comes from `@relicandriddle_bot` (8837268021), never the development bot; the masthead says 📡 LIVE posting. The launcher checks the token's bot id against `launch.json` before it starts the worker (`runtime/content_runtime.py:111,155-167,188`) and the application exits with code 2 on another environment's bot (`src/bot_identity.py`) |
| One bot pair | Elevated window: `Get-CimInstance Win32_Process -Filter "Name='python.exe'" \| Select-Object ProcessId, ParentProcessId, CommandLine` | Exactly one worker for `content_runtime.py pipeline`: the virtual environment's `python.exe` and the interpreter it starts. The exact shape on the VM is **UNVERIFIED** |
| Start-up log | The pipeline's log for the new worker | The worker stays up; no traceback; no `not supported without libraqm`; no `FACT_RECORD_KEY is not set`; no `Map data missing`; no `RELIC_IGNORE_ENV_FILE names this application's .env` and, since the managed launcher checks the token before the application can say that, no `error_type: ValueError` from `content_runtime.py` either: that is how the same mistake shows under the managed task, and it is also how a wrong or missing token shows (either way the worker did not start; if the worker's environment set the tests' variable, remove it there, step 4); at the first run, no `raqm text layout is unavailable`; the run-start warning about hidden committed files of step 10 is expected |
| Scheduler | The production bot's dashboard | Still paused |
| Deployer | Elevated window: the `Get-ScheduledTask` line of step 8 | `RelicAndRiddle-ReleaseDeployer-Unattended` absent or `Disabled` |

**Stored public-domain bases (SSH, application tree), before the first run.**

```powershell
.\.venv\Scripts\python.exe scripts\recheck_pd_bases.py assets data\host\assets
```

Read-only: it re-judges every stored `wikidata-p570` basis under the fixed rules with Wikimedia reads and prints
one line per record (`scripts/recheck_pd_bases.py:1-22`). Exit 0: every basis holds. Exit 1: some photo would be
refused or could not be checked; decide on those photos before a posting run. Both folders are given because
production's pool records are now under `data\host\assets`.

**Clean up.** `git -C $HOME\relic-and-riddle worktree remove $HOME\relic-release` once the install is accepted.
Keep `$HOME\relic-stage` (the wheels, the two scripts in `scripts`, the lists, `kept-original`) until a rollback
is no longer wanted.

## 8. Rollback

The target is `<previous-commit>` (`b85bf5ed3de5cf3b17c496b2bb998c9b028bdcad`), **not** the tag `v1.0.0-rc78`
(`2c71d8d3`): the tag is 14 commits behind what production ran and would drop them.

**How to roll back is an open operator decision.** `Update-ContentReleaseTree.ps1 -Rollback` cannot finish for
this target (item 3 says why). The reviewer set out four ways:

| Option | What it keeps | What it costs |
|---|---|---|
| A. The rollback by hand of this section | No script change; rehearsed twice (by the builder, and the file part by the reviewer) | No automatic gate; a dozen typed lines under pressure; the old suite informs only |
| B. A script change: `-Rollback` accepts a file of known failing tests and passes when the old suite fails in no other test | The gate that matters (nothing new is broken), the script's own failure path, one command | A change to the install script that needs its own tests and review before the window; the list must be measured in the VM's conditions |
| C. A script change: `-Rollback` skips the old commit's suite and runs only the import and health checks | Simple | Drops the suite as a gate for every later rollback too; the weakest |
| D. No rollback to `<previous-commit>`: on trouble stay on the release with the scheduler paused and fix forward | Nothing to build | Acceptable only if a paused production is acceptable for as long as a fix takes |

The reviewer's recommendation: **A for this install**, because it exists, is rehearsed, and a rollback is needed
at most once; **B before the automatic deployer is ever enabled**, because a rollback that cannot finish is a
standing defect of the script; not C. Weakening an install check (B or C) is the operator's to ask for. **These
notes follow A**, with the files put back before `ready` is written. If the operator chooses otherwise, this
section is rewritten first.

Use a new SSH session, with no variable of step 4's listing set (run its third to fifth lines of the second
block there: the `RELIC_`, `PIP_`, `PYTHON` and `PYTEST_` names and the settings' names): the old suite must not
inherit one. The old commit's tests are from before round 6 and do read production's `.env`
(item 3).

**Item 1. First: list every open booking and decide each one (finding F2).** The release keeps a booking it is
holding as `pending`, with the reason only in its detail (`main.py:5487-5497`). The old code reads that row as
an ordinary pending Reel and posts it at its slot with the old checks only: no card binding, no fact
re-check, no ledger. So no booking may be open when the old code starts. With the pipeline still running on
the release and the scheduler paused (nothing posts while paused), SSH session, read-only:

```powershell
$list = @'
import sqlite3, sys
db = sqlite3.connect(f"file:{sys.argv[1]}?mode=ro", uri=True)
print("bookings by status:", db.execute("SELECT status, COUNT(*) FROM scheduled_posts GROUP BY status").fetchall())
rows = db.execute("SELECT id, kind, run_id, status, due_at, substr(coalesce(detail_json, ''), 1, 200) FROM scheduled_posts "
                  "WHERE status NOT IN ('posted', 'published', 'cancelled', 'expired') ORDER BY id").fetchall()
other = [row for row in rows if row[3] not in ('pending', 'waiting')]
rows = [row for row in rows if row[3] in ('pending', 'waiting')]
for row in rows:
    print("booking", *row, sep=" | ")
for row in other:
    print("for information, not acted on by the old code", *row, sep=" | ")
runs = db.execute("SELECT run_id, topic_id, status FROM runs WHERE status IN ('scheduled', 'approved', 'pending_approval', "
                  "'producing', 'publishing', 'publish_unknown') ORDER BY created_at").fetchall()
for row in runs:
    print("run", *row, sep=" | ")
print("open bookings:", len(rows), "- runs not finished:", len(runs))
'@
$file = Join-Path $env:TEMP 'rr-open-bookings.py'
Set-Content -LiteralPath $file -Value $list -Encoding ASCII
& $HOME\relic-and-riddle\.venv\Scripts\python.exe $file $HOME\relic-and-riddle\data\pipeline.db
Remove-Item -LiteralPath $file
```

For each `booking` line, the operator decides: cancel it in the production bot (as reel 18 and story 19 were
cancelled on 2026-12-11), or let it post on the release first and roll back afterwards. A `run`
line is a run that is not finished (an open review, a run being made): finish it or decide its review first, so
the old code starts with nothing to resume. Run the block again: go on only when it ends with
`open bookings: 0 - runs not finished: 0`. Today it would print that; it matters once production has booked
anything on the release. The count is of `pending` and `waiting` bookings, the two the old code acts on by
itself (`b85bf5e:main.py:1426-1457`, `b85bf5e:src/db.py:852`). A booking in another state (`failed`,
`unknown`) is printed as `for information` and does not hold the rollback: look at it, it needs no action for
the old code to be safe.

**Item 2.** Elevated window: the promotion line of step 9 with the script from the stage
(`'<operator-home>\relic-stage\scripts\Promote-ContentRelease.ps1'`), `-WaitMinutes 120`, and the same
`-KeepLegacyTasks` choice as at the install.

**Item 3. Go back by hand, not with `Update-ContentReleaseTree.ps1 -Rollback`.** The script writes `ready` only
when the target's own suite passes, and the old commit's suite can no longer pass: rehearsed on 2026-12-11, it
ended `7 failed, 2457 passed, 13 skipped` and the script returned the tree to the **release** and wrote
`ready <release-commit>`. Two of the seven
(`tests/test_provider_status_and_health.py` at `b85bf5e`) compare a fixed date, 2026-11-01, with today's, so
they fail on any machine since that day. The other five failed the same way in a clean checkout of the old
commit on the workstation, for the builder and for the reviewer (`7 failed, 2452 passed, 18 skipped` there);
whether they fail on the VM is **UNVERIFIED**. So the script's rollback would end where it started, after
stopping production for nothing. SSH session, after item 2 has printed `Waiting up to 120 min`:

```powershell
Set-Location $HOME\relic-and-riddle
$old = 'b85bf5ed3de5cf3b17c496b2bb998c9b028bdcad'
$python = '.\.venv\Scripts\python.exe'
if (-not ((Get-Content -LiteralPath $HOME\relic-promote.flag -TotalCount 1) -match '^stopped')) { throw 'The pipeline is not stopped (no "stopped" in the flag); start the promotion line first.' }
if (git status --porcelain --untracked-files=no) { throw 'A tracked file is modified; look at it before going back.' }
git checkout --quiet --detach $old
if ($LASTEXITCODE) { throw 'The checkout failed; the tree is still at the release.' }
& $python -m pip install --quiet --disable-pip-version-check --no-index --find-links $HOME\relic-stage\wheels -r requirements.txt
if ($LASTEXITCODE) { throw 'The old packages were not installed. The tree is at the old commit; do not write "ready" until this is solved.' }
& $python -m pip freeze --disable-pip-version-check | Select-String '^(pillow|pydantic|pytest|soundfile)==' | ForEach-Object { $_.Line }
$env:PATH = 'C:\ProgramData\HNSHL\ContentRuntime\bin;' + $env:PATH
& $python -m pytest -q -p no:cacheprovider -n 4 2>&1 | Select-Object -Last 12
"HEAD: $(git rev-parse HEAD)"
```

- It refuses unless the flag says `stopped` and no tracked file is modified, checks out the old commit, installs
  its `requirements.txt` from the staged wheels only, prints the four versions (expect `pillow==12.3.0`,
  `pydantic==2.14.1`, `pytest==9.0.3`, `soundfile==0.13.1`; the packages the release added stay installed), runs
  the old suite (10 minutes on the workstation) and prints its end.
- The suite here informs; it does not gate. Expected on the workstation, and nothing else:

  ```
  FAILED tests/test_duration_estimate.py::test_measurement_speaks_what_the_voiceover_will_speak
  FAILED tests/test_gap_engine.py::test_image_gen_modern_scientific_override
  FAILED tests/test_provider_status_and_health.py::test_a_shut_provider_is_recorded_with_its_date_and_dropped_when_it_passes
  FAILED tests/test_provider_status_and_health.py::test_a_usage_limit_error_from_claude_is_noted_and_a_success_clears_it
  FAILED tests/test_script_library.py::test_every_shipped_entry_still_matches_its_research_and_passes_todays_checks
  FAILED tests/test_script_library.py::test_every_shipped_entry_passes_with_a_crlf_checkout
  FAILED tests/test_script_rounds.py::test_the_evidence_re_check_runs_on_gemini_for_a_claude_writer_too
  ```

  Why they fail (traced by the reviewer on a clean checkout of the old commit):

  | Test | Why |
  |---|---|
  | The two of `test_provider_status_and_health.py` | The date: they note a provider as shut "until 2026-11-01" and expect it still shut |
  | `test_script_rounds.py::test_the_evidence_re_check_...` | Not a date. A commit after `v1.0.0-rc78` routed the evidence check through another call; the test stubs the old one and reaches Claude's client, whose key the fixtures blank |
  | `test_duration_estimate.py::test_measurement_speaks_...` | Not a date. The measured text holds `...` where the test expects none; consistent with a change to pause handling after `v1.0.0-rc78`. Fails alone too |
  | `test_gap_engine.py::test_image_gen_modern_scientific_override` | Not a date. The patched generator is never called. Fails alone too |
  | The two of `test_script_library.py` | The shipped entry `odessa_catacombs` no longer passes the current fact review. Cause not traced further |

  Two are the date. The other five are tests that the 14 commits after `v1.0.0-rc78` left behind: they fail the
  same way on any machine, so they say nothing new about the old code, which is what production runs today. How
  `<previous-commit>` reached production with them failing is not known.
- The list was measured on the workstation: with a FriBiDi library (so with raqm layout), and without the VM's
  `.env`. On the VM the old suite runs beside production's `.env` and, after step 6, with raqm, which the old
  code was never tested with there. A failure outside this list is therefore possible and is new information:
  the operator decides whether the old code may start. Going back onto code whose own suite fails is the
  operator's decision in any case; the alternative is to stay on the release with the scheduler paused
  (option D).
- **If the block stopped at `The old packages were not installed`:** the tree is at the old commit with the
  release's packages. Do not write `ready`. Either solve the install (look at pip's message; the stage must hold
  the old pins, step 4) and run the block's pip line again, or return to the release, which is the way forward
  that needs nothing new (`<release-commit>` in the second line is a placeholder: put the 40 characters in its
  place):

  ```powershell
  Set-Location $HOME\relic-and-riddle
  git checkout --quiet --detach <release-commit>
  & .\.venv\Scripts\python.exe -m pip install --quiet --disable-pip-version-check --require-hashes --no-deps --only-binary=:all: --no-index --find-links $HOME\relic-stage\wheels -r requirements.lock
  "the release's lock from the stage: exit $LASTEXITCODE; HEAD: $(git rev-parse HEAD)"
  ```

  On `exit 0` and the release's commit, write `ready <release-commit>` with the `Set-Content` line of section 9.
  Production restarts on the release, where it was; `data\host` has not been touched yet.

**Item 4. Files back, before `ready`.** In the rollback by hand the operator writes `ready` himself, so nothing
forces the old code to start on the committed copies: put production's files back first. The old code reads
tracked files in place and ignores `data\host`.

```powershell
Set-Location $HOME\relic-and-riddle
$stage = "$HOME\relic-stage"
$hostRoot = Join-Path (Get-Location).Path 'data\host'
$whole = '^(assets/[^/]+/(credits|storyboard)\.json|data/fact_sheets/[^/]+\.json|data/music/library\.json)$'
$merged = '^(data/geo_cache\.json|data/topics/(topic_bank|image_queries)\.json)$'
$fromRelease = $false          # $true only to carry the reviews made on the release back to the old code (see below)
$originals = Join-Path $stage 'kept-original'
$names = @(Get-ChildItem -LiteralPath $hostRoot -Recurse -File | ForEach-Object { $_.FullName.Substring($hostRoot.Length + 1).Replace('\', '/') })
if (Test-Path -LiteralPath $originals) { $names += @(Get-ChildItem -LiteralPath $originals -Recurse -File | ForEach-Object { $_.FullName.Substring($originals.Length + 1).Replace('\', '/') }) }
$back = 0
foreach ($file in ($names | Sort-Object -Unique)) {
    if ($file -match '\.(shipped|rebuild_refused|transaction)\.json$') { continue }
    if (-not ($file -match $whole -or $file -match $merged)) { continue }
    $source = Join-Path $originals $file
    if ($fromRelease -and $file -match $whole -and (Test-Path -LiteralPath (Join-Path $hostRoot $file))) { $source = Join-Path $hostRoot $file }
    if (-not (Test-Path -LiteralPath $source)) { Write-Warning "no copy of $file from before the window; not put back (it stays in the data-host folder moved below)"; continue }
    New-Item -ItemType Directory -Force (Split-Path $file) | Out-Null
    Copy-Item -LiteralPath $source -Destination $file -Force
    $back++
}
foreach ($file in Get-ChildItem -LiteralPath "$stage\kept" -Recurse -File -ErrorAction SilentlyContinue) {
    $target = $file.FullName.Substring("$stage\kept".Length + 1)
    Copy-Item -LiteralPath $file.FullName -Destination $target -Force
    $back++
}
Move-Item -LiteralPath $hostRoot -Destination "$stage\data-host-$(Get-Date -Format yyyyMMddTHHmmss)"
"files put back: $back; tracked files modified again: $(@(git status --porcelain --untracked-files=no).Count)"
```

**Which copies go back is a choice, made in the block's first line.**

| `$fromRelease` | What goes back | When |
|---|---|---|
| `$false` (as written) | Every file as it was when the window opened, from `$HOME\relic-stage\kept-original`: the exact state the old code last ran with | The default. Nothing the release wrote is read by the old code |
| `$true` | Pool records, storyboards, fact sheets and the music library as they are now under `data\host`, with the reviews made on the release; the geocoding cache and the topic files from `kept-original` all the same | Only if the operator made reviews on the release that he wants the old code to keep. The release may have written fields the old code does not know: that the old code reads such a record correctly has **not been rehearsed** by anyone (the rehearsals put back files the release never rewrote) |

Either way the geocoding cache and the topic files come from `kept-original` (under `data\host` the release
keeps only this host's own part of those, which the old code cannot use; topics added on the release are not
carried back), the files of `$HOME\relic-stage\kept` go back, and `data\host` is moved into the stage, so
nothing is lost and a later install starts from the tracked files again. A file that came into being on the
release has no copy from before the window: with `$false` it is named in a warning and stays in the moved
folder. Keep the scheduler paused throughout.

Verify: `files put back:` the number of files of `keep.txt` and `untracked.txt` (plus those of `kept`), and
`tracked files modified again:` the count step 7 printed as `modified:`.

**Item 5. Release the promotion, only by the operator's decision, and only after item 4:**

```powershell
Set-Content -LiteralPath $HOME\relic-promote.flag -Value 'ready b85bf5ed3de5cf3b17c496b2bb998c9b028bdcad' -Encoding ASCII
```

The promotion restarts the old code as soon as it reads that line. If the operator decides against starting the
old code after item 4 has run, the way back to the release is step 10 again (the lists of step 7 are still in
the stage; `data\host` has to be rebuilt from the tree, since item 4 moved it), then the block under item 3
that returns to the release.

**Item 6. Database: do not restore an old copy.** The new tables, indexes and columns stay. The old code reopened a
migrated copy of production's real database in the rehearsal of 2026-12-11. Restoring an old database can
erase paid usage and replay a publication (`docs/deployment.md`, "Recovery and rollback"). After a rollback
the old code also sees the 9 topics the release added: the operator picks the next topic there too.

**Item 7. `.env`.** The old code ignores `FACT_RECORD_KEY` and `TELEGRAM_CLEAN_CHAT`. If the Azure lines were removed
the old code no longer sees the rejected key. Keep `ELEVENLABS_VOICE_ID` set (section 5). The renamed
`IMAGES_ALLOW_SHARE_ALIKE` line is read by the old code under its new name too.

**Before the old code starts (before item 5), look for lines the release wrote into `.env`.** Section 5 leaves
a `FONT_SIZE` line to the operator's choice. If the file holds none (he removed it, or there never was one), the
old code captions at its own default (72). The line does not stay absent
if anything wrote the release's defaults into the file: the release's start-up sync, if the pipeline account
can write `.env`, or `scripts/env_reconcile.py --apply`, which the bot's own message suggests
(`src/env_sync.py:133-149`, `:242-254`). Either appends a block that begins
`# Added by scripts/env_reconcile.py <UTC> from .env.example` and holds `FONT_SIZE=80` among today's defaults; the
old code would then caption at 80, not at its own 72, and read every other default of the release that it knows
by the same name. The block below prints those comment lines, which carry the time each block was added and no
value, and the backups beside the file. SSH session:

```powershell
Set-Location $HOME\relic-and-riddle
Select-String -LiteralPath .env -Pattern '^# Added by scripts/env_reconcile\.py' | ForEach-Object { "line {0}: {1}" -f $_.LineNumber, $_.Line }
Get-ChildItem -Force -Filter '.env.reconcile-*.bak' | Sort-Object Name | Select-Object Name, LastWriteTime
```

**Only blocks and backups stamped after the install are the release's.** The stamp is UTC
(`20261215T091500Z` is 15 December, 09:15 UTC); the install's time is in
`$HOME\relic-stage\before-suite\suite-ended.txt`, also UTC. A block or a backup with an earlier stamp was written
by the old code's own sync (production's `.env` was last written on 2026-10-29) and stays as it is.

If no line and no file carries a stamp after the install, the release wrote nothing and there is nothing to do.
Otherwise, before item 5, the operator does one of two: deletes each block stamped after the install from
`.env` (the comment line and the lines under it, down to the next blank line or comment of his own), or
restores `.env` from the oldest `.env.reconcile-<UTC>.bak` stamped after the install (each backup is the file
as it was just before one block was added, so the oldest of them is the file from before the release wrote
anything; edits he made to `.env` after that are then to be made again). The backups stay where they are.

**Item 8.** Run the checks of section 7 (version: the previous commit; production's files: the modified files are back).

## 9. If the window goes wrong

**What each way back does to the packages.** All install `<previous-commit>`'s `requirements.txt`.

| Path | With the two `PIP_` lines (as written) | Without them, with a route to PyPI | Without them, no route |
|---|---|---|---|
| The update fails inside the window (`Update-ContentReleaseTree.ps1:94-104`) | The old pins are installed from the stage. Rehearsed: the five packages return to the old versions | The old pins are installed from PyPI. The script does not check the result. Not rehearsed | pip fails and changes nothing; the script goes on, writes `ready <previous-commit>`, and **the old code restarts on the release's packages** (pillow 13.0.0 for 12.3.0, pydantic, soundfile, pytest). Rehearsed |
| The script's `-Rollback` (`:72-79`). **Not used: section 8, item 3** | The old pins are installed from the stage (`:74`), then the old suite fails and the script returns to the release, reinstalls its lock from the stage and writes `ready <release-commit>`. Rehearsed | The same | The same if the old pins are staged; without them it fails earlier and cannot reinstall the release's lock either |
| The rollback by hand (section 8, item 3) | Its pip line names the stage itself; the lines are not needed. Rehearsed | The same | The same |

Which column applies is in `$HOME\relic-stage\pypi-route.txt` (step 4). The VM reached `pypi.org` on 2026-12-11,
so "with a route" is the likely one; **UNVERIFIED** until that step has run. With the old pins staged and the
two lines typed, the answer does not matter. In every column the result is close to, not equal to, today's
environment: the exact record is `freeze-before.txt` (step 4).

**The update failed and printed `ready <previous-commit>`.** The promotion restarts the old version by itself.
Do the items in this order; the checks of section 7 come after item 1, not before it.

1. At once, before any run and with the scheduler still paused: put production's files back with the block of
   section 8, item 4. Until then the old code reads the committed copies, not production's reviews.
2. Check the packages: `.\.venv\Scripts\python.exe -m pip freeze | Select-String '^(pillow|pydantic|pytest|soundfile)=='`
   must show the four old versions listed in section 8, item 3. If it shows the release's versions, the old
   code is running on the wrong packages: stop the pipeline again (the promotion line of step 9), run
   `.\.venv\Scripts\python.exe -m pip install --no-index --find-links $HOME\relic-stage\wheels -r requirements.txt`
   in the application tree, then write the flag by hand as in the last part of this section with
   `<previous-commit>`.
3. Run "What the suite wrote" (section 7, second block). Item 1 has moved `data\host` away; the block skips
   that folder and still lists the usage rows and the other files. Expect
   `usage rows written while the suite ran: 0`.
4. Read why it failed. Two records, both in `$HOME\relic-stage\before-suite` (step 11b):
   `update.log` holds every line the update and the suite printed, written as it was shown (for the suite: the
   50 slowest tests, the failures' text, the summary, the settings line and any `REAL STATE CHANGED` block):
   `Select-String -LiteralPath $HOME\relic-stage\before-suite\update.log -Pattern '^(FAILED|ERROR) ', 'REAL STATE CHANGED', ' failed', 'settings: ', '^update: exit'`.
   `suite-junit.xml` is pytest's own record of every test (result, time, the whole text of each failure); it
   exists once the suite has ended, whatever became of the session's output, and is absent if the update failed
   before the suite or the suite was killed. Send both to the lander. They hold test names, the text of failed
   assertions and the VM's host name (in the junit file's first line); since round 6 no value of `.env` reaches
   a test, so none should be in them, but read them through before they leave the VM.
5. Plan another window. The second attempt starts again at step 7, in a new SSH session. Before it: delete the
   failed run's temporary files (section 3: `%TEMP%\pytest-of-<user>`), and move
   `$HOME\relic-stage\before-suite` away (for example to `before-suite-1`): step 11a refuses to overwrite it,
   and it is the record of the failed attempt.

**The SSH session dropped during step 11.** First look whether the update is still running: in a new session,
`Get-CimInstance Win32_Process -Filter "Name='python.exe' OR Name='powershell.exe'" | Select-Object ProcessId, CreationDate, CommandLine`
(is there a `pytest` process, or the `Update-ContentReleaseTree.ps1` line?) and
`Get-Content -LiteralPath $HOME\relic-promote.flag -TotalCount 1` (`stopped`, or already `ready`). In the first
rehearsal the test processes outlived a session that was closed; why is not established. If they are still
there, leave them and wait: the script may yet write `ready` by itself, and the elevated window then goes on.
**What to expect on the route of step 11b** (its output goes through the session's `Tee-Object`): most likely
a rollback the script writes by itself. Tried on the workstation only, with a stand-in (sixth fixes review):
with the session's process killed mid-run the child update lived on, its suite failed on the closed pipe, and
the script went back and wrote `ready <previous-commit>`. So the flag probably reads `ready <previous-commit>`,
and if the elevated window was still waiting, the old version has restarted before step 10's files are back:
"The update failed", above, then applies, in its order. A real SSH teardown may kill the whole process tree
instead (the flag still says `stopped`: the last paragraph of this part). Which of the two the VM does is
**UNVERIFIED**; both are covered here. The update does not survive a dropped session on this route; called with
`&` and nothing after it, the script dies with the session and the flag stays as it was.
Do not start a second update beside a running one.

*If the update did finish by itself* (the flag's first line is `ready ...` and no update process is left), the
session never wrote the end note that "What the suite wrote" needs. The flag was written by the update at its
very end, so its time is the end (unless the promotion line was started again or the flag was written by hand
since: then no note can be made from it, and the usage-row count of that block is to be read with care); write the note from it, then go on with step 12 and
section 7 (after `ready <release-commit>`) or section 9, "The update failed" (after `ready <previous-commit>`):

```powershell
$keep = "$HOME\relic-stage\before-suite"
$flag = Get-Item -LiteralPath $HOME\relic-promote.flag
if (-not ((Get-Content -LiteralPath $flag.FullName -TotalCount 1) -match '^ready ')) { throw 'The flag does not say "ready": the update did not finish. No end note is written.' }
if (Test-Path -LiteralPath $keep\suite-ended.txt) { throw 'suite-ended.txt exists already; nothing written.' }
Set-Content -LiteralPath $keep\suite-ended.txt -Value $flag.LastWriteTimeUtc.ToString('yyyy-MM-ddTHH:mm:ss') -Encoding ASCII
"end note written from the flag (UTC): $(Get-Content $keep\suite-ended.txt); the flag says: $(Get-Content -LiteralPath $flag.FullName -TotalCount 1)"
```

`suite-junit.xml` in the same folder says how the suite itself ended, if it got that far.

Only when no such process is left and the flag still says
`stopped`: the tree may already be at the release with no `ready` written. Do
not simply run step 11 again without deciding: a second run takes the tree's current commit as "previous"
(`Update-ContentReleaseTree.ps1:47`), so a failure in it would "return" to the release, not to
`<previous-commit>`. Either run step 11 again to finish the install (the suite starts over), or run section 8
from item 3 to go back. **UNVERIFIED:** reasoned from the script, not rehearsed. If the session dropped because
the domain controllers went down, no new session opens until they are back (section 0); the pipeline stays
stopped meanwhile and nothing posts.

**The promotion window timed out or was closed.** The stop file is still in place and the pipeline is down.
Bring the tree to where you want it, then start the promotion line of step 9 again. It finds the pipeline
already stopped, overwrites the flag with `stopped` (`Promote-ContentRelease.ps1:106`) and continues only when
the first line of the flag matches `^ready [0-9a-f]{7,40}$` (`:112`). If the update already finished, write that
line yourself in the SSH session:

```powershell
Set-Content -LiteralPath $HOME\relic-promote.flag -Value 'ready <release-commit>' -Encoding ASCII
```

**UNVERIFIED:** the promotion script refuses to run off the VM, so this was read, not rehearsed.

## 10. The automatic deployer stays disabled

> **Superseded (rc84, 2026-12-20).** Finding B1 was fixed in rc83 and the operator armed the deployer on
> 2026-12-20, so the rule below no longer holds; it is kept as the record of this install. Since rc84 the installer
> never arms or disarms the deployer as a side effect: a disabled task stays disabled (and the installer warns, under
> `-WhatIf` too) unless `-Enable` is passed, so the "disable it again straight afterwards" step below is not needed
> any more. See `docs/deployment.md`, "Automatic release deployment".

Rule for this release: the task `RelicAndRiddle-ReleaseDeployer-Unattended` is absent or `Disabled` until the
in-window suite limit is fixed (finding B1), and later releases use this elevated procedure.

Why: the deployer's in-window check runs the suite serially with a 30-minute limit
(`runtime/lib/ContentReleaseHold.ps1:50,59`) and the check beside production has a 40-minute limit
(`Invoke-ContentReleaseDeployer.ps1:214-215`). The suite takes hours. The next signed tag would be installed,
fail its check, be rolled back and be refused for good. This release does not change that.

- Before the window: step 8 disables the task if it exists. No tag is pushed before that.
- Signing a tag on `<release-commit>` is not needed for this install and is not part of it. If the operator
  signs one later (his smartcard, his decision, never on his behalf), the disabled deployer does nothing with it.
- The fixed launcher gate of this release reaches the VM only when `Install-ContentReleaseDeployer.ps1` is run
  again, elevated, with the pipeline stopped (`docs/deployment.md`, "Updating the deployer or launcher"; or
  "Installation (once)" if the deployer was never installed, which needs lab plays 50, 51 and 54). The tree
  install does not touch `C:\ProgramData\HNSHL\ContentRuntime\tools`. That is a later step, not part of this
  install. **The installer registers the deployer task again, starting every minute: disable it again straight
  afterwards**, with the line of step 8, and confirm with the `Get-ScheduledTask` line.
- Which launcher copy is installed today is **UNVERIFIED**. The copy from the previous candidate could not run
  its gate check on Windows PowerShell 5.1 and declined every hold; the copy at `<previous-commit>` has no gate
  check. Neither matters while the deployer is disabled.

## 11. The legacy interactive tasks: an open operator decision

`Promote-ContentRelease.ps1` has always (since 2026-10-22, also in `<previous-commit>`'s copy) exported and
unregistered the two legacy interactive tasks `RelicAndRiddle-Production` and `RelicAndRiddle-ProductionBackup`
when they are `Disabled`. AGENTS.md says they are "retained disabled". An earlier promotion may already have
removed them: step 8's line shows whether they exist. If they do, choose before step 9:

| Choice | How | What follows |
|---|---|---|
| Remove them (the script's default, unchanged) | Step 9 as written | Each definition is kept as `rollback\legacy-tasks-<time>\<name>.xml`. Record the decision and correct the sentence in AGENTS.md afterwards. The lab's documentation may name these tasks: that is the operator's to confirm. Way back: `Register-ScheduledTask -TaskName <name> -Xml (Get-Content -Raw <file>)`, then `Disable-ScheduledTask -TaskName <name>`; whether a task registered from that file asks for the account's password is **UNVERIFIED** |
| Keep them | Add `-KeepLegacyTasks` to step 9 (and to any later promotion, the rollback's included) | The step exports and unregisters nothing and prints `... is kept, still registered and Disabled`. AGENTS.md stays true |

Either way they must stay disabled: never re-enable them beside the managed tasks (AGENTS.md).

## 12. Steps marked UNVERIFIED: who can close each, and how

| # | What | Who | How |
|---|---|---|---|
| 0a | That both domain controllers are up and have stayed up since the re-arm of 2026-12-11 (expired evaluation licences were the cause of the hourly stop; about 180 days, no re-arm left) | Operator, in the lab | The lab's own procedure; not described here (section 0) |
| 0b | Whether an open SSH session and the elevated window survive the controllers going down; whether the managed task and the probe task start under `LAB\rr-pipeline$` with no controller reachable | Operator | Not to be tried on production. Section 0 says what the scripts do in each case |
| 1 | That the suite passes on the VM. Its duration is known for `a4dd6caf` (section 3); that commit failed 8 tests without `.env` and 87 beside a copy of production's, all corrected since | Lander, else operator, SSH session | The third rehearsal: the final commit with no failure, recorded in section 14 |
| 2 | The VM's memory under 4 workers. The temporary disk use is known (3.9 GB) | Operator, SSH session | Step 4 prints the memory; the rehearsal ended without a worker being killed |
| 3 | **The suite beside production's `.env`.** Run once, of `a4dd6caf`: 80 failures and 5 errors from that file's settings (section 14). Corrected in the tests in round 6 and shown on the workstation beside a made-up `.env` that changes every setting | Lander, with the operator's `.env` copy | The third rehearsal, beside the copy: 0 failed, and the line `settings: the code's defaults; .env was not read (present); set in the real environment: none` beside the summary |
| 3a | Whether the record of step 11b (a child process, its two streams joined by `cmd`, every line written by `Tee-Object`) keeps a long output in the operator's SSH session, and whether an update outlives its session on that route | Lander: the third rehearsal's run block uses the same construction. Operator, SSH session | Step 4, the record check: `12000 of 12000 lines and 2 of 2 error lines`. The second half cannot be tried safely |
| 3b | A setting that reaches the suite as a variable of the session, not from `.env` | Operator, SSH session | Step 4 lists the names (the four prefixes and all 208 setting names of the template), expect none; step 11a runs the listing again in the window's session and stops on a name; the run names any it found beside its summary |
| 3c | Production's untracked files in `assets`, `data` and `output` under the suite | Operator | Only inside the window (step 11). The sample's files passed the 40 tree-walking test files and the one test that reads every `words.json` |
| 3d | That no test of the whole suite reaches the tree's real database, `data\host` or `.env`, and what the whole suite writes under `cache\`, `output\`, `assets\` and `logs\`. Measured for 120 of the suite's test files only (appendix A, step 11) | Lander: the third rehearsal. Operator: the window | A full run of the final commit ends without `REAL STATE CHANGED` and without a test failing in `real_state_untouched`; in the rehearsal tree, `data\pipeline.db` does not exist afterwards and the files written outside `cache\` are listed. In the window: "What the suite wrote" (section 7) |
| 3e | The two photos the suite measures (`assets\kailasa_temple_monolith\03_commons.jpg`, `assets\richat_structure_sahara_eye\05_commons.jpg`): present on production, and the same files as development's | Operator, SSH session | Step 8 prints their hashes. Skipped in every rehearsal; run in the window if present |
| 3f | Whether the pipeline account can write `.env` (inferred not, from the file's date of 2026-10-29) | Operator | The first start's settings message: "Not in .env, already in effect" means it cannot; "Added to .env" means it wrote, and section 8, item 7 then applies to a rollback |
| 4 | The environment's own Python (3.11.9 was read as the base interpreter), its pip version and `--dry-run` | Operator, SSH session | Step 4, first lines |
| 5 | The execution policy in the elevated window (`RemoteSigned` was read in the daily user's session) | Operator, elevated window | `Get-ExecutionPolicy -List` there |
| 6 | A route from the VM to `files.pythonhosted.org`, and pip's own route (`pypi.org` and `github.com` were reached) | Operator, SSH session | Step 4, second block; kept in `pypi-route.txt` |
| 7 | The hashes of the VM's two outline files and `SR_HR.tif` (the files were seen, not hashed) | Operator, SSH session | Step 5 prints one line per file |
| 7a | Whether `ContentRuntime\bin` holds a FriBiDi library, whether the daily user can read that folder, and who may add a file to it | Operator, SSH session, then elevated | Step 6: `Test-Path` must print `True`; the folder is lab-provisioned. The lander's rehearsal notes what Pillow found (section 14) |
| 7b | What production's `tools` folder holds besides the map data, and that each model file there has the hash in `tools/MANIFEST.json` | Lander's rehearsal, else operator | Section 1 copies the folder; `tests/test_qf90_third_party_notices.py` fails on a different copy |
| 8 | The size of production's repository; install time on the VM | Operator, SSH session | `git -C $HOME\relic-and-riddle count-objects -vH`; the update prints a time per step |
| 9 | How a verified backup is triggered and confirmed | Operator | His current practice under `LAB\rr-backup$`; the release writes `data/backup-status.json`, the old code does not |
| 10 | The value of `ELEVENLABS_VOICE_ID` | Operator | Reading production's `.env` (section 5) |
| 11 | Registering the one-time probe task as `LAB\rr-pipeline$` | Operator, elevated window | Step 12 shows it; `-SkipProbe` if it fails, then the health check of section 7 |
| 12 | The process shape of one bot pair | Operator, elevated window | The `Get-CimInstance` line of section 7 |
| 13 | Whether the deployer is installed, which launcher copy is in `ContentRuntime\tools`, whether the legacy tasks exist | Operator, elevated window | The `Get-ScheduledTask` line of step 8; `Get-FileHash C:\ProgramData\HNSHL\ContentRuntime\tools\lib\ContentReleaseHold.ps1` against the release's copy |
| 14 | Re-registering a legacy task from its exported file | Operator, elevated window | Only if the tasks are removed and wanted back (section 11) |
| 15 | Recovery after a dropped session or a timed-out promotion | Operator, on the VM | Cannot be rehearsed off the VM (the promotion script checks the computer name); the script logic was read by the builder and the reviewer |
| 15a | Whether the old commit's suite fails on the VM in the same seven tests as on the workstation: there it runs beside production's `.env` (the old tests read it) and with raqm, neither measured | Operator, SSH session | Only during a rollback (section 8, item 3); the block prints the end of the run |
| 15b | Whether the old code reads a record the release rewrote (`$fromRelease = $true` in section 8, item 4) | Nobody has; lander on the workstation if the operator wants that choice | A rehearsal with a pool record reviewed on the release |
| 15c | The name of pytest's temporary folder on the VM (`%TEMP%\pytest-of-<user>`) | Operator, SSH session | `Get-ChildItem $env:TEMP -Filter pytest-of-*` after a run |
| 16 | The failure path with a route and without the `PIP_` lines | Nobody needs to: the procedure does not use it | It would be seen only if the two `PIP_` lines of step 11b were left out |
| 17 | A posting pass, the daemon's first-start notifications, the first real booking and upload | Operator, with the lander reading the log | The first supervised run of section 7, scheduler paused |
| 18 | The fact sheets among production's 37 files (the sample has none) | Operator and lander | Step 7 lists them; after the install, the review card of the first run on such a topic shows which sheet was used. The move itself was rehearsed with two made-up sheets |

## 13. Review findings and where they are handled

| Finding | Status | Where |
|---|---|---|
| B1 (head review): the full suite cannot finish inside an install window | **Handled for this install** by `-WaitMinutes 720` and an accepted stop of 8 to 10 hours (step 9, section 3). **Open** for the automatic deployer, which therefore stays disabled (section 10) |
| B2 (head review): two settings are missing on production | Handled: section 5 |
| S7 (head review): after a rollback the old code would post a booking the release is holding | Handled: section 8, item 1 |
| M10 (head review) and the database rehearsal: the first start adds 9 topics and rewrites 30 | Handled: section 7 ("The operator picks the first topic" and "First start") |
| F1 (fixes review): the in-window suite fails on production's own records | Handled: steps 7 and 10 move every modified file and every untracked record |
| F2 (fixes review): no booking step before a rollback | Handled: section 8, item 1 |
| Found in round 2 (builder): `-Rollback` to `b85bf5e` cannot finish, because that commit's suite fails since 2026-11-01 | Confirmed by the second fixes review (reproduced: `7 failed`). Handled for this install by the rollback by hand (section 8); which of the four options to take is an open operator decision. The script is unchanged |
| F3 (fixes review): both ways back needed PyPI | Handled: old pins staged (step 2), checked (step 4), pip tied to the stage (step 11, section 8), route recorded (step 4), paths stated (section 9) |
| F4 (fixes review): a map test fails without the marine files | Handled: step 5 |
| Found in round 2 (builder): a layout test fails without a FriBiDi library, and CI's Windows job cannot show it | Corrected by the second fixes review (B1 below): the release does not start at all without it. Handled: step 6 |
| B1 (second fixes review): without FriBiDi the release does not start; the notes said it would only draw wider text, and offered another folder | Handled: step 6 (the file in `ContentRuntime\bin` is the condition, checked with `Test-Path`; the other folder is gone), section 7 (health check first, start-up log) |
| B2 (second fixes review): the in-window suite reads production's `.env` | **Corrected at the root in round 6**: a test run does not read the tree's `.env`, in its own process, its workers or the child processes it starts (section 5, last part; appendix A, step 11; section 14, round 6). The names-only steps A and B and the session variables of step 11 are removed. Shown on the VM only by the third rehearsal (section 0) |
| Must-fix 1 (second fixes review): files back before `ready`; a way forward when pip fails | Handled: section 8, items 3 to 5 |
| Must-fix 2: the rehearsal does not reproduce three conditions of the window | Handled: section 1 ("What it does not answer"; the whole `tools` folder is copied; the third rehearsal runs beside the `.env` copy) |
| Must-fix 3: session variables | Handled: the health check runs in a child process (section 7); step 4, the rehearsal's run block and step 11a list the names; step 11b sets none but the two `PIP_` lines and `PYTEST_ADDOPTS`, which it removes again |
| Must-fix 4: a step 2 line failed under Windows PowerShell 5.1 | Handled: step 2 |
| Must-fix 5: after step 6 the old suite runs with raqm | Handled: step 6, section 8 item 3 |
| Should-fix 1 to 8 | Handled: which copies go back (section 8, item 4); why the five fail (item 3); pytest's temporary folder (sections 3 and 9); `freeze-before.txt` (step 4); the music library (step 7); bookings gated on `pending` and `waiting` (section 8, item 1); "two test files" (section 1); one sentence in `docs/deployment.md` |
| Found on 2026-12-11 (lander): the lab's domain controllers stop about an hour after each start | A prerequisite: section 0. The cause was expired evaluation licences, re-armed that day (about 180 days, no re-arm left); what follows the 180 days is the lab's |
| Found by the rehearsal on the VM (2026-12-11/12): 8 tests fail there, any of which rolls an install back | Corrected after `a4dd6caf` (section 14, "The rehearsal on the VM"): six tests need ruff, a development tool production does not install, and now skip without it; two asserted a wall-clock bound a loaded machine missed, and now assert what happened instead. Not yet shown by a full run on the VM |
| B1 (third fixes review): the test that failed in the rehearsal could still fail from load | Corrected: its quick job has a 300 s limit (`tests/test_perf_owned_jobs.py:48`) |
| B2 (third fixes review): more tests, outside the corrected ones, could fail on the VM from load alone | Corrected, six tests in five files: each waits on what happens, or for a minute, not on a short clock (section 14, round 5). 37 other short waits of the same kind were widened (29 of five seconds to 60 s) |
| M1 (third fixes review): the suite wrote into the real database of the tree it runs in | **Corrected at the root** (appendix A, step 11): a test's database is its own, the real one cannot be opened by a test, and the run fails if it changed. Step 11a also takes a copy first, and section 7 lists afterwards what was written. Shown for 120 test files (3,189 tests) and by the guard's own tests; the whole suite: the third rehearsal (section 12, row 3d) |
| M2 (third fixes review): after the release wrote its defaults into `.env`, the old code would read them | Handled: section 8, item 7; what to expect of the sync on production: section 5, last paragraphs |
| M3 (third fixes review): pre-checks the notes lacked | Handled: step 8 (the two photos, the script library's line endings, ruff), step 7 and step 10 (`git status` empty). The `RELIC_ENVIRONMENT` check is gone with round 6: a line of that name in `.env` no longer reaches the tests |
| M4 (third fixes review): one line that cannot be hidden is known to fail a test | Superseded by round 6: the child process of that test no longer reads the tree's `.env` either, so no line has to be removed for it |
| M5 (third fixes review): `BEAT_IMAGES_ALLOW_SHARE_ALIKE` | Handled: the table of section 5 (rename, value unchanged) |
| M6 (third fixes review): the counts of section 14 | Handled: section 14, round 5 |
| Found by the second rehearsal on the VM (2026-12-12): beside a copy of production's `.env`, 80 more tests fail and 5 error | **Corrected at the root** (round 6, section 14): the cause by setting name is there. No `.env` line has to change for the suite |
| D1 (fourth fixes review): the after-check listed the files the update's own checkout rewrote | Corrected: "What the suite wrote" leaves out files git tracks (section 7); run on a tree where a checkout happened (section 14, round 6) |
| D2: section 8 item 7 could not tell the release's `.env` blocks from older ones | Corrected: the block prints the stamped comment lines; only stamps after the install count (section 8, item 7) |
| D3: stale block references in step 11 | Corrected: step 11 is three named blocks (11a, 11b, 11c); the explanations are in appendix A under the same names |
| D4: the order on a failed window was contradictory | Corrected: section 9 first, in numbered order; the health check before "What the suite wrote" (sections 6, 7 and 9) |
| D5: a `.env` backup "from section 5" that section 5 never asked for | Corrected: the sentence is gone |
| D6: no record of the window's suite output | Round 6 used `Start-Transcript`, which keeps only the tail of a long output (N1 below). Round 7: `Tee-Object` on the joined streams of a child process to `before-suite\update.log`, and pytest's own `suite-junit.xml` (step 11b); the route is checked with 12,000 lines in step 4 |
| S1 to S6 (fourth fixes review, tests) | Corrected in round 6 (section 14): the sleep counted on the test's own thread; a precondition before the three destructive calls; the database compared by size and SHA-256, its log hashed; paths resolved, re-timing and hard links refused; an escape for a development checkout whose bot is running (`RELIC_TESTS_BESIDE_A_RUNNING_BOT`, which step 4's listing would show and which does nothing unless it names the tree's own path); reads not normalised |
| The eight reading notes (fourth fixes review) | Handled: the full `git status` listing days before (step 7); "tell the lander" never waits (section 6, opening); a gate on pending results (section 0); step 8's title; the suite's length worked out once (section 3), the four package versions listed once (section 8, item 3), the template parsers gone with steps A and B; `before-suite` before a second attempt (section 9); the health check first (sections 6 and 7); the guard's tenth (section 3) |
| F1 (fifth fixes review): the render fixture's 25-minute limit is too close to the VM's ordinary time | Corrected in round 7: the limit is 60 minutes (`tests/test_brand_system_r4.py`, `OBSERVATION_LIMIT`), and a failed render is recorded beside the lock so the other workers fail at once instead of each running it again. No other test-started child is within a factor of two of its limit by CI's timings (section 14, "Round 7") |
| F2 (fifth fixes review): the memory step of `tests/test_qf136_r3_sweep.py` beside production's `.env` is not explained | **Open, by decision: nothing is widened before the third rehearsal.** What a failure there means: section 14, "The third rehearsal". The product question it leaves: "After the release" below |
| F3 (fifth fixes review): a skipped `.env` was silent | Corrected in round 7: the process keeps the fact (`config.ENV_FILE_IGNORED`) and the bot, the daemon and the service entry point refuse to start, naming the variable (step 4, section 7's start-up log row) |
| F4 (fifth fixes review): a relative value matched in the application root | Corrected in round 7: only an absolute path can name the file |
| N1 (fifth fixes review): the transcript keeps only the tail | Corrected: step 11b's record (`update.log` by `Tee-Object` from a child process, `suite-junit.xml` from pytest), both outside the tree; step 4's check sends 12,000 lines through it. To be shown on the VM by the third rehearsal, whose run block uses the same construction |
| N2: step 4 did not list the variables that now matter | Corrected: the listing covers every setting name of the release's template and `PYTEST_`; it is repeated in the window's session (step 11a, which stops on a name) and in the rehearsal; step 11b says what to do when the settings line names one |
| N3: the rehearsal was "the operator's decision" in section 1 | Corrected: section 1 says it is required; run sheet row 2 names it |
| N4: stale references | Corrected: the references the review listed, and the others found on reading (section 14, "Round 7", lists them) |
| N5: smaller gaps | Corrected: "What the suite wrote" stops with a pointer when the end note is missing, and section 9 says how to write it; step 8 runs step 7's blocks again on the day; in step 11b the update is a child process, so the end note is written whatever the script does; step 4 names the two variables that never belong on production; the third rehearsal's record says what a failure of the two known tests means |
| RELEASE.md B2: production is not on a tag; the rollback target was wrong | Handled: the elevated procedure; the target is `b85bf5e` (section 8) |
| RELEASE.md S5: a set `ELEVENLABS_VOICE_ID` that is not the narrator fails every real run | Handled in section 5; the current value is unknown |
| RELEASE.md S6: the earlier notes' steps could not be done in the order given | Handled: steps 2 and 3 |
| RELEASE.md S7: an old idle gate never goes idle while a booking is overdue | Not used by this install (the elevated script has its own check; no booking is open). It applies to the automatic deployer, which stays disabled |

Open decisions for the operator:

- Whether the domain controllers can be trusted to stay up for the whole window (section 0). No window before.
- Whether the `.env` copy made for the second rehearsal may be used again for the third, of the final commit
  (sections 0 and 1). These notes make that rehearsal's result a condition of the window: both rehearsals so
  far, of `a4dd6caf`, failed.
- After the window, if "What the suite wrote" prints a usage row: whether to delete exactly those rows from
  production's database (section 7).
- Whether to keep or remove a `FONT_SIZE` line in production's `.env` (section 5): a production matter now, not
  a condition of the suite.
- Accepting a production stop of 8 to 10 hours (up to 12) for the suite (section 3).
- Who places the FriBiDi library in `ContentRuntime\bin`, the operator or the lab's automation (step 6).
- The legacy interactive tasks: remove or keep (section 11).
- When to resume the scheduler, the first topic, and the first post.
- **How to roll back: option A, B, C or D (section 8).** The reviewer recommends A for this install and B before
  the automatic deployer is enabled; these notes follow A.
- In a rollback: starting the old code although its own suite fails in seven tests (section 8, item 3); and
  which copies go back, those from before the window or those with the release's reviews (item 4).
- Later, outside this install: signing a tag, re-running the deployer installer for the fixed launcher.

### After the release (backlog; nothing here is part of the install)

- **Bisect, by setting name, the memory step of the caption check seen beside production's settings.** In the
  second rehearsal the child process of
  `tests/test_qf136_r3_sweep.py::test_a_check_s_memory_does_not_grow_with_the_events_it_judges` peaked at 99.1 MB
  for 12 judged events and 300.1 MB for 120, beside the copy of production's `.env`; without the file, on the
  same VM and on the workstation, both figures are about 99 MB (the fifth fixes review measured 99.1 to 100.0
  three times). A step of about 1.9 MB an event, the size of one grey 1080x1920 mask, with an unchanged
  baseline, reads as something kept per judged event under one of production's settings. The round-6 change
  keeps every `.env` line from the tests, so the suite can no longer show it: if a setting does this, the
  advisory critic on production keeps memory per event (the class of the round-3 defect, one check at 48 GB),
  and only a measurement on the VM finds it. To do, after the release, by someone with the copy on the VM:
  run the test's own `_caption_peak` pair (about 40 s a pair) in a scratch tree with the copy's lines given as
  environment variables, halving the set of names until one name moves the 120-event figure; write down the
  name, never the value. `src/visual_critic.py` itself reads only `BASE_DIR` and `FONTS_DIR`; it imports
  `video_composer` and `typography` lazily, which read many settings; `PHOTO_LOAD_MEMO_MB` was tried with a
  made-up value and is not it. Not a blocker for the release (the critic is advisory). Until it is done, the
  bound of that test (150 MB) is not widened unless the third rehearsal fails there with the `.env` unread
  (section 14, "The third rehearsal").
- **A line for `RELIC_IGNORE_ENV_FILE` inside a `.env` is taken on Windows when its name is spelled in another
  case** (sixth fixes review, C1). `src/config.py:111` compares the name exactly, so `relic_ignore_env_file=<that
  file's path>` passes, Windows stores the name upper-cased, and the application then reports its `.env` as
  skipped although it was read: the bot and the daemon would refuse to start with an untrue message, and a
  worker's environment would lose every key of the file. So "a line for it in an .env file is ignored"
  (`src/config.py:51`, `.env.example:532`) is false for that spelling. Nothing writes such a line. Fix after the
  release: compare `k.upper()` there, with a test. Optional, by the operator, names only, at any time before the
  window: `@(Select-String -LiteralPath .env -Pattern '^\s*(export\s+)?RELIC_IGNORE_ENV_FILE\s*=').Count` in
  the production tree must print `0` (PowerShell's match ignores case; it prints a count, no line of the file).
- **The managed launcher does not have the named refusal** (sixth fixes review, C2).
  `deployment/windows/runtime/content_runtime.py:104-115` raises `ValueError("Production identity mismatch")` on
  an empty token before `main.py daemon` is started, so a skipped `.env` under
  `RelicAndRiddle-Production-Unattended` still reads as `error_type: ValueError` (step 4; section 7's start-up
  log row). Fails closed; the variable is never set there. Giving the launcher the refusal's own type changes
  the launcher, which needs the elevated procedure: with the next launcher change, not this install.
- **The one-shot commands are not refused** (sixth fixes review, C3): only `bot` and `daemon` are
  (`main.py:9029`). With a skipped `.env` a `run`, `resume`, `review publish` or `backup` has no token or
  credential of the file and runs dry by default, so it cannot post; it would work on the root's database with
  the code's defaults. Reachable only from a process that inherited a test session's variable with the checkout
  as its root. Accepted for this release; refuse them too afterwards.

## 14. What was rehearsed on the workstation (2026-12-11)

All of it on the development workstation, in a scratch copy of the repository at `b85bf5e` with a scratch home
folder, under Windows PowerShell 5.1 (5.1.26100), Python 3.11.9, pip 24.0. Production was not touched. The code
blocks of this document were run from the files they are printed from, with only `<release-commit>` filled in
(`cd808e30`, the branch head when the rehearsal ran).

**What stood in for production.** The 10 modified files the read-only sample of 8 November holds (6 pool records
and 4 storyboards of topics already in the repository), its one untracked storyboard, and made-up files marked
as such: two modified fact sheets, one untracked fact sheet, an untracked pool record and fact sheet of a made-up
topic, and a modified `README.md` as a file of no known kind. Production has 37 modified files today; the other
27 were not available, so their kinds are known only from the review's count.

| What | Result |
|---|---|
| Stage (step 2) | `pip download` of the lock: 111 wheels, 195 MB. With the old pins: 131 wheels, 210 MB. Bundle `b85bf5e..<release-commit>`: 352 MB |
| Steps 3 and 4 | Fetch and second worktree: ok. Both dry-runs exit 0; model hash ok. Route check: `route` with the network, `no route` (exit 1 from pip) with a dead index |
| Step 5 | Two marine files hash-checked and placed; five map files `ok`; `map files not as listed: 0` |
| Step 6 | `raqm True fribidi 1.0.18` (the workstation has the library) |
| Step 7 | `modified: 13 (to data\host: 12; other kinds: 1); untracked records to data\host: 4; other untracked files in the way: 0` |
| Step 10 | Refused while `other.txt` was not empty. After the first block: `tracked files still modified: 0`, 28 files under `data\host` (16 copies and 12 notes). Run three times |
| Step 11, release installed | Checkout, hashed offline install of the lock over the old packages: exit 0, 3 minutes. The environment's packages alone: 0.9 GB |
| The application reads `data\host` | With the release's code on that tree: every moved pool record and storyboard is the one `credits.pool_record` and `storyboard.load_storyboard` return, and differs from the committed copy. Fact sheets: the newer of the two copies is used, so one made-up sheet was read from `data\host` and two from the tracked file, as `fact_sheet.chosen` is written. The 12 notes equal the application's own digest of the `b85bf5e` files. `host_state.shipped_changed()` named the 6 files the release also changes |
| Tree-walking tests | The reviewer's 40 test files on that tree with the release checked out and production's files moved: `1595 passed, 8 skipped` in 9 minutes. The reviewer's run of the same files had 1598 passed and 5 skipped; the three extra skips were not traced |
| Step 11 fails, no route, without the `PIP_` lines | A wrong model file after the install: the script returned to `b85bf5e`, pip failed (`No matching distribution found for pydantic==2.14.1`), `ready b85bf5e` was written and the release's packages stayed (pillow 13.0.0 and the others) |
| Step 11 fails, no route, with the `PIP_` lines | The same failure: the old pins were installed from the stage. `pip freeze` equal to the old-pins set measured separately (pillow 12.3.0, pydantic 2.14.1, pydantic_core 2.50.1, pytest 9.0.3, soundfile 0.13.1); `pip check` clean |
| Section 1 blocks | Build: worktree, throwaway environment, hashed offline install exit 0, five map files copied: 7 minutes. The run block with two test files instead of the whole suite: `29 passed`, exit code and minutes printed, 2.1 GB under `relic-rehearsal`. **The whole suite was not run** |
| Booking list (section 8, item 1) | On a database the release created, with made-up rows: one cancelled booking not listed, one pending booking and one run awaiting review listed, `open bookings: 1 - runs not finished: 1`. On an empty one: `open bookings: 0 - runs not finished: 0` |
| The script's `-Rollback` | Old pins installed from the stage; the old suite: `7 failed, 2457 passed, 13 skipped` in 10 minutes; the script returned to the release and wrote `ready <release-commit>`. The same seven fail in a clean checkout of `b85bf5e` |
| Rollback by hand (section 8, item 3) | Checkout of `b85bf5e`, old pins from the stage with a dead index, the four versions printed as expected, the same seven failures and no other, `ready b85bf5e` written by the second block; `pip freeze` equal to the old-pins set |
| Files put back (section 8, item 4) | With the block as it was in round 2 (the copies under `data\host` put back): `files put back: 17; tracked files modified again: 13`; `git status` the same as before step 10 and each file identical to the original; `data\host` moved into the stage. Run four times. The block as it is now: "Round 3" below |

Not rehearsed on the workstation: the promotion script (it refuses to run off the VM); the whole suite in the
section 1 blocks as written; the suite beside production's `.env`; the 27 production files outside the sample; a
real fact sheet of production's; the placing of the FriBiDi library; a dropped session; anything with the domain
controllers down. Of these, the whole suite has since run on the VM ("The rehearsal on the VM" below).

### Round 3 (2026-12-11): what was added and how it was checked

On the workstation, Windows PowerShell 5.1.26100, made-up files only; nothing on production, no real `.env` read.

| What | Result |
|---|---|
| Every PowerShell block of this document | 25 blocks, each parsed with the Windows PowerShell 5.1 parser with `<release-commit>` and `<operator-home>` filled in: no error |
| Section 5, step A (removed in round 6) | On a made-up `.env` of twelve lines beside the release's `.env.example`: the two lines that differ from a default were printed as `can be hidden`, an account name and `CLAUDE_BUDGET_MODEL` as `cannot be hidden`, an unknown name as `not in the release template`; three lines equal to the template and two reset by the fixtures were counted and not printed; a repeated name took its first line. No value was printed |
| Step 11, the session variables (removed in round 6) | With `FONT_SIZE=72` and a changed `REEL_POST_TIMES` in the made-up `.env`: the configuration read 72 and the changed times; after the block, 80 and the default times, the account name still from the file; after the `Remove-Item` line, the file's values again. **The suite was not run this way** |
| Section 7, the health check's child process | The quoting was run with a stand-in command: the child had `RELIC_ENVIRONMENT`, its exit code came back, and the parent session did not have the variable afterwards |
| Section 8, item 4, `$fromRelease = $false` | A made-up repository through steps 7 and 10, then a record changed and a new one added under `data\host` as the release would: `files put back: 5; tracked files modified again: 4`, the tree identical to the start, the new record named in a warning and kept in the moved folder |
| Section 8, item 4, `$fromRelease = $true` | The same: `files put back: 6`, the changed record and the new one in the tree, everything else as at the start |
| Section 1, the copy of the `tools` folder | On a made-up folder: every file copied with its folders, a file the release ships left as shipped |
| Section 8, item 1, the booking list | On a made-up database: a `pending` and a `waiting` booking counted (`open bookings: 2`), a `failed` one printed `for information` and not counted, a cancelled and a posted one not listed; with the two cancelled, `open bookings: 0 - runs not finished: 0` although the `failed` row is still there |
| The 153 names of section 5 (the list is removed in round 6) | Counted from `src/config.py` (209 names read) and the always-on fixtures of `tests/conftest.py` (53 reset) by a script; the template's values compared with the code's defaults through `env_sync.plan` on an empty root |

Not run in round 3: any test beside a `.env`; the whole suite; the blocks of steps 2 to 7 again (unchanged but
for the lines named in section 13).

### The rehearsal on the VM (lander, 2026-12-11/12)

In the daily user's own folder, no downtime: a clone of the public repository at `a4dd6caf`, a hashed install
from PyPI, a copy of production's whole `tools` folder plus the marine files, no `.env`. It is not the section 1
blocks to the letter (no stage; PyPI instead of staged wheels). The run was `pytest -n 4`, as the window's.

| What | Result |
|---|---|
| Commit | `a4dd6caf` |
| The hashed install of `requirements.lock` from PyPI | Succeeded: 111 packages |
| Processors | 10 logical processors; 4 test workers |
| FriBiDi on the VM | **Absent.** The library was supplied in the rehearsal folder for this run. Step 6 is needed before a window |
| Duration | **433 minutes (7 h 13 min)** |
| Result | **Failed:** `8 failed, 15939 passed, 38 skipped`, exit 1. In a window this rolls the install back (`Update-ContentReleaseTree.ps1:91`) |
| The SSH session | Lost during the run: the session was closed from the workstation's end, the test processes kept running on the VM and the log kept advancing to the end. **Why the run survived is not established**, so it is not to be counted on: sections 1, 6 and 9 still say to keep the session open, and what to look at first if it drops |
| The database | The run wrote its own tree's `data\pipeline.db` (the tests of `a4dd6caf` open it; appendix A, step 11). Production's database was not touched by it: checked read-only on the VM on 2026-12-12 |
| Disk | Temporary files 3.9 GB; the rehearsal folder 6.7 GB in all; 11.3 GB free on the drive afterwards (18.9 GB before) |

The eight failures, none of them a fault of the release's code:

| Tests | What failed | Cause | Correction (after `a4dd6caf`) |
|---|---|---|---|
| Six in `tests/test_qf27_lint_ratchet.py` (`test_a_baseline_grown_in_an_earlier_commit_of_the_push_fails`, `test_fixing_one_finding_and_adding_another_of_the_same_rule_fails`, `test_a_new_noqa_is_a_new_finding`, `test_a_narrowed_ruff_configuration_fails`, `test_only_a_true_rename_carries_findings_and_the_baseline_entry`, `test_the_gate_without_a_landing_branch`) | `SystemExit: ruff failed (1): ... No module named ruff` | These tests run ruff itself. ruff is a development tool in `pyproject.toml`'s `dev` group, which CI installs; `requirements.lock`, the production install, is exported without that group | The six skip, with that reason, where ruff is not installed. CI cannot skip them: with `CI` set they run (and fail without ruff), and the file's skip baseline is 0. Nothing is added to production's packages |
| `tests/test_bot_hardening.py::test_slow_commands_run_beside_the_poller` | 0.812 s against a bound of 0.8 s | The test timed one poll on a loaded machine. The poller was not blocked: the command it started sleeps a full second | The test now shows the order (the poll returns while its command is still running), not a time |
| `tests/test_perf_owned_jobs.py::test_a_job_past_its_limit_is_stopped_and_reported` | 37.2 s against a bound of 30 s | The job was stopped at its 2 s limit; ending its process tree then took 35 s on the loaded VM | The test now shows that the process is gone, was ended and left no record, not how long ending it took. The tool also ends the process directly if ending the tree fails |

Nine other tests with the same kind of wall-clock bound, which passed in this run, were corrected with them
(`74cc4951`). The third fixes review found the corrected owned-jobs test still exposed (its quick job had 2 s to
start and finish a Python process) and six more tests of the class in five files; round 5 below corrects them
and widens 37 short waits. In all, since `a4dd6caf`: 6 tests that skip without ruff, and 17 tests whose wall-clock bound
was replaced or made generous (the 2 that failed in this run, the 9, and 6 more in five files; the owned-jobs
test, one of the 2, was corrected a second time), besides the 37 widened waits (29 of five seconds, now 60 s, and 8 others).

What this leaves **UNVERIFIED**: that the corrected commit passes on the VM. Expect `0 failed`. The number
skipped depends on the tree: **44 in a rehearsal tree without `.env`** (the 38 of this run, and the six that
need ruff), from runs of the touched tests on the workstation with ruff's absence simulated, not from a full run
on the VM. **In the window it may be 42 to 44**: the two photo tests of step 8 skip only where their photo is
absent, and production has photos; and fewer by six where ruff is installed. (Since round 9 one more, in a
session that cannot follow a junction it made itself: 45 in an SSH rehearsal, 42 to 45 in the window; see "A run
on `530b0ace`" below.) The number passed rises with the
tests added since `a4dd6caf` (round 5 adds 39: 34 of the guard and 5 of the owned-jobs runner; round 6 adds
those listed under "Round 6" below).

### The second rehearsal, beside a copy of production's `.env` (2026-12-12): failed

Run by the lander on the VM, in the daily user's own folder, of `a4dd6caf`, with the operator's copy of
production's `.env` in the rehearsal tree; otherwise as the first rehearsal.

| | |
|---|---|
| Commit | `a4dd6caf` (before round 5: no real-state guard) |
| Duration | **479 minutes (7 h 59 min)**, 28,714.60 s |
| Last pytest line | `87 failed, 15855 passed, 38 skipped, 5 errors in 28714.60s` |
| Of the 87 | 7 are failures of the first rehearsal again (six tests of `tests/test_qf27_lint_ratchet.py`: no ruff in the rehearsal's packages; `tests/test_perf_owned_jobs.py`: timing under load), corrected after `a4dd6caf`. The first rehearsal's eighth, `tests/test_bot_hardening.py` (0.812 s against 0.8), passed this time |
| New beside `.env` | **80 failures and 5 errors, in 22 test files.** All pass without the file |
| Production | Not touched: the run was in its own tree and wrote that tree's own `data\pipeline.db` |

**The cause, by setting name.** No value of the copy is written here or anywhere else; the names below are of
settings, and what each does is from the code. Up to round 5, `src/config.py` read `<tree>\.env` when a test
process first imported the application, kept each setting as a module constant, and put every line into the
process environment, from where every child process a test started inherited it. The always-on fixtures of
`tests/conftest.py` reset 53 of the 209 settings the code reads; the rest reached the tests as the file had them.
Each row was reproduced on the workstation at `3cee924c` with a made-up `.env` holding only the names given
(`tests/made_up_env.py`), unless the row says otherwise.

| Test files (failures in the rehearsal) | Setting | Route |
|---|---|---|
| `tests/test_freeze_captions_2026_11_04.py` (20), `tests/test_qf150_caption_break_lint.py` (12), `tests/test_capfollow_c7_2026_11_29.py` (10), `tests/test_qf87_fonts.py` (5), `tests/test_lane_c_captions_cycle3.py` (4), `tests/test_captions_c6.py` (3), `tests/test_fx_type2_2026_12_04.py` (3), `tests/test_operator_batch_2026_11_03.py` (3), `tests/test_text_captions_c5b.py` (3), `tests/test_lane_c_captions_cycle1.py` (2), `tests/test_captype_c8_r10.py` (1), `tests/test_freeze_c6_opfb.py` (1), `tests/test_freeze_r8_rules.py` (1), `tests/test_lane_c_cycle4_line_rule.py` (1), `tests/test_qf94_glyph_fallback.py` (1), `tests/test_text_policy_c5.py` (1): **71 failures in 16 files** | `FONT_SIZE` | The constant `config.FONT_SIZE` is set once, at import (`src/config.py:826`), from the process environment that the `.env` load has just filled (`src/config.py:70`, `:113`). It is the top of the Reel caption ladder: with another value every caption burst is measured, broken and sized differently, and these tests compare bursts, breaks and sizes with the approved 80. No fixture reset it. Shown by a made-up `.env` of that one line: **the same 71 tests fail, by name, and no other of the rehearsal's** |
| `tests/test_qf151_fb_text_posts.py` (3), `tests/test_qf151_p1_photo_card.py` (2), `tests/test_rc_blockline_2026_12_08.py` (1): **6 failures in 3 files** | `POST_TIMEZONE`, `DEFAULT_TIMEZONE` (either alone) | Import-time constants again (`src/config.py:519`, `:524`). The tests book a post for a fixed slot and compare the card's text and the due time with what the code's default zones give; the blockline test compares the notes a review card lists, which differ with the zone. Shown by bisecting the made-up `.env`: each file fails with either name alone and passes with the other 207 names together |
| `tests/test_rc_regenqueue.py` (2) | `TELEGRAM_BOT_TOKEN` | The tests start the bot's main loop on stand-ins (`main.main(["bot"])`). With a token in the constant `config.TELEGRAM_BOT_TOKEN` (`src/config.py:394`) the start-up identity check runs and refuses the start (exit 2, `Bot identity mismatch`); the tests expect exit 0. The credential fixtures blank the process environment, not the constant already read from it. Shown the same way; `TELEGRAM_CLEAN_CHAT`, which production's file does not hold yet, fails the same two tests alone |
| `tests/test_qf136_r3_sweep.py` (1) | Not attributed to a setting | The test measures, in a child process, the peak memory of a caption check with 12 and with 120 failing events and allows 150 MB between them; the rehearsal measured 201 MB (99.1 and 300.1). The child inherited the process environment and also loaded the tree's `.env` itself. **Not reproduced on the workstation**: it passes there with a `.env` of `FONT_SIZE` alone and with all 209 names made up. So it is either a value of production's file that the made-up file does not have, or the machine under load; the first rehearsal passed it on the same VM without the file. From round 6 the child gets no line of the file, which removes the first; only the third rehearsal shows whether the second is left |
| `tests/test_brand_system_r4.py` (5 errors) | Every line, by inheritance; the line that mattered was not isolated | Below |

Two more names turned up on the workstation that the rehearsal did not show, because the made-up `.env` changes
every setting and production's does not: `MUSEUM_LOC_ENABLED` (one test of
`tests/test_operator_batch_2026_11_03.py`) and
`ELEVENLABS_FALLBACK_MODEL` or `ELEVENLABS_OUTPUT_FORMAT` (one test of `tests/test_voice_config.py`). They are
the same class, and the reason the correction is not a list of names: any of the 156 settings no fixture reset
could fail a test the day production's file changed it.

**The five errors** are one failure counted five times: `tests/test_brand_system_r4.py` renders every surface
once for its five tests, in a child process (`tests/observe_render.py`) that it gives 25 minutes
(`tests/test_brand_system_r4.py`, `_run_observation`). In the rehearsal that child ran into the limit (`subprocess.TimeoutExpired` after 1,500 s), the fixture failed, and each of the five tests reports it as its own error. The child was started with the whole process environment, which by then held every line of `.env`, and it loaded the file again itself; the network is blocked in the test process only, not in a child. Reproduced on the workstation at `3cee924c`: beside a made-up `.env` with all 209 names the child also ran into the 25 minutes; with `FONT_SIZE` alone it finished, and one of the five tests then failed on the sizes it observed. **Which line made the render too slow was not isolated**: one render takes about 17 minutes in CI by the fixture's own note and more than 20 on the workstation beside one other worker, so a bisect of 209 names was out of reach in this round, and the made-up values are not production's. What is shown instead is the route and its removal: after round 6 the same five tests pass beside the made-up `.env` (section 14, "Round 6"). The limit itself is close to the render's ordinary time under load, with or without `.env`: if the third rehearsal errors here again with the settings line reading `.env was not read`, it is the machine and the limit, not a setting.

**What the result means.** Run in a window, this suite would have failed and the install would have rolled back,
after eight hours with production stopped. None of the 85 is a fault of the release's code: each is a test that
assumed the code's default for a setting the tree's `.env` may change. Removing lines from production's `.env`
for the tests' sake (what round 4 of these notes asked, for the names then known) would have changed production
to suit its tests, and would not have covered a name nobody had measured. Round 6 removes the dependence
instead: section 14, "Round 6".

### A run on `530b0ace` beside the `.env` copy (2026-12-12/13): one failure, a test's assumption (round 9)

This run does not count for the gate: CI was red on `530b0ace` (round 8), and the commit to rehearse came after
it. It was left to finish for its timings. Result: **1 failed, 16,026 passed, 44 skipped** in 6 h 26 min (386
minutes); the settings line read `the code's defaults; .env was not read (present); set in the real environment:
none`; the `.env` copy had the same hash as production's before and after; the rehearsal tree's database was
unchanged. None of the second rehearsal's 85 setting failures came back, so round 6's change holds on the VM.
The slowest test was the brand-system observation render, 1,257 s (limit 3,600 s).
`tests/test_qf136_r3_sweep.py` passed.

The one failure: `tests/test_real_state_guard.py::test_a_path_is_recognised_however_it_is_spelled`, at its
check of a path through a junction to the root. Cause, measured on the VM in the rehearsal folder (a junction
made by the daily user, in an SSH session): Windows refuses to follow it at all,
`WinError 448: The path cannot be traversed because it contains an untrusted mount point`. `os.stat`,
`os.listdir`, `open` (read and append) and `sqlite3.connect` through the junction are all refused by the
system, and the same file opens directly. So in such a session no file is reachable through a junction the
session made itself, and the guard has nothing to recognise there: the test assumed a link can always be
followed once it is made. It is not a gap in the guard. Not measured: a junction made by an administrator, and
a symbolic link. Round 9 changes the test only: when the link cannot be followed, it checks that an open
through it is refused by the system and skips the rest with that reason; where the link can be followed (CI
and the workstation, both run) the four checks run as before. Expect one more skip in an SSH rehearsal
(45, not 44). **UNVERIFIED:** whether the window's elevated session follows such a junction; if it does, the
four checks run there and the skip does not appear (so "two fewer skipped tests in the window than in a
rehearsal", section 4's check of the photos, becomes three fewer). Either count is a pass.

### The third rehearsal: the final product code, beside the `.env` copy (2026-12-14): passed

**PASSED on `fe785feb`: `16100 passed, 45 skipped, 7 warnings in 23339.86s (6:28:59)`, 0 failed, 0 errors, exit
0, 389 minutes.** Run on the VM in `$HOME\relic-rehearsal`, 2026-12-14 08:05 to 14:34 UTC, four workers, beside
the copy of production's `.env`.

**The release commit is not `fe785feb` itself, by the operator's decision of 2026-12-14.** It is the head of
this branch, which adds to `fe785feb` only: two test files (`82a098a4`, `c23aeab3`, below), this document and the
README's test count. `git diff --stat fe785feb <release-commit>` lists nothing under `src/`, `scripts/` or
`tools/`, and no setting: check it at step 1. The two changed test files were then run on the VM at `c23aeab3`
(below). The whole suite has **not** run on the VM on the release commit itself; CI has (22 jobs).

| What | Result |
|---|---|
| Commit | `fe785feb`, checked before the run; `git status` empty before and after |
| The settings line beside the summary | `settings: the code's defaults; .env was not read (present); set in the real environment: none` |
| The session's variables before the run | `setting names in the template: 208`; of them or of the `RELIC_`, `PIP_`, `PYTHON` and `PYTEST_` names set: 0 |
| Skipped | 45, as expected over SSH |
| `REAL STATE CHANGED`, `real_state_untouched`, `Real logs changed` in the output | Absent |
| The `.env` copy | Same hash as production's before and after; its size and time unchanged (10,475 bytes, 2026-10-29) |
| `data\pipeline.db` in the rehearsal tree | **Present, not absent as expected:** left there by the first rehearsal, before the guard existed. Its hash is the same before and after this run |
| Files written in the tree outside `cache\` and `__pycache__` | **Two, not none:** `output\review\cards.jsonl` and `output\run_stone\cards.jsonl` (below) |
| The record | `suite-junit.xml` written (16,145 tests, 0 failures, 0 errors, 45 skipped); `suite.log` whole, from `bringing up nodes...` to the summary |
| The two slowest | The two observation tests of `tests/test_brand_system_r4.py`: 1,132 s (setup) and 996 s; the limit is 3,600 s. Third: the golden video test, 579 s |
| `tests/test_qf136_r3_sweep.py` | Passed |

**The two files written.** Tests that send a made-up review card through the bot's own code reach
`card_ledger.record`, which appends the card's text to `cards.jsonl` in a folder of the tree's `output` folder
named after the test's run (`review`, `run_stone`). The real-state guard watches the database, `data\host`, the
logs and `.env`, not `output`, so nothing stopped it. In a window the suite will write the same two files in
production's `output` folder. They hold test text only. No run has either name, and the places found where the
application lists run folders (`control.py`, `retention.py`, `telegram_bot.py`) each ask for a file a real run
has (covers, `provenance.json`, `carousel_plan.json`, `timings.json`), so a folder holding only `cards.jsonl`
is not read there. Section 7 ("What the suite wrote") now
expects these two and stops on any other. Making those tests write to a temporary folder is on the list for
the second release. **Not checked:** the content of the two files on the VM (the one on the workstation holds
three made-up review cards), and which test writes the first of them.

**The full runs that led here** (all on the VM, beside the `.env` copy, the run block as written):

| Run | Commit | Result | Minutes | What followed |
|---|---|---|---|---|
| 4 | `82dd5970` | 16,027 passed, 45 skipped, 0 failed, **1 error** | 366 | A thread a test left running reached the Telegram guard in a later test. Corrected before run 5; it has not come back in two full runs |
| 5 | `eb0bfc4f` | **1 failed**, 16,070 passed, 45 skipped | 493 | `tests/test_cand15_followups_2026_12_07.py::test_review3_qf115_one_passing_error_then_the_count_replaces_counting`: a fault of the test, not of the bot (next paragraph) |
| 6 | `fe785feb` | 16,100 passed, 45 skipped, 0 failed, 0 errors | 389 | This rehearsal |

Between runs 5 and 6 the product code changed in three places, each reviewed and green on CI: a score's
composed ending no longer empties the end of the music bed, a repair pass no longer shows a pinned picture
twice, and a line's photo search no longer brings in a copy of a photo the video already has.

**Run 5's failure and the two test commits.** At start-up the dashboard's count of ready photo sets can be
drawn by two callers, the counter's own listener and the dashboard's wait. The test assumed one order; on a
loaded machine the other order is as correct and the test's text check then fails. Reproduced on the
workstation by forcing the order; the bot's behaviour is right in both. `82a098a4` and `c23aeab3` change two
test files only: the count is now released by the test itself, not by a clock, and the test that asserted one
order asserts both draws. The same test passed in run 6 without the change, which shows only that the order is
a matter of timing. **Checked on the VM at `c23aeab3`, 2026-12-14:** `git diff --name-only fe785feb c23aeab3`
lists `tests/test_cand15_followups_2026_12_07.py` and `tests/test_qf115_startup_pool_count.py` and nothing else;
the two files, four workers, three times: `46 passed` each time (71, 59 and 61 s); the tree's database and the
`.env` copy unchanged. What this does not show: the two files under the load of the whole suite on the VM. A
cost of the change: if start-up ever truly hangs on the count, these tests fail after 600 s, not after 25.

**What the template of this section asked for and is not answered above:** nothing; the two deviations from
its expectations are the database that was already in the tree and the two files written.

**How it is run (round 7).** The run block of section 1 as written: the session's variables are listed first;
`PYTEST_ADDOPTS` carries `--junitxml` (to `$HOME\relic-rehearsal\suite-junit.xml`) and `--durations=50`; the
suite's two output streams are joined by `cmd` and written by `Tee-Object` to `$HOME\relic-rehearsal\suite.log`.
Both files are **outside the tree** (`$HOME\relic-rehearsal\tree`), so the suite's own checks of the tree and
the listing below see nothing of them. It is the same construction as the window's step 11b, and this run is
its first on the VM and over SSH: the record itself is one of the things the rehearsal shows. The lander gave
the two options in `PYTEST_ADDOPTS`, as written, in every run since `82dd5970`.

If it fails: the failing tests' names, and for each the setting name behind it if there is one, go here; no
value of the copy is written down anywhere. A failure that names a setting would mean round 6's change does not
hold on the VM, and is a blocker.

**Two failures whose meaning is known in advance, when the settings line reads `.env was not read (present)`
and `set in the real environment: none`** (with any other settings line, look at the setting first):

| Test | What it means then | What to do |
|---|---|---|
| The observation tests of `tests/test_brand_system_r4.py` (one `TimeoutExpired` after 3,600 s in the worker that made the render, and the same failure repeated at once, as `not run again`, in every other test that reads the observation) | Not a setting: the child process gets none. With the limit at three times the VM's estimated time (about 1,200 s: CI's 752 s for the render, and the VM about 1.6 times slower than CI), a timeout is no longer the margin either: the render hung or the machine was starved. The `--durations` list of a passing run gives the true figure | Blocker for the window until understood. Send the failure's text from `suite-junit.xml`. Do not raise the limit again without the measured time |
| `tests/test_qf136_r3_sweep.py::test_a_check_s_memory_does_not_grow_with_the_events_it_judges` (`assert many - few < 150`, with the two figures) | The growth seen in the second rehearsal (99.1 and 300.1 MB) is then **not** from a line of `.env`: the child takes no setting from the file. It is the VM (its libraries, its memory behaviour under four workers) or a variable of the session. If the two figures are again about 99 and 300, it is the same step, reproducible on the VM without the file | Not a fault of the release's code path under test, but a blocker for the window as long as the test can fail there. Record both figures here. Only then is the bound widened, to `< 400` (a full frame kept per event, the defect the test guards, costs 6.2 MB x 108 = 670 MB, so 400 still catches it), in a new commit that is then the one to rehearse. The post-release bisect (section 13, "After the release") then starts from the session and the machine, not from `.env` |

If that test **passes**, the likelier reading stands: the step came with a line of production's file, the suite
no longer sees it, and the question moves to production itself (section 13, "After the release").

How to read these on the VM after the run (SSH session, read-only; `$started` is the time the run block
noted; in a new session set it first: `$started = (Get-Item $HOME\relic-rehearsal\suite.log).CreationTime`):

```powershell
$r = "$HOME\relic-rehearsal"
Test-Path -LiteralPath $r\tree\data\pipeline.db                    # expect False
Get-Item -LiteralPath $r\suite-junit.xml, $r\suite.log | Select-Object Name, Length, LastWriteTime
$junit = ([xml](Get-Content -LiteralPath $r\suite-junit.xml -Raw)).testsuites.testsuite
"junit: tests $($junit.tests), failures $($junit.failures), errors $($junit.errors), skipped $($junit.skipped), seconds $($junit.time)"
Select-String -LiteralPath $r\suite.log -Pattern 'slowest 50 durations' -Context 0, 3 | ForEach-Object { $_.Line; $_.Context.PostContext }
Select-String -LiteralPath $r\suite.log -Pattern 'REAL STATE CHANGED', 'real_state_untouched', 'Real logs changed', 'settings: ' | Select-Object LineNumber, Line
Get-ChildItem -LiteralPath $r\tree -Force -Filter '.env*' | Select-Object Name, Length, LastWriteTime    # the copy: as it was put there
$skip = '\\(\.git|__pycache__|cache)\\'
Get-ChildItem -LiteralPath $r\tree -Recurse -File -Force | Where-Object { $_.LastWriteTime -ge $started -and $_.FullName -notmatch $skip } | ForEach-Object { $_.FullName.Substring("$r\tree".Length + 1) }
```

### The first window (2026-12-15): failed in the suite; rounds 10 to 14

**What happened.** The window was opened on `3d44b603` (the third rehearsal's code, `c23aeab3`, plus notes). Steps 9
to 11a ran as written. The suite in the production tree ended `3 failed, 16145 passed, 33 skipped` after 6 h 35 min;
the update went back to `<previous-commit>` by itself, reinstalled the old pins from the stage and wrote
`ready <previous-commit>`; the promotion restarted the old version. Production was stopped for 6 h 41 min; the
scheduler was paused throughout and nothing was booked. Section 9, "The update failed", was then followed in its
order: files back (every hash checked), the four old package versions read back, "What the suite wrote".

**One loss on production.** "What the suite wrote" listed a third file outside `cache\`: `output\retention_log.jsonl`.
A test's run-start clean-up had run against the tree's real `output\` folder with the test's own empty database, to
which every real run folder is "no longer known": it removed `motion\`, `parallax\`, `qa_frames\`, `stage_cache\`
and `audit\` of the one run folder that still held them (a run of 6 November that had timed out): 74 files, 78 MB.
The master, narration, bed, captions, covers and every record of that run are intact; no other run folder held such
folders. It cannot be restored (the newest managed backup was of 31 October). Cause:
`AssetLifecycleManager.__init__`'s `output_dir` default is bound when `src/ops.py` is imported, so the harness's
redirect of the output folder never reached it; 16 tests in five files reached the clean-up that way. No rehearsal
could show it: no rehearsal tree held a real run folder.

**Why the three tests failed.** None is a setting (the settings line was clean) and none is the VM: each read real,
git-ignored files that production's tree holds and no rehearsal tree did.

| Test | Cause | Shown by |
|---|---|---|
| `tests/test_qf68_run_cost.py::test_all_usage_paths_write_run_id_stage_and_tts_characters_offline` | With real audio under `data\music\<mood>\` (22 tracks on production) the music step picks a library track and the stubbed score is never bought | Failed the same way in the rehearsal tree with 8 tracks copied in |
| `tests/test_freeze_cards_2026_11_04.py::test_r2_c5_total_reads_as_its_label_on_the_real_ground[16x9]` and `[9x16]` | Since `55082555` nothing plans the chapter count against its numeral; "within 0.1" held by the crop alone, and the corner-mark crop (`cf06ce71`, 2026-12-04) moved this photo's window: 0.20 and 0.30 | Identical figures on the workstation with the photo copied in; bisected to `cf06ce71` |

The second was listed in section 12 as never rehearsed (row 3e) and ran nowhere after `cf06ce71`: its photo is in no
CI or rehearsal checkout. Comparing the two test records: 36 tests existed only in the window (they are made from
production's own run folders), 12 were skipped in every rehearsal and ran in the window, 1 passed before and failed.

**What rounds 10 to 14 changed** (tests and CI only; no product code). Each round was built by one builder and
reviewed by an independent reviewer who tried to break it; the last review is MERGE-OK with no follow-up.

| Round | Change |
|---|---|
| 10 | The real-state guard covers the tree's real `output\`: every Python-level write, rename and removal there is refused before it happens (a refused `shutil.rmtree` removes nothing), a change found at the end of the run fails it, and every name bound to the output folder is sent to the session's scratch folder before and after each test. A test sees none of the host's music audio. |
| 10 | The chapter count's real-photo test: what holds must pass (placement, drawn as planned, never under 7.0); the known gap to the numeral is reported as an expected failure and may not exceed 0.35. A design row after the first post matches the two by construction. |
| 11 | A refusal fails its test at once (it was a `PermissionError`, which `tempfile` retries without end on Windows: a refused temporary file would have hung the gate). A guarded folder that is a link is still guarded. `data\music` is guarded like `output\`. The real-photo test runs only on the exact photo (by hash). The Windows CI job runs the guard's tests. |
| 12 | A refusal names its path from its own guard's root. The two tests that start a child pytest keep it out of the system temp folder (`--confcutdir`): on Windows the child listed every entry of `%TEMP%` and failed when any folder there vanished meanwhile, which other test workers cause; reproduced 9 of 9 under churn, 0 of 3 with the fix. |
| 13, 14 | The guard forgets its kept folder answers only when a link is removed (a plain removal no longer costs a reset). A write or removal whose path cannot be placed is refused and recorded by both guards. CI: the Windows job installs the lock through `python -m pip`. |

Left for after the release, with the reviewer's evidence: a child process started by a test is only detected at
the end of the run, not prevented (no test does it today); `assets\` and `cache\` are not guarded as `output\` now
is; the directory-descriptor routes of POSIX; a link that is moved away leaves a stale answer (a false refusal,
never a missed write).

**What is different for the second window** (each line overrides the step it names).

| Step | Difference |
|---|---|
| Section 1 | The rehearsal runs in a tree that holds what production's tree holds at step 11: production's `output\`, `assets\`, `cache\`, `data\music\` audio and fonts copied in (read from production, files the release tracks never overwritten), `data\host` as step 10 builds it, a copy of the database, and without the files step 10 sets aside. Every file under `output\`, `assets\`, `data\music\`, `data\host` is hashed before and compared after. A rehearsal in a bare clone does not count any more. |
| Steps 6, 11 and section 7, SSH side | The daily account cannot read `C:\ProgramData\HNSHL\ContentRuntime\bin`. Its sessions get the same library from `$HOME\relic-stage\fribidi` (same file by hash): `$env:PATH = "$HOME\relic-stage\fribidi;" + $env:PATH`. That the worker's own folder serves the library is shown by the elevated check of step 6 and the worker log after the start, not by the SSH side. |
| Steps 8, 9, 12, elevated window | The elevated window runs as another account than the SSH session: `$HOME` there is not the daily account's profile. Every path in a line pasted there is written whole (`<operator-home>\...`). |
| Step 7 | Files git reports that no list holds (162 on the day: an archive folder of 569 files, 16 `.picture_text.json`, six leftovers) are set aside before step 10 with a manifest of hashes and put back after the install (the archive and the photo-check files) or left aside (the leftovers), as the lander did by hand in the first window. |
| Step 10 | `files git still reports` is the count of `data\host` (corrected above). |
| Step 11, the whole window | The workstation that holds the SSH session is also the machine that hosts the VM, and on a loss of mains it goes to standby within three minutes and then hibernates, by design. The suite is then frozen with the VM and continues when mains is back (the rehearsal of 15 December took 23.5 hours that way), but the SSH session is lost and production stays stopped for all that time. Open the window only with the workstation on mains, and if the session is lost read the System log (`Kernel-Power` 105, 506, 42) first. A session that is opened again has none of the old one's environment: set the library path of the row above again before any line that starts Python. |
| Step 8 | The managed backup had made no snapshot since 31 October on the day of the first window. The condition "a verified backup from after the last change" was not met then; it is the operator's to meet before the second. |

### The rehearsal in a copy of production's tree (2026-12-15 to 17): passed on the final commit

The rehearsal tree was given what production's tree holds at step 11 (see "The first window", the table's first
row): 2,677 files of `output\` (4.7 GB), production's `assets\`, `cache\`, music audio and fonts, `data\host` as
step 10 left it (85 files), and the copy of the database from the first window. Production was only read. Before
each run every file under `output\`, `assets\`, `data\music\`, `data\host` and `fonts\` was hashed, with the
database and the `.env` copy, and compared afterwards.

| Run | Commit | Result | Compared afterwards |
|---|---|---|---|
| 7 | `ac02fe27` (round 10) | `4 failed, 16156 passed, 33 skipped, 2 xfailed` in 7:16:07 | 3,246 files: 0 gone, 0 new, 0 changed; database and `.env` copy unchanged |
| 8b | `116a82ce` (rounds 10 to 14 and these notes) | **`16167 passed, 37 skipped, 2 xfailed` in 7:18:26, exit 0** | 3,243 files: 0 gone, 0 new, 0 changed; database and `.env` copy unchanged; no "REAL STATE CHANGED" line |

- **Run 7's four failures were the copy's, not the release's.** The copy step had brought in four files that
  production's old commit tracks and the release deletes (a LUT, a duplicate corrections file, a font and its
  licence); four tests assert they are gone. On production the update's checkout removes them, and the same four
  tests passed in the first window. The copy now leaves out every file the old commit tracks and the release does
  not, and `git status` in the rehearsal tree is empty. A first start of run 8 was stopped after eight minutes: the
  new SSH session had no FriBiDi on its path (`raqm False`). Run 8b refuses to start unless `raqm` is `True`.
- **The three tests that failed in the window** ran against the same real files that failed them there (22 music
  tracks under `data\music\`, the Richat photo): the cost test passed, and the two chapter-count tests are the two
  `xfailed`, as round 10 decided.
- **The 37 skips** are the 33 of run 7 and four tests of rounds 11 to 13 about folders reached through a link, which
  skip on this VM with "this session cannot follow a link it made" (the behaviour round 9 found: no file is
  reachable through such a link there). They run on CI's Windows job and on the workstation.
- **Production during the runs:** `HEAD` unchanged, scheduler paused, `output\`, `assets\` and music unchanged by
  size and time over run 8b; over run 7 five files under `assets\` were rewritten by production's own photo fetch
  (`pipeline.log`, 16 December 09:15 UTC).
- **Not the same as the window:** the rehearsal ran beside an older copy of `.env` (the suite reads neither, and
  says so in its settings line), in its own virtual environment, and under the daily account.

### The second and third windows (2026-12-17): a full disk, then the release installed

**The second window failed on a full disk.** It was opened on `c6c084f2` at 06:15 UTC. Steps 9 to 11a ran as
written (591 files set aside, step 10 clean, the database copied). The suite was clean at 60% (08:05 UTC); at
08:58 it stood at 77% with 11 failed and 12 errors, the first of them at 66%, and the drive had 0.26 GB free of the
13.0 GB it had at 06:17 (7 MB at 09:02). A failed test means a roll-back whatever comes after, and the roll-back
itself needs room, so with the operator's word the lander freed 2.85 GB (the rehearsal's virtual environment and
its copies of `cache\` and `tools\`) and stopped the suite's own processes at 09:04. The update went back to
`<previous-commit>` by itself (`ready <previous-commit>`, `update: exit 1`) and the promotion restarted the old
version at 09:05. Production was stopped for 2 h 50 min. Section 9, "The update failed", was followed: 591 files
back with every hash checked, production's 51 files back, the four old package versions read back, 0 usage rows.
Of 3,156 files under `output\`, `assets\` and `data\music\`, none was gone or new and five had changed, all five
files the update's checkout rewrites. The suite was stopped before its report, so **which tests failed is not
recorded**; that the full disk failed them is an inference.

**What filled the disk.** Measured afterwards:

| Candidate | Reading | Verdict |
|---|---|---|
| Files created or written during the window | 3.7 GB under the profile, 3.4 GB of it the suite's temporary files; elsewhere only the event logs, which are of fixed size | Accounts for 3.7 of the 13 GB |
| The page file | 12.3 GB allocated since the boot of 14 December; peak use since then 2.2 GB (elevated read) | Ruled out: it did not grow, and memory was never short (32 GB, fixed) |
| Shadow copies of `C:` | 8.48 GB used, 8.96 GB allocated, 9.86 GB at most (10% of the drive); four snapshots, taken at 07:00 and 19:00 UTC; the one of 07:00 fell 43 minutes into the window | The only consumer of that size left |

About 9.3 GB of the 13 GB is in no file, and shadow-copy storage is what remains: after a snapshot every block the
suite overwrites is first copied there. This is by elimination; nobody read the storage before the second window.
It fits the rehearsal, which ran between two snapshots (21:56 to 05:14 UTC) and used 4.6 GB, and it fits the third
window below.

**The third window installed the release.** Before it the stopped suite's temporary folders (3.4 GB) and the
rehearsal tree (6.5 GB, with the operator's word) were removed: 13.1 GB free, and no rehearsal can run on the VM as
it is. The elevated check read the shadow storage first (8.53 GB used, 8.96 GB allocated). The window was opened at
09:31 UTC, between the snapshots of 07:00 and 19:00.

| Step | Result |
|---|---|
| 9 | `Pipeline stopped.` 09:31:22 UTC |
| Set aside, 10 | 591 files aside, 0 not as in the manifest; 0 tracked files modified, 85 files under `data\host`, 51 originals kept, 0 collisions |
| 11a | The first start refused itself: `PIP_NO_INDEX` and `PIP_FIND_LINKS` were still set in the session from the second window (step 11b removes only `PYTEST_ADDOPTS`). Nothing had been created. Cleared, started again: database copied, integrity ok, 45 runs, 20 bookings |
| 11b | **`16167 passed, 37 skipped, 2 xfailed` in 7:25:34**, `ready c6c084f2...` at 16:58:29 UTC, `update: exit 0`; no "REAL STATE CHANGED" line |
| Disk | 12.7 GB free after the checkout and the packages, 7.5 GB at the lowest (read every 10 minutes) |
| 12 | The new worker's first log line at 16:58:48 UTC; stopped for 7 h 27 min in all. The elevated window's own lines (`new worker recorded`, the probe) are the operator's to read |
| Section 7 | Health check exit 0, `Overall: READY` (Azure Speech still rejects its key: a note on this version); 0 usage rows; 0 files written that git does not track; version `c6c084f2`, 0 tracked files modified; all 51 files under `data\host`; `scheduler_paused` true; integrity ok; no pending approval, no open booking; the start-up log 72 lines with no traceback, error or warning; `recheck_pd_bases.py` exit 0 with `Checked 0` (no stored record of that kind) |
| First start | As rehearsed: topics 30 to 39 (15 queued), five new tables, 88 ledger rows, music records for 34 earlier runs |
| Files back | The archive folder (569 files) and the 16 `.picture_text.json` back with every hash checked; the six leftovers stay in `$HOME\relic-stage\kept` |

**What a later window does differently** (each line overrides the step it names).

| Step | Difference |
|---|---|
| Section 3, step 4 | Free space is not judged by the suite's files alone. The elevated check of step 8 also runs `vssadmin list shadowstorage` and `vssadmin list shadows`: what the storage may still take (its maximum less what is allocated) comes off the free space, and the window is opened just after a snapshot so that none falls inside it. 13 GB free was not enough with a snapshot inside the window; 13 GB with 0.9 GB left to the storage and no snapshot inside left 7.5 GB. |
| Step 11a | In a session that ran step 11 before, clear the two `PIP_` variables first (`Remove-Item Env:PIP_NO_INDEX, Env:PIP_FIND_LINKS`). |
| Step 11b | `PYTEST_ADDOPTS` also carries `-vv`: with the script's `-q` the suite then prints each test's name and result as it finishes, so a failure is named even when the run is stopped before its report. The tests that start a pytest of their own pass with it (144 passed on the workstation), and the third window ran with it. |
| Step 11c | Free space is read every 10 minutes beside the progress, with a floor (5 GB) at which the lander looks at once. |
| Section 9 | The suite's temporary folder on this VM is `%TEMP%\pytest-of-unknown`, not `pytest-of-<user>`. After a stopped or failed suite remove the folders of that run before the next attempt (3.4 GB after the second window). |

### Round 5 (2026-12-12): the third fixes review, and what the suite wrote

On the workstation; nothing on production, no `.env` read, never the whole suite, at most two test workers.

**What the suite wrote, measured.** A scratch checkout of `d136040e` with a marker database in
`data\pipeline.db`, made by `<previous-commit>`'s own code from its own topic bank (30 topics, 13 tables, no
usage rows). A measuring hook logged every database connection and every write inside the checkout with the test
that made it; the checkout was hashed file by file before and after. The set: the 120 test files that name the
code paths which open a database without a path or record usage (3,189 tests, about a fifth of the suite), two
workers.

| | Before (`d136040e`) | After (this round) |
|---|---|---|
| Result | `3187 passed, 2 skipped` | `3187 passed, 2 skipped` |
| Tests that opened `data\pipeline.db` | 31, in 11 files (`test_free_llm`, `test_groq`, `test_illustration_tier_2026_11_02`, `test_music`, `test_qf08_voice_pcm_seed`, `test_qf127_voice_licence_gate`, `test_qf33_content_id_music`, `test_qf99_text_calls_send_thinking`, `test_rc_llmfail_2026_12_07`, `test_voice_chain`, `test_voice_config`) | None |
| `data\pipeline.db` | 122,880 bytes to 200,704: four new tables (`content_ledger`, `music_selections`, `queue_undo`, `telegram_cards`), new columns in `topics`, `media_usage` and `llm_usage`; 9 topics added (30 to 39, all queued), hook and hashtags rewritten on all 30 old ones; 26 `media_usage` rows (13 ElevenLabs, 5 Azure and 1 edge-tts voice takes; 7 Eleven Music scores, 1.94 USD in all, 1.25 USD the largest), 3 `llm_usage` rows (Groq, no cost); no row with a run id | Identical: the same SHA-256, size and modification time |
| Other files written in the checkout | `cache\picture_fit.json` (one test), a lock under `cache\publication_locks` (the photo-signature cache's), `cache\font_instances\<hash>\` (instanced fonts and their licence files), a temporary file under `cache\privacy` made and removed | `cache\font_instances\<hash>\` and the temporary file under `cache\privacy`, nothing else |
| `logs\`, `data\host\`, `output\`, `assets\` | Nothing written | Nothing written |

Not measured: the other four fifths of the suite, and child processes (the hook sees one process; the
file-by-file hashes see everything, and showed nothing more). The third rehearsal is the full run.

**What was changed.**

| What | How it was checked |
|---|---|
| A test's database, verdict caches and adopted writing rules are its own (`tests/conftest.py`, `no_repo_writes`); the real database, `logs\`, `data\host\` and `.env` are refused to a test and checked at the session's end (`tests/real_state.py`) | The table above. `tests/test_real_state_guard.py` (34 tests): every way of naming the real database is refused and recorded; a row written by a child process, a database that appears, rows left in the write-ahead log, and a change of `data\host` or `.env` are each seen by the session's comparison. With the redirect alone taken out, `tests/test_groq.py` fails at once and names `data/pipeline.db` and the code that reached for it; the file is not touched |
| The owned-jobs test that failed in the rehearsal: its quick job's limit is 300 s, not 2 s | Five runs; `kill_tree` broken three ways, each caught by a new test of its fallback, its honest `False` and the "NOT stopped" outcome |
| Six tests in five files that could fail from load alone (a 1.5 s lock holder, two 2 s polls, a 4 s poll, a 150 ms timer, a 0.5 s bound) | Each still fails on its defect where that was tried: the lock's wait ignored, a held edit sent alongside instead of after, the report saved without a retry. Not tried: the drain test (a simple break of its wait did not fail it, before or after), the regex bound, the daemon's poll |
| 37 other short waits widened (29 from 5 s to 60 s) | All positive waits: reached only on a defect. The 22 touched test files five times, two workers: `719 passed` each time |
| The four new blocks of this document (step 8's checks, the copy before the suite, the listing after it, section 8 item 7) and the one for the third rehearsal | All 30 blocks parse under Windows PowerShell 5.1.26100. The four were run there on a made-up tree: the copy block copied the database and refused a second run; the listing block printed nothing for an untouched tree, and for made-up writes printed the two usage rows, the changed row counts, and `data\host\...` and `.env` as written outside `cache\` |

### Round 6 (2026-12-12): the suite no longer reads `.env`; the fourth fixes review

**The change.** `src/config.py` does not read the `.env` file that the variable `RELIC_IGNORE_ENV_FILE` names
(`env_file_ignored`, `read_env_file`); `tests/conftest.py` sets it to the tree's own `.env` before the
application is first imported, so the pytest process, its xdist workers and every child process a test starts
(they inherit the variable) take no setting from that file, and nothing of it is put into the process
environment for a child to inherit. The variable is inert unless it names exactly the file about to be read
(a child process given an application root of its own still reads that root's `.env`, which is how the tests of
`.env` loading and of the reconcile tool keep working on temporary files); it cannot be set from an `.env` file;
nothing but the tests sets it. The session stops at once if a setting was taken from the file all the same, the
test process refuses to open the tree's `.env` (to read it too), and the run prints where its settings came from
beside its summary. Tests: `tests/test_env_file_not_read.py`.

**The proof (workstation, a scratch checkout, a made-up `.env` beside it).** `tests/made_up_env.py` writes a
`.env` that sets every name of `.env.example`, commented or not (209 names, `FONT_SIZE` among them, and the
one older name the code still reads), to a value of the right type that is not the template's. No value in it
comes from any real `.env`. The same test files, 2 workers, before the change (`3cee924c`) and after it:

| Test files | Before: beside the made-up `.env` | After: beside the made-up `.env` |
|---|---|---|
| The 22 test files that failed in the second rehearsal | **90 failed and 5 errors**, in 20 of the 22 | all pass |
| `tests/test_settings_inventory.py`, `tests/test_env_reconcile.py`, `tests/test_env_sync_repeated_2026_10_28.py`, `tests/test_qf51_config_drift.py`, `tests/test_voice_config.py`, `tests/test_real_state_guard.py` | 1 failed (`tests/test_voice_config.py`) | all pass |
| 46 other test files (captions, covers, cards, the bot, the daemon, providers, voice, maintenance, the lint ratchet, the board) | not run | all pass |
| In all | 28 files: `91 failed, 1056 passed, 5 errors in 1500.97s` | 74 files: `2360 passed, 6 skipped in 3958.30s`, and the line `settings: the code's defaults; .env was not read (present); set in the real environment: none` |

- "Before" ran beside the made-up file in its importable form (`--importable`: `FONT_NAME` keeps the one face the
  code accepts, or nothing could be imported at all); "after" ran beside the harsher file without that
  allowance, in which any process that read the file would have stopped at its first import of the composer.
- Two of the 22 did not fail before with these made-up values: `tests/test_lane_c_cycle4_line_rule.py` (it does
  fail with a `.env` of the one line `FONT_SIZE` at the code's former default: in that run 72 tests failed, the
  rehearsal's 71 caption failures by name and one of `tests/test_brand_system_r4.py`) and
  `tests/test_qf136_r3_sweep.py` (not reproduced; "The second rehearsal" above).
- `tests/test_brand_system_r4.py`: five errors before (its child ran into the 25 minutes), five passes after.
- The tests of `.env` loading and of the reconcile tool, which write their own `.env` in a temporary folder,
  pass unchanged in both columns.
- The new and changed test files (`tests/test_env_file_not_read.py`, `tests/test_real_state_guard.py`,
  `tests/test_qf10b_old_master_note.py`) passed five times in a row, 2 workers.

**What this proof does not show.** The made-up values are not production's, so "after" shows that the file is
not read, not that production's values are harmless; the third rehearsal, beside the copy, is the run that
shows it on the VM (section 0). The whole suite was not run on the workstation. The CI change (the suite beside
the made-up `.env`, on Linux and in the Windows job) has not run: nothing was pushed in this round. A test
that starts a child process with an environment it builds itself, without the variable, and with the tree as
the child's application root, would let that child read the file again; none of the 74 files run does (the
harsher made-up file would have stopped such a child at import); the other test files were searched for such
environments, not run (the one found that drops every `RELIC_` variable, `tests/test_qf70_stale_review.py`,
gives its child a temporary root of its own); CI's run beside the made-up file is the standing check.

**What still depends on the machine after round 6** is listed in appendix A, step 11, last item.

**The fourth fixes review** (`FRFIX4-REVIEW.md`), finding by finding:

| Finding | What was done | Checked how |
|---|---|---|
| D1: the after-check listed every file the update's checkout rewrote | "What the suite wrote" (section 7) leaves out the files git tracks, by `git ls-files`, and reads `data\host` only if step 10's move left it there | Run under Windows PowerShell 5.1 on a made-up tree **where a checkout happened between the two notes** (two commits, the second rewriting one tracked file, deleting one and adding one): a clean run printed `usage rows written while the suite ran: 0` and `... outside cache\: 0`, with the instanced font under `cache\` counted and the rewritten tracked files not listed; a run with a made-up usage row, a new untracked photo and a changed file under `data\host` printed the row and both files; a failed window (the tree back on the old commit) printed 0 and 0. A file the restarted worker wrote after the end note was not counted |
| D2: the release's `.env` blocks could not be told from older ones | Section 8, item 7 prints each block's comment line, which carries its UTC stamp and no value, and the backups; only stamps after the install count | Run on a made-up file with one block stamped before and one after: both lines printed with their line numbers, and the one backup |
| D3: stale block references in step 11 | Step 11 is three named blocks (11a the copy, 11b the update, 11c while it runs); every reference names one of them | Read through; every `11a`, `11b`, `11c` in the document resolves |
| D4: the order on a failed window | Section 9 puts production's files back first, then the packages, then "What the suite wrote", then the log; sections 6 and 7 say the same order | Read through against `Update-ContentReleaseTree.ps1` |
| D5: a backup of `.env` "from section 5" | The sentence is gone; section 8, item 7 names the backups the reconcile tool itself writes | - |
| D6: no record of the window's suite output | Step 11b wraps the update in `Start-Transcript` to `before-suite\update.log`; step 4 checks, days before, that a transcript in that session records a program's output (superseded in round 7: a transcript keeps only the tail) | In a console window on the workstation the transcript held the program's lines, also with `$ErrorActionPreference = 'Stop'`; in a session whose output was redirected it did not. **UNVERIFIED** over SSH on the VM: step 4's last lines answer it |
| S1: a test's sleep counter counted other threads | `tests/test_qf10b_old_master_note.py`: only the test's own thread is counted, others sleep for real | The file five times, alone and beside others |
| S2: three guard tests would damage the real state if the guard were absent | `tests/test_real_state_guard.py`: each asserts that the guard recognises the path before the destructive call is made | The file five times |
| S3: the comparison saw a change of time as a change | `tests/real_state.py`: the database and its write-ahead log are compared by size and SHA-256; a log that is absent and one that is empty are the same | New tests |
| S4: paths the guard did not recognise | Paths are resolved (links, junctions, short names, extended-length prefixes) before they are compared; re-timing (`os.utime`) and hard links (`os.link`) of the real state are refused | New tests, among them a junction to the tree |
| S5: a development checkout whose own bot is running fails every session | `RELIC_TESTS_BESIDE_A_RUNNING_BOT`, set to that checkout's own path, turns the session's comparison into a report; any other value does nothing, and a test that reaches the real state still fails. Never set it on production: step 4's listing shows it | New tests |
| S6: the guard's cost | A file that is only read is answered by its name alone unless that name could be the database's or a `.env` file's | New test; the gain on a full run was not measured |
| The eight reading notes | Section 13, last rows | Read through |

**PowerShell.** All 28 blocks of this document parse under Windows PowerShell 5.1.26100 with the
placeholders filled in: 0 errors. Run there on made-up trees in this round: 11a, "What the suite wrote" (three
cases above), the second block of step 7 (a tree with one changed tracked file in `keep.txt`, one untracked
`.webp` with a space in its name and one file under an `archive` folder: the two unlisted files were printed,
count 2), the block of section 8 item 7, and the transcript lines of step 4. Not run: the promotion, the update
script itself and anything on the VM.

**Removed in this round, because the suite no longer reads `.env`:** section 5's steps A and B and its list of
153 names; the session variables of step 11 and the `Remove-Item` line that cleared them; the `RELIC_ENVIRONMENT`
check of step 8. Kept: every `.env` line the release itself needs (section 5's table).

### Round 7 (2026-12-12): the fifth fixes review

On the workstation; nothing on production, no real `.env` opened, the bot not started, never the whole suite, at
most two test workers, one pytest session at a time.

**The review** (`FRFIX5-REVIEW.md`), finding by finding:

| Finding | What was done | Checked how |
|---|---|---|
| F1: the render fixture's 25-minute limit is too close to the VM's ordinary time | `tests/test_brand_system_r4.py`: the limit is `OBSERVATION_LIMIT`, 3,600 s. The arithmetic: CI takes 752 s for the observation and 558 s for the block-form render (`.github/ci_shard_timings.json`); the VM runs the suite about 1.6 times slower than CI (433 minutes on 4 workers against 1,092 worker-minutes), so about 1,200 s and 900 s there, of the 1,500 allowed before. A failed render is now written to the cache file beside the lock, so each worker waiting on the lock, and each later test, fails at once with the first failure's words instead of running the render again. What the tests assert of the render is unchanged | Three new tests: a failed render is recorded and not run again (one run for four readers); a made one is read by everyone after; the limit is at least twice 1.6 times the slowest time in CI's own record. The whole file once: `139 passed` in 32 minutes on the workstation with two workers; the observation took 755 s and the block-form render 700 s there |
| F1, the same arithmetic for every other test-started child | Every fixed `timeout=` a test can reach (its own function, the helpers of its file it calls, the fixtures it names) was set against 1.6 times that test's time in CI's record, by script: 2,481 timed tests, 535 files. A limit is at risk when it is under twice that estimate | Four hits. Two are the limit above (est. 1,203 s and 893 s against 1,500). The other two are not at risk on reading: `tests/test_qf108_splice_grade.py:161` and `tests/test_qf10b_old_master_note.py:103` each give 60 s to one ffmpeg call that writes three seconds of a sine tone, inside tests whose 33 s and 30 s (53 s and 48 s estimated) are spent rendering in-process. The other long limits have room: `tests/test_qf20_neighbour_layout.py:62` 1,200 s against 84 s in CI (134 s estimated); `tests/test_qf136_r3_sweep.py:195` 1,800 s for a 32 s test; `scripts/goldens.py:78` 900 s a render, in a test of 307 s in all (490 s estimated). `tests/test_freeze_board_c3.py:200` (1,500 s) has no time in CI's record: it runs only beside the development checkout's recorded run and is skipped in CI, in the rehearsals and in the window. Nothing else was widened. Not covered: a test that CI skips has no time to judge by; waits that are not a `timeout=` number (round 5 dealt with the short polls) |
| F2: `tests/test_qf136_r3_sweep.py` | **Nothing changed in the test, by decision.** What a failure there means when the settings line reads `.env was not read`: "The third rehearsal" above. The product question: section 13, "After the release" | - |
| F3: a skipped `.env` was silent | `src/config.py` keeps the fact (`ENV_FILE_IGNORED`). `src/service_runtime.py` `configure()` raises `RelicIgnoreEnvFileSet` before the identity check, and `main.py` refuses `bot` and `daemon` before it (exit 2), each with `RELIC_IGNORE_ENV_FILE names this application's .env, so its settings were not read: nothing was started. ...`. The service entry point prints only an error's type (`scripts/service_runtime.py`), which is why the refusal has a type of its own: before, it would have read `ValueError`, like the identity mismatch. The test session, which is such a process by design and starts those entry points in-process on made-up state, puts the fact down for each test (`tests/conftest.py`, `entry_points_start_in_a_test`) after checking at its start that the application did report it | New tests: a child process keeps the fact for its own file only; `main.py bot` and `daemon` return 2, name the variable, never reach the identity check or the database; `configure()` refuses in-process; the real launcher script in a child, on a made-up root whose `.env` holds the expected bot's made-up token, reports `RelicIgnoreEnvFileSet` with the variable set and the plain `ValueError` of a mismatch without it. The eleven test files that start `main.py bot` or `daemon` in-process, among them `tests/test_rc_regenqueue.py` (it undoes its patches half-way, which the first form of the fixture did not survive: two failures, found by this run and corrected), pass |
| F4: a relative value matched in the application root | `src/config.py` `env_file_ignored`: a value that is not an absolute path names nothing (`os.path.isabs`) | New test with the working folder set to the folder that holds the file: `.env`, `./.env`, `.\.env`, `C:.env` and `sub/../.env` do nothing there; the absolute path still does. A child started in its root with `.env` reads its file |
| N1 to N5 (this document) | Section 13 has one row each | Below |
| The review's section 5: what CI no longer shows by a run (the whole suite with no `.env` at all) | Said in the workflow's comment (`.github/workflows/tests.yml`) | The tests that pin the workflow pass |

**The record of the window's suite (N1), tried on the workstation** under Windows PowerShell 5.1.26100, with a
stand-in of the update script that has its error handling (`$ErrorActionPreference = 'Stop'`, the same
`Invoke-Native`, the same `try`/`catch` and `exit 1`):

| What | Result |
|---|---|
| The stand-in called in place with its streams redirected (`& script *>&1 \| Tee-Object`), its "suite" writing one early line to standard error, then 3,000 lines | **Rolled back at the first standard-error line**: `Update failed: warning on stderr early`, exit 1, three lines in the file, none of the 3,000. The same when the "suite" itself would have passed. This is the form the review suggested trying; it must not be used in a window |
| The same stand-in through `cmd /c "powershell -NoProfile -File ... 2>&1" \| Tee-Object` | All 3,000 lines, both standard-error lines (the `REAL STATE CHANGED` stand-in among them) and the script's `ready` line in the file; exit 0, and exit 1 with the rollback's lines for a failing "suite" |
| Step 4's record check as printed | `exit 0`; `the record holds 12000 of 12000 lines and 2 of 2 error lines` |
| Step 11b as printed, in a scratch home, the stand-in running a real pytest (2 workers, two test files, 77 tests) in the worktree, one notice on standard error before it | `update.log`: 61 lines, from the script's first line through the notice, the 50 slowest tests, `77 passed`, the `ready` line and `update: exit 0`. `suite-junit.xml` written in `before-suite` by pytest from the forward-slash path. The end note written. `git status` in the tree: nothing new |
| Step 11b with no `stopped` in the flag (the script throws before its `try`) | The error's text in `update.log`, `update: exit 1`, the end note written all the same |
| Step 11a's listing | Clean session: passes (208 names read). With `FONT_SIZE` and `PYTEST_ADDOPTS` set: throws and names both |
| Section 9's end note from the flag | Written from the flag's time when it says `ready`; refuses a second time |
| The rehearsal's run block: its listing, `PYTEST_ADDOPTS` and `cmd` lines, with the workstation's interpreter, 2 workers and three test files (one of them starts pytest in a child) | `80 passed`, `exit 0 after 1 minutes`; `suite-junit.xml` (80 tests, 0 failures) and `suite.log` beside the tree; the reading lines of "The third rehearsal" print the junit line and the slowest tests |
| Every PowerShell block of this document | All 30 blocks parse under Windows PowerShell 5.1.26100 with the placeholders filled in: 0 errors |

Not run: any of it on the VM or over SSH (the third rehearsal is the first); the update script itself; the
promotion; a session dropped while the update's output goes through `Tee-Object`.

**N4, every reference corrected:** the run sheet's opening (rows 20 to 23 are section 7) and its rows 2, 3, 6,
12, 15, 16, 18, 25 and 26; step 4's "last line" and "last four lines" (now named parts of its second block) and
"the second line" (the `pip --version` line); `section 6 "First start"` in section 13 (section 7); plain
"step 11" for facts that are in appendix A (section 1, section 12 row 3d, section 13 row M1, the first
rehearsal's database row); 433 minutes is 7 h 13 min (section 3, section 14); section 8 item 7 no longer
presumes that a `FONT_SIZE` line was removed; "the line of step 4" in section 8; "the two lines after the pytest
line" and "the last line of the run block" in section 1; the `$HOME` note under the names table; section 12 rows
3a and 3b; section 13's rows for must-fix 3 and D6; the transcript's mentions in appendix A.

**Tests (workstation, 2 workers).** `python scripts/lint_ratchet.py check`: no new findings. 45 test files in one session (the touched files, `tests/test_real_state_guard.py`, `tests/test_qf48_apply_refused_in_production.py`, `tests/test_ui01f_repost.py`, `tests/test_rc_regenqueue.py`, the settings inventory, the two `.env` sync and reconcile files, the service-runtime and runtime files, the eleven files that start `main.py bot` or `daemon` in-process, the files that reload the configuration or undo their patches half-way, and the files that pin the workflow and the documents): `969 passed, 2 skipped`. `tests/test_env_file_not_read.py` and the three new tests of `tests/test_brand_system_r4.py` five times in a row: `38 passed` each time. The whole of `tests/test_brand_system_r4.py` once: above. The whole suite was not run.

### Round 8 (2026-12-12/13): CI was red on `530b0ace`; the sixth fixes review

On the workstation; nothing on production, no real `.env` opened, the bot not started, never the whole suite, at
most two test workers, one pytest session at a time. **Four files changed:** `tests/conftest.py`,
`tests/test_env_file_not_read.py`, `.github/workflows/tests.yml` and this document. No file under `src/`,
`scripts/` or `deployment/` and not `main.py`: the application is `530b0ace`'s.

**`530b0ace` is not a release commit, and its rehearsal on the VM does not count for the gate.** CI run
49058690599 on it failed in the Windows job (B1 below) and in eight Linux shards: 44 tests of 11 files, every
one with `pytest.UsageError: src.config does not say that <checkout>/.env was not read
(config.ENV_FILE_IGNORED)`. The third rehearsal (run sheet row 2; section 0, the gate) is to be run on the
commit of this round or a later one.

- **The mechanism.** pytest loads `tests/conftest.py` under the module name `conftest`. A test that writes
  `from tests.conftest import ...` inside its body (`tests/test_concurrency.py:150`,
  `tests/test_ui02_receipt_and_v2_card.py:442`, `tests/test_review_once_map_labels_2026_10_29.py:31`, and the
  tests of other files that call those helpers) makes Python execute the file a second time, under the name
  `tests.conftest`, in the middle of that test. Round 7 had put a stop at the file's top level that reads
  `config.ENV_FILE_IGNORED`, and round 7's per-test fixture puts exactly that flag down while a test runs: the
  second execution saw it down and raised. A failed import is not kept, so every later such test of the process
  failed too.
- **Why these tests and not others, and why round 7's gates did not show it.** It depends on what else the same
  process collected, not on threads, on the made-up `.env` or on the operating system. Three test files import
  `tests.conftest` at their own top level (`tests/test_env_file_not_read.py`, `tests/test_real_state_guard.py`,
  `tests/test_telegram_release_safety.py`): where one of them is collected by the process, the second
  execution happens at collection, before any fixture, passes, and is kept for the rest of the run. Round 7's
  gate sessions each held one of them; eight of CI's eighteen shards held such a test and none of the three
  files. Reproduced on the
  workstation with no `.env` at all: `tests/test_integrity_gates.py::test_a_reel_counts_its_music_track_once`
  and `tests/test_orchestrator.py::test_approval_button_uses_short_key` alone, `2 failed`; the first of them
  together with one test of `tests/test_env_file_not_read.py`, `2 passed`.
- **The fix, in the tests only.** The two stops of the session (nothing was taken from the checkout's `.env`;
  the application says it skipped it) moved from the file's top level into one function that
  `pytest_configure` calls: once a process, before any test or fixture, and never when the file is executed
  again under another name. What the session verifies once (the file was not read) no longer meets the flag the
  fixture clears for in-process entry points (what the application's refusal reads). The stop still works:
  with `src.config` imported before the conftest (`-p src.config`), the run ends with
  `ERROR: src.config does not say that ... was not read`.
- **Not changed, and said here:** the file is still executed twice in such a process (as it was before round 7); its
  three guards install once a process whatever the number of executions, and the second execution writes the
  same value to `RELIC_IGNORE_ENV_FILE` again.
- **The regression tests** (`tests/test_env_file_not_read.py`, the last two): a new pytest process under the
  suite's conftest, loaded as `conftest`, whose one test makes the import in its body; and a reading of the
  conftest's source (no stop at its top level; `pytest_configure` calls the function). Both fail on `530b0ace`,
  the first with CI's own message; both pass now.
- **B1 (CI's Windows job).** Its image has no FriBiDi library;
  `tests/test_env_file_not_read.py::test_bot_and_daemon_refuse_by_name_before_anything_else` imports `main`,
  whose `src.video_composer` measures a caption font at import. The job now leaves that test out beside the one
  it already left out for the same cause, and the comment says two. The one node id covers the test's three
  cases (collected with the option: 3 deselected). The Linux shards, the workstation and the VM run it. Because
  that step failed, the launcher adapter tests and both Pester steps did not run in CI on `530b0ace`: CI on the
  release commit is their first run since `2d1b50ac`.
- **D1 to D3** of the sixth fixes review: step 4 and section 7's start-up log row (the managed launcher shows
  `error_type: ValueError`, not the named refusal); section 9, "The SSH session dropped" (what to expect on step
  11b's route); step 11b (the in-session redirect can die inside its own rollback). D4 fell away: the release
  commit is rehearsed itself.
- **C1 to C3** are in section 13, "After the release". Nothing was changed for them.
- **The placeholder `<release-commit>`:** the names table and each of the four blocks that hold it bare now say
  that it is to be filled in.

**Checked (2 workers, one session at a time).** `python scripts/lint_ratchet.py check`: no new findings. Beside
a made-up `.env` (`tests/made_up_env.py`, 209 settings, removed afterwards), with CI's `--dist worksteal`,
three times each: the eleven files that failed in CI, in a session with none of the three files that hide the
fault (`test_ui02_receipt_and_v2_card`, `test_tg_g1_round3_2026_12_05`, `test_qf160_review_binding`,
`test_concurrency`, `test_orchestrator`, `test_qf42_credit_lines`, `test_integrity_gates`,
`test_b1209_l3_batch_slot`, `test_tg_g11_status_receipts`, `test_ops1_posting_status`,
`test_review_once_map_labels_2026_10_29`): `291 passed, 2 skipped` each time; the eleven files that start
`main.py bot` or `daemon` in-process with `test_env_file_not_read` and `test_real_state_guard`: `393 passed`
each time; the settings line read `.env was not read (present)`. The twelve test files that read the workflow
file, with `test_qf49_identifier_scrub`, `test_settings_inventory`, `test_qf137_photo_count_isolation`,
`test_qf111_runtime_never_writes_tracked`, `test_real_state_guard` and `test_telegram_release_safety`, no `.env`
beside them: `295 passed, 2 skipped`. All 30 `powershell` blocks of this
document parse under Windows PowerShell 5.1.26100.10248 with the placeholders filled in: 0 errors. Not run:
the whole suite, CI's own shard grouping, the Windows job, Pester; CI on this commit shows those.

## Appendix A. The window: reasons and history

Section 6 is the procedure. This appendix holds why each step is as it is and what was found on the way, under
the same step numbers. Nothing here needs doing.

### Step 9

- `-HandoffFlag` is required (`Promote-ContentRelease.ps1:29`). Give the full path of `relic-promote.flag` in the
  operator's SSH profile, because the elevated session may run under another account and `$HOME` would differ.
  It must be the same file the update script writes (`Update-ContentReleaseTree.ps1:31`).
- `-WaitMinutes 720`: the default is 60, and the suite alone takes hours (section 3 has the sum). If the wait
  ends first the script stops with "No ready signal; the pipeline stays stopped" and the stop file stays in
  place (`:115`); see section 9.
- Not with `-WhatIf` first: under `-WhatIf` the script's idle check cannot write its helper file and stops with
  "The idle check could not read the application database (exit 2)", which reads like a database fault and is
  not one.
- What it does: checks no run is producing; writes `control\Pipeline.stop`; waits up to 5 minutes for the
  managed task to stop; writes `stopped <time>` to the flag; then waits. While the stop file exists an installed
  deployer does nothing (`Invoke-ContentReleaseDeployer.ps1:150`).
- The execution policy read in the daily user's session is `RemoteSigned`, which lets a local unsigned script
  run. Whether the elevated window has the same effective policy is **UNVERIFIED** (step 4).

### Step 10

- This is the step the update script's own message prescribes (`Update-ContentReleaseTree.ps1:61`), applied to
  every file instead of only the colliding ones. `data\host` is gitignored and is where this release keeps the
  host's own state (step 7's table).
- Beside each pool record, storyboard and music library the block writes the note the application writes beside
  its own copies (`<copy>.shipped.json`, the SHA-256 of the committed file with CRLF read as LF;
  `src/host_state.py:112-129`). With the note, each run start names every such file whose committed version this
  release changes and production's copy therefore hides (`host_state.shipped_changed`, `:147-171`;
  `main.warn_shipped_changes`, `main.py:294`). Without it the application would take today's file as the start
  and say nothing. Expect that warning for the pool records and storyboards the release also changes; it is
  information, not an error. On the workstation the notes matched the application's own digest (section 14).
- It is done only with the pipeline stopped: the old code reads the tracked files in place and does not know
  `data\host`.
- Why `git status --porcelain --untracked-files=all` must print nothing. The suite fails at its end if any file
  git does not ignore differs between its start and its end (`tests/conftest.py`, `pytest_sessionfinish`), and it
  fails a test whose code touches such a file; a file that is already there, untracked and not ignored, is also
  what makes `git checkout` refuse. The step moves the pool records and fact sheets only. Anything else the line
  prints (an `archive\reset-*` folder that is not ignored, a file under `data\scripts` or `data\script_library`,
  a `*.jpeg` or `*.webp` beside the photos) is production's own and was not seen on the sample. An untracked
  file by itself does not fail the suite (only a change during the run does); an empty listing is the state the
  rehearsals ran in. Step 7's second block runs the same listing days before, so that a surprise is settled
  with production still running.

### Step 11: the suite runs in the production tree, beside production's database and `.env`

- The fact. Step 11 runs the release's whole test suite in `$HOME\relic-and-riddle`, as the operator's user. The
  application opens `data\pipeline.db` whenever a database is asked for without a path (`src/db.py:28`, `:126`),
  and code the tests call does exactly that: the voice, music, illustration and paid-fallback ledgers
  (`src/audio_engine.py:810`, `src/music.py:494`, `src/image_gen.py:289`, `src/free_llm.py:136`, `:330`,
  `src/groq.py:120`). **Up to and including `d136040e` the tests therefore opened and wrote the real database of
  whatever tree they ran in.** Measured on the workstation on 2026-12-12, in a scratch checkout of `d136040e`
  holding a database made by `<previous-commit>`'s code (30 topics, the old tables), with 120 test files (3,189
  tests, a fifth of the suite: the files that name the code paths above): 31 tests of 11 files opened it;
  afterwards it had the release's schema (four new tables, new columns), 39 topics instead of 30 with hook and
  hashtags rewritten on all 30 old ones, 26 made-up `media_usage` rows (19 voice takes and 7 Eleven Music scores,
  1.94 USD of music in all, up to 1.25 USD a row, none with a run id) and 3 `llm_usage` rows. Two of the caches
  under `cache\` that hold a run's verdicts were written too (`picture_fit.json`, the lock of
  `photo_signatures.json`). In a window that is the release's migration and topic-bank sync, and made-up spend in
  the real ledger, during the suite and before `ready`: also when the suite then fails and the old code
  restarts. The rehearsals on the VM ran in their own tree and wrote that tree's own `data\pipeline.db`;
  production's database was not touched by them (checked read-only on the VM on 2026-12-12).
- What the release does about the database, from the commit after `d136040e`: every database a test opens
  without a path is a new, empty one in that test's temporary folder (`tests/conftest.py`, `no_repo_writes`);
  the test process refuses any open of the tree's `data\pipeline.db` and its side files, and any write under
  `logs\` or `data\host\`, and fails the test that tried (`tests/real_state.py`, `real_state_untouched`); and at
  its end the session compares the real database and its write-ahead log (size and SHA-256), `data\host\` and
  `.env` (size and time) with what it found at its start and **fails the whole run** if one changed, with a
  block that begins `REAL STATE CHANGED` (`tests/conftest.py`, `pytest_sessionfinish`; a child process a test
  starts is seen only by this last check). The same 120 files on the same scratch tree after the change: no test
  opened the database, and it was byte for byte as before (section 14, round 5). The same fixture also gives
  each test its own verdict caches and its own, empty, copy of the host's adopted writing rules
  (`data\prompt_patches.json`), so a test neither reads nor adds to production's.
- **The same for `.env`, from round 6.** Up to round 5 the application read `<tree>\.env` whenever a test
  process imported it, put every line into the process environment, and every child process a test started
  inherited them: production's settings, and its credentials, reached the tests and their children. The second
  rehearsal, beside a copy of production's `.env`, failed 80 tests and errored in 5 that pass without the file
  (section 14 has the cause by setting name). Now `tests/conftest.py` names the tree's `.env` in
  `RELIC_IGNORE_ENV_FILE` before the application is first imported, `src/config.py` does not read the file so
  named (`env_file_ignored`, `read_env_file`), nothing of it enters the process environment, and the test
  process refuses to open it, to read it too (`tests/real_state.py`). The variable does nothing unless it is the
  absolute path of exactly the file about to be read (round 7: a relative `.env` no longer counts, whatever the
  working folder), cannot be set from an `.env` file, and is set by nothing but the tests, so the pipeline never
  has it. Should a process that starts the application ever have it all the same, naming its own `.env`, that
  is not silent (round 7): the process keeps the fact (`config.ENV_FILE_IGNORED`), and `main.py bot`,
  `main.py daemon` and the service entry point (`src/service_runtime.py`, `configure()`) refuse to start with
  `RELIC_IGNORE_ENV_FILE names this application's .env, so its settings were not read: nothing was started`
  (the service entry point prints only an error's type: `RelicIgnoreEnvFileSet`), where production would
  otherwise have stopped on a "bot identity mismatch" that points at the token. CI now runs the whole suite beside a made-up `.env` that sets every setting to a
  wild value (`tests/made_up_env.py`), so a test that takes a setting from the tree's `.env` again fails there.
  This is why sections 5 and 6 no longer ask for `.env` lines to be removed or hidden for the suite's sake.
- What the suite still writes in the tree, measured in the round-5 run: derived files under `cache\`
  (`cache\font_instances\<hash>\`: the caption and label fonts instanced from the shipped fonts, with their
  licence files, made when first needed; `cache\privacy\`: a temporary file made and removed), which the
  application re-creates when missing; and Python's own `__pycache__` folders. Nothing under `output\`,
  `assets\`, `logs\` or `data\` in that run. **The other four fifths of the suite were not measured this way**
  (the whole suite cannot be run on the workstation): the per-test and session checks above are what catch a
  test there, the third rehearsal is the full run that shows it before a window (section 14), and "What the
  suite wrote" in section 7 shows it after the window.
- What the suite still takes from the machine, after round 6: variables set in the session itself (step 4 and
  step 11a list them, the settings' own names included; the run names any setting among them in a line beside
  its summary), production's untracked files in
  `assets`, `data` and `output` (section 1), the two photos of step 8, the files under `tools\`, the machine's
  load, and the tree's caches.

### Step 11: the three blocks

- 11a. It copies `data\pipeline.db` and, if they exist, its `-wal` and `-shm` files (after a clean stop there
  are none, or an empty `-wal`), and prints each one's SHA-256 and size. With the pipeline stopped nothing is
  writing, so the copy is whole. `Copy-Item` and `Get-FileHash` open nothing through sqlite.
- 11b, the two `PIP_` lines make every pip call of the session read the staged wheels and nothing else. The
  script's own install already does (`Update-ContentReleaseTree.ps1:69-70`); its failure path does not
  (`:96-101`), and with these lines it reinstalls the old pins from the stage instead of from PyPI (rehearsed,
  section 14).
- 11b, the record. The script prints to the console only (`Update-ContentReleaseTree.ps1:91`), and after
  hours of output the pytest summary and a `REAL STATE CHANGED` block would exist in scrollback alone. Round 6
  wrapped the update in `Start-Transcript`. The fifth fixes review showed that this keeps only the tail: a
  transcript takes a program's output from the console's screen buffer when the command ends (26 of 200 lines
  kept with a 31-line buffer, the `REAL STATE CHANGED` block lost, nothing written while the program runs or if
  the session is killed). Round 7 keeps two records that do not pass through the console at all:
  - pytest's own file. `PYTEST_ADDOPTS` is read by pytest as more command-line options; the update script's
    pytest line (`:91`) is unchanged. `--junitxml` writes every test's result, time and failure text when the
    suite ends. The variable is inherited by the processes the tests start; the one test file that starts
    pytest itself removes every `PYTEST_` variable first (`tests/test_qf137_photo_count_isolation.py:79`), so no
    child writes the file. The path has forward slashes because pytest splits the variable like a POSIX command
    line and would drop backslashes.
  - every line as it is printed. The update runs in a child PowerShell; `cmd /c "... 2>&1"` joins its standard
    output and standard error into one stream at the level of the process, and `Tee-Object` in the operator's
    session writes each line to `before-suite\update.log` as it shows it. `REAL STATE CHANGED` is written to
    standard error by `tests/conftest.py` (`pytest_sessionfinish`), outside any test, so it is in this file and
    not in the junit file.
  - Why a child process and `cmd`, and not `& script 2>&1 | Tee-Object`: the update script sets
    `$ErrorActionPreference = 'Stop'`, and Windows PowerShell 5.1 turns a program's standard-error lines into
    error records as soon as the error stream is redirected inside the same PowerShell; the first such line
    then ends the script's `try` block and the install is rolled back. Reproduced on the workstation with a
    stand-in of the script (section 14, "Round 7"): redirected in place, a single early warning line on
    standard error rolled the stand-in back before its "suite" printed a line; through the child process and
    `cmd`, all 3,000 output lines, both error lines and the script's own `ready` line were in the file, and the
    exit code came back (0, and 1 for a failing stand-in).
  - Both files are in `$HOME\relic-stage\before-suite`, outside the production tree: the suite fails if a file
    git does not ignore appears in the tree during the run, and "What the suite wrote" would list it.
  - With its output going to a pipe and not to a console, Python holds back up to a few kilobytes of output
    until its buffer fills; pytest flushes as it prints progress, as the rehearsals' logs (written the same
    way, through a pipe) showed by advancing throughout.
- 11b, the end note is written the moment the script returns: the promotion restarts the pipeline within
  seconds of `ready`, and from then on the database and the logs change by the worker's own doing. Because the
  update is a child process, the note is written whatever the script does, also when it throws before its own
  `try` block (no `stopped` in the flag) and when the eight lines are given as one input; `update: exit ...`
  then says how it ended. If the session itself is lost, section 9 says how to write the note from the flag.
- The script is run from the second worktree, so it is not replaced under itself by the checkout.
- What it does, with the script's lines: refuses unless the flag says `stopped` (`:42`); checks production's
  files again (`:58-64`; after step 10 none is modified); checks out `<release-commit>` detached (`:65`);
  installs `requirements.lock` offline with every hash checked (`:68-71`); copies the model and checks its
  SHA-256 (`:84-88`); runs `pytest -q -p no:cacheprovider -n 4` (`:91`); writes `ready <release-commit>` (`:92`).
  If anything fails it returns the tree to `<previous-commit>`, reinstalls that commit's `requirements.txt`
  (from the stage, because of the two `PIP_` lines; the result is not checked by the script), writes
  `ready <previous-commit>` and exits 1. The promotion then restarts production on the old version **by itself,
  before the files of step 10 are back**: hence section 9, "The update failed", at once.
- The session. If it drops, the update stops where it was and no `ready` is written. The first rehearsal's run
  outlived a closed session; why is not established, so it is not to be counted on. With the domain controllers
  down, a dropped session cannot be opened again (section 0).
- What is and is not shown before the window. On the VM the suite of `a4dd6caf` failed 8 tests without `.env`
  and 87 beside a copy of production's (section 14); all are corrected in the tests since. That the final
  commit passes there, beside the copy, is **UNVERIFIED** until the third rehearsal's result is in section 14:
  no window before (section 0). CI runs only a subset on Windows, and one test is deselected in CI's Windows
  job because the image lacks a FriBiDi DLL.
- History: up to round 5 this step had a fourth block, `$neutral`, that set session variables to hide `.env`
  lines from the suite, and section 5 had a names-only listing (steps A and B) to decide which. Both are gone
  with the round-6 change above; a session variable would now be the only way a setting could reach the suite,
  which is why step 4 and step 11a expect none. Round 6's `Start-Transcript` lines in 11b, and their check in
  step 4, are gone with round 7 (the record, above).

### Step 12

- The restart (`Promote-ContentRelease.ps1:120-134`). The worker record is written by the launcher, so `True`
  does not yet say that the application could be loaded (step 6). The task runs as a domain service account:
  with the domain controllers down its start is **UNVERIFIED** (section 0).
- Legacy tasks (`:136-138`, the function at `:50-70`): without `-KeepLegacyTasks` it exports and unregisters each
  of the two legacy interactive tasks that is present and `Disabled` (definitions kept under
  `rollback\legacy-tasks-<time>`); with the switch it leaves them registered and disabled and says so. A task
  that is not `Disabled` is left alone either way, with a warning.
- The probe: `scripts\runtime_probe.py --providers` once as `LAB\rr-pipeline$` through a one-time task, each
  check printed (`:140-167`). `-SkipProbe` leaves it out; `-PaidVoice` adds one short paid voice sample per
  provider and is not needed here. Whether registering that one-time task works from the elevated session today
  is **UNVERIFIED** (the identity is lab-managed; the block is unchanged since the copy earlier promotions used).
