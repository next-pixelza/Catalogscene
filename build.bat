@echo off
rem Builds MarketForge-Setup.exe on Windows. Needs Python 3.12+ and Inno Setup 6 (https://jrsoftware.org/isdl.php)
py -m pip install -r requirements-desktop.txt || exit /b 1
py -m PyInstaller --noconfirm marketforge.spec || exit /b 1
"C:\Program Files (x86)\Inno Setup 6\ISCC.exe" installer\marketforge.iss
echo Done: release\MarketForge-Setup.exe
