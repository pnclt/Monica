param([string]$JdkRoot='C:\Program Files\Android\Android Studio\jre')
$ErrorActionPreference='Stop'
# Preserve the installed app certificate/private key; never generate a new release identity implicitly.
$source=Join-Path $PSScriptRoot 'build\debug.keystore'
$private=Join-Path $PSScriptRoot 'build\private'
$target=Join-Path $private 'product-signing.p12'
$passwordFile=Join-Path $private 'signing-password.txt'
if(-not(Test-Path -LiteralPath $source)) { throw 'Existing installation signing keystore required; refusing a new certificate that cannot upgrade the app.' }
New-Item -ItemType Directory -Force -Path $private | Out-Null
if($IsWindows -or $env:OS -eq 'Windows_NT') {
    $acl=Get-Acl -LiteralPath $private
    if(-not $acl.AreAccessRulesProtected) {
        $acl.SetAccessRuleProtection($true,$false)
        $sid=[Security.Principal.WindowsIdentity]::GetCurrent().User
        $rule=[Security.AccessControl.FileSystemAccessRule]::new($sid,'FullControl','ContainerInherit,ObjectInherit','None','Allow')
        $acl.AddAccessRule($rule);Set-Acl -LiteralPath $private -AclObject $acl
    }
}
if(-not(Test-Path -LiteralPath $target)) {
    if(Test-Path -LiteralPath $passwordFile) { throw 'Incomplete signing state requires owner inspection; refusing to replace the password.' }
    $random=New-Object byte[] 48
    $rng=[Security.Cryptography.RandomNumberGenerator]::Create();try { $rng.GetBytes($random) }finally { $rng.Dispose() }
    [IO.File]::WriteAllText($passwordFile,[Convert]::ToBase64String($random),[Text.Encoding]::ASCII)
    & (Join-Path $JdkRoot 'bin\keytool.exe') -importkeystore -srckeystore $source -srcstorepass android -srckeypass android -srcalias androiddebugkey -destkeystore $target -deststoretype PKCS12 -deststorepass:file $passwordFile -destalias androiddebugkey -noprompt
    if($LASTEXITCODE -ne 0) { throw 'Signing identity migration failed; private state retained for inspection.' }
}
if(-not(Test-Path -LiteralPath $passwordFile)) { throw 'Product signing password file missing.' }
foreach($kind in @('source','product')) {
    $export=Join-Path $private ($kind+'-certificate.der')
    if($kind -eq 'source') { & (Join-Path $JdkRoot 'bin\keytool.exe') -exportcert -keystore $source -storepass android -alias androiddebugkey -file $export }
    else { & (Join-Path $JdkRoot 'bin\keytool.exe') -exportcert -keystore $target -storepass:file $passwordFile -alias androiddebugkey -file $export }
    if($LASTEXITCODE -ne 0) { throw 'Signing certificate verification failed.' }
}
if((Get-FileHash -LiteralPath (Join-Path $private 'source-certificate.der')).Hash -ne (Get-FileHash -LiteralPath (Join-Path $private 'product-certificate.der')).Hash) { throw 'Signing certificate changed; refusing upgrade APK.' }
Write-Host 'Product signing identity verified: same installed certificate, private strong-password PKCS12.'
