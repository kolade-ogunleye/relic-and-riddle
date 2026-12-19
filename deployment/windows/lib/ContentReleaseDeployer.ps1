$ErrorActionPreference = 'Stop'

# Helpers for Invoke-ContentReleaseDeployer.ps1. Kept free of host paths and identities so they
# can be tested on any machine. Windows PowerShell 5.1 compatible (the VM's shell).

function Invoke-ContentNative {
    # Runs a native command and returns its exit code and output. Windows PowerShell 5.1 turns a
    # native command's stderr into terminating errors under $ErrorActionPreference = 'Stop', and
    # git reports normal progress on stderr, so commands are run as processes instead.
    param(
        [Parameter(Mandatory)][string]$FilePath,
        [string[]]$ArgumentList = @(),
        [string]$WorkingDirectory = (Get-Location).Path,
        [hashtable]$Environment = @{},
        [string[]]$RemoveEnvironment = @(),
        [int]$TimeoutSeconds = 600
    )
    $quoted = foreach ($a in $ArgumentList) {
        if ($a -eq '') { '""' }
        elseif ($a -notmatch '[\s"]') { $a }
        else { '"' + ($a -replace '(\\*)"', '$1$1\"' -replace '(\\+)$', '$1$1') + '"' }
    }
    $process = [Diagnostics.Process]::new()
    try {
        $process.StartInfo.FileName = $FilePath
        $process.StartInfo.Arguments = ($quoted -join ' ')
        $process.StartInfo.WorkingDirectory = $WorkingDirectory
        $process.StartInfo.UseShellExecute = $false
        $process.StartInfo.CreateNoWindow = $true
        $process.StartInfo.RedirectStandardOutput = $true
        $process.StartInfo.RedirectStandardError = $true
        foreach ($name in $Environment.Keys) { $process.StartInfo.EnvironmentVariables[$name] = [string]$Environment[$name] }
        foreach ($name in $RemoveEnvironment) { $process.StartInfo.EnvironmentVariables.Remove($name) }
        if (-not $process.Start()) { throw "$FilePath did not start." }
        $stdout = $process.StandardOutput.ReadToEndAsync()
        $stderr = $process.StandardError.ReadToEndAsync()
        if (-not $process.WaitForExit($TimeoutSeconds * 1000)) {
            & "$env:SystemRoot/System32/taskkill.exe" /PID $process.Id /T /F | Out-Null
            $process.WaitForExit()
            throw "$([IO.Path]::GetFileName($FilePath)) exceeded $TimeoutSeconds seconds and was stopped."
        }
        $process.WaitForExit()
        [pscustomobject]@{ ExitCode = $process.ExitCode; Stdout = $stdout.Result; Stderr = $stderr.Result }
    } finally { $process.Dispose() }
}

function Invoke-ContentReleaseCheck {
    # The release check of a checked-out tree (scripts/release_check.py), the one entry point the elevated procedure
    # (Update-ContentReleaseTree.ps1) and the launcher (runtime/lib/ContentReleaseHold.ps1) run as well, never the whole
    # suite: that took 7 h 27 min on the VM. Returns ExitCode, Stdout, Stderr and Retry. Retry is true when the check
    # could not finish here, which is no verdict on the release: it stopped at its own 20-minute limit or found too
    # little free disk (exit 3), or it outlived $TimeoutSeconds, the backstop for a check that cannot stop itself (its
    # process tree is stopped). The deployer tries such a release again later. A check that ran and failed (exit 1),
    # or a tree without the check (a release from before it: its whole suite cannot finish within any limit this
    # deployer has), is a verdict: Retry is false and the release is refused.
    param(
        [Parameter(Mandatory)][string]$Python,
        [Parameter(Mandatory)][string]$Tree,
        [string[]]$Arguments = @(),
        [hashtable]$Environment = @{},
        [string[]]$RemoveEnvironment = @(),
        [int]$TimeoutSeconds = 1500
    )
    $check = Join-Path $Tree 'scripts\release_check.py'
    if (-not (Test-Path -LiteralPath $check)) {
        return [pscustomobject]@{ ExitCode = -1; Stdout = ''; Stderr = 'This release has no release check (scripts\release_check.py).'; Retry = $false }
    }
    try {
        $r = Invoke-ContentNative -FilePath $Python -ArgumentList (@($check) + $Arguments) -WorkingDirectory $Tree `
            -Environment $Environment -RemoveEnvironment $RemoveEnvironment -TimeoutSeconds $TimeoutSeconds
    } catch {
        return [pscustomobject]@{ ExitCode = $null; Stdout = ''; Stderr = "The release check did not finish: $_"; Retry = $true }
    }
    [pscustomobject]@{ ExitCode = $r.ExitCode; Stdout = $r.Stdout; Stderr = $r.Stderr; Retry = ($r.ExitCode -eq 3) }
}

function Resolve-ContentWindowVerdict {
    # The launcher's verdict on the release check inside the window (logs\Pipeline\Hold.json, State verified), or $null
    # when none came within the deployer's wait. 'passed'; 'retry' when the check could not finish, which is no verdict
    # on the release: it stopped at its own limit or found too little free disk (exit 3), the launcher stopped it at
    # its backstop (ContentReleaseHold.ps1: no exit code, "the release check exceeded <n> minutes"), or no verdict came
    # within the wait; 'refuse' for everything else, as before: a step that ran and failed, a tree without the check,
    # a tree at another commit, a check that could not be started.
    param([AllowNull()]$Verdict)
    if (-not $Verdict) { return 'retry' }
    if ($Verdict.Passed) { return 'passed' }
    if ($null -ne $Verdict.ExitCode -and "$($Verdict.ExitCode)" -eq '3') { return 'retry' }
    if ($null -eq $Verdict.ExitCode -and [string]$Verdict.Detail -match '^the release check exceeded \d+ minutes$') { return 'retry' }
    return 'refuse'
}

# A release whose check could not finish is tried again, but not at once: each try of the check costs up to 20
# minutes of the VM beside production, or holds production for up to 30 inside the window. The wait after the
# n-th try that could not finish is 15, 30, then 60 minutes; the sixth within 24 hours pauses the tag until the
# operator sends /deploy or a newer signed release arrives. A paused tag is not refused (logs\Deploy\retry.json).
function Get-ContentReleaseRetryPolicy {
    [pscustomobject]@{ WaitMinutes = @(15, 30, 60); MaxAttempts = 6; WindowHours = 24 }
}

function Get-ContentReleaseRetryWait {
    # Minutes to wait after the $Attempts-th try in a row that could not finish.
    param([Parameter(Mandatory)][int]$Attempts)
    $waits = (Get-ContentReleaseRetryPolicy).WaitMinutes
    $index = [Math]::Min([Math]::Max($Attempts, 1), $waits.Count) - 1
    return $waits[$index]
}

function Read-ContentReleaseRetry {
    # The tag's tries that could not finish, from retry.json, or $null when there are none for this tag and commit.
    param([Parameter(Mandatory)][string]$Path, [Parameter(Mandatory)][string]$Tag, [Parameter(Mandatory)][string]$Commit)
    $data = Read-ContentJson -Path $Path
    if (-not $data -or @($data.PSObject.Properties.Name) -notcontains $Tag) { return $null }
    $entry = $data.$Tag
    if (-not $entry -or [string]$entry.commit -ne $Commit) { return $null }
    $failures = @(@($entry.failures) | Where-Object { $null -ne $_ -and "$_" -ne '' } | ForEach-Object { ConvertTo-ContentUtc $_ })
    $pausedAt = if ($entry.paused_at) { ConvertTo-ContentUtc $entry.paused_at } else { $null }
    [pscustomobject]@{
        Tag = $Tag; Commit = $Commit; Failures = $failures; Attempts = $failures.Count
        MaxAttempts = (Get-ContentReleaseRetryPolicy).MaxAttempts; NextAtUtc = (ConvertTo-ContentUtc $entry.next_at)
        Paused = ($null -ne $pausedAt); PausedAtUtc = $pausedAt; Reason = [string]$entry.reason
    }
}

function Write-ContentReleaseRetryFile {
    param([Parameter(Mandatory)][string]$Path, [Parameter(Mandatory)][string]$Tag, $Entry)
    $data = [ordered]@{}
    $existing = Read-ContentJson -Path $Path
    if ($existing) { foreach ($p in $existing.PSObject.Properties) { if ($p.Name -ne $Tag) { $data[$p.Name] = $p.Value } } }
    if ($null -ne $Entry) { $data[$Tag] = $Entry }
    Write-ContentJson -Path $Path -Value $data
}

function Add-ContentReleaseRetry {
    # Records one more try of $Tag that could not finish and returns when the next may start. Tries older than 24 hours
    # no longer count. The sixth within 24 hours pauses the tag; a paused tag stays paused until Clear-ContentReleaseRetry
    # (the operator's /deploy, or the tag is installed or refused).
    param(
        [Parameter(Mandatory)][string]$Path,
        [Parameter(Mandatory)][string]$Tag,
        [Parameter(Mandatory)][string]$Commit,
        [Parameter(Mandatory)][string]$Reason,
        [datetime]$NowUtc = [datetime]::UtcNow
    )
    $policy = Get-ContentReleaseRetryPolicy
    $previous = Read-ContentReleaseRetry -Path $Path -Tag $Tag -Commit $Commit
    $since = $NowUtc.AddHours(-$policy.WindowHours)
    $failures = @()
    if ($previous) { $failures = @($previous.Failures | Where-Object { $_ -gt $since }) }
    $failures += $NowUtc
    $paused = ($previous -and $previous.Paused) -or $failures.Count -ge $policy.MaxAttempts
    $next = $NowUtc.AddMinutes((Get-ContentReleaseRetryWait -Attempts $failures.Count))
    $pausedAt = $null
    if ($paused) { $pausedAt = if ($previous -and $previous.PausedAtUtc) { $previous.PausedAtUtc.ToString('o') } else { $NowUtc.ToString('o') } }
    Write-ContentReleaseRetryFile -Path $Path -Tag $Tag -Entry ([ordered]@{
        commit = $Commit; failures = @($failures | ForEach-Object { $_.ToString('o') }); next_at = $next.ToString('o')
        paused_at = $pausedAt; reason = $Reason })
    [pscustomobject]@{
        Tag = $Tag; Commit = $Commit; Attempts = $failures.Count; MaxAttempts = $policy.MaxAttempts
        NextAtUtc = $next; Paused = [bool]$paused; Reason = $Reason
    }
}

function Clear-ContentReleaseRetry {
    param([Parameter(Mandatory)][string]$Path, [Parameter(Mandatory)][string]$Tag)
    $existing = Read-ContentJson -Path $Path
    if ($existing -and @($existing.PSObject.Properties.Name) -contains $Tag) { Write-ContentReleaseRetryFile -Path $Path -Tag $Tag -Entry $null }
}

function ConvertTo-ContentReleaseVersion {
    # v1.2.3 or v1.2.3-rcN; a final release sorts after its release candidates. Anything else is
    # not a release tag.
    param([Parameter(Mandatory)][AllowEmptyString()][string]$Tag)
    if ($Tag -notmatch '^v(\d+)\.(\d+)\.(\d+)(?:-rc(\d+))?$') { return $null }
    $rc = if ($Matches[4]) { [int]$Matches[4] } else { [int]::MaxValue }
    [pscustomobject]@{ Tag = $Tag; Key = [long[]]@([long]$Matches[1], [long]$Matches[2], [long]$Matches[3], [long]$rc) }
}

function Compare-ContentReleaseVersion {
    param([Parameter(Mandatory)]$Left, [Parameter(Mandatory)]$Right)
    for ($i = 0; $i -lt 4; $i++) {
        if ($Left.Key[$i] -ne $Right.Key[$i]) { return [Math]::Sign($Left.Key[$i] - $Right.Key[$i]) }
    }
    return 0
}

function Select-ContentReleaseCandidate {
    # The newest release tag newer than the running one, skipping tags already turned down.
    param(
        [string[]]$Tags = @(),
        [Parameter(Mandatory)][AllowEmptyString()][string]$Current,
        [string[]]$Rejected = @()
    )
    $running = ConvertTo-ContentReleaseVersion -Tag $Current
    if (-not $running) { return $null }
    $best = $null
    foreach ($tag in $Tags) {
        if ($Rejected -contains $tag) { continue }
        $version = ConvertTo-ContentReleaseVersion -Tag $tag
        if (-not $version -or (Compare-ContentReleaseVersion $version $running) -le 0) { continue }
        if (-not $best -or (Compare-ContentReleaseVersion $version $best) -gt 0) { $best = $version }
    }
    if ($best) { return $best.Tag }
    return $null
}

function Test-ContentReleaseSignature {
    # A release is installed only if its annotated tag carries an SSH signature from the pinned
    # signer (the operator's smartcard key). The signer list is installed by host administration
    # and is read-only to the deployer, so neither a repository write nor this account can widen it.
    param(
        [Parameter(Mandatory)][string]$Git,
        [Parameter(Mandatory)][string]$App,
        [Parameter(Mandatory)][string]$Tag,
        [Parameter(Mandatory)][string]$SignersFile,
        [Parameter(Mandatory)][string]$Signer
    )
    $type = Invoke-ContentGit -Git $Git -App $App -Arguments @('cat-file', '-t', "refs/tags/$Tag")
    if ($type.ExitCode -ne 0 -or $type.Stdout.Trim() -ne 'tag') {
        return [pscustomobject]@{ Valid = $false; Detail = "$Tag is not an annotated tag" }
    }
    $signers = $SignersFile.Replace('\', '/')
    $check = Invoke-ContentGit -Git $Git -App $App -Arguments @('-c', 'gpg.format=ssh', '-c', "gpg.ssh.allowedSignersFile=$signers",
        'verify-tag', $Tag)
    $good = $check.ExitCode -eq 0 -and $check.Stderr -match ('Good "git" signature for ' + [regex]::Escape($Signer) + ' with ')
    $detail = if ($good) { "signed by $Signer" } else { "$Tag has no valid signature from $Signer" }
    [pscustomobject]@{ Valid = $good; Detail = $detail }
}

function Invoke-ContentGit {
    # git as the deployer on a checkout another account owns: trust exactly this one directory.
    param(
        [Parameter(Mandatory)][string]$Git,
        [Parameter(Mandatory)][string]$App,
        [Parameter(Mandatory)][string[]]$Arguments,
        [hashtable]$Environment = @{},
        [int]$TimeoutSeconds = 600
    )
    $safe = $App.Replace('\', '/')
    Invoke-ContentNative -FilePath $Git -ArgumentList (@('-c', "safe.directory=$safe", '-C', $App) + $Arguments) `
        -WorkingDirectory $App -Environment $Environment -TimeoutSeconds $TimeoutSeconds
}

function Assert-ContentGit {
    param([Parameter(Mandatory)]$Result, [Parameter(Mandatory)][string]$What)
    if ($Result.ExitCode -ne 0) { throw "$What failed (exit $($Result.ExitCode)): $($Result.Stderr.Trim())" }
    return $Result.Stdout
}

function Test-ContentEarlierRelease {
    # True when $Target is the checked-out HEAD or one of its ancestors: going there is a rollback, which may
    # reach a release from before the hashed lock (QF-76 review O1). False for a forward release. A git error
    # throws, so an unreadable history never counts as a rollback.
    param([Parameter(Mandatory)][string]$Git, [Parameter(Mandatory)][string]$App, [Parameter(Mandatory)][string]$Target)
    $head = (Assert-ContentGit (Invoke-ContentGit -Git $Git -App $App -Arguments @('rev-parse', 'HEAD')) 'reading HEAD').Trim()
    $ancestry = Invoke-ContentGit -Git $Git -App $App -Arguments @('merge-base', '--is-ancestor', $Target, $head)
    if ($ancestry.ExitCode -eq 0) { return $true }
    if ($ancestry.ExitCode -eq 1) { return $false }
    throw "checking whether $Target is an earlier release failed (exit $($ancestry.ExitCode)): $($ancestry.Stderr.Trim())"
}

function Get-ContentRequirementsInstall {
    # The pip arguments that install a checked-out tree's dependencies (QF-76). The release's requirements.lock
    # is uv's hashed export of uv.lock (CI fails when it differs): --require-hashes refuses any file whose
    # sha256 is not listed, --no-deps installs exactly the locked set, and --only-binary never runs a package's
    # build script. Only a tree from before the lock installs its requirements.txt as it always did: reachable
    # by a rollback (an ancestor of the running release, or restoring the previous release), never by a
    # forward release (-RequireHashedLock).
    param([Parameter(Mandatory)][string]$App, [switch]$RequireHashedLock)
    if (Test-Path -LiteralPath (Join-Path $App 'requirements.lock')) {
        return @('-m', 'pip', 'install', '--quiet', '--disable-pip-version-check', '--require-hashes', '--no-deps',
                 '--only-binary=:all:', '-r', 'requirements.lock')
    }
    if ($RequireHashedLock) { throw 'The release has no hashed requirements.lock; an unhashed dependency install is refused.' }
    return @('-m', 'pip', 'install', '--quiet', '--disable-pip-version-check', '-r', 'requirements.txt')
}

function Update-ContentTree {
    # Moves the checkout to $Target. A production data file the release also changes keeps
    # production's copy unless the two differ only in line endings (then the release's is taken);
    # a real difference stops the update. Requirements are installed when they changed, from the
    # release's hashed requirements.lock (QF-76: every file checked against its sha256, no dependency
    # resolution, wheels only). -RequireHashedLock (a forward release) refuses a tree without that lock; without
    # the switch (a rollback to an earlier release, or restoring the previous one: Test-ContentEarlierRelease) a
    # tree from before the lock reinstalls the way it was installed.
    param(
        [Parameter(Mandatory)][string]$Git,
        [Parameter(Mandatory)][string]$App,
        [Parameter(Mandatory)][string]$Target,
        [Parameter(Mandatory)][string]$Python,
        [switch]$RequireHashedLock
    )
    $head = (Assert-ContentGit (Invoke-ContentGit -Git $Git -App $App -Arguments @('rev-parse', 'HEAD')) 'reading HEAD').Trim()
    $releaseFiles = @((Assert-ContentGit (Invoke-ContentGit -Git $Git -App $App -Arguments @('diff', '--name-only', $head, $Target)) 'listing release files') -split "`n" |
        ForEach-Object { $_.Trim() } | Where-Object { $_ })
    $status = Assert-ContentGit (Invoke-ContentGit -Git $Git -App $App -Arguments @('status', '--porcelain', '--untracked-files=no')) 'reading local changes'
    foreach ($line in ($status -split "`n" | Where-Object { $_.Trim() })) {
        $file = $line.Substring(3).Trim()
        if ($releaseFiles -notcontains $file) { continue }
        $difference = Invoke-ContentGit -Git $Git -App $App -Arguments @('diff', '--ignore-cr-at-eol', $Target, '--', $file)
        if ($difference.Stdout.Trim()) { throw ("Production changed $file differently from the release, so the release was not installed. Production's copy holds this host's own state, written in place by code from before QF-111 (reviews, approvals, its own additions). Keep it: if data\host\$file does not exist yet, copy $file there; then restore the release's copy with git checkout -- $file and deploy again. The application reads data\host\ first, so nothing is lost.") }
        Assert-ContentGit (Invoke-ContentGit -Git $Git -App $App -Arguments @('checkout', $Target, '--', $file)) "checkout of $file" | Out-Null
    }
    Assert-ContentGit (Invoke-ContentGit -Git $Git -App $App -Arguments @('checkout', '--quiet', '--detach', $Target)) 'checkout' | Out-Null
    $requirements = Invoke-ContentGit -Git $Git -App $App -Arguments @('diff', '--quiet', $head, $Target, '--', 'requirements.txt', 'requirements.lock')
    if ($requirements.ExitCode -ne 0) {
        $install = Get-ContentRequirementsInstall -App $App -RequireHashedLock:$RequireHashedLock
        $pip = Invoke-ContentNative -FilePath $Python -ArgumentList $install -WorkingDirectory $App -TimeoutSeconds 1800
        if ($pip.ExitCode -ne 0) { throw "Installing the release's requirements failed (exit $($pip.ExitCode)): $($pip.Stderr.Trim())" }
    }
    [pscustomobject]@{ Previous = $head; Current = $Target; RequirementsChanged = ($requirements.ExitCode -ne 0) }
}

function Read-ContentJson {
    param([Parameter(Mandatory)][string]$Path)
    try { return (Get-Content -LiteralPath $Path -Raw -ErrorAction Stop | ConvertFrom-Json) } catch { return $null }
}

function Write-ContentJson {
    param([Parameter(Mandatory)][string]$Path, [Parameter(Mandatory)]$Value)
    $temporary = "$Path.tmp"
    $Value | ConvertTo-Json -Depth 5 | Set-Content -LiteralPath $temporary -Encoding UTF8
    Move-Item -LiteralPath $temporary -Destination $Path -Force
}

function ConvertTo-ContentUtc {
    # Timestamps in the state files are ISO 8601 UTC. Windows PowerShell 5.1 leaves them as text and
    # a plain [datetime] cast turns them into local time, which then compares wrongly with UtcNow.
    param([Parameter(Mandatory)][AllowNull()]$Value)
    if ($null -eq $Value -or $Value -eq '') { return [datetime]::MinValue }
    if ($Value -is [datetime]) { return $Value.ToUniversalTime() }
    return [DateTimeOffset]::Parse([string]$Value, [Globalization.CultureInfo]::InvariantCulture).UtcDateTime
}

function Wait-ContentCondition {
    # Polls $Condition until it returns something truthy or the time runs out ($null).
    param(
        [Parameter(Mandatory)][scriptblock]$Condition,
        [Parameter(Mandatory)][double]$Minutes,
        [double]$PollSeconds = 3
    )
    $deadline = [datetime]::UtcNow.AddMinutes($Minutes)
    do {
        $value = & $Condition
        if ($value) { return $value }
        Start-Sleep -Milliseconds ([int]($PollSeconds * 1000))
    } while ([datetime]::UtcNow -lt $deadline)
    return $null
}
