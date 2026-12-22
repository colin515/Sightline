#Requires -Version 5.1
<#
.SYNOPSIS
    Sightline Automated Windows Runtime Bootstrapper.
    Installs & configures Ollama, 8 GB VRAM optimization env vars, qwen3.5:9b,
    CPU-only Parakeet TDT 0.6B v3 ONNX speech model, and verifies via `Sightline.exe doctor --json`.
#>
[CmdletBinding()]
param(
    [string]$InstallDir = "$env:LOCALAPPDATA\Sightline",
    [string]$ModelName = "qwen3.5:9b",
    [switch]$SkipOllamaInstall,
    [switch]$SkipModelPull,
    [switch]$SkipSttDownload,
    [switch]$Quiet
)

# Inno can inherit PSModulePath from PowerShell 7, whose Security module
# conflicts with the Windows PowerShell 5.1 type definitions. Use inbox modules only.
$env:PSModulePath = Join-Path $PSHOME "Modules"
$ErrorActionPreference = "Stop"
Import-Module Microsoft.PowerShell.Security -ErrorAction Stop
Import-Module Microsoft.PowerShell.Utility -ErrorAction Stop
$reportPath = Join-Path $InstallDir "install-doctor.json"
if (Test-Path $reportPath) { Remove-Item -LiteralPath $reportPath -Force }
$failedSteps = @()
$offlineCheck = $SkipOllamaInstall -and $SkipModelPull -and $SkipSttDownload
$ProgressPreference = "SilentlyContinue"
if (-not $offlineCheck) { Start-Transcript -Path (Join-Path $InstallDir "runtime-setup.log") -Force | Out-Null }

function Write-Step {
    param([int]$Step, [int]$Total, [string]$Message)
    Write-Host ""
    Write-Host "[$Step/$Total] $Message" -ForegroundColor Cyan
}

function Write-Ok {
    param([string]$Message)
    Write-Host "  [OK] $Message" -ForegroundColor Green
}

function Write-Warn {
    param([string]$Message)
    Write-Host "  [WARN] $Message" -ForegroundColor Yellow
}

function Invoke-DownloadWithRetry {
    param(
        [string]$Url,
        [string]$Destination,
        [int]$MaxRetries = 3,
        [string]$ExpectedSha256 = ""
    )
    $parent = Split-Path -Parent $Destination
    if ($parent -and -not (Test-Path $parent)) {
        New-Item -ItemType Directory -Path $parent -Force | Out-Null
    }
    $finalPath = $Destination
    $Destination = "$finalPath.partial"
    for ($attempt = 1; $attempt -le $MaxRetries; $attempt++) {
        try {
            Write-Host "  Downloading $(Split-Path -Leaf $Destination) (attempt $attempt/$MaxRetries)..."
            if (Get-Command curl.exe -ErrorAction SilentlyContinue) {
                & curl.exe -fL --retry 3 --retry-delay 2 -C - -o $Destination $Url
                if ($LASTEXITCODE -ne 0) {
                    $code = $LASTEXITCODE
                    if ($code -in 22,33,36) { Remove-Item $Destination -Force -ErrorAction SilentlyContinue }
                    throw "curl exited with code $code"
                }
            } else {
                Invoke-WebRequest -Uri $Url -OutFile $Destination -UseBasicParsing
            }
            if (-not (Test-Path $Destination) -or (Get-Item $Destination).Length -lt 16) {
                throw "Downloaded file is missing or unexpectedly empty."
            }
            if ($ExpectedSha256) {
                $actual = (Get-FileHash -Path $Destination -Algorithm SHA256).Hash.ToLower()
                if ($actual -ne $ExpectedSha256.ToLower()) {
                    Remove-Item -Path $Destination -Force -ErrorAction SilentlyContinue
                    throw "SHA256 mismatch: expected $ExpectedSha256, got $actual"
                }
            }
            Move-Item -LiteralPath $Destination -Destination $finalPath -Force
            return $true
        } catch {
            Write-Warn "Download failed on attempt ${attempt}: $_"
            Start-Sleep -Seconds (3 * $attempt)
        }
    }
    return $false
}

function Find-OllamaExe {
    $cmd = Get-Command ollama.exe -ErrorAction SilentlyContinue
    if ($cmd) { return $cmd.Source }
    $candidates = @(
        "$env:LOCALAPPDATA\Programs\Ollama\ollama.exe",
        "$env:ProgramFiles\Ollama\ollama.exe"
    )
    foreach ($c in $candidates) {
        if (Test-Path $c) { return $c }
    }
    return $null
}

$TotalSteps = 6
Write-Host "============================================================" -ForegroundColor Cyan
Write-Host "  Sightline Automated Local AI Runtime Setup (Windows 10/11)" -ForegroundColor Cyan
Write-Host "============================================================" -ForegroundColor Cyan

# ------------------------------------------------------------------
# Step 1: Detect NVIDIA GPU, VRAM, and Disk Space
# ------------------------------------------------------------------
Write-Step 1 $TotalSteps "Checking NVIDIA GPU, VRAM, and Disk Space"
$gpuDetected = $false
if (Get-Command nvidia-smi.exe -ErrorAction SilentlyContinue) {
    try {
        $gpuOut = (& nvidia-smi.exe --query-gpu=name,memory.total --format=csv,noheader,nounits | Select-Object -First 1).Trim()
        if ($gpuOut) {
            Write-Ok "Detected NVIDIA GPU: $gpuOut MB VRAM"
            $gpuDetected = $true
        }
    } catch { Write-Warn "Hardware or port query failed: $_" }
}
if (-not $gpuDetected) {
    try {
        $gpus = Get-CimInstance Win32_VideoController | Select-Object -ExpandProperty Name
        Write-Warn "nvidia-smi not found. Detected display adapter(s): $($gpus -join ', ')"
    } catch {
        Write-Warn "Could not query GPU via WMI."
    }
}

try {
    $driveLetter = (Split-Path -Qualifier $InstallDir).TrimEnd(':')
    $drive = Get-PSDrive -Name $driveLetter -ErrorAction Stop
    $freeGb = [math]::Round($drive.Free / 1GB, 1)
    if ($freeGb -lt 10.0) {
        Write-Warn "Low disk space on ${driveLetter}: (${freeGb} GB free; ~10 GB recommended for qwen3.5:9b + Parakeet V3)."
    } else {
        Write-Ok "Disk space on ${driveLetter}: ${freeGb} GB available."
    }
} catch {
    Write-Warn "Could not check free disk space."
}

# ------------------------------------------------------------------
# Step 2: Check / Install Ollama for Windows
# ------------------------------------------------------------------
Write-Step 2 $TotalSteps "Checking / Installing Ollama for Windows"
$ollamaExe = Find-OllamaExe
if ($ollamaExe) {
    Write-Ok "Ollama already installed: $ollamaExe"
} elseif (-not $SkipOllamaInstall) {
    $ollamaInstaller = Join-Path $env:TEMP "OllamaSetup.exe"
    $downloaded = Invoke-DownloadWithRetry -Url "https://ollama.com/download/OllamaSetup.exe" -Destination $ollamaInstaller
    if ($downloaded) {
        $signature = Get-AuthenticodeSignature -FilePath $ollamaInstaller
        if ($signature.Status -ne 'Valid' -or $signature.SignerCertificate.Subject -notmatch 'Ollama') {
            throw "Unexpected Ollama installer signature ($($signature.Status), $($signature.SignerCertificate.Subject)). Installation stopped."
        }
        Write-Host "  Installing Ollama silently..."
        $proc = Start-Process -FilePath $ollamaInstaller -ArgumentList "/VERYSILENT", "/NORESTART" -PassThru
        if (-not $proc.WaitForExit(300000)) { throw "Ollama installer timed out" }
        Remove-Item -Path $ollamaInstaller -Force -ErrorAction SilentlyContinue
        if ($proc.ExitCode -ne 0) {
            $failedSteps += "Ollama installer returned"
            Write-Warn "Ollama installer returned exit code $($proc.ExitCode)."
        }
        $ollamaExe = Find-OllamaExe
        if ($ollamaExe) {
            Write-Ok "Ollama installed at $ollamaExe"
        } else {
            $failedSteps += "Ollama binary not detected"
            Write-Warn "Ollama binary not detected on PATH yet; you may need to restart your session."
        }
    } else {
        $failedSteps += "Could not download OllamaSetup"
        Write-Warn "Could not download OllamaSetup.exe (check internet connection)."
    }
} else {
    Write-Warn "Skipping Ollama installation (-SkipOllamaInstall)."
}

# ------------------------------------------------------------------
# Step 3: Configure 8 GB VRAM Optimization Environment Variables
# ------------------------------------------------------------------
Write-Step 3 $TotalSteps "Configuring 8 GB VRAM Optimization Environment Variables"
$envVars = @{
    "OLLAMA_KV_CACHE_TYPE"     = "q4_0"
    "OLLAMA_NUM_PARALLEL"      = "1"
    "OLLAMA_MAX_LOADED_MODELS" = "1"
}
foreach ($kvp in $envVars.GetEnumerator()) {
    if (-not $offlineCheck) { [Environment]::SetEnvironmentVariable($kvp.Key, $kvp.Value, "User") }
    Set-Item -Path "Env:$($kvp.Key)" -Value $kvp.Value
    Write-Ok "Set $($kvp.Key)=$($kvp.Value)"
}

# Restart Ollama service cleanly so the 8 GB VRAM variables take effect immediately
if ($ollamaExe -and -not $offlineCheck) {
    Write-Host "  Restarting Ollama service with new VRAM environment variables..."
    Get-Process -Name "ollama", "ollama app" -ErrorAction SilentlyContinue | Stop-Process -Force -ErrorAction SilentlyContinue
    Start-Sleep -Seconds 2
    Start-Process -FilePath $ollamaExe -ArgumentList "serve" -WindowStyle Hidden
    $ready = $false
    for ($i = 0; $i -lt 20; $i++) {
        try {
            $resp = Invoke-RestMethod -Uri "http://127.0.0.1:11434/api/tags" -TimeoutSec 2
            if ($resp) { $ready = $true; break }
        } catch {
            Start-Sleep -Milliseconds 500
        }
    }
    if ($ready) {
        Write-Ok "Ollama service is running at http://127.0.0.1:11434"
    } else {
        $failedSteps += "Ollama service did not respond"
        Write-Warn "Ollama service did not respond within 10s; checking TCP port 11434..."
        try {
            $listeners = Get-NetTCPConnection -LocalPort 11434 -State Listen -ErrorAction SilentlyContinue
            if ($listeners) {
                $pids = ($listeners | Select-Object -ExpandProperty OwningProcess -Unique) -join ", "
                Write-Warn "Port 11434 is currently held by PID(s): $pids. Stop conflicting process or restart Ollama."
            }
        } catch { Write-Warn "Hardware or port query failed: $_" }
    }
}

# ------------------------------------------------------------------
# Step 4: Pull Local Multimodal Model (qwen3.5:9b) with Resumable Retry
# ------------------------------------------------------------------
Write-Step 4 $TotalSteps "Pulling Local Multimodal LLM ($ModelName)"
if ($SkipModelPull) {
    Write-Warn "Skipping model pull (-SkipModelPull)."
} elseif ($ollamaExe) {
    $pulled = $false
    for ($attempt = 1; $attempt -le 3; $attempt++) {
        Write-Host "  Running: ollama pull $ModelName (attempt $attempt/3)..."
        & $ollamaExe pull $ModelName
        if ($LASTEXITCODE -eq 0) {
            $pulled = $true
            break
        }
        Write-Warn "ollama pull exited with $LASTEXITCODE; retrying in 5s (Ollama resumes partial layers)..."
        Start-Sleep -Seconds 5
    }
    if ($pulled) {
        Write-Ok "Model $ModelName ready inside Ollama!"
    } else {
        $failedSteps += "Could not finish pulling"
        Write-Warn "Could not finish pulling $ModelName right now. Sightline's first-run screen will let you retry."
    }
} else {
    $failedSteps += "Skipping $ModelName pull because"
    Write-Warn "Skipping $ModelName pull because Ollama is not installed."
}

# ------------------------------------------------------------------
# Step 5: Download CPU-Only Parakeet TDT 0.6B v3 ONNX Speech Model (Pinned SHA-256)
# ------------------------------------------------------------------
Write-Step 5 $TotalSteps "Downloading CPU-Only Parakeet TDT 0.6B v3 ONNX Speech Model"
$dataRoot = if ($env:LOCALAPPDATA) { Join-Path $env:LOCALAPPDATA "Sightline" } else { $InstallDir }
$sttDir = Join-Path $dataRoot "models\stt\parakeet-tdt-0.6b-v3"
if ($SkipSttDownload) {
    Write-Warn "Skipping Parakeet V3 download (-SkipSttDownload)."
} else {
    $hfRev = "2b137ccbd5ba5421c1e1391a227af0ab94a9beb5"
    $hfBase = "https://huggingface.co/istupakov/parakeet-tdt-0.6b-v3-onnx/resolve/$hfRev"
    $sttFiles = @(
        @{ Name = "encoder-model.int8.onnx";       Sha256 = "e8d4ad9e39f32d3fa75d7b688bd125fb9e4e471f84ef633254d8407982c80642" },
        @{ Name = "decoder_joint-model.int8.onnx"; Sha256 = "d72f8bc415771d70a03ce0bc5cb4d585ea1affb38d6c8177b44552915e5863b6" },
        @{ Name = "vocab.txt";                     Sha256 = "d58544679ea4bc6ac563d1f545eb7d474bd6cfa467f0a6e2c1dc1c7d37e3c35d" },
        @{ Name = "config.json";                   Sha256 = "eaab520009b972fb278a2ecdadb80661031aac7d14cda8b23b6a89eefe1ddd1c" }
    )
    $allOk = $true
    foreach ($entry in $sttFiles) {
        $file = $entry.Name
        $sha = $entry.Sha256
        $dest = Join-Path $sttDir $file
        if (Test-Path $dest) {
            $existingHash = (Get-FileHash -Path $dest -Algorithm SHA256).Hash.ToLower()
            if ($existingHash -eq $sha) {
                Write-Ok "Verified existing $file (SHA-256 match)"
                continue
            }
            Remove-Item -Path $dest -Force -ErrorAction SilentlyContinue
        }
        $ok = Invoke-DownloadWithRetry -Url "$hfBase/$file" -Destination $dest -ExpectedSha256 $sha
        if (-not $ok) {
            $allOk = $false
            $failedSteps += "Failed to download $file"
            Write-Warn "Failed to download $file (Sightline will automatically fall back to faster-whisper CPU or retry on launch)."
        } else {
            Write-Ok "Downloaded & SHA-256 verified $file"
        }
    }
    if ($allOk) {
        Write-Ok "Parakeet TDT 0.6B v3 ONNX (CPU int8) verified in $sttDir"
    }
}

# ------------------------------------------------------------------
# Step 6: Run Final Verification (`SightlineCLI.exe doctor --json`)
# ------------------------------------------------------------------
Write-Step 6 $TotalSteps "Running Sightline Post-Install Diagnostics"
$sightlineCli = Join-Path $InstallDir "SightlineCLI.exe"
if (-not (Test-Path $sightlineCli)) {
    $sightlineCli = Join-Path $InstallDir "Sightline.exe"
}
if (Test-Path $sightlineCli) {
    try {
        $doctorArgs = @("doctor", "--json")
        if ($SkipOllamaInstall -and $SkipModelPull) {
            $doctorArgs += "--offline"
        }
        $jsonLines = & $sightlineCli @doctorArgs
        $doctorExit = $LASTEXITCODE
        $jsonText = ($jsonLines -join "`n").Trim()
        if (-not $jsonText) { throw "Empty doctor response" }
        if ($jsonText) {
            $utf8NoBom = New-Object System.Text.UTF8Encoding($false)
            [System.IO.File]::WriteAllText($reportPath, $jsonText, $utf8NoBom)
            $report = $jsonText | ConvertFrom-Json
            if ($doctorExit -ne 0 -or -not $report.checks) { throw "Doctor failed. See $reportPath" }
            Write-Ok "Valid diagnostic report written to $reportPath"
        }
    } catch {
        $failedSteps += "Doctor"
        Write-Warn "Sightline doctor reported warnings (see first-run screen): $_"
    }
} else {
    $failedSteps += "Sightline executable not found"
    Write-Warn "Sightline executable not found in $InstallDir"
}

Write-Host ""
if ($failedSteps.Count) {
    Write-Warn ("Setup incomplete. Retry from Diagnostics. " + ($failedSteps -join ", "))
    exit 1
}
Write-Host "Sightline runtime setup complete!" -ForegroundColor Green
exit 0
