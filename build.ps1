param([string]$Python = "")
$ErrorActionPreference = "Stop"
Push-Location $PSScriptRoot
try {
    if (-not $Python) {
        $Python = if (Test-Path .venv/Scripts/python.exe) { ".venv/Scripts/python.exe" } else { "python" }
    }
    & (Join-Path $PSScriptRoot 'webview_host/build.ps1')
    & $Python -m PyInstaller --noconfirm --clean --onefile --windowed --noupx --name DormElectricity --add-data 'extension:extension' --add-data 'LICENSE:extension' --add-data 'build/webview-host:webview-host' run.py
    if ($LASTEXITCODE -ne 0) { throw "PyInstaller build failed ($LASTEXITCODE)." }
    Get-Item dist/DormElectricity.exe | Select-Object FullName, Length
} finally {
    Pop-Location
}
