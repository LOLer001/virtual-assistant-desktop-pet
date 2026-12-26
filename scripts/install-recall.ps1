[CmdletBinding()]
param(
    [ValidateSet('codex','deepseekharness')]
    [string] $Target = 'deepseekharness'
)

$ErrorActionPreference = 'Stop'
if ($env:OS -ne 'Windows_NT' -or !$env:LOCALAPPDATA) {
    throw 'The recall shortcut requires Windows.'
}
$root = (Resolve-Path -LiteralPath (Join-Path $PSScriptRoot '..')).ProviderPath
$app = Join-Path $env:LOCALAPPDATA 'VirtualAssistantDesktopPet'
$launcher = Join-Path $app '.venv\Scripts\pythonw.exe'
$python = Join-Path $app '.venv\Scripts\python.exe'
if (!(Test-Path -LiteralPath $launcher -PathType Leaf) -or !(Test-Path -LiteralPath $python -PathType Leaf)) {
    throw 'Run scripts\install.ps1 for the selected assistant first.'
}
$menu = [Environment]::GetFolderPath([Environment+SpecialFolder]::Programs)
if (!$menu -or !(Test-Path -LiteralPath $menu -PathType Container)) {
    throw 'Current-user Start menu not available.'
}
$title = if ($Target -eq 'deepseekharness') { '找回大肥鱼' } else { '找回白龙' }
$path = Join-Path $menu ($title + '.lnk')
$description = 'Virtual Assistant Desktop Pet - Recall ' + $Target
$shell = New-Object -ComObject WScript.Shell
$shortcut = $shell.CreateShortcut($path)
if ((Test-Path -LiteralPath $path) -and $shortcut.Description -ne $description) {
    throw 'A different shortcut already has this name. Kept it unchanged.'
}
$icon = Join-Path (Join-Path $app $Target) 'pet-recall.ico'
Push-Location -LiteralPath $root
try {
    & $python -B -c 'from desktop_pet.settings import home_for,write_bytes;from desktop_pet.journal_icon import favicon;import sys;h=home_for(sys.argv[1]);h.mkdir(parents=True,exist_ok=True);write_bytes(h/sys.argv[2],favicon(sys.argv[1]))' $Target 'pet-recall.ico'
    if ($LASTEXITCODE -ne 0) { throw 'Could not generate the pet shortcut icon.' }
} finally {
    Pop-Location
}
$shortcut.TargetPath = $launcher
$shortcut.Arguments = '-B -m desktop_pet --host ' + $Target + ' recall'
$shortcut.WorkingDirectory = $root
$shortcut.IconLocation = $icon + ',0'
$shortcut.Description = $description
$shortcut.Save()
Write-Host "Start menu shortcut installed for $title"
