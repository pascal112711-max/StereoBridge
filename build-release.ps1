<#
.SYNOPSIS
    Builds the Windows release: release\StereoBridge-v<version>-windows-x64.zip (+ .sha256).

.DESCRIPTION
    1. Uses the project's .venv (created when missing) and installs requirements-build.txt (PyInstaller).
    2. Runs the unit tests (skip with -SkipTests).
    3. Builds a single-file StereoBridge.exe with PyInstaller (web page, icon and version info embedded).
    4. Smoke-tests the executable: --version, then a short --demo4 run checking /health and the web page.
    5. Packs the exe, launchers, usage notes, LICENSE and third-party licences into the zip.

    -Desktop additionally builds the installer of the Windows desktop client (client\src-tauri):
    release\StereoBridge-Desktop-v<version>-windows-x64-setup.exe (+ .sha256). The installer carries the
    StereoBridge.exe built in step 3 as the client's audio service, so nothing else has to be installed.
    This needs Node.js 20+ with pnpm, and Rust; the front end (web\) is rebuilt first, so the page inside
    StereoBridge.exe and the one in the desktop client are the same build.

.EXAMPLE
    .\build-release.ps1
.EXAMPLE
    .\build-release.ps1 -SkipTests
.EXAMPLE
    .\build-release.ps1 -Desktop
#>
param([switch]$SkipTests, [switch]$Desktop)

. (Join-Path $PSScriptRoot 'scripts\Common.ps1')
$root = $script:ProjectRoot
$client = Join-Path $root 'client'
$tauri = Join-Path $client 'src-tauri'

if ($Desktop) {
    # Ask for the desktop toolchain before the long steps, not after them.
    foreach ($tool in 'pnpm', 'cargo', 'rustc') {
        if (-not (Get-Command $tool -ErrorAction SilentlyContinue)) {
            Write-SB "-Desktop needs $tool on PATH: install Node.js 20+ with pnpm, and Rust (https://rustup.rs)." 'Red'
            exit 1
        }
    }
}

try { $py = Initialize-StereoPython } catch { Write-SB $_.Exception.Message 'Red'; exit 1 }

& $py -B -c 'import PyInstaller' *> $null
if ($LASTEXITCODE -ne 0) {
    Write-SB 'Installing build dependencies from requirements-build.txt ...'
    & $py -m pip install -r (Join-Path $root 'requirements-build.txt')
    if ($LASTEXITCODE -ne 0) { Write-SB 'pip install failed.' 'Red'; exit 1 }
}

$version = (& $py -B (Join-Path $root 'scripts\release.py') version).Trim()
Write-SB "Building StereoBridge $version" 'Cyan'

if ($Desktop) {
    $clientVersion = (Get-Content -Raw -Encoding UTF8 (Join-Path $tauri 'tauri.conf.json') | ConvertFrom-Json).version
    if ($clientVersion -ne $version) {
        Write-SB "client\src-tauri\tauri.conf.json is version $clientVersion, server.py is $version." 'Red'; exit 1
    }
    Write-SB 'Rebuilding the front end (client -> web) ...'
    & pnpm --dir $client install --frozen-lockfile
    if ($LASTEXITCODE -ne 0) { Write-SB 'pnpm install failed.' 'Red'; exit 1 }
    & pnpm --dir $client build
    if ($LASTEXITCODE -ne 0) { Write-SB 'Building the front end failed.' 'Red'; exit 1 }
}

if (-not $SkipTests) {
    & (Join-Path $root 'run-tests.ps1')
    if ($LASTEXITCODE -ne 0) { Write-SB 'Tests failed - release not built.' 'Red'; exit 1 }
}

$build = Join-Path $root 'build'
$dist = Join-Path $root 'dist'
foreach ($d in $build, $dist) { if (Test-Path $d) { Remove-Item $d -Recurse -Force } }
New-Item -ItemType Directory -Force $build | Out-Null
$versionFile = Join-Path $build 'version-info.txt'
& $py -B (Join-Path $root 'scripts\release.py') version-info $versionFile

Push-Location $root
try {
    & $py -m PyInstaller --noconfirm --clean --onefile --console --name StereoBridge `
        --icon (Join-Path $root 'packaging\windows\StereoBridge.ico') `
        --version-file $versionFile `
        --add-data "$(Join-Path $root 'web');web" `
        --collect-data soundcard `
        --collect-submodules winrt `
        --hidden-import winrt.windows.media.control --hidden-import winrt.windows.storage.streams `
        --hidden-import winrt.windows.foundation --hidden-import winrt.windows.foundation.collections `
        --distpath $dist --workpath (Join-Path $build 'work') --specpath $build `
        (Join-Path $root 'server.py')
    if ($LASTEXITCODE -ne 0) { Write-SB 'PyInstaller failed.' 'Red'; exit 1 }
} finally { Pop-Location }

$exe = Join-Path $dist 'StereoBridge.exe'

# ---- smoke test: the packaged program starts, serves the page and produces audio packets ----
$reported = (& $exe --version 2>&1 | Out-String).Trim()
if ($reported -ne "StereoBridge $version") { Write-SB "Unexpected --version output: $reported" 'Red'; exit 1 }
$port = 18799
$proc = Start-Process -FilePath $exe -ArgumentList '--demo4', '--host', '127.0.0.1', '--port', $port, '--no-persist' `
    -PassThru -WindowStyle Hidden
$ok = $false
try {
    for ($i = 0; $i -lt 40 -and -not $ok; $i++) {
        Start-Sleep -Milliseconds 500
        try {
            $h = Invoke-RestMethod "http://127.0.0.1:$port/health" -TimeoutSec 2
            $page = Invoke-WebRequest "http://127.0.0.1:$port/" -UseBasicParsing -TimeoutSec 2
            $ok = $h.ok -and $h.version -eq $version -and $h.packets_captured -gt 0 -and $page.Content -match 'StereoBridge'
        } catch { }
    }
} finally {
    Get-CimInstance Win32_Process -Filter "Name = 'StereoBridge.exe'" | Where-Object { $_.ExecutablePath -eq $exe } |
        ForEach-Object { Stop-Process -Id $_.ProcessId -Force -ErrorAction SilentlyContinue }
}
if (-not $ok) { Write-SB 'Smoke test failed: the packaged server did not answer /health and /.' 'Red'; exit 1 }
Write-SB 'Smoke test passed (--version, /health, web page, audio packets).' 'Green'

& $py -B (Join-Path $root 'scripts\release.py') package $exe (Join-Path $root 'release')
if ($LASTEXITCODE -ne 0) { exit 1 }

# ---- desktop client: its installer carries the executable built and smoke-tested above ----
if ($Desktop) {
    # Tauri bundles a program it starts ("externalBin") from <name>-<target triple>.exe and installs it
    # next to the client as <name>.exe, where the client looks for its service (find_server in main.rs).
    $triple = "$(& rustc -vV | Where-Object { $_ -like 'host: *' })" -replace '^host:\s*', ''
    if (-not $triple) { Write-SB 'Could not read the target triple from rustc -vV.' 'Red'; exit 1 }
    $binaries = Join-Path $tauri 'binaries'
    New-Item -ItemType Directory -Force $binaries | Out-Null
    Copy-Item -LiteralPath $exe -Destination (Join-Path $binaries "stereobridge-server-$triple.exe") -Force

    # Rust keeps the full path of every source file in the program (for its panic messages), and the
    # crates are stored under the user's profile: without this the installer would name its builder.
    $rustFlags = @()
    if ($env:RUSTFLAGS) { $rustFlags += $env:RUSTFLAGS -split '\s+' | Where-Object { $_ } }
    foreach ($dir in $env:USERPROFILE, $env:CARGO_HOME, $env:RUSTUP_HOME, $root) {
        if ($dir) { $rustFlags += "--remap-path-prefix=$($dir.TrimEnd('\'))=." }
    }
    $env:CARGO_ENCODED_RUSTFLAGS = $rustFlags -join [string][char]0x1f

    Write-SB 'Building the desktop client installer (the first Rust build takes several minutes) ...'
    & pnpm --dir $client desktop:build --config (Join-Path $tauri 'tauri.bundle.conf.json')
    if ($LASTEXITCODE -ne 0) { Write-SB 'Building the desktop client failed.' 'Red'; exit 1 }

    $setup = Get-ChildItem -Path (Join-Path $tauri 'target\release\bundle\nsis') -Filter "*_${version}_*-setup.exe" -ErrorAction SilentlyContinue |
        Sort-Object LastWriteTime -Descending | Select-Object -First 1
    if (-not $setup) { Write-SB 'The desktop client was built, but no NSIS installer was found.' 'Red'; exit 1 }
    $installer = Join-Path $root "release\StereoBridge-Desktop-v$version-windows-x64-setup.exe"
    Copy-Item -LiteralPath $setup.FullName -Destination $installer -Force
    $digest = (Get-FileHash -LiteralPath $installer -Algorithm SHA256).Hash.ToLower()
    $name = Split-Path -Leaf $installer
    [IO.File]::WriteAllText("$installer.sha256", "$digest  $name`n")
    Write-Host $installer
    Write-Host "SHA-256 $digest"
    Write-Host ('size {0:N1} MB' -f ((Get-Item -LiteralPath $installer).Length / 1e6))
}
Write-SB "Release ready in $(Join-Path $root 'release')" 'Green'
