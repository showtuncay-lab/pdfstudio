; Inno Setup betigi: dist\PDFStudio klasorunden tek dosyalik kurulum (Setup.exe) uretir.
; Derleme: iscc packaging\installer.iss   (Inno Setup 6: https://jrsoftware.org/isinfo.php)
#define AppName "PDF Studio"
#ifndef AppVersion
  #define AppVersion "0.6.0"
#endif
#define AppExe "PDFStudio.exe"

[Setup]
AppId={{6D1B2E43-5E0B-4B1B-9A53-7B7C1B6F0C11}
AppName={#AppName}
AppVersion={#AppVersion}
AppPublisher=Tuncay (kişisel kullanım)
VersionInfoVersion={#AppVersion}
DefaultDirName={autopf}\{#AppName}
DefaultGroupName={#AppName}
PrivilegesRequired=lowest
OutputDir=..\dist
OutputBaseFilename=PDFStudio-Kurulum
Compression=lzma2
SolidCompression=yes
WizardStyle=modern
ArchitecturesInstallIn64BitMode=x64compatible
UninstallDisplayIcon={app}\{#AppExe}

[Languages]
Name: "turkish"; MessagesFile: "compiler:Languages\Turkish.isl"

[Tasks]
Name: "desktopicon"; Description: "Masaüstüne kısayol oluştur"; GroupDescription: "Ek görevler:"
Name: "openwith"; Description: """Birlikte aç"" listesine PDF Studio'yu ekle"; GroupDescription: "Ek görevler:"

[Files]
Source: "..\dist\PDFStudio\*"; DestDir: "{app}"; Flags: recursesubdirs ignoreversion

[Icons]
Name: "{group}\{#AppName}"; Filename: "{app}\{#AppExe}"
Name: "{autodesktop}\{#AppName}"; Filename: "{app}\{#AppExe}"; Tasks: desktopicon

[Registry]
Root: HKCU; Subkey: "Software\Classes\Applications\{#AppExe}\shell\open\command"; ValueType: string; ValueData: """{app}\{#AppExe}"" ""%1"""; Tasks: openwith; Flags: uninsdeletekey
Root: HKCU; Subkey: "Software\Classes\.pdf\OpenWithList\{#AppExe}"; ValueType: none; Tasks: openwith; Flags: uninsdeletekey

[Run]
Filename: "{app}\{#AppExe}"; Description: "PDF Studio'yu başlat"; Flags: nowait postinstall skipifsilent
