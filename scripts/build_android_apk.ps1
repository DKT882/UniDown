# Build Android APK (release) with Flutter + Chaquopy (yt-dlp & gallery-dl)
$ErrorActionPreference = "Stop"

$Root = Split-Path -Parent $PSScriptRoot
$MobileDir = Join-Path $Root "mobile"

if (-not $env:JAVA_HOME) {
    $Jdk17 = "C:\Program Files\Microsoft\jdk-17.0.19.10-hotspot"
    if (Test-Path $Jdk17) {
        $env:JAVA_HOME = $Jdk17
    }
}

if (-not $env:ANDROID_HOME) {
    $SdkPath = "E:\commandlinetools-win-14742923_latest\cmdline-tools"
    if (Test-Path $SdkPath) {
        $env:ANDROID_HOME = $SdkPath
    }
}

Set-Location $MobileDir
flutter build apk --release --target-platform android-arm64,android-x64
if ($LASTEXITCODE -ne 0) {
    exit $LASTEXITCODE
}
Write-Host "APK built at: $MobileDir\build\app\outputs\flutter-apk\app-release.apk"

