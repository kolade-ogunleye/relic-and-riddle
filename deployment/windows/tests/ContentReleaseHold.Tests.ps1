BeforeAll {
    . (Join-Path $PSScriptRoot '../runtime/lib/ContentReleaseHold.ps1')
    $script:commit = 'a' * 40
    function New-HoldFixture {
        $dir = Join-Path $TestDrive ([guid]::NewGuid().ToString('n'))
        New-Item -ItemType Directory -Path $dir | Out-Null
        $paths = @{
            HoldPath = Join-Path $dir 'Pipeline.hold'; StopPath = Join-Path $dir 'Pipeline.stop'
            VerifyPath = Join-Path $dir 'Pipeline.verify'; StatePath = Join-Path $dir 'Hold.json'
        }
        Set-Content -LiteralPath $paths.HoldPath -Value 'v1.0.0-rc10'
        return $paths
    }
}

Describe 'Release hold' {
    It 'publishes the new state when a Windows reader finishes with the previous one' -Skip:($env:OS -ne 'Windows_NT') {
        $path = (New-HoldFixture).StatePath
        Write-ContentHoldState -Path $path -State resumed
        $script:reader = [IO.File]::Open($path, 'Open', 'Read', 'ReadWrite')
        try {
            Mock Start-Sleep { $script:reader.Dispose() }
            Write-ContentHoldState -Path $path -State held
            Should -Invoke Start-Sleep -Times 1 -Exactly
            (Get-Content -LiteralPath $path -Raw | ConvertFrom-Json).State | Should -Be 'held'
            Test-Path -LiteralPath "$path.tmp" | Should -BeFalse
        } finally {
            $script:reader.Dispose()
        }
    }

    It 'reports a persistent sharing conflict and leaves the previous verdict intact' -Skip:($env:OS -ne 'Windows_NT') {
        $path = (New-HoldFixture).StatePath
        Write-ContentHoldState -Path $path -State verifying
        $reader = [IO.File]::Open($path, 'Open', 'Read', 'ReadWrite')
        try {
            Mock Start-Sleep {}
            { Write-ContentHoldState -Path $path -State verified -Passed $true } | Should -Throw
            Should -Invoke Start-Sleep -Times 4 -Exactly
            (Get-Content -LiteralPath $path -Raw | ConvertFrom-Json).State | Should -Be 'verifying'
        } finally {
            $reader.Dispose()
        }
    }

    It 'runs a verification request once, reports it, and resumes when the hold is removed' {
        $p = New-HoldFixture
        Set-Content -LiteralPath $p.VerifyPath -Value $script:commit
        $script:calls = 0
        $hold = $p.HoldPath
        $verify = {
            param($c)
            $script:calls++
            $c | Should -Be $script:commit
            [pscustomobject]@{ Passed = $true; ExitCode = 0; Detail = 'the test suite passed' }
        }
        $states = [Collections.Generic.List[string]]::new()
        $state = $p.StatePath
        $job = { param($c) $r = & $verify $c; $states.Add((Get-Content $state -Raw | ConvertFrom-Json).State); Remove-Item $hold; $r }.GetNewClosure()
        $outcome = Wait-ContentReleaseHold @p -Verify $job -PollSeconds 0.05
        $outcome | Should -Be 'Resumed'
        $script:calls | Should -Be 1
        $states | Should -Be @('verifying')
        (Get-Content $p.StatePath -Raw | ConvertFrom-Json).State | Should -Be 'resumed'
    }

    It 'records the verification outcome for the deployer while still held' {
        $p = New-HoldFixture
        Set-Content -LiteralPath $p.VerifyPath -Value $script:commit
        $hold = $p.HoldPath
        $state = $p.StatePath
        $box = @{}
        $verify = { param($c) [pscustomobject]@{ Passed = $false; ExitCode = 1; Detail = 'the test suite failed (exit 1)' } }
        $alert = { $box.seen = Get-Content $state -Raw | ConvertFrom-Json; Remove-Item $hold }.GetNewClosure()
        Wait-ContentReleaseHold @p -Verify $verify -Alert $alert -AlertAfterMinutes 0 -PollSeconds 0.05 | Should -Be 'Resumed'
        $box.seen.State | Should -Be 'verified'
        $box.seen.Passed | Should -BeFalse
        $box.seen.Commit | Should -Be $script:commit
        $box.seen.Detail | Should -Match 'failed'
    }

    It 'reports a verification that could not run as failed' {
        $p = New-HoldFixture
        Set-Content -LiteralPath $p.VerifyPath -Value $script:commit
        $hold = $p.HoldPath
        $state = $p.StatePath
        $box = @{}
        $alert = { $box.seen = Get-Content $state -Raw | ConvertFrom-Json; Remove-Item $hold }.GetNewClosure()
        Wait-ContentReleaseHold @p -Verify { throw 'python missing' } -Alert $alert -AlertAfterMinutes 0 -PollSeconds 0.05 | Out-Null
        $box.seen.Passed | Should -BeFalse
        $box.seen.Detail | Should -Match 'python missing'
    }

    It 'ignores a malformed verification request' {
        $p = New-HoldFixture
        Set-Content -LiteralPath $p.VerifyPath -Value 'not-a-commit'
        $hold = $p.HoldPath
        $script:calls = 0
        $alert = { Remove-Item $hold }.GetNewClosure()
        Wait-ContentReleaseHold @p -Verify { $script:calls++ } -Alert $alert -AlertAfterMinutes 0 -PollSeconds 0.05 | Out-Null
        $script:calls | Should -Be 0
    }

    It 'stops when the operator stop file appears during a hold' {
        $p = New-HoldFixture
        Set-Content -LiteralPath $p.StopPath -Value ''
        Wait-ContentReleaseHold @p -Verify { } -PollSeconds 0.05 | Should -Be 'Stopped'
        Test-Path $p.HoldPath | Should -BeTrue  # the deployer's hold is left for it to resolve
    }
}

Describe 'Release verification' {
    BeforeAll {
        $script:app = Join-Path $TestDrive 'app'
        New-Item -ItemType Directory -Path (Join-Path $script:app '.git') -Force | Out-Null
        $script:logs = Join-Path $TestDrive 'logs'
        New-Item -ItemType Directory -Path $script:logs -Force | Out-Null
        $script:python = Join-Path $TestDrive 'python.cmd'
        Set-Content -LiteralPath $script:python -Encoding ASCII -Value @(
            '@echo %*> "%~dp0verify-args.txt"'
            '@exit /b %FAKE_PYTEST_EXIT%'
        )
    }
    BeforeEach {
        New-Item -ItemType Directory -Path (Join-Path $script:app 'scripts') -Force | Out-Null
        Set-Content -LiteralPath (Join-Path $script:app 'scripts/release_check.py') -Value 'raise SystemExit(0)' -Encoding ASCII
        Remove-Item -LiteralPath (Join-Path $TestDrive 'verify-args.txt') -ErrorAction SilentlyContinue
    }

    It 'refuses when the tree is not at the requested commit' {
        Set-Content -LiteralPath (Join-Path $script:app '.git/HEAD') -Value ('b' * 40)
        $r = Invoke-ContentReleaseVerification -Python $script:python -AppRoot $script:app -LogDirectory $script:logs -Commit $script:commit
        $r.Passed | Should -BeFalse
        $r.Detail | Should -Match 'not'
    }

    It 'passes on a zero exit and fails on any other' -TestCases @(@{ Code = 0; Passed = $true }, @{ Code = 1; Passed = $false }) {
        param($Code, $Passed)
        Set-Content -LiteralPath (Join-Path $script:app '.git/HEAD') -Value $script:commit
        $env:FAKE_PYTEST_EXIT = [string]$Code
        try {
            $r = Invoke-ContentReleaseVerification -Python $script:python -AppRoot $script:app -LogDirectory $script:logs -Commit $script:commit
        } finally { Remove-Item Env:FAKE_PYTEST_EXIT }
        $r.Passed | Should -Be $Passed
        $r.ExitCode | Should -Be $Code
    }

    It 'runs the tree''s release check, not the whole suite (7 h 27 min on the VM)' {
        Set-Content -LiteralPath (Join-Path $script:app '.git/HEAD') -Value $script:commit
        $env:FAKE_PYTEST_EXIT = '0'
        try {
            $r = Invoke-ContentReleaseVerification -Python $script:python -AppRoot $script:app -LogDirectory $script:logs -Commit $script:commit
        } finally { Remove-Item Env:FAKE_PYTEST_EXIT }
        $r.Detail | Should -Be 'the release check passed'
        $called = (Get-Content -LiteralPath (Join-Path $TestDrive 'verify-args.txt') -Raw).Trim()
        $called | Should -BeLike '*scripts\release_check.py*'
        $called | Should -Not -Match 'pytest'
    }

    It 'fails by name, running nothing, when the release has no release check' {
        Set-Content -LiteralPath (Join-Path $script:app '.git/HEAD') -Value $script:commit
        Remove-Item -LiteralPath (Join-Path $script:app 'scripts/release_check.py')
        $r = Invoke-ContentReleaseVerification -Python $script:python -AppRoot $script:app -LogDirectory $script:logs -Commit $script:commit
        $r.Passed | Should -BeFalse
        $r.Detail | Should -Match 'no release check'
        Test-Path -LiteralPath (Join-Path $TestDrive 'verify-args.txt') | Should -BeFalse
    }

    It 'reads the deployer''s git from deploy.json, and says nothing when it cannot' {
        $root = Join-Path $TestDrive 'ContentRuntime'
        New-Item -ItemType Directory -Path $root -Force | Out-Null
        $git = Join-Path $TestDrive 'profile\MinGit\cmd\git.exe'
        New-Item -ItemType Directory -Path (Split-Path -Parent $git) -Force | Out-Null
        Set-Content -LiteralPath $git -Value '' -Encoding ASCII
        $settings = Join-Path $root 'deploy.json'
        Get-ContentRecordedGit -Root $root | Should -Be ''                                  # no deploy.json
        @{ git = $git; ssh = 'x' } | ConvertTo-Json | Set-Content -LiteralPath $settings -Encoding UTF8
        Get-ContentRecordedGit -Root $root | Should -Be $git
        foreach ($text in 'not json {', '{"ssh": "x"}', '{"git": "git"}', (@{ git = (Join-Path $TestDrive 'gone\git.exe') } | ConvertTo-Json)) {
            Set-Content -LiteralPath $settings -Value $text -Encoding UTF8
            Get-ContentRecordedGit -Root $root | Should -Be ''
        }
    }

    It 'gives the check that git (RELIC_GIT, its folder last on PATH) and leaves the launcher''s own environment as it was' -TestCases @(
        @{ WithGit = $true }, @{ WithGit = $false }
    ) {
        param($WithGit)
        Set-Content -LiteralPath (Join-Path $script:app '.git/HEAD') -Value $script:commit
        $folder = Join-Path $TestDrive 'profile\MinGit\cmd'
        New-Item -ItemType Directory -Path $folder -Force | Out-Null
        $git = Join-Path $folder 'git.exe'
        Set-Content -LiteralPath $git -Value '' -Encoding ASCII
        $seen = Join-Path $TestDrive 'seen-python.cmd'
        Set-Content -LiteralPath $seen -Encoding ASCII -Value @(
            '@echo [%RELIC_GIT%]> "%~dp0seen-git.txt"'
            '@echo [%PATH%]> "%~dp0seen-path.txt"'
            '@exit /b 0'
        )
        $pathBefore = $env:PATH
        $gitBefore = $env:RELIC_GIT
        $env:RELIC_GIT = $null
        try {
            $arguments = @{ Python = $seen; AppRoot = $script:app; LogDirectory = $script:logs; Commit = $script:commit }
            if ($WithGit) { $arguments.Git = $git }
            $r = Invoke-ContentReleaseVerification @arguments
            $env:PATH | Should -Be $pathBefore
            $env:RELIC_GIT | Should -BeNullOrEmpty
        } finally { $env:RELIC_GIT = $gitBefore }
        $r.Passed | Should -BeTrue
        $seenGit = (Get-Content -LiteralPath (Join-Path $TestDrive 'seen-git.txt') -Raw).Trim()
        $seenPath = (Get-Content -LiteralPath (Join-Path $TestDrive 'seen-path.txt') -Raw).Trim().Trim('[', ']')
        if ($WithGit) {
            $seenGit | Should -Be "[$git]"
            ($seenPath -split ';')[-1] | Should -Be $folder
            $seenPath | Should -Be ($pathBefore.TrimEnd(';') + ';' + $folder)
        } else {
            $seenGit | Should -Be '[]'             # without it the check looks for git itself (find_git)
            $seenPath | Should -Be $pathBefore
        }
    }

    It 'the launcher passes the deployer''s git to each check, read when the check starts' {
        $launcher = Get-Content -LiteralPath (Join-Path $PSScriptRoot '../runtime/Start-ContentVmWorkload.ps1') -Raw
        $launcher | Should -Match '-Git \(Get-ContentRecordedGit -Root \$root\)'
        $launcher.IndexOf('Get-ContentRecordedGit') | Should -BeGreaterThan $launcher.IndexOf("lib/ContentReleaseHold.ps1")
    }

    It 'stops the check after 25 minutes by default, inside the deployer''s 30-minute wait' {
        $tokens = $null; $errors = $null
        $ast = [Management.Automation.Language.Parser]::ParseFile((Join-Path $PSScriptRoot '../runtime/lib/ContentReleaseHold.ps1'), [ref]$tokens, [ref]$errors)
        $function = $ast.Find({ param($n) $n -is [Management.Automation.Language.FunctionDefinitionAst] -and $n.Name -eq 'Invoke-ContentReleaseVerification' }, $true)
        $timeout = $function.Body.ParamBlock.Parameters | Where-Object { $_.Name.VariablePath.UserPath -eq 'TimeoutMinutes' }
        $timeout.DefaultValue.Extent.Text | Should -Be '25'
        (Get-Content -LiteralPath (Join-Path $PSScriptRoot '../runtime/lib/ContentReleaseHold.ps1') -Raw) | Should -Not -Match 'pytest'
    }
}

Describe 'Release gate asked again before the worker stops (QF-70)' {
    BeforeAll {
        $script:gateApp = Join-Path $TestDrive 'gateapp'
        New-Item -ItemType Directory -Path (Join-Path $script:gateApp 'scripts') -Force | Out-Null
        New-Item -ItemType Directory -Path (Join-Path $script:gateApp 'data') -Force | Out-Null
        $script:venvPython = (Get-Command python -ErrorAction SilentlyContinue).Source
        if ($env:QF_PYTHON) { $script:venvPython = $env:QF_PYTHON }
        function Set-FakeGate([string[]]$Body) {
            Set-Content -LiteralPath (Join-Path $script:gateApp 'scripts/release_gate.py') -Value $Body -Encoding ASCII
        }
    }

    It 'is idle when the gate exits 0' {
        Set-FakeGate 'import json, sys; print(json.dumps({"idle": True, "reasons": []})); sys.exit(0)'
        $r = Test-ContentReleaseGate -Python $script:venvPython -AppRoot $script:gateApp
        $r.Idle | Should -BeTrue
    }

    It 'is busy, with the gate''s reasons, when it exits 3' {
        Set-FakeGate 'import json, sys; print(json.dumps({"idle": False, "reasons": ["run r1 has a review decision awaiting action"]})); sys.exit(3)'
        $r = Test-ContentReleaseGate -Python $script:venvPython -AppRoot $script:gateApp
        $r.Idle | Should -BeFalse
        $r.Detail | Should -Match 'awaiting action'
    }

    It 'is busy when the gate cannot be read or run (never a guess)' {
        Set-FakeGate 'import sys; sys.exit(2)'
        (Test-ContentReleaseGate -Python $script:venvPython -AppRoot $script:gateApp).Idle | Should -BeFalse
        (Test-ContentReleaseGate -Python (Join-Path $TestDrive 'no-python.exe') -AppRoot $script:gateApp).Idle | Should -BeFalse
    }

    It 'is busy when the gate does not answer in time' {
        Set-FakeGate 'import time; time.sleep(30)'
        $r = Test-ContentReleaseGate -Python $script:venvPython -AppRoot $script:gateApp -TimeoutSeconds 1
        $r.Idle | Should -BeFalse
        $r.Detail | Should -Match 'did not answer'
    }

    It 'hands the gate its script and database paths whole when the application path has spaces' {
        # production's shell is Windows PowerShell 5.1 (no ProcessStartInfo.ArgumentList): the command line is quoted here
        $spaced = Join-Path $TestDrive 'gate app with spaces'
        New-Item -ItemType Directory -Path (Join-Path $spaced 'scripts') -Force | Out-Null
        New-Item -ItemType Directory -Path (Join-Path $spaced 'data') -Force | Out-Null
        $body = @(
            'import os, sys'
            'here = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))'
            'want = os.path.normcase(os.path.join(here, "data", "pipeline.db"))'
            'ok = len(sys.argv) == 3 and sys.argv[1] == "--db" and os.path.normcase(os.path.abspath(sys.argv[2])) == want'
            'ok = ok and bool(sys.flags.isolated)'
            'print("{\"idle\": %s, \"reasons\": [\"argv %s\"]}" % ("true" if ok else "false", len(sys.argv)))'
            'sys.exit(0 if ok else 3)'
        )
        Set-Content -LiteralPath (Join-Path $spaced 'scripts/release_gate.py') -Value $body -Encoding ASCII
        $r = Test-ContentReleaseGate -Python $script:venvPython -AppRoot $spaced
        $r.Detail | Should -Be 'idle'
        $r.Idle | Should -BeTrue
    }

    It 'quotes a command line that the program reads back as the same arguments' -TestCases @(
        @{ Name = 'plain'; Arguments = @('-I', 'gate.py', '--db', 'pipeline.db') }
        @{ Name = 'spaces'; Arguments = @('C:\Program Files\app\gate.py', 'two words') }
        @{ Name = 'a trailing backslash after a space'; Arguments = @('C:\some dir\', 'next') }
        @{ Name = 'quotes and backslashes before a quote'; Arguments = @('say "hi"', 'a\"b', 'tail\\') }
        @{ Name = 'an empty argument and a tab'; Arguments = @('', "a`tb", 'last') }
    ) {
        param($Name, $Arguments)
        $info = [Diagnostics.ProcessStartInfo]::new($script:venvPython)
        $info.Arguments = '-I -c "import json, sys; print(json.dumps(sys.argv[1:]))" ' + (ConvertTo-ContentCommandLine -ArgumentList $Arguments)
        $info.RedirectStandardOutput = $true
        $info.UseShellExecute = $false
        $process = [Diagnostics.Process]::Start($info)
        $seen = $process.StandardOutput.ReadToEnd()
        $process.WaitForExit()
        $process.ExitCode | Should -Be 0
        $read = @($seen | ConvertFrom-Json | ForEach-Object { $_ })
        $read.Count | Should -Be $Arguments.Count
        for ($i = 0; $i -lt $Arguments.Count; $i++) { $read[$i] | Should -BeExactly $Arguments[$i] }
    }

    It 'doubles a backslash only at the very end of an argument, not before a final newline' {
        # '$' in a .NET pattern also matches before a trailing newline; the quoting anchors on \z
        $line = ConvertTo-ContentCommandLine -ArgumentList @(('a b\' + "`n"), 'c d\')
        $line | Should -BeExactly ('"a b\' + "`n" + '" "c d\\"')
    }

    It 'does not wait on a process the gate started that outlives it and holds its output; no answer read is busy' {
        $pidFile = Join-Path $script:gateApp 'heir.pid'
        Remove-Item -LiteralPath $pidFile -ErrorAction SilentlyContinue
        $body = @(
            'import os, subprocess, sys'
            'child = subprocess.Popen([sys.executable, "-I", "-c", "import time; time.sleep(60)"])  # inherits stdout'
            'target = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "heir.pid")'
            'open(target, "w").write(str(child.pid))'
            'print("{\"idle\": true, \"reasons\": []}", flush=True)'
            'os._exit(0)'
        )
        Set-FakeGate $body
        $childPid = $null
        try {
            $watch = [Diagnostics.Stopwatch]::StartNew()
            $r = Test-ContentReleaseGate -Python $script:venvPython -AppRoot $script:gateApp -TimeoutSeconds 30 -OutputWaitSeconds 2
            $watch.Stop()
            $childPid = [int](Get-Content -LiteralPath $pidFile -Raw)
            Get-Process -Id $childPid -ErrorAction SilentlyContinue | Should -Not -BeNullOrEmpty   # the pipe really was held
            $r.Idle | Should -BeFalse
            $r.Detail | Should -Match 'output did not arrive within 2 s'
            $watch.Elapsed.TotalSeconds | Should -BeLessThan 30
        } finally {
            if ($childPid) { & "$env:SystemRoot/System32/taskkill.exe" /PID $childPid /T /F 2>$null | Out-Null }
        }
    }

    It 'still reads the answer of a gate whose output ends with it (the bounded wait changes nothing there)' {
        Set-FakeGate 'import json, sys; print(json.dumps({"idle": False, "reasons": ["a booking is due"]})); sys.exit(3)'
        $r = Test-ContentReleaseGate -Python $script:venvPython -AppRoot $script:gateApp -OutputWaitSeconds 1
        $r.Idle | Should -BeFalse
        $r.Detail | Should -Be 'busy: a booking is due'
    }

    It 'stops the whole tree of a gate that does not answer (a child it started included)' {
        # no Process.Kill($true) on Windows PowerShell 5.1; a venv python.exe is itself a parent of the real interpreter
        $pidFile = Join-Path $script:gateApp 'child.pid'
        Remove-Item -LiteralPath $pidFile -ErrorAction SilentlyContinue
        $body = @(
            'import os, subprocess, sys, time'
            'child = subprocess.Popen([sys.executable, "-I", "-c", "import time; time.sleep(120)"])'
            'target = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "child.pid")'
            'open(target + ".tmp", "w").write(str(child.pid))'
            'os.replace(target + ".tmp", target)'
            'time.sleep(120)'
        )
        Set-FakeGate $body
        $childPid = $null
        try {
            $r = Test-ContentReleaseGate -Python $script:venvPython -AppRoot $script:gateApp -TimeoutSeconds 5
            $r.Idle | Should -BeFalse
            $r.Detail | Should -Match 'did not answer'
            Test-Path -LiteralPath $pidFile | Should -BeTrue
            $childPid = [int](Get-Content -LiteralPath $pidFile -Raw)
            $deadline = [datetime]::UtcNow.AddSeconds(10)
            while ((Get-Process -Id $childPid -ErrorAction SilentlyContinue) -and [datetime]::UtcNow -lt $deadline) { Start-Sleep -Milliseconds 200 }
            Get-Process -Id $childPid -ErrorAction SilentlyContinue | Should -BeNullOrEmpty
        } finally {
            if ($childPid) { Stop-Process -Id $childPid -Force -ErrorAction SilentlyContinue }
        }
    }

    It 'the launcher declines the hold while the gate is busy, and stops the worker only once it is idle' {
        $launcher = Get-Content -LiteralPath (Join-Path $PSScriptRoot '../runtime/Start-ContentVmWorkload.ps1') -Raw
        $check = $launcher.IndexOf('Test-ContentReleaseGate')
        $kill = $launcher.IndexOf('taskkill.exe')
        $check | Should -BeGreaterThan 0
        $check | Should -BeLessThan $kill
        $launcher | Should -Match "State declined"
    }
}

Describe 'Windows PowerShell 5.1 runs what the VM runs (production has no PowerShell 7)' {
    BeforeAll {
        $windows = Split-Path $PSScriptRoot -Parent
        $script:vmScripts = @(
            Get-ChildItem -LiteralPath $windows -Filter '*.ps1' -File
            Get-ChildItem -LiteralPath (Join-Path $windows 'lib') -Filter '*.ps1' -File
            Get-ChildItem -LiteralPath (Join-Path $windows 'runtime') -Filter '*.ps1' -File
            Get-ChildItem -LiteralPath (Join-Path $windows 'runtime/lib') -Filter '*.ps1' -File
        ) | ForEach-Object { $_.FullName }
        $script:desktopShell = Join-Path $env:SystemRoot 'System32/WindowsPowerShell/v1.0/powershell.exe'
    }

    It 'finds the installer, deployer, promotion and launcher scripts' {
        $names = $script:vmScripts | ForEach-Object { Split-Path $_ -Leaf }
        foreach ($name in 'Start-ContentVmWorkload.ps1', 'ContentReleaseHold.ps1', 'ContentWorkloadProcess.ps1', 'ContentProbeProcess.ps1',
            'Invoke-ContentReleaseDeployer.ps1', 'ContentReleaseDeployer.ps1', 'Promote-ContentRelease.ps1', 'Update-ContentReleaseTree.ps1') {
            $names | Should -Contain $name
        }
    }

    It 'uses no process member that only .NET Core has (ProcessStartInfo.ArgumentList, Kill with an argument, WaitForExitAsync)' {
        $found = foreach ($file in $script:vmScripts) {
            $tokens = $null; $errors = $null
            $ast = [Management.Automation.Language.Parser]::ParseFile($file, [ref]$tokens, [ref]$errors)
            $members = $ast.FindAll({ param($node) $node -is [Management.Automation.Language.MemberExpressionAst] }, $true)
            foreach ($member in $members) {
                $name = [string]$member.Member.Extent.Text
                $arguments = 0
                if ($member -is [Management.Automation.Language.InvokeMemberExpressionAst] -and $member.Arguments) { $arguments = $member.Arguments.Count }
                if ($name -eq 'ArgumentList' -or $name -eq 'WaitForExitAsync' -or ($name -eq 'Kill' -and $arguments -gt 0)) {
                    '{0}:{1} {2}' -f (Split-Path $file -Leaf), $member.Extent.StartLineNumber, $member.Extent.Text
                }
            }
        }
        $found | Should -BeNullOrEmpty
    }

    It 'parses under Windows PowerShell 5.1 (no ternary, ??, ?., && or ||)' {
        if (-not (Test-Path -LiteralPath $script:desktopShell)) { Set-ItResult -Skipped -Because 'Windows PowerShell is not on this machine'; return }
        $checker = Join-Path $TestDrive 'parse.ps1'
        Set-Content -LiteralPath $checker -Encoding ASCII -Value @(
            'param([string]$List)'
            'if ($PSVersionTable.PSVersion.Major -ne 5) { "not Windows PowerShell 5: $($PSVersionTable.PSVersion)"; exit 2 }'
            '$bad = 0'
            'foreach ($file in Get-Content -LiteralPath $List) {'
            '    $tokens = $null; $errors = $null'
            '    $null = [Management.Automation.Language.Parser]::ParseFile($file, [ref]$tokens, [ref]$errors)'
            '    foreach ($e in $errors) { $bad++; "{0}:{1} {2}" -f $file, $e.Extent.StartLineNumber, $e.Message }'
            '}'
            'exit ([Math]::Min($bad, 1))'
        )
        $list = Join-Path $TestDrive 'parse.txt'
        Set-Content -LiteralPath $list -Value $script:vmScripts -Encoding UTF8
        $output = & $script:desktopShell -NoProfile -NonInteractive -ExecutionPolicy Bypass -File $checker -List $list
        $code = $LASTEXITCODE
        ($output -join "`n") | Should -BeNullOrEmpty
        $code | Should -Be 0
    }
}
