param(
    [string]$SdkRoot = $env:ANDROID_HOME,
    [string]$JdkRoot
)
$ErrorActionPreference = 'Stop'
if (-not $SdkRoot) { $SdkRoot = Join-Path $env:LOCALAPPDATA 'Android\Sdk' }
if (-not $JdkRoot) {
    foreach ($candidate in @($env:JAVA_HOME, 'C:\Program Files\Android\Android Studio\jbr', 'C:\Program Files\Android\Android Studio\jre')) {
        if ($candidate -and (Test-Path -LiteralPath (Join-Path $candidate 'bin\javac.exe'))) {
            $version = (& (Join-Path $candidate 'bin\javac.exe') -version 2>&1 | Out-String)
            if ($version -match 'javac (\d+)' -and [int]$Matches[1] -ge 11) { $JdkRoot = $candidate; break }
        }
    }
}
if (-not $JdkRoot -or -not (Test-Path -LiteralPath (Join-Path $JdkRoot 'bin\javac.exe'))) { throw 'JDK 11+ required. Set JAVA_HOME or pass -JdkRoot.' }
$platform = Join-Path $SdkRoot 'platforms\android-34\android.jar'
$bt = Join-Path $SdkRoot 'build-tools\34.0.0'
if (-not (Test-Path -LiteralPath $platform) -or -not (Test-Path -LiteralPath $bt)) { throw 'Android SDK Platform 34 and Build Tools 34.0.0 required.' }
$env:JAVA_HOME = $JdkRoot
$env:PATH = (Join-Path $JdkRoot 'bin') + [IO.Path]::PathSeparator + $env:PATH
$stage = Join-Path $PSScriptRoot ('build\' + (Get-Date -Format 'yyyyMMdd-HHmmss-fff'))
$output = Join-Path $PSScriptRoot 'build\outputs'
New-Item -ItemType Directory -Force -Path $stage,$output,(Join-Path $stage 'classes'),(Join-Path $stage 'dex') | Out-Null
function Invoke-Checked([string]$Executable, [string[]]$Arguments) {
    & $Executable @Arguments | ForEach-Object { Write-Host $_ }
    if ($LASTEXITCODE -ne 0) { throw "Command failed ($LASTEXITCODE): $Executable" }
}
$sources = @(Get-ChildItem -LiteralPath (Join-Path $PSScriptRoot 'src') -Recurse -Filter '*.java' -File | ForEach-Object FullName)
Invoke-Checked (Join-Path $JdkRoot 'bin\javac.exe') (@('-J-Duser.language=en','-J-Dfile.encoding=UTF-8','-encoding','UTF-8','-source','8','-target','8','-Xlint:-options',
    '-bootclasspath',((Join-Path $bt 'core-lambda-stubs.jar')+';'+$platform),'-classpath',$platform,'-d',(Join-Path $stage 'classes'))+$sources)
Invoke-Checked (Join-Path $JdkRoot 'bin\jar.exe') @('cf',(Join-Path $stage 'classes.jar'),'-C',(Join-Path $stage 'classes'),'.')
Invoke-Checked (Join-Path $bt 'd8.bat') @('--min-api','26','--lib',$platform,'--output',(Join-Path $stage 'dex'),(Join-Path $stage 'classes.jar'))
Invoke-Checked (Join-Path $bt 'aapt2.exe') @('link','-o',(Join-Path $stage 'unsigned.apk'),'-I',$platform,'--manifest',(Join-Path $PSScriptRoot 'AndroidManifest.xml'),
    '--debug-mode','--min-sdk-version','26','--target-sdk-version','33','--version-code','1','--version-name','0.1.0')
Invoke-Checked (Join-Path $JdkRoot 'bin\jar.exe') @('uf',(Join-Path $stage 'unsigned.apk'),'-C',(Join-Path $stage 'dex'),'classes.dex')
Invoke-Checked (Join-Path $bt 'zipalign.exe') @('-f','4',(Join-Path $stage 'unsigned.apk'),(Join-Path $stage 'aligned.apk'))
$key = Join-Path $PSScriptRoot 'build\debug.keystore'
if (-not (Test-Path -LiteralPath $key)) {
    Invoke-Checked (Join-Path $JdkRoot 'bin\keytool.exe') @('-genkeypair','-keystore',$key,'-storepass','android','-keypass','android',
        '-alias','androiddebugkey','-keyalg','RSA','-keysize','2048','-validity','10000','-dname','CN=Monica Device Bridge','-noprompt')
}
$apk = Join-Path $output 'monica-device-bridge-debug.apk'
Invoke-Checked (Join-Path $bt 'apksigner.bat') @('sign','--ks',$key,'--ks-pass','pass:android','--key-pass','pass:android',
    '--ks-key-alias','androiddebugkey','--out',$apk,(Join-Path $stage 'aligned.apk'))
Invoke-Checked (Join-Path $bt 'apksigner.bat') @('verify','--verbose',$apk)
Write-Host "Built: $apk"
