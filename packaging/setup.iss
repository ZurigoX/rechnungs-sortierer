; Inno-Setup-Skript fuer das fertige Programm (PyInstaller- oder Nuitka-Ordner)
; Aufruf (macht bauen.py):  ISCC /DSourceDir=... /DAppVersion=0.9.3 /DVariant=pyinstaller /DOutDir=... setup.iss
; Installiert ohne Administratorrechte nach %LOCALAPPDATA%\Programs\Rechnungs-Sortierer.
; Benutzerdaten: in die Setup.exe eingebettet (/DDataZip=...) oder als rechnungs-sortierer-daten_*.zip daneben.
; KI-Modelle: rechnungs-sortierer-modelle_*.zip daneben (zu gross fuer eine EXE) - oder mit /DModelList=...
; eine Liste: am Schluss bietet das Setup an, sie aus dem Internet zu laden (ollama pull).
; Speicherort der Benutzerdaten: eigene Seite im Setup (still: /DATENORDNER=Pfad) -> {app}\datenordner.txt
; Liegen dort schon Daten: behalten (Standard) oder alles ueberschreiben (still: /BENUTZERDATEN=ueberschreiben).

#ifndef SourceDir
  #define SourceDir "..\dist\Rechnungs-Sortierer"
#endif
#ifndef AppVersion
  #define AppVersion "0.0.0"
#endif
#ifndef FileVersion
  #define FileVersion "0.0.0"
#endif
#ifndef Variant
  #define Variant "pyinstaller"
#endif
#ifndef OutDir
  #define OutDir "..\dist"
#endif
#ifndef OutName
  #define OutName "Rechnungs-Sortierer-Setup_" + AppVersion + "_" + Variant
#endif

[Setup]
AppId={{6F1C2A57-8B3E-4D59-9C0A-2B7E5D1F4A11}
AppName=Rechnungs-Sortierer
AppVersion={#AppVersion}
VersionInfoVersion={#FileVersion}
AppPublisher=privat
DefaultDirName={localappdata}\Programs\Rechnungs-Sortierer
DisableProgramGroupPage=yes
DefaultGroupName=Rechnungs-Sortierer
PrivilegesRequired=lowest
OutputDir={#OutDir}
OutputBaseFilename={#OutName}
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
#ifdef DataZip
; {tmp} raeumt Setup beim Beenden selbst weg (nicht deleteafterinstall: sonst evtl. vor dem Import geloescht)
Source: "{#DataZip}"; DestDir: "{tmp}"; DestName: "rechnungs-sortierer-daten.zip"
#endif
#ifdef ModelList
Source: "{#ModelList}"; DestDir: "{app}"; DestName: "ki-modelle.txt"; Flags: ignoreversion
#endif

[Icons]
Name: "{group}\Rechnungs-Sortierer"; Filename: "{app}\Rechnungs-Sortierer.exe"
Name: "{group}\Rechnungs-Sortierer deinstallieren"; Filename: "{uninstallexe}"
Name: "{autodesktop}\Rechnungs-Sortierer"; Filename: "{app}\Rechnungs-Sortierer.exe"; Tasks: desktopicon

[Run]
Filename: "{code:CliExe}"; Parameters: "{code:CliPrefix}--daten-zuruecksetzen"; \
  StatusMsg: "Bisherige Benutzerdaten sichern und zurücksetzen ..."; Flags: runhidden waituntilterminated; \
  Check: ResetData
Filename: "{code:CliExe}"; Parameters: "{code:CliPrefix}--daten-import ""{code:DataZip}""{code:ImportMode}"; \
  StatusMsg: "Benutzerdaten übernehmen ..."; Flags: runhidden waituntilterminated; Check: ImportData
Filename: "{code:CliExe}"; Parameters: "{code:CliPrefix}--modelle-import ""{code:ModelZip}"""; \
  StatusMsg: "KI-Modelle einspielen (kann einige Minuten dauern) ..."; Flags: runhidden waituntilterminated; \
  Check: HasModelZip
Filename: "{code:CliExe}"; Parameters: "{code:CliPrefix}--installieren ollama"; \
  Description: "KI (Ollama) installieren – aus dem Internet, ca. 1 GB (ohne Ollama keine KI-Funktionen)"; \
  Flags: postinstall waituntilterminated skipifsilent; Check: OfferOllama
; wenig Arbeitsspeicher: trotzdem anbieten, aber nicht angekreuzt (die App funktioniert ohne KI)
Filename: "{code:CliExe}"; Parameters: "{code:CliPrefix}--installieren ollama"; \
  Description: "KI (Ollama) installieren – NICHT empfohlen: dieser PC hat weniger als 8 GB Arbeitsspeicher (die App funktioniert auch ohne KI)"; \
  Flags: postinstall waituntilterminated skipifsilent unchecked; Check: OfferOllamaLowRam
Filename: "{code:CliExe}"; Parameters: "{code:CliPrefix}--installieren tesseract"; \
  Description: "Texterkennung (Tesseract) installieren – aus dem Internet"; \
  Flags: postinstall waituntilterminated skipifsilent; Check: NeedTesseract
#ifdef ModelList
Filename: "{code:CliExe}"; Parameters: "{code:CliPrefix}--modelle-laden-liste ""{app}\ki-modelle.txt"""; \
  Description: "KI-Modelle aus dem Internet laden ({#ModelNames}; braucht Ollama, mehrere GB)"; \
  Flags: postinstall waituntilterminated skipifsilent; Check: OfferModels
Filename: "{code:CliExe}"; Parameters: "{code:CliPrefix}--modelle-laden-liste ""{app}\ki-modelle.txt"""; \
  Description: "KI-Modelle aus dem Internet laden ({#ModelNames}) – NICHT empfohlen: weniger als 8 GB Arbeitsspeicher"; \
  Flags: postinstall waituntilterminated skipifsilent unchecked; Check: OfferModelsLowRam
#endif
Filename: "{app}\Rechnungs-Sortierer.exe"; Description: "Rechnungs-Sortierer starten"; \
  Flags: nowait postinstall skipifsilent

[UninstallDelete]
Type: files; Name: "{app}\datenordner.txt"

[Code]
var
  DataDirPage: TInputDirWizardPage;
  KeepPage: TInputOptionWizardPage;

procedure InitializeWizard;
var
  Standard: String;
begin
  // eigene Seite nach der Wahl des Programmordners: Speicherort der Benutzerdaten
  DataDirPage := CreateInputDirPage(wpSelectDir,
    'Speicherort der Benutzerdaten',
    'Wo sollen Einstellungen, Profile, Gelerntes und Protokolle gespeichert werden?',
    'Standard ist der eigene Benutzerordner (AppData). Ein anderer Ort ist praktisch für die Datensicherung ' +
    'oder ein anderes Laufwerk. Liegen am Standard-Ort schon Daten, übernimmt die App sie beim ersten Start. ' +
    'Später ändern: in der App Datei > Speicherort der Benutzerdaten.',
    False, '');
  DataDirPage.Add('Ordner:');
  Standard := GetPreviousData('Benutzerdaten', ExpandConstant('{userappdata}\rechnungs-sortierer'));
  DataDirPage.Values[0] := ExpandConstant('{param:DATENORDNER|' + Standard + '}');

  // nur wenn am gewaehlten Ort schon Benutzerdaten liegen: behalten oder alles ueberschreiben?
  KeepPage := CreateInputOptionPage(DataDirPage.ID,
    'Vorhandene Benutzerdaten',
    'Am gewählten Speicherort liegen schon Einstellungen, Profile und Gelerntes.',
    'Was soll damit geschehen? Beim Überschreiben werden die bisherigen Daten vorher als ZIP neben dem ' +
    'Datenordner gesichert.',
    True, False);
  KeepPage.Add('Benutzerdaten behalten – nur das Programm installieren bzw. aktualisieren (empfohlen)');
  KeepPage.Add('Alles überschreiben – mit den Benutzerdaten aus diesem Setup bzw. mit leeren Standard-' +
    'Einstellungen neu beginnen');
  if CompareText(ExpandConstant('{param:BENUTZERDATEN|behalten}'), 'ueberschreiben') = 0 then
    KeepPage.SelectedValueIndex := 1
  else
    KeepPage.SelectedValueIndex := 0;
end;

function ExistingData(): Boolean;
begin
  Result := FileExists(AddBackslash(DataDirPage.Values[0]) + 'settings.json');
end;

function ShouldSkipPage(PageID: Integer): Boolean;
begin
  Result := (PageID = KeepPage.ID) and not ExistingData();
end;

function OverwriteData(): Boolean;
begin
  Result := ExistingData() and (KeepPage.SelectedValueIndex = 1);
end;

procedure RegisterPreviousData(PreviousDataKey: Integer);
begin
  SetPreviousData(PreviousDataKey, 'Benutzerdaten', DataDirPage.Values[0]);
end;

procedure CurStepChanged(CurStep: TSetupStep);
var
  Lines: TArrayOfString;
begin
  // vor dem Kopieren festhalten: die Schritte danach (Daten/Modelle uebernehmen) nutzen schon diesen Ort
  if CurStep = ssInstall then
  begin
    ForceDirectories(ExpandConstant('{app}'));
    ForceDirectories(DataDirPage.Values[0]);
    SetArrayLength(Lines, 2);
    Lines[0] := '# Speicherort der Benutzerdaten (Rechnungs-Sortierer, beim Setup gewaehlt)';
    Lines[1] := DataDirPage.Values[0];
    SaveStringsToUTF8File(ExpandConstant('{app}\datenordner.txt'), Lines, False);
  end;
end;

var
  DataZipPath: String;

function FindDataZip(): String;
var
  R: TFindRec;
begin
  Result := '';
  if FileExists(ExpandConstant('{tmp}\rechnungs-sortierer-daten.zip')) then
  begin
    Result := ExpandConstant('{tmp}\rechnungs-sortierer-daten.zip');   // in die Setup.exe eingebettet
    exit;
  end;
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

function ImportData(): Boolean;
begin
  // mitgelieferte Daten: in einen leeren Ordner immer, in vorhandene nur bei 'alles ueberschreiben'
  Result := HasDataZip() and ((not ExistingData()) or OverwriteData());
end;

function ResetData(): Boolean;
begin
  Result := (not HasDataZip()) and OverwriteData();
end;

function ImportMode(Param: String): String;
begin
  if OverwriteData() then
    Result := ' --ersetzen'
  else
    Result := '';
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

function NeedOllama(): Boolean;
begin
  // Ollama fehlt (weder Standard-Installation noch im PATH) -> Installation anbieten
  Result := (not FileExists(ExpandConstant('{localappdata}\Programs\Ollama\ollama.exe'))) and
            (FileSearch('ollama.exe', GetEnv('PATH')) = '');
end;

function NeedTesseract(): Boolean;
begin
  // Texterkennung wird normalerweise mitgeliefert (Unterordner tesseract); sonst eine Installation suchen
  Result := (not FileExists(ExpandConstant('{app}\tesseract\tesseract.exe'))) and
            (not FileExists(ExpandConstant('{commonpf64}\Tesseract-OCR\tesseract.exe'))) and
            (not FileExists(ExpandConstant('{commonpf32}\Tesseract-OCR\tesseract.exe'))) and
            (not FileExists(ExpandConstant('{localappdata}\Programs\Tesseract-OCR\tesseract.exe')));
end;

function CanPullModels(): Boolean;
begin
  // Modelle liegen nicht als Datei daneben -> aus dem Internet laden anbieten
  Result := (not HasModelZip()) and FileExists(ExpandConstant('{app}\ki-modelle.txt'));
end;

type
  TMemoryStatusEx = record
    dwLength: DWORD;
    dwMemoryLoad: DWORD;
    ullTotalPhys: Int64;
    ullAvailPhys: Int64;
    ullTotalPageFile: Int64;
    ullAvailPageFile: Int64;
    ullTotalVirtual: Int64;
    ullAvailVirtual: Int64;
    ullAvailExtendedVirtual: Int64;
  end;

function GlobalMemoryStatusEx(var lpBuffer: TMemoryStatusEx): BOOL;
  external 'GlobalMemoryStatusEx@kernel32.dll stdcall';

function RamGB(): Integer;
var
  Status: TMemoryStatusEx;
begin
  // Arbeitsspeicher in GB (aufgerundet); 0 = unbekannt
  Result := 0;
  Status.dwLength := SizeOf(Status);
  if GlobalMemoryStatusEx(Status) then
    Result := Integer((Status.ullTotalPhys + 536870912) div 1073741824);
end;

function EnoughRam(): Boolean;
begin
  // lokale KI-Modelle (4b) brauchen mind. 8 GB; unbekannt = anbieten wie bisher
  Result := (RamGB() = 0) or (RamGB() >= 8);
end;

function OfferOllama(): Boolean;
begin
  Result := NeedOllama() and EnoughRam();
end;

function OfferOllamaLowRam(): Boolean;
begin
  Result := NeedOllama() and (not EnoughRam());
end;

function OfferModels(): Boolean;
begin
  Result := CanPullModels() and EnoughRam();
end;

function OfferModelsLowRam(): Boolean;
begin
  Result := CanPullModels() and (not EnoughRam());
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
