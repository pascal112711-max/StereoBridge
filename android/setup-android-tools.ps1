<#
.SYNOPSIS
  Installs what building the Android app needs on Windows: the Android SDK command-line tools and the
  SDK packages (platform 36, build tools, platform tools).  A JDK (17-25) must already be installed.
  安装构建安卓 App 所需的 Android SDK（命令行工具、Android 36 平台、构建工具）。需要先装好 JDK 17–25。

.DESCRIPTION
  Downloads from Google (dl.google.com) only, about 270 MB, into -SdkRoot (default: the folder Android
  Studio uses, %LOCALAPPDATA%\Android\Sdk).  Using the SDK means accepting its terms
  (https://developer.android.com/studio/terms): the script asks first, unless -AcceptLicenses is given
  (then running it that way is your acceptance).
  Gradle itself is not installed here: android\gradlew.bat downloads it on the first build.

.EXAMPLE
  .\android\setup-android-tools.ps1
.EXAMPLE
  .\android\setup-android-tools.ps1 -SdkRoot D:\Android\Sdk -AcceptLicenses
#>
param(
    [string]$SdkRoot = $(if ($env:ANDROID_HOME) { $env:ANDROID_HOME } else { Join-Path $env:LOCALAPPDATA 'Android\Sdk' }),
    [switch]$AcceptLicenses
)
$ErrorActionPreference = 'Stop'
. (Join-Path $PSScriptRoot 'android-common.ps1')

$CmdlineZip  = 'commandlinetools-win-17093898_latest.zip'
$CmdlineSha1 = '967ec3b35648fec8bb5720e2745b04073767a1ce'     # from https://dl.google.com/android/repository/repository2-3.xml
$Packages    = @('platform-tools', 'platforms;android-36', 'build-tools;36.1.0')

$jdk = Find-Jdk
Write-Host "JDK: $jdk"
$env:JAVA_HOME = $jdk

$sdkmanager = Join-Path $SdkRoot 'cmdline-tools\latest\bin\sdkmanager.bat'
if (-not (Test-Path $sdkmanager)) {
    Write-Host "下载 Android SDK 命令行工具（约 142 MB）/ Downloading the Android SDK command-line tools (about 142 MB)..."
    $tmp = Join-Path ([IO.Path]::GetTempPath()) ('sb-android-' + [Guid]::NewGuid().ToString('N'))
    New-Item -ItemType Directory -Force $tmp | Out-Null
    try {
        $zip = Join-Path $tmp $CmdlineZip
        $ProgressPreference = 'SilentlyContinue'      # Invoke-WebRequest is very slow with a progress bar
        Invoke-WebRequest -Uri "https://dl.google.com/android/repository/$CmdlineZip" -OutFile $zip -UseBasicParsing
        $sha1 = (Get-FileHash $zip -Algorithm SHA1).Hash.ToLowerInvariant()
        if ($sha1 -ne $CmdlineSha1) { throw "下载的文件校验失败 / checksum mismatch: $sha1" }
        Expand-Archive $zip -DestinationPath $tmp -Force
        $dest = Join-Path $SdkRoot 'cmdline-tools\latest'
        New-Item -ItemType Directory -Force (Split-Path $dest) | Out-Null
        if (Test-Path $dest) { Remove-Item -Recurse -Force $dest }
        Move-Item (Join-Path $tmp 'cmdline-tools') $dest
    } finally {
        Remove-Item -Recurse -Force $tmp -ErrorAction SilentlyContinue
    }
}
Write-Host "Android SDK: $SdkRoot"

# Since command-line tools 24 (2026) sdkmanager.bat hands over to the new "Android CLI" (android.exe),
# which shows the SDK terms on its first run and no longer asks for licences one by one
# (--licenses is then a no-op).  It writes notices to stderr, which PowerShell 5.1 would treat as an
# error: run it through cmd and judge by the exit code only.
function Invoke-SdkManager([string[]]$Arguments) {
    $quoted = ($Arguments | ForEach-Object { '"' + $_ + '"' }) -join ' '
    $ErrorActionPreference = 'Continue'
    cmd /c "`"$sdkmanager`" --sdk_root=`"$SdkRoot`" $quoted 2>&1" | Out-Host
    if ($LASTEXITCODE -ne 0) { throw "sdkmanager $($Arguments -join ' ') failed ($LASTEXITCODE)" }
}

if ($AcceptLicenses) {
    # older command-line tools still ask per licence; answer yes to each
    $ErrorActionPreference = 'Continue'
    $yes = (1..20 | ForEach-Object { 'y' }) -join "`n"
    $yes | cmd /c "`"$sdkmanager`" --sdk_root=`"$SdkRoot`" --licenses 2>&1" | Out-Host
    $ErrorActionPreference = 'Stop'
} else {
    Write-Host ''
    Write-Host '使用 Android SDK 即表示接受其许可协议：https://developer.android.com/studio/terms'
    Write-Host 'Using the Android SDK means accepting its terms: https://developer.android.com/studio/terms'
    if ((Read-Host '继续吗？Continue? [y/N]') -notmatch '^(y|yes|是)$') { throw '已取消 / cancelled' }
}

Write-Host "安装 / Installing: $($Packages -join ', ') (about 125 MB)..."
Invoke-SdkManager $Packages

Write-Host ''
Write-Host '完成。构建 debug APK / Done. To build the debug APK:'
$hint = '  .\android\build-android.ps1'
if ($SdkRoot -ne (Join-Path $env:LOCALAPPDATA 'Android\Sdk')) { $hint += " -SdkRoot '$SdkRoot'" }
Write-Host $hint
