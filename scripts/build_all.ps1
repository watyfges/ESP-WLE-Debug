param(
    [switch]$SkipInstall,
    [switch]$NoClean
)

$ErrorActionPreference = 'Stop'
$Root = Split-Path -Parent $PSScriptRoot
Set-Location $Root
$ClientDir = Join-Path $Root 'pc-client'
$DistDir = Join-Path $Root 'dist'
$WorkDir = Join-Path $Root 'build\pyinstaller-client'
$AssetDir = Join-Path $ClientDir 'wle_client\assets'
$DriverBuild = Join-Path $Root 'keil-driver\build\CMSIS_DAP.dll'

Write-Host '=== ESP-WLE-Debug Python Client Build ===' -ForegroundColor Cyan
$Python = if (Test-Path (Join-Path $Root '.venv\Scripts\python.exe')) {
    Join-Path $Root '.venv\Scripts\python.exe'
} else {
    'python'
}

if (-not $SkipInstall) {
    Write-Host '[1/4] Installing Python build dependencies...' -ForegroundColor Yellow
    & $Python -m pip install -r (Join-Path $ClientDir 'requirements-dev.txt')
    if ($LASTEXITCODE -ne 0) { throw 'pip install failed' }
}

if (-not (Test-Path $DriverBuild)) {
    throw "Missing 32-bit Keil bridge driver: $DriverBuild. Build keil-driver first or restore the prebuilt DLL."
}
New-Item -ItemType Directory -Force $AssetDir, $DistDir, $WorkDir | Out-Null
Write-Host '[2/4] Refreshing application icon and bundled Keil driver asset...' -ForegroundColor Yellow
& $Python (Join-Path $ClientDir 'tools\generate_assets.py')
if ($LASTEXITCODE -ne 0) { throw 'Asset generation failed' }

Write-Host '[3/4] Building single-file Windows client with PyInstaller...' -ForegroundColor Yellow
$PyArgs = @('-m', 'PyInstaller', '--noconfirm', (Join-Path $ClientDir 'ESP-WLE-Client.spec'),
    '--distpath', $DistDir, '--workpath', $WorkDir)
if (-not $NoClean) { $PyArgs += '--clean' }
& $Python @PyArgs
if ($LASTEXITCODE -ne 0) { throw 'PyInstaller build failed' }

$ExePath = Join-Path $DistDir 'ESP-WLE-Client.exe'
if (-not (Test-Path $ExePath)) { throw "Build did not produce $ExePath" }

Write-Host '[4/4] Verifying the packaged exe and packaging ESP32-S3 firmware...' -ForegroundColor Yellow
$Report = Join-Path $env:TEMP ("wle_build_smoke_{0}.json" -f ([guid]::NewGuid().ToString('N')))
Remove-Item $Report -ErrorAction SilentlyContinue
$Proc = Start-Process -FilePath $ExePath -ArgumentList @('--smoke-test', $Report) -PassThru -Wait
if ($Proc.ExitCode -ne 0) { throw "Packaged exe smoke test failed (exit code $($Proc.ExitCode))" }
if (-not (Test-Path $Report)) { throw 'Packaged exe did not write its smoke report' }
$Smoke = Get-Content -LiteralPath $Report -Raw -Encoding UTF8 | ConvertFrom-Json
Remove-Item $Report -ErrorAction SilentlyContinue
if (-not $Smoke.ok -or $Smoke.pages -ne 7 -or $Smoke.driver_bytes -lt 1024) {
    throw "Packaged exe smoke report is invalid: $($Smoke | ConvertTo-Json -Compress)"
}

$FirmwareDist = Join-Path $DistDir 'firmware-esp32s3'
New-Item -ItemType Directory -Force $FirmwareDist | Out-Null
$FirmwareBuild = Join-Path $Root 'firmware-esp32s3\build'
if (Test-Path $FirmwareBuild) {
    Get-ChildItem -Path $FirmwareBuild -Filter '*.bin' -File | ForEach-Object {
        Copy-Item -LiteralPath $_.FullName -Destination $FirmwareDist -Force
    }
    $BootApp0 = Get-ChildItem -Path $FirmwareBuild -Filter 'boot_app0.bin' -File -Recurse |
        Select-Object -First 1
    if ($BootApp0) {
        Copy-Item -LiteralPath $BootApp0.FullName -Destination $FirmwareDist -Force
    }
}
$FlashBat = Join-Path $Root 'flash_esp32s3.bat'
if (Test-Path $FlashBat) {
    Copy-Item -LiteralPath $FlashBat -Destination $DistDir -Force
}

$Firmware8266Dist = Join-Path $DistDir 'firmware-esp8266'
$Firmware8266Build = Join-Path $Root 'firmware-esp8266\.pio\build'
if (Test-Path $Firmware8266Build) {
    New-Item -ItemType Directory -Force $Firmware8266Dist | Out-Null
    foreach ($EnvName in @('esp01_1m', 'esp01', 'esp12e')) {
        $Bin = Join-Path $Firmware8266Build "$EnvName\firmware.bin"
        if (Test-Path $Bin) {
            Copy-Item -LiteralPath $Bin -Destination (Join-Path $Firmware8266Dist "firmware-$EnvName.bin") -Force
        }
    }
}
$FlashBat8266 = Join-Path $Root 'flash_esp8266.bat'
if (Test-Path $FlashBat8266) {
    Copy-Item -LiteralPath $FlashBat8266 -Destination $DistDir -Force
}

$ExeInfo = Get-Item $ExePath
Write-Host ("SUCCESS: {0} ({1:N1} MB) - {2} pages, bundled Keil driver {3} bytes" -f
    $ExeInfo.FullName, ($ExeInfo.Length / 1MB), $Smoke.pages, $Smoke.driver_bytes) -ForegroundColor Green
