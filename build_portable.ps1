$ErrorActionPreference = 'Stop'

$Root = Split-Path -Parent $MyInvocation.MyCommand.Path
Set-Location $Root

$Version = (Get-Content (Join-Path $Root 'VERSION') -Raw).Trim().TrimStart('v')
Write-Host "Building Basalt Manager v$Version (portable win64 exe)..."

$BuildVenv = Join-Path $Root '.build-venv'
$BuildPython = Join-Path $BuildVenv 'Scripts\python.exe'
$BuildPip = Join-Path $BuildVenv 'Scripts\pip.exe'
$PyInstaller = Join-Path $BuildVenv 'Scripts\pyinstaller.exe'

if (-not (Test-Path $BuildPython)) {
    $SysPy = (Get-Command python -ErrorAction Stop).Source
    Write-Host "Creating isolated build venv with $SysPy ..."
    & $SysPy -m venv $BuildVenv
    if ($LASTEXITCODE -ne 0) { throw "Failed to create .build-venv" }
}

if (-not (Test-Path $PyInstaller)) {
    Write-Host "Installing PyInstaller into .build-venv ..."
    & $BuildPip install --upgrade pyinstaller
    if ($LASTEXITCODE -ne 0) { throw "Failed to install pyinstaller" }
}

Write-Host "Generating version_info.txt ..."
& $BuildPython (Join-Path $Root 'version_info.py')
if ($LASTEXITCODE -ne 0) { throw "version_info.py failed" }

Write-Host "Running PyInstaller ..."
& $PyInstaller --clean --noconfirm (Join-Path $Root 'BasaltManager.spec')
if ($LASTEXITCODE -ne 0) { throw "PyInstaller build failed" }

$ExeName = "BasaltManager-v$Version-win64-portable.exe"
$ExePath = Join-Path $Root "dist\$ExeName"
if (-not (Test-Path $ExePath)) { throw "Expected executable not found: $ExePath" }

$Hash = (Get-FileHash -Path $ExePath -Algorithm SHA256).Hash.ToLower()
$SumLine = "$Hash  $ExeName"
Set-Content -Path (Join-Path $Root 'dist\SHA256SUMS.txt') -Value $SumLine -Encoding ascii

$SizeMB = [math]::Round((Get-Item $ExePath).Length / 1MB, 2)
Write-Host ""
Write-Host "Build complete!"
Write-Host "  EXE:    $ExePath ($SizeMB MB)"
Write-Host "  SHA256: $Hash"
