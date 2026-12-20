BeforeAll {
    . (Join-Path $PSScriptRoot '../lib/ContentDeployerInstall.ps1')
    $script:installer = (Get-Content -LiteralPath (Join-Path $PSScriptRoot '../Install-ContentReleaseDeployer.ps1') -Raw) -replace "`r`n", "`n"
    . (Join-Path $PSScriptRoot '../lib/ContentReleaseDeployer.ps1')   # Invoke-ContentNative, used by the reset
    $script:me = [Security.Principal.WindowsIdentity]::GetCurrent().User

    function New-Tree([hashtable]$Files) {
        $dir = Join-Path $TestDrive ([guid]::NewGuid().ToString('n'))
        foreach ($name in $Files.Keys) {
            $path = Join-Path $dir $name
            New-Item -ItemType Directory -Path (Split-Path $path -Parent) -Force | Out-Null
            Set-Content -LiteralPath $path -Value $Files[$name] -NoNewline
        }
        New-Item -ItemType Directory -Path $dir -Force | Out-Null
        return $dir
    }
    function New-Definition([string]$Arguments, [int]$Triggers = 2, [bool]$Enabled = $true) {
        $spec = Get-ContentDeployerTaskSpec -Root 'C:\R' -PowerShell 'C:\W\powershell.exe'
        $trigger = @(
            [pscustomobject]@{ Type = 8; Delay = 'PT2M'; Enabled = $true; Repetition = [pscustomobject]@{ Interval = ''; Duration = '' } }
            [pscustomobject]@{ Type = 1; Delay = ''; Enabled = $true; Repetition = [pscustomobject]@{ Interval = 'PT1M'; Duration = '' } }
            [pscustomobject]@{ Type = 2; Delay = ''; Enabled = $true; Repetition = [pscustomobject]@{ Interval = ''; Duration = '' } }
        )[0..($Triggers - 1)]
        [pscustomobject]@{
            RegistrationInfo = [pscustomobject]@{ Description = $spec.Description }
            Principal        = [pscustomobject]@{ LogonType = 1; RunLevel = 0 }
            Actions          = @([pscustomobject]@{ Path = $spec.Executable; Arguments = $(if ($Arguments) { $Arguments } else { $spec.Arguments }) })
            Triggers         = $trigger
            Settings         = [pscustomobject]@{ ExecutionTimeLimit = 'PT2H'; MultipleInstances = 2; StartWhenAvailable = $true; Enabled = $Enabled }
        }
    }
}

Describe 'Install plan' {
    It 'copies missing and changed files and leaves identical ones alone' {
        $source = New-Tree @{ 'a.ps1' = 'new'; 'lib\b.ps1' = 'same'; 'c.txt' = 'fresh' }
        $target = New-Tree @{ 'a.ps1' = 'old'; 'lib\b.ps1' = 'same' }
        $plan = @(Get-ContentInstallPlan -SourceRoot $source -DestinationRoot $target -Files @{ 'a.ps1' = 'a.ps1'; 'lib\b.ps1' = 'lib\b.ps1'; 'c.txt' = 'c.txt' })
        ($plan | Where-Object Destination -eq 'a.ps1').Changed | Should -BeTrue
        ($plan | Where-Object Destination -eq 'a.ps1').Exists | Should -BeTrue
        ($plan | Where-Object Destination -eq 'lib\b.ps1').Changed | Should -BeFalse
        ($plan | Where-Object Destination -eq 'c.txt').Exists | Should -BeFalse
        ($plan | Where-Object Destination -eq 'c.txt').Changed | Should -BeTrue
    }

    It 'refuses a set whose source file is missing' {
        $source = New-Tree @{ 'a.ps1' = 'x' }
        { Get-ContentInstallPlan -SourceRoot $source -DestinationRoot $TestDrive -Files @{ 'gone.ps1' = 'gone.ps1' } } | Should -Throw '*Source file is missing*'
    }

    It 'maps every launcher and deployer file the runtime loads' {
        foreach ($f in "'lib\\ContentReleaseHold.ps1'     = 'runtime\\lib\\ContentReleaseHold.ps1'",
                       "'Invoke-ContentReleaseDeployer.ps1' = 'Invoke-ContentReleaseDeployer.ps1'",
                       "'allowed_signers'                   = 'release\\allowed_signers'",
                       "'github_known_hosts'                = 'release\\github_known_hosts'") {
            $script:installer | Should -Match ([regex]::Escape($f).Replace('\\\\', '\\'))
        }
        foreach ($rel in 'runtime/Start-ContentVmWorkload.ps1', 'runtime/content_runtime.py', 'runtime/lib/ContentProbeProcess.ps1',
                         'runtime/lib/ContentWorkloadProcess.ps1', 'runtime/lib/ContentReleaseHold.ps1', 'Invoke-ContentReleaseDeployer.ps1',
                         'lib/ContentReleaseDeployer.ps1', 'release/allowed_signers', 'release/github_known_hosts') {
            Test-Path -LiteralPath (Join-Path $PSScriptRoot "../$rel") | Should -BeTrue -Because "$rel is installed"
        }
    }
}

Describe 'ACL checks' {
    It 'finds an allow rule and reports a missing one' {
        $dir = New-Tree @{ 'x' = 'y' }
        Test-ContentAclAllows -Path $dir -Sid $script:me -Rights 'ReadAndExecute' | Should -BeTrue
        $other = [Security.Principal.SecurityIdentifier]::new('S-1-5-21-1-2-3-4242')
        Test-ContentAclAllows -Path $dir -Sid $other -Rights 'ReadAndExecute' | Should -BeFalse
        Test-ContentAclAllows -Path (Join-Path $dir 'missing') -Sid $script:me -Rights 'Read' | Should -BeFalse
    }

    It 'finds a deny rule' {
        $dir = New-Tree @{ '.env' = 'secret' }
        $file = Join-Path $dir '.env'
        $other = [Security.Principal.SecurityIdentifier]::new('S-1-5-21-1-2-3-4242')
        Test-ContentAclDenies -Path $file -Sid $other -Rights 'Read' | Should -BeFalse
        $acl = Get-Acl -LiteralPath $file
        $acl.AddAccessRule([Security.AccessControl.FileSystemAccessRule]::new($other, 'Read', 'Deny'))
        Set-Acl -LiteralPath $file -AclObject $acl
        Test-ContentAclDenies -Path $file -Sid $other -Rights 'Read' | Should -BeTrue
    }
}

Describe 'Deploy key access' {
    It 'returns a key Windows ssh-keygen made to its folder''s permissions' {
        # Production: "Load key ...github_ed25519: Permission denied" on the deployer's first fetch.
        # Stand-in for secrets\Deploy: a folder whose inheritable ACL names a second reader.
        $folder = Join-Path $TestDrive ([guid]::NewGuid().ToString('n'))
        New-Item -ItemType Directory -Path $folder | Out-Null
        $reader = [Security.Principal.SecurityIdentifier]::new('S-1-5-32-545')
        & (Join-Path $env:SystemRoot 'System32\icacls.exe') $folder /grant '*S-1-5-32-545:(OI)(CI)R' /Q | Out-Null
        $key = Join-Path $folder 'github_ed25519'
        & (Join-Path $env:SystemRoot 'System32\OpenSSH\ssh-keygen.exe') -q -t ed25519 -N '""' -f $key | Out-Null
        Test-Path $key | Should -BeTrue
        Test-ContentFileInherits -Path $key | Should -BeFalse                   # what ssh-keygen does
        Test-ContentAclAllows -Path $key -Sid $reader -Rights 'Read' | Should -BeFalse
        Reset-ContentFileInheritance -Path $key
        Test-ContentFileInherits -Path $key | Should -BeTrue
        Test-ContentAclAllows -Path $key -Sid $reader -Rights 'Read' | Should -BeTrue
    }

    It 'knows which key owners Windows OpenSSH accepts' {
        # Production: "UNPROTECTED PRIVATE KEY FILE" while the key was owned by the installing admin.
        $key = Join-Path $TestDrive "owner-$([guid]::NewGuid().ToString('n'))"
        Set-Content -LiteralPath $key -Value 'x'
        $mine = (Get-Acl -LiteralPath $key).GetOwner([Security.Principal.SecurityIdentifier]).Value
        Test-ContentKeyOwner -Path $key | Should -Be ($mine -in 'S-1-5-18', 'S-1-5-32-544')
        $script:installer.IndexOf('Reset-ContentFileInheritance -Path $key') | Should -BeLessThan $script:installer.IndexOf('Set-ContentKeyOwner -Path $key')
    }

    It 'resets the key after generating it, and refuses if the deployer still cannot read it' {
        $script:installer.IndexOf('Generate the read-only deploy key') | Should -BeLessThan $script:installer.IndexOf('Reset-ContentFileInheritance -Path $key')
        $script:installer | Should -Match 'still cannot read \$key'
    }
}

Describe 'Settings and signer' {
    It 'reads the pinned signer principal' {
        Get-ContentSignerPrincipal -Path (Join-Path $PSScriptRoot '../release/allowed_signers') | Should -Contain 'release-signer'
    }

    It 'builds the deployer settings' {
        $s = New-ContentDeployerSettings -Git 'C:\g\git.exe' -Ssh 'C:\s\ssh.exe' -Repository 'git@github.com:example/relic-and-riddle.git' -Signer 'release-signer' -CheckMinutes 2
        @($s.Keys) | Should -Be @('git', 'ssh', 'repository', 'signer', 'check_minutes')
        $s.check_minutes | Should -Be 2
    }

    It 'refuses a non-SSH repository, a bad signer, an out-of-range interval and a quoted path' {
        { New-ContentDeployerSettings -Git 'g' -Ssh 's' -Repository 'https://github.com/a/b.git' -Signer 'x' -CheckMinutes 2 } | Should -Throw '*GitHub SSH URL*'
        { New-ContentDeployerSettings -Git 'g' -Ssh 's' -Repository 'git@github.com:a/b.git' -Signer 'x y' -CheckMinutes 2 } | Should -Throw '*principal*'
        { New-ContentDeployerSettings -Git 'g' -Ssh 's' -Repository 'git@github.com:a/b.git' -Signer 'x' -CheckMinutes 0 } | Should -Throw '*between 1 and 60*'
        { New-ContentDeployerSettings -Git 'C:\a"b\git.exe' -Ssh 's' -Repository 'git@github.com:a/b.git' -Signer 'x' -CheckMinutes 2 } | Should -Throw '*quote*'
    }
}

Describe 'Task specification' {
    It 'runs the installed deployer copy as LAB\rr-deploy$, one instance at a time' {
        $spec = Get-ContentDeployerTaskSpec -Root 'C:\R' -PowerShell 'C:\W\powershell.exe'
        $spec.Name | Should -Be 'RelicAndRiddle-ReleaseDeployer-Unattended'
        $spec.Identity | Should -Be 'LAB\rr-deploy$'
        $spec.Arguments | Should -Be '-NoProfile -NonInteractive -WindowStyle Hidden -File "C:\R\tools\deploy\Invoke-ContentReleaseDeployer.ps1"'
        $spec.MultipleInstances | Should -Be 2
        $spec.ExecutionTimeLimit | Should -Be 'PT2H'
    }

    It 'recognizes a matching definition and rejects drift' {
        $spec = Get-ContentDeployerTaskSpec -Root 'C:\R' -PowerShell 'C:\W\powershell.exe'
        Test-ContentDeployerTaskMatches -Definition (New-Definition -Arguments '') -Spec $spec | Should -BeTrue
        Test-ContentDeployerTaskMatches -Definition (New-Definition -Arguments '-File "C:\elsewhere.ps1"') -Spec $spec | Should -BeFalse
        Test-ContentDeployerTaskMatches -Definition (New-Definition -Arguments '' -Triggers 3) -Spec $spec | Should -BeFalse
    }

    It 'compares the definition only: whether the task is enabled is the plan''s to decide' {
        $spec = Get-ContentDeployerTaskSpec -Root 'C:\R' -PowerShell 'C:\W\powershell.exe'
        Test-ContentDeployerTaskMatches -Definition (New-Definition -Arguments '' -Enabled $false) -Spec $spec | Should -BeTrue
    }
}

Describe 'Deployer task plan' {
    # Production, 2026-12-20: a disabled deployer task was reported "already registered as specified". Disabling it
    # is the documented way to pause automatic deployment, so the installer never arms it as a side effect.
    It 'leaves a disabled, matching task disabled and says so loudly' {
        $plan = Get-ContentDeployerTaskPlan -Exists $true -Same $true -Enabled $false
        $plan.Register | Should -BeFalse
        $plan.Arm | Should -BeFalse
        $plan.Warning | Should -Be 'The release deployer task is registered but DISABLED: it will not install releases. Pass -Enable to arm it.'
        $plan.Note | Should -Not -Match 'already registered as specified'
    }

    It 'arms a disabled task only with -Enable' {
        $plan = Get-ContentDeployerTaskPlan -Exists $true -Same $true -Enabled $false -Enable
        $plan.Arm | Should -BeTrue
        $plan.Register | Should -BeFalse
        $plan.Warning | Should -Be ''
        $plan.Note | Should -Match 'DISABLED; -Enable arms it'
    }

    It 'leaves an enabled, matching task untouched' {
        foreach ($enable in $false, $true) {
            $plan = Get-ContentDeployerTaskPlan -Exists $true -Same $true -Enabled $true -Enable:$enable
            $plan.Register | Should -BeFalse
            $plan.Arm | Should -BeFalse
            $plan.Warning | Should -Be ''
            $plan.Note | Should -Be 'The release deployer task is already registered as specified, and enabled.'
        }
    }

    It 're-registers a differing task in its own state: disabled stays disabled unless -Enable' {
        $kept = Get-ContentDeployerTaskPlan -Exists $true -Same $false -Enabled $false
        $kept.Register | Should -BeTrue
        $kept.Enabled | Should -BeFalse
        $kept.Warning | Should -Match 'DISABLED.*Pass -Enable to arm it'
        $armed = Get-ContentDeployerTaskPlan -Exists $true -Same $false -Enabled $false -Enable
        $armed.Register | Should -BeTrue
        $armed.Enabled | Should -BeTrue
        (Get-ContentDeployerTaskPlan -Exists $true -Same $false -Enabled $true).Enabled | Should -BeTrue
    }

    It 'registers a new task enabled, as the first installation does' {
        $plan = Get-ContentDeployerTaskPlan -Exists $false
        $plan.Register | Should -BeTrue
        $plan.Enabled | Should -BeTrue
        $plan.Arm | Should -BeFalse
    }

    It 'says it before any change, so -WhatIf shows it too, and registers the planned state' {
        # Before step 1's backups and copies, the first change the installer makes, and after the prerequisites.
        $firstChange = $script:installer.IndexOf('# --- 1-3.')
        $said = $script:installer.IndexOf('if ($taskPlan.Warning) { Write-Warning $taskPlan.Warning }')
        $said | Should -BeGreaterThan $script:installer.IndexOf("Write-Step 'Prerequisites hold")
        $said | Should -BeLessThan $firstChange
        $script:installer.IndexOf('if ($taskPlan.Note) { Write-Step $taskPlan.Note }') | Should -BeLessThan $firstChange
        $script:installer.IndexOf('$taskPlan = Get-ContentDeployerTaskPlan') | Should -BeLessThan $firstChange
        $script:installer.Substring(0, $firstChange) | Should -Not -Match 'ShouldProcess\('
        $script:installer.Substring($firstChange) | Should -Match 'if \(\$taskPlan\.Warning\) \{ Write-Warning \$taskPlan\.Warning \}   # said again last'
        $step6 = $script:installer.Substring($script:installer.IndexOf('# --- 6. Scheduled task'))
        $step6 | Should -Match '\$definition\.Settings\.Enabled = \$taskPlan\.Enabled'
        $step6 | Should -Match "if \(\`$taskPlan\.Arm -and \`$PSCmdlet\.ShouldProcess\(\`$spec\.Name, 'Enable \(arm\) the release deployer task'\)\)"
        $step6 | Should -Not -Match 'Settings\.Enabled = \$true'
        $script:installer | Should -Match '\[switch\]\$Enable'
    }
}

Describe 'Git discovery' {
    # Production, 2026-12-20: -Git defaulted to MinGit under $HOME, but the installer runs elevated as
    # another administrator, so $HOME was that administrator's profile and the install threw.
    BeforeAll {
        $script:minGit = 'AppData\Local\Microsoft\WinGet\Packages\Git.MinGit_Microsoft.Winget.Source_8wekyb3d8bbwe\cmd\git.exe'
        function New-Profile([string]$Name, [switch]$WithGit) {
            $dir = Join-Path $TestDrive "profiles\$Name"
            New-Item -ItemType Directory -Path $dir -Force | Out-Null
            if ($WithGit) {
                $git = Join-Path $dir $script:minGit
                New-Item -ItemType Directory -Path (Split-Path $git -Parent) -Force | Out-Null
                Set-Content -LiteralPath $git -Value 'x'
            }
            return $dir
        }
    }

    It 'finds MinGit in the profile that holds the application tree, not in another administrator''s' {
        $operator = New-Profile 'op.erator' -WithGit
        $admin = New-Profile 't1-admin' -WithGit
        $found = Find-ContentDeployerGit -AppRoot (Join-Path $operator 'relic-and-riddle') -Profiles @($admin, $operator)
        $found.Path | Should -Be (Join-Path $operator $script:minGit)
    }

    It 'prefers the git an existing deploy.json names' {
        $operator = New-Profile 'op2' -WithGit
        $other = Join-Path $TestDrive 'tools\git.exe'
        New-Item -ItemType Directory -Path (Split-Path $other -Parent) -Force | Out-Null
        Set-Content -LiteralPath $other -Value 'x'
        $settings = Join-Path $TestDrive 'deploy.json'
        Set-Content -LiteralPath $settings -Value (@{ git = $other } | ConvertTo-Json)
        (Find-ContentDeployerGit -AppRoot (Join-Path $operator 'relic-and-riddle') -SettingsPath $settings -Profiles @($operator)).Path | Should -Be $other
    }

    It 'uses an explicit -Git as given and never replaces a missing one with a guess' {
        $operator = New-Profile 'op3' -WithGit
        $missing = Join-Path $TestDrive 'nowhere\git.exe'
        $found = Find-ContentDeployerGit -Explicit $missing -AppRoot (Join-Path $operator 'relic-and-riddle') -Profiles @($operator)
        $found.Path | Should -Be ''
        @($found.Looked) | Should -Be @($missing)
    }

    It 'reports what it looked at when no git exists' {
        $operator = New-Profile 'op4'
        $found = Find-ContentDeployerGit -AppRoot (Join-Path $operator 'relic-and-riddle') -SettingsPath (Join-Path $TestDrive 'absent.json') -Profiles @($operator)
        $found.Path | Should -Be ''
        @($found.Looked) | Should -Be @((Join-Path $operator $script:minGit))
        (Find-ContentDeployerGit -AppRoot 'D:\elsewhere\relic-and-riddle' -Profiles @($operator)).Looked.Count | Should -Be 0
    }

    It 'has no default taken from the elevated session''s profile, and stops before any change naming -Git' {
        $script:installer | Should -Not -Match '\$Git = [^\r\n]*\$HOME'
        $script:installer | Should -Match "git was not found \(\`$looked\)\. Pass the daily operator's MinGit git\.exe with -Git\."
        $script:installer.IndexOf('Find-ContentDeployerGit') | Should -BeLessThan $script:installer.IndexOf('# --- 1-3.')
        $script:installer.IndexOf('Find-ContentDeployerGit') | Should -BeLessThan $script:installer.IndexOf('New-ContentDeployerSettings -Git')
    }
}

Describe 'Installer safety' {
    It 'runs only elevated on the production VM' {
        $script:installer | Should -Match "if \(\`$env:COMPUTERNAME -ne 'CONTENTCLIENTWI'\) \{ throw"
        $script:installer | Should -Match "IsInRole\(\[Security\.Principal\.WindowsBuiltInRole\]::Administrator\)\) \{ throw 'Run elevated\.' \}"
    }

    It 'changes nothing until every prerequisite holds, including a stopped pipeline' {
        $script:installer | Should -Match '(?s)if \(\$problems\.Count\) \{\s+throw \("Nothing was changed\.'
        $script:installer | Should -Match "control\\Pipeline\.stop"
        $script:installer | Should -Match "is running; install while the pipeline and backup are stopped"
        $before = $script:installer.Substring(0, $script:installer.IndexOf('if ($problems.Count)'))
        $before | Should -Not -Match 'Copy-Item|Set-Content -LiteralPath \$settingsPath|RegisterTaskDefinition|ssh-keygen.*-f \$key'
    }

    It 'never changes identities, ACLs or the workload tasks, and never starts the deployer' {
        $script:installer | Should -Not -Match 'Set-Acl|SetAccessRule|AddAccessRule|SetAccessControl|icacls'
        # Its only permission changes are to its own deploy key: back to the lab's folder ACL, and owned
        # by Administrators as Windows OpenSSH requires. It grants nothing.
        $library = Get-Content -LiteralPath (Join-Path $PSScriptRoot '../lib/ContentDeployerInstall.ps1') -Raw
        $library | Should -Not -Match 'Set-Acl|SetAccessRule|AddAccessRule|SetAccessControl|/grant|/deny|/inheritance'
        @([regex]::Matches($library, 'icacls\.exe[^\r\n]*') | ForEach-Object Value) | Should -Be @(
            "icacls.exe') -ArgumentList @(`$Path, '/reset', '/Q')",
            "icacls.exe') -ArgumentList @(`$Path, '/setowner', '*S-1-5-32-544', '/Q')")
        $script:installer | Should -Not -Match 'New-ADServiceAccount|Install-ADServiceAccount|Add-LocalGroupMember|ntrights'
        $script:installer | Should -Not -Match 'Start-ScheduledTask|\.Run\(|schtasks'
        $script:installer | Should -Not -Match "RegisterTaskDefinition\('RelicAndRiddle-Production"
        $script:installer | Should -Not -Match '\.env.*(Get-Content|Copy-Item)'
    }

    It 'refuses a deployer that could change its own installed copy or its key' {
        $script:installer | Should -Match "can change its own installed copy in \`$deployDir; refusing to continue"
        $script:installer | Should -Match "can write secrets\\Deploy; it must only read its key"
    }

    It 'backs up what it replaces and never prints the private key' {
        $script:installer | Should -Match 'rollback\\deployer-install-\$stamp'
        $script:installer | Should -Match "Get-Content -LiteralPath `"\`$key\.pub`" -Raw"
        $script:installer | Should -Not -Match 'Get-Content -LiteralPath \$key\b'
        $script:installer | Should -Not -Match 'Get-Content -LiteralPath "\$key"'
    }

    It 'takes over no task registered under another identity' {
        $script:installer | Should -Match 'exists with another identity \(\$stored\); not overwritten'
    }
}

Describe 'The reinstall block in docs/deployment.md' {
    # Review of rc84 item 1: the block checks read-only before it stops anything, restarts production in its
    # finally, and is one statement so a refusal ends all of it.
    BeforeAll {
        $doc = (Get-Content -LiteralPath (Join-Path $PSScriptRoot '../../../docs/deployment.md') -Raw) -replace "`r`n", "`n"
        $section = $doc.Substring($doc.IndexOf('**Updating the deployer or launcher.**'))
        $script:block = [regex]::Match($section, '(?s)```powershell\n(.*?)\n```').Groups[1].Value
    }

    It 'parses under this shell as one statement' {
        $tokens = $null; $errors = $null
        $ast = [System.Management.Automation.Language.Parser]::ParseInput($script:block, [ref]$tokens, [ref]$errors)
        @($errors).Count | Should -Be 0
        @($ast.EndBlock.Statements).Count | Should -Be 1
        $script:block | Should -Match "^& \{\n    \`$ErrorActionPreference = 'Stop'"
    }

    It 'refuses, read-only, before it writes the stop file' {
        $stopAt = $script:block.IndexOf('New-Item -ItemType File -Path $stop')
        $stopAt | Should -BeGreaterThan 0
        foreach ($check in 'control\Pipeline.hold', 'RelicAndRiddle-ReleaseDeployer-Unattended', 'RelicAndRiddle-ProductionBackup-Unattended',
                           'runtime\lib\ContentReleaseHold.ps1', 'Test-ContentReleaseGate -Python', '-TimeoutSeconds 60',
                           'if (-not $gate.Idle) { throw', "`$wasRunning = (Get-ScheduledTask `$task).State -eq 'Running'") {
            $script:block.IndexOf($check) | Should -BeGreaterThan 0 -Because $check
            $script:block.IndexOf($check) | Should -BeLessThan $stopAt -Because "$check comes before the stop"
        }
        $script:block.IndexOf('try {') | Should -BeGreaterThan $stopAt
        # The launcher's gate call: isolated Python, killed with its tree when it overruns (a timeout is busy).
        $hold = Get-Content -LiteralPath (Join-Path $PSScriptRoot '../runtime/lib/ContentReleaseHold.ps1') -Raw
        $hold | Should -Match ([regex]::Escape("@('-I', `$gate, '--db', `$database)"))
        $hold | Should -Match ([regex]::Escape('did not answer within $TimeoutSeconds s'))
    }

    It 'restarts only a production that was running before it' {
        $finally = $script:block.Substring($script:block.IndexOf('} finally {'))
        $finally.IndexOf('elseif (-not $wasRunning)') | Should -BeGreaterThan 0
        $finally.IndexOf('elseif (-not $wasRunning)') | Should -BeLessThan $finally.IndexOf('Start-ScheduledTask')
        $finally | Should -Match ([regex]::Escape('it is left as it was (not started)'))
    }

    It 'restarts in its finally, checks the stop file went and the task runs, and says when nothing was installed' {
        $finally = $script:block.Substring($script:block.IndexOf('} finally {'))
        $finally | Should -Match 'Remove-Item -LiteralPath \$stop'
        $finally | Should -Match 'if \(Test-Path -LiteralPath \$stop\) \{\s+Write-Warning'
        $finally | Should -Match "if \(\`$state -eq 'Running'\)"
        $script:block | Should -Match "\} else \{ Write-Host 'Not installed\.' \}"
        $script:block | Should -Match '-Git \$git'
    }
}
