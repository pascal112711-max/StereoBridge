<#
.SYNOPSIS
  Builds the Android app's debug APK into release\StereoBridge-Android-v<version>-debug.apk.
  构建安卓 App 的 debug APK，输出到 release\StereoBridge-Android-v<版本>-debug.apk。

.DESCRIPTION
  Needs a JDK 17-25 and the Android SDK (run setup-android-tools.ps1 once).  The first build downloads
  Gradle and the Android Gradle plugin (a few hundred MB, into %USERPROFILE%\.gradle).
  Gradle's build output goes to %LOCALAPPDATA%\StereoBridge\android-build, not into the repository: the
  repository usually sits in OneDrive, which would otherwise sync every build.  A project path with
  non-ASCII characters (e.g. ...\声音\...) is reached through a temporary drive letter (subst), because
  parts of the Android build tools cannot handle such paths on Windows.

.EXAMPLE
  .\android\build-android.ps1
.EXAMPLE
  .\android\build-android.ps1 -Task assembleRelease      # unsigned release APK
#>
param(
    [string]$SdkRoot = $(if ($env:ANDROID_HOME) { $env:ANDROID_HOME } else { Join-Path $env:LOCALAPPDATA 'Android\Sdk' }),
    [string]$Task = 'assembleDebug'
)
$ErrorActionPreference = 'Stop'
. (Join-Path $PSScriptRoot 'android-common.ps1')

$env:JAVA_HOME = Find-Jdk
if (-not (Test-Path (Join-Path $SdkRoot 'platforms\android-36'))) {
    throw @"
没有找到 Android SDK（$SdkRoot）。先运行一次 / Android SDK not found ($SdkRoot). Run once:
  .\android\setup-android-tools.ps1
"@
}
$env:ANDROID_HOME = $SdkRoot
$out = Join-Path $env:LOCALAPPDATA 'StereoBridge\android-build'
$env:SB_ANDROID_BUILD_DIR = $out
Write-Host "JDK: $env:JAVA_HOME"
Write-Host "Android SDK: $SdkRoot"

$project = $PSScriptRoot
$drive = $null
if ($project -match '[^\x00-\x7F]') {
    $used = (Get-PSDrive -PSProvider FileSystem).Name
    $letter = @('S','T','U','V','W','X','Y','Z','R','Q','P') | Where-Object { $used -notcontains $_ } | Select-Object -First 1
    if (-not $letter) { throw 'No free drive letter for subst' }
    subst "${letter}:" "$project" | Out-Null
    if ($LASTEXITCODE -ne 0) { throw "subst ${letter}: failed" }
    $drive = "${letter}:"
    $project = "${letter}:\"
    Write-Host "项目路径含中文，临时映射为 / Project path is not ASCII; building it as $project"
}
try {
    Push-Location $project
    try {
        # javac and Gradle write notes to stderr, which PowerShell 5.1 would turn into terminating errors
        $ErrorActionPreference = 'Continue'
        $gradleArgs = @('--no-daemon', '--project-cache-dir', "$out\.gradle") + ($Task -split '\s+')
        & .\gradlew.bat @gradleArgs 2>&1 | ForEach-Object { "$_" } | Out-Host
        $code = $LASTEXITCODE
        $ErrorActionPreference = 'Stop'
        if ($code -ne 0) { throw "Gradle failed ($code)" }
    } finally {
        Pop-Location
    }
} finally {
    if ($drive) { subst $drive /D | Out-Null }
}

$kind = if ($Task -match 'Release') { 'release' } else { 'debug' }
$apk = Get-ChildItem (Join-Path $out "app\outputs\apk\$kind") -Filter '*.apk' -ErrorAction SilentlyContinue |
       Sort-Object LastWriteTime -Descending | Select-Object -First 1
if (-not $apk) { throw "No APK under $out\app\outputs\apk\$kind" }
$version = (Select-String -Path (Join-Path $PSScriptRoot 'app\build.gradle') -Pattern "versionName = '([^']+)'").Matches[0].Groups[1].Value
$release = Join-Path (Split-Path $PSScriptRoot) 'release'
New-Item -ItemType Directory -Force $release | Out-Null
$dest = Join-Path $release "StereoBridge-Android-v$version-$kind.apk"
Copy-Item $apk.FullName $dest -Force
Write-Host ''
Write-Host "APK: $dest ($([math]::Round($apk.Length / 1MB, 1)) MB)"
