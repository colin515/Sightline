#Requires -Version 5.1
<#
.SYNOPSIS
    Single-command local Windows build script for SightlineSetup.exe.
#>
[CmdletBinding()]
param(
    [switch]$SkipSmokeTest
)

$ErrorActionPreference = "Stop"
$RepoRoot = Resolve-Path (Join-Path $PSScriptRoot "..")
Push-Location $RepoRoot

try {
    Write-Host "[1/4] Generating Windows multi-resolution icon..." -ForegroundColor Cyan
    python installer/generate_icon.py
    if ($LASTEXITCODE -ne 0) { throw "generate_icon.py failed with exit code $LASTEXITCODE" }

    Write-Host "[2/4] Packaging self-contained Sightline.exe with PyInstaller..." -ForegroundColor Cyan
    python -m PyInstaller --noconfirm --clean installer/sightline.spec
    if ($LASTEXITCODE -ne 0) { throw "PyInstaller failed with exit code $LASTEXITCODE" }

    $exePath = Join-Path $RepoRoot "dist\Sightline\Sightline.exe"
    $cliPath = Join-Path $RepoRoot "dist\Sightline\SightlineCLI.exe"
    if (-not (Test-Path $exePath) -or -not (Test-Path $cliPath)) {
        throw "PyInstaller failed to produce Sightline.exe and SightlineCLI.exe"
    }

    if (-not $SkipSmokeTest) {
        Write-Host "[3/4] Running smoke tests on built SightlineCLI.exe..." -ForegroundColor Cyan
        & $cliPath --version
        if ($LASTEXITCODE -ne 0) { throw "SightlineCLI.exe --version failed" }
        & $cliPath doctor --offline --json
        if ($LASTEXITCODE -ne 0) { throw "SightlineCLI.exe doctor --offline failed" }
        & $cliPath simulate --headless
        if ($LASTEXITCODE -ne 0) { throw "SightlineCLI.exe simulate --headless failed" }
    }

    Write-Host "[4/4] Compiling single installer SightlineSetup.exe with Inno Setup..." -ForegroundColor Cyan
    $iscc = Get-Command iscc.exe -ErrorAction SilentlyContinue | Select-Object -ExpandProperty Source
    if (-not $iscc) {
        $candidates = @(
            "${env:ProgramFiles(x86)}\Inno Setup 6\ISCC.exe",
            "$env:ProgramFiles\Inno Setup 6\ISCC.exe"
        )
        $iscc = $candidates | Where-Object { Test-Path $_ } | Select-Object -First 1
    }
    if (-not $iscc) {
        throw "Inno Setup 6 (ISCC.exe) not found. Install via `winget install JRSoftware.InnoSetup` or `choco install innosetup`."
    }

    & $iscc "installer\SightlineSetup.iss"
    if ($LASTEXITCODE -ne 0) { throw "ISCC.exe exited with $LASTEXITCODE" }

    $setupExe = Join-Path $RepoRoot "installer\output\SightlineSetup.exe"
    if (-not (Test-Path $setupExe)) {
        throw "Expected installer not found at $setupExe"
    }
    $sizeMb = [math]::Round((Get-Item $setupExe).Length / 1MB, 1)
    $hash = (Get-FileHash $setupExe -Algorithm SHA256).Hash
    $sumsPath = Join-Path $RepoRoot "installer\output\SHA256SUMS.txt"
    "$hash  SightlineSetup.exe" | Out-File -FilePath $sumsPath -Encoding ascii
    Write-Host "SUCCESS: Built $setupExe (${sizeMb} MB) | SHA256: $hash" -ForegroundColor Green
} finally {
    Pop-Location
}
