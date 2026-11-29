param([string]$SdkRoot = $env:ANDROID_HOME, [string]$JdkRoot)
$ErrorActionPreference = 'Stop'
if (-not $SdkRoot) { $SdkRoot = Join-Path $env:LOCALAPPDATA 'Android\Sdk' }
if (-not $JdkRoot) {
    foreach ($candidate in @($env:JAVA_HOME,'C:\Program Files\Android\Android Studio\jbr','C:\Program Files\Android\Android Studio\jre')) {
        if ($candidate -and (Test-Path -LiteralPath (Join-Path $candidate 'bin\javac.exe'))) { $JdkRoot=$candidate;break }
    }
}
if (-not $JdkRoot) { throw 'JDK required; pass -JdkRoot.' }
$bt = Join-Path $SdkRoot 'build-tools\34.0.0'
$dexTools = $bt
$platform = Join-Path $SdkRoot 'platforms\android-34\android.jar'
$env:JAVA_HOME = $JdkRoot
$env:PATH = (Join-Path $JdkRoot 'bin') + [IO.Path]::PathSeparator + $env:PATH
$javaVersion = (& (Join-Path $JdkRoot 'bin\java.exe') -version 2>&1 | Out-String)
if ($javaVersion -match 'version "1\.8\.') { $dexTools = Join-Path $SdkRoot 'build-tools\30.0.3' }
$stage = Join-Path $PSScriptRoot ('build\' + (Get-Date -Format 'yyyyMMdd-HHmmss-fff'))
$output = Join-Path $PSScriptRoot 'build\outputs'
New-Item -ItemType Directory -Force -Path $stage,$output,(Join-Path $stage 'classes'),(Join-Path $stage 'dex'),(Join-Path $stage 'package\lib\arm64-v8a'),(Join-Path $stage 'package\assets') | Out-Null
function Checked([string]$Executable, [string[]]$Arguments) {
    & $Executable @Arguments | ForEach-Object { Write-Host $_ }
    if ($LASTEXITCODE -ne 0) { throw "Command failed: $Executable ($LASTEXITCODE)" }
}
$libraries = @((Join-Path $PSScriptRoot 'build\opencv\classes.jar'),(Join-Path $PSScriptRoot 'build\onnxruntime\classes.jar'))
foreach ($lib in $libraries) { if (-not (Test-Path -LiteralPath $lib)) { throw 'Run prepare.py first.' } }
$sources = @(Get-ChildItem -LiteralPath (Join-Path $PSScriptRoot 'src') -Recurse -Filter '*.java' -File | ForEach-Object FullName)
Checked (Join-Path $JdkRoot 'bin\javac.exe') (@('-encoding','UTF-8','-source','8','-target','8','-Xlint:-options','-bootclasspath',((Join-Path $bt 'core-lambda-stubs.jar')+';'+$platform),'-classpath',($platform+';'+($libraries -join ';')),'-d',(Join-Path $stage 'classes'))+$sources)
Checked (Join-Path $JdkRoot 'bin\jar.exe') @('cf',(Join-Path $stage 'classes.jar'),'-C',(Join-Path $stage 'classes'),'.')
Checked (Join-Path $dexTools 'd8.bat') (@('--min-api','26','--lib',$platform,'--output',(Join-Path $stage 'dex'),(Join-Path $stage 'classes.jar'))+$libraries)
Checked (Join-Path $bt 'aapt2.exe') @('link','-o',(Join-Path $stage 'unsigned.apk'),'-I',$platform,'--manifest',(Join-Path $PSScriptRoot 'AndroidManifest.xml'),'--debug-mode','--min-sdk-version','26','--target-sdk-version','33')
Copy-Item -Path (Join-Path $PSScriptRoot 'build\opencv\jni\arm64-v8a\*.so'),(Join-Path $PSScriptRoot 'build\onnxruntime\jni\arm64-v8a\*.so') -Destination (Join-Path $stage 'package\lib\arm64-v8a') -Force
Copy-Item -Path (Join-Path $PSScriptRoot 'build\assets\*') -Destination (Join-Path $stage 'package\assets')
Checked (Join-Path $JdkRoot 'bin\jar.exe') @('uf',(Join-Path $stage 'unsigned.apk'),'-C',(Join-Path $stage 'dex'),'classes.dex','-C',(Join-Path $stage 'package'),'.')
Checked (Join-Path $bt 'zipalign.exe') @('-f','4',(Join-Path $stage 'unsigned.apk'),(Join-Path $stage 'aligned.apk'))
$key=Join-Path $PSScriptRoot 'build\debug.keystore'
if (-not (Test-Path -LiteralPath $key)) { Checked (Join-Path $JdkRoot 'bin\keytool.exe') @('-genkeypair','-keystore',$key,'-storepass','android','-keypass','android','-alias','androiddebugkey','-keyalg','RSA','-keysize','2048','-validity','10000','-dname','CN=Monica Vision Benchmark','-noprompt') }
$apk=Join-Path $output 'monica-vision-benchmark-debug.apk'
Checked (Join-Path $bt 'apksigner.bat') @('sign','--ks',$key,'--ks-pass','pass:android','--key-pass','pass:android','--ks-key-alias','androiddebugkey','--out',$apk,(Join-Path $stage 'aligned.apk'))
Checked (Join-Path $bt 'apksigner.bat') @('verify','--verbose',$apk)
Write-Host "Built: $apk"
