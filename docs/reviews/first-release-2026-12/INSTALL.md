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

How this document is laid out: the run sheet below is the operator's front page; sections 0 to 9 are the
procedure; sections 10 to 14 are decisions, findings and the record of what was rehearsed; appendix A holds the
reasons and the history of the window's steps, which were taken out of section 6 so that the window can be
followed in one sitting.

## Run sheet (the operator's front page)

Every row is one step, in order, with where it is written out. Follow the rows; open the section for the
commands. The window itself is rows 12 to 23 and section 6, which holds commands and stop conditions only (the
reasons are in appendix A). A **stop** before row 13 costs nothing: production is still running.

**Before the window** (days before; nothing here stops production)

| # | Do | Where | Stop if |
|---|---|---|---|
| 1 | Both domain controllers up and expected to stay up | Section 0 | It cannot be confirmed |
| 2 | The third rehearsal's result is filled in: the final commit, beside the `.env` copy, 0 failed, no `REAL STATE CHANGED` | Section 14, "The third rehearsal"; the gate of section 0 | It still reads `RESULT PENDING`, or it failed |
| 3 | The release commit is the commit of that rehearsal, CI green, approved | Step 1 (section 4) | It is another commit |
| 4 | Build the stage, copy it to the VM | Step 2 | The wheel count or a hash differs |
| 5 | Fetch the commits, second worktree | Step 3 | `rev-parse` is not the commit |
| 6 | Read-only checks, the route check, the transcript check | Step 4 | Free space low; a `RELIC_`, `PIP_` or `PYTHON` variable set |
| 7 | Marine map files | Step 5 | `map files not as listed` is not 0 |
| 8 | FriBiDi in `ContentRuntime\bin` | Step 6 | `Test-Path` is not `True` |
| 9 | List production's own files, and every other file git reports | Step 7 | A file no list holds: settle it with the lander now |
| 10 | `.env`: add the two settings, fix or remove the Azure lines, set the voice id, rename the share-alike line | Section 5 | |
| 11 | The suite's pre-checks: two photos, script library line endings, ruff | Step 8, last block | A photo hash that is not listed; a count that is not 0 |

**The window**

| # | Do | Where | Stop if |
|---|---|---|---|
| 12 | Bot idle, nothing booked; verified backup; deployer `Disabled`; legacy tasks decided | Step 8 | Anything open or booked |
| 13 | Elevated: start the promotion (it stops the pipeline and waits) | Step 9 (section 6) | No `Pipeline stopped.` |
| 14 | SSH: move production's files to `data\host` | Step 10 | `tracked files still modified` is not 0 |
| 15 | SSH: copy the database, note the start | Step 11a | It throws; 0 files copied |
| 16 | SSH: the `PIP_` lines, the transcript, the update script and the end note, pasted as one | Step 11b | |
| 17 | **Touch nothing until it ends** (section 3 for how long). No `.env` edit, no database tool, session kept alive | Step 11c | The session drops: row 26 |
| 18 | Read the last line | Step 11, the table at its end | `ready <previous-commit>`: row 25 |
| 19 | The elevated window finishes by itself: new worker, probe | Step 12 | `new worker recorded: False`; a probe line not passed |
| 20 | Health check | Section 7, first block | Not `exit 0` |
| 21 | What the suite wrote: usage rows and files written during the suite | Section 7, second block | A usage row; a file outside `cache\` |
| 22 | The table of checks, and `recheck_pd_bases.py` | Section 7 | Exit 1: decide those photos before any run |
| 23 | The operator picks the first topic; the scheduler stays paused until he resumes it | Section 7 | |

**If it goes wrong**

| # | Case | Where |
|---|---|---|
| 24 | A stop condition of rows 1 to 12 | Do not open the window. Nothing has changed on production |
| 25 | The update failed (`ready <previous-commit>`): put the files back at once, check the four package versions, then "What the suite wrote", then read why in `before-suite\update.log` | Section 9, "The update failed" |
| 26 | The SSH session dropped: look for the running update first; never start a second one beside it | Section 9, "The SSH session dropped" |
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
   says 0 failed, no `REAL STATE CHANGED`, on the final commit, beside the `.env` copy.
2. `<release-commit>` is known, and is the commit that rehearsal ran (step 1).
3. `<operator-home>` is known: the full path of `$HOME` in the operator's SSH session.

If any of the three cannot be said, do not open the window.

Nothing in this procedure ships development's `.env`, database, usage counters, approvals or posting queue. Only
the operator reads or edits production's `.env` (section 5); the application itself may add missing settings to
it at its first start (section 5, last paragraphs). The release's tests do not read it (section 5).

Names used below:

| Name | Meaning |
|---|---|
| `<release-commit>` | The 40-character commit the operator approved for this release (passed CI and the development test) |
| `<previous-commit>` | `b85bf5ed3de5cf3b17c496b2bb998c9b028bdcad`, what production runs today (`v1.0.0-rc78-14-gb85bf5e`) |
| `$HOME\relic-and-riddle` | The application tree on the VM (`launch.json` `app_root`), "the production tree" |
| `$HOME\relic-stage` | The staging folder `Update-ContentReleaseTree.ps1` reads (its `-Stage` default) |
| `$HOME\relic-release` | A second worktree of the release, for its scripts (step 3) |
| `$HOME\relic-rehearsal` | A separate clone, environment and temporary folder for the rehearsal (section 1) |
| `$HOME\relic-promote.flag` | The hand-off flag both scripts use |
| `<operator-home>` | The full path of `$HOME` in the operator's SSH session, typed out for the elevated window |

`$HOME` must hold no space: the staged wheel folder is given to pip in a variable that splits on spaces (step 11).

## 1. Rehearsal before the window (no downtime)

Run the release's full test suite on the VM once, in its own folder, before any window is opened. The pipeline
stays as it is (running, scheduler paused). Whether to run it is the operator's decision; the reviewer recommends
it, because the suite has never run on the VM and the install is rolled back if it fails inside the window.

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
- Variables of the SSH session. A `RELIC_`, `PIP_` or `PYTHON` variable set in one session and not the other
  changes what runs (`RELIC_APP_ROOT` would point the rehearsal's configuration at the production tree,
  `src/config.py:25`). The run block below and step 4 list their names; expect none. Read on the VM on
  2026-12-12 (read-only): no `RELIC_*`, `PIP_*` or `PYTHON*` variable is set there at user or machine level, so
  a new session starts without one.
- **Production's database.** A rehearsal tree has no `data\pipeline.db` of production's. Up to and including
  `d136040e` the tests opened and wrote the database of the tree they ran in (step 11 has the fact and the
  figures): both rehearsals so far wrote their own tree's `data\pipeline.db`, and production's was not touched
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
  processes are gone; the two lines after the pytest line of the run block were not written, so the minutes are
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
| The suite's temporary files (`$HOME\relic-rehearsal\tmp`) | 3.9 GB | Measured on the VM for the full run of 2026-12-11/12; the last line of the run block prints the folder's size and the free space |
| **Total** | **about 8.2 GB: 1.5 GB for the stage and the release worktree, 6.7 GB for the rehearsal folder** | The 6.7 GB is the measured size of the whole rehearsal folder after the full run (repository, checkout, environment, `tools`, temporary files) |

  Stop if step 4 shows less than 9 GB free before a rehearsal: its folder alone grows to 6.7 GB.

**Build it (SSH session, no elevation).**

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
Get-ChildItem Env: | Where-Object { $_.Name -match '^(RELIC_|PIP_|PYTHON)' } | Select-Object Name    # expect no line
$env:PATH = 'C:\ProgramData\HNSHL\ContentRuntime\bin;' + $env:PATH
$started = Get-Date
& $r\venv\Scripts\python.exe -m pytest -q -p no:cacheprovider -n 4 --basetemp $r\tmp 2>&1 | Tee-Object -FilePath $r\suite.log
"exit $LASTEXITCODE after $([int]((Get-Date) - $started).TotalMinutes) minutes" | Tee-Object -FilePath $r\suite.log -Append
"{0:n1} GB under {1}" -f ((Get-ChildItem -LiteralPath $r -Recurse -File -Force | Measure-Object -Property Length -Sum).Sum / 1GB), $r
Get-PSDrive C | Select-Object Used, Free
```

- This is the window's command (`Update-ContentReleaseTree.ps1:91`) with the same `PATH` line (`:90`, which is
  also how the FriBiDi library of step 6 is found), plus
  `--basetemp` so the temporary files land in the rehearsal folder and can be measured and deleted.
- Expect the last pytest line to read `... passed, ... skipped` with no `failed` or `error`, and `exit 0`.
  Beside a `.env` copy, expect just above it the line
  `settings: the code's defaults; .env was not read (present); set in the real environment: none`.
- Note the minutes. Section 3 and the `-WaitMinutes` of step 9 are planned from this figure.
- If the third line prints a name, clear that variable first (`Remove-Item Env:<name>`) or use a new session:
  the window's run must not differ from this one by a session variable.
- If it fails: send the last 100 lines of `$HOME\relic-rehearsal\suite.log` to the lander. No window until the
  cause is understood.

**What it writes.** Only `$HOME\relic-rehearsal`, and pip's and pytest's usual files in the user's profile and
`%TEMP%`. It writes nothing into the production tree, its `.git`, its `.venv` or `ContentRuntime`. It reads from
the production tree: the repository (to clone), the path of the base Python, and the `tools` folder.

**Remove it** when the result is noted: `Remove-Item -Recurse -Force $HOME\relic-rehearsal`.

**UNVERIFIED:** these two blocks have not been run on the VM as written. Both ran on the workstation under
Windows PowerShell 5.1 against the scratch copy, the run block with two test files instead of the whole suite
(section 14); the copy of the whole `tools` folder was run there on a made-up folder only.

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
| First rehearsal, no `.env` | 433 (7 h 12 min) | 15,985 tests; 8 failed |
| Second rehearsal, beside the `.env` copy | 479 (7 h 59 min) | 87 failed and 5 errors, among them one child process that ran into its 25-minute limit |

Neither run had the real-state guard, which came after `a4dd6caf`. The guard makes the tests about a tenth
slower: measured on the workstation, 1,327 s to 1,461 s on 120 test files (the builder) and 177 s to 195 s on 13
(the fourth fixes review, which traced it to the hook normalising the path of every file a test opens). Round 6
no longer normalises a path that is only read, unless its name could be the database's or a `.env` file's;
what that gives back was not measured on a full run. So **plan on about 8 hours for the suite** (433 minutes
and a tenth: about 480), **7 to 9 hours as the range, and 8 to 10 hours for the whole stop** (stop, files,
install, suite, restart and probe: the rows above). The third rehearsal gives the figure for the final commit
(section 14). For comparison, CI run 48339159203 ran the same suite as 18 shard jobs of 16.8 to 32.3 minutes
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
about 5 GB free at step 9, and step 4 asks for 8. The VM had 18.9 GB free before the first rehearsal and 11.3 GB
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
Python 3.11's `pip` on the path, from a checkout at `<release-commit>`, in an empty folder for the output:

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

**Step 3. Bring the release's commits and scripts onto the VM (SSH session, no elevation).**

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
Get-ChildItem Env: | Where-Object { $_.Name -match '^(RELIC_|PIP_|PYTHON)' } | Select-Object Name    # names only; expect no line
Start-Transcript -Path $stage\transcript-check.log | Out-Null
& $python -c "print('native output reaches the transcript')"
Stop-Transcript | Out-Null
"the transcript holds a program's output: $([bool](Select-String -LiteralPath $stage\transcript-check.log -Pattern 'native output reaches the transcript' -Quiet))"    # expect True
```

- Expect Python 3.11.x (3.11.9 was read as the base interpreter); at least 8 GB free for the window, 9 GB if a
  rehearsal is still to be run (18.9 GB on 2026-12-11; 11.3 GB after the first rehearsal, its folder in place);
  131 wheels; both `exit 0` lines; the model hash of step 2.
- `freeze-before.txt` is the only exact record of production's packages as they are today. `<previous-commit>`'s
  `requirements.txt` is not a full lock: installing "the old pins" from the stage resolves what it does not pin
  to the versions staged on the day (the reviewer saw certifi, filelock and cachecontrol come out newer than
  today's). So after either way back the environment is close to today's, not equal to it; compare a later
  `pip freeze` with this file to see the difference.
- The last line lists the names of session variables that would change what Python, pip or the application do.
  Expect none. `RELIC_APP_ROOT` set for the user would point the rehearsal's configuration at the production
  tree (`src/config.py:25`); a `PIP_` variable would change every install. If one is listed, find where it is
  set before going on. None is set at user or machine level (read on 2026-12-12), so a name listed here was set
  in this session.
- The last four lines check that `Start-Transcript` in this SSH session records what a program prints: step 11
  keeps the update's whole output that way, in `before-suite\update.log`. Expect `True`. On `False` the log of
  step 11 would hold PowerShell's own lines only: tell the lander before the window, and in the window keep the
  console's own scrollback (raise the terminal's buffer first) as the record. **UNVERIFIED** on the VM; `True`
  on the workstation in a console window, `False` there in a session whose output was redirected (appendix A).
- The two `pip install --dry-run` lines install nothing. The first fails if a wheel of the release is missing,
  has the wrong hash or does not fit this Python; the second fails if the old pins could not be installed from
  the stage alone. `--dry-run` needs pip 23.1 or later; the VM's pip version is **UNVERIFIED** (the second line
  prints it). With an older pip, compare the count with 131 and rely on the rehearsal of section 1, which does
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

What still reaches the suite from outside the release is a variable set in the SSH session itself. Step 4 lists
the `RELIC_`, `PIP_` and `PYTHON` names; expect none. The run itself prints, beside its summary, the names of
any setting it found in the real environment (`settings: the code's defaults; .env was not read (present); set
in the real environment: none`).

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
"files git still reports: $(@(git status --porcelain --untracked-files=all).Count)"          # expect 0
```

- Nothing of production's is deleted: an untouched copy of each file goes to
  `$HOME\relic-stage\kept-original`, production's copy to `data\host`, and the tracked file back to the
  committed copy.
- **Expect** both last lines to end in `0`.
- A warning `data\host already holds ...`: a copy was there before this step and nothing was done for that
  file. Look at it before going on.
- **If the last line is not 0:** `git status --porcelain --untracked-files=all` lists the files. They are
  production's own and of a kind step 7 did not list (step 7's second block was there to find them before the
  window). Set each aside in `$HOME\relic-stage\kept` as the first block of this step does (put the names in
  `other.txt` and run that block again), until the line prints `0`. Go on; tell the lander which files they were.
- **Stop if** `tracked files still modified` is not `0` after that: do not start step 11. The way out is
  section 8, item 4 (files back), then item 5 with `<previous-commit>`.

**Step 11. SSH session: update the tree.** Three blocks, then hours of waiting.

*11a. Copy the database and note the time.* After step 10, before anything else:

```powershell
Set-Location $HOME\relic-and-riddle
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
- **Stop if** it throws, or copied 0 files.
- The copy is the state to compare with and the evidence if anything goes wrong. It is **not** to be copied
  back over a database the restarted pipeline has since written (section 8, item 6). It holds production's
  data: it stays in `$HOME\relic-stage` on the VM.

*11b. Run the update.* Paste the seven lines together, so each runs the moment the one before it returns:

```powershell
$keep = "$HOME\relic-stage\before-suite"
$env:PIP_NO_INDEX = '1'                                # every pip call of this session reads the stage only,
$env:PIP_FIND_LINKS = "$HOME\relic-stage\wheels"       # the script's own failure path included (section 9)
Start-Transcript -Path $keep\update.log | Out-Null     # the record of everything the update prints
& $HOME\relic-release\deployment\windows\Update-ContentReleaseTree.ps1 -Commit <release-commit>
Set-Content -LiteralPath $keep\suite-ended.txt -Value (Get-Date).ToUniversalTime().ToString('yyyy-MM-ddTHH:mm:ss') -Encoding ASCII
Stop-Transcript | Out-Null
```

- The script: refuses unless the flag says `stopped`; checks out `<release-commit>`; installs
  `requirements.lock` from the stage with every hash checked; copies the model; runs the whole suite
  (`pytest -q -p no:cacheprovider -n 4`); writes `ready <release-commit>`. On any failure it returns the tree
  to `<previous-commit>`, reinstalls that commit's packages from the stage, writes `ready <previous-commit>`
  and exits 1.
- Beside its summary at the end, the suite prints where its settings came from: expect
  `settings: the code's defaults; .env was not read (present); set in the real environment: none`. A name
  there is a variable of this session (step 4 listed them; expect none).

*11c. Touch nothing until it ends (section 3 for how long).*

- No edit of `.env`. No tool that opens `data\pipeline.db` for writing. Nothing written under `data\host`.
  The suite compares all three at its end with its start, and a change made by anyone fails the run. Reading
  is harmless; the backup task may run (it only reads the database).
- Do not run the "what the suite wrote" block of section 7 while the suite runs.
- Keep the SSH session alive (`ssh -o ServerAliveInterval=60`, a workstation that does not sleep).
- **If the session drops:** section 9, "The SSH session dropped". Do not start a second update.

*When it has ended,* read the last line the script printed (the whole output is in
`before-suite\update.log`):

| Last line | Then |
|---|---|
| `ready <release-commit>` | Step 12 is already under way in the elevated window |
| `ready <previous-commit>` | The install was rolled back and the old version restarts by itself. **Section 9, "The update failed", at once** |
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

- **Expect** `usage rows written while the suite ran: 0` and `... outside cache\: 0`. Both parts look only at
  the time between the two notes of step 11, when the pipeline was stopped: nothing but the update ran then, so
  the worker's own writes after the restart are not counted. Files git tracks are left out: the update's own
  checkout rewrites them inside that time (27 under `assets\` for this release).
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
| Start-up log | The pipeline's log for the new worker | The worker stays up; no traceback; no `not supported without libraqm`; no `FACT_RECORD_KEY is not set`; no `Map data missing`; at the first run, no `raqm text layout is unavailable`; the run-start warning about hidden committed files of step 10 is expected |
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

Use a new SSH session, with no `RELIC_`, `PIP_` or `PYTHON` variable set (the line of step 4 lists them): the
old suite must not inherit one. The old commit's tests are from before round 6 and do read production's `.env`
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
  that needs nothing new:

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

**Before the old code starts (before item 5), look for lines the release wrote into `.env`.** A `FONT_SIZE`
line the operator removed in section 5 is, when absent, the old code's own default (72). It does not stay absent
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
4. Read why it failed: `$HOME\relic-stage\before-suite\update.log` holds everything the update printed (for
   the suite, the pytest summary at its end; `Select-String -LiteralPath $HOME\relic-stage\before-suite\update.log -Pattern '^(FAILED|ERROR) ', 'REAL STATE CHANGED', ' failed', 'settings: '`).
   Send it to the lander. It holds test names and the text of failed assertions; since round 6 no value of
   `.env` reaches a test, so none should be in it, but read it through before it leaves the VM.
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
Do not start a second update beside a running one. Only when no such process is left and the flag still says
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
| 3a | Whether `Start-Transcript` in the operator's SSH session records a program's output (step 11 keeps the update's output that way) | Operator, SSH session | Step 4, last lines: `True` |
| 3b | A setting that reaches the suite as a variable of the session, not from `.env` | Operator, SSH session | Step 4 lists the names, expect none; the run names any it found beside its summary |
| 3c | Production's untracked files in `assets`, `data` and `output` under the suite | Operator | Only inside the window (step 11). The sample's files passed the 40 tree-walking test files and the one test that reads every `words.json` |
| 3d | That no test of the whole suite reaches the tree's real database, `data\host` or `.env`, and what the whole suite writes under `cache\`, `output\`, `assets\` and `logs\`. Measured for 120 of the suite's test files only (step 11) | Lander: the third rehearsal. Operator: the window | A full run of the final commit ends without `REAL STATE CHANGED` and without a test failing in `real_state_untouched`; in the rehearsal tree, `data\pipeline.db` does not exist afterwards and the files written outside `cache\` are listed. In the window: "What the suite wrote" (section 7) |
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
| M10 (head review) and the database rehearsal: the first start adds 9 topics and rewrites 30 | Handled: section 6 "First start", section 7 |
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
| Must-fix 3: session variables | Handled: the health check runs in a child process (section 7); step 4 and the rehearsal's run block list the names; step 11 sets none but the two `PIP_` lines |
| Must-fix 4: a step 2 line failed under Windows PowerShell 5.1 | Handled: step 2 |
| Must-fix 5: after step 6 the old suite runs with raqm | Handled: step 6, section 8 item 3 |
| Should-fix 1 to 8 | Handled: which copies go back (section 8, item 4); why the five fail (item 3); pytest's temporary folder (sections 3 and 9); `freeze-before.txt` (step 4); the music library (step 7); bookings gated on `pending` and `waiting` (section 8, item 1); "two test files" (section 1); one sentence in `docs/deployment.md` |
| Found on 2026-12-11 (lander): the lab's domain controllers stop about an hour after each start | A prerequisite: section 0. The cause was expired evaluation licences, re-armed that day (about 180 days, no re-arm left); what follows the 180 days is the lab's |
| Found by the rehearsal on the VM (2026-12-11/12): 8 tests fail there, any of which rolls an install back | Corrected after `a4dd6caf` (section 14, "The rehearsal on the VM"): six tests need ruff, a development tool production does not install, and now skip without it; two asserted a wall-clock bound a loaded machine missed, and now assert what happened instead. Not yet shown by a full run on the VM |
| B1 (third fixes review): the test that failed in the rehearsal could still fail from load | Corrected: its quick job has a 300 s limit (`tests/test_perf_owned_jobs.py:48`) |
| B2 (third fixes review): more tests, outside the corrected ones, could fail on the VM from load alone | Corrected, six tests in five files: each waits on what happens, or for a minute, not on a short clock (section 14, round 5). 37 other short waits of the same kind were widened (29 of five seconds to 60 s) |
| M1 (third fixes review): the suite wrote into the real database of the tree it runs in | **Corrected at the root** (step 11): a test's database is its own, the real one cannot be opened by a test, and the run fails if it changed. Step 11 also takes a copy first and lists afterwards what was written. Shown for 120 test files (3,189 tests) and by the guard's own tests; the whole suite: the third rehearsal (section 12, row 3d) |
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
| D6: no record of the window's suite output | Corrected: `Start-Transcript` to `before-suite\update.log` (step 11b); whether the SSH session records a program's output is checked in step 4 |
| S1 to S6 (fourth fixes review, tests) | Corrected in round 6 (section 14): the sleep counted on the test's own thread; a precondition before the three destructive calls; the database compared by size and SHA-256, its log hashed; paths resolved, re-timing and hard links refused; an escape for a development checkout whose bot is running (`RELIC_TESTS_BESIDE_A_RUNNING_BOT`, which step 4's listing would show and which does nothing unless it names the tree's own path); reads not normalised |
| The eight reading notes (fourth fixes review) | Handled: the full `git status` listing days before (step 7); "tell the lander" never waits (section 6, opening); a gate on pending results (section 0); step 8's title; the suite's length worked out once (section 3), the four package versions listed once (section 8, item 3), the template parsers gone with steps A and B; `before-suite` before a second attempt (section 9); the health check first (sections 6 and 7); the guard's tenth (section 3) |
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
| Duration | **433 minutes (7 h 12 min)** |
| Result | **Failed:** `8 failed, 15939 passed, 38 skipped`, exit 1. In a window this rolls the install back (`Update-ContentReleaseTree.ps1:91`) |
| The SSH session | Lost during the run: the session was closed from the workstation's end, the test processes kept running on the VM and the log kept advancing to the end. **Why the run survived is not established**, so it is not to be counted on: sections 1, 6 and 9 still say to keep the session open, and what to look at first if it drops |
| The database | The run wrote its own tree's `data\pipeline.db` (the tests of `a4dd6caf` open it; step 11). Production's database was not touched by it: checked read-only on the VM on 2026-12-12 |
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
absent, and production has photos; and fewer by six where ruff is installed. The number passed rises with the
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

### The third rehearsal: the final commit, beside the `.env` copy (to follow)

**RESULT PENDING - TO BE FILLED IN BY THE LANDER, NOT YET RUN.** No window before this is filled in with a pass
(section 0). Commit: `<the final commit of this branch; it is then <release-commit>>`; beside the copy of
production's `.env`: `<yes expected>`; duration: `<minutes; about 480 expected, section 3>`; result:
`<pass or fail, with the last pytest line; 0 failed and 0 errors expected>`; the settings line beside the
summary: `<"settings: the code's defaults; .env was not read (present); set in the real environment: none" expected>`;
skipped: `<number; 44 expected in a rehearsal tree without photos and without ruff>`; `REAL STATE CHANGED` in
the output: `<absent expected>`; a test failed in `real_state_untouched`: `<none expected; else its name and the
path it reached>`; `data\pipeline.db` in the rehearsal tree afterwards: `<absent expected>`; the `.env` copy
after the run: `<unchanged expected: same size and time as before it>`; files written in the rehearsal tree
outside `cache\` and `__pycache__`: `<none expected; else the list>`.

If it fails: the failing tests' names, and for each the setting name behind it if there is one, go here; no
value of the copy is written down anywhere. A failure that names a setting would mean round 6's change does not
hold on the VM, and is a blocker.

How to read the last four on the VM after the run (SSH session, read-only; `$started` is the time the run block
noted; in a new session set it first: `$started = (Get-Item $HOME\relic-rehearsal\suite.log).CreationTime`):

```powershell
$r = "$HOME\relic-rehearsal"
Test-Path -LiteralPath $r\tree\data\pipeline.db                    # expect False
Select-String -LiteralPath $r\suite.log -Pattern 'REAL STATE CHANGED', 'real_state_untouched', 'Real logs changed', 'settings: ' | Select-Object LineNumber, Line
Get-ChildItem -LiteralPath $r\tree -Force -Filter '.env*' | Select-Object Name, Length, LastWriteTime    # the copy: as it was put there
$skip = '\\(\.git|__pycache__|cache)\\'
Get-ChildItem -LiteralPath $r\tree -Recurse -File -Force | Where-Object { $_.LastWriteTime -ge $started -and $_.FullName -notmatch $skip } | ForEach-Object { $_.FullName.Substring("$r\tree".Length + 1) }
```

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
| D6: no record of the window's suite output | Step 11b wraps the update in `Start-Transcript` to `before-suite\update.log`; step 4 checks, days before, that a transcript in that session records a program's output | In a console window on the workstation the transcript held the program's lines, also with `$ErrorActionPreference = 'Stop'`; in a session whose output was redirected it did not. **UNVERIFIED** over SSH on the VM: step 4's last lines answer it |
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
  process refuses to open it, to read it too (`tests/real_state.py`). The variable does nothing unless it names
  exactly the file about to be read, cannot be set from an `.env` file, and is set by nothing but the tests, so
  the pipeline never has it. CI now runs the whole suite beside a made-up `.env` that sets every setting to a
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
- What the suite still takes from the machine, after round 6: variables set in the session itself (step 4 lists
  them; the run names any setting among them in a line beside its summary), production's untracked files in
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
- 11b, the transcript. The script prints to the console only (`Update-ContentReleaseTree.ps1:91`), and after
  hours of output the pytest summary and a `REAL STATE CHANGED` block would exist in scrollback alone.
  `Start-Transcript` keeps them in `before-suite\update.log`. Checked on the workstation under Windows
  PowerShell 5.1 in a console window, with a stand-in script that sets `$ErrorActionPreference = 'Stop'` as the
  update script does: the transcript held the child program's standard output and error, and the error output
  did not stop the script. In a session without a console (output redirected) the transcript held PowerShell's
  own lines only; whether the operator's SSH session behaves like the console is what step 4's last check
  answers on the VM.
- 11b, the end note is written the moment the script returns: the promotion restarts the pipeline within
  seconds of `ready`, and from then on the database and the logs change by the worker's own doing.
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
  which is why step 4 expects none.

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
