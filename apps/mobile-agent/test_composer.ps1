param([Parameter(Mandatory=$true)][string]$FixtureRoot,[string]$JdkRoot='C:\Program Files\Android\Android Studio\jre')
$ErrorActionPreference='Stop'
$testRoot=Join-Path $PSScriptRoot 'build\relay-test'
$jsonJar=Join-Path $testRoot 'json-20240303.jar'
if((Get-FileHash -LiteralPath $jsonJar -Algorithm SHA256).Hash.ToLowerInvariant() -ne '3cf6cd6892e32e2b4c1c39e0f52f5248a2f5b37646fdfbb79a66b46b618414ed') { throw 'Run test_relay.ps1 for the pinned host JSON dependency.' }
$src=Join-Path $PSScriptRoot 'app\src\main\java\com\monica\agent'
& (Join-Path $JdkRoot 'bin\javac.exe') -encoding UTF-8 -cp $jsonJar -d $testRoot (Join-Path $src 'ComposerPlaceholderEvidence.java') (Join-Path $src 'WechatComposer.java') (Join-Path $PSScriptRoot 'tests\ComposerFixtureCheck.java')
if($LASTEXITCODE -ne 0) { throw 'Composer fixture check compilation failed' }
& (Join-Path $JdkRoot 'bin\java.exe') -cp ($testRoot+';'+$jsonJar) com.monica.agent.ComposerFixtureCheck (Join-Path $FixtureRoot 'frame.png') (Join-Path $FixtureRoot 'receipt.json')
if($LASTEXITCODE -ne 0) { throw 'Composer fixture checks failed' }
