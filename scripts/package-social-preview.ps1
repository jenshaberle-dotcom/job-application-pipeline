param([switch]$Install, [string]$ExpectedHash)
$ErrorActionPreference = 'Stop'
$repo = Split-Path $PSScriptRoot
$cache = 'C:\Development\Runtime\Cache\JAP-Social-Release'
$dest = 'C:\Development\Applications\JAP\Preview'
$link = Join-Path ([Environment]::GetFolderPath('Desktop')) 'JAP Classic Preview.lnk'
$exe = 'JAP.Classic.Preview.exe'
$zip = Join-Path $cache 'JAP-Classic-Preview.zip'
if (!(Test-Path 'C:\Python314\python.exe') -or !(Test-Path 'C:\Development\Runtime\JAP\Preview\social.sqlite3')) { throw 'Preview prerequisites missing' }
if (!$Install) {
    $project = Join-Path $repo 'windows\JAP.ControlCenter.Desktop\JAP.ControlCenter.Desktop.csproj'
    dotnet publish $project -c Release -p:SocialDesktop=true -p:NuGetAudit=false -p:DebugType=None --artifacts-path "$cache\build" --source "$env:USERPROFILE\.nuget\packages" -o "$cache\publish" -v:q
    if ($LASTEXITCODE) { throw 'dotnet publish failed' }
    & C:\Python314\python.exe -I -B "$PSScriptRoot\package_social.py"
    if ($LASTEXITCODE) { throw 'Archive failed' }
    Get-FileHash $zip
    return
}
if ((Get-FileHash $zip).Hash -ne $ExpectedHash) { throw 'Unexpected release digest' }
if ((Test-Path $dest) -or (Test-Path $link)) { throw 'Existing installation or shortcut protected' }
foreach ($dir in @('C:\Development','C:\Development\Applications','C:\Development\Applications\JAP')) {
    if ((Test-Path $dir) -and ((Get-Item $dir).Attributes -band [IO.FileAttributes]::ReparsePoint)) {throw 'Unexpected redirect'}
}
Add-Type -AssemblyName System.IO.Compression.FileSystem
[IO.Compression.ZipFile]::ExtractToDirectory($zip,$dest)
$shortcut = (New-Object -ComObject WScript.Shell).CreateShortcut($link)
$shortcut.TargetPath = Join-Path $dest $exe
$shortcut.WorkingDirectory = $dest
$shortcut.Description = 'JAP Classic Preview'
$shortcut.Save()
Get-Item $link | Select-Object FullName,Length
