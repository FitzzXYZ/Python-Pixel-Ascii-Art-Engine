# Build portable standalone PixelAsciiStudio.exe on Windows (requires pyinstaller).
$ErrorActionPreference = "Stop"
python -m pip install --quiet pyinstaller
python -m PyInstaller --noconfirm --onefile --windowed --name PixelAsciiStudio `
    --collect-submodules PIL `
    pixel_ascii_studio.py
Write-Host "Built: dist\PixelAsciiStudio.exe"
