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

function Get-ContentReleaseCheckEnvironment {
    # What the deployer gives the release check: the runtime's bin first on PATH (ffmpeg, FriBiDi), as before, and the
    # git the deployer itself runs (deploy.json's git) named in RELIC_GIT with its folder last on PATH, in front of
    # nothing. The check's pinned tests call git by name and this account has none on PATH: v1.0.0-rc84 was refused
    # for it (2026-12-20). scripts/release_check.py finds git by the same rules itself (find_git), so a release with
    # that check also passes under a deployer from before this function; with it, a release from before that check
    # finds git on PATH. A git that is not a full path to a file (a bare name is on PATH already) adds nothing.
    param([Parameter(Mandatory)][string]$Bin, [string]$Git = '', [AllowEmptyString()][string]$Path = $env:PATH)
    $environment = @{ PATH = $Bin + ';' + $Path }
    if ($Git -and [IO.Path]::IsPathRooted($Git) -and (Test-Path -LiteralPath $Git -PathType Leaf)) {
        $environment.RELIC_GIT = $Git
        $environment.PATH = $environment.PATH.TrimEnd(';') + ';' + (Split-Path -Parent $Git)
    }
    return $environment
}

function Resolve-ContentWindowVerdict {
    # The launcher's verdict on the release check inside the window (logs\Pipeline\Hold.json, State verified), or $null
    # when none came within the deployer's wait. 'passed'; 'retry' when the check could not finish, which is no verdict
    # on the release; 'refuse' for everything else, as before: a step that ran and failed, a tree without the check, a
    # tree at another commit, a check that could not be started. The launcher says which in its Stopped field ('time':
    # the check's own limit or the launcher's 25-minute stop; 'disk': too little free disk; '' otherwise). A launcher
    # from before that field is read by its exit code (3) and its backstop wording ("the release check exceeded <n>
    # minutes", with no exit code). No verdict within the deployer's wait is a check that could not finish too.
    param([AllowNull()]$Verdict)
    if (-not $Verdict) { return 'retry' }
    if ($Verdict.Passed) { return 'passed' }
    if (@($Verdict.PSObject.Properties.Name) -contains 'Stopped') {
        if (@('time', 'disk') -contains [string]$Verdict.Stopped) { return 'retry' }
        return 'refuse'
    }
    if ($null -ne $Verdict.ExitCode -and "$($Verdict.ExitCode)" -eq '3') { return 'retry' }
    if ($null -eq $Verdict.ExitCode -and [string]$Verdict.Detail -match '^the release check exceeded \d+ minutes$') { return 'retry' }
    return 'refuse'
}

# A release whose check could not finish is tried again, but not at once: a try beside production costs up to 20
# minutes of the VM, a try in the window holds production for up to about 40. The tries in a row that could not
# finish are kept per tag and commit in logs\Deploy\retry.json until they are cleared (the tag installed and its
# daemon still up 3 minutes later, the tag refused, a newer release installed, or the operator's /deploy). Nothing
# decays with time. The next try waits 15, 30, then 60 minutes after the last. The sixth beside production, or the
# second in the window, pauses the tag: not refused, it waits for /deploy or a newer signed release. The window's
# budget is smaller because production is held there, so the load cannot be why it did not finish.
function Get-ContentReleaseRetryPolicy {
    [pscustomobject]@{ WaitMinutes = @(15, 30, 60); MaxBeside = 6; MaxWindow = 2; MostAheadMinutes = 60 }
}

function Get-ContentReleaseRetryWait {
    # Minutes to wait after the $Attempts-th try in a row that could not finish.
    param([Parameter(Mandatory)][int]$Attempts)
    $waits = (Get-ContentReleaseRetryPolicy).WaitMinutes
    $index = [Math]::Min([Math]::Max($Attempts, 1), $waits.Count) - 1
    return $waits[$index]
}

function ConvertFrom-ContentRetryEntry {
    # One retry.json entry as a record, or a throw naming what cannot be read. Tries dated after $NowUtc (a clock that
    # stepped back, a hand edit) are left out of the count and reported in FutureTries; a next_at further ahead than
    # the longest wait is brought back to it.
    param([Parameter(Mandatory)][string]$Tag, [Parameter(Mandatory)]$Entry, [Parameter(Mandatory)][datetime]$NowUtc)
    $policy = Get-ContentReleaseRetryPolicy
    if ([string]$Entry.commit -notmatch '^[0-9a-f]{40}$') { throw "the entry for $Tag has no commit" }
    $tries = @()
    $future = 0
    foreach ($try in @($Entry.tries)) {
        if ($null -eq $try) { continue }
        $where = [string]$try.where
        if (@('beside', 'window') -notcontains $where) { throw "a try of $Tag has no place (beside or window)" }
        $at = ConvertTo-ContentUtc $try.at
        if ($at -eq [datetime]::MinValue) { throw "a try of $Tag has no time" }
        if ($at -gt $NowUtc) { $future++; continue }
        $tries += [pscustomobject]@{ At = $at; Where = $where }
    }
    $next = ConvertTo-ContentUtc $Entry.next_at
    $mostAhead = $NowUtc.AddMinutes($policy.MostAheadMinutes)
    if ($next -gt $mostAhead) { $next = $mostAhead }
    $pausedAt = $null
    if ($Entry.paused_at) { $pausedAt = ConvertTo-ContentUtc $Entry.paused_at }
    [pscustomobject]@{
        Tag = $Tag; Commit = [string]$Entry.commit; Tries = $tries; Attempts = $tries.Count
        BesideTries = @($tries | Where-Object { $_.Where -eq 'beside' }).Count
        WindowTries = @($tries | Where-Object { $_.Where -eq 'window' }).Count
        MaxBeside = $policy.MaxBeside; MaxWindow = $policy.MaxWindow; NextAtUtc = $next
        Paused = ($null -ne $pausedAt); PausedAtUtc = $pausedAt; Reason = [string]$Entry.reason; FutureTries = $future
    }
}

function Read-ContentReleaseRetry {
    # The tag's tries in a row that could not finish, or $null when there are none for this tag and commit, or when its
    # entry cannot be read (Repair-ContentReleaseRetryFile says so once and removes it). Never throws.
    param(
        [Parameter(Mandatory)][string]$Path, [Parameter(Mandatory)][string]$Tag, [Parameter(Mandatory)][string]$Commit,
        [datetime]$NowUtc = [datetime]::UtcNow
    )
    try {
        $data = Read-ContentJson -Path $Path
        if (-not $data -or @($data.PSObject.Properties.Name) -notcontains $Tag) { return $null }
        $record = ConvertFrom-ContentRetryEntry -Tag $Tag -Entry $data.$Tag -NowUtc $NowUtc
        if ($record.Commit -ne $Commit) { return $null }
        return $record
    } catch { return $null }
}

function Write-ContentReleaseRetryFile {
    # Replaces $Tag's entry ($null removes it), keeping the others as they are.
    param([Parameter(Mandatory)][string]$Path, [Parameter(Mandatory)][string]$Tag, $Entry)
    $data = [ordered]@{}
    $existing = Read-ContentJson -Path $Path
    if ($existing) { foreach ($p in $existing.PSObject.Properties) { if ($p.Name -ne $Tag) { $data[$p.Name] = $p.Value } } }
    if ($null -ne $Entry) { $data[$Tag] = $Entry }
    Write-ContentJson -Path $Path -Value $data
}

function Add-ContentReleaseRetry {
    # Records one more try of $Tag that could not finish, beside production or in the window, and returns when the next
    # may start and whether the tag is now paused. KindTries and KindMax count this place's tries and its budget.
    param(
        [Parameter(Mandatory)][string]$Path,
        [Parameter(Mandatory)][string]$Tag,
        [Parameter(Mandatory)][string]$Commit,
        [Parameter(Mandatory)][string]$Reason,
        [Parameter(Mandatory)][ValidateSet('beside', 'window')][string]$Where,
        [datetime]$NowUtc = [datetime]::UtcNow
    )
    $policy = Get-ContentReleaseRetryPolicy
    $previous = Read-ContentReleaseRetry -Path $Path -Tag $Tag -Commit $Commit -NowUtc $NowUtc
    $tries = @()
    if ($previous) { $tries = @($previous.Tries) }
    $tries += [pscustomobject]@{ At = $NowUtc; Where = $Where }
    $beside = @($tries | Where-Object { $_.Where -eq 'beside' }).Count
    $window = @($tries | Where-Object { $_.Where -eq 'window' }).Count
    $paused = ($previous -and $previous.Paused) -or $beside -ge $policy.MaxBeside -or $window -ge $policy.MaxWindow
    $next = $NowUtc.AddMinutes((Get-ContentReleaseRetryWait -Attempts $tries.Count))
    $pausedAt = $null
    if ($paused) { $pausedAt = if ($previous -and $previous.PausedAtUtc) { $previous.PausedAtUtc.ToString('o') } else { $NowUtc.ToString('o') } }
    Write-ContentReleaseRetryFile -Path $Path -Tag $Tag -Entry ([ordered]@{
        commit = $Commit
        tries = @($tries | ForEach-Object { [ordered]@{ at = $_.At.ToString('o'); where = $_.Where } })
        next_at = $next.ToString('o'); paused_at = $pausedAt; reason = $Reason })
    $kindTries = if ($Where -eq 'window') { $window } else { $beside }
    $kindMax = if ($Where -eq 'window') { $policy.MaxWindow } else { $policy.MaxBeside }
    [pscustomobject]@{
        Tag = $Tag; Commit = $Commit; Where = $Where; Attempts = $tries.Count; KindTries = $kindTries; KindMax = $kindMax
        NextAtUtc = $next; Paused = [bool]$paused; Reason = $Reason
    }
}

function Get-ContentReleaseRetryFallback {
    # What a try that could not finish reports when its record could not be written (a full disk, a locked file): the
    # verdict stands (tried again, never refused), and the next try waits the first wait.
    param([Parameter(Mandatory)][ValidateSet('beside', 'window')][string]$Where, [datetime]$NowUtc = [datetime]::UtcNow)
    $policy = Get-ContentReleaseRetryPolicy
    [pscustomobject]@{
        Tag = ''; Commit = ''; Where = $Where; Attempts = 1; KindTries = 1
        KindMax = $(if ($Where -eq 'window') { $policy.MaxWindow } else { $policy.MaxBeside })
        NextAtUtc = $NowUtc.AddMinutes((Get-ContentReleaseRetryWait -Attempts 1)); Paused = $false; Reason = ''
    }
}

function Clear-ContentReleaseRetry {
    param([Parameter(Mandatory)][string]$Path, [Parameter(Mandatory)][string]$Tag)
    $existing = Read-ContentJson -Path $Path
    if ($existing -and @($existing.PSObject.Properties.Name) -contains $Tag) { Write-ContentReleaseRetryFile -Path $Path -Tag $Tag -Entry $null }
}

function Repair-ContentReleaseRetryFile {
    # Run once at the start of each deployer run. A retry.json that is not JSON is set aside as retry.json.bad; an entry
    # that cannot be read is removed; tries dated in the future are dropped and a next_at further ahead than the longest
    # wait is brought back. Returns one line for each, so each is logged once: the file no longer has it afterwards.
    param([Parameter(Mandatory)][string]$Path, [datetime]$NowUtc = [datetime]::UtcNow)
    $said = @()
    if (-not (Test-Path -LiteralPath $Path)) { return $said }
    $data = Read-ContentJson -Path $Path
    if ($null -eq $data -or $data -isnot [Management.Automation.PSCustomObject]) {
        Move-Item -LiteralPath $Path -Destination "$Path.bad" -Force
        return @("retry.json could not be read; set aside as retry.json.bad, and every tag starts its tries afresh.")
    }
    $kept = [ordered]@{}
    $changed = $false
    foreach ($p in $data.PSObject.Properties) {
        try { $record = ConvertFrom-ContentRetryEntry -Tag $p.Name -Entry $p.Value -NowUtc $NowUtc }
        catch { $said += "retry.json: the entry for $($p.Name) could not be read ($($_.Exception.Message)); removed, so its tries start afresh."; $changed = $true; continue }
        $entry = $p.Value
        if ($record.FutureTries -gt 0) {
            $said += "retry.json: $($record.FutureTries) try(s) of $($p.Name) dated after now (the clock stepped back?) are not counted; removed."
            $changed = $true
        }
        if ((ConvertTo-ContentUtc $entry.next_at) -gt $record.NextAtUtc) {
            $said += "retry.json: the next try of $($p.Name) was set more than $((Get-ContentReleaseRetryPolicy).MostAheadMinutes) minutes ahead; brought back to $($record.NextAtUtc.ToString('o'))."
            $changed = $true
        }
        $kept[$p.Name] = [ordered]@{
            commit = $record.Commit
            tries = @($record.Tries | ForEach-Object { [ordered]@{ at = $_.At.ToString('o'); where = $_.Where } })
            next_at = $record.NextAtUtc.ToString('o')
            paused_at = $(if ($record.PausedAtUtc) { $record.PausedAtUtc.ToString('o') } else { $null })
            reason = $record.Reason
        }
    }
    if ($changed) { Write-ContentJson -Path $Path -Value $kept }
    return $said
}

function Remove-ContentReleaseRetryOlder {
    # Drops the entries of tags that are not newer than the installed release: they can no longer be installed.
    # Returns the tags removed.
    param([Parameter(Mandatory)][string]$Path, [Parameter(Mandatory)][string]$Current)
    $running = ConvertTo-ContentReleaseVersion -Tag $Current
    $data = Read-ContentJson -Path $Path
    if (-not $running -or -not $data) { return @() }
    $kept = [ordered]@{}
    $removed = @()
    foreach ($p in $data.PSObject.Properties) {
        $version = ConvertTo-ContentReleaseVersion -Tag $p.Name
        if (-not $version -or (Compare-ContentReleaseVersion $version $running) -le 0) { $removed += $p.Name } else { $kept[$p.Name] = $p.Value }
    }
    if ($removed.Count) { Write-ContentJson -Path $Path -Value $kept }
    return $removed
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
