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
