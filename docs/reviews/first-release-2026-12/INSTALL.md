# First release: installing on production by the elevated procedure

The operator's procedure for the first release (the reviewed commit of `claude/first-release`). It uses the
elevated procedure (`deployment/windows/Promote-ContentRelease.ps1` and `Update-ContentReleaseTree.ps1`), not the
automatic deployer: production's tree is at `v1.0.0-rc78-14-gb85bf5e`, which is not a release tag, and the
deployer pauses on such a tree (`Invoke-ContentReleaseDeployer.ps1:175-177`).

Written from the scripts and `docs/deployment.md` as they are in this release. Nothing here was run on
production. The commands were rehearsed on the development workstation under Windows PowerShell 5.1, on a scratch
copy of the repository holding production's own files from the read-only sample of 8 November; section 14 records
what was run and what came out. A step marked **UNVERIFIED** could not be confirmed there or from the code;
section 12 lists each one with who can close it and how.

Nothing in this procedure ships development's `.env`, database, usage counters, approvals or posting queue. Only
the operator reads or edits production's `.env` (section 5); the application itself may add missing settings to
it at its first start (section 5, last paragraph).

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

**What it answers.** How long the suite takes on the VM (the 6 to 8 hours in section 3 is an estimate), and
whether it passes with the VM's Python, Windows build, processors, ffmpeg, FriBiDi library and map data. Two
tests are already known to depend on files of the machine (steps 5 and 6); the rehearsal is how any other is
found without a rolled-back window.

**What it does not answer.**
- Production's own records in the tree. The rehearsal tree is a clean checkout. Step 10 leaves the production
  tree in the same state for the tracked files; the files production has besides (photos, `.picture_text.json`)
  are not in the rehearsal tree. On the workstation, the 40 test files that walk those folders passed with the
  sample's files in place (section 14).
- Production's `.env` on disk. The rehearsal tree has none, as in CI. The window's run has one beside it.
- The suite under `LAB\rr-pipeline$`. Both this run and the window's run are the operator's user.

**What it needs.**
- Steps 1 to 6 of section 4 done first (the stage, the fetch, the read-only checks, the marine map files, the
  FriBiDi library). None of them stops the running pipeline.
- An SSH session that stays open for the whole run (`ssh -o ServerAliveInterval=60`, a workstation that does not
  sleep). If the session drops, the run ends; nothing needs cleaning up, start the second block again.
- Four test workers on the VM's 6 logical processors, beside the idle pipeline. Do not start a production run
  while it runs. The VM's memory is **UNVERIFIED** (step 4 prints it); if a worker is killed for memory, the run
  fails and says so.
- Disk, of the 19.6 GB free:

| Item | Size | Basis |
|---|---|---|
| The stage: bundle, 131 wheels, model, marine files (step 2) | 0.63 GB | Measured on the workstation: 0.35 + 0.21 + 0.07 GB |
| Commits fetched into the production repository, and `$HOME\relic-release` (step 3) | about 0.9 GB | 0.35 GB of objects, a 0.5 GB checkout |
| The rehearsal clone's own repository (`--no-hardlinks`) | about 0.6 GB | The development repository is 0.5 GB packed; production's is **UNVERIFIED** (`git count-objects -vH`) |
| The rehearsal checkout | 0.5 GB | Measured |
| The rehearsal environment | 0.9 GB | Measured: 874 MB for the 111 wheels installed |
| The copy of the map data and the model | 0.3 GB | `SR_HR.tif` is 233 MB, the outlines 17 MB, the model 67 MB |
| The suite's temporary files (`$HOME\relic-rehearsal\tmp`) | **UNVERIFIED** | Not measured for a full run; the last line of the run block prints the folder's size and the free space |
| **Total** | **about 3.8 GB plus the temporary files** | Leaves about 15 GB for them |

  Stop if step 4 shows less than 8 GB free.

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
New-Item -ItemType Directory -Force -Path $r\tree\tools\geo\relief, $r\tree\tools\models | Out-Null
Copy-Item -Path $HOME\relic-and-riddle\tools\geo\*.geojson -Destination $r\tree\tools\geo
Copy-Item -Path $HOME\relic-and-riddle\tools\geo\relief\*.tif -Destination $r\tree\tools\geo\relief
Copy-Item -LiteralPath $stage\realesrgan_x4plus.onnx -Destination $r\tree\tools\models
Get-FileHash $r\tree\tools\geo\*.geojson, $r\tree\tools\geo\relief\*.tif | Format-Table Hash, Path
```

- The clone has its own repository, so nothing the tests do with git can reach production's. `--no-hardlinks`
  makes real copies of the objects.
- The environment is new and is filled from the staged wheels only, each checked against its hash: the same
  install the window does, into another folder. Expect `hashed offline install: exit 0`.
- The map data is copied from the production tree (after step 5 it holds the marine files), so the suite runs on
  production's map files. The last line prints their hashes: compare with step 5's list.
- Nothing is copied from production's `.env`, database, `assets` or `data`.

**Run it.**

```powershell
$r = "$HOME\relic-rehearsal"
Set-Location $r\tree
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
- Note the minutes. Section 3 and the `-WaitMinutes` of step 9 are planned from this figure.
- If it fails: send the last 100 lines of `$HOME\relic-rehearsal\suite.log` to the lander. No window until the
  cause is understood.

**What it writes.** Only `$HOME\relic-rehearsal`, and pip's and pytest's usual files in the user's profile and
`%TEMP%`. It writes nothing into the production tree, its `.git`, its `.venv` or `ContentRuntime`. It reads from
the production tree: the repository (to clone), the path of the base Python, and `tools\geo`.

**Remove it** when the result is noted: `Remove-Item -Recurse -Force $HOME\relic-rehearsal`.

**UNVERIFIED:** this section has not been run on the VM. Both blocks ran on the workstation under Windows
PowerShell 5.1 against the scratch copy, the run block with one test file instead of the whole suite (section 14).

## 2. Production today (checked read-only on 2026-12-11)

- Windows PowerShell 5.1 only, no PowerShell 7. Every command below is written for 5.1.
- 6 logical processors. 19.6 GB free of 98.6 GB.
- The scheduler is paused (`scheduler_paused=true`) and there is no open booking: reel 18 and story 19 were
  cancelled by the operator on 2026-12-11. 45 runs, the last on 6 November; 6 topics queued.
- The tree is at `<previous-commit>` with 37 tracked files modified in place (asset credits and storyboards,
  fact sheets).
- `.env` (names only were read): no `FACT_RECORD_KEY`, no `TELEGRAM_CLEAN_CHAT`, no `FB_TEXT_POSTS`,
  `FB_PHOTO_CARDS` or `TIKTOK_POSTS`. `AZURE_SPEECH_KEY` is set, and Azure rejects it (HTTP 401 at the pre-flight
  health check). `ELEVENLABS_VOICE_ID` is set; its value is not known. `YOUTUBE_SHORTS` is set.
- `tools/geo` holds the 1:10m subunits and the 1:50m countries files and a relief folder. No marine file was seen.
- Not known: whether the automatic deployer is installed, which launcher copy is in
  `C:\ProgramData\HNSHL\ContentRuntime\tools`, and whether the two legacy interactive tasks still exist (the daily
  user cannot read those folders or the tasks).

## 3. Time and space

| Part | Time | Basis |
|---|---|---|
| Staging on the workstation and copying to the VM (step 2) | 15 to 40 minutes | 0.63 GB to copy. Building it took 14 minutes on the workstation, downloads included |
| Fetch, checks, map files, lists (steps 3 to 7) | 30 to 45 minutes | Read-only commands and two small copies |
| The rehearsal (section 1) | 6 to 8 hours, unattended | The suite; see below |
| Stop (step 9) | Up to 5 minutes | `Promote-ContentRelease.ps1:98-100` |
| Production's files, checkout, hashed install, model (steps 10 and 11) | 10 to 20 minutes | The install of the lock over the old packages took 3 minutes on the workstation; **UNVERIFIED** on the VM |
| Test suite inside the window (step 11) | **6 to 8 hours (estimate)** | See below |
| Restart, legacy-task step and probe (step 12) | Up to 15 minutes | 4 minutes for a new worker, 10 for the probe (`Promote-ContentRelease.ps1:125,152`) |
| Checks after the install (section 7) | 30 to 60 minutes | |

How the suite time was estimated: `Update-ContentReleaseTree.ps1:91` runs the whole suite with `-n 4` and no time
limit while the pipeline is stopped. CI run 48339159203 ran the same suite as 18 shard jobs of 16.8 to 32.3
minutes each on 4 Linux workers, 414 minutes in all with set-up: about 6 hours of 4-worker time. One full run on
the development workstation took 2 h 44 min, on a much faster machine. The VM runs Windows on 6 logical
processors and has never run the suite, so plan 6 to 8 hours; the real figure is **UNVERIFIED** until the
rehearsal of section 1. Step 9 sets the wait to 12 hours. A long wait costs nothing: the promotion continues as
soon as the update writes `ready`.

Disk inside the window: the stage and the second worktree are already counted in section 1. The install adds
30 packages to production's environment and raises five (the release's packages alone take 0.9 GB installed,
measured on the workstation; the old ones they replace are freed). The suite's temporary files go to `%TEMP%`;
their size is the one the rehearsal measures.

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
(Get-Command libfribidi-0.dll).Source | Get-FileHash             # 4C775E98B38991C93AFFAF71F088306B37FD2C0D94FF8A90C4906DB4669746C9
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
- That the VM's Python is 3.11 is **UNVERIFIED**: step 4 checks it before the wheels are trusted.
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
```

- Expect Python 3.11.x; at least 8 GB free; 131 wheels; both `exit 0` lines; the model hash of step 2.
- The two `pip install --dry-run` lines install nothing. The first fails if a wheel of the release is missing,
  has the wrong hash or does not fit this Python; the second fails if the old pins could not be installed from
  the stage alone. `--dry-run` needs pip 23.1 or later; the VM's pip version is **UNVERIFIED** (the second line
  prints it). With an older pip, compare the count with 131 and rely on the rehearsal of section 1, which does
  the hashed install for real into its own folder.
- The execution policy must let a local script run (`RemoteSigned`, `Unrestricted` or `Bypass` in the effective
  scope). If it is `Restricted` or `AllSigned`, say so before the window: the scripts are not signed.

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
- `MISSING tools/geo/relief/SR_HR.tif`: the old code reads only that file (`b85bf5e:src/geo.py:27`), so its
  absence would mean production's maps are flat today. Stage `SR_HR.tif` from the workstation's `tools\geo\relief`
  (233 MB, hash in the list) and copy it in, or the map tests skip and the first maps render flat.
- `DIFFERENT` for an outline file: stop and tell the lander. The suite has not been run on other outline files.
  That the VM's files match is **UNVERIFIED**.
- Changes: two files added under `tools\geo` (gitignored). Time: seconds.

**Step 6. FriBiDi for Pillow's text layout (SSH session to check, elevated window to place). Required.**

```powershell
$env:PATH = 'C:\ProgramData\HNSHL\ContentRuntime\bin;' + $env:PATH
& $HOME\relic-and-riddle\.venv\Scripts\python.exe -c "from PIL import features; print('raqm', features.check('raqm'), 'fribidi', features.version('fribidi'))"
```

- Expect `raqm True fribidi 1.0.18` (or another 1.0 version). Then nothing more is needed in this step.
- `raqm False`: Pillow found no FriBiDi library. This release lays out all text with Pillow's raqm engine
  (`src/font_engine.py:383`), which loads `fribidi.dll`, `fribidi-0.dll` or `libfribidi-0.dll` at run time from
  the `PATH`. Without it:
  - `tests/test_raqm_layout_2026_11_05.py:10-12` fails, so the install is rolled back after the suite (found
    while writing these notes; the same class of fault as the marine files, and CI's Windows job deselects one
    test for the same missing library);
  - production would draw its text with the basic layout, wider than what was reviewed, with a warning at each
    run start (`main.warn_missing_raqm`, `main.py:279-291`).
- To place it, in an elevated window:

  ```powershell
  $dll = '<operator-home>\relic-stage\fribidi\libfribidi-0.dll'
  if ((Get-FileHash -LiteralPath $dll).Hash -ne '4C775E98B38991C93AFFAF71F088306B37FD2C0D94FF8A90C4906DB4669746C9') { throw 'not the expected FriBiDi library; nothing placed' }
  Copy-Item -LiteralPath $dll -Destination 'C:\ProgramData\HNSHL\ContentRuntime\bin'
  ```

  Then run the check above again. `ContentRuntime\bin` is first on the `PATH` of the pipeline's worker
  (`runtime/Start-ContentVmWorkload.ps1:37`), of the suite inside the window (`Update-ContentReleaseTree.ps1:90`)
  and of the rehearsal, so one copy there serves all three.
- That folder belongs to the runtime the lab provisions. Whether the operator adds the file there himself or
  through the lab's own automation is his to decide; **UNVERIFIED** here. Any other folder works for the suite if
  it is put on `$env:PATH` in the SSH session before the rehearsal and before step 11, but then the pipeline's
  worker still lacks it.
- The old code does not ask for raqm by name, but Pillow uses it by default when the library is found. So a
  process of the old code started after this step (a restart, a rollback) lays its text out slightly differently
  from October's. The process running now is not affected, and nothing renders while the scheduler is paused.
- Whether the VM has the library today is **UNVERIFIED** (the check above answers it).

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
- `other.txt` and `in-the-way.txt` should be empty. A file there is of a kind this release does **not** read
  from `data\host` (see the table), or an untracked file the release adds that is not a pool record or fact
  sheet. Tell the lander which files before the window. Step 10 sets them aside in `$HOME\relic-stage\kept`,
  where nothing reads them, and puts the committed copy in the tree.
- Changes: four text files in the stage. Verify: the counts printed.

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

Also checked: the tests never read `data\host` (`tests/conftest.py:378` points every test at its own folder), so
production's copies there cannot fail the suite; `data\host` is gitignored (`.gitignore:13`); backups take the
whole `data` folder (`src/backup_snapshot.py:20`). Development tools that read the committed files directly
(`scripts/export_script_library.py`, `scripts/seed_anniversaries.py`, `scripts/migrate_legacy_pd_records.py`) are
not part of a production run.

**Step 8. Confirm production is idle, take a backup, and settle two decisions (operator).**

- In the production bot: the scheduler is paused, no review is open or approved and waiting, and nothing is
  booked. The promotion script itself refuses only while a run is `producing`
  (`Promote-ContentRelease.ps1:78,92`); it does not look at approved runs or bookings, so this check is the
  operator's. The read-only list of section 8, item 1, shows the same from the database.
- A verified backup snapshot exists from after the last change (`docs/deployment.md`, "Recovery and rollback";
  `docs/backup.md`). The backup runs under `LAB\rr-backup$`; how the operator triggers and verifies one today is
  **UNVERIFIED** here. The backup task must not be running when the window opens.
- **Legacy tasks: decide before the window** (section 11). In an elevated window, read-only:
  `Get-ScheduledTask -TaskName 'RelicAndRiddle-Production', 'RelicAndRiddle-ProductionBackup', 'RelicAndRiddle-ReleaseDeployer-Unattended' -ErrorAction SilentlyContinue | Select-Object TaskName, State`
- **The automatic deployer stays disabled** (section 10). If the line above lists
  `RelicAndRiddle-ReleaseDeployer-Unattended` in any state but `Disabled`, in the same elevated window:
  `Disable-ScheduledTask -TaskName 'RelicAndRiddle-ReleaseDeployer-Unattended'`

## 5. The `.env` changes (operator only, before the window)

Edit production's `.env` on the VM before step 9. The running process read `.env` when it started, so the edits
take effect at the restart in step 12. The code at `<previous-commit>` does not read `FACT_RECORD_KEY` or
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

Three things to look at while the file is open: a `REEL_POST_TIMES` slot at 22:00 or later stops the
application at import, even with TikTok off; a `TELEGRAM_TOPIC_*` value that is not a number does the same (both
from the release review, minor); and a line `FONT_SIZE=72`, the caption size from before 2026-11-03, makes Reel
captions draw at 72 px instead of the approved 80: remove it (`src/config.py:807`, the warning at
`main.py:451-453`; from the go-live list in `docs/HANDOVER-design.md`).

Verify: after step 12, the health check in section 7 passes. Whether the value of `ELEVENLABS_VOICE_ID` already
matches is **UNVERIFIED** (only the operator can read it).

The application also writes this file, once: at each start the daemon adds settings that are missing, each with
the value the code already uses, after making a backup copy (`src/env_sync.py:225-250`; the old code has the same
module). It adds only non-secret names and changes no existing line. If the pipeline account cannot write the
file it says so and changes nothing. One effect to know: today's defaults (for example `FB_TEXT_POSTS=false`)
become lines in production's `.env`.

## 6. The window

Two sessions on the VM: an **elevated** window for the promotion script and the operator's ordinary **SSH
session** for the update. The pipeline is down from step 9 until step 12, for the 6 to 8 hours of the suite.

**Step 9. Elevated window: stop the pipeline and wait.**

```powershell
& '<operator-home>\relic-release\deployment\windows\Promote-ContentRelease.ps1' -HandoffFlag '<operator-home>\relic-promote.flag' -WaitMinutes 720
```

Add `-KeepLegacyTasks` to the line if that is the decision of section 11.

- `-HandoffFlag` is required (`Promote-ContentRelease.ps1:29`). Give the full path of `relic-promote.flag` in the
  operator's SSH profile, because the elevated session may run under another account and `$HOME` would differ.
  It must be the same file the update script writes (`Update-ContentReleaseTree.ps1:31`).
- `-WaitMinutes 720`: the default is 60, and the suite alone takes hours. If the wait ends first the script
  stops with "No ready signal; the pipeline stays stopped" and the stop file stays in place (`:115`); see
  section 9.
- Do not try the line with `-WhatIf` first: under `-WhatIf` the script's idle check cannot write its helper file
  and stops with "The idle check could not read the application database (exit 2)", which reads like a database
  fault and is not one.
- What it does now: checks no run is producing; writes `control\Pipeline.stop`; waits up to 5 minutes for the
  managed task to stop; writes `stopped <time>` to the flag; then waits. While the stop file exists an installed
  deployer does nothing (`Invoke-ContentReleaseDeployer.ps1:150`).
- Verify: the window prints `Pipeline stopped.` and `Waiting up to 720 min ...`. Leave it open.
- Whether the VM's execution policy lets the script run as written is **UNVERIFIED** until step 4 has printed it.

**Step 10. SSH session: move production's own files to `data\host`.**

If `other.txt` or `in-the-way.txt` of step 7 is not empty, first set those files aside (the lander has been told
which they are; the application will not read them from there):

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
```

- For each file of `keep.txt`: an untouched copy goes to `$HOME\relic-stage\kept-original\<same path>`,
  production's copy goes to `data\host\<same path>`, and the tracked file goes back to the committed copy. Each
  file of `untracked.txt` is moved the same way. Nothing of production's is deleted.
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
- Do it only now, with the pipeline stopped: the old code reads the tracked files in place and does not know
  `data\host`.
- Verify: the last line is `tracked files still modified: 0`. A warning `data\host already holds ...` means a
  copy was there before this step: nothing was done for that file; look at it before going on.

**Step 11. SSH session: update the tree.**

```powershell
$env:PIP_NO_INDEX = '1'                                # every pip call of this session reads the stage only,
$env:PIP_FIND_LINKS = "$HOME\relic-stage\wheels"       # the script's own failure path included (section 9)
& $HOME\relic-release\deployment\windows\Update-ContentReleaseTree.ps1 -Commit <release-commit>
```

- The first two lines make every pip call of this session read the staged wheels and nothing else. The script's
  own install already does (`Update-ContentReleaseTree.ps1:69-70`); its failure path does not (`:96-101`), and
  with these lines it reinstalls the old pins from the stage instead of from PyPI (rehearsed, section 14).
- Run the script from the second worktree, so it is not replaced under itself by the checkout.
- Keep this session alive for the whole run (for example `ssh -o ServerAliveInterval=60`, and a machine that
  does not sleep). If the session drops, the update stops where it was and no `ready` is written; see section 9.
- What it does, in order: refuses unless the flag says `stopped` (`:42`); checks production's files again
  (`:58-64`; after step 10 none is modified); checks out `<release-commit>` detached (`:65`); installs
  `requirements.lock` offline with every hash checked (`:68-71`); copies the model and checks its SHA-256
  (`:84-88`); runs `pytest -q -p no:cacheprovider -n 4` (`:91`), 6 to 8 hours by the estimate; writes
  `ready <release-commit>` (`:92`).
- The suite runs as the operator's user with production's `.env` on disk. The tests blank real credentials and
  use their own signing key (`tests/conftest.py`). Whether the whole suite passes on the VM is **UNVERIFIED**
  until the rehearsal of section 1: it has never run there, CI runs only a subset on Windows, and one test is
  deselected in CI's Windows job because the image lacks a FriBiDi DLL.
- If anything fails, the script returns the tree to `<previous-commit>`, reinstalls that commit's
  `requirements.txt` (from the stage, because of the first two lines; the result is not checked by the script),
  writes `ready <previous-commit>` and exits 1. The promotion then restarts production on the old version **by
  itself, before the files of step 10 are back**. Do section 9, "The update failed", at once.
- Verify: the last line is `ready <release-commit>`.

**Step 12. Elevated window: the promotion finishes by itself.**

- It removes the stop file, starts `RelicAndRiddle-Production-Unattended` and waits up to 4 minutes for a new
  worker record (`:120-134`). Expect `new worker recorded: True`.
- Legacy tasks (`:136-138`, the function at `:50-70`): without `-KeepLegacyTasks` it exports and unregisters each
  of the two legacy interactive tasks that is present and `Disabled` (definitions kept under
  `rollback\legacy-tasks-<time>`); with the switch it leaves them registered and disabled and says so. A task
  that is not `Disabled` is left alone either way, with a warning.
- It then runs `scripts\runtime_probe.py --providers` once as `LAB\rr-pipeline$` through a one-time task and
  prints each check (`:140-167`). `-SkipProbe` leaves it out; `-PaidVoice` adds one short paid voice sample per
  provider and is not needed here. Whether registering that one-time task works from the elevated session today
  is **UNVERIFIED** (the identity is lab-managed; the block is unchanged since the copy earlier promotions used).
- Verify: `Promotion finished.` and every probe line `passed=True` (or `(info)`).

**First start.** When the worker starts on the new code it brings the database up to date by itself. This was
rehearsed on a copy of production's real database on 2026-12-11 (read-only pull, 45 runs, integrity ok):

- The release opened it in 0.25 seconds. Every old row in runs, approvals, publications, bookings, alerts, the
  activity log, findings, usage and the audience tables was identical afterwards. Only new columns and five new
  tables were added.
- Nothing became actionable: no pending approval, no open booking, no run to resume. The one-time stamping of
  earlier approvals (`migration:review-copy-digest`, `src/publishable.py:454`) stamped none and held none. The
  ledger backfill wrote 47 rows.
- The old code reopened the migrated copy with nothing for it to post.
- **The topic bank changes at the first start.** The release's topic-bank sync adds 9 queued topics (6 become
  15) and rewrites hook and hashtags on the 30 existing topics (`src/db.py:346-386`). In the rehearsal "next
  topic" became a topic nobody had reviewed. This is why the scheduler stays paused (section 7).
- Not rehearsed: a posting pass with the publishers stubbed, what the daemon logs and notifies at its first
  start, and the timing on the VM.

With `TELEGRAM_CLEAN_CHAT=true` the clean chat moves any waiting review on its first start; none is waiting.

## 7. After the install

**The scheduler stays paused.** Do not resume it as part of this procedure. The pause survives the install
(`scheduler_paused` is the same setting at both commits: `src/control.py:41`, `b85bf5e:src/control.py:36`).
While paused there is no scheduled run and no posting pass (`main.py:9390-9394`, `:9565-9566`).

**The operator picks the first topic.** After the first start the queue holds 15 topics, 9 of them new, and the
first in line may be one nobody reviewed. Open the queue in the production bot (`/queue all` lists every queued
topic), choose the topic, and start one run on it by hand. Read its review card against the topic before any
approval: the off-subject gate is word matching, and the first approval is also the first real booking and
upload on this code. When to resume the scheduler, and any post, are the operator's own decisions.

Run these checks first:

| Check | Command or place | Expect |
|---|---|---|
| Version | SSH: `git -C $HOME\relic-and-riddle rev-parse HEAD` | `<release-commit>` |
| Production's files kept | SSH: `git -C $HOME\relic-and-riddle status --porcelain --untracked-files=no` | No line: no tracked file is modified. Every file of `keep.txt` and `untracked.txt` exists under `data\host` |
| Bot identity | The production chat: the dashboard or `/status` | The reply comes from `@relicandriddle_bot` (8837268021), never the development bot; the masthead says 📡 LIVE posting. The launcher checks the token's bot id against `launch.json` before it starts the worker (`runtime/content_runtime.py:111,155-167,188`) and the application exits with code 2 on another environment's bot (`src/bot_identity.py`) |
| One bot pair | Elevated window: `Get-CimInstance Win32_Process -Filter "Name='python.exe'" \| Select-Object ProcessId, ParentProcessId, CommandLine` | Exactly one worker for `content_runtime.py pipeline`: the virtual environment's `python.exe` and the interpreter it starts. The exact shape on the VM is **UNVERIFIED** |
| Health check | SSH, application tree: `$env:RELIC_ENVIRONMENT = 'production'; $env:PATH = 'C:\ProgramData\HNSHL\ContentRuntime\bin;' + $env:PATH; .\.venv\Scripts\python.exe main.py health --live` | Every required line passes and the exit code is 0. It makes light real calls and generates nothing (`src/ops.py:296-299`). It runs as the operator's user; the probe in step 12 is the check under the pipeline identity |
| Start-up log | The pipeline's log for the new worker | No traceback; no `FACT_RECORD_KEY is not set`; no `Map data missing`; at the first run, no `raqm text layout is unavailable`; the run-start warning about hidden committed files of step 10 is expected |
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
for row in rows:
    print("booking", *row, sep=" | ")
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
anything on the release.

**Item 2.** Elevated window: the promotion line of step 9 with the script from the stage
(`'<operator-home>\relic-stage\scripts\Promote-ContentRelease.ps1'`), `-WaitMinutes 120`, and the same
`-KeepLegacyTasks` choice as at the install.

**Item 3. Go back by hand, not with `Update-ContentReleaseTree.ps1 -Rollback`.** The script writes `ready` only
when the target's own suite passes, and the old commit's suite can no longer pass: rehearsed on 2026-12-11, it
ended `7 failed, 2457 passed, 13 skipped` and the script returned the tree to the **release** and wrote
`ready <release-commit>`. Two of the seven
(`tests/test_provider_status_and_health.py` at `b85bf5e`) compare a fixed date, 2026-11-01, with today's, so
they fail on any machine since that day. The other five failed the same way in a clean checkout of the old
commit on the workstation; whether they fail on the VM is **UNVERIFIED**. So the script's rollback would end
where it started, after stopping production for nothing. SSH session, after item 2 has printed
`Waiting up to 120 min`:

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

  Why the five fail was not investigated. A failure outside this list is new information: the operator decides
  whether the old code may start. Going back onto code whose own suite fails is the operator's decision in any
  case; the alternative is to stay on the release with the scheduler paused.
- Then, and only by the operator's decision, release the promotion:

  ```powershell
  Set-Content -LiteralPath $HOME\relic-promote.flag -Value 'ready b85bf5ed3de5cf3b17c496b2bb998c9b028bdcad' -Encoding ASCII
  ```

**Item 4. Files, at once.** The promotion restarts the old code as soon as `ready` is written. The old code reads
tracked files in place and ignores `data\host`, so put production's files back before any run:

```powershell
Set-Location $HOME\relic-and-riddle
$stage = "$HOME\relic-stage"
$hostRoot = Join-Path (Get-Location).Path 'data\host'
$whole = '^(assets/[^/]+/(credits|storyboard)\.json|data/fact_sheets/[^/]+\.json|data/music/library\.json)$'
$merged = '^(data/geo_cache\.json|data/topics/(topic_bank|image_queries)\.json)$'
$names = @(Get-ChildItem -LiteralPath $hostRoot -Recurse -File | ForEach-Object { $_.FullName.Substring($hostRoot.Length + 1).Replace('\', '/') })
$back = 0
foreach ($file in $names) {
    if ($file -match '\.(shipped|rebuild_refused|transaction)\.json$') { continue }
    if ($file -match $whole) { $source = Join-Path $hostRoot $file }
    elseif ($file -match $merged) { $source = Join-Path "$stage\kept-original" $file }
    else { continue }
    if (-not (Test-Path -LiteralPath $source)) { Write-Warning "no copy of $file to put back"; continue }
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

It copies every pool record, storyboard, fact sheet and music library found under `data\host` back over the
tracked file (reviews made on the new code exist only there), takes the geocoding cache and the topic files
from `kept-original` as they were at the window (under `data\host` the release keeps only this host's own
part of those, which the old code cannot use; topics added on the release are not carried back), puts back
the files of `$HOME\relic-stage\kept`, and moves `data\host` into the stage so a later install starts from
the tracked files again. Keep the scheduler paused throughout.

**Item 5. Database: do not restore an old copy.** The new tables, indexes and columns stay. The old code reopened a
migrated copy of production's real database in the rehearsal of 2026-12-11. Restoring an old database can
erase paid usage and replay a publication (`docs/deployment.md`, "Recovery and rollback"). After a rollback
the old code also sees the 9 topics the release added: the operator picks the next topic there too.

**Item 6. `.env`.** The old code ignores `FACT_RECORD_KEY` and `TELEGRAM_CLEAN_CHAT`. If the Azure lines were removed
the old code no longer sees the rejected key. Keep `ELEVENLABS_VOICE_ID` set (section 5).

**Item 7.** Run the checks of section 7 (version: the previous commit; production's files: the modified files are back).

## 9. If the window goes wrong

**What each way back does to the packages.** All install `<previous-commit>`'s `requirements.txt`.

| Path | With the two `PIP_` lines (as written) | Without them, with a route to PyPI | Without them, no route |
|---|---|---|---|
| The update fails inside the window (`Update-ContentReleaseTree.ps1:94-104`) | The old pins are installed from the stage. Rehearsed: the five packages return to the old versions | The old pins are installed from PyPI. The script does not check the result. Not rehearsed | pip fails and changes nothing; the script goes on, writes `ready <previous-commit>`, and **the old code restarts on the release's packages** (pillow 13.0.0 for 12.3.0, pydantic, soundfile, pytest). Rehearsed |
| The script's `-Rollback` (`:72-79`). **Not used: section 8, item 3** | The old pins are installed from the stage (`:74`), then the old suite fails and the script returns to the release, reinstalls its lock from the stage and writes `ready <release-commit>`. Rehearsed | The same | The same if the old pins are staged; without them it fails earlier and cannot reinstall the release's lock either |
| The rollback by hand (section 8, item 3) | Its pip line names the stage itself; the lines are not needed. Rehearsed | The same | The same |

Which column applies is in `$HOME\relic-stage\pypi-route.txt` (step 4), **UNVERIFIED** until that step has run.
With the old pins staged and the two lines typed, the answer does not matter.

**The update failed and printed `ready <previous-commit>`.** The promotion restarts the old version by itself.

1. At once, before any run and with the scheduler still paused: put production's files back with the block of
   section 8, item 4. Until then the old code reads the committed copies, not production's reviews.
2. Check the packages: `.\.venv\Scripts\python.exe -m pip freeze | Select-String '^(pillow|pydantic|pytest|soundfile)=='`
   must show `pillow==12.3.0`, `pydantic==2.14.1`, `pytest==9.0.3`, `soundfile==0.13.1`. If it shows the
   release's versions, the old code is running on the wrong packages: stop the pipeline again (the promotion
   line of step 9), run
   `.\.venv\Scripts\python.exe -m pip install --no-index --find-links $HOME\relic-stage\wheels -r requirements.txt`
   in the application tree, then write the flag by hand as in the last item below with `<previous-commit>`.
3. Read why it failed (the update's output; for the suite, the pytest summary) and plan another window. The
   second attempt starts again at step 7.

**The SSH session dropped during step 11.** The tree may already be at the release with no `ready` written. Do
not simply run step 11 again without deciding: a second run takes the tree's current commit as "previous"
(`Update-ContentReleaseTree.ps1:47`), so a failure in it would "return" to the release, not to
`<previous-commit>`. Either run step 11 again to finish the install (the suite starts over), or run section 8
from item 3 to go back. **UNVERIFIED:** reasoned from the script, not rehearsed.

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
| 1 | The suite's duration on the VM, and that it passes there | Operator, SSH session | Section 1; the run block prints the exit code and the minutes |
| 2 | The suite's temporary disk use; the VM's memory under 4 workers | Operator, SSH session | Section 1: last line of the run block; step 4 prints the memory |
| 3 | The suite with production's `.env` on disk, and production's untracked files in the tree | Operator | Only inside the window (step 11). The rehearsal has no `.env`; copying it there would be the operator's own decision. The sample's files passed the 40 tree-walking test files on the workstation |
| 4 | The VM's Python (3.11 assumed), its pip version and `--dry-run` | Operator, SSH session | Step 4, first lines |
| 5 | The execution policy for the two scripts | Operator, SSH session | Step 4 prints it |
| 6 | A route from the VM to PyPI | Operator, SSH session | Step 4, second block; kept in `pypi-route.txt` |
| 7 | The VM's map files against the listed hashes; which relief file is there | Operator, SSH session | Step 5 prints one line per file |
| 7a | Whether the VM has a FriBiDi library for Pillow, and who may add a file to `ContentRuntime\bin` | Operator, SSH session, then elevated | Step 6 prints `raqm True` or `False`; the folder is lab-provisioned |
| 8 | The size of production's repository; install time on the VM | Operator, SSH session | `git -C $HOME\relic-and-riddle count-objects -vH`; the update prints a time per step |
| 9 | How a verified backup is triggered and confirmed | Operator | His current practice under `LAB\rr-backup$`; the release writes `data/backup-status.json`, the old code does not |
| 10 | The value of `ELEVENLABS_VOICE_ID` | Operator | Reading production's `.env` (section 5) |
| 11 | Registering the one-time probe task as `LAB\rr-pipeline$` | Operator, elevated window | Step 12 shows it; `-SkipProbe` if it fails, then the health check of section 7 |
| 12 | The process shape of one bot pair | Operator, elevated window | The `Get-CimInstance` line of section 7 |
| 13 | Whether the deployer is installed, which launcher copy is in `ContentRuntime\tools`, whether the legacy tasks exist | Operator, elevated window | The `Get-ScheduledTask` line of step 8; `Get-FileHash C:\ProgramData\HNSHL\ContentRuntime\tools\lib\ContentReleaseHold.ps1` against the release's copy |
| 14 | Re-registering a legacy task from its exported file | Operator, elevated window | Only if the tasks are removed and wanted back (section 11) |
| 15 | Recovery after a dropped session or a timed-out promotion | Operator, on the VM | Cannot be rehearsed off the VM (the promotion script checks the computer name); the script logic was read by the builder and the reviewer |
| 15a | Whether the old commit's suite fails on the VM in the same seven tests as on the workstation | Operator, SSH session | Only during a rollback (section 8, item 3); the block prints the end of the run |
| 16 | The failure path with a route and without the `PIP_` lines | Nobody needs to: the procedure does not use it | It would be seen only if step 11's first two lines were left out |
| 17 | A posting pass, the daemon's first-start notifications, the first real booking and upload | Operator, with the lander reading the log | The first supervised run of section 7, scheduler paused |
| 18 | The fact sheets among production's 37 files (the sample has none) | Operator and lander | Step 7 lists them; after the install, the review card of the first run on such a topic shows which sheet was used. The move itself was rehearsed with two made-up sheets |

## 13. Review findings and where they are handled

| Finding | Status | Where |
|---|---|---|
| B1 (head review): the full suite cannot finish inside an install window | **Handled for this install** by `-WaitMinutes 720` and an accepted stop of 6 to 8 hours (step 9, section 3). **Open** for the automatic deployer, which therefore stays disabled (section 10) |
| B2 (head review): two settings are missing on production | Handled: section 5 |
| S7 (head review): after a rollback the old code would post a booking the release is holding | Handled: section 8, item 1 |
| M10 (head review) and the database rehearsal: the first start adds 9 topics and rewrites 30 | Handled: section 6 "First start", section 7 |
| F1 (fixes review): the in-window suite fails on production's own records | Handled: steps 7 and 10 move every modified file and every untracked record |
| F2 (fixes review): no booking step before a rollback | Handled: section 8, item 1 |
| Found in round 2 (builder): `-Rollback` to `b85bf5e` cannot finish, because that commit's suite fails since 2026-11-01 | Handled: the rollback is done by hand (section 8, item 3). Not yet seen by a reviewer. The script is unchanged |
| F3 (fixes review): both ways back needed PyPI | Handled: old pins staged (step 2), checked (step 4), pip tied to the stage (step 11, section 8), route recorded (step 4), paths stated (section 9) |
| F4 (fixes review): a map test fails without the marine files | Handled: step 5 |
| Found in round 2 (builder): a layout test fails without a FriBiDi library, and CI's Windows job cannot show it | Handled: step 6. Not yet seen by a reviewer |
| RELEASE.md B2: production is not on a tag; the rollback target was wrong | Handled: the elevated procedure; the target is `b85bf5e` (section 8) |
| RELEASE.md S5: a set `ELEVENLABS_VOICE_ID` that is not the narrator fails every real run | Handled in section 5; the current value is unknown |
| RELEASE.md S6: the earlier notes' steps could not be done in the order given | Handled: steps 2 and 3 |
| RELEASE.md S7: an old idle gate never goes idle while a booking is overdue | Not used by this install (the elevated script has its own check; no booking is open). It applies to the automatic deployer, which stays disabled |

Open decisions for the operator:

- Whether to run the rehearsal of section 1 before a window (recommended).
- Accepting a production stop of 6 to 8 hours (up to 12) for the suite.
- The legacy interactive tasks: remove or keep (section 11).
- When to resume the scheduler, the first topic, and the first post.
- In a rollback: starting the old code although its own suite fails in seven tests (section 8, item 3).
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
| Files put back (section 8, item 4) | `files put back: 17; tracked files modified again: 13`; `git status` the same as before step 10 and each file identical to the original; `data\host` moved into the stage. Run four times |

Not rehearsed, here or anywhere: anything on the VM; the promotion script (it refuses to run off the VM); the
whole suite in the section 1 blocks; the 27 production files outside the sample; a real fact sheet of
production's; the placing of the FriBiDi library; a dropped session.
