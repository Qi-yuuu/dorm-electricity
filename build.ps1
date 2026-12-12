param(
    [string]$Python = "",
    [string]$DistPath = "dist"
)
$ErrorActionPreference = "Stop"
Push-Location $PSScriptRoot
try {
    if (-not $Python) {
        $Python = if (Test-Path .venv/Scripts/python.exe) { ".venv/Scripts/python.exe" } else { "python" }
    }
    & (Join-Path $PSScriptRoot 'webview_host/build.ps1')

    # Windows stores the numeric version in four words. Keep the display
    # string and the product name in sync with the bundled Edge extension.
    $manifest = Get-Content -LiteralPath 'extension/manifest.json' -Raw -Encoding UTF8 | ConvertFrom-Json
    $version = [version]$manifest.version
    $parts = $version.Major, $version.Minor, $version.Build, [Math]::Max(0, $version.Revision)
    if ($version.Build -lt 0 -or ($parts -gt 65535)) { throw 'Invalid Windows version in extension/manifest.json' }
    $numericVersion = $parts -join ', '
    $productName = ConvertTo-Json -InputObject $manifest.name -Compress
    $versionFile = Join-Path $PSScriptRoot 'build/version-info.txt'
    @"
VSVersionInfo(
    ffi=FixedFileInfo(filevers=($numericVersion), prodvers=($numericVersion)),
    kids=[
        StringFileInfo([StringTable('080404B0', [
            StringStruct('FileDescription', $productName),
            StringStruct('FileVersion', '$version'),
            StringStruct('InternalName', 'DormElectricity'),
            StringStruct('OriginalFilename', 'DormElectricity.exe'),
            StringStruct('ProductName', $productName),
            StringStruct('ProductVersion', '$version'),
        ])]),
        VarFileInfo([VarStruct('Translation', [0x0804, 1200])]),
    ],
)
"@ | Set-Content -LiteralPath $versionFile -Encoding UTF8

    & $Python -m PyInstaller --noconfirm --clean --onefile --windowed --noupx --name DormElectricity `
        --distpath $DistPath --version-file $versionFile --add-data 'extension:extension' `
        --add-data 'LICENSE:extension' --add-data 'build/webview-host:webview-host' run.py
    if ($LASTEXITCODE -ne 0) { throw "PyInstaller build failed ($LASTEXITCODE)." }
    Get-Item -LiteralPath (Join-Path $DistPath 'DormElectricity.exe') | Select-Object FullName, Length
} finally {
    Pop-Location
}
