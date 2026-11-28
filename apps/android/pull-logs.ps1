param(
    [string]$DeviceId,
    [string]$Destination = (Join-Path $PSScriptRoot ('..\..\artifacts\notification-logs-' + (Get-Date -Format 'yyyyMMdd-HHmmss') + '.tar'))
)
$ErrorActionPreference = 'Stop'
$adbPath = if ($env:ANDROID_HOME) { Join-Path $env:ANDROID_HOME 'platform-tools\adb.exe' } else { (Get-Command adb.exe).Source }
$arguments = @()
if ($DeviceId) { $arguments += @('-s', $DeviceId) }
$arguments += @('exec-out', 'run-as', 'com.monica.notificationlogger', 'tar', '-C', 'files', '-cf', '-', 'notification-logs')
$destinationPath = [IO.Path]::GetFullPath($Destination)
[IO.Directory]::CreateDirectory([IO.Path]::GetDirectoryName($destinationPath)) | Out-Null
$info = New-Object Diagnostics.ProcessStartInfo
$info.FileName = $adbPath
$info.UseShellExecute = $false
$info.CreateNoWindow = $true
$info.RedirectStandardOutput = $true
$info.RedirectStandardError = $true
# All arguments are fixed tokens except an optional validated adb serial.
if ($DeviceId -and $DeviceId -notmatch '^[A-Za-z0-9._:-]+$') { throw 'Invalid adb device ID.' }
$info.Arguments = $arguments -join ' '
$process = New-Object Diagnostics.Process
$process.StartInfo = $info
$stream = $null
try {
    if (-not $process.Start()) { throw 'Could not start adb.' }
    $stderr = $process.StandardError.ReadToEndAsync()
    $stream = [IO.File]::Create($destinationPath)
    $process.StandardOutput.BaseStream.CopyTo($stream)
    $stream.Dispose(); $stream = $null
    $process.WaitForExit()
    $errorText = $stderr.GetAwaiter().GetResult()
    if ($process.ExitCode -ne 0) { throw "adb failed: $errorText" }
    Write-Host "Saved: $destinationPath"
    Write-Host 'For a consistent snapshot, pause event recording in the App before pulling. In-App export already uses a serialized snapshot.'
} finally {
    if ($stream) { $stream.Dispose() }
    $process.Dispose()
}
