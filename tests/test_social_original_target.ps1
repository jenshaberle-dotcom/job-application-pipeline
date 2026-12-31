# Run with pwsh and the published Windows desktop DLL. No DNS or launch.
param([Parameter(Mandatory)][string]$AssemblyPath)
$ErrorActionPreference = 'Stop'
$type = [Reflection.Assembly]::LoadFrom((Resolve-Path -LiteralPath $AssemblyPath).Path).GetType('JAP.ControlCenter.Desktop.SocialDesktop')
$check = $type.GetMethod('IsOriginalTarget',[Reflection.BindingFlags]'NonPublic,Static')
$root = 'https://jobs.example.org/postings/'
$slug = 'Role%2Ain'
$accept = $slug, 'Role%2ain', 'Role*in', 'Role%2Ain-2/', 'Role%20Name'
$deny = 'Role%2Ain?q=%2A','Role?q=%2A','Role%2Ain?q=x','Role%2Ain/next',
        'Role%2Fin','Role%5cin','Role%00in','Role%0Ain','Role%252Ain',
        '%2E%2E/Role%2Ain','Role%2Ain%26x','Role%2Ain%23x','Role%2A','%2Ain',
        'Role%2A%2Ain','Role%2Ain%2Fmore','Role%2Ain%3Fx','Role%2Ain%22'
foreach ($tail in ($accept + $deny)) {
    $url = $root + $tail
    if ($check.Invoke($null,[object[]]@($url,[uri]$url)) -ne ($accept -ccontains $tail)) {
        throw "Unexpected target decision for $tail"
    }
}
"Allowed $($accept.Count), rejected $($deny.Count)"
