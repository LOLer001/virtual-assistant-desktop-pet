[CmdletBinding()]
param(
    [Parameter(Position = 0)]
    [ValidateSet('status', 'check', 'prepare', 'activate', 'resume', 'qq-login', 'bilibili-login', 'return-local', 'journal', 'upgrade', 'rollback')]
    [string] $Action = 'status',
    [ValidateSet('deepseekharness', 'codex')]
    [string] $Assistant = 'deepseekharness',
    [string] $Target,
    [string] $Gateway,
    [switch] $WithHistory
)

$ErrorActionPreference = 'Stop'
$root = (Resolve-Path -LiteralPath (Join-Path $PSScriptRoot '..')).Path
$python = Join-Path $env:LOCALAPPDATA 'VirtualAssistantDesktopPet\.venv\Scripts\python.exe'
if (!(Test-Path -LiteralPath $python -PathType Leaf)) {
    throw 'Run scripts\install.ps1 for the selected desktop pet first.'
}
if ($WithHistory -and $Action -ne 'activate') {
    throw 'WithHistory is only valid with activate.'
}
if ($Action -ne 'prepare' -and ($Target -or $Gateway)) {
    throw 'Target and Gateway are only valid with prepare.'
}
$module = 'desktop_pet.cloud'
$arguments = @('--host', $Assistant, $Action)
if ($Action -eq 'prepare') {
    if (!$Target -or !$Gateway) { throw 'Prepare requires -Target and -Gateway.' }
    $arguments += @('--target', $Target, '--gateway', $Gateway)
} elseif ($Action -eq 'activate' -and $WithHistory) {
    $arguments += '--with-history'
} elseif ($Action -in @('qq-login', 'journal')) {
    $module = 'desktop_pet'
    if ($Action -eq 'journal') { $arguments[2] = 'panel' }
}
Push-Location -LiteralPath $root
try {
    & $python -B -X utf8 -m $module @arguments
    if ($LASTEXITCODE -ne 0) { throw "Desktop pet operation failed ($LASTEXITCODE)." }
} finally {
    Pop-Location
}
