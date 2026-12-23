param(
    [string]$Python = "python",
    [string]$InnoSetup = "ISCC.exe"
)

$ErrorActionPreference = "Stop"
$root = Split-Path -Parent $PSScriptRoot
Push-Location -LiteralPath $root
try {
    $version = & $Python -c "import sysconfig; from version import VERSION; assert sysconfig.get_platform() == 'win-amd64'; print(VERSION)"
    if ($LASTEXITCODE -ne 0) { throw "Usa Python de Windows x64 para generar el instalador." }
    Get-Command $InnoSetup -ErrorAction Stop | Out-Null

    & $Python -m PyInstaller --noconfirm --clean --windowed --name MuleHub `
        --specpath build --icon "$root/mulehub.ico" --add-data "$root/mulehub.ico:." `
        --add-data "$root/catalog.qss:." --add-data "$root/tmdb.svg:." --hidden-import keyring.backends.Windows app.py
    if ($LASTEXITCODE -ne 0) { throw "PyInstaller no pudo empaquetar MuleHub." }

    & $InnoSetup "/DMuleHubVersion=$version" (Join-Path $PSScriptRoot "MuleHub.iss")
    if ($LASTEXITCODE -ne 0) { throw "Inno Setup no pudo generar el instalador." }
}
finally {
    Pop-Location
}
