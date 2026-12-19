$ErrorActionPreference = "Stop"

$projectRoot = (Resolve-Path (Join-Path $PSScriptRoot "..\..")).Path
Set-Location $projectRoot

if (-not (Test-Path -LiteralPath ".env")) {
    throw "Missing $projectRoot\.env"
}

$python = Join-Path $projectRoot ".venv\Scripts\python.exe"
if (-not (Test-Path -LiteralPath $python)) {
    throw "No Windows virtual-environment Python was found"
}

# /health/ready checks the configured model provider and its actual URL.

& $python -X utf8 main.py
