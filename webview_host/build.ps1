param()
$ErrorActionPreference = 'Stop'
$root = Split-Path -Parent $PSScriptRoot
$version = '1.0.4370.26'
$checksum = '1C0DACAC84B70109B3FD42F90C53A0BA942ABC3A87590D7A4E0CCD86E4A06CF4'
$cache = Join-Path $root "build/webview-sdk-$version"
$output = Join-Path $root 'build/webview-host'
$package = Join-Path $cache 'microsoft.web.webview2.nupkg'
$extracted = Join-Path $cache 'package'
$compiler = Join-Path $env:WINDIR 'Microsoft.NET/Framework64/v4.0.30319/csc.exe'
if (!(Test-Path -LiteralPath $compiler)) { throw 'The Windows x64 .NET Framework C# compiler is required.' }
New-Item -ItemType Directory -Path $cache, $output -Force | Out-Null
if (!(Test-Path -LiteralPath $package)) {
    [Net.ServicePointManager]::SecurityProtocol = [Net.SecurityProtocolType]::Tls12
    $uri = "https://api.nuget.org/v3-flatcontainer/microsoft.web.webview2/$version/microsoft.web.webview2.$version.nupkg"
    Invoke-WebRequest -UseBasicParsing -Uri $uri -OutFile $package
}
if ((Get-FileHash -LiteralPath $package -Algorithm SHA256).Hash -ne $checksum) {
    throw "WebView2 SDK checksum mismatch. Remove the cached package at $package and rebuild."
}
Add-Type -AssemblyName System.IO.Compression.FileSystem
if (!(Test-Path -LiteralPath $extracted)) {
    [IO.Compression.ZipFile]::ExtractToDirectory($package, $extracted)
}
$managed = Join-Path $extracted 'lib/net462'
$core = Join-Path $managed 'Microsoft.Web.WebView2.Core.dll'
$forms = Join-Path $managed 'Microsoft.Web.WebView2.WinForms.dll'
$exe = Join-Path $output 'DormWebViewHost.exe'
$sources = @('Program.cs', 'NoticeWindow.cs', 'AutoLogin.cs', 'CampusCredential.cs') |
    ForEach-Object { Join-Path $PSScriptRoot $_ }
$loginScript = Join-Path $PSScriptRoot 'CampusLogin.js'
$inputs = @(Get-FileHash -LiteralPath ($sources + @($loginScript, $PSCommandPath, $compiler, $core, $forms)) -Algorithm SHA256)
$fingerprint = ($inputs.Hash -join '-')
$stamp = Join-Path $cache 'compiled-host.txt'
$reuse = $false
if ((Test-Path -LiteralPath $exe) -and (Test-Path -LiteralPath $stamp)) {
    $saved = @(Get-Content -LiteralPath $stamp)
    $reuse = $saved.Count -eq 2 -and $saved[0] -eq $fingerprint -and $saved[1] -eq (Get-FileHash -LiteralPath $exe -Algorithm SHA256).Hash
}
if (!$reuse) {
    & $compiler /nologo /target:winexe /platform:x64 /optimize+ /codepage:65001 "/out:$exe" "/resource:$loginScript,CampusLogin.js" "/reference:$core" "/reference:$forms" /reference:System.Drawing.dll /reference:System.Windows.Forms.dll /reference:System.Web.Extensions.dll @sources
    if ($LASTEXITCODE -ne 0) { throw 'WebView2 host compilation failed.' }
    Set-Content -LiteralPath $stamp -Value @($fingerprint, (Get-FileHash -LiteralPath $exe -Algorithm SHA256).Hash) -Encoding ascii
}
Copy-Item -LiteralPath $core, $forms, (Join-Path $extracted 'runtimes/win-x64/native/WebView2Loader.dll') -Destination $output -Force
foreach ($notice in 'LICENSE', 'NOTICE') {
    Copy-Item -LiteralPath (Join-Path $extracted "$notice.txt") -Destination (Join-Path $output "WebView2-$notice.txt") -Force
}
Get-Item -LiteralPath $exe | Select-Object FullName, Length
