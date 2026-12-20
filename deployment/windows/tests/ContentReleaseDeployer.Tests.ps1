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

    It 'gives the check the deployer''s git: named in RELIC_GIT, its folder last on PATH (rc84 was refused: no git on PATH)' {
        $git = Join-Path $TestDrive 'profile\MinGit\cmd\git.exe'
        New-Item -ItemType Directory -Path (Split-Path -Parent $git) -Force | Out-Null
        Set-Content -LiteralPath $git -Value '' -Encoding ASCII
        $bin = Join-Path $TestDrive 'ContentRuntime\bin'
        $e = Get-ContentReleaseCheckEnvironment -Bin $bin -Git $git -Path 'C:\one;C:\two;'
        $e.RELIC_GIT | Should -Be $git
        $e.PATH | Should -Be "$bin;C:\one;C:\two;$(Split-Path -Parent $git)"    # bin stays first; git stands in front of nothing
        @($e.Keys | Sort-Object) | Should -Be @('PATH', 'RELIC_GIT')
    }

    It 'adds nothing for a git that is not a full path to a file (a bare name is on PATH already)' -TestCases @(
        @{ Git = '' }, @{ Git = 'git' }, @{ Git = 'git.exe' }, @{ Git = 'C:\not-installed\cmd\git.exe' }
    ) {
        param($Git)
        $e = Get-ContentReleaseCheckEnvironment -Bin 'C:\ContentRuntime\bin' -Git $Git -Path 'C:\one'
        @($e.Keys) | Should -Be @('PATH')
        $e.PATH | Should -Be 'C:\ContentRuntime\bin;C:\one'       # exactly what the deployer gave the check before
    }

    It 'the check it starts sees that git by name and in RELIC_GIT' {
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
        $r = Invoke-ContentReleaseCheck -Python $seen -Tree $script:tree -Arguments @('--beside-production') `
            -Environment (Get-ContentReleaseCheckEnvironment -Bin (Join-Path $TestDrive 'ContentRuntime\bin') -Git $git) `
            -RemoveEnvironment @('RELIC_ENVIRONMENT')
        $r.ExitCode | Should -Be 0
        (Get-Content -LiteralPath (Join-Path $TestDrive 'seen-git.txt') -Raw).Trim() | Should -Be "[$git]"
        $path = (Get-Content -LiteralPath (Join-Path $TestDrive 'seen-path.txt') -Raw).Trim().Trim('[', ']') -split ';'
        $path[0] | Should -Be (Join-Path $TestDrive 'ContentRuntime\bin')
        $path[-1] | Should -Be $folder
        $deployer = Read-Text 'Invoke-ContentReleaseDeployer.ps1'
        $deployer | Should -Match "-Environment \(Get-ContentReleaseCheckEnvironment -Bin \(Join-Path \`$root 'bin'\) -Git \`$git\)"
        $deployer.IndexOf('$git = [string]$settings.git') | Should -BeGreaterThan 0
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
        function Add-Try([string]$Path, [datetime]$At, [string]$Where = 'beside', [string]$Reason = 'limit') {
            Add-ContentReleaseRetry -Path $Path -Tag $script:retryTag -Commit $script:retryCommit -Reason $Reason -Where $Where -NowUtc $At
        }
        function Read-Try([string]$Path, [datetime]$At) {
            Read-ContentReleaseRetry -Path $Path -Tag $script:retryTag -Commit $script:retryCommit -NowUtc $At
        }
    }

    It 'waits 15, 30, then 60 minutes after each try, read back from the file as a later run does' {
        $path = New-RetryFile
        $now = [datetime]::new(2026, 12, 18, 12, 0, 0, [DateTimeKind]::Utc)
        $expected = @(15, 30, 60, 60, 60)
        for ($i = 0; $i -lt $expected.Count; $i++) {
            $r = Add-Try $path $now -Reason "try $($i + 1)"
            $r.KindTries | Should -Be ($i + 1)
            $r.KindMax | Should -Be 6
            $r.Paused | Should -BeFalse
            $r.NextAtUtc | Should -Be $now.AddMinutes($expected[$i])
            $read = Read-Try $path $now.AddMinutes(1)       # a later run knows only the file
            $read.Attempts | Should -Be ($i + 1)
            $read.BesideTries | Should -Be ($i + 1)
            $read.NextAtUtc | Should -Be $now.AddMinutes($expected[$i])
            $read.Paused | Should -BeFalse
            $read.Reason | Should -Be "try $($i + 1)"
            $now = $read.NextAtUtc.AddMinutes(1)
        }
    }

    It 'pauses at the sixth try in a row beside production, and it stays paused until cleared; nothing is refused' {
        $path = New-RetryFile
        $now = [datetime]::new(2026, 12, 18, 0, 0, 0, [DateTimeKind]::Utc)
        for ($i = 1; $i -le 6; $i++) { $r = Add-Try $path $now.AddHours($i) }
        $r.KindTries | Should -Be 6
        $r.Paused | Should -BeTrue
        $read = Read-Try $path $now.AddHours(7)
        $read.Paused | Should -BeTrue
        $read.PausedAtUtc | Should -Be $now.AddHours(6)
        # time does not undo a pause: the operator's /deploy (or a newer release) moves it on
        (Add-Try $path $now.AddDays(3)).Paused | Should -BeTrue
        Clear-ContentReleaseRetry -Path $path -Tag $script:retryTag
        Read-Try $path $now.AddDays(3) | Should -BeNullOrEmpty
    }

    It 'pauses at the second try in a row in the window, where production is held and load cannot be why' {
        $path = New-RetryFile
        $now = [datetime]::new(2026, 12, 18, 0, 0, 0, [DateTimeKind]::Utc)
        $first = Add-Try $path $now -Where 'window'
        $first.Paused | Should -BeFalse
        $first.KindTries | Should -Be 1
        $first.KindMax | Should -Be 2
        $second = Add-Try $path $now.AddHours(5) -Where 'window'
        $second.Paused | Should -BeTrue
        $second.KindTries | Should -Be 2
    }

    It 'never decays: 24 tries 5 hours apart pause at the cap (<Where>)' -TestCases @(@{ Where = 'beside'; Cap = 6 }, @{ Where = 'window'; Cap = 2 }) {
        param($Where, $Cap)
        $path = New-RetryFile
        $now = [datetime]::new(2026, 12, 18, 0, 0, 0, [DateTimeKind]::Utc)
        $pausedAt = $null
        for ($i = 1; $i -le 24; $i++) {
            $r = Add-Try $path $now.AddHours(5 * $i) -Where $Where
            if ($r.Paused -and -not $pausedAt) { $pausedAt = $i }
        }
        $pausedAt | Should -Be $Cap
        (Read-Try $path $now.AddHours(5 * 24)).Paused | Should -BeTrue
    }

    It 'counts tries in the window and beside production together for the wait, each against its own budget' {
        $path = New-RetryFile
        $now = [datetime]::new(2026, 12, 18, 0, 0, 0, [DateTimeKind]::Utc)
        Add-Try $path $now -Where 'beside' | Out-Null
        Add-Try $path $now.AddHours(1) -Where 'beside' | Out-Null
        $r = Add-Try $path $now.AddHours(2) -Where 'window'
        $r.Paused | Should -BeFalse
        $r.KindTries | Should -Be 1
        $r.Attempts | Should -Be 3
        $r.NextAtUtc | Should -Be $now.AddHours(2).AddMinutes(60)
    }

    It 'ignores tries dated in the future and brings a far next try back to 60 minutes (a clock that stepped back)' {
        $path = New-RetryFile
        $now = [datetime]::new(2026, 12, 18, 12, 0, 0, [DateTimeKind]::Utc)
        $data = [ordered]@{}
        $data[$script:retryTag] = [ordered]@{ commit = $script:retryCommit
            tries = @([ordered]@{ at = $now.AddHours(-1).ToString('o'); where = 'beside' }, [ordered]@{ at = $now.AddDays(2).ToString('o'); where = 'window' })
            next_at = $now.AddDays(2).ToString('o'); paused_at = $null; reason = 'x' }
        Write-ContentJson -Path $path -Value $data
        $read = Read-Try $path $now
        $read.Attempts | Should -Be 1
        $read.WindowTries | Should -Be 0
        $read.FutureTries | Should -Be 1
        $read.NextAtUtc | Should -Be $now.AddMinutes(60)
        # the start-of-run check drops them for good and says so once
        $said = @(Repair-ContentReleaseRetryFile -Path $path -NowUtc $now)
        $said.Count | Should -Be 2
        ($said -join ' ') | Should -Match 'dated after now'
        ($said -join ' ') | Should -Match 'more than 60 minutes ahead'
        @(Repair-ContentReleaseRetryFile -Path $path -NowUtc $now).Count | Should -Be 0
        (Read-Try $path $now).FutureTries | Should -Be 0
    }

    It 'reads an entry it cannot parse as no record, and the start-of-run check removes it, saying so once' {
        $path = New-RetryFile
        $now = [datetime]::new(2026, 12, 18, 12, 0, 0, [DateTimeKind]::Utc)
        $data = [ordered]@{}
        $data[$script:retryTag] = [ordered]@{ commit = $script:retryCommit; tries = @([ordered]@{ at = 'not a date'; where = 'beside' })
            next_at = 'not a date either'; paused_at = $null; reason = 'x' }
        $data['v1.0.0-rc3'] = [ordered]@{ commit = 'd' * 40; tries = @([ordered]@{ at = $now.AddHours(-1).ToString('o'); where = 'window' })
            next_at = $now.ToString('o'); paused_at = $null; reason = 'kept' }
        Write-ContentJson -Path $path -Value $data
        { Read-Try $path $now } | Should -Not -Throw
        Read-Try $path $now | Should -BeNullOrEmpty
        # a new try starts afresh instead of throwing
        (Add-Try $path $now).KindTries | Should -Be 1
        Write-ContentJson -Path $path -Value $data
        $said = @(Repair-ContentReleaseRetryFile -Path $path -NowUtc $now)
        $said.Count | Should -Be 1
        $said[0] | Should -Match "the entry for $([regex]::Escape($script:retryTag)) could not be read"
        @(Repair-ContentReleaseRetryFile -Path $path -NowUtc $now).Count | Should -Be 0
        (Read-ContentReleaseRetry -Path $path -Tag 'v1.0.0-rc3' -Commit ('d' * 40) -NowUtc $now).Reason | Should -Be 'kept'
    }

    It 'sets aside a retry.json that is not JSON, once' {
        $path = New-RetryFile
        Set-Content -LiteralPath $path -Value '{ not json' -Encoding ASCII
        Read-Try $path ([datetime]::UtcNow) | Should -BeNullOrEmpty
        $said = @(Repair-ContentReleaseRetryFile -Path $path)
        $said.Count | Should -Be 1
        $said[0] | Should -Match 'set aside as retry.json.bad'
        Test-Path -LiteralPath $path | Should -BeFalse
        Test-Path -LiteralPath "$path.bad" | Should -BeTrue
        @(Repair-ContentReleaseRetryFile -Path $path).Count | Should -Be 0
    }

    It 'keeps each tag apart, ignores a record made for another commit, and drops tags no newer than the running release' {
        $path = New-RetryFile
        $now = [datetime]::UtcNow
        foreach ($t in 'v1.0.0-rc1', 'v1.0.0-rc2', 'v1.0.0-rc3') {
            Add-ContentReleaseRetry -Path $path -Tag $t -Commit $script:retryCommit -Reason $t -Where 'beside' -NowUtc $now | Out-Null
        }
        Read-ContentReleaseRetry -Path $path -Tag 'v1.0.0-rc3' -Commit ('e' * 40) | Should -BeNullOrEmpty
        $removed = @(Remove-ContentReleaseRetryOlder -Path $path -Current 'v1.0.0-rc2')
        $removed | Should -Be @('v1.0.0-rc1', 'v1.0.0-rc2')
        (Read-ContentReleaseRetry -Path $path -Tag 'v1.0.0-rc3' -Commit $script:retryCommit).Reason | Should -Be 'v1.0.0-rc3'
        @(Remove-ContentReleaseRetryOlder -Path $path -Current 'v1.0.0-rc2').Count | Should -Be 0
        Clear-ContentReleaseRetry -Path $path -Tag 'v1.0.0-rc3'
        Read-ContentReleaseRetry -Path $path -Tag 'v1.0.0-rc3' -Commit $script:retryCommit | Should -BeNullOrEmpty
    }

    It 'reads the window''s verdict: <Name>' -TestCases @(
        @{ Name = 'passed'; Verdict = @{ Passed = $true; ExitCode = 0; Detail = 'the release check passed'; Stopped = '' }; Expected = 'passed' }
        @{ Name = 'a step failed (exit 1)'; Verdict = @{ Passed = $false; ExitCode = 1; Detail = 'the release check failed (exit 1); see verify-x.stdout.log'; Stopped = '' }; Expected = 'refuse' }
        @{ Name = 'a usage error (exit 2)'; Verdict = @{ Passed = $false; ExitCode = 2; Detail = 'the release check failed (exit 2); see verify-x.stdout.log'; Stopped = '' }; Expected = 'refuse' }
        @{ Name = 'Stopped: time (its own limit, exit 3)'; Verdict = @{ Passed = $false; ExitCode = 3; Detail = 'x'; Stopped = 'time' }; Expected = 'retry' }
        @{ Name = 'Stopped: disk (exit 3)'; Verdict = @{ Passed = $false; ExitCode = 3; Detail = 'x'; Stopped = 'disk' }; Expected = 'retry' }
        @{ Name = 'Stopped: time (the launcher''s 25-minute stop)'; Verdict = @{ Passed = $false; ExitCode = $null; Detail = 'reworded'; Stopped = 'time' }; Expected = 'retry' }
        @{ Name = 'the field wins over the wording'; Verdict = @{ Passed = $false; ExitCode = $null; Detail = 'the release check exceeded 25 minutes'; Stopped = '' }; Expected = 'refuse' }
        @{ Name = 'no release check in the tree'; Verdict = @{ Passed = $false; ExitCode = $null; Detail = 'the release has no release check (scripts\release_check.py)'; Stopped = '' }; Expected = 'refuse' }
        @{ Name = 'the tree at another commit'; Verdict = @{ Passed = $false; ExitCode = $null; Detail = "the tree is at $('b' * 40), not $('a' * 40)"; Stopped = '' }; Expected = 'refuse' }
        @{ Name = 'a check that could not start'; Verdict = @{ Passed = $false; ExitCode = $null; Detail = 'verification could not run: python missing'; Stopped = '' }; Expected = 'refuse' }
        @{ Name = 'an older launcher: exit 3'; Verdict = @{ Passed = $false; ExitCode = 3; Detail = 'the release check failed (exit 3); see verify-x.stdout.log' }; Expected = 'retry' }
        @{ Name = 'an older launcher: its 25-minute stop'; Verdict = @{ Passed = $false; ExitCode = $null; Detail = 'the release check exceeded 25 minutes' }; Expected = 'retry' }
        @{ Name = 'an older launcher: exit 1'; Verdict = @{ Passed = $false; ExitCode = 1; Detail = 'the release check failed (exit 1); see verify-x.stdout.log' }; Expected = 'refuse' }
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
        # prints what scripts/release_check.py prints last, then exits as it does
        $script:exitPython = Join-Path $TestDrive 'exit-python.cmd'
        Set-Content -LiteralPath $script:exitPython -Value @('@echo %FAKE_VERIFY_SAYS%', '@exit /b %FAKE_VERIFY_EXIT%') -Encoding ASCII
        $script:slowPython = Join-Path $TestDrive 'slow-verify-python.cmd'
        Set-Content -LiteralPath $script:slowPython -Value '@ping -n 30 127.0.0.1 >nul' -Encoding ASCII
        function Get-VerdictThroughHold([scriptblock]$Verify) {
            # the launcher's own hold loop writes Hold.json; the deployer reads it back as JSON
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

    It 'the launcher says <Stopped> for exit <Code> ("<Says>"), and the deployer reads <Expected>' -TestCases @(
        @{ Code = 1; Says = 'Release check FAILED in 9 s: the native step failed (exit 1, 9 s)'; Stopped = ''; Expected = 'refuse' }
        @{ Code = 3; Says = 'Release check DID NOT FINISH in 0 s: refused to start: too little free disk'; Stopped = 'disk'; Expected = 'retry' }
        @{ Code = 3; Says = 'Release check DID NOT FINISH in 1200 s: the tests step was stopped at the 20-minute limit'; Stopped = 'time'; Expected = 'retry' }
    ) {
        param($Code, $Says, $Stopped, $Expected)
        $env:FAKE_VERIFY_EXIT = [string]$Code
        $env:FAKE_VERIFY_SAYS = $Says
        try {
            $verdict = Get-VerdictThroughHold {
                param($c) Invoke-ContentReleaseVerification -Python $script:exitPython -AppRoot $script:vApp -LogDirectory $script:vLogs -Commit $c
            }
        } finally { Remove-Item Env:FAKE_VERIFY_EXIT, Env:FAKE_VERIFY_SAYS }
        $verdict.State | Should -Be 'verified'
        $verdict.ExitCode | Should -Be $Code
        $verdict.Stopped | Should -Be $Stopped
        Resolve-ContentWindowVerdict -Verdict $verdict | Should -Be $Expected
    }

    It 'the launcher''s own backstop stop says time, and is a check that could not finish' {
        $verdict = Get-VerdictThroughHold {
            param($c) Invoke-ContentReleaseVerification -Python $script:slowPython -AppRoot $script:vApp -LogDirectory $script:vLogs -Commit $c -TimeoutMinutes 0
        }
        $verdict.Detail | Should -Be 'the release check exceeded 0 minutes'
        $verdict.Stopped | Should -Be 'time'
        Resolve-ContentWindowVerdict -Verdict $verdict | Should -Be 'retry'
    }

    It 'a verification that could not run says nothing stopped, and is refused as before' {
        $verdict = Get-VerdictThroughHold { param($c) throw 'python missing' }
        $verdict.Stopped | Should -Be ''
        Resolve-ContentWindowVerdict -Verdict $verdict | Should -Be 'refuse'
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
                Log = Join-Path $logs 'deployer.log'; State = Join-Path $logs 'state.json'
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
            try {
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
                            if ($Verdict.Older) {
                                # a launcher from before the Stopped field: its record as it wrote it
                                [ordered]@{ State = 'verified'; Commit = $request; Passed = [bool]$Verdict.Passed; ExitCode = $Verdict.ExitCode
                                            Detail = $Verdict.Detail; LauncherPid = $PID; AtUtc = [datetime]::UtcNow.ToString('o') } |
                                    ConvertTo-Json | Set-Content -LiteralPath $Fixture.HoldState -Encoding UTF8
                            } else {
                                Write-ContentHoldState -Path $Fixture.HoldState -State verified -Commit $request -Passed ([bool]$Verdict.Passed) `
                                    -ExitCode $Verdict.ExitCode -Detail $Verdict.Detail -Stopped ([string]$Verdict.Stopped)
                            }
                            $answered = $true
                        }
                    } elseif ($held) {
                        Write-ContentHoldState -Path $Fixture.HoldState -State resumed
                        $held = $false
                    }
                }
            } finally {
                # whatever went wrong here, no deployer is left holding the mutex for the next test
                if (-not $process.HasExited) { & "$env:SystemRoot/System32/taskkill.exe" /PID $process.Id /T /F | Out-Null }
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
        function Set-RetryRecord($Fixture, [datetime[]]$Failures, [datetime]$NextAt, [switch]$Paused, [string]$Where = 'beside') {
            # what earlier runs left: the tries in a row that could not finish and when the next may start
            $data = [ordered]@{}
            $data[$Fixture.Tag] = [ordered]@{
                commit = $Fixture.Target; tries = @($Failures | ForEach-Object { [ordered]@{ at = $_.ToString('o'); where = $Where } })
                next_at = $NextAt.ToString('o')
                paused_at = $(if ($Paused) { $Failures[-1].ToString('o') } else { $null }); reason = 'its release check could not finish (earlier run)' }
            Write-ContentJson -Path $Fixture.Retry -Value $data
        }
        function Get-LogCount($Fixture, [string]$Pattern) {
            if (-not (Test-Path -LiteralPath $Fixture.Log)) { return 0 }
            return @(Get-Content -LiteralPath $Fixture.Log | Where-Object { $_ -match $Pattern }).Count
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
        (Read-ContentJson -Path $f.Status).Status | Should -Match 'Not refused: try 1 of 6 beside production could not finish'
        (ConvertTo-ContentUtc (Read-ContentJson -Path $f.Status).NextAtUtc) | Should -Be $retry.NextAtUtc

        # the next run, two minutes later: the wait holds, read back from the file
        $run = Invoke-TestDeployer $f @{ FAKE_CHECK_EXIT = '3' }
        $run.ExitCode | Should -Be 0
        Get-CheckRuns $f | Should -Be 1
        (Read-ContentJson -Path $f.Status).Status | Should -Match 'tried again after \d\d:\d\d UTC'
        (Read-ContentJson -Path $f.Status).NextAtUtc | Should -Not -BeNullOrEmpty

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

    It 'the sixth try in a row beside production pauses the tag with a receipt and an event for the operator, never a refusal; /deploy tries it again' {
        $f = New-DeployerFixture
        $now = [datetime]::UtcNow
        Set-RetryRecord $f -Failures @(50, 40, 30, 20, 10 | ForEach-Object { $now.AddHours(-$_) }) -NextAt $now.AddMinutes(-1)   # days apart: no decay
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
        @{ Name = 'a disk stop'; Verdict = @{ Passed = $false; ExitCode = 3; Stopped = 'disk'; Detail = 'the release check could not finish: too little free disk (exit 3); see verify-x.stdout.log' } }
        @{ Name = 'a time-limit stop'; Verdict = @{ Passed = $false; ExitCode = 3; Stopped = 'time'; Detail = 'the release check could not finish: it reached its time limit (exit 3); see verify-x.stdout.log' } }
        @{ Name = 'the launcher''s 25-minute stop'; Verdict = @{ Passed = $false; ExitCode = $null; Stopped = 'time'; Detail = 'the release check exceeded 25 minutes' } }
        @{ Name = 'exit 3 from a launcher before the Stopped field'; Verdict = @{ Older = $true; Passed = $false; ExitCode = 3; Detail = 'the release check failed (exit 3); see verify-x.stdout.log' } }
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
        $receipt.attempts_max | Should -Be 2
        $receipt.where | Should -Be 'window'
        (Read-ContentReleaseRetry -Path $f.Retry -Tag $f.Tag -Commit $f.Target).WindowTries | Should -Be 1
        (Get-Content -LiteralPath $f.EventLog -Raw) | Should -Match '5011 Release v1\.0\.0-rc2 was not installed and production is back on v1\.0\.0-rc1: .*Not refused: try 1 of 2 in the window'

        # the next run does not hold production again before the wait is over
        $run = Invoke-TestDeployer $f -Verdict $Verdict
        $run.HoldSeen | Should -BeFalse
        Get-Head $f | Should -Be $f.Previous
        (Read-ContentJson -Path $f.Status).Status | Should -Match 'tried again after'
    }

    It 'the second try in a row in the window that could not finish pauses the tag, rolled back and never refused' {
        $f = New-DeployerFixture
        Set-PrecheckPassed $f
        $past = [datetime]::UtcNow.AddHours(-6)
        Set-RetryRecord $f -Failures @($past) -NextAt $past.AddMinutes(15) -Where 'window'
        $run = Invoke-TestDeployer $f -Verdict @{ Passed = $false; ExitCode = 3; Stopped = 'time'; Detail = 'x' }
        $run.HoldSeen | Should -BeTrue
        $run.ExitCode | Should -Be 0
        Get-Head $f | Should -Be $f.Previous
        Test-Path -LiteralPath $f.Hold | Should -BeFalse
        Get-RejectedTags $f | Should -Not -Contain $f.Tag
        $receipt = Read-ContentJson -Path $f.Receipt
        $receipt.outcome | Should -Be 'rolled_back'
        $receipt.paused | Should -BeTrue
        $receipt.attempt | Should -Be 2
        (Get-Content -LiteralPath $f.EventLog -Raw) | Should -Match 'Paused after 2 tries in a row in the window that could not finish; not refused'
        # paused: no further hold, whatever the time
        Set-RetryRecord $f -Failures @($past, $past.AddMinutes(30)) -NextAt $past -Where 'window' -Paused
        $run = Invoke-TestDeployer $f -Verdict @{ Passed = $false; ExitCode = 3; Stopped = 'time'; Detail = 'x' }
        $run.HoldSeen | Should -BeFalse
        (Read-ContentJson -Path $f.Status).Status | Should -Match 'is paused after 2 tries in a row'
    }

    It 'a deployment interrupted while <Phase> (a restart, a power loss) is rolled back and tried again, not refused' -TestCases @(
        @{ Phase = 'holding'; CheckedOut = $false }, @{ Phase = 'updating'; CheckedOut = $true }, @{ Phase = 'verifying'; CheckedOut = $true }
    ) {
        param($Phase, $CheckedOut)
        $f = New-DeployerFixture
        if ($CheckedOut) {
            Assert-ContentGit (Invoke-ContentGit -Git $script:git -App $f.App -Arguments @('checkout', '--quiet', '--detach', $f.Target)) 'release' | Out-Null
        }
        Write-ContentJson -Path $f.State -Value ([ordered]@{ phase = $Phase; tag = $f.Tag; target = $f.Target; previous = $f.Previous
            previous_tag = 'v1.0.0-rc1'; at = [datetime]::UtcNow.AddMinutes(-10).ToString('o') })
        $run = Invoke-TestDeployer $f
        $run.ExitCode | Should -Be 0
        $run.HoldSeen | Should -BeTrue                   # held again for the restore, then released
        Test-Path -LiteralPath $f.Hold | Should -BeFalse
        Get-Head $f | Should -Be $f.Previous
        Get-RejectedTags $f | Should -Not -Contain $f.Tag
        (Read-ContentJson -Path $f.State).phase | Should -Be 'done'
        $receipt = Read-ContentJson -Path $f.Receipt
        $receipt.outcome | Should -Be 'rolled_back'
        $receipt.retry | Should -BeTrue
        $receipt.reason | Should -Match "interrupted while $Phase"
        $receipt.interrupted | Should -Be $Phase
        (Read-ContentReleaseRetry -Path $f.Retry -Tag $f.Tag -Commit $f.Target).WindowTries | Should -Be 1
    }

    It 'a deployment interrupted while resuming is rolled back and refused, as before: the release may be why' {
        $f = New-DeployerFixture
        Assert-ContentGit (Invoke-ContentGit -Git $script:git -App $f.App -Arguments @('checkout', '--quiet', '--detach', $f.Target)) 'release' | Out-Null
        Write-ContentJson -Path $f.State -Value ([ordered]@{ phase = 'resuming'; tag = $f.Tag; target = $f.Target; previous = $f.Previous
            previous_tag = 'v1.0.0-rc1'; at = [datetime]::UtcNow.AddMinutes(-10).ToString('o') })
        $run = Invoke-TestDeployer $f
        $run.ExitCode | Should -Be 1
        Get-Head $f | Should -Be $f.Previous
        Get-RejectedTags $f | Should -Contain $f.Tag
        @((Read-ContentJson -Path $f.Receipt).PSObject.Properties.Name) | Should -Not -Contain 'retry'
    }

    It 'a retry.json that cannot be written changes no verdict, and a window try it cannot record pauses the tag instead of holding again' {
        $f = New-DeployerFixture
        New-Item -ItemType Directory -Path "$($f.Retry).tmp" | Out-Null     # every write of retry.json now fails
        # beside production: a check that could not finish stays a retry (nothing is held, the first wait is enough)
        $run = Invoke-TestDeployer $f @{ FAKE_CHECK_EXIT = '3' }
        $run.ExitCode | Should -Be 0
        $run.HoldSeen | Should -BeFalse
        Get-RejectedTags $f | Should -Not -Contain $f.Tag
        (Read-ContentJson -Path $f.Status).Status | Should -Match 'Not refused: try 1 of 6'

        # in the window: rolled back, released, not refused, and paused fail-safe since the try cannot be counted
        $verdict = @{ Passed = $false; ExitCode = 3; Stopped = 'disk'; Detail = 'x' }
        $run = Invoke-TestDeployer $f -Verdict $verdict
        $run.ExitCode | Should -Be 0
        $run.HoldSeen | Should -BeTrue
        Test-Path -LiteralPath $f.Hold | Should -BeFalse
        Get-Head $f | Should -Be $f.Previous
        Get-RejectedTags $f | Should -Not -Contain $f.Tag
        $state = Read-ContentJson -Path $f.State
        $state.phase | Should -Be 'done'
        $state.retry_unrecorded.tag | Should -Be $f.Tag
        $state.retry_unrecorded.commit | Should -Be $f.Target
        $receipt = Read-ContentJson -Path $f.Receipt
        $receipt.outcome | Should -Be 'rolled_back'
        $receipt.retry | Should -BeTrue
        $receipt.paused | Should -BeTrue
        $receipt.unrecorded | Should -BeTrue
        (Get-Content -LiteralPath $f.EventLog -Raw) | Should -Match '5011 Release v1\.0\.0-rc2 was not installed .*Paused, not refused: this try could not be recorded'
        Get-LogCount $f 'Retry bookkeeping failed \(recording a try of v1\.0\.0-rc2\); the verdict stands' | Should -Be 2

        # the next run, idle and past any wait: production is not held again
        $run = Invoke-TestDeployer $f -Verdict $verdict
        $run.ExitCode | Should -Be 0
        $run.HoldSeen | Should -BeFalse
        Get-Head $f | Should -Be $f.Previous
        (Read-ContentJson -Path $f.Status).Status | Should -Match "^$([regex]::Escape($f.Tag)) is paused: a try in the window could not finish"

        # /deploy lifts that pause like any other: the tag is tried at once
        [ordered]@{ at = [datetime]::UtcNow.ToString('o'); by = 'telegram' } | ConvertTo-Json | Set-Content -LiteralPath $f.Request -Encoding UTF8
        $run = Invoke-TestDeployer $f -Verdict $verdict
        $run.HoldSeen | Should -BeTrue
        Get-RejectedTags $f | Should -Not -Contain $f.Tag
    }

    It 'an entry of retry.json that cannot be read stops no run: no record, said once' {
        $f = New-DeployerFixture
        $data = [ordered]@{}
        $data[$f.Tag] = [ordered]@{ commit = $f.Target; tries = @([ordered]@{ at = 'not a date'; where = 'beside' }); next_at = 'never'
            paused_at = $null; reason = 'x' }
        Write-ContentJson -Path $f.Retry -Value $data
        $run = Invoke-TestDeployer $f @{ FAKE_CHECK_EXIT = '3' }
        $run.ExitCode | Should -Be 0
        Get-CheckRuns $f | Should -Be 1                         # a first try, not a stopped deployer
        (Read-ContentReleaseRetry -Path $f.Retry -Tag $f.Tag -Commit $f.Target).Attempts | Should -Be 1
        $run = Invoke-TestDeployer $f @{ FAKE_CHECK_EXIT = '3' }
        $run.ExitCode | Should -Be 0
        Get-LogCount $f 'could not be read' | Should -Be 1
        Get-LogCount $f 'Deployer error' | Should -Be 0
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
        Read-ContentReleaseRetry -Path $f.Retry -Tag $f.Tag -Commit $f.Target | Should -BeNullOrEmpty   # refused: its tries go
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
        $run = Invoke-TestDeployer $f @{ FAKE_GATE_BUSY = $Gate } -Verdict @{ Passed = $false; ExitCode = 3; Stopped = 'time'; Detail = 'x' }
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

    It 'clears a tag''s tries only once its daemon is still up 3 minutes after starting on it' {
        $sleep = $script:deployerText.IndexOf('Start-Sleep -Seconds 180')
        $stopped = $script:deployerText.IndexOf("Restore-Previous `$state 'the daemon stopped within 3 minutes of starting on the new release'")
        $clear = $script:deployerText.IndexOf('Clear-Retry $tag   # only now')
        $clear | Should -BeGreaterThan $stopped
        $stopped | Should -BeGreaterThan $sleep
        $deployed = $script:deployerText.IndexOf("Write-Receipt -Tag `$tag -Outcome 'deployed'")
        $script:deployerText.Substring($deployed, $sleep - $deployed) | Should -Not -Match 'Clear-Retry|Clear-ContentReleaseRetry'
    }

    It 'every way out of the window after the update goes through Restore-Previous, whose restore is unchanged' {
        $script:deployerText | Should -Match ([regex]::Escape("if (`$head -ne `$State.previous) { [void](Update-ContentTree -Git `$git -App `$app -Target `$State.previous -Python `$python) }"))
        $script:deployerText | Should -Match ([regex]::Escape("Write-Event 5001 ""Release `$(`$State.tag) failed and the previous release could not be restored; the pipeline stays held. `$_"""))
        $script:deployerText | Should -Match ([regex]::Escape("catch { Restore-Previous `$state ""updating the tree failed: `$_""; exit 1 }"))
        $script:deployerText | Should -Match ([regex]::Escape("Restore-Previous `$state 'the daemon did not start on the new release'"))
        $script:deployerText | Should -Match ([regex]::Escape("Restore-Previous `$state 'the daemon stopped within 3 minutes of starting on the new release'"))
        # only the window's "could not finish" verdict and an interruption before the release ran take -Retry
        @([regex]::Matches($script:deployerText, 'Restore-Previous [^\n]*-Retry')).Count | Should -Be 2
        $script:deployerText | Should -Match ([regex]::Escape("if (`$outcome -ne 'passed') { Restore-Previous `$state ""on this machine under the pipeline account, `$(`$verdict.Detail)""; exit 1 }"))
    }
}
