# Shared by setup-android-tools.ps1 and build-android.ps1.

function Get-JavaMajor([string]$javaHome) {
    $java = Join-Path $javaHome 'bin\java.exe'
    if (-not (Test-Path $java)) { return 0 }
    $release = Join-Path $javaHome 'release'
    if (Test-Path $release) {
        $line = Select-String -Path $release -Pattern '^JAVA_VERSION="(\d+)' | Select-Object -First 1
        if ($line) { return [int]$line.Matches[0].Groups[1].Value }
    }
    return 0
}

# A JDK that Gradle 9 and the Android Gradle plugin run on: 17 to 25.  JAVA_HOME first, then the usual folders.
function Find-Jdk {
    $candidates = @()
    if ($env:JAVA_HOME) { $candidates += $env:JAVA_HOME }
    foreach ($root in @("$env:ProgramFiles\Eclipse Adoptium", "$env:ProgramFiles\Java", "$env:ProgramFiles\Microsoft",
                        "$env:ProgramFiles\Android\Android Studio", "$env:ProgramFiles\Zulu", "$env:LOCALAPPDATA\Programs")) {
        if (Test-Path $root) {
            $candidates += Get-ChildItem $root -Directory -ErrorAction SilentlyContinue | ForEach-Object { $_.FullName }
            $candidates += Join-Path $root 'jbr'          # the JDK inside Android Studio
        }
    }
    $best = $null; $bestMajor = 0
    foreach ($c in $candidates | Select-Object -Unique) {
        $m = Get-JavaMajor $c
        if ($m -ge 17 -and $m -le 25 -and $m -gt $bestMajor) { $best = $c; $bestMajor = $m }
    }
    if (-not $best) {
        throw @'
找不到 JDK 17–25。请安装 Eclipse Temurin 21 或 25（https://adoptium.net），或设置 JAVA_HOME。
No JDK 17-25 found. Install Eclipse Temurin 21 or 25 (https://adoptium.net) or set JAVA_HOME:
  winget install EclipseAdoptium.Temurin.21.JDK
'@
    }
    return (Resolve-Path $best).Path
}
