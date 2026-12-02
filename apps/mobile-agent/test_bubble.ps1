param([string]$JdkRoot='C:\Program Files\Android\Android Studio\jre',[string]$FixtureRoot='F:\Monica\artifacts\phone-relay\product\control-chat-d42a6e1a8e21405da81287ade5f42b3d')
$ErrorActionPreference='Stop'
$testRoot=Join-Path $PSScriptRoot 'build\bubble-test'
New-Item -ItemType Directory -Force -Path $testRoot | Out-Null
$jsonJar=Join-Path $PSScriptRoot 'build\relay-test\json-20240303.jar'
if(-not(Test-Path -LiteralPath $jsonJar)) { throw 'Run test_relay.ps1 to verify the pinned host JSON dependency.' }
if((Get-FileHash -LiteralPath $jsonJar -Algorithm SHA256).Hash.ToLowerInvariant() -ne '3cf6cd6892e32e2b4c1c39e0f52f5248a2f5b37646fdfbb79a66b46b618414ed') { throw 'Host JSON dependency hash mismatch' }
$src=Join-Path $PSScriptRoot 'app\src\main\java\com\monica\agent'
& (Join-Path $JdkRoot 'bin\javac.exe') -encoding UTF-8 -cp $jsonJar -d $testRoot (Join-Path $src 'RelayJson.java') (Join-Path $src 'RelayEndpoint.java') (Join-Path $src 'ProductCrypto.java') (Join-Path $src 'WechatBubbleEvidence.java') (Join-Path $PSScriptRoot 'tests\WechatBubbleEvidenceCheck.java')
if($LASTEXITCODE -ne 0) { throw 'Bubble check compilation failed' }
& (Join-Path $JdkRoot 'bin\java.exe') '-Djava.awt.headless=true' -cp ($testRoot+';'+$jsonJar) com.monica.agent.WechatBubbleEvidenceCheck $FixtureRoot (Join-Path $testRoot 'real-evidence-counts.json')
if($LASTEXITCODE -ne 0) { throw 'Real bubble evidence checks failed' }
