param([string]$JdkRoot='C:\Program Files\Android\Android Studio\jre')
$ErrorActionPreference='Stop'
$testRoot=Join-Path $PSScriptRoot 'build\relay-test'
New-Item -ItemType Directory -Force -Path $testRoot | Out-Null
$jsonJar=Join-Path $testRoot 'json-20240303.jar'
$expected='3cf6cd6892e32e2b4c1c39e0f52f5248a2f5b37646fdfbb79a66b46b618414ed'
if(-not (Test-Path -LiteralPath $jsonJar)) {
    Invoke-WebRequest -Uri 'https://repo.maven.apache.org/maven2/org/json/json/20240303/json-20240303.jar' -OutFile $jsonJar
}
if((Get-FileHash -LiteralPath $jsonJar -Algorithm SHA256).Hash.ToLowerInvariant() -ne $expected) { throw 'Host JSON test dependency checksum mismatch' }
$src=Join-Path $PSScriptRoot 'app\src\main\java\com\monica\agent'
& (Join-Path $JdkRoot 'bin\javac.exe') -encoding UTF-8 -cp $jsonJar -d $testRoot `
    (Join-Path $src 'RelayJson.java') (Join-Path $src 'RelayWorkGate.java') (Join-Path $src 'RelayCleanup.java') (Join-Path $src 'RelayEndpoint.java') (Join-Path $src 'NativeOperationGate.java') (Join-Path $src 'RelayBindingPolicy.java') `
    (Join-Path $PSScriptRoot 'tests\RelayJsonCheck.java') (Join-Path $PSScriptRoot 'tests\RelayCancellationCheck.java') (Join-Path $PSScriptRoot 'tests\RelayEndpointCheck.java')
if($LASTEXITCODE -ne 0) { throw 'Relay host check compilation failed' }
$classPath=$testRoot+';'+$jsonJar
foreach($check in @('com.monica.agent.RelayJsonCheck','com.monica.agent.RelayCancellationCheck','com.monica.agent.RelayEndpointCheck')) {
    & (Join-Path $JdkRoot 'bin\java.exe') -cp $classPath $check
    if($LASTEXITCODE -ne 0) { throw 'Relay host checks failed' }
}
