# One-shot setup for Windows (PowerShell). Safe to re-run.
$ErrorActionPreference = "Stop"
Set-Location (Join-Path $PSScriptRoot "..")

Write-Host "HarvWave setup"

if (-not (Get-Command python -ErrorAction SilentlyContinue)) {
    Write-Error "Python 3.10+ is required. Install it from python.org, ticking 'Add python.exe to PATH'."
}

if (-not (Get-Command ffmpeg -ErrorAction SilentlyContinue)) {
    Write-Host ""
    Write-Host "ffmpeg is missing. HarvWave cannot convert audio without it." -ForegroundColor Yellow
    Write-Host "Install it with:  winget install Gyan.FFmpeg"
    Write-Host "Then close and reopen PowerShell so the PATH refreshes."
    $reply = Read-Host "Carry on anyway? [y/N]"
    if ($reply -notmatch '^[Yy]$') { exit 1 }
}

python -m venv .venv
& .\.venv\Scripts\pip.exe install --quiet --upgrade pip
& .\.venv\Scripts\pip.exe install --quiet -e .

Write-Host ""
Write-Host "Done. Start HarvWave with:" -ForegroundColor Green
Write-Host "   .\scripts\harvwave.cmd"
