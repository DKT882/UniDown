# Build standalone Windows application using PyInstaller
$ErrorActionPreference = "Stop"

$Root = Split-Path -Parent $PSScriptRoot
Set-Location $Root

if (-not (Test-Path ".venv\Scripts\pyinstaller.exe")) {
    Write-Error "PyInstaller not found in .venv. Run scripts\setup_dev.ps1 first."
}

.\.venv\Scripts\pyinstaller.exe --noconfirm --clean scripts\universal_downloader.spec
Write-Host "Build complete: $Root\dist\UniversalDownloader\UniversalDownloader.exe"

