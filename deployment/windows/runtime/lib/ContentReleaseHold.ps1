$ErrorActionPreference = 'Stop'

# The launcher's side of release deployment. The release deployer (its own account, no admin rights)
# writes control\Pipeline.hold; the launcher stops its worker tree and waits, still running as the
# managed task. While held it runs the deployer's verification request (control\Pipeline.verify:
# the commit the tree should now be at) under the pipeline account, with production's own settings,
# and reports each step in logs\Pipeline\Hold.json. Removing the hold resumes the worker.

function Write-ContentHoldState {
    param(
        [Parameter(Mandatory)][string]$Path,
        [Parameter(Mandatory)][ValidateSet('held', 'verifying', 'verified', 'resumed', 'declined')][string]$State,
        [string]$Commit = '',
        [object]$Passed = $null,
        [object]$ExitCode = $null,
        [string]$Detail = '',
        [string]$Stopped = ''
    )
    # Stopped: why a release check could not finish ('time': its own limit or this launcher's backstop; 'disk': too
    # little free disk), '' otherwise. The deployer reads it, not the wording, to tell a stop from a verdict.
    $record = [ordered]@{
        State = $State; Commit = $Commit; Passed = $Passed; ExitCode = $ExitCode; Detail = $Detail; Stopped = $Stopped
        LauncherPid = $PID; AtUtc = [datetime]::UtcNow.ToString('o')
    }
    $temporary = "$Path.tmp"
    $record | ConvertTo-Json | Set-Content -LiteralPath $temporary -Encoding UTF8
    # The deployer may be reading the previous state. Windows can report an existing
    # destination (80/183) instead of a sharing violation (32/33) during replacement.
    # Retry only the rename, for up to four 50 ms waits. Never repeat a verification.
    for ($attempt = 0; ; $attempt++) {
        try {
            Move-Item -LiteralPath $temporary -Destination $Path -Force -ErrorAction Stop
            return
        } catch [System.IO.IOException] {
            $code = $_.Exception.HResult -band 0xffff
            if ($attempt -ge 4 -or $code -notin @(32, 33, 80, 183) -or
                -not [IO.File]::Exists($Path) -or -not [IO.File]::Exists($temporary)) {
                throw
            }
            Start-Sleep -Milliseconds 50
        }
    }
}

function Get-ContentVerifyRequest {
    param([Parameter(Mandatory)][string]$Path)
    $line = Get-Content -LiteralPath $Path -TotalCount 1 -ErrorAction SilentlyContinue
    if ($line -and $line.Trim() -match '^[0-9a-f]{40}$') { return $line.Trim() }
    return $null
}

function Get-ContentTreeCommit {
    # The deployer checks releases out detached, so .git\HEAD holds the commit itself. Read directly:
    # running git as this account would trip its ownership check on another account's checkout.
    param([Parameter(Mandatory)][string]$AppRoot)
    $head = Get-Content -LiteralPath (Join-Path $AppRoot '.git\HEAD') -TotalCount 1 -ErrorAction SilentlyContinue
    if ($head -and $head.Trim() -match '^[0-9a-f]{40}$') { return $head.Trim() }
    return $null
}

function Get-ContentRecordedGit {
    # The git the release deployer runs (the git of deploy.json in the runtime folder), for the release check's
    # pinned tests, which call git by name: this account has none on PATH. '' when the file is not there, this
    # account may not read it, it says nothing, or what it names is not a file this account can see. Never throws.
    param([Parameter(Mandatory)][string]$Root)
    try {
        $git = [string](Get-Content -LiteralPath (Join-Path $Root 'deploy.json') -Raw -ErrorAction Stop | ConvertFrom-Json).git
        if ($git -and [IO.Path]::IsPathRooted($git) -and (Test-Path -LiteralPath $git -PathType Leaf)) { return $git }
    } catch { }
    return ''
}

function Invoke-ContentReleaseVerification {
    # The release check (scripts/release_check.py) of the tree as it now stands, as this account with production's
    # settings and model: the one entry point the release deployer and the elevated procedure run too, never the whole
    # suite (7 h 27 min on this VM; it runs on CI and in the development test before a release is signed). The check
    # stops itself after 20 minutes; $TimeoutMinutes is the backstop for one that cannot. A tree without the check
    # (a release from before it) fails by name: its whole suite cannot finish within this limit.
    param(
        [Parameter(Mandatory)][string]$Python,
        [Parameter(Mandatory)][string]$AppRoot,
        [Parameter(Mandatory)][string]$LogDirectory,
        [Parameter(Mandatory)][string]$Commit,
        [int]$TimeoutMinutes = 25,
        [string]$Git = ''
    )
    # -Git (Get-ContentRecordedGit): named to the check in RELIC_GIT, its folder last on PATH, for the check only
    # (the daemon never calls git). Without it scripts/release_check.py looks for git itself (find_git).
    . (Join-Path $PSScriptRoot 'ContentWorkloadProcess.ps1')
    $actual = Get-ContentTreeCommit -AppRoot $AppRoot
    if ($actual -ne $Commit) { return [pscustomobject]@{ Passed = $false; ExitCode = $null; Detail = "the tree is at $actual, not $Commit"; Stopped = '' } }
    $check = Join-Path $AppRoot 'scripts\release_check.py'
    if (-not (Test-Path -LiteralPath $check)) {
        return [pscustomobject]@{ Passed = $false; ExitCode = $null; Detail = 'the release has no release check (scripts\release_check.py)'; Stopped = '' }
    }
    $name = 'verify-' + $Commit.Substring(0, 12)
    $previous = $env:PYTHONDONTWRITEBYTECODE
    $previousGit = $env:RELIC_GIT
    $previousPath = $env:PATH
    $env:PYTHONDONTWRITEBYTECODE = '1'  # this account has no write access to the code
    try {
        if ($Git) {
            $env:RELIC_GIT = $Git
            $env:PATH = ([string]$env:PATH).TrimEnd(';') + ';' + (Split-Path -Parent $Git)
        }
        $run = Start-ContentLoggedProcess -FilePath $Python -Arguments (ConvertTo-ContentCommandLine -ArgumentList @($check)) `
            -WorkingDirectory $AppRoot -StdoutPath (Join-Path $LogDirectory "$name.stdout.log") -StderrPath (Join-Path $LogDirectory "$name.stderr.log")
    } finally { $env:PYTHONDONTWRITEBYTECODE = $previous; $env:RELIC_GIT = $previousGit; $env:PATH = $previousPath }
    try {
        if (-not $run.Process.WaitForExit($TimeoutMinutes * 60 * 1000)) {
            & "$env:SystemRoot/System32/taskkill.exe" /PID $run.Process.Id /T /F | Out-Null
            $run.Process.WaitForExit()
            return [pscustomobject]@{ Passed = $false; ExitCode = $null; Detail = "the release check exceeded $TimeoutMinutes minutes"; Stopped = 'time' }
        }
        $code = Complete-ContentLoggedProcess -Worker $run
        # Exit 3: the check could not finish here (scripts/release_check.py EXIT_NOT_FINISHED); its last line says why.
        $stopped = if ($code -eq 3) { Get-ContentCheckStop -StdoutPath (Join-Path $LogDirectory "$name.stdout.log") } else { '' }
        $detail = if ($code -eq 0) { 'the release check passed' }
            elseif ($stopped -eq 'disk') { "the release check could not finish: too little free disk (exit 3); see $name.stdout.log" }
            elseif ($stopped -eq 'time') { "the release check could not finish: it reached its time limit (exit 3); see $name.stdout.log" }
            else { "the release check failed (exit $code); see $name.stdout.log" }
        return [pscustomobject]@{ Passed = ($code -eq 0); ExitCode = $code; Detail = $detail; Stopped = $stopped }
    } finally { Close-ContentLoggedProcess -Worker $run }
}

function Get-ContentCheckStop {
    # Why a release check that exited 3 stopped, from what it printed last ("Release check DID NOT FINISH in <n> s:
    # refused to start: too little free disk" or "...: the <step> step was stopped at the <n>-minute limit"): 'disk'
    # or 'time'. A log that cannot be read is 'time': either way the check did not finish.
    param([Parameter(Mandatory)][string]$StdoutPath)
    try {
        $stream = [IO.File]::Open($StdoutPath, [IO.FileMode]::Open, [IO.FileAccess]::Read, [IO.FileShare]::ReadWrite)
        try { $text = [IO.StreamReader]::new($stream).ReadToEnd() } finally { $stream.Dispose() }
    } catch { return 'time' }
    if ($text -match 'Release check DID NOT FINISH[^\r\n]*free disk') { return 'disk' }
    return 'time'
}

function ConvertTo-ContentCommandLine {
    # One Windows command line from an argument list, quoted by the rules the C runtime and Python parse by: an
    # argument with a space, a tab or a quote is wrapped in quotes, a quote is escaped with a backslash, and
    # backslashes are doubled only where a quote follows them (so a path ending in a backslash stays intact). The
    # end is the very end of the argument (\z): $ also matches before a final newline and doubled a backslash there.
    param([string[]]$ArgumentList = @())
    $quoted = foreach ($argument in $ArgumentList) {
        if ($argument -eq '') { '""' }
        elseif ($argument -notmatch '[\s"]') { $argument }
        else { '"' + ($argument -replace '(\\*)"', '$1$1\"' -replace '(\\+)\z', '$1$1') + '"' }
    }
    return ($quoted -join ' ')
}

function Test-ContentReleaseGate {
    # QF-70: the deployer checks scripts/release_gate.py once and then writes the hold; the launcher stops the
    # worker tree later. An open review is idle, so an Approve tapped in between could be acted on, and killed
    # mid-act. The launcher asks the gate again immediately before it stops the worker, and holds only when it is
    # still idle. Returns @{ Idle; Detail }; a gate that cannot run or answer is busy (never a guess).
    param(
        [Parameter(Mandatory)][string]$Python,
        [Parameter(Mandatory)][string]$AppRoot,
        [int]$TimeoutSeconds = 60,
        [int]$OutputWaitSeconds = 5
    )
    $gate = Join-Path $AppRoot 'scripts/release_gate.py'
    $database = Join-Path $AppRoot 'data/pipeline.db'
    try {
        # Windows PowerShell 5.1 (the VM's shell) runs on .NET Framework, which has neither
        # ProcessStartInfo.ArgumentList nor Process.Kill($true): the command line is quoted here and a gate
        # that overruns is stopped with its whole tree by taskkill, the same on 5.1 and 7.
        $info = [Diagnostics.ProcessStartInfo]::new($Python)
        $info.Arguments = ConvertTo-ContentCommandLine -ArgumentList @('-I', $gate, '--db', $database)
        $info.WorkingDirectory = $AppRoot
        $info.RedirectStandardOutput = $true
        $info.RedirectStandardError = $true
        $info.UseShellExecute = $false
        $process = [Diagnostics.Process]::Start($info)
        $stdout = $process.StandardOutput.ReadToEndAsync()
        $null = $process.StandardError.ReadToEndAsync()
        if (-not $process.WaitForExit($TimeoutSeconds * 1000)) {
            try { & "$env:SystemRoot/System32/taskkill.exe" /PID $process.Id /T /F | Out-Null } catch { }
            try { if (-not $process.HasExited) { $process.Kill() } } catch { }
            return [pscustomobject]@{ Idle = $false; Detail = "the release gate did not answer within $TimeoutSeconds s" }
        }
        # The gate has exited and its output ends with it, unless a process it started still holds the pipe: that
        # process must not hold the launcher. The wait is bounded, and a gate whose answer cannot be read is busy.
        if (-not $stdout.Wait($OutputWaitSeconds * 1000)) {
            return [pscustomobject]@{ Idle = $false; Detail = "the release gate's output did not arrive within $OutputWaitSeconds s of its exit" }
        }
        $reasons = ''
        try { $reasons = ((($stdout.Result) | ConvertFrom-Json).reasons) -join '; ' } catch { $reasons = [string]$stdout.Result }
        if ($process.ExitCode -eq 0) { return [pscustomobject]@{ Idle = $true; Detail = 'idle' } }
        return [pscustomobject]@{ Idle = $false; Detail = "busy: $reasons" }
    } catch {
        return [pscustomobject]@{ Idle = $false; Detail = "the release gate could not run: $_" }
    }
}

function Wait-ContentReleaseHold {
    # Returns 'Resumed' once the hold is removed, or 'Stopped' if the stop file appears meanwhile.
    param(
        [Parameter(Mandatory)][string]$HoldPath,
        [Parameter(Mandatory)][string]$StopPath,
        [Parameter(Mandatory)][string]$VerifyPath,
        [Parameter(Mandatory)][string]$StatePath,
        [Parameter(Mandatory)][scriptblock]$Verify,
        [scriptblock]$Alert = {},
        [int]$AlertAfterMinutes = 180,
        [double]$PollSeconds = 2
    )
    Write-ContentHoldState -Path $StatePath -State held
    $since = [datetime]::UtcNow
    $alerted = $false
    $verified = $null
    while (Test-Path -LiteralPath $HoldPath) {
        if (Test-Path -LiteralPath $StopPath) { return 'Stopped' }
        $request = Get-ContentVerifyRequest -Path $VerifyPath
        if ($request -and $request -ne $verified) {
            Write-ContentHoldState -Path $StatePath -State verifying -Commit $request
            try { $result = & $Verify $request }
            catch { $result = [pscustomobject]@{ Passed = $false; ExitCode = $null; Detail = "verification could not run: $_"; Stopped = '' } }
            $verified = $request
            Write-ContentHoldState -Path $StatePath -State verified -Commit $request -Passed ([bool]$result.Passed) `
                -ExitCode $result.ExitCode -Detail ([string]$result.Detail) -Stopped ([string]$result.Stopped)
        }
        if (-not $alerted -and [datetime]::UtcNow -gt $since.AddMinutes($AlertAfterMinutes)) {
            & $Alert
            $alerted = $true
        }
        Start-Sleep -Milliseconds ([int]($PollSeconds * 1000))
    }
    Write-ContentHoldState -Path $StatePath -State resumed -Commit ([string]$verified)
    return 'Resumed'
}
