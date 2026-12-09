# Development environment setup for Windows PowerShell
$ErrorActionPreference = "Stop"

$Root = Split-Path -Parent $PSScriptRoot
Set-Location $Root

py -3.12 -m venv .venv
.\.venv\Scripts\python.exe -m pip install --upgrade pip
.\.venv\Scripts\pip.exe install -e ".[dev]"

Write-Host "Development environment ready. Launch with: .\.venv\Scripts\python.exe -m universal_downloader"

