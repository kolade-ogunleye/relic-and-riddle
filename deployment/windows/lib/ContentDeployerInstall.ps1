$ErrorActionPreference = 'Stop'

# Helpers for Install-ContentReleaseDeployer.ps1. Kept free of host paths and identities so they
# can be tested on any machine. Windows PowerShell 5.1 compatible (the VM's shell).

function Get-ContentInstallPlan {
    # Which files of a set need copying: missing at the destination, or different by SHA-256.
    # Returns one entry per file, so the installer can back up exactly what it replaces.
    param(
        [Parameter(Mandatory)][string]$SourceRoot,
        [Parameter(Mandatory)][string]$DestinationRoot,
        [Parameter(Mandatory)][hashtable]$Files   # destination relative path -> source relative path
    )
    foreach ($destination in ($Files.Keys | Sort-Object)) {
        $from = Join-Path $SourceRoot $Files[$destination]
        $to = Join-Path $DestinationRoot $destination
        if (-not (Test-Path -LiteralPath $from -PathType Leaf)) { throw "Source file is missing: $from" }
        $exists = Test-Path -LiteralPath $to -PathType Leaf
        $same = $exists -and ((Get-FileHash -LiteralPath $from -Algorithm SHA256).Hash -eq (Get-FileHash -LiteralPath $to -Algorithm SHA256).Hash)
        [pscustomobject]@{ Destination = $destination; Source = $from; Target = $to; Exists = $exists; Changed = -not $same }
    }
}

function Test-ContentAclAllows {
    # True when $Path carries an Allow rule for $Sid that includes all of $Rights (inherited or not).
    param([Parameter(Mandatory)][string]$Path, [Parameter(Mandatory)]$Sid, [Parameter(Mandatory)][string]$Rights)
    if (-not (Test-Path -LiteralPath $Path)) { return $false }
    $wanted = [Security.AccessControl.FileSystemRights]$Rights
    $rules = @((Get-Acl -LiteralPath $Path).Access | Where-Object {
        $_.AccessControlType -eq 'Allow' -and
        $_.IdentityReference.Translate([Security.Principal.SecurityIdentifier]) -eq $Sid -and
        ($_.FileSystemRights -band $wanted) -eq $wanted
    })
    return $rules.Count -gt 0
}

function Test-ContentAclDenies {
    # True when $Path carries a Deny rule for $Sid that includes $Rights.
    param([Parameter(Mandatory)][string]$Path, [Parameter(Mandatory)]$Sid, [Parameter(Mandatory)][string]$Rights)
    if (-not (Test-Path -LiteralPath $Path)) { return $false }
    $wanted = [Security.AccessControl.FileSystemRights]$Rights
    $rules = @((Get-Acl -LiteralPath $Path).Access | Where-Object {
        $_.AccessControlType -eq 'Deny' -and
        $_.IdentityReference.Translate([Security.Principal.SecurityIdentifier]) -eq $Sid -and
        ($_.FileSystemRights -band $wanted) -eq $wanted
    })
    return $rules.Count -gt 0
}

function Test-ContentFileInherits {
    # True when the file takes its permissions only from its folder (no explicit rules of its own).
    param([Parameter(Mandatory)][string]$Path)
    $acl = Get-Acl -LiteralPath $Path
    return -not $acl.AreAccessRulesProtected -and -not @($acl.Access | Where-Object { -not $_.IsInherited }).Count
}

function Reset-ContentFileInheritance {
    # Returns a file to its folder's permissions: the folder's ACL is the lab's (play 54), so this
    # defines none of its own. Windows ssh-keygen gives a new private key an explicit ACL for its
    # creator only, which hid the deploy key from the deployer (2026-10-23). icacls /reset replaces a
    # file's access list with the inherited one and leaves auditing alone.
    param([Parameter(Mandatory)][string]$Path)
    $result = Invoke-ContentNative -FilePath (Join-Path $env:SystemRoot 'System32\icacls.exe') -ArgumentList @($Path, '/reset', '/Q')
    if ($result.ExitCode -ne 0) { throw "Resetting the permissions of $Path failed (exit $($result.ExitCode)): $($result.Stderr.Trim())" }
}

function Test-ContentKeyOwner {
    # Windows OpenSSH refuses a private key ("UNPROTECTED PRIVATE KEY FILE") unless its owner is
    # SYSTEM, Administrators or the account using it. An elevated administrator's new file is owned by
    # that administrator's own account, which the deployer's ssh rejected (2026-10-23).
    param([Parameter(Mandatory)][string]$Path)
    $owner = (Get-Acl -LiteralPath $Path).GetOwner([Security.Principal.SecurityIdentifier]).Value
    return $owner -in 'S-1-5-18', 'S-1-5-32-544'
}

function Set-ContentKeyOwner {
    # Gives the key to the built-in Administrators group (by SID, so any display language works).
    param([Parameter(Mandatory)][string]$Path)
    $result = Invoke-ContentNative -FilePath (Join-Path $env:SystemRoot 'System32\icacls.exe') -ArgumentList @($Path, '/setowner', '*S-1-5-32-544', '/Q')
    if ($result.ExitCode -ne 0) { throw "Setting the owner of $Path failed (exit $($result.ExitCode)): $($result.Stderr.Trim())" }
}

function Get-ContentSignerPrincipal {
    # The principal names in an allowed_signers file (first field of each non-comment line).
    param([Parameter(Mandatory)][string]$Path)
    @(Get-Content -LiteralPath $Path | Where-Object { $_.Trim() -and -not $_.TrimStart().StartsWith('#') } |
        ForEach-Object { ($_.Trim() -split '\s+')[0] })
}

function Find-ContentDeployerGit {
    # The git the deployer runs (deploy.json's git): the daily operator's MinGit, lab play 54's
    # per-user winget package. The installer runs elevated as another administrator, so its own $HOME
    # is the wrong profile: a default taken from it pointed at no git and the install threw
    # (production, 2026-12-20). An explicit -Git is used as given (never replaced by a guess); without
    # one, the git of an existing deploy.json (what the deployer already runs), then MinGit in the
    # profile that holds the application tree. Returns Path ('' when none exists) and what was looked at.
    param(
        [string]$Explicit = '',
        [Parameter(Mandatory)][string]$AppRoot,
        [string]$SettingsPath = '',
        [string[]]$Profiles = @()
    )
    $minGit = 'AppData\Local\Microsoft\WinGet\Packages\Git.MinGit_Microsoft.Winget.Source_8wekyb3d8bbwe\cmd\git.exe'
    $candidates = [Collections.Generic.List[string]]::new()
    if ($Explicit) { $candidates.Add($Explicit) }
    else {
        if ($SettingsPath -and (Test-Path -LiteralPath $SettingsPath -PathType Leaf)) {
            $recorded = try { [string](Get-Content -LiteralPath $SettingsPath -Raw | ConvertFrom-Json).git } catch { '' }
            if ($recorded) { $candidates.Add($recorded) }
        }
        $app = $AppRoot.TrimEnd('\')
        $holder = @($Profiles | Where-Object { $_ -and $app.StartsWith($_.TrimEnd('\') + '\', [StringComparison]::OrdinalIgnoreCase) } |
            Sort-Object Length -Descending | Select-Object -First 1)
        if ($holder.Count) { $candidates.Add((Join-Path $holder[0].TrimEnd('\') $minGit)) }
    }
    $found = @($candidates | Where-Object { Test-Path -LiteralPath $_ -PathType Leaf } | Select-Object -First 1)
    [pscustomobject]@{ Path = $(if ($found.Count) { [string]$found[0] } else { '' }); Looked = @($candidates) }
}

function New-ContentDeployerSettings {
    # The deployer's deploy.json. Validated here so a bad value fails the install, not the first run.
    param(
        [Parameter(Mandatory)][string]$Git,
        [Parameter(Mandatory)][string]$Ssh,
        [Parameter(Mandatory)][string]$Repository,
        [Parameter(Mandatory)][string]$Signer,
        [Parameter(Mandatory)][int]$CheckMinutes
    )
    if ($Repository -notmatch '^git@github\.com:[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+\.git$') {
        throw "Repository must be a GitHub SSH URL (git@github.com:owner/name.git): $Repository"
    }
    if ($Signer -notmatch '^[A-Za-z0-9_.@-]+$') { throw "Signer is not a valid allowed_signers principal: $Signer" }
    if ($CheckMinutes -lt 1 -or $CheckMinutes -gt 60) { throw 'CheckMinutes must be between 1 and 60.' }
    foreach ($p in $Git, $Ssh) { if ($p.Contains('"')) { throw "A tool path contains a quote: $p" } }
    [ordered]@{ git = $Git; ssh = $Ssh; repository = $Repository; signer = $Signer; check_minutes = $CheckMinutes }
}

function Get-ContentDeployerTaskSpec {
    # The scheduled task the deployer runs from. The installer compares an existing task with this
    # and re-registers it only when it differs; it never takes over a task with another identity.
    param([Parameter(Mandatory)][string]$Root, [Parameter(Mandatory)][string]$PowerShell)
    $script = Join-Path $Root 'tools\deploy\Invoke-ContentReleaseDeployer.ps1'
    [pscustomobject]@{
        Name               = 'RelicAndRiddle-ReleaseDeployer-Unattended'
        Identity           = 'LAB\rr-deploy$'
        Description        = 'HNSHL release deployer v1: installs smartcard-signed releases when production is idle (docs/deployment.md)'
        Executable         = $PowerShell
        Arguments          = "-NoProfile -NonInteractive -WindowStyle Hidden -File `"$script`""
        WorkingDirectory   = $Root
        RepeatInterval     = 'PT1M'
        BootDelay          = 'PT2M'
        ExecutionTimeLimit = 'PT2H'   # suite (40 min) + in-window verification (45 min) + 3 min watch
        MultipleInstances  = 2        # TASK_INSTANCES_IGNORE_NEW: one deployer at a time
    }
}

function Test-ContentDeployerTaskMatches {
    # Compares a registered task definition (COM object or test double) with the spec. Whether the task is
    # enabled is not part of the comparison: Get-ContentDeployerTaskPlan decides that.
    param([Parameter(Mandatory)]$Definition, [Parameter(Mandatory)]$Spec)
    $actions = @($Definition.Actions)
    $triggers = @($Definition.Triggers)
    $boot = @($triggers | Where-Object { $_.Type -eq 8 -and $_.Delay -eq $Spec.BootDelay -and $_.Enabled })
    $repeat = @($triggers | Where-Object { $_.Type -eq 1 -and $_.Repetition.Interval -eq $Spec.RepeatInterval -and
        -not $_.Repetition.Duration -and $_.Enabled })
    return ($Definition.RegistrationInfo.Description -ceq $Spec.Description -and
        $Definition.Principal.LogonType -eq 1 -and $Definition.Principal.RunLevel -eq 0 -and
        $actions.Count -eq 1 -and $actions[0].Path -ieq $Spec.Executable -and $actions[0].Arguments -ceq $Spec.Arguments -and
        $triggers.Count -eq 2 -and $boot.Count -eq 1 -and $repeat.Count -eq 1 -and
        $Definition.Settings.ExecutionTimeLimit -eq $Spec.ExecutionTimeLimit -and
        $Definition.Settings.MultipleInstances -eq $Spec.MultipleInstances -and
        $Definition.Settings.StartWhenAvailable)
}

function Get-ContentDeployerTaskPlan {
    # What step 6 does with the deployer task. The installer never arms the deployer as a side effect: a disabled
    # task is a documented state (docs/deployment.md, "To undo: disable or unregister the deployer task") and stays
    # disabled, re-registered disabled if its definition differs, unless -Enable. Production, 2026-12-20: a disabled
    # task was reported "already registered as specified" and the deployer had not run since late October, so a
    # disabled task is always said, loudly, before anything is done. A new task is registered enabled, as
    # "Installation (once)" describes.
    #   Register: register the definition again; Enabled: the state it is registered with;
    #   Arm: enable the existing (matching, disabled) task; Warning / Note: said before any change, -WhatIf too.
    param([Parameter(Mandatory)][bool]$Exists, [bool]$Same = $false, [bool]$Enabled = $false, [switch]$Enable)
    $disabled = $Exists -and -not $Enabled
    $warning = ''
    $note = ''
    if ($disabled -and -not $Enable) {
        $warning = 'The release deployer task is registered but DISABLED: it will not install releases. Pass -Enable to arm it.'
    }
    if ($disabled -and $Enable) {
        $note = 'The release deployer task is DISABLED; -Enable arms it: it will install signed releases when production is idle.'
    }
    elseif ($Exists -and $Same -and $Enabled) { $note = 'The release deployer task is already registered as specified, and enabled.' }
    [pscustomobject]@{
        Register = (-not $Exists) -or (-not $Same)
        Enabled  = (-not $Exists) -or $Enabled -or [bool]$Enable
        Arm      = $Exists -and $Same -and $disabled -and [bool]$Enable
        Warning  = $warning
        Note     = $note
    }
}
