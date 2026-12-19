BeforeAll {
    . (Join-Path $PSScriptRoot '../lib/ContentReleaseDeployer.ps1')
    $script:git = (Get-Command git).Source
    $script:keygen = Join-Path $env:SystemRoot 'System32/OpenSSH/ssh-keygen.exe'

    function New-Repository {
        $dir = Join-Path $TestDrive ([guid]::NewGuid().ToString('n'))
        New-Item -ItemType Directory -Path $dir | Out-Null
        foreach ($a in @(@('init', '--quiet'), @('config', 'user.email', 't@example.invalid'), @('config', 'user.name', 'Test'),
                         @('config', 'commit.gpgsign', 'false'), @('config', 'tag.gpgsign', 'false'), @('config', 'core.autocrlf', 'false'))) {
            Assert-ContentGit (Invoke-ContentGit -Git $script:git -App $dir -Arguments $a) 'setup' | Out-Null
        }
        Set-Content -LiteralPath (Join-Path $dir 'requirements.txt') -Value 'pytest' -NoNewline
        Set-Content -LiteralPath (Join-Path $dir 'data.json') -Value 'v1' -NoNewline
        Commit -Dir $dir -Message 'first' | Out-Null
        return $dir
    }
    function Commit([string]$Dir, [string]$Message) {
        Assert-ContentGit (Invoke-ContentGit -Git $script:git -App $Dir -Arguments @('add', '-A')) 'add' | Out-Null
        Assert-ContentGit (Invoke-ContentGit -Git $script:git -App $Dir -Arguments @('commit', '--quiet', '-m', $Message)) 'commit' | Out-Null
        (Invoke-ContentGit -Git $script:git -App $Dir -Arguments @('rev-parse', 'HEAD')).Stdout.Trim()
    }
    function New-SigningKey([string]$Name) {
        $key = Join-Path $TestDrive "$Name-$([guid]::NewGuid().ToString('n'))"
        $r = Invoke-ContentNative -FilePath $script:keygen -ArgumentList @('-q', '-t', 'ed25519', '-N', '', '-C', $Name, '-f', $key)
        if ($r.ExitCode) { throw "ssh-keygen failed: $($r.Stderr)" }
        return $key
    }
    function New-SignedTag([string]$Dir, [string]$Tag, [string]$Key) {
        $pub = "$Key.pub".Replace('\', '/')
        Assert-ContentGit (Invoke-ContentGit -Git $script:git -App $Dir -Arguments @('-c', 'gpg.format=ssh', '-c', "user.signingkey=$pub",
            'tag', '-s', '-m', $Tag, $Tag)) 'signed tag' | Out-Null
    }
    function New-Signers([string]$Name, [string]$Key) {
        $file = Join-Path $TestDrive "signers-$([guid]::NewGuid().ToString('n'))"
        $parts = (Get-Content "$Key.pub" -Raw).Trim().Split(' ')
        Set-Content -LiteralPath $file -Value "$Name namespaces=`"git`" $($parts[0]) $($parts[1])" -Encoding ASCII
        return $file
    }
}

Describe 'Release versions' {
    It 'orders release candidates before their final release' {
        $tags = 'v1.0.0-rc9', 'v1.0.0-rc10', 'v1.0.0', 'v1.0.1-rc1', 'v0.9.9'
        Select-ContentReleaseCandidate -Tags $tags -Current 'v1.0.0-rc9' | Should -Be 'v1.0.1-rc1'
        Select-ContentReleaseCandidate -Tags ('v1.0.0-rc9', 'v1.0.0-rc10') -Current 'v1.0.0-rc9' | Should -Be 'v1.0.0-rc10'
        Select-ContentReleaseCandidate -Tags ('v1.0.0-rc10', 'v1.0.0') -Current 'v1.0.0-rc10' | Should -Be 'v1.0.0'
    }

    It 'never goes back to an older release and ignores non-release tags' {
        Select-ContentReleaseCandidate -Tags ('v1.0.0-rc7', 'experiment', 'v2', 'v1.0.0-rc8x') -Current 'v1.0.0-rc8' | Should -BeNullOrEmpty
    }

    It 'skips tags already turned down' {
        Select-ContentReleaseCandidate -Tags ('v1.0.0-rc10', 'v1.0.0-rc11') -Current 'v1.0.0-rc9' -Rejected 'v1.0.0-rc11' | Should -Be 'v1.0.0-rc10'
    }

    It 'finds nothing when the running tree is not a release' {
        Select-ContentReleaseCandidate -Tags ('v1.0.0-rc10') -Current '' | Should -BeNullOrEmpty
    }
}

Describe 'Release signatures' {
    BeforeAll {
        $script:repo = New-Repository
        $script:operator = New-SigningKey 'operator'
        $script:intruder = New-SigningKey 'intruder'
        $script:signers = New-Signers 'operator' $script:operator
    }

    It 'accepts a tag signed by the pinned signer' {
        New-SignedTag -Dir $script:repo -Tag 'v1.0.0-rc1' -Key $script:operator
        (Test-ContentReleaseSignature -Git $script:git -App $script:repo -Tag 'v1.0.0-rc1' -SignersFile $script:signers -Signer 'operator').Valid |
            Should -BeTrue
    }

    It 'refuses a tag signed by any other key' {
        New-SignedTag -Dir $script:repo -Tag 'v1.0.0-rc2' -Key $script:intruder
        (Test-ContentReleaseSignature -Git $script:git -App $script:repo -Tag 'v1.0.0-rc2' -SignersFile $script:signers -Signer 'operator').Valid |
            Should -BeFalse
    }

    It 'refuses unsigned and lightweight tags' {
        Assert-ContentGit (Invoke-ContentGit -Git $script:git -App $script:repo -Arguments @('tag', '-a', '-m', 'x', 'v1.0.0-rc3')) 'tag' | Out-Null
        Assert-ContentGit (Invoke-ContentGit -Git $script:git -App $script:repo -Arguments @('tag', 'v1.0.0-rc4')) 'tag' | Out-Null
        foreach ($tag in 'v1.0.0-rc3', 'v1.0.0-rc4') {
            (Test-ContentReleaseSignature -Git $script:git -App $script:repo -Tag $tag -SignersFile $script:signers -Signer 'operator').Valid |
                Should -BeFalse
        }
    }

    It 'refuses a valid signature under another signer name' {
        New-SignedTag -Dir $script:repo -Tag 'v1.0.0-rc5' -Key $script:operator
        (Test-ContentReleaseSignature -Git $script:git -App $script:repo -Tag 'v1.0.0-rc5' -SignersFile $script:signers -Signer 'someone-else').Valid |
            Should -BeFalse
    }
}

Describe 'Tree update' {
    BeforeEach {
        $script:repo = New-Repository
        $script:first = (Invoke-ContentGit -Git $script:git -App $script:repo -Arguments @('rev-parse', 'HEAD')).Stdout.Trim()
        $script:python = Join-Path $TestDrive 'python.cmd'
        Set-Content -LiteralPath $script:python -Value '@echo pip %* > "%~dp0pip-called.txt"' -Encoding ASCII
        Remove-Item -LiteralPath (Join-Path $TestDrive 'pip-called.txt') -ErrorAction SilentlyContinue
    }

    It 'checks the release out detached and installs requirements only when they changed' {
        Set-Content -LiteralPath (Join-Path $script:repo 'code.py') -Value 'x = 1'
        $second = Commit -Dir $script:repo -Message 'code'
        Assert-ContentGit (Invoke-ContentGit -Git $script:git -App $script:repo -Arguments @('checkout', '--quiet', '--detach', $script:first)) 'reset' | Out-Null
        $r = Update-ContentTree -Git $script:git -App $script:repo -Target $second -Python $script:python
        $r.RequirementsChanged | Should -BeFalse
        Test-Path (Join-Path $TestDrive 'pip-called.txt') | Should -BeFalse
        (Get-Content (Join-Path $script:repo '.git/HEAD') -Raw).Trim() | Should -Be $second  # what the launcher reads

        Set-Content -LiteralPath (Join-Path $script:repo 'requirements.txt') -Value 'pytest==9' -NoNewline
        $third = Commit -Dir $script:repo -Message 'deps'
        Assert-ContentGit (Invoke-ContentGit -Git $script:git -App $script:repo -Arguments @('checkout', '--quiet', '--detach', $second)) 'reset' | Out-Null
        (Update-ContentTree -Git $script:git -App $script:repo -Target $third -Python $script:python).RequirementsChanged | Should -BeTrue
        Test-Path (Join-Path $TestDrive 'pip-called.txt') | Should -BeTrue
    }

    It 'installs a release from its hashed lock: --require-hashes, --no-deps, wheels only (QF-76)' {
        Set-Content -LiteralPath (Join-Path $script:repo 'requirements.txt') -Value 'pytest==9' -NoNewline
        Set-Content -LiteralPath (Join-Path $script:repo 'requirements.lock') -Value "pytest==9 \`n    --hash=sha256:$('a' * 64)" -NoNewline
        $second = Commit -Dir $script:repo -Message 'locked deps'
        Assert-ContentGit (Invoke-ContentGit -Git $script:git -App $script:repo -Arguments @('checkout', '--quiet', '--detach', $script:first)) 'reset' | Out-Null
        (Update-ContentTree -Git $script:git -App $script:repo -Target $second -Python $script:python -RequireHashedLock).RequirementsChanged | Should -BeTrue
        $pip = (Get-Content (Join-Path $TestDrive 'pip-called.txt') -Raw).Trim()
        $pip | Should -Match '(^| )--require-hashes( |$)'
        $pip | Should -Match '(^| )--no-deps( |$)'
        $pip | Should -Match '(^| )--only-binary=:all:( |$)'
        $pip | Should -Match '-r requirements\.lock$'
        $pip | Should -Not -Match 'requirements\.txt'
    }

    It 'installs again when only the hashes in the lock change (QF-76)' {
        Set-Content -LiteralPath (Join-Path $script:repo 'requirements.lock') -Value "pytest==9 \`n    --hash=sha256:$('a' * 64)" -NoNewline
        $second = Commit -Dir $script:repo -Message 'lock'
        Set-Content -LiteralPath (Join-Path $script:repo 'requirements.lock') -Value "pytest==9 \`n    --hash=sha256:$('b' * 64)" -NoNewline
        $third = Commit -Dir $script:repo -Message 'rehashed'
        Assert-ContentGit (Invoke-ContentGit -Git $script:git -App $script:repo -Arguments @('checkout', '--quiet', '--detach', $second)) 'reset' | Out-Null
        (Update-ContentTree -Git $script:git -App $script:repo -Target $third -Python $script:python -RequireHashedLock).RequirementsChanged | Should -BeTrue
        (Get-Content (Join-Path $TestDrive 'pip-called.txt') -Raw) | Should -Match '--require-hashes'
    }

    It 'refuses a new release without the hashed lock, and restores an older release as it was installed (QF-76)' {
        Set-Content -LiteralPath (Join-Path $script:repo 'requirements.txt') -Value 'pytest==9' -NoNewline
        $second = Commit -Dir $script:repo -Message 'unlocked deps'
        Assert-ContentGit (Invoke-ContentGit -Git $script:git -App $script:repo -Arguments @('checkout', '--quiet', '--detach', $script:first)) 'reset' | Out-Null
        { Update-ContentTree -Git $script:git -App $script:repo -Target $second -Python $script:python -RequireHashedLock } | Should -Throw '*unhashed dependency install is refused*'
        Test-Path (Join-Path $TestDrive 'pip-called.txt') | Should -BeFalse
        (Invoke-ContentGit -Git $script:git -App $script:repo -Arguments @('rev-parse', 'HEAD')).Stdout.Trim() | Should -Be $second
        # Restore-Previous (no switch) back to a release from before the lock: installed as it was before
        Update-ContentTree -Git $script:git -App $script:repo -Target $script:first -Python $script:python | Out-Null
        (Get-Content (Join-Path $TestDrive 'pip-called.txt') -Raw) | Should -Match '-r requirements\.txt'
    }

    It 'keeps a production data change the release does not touch' {
        Set-Content -LiteralPath (Join-Path $script:repo 'code.py') -Value 'x = 1'
        $second = Commit -Dir $script:repo -Message 'code'
        Assert-ContentGit (Invoke-ContentGit -Git $script:git -App $script:repo -Arguments @('checkout', '--quiet', '--detach', $script:first)) 'reset' | Out-Null
        Set-Content -LiteralPath (Join-Path $script:repo 'data.json') -Value 'production' -NoNewline
        Update-ContentTree -Git $script:git -App $script:repo -Target $second -Python $script:python | Out-Null
        Get-Content (Join-Path $script:repo 'data.json') -Raw | Should -Be 'production'
    }

    It 'stops when production changed a file the release changes differently' {
        Set-Content -LiteralPath (Join-Path $script:repo 'data.json') -Value 'release' -NoNewline
        $second = Commit -Dir $script:repo -Message 'data'
        Assert-ContentGit (Invoke-ContentGit -Git $script:git -App $script:repo -Arguments @('checkout', '--quiet', '--detach', $script:first)) 'reset' | Out-Null
        Set-Content -LiteralPath (Join-Path $script:repo 'data.json') -Value 'production' -NoNewline
        { Update-ContentTree -Git $script:git -App $script:repo -Target $second -Python $script:python } | Should -Throw '*differently*'
        (Invoke-ContentGit -Git $script:git -App $script:repo -Arguments @('rev-parse', 'HEAD')).Stdout.Trim() | Should -Be $script:first
    }
}

Describe 'Rollback across the hashed lock (QF-76 O1)' {
    BeforeAll {
        # The deployer's own update step (Invoke-ContentReleaseDeployer.ps1; the wiring test below holds the two equal).
        function Invoke-DeployerUpdate([string]$App, [string]$Target, [string]$Python) {
            $forward = -not (Test-ContentEarlierRelease -Git $script:git -App $App -Target $Target)
            Update-ContentTree -Git $script:git -App $App -Target $Target -Python $Python -RequireHashedLock:$forward
        }
    }
    BeforeEach {
        $script:repo = New-Repository
        $script:first = (Invoke-ContentGit -Git $script:git -App $script:repo -Arguments @('rev-parse', 'HEAD')).Stdout.Trim()
        $script:python = Join-Path $TestDrive 'python.cmd'
        Set-Content -LiteralPath $script:python -Value '@echo pip %* > "%~dp0pip-called.txt"' -Encoding ASCII
        Remove-Item -LiteralPath (Join-Path $TestDrive 'pip-called.txt') -ErrorAction SilentlyContinue
        # production runs a release with the hashed lock; $script:first is the release before it
        Set-Content -LiteralPath (Join-Path $script:repo 'requirements.txt') -Value 'pytest==9' -NoNewline
        Set-Content -LiteralPath (Join-Path $script:repo 'requirements.lock') -Value "pytest==9 \`n    --hash=sha256:$('a' * 64)" -NoNewline
        $script:locked = Commit -Dir $script:repo -Message 'locked release'
    }

    It 'a signed rollback tag on a release from before the lock installs it from its requirements.txt' {
        $key = New-SigningKey 'operator'
        Assert-ContentGit (Invoke-ContentGit -Git $script:git -App $script:repo -Arguments @('checkout', '--quiet', '--detach', $script:first)) 'tag point' | Out-Null
        New-SignedTag -Dir $script:repo -Tag 'v1.0.1' -Key $key
        Assert-ContentGit (Invoke-ContentGit -Git $script:git -App $script:repo -Arguments @('checkout', '--quiet', '--detach', $script:locked)) 'running release' | Out-Null
        (Test-ContentReleaseSignature -Git $script:git -App $script:repo -Tag 'v1.0.1' -SignersFile (New-Signers 'operator' $key) -Signer 'operator').Valid | Should -BeTrue
        $target = (Invoke-ContentGit -Git $script:git -App $script:repo -Arguments @('rev-parse', 'refs/tags/v1.0.1^{commit}')).Stdout.Trim()

        (Invoke-DeployerUpdate -App $script:repo -Target $target -Python $script:python).RequirementsChanged | Should -BeTrue
        (Invoke-ContentGit -Git $script:git -App $script:repo -Arguments @('rev-parse', 'HEAD')).Stdout.Trim() | Should -Be $script:first
        $pip = (Get-Content (Join-Path $TestDrive 'pip-called.txt') -Raw).Trim()
        $pip | Should -Match '-r requirements\.txt$'
        $pip | Should -Not -Match 'require-hashes'
    }

    It 'a rollback to an earlier release that has the lock still installs it hashed' {
        Set-Content -LiteralPath (Join-Path $script:repo 'requirements.lock') -Value "pytest==9 \`n    --hash=sha256:$('b' * 64)" -NoNewline
        Commit -Dir $script:repo -Message 'newer locked release' | Out-Null
        (Invoke-DeployerUpdate -App $script:repo -Target $script:locked -Python $script:python).RequirementsChanged | Should -BeTrue
        (Get-Content (Join-Path $TestDrive 'pip-called.txt') -Raw) | Should -Match '--require-hashes .*-r requirements\.lock'
    }

    It 'refuses a forward release that drops the lock' {
        Remove-Item -LiteralPath (Join-Path $script:repo 'requirements.lock')
        Set-Content -LiteralPath (Join-Path $script:repo 'requirements.txt') -Value 'pytest==10' -NoNewline
        $unlocked = Commit -Dir $script:repo -Message 'forward release without the lock'
        Assert-ContentGit (Invoke-ContentGit -Git $script:git -App $script:repo -Arguments @('checkout', '--quiet', '--detach', $script:locked)) 'running release' | Out-Null
        { Invoke-DeployerUpdate -App $script:repo -Target $unlocked -Python $script:python } | Should -Throw '*unhashed dependency install is refused*'
        Test-Path (Join-Path $TestDrive 'pip-called.txt') | Should -BeFalse
    }

    It 'refuses a commit on another line of history (not an earlier release) without the lock' {
        Assert-ContentGit (Invoke-ContentGit -Git $script:git -App $script:repo -Arguments @('checkout', '--quiet', '--detach', $script:first)) 'branch point' | Out-Null
        Set-Content -LiteralPath (Join-Path $script:repo 'requirements.txt') -Value 'pytest==8' -NoNewline
        $side = Commit -Dir $script:repo -Message 'side release without the lock'
        Assert-ContentGit (Invoke-ContentGit -Git $script:git -App $script:repo -Arguments @('checkout', '--quiet', '--detach', $script:locked)) 'running release' | Out-Null
        Test-ContentEarlierRelease -Git $script:git -App $script:repo -Target $side | Should -BeFalse
        Test-ContentEarlierRelease -Git $script:git -App $script:repo -Target $script:first | Should -BeTrue
        Test-ContentEarlierRelease -Git $script:git -App $script:repo -Target $script:locked | Should -BeTrue
        { Invoke-DeployerUpdate -App $script:repo -Target $side -Python $script:python } | Should -Throw '*unhashed dependency install is refused*'
    }

    It 'throws, never guesses a rollback, when the history cannot be read' {
        { Test-ContentEarlierRelease -Git $script:git -App $script:repo -Target ('0' * 40) } | Should -Throw '*earlier release failed*'
    }
}

Describe 'Hashed dependency install wiring (QF-76)' {
    BeforeAll {
        $script:windows = Join-Path $PSScriptRoot '..'
        $script:deployer = Get-Content (Join-Path $script:windows 'Invoke-ContentReleaseDeployer.ps1') -Raw
        $script:manual = Get-Content (Join-Path $script:windows 'Update-ContentReleaseTree.ps1') -Raw
    }

    It 'the deployer requires the lock for a forward release only and leaves the restore call as it was' {
        $script:deployer | Should -Match '\$forward = -not \(Test-ContentEarlierRelease -Git \$git -App \$app -Target \$target\)'
        $script:deployer | Should -Match 'Update-ContentTree -Git \$git -App \$app -Target \$target -Python \$python -RequireHashedLock:\$forward'
        $script:deployer | Should -Match 'Update-ContentTree -Git \$git -App \$app -Target \$State\.previous -Python \$python\)'
        $script:deployer | Should -Match "'requirements\.txt', 'requirements\.lock'"
    }

    It 'the elevated procedure installs offline with hashes and has no PyPI fallback' {
        $script:manual | Should -Match '--require-hashes --no-deps --only-binary=:all: `\s+--no-index --find-links'
        # PyPI appears only in the -Rollback branch for a release from before the lock (installed as it shipped)
        $rollbackBranch = $script:manual.IndexOf('elseif ($Rollback -and $earlier)')
        $rollbackBranch | Should -BeGreaterThan 0
        ([regex]::Matches($script:manual, 'installing from PyPI')).Count | Should -Be 1
        $script:manual.IndexOf('installing from PyPI') | Should -BeGreaterThan $rollbackBranch
        $script:manual.IndexOf('installing from PyPI') | Should -BeLessThan $script:manual.IndexOf("throw 'The release has no hashed requirements.lock")
        $script:manual | Should -Match 'unhashed dependency install is refused'
    }

    It 'the elevated procedure rolls back to a release from before the lock only with -Rollback to an earlier commit (QF-76 O1)' {
        $script:manual | Should -Match '\[switch\]\$Rollback'
        $script:manual | Should -Match 'git merge-base --is-ancestor \$target \$previous'
        $script:manual | Should -Match 'if \(\$Rollback -and -not \$earlier\) \{ throw'
        $script:manual | Should -Match '\} elseif \(\$Rollback -and \$earlier\) \{'
        # the lock is tried first, so a rollback to a release that has it still installs hashed and offline
        $lockFirst = $script:manual.IndexOf("if (Test-Path -LiteralPath (Join-Path `$App 'requirements.lock')) {")
        $lockFirst | Should -BeGreaterThan 0
        $lockFirst | Should -BeLessThan $script:manual.IndexOf('elseif ($Rollback -and $earlier)')
    }
}

Describe 'Release check, not the whole suite (production ran it for 7 h 27 min)' {
    BeforeAll {
        $script:windows = Join-Path $PSScriptRoot '..'
        $script:tree = Join-Path $TestDrive 'candidate'
        New-Item -ItemType Directory -Path (Join-Path $script:tree 'scripts') -Force | Out-Null
        $script:fake = Join-Path $TestDrive 'check-python.cmd'
        Set-Content -LiteralPath $script:fake -Encoding ASCII -Value @(
            '@echo %*> "%~dp0check-args.txt"'
            '@exit /b %FAKE_CHECK_EXIT%'
        )
        function Read-Text([string]$Name) { Get-Content -LiteralPath (Join-Path $script:windows $Name) -Raw }
    }
    BeforeEach {
        Set-Content -LiteralPath (Join-Path $script:tree 'scripts/release_check.py') -Value 'raise SystemExit(0)' -Encoding ASCII
        Remove-Item -LiteralPath (Join-Path $TestDrive 'check-args.txt') -ErrorAction SilentlyContinue
    }

    It 'runs the tree''s scripts\release_check.py with the arguments given and returns its exit code' -TestCases @(
        @{ Code = 0; Retry = $false }, @{ Code = 1; Retry = $false }, @{ Code = 3; Retry = $true }
    ) {
        param($Code, $Retry)
        $env:FAKE_CHECK_EXIT = [string]$Code
        try { $r = Invoke-ContentReleaseCheck -Python $script:fake -Tree $script:tree -Arguments @('--beside-production') }
        finally { Remove-Item Env:FAKE_CHECK_EXIT }
        $r.ExitCode | Should -Be $Code
        $r.Retry | Should -Be $Retry      # 3: the check could not finish here (its limit, free disk): tried again later
        $called = (Get-Content -LiteralPath (Join-Path $TestDrive 'check-args.txt') -Raw).Trim()
        $called | Should -BeLike '*scripts\release_check.py --beside-production'
        $called | Should -Not -Match 'pytest'
    }

    It 'fails, by name and without running anything, a release that has no release check' {
        Remove-Item -LiteralPath (Join-Path $script:tree 'scripts/release_check.py')
        $r = Invoke-ContentReleaseCheck -Python $script:fake -Tree $script:tree
        $r.ExitCode | Should -Not -Be 0
        $r.Stderr | Should -Match 'no release check'
        $r.Retry | Should -BeFalse        # a verdict: refused, not tried again
        Test-Path -LiteralPath (Join-Path $TestDrive 'check-args.txt') | Should -BeFalse
    }

    It 'stops a check that outlives its backstop and asks for another try, never a refusal' {
        $slow = Join-Path $TestDrive 'slow-python.cmd'
        Set-Content -LiteralPath $slow -Value '@ping -n 30 127.0.0.1 >nul' -Encoding ASCII
        $r = Invoke-ContentReleaseCheck -Python $slow -Tree $script:tree -TimeoutSeconds 1
        $r.Retry | Should -BeTrue
        $r.ExitCode | Should -BeNullOrEmpty
        $r.Stderr | Should -Match 'exceeded 1 seconds'
    }

    It 'the deployer refuses a release only on a verdict: a check that could not finish is tried again' {
        $deployer = Read-Text 'Invoke-ContentReleaseDeployer.ps1'
        $retry = $deployer.IndexOf('if ($suite.Retry) {')
        $retry | Should -BeGreaterThan 0
        $refuse = $deployer.IndexOf('Add-Rejected -Tag $tag -Reason $reason', $retry)
        $retry | Should -BeLessThan $refuse
        $branch = $deployer.Substring($retry, $deployer.IndexOf('if ($suite.ExitCode -ne 0) {', $retry) - $retry)
        $branch | Should -Match 'exit 0'
        $branch | Should -Not -Match 'Add-Rejected|precheckPath'
        # its only receipt is the operator's notice when the sixth try in 24 hours pauses the tag (R3)
        @([regex]::Matches($branch, 'Write-Receipt [^\r\n]*')).Value | Should -Be @("Write-Receipt -Tag `$tag -Outcome 'paused' -Previous `$current -Running `$current -Reason `$why -Retry `$again")
    }

    It 'the deployer''s check beside production is the release check with a 25-minute backstop, never pytest' {
        $deployer = Read-Text 'Invoke-ContentReleaseDeployer.ps1'
        $deployer | Should -Match "Invoke-ContentReleaseCheck -Python \`$python -Tree \`$tree -Arguments @\('--beside-production'\)"
        $deployer | Should -Match '-RemoveEnvironment @\(''RELIC_ENVIRONMENT''\) -TimeoutSeconds 1500'
        $deployer | Should -Not -Match 'pytest'
        (Read-Text 'lib/ContentReleaseDeployer.ps1') | Should -Not -Match "'pytest'"
        # the launcher's check stops at 25 minutes; the deployer waits 30 for its verdict
        $deployer | Should -Match 'Wait-ContentCondition -Minutes 30 -PollSeconds 5'
        $deployer | Should -Match 'gave no result within 30 minutes'
    }

    It 'the elevated procedure runs the release check; the whole suite only for -Rollback to a release from before it' {
        $manual = Read-Text 'Update-ContentReleaseTree.ps1'
        $body = $manual.Substring($manual.IndexOf('param('))
        $check = $body.IndexOf("Invoke-Native { & `$python (Join-Path `$App 'scripts\release_check.py') } 'release check'")
        $check | Should -BeGreaterThan 0
        $older = $body.IndexOf('} elseif ($Rollback -and $earlier) {', $check)
        $older | Should -BeGreaterThan $check
        $suite = [regex]::Matches($body, '-m pytest')
        $suite.Count | Should -Be 1
        $suite[0].Index | Should -BeGreaterThan $older
        $suite[0].Index | Should -BeLessThan $body.IndexOf("throw 'The release has no release check")
        # the check runs inside the try whose catch returns to the previous commit
        $check | Should -BeLessThan $body.IndexOf('} catch {')
        $body.IndexOf('try {') | Should -BeLessThan $check
    }
}

Describe 'The elevated procedure returns to the previous commit when the release check fails' {
    BeforeAll {
        $script:update = Join-Path $PSScriptRoot '../Update-ContentReleaseTree.ps1'
        $script:basePython = (Get-Command python -ErrorAction SilentlyContinue).Source
        if ($env:QF_PYTHON) { $script:basePython = $env:QF_PYTHON }
        function Set-Check([string]$Dir, [int]$Exit) {
            # a release check that records that it ran, and how, then passes or fails
            New-Item -ItemType Directory -Path (Join-Path $Dir 'scripts') -Force | Out-Null
            Set-Content -LiteralPath (Join-Path $Dir 'scripts/release_check.py') -Encoding ASCII -Value @(
                'import pathlib, sys'
                'pathlib.Path(sys.argv[0]).resolve().parent.parent.parent.joinpath("check-ran.txt").write_text(" ".join(sys.argv), encoding="ascii")'
                "raise SystemExit($Exit)"
            )
        }
        function Invoke-Update([string]$App, [string]$Commit) {
            Push-Location $TestDrive
            try {
                & $script:update -Commit $Commit -App $App -Stage $script:stage -HandoffFlag $script:flag -ModelSha256 $script:modelHash *>&1 | Out-Null
            } catch { $script:updateError = $_ } finally { Pop-Location }
        }
    }
    BeforeEach {
        $script:root = Join-Path $TestDrive ([guid]::NewGuid().ToString('n'))
        New-Item -ItemType Directory -Path $script:root | Out-Null
        $script:stage = Join-Path $script:root 'stage'
        New-Item -ItemType Directory -Path (Join-Path $script:stage 'wheels') -Force | Out-Null
        Set-Content -LiteralPath (Join-Path $script:stage 'realesrgan_x4plus.onnx') -Value 'model' -Encoding ASCII
        $script:modelHash = (Get-FileHash (Join-Path $script:stage 'realesrgan_x4plus.onnx')).Hash
        $script:flag = Join-Path $script:root 'relic-promote.flag'
        Set-Content -LiteralPath $script:flag -Value 'stopped test' -Encoding ASCII
        $script:app = Join-Path $script:root 'app'
        New-Item -ItemType Directory -Path $script:app | Out-Null
        foreach ($a in @(@('init', '--quiet'), @('config', 'user.email', 't@example.invalid'), @('config', 'user.name', 'Test'),
                         @('config', 'commit.gpgsign', 'false'), @('config', 'core.autocrlf', 'false'))) {
            Assert-ContentGit (Invoke-ContentGit -Git $script:git -App $script:app -Arguments $a) 'setup' | Out-Null
        }
        Set-Content -LiteralPath (Join-Path $script:app '.gitignore') -Value @('.venv/', 'tools/') -Encoding ASCII
        Set-Content -LiteralPath (Join-Path $script:app 'requirements.lock') -Value '# nothing to install' -Encoding ASCII
        Set-Check -Dir $script:app -Exit 0
        # the release's own copy of the procedure, which the script checks it is (an older copy runs the whole suite)
        New-Item -ItemType Directory -Path (Join-Path $script:app 'deployment/windows') -Force | Out-Null
        Copy-Item -LiteralPath $script:update -Destination (Join-Path $script:app 'deployment/windows/Update-ContentReleaseTree.ps1')
        $script:previous = Commit -Dir $script:app -Message 'running release'
        # the venv python the script runs (.venv\Scripts\python.exe), with the base interpreter's pip
        & $script:basePython -m venv --system-site-packages --without-pip (Join-Path $script:app '.venv')
        Remove-Item -LiteralPath (Join-Path $script:root 'check-ran.txt') -ErrorAction SilentlyContinue
    }

    It 'runs the release check (not pytest), and on its failure checks the previous commit out and signals it' {
        Set-Check -Dir $script:app -Exit 1
        $target = Commit -Dir $script:app -Message 'release whose check fails'
        Assert-ContentGit (Invoke-ContentGit -Git $script:git -App $script:app -Arguments @('checkout', '--quiet', '--detach', $script:previous)) 'running' | Out-Null
        Invoke-Update -App $script:app -Commit $target
        $LASTEXITCODE | Should -Be 1
        (Get-Content -LiteralPath (Join-Path $script:root 'check-ran.txt') -Raw) | Should -Match 'scripts[\\/]release_check\.py$'
        (Invoke-ContentGit -Git $script:git -App $script:app -Arguments @('rev-parse', 'HEAD')).Stdout.Trim() | Should -Be $script:previous
        (Get-Content -LiteralPath $script:flag -TotalCount 1).Trim() | Should -Be "ready $($script:previous)"
    }

    It 'refuses, changing nothing and signalling the previous commit, when it is not the release''s own copy' {
        Add-Content -LiteralPath (Join-Path $script:app 'deployment/windows/Update-ContentReleaseTree.ps1') -Value '# a later edit'
        $target = Commit -Dir $script:app -Message 'release whose procedure differs from the copy run'
        Assert-ContentGit (Invoke-ContentGit -Git $script:git -App $script:app -Arguments @('checkout', '--quiet', '--detach', $script:previous)) 'running' | Out-Null
        Invoke-Update -App $script:app -Commit $target
        $LASTEXITCODE | Should -Be 1
        Test-Path -LiteralPath (Join-Path $script:root 'check-ran.txt') | Should -BeFalse
        (Invoke-ContentGit -Git $script:git -App $script:app -Arguments @('rev-parse', 'HEAD')).Stdout.Trim() | Should -Be $script:previous
        (Get-Content -LiteralPath $script:flag -TotalCount 1).Trim() | Should -Be "ready $($script:previous)"
    }

    It 'refuses a release without scripts/release_check.py before anything changes' {
        Assert-ContentGit (Invoke-ContentGit -Git $script:git -App $script:app -Arguments @('rm', '--quiet', 'scripts/release_check.py')) 'rm' | Out-Null
        $target = Commit -Dir $script:app -Message 'release without the release check'
        Assert-ContentGit (Invoke-ContentGit -Git $script:git -App $script:app -Arguments @('checkout', '--quiet', '--detach', $script:previous)) 'running' | Out-Null
        Invoke-Update -App $script:app -Commit $target
        $LASTEXITCODE | Should -Be 1
        Test-Path -LiteralPath (Join-Path $script:root 'check-ran.txt') | Should -BeFalse
        (Invoke-ContentGit -Git $script:git -App $script:app -Arguments @('rev-parse', 'HEAD')).Stdout.Trim() | Should -Be $script:previous
        (Get-Content -LiteralPath $script:flag -TotalCount 1).Trim() | Should -Be "ready $($script:previous)"
    }

    It '-VerifyOnly answers before production is stopped and changes nothing' {
        Set-Content -LiteralPath $script:flag -Value 'running' -Encoding ASCII     # no "stopped": not needed
        Set-Content -LiteralPath (Join-Path $script:app 'code.py') -Value 'x = 1' -Encoding ASCII
        $good = Commit -Dir $script:app -Message 'release with its own procedure and check'
        Add-Content -LiteralPath (Join-Path $script:app 'deployment/windows/Update-ContentReleaseTree.ps1') -Value '# a later edit'
        $other = Commit -Dir $script:app -Message 'release whose procedure differs'
        Assert-ContentGit (Invoke-ContentGit -Git $script:git -App $script:app -Arguments @('checkout', '--quiet', '--detach', $script:previous)) 'running' | Out-Null
        foreach ($case in @(@{ Commit = $good; Exit = 0 }, @{ Commit = $other; Exit = 1 })) {
            Push-Location $TestDrive
            try { & $script:update -Commit $case.Commit -App $script:app -HandoffFlag $script:flag -VerifyOnly *>&1 | Out-Null } finally { Pop-Location }
            $LASTEXITCODE | Should -Be $case.Exit
        }
        Test-Path -LiteralPath (Join-Path $script:root 'check-ran.txt') | Should -BeFalse
        (Invoke-ContentGit -Git $script:git -App $script:app -Arguments @('rev-parse', 'HEAD')).Stdout.Trim() | Should -Be $script:previous
        (Get-Content -LiteralPath $script:flag -TotalCount 1).Trim() | Should -Be 'running'
    }

    It 'signals the release once its release check passes' {
        Set-Content -LiteralPath (Join-Path $script:app 'code.py') -Value 'x = 1' -Encoding ASCII
        $target = Commit -Dir $script:app -Message 'release whose check passes'
        Assert-ContentGit (Invoke-ContentGit -Git $script:git -App $script:app -Arguments @('checkout', '--quiet', '--detach', $script:previous)) 'running' | Out-Null
        Invoke-Update -App $script:app -Commit $target
        $LASTEXITCODE | Should -Be 0
        Test-Path -LiteralPath (Join-Path $script:root 'check-ran.txt') | Should -BeTrue
        (Invoke-ContentGit -Git $script:git -App $script:app -Arguments @('rev-parse', 'HEAD')).Stdout.Trim() | Should -Be $target
        (Get-Content -LiteralPath $script:flag -TotalCount 1).Trim() | Should -Be "ready $target"
    }
}

Describe 'Helpers' {
    It 'reads ISO timestamps as UTC whatever the local time zone' {
        (ConvertTo-ContentUtc '2026-10-23T18:00:00.0000000Z') | Should -Be ([datetime]::new(2026, 10, 23, 18, 0, 0, [DateTimeKind]::Utc))
        (ConvertTo-ContentUtc $null) | Should -Be ([datetime]::MinValue)
    }

    It 'passes arguments with spaces and quotes to native commands intact' {
        $r = Invoke-ContentNative -FilePath $env:ComSpec -ArgumentList @('/d', '/c', 'echo', 'a b')
        $r.Stdout.Trim() | Should -Be '"a b"'
    }
}

Describe 'A check that could not finish is tried again later, never refused (R3)' {
    BeforeAll {
        $script:retryTag = 'v1.0.0-rc2'
        $script:retryCommit = 'c' * 40
        function New-RetryFile { Join-Path $TestDrive "retry-$([guid]::NewGuid().ToString('n')).json" }
    }

    It 'waits 15, 30, then 60 minutes after each try, read back from the file as a later run does' {
        $path = New-RetryFile
        $start = [datetime]::new(2026, 12, 18, 12, 0, 0, [DateTimeKind]::Utc)
        $now = $start
        $expected = @(15, 30, 60, 60, 60)
        for ($i = 0; $i -lt $expected.Count; $i++) {
            $r = Add-ContentReleaseRetry -Path $path -Tag $script:retryTag -Commit $script:retryCommit -Reason "try $($i + 1)" -NowUtc $now
            $r.Attempts | Should -Be ($i + 1)
            $r.Paused | Should -BeFalse
            $r.NextAtUtc | Should -Be $now.AddMinutes($expected[$i])
            # a later run knows only the file
            $read = Read-ContentReleaseRetry -Path $path -Tag $script:retryTag -Commit $script:retryCommit
            $read.Attempts | Should -Be ($i + 1)
            $read.NextAtUtc | Should -Be $now.AddMinutes($expected[$i])
            $read.Paused | Should -BeFalse
            $read.Reason | Should -Be "try $($i + 1)"
            $now = $read.NextAtUtc.AddMinutes(1)
        }
    }

    It 'pauses the tag at the sixth try within 24 hours, and it stays paused until cleared; nothing is refused' {
        $path = New-RetryFile
        $now = [datetime]::new(2026, 12, 18, 0, 0, 0, [DateTimeKind]::Utc)
        for ($i = 1; $i -le 6; $i++) {
            $r = Add-ContentReleaseRetry -Path $path -Tag $script:retryTag -Commit $script:retryCommit -Reason 'limit' -NowUtc $now.AddHours($i)
        }
        $r.Attempts | Should -Be 6
        $r.MaxAttempts | Should -Be 6
        $r.Paused | Should -BeTrue
        $read = Read-ContentReleaseRetry -Path $path -Tag $script:retryTag -Commit $script:retryCommit
        $read.Paused | Should -BeTrue
        $read.PausedAtUtc | Should -Be $now.AddHours(6)
        # a pause is not undone by time: the operator's /deploy (or a newer release) moves it on
        (Add-ContentReleaseRetry -Path $path -Tag $script:retryTag -Commit $script:retryCommit -Reason 'limit' -NowUtc $now.AddDays(3)).Paused | Should -BeTrue
        Clear-ContentReleaseRetry -Path $path -Tag $script:retryTag
        Read-ContentReleaseRetry -Path $path -Tag $script:retryTag -Commit $script:retryCommit | Should -BeNullOrEmpty
    }

    It 'counts only the tries of the last 24 hours' {
        $path = New-RetryFile
        $now = [datetime]::new(2026, 12, 18, 0, 0, 0, [DateTimeKind]::Utc)
        for ($i = 0; $i -lt 5; $i++) {
            Add-ContentReleaseRetry -Path $path -Tag $script:retryTag -Commit $script:retryCommit -Reason 'limit' -NowUtc $now.AddHours($i) | Out-Null
        }
        $r = Add-ContentReleaseRetry -Path $path -Tag $script:retryTag -Commit $script:retryCommit -Reason 'limit' -NowUtc $now.AddHours(26)
        $r.Paused | Should -BeFalse
        $r.Attempts | Should -Be 3          # the tries at +3 h and +4 h, and this one
        $r.NextAtUtc | Should -Be $now.AddHours(26).AddMinutes(60)
    }

    It 'keeps each tag apart and ignores a record made for another commit' {
        $path = New-RetryFile
        Add-ContentReleaseRetry -Path $path -Tag 'v1.0.0-rc3' -Commit ('d' * 40) -Reason 'other' | Out-Null
        Add-ContentReleaseRetry -Path $path -Tag $script:retryTag -Commit $script:retryCommit -Reason 'limit' | Out-Null
        Read-ContentReleaseRetry -Path $path -Tag $script:retryTag -Commit ('e' * 40) | Should -BeNullOrEmpty
        Clear-ContentReleaseRetry -Path $path -Tag $script:retryTag
        (Read-ContentReleaseRetry -Path $path -Tag 'v1.0.0-rc3' -Commit ('d' * 40)).Attempts | Should -Be 1
        Read-ContentReleaseRetry -Path (New-RetryFile) -Tag $script:retryTag -Commit $script:retryCommit | Should -BeNullOrEmpty
    }

    It 'reads the window''s verdict: <Name>' -TestCases @(
        @{ Name = 'passed'; Verdict = @{ Passed = $true; ExitCode = 0; Detail = 'the release check passed' }; Expected = 'passed' }
        @{ Name = 'a step failed (exit 1)'; Verdict = @{ Passed = $false; ExitCode = 1; Detail = 'the release check failed (exit 1); see verify-x.stdout.log' }; Expected = 'refuse' }
        @{ Name = 'a usage error (exit 2)'; Verdict = @{ Passed = $false; ExitCode = 2; Detail = 'the release check failed (exit 2); see verify-x.stdout.log' }; Expected = 'refuse' }
        @{ Name = 'its time limit or free disk (exit 3)'; Verdict = @{ Passed = $false; ExitCode = 3; Detail = 'the release check failed (exit 3); see verify-x.stdout.log' }; Expected = 'retry' }
        @{ Name = 'the launcher''s 25-minute stop'; Verdict = @{ Passed = $false; ExitCode = $null; Detail = 'the release check exceeded 25 minutes' }; Expected = 'retry' }
        @{ Name = 'no release check in the tree'; Verdict = @{ Passed = $false; ExitCode = $null; Detail = 'the release has no release check (scripts\release_check.py)' }; Expected = 'refuse' }
        @{ Name = 'the tree at another commit'; Verdict = @{ Passed = $false; ExitCode = $null; Detail = "the tree is at $('b' * 40), not $('a' * 40)" }; Expected = 'refuse' }
        @{ Name = 'a check that could not start'; Verdict = @{ Passed = $false; ExitCode = $null; Detail = 'verification could not run: python missing' }; Expected = 'refuse' }
    ) {
        param($Name, $Verdict, $Expected)
        Resolve-ContentWindowVerdict -Verdict ([pscustomobject]$Verdict) | Should -Be $Expected
    }

    It 'reads no verdict within the deployer''s 30 minutes as a check that could not finish' {
        Resolve-ContentWindowVerdict -Verdict $null | Should -Be 'retry'
    }
}

Describe 'The launcher''s verdicts, as the deployer reads them (R3)' {
    BeforeAll {
        . (Join-Path $PSScriptRoot '../runtime/lib/ContentReleaseHold.ps1')
        $script:vApp = Join-Path $TestDrive 'vapp'
        New-Item -ItemType Directory -Path (Join-Path $script:vApp '.git'), (Join-Path $script:vApp 'scripts') -Force | Out-Null
        Set-Content -LiteralPath (Join-Path $script:vApp 'scripts/release_check.py') -Value 'raise SystemExit(0)' -Encoding ASCII
        $script:vCommit = 'f' * 40
        Set-Content -LiteralPath (Join-Path $script:vApp '.git/HEAD') -Value $script:vCommit
        $script:vLogs = Join-Path $TestDrive 'vlogs'
        New-Item -ItemType Directory -Path $script:vLogs -Force | Out-Null
        $script:exitPython = Join-Path $TestDrive 'exit-python.cmd'
        Set-Content -LiteralPath $script:exitPython -Value '@exit /b %FAKE_VERIFY_EXIT%' -Encoding ASCII
        $script:slowPython = Join-Path $TestDrive 'slow-verify-python.cmd'
        Set-Content -LiteralPath $script:slowPython -Value '@ping -n 30 127.0.0.1 >nul' -Encoding ASCII
        function Get-VerdictThroughHold([scriptblock]$Verify) {
            # the launcher's own hold loop writes Hold.json; the deployer reads it back with Read-ContentJson
            $dir = Join-Path $TestDrive ([guid]::NewGuid().ToString('n'))
            New-Item -ItemType Directory -Path $dir | Out-Null
            $p = @{ HoldPath = Join-Path $dir 'Pipeline.hold'; StopPath = Join-Path $dir 'Pipeline.stop'
                    VerifyPath = Join-Path $dir 'Pipeline.verify'; StatePath = Join-Path $dir 'Hold.json' }
            Set-Content -LiteralPath $p.HoldPath -Value 'v1.0.0-rc2'
            Set-Content -LiteralPath $p.VerifyPath -Value $script:vCommit
            $hold = $p.HoldPath
            $state = $p.StatePath
            $box = @{}
            $alert = { $box.seen = Get-Content -LiteralPath $state -Raw | ConvertFrom-Json; Remove-Item $hold }.GetNewClosure()
            Wait-ContentReleaseHold @p -Verify $Verify -Alert $alert -AlertAfterMinutes 0 -PollSeconds 0.05 | Out-Null
            return $box.seen
        }
    }

    It 'exit <Code> from the launcher''s check is <Expected>' -TestCases @(@{ Code = 1; Expected = 'refuse' }, @{ Code = 3; Expected = 'retry' }) {
        param($Code, $Expected)
        $env:FAKE_VERIFY_EXIT = [string]$Code
        try {
            $verdict = Get-VerdictThroughHold {
                param($c) Invoke-ContentReleaseVerification -Python $script:exitPython -AppRoot $script:vApp -LogDirectory $script:vLogs -Commit $c
            }
        } finally { Remove-Item Env:FAKE_VERIFY_EXIT }
        $verdict.State | Should -Be 'verified'
        $verdict.ExitCode | Should -Be $Code
        Resolve-ContentWindowVerdict -Verdict $verdict | Should -Be $Expected
    }

    It 'the launcher''s own backstop stop is a check that could not finish' {
        $verdict = Get-VerdictThroughHold {
            param($c) Invoke-ContentReleaseVerification -Python $script:slowPython -AppRoot $script:vApp -LogDirectory $script:vLogs -Commit $c -TimeoutMinutes 0
        }
        $verdict.Detail | Should -Be 'the release check exceeded 0 minutes'
        Resolve-ContentWindowVerdict -Verdict $verdict | Should -Be 'retry'
        # the same words at the default 25 minutes
        Resolve-ContentWindowVerdict -Verdict ([pscustomobject]@{ Passed = $false; ExitCode = $null; Detail = $verdict.Detail -replace '\b0\b', '25' }) |
            Should -Be 'retry'
    }
}

Describe 'The deployer run end to end beside a stand-in launcher (R3)' {
    BeforeAll {
        . (Join-Path $PSScriptRoot '../runtime/lib/ContentReleaseHold.ps1')   # the launcher's own record writer
        $script:shell = (Get-Process -Id $PID).Path                             # pwsh 7 or Windows PowerShell 5.1, as this run
        $script:basePython = (Get-Command python -ErrorAction SilentlyContinue).Source
        if ($env:QF_PYTHON) { $script:basePython = $env:QF_PYTHON }
        $script:venv = Join-Path $TestDrive 'venv-template'
        & $script:basePython -m venv --without-pip $script:venv
        $script:operatorKey = New-SigningKey 'operator'
        $script:intruderKey = New-SigningKey 'intruder'
        $script:deployerSource = Join-Path $PSScriptRoot '../Invoke-ContentReleaseDeployer.ps1'
        $script:libSource = Join-Path $PSScriptRoot '../lib/ContentReleaseDeployer.ps1'

        function New-DeployerFixture([string]$SignWith = 'operator') {
            # ContentRuntime\tools\deploy as installed, the running release v1.0.0-rc1 and a signed candidate v1.0.0-rc2.
            $root = Join-Path $TestDrive ([guid]::NewGuid().ToString('n'))
            $deploy = Join-Path $root 'tools/deploy'
            foreach ($dir in 'tools/deploy/lib', 'logs/Deploy', 'logs/Pipeline', 'logs/Backup', 'control', 'staging') {
                New-Item -ItemType Directory -Path (Join-Path $root $dir) -Force | Out-Null
            }
            # The script as installed, less its two host guards (this machine is not CONTENTCLIENTWI and this account is
            # not LAB\rr-deploy$), and with the event log written to a file instead of this machine's Application log.
            $text = Get-Content -LiteralPath $script:deployerSource -Raw
            $hostGuard = "if (`$env:COMPUTERNAME -ne 'CONTENTCLIENTWI') { throw 'The release deployer is restricted to CONTENTCLIENTWI.' }"
            $identityGuard = "if (`$identity -ine 'LAB\rr-deploy$') { throw 'Release deployer identity mismatch.' }"
            ([regex]::Matches($text, [regex]::Escape($hostGuard))).Count | Should -Be 1
            ([regex]::Matches($text, [regex]::Escape($identityGuard))).Count | Should -Be 1
            $stub = 'function Write-EventLog { param($LogName, $Source, $EventId, $EntryType, $Message) Add-Content -LiteralPath $env:FAKE_EVENT_LOG -Value "$EventId $Message" -Encoding UTF8 }'
            $text = $text.Replace($hostGuard, $stub).Replace($identityGuard, '')
            Set-Content -LiteralPath (Join-Path $deploy 'Invoke-ContentReleaseDeployer.ps1') -Value $text -Encoding UTF8
            Copy-Item -LiteralPath $script:libSource -Destination (Join-Path $deploy 'lib/ContentReleaseDeployer.ps1')
            Copy-Item -LiteralPath (New-Signers 'operator' $script:operatorKey) -Destination (Join-Path $deploy 'allowed_signers')
            Set-Content -LiteralPath (Join-Path $deploy 'github_known_hosts') -Value '' -Encoding ASCII

            $app = New-Repository
            Copy-Item -LiteralPath $script:venv -Destination (Join-Path $app '.venv') -Recurse
            New-Item -ItemType Directory -Path (Join-Path $app 'scripts') | Out-Null
            Set-Content -LiteralPath (Join-Path $app 'scripts/release_gate.py') -Encoding ASCII -Value @(
                'import json, os, sys'
                'busy = os.environ.get("FAKE_GATE_BUSY", "")'
                'print(json.dumps({"idle": not busy, "reasons": [busy] if busy else []}))'
                'sys.exit(1 if busy else 0)'
            )
            $previous = Commit -Dir $app -Message 'running release'
            Assert-ContentGit (Invoke-ContentGit -Git $script:git -App $app -Arguments @('tag', 'v1.0.0-rc1')) 'tag' | Out-Null
            Set-Content -LiteralPath (Join-Path $app 'scripts/release_check.py') -Encoding ASCII -Value @(
                'import os, sys'
                'with open(os.environ["FAKE_CHECK_LOG"], "a", encoding="ascii") as log:'
                '    log.write(" ".join(sys.argv[1:]) + "\n")'
                'code = int(os.environ.get("FAKE_CHECK_EXIT", "0"))'
                'if code == 3:'
                '    print(os.environ.get("FAKE_CHECK_SAYS", "FAIL disk: 1.0 GB free, 5 GB needed; refused to start"))'
                'sys.exit(code)'
            )
            $target = Commit -Dir $app -Message 'candidate release'
            $key = if ($SignWith -eq 'operator') { $script:operatorKey } else { $script:intruderKey }
            New-SignedTag -Dir $app -Tag 'v1.0.0-rc2' -Key $key
            Assert-ContentGit (Invoke-ContentGit -Git $script:git -App $app -Arguments @('checkout', '--quiet', '--detach', $previous)) 'running' | Out-Null

            $settings = [ordered]@{ git = $script:git; ssh = 'ssh'; repository = $app; signer = 'operator'; check_minutes = 0 }
            $settings | ConvertTo-Json | Set-Content -LiteralPath (Join-Path $root 'deploy.json') -Encoding UTF8
            [ordered]@{ app_root = $app } | ConvertTo-Json | Set-Content -LiteralPath (Join-Path $root 'launch.json') -Encoding UTF8
            $logs = Join-Path $root 'logs/Deploy'
            [pscustomobject]@{
                Root = $root; App = $app; Script = (Join-Path $deploy 'Invoke-ContentReleaseDeployer.ps1')
                Previous = $previous; Target = $target; Tag = 'v1.0.0-rc2'
                Retry = Join-Path $logs 'retry.json'; Rejected = Join-Path $logs 'rejected.json'; Status = Join-Path $logs 'status.json'
                Precheck = Join-Path $logs 'precheck-v1.0.0-rc2.json'; Receipt = Join-Path $root 'control/release.json'
                Hold = Join-Path $root 'control/Pipeline.hold'; Verify = Join-Path $root 'control/Pipeline.verify'
                HoldState = Join-Path $root 'logs/Pipeline/Hold.json'; Request = Join-Path $root 'logs/Pipeline/deploy.request'
                Backup = Join-Path $root 'logs/Backup/Run.pid.json'
                CheckLog = Join-Path $root 'check-runs.txt'; EventLog = Join-Path $root 'events.txt'
            }
        }

        function Invoke-TestDeployer($Fixture, [hashtable]$Environment = @{}, $Verdict = $null) {
            # One run of the deployer as the task starts it. While it runs, this process plays the launcher: it confirms
            # a hold and, given $Verdict, answers the verification request with it (logs\Pipeline\Hold.json).
            $info = [Diagnostics.ProcessStartInfo]::new($script:shell)
            $info.Arguments = '-NoProfile -NonInteractive -ExecutionPolicy Bypass -File "' + $Fixture.Script + '"'
            $info.UseShellExecute = $false
            $info.CreateNoWindow = $true
            $info.RedirectStandardOutput = $true
            $info.RedirectStandardError = $true
            $values = @{ FAKE_CHECK_LOG = $Fixture.CheckLog; FAKE_EVENT_LOG = $Fixture.EventLog; FAKE_CHECK_EXIT = '0'; FAKE_GATE_BUSY = '' }
            foreach ($name in $Environment.Keys) { $values[$name] = $Environment[$name] }
            foreach ($name in $values.Keys) {
                if ($values[$name] -eq '') { $info.EnvironmentVariables.Remove($name) } else { $info.EnvironmentVariables[$name] = [string]$values[$name] }
            }
            $process = [Diagnostics.Process]::Start($info)
            $stdout = $process.StandardOutput.ReadToEndAsync()
            $stderr = $process.StandardError.ReadToEndAsync()
            $deadline = [datetime]::UtcNow.AddMinutes(4)
            $held = $false; $answered = $false; $holdSeen = $false
            while (-not $process.WaitForExit(100)) {
                if ([datetime]::UtcNow -gt $deadline) {
                    & "$env:SystemRoot/System32/taskkill.exe" /PID $process.Id /T /F | Out-Null
                    throw 'The deployer did not finish within 4 minutes.'
                }
                if (Test-Path -LiteralPath $Fixture.Hold) {
                    $holdSeen = $true
                    if (-not $held) { Write-ContentHoldState -Path $Fixture.HoldState -State held; $held = $true }
                    $request = Get-ContentVerifyRequest -Path $Fixture.Verify
                    if ($request -and $Verdict -and -not $answered) {
                        Write-ContentHoldState -Path $Fixture.HoldState -State verified -Commit $request -Passed ([bool]$Verdict.Passed) `
                            -ExitCode $Verdict.ExitCode -Detail $Verdict.Detail
                        $answered = $true
                    }
                } elseif ($held) {
                    Write-ContentHoldState -Path $Fixture.HoldState -State resumed
                    $held = $false
                }
            }
            $process.WaitForExit()
            [pscustomobject]@{ ExitCode = $process.ExitCode; Output = $stdout.Result + $stderr.Result; HoldSeen = $holdSeen }
        }

        function Get-CheckRuns($Fixture) {
            if (-not (Test-Path -LiteralPath $Fixture.CheckLog)) { return 0 }
            return @(Get-Content -LiteralPath $Fixture.CheckLog | Where-Object { $_ }).Count
        }
        function Get-Head($Fixture) { (Invoke-ContentGit -Git $script:git -App $Fixture.App -Arguments @('rev-parse', 'HEAD')).Stdout.Trim() }
        function Get-RejectedTags($Fixture) {
            $data = Read-ContentJson -Path $Fixture.Rejected
            if (-not $data) { return @() }
            return @($data.PSObject.Properties.Name)
        }
        function Set-RetryRecord($Fixture, [datetime[]]$Failures, [datetime]$NextAt, [switch]$Paused) {
            # what earlier runs left: the tries that could not finish and when the next may start
            $data = [ordered]@{}
            $data[$Fixture.Tag] = [ordered]@{
                commit = $Fixture.Target; failures = @($Failures | ForEach-Object { $_.ToString('o') }); next_at = $NextAt.ToString('o')
                paused_at = $(if ($Paused) { $Failures[-1].ToString('o') } else { $null }); reason = 'its release check could not finish (earlier run)' }
            Write-ContentJson -Path $Fixture.Retry -Value $data
        }
        function Set-PrecheckPassed($Fixture) {
            Write-ContentJson -Path $Fixture.Precheck -Value ([ordered]@{ tag = $Fixture.Tag; commit = $Fixture.Target; passed = $true; at = [datetime]::UtcNow.ToString('o') })
        }
    }

    It 'beside production, a check that could not finish waits 15 minutes across runs, then is tried again only once production is idle' {
        # exit 3 is a disk stop or the check's own time limit alike (scripts/release_check.py EXIT_NOT_FINISHED)
        $f = New-DeployerFixture
        $run = Invoke-TestDeployer $f @{ FAKE_CHECK_EXIT = '3' }
        $run.ExitCode | Should -Be 0
        Get-CheckRuns $f | Should -Be 1
        $retry = Read-ContentReleaseRetry -Path $f.Retry -Tag $f.Tag -Commit $f.Target
        $retry.Attempts | Should -Be 1
        ($retry.NextAtUtc - [datetime]::UtcNow).TotalMinutes | Should -BeGreaterThan 13
        ($retry.NextAtUtc - [datetime]::UtcNow).TotalMinutes | Should -BeLessOrEqual 15
        Get-RejectedTags $f | Should -Not -Contain $f.Tag
        Test-Path -LiteralPath $f.Receipt | Should -BeFalse     # a single try that could not finish is no news for Telegram
        (Read-ContentJson -Path $f.Status).Status | Should -Match 'Not refused: try 1 of 6'

        # the next run, two minutes later: the wait holds, read back from the file
        $run = Invoke-TestDeployer $f @{ FAKE_CHECK_EXIT = '3' }
        $run.ExitCode | Should -Be 0
        Get-CheckRuns $f | Should -Be 1
        (Read-ContentJson -Path $f.Status).Status | Should -Match 'tried again after \d\d:\d\d UTC'

        # 16 minutes on, production busy: still not tried
        $past = [datetime]::UtcNow.AddMinutes(-16)
        Set-RetryRecord $f -Failures @($past) -NextAt $past.AddMinutes(15)
        $run = Invoke-TestDeployer $f @{ FAKE_CHECK_EXIT = '3'; FAKE_GATE_BUSY = 'a run is in flight' }
        $run.ExitCode | Should -Be 0
        Get-CheckRuns $f | Should -Be 1
        (Read-ContentJson -Path $f.Status).Status | Should -Be "$($f.Tag) is checked again once production is idle; waiting for production to be idle: a run is in flight"
        $run.HoldSeen | Should -BeFalse

        # idle: the second try runs, and the next wait is 30 minutes
        $run = Invoke-TestDeployer $f @{ FAKE_CHECK_EXIT = '3' }
        Get-CheckRuns $f | Should -Be 2
        $retry = Read-ContentReleaseRetry -Path $f.Retry -Tag $f.Tag -Commit $f.Target
        $retry.Attempts | Should -Be 2
        ($retry.NextAtUtc - [datetime]::UtcNow).TotalMinutes | Should -BeGreaterThan 28
        Get-RejectedTags $f | Should -Not -Contain $f.Tag
    }

    It 'the sixth try within 24 hours pauses the tag with a receipt and an event for the operator, never a refusal; /deploy tries it again' {
        $f = New-DeployerFixture
        $now = [datetime]::UtcNow
        Set-RetryRecord $f -Failures @(5, 4, 3, 2, 1 | ForEach-Object { $now.AddHours(-$_) }) -NextAt $now.AddMinutes(-1)
        $run = Invoke-TestDeployer $f @{ FAKE_CHECK_EXIT = '3' }
        $run.ExitCode | Should -Be 0
        Get-CheckRuns $f | Should -Be 1
        $receipt = Read-ContentJson -Path $f.Receipt
        $receipt.outcome | Should -Be 'paused'
        $receipt.tag | Should -Be $f.Tag
        $receipt.running | Should -Be 'v1.0.0-rc1'
        $receipt.retry | Should -BeTrue
        $receipt.paused | Should -BeTrue
        $receipt.attempt | Should -Be 6
        (Get-Content -LiteralPath $f.EventLog -Raw) | Should -Match "5011 Release $([regex]::Escape($f.Tag)) paused: .*not refused: /deploy tries it again"
        Get-RejectedTags $f | Should -Not -Contain $f.Tag
        (Read-ContentReleaseRetry -Path $f.Retry -Tag $f.Tag -Commit $f.Target).Paused | Should -BeTrue

        # paused: later runs leave it alone and say so
        $run = Invoke-TestDeployer $f @{ FAKE_CHECK_EXIT = '3' }
        Get-CheckRuns $f | Should -Be 1
        (Read-ContentJson -Path $f.Status).Status | Should -Match "^$([regex]::Escape($f.Tag)) is paused after 6 tries"

        # the operator's /deploy tries it again at once, counting afresh
        [ordered]@{ at = [datetime]::UtcNow.ToString('o'); by = 'telegram' } | ConvertTo-Json | Set-Content -LiteralPath $f.Request -Encoding UTF8
        $run = Invoke-TestDeployer $f @{ FAKE_CHECK_EXIT = '3' }
        Get-CheckRuns $f | Should -Be 2
        $retry = Read-ContentReleaseRetry -Path $f.Retry -Tag $f.Tag -Commit $f.Target
        $retry.Attempts | Should -Be 1
        $retry.Paused | Should -BeFalse
        Get-RejectedTags $f | Should -Not -Contain $f.Tag
    }

    It 'inside the window, <Name> returns to the previous release and leaves the tag to be tried again' -TestCases @(
        @{ Name = 'a disk or time-limit stop (exit 3)'; Verdict = @{ Passed = $false; ExitCode = 3; Detail = 'the release check failed (exit 3); see verify-x.stdout.log' } }
        @{ Name = 'the launcher''s 25-minute stop'; Verdict = @{ Passed = $false; ExitCode = $null; Detail = 'the release check exceeded 25 minutes' } }
    ) {
        param($Name, $Verdict)
        $f = New-DeployerFixture
        $run = Invoke-TestDeployer $f -Verdict $Verdict          # passes beside production, then fails to finish in the window
        $run.HoldSeen | Should -BeTrue
        $run.ExitCode | Should -Be 0
        Get-Head $f | Should -Be $f.Previous
        Test-Path -LiteralPath $f.Hold | Should -BeFalse
        Test-Path -LiteralPath $f.Verify | Should -BeFalse
        (Read-ContentJson -Path (Join-Path $f.Root 'logs/Deploy/state.json')).phase | Should -Be 'done'
        Get-RejectedTags $f | Should -Not -Contain $f.Tag
        $receipt = Read-ContentJson -Path $f.Receipt
        $receipt.outcome | Should -Be 'rolled_back'
        $receipt.running | Should -Be 'v1.0.0-rc1'
        $receipt.retry | Should -BeTrue
        $receipt.paused | Should -BeFalse
        $receipt.attempt | Should -Be 1
        (Read-ContentReleaseRetry -Path $f.Retry -Tag $f.Tag -Commit $f.Target).Attempts | Should -Be 1
        (Get-Content -LiteralPath $f.EventLog -Raw) | Should -Match '5011 Release v1\.0\.0-rc2 was not installed and production is back on v1\.0\.0-rc1: .*Not refused: try 1 of 6'

        # the next run does not hold production again before the wait is over
        $run = Invoke-TestDeployer $f -Verdict $Verdict
        $run.HoldSeen | Should -BeFalse
        Get-Head $f | Should -Be $f.Previous
        (Read-ContentJson -Path $f.Status).Status | Should -Match 'tried again after'
    }

    It 'a failed check (exit 1) inside the window still rolls back and refuses the tag, as before' {
        $f = New-DeployerFixture
        $run = Invoke-TestDeployer $f -Verdict @{ Passed = $false; ExitCode = 1; Detail = 'the release check failed (exit 1); see verify-x.stdout.log' }
        $run.HoldSeen | Should -BeTrue
        $run.ExitCode | Should -Be 1
        Get-Head $f | Should -Be $f.Previous
        Test-Path -LiteralPath $f.Hold | Should -BeFalse
        Get-RejectedTags $f | Should -Contain $f.Tag
        $receipt = Read-ContentJson -Path $f.Receipt
        $receipt.outcome | Should -Be 'rolled_back'
        $receipt.reason | Should -Match 'failed \(exit 1\)'
        @($receipt.PSObject.Properties.Name) | Should -Not -Contain 'retry'
        # refused for good: the next run does not look at it again
        $run = Invoke-TestDeployer $f -Verdict @{ Passed = $true; ExitCode = 0; Detail = 'the release check passed' }
        $run.HoldSeen | Should -BeFalse
        (Read-ContentJson -Path $f.Status).Status | Should -Be 'Up to date on v1.0.0-rc1.'
    }

    It 'a failed check (exit 1) beside production refuses the tag at once, as before, and drops its tries' {
        $f = New-DeployerFixture
        $past = [datetime]::UtcNow.AddHours(-1)
        Set-RetryRecord $f -Failures @($past) -NextAt $past.AddMinutes(15)
        $run = Invoke-TestDeployer $f @{ FAKE_CHECK_EXIT = '1' }
        $run.ExitCode | Should -Be 1
        $run.HoldSeen | Should -BeFalse
        Get-RejectedTags $f | Should -Contain $f.Tag
        (Read-ContentJson -Path $f.Receipt).outcome | Should -Be 'rejected'
        Read-ContentReleaseRetry -Path $f.Retry -Tag $f.Tag -Commit $f.Target | Should -BeNullOrEmpty
    }

    It 'the signature comes first: a tag signed by another key is refused at once, whatever retry record it has' {
        $f = New-DeployerFixture -SignWith 'intruder'
        Set-RetryRecord $f -Failures @([datetime]::UtcNow.AddMinutes(-1)) -NextAt ([datetime]::UtcNow.AddMinutes(14))
        $run = Invoke-TestDeployer $f
        $run.ExitCode | Should -Be 1
        Get-CheckRuns $f | Should -Be 0
        Get-RejectedTags $f | Should -Contain $f.Tag
        $receipt = Read-ContentJson -Path $f.Receipt
        $receipt.outcome | Should -Be 'rejected'
        $receipt.reason | Should -Be "$($f.Tag) has no valid signature from operator"
    }

    It 'the idle gate still decides the window for a tag tried again: <Name>' -TestCases @(
        @{ Name = 'a run in flight'; Gate = 'a run is in flight'; Backup = $false; Status = 'is ready; waiting for production to be idle: a run is in flight' }
        @{ Name = 'a backup running'; Gate = ''; Backup = $true; Status = 'is ready; waiting for the backup to finish.' }
    ) {
        param($Name, $Gate, $Backup, $Status)
        $f = New-DeployerFixture
        Set-PrecheckPassed $f
        $past = [datetime]::UtcNow.AddMinutes(-20)
        Set-RetryRecord $f -Failures @($past) -NextAt $past.AddMinutes(15)     # its wait is over
        if ($Backup) { [ordered]@{ Completed = $false; WorkerPid = $PID } | ConvertTo-Json | Set-Content -LiteralPath $f.Backup -Encoding UTF8 }
        $run = Invoke-TestDeployer $f @{ FAKE_GATE_BUSY = $Gate } -Verdict @{ Passed = $false; ExitCode = 3; Detail = 'x' }
        $run.ExitCode | Should -Be 0
        $run.HoldSeen | Should -BeFalse
        Get-Head $f | Should -Be $f.Previous
        (Read-ContentJson -Path $f.Status).Status | Should -Be "$($f.Tag) $Status"
    }
}

Describe 'Signer, idle gate and rollback unchanged by the retry (R3)' {
    BeforeAll {
        $script:deployerText = (Get-Content -LiteralPath (Join-Path $PSScriptRoot '../Invoke-ContentReleaseDeployer.ps1') -Raw) -replace "`r`n", "`n"
    }

    It 'checks the signature against the installed signer list before anything else about the tag' {
        $signature = $script:deployerText.IndexOf('$signature = Test-ContentReleaseSignature -Git $git -App $app -Tag $tag -SignersFile (Join-Path $PSScriptRoot ''allowed_signers'')')
        $signature | Should -BeGreaterThan 0
        $script:deployerText | Should -Match ([regex]::Escape("-Signer ([string]`$settings.signer)"))
        $script:deployerText.IndexOf('Read-ContentReleaseRetry') | Should -BeGreaterThan $signature
        $script:deployerText.IndexOf('Invoke-ContentReleaseCheck') | Should -BeGreaterThan $signature
        $script:deployerText | Should -Match ([regex]::Escape("if (-not `$signature.Valid) {`n        Add-Rejected -Tag `$tag -Reason `$signature.Detail"))
    }

    It 'asks the running release''s gate, with the same arguments and limit, and the backup, before every hold' {
        $script:deployerText | Should -Match ([regex]::Escape("`$gateScript = Join-Path `$app 'scripts\release_gate.py'"))
        $script:deployerText | Should -Match ([regex]::Escape("Invoke-ContentNative -FilePath `$python -ArgumentList @('-I', `$gateScript, '--db', (Join-Path `$app 'data\pipeline.db'))"))
        $script:deployerText | Should -Match ([regex]::Escape("-WorkingDirectory `$app -TimeoutSeconds 60"))
        $script:deployerText | Should -Match ([regex]::Escape("if (`$backup -and -not `$backup.Completed -and (Get-Process -Id `$backup.WorkerPid -ErrorAction SilentlyContinue))"))
        # one gate check guards the window, after the check beside production and before the hold
        $window = $script:deployerText.IndexOf('$state = [ordered]@{ phase = ''holding''')
        $gate = $script:deployerText.LastIndexOf('$busy = Get-ProductionBusy', $window)
        $gate | Should -BeGreaterThan $script:deployerText.IndexOf('if ($suite.ExitCode -ne 0) {')
        $script:deployerText.Substring($gate, $window - $gate) | Should -Match 'if \(\$busy\) \{ Set-Status "\$tag is ready; waiting for \$busy" \$tag; exit 0 \}'
    }

    It 'every way out of the window after the update goes through Restore-Previous, whose restore is unchanged' {
        $script:deployerText | Should -Match ([regex]::Escape("if (`$head -ne `$State.previous) { [void](Update-ContentTree -Git `$git -App `$app -Target `$State.previous -Python `$python) }"))
        $script:deployerText | Should -Match ([regex]::Escape("Write-Event 5001 ""Release `$(`$State.tag) failed and the previous release could not be restored; the pipeline stays held. `$_"""))
        $script:deployerText | Should -Match ([regex]::Escape("catch { Restore-Previous `$state ""updating the tree failed: `$_""; exit 1 }"))
        $script:deployerText | Should -Match ([regex]::Escape("Restore-Previous `$state 'the daemon did not start on the new release'"))
        $script:deployerText | Should -Match ([regex]::Escape("Restore-Previous `$state 'the daemon stopped within 3 minutes of starting on the new release'"))
        # only the window's "could not finish" verdict takes -Retry
        @([regex]::Matches($script:deployerText, 'Restore-Previous [^\n]*-Retry')).Count | Should -Be 1
        $script:deployerText | Should -Match ([regex]::Escape("if (`$outcome -ne 'passed') { Restore-Previous `$state ""on this machine under the pipeline account, `$(`$verdict.Detail)""; exit 1 }"))
    }
}
