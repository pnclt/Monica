param(
    [string]$SdkRoot = $env:ANDROID_HOME,
    [string]$JdkRoot,
    [switch]$IncludeTests
)
$ErrorActionPreference = 'Stop'
$projectRoot = $PSScriptRoot
if (-not $SdkRoot) { $SdkRoot = Join-Path $env:LOCALAPPDATA 'Android\Sdk' }
if (-not $JdkRoot) {
    foreach ($candidate in @($env:JAVA_HOME, 'C:\Program Files\Android\Android Studio\jbr', 'C:\Program Files\Android\Android Studio\jre')) {
        if ($candidate -and (Test-Path -LiteralPath (Join-Path $candidate 'bin\javac.exe'))) {
            $version = (& (Join-Path $candidate 'bin\javac.exe') -version 2>&1 | Out-String)
            if ($version -match 'javac (\d+)' -and [int]$Matches[1] -ge 11) { $JdkRoot = $candidate; break }
        }
    }
}
if (-not $JdkRoot -or -not (Test-Path -LiteralPath (Join-Path $JdkRoot 'bin\javac.exe'))) {
    throw 'JDK 11+ required. Pass -JdkRoot or set JAVA_HOME.'
}
$platform = Join-Path $SdkRoot 'platforms\android-34\android.jar'
$buildTools = Join-Path $SdkRoot 'build-tools\34.0.0'
if (-not (Test-Path -LiteralPath $platform) -or -not (Test-Path -LiteralPath $buildTools)) {
    throw 'Install Android SDK Platform 34 and Build Tools 34.0.0, then retry.'
}
$env:JAVA_HOME = $JdkRoot
$env:PATH = (Join-Path $JdkRoot 'bin') + [IO.Path]::PathSeparator + $env:PATH
$stage = Join-Path $projectRoot ('build\' + (Get-Date -Format 'yyyyMMdd-HHmmss-fff'))
$outputDir = Join-Path $projectRoot 'build\outputs'
New-Item -ItemType Directory -Force -Path $stage,$outputDir | Out-Null

function Invoke-Checked {
    param([string]$Executable, [string[]]$Arguments)
    & $Executable @Arguments | ForEach-Object { Write-Host $_ }
    if ($LASTEXITCODE -ne 0) { throw "Command failed ($LASTEXITCODE): $Executable" }
}

$key = Join-Path $projectRoot 'build\debug.keystore'
if (-not (Test-Path -LiteralPath $key)) {
    Invoke-Checked (Join-Path $JdkRoot 'bin\keytool.exe') @('-genkeypair', '-keystore', $key,
        '-storepass', 'android', '-keypass', 'android', '-alias', 'androiddebugkey', '-keyalg', 'RSA',
        '-keysize', '2048', '-validity', '10000', '-dname', 'CN=Android Debug,O=Monica,C=CN', '-noprompt')
}

function Build-Apk {
    param([string]$Name, [string]$Manifest, [string]$SourceDirectory, [string]$ResourceDirectory,
          [string]$ExtraClasspath, [string]$OutputName)
    $part = Join-Path $stage $Name
    $classes = Join-Path $part 'classes'
    $dex = Join-Path $part 'dex'
    New-Item -ItemType Directory -Force -Path $part,$classes,$dex | Out-Null
    $classpath = $platform
    if ($ExtraClasspath) { $classpath += [IO.Path]::PathSeparator + $ExtraClasspath }
    $sources = @(Get-ChildItem -LiteralPath $SourceDirectory -Recurse -Filter '*.java' -File | ForEach-Object FullName)
    $compileArgs = @('-J-Duser.language=en', '-J-Dfile.encoding=UTF-8', '-encoding', 'UTF-8', '-source', '8', '-target', '8', '-Xlint:-options',
        '-bootclasspath', ((Join-Path $buildTools 'core-lambda-stubs.jar') + [IO.Path]::PathSeparator + $platform),
        '-classpath', $classpath, '-d', $classes) + $sources
    Invoke-Checked (Join-Path $JdkRoot 'bin\javac.exe') $compileArgs
    $jar = Join-Path $part 'classes.jar'
    Invoke-Checked (Join-Path $JdkRoot 'bin\jar.exe') @('cf', $jar, '-C', $classes, '.')
    $dexArgs = @('--min-api', '26', '--lib', $platform, '--output', $dex)
    if ($ExtraClasspath) { $dexArgs += @('--classpath', $ExtraClasspath) }
    $dexArgs += $jar
    Invoke-Checked (Join-Path $buildTools 'd8.bat') $dexArgs
    $unsigned = Join-Path $part 'unsigned.apk'
    # AGP gets the package from namespace/applicationId. aapt2's standalone entry requires it in XML.
    [xml]$manifestXml = Get-Content -LiteralPath $Manifest -Raw
    if (-not $manifestXml.DocumentElement.GetAttribute('package')) {
        $manifestXml.DocumentElement.SetAttribute('package', 'com.monica.notificationlogger')
    }
    $linkedManifest = Join-Path $part 'AndroidManifest.xml'
    $manifestXml.Save($linkedManifest)
    $linkArgs = @('link', '-o', $unsigned, '-I', $platform, '--manifest', $linkedManifest, '--debug-mode',
        '--min-sdk-version', '26', '--target-sdk-version', '34', '--version-code', '2', '--version-name', '0.2.0')
    if ($ResourceDirectory) {
        $resources = Join-Path $part 'resources.zip'
        Invoke-Checked (Join-Path $buildTools 'aapt2.exe') @('compile', '--dir', $ResourceDirectory, '-o', $resources)
        $linkArgs += $resources
    }
    Invoke-Checked (Join-Path $buildTools 'aapt2.exe') $linkArgs
    Invoke-Checked (Join-Path $JdkRoot 'bin\jar.exe') @('uf', $unsigned, '-C', $dex, 'classes.dex')
    $aligned = Join-Path $part 'aligned.apk'
    Invoke-Checked (Join-Path $buildTools 'zipalign.exe') @('-f', '4', $unsigned, $aligned)
    $output = Join-Path $outputDir $OutputName
    Invoke-Checked (Join-Path $buildTools 'apksigner.bat') @('sign', '--ks', $key, '--ks-pass', 'pass:android',
        '--key-pass', 'pass:android', '--ks-key-alias', 'androiddebugkey', '--out', $output, $aligned)
    Invoke-Checked (Join-Path $buildTools 'apksigner.bat') @('verify', '--verbose', $output)
    Write-Host "Built: $output"
    return $jar
}

$appJar = Build-Apk 'app' (Join-Path $projectRoot 'app\src\main\AndroidManifest.xml') `
    (Join-Path $projectRoot 'app\src\main\java') (Join-Path $projectRoot 'app\src\main\res') '' `
    'monica-notification-logger-debug.apk'
if ($IncludeTests) {
    Build-Apk 'tests' (Join-Path $projectRoot 'tests\AndroidManifest.xml') `
        (Join-Path $projectRoot 'tests\java') '' $appJar 'monica-notification-logger-tests.apk' | Out-Null
}
