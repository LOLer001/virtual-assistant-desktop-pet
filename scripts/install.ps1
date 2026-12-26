[CmdletBinding()]
param(
    [ValidateSet('codex', 'deepseekharness', 'both')]
    [string] $Target = 'codex',
    [ValidatePattern('^[a-zA-Z0-9_-]+$')]
    [string] $DshProfile,
    [Alias('DshCliPath')]
    [string] $DshExecutable,
    [switch] $Configure,
    [switch] $Start,
    [switch] $SkipHostRegistration
)

$ErrorActionPreference = 'Stop'
if ($env:OS -ne 'Windows_NT' -or !$env:LOCALAPPDATA) {
    throw 'This installer requires Windows.'
}

$projectRoot = (Resolve-Path -LiteralPath (Join-Path $PSScriptRoot '..')).Path
$installRoot = Join-Path $env:LOCALAPPDATA 'VirtualAssistantDesktopPet'
$venv = Join-Path $installRoot '.venv'
$petPython = Join-Path $venv 'Scripts\python.exe'
$targets = if ($Target -eq 'both') { @('codex', 'deepseekharness') } else { @($Target) }
$registrationProblems = [Collections.Generic.List[string]]::new()

function Invoke-PetNative {
    param([string] $Executable, [string[]] $ArgumentList)
    & $Executable @ArgumentList
    if ($LASTEXITCODE -ne 0) {
        throw "Command failed with exit code $LASTEXITCODE."
    }
}

function Find-HostExecutable {
    param([string[]] $CandidateCommands, [string] $ProcessName)
    $command = Get-Command -Name $CandidateCommands -CommandType Application -ErrorAction SilentlyContinue |
        Select-Object -First 1
    if ($command) {
        return $command.Source
    }
    foreach ($running in (Get-Process -Name $ProcessName -ErrorAction SilentlyContinue)) {
        if ($running.Path -and (Test-Path -LiteralPath $running.Path -PathType Leaf)) {
            return $running.Path
        }
    }
}

function Find-DesktopHarness {
    foreach ($running in (Get-Process -Name 'DeepSeek Harness' -ErrorAction SilentlyContinue)) {
        if (!$running.Path) { continue }
        $candidate = Join-Path (Split-Path -Parent $running.Path) 'resources\runtime\cli\bin\dsh.cmd'
        if (Test-Path -LiteralPath $candidate -PathType Leaf) {
            return $candidate
        }
    }
}

New-Item -ItemType Directory -Path $installRoot -Force | Out-Null
if (!(Test-Path -LiteralPath $petPython -PathType Leaf)) {
    $launchers = @(
        @{ Command = 'py.exe'; Prefix = @('-3') },
        @{ Command = 'python.exe'; Prefix = @() }
    )
    $found = $false
    foreach ($launcher in $launchers) {
        $python = Get-Command -Name $launcher.Command -CommandType Application -ErrorAction SilentlyContinue |
            Select-Object -First 1
        if (!$python) { continue }
        $prefix = @($launcher.Prefix)
        & $python.Source @prefix -c 'import sys; sys.exit(sys.version_info < (3, 11))'
        if ($LASTEXITCODE -eq 0) {
            Invoke-PetNative -Executable $python.Source -ArgumentList ($prefix + @('-m', 'venv', $venv))
            $found = $true
            break
        }
    }
    if (!$found) { throw 'Install Python 3.11 or later and run the installer again.' }
}

Invoke-PetNative -Executable $petPython -ArgumentList @(
    '-m', 'pip', 'install', '--disable-pip-version-check', '-e', $projectRoot
)

$record = Join-Path $installRoot 'installation.json'
$previousDsh = $null
if (Test-Path -LiteralPath $record -PathType Leaf) {
    try {
        $previousDsh = (Get-Content -Raw -LiteralPath $record | ConvertFrom-Json).dshExecutable
    } catch {
        Write-Verbose 'The old runtime location record could not be read.'
    }
}
$dsh = $previousDsh
if ($targets -contains 'deepseekharness' -and !$SkipHostRegistration) {
    if ($DshExecutable) {
        $dsh = (Resolve-Path -LiteralPath $DshExecutable).Path
    } else {
        $desktopDsh = Find-DesktopHarness
        $pathDsh = Get-Command -Name @('dsh.cmd', 'dsh.exe') -CommandType Application -ErrorAction SilentlyContinue |
            Select-Object -First 1
        $dsh = if ($DshProfile -and $DshProfile -ne 'desktop' -and $pathDsh) {
            $pathDsh.Source
        } elseif ($desktopDsh) {
            $desktopDsh
        } elseif ($previousDsh -and (Test-Path -LiteralPath $previousDsh -PathType Leaf)) {
            $previousDsh
        } elseif ($pathDsh) {
            $pathDsh.Source
        }
    }
}
$recordData = @{ projectRoot = $projectRoot }
if ($dsh) { $recordData.dshExecutable = $dsh }
$stagedRecord = Join-Path $installRoot ('installation-' + [Guid]::NewGuid().ToString('N') + '.tmp')
[IO.File]::WriteAllText($stagedRecord, ($recordData | ConvertTo-Json -Compress), [Text.UTF8Encoding]::new($false))
if (Test-Path -LiteralPath $record -PathType Leaf) {
    [IO.File]::Replace($stagedRecord, $record, [NullString]::Value)
} else {
    [IO.File]::Move($stagedRecord, $record)
}

Push-Location -LiteralPath $projectRoot
try {
    foreach ($hostName in $targets) {
        $runtimeArgs = @('-m', 'desktop_pet', '--home', (Join-Path $installRoot $hostName), '--host', $hostName)
        Invoke-PetNative -Executable $petPython -ArgumentList ($runtimeArgs + @('status'))

        try {
            & (Join-Path $PSScriptRoot 'install-recall.ps1') -Target $hostName
        } catch {
            Write-Warning "Recall shortcut unavailable for $hostName. Run scripts\install-recall.ps1 to retry."
        }

        if (!$SkipHostRegistration -and $hostName -eq 'codex') {
            $codex = Find-HostExecutable -CandidateCommands @('codex.exe', 'codex.cmd') -ProcessName 'codex'
            if ($codex) {
                try {
                    Invoke-PetNative -Executable $codex -ArgumentList @('plugin', 'marketplace', 'add', $projectRoot)
                    Write-Host 'Open the Virtual Assistant Desktop Pet marketplace in Codex to enable the plugin.'
                } catch {
                    $registrationProblems.Add('Codex')
                    Write-Warning 'Codex marketplace registration failed. Open the checkout in Codex to use its repo marketplace.'
                }
            } else {
                $registrationProblems.Add('Codex')
                Write-Warning 'Codex CLI was not found. Open the checkout in Codex to use its repo marketplace.'
            }
        }
        if (!$SkipHostRegistration -and $hostName -eq 'deepseekharness') {
            if ($dsh) {
                $profile = if ($DshProfile) { $DshProfile } elseif ($dsh -match '\\resources\\runtime\\cli\\bin\\') {
                    'desktop'
                } else {
                    'web'
                }
                if ($profile -eq 'desktop' -and (Get-Process -Name 'DeepSeek Harness' -ErrorAction SilentlyContinue)) {
                    $registrationProblems.Add("DeepSeek Harness ($profile)")
                    Write-Warning 'Fully quit DeepSeek Harness Desktop, then rerun this installer with -DshProfile desktop. The bundled CLI location has been saved.'
                } else {
                    try {
                        $archive = & $petPython (Join-Path $projectRoot 'dsh-plugin\pack.py') (Join-Path $installRoot 'packages')
                        if ($LASTEXITCODE -ne 0 -or !$archive -or !(Test-Path -LiteralPath $archive -PathType Leaf)) {
                            throw 'Could not package the Harness plugin.'
                        }
                        Invoke-PetNative -Executable $dsh -ArgumentList @(
                            'plugin', '--profile', $profile, 'add', ('file:' + $archive)
                        )
                        Write-Host "Restart DeepSeek Harness profile '$profile' to load the plugin."
                    } catch {
                        $registrationProblems.Add("DeepSeek Harness ($profile)")
                        Write-Warning "Harness registration failed for '$profile'. Resolve the CLI error and rerun with -DshProfile '$profile'."
                    }
                }
            } else {
                $registrationProblems.Add('DeepSeek Harness')
                Write-Warning 'DeepSeek Harness CLI was not found. Provide its bundled dsh.cmd path with -DshExecutable.'
            }
        }
        if ($Configure) {
            Invoke-PetNative -Executable $petPython -ArgumentList ($runtimeArgs + @('configure'))
        }
        if ($Start) {
            Invoke-PetNative -Executable $petPython -ArgumentList ($runtimeArgs + @('start'))
        }
    }
} finally {
    Pop-Location
}
if ($registrationProblems.Count -ne 0) {
    throw ('Desktop pet runtime initialized. Pending host registration: ' + ($registrationProblems -join ', '))
}
