#Requires -Version 5.1
<#
.SYNOPSIS
Installs new signed releases on the production VM without an administrator.
.DESCRIPTION
Starts every minute as LAB\rr-deploy$ (task RelicAndRiddle-ReleaseDeployer-Unattended) and checks
GitHub every 2 minutes, or at once after /deploy in the production bot. Its installed copy lives
in ContentRuntime\tools\deploy, which this account can read but not change.

1. Fetches release tags (v1.2.3 / v1.2.3-rcN) from GitHub over SSH with a read-only deploy key.
   Nothing connects to the VM; the key can read the repository and nothing else.
2. Takes the newest tag newer than the running one only if it carries an SSH signature from the
   pinned signer (the operator's smartcard). Unsigned or wrongly signed tags are refused.
3. Runs the release's release check (scripts/release_check.py --beside-production: disk, imports,
   ffmpeg/FriBiDi/fonts and the pinned tests, at most 20 minutes; not the whole suite, which took
   7 h 27 min on this VM and runs on CI and in the development test before signing) in a separate
   worktree while production keeps running.
4. Waits until production is idle (scripts/release_gate.py: no run in flight, no open review, no
   post due, no daemon job, clear of the daily run; and no backup running).
5. Holds the pipeline through its launcher (control\Pipeline.hold): the worker tree stops while
   the managed task keeps running. Checks the release out, installs changed requirements, then
   asks the launcher to run the release check under LAB\rr-pipeline$ with production's own
   settings and model (at most 25 minutes; the deployer waits 30).
6. On a pass it releases the hold, the launcher restarts the daemon on the new release, and the
   daemon must still be running 3 minutes later. On a failure the tree returns to the previous
   release, the hold is released and the tag is not retried.

A check that could not finish (its time limit or too little free disk, as the launcher's Stopped field or
exit 3 says; the launcher's 25-minute stop; no verdict within the deployer's 30 minutes; the backstop
beside production), and a deployment interrupted while holding, updating or verifying (a restart or a
power loss), is no verdict on the release: the tree still returns to the previous release, but the tag is
not refused. It is tried again after 15, 30, then 60 minutes, and a check beside production is tried
again only once production is idle. The sixth such try in a row beside production, or the second in the
window, pauses the tag (not refused): /deploy tries it again, and a newer signed release replaces it
(logs\Deploy\retry.json). A failure of that bookkeeping is logged and never changes the verdict.

Every outcome is written to control\release.json (the daemon reports it in Telegram) and to the
Application event log (5010 installed, 5011 refused or rolled back). It never reads .env (its
account is denied it), never changes identities, ACLs, tasks or the backup, and never changes the
pipeline's launch mode (live since 2026-10-25). A tree not at a release tag (a manual change) pauses it.
#>
[CmdletBinding()]
param([switch]$CheckOnly)
$ErrorActionPreference = 'Stop'
if ($env:COMPUTERNAME -ne 'CONTENTCLIENTWI') { throw 'The release deployer is restricted to CONTENTCLIENTWI.' }
$identity = [Security.Principal.WindowsIdentity]::GetCurrent().Name
if ($identity -ine 'LAB\rr-deploy$') { throw 'Release deployer identity mismatch.' }

. (Join-Path $PSScriptRoot 'lib/ContentReleaseDeployer.ps1')
$root = Split-Path (Split-Path $PSScriptRoot -Parent) -Parent   # ContentRuntime\tools\deploy -> ContentRuntime
$manifest = Get-Content -LiteralPath (Join-Path $root 'launch.json') -Raw | ConvertFrom-Json
$settings = Get-Content -LiteralPath (Join-Path $root 'deploy.json') -Raw | ConvertFrom-Json
$app = [string]$manifest.app_root
$python = Join-Path $app '.venv\Scripts\python.exe'
$git = [string]$settings.git
$logs = Join-Path $root 'logs\Deploy'
$statePath = Join-Path $logs 'state.json'
$statusPath = Join-Path $logs 'status.json'
$rejectedPath = Join-Path $logs 'rejected.json'
$logPath = Join-Path $logs 'deployer.log'
$holdPath = Join-Path $root 'control\Pipeline.hold'
$verifyPath = Join-Path $root 'control\Pipeline.verify'
$stopPath = Join-Path $root 'control\Pipeline.stop'
$receiptPath = Join-Path $root 'control\release.json'
$holdStatePath = Join-Path $root 'logs\Pipeline\Hold.json'
$runRecordPath = Join-Path $root 'logs\Pipeline\Run.pid.json'
$backupRecordPath = Join-Path $root 'logs\Backup\Run.pid.json'
$staging = Join-Path $root 'staging'
$checkPath = Join-Path $logs 'last-check.json'
$requestPath = Join-Path $root 'logs\Pipeline\deploy.request'
$retryPath = Join-Path $logs 'retry.json'
$gateScript = Join-Path $app 'scripts\release_gate.py'   # from the running release (trusted), never the candidate

function Write-Log([string]$Text) {
    if ((Test-Path -LiteralPath $logPath) -and (Get-Item -LiteralPath $logPath).Length -gt 5MB) {
        Move-Item -LiteralPath $logPath -Destination "$logPath.1" -Force
    }
    Add-Content -LiteralPath $logPath -Value ('{0:o} {1}' -f [datetime]::UtcNow, $Text) -Encoding UTF8
}
function Set-Status([string]$Text, [string]$Tag = '', $NextAtUtc = $null) {
    # NextAtUtc: when a waiting tag is tried again; the daemon shows it in the operator's time zone beside the UTC in
    # the text (this account cannot read .env, where that zone is set).
    $status = [ordered]@{ AtUtc = [datetime]::UtcNow.ToString('o'); Status = $Text; Tag = $Tag }
    if ($NextAtUtc) { $status.NextAtUtc = ([datetime]$NextAtUtc).ToString('o') }
    Write-ContentJson -Path $statusPath -Value $status
    Write-Log $Text
}
function Invoke-RetryBookkeeping([string]$What, [scriptblock]$Action) {
    # retry.json is bookkeeping: a failure to read or write it (a full disk, a locked file) is logged, and the verdict
    # already reached stands. It never turns a pass or a retry into a refusal, and never keeps production held.
    try { & $Action }
    catch {
        $problem = $_
        try { Write-Log "Retry bookkeeping failed ($What); the verdict stands: $problem" } catch { }   # not even a log line stops it
        $null
    }
}
function Write-Event([int]$Id, [string]$Text) {
    $type = if ($Id -eq 5010) { 'Information' } else { 'Error' }
    try { Write-EventLog -LogName Application -Source 'HNSHL-ContentRuntime' -EventId $Id -EntryType $type -Message $Text }
    catch { Write-Log "Could not write event ${Id}: $_" }
}
function Get-Rejected {
    $data = Read-ContentJson -Path $rejectedPath
    if (-not $data) { return @() }
    return @($data.PSObject.Properties.Name)
}
function Add-Rejected([string]$Tag, [string]$Reason) {
    $data = [ordered]@{}
    $existing = Read-ContentJson -Path $rejectedPath
    if ($existing) { foreach ($p in $existing.PSObject.Properties) { $data[$p.Name] = $p.Value } }
    $data[$Tag] = [ordered]@{ Reason = $Reason; AtUtc = [datetime]::UtcNow.ToString('o') }
    Write-ContentJson -Path $rejectedPath -Value $data
}
function Write-Receipt([string]$Tag, [string]$Outcome, [string]$Previous, [string]$Running, [string]$Reason = '', $Retry = $null,
                       [string]$Interrupted = '') {
    $receipt = [ordered]@{
        tag = $Tag; outcome = $Outcome; previous = $Previous; running = $Running; reason = $Reason
        at = [datetime]::UtcNow.ToString('o')
    }
    if ($Retry) {
        # Not refused: the daemon says it is tried again, or paused until /deploy (Add-ContentReleaseRetry).
        $receipt.retry = $true; $receipt.where = $Retry.Where; $receipt.attempt = $Retry.KindTries
        $receipt.attempts_max = $Retry.KindMax; $receipt.paused = [bool]$Retry.Paused; $receipt.next_at = $Retry.NextAtUtc.ToString('o')
        if ($Retry.Unrecorded) { $receipt.unrecorded = $true }   # paused because the try could not be recorded
    }
    if ($Interrupted) { $receipt.interrupted = $Interrupted }  # the phase a restart or power loss cut short
    Write-ContentJson -Path $receiptPath -Value $receipt
}
function Get-RetryPlace($Retry) { if ($Retry.Where -eq 'window') { 'in the window' } else { 'beside production' } }
function Get-RetryNote($Retry) {
    if ($Retry.Paused -and $Retry.Unrecorded) {
        return ' Paused, not refused: this try could not be recorded in retry.json, so production is not held for it again: /deploy tries it again, and a newer signed release replaces it.'
    }
    if ($Retry.Paused) {
        return " Paused after $($Retry.KindTries) tries in a row $(Get-RetryPlace $Retry) that could not finish; not refused: /deploy tries it again, and a newer signed release replaces it."
    }
    return (' Not refused: try {0} of {1} {2} could not finish; the next starts after {3:HH:mm} UTC, once production is idle.' -f
        $Retry.KindTries, $Retry.KindMax, (Get-RetryPlace $Retry), $Retry.NextAtUtc)
}
function Register-Retry([string]$Tag, [string]$Commit, [string]$Reason, [string]$Where) {
    # One more try that could not finish. If retry.json cannot be written, the try is still not refused (fallback).
    $again = Invoke-RetryBookkeeping "recording a try of $Tag" {
        Add-ContentReleaseRetry -Path $retryPath -Tag $Tag -Commit $Commit -Reason $Reason -Where $Where
    }
    if (-not $again) {
        $again = Get-ContentReleaseRetryFallback -Where $Where
        if ($Where -eq 'window') {
            # Fail safe (R3 review R2-L1): with no record there is no count, and every idle window would hold
            # production again for a tag that could not finish. A try in the window that cannot be recorded pauses the
            # tag instead; Restore-Previous keeps that pause in state.json. Beside production nothing is held, so the
            # first wait is enough there.
            $again.Paused = $true
            $again | Add-Member -NotePropertyName Unrecorded -NotePropertyValue $true
        }
    }
    return $again
}
function Clear-Retry([string]$Tag) {
    [void](Invoke-RetryBookkeeping "clearing the tries of $Tag" { Clear-ContentReleaseRetry -Path $retryPath -Tag $Tag })
}
function Get-ProductionBusy {
    # What keeps production from being idle, or '' when it is idle: the running release's gate (no run in flight,
    # no review decision waiting, no post due, no daemon job, clear of the daily run; a gate that does not answer
    # within 60 s stops this run) and the backup.
    $gate = Invoke-ContentNative -FilePath $python -ArgumentList @('-I', $gateScript, '--db', (Join-Path $app 'data\pipeline.db')) `
        -WorkingDirectory $app -TimeoutSeconds 60
    if ($gate.ExitCode -ne 0) {
        $why = $gate.Stdout.Trim()
        try { $why = (($gate.Stdout | ConvertFrom-Json).reasons) -join '; ' } catch { }
        return "production to be idle: $why"
    }
    $backup = Read-ContentJson -Path $backupRecordPath
    if ($backup -and -not $backup.Completed -and (Get-Process -Id $backup.WorkerPid -ErrorAction SilentlyContinue)) {
        return 'the backup to finish.'
    }
    return ''
}
function Get-HoldState { Read-ContentJson -Path $holdStatePath }
function Get-TagAt([string]$Commit) {
    $r = Invoke-ContentGit -Git $git -App $app -Arguments @('describe', '--exact-match', '--tags', '--match', 'v*', $Commit)
    if ($r.ExitCode -eq 0) { return $r.Stdout.Trim() }
    return ''
}
function Request-Hold([string]$Tag, [string]$Commit) {
    # Returns once the launcher confirms the worker tree has stopped.
    $since = [datetime]::UtcNow
    Set-Content -LiteralPath $holdPath -Value "$Tag $Commit" -Encoding ASCII
    $held = Wait-ContentCondition -Minutes 6 -Condition {
        $s = Get-HoldState
        if ($s -and $s.State -in 'held', 'verifying', 'verified' -and (ConvertTo-ContentUtc $s.AtUtc) -ge $since.AddSeconds(-1)) { $s }
    }
    return [bool]$held
}
function Clear-Hold {
    Remove-Item -LiteralPath $verifyPath -Force -ErrorAction SilentlyContinue
    Remove-Item -LiteralPath $holdPath -Force -ErrorAction SilentlyContinue
}
function Restore-Previous($State, [string]$Reason, [switch]$Retry, [string]$Interrupted = '') {
    # Back to the release that was running. If that fails too, the hold stays: a half-updated tree
    # must not run. The launcher alerts after 3 hours held; the event below alerts at once.
    # -Retry: the check could not finish, or the deployer was interrupted before the release ran (no verdict on the
    # release): the same rollback, but the tag is tried again later (Add-ContentReleaseRetry) instead of being refused.
    Write-Log "Restoring $($State.previous_tag) ($($State.previous)): $Reason"
    try {
        if (-not (Test-Path -LiteralPath $holdPath)) { [void](Request-Hold -Tag $State.tag -Commit $State.previous) }
        $head = (Invoke-ContentGit -Git $git -App $app -Arguments @('rev-parse', 'HEAD')).Stdout.Trim()
        if ($head -ne $State.previous) { [void](Update-ContentTree -Git $git -App $app -Target $State.previous -Python $python) }
    } catch {
        Write-Event 5001 "Release $($State.tag) failed and the previous release could not be restored; the pipeline stays held. $_"
        Set-Status "Restore failed; pipeline held for manual recovery: $_" $State.tag
        Write-ContentJson -Path $statePath -Value ([ordered]@{ phase = 'stuck'; tag = $State.tag; target = $State.target;
            previous = $State.previous; previous_tag = $State.previous_tag; at = [datetime]::UtcNow.ToString('o') })
        exit 1
    }
    $note = ''
    if ($Retry) {
        $again = Register-Retry -Tag $State.tag -Commit $State.target -Reason $Reason -Where 'window'
        $note = '.' + (Get-RetryNote $again)
        Write-Receipt -Tag $State.tag -Outcome 'rolled_back' -Previous $State.previous_tag -Running $State.previous_tag -Reason $Reason -Retry $again -Interrupted $Interrupted
    } else {
        Add-Rejected -Tag $State.tag -Reason $Reason
        Clear-Retry $State.tag
        Write-Receipt -Tag $State.tag -Outcome 'rolled_back' -Previous $State.previous_tag -Running $State.previous_tag -Reason $Reason -Interrupted $Interrupted
    }
    Clear-Hold
    $done = [ordered]@{ phase = 'done'; tag = $State.tag; at = [datetime]::UtcNow.ToString('o') }
    if ($Retry -and $again.Unrecorded) {
        # the pause retry.json could not keep: read by the next run before any hold, cleared by /deploy, a newer tag or
        # an install (each writes state.json afresh)
        $done.retry_unrecorded = [ordered]@{ tag = $State.tag; commit = $State.target; at = $done.at; reason = $Reason }
    }
    Write-ContentJson -Path $statePath -Value $done
    Write-Event 5011 "Release $($State.tag) was not installed and production is back on $($State.previous_tag): $Reason$note"
    $next = $null
    if ($Retry -and -not $again.Paused) { $next = $again.NextAtUtc }
    Set-Status "Rolled back to $($State.previous_tag): $Reason$note" $State.tag $next
}

$mutex = [Threading.Mutex]::new($false, 'Global\RelicAndRiddle-ReleaseDeployer')
if (-not $mutex.WaitOne(0)) { exit 0 }
try {
    $fetchEnvironment = @{ GIT_SSH_COMMAND = ('"{0}" -i "{1}" -o IdentitiesOnly=yes -o BatchMode=yes -o StrictHostKeyChecking=yes -o UserKnownHostsFile="{2}"' -f
        ([string]$settings.ssh).Replace('\', '/'), (Join-Path $root 'secrets\Deploy\github_ed25519').Replace('\', '/'),
        (Join-Path $PSScriptRoot 'github_known_hosts').Replace('\', '/')) }

    # retry.json is checked once at the start: what cannot be read is set aside or removed, and said once.
    foreach ($line in @(Invoke-RetryBookkeeping 'checking retry.json' { Repair-ContentReleaseRetryFile -Path $retryPath })) {
        if ($line) { Write-Log $line }
    }

    # An interrupted deployment is finished first: back to the release that was running. Interrupted before the
    # release ran (holding, updating, verifying: a restart or a power loss) is no verdict on it, and it is tried
    # again like a check that could not finish; interrupted while resuming, the release may be why, so it is refused.
    $state = Read-ContentJson -Path $statePath
    if ($state -and $state.phase -eq 'stuck') { Set-Status 'Held after a failed restore; waiting for manual recovery.' $state.tag; exit 1 }
    if ($state -and $state.phase -notin 'done', '') {
        if ($state.phase -in 'holding', 'updating', 'verifying') {
            Restore-Previous $state "the deployer was interrupted while $($state.phase) (a restart or a power loss is no verdict on the release)" -Retry -Interrupted $state.phase
            exit 0
        }
        Restore-Previous $state "the deployer was interrupted while $($state.phase)" -Interrupted $state.phase
        exit 1
    }
    if (Test-Path -LiteralPath $holdPath) { Clear-Hold; Write-Log 'Removed a hold left without a deployment in progress.' }
    if (Test-Path -LiteralPath $stopPath) { Set-Status 'The pipeline is stopped for a manual procedure; not deploying.'; exit 0 }

    # The task starts every minute. GitHub is checked every check_minutes, or at once when the
    # operator sent /deploy (the daemon leaves a request in its own log folder; this account can
    # read it but not change it, so a handled request is remembered here instead).
    $last = Read-ContentJson -Path $checkPath
    $request = Read-ContentJson -Path $requestPath
    $lastRequest = if ($last) { ConvertTo-ContentUtc $last.request_at } else { [datetime]::MinValue }
    $requested = $request -and (ConvertTo-ContentUtc $request.at) -gt $lastRequest
    $due = -not $last -or (ConvertTo-ContentUtc $last.at) -lt [datetime]::UtcNow.AddMinutes(-[double]$settings.check_minutes)
    if (-not $requested -and -not $due) { exit 0 }
    $handled = if ($requested) { [string]$request.at } elseif ($last) { [string]$last.request_at } else { '' }
    Write-ContentJson -Path $checkPath -Value ([ordered]@{ at = [datetime]::UtcNow.ToString('o'); request_at = $handled })
    if ($requested) { Write-Log "Deployment check requested from Telegram at $($request.at)." }

    $fetch = Invoke-ContentGit -Git $git -App $app -Environment $fetchEnvironment -TimeoutSeconds 300 -Arguments @(
        'fetch', '--no-tags', '--quiet', [string]$settings.repository, 'refs/tags/v*:refs/tags/v*')
    if ($fetch.ExitCode -ne 0) {
        if ($fetch.Stderr -match 'would clobber existing tag') {
            Write-Event 5011 "A release tag on GitHub differs from the one already fetched; nothing installed. $($fetch.Stderr.Trim())"
        }
        Set-Status "Could not fetch release tags (exit $($fetch.ExitCode)): $($fetch.Stderr.Trim())"
        exit 1
    }

    $head = (Assert-ContentGit (Invoke-ContentGit -Git $git -App $app -Arguments @('rev-parse', 'HEAD')) 'reading HEAD').Trim()
    $current = Get-TagAt $head
    if (-not $current) { Set-Status "The tree is at $head, not at a release tag (a manual change); automatic deployment is paused."; exit 0 }
    $tags = (Assert-ContentGit (Invoke-ContentGit -Git $git -App $app -Arguments @('tag', '--list', 'v*')) 'listing tags') -split "`n" |
        ForEach-Object { $_.Trim() } | Where-Object { $_ }
    foreach ($old in @(Invoke-RetryBookkeeping 'removing tags no newer than the running release' {
            Remove-ContentReleaseRetryOlder -Path $retryPath -Current $current })) {
        if ($old) { Write-Log "${old}: its tries are removed; it is no newer than the running release $current." }
    }
    $tag = Select-ContentReleaseCandidate -Tags $tags -Current $current -Rejected (Get-Rejected)
    if (-not $tag) { Set-Status "Up to date on $current." $current; exit 0 }
    $target = (Assert-ContentGit (Invoke-ContentGit -Git $git -App $app -Arguments @('rev-parse', "refs/tags/$tag^{commit}")) 'resolving the tag').Trim()

    $signature = Test-ContentReleaseSignature -Git $git -App $app -Tag $tag -SignersFile (Join-Path $PSScriptRoot 'allowed_signers') `
        -Signer ([string]$settings.signer)
    if (-not $signature.Valid) {
        Add-Rejected -Tag $tag -Reason $signature.Detail
        Clear-Retry $tag
        Write-Receipt -Tag $tag -Outcome 'rejected' -Previous $current -Running $current -Reason $signature.Detail
        Write-Event 5011 "Release $tag refused: $($signature.Detail)."
        Set-Status "Refused ${tag}: $($signature.Detail)" $tag
        exit 1
    }

    # A tag whose check could not finish waits before it is tried again, and a paused one waits for the operator
    # (Add-ContentReleaseRetry). /deploy tries it at once. Read only after the signature check, which it never skips.
    $retry = Invoke-RetryBookkeeping "reading the tries of $tag" { Read-ContentReleaseRetry -Path $retryPath -Tag $tag -Commit $target }
    if ($retry -and $requested) {
        Clear-Retry $tag
        Write-Log "${tag}: /deploy tries it again now, after $($retry.Attempts) tries in a row that could not finish."
        $retry = $null
    }
    # A try in the window that could not be recorded paused the tag in state.json instead (Register-Retry).
    $unrecorded = $null
    if ($state -and $state.retry_unrecorded -and [string]$state.retry_unrecorded.tag -eq $tag -and [string]$state.retry_unrecorded.commit -eq $target) {
        $unrecorded = $state.retry_unrecorded
    }
    if ($unrecorded -and $requested) {
        Write-ContentJson -Path $statePath -Value ([ordered]@{ phase = 'done'; tag = $tag; at = [datetime]::UtcNow.ToString('o') })
        Write-Log "${tag}: /deploy tries it again now, after a try in the window that could not finish and could not be recorded."
        $unrecorded = $null
    }
    if ($unrecorded) {
        Set-Status "$tag is paused: a try in the window could not finish ($($unrecorded.reason)) and could not be recorded in retry.json; not refused: /deploy tries it again, and a newer signed release replaces it." $tag
        exit 0
    }
    if ($retry -and $retry.Paused) {
        Set-Status "$tag is paused after $($retry.Attempts) tries in a row that could not finish (last: $($retry.Reason)); not refused: /deploy tries it again, and a newer signed release replaces it." $tag
        exit 0
    }
    if ($retry -and $retry.NextAtUtc -gt [datetime]::UtcNow) {
        Set-Status ('{0} could not finish its release check ({1} tries in a row; last: {2}); tried again after {3:HH:mm} UTC, once production is idle.' -f
            $tag, $retry.Attempts, $retry.Reason, $retry.NextAtUtc) $tag $retry.NextAtUtc
        exit 0
    }

    # The release's own release check, beside production (its settings are not readable here, so the
    # check leaves them and the model out; the in-window check repeats it with them).
    $requirementsChanged = (Invoke-ContentGit -Git $git -App $app -Arguments @('diff', '--quiet', $head, $target, '--', 'requirements.txt', 'requirements.lock')).ExitCode -ne 0
    # The check beside production runs once per candidate commit. Without this memo it ran again on every
    # check (2-3 minutes of the VM's CPU each time, beside the run it was waiting for) for as long as
    # production stayed busy, and the status read "Testing ... beside production" long after it had passed
    # (2026-10-24, rc20 behind the daily run).
    $precheckPath = Join-Path $logs "precheck-$tag.json"
    $precheck = Read-ContentJson -Path $precheckPath
    $precheckPassed = [bool]($precheck -and ([string]$precheck.commit -eq $target) -and $precheck.passed)
    if ($precheckPassed) { Write-Log "$tag passed its release check beside production at $($precheck.at); not repeated." }
    if (-not $requirementsChanged -and -not $precheckPassed) {
        if ($retry -and (Test-Path -LiteralPath $gateScript)) {
            # The last try could not finish, most likely beside a busy production (its time grows with the load): the
            # next runs only while production is idle, so it neither takes a render's CPU nor meets its limit again.
            $busy = Get-ProductionBusy
            if ($busy) { Set-Status "$tag is checked again once production is idle; waiting for $busy" $tag; exit 0 }
        }
        $tree = Join-Path $staging $tag
        if (Test-Path -LiteralPath $tree) {
            [void](Invoke-ContentGit -Git $git -App $app -Arguments @('worktree', 'remove', '--force', $tree))
            Remove-Item -LiteralPath $tree -Recurse -Force -ErrorAction SilentlyContinue
        }
        Assert-ContentGit (Invoke-ContentGit -Git $git -App $app -Arguments @('worktree', 'add', '--detach', $tree, $target)) 'creating the check worktree' | Out-Null
        try {
            Set-Status "Checking $tag beside production (release check)." $tag
            $suite = Invoke-ContentReleaseCheck -Python $python -Tree $tree -Arguments @('--beside-production') `
                -Environment (Get-ContentReleaseCheckEnvironment -Bin (Join-Path $root 'bin') -Git $git) `
                -RemoveEnvironment @('RELIC_ENVIRONMENT') -TimeoutSeconds 1500
            Set-Content -LiteralPath (Join-Path $logs "precheck-$tag.log") -Value ($suite.Stdout + $suite.Stderr) -Encoding UTF8
        } finally {
            [void](Invoke-ContentGit -Git $git -App $app -Arguments @('worktree', 'remove', '--force', $tree))
        }
        if ($suite.Retry) {
            # Not a verdict on the release (its time limit, free disk, or the backstop): no refusal. Tried again after a
            # wait and once production is idle; the sixth try within 24 hours pauses the tag and tells the operator.
            $why = "its release check could not finish beside production (exit $($suite.ExitCode)); see logs\Deploy\precheck-$tag.log"
            $again = Register-Retry -Tag $tag -Commit $target -Reason $why -Where 'beside'
            if ($again.Paused) {
                Write-Receipt -Tag $tag -Outcome 'paused' -Previous $current -Running $current -Reason $why -Retry $again
                Write-Event 5011 "Release $tag paused: ${why}.$(Get-RetryNote $again)"
            }
            Set-Status "${tag}: ${why}.$(Get-RetryNote $again)" $tag $(if (-not $again.Paused) { $again.NextAtUtc })
            exit 0
        }
        if ($suite.ExitCode -ne 0) {
            $reason = "its release check failed beside production (exit $($suite.ExitCode)); see logs\Deploy\precheck-$tag.log"
            Add-Rejected -Tag $tag -Reason $reason
            Clear-Retry $tag
            Write-Receipt -Tag $tag -Outcome 'rejected' -Previous $current -Running $current -Reason $reason
            Write-Event 5011 "Release $tag refused: $reason."
            Set-Status "Refused ${tag}: $reason" $tag
            exit 1
        }
        Write-ContentJson -Path $precheckPath -Value ([ordered]@{ tag = $tag; commit = $target; passed = $true; at = [datetime]::UtcNow.ToString('o') })
    } elseif ($requirementsChanged) {
        Write-Log "$tag changes requirements; its release check runs after they are installed, inside the window."
    }

    # The gate comes from the running release (trusted), never from the candidate.
    if (-not (Test-Path -LiteralPath $gateScript)) {
        Set-Status "The running release $current predates automatic deployment; install $tag through the elevated procedure." $tag
        exit 0
    }
    $busy = Get-ProductionBusy
    if ($busy) { Set-Status "$tag is ready; waiting for $busy" $tag; exit 0 }
    if ($CheckOnly) { Set-Status "$tag is ready and production is idle (check only; nothing changed)." $tag; exit 0 }

    # The window: production is held from here until the hold is cleared.
    $state = [ordered]@{ phase = 'holding'; tag = $tag; target = $target; previous = $head; previous_tag = $current
                         at = [datetime]::UtcNow.ToString('o') }
    Write-ContentJson -Path $statePath -Value $state
    Set-Status "Installing $tag (was $current)." $tag
    if (-not (Request-Hold -Tag $tag -Commit $target)) {
        Clear-Hold
        Write-ContentJson -Path $statePath -Value ([ordered]@{ phase = 'done'; tag = $tag; at = [datetime]::UtcNow.ToString('o') })
        Write-Event 5011 "Release ${tag}: the pipeline launcher did not confirm the hold within 6 minutes; nothing was changed."
        Set-Status "The launcher did not confirm the hold; nothing changed. Will try again." $tag
        exit 1
    }
    $state = Read-ContentJson -Path $statePath

    $state.phase = 'updating'; Write-ContentJson -Path $statePath -Value $state
    # A forward release must carry the hashed lock; a signed tag on an earlier commit (the documented rollback)
    # installs that release the way it was installed, so a release from before the lock stays reachable (QF-76 O1).
    try {
        $forward = -not (Test-ContentEarlierRelease -Git $git -App $app -Target $target)
        if (-not $forward) { Write-Log "$tag is an earlier commit than $current (a rollback); it installs from its own requirements." }
        $update = Update-ContentTree -Git $git -App $app -Target $target -Python $python -RequireHashedLock:$forward
    }
    catch { Restore-Previous $state "updating the tree failed: $_"; exit 1 }

    $state.phase = 'verifying'; Write-ContentJson -Path $statePath -Value $state
    $since = [datetime]::UtcNow
    Set-Content -LiteralPath $verifyPath -Value $target -Encoding ASCII
    # The launcher's release check stops at 20 minutes and is stopped at 25 (ContentReleaseHold.ps1).
    $verdict = Wait-ContentCondition -Minutes 30 -PollSeconds 5 -Condition {
        $s = Get-HoldState
        if ($s -and $s.State -eq 'verified' -and $s.Commit -eq $target -and (ConvertTo-ContentUtc $s.AtUtc) -ge $since) { $s }
    }
    # Only a check that ran and failed refuses the tag. One that could not finish (its limit or free disk: exit 3; the
    # launcher's 25-minute stop; no verdict within 30 minutes) returns to the previous release the same way, and the
    # tag is tried again later (Resolve-ContentWindowVerdict).
    $outcome = Resolve-ContentWindowVerdict -Verdict $verdict
    if ($outcome -eq 'retry') {
        $log = "see logs\Pipeline\verify-$($target.Substring(0, 12)).stdout.log"
        $why = if (-not $verdict) { 'the release check under the pipeline account gave no result within 30 minutes' }
            elseif ([string]$verdict.Stopped -eq 'disk') { "on this machine under the pipeline account, the release check could not finish: too little free disk; $log" }
            elseif ([string]$verdict.Stopped -eq 'time' -and $null -ne $verdict.ExitCode) { "on this machine under the pipeline account, the release check could not finish: it reached its time limit; $log" }
            elseif ($null -ne $verdict.ExitCode) { "on this machine under the pipeline account, the release check could not finish (exit $($verdict.ExitCode): its time limit or too little free disk); $log" }
            else { "on this machine under the pipeline account, $($verdict.Detail)" }
        Restore-Previous $state $why -Retry
        exit 0
    }
    if ($outcome -ne 'passed') { Restore-Previous $state "on this machine under the pipeline account, $($verdict.Detail)"; exit 1 }

    $state.phase = 'resuming'; Write-ContentJson -Path $statePath -Value $state
    $resumedAt = [datetime]::UtcNow
    Write-Receipt -Tag $tag -Outcome 'deployed' -Previous $current -Running $tag
    Clear-Hold
    $worker = Wait-ContentCondition -Minutes 3 -Condition {
        $r = Read-ContentJson -Path $runRecordPath
        if ($r -and -not $r.Completed -and (ConvertTo-ContentUtc $r.StartedAtUtc) -ge $resumedAt.AddSeconds(-5)) { $r }
    }
    if (-not $worker) { Restore-Previous $state 'the daemon did not start on the new release'; exit 1 }
    Start-Sleep -Seconds 180
    $after = Read-ContentJson -Path $runRecordPath
    if (-not $after -or $after.WorkerPid -ne $worker.WorkerPid -or $after.Completed -or
        -not (Get-Process -Id $worker.WorkerPid -ErrorAction SilentlyContinue)) {
        Restore-Previous $state 'the daemon stopped within 3 minutes of starting on the new release'
        exit 1
    }
    Write-ContentJson -Path $statePath -Value ([ordered]@{ phase = 'done'; tag = $tag; at = [datetime]::UtcNow.ToString('o') })
    Clear-Retry $tag   # only now: the daemon is still up 3 minutes after starting on the release
    $note = if ($update.RequirementsChanged) { ' Requirements were updated.' } else { '' }
    Write-Event 5010 "Release $tag installed (was $current); its release check passed under the pipeline account.$note"
    Set-Status "Installed $tag (was $current).$note" $tag
} catch {
    Write-Log "Deployer error: $_"
    Write-Event 5011 "The release deployer stopped with an error: $_"
    throw
} finally {
    $mutex.ReleaseMutex()
    $mutex.Dispose()
}
