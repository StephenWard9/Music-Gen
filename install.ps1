<#
.SYNOPSIS
    Installs Music Curator for the current Windows user. No administrator rights are needed.
.PARAMETER SkipSignIn
    Do not run the YouTube Music sign-in. Run setup_auth.py later.
.PARAMETER SkipClaude
    Do not add the server to Claude Desktop's settings.
.PARAMETER ChatGPT
    Also add the server to the ChatGPT desktop app.
.PARAMETER Uninstall
    Remove the server from Claude Desktop's settings. Your data stays until you run delete_data.py.
#>
[CmdletBinding()]
param(
    [switch]$SkipSignIn,
    [switch]$SkipClaude,
    [switch]$ChatGPT,
    [switch]$Uninstall
)

$ErrorActionPreference = 'Stop'
Set-Location -LiteralPath $PSScriptRoot
$python = Join-Path $PSScriptRoot '.venv\Scripts\python.exe'

function Write-Step([string]$Text) { Write-Host "`n== $Text" -ForegroundColor Cyan }

function Find-Uv {
    $command = Get-Command uv -ErrorAction SilentlyContinue
    if ($command) { return $command.Source }
    $places = @(
        (Join-Path $env:USERPROFILE '.local\bin\uv.exe'),
        (Join-Path $env:LOCALAPPDATA 'Microsoft\WinGet\Links\uv.exe')
    )
    foreach ($place in $places) { if (Test-Path -LiteralPath $place) { return $place } }
    return $null
}

if ($Uninstall) {
    if (-not (Test-Path -LiteralPath $python)) { throw 'Music Curator is not installed in this folder.' }
    & $python -m music_curator.claude_config --remove
    Write-Host "`nRemoved from Claude Desktop. To erase your sign-in and history as well, run:"
    Write-Host '  .venv\Scripts\python.exe delete_data.py'
    Write-Host 'Then delete this folder.'
    exit $LASTEXITCODE
}

Write-Step 'Checking for uv (installs Python and the exact library versions)'
$uv = Find-Uv
if (-not $uv) {
    if (Get-Command winget -ErrorAction SilentlyContinue) {
        winget install --id astral-sh.uv --exact --source winget --accept-package-agreements --accept-source-agreements
        $uv = Find-Uv
    }
    if (-not $uv) {
        # The publisher's own installer: https://docs.astral.sh/uv/getting-started/installation/
        powershell -NoProfile -ExecutionPolicy Bypass -Command 'irm https://astral.sh/uv/install.ps1 | iex'
        $uv = Find-Uv
    }
    if (-not $uv) { throw 'uv could not be installed. See docs\TROUBLESHOOTING.md.' }
}
Write-Host "Using $uv"

Write-Step 'Installing Music Curator'
& $uv sync --frozen --no-dev --compile-bytecode --python 3.12
if ($LASTEXITCODE -ne 0) {
    throw 'Installation failed. If Claude Desktop is running, quit it from the system tray and try again.'
}

Write-Step 'Preparing your settings'
$data = $env:MUSIC_CURATOR_HOME
if (-not $data) { $data = Join-Path $env:USERPROFILE '.music-curator' }
New-Item -ItemType Directory -Force -Path $data | Out-Null
$config = Join-Path $data 'config.toml'
if (Test-Path -LiteralPath $config) {
    Write-Host "Keeping your existing settings in $config"
} else {
    Copy-Item -LiteralPath (Join-Path $PSScriptRoot 'config.example.toml') -Destination $config
    Write-Host "Created $config"
}

$signedIn = $false
if (-not $SkipSignIn) {
    if (-not (Test-Path -LiteralPath (Join-Path $data 'auth.json')) -and -not (Test-Path -LiteralPath (Join-Path $data 'oauth.json'))) {
        & $python setup_auth.py
    }
    Write-Step 'Testing the connection to YouTube Music'
    & $python test_connection.py
    $signedIn = ($LASTEXITCODE -eq 0)
}

$claudeFailed = $false
if (-not $SkipClaude) {
    Write-Step 'Adding Music Curator to Claude Desktop'
    & $python -m music_curator.claude_config
    $claudeFailed = ($LASTEXITCODE -ne 0)
}

if ($ChatGPT) {
    Write-Step 'Adding Music Curator to the ChatGPT desktop app'
    & $python -m music_curator.chatgpt_config
}

Write-Step 'Finished'
if (-not $SkipSignIn -and -not $signedIn) {
    Write-Host 'YouTube Music is not connected yet. Run this when you are ready:' -ForegroundColor Yellow
    Write-Host '  .venv\Scripts\python.exe setup_auth.py'
}
if ($claudeFailed) {
    Write-Host 'Claude Desktop was not set up automatically. README.md shows how to add it by hand.' -ForegroundColor Yellow
}
Write-Host 'Quit Claude Desktop completely (right-click its icon by the clock, then Quit) and open it again.'
Write-Host 'Wait a minute for the tools to load, start a NEW chat, and ask:'
Write-Host '  "Use the music-curator tools to analyse my YouTube Music account."' -ForegroundColor Green
exit 0
