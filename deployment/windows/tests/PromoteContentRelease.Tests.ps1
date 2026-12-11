BeforeAll {
    $script:promote = Join-Path $PSScriptRoot '../Promote-ContentRelease.ps1'
    $tokens = $null; $errors = $null
    $script:promoteAst = [Management.Automation.Language.Parser]::ParseFile($script:promote, [ref]$tokens, [ref]$errors)
    $script:retire = $script:promoteAst.Find({ param($node)
            $node -is [Management.Automation.Language.FunctionDefinitionAst] -and $node.Name -eq 'Invoke-ContentLegacyTaskRetirement' }, $true)
    # The script itself runs only elevated on the VM; its legacy-task step is a function, defined here from the
    # script's own text and run against stand-ins for the task cmdlets (a function is found before a cmdlet).
    . ([scriptblock]::Create($script:retire.Extent.Text))
    $script:calls = [Collections.Generic.List[string]]::new()
    $script:tasks = @{}
    function Write-Step($text) { $script:calls.Add("step $text") }
    function Get-ScheduledTask {
        param([string]$TaskName, $ErrorAction)
        if ($script:tasks.ContainsKey($TaskName)) { [pscustomobject]@{ TaskName = $TaskName; State = $script:tasks[$TaskName] } }
    }
    function Export-ScheduledTask { param([string]$TaskName) $script:calls.Add("export $TaskName"); "<Task name='$TaskName'/>" }
    function Unregister-ScheduledTask { param([string]$TaskName, [switch]$Confirm) $script:calls.Add("unregister $TaskName") }
    function New-LegacyRoot {
        $dir = Join-Path $TestDrive ([guid]::NewGuid().ToString('n'))
        New-Item -ItemType Directory -Path $dir | Out-Null
        $script:calls.Clear()
        return $dir
    }
}

Describe 'Promotion: the disabled legacy interactive tasks' {
    It 'by default exports, then unregisters each one that is present and Disabled' {
        $root = New-LegacyRoot
        $script:tasks = @{ 'RelicAndRiddle-Production' = 'Disabled'; 'RelicAndRiddle-ProductionBackup' = 'Disabled' }
        Invoke-ContentLegacyTaskRetirement -Root $root -Stamp 'T1'
        @($script:calls | Where-Object { $_ -notmatch '^step ' }) | Should -Be @(
            'export RelicAndRiddle-Production', 'unregister RelicAndRiddle-Production',
            'export RelicAndRiddle-ProductionBackup', 'unregister RelicAndRiddle-ProductionBackup')
        foreach ($name in 'RelicAndRiddle-Production', 'RelicAndRiddle-ProductionBackup') {
            Get-Content -LiteralPath (Join-Path $root "rollback\legacy-tasks-T1\$name.xml") -Raw | Should -Match "Task name='$name'"
        }
    }

    It 'with -Keep exports and unregisters nothing and says each task is kept' {
        $root = New-LegacyRoot
        $script:tasks = @{ 'RelicAndRiddle-Production' = 'Disabled'; 'RelicAndRiddle-ProductionBackup' = 'Disabled' }
        Invoke-ContentLegacyTaskRetirement -Root $root -Stamp 'T2' -Keep
        @($script:calls | Where-Object { $_ -notmatch '^step ' }) | Should -BeNullOrEmpty
        @($script:calls | Where-Object { $_ -match '^step .* is kept, still registered and Disabled' }).Count | Should -Be 2
        Test-Path -LiteralPath (Join-Path $root 'rollback') | Should -BeFalse
    }

    It 'never touches a task that is not Disabled, with or without -Keep' -TestCases @(@{ Keep = $false }, @{ Keep = $true }) {
        param($Keep)
        $root = New-LegacyRoot
        $script:tasks = @{ 'RelicAndRiddle-Production' = 'Ready'; 'RelicAndRiddle-ProductionBackup' = 'Running' }
        Invoke-ContentLegacyTaskRetirement -Root $root -Stamp 'T3' -Keep:$Keep -WarningVariable warned -WarningAction SilentlyContinue
        $script:calls | Should -BeNullOrEmpty
        $warned.Count | Should -Be 2
        ($warned -join ' ') | Should -Match 'not Disabled; left in place'
    }

    It 'reports a task that is already gone and unregisters only the one that is there' {
        $root = New-LegacyRoot
        $script:tasks = @{ 'RelicAndRiddle-ProductionBackup' = 'Disabled' }
        Invoke-ContentLegacyTaskRetirement -Root $root -Stamp 'T4'
        $script:calls | Should -Contain 'step RelicAndRiddle-Production is already retired.'
        @($script:calls | Where-Object { $_ -match '^(export|unregister) ' }) | Should -Be @(
            'export RelicAndRiddle-ProductionBackup', 'unregister RelicAndRiddle-ProductionBackup')
    }

    It 'changes nothing under -WhatIf' {
        $root = New-LegacyRoot
        $script:tasks = @{ 'RelicAndRiddle-Production' = 'Disabled'; 'RelicAndRiddle-ProductionBackup' = 'Disabled' }
        Invoke-ContentLegacyTaskRetirement -Root $root -Stamp 'T5' -WhatIf
        $script:calls | Should -BeNullOrEmpty
        Test-Path -LiteralPath (Join-Path $root 'rollback') | Should -BeFalse
    }
}

Describe 'Promotion: -KeepLegacyTasks is opt-in and reaches only the legacy-task step' {
    It 'is a switch of the script with no default, so a promotion without it behaves as before' {
        $parameter = $script:promoteAst.ParamBlock.Parameters | Where-Object { $_.Name.VariablePath.UserPath -eq 'KeepLegacyTasks' }
        $parameter | Should -Not -BeNullOrEmpty
        $parameter.StaticType.Name | Should -Be 'SwitchParameter'
        $parameter.DefaultValue | Should -BeNullOrEmpty
    }

    It 'is read in one place: the call of the legacy-task step, made once' {
        $uses = $script:promoteAst.FindAll({ param($node)
                $node -is [Management.Automation.Language.VariableExpressionAst] -and $node.VariablePath.UserPath -eq 'KeepLegacyTasks' }, $true)
        $outside = @($uses | Where-Object { $_.Parent -isnot [Management.Automation.Language.ParameterAst] })
        $outside.Count | Should -Be 1
        $calls = @($script:promoteAst.FindAll({ param($node)
                    $node -is [Management.Automation.Language.CommandAst] -and $node.GetCommandName() -eq 'Invoke-ContentLegacyTaskRetirement' }, $true))
        $calls.Count | Should -Be 1
        $calls[0].Extent.Text | Should -Match '-Keep:\$KeepLegacyTasks'
        $outside[0].Extent.StartOffset | Should -BeGreaterThan $calls[0].Extent.StartOffset
        $outside[0].Extent.EndOffset | Should -Not -BeGreaterThan $calls[0].Extent.EndOffset
    }

    It 'unregisters a legacy task nowhere else (the only other unregistration is the one-time probe task)' {
        $all = @($script:promoteAst.FindAll({ param($node)
                    $node -is [Management.Automation.Language.CommandAst] -and $node.GetCommandName() -eq 'Unregister-ScheduledTask' }, $true))
        $elsewhere = @($all | Where-Object { $_.Extent.StartOffset -lt $script:retire.Extent.StartOffset -or $_.Extent.StartOffset -gt $script:retire.Extent.EndOffset })
        $elsewhere.Count | Should -Be 1
        $elsewhere[0].Extent.Text | Should -Match '-TaskName \$probeTask'
    }
}
