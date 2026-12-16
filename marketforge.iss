; Inno Setup script - builds MarketForge-Setup.exe from dist\MarketForge
[Setup]
AppName=MarketForge
AppVersion=1.0
DefaultDirName={autopf}\MarketForge
DefaultGroupName=MarketForge
OutputBaseFilename=MarketForge-Setup
OutputDir=..\release
Compression=lzma2
SolidCompression=yes
SetupIconFile=..\icon.ico
UninstallDisplayIcon={app}\MarketForge.exe
[Files]
Source: "..\dist\MarketForge\*"; DestDir: "{app}"; Flags: recursesubdirs ignoreversion
[Icons]
Name: "{group}\MarketForge"; Filename: "{app}\MarketForge.exe"
Name: "{autodesktop}\MarketForge"; Filename: "{app}\MarketForge.exe"
[Run]
Filename: "{app}\MarketForge.exe"; Description: "Launch MarketForge"; Flags: nowait postinstall skipifsilent
