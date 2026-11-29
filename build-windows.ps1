$ErrorActionPreference = "Stop"
Set-Location $PSScriptRoot

function Invoke-Python {
    & $script:Python @args
    if ($LASTEXITCODE -ne 0) {
        throw "Python exited with code $LASTEXITCODE"
    }
}

py -3.12 -m venv .build-venv
if ($LASTEXITCODE -ne 0) {
    throw "Install 64-bit Python 3.12 with Tkinter, then run this script."
}
$Python = Join-Path $PSScriptRoot ".build-venv\Scripts\python.exe"
Invoke-Python -c "import struct; assert struct.calcsize('P') == 8"
Invoke-Python -m pip install "pyinstaller==6.11.1" "pygame-ce==2.5.3"
Invoke-Python -m PyInstaller --noconfirm --onefile --console --name UnifiedLauncher --collect-all pygame unified.py
Invoke-Python -m PyInstaller --noconfirm --onefile --windowed --name UnifiedLauncherSetup setup_ui.py
Copy-Item config.example.json, bios-sources.json, cheat-sources.json, README.md -Destination dist
& .\dist\UnifiedLauncher.exe --help
if ($LASTEXITCODE -ne 0) {
    throw "UnifiedLauncher.exe failed its startup smoke test."
}
