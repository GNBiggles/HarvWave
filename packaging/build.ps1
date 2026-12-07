# Build the HarvWave desktop app and its Windows installer, end to end.
#
#   powershell -ExecutionPolicy Bypass -File packaging\build.ps1
#
# Produces dist\HarvWave\HarvWave.exe (the app folder) and
# dist\installer\HarvWave-<version>-Setup.exe (the installer).
$ErrorActionPreference = "Stop"
Set-Location (Join-Path $PSScriptRoot "..")

$python = ".\.venv\Scripts\python.exe"
if (-not (Test-Path $python)) {
    throw "No .venv here. Create one with: py -m venv .venv"
}

Write-Host "==> build tools" -ForegroundColor Cyan
& $python -m pip install --quiet --upgrade pywebview pyinstaller pillow

Write-Host "==> icon" -ForegroundColor Cyan
& $python packaging\make_icon.py

Write-Host "==> app (this copies ~460 MB of ffmpeg, so give it a minute)" -ForegroundColor Cyan
& .\.venv\Scripts\pyinstaller.exe packaging\harvwave.spec --noconfirm --distpath dist --workpath build

# winget installs Inno Setup under the user's profile rather than Program
# Files, so look in both before giving up.
$iscc = @(
    "$env:LOCALAPPDATA\Programs\Inno Setup 6\ISCC.exe",
    "${env:ProgramFiles(x86)}\Inno Setup 6\ISCC.exe",
    "$env:ProgramFiles\Inno Setup 6\ISCC.exe"
) | Where-Object { Test-Path $_ } | Select-Object -First 1

if (-not $iscc) {
    Write-Host ""
    Write-Host "The app is built, but Inno Setup is missing, so there is no installer." -ForegroundColor Yellow
    Write-Host "Install it with:  winget install JRSoftware.InnoSetup"
    Write-Host "then run this script again."
    exit 1
}

Write-Host "==> installer (solid LZMA2 over 460 MB; this is the slow part)" -ForegroundColor Cyan
& $iscc packaging\installer.iss

Write-Host ""
Write-Host "Done." -ForegroundColor Green
Get-ChildItem dist\installer\*.exe | ForEach-Object {
    "{0}  ({1:N0} MB)" -f $_.FullName, ($_.Length / 1MB)
}
