; Inno-Setup-Skript fuer das fertige Programm (PyInstaller- oder Nuitka-Ordner)
; Aufruf (macht bauen.py):  ISCC /DSourceDir=... /DAppVersion=0.9.3 /DVariant=pyinstaller /DOutDir=... setup.iss
; Installiert ohne Administratorrechte nach %LOCALAPPDATA%\Programs\Rechnungs-Sortierer.
; Liegt neben der Setup-Datei ein Datenpaket (rechnungs-sortierer-daten_*.zip), wird es uebernommen,
; ebenso KI-Modelle (rechnungs-sortierer-modelle_*.zip; Ollama muss installiert sein oder werden).

#ifndef SourceDir
  #define SourceDir "..\dist\Rechnungs-Sortierer"
#endif
#ifndef AppVersion
  #define AppVersion "0.0.0"
#endif
#ifndef Variant
  #define Variant "pyinstaller"
#endif
#ifndef OutDir
  #define OutDir "..\dist"
#endif

[Setup]
AppId={{6F1C2A57-8B3E-4D59-9C0A-2B7E5D1F4A11}
AppName=Rechnungs-Sortierer
AppVersion={#AppVersion}
AppPublisher=privat
DefaultDirName={localappdata}\Programs\Rechnungs-Sortierer
DisableProgramGroupPage=yes
DefaultGroupName=Rechnungs-Sortierer
PrivilegesRequired=lowest
OutputDir={#OutDir}
OutputBaseFilename=Rechnungs-Sortierer-Setup_{#AppVersion}_{#Variant}
Compression=lzma2/max
SolidCompression=yes
WizardStyle=modern
UninstallDisplayIcon={app}\Rechnungs-Sortierer.exe
SetupIconFile=icon.ico
CloseApplications=yes

[Languages]
Name: "de"; MessagesFile: "compiler:Languages\German.isl"

[Tasks]
Name: "desktopicon"; Description: "Symbol auf dem Desktop"; GroupDescription: "Zusätzlich:"

[Files]
Source: "{#SourceDir}\*"; DestDir: "{app}"; Flags: ignoreversion recursesubdirs createallsubdirs

[Icons]
Name: "{group}\Rechnungs-Sortierer"; Filename: "{app}\Rechnungs-Sortierer.exe"
Name: "{group}\Rechnungs-Sortierer deinstallieren"; Filename: "{uninstallexe}"
Name: "{autodesktop}\Rechnungs-Sortierer"; Filename: "{app}\Rechnungs-Sortierer.exe"; Tasks: desktopicon

[Run]
Filename: "{code:CliExe}"; Parameters: "{code:CliPrefix}--daten-import ""{code:DataZip}"""; \
  StatusMsg: "Benutzerdaten übernehmen ..."; Flags: runhidden waituntilterminated; Check: HasDataZip
Filename: "{code:CliExe}"; Parameters: "{code:CliPrefix}--modelle-import ""{code:ModelZip}"""; \
  StatusMsg: "KI-Modelle einspielen (kann einige Minuten dauern) ..."; Flags: runhidden waituntilterminated; \
  Check: HasModelZip
Filename: "{app}\Rechnungs-Sortierer.exe"; Description: "Rechnungs-Sortierer starten"; \
  Flags: nowait postinstall skipifsilent

[Code]
var
  DataZipPath: String;

function FindDataZip(): String;
var
  R: TFindRec;
begin
  Result := '';
  if FindFirst(ExpandConstant('{src}\rechnungs-sortierer-daten*.zip'), R) then
  begin
    Result := ExpandConstant('{src}\') + R.Name;
    FindClose(R);
  end;
end;

function HasDataZip(): Boolean;
begin
  DataZipPath := FindDataZip();
  Result := DataZipPath <> '';
end;

function DataZip(Param: String): String;
begin
  Result := DataZipPath;
end;

var
  ModelZipPath: String;

function HasModelZip(): Boolean;
var
  R: TFindRec;
begin
  ModelZipPath := '';
  if FindFirst(ExpandConstant('{src}\rechnungs-sortierer-modelle*.zip'), R) then
  begin
    ModelZipPath := ExpandConstant('{src}\') + R.Name;
    FindClose(R);
  end;
  Result := ModelZipPath <> '';
end;

function ModelZip(Param: String): String;
begin
  Result := ModelZipPath;
end;

function CliExe(Param: String): String;
begin
  if FileExists(ExpandConstant('{app}\rs.exe')) then
    Result := ExpandConstant('{app}\rs.exe')
  else
    Result := ExpandConstant('{app}\Rechnungs-Sortierer.exe');
end;

function CliPrefix(Param: String): String;
begin
  if FileExists(ExpandConstant('{app}\rs.exe')) then
    Result := ''
  else
    Result := 'cli ';
end;
