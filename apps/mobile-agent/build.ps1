param([string]$SdkRoot = $env:ANDROID_HOME, [string]$JdkRoot, [switch]$Debug)
$ErrorActionPreference = 'Stop'
if (-not $SdkRoot) { $SdkRoot = Join-Path $env:LOCALAPPDATA 'Android\Sdk' }
if (-not $JdkRoot) {
    foreach ($candidate in @($env:JAVA_HOME,'C:\Program Files\Android\Android Studio\jbr','C:\Program Files\Android\Android Studio\jre')) {
        if ($candidate -and (Test-Path -LiteralPath (Join-Path $candidate 'bin\javac.exe'))) {
            $version=(& (Join-Path $candidate 'bin\javac.exe') -version 2>&1 | Out-String)
            if ($version -match 'javac (\d+)' -and [int]$Matches[1] -ge 11) { $JdkRoot=$candidate; break }
        }
    }
}
if (-not $JdkRoot) { throw 'JDK 11+ required.' }
$platform=Join-Path $SdkRoot 'platforms\android-34\android.jar'
$bt=Join-Path $SdkRoot 'build-tools\34.0.0'
if (-not (Test-Path -LiteralPath $platform) -or -not (Test-Path -LiteralPath $bt)) { throw 'Android Platform 34 and Build Tools 34.0.0 required.' }
$env:JAVA_HOME=$JdkRoot
$env:PATH=(Join-Path $JdkRoot 'bin')+[IO.Path]::PathSeparator+$env:PATH
$stage=Join-Path $PSScriptRoot ('build\'+(Get-Date -Format 'yyyyMMdd-HHmmss-fff'))
$output=Join-Path $PSScriptRoot 'build\outputs'
New-Item -ItemType Directory -Force -Path $stage,$output,(Join-Path $stage 'classes'),(Join-Path $stage 'dex'),(Join-Path $stage 'vision-package\lib\arm64-v8a') | Out-Null
function Invoke-Checked([string]$Executable,[string[]]$Arguments) {
    & $Executable @Arguments | ForEach-Object { Write-Host $_ }
    if ($LASTEXITCODE -ne 0) { throw "Command failed ($LASTEXITCODE): $Executable" }
}
$sources=@(Get-ChildItem -LiteralPath (Join-Path $PSScriptRoot 'app\src\main\java') -Recurse -Filter '*.java' -File | ForEach-Object FullName)
$libraries=@((Join-Path $PSScriptRoot 'build\vision-libs\opencv\classes.jar'),(Join-Path $PSScriptRoot 'build\vision-libs\onnxruntime\classes.jar'))
$relayManifest=Get-Content -LiteralPath (Join-Path $PSScriptRoot 'relay-dependencies.json') -Raw | ConvertFrom-Json
foreach($entry in $relayManifest) {
    $path=Join-Path $PSScriptRoot ('build\relay-libs\'+$entry.file)
    if(-not (Test-Path -LiteralPath $path) -or (Get-FileHash -LiteralPath $path -Algorithm SHA256).Hash.ToLowerInvariant() -ne $entry.sha256) { throw 'Run prepare_relay.py to download/verify pinned network dependencies.' }
    $libraries+=$path
}
foreach($library in $libraries) { if(-not (Test-Path -LiteralPath $library)) { throw 'Run python apps/mobile-agent/prepare_vision.py first.' } }
Invoke-Checked (Join-Path $JdkRoot 'bin\javac.exe') (@('-J-Duser.language=en','-J-Dfile.encoding=UTF-8','-encoding','UTF-8','-source','8','-target','8','-Xlint:-options',
    '-bootclasspath',((Join-Path $bt 'core-lambda-stubs.jar')+';'+$platform),'-classpath',($platform+';'+($libraries -join ';')),'-d',(Join-Path $stage 'classes'))+$sources)
Invoke-Checked (Join-Path $JdkRoot 'bin\jar.exe') @('cf',(Join-Path $stage 'classes.jar'),'-C',(Join-Path $stage 'classes'),'.')
Invoke-Checked (Join-Path $bt 'd8.bat') (@('--min-api','30','--lib',$platform,'--output',(Join-Path $stage 'dex'),(Join-Path $stage 'classes.jar'))+$libraries)
Invoke-Checked (Join-Path $bt 'aapt2.exe') @('compile','--dir',(Join-Path $PSScriptRoot 'app\src\main\res'),'-o',(Join-Path $stage 'resources.zip'))
$linkArgs=@('link','-o',(Join-Path $stage 'unsigned.apk'),'-I',$platform,'--manifest',(Join-Path $PSScriptRoot 'app\src\main\AndroidManifest.xml'),
    '--min-sdk-version','30','--target-sdk-version','34','--version-code','10','--version-name','0.8.1',(Join-Path $stage 'resources.zip'))
if($Debug) { $linkArgs+= '--debug-mode' }
Invoke-Checked (Join-Path $bt 'aapt2.exe') $linkArgs
Invoke-Checked (Join-Path $JdkRoot 'bin\jar.exe') @('uf',(Join-Path $stage 'unsigned.apk'),'-C',(Join-Path $stage 'dex'),'classes.dex')
# Product builds do not ship environment-bound debug CA trust or private/test vectors.
$assetStage=Join-Path $stage 'public-assets'
New-Item -ItemType Directory -Force -Path $assetStage | Out-Null
Copy-Item -LiteralPath (Join-Path $PSScriptRoot 'app\src\main\assets') -Destination (Join-Path $assetStage 'assets') -Recurse -Force
$localCa=Join-Path $assetStage 'assets\relay-dev-ca.pem'
if(-not $Debug -and (Test-Path -LiteralPath $localCa)) { Remove-Item -LiteralPath $localCa }
Invoke-Checked (Join-Path $JdkRoot 'bin\jar.exe') @('uf',(Join-Path $stage 'unsigned.apk'),'-C',$assetStage,'assets')
Copy-Item -Path (Join-Path $PSScriptRoot 'build\vision-libs\opencv\jni\arm64-v8a\*.so'),(Join-Path $PSScriptRoot 'build\vision-libs\onnxruntime\jni\arm64-v8a\*.so') -Destination (Join-Path $stage 'vision-package\lib\arm64-v8a') -Force
Copy-Item -LiteralPath (Join-Path $PSScriptRoot 'build\vision-package\assets') -Destination (Join-Path $stage 'vision-package\assets') -Recurse -Force
Invoke-Checked (Join-Path $JdkRoot 'bin\jar.exe') @('uf',(Join-Path $stage 'unsigned.apk'),'-C',(Join-Path $stage 'vision-package'),'.')
Invoke-Checked (Join-Path $bt 'zipalign.exe') @('-f','4',(Join-Path $stage 'unsigned.apk'),(Join-Path $stage 'aligned.apk'))
if($Debug) {
    $key=Join-Path $PSScriptRoot 'build\debug.keystore'
    if(-not(Test-Path -LiteralPath $key)) { throw 'Existing debug signing identity required; never replace an installed certificate implicitly.' }
    $apk=Join-Path $output 'monica-mobile-agent-debug.apk'
    $pass='pass:android'
} else {
    & (Join-Path $PSScriptRoot 'prepare_signing.ps1') -JdkRoot $JdkRoot
    $key=Join-Path $PSScriptRoot 'build\private\product-signing.p12'
    $pass='file:'+(Join-Path $PSScriptRoot 'build\private\signing-password.txt')
    $apk=Join-Path $output 'monica-mobile-agent-release.apk'
}
Invoke-Checked (Join-Path $bt 'apksigner.bat') @('sign','--ks',$key,'--ks-pass',$pass,
    '--ks-key-alias','androiddebugkey','--out',$apk,(Join-Path $stage 'aligned.apk'))
Invoke-Checked (Join-Path $bt 'apksigner.bat') @('verify','--verbose',$apk)
Write-Host "Built: $apk"

