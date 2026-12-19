<#
.SYNOPSIS
Updates the application tree on the production VM inside the promotion window.
.DESCRIPTION
Run from the operator's SSH session (no elevation) after Promote-ContentRelease.ps1 has written
"stopped" to the hand-off flag. Expects the release staged beforehand in $Stage:
  rr-release.bundle        git bundle of the release (fetched into refs/remotes/stage/release)
  realesrgan_x4plus.onnx   the upscaler model (verified against its SHA-256)
  wheels\                  the wheels the release adds or changes, fetched on the workstation with
                           pip download --require-hashes --no-deps --only-binary=:all: --platform win_amd64
                           --python-version 3.11 -d wheels -r requirements.lock

Steps: check out the commit (production data files the release does not touch keep their local
changes), install requirements offline from the staged wheels against the release's hashed
requirements.lock (QF-76: every file checked against its sha256, no resolution, no network; a
missing or mismatched wheel stops the update, there is no PyPI fallback), place the model, run
the release check, then write
"ready <commit>". On any failure it returns the tree to the previous commit and signals that one
instead, so the pipeline restarts on the version that was running.

The release check (scripts/release_check.py, the same one the release deployer and the launcher run)
replaces the whole test suite, which took 7 h 27 min here with production stopped (17 Dec 2026) and
once filled the disk. It refuses to start below 5 GB free, loads this host's settings through
src/config.py without printing a value, imports every module, checks ffmpeg, FriBiDi, the fonts and
the model, and runs the pinned tests of scripts/release_check_tests.txt; it stops itself after
20 minutes (1.5 to 5.5 minutes on the development workstation). The whole suite runs on CI and in the
development test before a release is signed.

Run the release's own copy of this script. A copy from an earlier release (the running tree's, or one
kept in relic-release or relic-stage\scripts) runs the whole suite instead, and PowerShell keeps the
copy it started with even after the checkout. So, except with -Rollback, this script refuses (and
signals the previous commit) unless it is the target commit's own Update-ContentReleaseTree.ps1 and that
commit has scripts/release_check.py. -VerifyOnly makes the same two checks and nothing else, before
production is stopped (no hand-off flag needed; the release must already be fetched into the tree).

Rollback: the same procedure with the earlier tag and -Rollback. The target must be an ancestor of
the running commit. A release that has requirements.lock installs from it exactly as above; a
release from before the lock installs its requirements.txt the way it always did (staged wheels,
then PyPI), because it has no lock to check against (QF-76 review O1). Without -Rollback, or for a
commit that is not earlier, a release without the lock is refused. Likewise a release from before the
release check is verified with its own whole suite, as it was when it shipped (hours: plan the window
for it), and only on -Rollback to an earlier commit; any other release without the check is refused.
#>
param(
    [Parameter(Mandatory)][string]$Commit,
    [string]$App = "$HOME\relic-and-riddle",
    [string]$Stage = "$HOME\relic-stage",
    [string]$HandoffFlag = "$HOME\relic-promote.flag",
    [string]$ModelSha256 = '1dd781a70b7e849b473bf8cdb801f8cf1abfc42438de313048227691a854a3d3',
    [switch]$Rollback,
    [switch]$VerifyOnly
)
$ErrorActionPreference = 'Stop'
function Write-Step($text) { Write-Host ("[{0:HH:mm:ss}] {1}" -f (Get-Date), $text) }
function Invoke-Native([scriptblock]$Call, [string]$What) {
    & $Call
    if ($LASTEXITCODE) { throw "$What failed (exit $LASTEXITCODE)" }
}

$self = $PSCommandPath
function Get-ReleaseCopyProblem([string]$Target) {
    # $null when this copy is the target release's own script and the release has its release check.
    $script = 'deployment/windows/Update-ContentReleaseTree.ps1'
    if (-not (git ls-tree --name-only $Target -- scripts/release_check.py)) {
        return "the release $Target has no scripts/release_check.py, so this procedure would not check it"
    }
    $theirs = if (git ls-tree --name-only $Target -- $script) { (git show "${Target}:$script") -join "`n" } else { '' }
    $own = (Get-Content -LiteralPath $self -Raw) -replace "`r`n", "`n"
    if ($own.TrimEnd() -ne $theirs.TrimEnd()) {
        return "$self is not the release's own Update-ContentReleaseTree.ps1 (an older copy runs the whole suite); copy the release's ($Target`:$script) and run that"
    }
    return $null
}

if (-not $VerifyOnly -and -not ((Get-Content -LiteralPath $HandoffFlag -TotalCount 1 -ErrorAction SilentlyContinue) -match '^stopped')) {
    throw 'The pipeline is not stopped (no "stopped" in the hand-off flag); run Promote-ContentRelease.ps1 first.'
}
Set-Location $App
$python = Join-Path $App '.venv\Scripts\python.exe'
$previous = (git rev-parse HEAD).Trim()
$target = (git rev-parse "$Commit^{commit}").Trim()
if ($VerifyOnly) {
    $problem = Get-ReleaseCopyProblem $target
    if ($problem) { Write-Warning "Not ready: $problem."; exit 1 }
    Write-Step "Ready: this is $target's own Update-ContentReleaseTree.ps1 and the release has its release check. Nothing was changed."
    exit 0
}
Write-Step "Updating $previous -> $target"
try {
    if (-not $Rollback) {
        # Before anything changes: an older copy of this script would run the whole suite (7 h 27 min here).
        $problem = Get-ReleaseCopyProblem $target
        if ($problem) { throw $problem }
    }
    # A rollback must go to an earlier commit; only then may it reach a release from before the hashed lock.
    git merge-base --is-ancestor $target $previous
    $earlier = ($LASTEXITCODE -eq 0)
    if ($LASTEXITCODE -gt 1) { throw "checking whether $target is earlier than $previous failed (exit $LASTEXITCODE)" }
    if ($Rollback -and -not $earlier) { throw "-Rollback names $target, which is not an earlier commit than $previous." }
    # A file the release changes but production already holds identically (line endings aside) would block
    # checkout as a local change; take the release copy only when git sees no content difference.
    $releaseFiles = git diff --name-only HEAD $target
    foreach ($file in (git status --porcelain --untracked-files=no | ForEach-Object { $_.Substring(3) })) {
        if ($releaseFiles -contains $file) {
            if (git diff --ignore-cr-at-eol $target -- $file) { throw ("Production changed $file differently from the release, so the release was not installed. Production's copy holds this host's own state, written in place by code from before QF-111 (reviews, approvals, its own additions). Keep it: if data\host\$file does not exist yet, copy $file there; then restore the release's copy with git checkout -- $file and deploy again. The application reads data\host\ first, so nothing is lost.") }
            Invoke-Native { git checkout $target -- $file } "checkout of $file"
        }
    }
    Invoke-Native { git checkout --quiet --detach $target } 'checkout'
    Write-Step "Checked out $(git describe --tags --always HEAD)"

    if (Test-Path -LiteralPath (Join-Path $App 'requirements.lock')) {
        Invoke-Native { & $python -m pip install --quiet --disable-pip-version-check --require-hashes --no-deps --only-binary=:all: `
            --no-index --find-links (Join-Path $Stage 'wheels') -r requirements.lock } 'hashed offline install (stage the missing wheels; no PyPI fallback)'
        Write-Step 'Requirements installed (hashed, offline).'
    } elseif ($Rollback -and $earlier) {
        # A release from before the lock, installed the way it was when it shipped.
        & $python -m pip install --quiet --no-index --find-links (Join-Path $Stage 'wheels') -r requirements.txt
        if ($LASTEXITCODE) {
            Write-Step 'Offline install incomplete; installing from PyPI.'
            Invoke-Native { & $python -m pip install --quiet -r requirements.txt } 'pip install'
        }
        Write-Step 'Requirements installed (rollback to a release from before the hashed lock).'
    } else {
        throw 'The release has no hashed requirements.lock; an unhashed dependency install is refused (a rollback to an earlier release from before the lock: -Rollback).'
    }

    $model = Join-Path $App 'tools\models\realesrgan_x4plus.onnx'
    New-Item -ItemType Directory -Force (Split-Path $model) | Out-Null
    Copy-Item -Force (Join-Path $Stage 'realesrgan_x4plus.onnx') $model
    if ((Get-FileHash $model).Hash -ne $ModelSha256.ToUpper()) { throw 'Upscaler model hash mismatch.' }
    Write-Step 'Upscaler model placed and verified.'

    $env:PATH = 'C:\ProgramData\HNSHL\ContentRuntime\bin;' + $env:PATH
    if (Test-Path -LiteralPath (Join-Path $App 'scripts\release_check.py')) {
        # Not the whole suite (7 h 27 min here): the release check, at most 20 minutes (see the help above).
        Invoke-Native { & $python (Join-Path $App 'scripts\release_check.py') } 'release check'
        Write-Step 'Release check passed.'
    } elseif ($Rollback -and $earlier) {
        # A release from before the release check, verified the way it was when it shipped: its whole suite.
        Write-Step 'This earlier release has no release check; running its whole suite (hours).'
        Invoke-Native { & $python -m pytest -q -p no:cacheprovider -n 4 } 'test suite of a release from before the release check'
    } else {
        throw 'The release has no release check (scripts\release_check.py); only a rollback to an earlier release (-Rollback) is verified without it.'
    }
    Set-Content -LiteralPath $HandoffFlag -Value "ready $target" -Encoding ASCII
    Write-Step "ready $target"
} catch {
    Write-Warning "Update failed: $_. Returning to $previous."
    git checkout --quiet --detach $previous
    if (Test-Path -LiteralPath (Join-Path $App 'requirements.lock')) {
        & $python -m pip install --quiet --disable-pip-version-check --require-hashes --no-deps --only-binary=:all: -r requirements.lock
    } else {
        & $python -m pip install --quiet -r requirements.txt   # a previous release from before the hashed lock
    }
    Set-Content -LiteralPath $HandoffFlag -Value "ready $previous" -Encoding ASCII
    Write-Step "ready $previous (rolled back; the pipeline restarts on the previous version)"
    exit 1
}
