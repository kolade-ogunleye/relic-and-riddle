# First release: installing on production by the elevated procedure

The operator's procedure for the first release (the reviewed commit of `claude/first-release`). It uses the
elevated procedure (`deployment/windows/Promote-ContentRelease.ps1` and `Update-ContentReleaseTree.ps1`), not the
automatic deployer: production's tree is at `v1.0.0-rc78-14-gb85bf5e`, which is not a release tag, and the
deployer pauses on such a tree (`Invoke-ContentReleaseDeployer.ps1:176-177`).

Written from the scripts and `docs/deployment.md` as they are in this release. Nothing here was run on
production. A step marked **UNVERIFIED** could not be confirmed from the code; they are listed again in section 9.
Nothing in this procedure ships development's `.env`, database, usage counters, approvals or posting queue, and
no step asks anyone but the operator to read or edit production's `.env`.

Names used below:

| Name | Meaning |
|---|---|
| `<release-commit>` | The 40-character commit the operator approved for this release (passed CI and the development test) |
| `<previous-commit>` | `b85bf5ed3de5cf3b17c496b2bb998c9b028bdcad`, what production runs today (`v1.0.0-rc78-14-gb85bf5e`) |
| `$HOME\relic-and-riddle` | The application tree on the VM (`launch.json` `app_root`) |
| `$HOME\relic-stage` | The staging folder `Update-ContentReleaseTree.ps1` reads (its `-Stage` default) |
| `$HOME\relic-release` | A second worktree of the release, for its scripts (step 3) |
| `$HOME\relic-promote.flag` | The hand-off flag both scripts use |

## 1. Production today (checked read-only on 2026-12-11)

- Windows PowerShell 5.1 only, no PowerShell 7. Every command below is written for 5.1.
- 19.6 GB free of 98.6 GB.
- The scheduler is paused and there is no open booking.
- The tree is at `<previous-commit>` with 37 tracked files modified in place (asset credits and storyboards,
  fact sheets).
- `.env` (names only were read): no `FACT_RECORD_KEY`, no `TELEGRAM_CLEAN_CHAT`, no `FB_TEXT_POSTS`,
  `FB_PHOTO_CARDS` or `TIKTOK_POSTS`. `AZURE_SPEECH_KEY` is set, and Azure rejects it (HTTP 401 at the pre-flight
  health check). `ELEVENLABS_VOICE_ID` is set; its value is not known. `YOUTUBE_SHORTS` is set.
- `tools/geo` holds the 1:10m subunits and the 1:50m countries files and a relief folder. No marine file was seen.
- Not known: whether the automatic deployer is installed, and which launcher copy is in
  `C:\ProgramData\HNSHL\ContentRuntime\tools` (the daily user cannot read those folders or the tasks).

## 2. Time and space

| Part | Time | Basis |
|---|---|---|
| Staging on the workstation and copying to the VM (step 2) | 15 to 40 minutes | About 0.42 GB of git objects (`git rev-list --objects --disk-usage` over the range), 112 wheels, a 67 MB model; the wheels' total size is **UNVERIFIED** |
| Checks before the window (steps 3 to 6) | 30 minutes | Read-only commands |
| Stop (step 7) | Up to 5 minutes | `Promote-ContentRelease.ps1:69-71` |
| Checkout, hashed install, model (step 9) | 5 to 15 minutes | 112 wheels installed offline; **UNVERIFIED** on the VM |
| Test suite inside the window (step 9) | **3 to 6 hours (estimate)** | See below |
| Restart, legacy-task step and probe (step 10) | Up to 15 minutes | 4 minutes for a new worker, 10 for the probe (`Promote-ContentRelease.ps1:96,133`) |
| Checks after the install (section 5) | 30 to 60 minutes | Includes two downloads |

How the suite time was estimated: `Update-ContentReleaseTree.ps1:91` runs the whole suite with `-n 4` and no time
limit while the pipeline is stopped. CI run 48339159203 ran the same suite as 18 shards, each on `-n 4`; their
test steps add up to 351.6 minutes (5 h 52 min). One full run on the development workstation took 2 h 44 min. The
VM has 6 logical processors and has never run the full suite, so the real figure is **UNVERIFIED**; plan for 3 to
6 hours and set the wait to 12 hours. A long wait costs nothing: the promotion continues as soon as the update
writes `ready`.

Disk: the staged files, the second worktree (about 0.5 GB) and the new packages fit in the 19.6 GB free with
room to spare; the installed size of the new packages is **UNVERIFIED**. Check free space again in step 4.

## 3. Before the window: stage the release

Nothing in this section stops or changes the running pipeline.

**Step 1. Confirm the release commit (workstation).** `<release-commit>` passed the full suite in CI and the
development test, and the operator has approved it for install. Changes nothing.

**Step 2. Build the stage (workstation) and copy it to the VM.** From a checkout at `<release-commit>`:

```powershell
git branch -f release-stage <release-commit>
git bundle create rr-release.bundle b85bf5ed3de5cf3b17c496b2bb998c9b028bdcad..release-stage
pip download --require-hashes --no-deps --only-binary=:all: --platform win_amd64 --python-version 3.11 -d wheels -r requirements.lock
Get-FileHash tools\models\realesrgan_x4plus.onnx    # 1DD781A70B7E849B473BF8CDB801F8CF1ABFC42438DE313048227691A854A3D3
```

Copy `rr-release.bundle`, the `wheels` folder and `realesrgan_x4plus.onnx` to `$HOME\relic-stage` on the VM (the
names `Update-ContentReleaseTree.ps1:7-11,70,86` expects).

- Stage every wheel of `requirements.lock` (112 pins), not only "the wheels the release adds": production's
  packages are from before the lock, and the release adds or raises many (spaCy, skia-python, shapely, pyproj,
  scipy, uharfbuzz, fonttools, openai, pillow 13, pydantic, pytest). The install has no PyPI fallback: one missing
  or mismatched wheel stops the update and rolls it back (`Update-ContentReleaseTree.ps1:69-70`).
- The model is required even if production already has it: the script copies it from the stage every time
  (`:86`) and fails without it. How to build it is in `docs/upscaler.md`.
- That the VM's Python is 3.11 is **UNVERIFIED**: check it in step 4 before trusting the wheels.
- Changes: files in the operator's profile on the VM only. Verify: the three items are in `$HOME\relic-stage`.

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
  hand-off path. `scripts/fetch_marine.py`, `scripts/fetch_relief.py` and `scripts/recheck_pd_bases.py` exist
  only in the new tree; they are run after the install (section 5), from the application tree.
- Changes: git objects, one ref and one worktree record in the repository; about 0.5 GB in `$HOME\relic-release`.
  The running tree's files are not touched. Time: a few minutes.
- Verify: `git -C $HOME\relic-release rev-parse HEAD` prints `<release-commit>`; `git status` in
  `$HOME\relic-and-riddle` still shows `HEAD detached at b85bf5e` (or its branch) with the same 37 modified files.

**Step 4. Read-only checks on the VM (SSH session).**

```powershell
Set-Location $HOME\relic-and-riddle
.\.venv\Scripts\python.exe -V                                   # expect Python 3.11.x
Get-PSDrive C | Select-Object Used, Free
.\.venv\Scripts\python.exe -m pip install --dry-run --quiet --disable-pip-version-check --require-hashes --no-deps --only-binary=:all: --no-index --find-links $HOME\relic-stage\wheels -r $HOME\relic-release\requirements.lock
(Get-FileHash $HOME\relic-stage\realesrgan_x4plus.onnx).Hash    # 1DD781A7...A854A3D3 as in step 2
```

- The `pip install --dry-run` line installs nothing; it fails if a wheel is missing, has the wrong hash or does
  not fit this Python. It needs pip 23.1 or later; whether production's pip has `--dry-run` is **UNVERIFIED**
  (if it does not, compare the file count in `wheels` with the 112 pins instead).

**Step 5. List the files that would stop the install (SSH session, read-only).**

`Update-ContentReleaseTree.ps1:58-64` stops, and rolls back, when production changed a tracked file that the
release also changes and the two differ. `git checkout` also refuses when the release adds a file that already
exists untracked. Find both sets now:

```powershell
Set-Location $HOME\relic-and-riddle
$target = 'refs/remotes/stage/release'
$modified = git -c core.quotepath=false status --porcelain --untracked-files=no | ForEach-Object { $_.Substring(3) }
$changed = git -c core.quotepath=false diff --name-only HEAD $target
$collide = @($modified | Where-Object { $changed -contains $_ } | Where-Object { git diff --ignore-cr-at-eol $target -- $_ })
$added = git -c core.quotepath=false diff --name-only --diff-filter=A HEAD $target
$inTheWay = @($added | Where-Object { Test-Path -LiteralPath $_ })
"modified: $($modified.Count); stop the install: $($collide.Count); untracked in the way: $($inTheWay.Count)"
Set-Content -LiteralPath $HOME\relic-stage\collide.txt -Value $collide          # written even when empty
Set-Content -LiteralPath $HOME\relic-stage\in-the-way.txt -Value $inTheWay
```

- Expect `modified: 37`. Between `<previous-commit>` and the head this procedure was written against, the
  release changes 14 asset `credits.json` files, 13 `storyboard.json` files and 17 files under
  `data/fact_sheets`, and adds 82 files under `assets` and `data`, so some of the 37 will be in `collide.txt`.
- Read both lists. Every file in them is production's own state (photo reviews, approvals, rebuilt fact sheets).
  It is kept in step 8, never discarded.
- Changes: two text files in the stage. Verify: the counts printed.

**Step 6. Confirm production is idle, and take a backup.**

- In the production bot: the scheduler is paused, no review is open or approved and waiting, and nothing is
  booked. The promotion script itself refuses only while a run is `producing` (`Promote-ContentRelease.ps1:49,63`);
  it does not look at approved runs or bookings, so this check is the operator's.
- A verified backup snapshot exists from after the last change (`docs/deployment.md`, "Recovery and rollback";
  `docs/backup.md`). The backup runs under `LAB\rr-backup$`; how the operator triggers and verifies one today is
  **UNVERIFIED** here. The backup task must not be running when the window opens.

## 4. The `.env` changes (operator only, before the window)

Edit production's `.env` on the VM before step 7. The running process read `.env` when it started, so the edits
take effect at the restart in step 10. The code at `<previous-commit>` does not read `FACT_RECORD_KEY` or
`TELEGRAM_CLEAN_CHAT`, so adding them early changes nothing there. Note the lines you change (on the VM, kept
private) so a rollback can restore them.

| Setting | Change | Why |
|---|---|---|
| `FACT_RECORD_KEY` | Add: a random secret of at least 32 bytes, for example the output of `.\.venv\Scripts\python.exe -c "import secrets; print(secrets.token_urlsafe(48))"` | Production refuses to write a script without it and nothing publishes (`src/fact_evidence.py:161-166`, `src/config.py:1071-1079`, `src/record_signing.py:63`). Keep it: changing it later makes every signed record untrusted until re-checked |
| `TELEGRAM_CLEAN_CHAT` | Add `TELEGRAM_CLEAN_CHAT=true` | The default is `false` (`src/config.py:451`): without it production gets the legacy chat, which the device tests did not cover and whose Approve acts at once with no Undo window |
| `AZURE_SPEECH_KEY` / `AZURE_SPEECH_REGION` | Fix the key and region, or remove both lines | Azure answers HTTP 401 today. In this release a rejected Azure key is only a note while ElevenLabs can voice the run, but it blocks the run when ElevenLabs cannot (`src/ops.py:347-354`). On the old code it stopped the daily runs of 5 to 7 December |
| `ELEVENLABS_VOICE_ID` | Set to `Lw3t0NVPjUgkx9YLkoH0` | The narrator of `data/voice/voices.json`. Any other value fails every real run's pre-flight (`src/ops.py:241-242,247-252`, `src/narrator_manifest.py:50-67`). Set it explicitly rather than removing it: unset, this release uses the narrator, but the old code falls back to a different voice (`pNInz6obpgDQGcFmaJgB`), which matters after a rollback |
| `YOUTUBE_SHORTS` | Leave as the operator wants it; it is set today | The default changed from `false` to `true` (`src/config.py:185`); a set value wins either way. Production posted Shorts in October, so it is probably `true` |
| `FB_TEXT_POSTS`, `FB_PHOTO_CARDS`, `TIKTOK_POSTS` | Leave absent | They default to off (`src/config.py:541,548`, `tiktok_settings`); the new posting kinds stay off for the first release |

Two things to look at while the file is open (from the release review, minor): a `REEL_POST_TIMES` slot at 22:00
or later stops the application at import, even with TikTok off; and a `TELEGRAM_TOPIC_*` value that is not a
number does the same.

Verify: after step 10, the health check in section 5 passes. Whether the value of `ELEVENLABS_VOICE_ID` already
matches is **UNVERIFIED** (only the operator can read it).

## 5. The window

Two sessions on the VM: an **elevated** window for the promotion script and the operator's ordinary **SSH
session** for the update. The pipeline is down from step 7 until step 10, for the 3 to 6 hours of the suite.

**Step 7. Elevated window: stop the pipeline and wait.**

```powershell
& '<operator-home>\relic-release\deployment\windows\Promote-ContentRelease.ps1' -HandoffFlag '<operator-home>\relic-promote.flag' -WaitMinutes 720
```

- `-HandoffFlag` is required (`Promote-ContentRelease.ps1:25`). Give the full path of `relic-promote.flag` in the
  operator's SSH profile, because the elevated session may run under another account and `$HOME` would differ.
  It must be the same file the update script writes (`Update-ContentReleaseTree.ps1:31`).
- `-WaitMinutes 720`: the default is 60, and the suite alone takes hours. If the wait ends first the script
  stops with "No ready signal; the pipeline stays stopped" and the stop file stays in place (`:86`); see section 7.
- Optional first: the same line with `-WhatIf` runs the idle check and prints the rest without doing it.
- What it does now: checks no run is producing; writes `control\Pipeline.stop`; waits up to 5 minutes for the
  managed task to stop; writes `stopped <time>` to the flag; then waits. While the stop file exists an installed
  deployer does nothing (`Invoke-ContentReleaseDeployer.ps1:150`).
- Verify: the window prints `Pipeline stopped.` and `Waiting up to 720 min ...`. Leave it open.
- Whether the VM's execution policy lets the script run as written is **UNVERIFIED** (earlier promotions ran the
  same way).

**Step 8. SSH session: keep production's own files (only if step 5 listed any).**

```powershell
Set-Location $HOME\relic-and-riddle
foreach ($file in Get-Content $HOME\relic-stage\collide.txt) {
    $copy = Join-Path 'data\host' $file
    if (-not (Test-Path -LiteralPath $copy)) {
        New-Item -ItemType Directory -Force (Split-Path $copy) | Out-Null
        Copy-Item -LiteralPath $file -Destination $copy
    }
    git checkout -- $file
}
foreach ($file in Get-Content $HOME\relic-stage\in-the-way.txt) {
    $copy = Join-Path 'data\host' $file
    New-Item -ItemType Directory -Force (Split-Path $copy) | Out-Null
    if (-not (Test-Path -LiteralPath $copy)) { Move-Item -LiteralPath $file -Destination $copy } else { Write-Warning "kept in place, look at it: $file" }
}
```

- This is the step the update script's own message prescribes (`Update-ContentReleaseTree.ps1:61`,
  `docs/deployment.md`, "Promoting a release"): production's copy goes to `data\host\<same path>`, which is
  gitignored and which this release reads first (`src/host_state.py`); the tracked file goes back to the committed
  copy so the checkout can replace it. Nothing of production's is deleted.
- Do it only now, with the pipeline stopped: the old code reads the tracked files in place and does not know
  `data\host`.
- The modified files the release does not change are left alone; git keeps their local changes through the
  checkout.
- Verify: `git status --porcelain --untracked-files=no` lists 37 minus the number in `collide.txt`; each of those
  files exists under `data\host`.
- **UNVERIFIED:** that a copy placed by hand (without the `.shipped.json` note the application writes beside its
  own copies) is read exactly like one the application made; and that an untracked file moved to `data\host` is
  the right home for every kind of file in `in-the-way.txt`. Read that list before running the second loop.

**Step 9. SSH session: update the tree.**

```powershell
& $HOME\relic-release\deployment\windows\Update-ContentReleaseTree.ps1 -Commit <release-commit>
```

- Run it from the second worktree, so the script is not replaced under itself by the checkout.
- Keep this session alive for the whole run (for example `ssh -o ServerAliveInterval=60`, and a machine that
  does not sleep). If the session drops, the update stops where it was and no `ready` is written; see section 7.
- What it does, in order (`Update-ContentReleaseTree.ps1`): refuses unless the flag says `stopped` (`:42`);
  checks the files of step 5 again (`:58-64`); checks out `<release-commit>` detached (`:65`); installs
  `requirements.lock` offline with every hash checked (`:68-71`); copies the model and checks its SHA-256
  (`:84-88`); runs `pytest -q -p no:cacheprovider -n 4` (`:91`), 3 to 6 hours by the estimate; writes
  `ready <release-commit>` (`:92`).
- The suite runs as the operator's user with production's `.env` on disk. The tests blank real credentials and
  use their own signing key (`tests/conftest.py`), and the map tests marked for the marine files skip when the
  files are absent (to run them instead, place the two marine files of `.github/geodata.sha256` in `tools\geo`
  before the window, fetched on the workstation with `scripts/fetch_marine.py`; they are public Natural Earth data
  and the old code ignores them). Whether the whole suite passes on the VM is **UNVERIFIED**: it has never run
  there, CI runs only a subset on Windows, and one test is deselected in CI's Windows job because the image lacks
  a FriBiDi DLL.
- If anything fails, the script returns the tree to `<previous-commit>`, reinstalls that commit's
  `requirements.txt` **from PyPI, not offline** (`:96-101`; the old commit has no lock, and the result of that
  install is not checked), writes `ready <previous-commit>` and exits 1. The promotion then restarts production
  on the old version. Files moved in step 8 are **not** moved back by the script: do the "files" item of section 6.
- Verify: the last line is `ready <release-commit>`.

**Step 10. Elevated window: the promotion finishes by itself.**

- It removes the stop file, starts `RelicAndRiddle-Production-Unattended` and waits up to 4 minutes for a new
  worker record (`:91-105`). Expect `new worker recorded: True`.
- It then exports and unregisters the two legacy interactive tasks if they are still present and `Disabled`
  (`:107-119`; definitions kept under `rollback\legacy-tasks-<time>`). There is no switch to skip this part; an
  enabled one is left alone. If the operator wants those tasks kept, say so before step 7 (see section 10).
- It then runs `scripts\runtime_probe.py --providers` once as `LAB\rr-pipeline$` through a one-time task and
  prints each check (`:121-148`). `-SkipProbe` leaves it out; `-PaidVoice` adds one short paid voice sample per
  provider and is not needed here. Whether registering that one-time task works from the elevated session today
  is **UNVERIFIED** (the identity is lab-managed).
- Verify: `Promotion finished.` and every probe line `passed=True` (or `(info)`).

**First start.** When the worker starts on the new code it brings the database up to date by itself. The
release review found the change additive: four new tables, six indexes and new nullable columns, nothing removed
or altered. It also runs the one-time stamping of earlier approvals (`migration:review-copy-digest`,
`src/publishable.py:454`; an approval it cannot prove is held at posting, `docs/deployment.md`, "Release notes"),
and with `TELEGRAM_CLEAN_CHAT=true` the clean chat moves any waiting review on its first start. Time: seconds.
The migration was tried on an empty database of the old schema only; on production's real rows it is
**UNVERIFIED** until the rehearsal on a copy of production's database has been done.

## 6. Checks after the install

Run these before the scheduler is resumed. Resuming the scheduler, and any post, are the operator's own
decisions and are not part of this procedure.

| Check | Command or place | Expect |
|---|---|---|
| Version | SSH: `git -C $HOME\relic-and-riddle rev-parse HEAD` | `<release-commit>` |
| Production's files kept | SSH: `git -C $HOME\relic-and-riddle status --porcelain --untracked-files=no` | Only the files of the 37 that were not in `collide.txt` |
| Bot identity | The production chat: the dashboard or `/status` | The reply comes from `@relicandriddle_bot` (8837268021), never the development bot; the masthead says 📡 LIVE posting. The launcher checks the token's bot id against `launch.json` before it starts the worker (`runtime/content_runtime.py:111,155-167,188`) and the application exits with code 2 on another environment's bot (`src/bot_identity.py`) |
| One bot pair | Elevated window: `Get-CimInstance Win32_Process -Filter "Name='python.exe'" \| Select-Object ProcessId, ParentProcessId, CommandLine` | Exactly one worker for `content_runtime.py pipeline`: the virtual environment's `python.exe` and the interpreter it starts. The exact shape on the VM is **UNVERIFIED** |
| Health check | SSH, application tree: `$env:RELIC_ENVIRONMENT = 'production'; $env:PATH = 'C:\ProgramData\HNSHL\ContentRuntime\bin;' + $env:PATH; .\.venv\Scripts\python.exe main.py health --live` | Every required line passes and the exit code is 0. It makes light real calls and generates nothing (`src/ops.py:296-299`). It runs as the operator's user; the probe in step 10 is the check under the pipeline identity |
| Start-up log | The pipeline's log for the new worker | No traceback; no `FACT_RECORD_KEY is not set`; no `Map data missing` after the next item |

**Map data (SSH, application tree).** `tools/` is not in the release. The 1:10m subunits and 1:50m countries
files are already there.

```powershell
Set-Location $HOME\relic-and-riddle
.\.venv\Scripts\python.exe scripts\fetch_marine.py     # marine polygons and Antarctic ice shelves, from naciscdn.org
if (-not (Test-Path tools\geo\relief\SR_HR.tif)) { .\.venv\Scripts\python.exe scripts\fetch_relief.py }
Get-FileHash tools\geo\*.geojson, tools\geo\relief\SR_HR.tif | Format-Table Hash, Path
```

Compare the hashes with `.github/geodata.sha256`. Without the marine files no sea is named and the ice shelves
are drawn as sea; without relief the maps render flat (`docs/deployment.md`, "Map data"). Which relief file is in
the folder today is **UNVERIFIED**. Time: a few minutes; the download sizes are **UNVERIFIED**.

**Stored public-domain bases (SSH, application tree), before the first run.**

```powershell
.\.venv\Scripts\python.exe scripts\recheck_pd_bases.py assets data\host\assets
```

Read-only: it re-judges every stored `wikidata-p570` basis under the fixed rules with Wikimedia reads and prints
one line per record (`scripts/recheck_pd_bases.py:1-22`). Exit 0: every basis holds. Exit 1: some photo would be
refused or could not be checked; decide on those photos before a posting run. Leave `data\host\assets` out if it
does not exist.

**Clean up.** `git -C $HOME\relic-and-riddle worktree remove $HOME\relic-release` once section 8 is done or
dropped. Keep `$HOME\relic-stage` (with a copy of the two scripts from `relic-release\deployment\windows`) until
a rollback is no longer wanted.

## 7. Rollback

The target is `<previous-commit>` (`b85bf5ed3de5cf3b17c496b2bb998c9b028bdcad`), **not** the tag `v1.0.0-rc78`
(`2c71d8d3`): the tag is 14 commits behind what production ran and would drop them.

1. Elevated window: the promotion line of step 7 (from the kept copy of the script; `-WaitMinutes 120` is
   enough, the old suite is short).
2. SSH session: `& <kept copy>\Update-ContentReleaseTree.ps1 -Commit b85bf5ed3de5cf3b17c496b2bb998c9b028bdcad -Rollback`.
   Use this release's copy of the script, not the old tree's. `-Rollback` is required: the old commit has no
   `requirements.lock`, and only a rollback to an earlier commit may install `requirements.txt`
   (`Update-ContentReleaseTree.ps1:52-55,72-79`). It tries the staged wheels first and then PyPI, so the VM needs
   the old pins in the stage or a route to PyPI (**UNVERIFIED** which it has). The old pins lower pillow,
   pydantic, pytest and soundfile again; the packages the release added stay installed. That the old code runs
   cleanly in that mixed environment is **UNVERIFIED**.
3. **Files.** The old code reads tracked files in place and ignores `data\host`. After the checkout, copy each
   file of `collide.txt` back from `data\host\<file>` over the tracked file, and move the files of
   `in-the-way.txt` back, or production loses its reviews and approvals on the old code. Reviews made on the new
   code exist only under `data\host` and need the same treatment.
4. **Database: do not restore an old copy.** The new tables, indexes and columns stay. The release review
   reopened a migrated database with the old code, on an empty database only; on production's rows this is
   **UNVERIFIED** until the rehearsal. Restoring an old database can erase paid usage and replay a publication
   (`docs/deployment.md`, "Recovery and rollback"). Approvals stamped or held by the one-time migration stay as
   they are.
5. **`.env`.** The old code ignores `FACT_RECORD_KEY` and `TELEGRAM_CLEAN_CHAT`. If the Azure lines were removed
   the old code no longer sees the rejected key. Keep `ELEVENLABS_VOICE_ID` set (section 4).
6. The promotion restarts the pipeline on `ready <previous-commit>`. Run the checks of section 6 (version: the
   previous commit).

**If the window goes wrong.**

- The update failed and printed `ready <previous-commit>`: the promotion restarts the old version by itself. Do
  item 3 above, read why it failed, and plan another window.
- The SSH session dropped during step 9: the tree may already be at the release with no `ready` written. Do not
  simply run step 9 again without deciding: a second run takes the tree's current commit as "previous", so a
  failure in it would "return" to the release, not to `<previous-commit>`. Either run step 9 again to finish the
  install (the suite starts over), or run item 2 above to go back.
- The promotion window timed out or was closed: the stop file is still in place and the pipeline is down. After
  the tree is where you want it, start the promotion script again; it finds the pipeline already stopped, writes
  `stopped`, and continues when the flag says `ready` (write `ready <commit>` by running the update, or after a
  finished update put `ready <release-commit>` in the flag yourself). **UNVERIFIED:** not rehearsed.

## 8. Bringing the automatic deployer back

The deployer installs only when the tree sits exactly on a signed release tag
(`Invoke-ContentReleaseDeployer.ps1:175-177`). After this install the tree is at `<release-commit>` with no tag,
so it stays paused. In order:

1. **Sign and push a tag on exactly `<release-commit>`** (the operator's smartcard; only after the checks of
   section 6, and never signed on the operator's behalf). The command is in `docs/deployment.md`, "Releasing".
   The tag name must be `v<major>.<minor>.<patch>` or with `-rcN`. On its next check the deployer fetches the
   tag, finds the tree on it and reports `Up to date on <tag>`. Nothing is installed.
2. **Update the installed launcher (and deployer) copies.** The tree install does not touch
   `C:\ProgramData\HNSHL\ContentRuntime\tools`. Re-run `Install-ContentReleaseDeployer.ps1`, elevated, with the
   pipeline stopped, as in `docs/deployment.md`, "Updating the deployer or launcher" (or "Installation (once)" if
   the deployer was never installed; that needs lab plays 50, 51 and 54). This is what puts this release's
   launcher gate check on the VM: the copy from the previous candidate could not run on Windows PowerShell 5.1,
   so it declined every hold; the copy at `<previous-commit>` has no gate check at all. Which copy is installed
   today is **UNVERIFIED**.
3. **Do not push a newer tag for automatic install yet (open, finding B1).** The deployer's in-window check
   runs the suite serially with a 30-minute limit (`runtime/lib/ContentReleaseHold.ps1:50,59`) and waits 45
   minutes; the check beside production has a 40-minute limit (`Invoke-ContentReleaseDeployer.ps1:214-215`). The
   suite now takes hours, so the next automatic install would be rolled back and its tag refused for good. This
   release does not change that. Until it is fixed, later releases also use this elevated procedure, or the
   deployer task stays disabled.

## 9. Steps marked UNVERIFIED

1. The suite's duration on the VM (3 to 6 hours is an estimate from CI and the workstation).
2. That the whole suite passes on the VM, as the operator's user, with production's `.env` on disk and the marine
   files absent.
3. The VM's Python version (3.11 assumed for the wheels) and whether its pip has `--dry-run`.
4. The total size of the wheels, the installed size of the new packages, and the map download sizes.
5. That the execution policy lets the two scripts run as written, and that the one-time probe task can be
   registered for `LAB\rr-pipeline$` from the elevated session.
6. How a verified backup is triggered and confirmed before the window.
7. That a hand-placed `data\host` copy without its `.shipped.json` note reads like an application-made one, and
   that moving untracked files to `data\host` suits every file in `in-the-way.txt`.
8. The value of `ELEVENLABS_VOICE_ID` on production.
9. The database migration and a rollback on production's real rows (tested on an empty database only).
10. The process shape of "one bot pair" on the VM, and which relief file is present.
11. Rollback details: a route to PyPI or staged old wheels, and the old code in the mixed package set.
12. Recovery from a dropped SSH session or a timed-out promotion window (reasoned from the scripts, not rehearsed).
13. Whether the deployer is installed and which launcher copy is in `ContentRuntime\tools`.

## 10. Release-review findings and where they are handled

| Finding | Status | Where |
|---|---|---|
| B1: the full suite cannot finish inside an install window | **Handled for this install** by `-WaitMinutes 720` and an accepted stop of several hours (step 7, section 2). **Open** for the automatic deployer (section 8, item 3) |
| B2: production is not on a tag; the rollback target was wrong | Handled: the elevated procedure is used; the rollback target is `b85bf5e`, not `v1.0.0-rc78` (section 7); the tag comes after the install (section 8) |
| S5: a set `ELEVENLABS_VOICE_ID` that is not the narrator fails every real run | Handled in section 4; the current value is unknown (UNVERIFIED 8) |
| S6: the earlier notes' pre-install steps could not be done in the order given | Handled: the model and all wheels are staged (step 2), `-HandoffFlag` is given (step 7), the scripts come from a second worktree (step 3), and the fetch and re-check scripts that exist only in the new tree run after the install (section 6) |
| S7: an old idle gate never goes idle while a booking is overdue | Does not block this install (the elevated script does not use that gate; no booking is open today; step 6 re-checks). It applies again to the automatic deployer only if a booking is overdue when a later tag is pushed |

Open decisions for the operator:

- Accepting a production stop of 3 to 6 hours (up to 12) for the suite.
- Whether the legacy interactive tasks may be exported and unregistered by step 10 (the script does it whenever
  they are present and disabled).
- When to sign the tag (section 8, item 1), and whether the deployer task stays disabled until B1 is fixed.
- When to resume the scheduler, and the first post.
