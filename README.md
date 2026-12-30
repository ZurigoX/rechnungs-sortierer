# Rechnungs-Sortierer

Lokales Windows-Programm: PDFs (und Mails, Office-Dateien, Bilder) erkennen, aufteilen und in die bestehende
Lieferanten-Ordnerstruktur ablegen. Alles offline (PyMuPDF, Tesseract, optional Ollama). Oberflaeche (PySide6)
und Kommandozeile.

**Handbuch fuer Benutzer und Administratoren:** [`app/docs/Handbuch.md`](app/docs/Handbuch.md) - in der App
unter *Hilfe > Handbuch* (F1). Dieses README ist die technische Referenz (Entwicklung, Bauen, Weitergeben,
alle Funktionen im Detail).

**Inhalt**
- [Schnellstart (Entwicklung)](#schnellstart-entwicklung)
- [Weitergeben: Voraussetzungen, Bauen, Testen, Fehler beheben](#weitergeben-voraussetzungen-bauen-testen-fehler-beheben)
- [Datenordner (was liegt wo)](#datenordner-was-liegt-wo)
- [Einstellungen (settings.json)](#einstellungen-settingsjson)
- [Oberflaeche](#oberflaeche) und die folgenden Kapitel zu einzelnen Funktionen
- [Kommandozeile](#kurzanleitung-kommandozeile-mit-eingerichtetem-profil)
- [KI (Ollama)](#ki-ollama-optional)
- [Tests](#tests), [Datenschutz](#datenschutz)

## Schnellstart (Entwicklung)
Voraussetzungen: Windows 10/11 (64 Bit), Python 3.13, Tesseract (`winget install UB-Mannheim.TesseractOCR`),
optional Ollama (`winget install Ollama.Ollama`).

    py -3.13 -m venv .venv
    .venv\Scripts\activate            (Eingabeaufforderung; in PowerShell: .venv\Scripts\Activate.ps1)
    pip install -r requirements.txt
    python -m pytest -q               (alle Tests, ca. 1 Minute)
    start_gui.bat                     (oder: python -m app.gui)

Einstellungen und Listen liegen unter `%APPDATA%\rechnungs-sortierer` (siehe *Datenordner*). Fuer Tests kann
der Ordner mit der Umgebungsvariablen `RS_DATA_DIR` umgelenkt werden. `RS_DATA_DIR` ist eine **Umgebungsvariable**,
kein Befehl: in PowerShell `$env:RS_DATA_DIR = "C:\Temp\rs-test"`, in der Eingabeaufforderung
`set RS_DATA_DIR=C:\Temp\rs-test` - gilt nur fuer dieses Fenster.

## Weitergeben: Voraussetzungen, Bauen, Testen, Fehler beheben

### Drei Wege
| Weg | Menue / Befehl | Ergebnis | Zielrechner braucht |
|---|---|---|---|
| **A Programm bauen** (empfohlen) | *Datei > Programm bauen* bzw. `python packaging\bauen.py pyinstaller --setup` | `Rechnungs-Sortierer-Setup_<Version>_<Variante>[_mit-Daten].exe` und/oder ZIP mit `Installieren.bat` | nichts (kein Python, kein Internet); Ollama nur fuer KI |
| **B Ganze App exportieren** | *Datei > Ganze App exportieren* bzw. `python -m app.cli --app-export` | ZIP mit `Installieren.bat`, Quellcode und (optional) Benutzerdaten | Internet (Python 3.13, Pakete und Tesseract werden per winget/pip installiert) |
| **C Nur Benutzerdaten** | *Datei > Nur Benutzerdaten exportieren* bzw. `Daten_exportieren.bat` | `rechnungs-sortierer-daten_JJJJ-MM-TT.zip` (+ Modell-ZIP) | eine installierte App (Import: *Datei > Benutzerdaten importieren*) |

Im **fertigen Programm** (Weg A installiert) verpackt *Ganze App exportieren* den Programmordner selbst - der
naechste Rechner braucht dann ebenfalls kein Python. Das Handbuch (`app/docs/Handbuch.md`) geht bei allen
Wegen mit.

### Voraussetzungen
**Bau-Rechner (Weg A):**

| Was | Wofuer | Installieren / Hinweis |
|---|---|---|
| Windows 10/11 64 Bit | gebaut wird nur unter Windows (sonst GitHub Actions) | - |
| Python 3.13 mit `.venv` und `pip install -r requirements.txt` | Programm und alle Pakete | siehe Schnellstart |
| PyInstaller ≥ 6.10 **oder** Nuitka ≥ 2.4 | Programm uebersetzen | installiert `bauen.py` selbst (braucht Internet); Nuitka laedt beim ersten Mal einen C-Compiler |
| Inno Setup 6 (mit Sprache Deutsch) | nur fuer die Setup.exe | `winget install JRSoftware.InnoSetup`; danach App neu starten |
| Tesseract mit `deu`, `eng`, `osd` | wird ins Programm mitgepackt | `winget install UB-Mannheim.TesseractOCR`; fehlt es, baut `bauen.py` trotzdem (WARNUNG), Texterkennung fehlt dann im Paket |
| Zusatzpakete `extract-msg`, `xlrd`, `pillow-heif`, `pywin32` | .msg, .xls, .heic, Office-Vorschau | in `requirements.txt`; fehlen sie, fehlen diese Dateiarten im gebauten Programm |
| 3 GB freier Platz (+ Groesse der KI-Modelle) | `build\`, `dist\`, Paket | Ziel fuer Modelle nicht FAT32 (max. 4 GB je Datei) |
| Ollama mit den Modellen | nur wenn KI-Modelle mitgenommen werden | Modelle in `%USERPROFILE%\.ollama\models` bzw. `OLLAMA_MODELS` |

Alles auf einmal pruefen: **Datei > Programm bauen > Voraussetzungen pruefen…** bzw.

    python packaging\bauen.py pruefen            (mit Probe-Uebersetzung von setup.iss, wenige Sekunden)
    python packaging\bauen.py pruefen --ohne-iscc

Zeigt je Punkt OK / HINWEIS / FEHLT mit Grund; fehlendes Inno Setup oder Tesseract laesst sich im Fenster per
Knopf installieren. Rueckgabecode 1, wenn etwas Noetiges fehlt.

**Zielrechner:** Windows 10/11 64 Bit, ca. 1 GB frei (mit KI-Modellen deren Groesse dazu), keine
Administratorrechte noetig (Installation nach `%LOCALAPPDATA%\Programs\Rechnungs-Sortierer`). Fuer KI: Ollama
und genug Arbeitsspeicher (7-9b-Modelle: ab 16 GB RAM empfohlen, Grafikkarte optional). Fuer automatische
Installationen (Tesseract, Ollama, bei Weg B Python): `winget` (*App-Installer* aus dem Microsoft Store, bei
Windows 11 dabei) und Internet.

### Weg A: Programm bauen (PyInstaller oder Nuitka)
Fuer Rechner ohne Python wird das Programm als Ordner mit `Rechnungs-Sortierer.exe` gebaut - mit
Python, allen Paketen und (falls auf dem Bau-Rechner installiert) Tesseract samt deutschen und englischen
Sprachdaten. Bauen nur unter Windows - am einfachsten in der App: **Datei > Programm bauen** (PyInstaller,
Nuitka, Haken *mit Setup*; die Tooltips erklaeren die Varianten, Ausgabe im Protokoll, danach *Ordner
oeffnen*). Oder von Hand:

    packaging\bauen_pyinstaller.bat      (PyInstaller, Modus "ein Ordner", wenige Minuten)
    packaging\bauen_nuitka.bat           (Nuitka: Python-Code nach C uebersetzt, 20-60 Minuten)
    python packaging\bauen.py pyinstaller|nuitka [--setup] [--ohne-tesseract] [--ziel ORDNER] [--daten]
                               [--modelle M1 M2 ...] [--modelle-internet] [--download]
    python packaging\bauen.py pruefen [--ohne-iscc]

`--ziel`: Setup/Paket (und Modell-ZIP) direkt dorthin schreiben; `--daten`: Benutzerdaten in die Setup.exe
bzw. ins Paket; `--modelle`: diese Ollama-Modelle mitnehmen, mit `--modelle-internet` stattdessen auf dem
Zielrechner laden. Der Bau zeigt `SCHRITT x/y`, bei Fehlern am Schluss `FEHLER: <Werkzeug> ist mit Code N
abgebrochen` mit der Meldung des Werkzeugs.

Ergebnis in `dist\`: Programmordner, ZIP mit `Installieren.bat` (kopiert nach
`%LOCALAPPDATA%\Programs\Rechnungs-Sortierer`, Verknuepfungen, Daten-Import) und mit `--setup` eine
`Rechnungs-Sortierer-Setup_<Version>_<Variante>.exe` (Inno Setup 6: `winget install JRSoftware.InnoSetup`).
Liegt ein `rechnungs-sortierer-daten_*.zip` neben der Setup-Datei, werden die Daten uebernommen.
- PyInstaller: `Rechnungs-Sortierer.exe` (Oberflaeche) und `rs.exe` (Kommandozeile, z. B. `rs --profile`).
- Nuitka: eine `Rechnungs-Sortierer.exe`; Kommandozeile mit `Rechnungs-Sortierer.exe cli ...` oder `rs.cmd ...`.
- Automatisch bauen: GitHub > Actions > "Windows-Programm bauen" > Run workflow (Nuitka optional); Setup und
  ZIP unter "Artifacts". Ein Tag `v*` baut und veroeffentlicht die Download-Version (siehe unten).
- *Datei > Ganze App exportieren* im fertigen Programm verpackt den Programmordner selbst (+ Daten): der
  neue Rechner braucht dann weder Python noch Internet.
Groesse etwa 250-450 MB (vor allem Qt/PySide6 und PyMuPDF). Virenscanner melden gepackte Programme
selten faelschlich; die Variante "ein Ordner" ist dafuer weniger anfaellig als eine einzelne .exe.

### KI-Modelle mitnehmen (Ollama)
Beim Export (*Ganze App exportieren* und *Nur Benutzerdaten exportieren*) erscheint, wenn Ollama-Modelle
installiert sind, der Dialog **KI-Modelle mitnehmen**: je Modell Groesse und die Durchschnittswerte aus den
KI-Vergleichen (Treffer %, Note, Sekunden, Anzahl Messungen, Zeitraum; je Variante Text/Bild/beides). Oben
einstellbar: **Durchschnitt ueber die letzten X Messungen** (0 = alle; wird gemerkt). Vorgewaehlt sind die
eingestellten Modelle; unten steht die Gesamtgroesse (gemeinsame Bausteine zaehlen einmal). Spalten per Klick
auf die Ueberschrift sortierbar (Grösse, Treffer % … als Zahl); Knoepfe *Alle* / *Keine*.

- *Datei > Programm bauen* (PyInstaller/Nuitka): fragt nach Benutzerdaten und KI-Modellen; im Modell-Dialog
  unten waehlbar: **als Datei mitnehmen** oder **auf dem neuen Rechner aus dem Internet laden** (`ollama pull`).
  - *Mit Setup* (Haken, braucht Inno Setup): **eine** Datei `Rechnungs-Sortierer-Setup_…_mit-Daten.exe` -
    Programm und Benutzerdaten stecken darin, Doppelklick installiert alles. KI-Modelle passen nicht in eine
    EXE (mehrere GB): als Datei liegen sie als `rechnungs-sortierer-modelle_….zip` daneben (die Setup.exe spielt
    sie ein); bei *aus dem Internet* bietet die Setup.exe am Schluss «KI einrichten» an - die Modelle sind dort
    vorgewaehlt, das Fenster zeigt auch, ob sie auf diesen PC passen.
  - *Ohne Setup*: ZIP-Paket mit `Installieren.bat` (Modelle im Ordner `ki-modelle` bzw. `ki-modelle.txt`).
  - Rueckmeldung waehrend des Bauens: Statuszeile mit *Schritt x/y*, Balken (Prozent beim Schreiben/Kopieren
    der Modelle, sonst laufend), Laufzeit und «arbeitet, letzte Meldung vor … s»; lange stille Arbeiten melden
    alle 10-20 s «laeuft noch». Grosse Dateien (Paket mit Modellen, Modell-ZIP) werden direkt in den gewaehlten
    Ordner geschrieben (nicht erst nach `dist\` und dann nochmals kopiert). Am Schluss steht im Protokoll und im
    Fertig-Fenster, welche KI-Modelle wirklich im Paket bzw. in der Modell-ZIP sind («KI-Modelle geprueft: …»).
  - Ist das Ziel FAT32 (viele USB-Sticks) und wird eine Datei groesser als 4 GB, warnt die App vorher. Scheitert
    das Kopieren ins Ziel, steht im Protokoll, wo die Dateien liegen (`dist\`). *Ordner oeffnen* im
    Fertig-Fenster oeffnet den gewaehlten Ordner.
- *Ganze App*: die Modelle kommen als Ordner `ki-modelle` ins Installationspaket; `Installieren.bat` spielt
  sie ohne Internet ein (dann entfaellt die Frage nach dem Herunterladen).
- *Nur Benutzerdaten*: zusaetzlich `rechnungs-sortierer-modelle_JJJJ-MM-TT.zip` neben dem Datenpaket; beim
  Import des Datenpakets fragt die App, ob sie die Modelle daneben einspielen soll. Sonst: *Datei > KI-Modelle
  importieren…*

Der Dialog erscheint immer, wenn Ollama laeuft, Modell-Dateien da sind oder Bewertungen gespeichert sind.
Findet die App die Modell-Dateien nicht (Ollama kennt die Modelle aber), steht das oben im Dialog: mit
*Ordner der Modelle…* den Ordner waehlen, der `manifests` und `blobs` enthaelt (wird gemerkt). Gesucht wird
in: dieser Einstellung, `OLLAMA_MODELS` (auch aus der Windows-Registry, falls erst nach dem Start der App
gesetzt), `%USERPROFILE%\.ollama\models`.

Kopiert werden die Dateien aus `%USERPROFILE%\.ollama\models` (bzw. `OLLAMA_MODELS`), unkomprimiert (Modelle
lassen sich nicht weiter packen - ein 9b-Modell braucht ca. 6 GB). Beim Einspielen wird jeder Baustein an
seiner Pruefsumme kontrolliert; vorhandene werden uebersprungen. Ollama muss auf dem neuen Rechner installiert
sein (oder danach installiert werden) - die Modelle sind dann sofort in `ollama list`.

Kommandozeile:

    python -m app.cli --modelle --messungen 20
    python -m app.cli --app-export --mit-modellen qwen3.5:9b gemma3:4b
    python -m app.cli --daten-export --mit-modellen qwen3.5:9b
    python -m app.cli --modelle-import D:\rechnungs-sortierer-modelle_2026-12-18.zip

### Download-Version (GitHub-Release)
Auf GitHub unter *Releases* liegt eine fertige **`Rechnungs-Sortierer-Setup.exe`** (immer die neueste:
`https://github.com/<besitzer>/<repo>/releases/latest/download/Rechnungs-Sortierer-Setup.exe`):
- Programm (PyInstaller) mit Texterkennung, Handbuch und gemeinsamem Gelerntem (`gemeinsam\beitraege`),
  **ohne** Benutzerdaten.
- Beim ersten Start (nur wenn es noch keine Einstellungen gibt) wird aus `standard_einstellungen.json` ein Profil
  **Standard** angelegt: Eingang, Ablage, Archiv, Unbekannt unter `%USERPROFILE%\Documents\Rechnungs-Sortierer`
  (Ordner werden angelegt), ein Empfaenger «Empfaenger (Namen eintragen)», KI *nur wenn unsicher* mit
  **qwen3.5:4b** als Text- **und** Bildmodell. Vorlage: `packaging\download\standard_einstellungen.json`.
- Das Modell (ca. 3.4 GB) ist nicht in der Setup.exe (GitHub erlaubt hoechstens 2 GB je Datei): das Setup bietet
  am Schluss an, Ollama zu installieren und `qwen3.5:4b` zu laden (Ollama wird dafuer bei Bedarf gestartet).

Veroeffentlichen: Tag pushen - `git tag v1.0.0` und `git push origin v1.0.0` - oder *Actions >
Download-Version veroeffentlichen > Run workflow* (mit Tag). Der Workflow (`.github/workflows/release.yml`)
testet, prueft die Voraussetzungen, baut `python packaging\bauen.py pyinstaller --download` und legt die Datei
ins Release. Lokal dasselbe: `python packaging\bauen.py pyinstaller --download` -> `dist\Rechnungs-Sortierer-Setup.exe`.

**Release Candidate (RC):** Version in `app/__init__.py` mit `-rc1` (z. B. `"1.2.2-rc1 (2026-12-21)"`) und Tag
mit `-rc` pushen: `git tag v1.2.2-rc1`, `git push origin v1.2.2-rc1`. Der Workflow veroeffentlicht ihn als
*Pre-release* (nicht *Latest*). Die App bietet ihn nur Benutzern mit *Hilfe > Update-Kanal > Release Candidate* an;
alle anderen sehen weiter nur stabile Releases. Reihenfolge: `1.2.2-rc1 < 1.2.2-rc2 < 1.2.2`, d. h. das spaetere
Release `v1.2.2` ersetzt den RC auch im RC-Kanal. Die Windows-Dateiversion nimmt nur die Zahlen (`1.2.2`).

### Update aus der App (GitHub)
*Hilfe > Nach Updates suchen…* fragt GitHub nach dem neuesten Release (`update_repo`, Standard
`ZurigoX/rechnungs-sortierer`). Ist es neuer als die laufende Version, zeigt die App die Release-Notizen, laedt
`Rechnungs-Sortierer-Setup.exe` mit Fortschritt herunter (prueft Groesse und - wenn GitHub sie nennt - die
SHA-256-Pruefsumme), schliesst sich (fragt vorher wie immer nach dem Ablegen) und startet das Setup mit
`/BENUTZERDATEN=behalten` und dem bisherigen Speicherort: Einstellungen, Profile und Gelerntes bleiben. Beim Start
sucht die App hoechstens einmal am Tag still nach Updates (`update_pruefen`); gibt es eines, erscheint oben der Knopf
**⬆ Update vX.Y.Z**. Voraussetzung: das Release enthaelt die Datei (Workflow *Download-Version veroeffentlichen*).

**Update-Kanal** (*Hilfe > Update-Kanal*, `update_kanal`): *Release (stabil)* (`release`, Standard) fragt GitHub
nach dem Release *Latest* - Pre-releases nie; *Release Candidate* (`rc`) liest die letzten 30 Releases und nimmt
die hoechste Version mit Setup-Datei, Release Candidates eingeschlossen (Entwuerfe nicht). Ein RC wird im Dialog
und am Knopf als «(RC)» bezeichnet. Zurueck auf *Release*: die App bietet erst die naechste stabile Version an, die
neuer ist (aeltere stabile Version von Hand von GitHub installieren).

**Privates Repo - mit Token:** Auf GitHub *Settings > Developer settings > Personal access tokens > Fine-grained
tokens > Generate new token*: *Repository access: Only select repositories* = dieses Repo, *Permissions >
Repository permissions > Contents: Read-only* (Metadata kommt von selbst), Ablaufdatum waehlen. Den Token
(`github_pat_…`) gibt die App so mit:
- **je Rechner in der App:** *Hilfe > Update-Zugang (GitHub-Token)…* - wird geprueft und unter Windows mit DPAPI
  verschluesselt in `settings.json` gespeichert (`update_token`; nur dieser Windows-Benutzer kann ihn lesen; leer
  lassen = entfernen);
- **oder beim Bauen fuer alle:** Secret `RS_UPDATE_TOKEN` im Repo anlegen (*Settings > Secrets and variables >
  Actions*) bzw. lokal `$env:RS_UPDATE_TOKEN = "github_pat_…"` vor `bauen.py`: der Token liegt dann als
  `update_token.txt` im Programmordner. **Achtung:** wer das Programm hat, kann diesen Token lesen und damit das
  Repo (Code und Releases) lesen - nur mit Leserecht und nur fuer dieses Repo anlegen, bei Bedarf auf GitHub
  widerrufen;
- oder Umgebungsvariable `RS_GITHUB_TOKEN`.
Mit Token laedt die App die Datei ueber die GitHub-API; der Weiterleitung zum Download-Speicher folgt sie ohne
Token. Meldungen: «lehnt den Token ab» = falsch/abgelaufen, «darf das nicht» = Recht *Contents: Read-only* fehlt,
«keinen Zugriff auf dieses Repo» = Token fuer ein anderes Repo. In der Python-Version bietet die App nur
die Release-Seite an (Update dort mit `git pull`).

### Testen
Vor dem Weitergeben, in dieser Reihenfolge:
1. **Tests:** `python -m pytest -q` (alle gruen; laufen auch ohne Bildschirm mit `QT_QPA_PLATFORM=offscreen`).
2. **Voraussetzungen:** `python packaging\bauen.py pruefen` - u. a. wird `setup.iss` probeweise mit Inno Setup
   uebersetzt (mit und ohne Daten/Modell-Liste). Ein Fehler im Setup-Skript zeigt sich so in Sekunden statt
   nach dem ganzen Bau. Auch beim Bauen mit Setup wird `setup.iss` vorab geprueft.
3. **Bauen:** `bauen.py` startet am Schluss das gebaute Programm einmal (`rs.exe --version`) - scheitert das,
   bricht der Bau mit «Test des gebauten Programms fehlgeschlagen» ab.
4. **Oberflaeche des gebauten Programms starten:** `dist\Rechnungs-Sortierer-pyinstaller\Rechnungs-Sortierer.exe`
   - Fenster erscheint, *Hilfe > Über* zeigt Version und «fertiges Programm», *Hilfe > Handbuch* oeffnet sich,
   *Hilfe > Systempruefung* zeigt Texterkennung ✔. Probleme stehen in `%APPDATA%\rechnungs-sortierer\fehler.log`.
5. **Installation an einem sauberen Windows pruefen** (ohne den Bau-Rechner zu veraendern): *Windows-Sandbox*
   (Windows Pro/Enterprise: *Windows-Features aktivieren oder deaktivieren > Windows-Sandbox*) oder eine VM.
   Setup.exe hineinkopieren und starten; mit Protokoll: `Setup.exe /LOG="%TEMP%\rs-setup.log"`.
   Pruefen: Startmenue-Eintrag, Programmstart, uebernommene Profile (bei `_mit-Daten`), *Hilfe > Systempruefung*,
   Deinstallation ueber *Einstellungen > Apps*. Hinweis: in der Sandbox gibt es kein `winget` - die Knoepfe zum
   Installieren von Ollama/Tesseract dort nicht als Fehler werten (Ollama wird dann direkt geladen).
6. **KI-Modelle:** im Fertig-Fenster bzw. Protokoll steht «KI-Modelle geprueft: …» mit Anzahl Bausteinen und
   Groesse. Auf dem Zielrechner: `ollama list` zeigt die Modelle; in der App *KI > Verbindung testen*.
7. **Echte Daten:** einen kleinen Eingang mit wenigen Test-PDFs erkennen und ablegen, *Rueckgaengig* pruefen.

### Fehler beheben
| Meldung / Symptom | Ursache | Loesung |
|---|---|---|
| «FEHLER: ISCC.exe ist mit Code 2 abgebrochen» + «Error on line N in setup.iss» | Fehler im Setup-Skript | Zeile N in `packaging\setup.iss` ansehen. Haeufig: `{…}` in einem `{ }`-Kommentar im `[Code]`-Teil (Kommentare dort mit `//`), fehlende Funktion zu `Check:`/`{code:…}`, `#ifdef` ohne `#endif`. Danach `bauen.py pruefen`. Datei als UTF-8 **mit BOM** speichern (Umlaute). |
| ISCC Code 1 | Aufruf falsch (Pfad, Parameter) | Befehlszeile im Protokoll pruefen; Leerzeichen in Pfaden? |
| «Inno Setup ist nicht installiert» | ISCC.exe nicht gefunden | `winget install JRSoftware.InnoSetup`, App neu starten; gesucht wird in `PATH`, `Program Files (x86)\Inno Setup 6`, `%LOCALAPPDATA%\Programs\Inno Setup 6` |
| «German.isl fehlt» | unvollstaendige Inno-Installation | Inno Setup neu installieren |
| «WARNUNG: Tesseract … nicht gefunden» | Tesseract fehlt auf dem Bau-Rechner | installieren, neu bauen - oder auf dem Zielrechner *Systempruefung > Installieren* |
| «Test des gebauten Programms fehlgeschlagen» / `ModuleNotFoundError` beim Start der EXE | PyInstaller hat ein Modul nicht erkannt | Modul in `hidden` in `packaging\rechnungs_sortierer.spec` eintragen (bzw. `--include-package` bei Nuitka), neu bauen |
| `PermissionError` / «Zugriff verweigert» in `dist\` | gebautes Programm laeuft noch oder Explorer/Virenscanner haelt Dateien | Programm schliessen, Fenster auf `dist\` schliessen, nochmals |
| pip / PyInstaller-Installation scheitert | kein Internet, Proxy | `pip install pyinstaller` von Hand (ggf. mit `--proxy`) |
| Nuitka: Compiler-Download scheitert oder dauert ewig | Internet/Virenscanner | PyInstaller verwenden; Nuitka-Cache `%LOCALAPPDATA%\Nuitka` loeschen |
| Datei groesser als 4 GB laesst sich nicht schreiben | Ziel ist FAT32 (USB-Stick) | Stick mit exFAT/NTFS formatieren oder Modelle *aus dem Internet laden* lassen |
| Windows: «Der Computer wurde durch Windows geschuetzt» | unsignierte Setup.exe (SmartScreen) | *Weitere Informationen > Trotzdem ausfuehren* |
| Virenscanner meldet die EXE | gepackte Python-Programme werden selten falsch erkannt | PyInstaller-Variante «ein Ordner» (Standard) nehmen; Datei beim Virenscanner freigeben |
| PowerShell: `RS_DATA_DIR` «ist nicht als Name eines Cmdlet … erkannt» | Variable wie ein Befehl eingegeben | `$env:RS_DATA_DIR = "C:\Pfad"` |
| `Installieren.bat`: «Ausfuehrung von Skripts ist deaktiviert» | Execution Policy | `Installieren.bat` (nicht die .ps1) starten - sie ruft PowerShell mit `-ExecutionPolicy Bypass` auf |
| Neuer Rechner: KI-Modelle fehlen in der App | Ollama nicht installiert oder laeuft nicht | *Hilfe > Systempruefung*: Ollama installieren/starten; `ollama list` |
| Neuer Rechner: Ordner fehlen (Eingang, Ablage, N:\) | Laufwerk nicht verbunden, andere Pfade | Laufwerk verbinden oder *Datei > Profile verwalten*; die App stuerzt nicht ab, sie meldet den Ordner |
| Scans: «Failed loading language 'deu'» / «Error opening data file …tessdata"/deu.traineddata», obwohl die Systempruefung gruen war (bis 1.0.1) | eigener Ordner `tessdata` im Datenordner hatte nur einen Teil der Sprachen (z. B. aus einem Datenpaket); unter Windows zudem Anfuehrungszeichen im Pfad | ab 1.0.2 behoben: die App nimmt den Ordner, in dem alle Sprachen liegen, und uebergibt ihn ohne Anfuehrungszeichen; *Hilfe > Systempruefung* prueft genau diesen Ordner (`tesseract --list-langs`) |
| Setup bricht ab / unklar warum | - | Setup mit `/LOG="%TEMP%\rs-setup.log"` starten, Protokoll lesen |

### Systempruefung (Zielrechner)
*Hilfe > Systempruefung* zeigt, ob alles da ist: Texterkennung (Tesseract mit Deutsch/Englisch, `osd` fuer
gedrehte Scans), KI (Ollama installiert und laeuft), KI-Modelle (Dateien und was Ollama meldet; eingestellte
Modelle, die fehlen) und die Ordner des Profils (Eingang, Ablagen, Unbekannt, Archiv, Steuerordner).
Fehlendes laesst sich dort per Knopf installieren (winget; Ollama notfalls direkt von ollama.com). Beim ersten
Start einer neuen Version oeffnet sich die Pruefung selbst, wenn Wichtiges fehlt. Auch das Setup und
`Installieren.bat` bieten am Schluss an, Ollama bzw. Tesseract zu installieren, wenn sie fehlen. Wichtig:
ohne laufendes Ollama sieht die App keine KI-Modelle, auch wenn die Dateien schon kopiert sind.
Kommandozeile: `python -m app.cli --systempruefung`, `--installieren ollama tesseract`.

### Installation aus dem Python-Paket (Weg B) und Benutzerdaten (Weg C)
1. Alter Rechner: `Daten_exportieren.bat` (bzw. `python -m app.cli --daten-export`) -> auf dem Desktop
   liegt `rechnungs-sortierer-daten_JJJJ-MM-TT.zip`. Einfacher: **Datei > Ganze App exportieren…** (oder
   `python -m app.cli --app-export`) schreibt EIN Installationspaket mit Programm UND Benutzerdaten.
2. Installationspaket ohne Daten: `python installer/paket_bauen.py` bzw. `--app-export ZIEL --ohne-daten`.
3. Neuer Rechner: Paket entpacken (Daten-ZIP liegt schon darin oder daneben legen), `Installieren.bat`
   doppelklicken. Der Installer (PowerShell, ohne Administratorrechte, Protokoll in `%TEMP%`) installiert bei
   Bedarf Python 3.13 und Tesseract (winget), richtet `.venv` ein, laedt deutsche/englische Sprachdaten,
   uebernimmt das Datenpaket, installiert auf Wunsch Ollama, legt Desktop-/Startmenue-Verknuepfungen und einen
   Eintrag unter *Apps* (Deinstallieren) an. Ziel: `%LOCALAPPDATA%\Programs\Rechnungs-Sortierer`.
   Danach meldet er Ordner aus den Einstellungen, die es auf dem neuen Rechner nicht gibt.
Ein Datenpaket kann auch spaeter eingespielt werden: `python -m app.cli --daten-import PFAD.zip`
(bisherige Daten werden vorher als `rechnungs-sortierer-sicherung_*.zip` gesichert).

## Datenordner (was liegt wo)
Standard: `%APPDATA%\rechnungs-sortierer`. *Hilfe > Über* zeigt den Pfad. Reihenfolge: Umgebungsvariable
`RS_DATA_DIR` (Tests), sonst der bei der Installation gewaehlte Ort, sonst der Standard.

**Speicherort waehlen:** Das Setup hat eine eigene Seite *Speicherort der Benutzerdaten* (still:
`Setup.exe /VERYSILENT /DATENORDNER="D:\Daten\Rechnungs-Sortierer"`), `Installieren.bat` fragt danach. Der Ort steht
in `datenordner.txt` im Programmordner (eine Zeile, `%VARIABLEN%` erlaubt; `#` = Kommentar). Ist der neue Ort leer
und liegen am Standard-Ort Daten, kopiert die App sie beim ersten Start hinueber (der alte Ordner bleibt).
**Vorhandene Benutzerdaten** am gewaehlten Ort: Das Setup fragt (eigene Seite) *Benutzerdaten behalten* (Standard,
nur Programm installieren/aktualisieren) oder *Alles ueberschreiben* - mit den Daten aus dem Setup (`_mit-Daten`)
bzw. ohne mitgelieferte Daten mit leeren Standard-Einstellungen; die bisherigen Daten werden vorher als
`rechnungs-sortierer-sicherung_*.zip` neben dem Datenordner gesichert (still: `/BENUTZERDATEN=ueberschreiben`).
`Installieren.bat` fragt ebenso. Kommandozeile: `--daten-import PAKET.zip --ersetzen`, `--daten-zuruecksetzen`.
Spaeter aendern: *Datei > Speicherort der Benutzerdaten…* bzw. `--datenordner ORDNER` (kopiert die Daten, gilt ab
dem naechsten Start; `--datenordner standard` = zurueck, `--datenordner` ohne Ordner zeigt ihn an).

| Datei / Ordner | Inhalt |
|---|---|
| `settings.json` | Einstellungen und Profile (siehe unten) |
| `kategorien.json`, `dokumenttypen.json`, `lieferanten.json`, `steuer_marker.json` | Listen (Menue *Listen*) |
| `gelernt.json`, `tabellen_vorlagen.json` | Gelerntes: Regeln, Beschriftungen, Lagen, IBAN, Logos; Spaltenvorlagen |
| `ki_beispiele.jsonl`, `ki_bewertungen.jsonl` | KI-Beispiele aus Korrekturen; Bewertungen der KI-Vergleiche |
| `ki_faehigkeiten.json` | gemerkte Faehigkeiten je Ollama-Modell (Text/Bild) und Digest; loeschen = neu fragen |
| `sitzungen\<Profil>.json` | gespeicherte Liste je Profil (mit Ausgeblendetem und zum Loeschen Vorgemerktem) |
| `protokolle\` | Ablage-Protokolle (CSV) fuer *Rueckgaengig* auf der Kommandozeile |
| `sortierer.db` | Verlauf/Duplikat-Erkennung |
| `fenster.json` | Fenstergroessen und Aufteilung |
| `tessdata\` | eigene Sprachdaten fuer Tesseract |
| `cache\`, `seitencache\`, `vorschau\`, `anhaenge\`, `gedreht\` | Zwischenspeicher (lokale Kopien, OCR-Text, Vorschau-PDFs, Mail-Anhaenge, gedrehte Scans) |
| `fehler.log`, `debug.log`, `haenger.log`, `office_haenger.json` | Fehlersuche (begrenzt, siehe *Protokolle klein halten*) |
| `sicherung\` | Sicherungen vor *Gelerntes zuruecksetzen* |

Das Datenpaket (Export) enthaelt den ganzen Datenordner ausser `fehler.log` - also auch die Zwischenspeicher
(siehe *Datenschutz*).

## Einstellungen (settings.json)
Meist in der Oberflaeche einstellbar; sonst `python -m app.cli --einstellen name=wert` oder die Datei bei
geschlossener App bearbeiten. Profil-Werte (`--profil P --einstellen …`) gehen den allgemeinen vor.

| Schluessel | Standard | Bedeutung |
|---|---|---|
| `input_dir`, `target_dir`, `archive_dir`, `unbekannt_dir` | leer | Eingang, Ablage, Archiv, Unbekannt (ohne Profil) |
| `profile`, `aktives_profil`, `start_profil`, `letztes_profil` | | Profile; Standard fuer Kommandozeile; Startprofil der Oberflaeche; zuletzt verwendet |
| `ocr_languages`, `ocr_dpi`, `ocr_drehen`, `min_text_chars` | `deu+eng`, 300, an, 30 | Texterkennung: Sprachen, Aufloesung, gedrehte Seiten aufrichten, ab wie wenig Text eine Seite als Scan gilt |
| `ocr_parallel` | 0 | so viele Scan-Seiten gleichzeitig erkennen; 0 = automatisch (halbe Thread-Zahl, hoechstens 8; PCs bis 8 Threads hoechstens 2), 1 = Seite fuer Seite wie frueher |
| `tesseract_cmd` | leer = suchen | Pfad zu `tesseract.exe` |
| `ocr_textebene` | an | abgelegte PDFs durchsuchbar machen |
| `ki_modus` | `aus` | `aus` / `auto` / `immer` (Menue *KI*) |
| `ollama_url`, `ollama_model`, `ollama_vision_model` | `http://127.0.0.1:11434`, `qwen2.5:7b`, leer | Ollama-Adresse (`localhost` wird beim Laden auf `127.0.0.1` umgestellt), Text- und Bildmodell |
| `ollama_timeout`, `ollama_kontext` | 120, 16384 | Zeitlimit je Anfrage (s), Kontextlaenge (Menue *KI*) |
| `ki_rechner` | `auto` | KI rechnet auf `auto` (erkennen) / `cpu` (nur Prozessor) / `gpu` - siehe *KI ohne Grafikkarte* |
| `ki_hintergrund` | true | Oberflaeche: Liste sofort zeigen, KI ergaenzt unsichere Dokumente danach (*KI › KI im Hintergrund*) |
| `ki_beispiele`, `ki_logos_lernen`, `lernen_beim_pruefen` | an | aus Korrekturen lernen; Logos lernen, wenn KI und Regeln einig; beim Abhaken lernen |
| `ki_fragen_modelle`, `ki_fragen_variante` | | zuletzt gewaehlte Modelle/Variante bei *KI fragen* |
| `ki_fragen_standard` | leer | bei *KI fragen* standardmaessig angekreuzte Modelle (*KI > KI fragen: Standard-Modelle…*) |
| `ollama_modelle_ordner` | leer | Ordner der Ollama-Modelle, falls nicht automatisch gefunden |
| `ki_export_messungen`, `ki_export_art` | 20, `datei` | Modelle mitnehmen: Durchschnitt ueber X Messungen; als Datei oder `internet` |
| `ablage_vorlage`, `name_lang`, `name_kurz`, `dateiname` | siehe *Ordner und Dateinamen* | Vorlagen fuer Ordner und Dateinamen |
| `typ_unterordner`, `rechtsform_entfernen`, `max_dateiname` | `auto`, an, 150 | Typ-Unterordner; «AG/GmbH» bei neuen Ordnern weglassen; max. Laenge des Dateinamens |
| `eigene_namen` | leer | Namen, die nie Lieferant sind |
| `metadaten_xml` | aus | XML neben dem PDF |
| `stempel_name`, `stempel_ort` | leer (= Windows-Benutzer), `automatisch` | Bezahlt-Stempel |
| `neue_automatisch`, `abgelegte_ausblenden` | an | neue Dateien selbst erkennen; Abgelegtes aus der Liste nehmen |
| `kopie_verlauf` | | letzte 20 Ordner fuer *Zweiter Ort* |
| `bau_setup`, `ordner_installation`, `ordner_daten` | an | *Programm bauen* mit Setup; zuletzt gewaehlte Ordner |
| `debug_protokoll`, `systempruefung_version` | aus | Debug-Protokoll; Systempruefung fuer diese Version schon gezeigt |
| `protokoll_max_mb`, `protokoll_anzahl`, `protokoll_tage` | 5, 3, 30 | debug.log wechseln ab MB (fehler.log/haenger.log ab 1 MB); so viele alte Dateien behalten; alte Dateien nach Tagen loeschen |
| `ablage_protokoll_monate`, `protokoll_letzte_pflege` | 3, leer | Ablage-Protokolle aelter als Monate je Jahr zusammenfuehren; Datum des letzten Aufraeumens |
| `update_kanal` | `release` | Update-Kanal: `release` (nur stabile) oder `rc` (auch Release Candidates) |
| `update_repo`, `update_pruefen`, `update_letzte_pruefung` | `ZurigoX/rechnungs-sortierer`, an, leer | Update aus der App: GitHub-Repo; beim Start einmal am Tag suchen; Datum der letzten Suche |
| `update_token` | leer | GitHub-Token fuer ein privates Repo (Windows: DPAPI-verschluesselt; *Hilfe > Update-Zugang*) |
| `beitrag_id`, `gemeinsam_ordner` | (automatisch) | Gelerntes teilen: eigene Beitrags-ID; zuletzt gewaehlter gemeinsamer Ordner |

## Oberflaeche
Start: Doppelklick auf `start_gui.bat` (oder `python -m app.gui`, optional `--profil NAME`, `--no-ocr`,
`--ohne-start`). Die Version steht im Fenstertitel, unten rechts und unter *Hilfe > Über*.
Beim Start, beim Wechsel des Profils und wenn der Eingangsordner geaendert wird (*Ordner waehlen* oder
*Profile verwalten*), werden die PDFs im Eingangsordner sofort erkannt - ein laufendes Erkennen wird dafuer
nach der aktuellen Seite abgebrochen (Eingang einstellen:
`python -m app.cli --profil NAME --einstellen eingang="C:\Scans"`). Ohne eingestellten Eingang:
*Ordner wählen…* und *Erkennen*.

Startprofil: das in *Profile verwalten* festgelegte Standardprofil (★, *Beim Start öffnen*); ohne
Standardprofil das zuletzt verwendete.

Gespeicherte Liste: Die erkannten Dokumente eines Profils (mit Korrekturen, Haken, Reihenfolge und
Positionen) werden beim Schliessen, beim Profilwechsel und nach dem Erkennen/Ablegen gespeichert
(`sitzungen\<Profil>.json`). Beim naechsten Oeffnen wird die Liste sofort geladen; erkannt werden nur
Dateien, die neu im Eingang liegen oder seither geaendert wurden. Zusaetzlich merkt sich die App das
Ergebnis der Texterkennung je Datei (`seitencache\`, 90 Tage): auch *Erkennen* liest Scans dann nicht
noch einmal per OCR.

1. **Erkennen**: liest alle PDFs im Eingang; unten rechts steht "Seite 5 von 30 aus Datei 1 von 2", der
   Balken zaehlt alle Seiten aller Dateien.
   Neue PDFs, die bei offener App in den Eingang gelegt werden: **Neue Dateien erkennen** (zeigt die
   Anzahl) oder mit Haken **automatisch** selbst (Ordner wird ueberwacht, auf Netzlaufwerken alle 20 s
   nachgesehen; Dateien, die der Scanner noch schreibt, werden abgewartet). Sie werden nach Dateinamen in
   die Liste eingereiht; Liste, Korrekturen und Auswahl bleiben. Die Liste steht in der Reihenfolge der Verarbeitung:
   Dateien nach Namen ("Scan 2" vor "Scan 10"), darin nach Seiten. Dokumente einer Datei haben die
   gleiche Hintergrundfarbe, so sieht man Blaetter, die in mehreren Scans erfasst wurden.
2. Vorschau in der Mitte: alle Dokumente der Liste als ein Seitenstreifen, mit dem Mausrad scrollen -
   auch ueber das Ende eines Dokuments hinaus ins naechste. Vor jedem Dokument steht ein Balken
   ("Dokument 4 · Scan 03.pdf S.1"); seine Farbe wechselt mit der Datei. So sieht man, ob die letzte
   Seite eines Scans und die erste des naechsten zusammengehoeren. Die Liste folgt dem Scrollen, ein
   Klick in die Liste springt in der Vorschau zum Dokument. ◀ ▶ bzw. Bild auf/ab: Seite zurueck/weiter,
   Strg+Mausrad zoomt. Die Seite in der Mitte der Vorschau ist die "angezeigte Seite". Angaben rechts. **Gelb** = bitte pruefen. Aenderungen berechnen Ordner und Dateinamen sofort neu.
   - Werte aendern: rechts im Feld eintippen oder direkt in der Liste links: Doppelklick (oder F2) auf
     Empfaenger, Typ, Lieferant, Datum, Leistung oder Betrag. Auswahllisten sind alphabetisch.
     Neue Werte: Lieferant (ergibt einen neuen Ordner), Leistungsart und Typ einfach eintippen. Ein neuer
     Typ wird in `dokumenttypen.json` aufgenommen (sein Name gilt als Stichwort; weitere Stichwoerter
     dort ergaenzen) und steht ab dann in der Liste.
   - **aus PDF**: Knopf neben dem Feld druecken, dann in der Vorschau einen Bereich aufziehen - der Text
     darin wird uebernommen (Datum als jjjj.mm.tt, Betrag als 1234.50, bei der Nummer ohne "Rechnung Nr.").
     Esc bricht ab. Bei Scans braucht es die Texterkennung (nicht mit `--no-ocr` starten).
3. Zusammenfuehren und Trennen (Knoepfe ueber der Vorschau, Rechtsklick in die Vorschau oder die Liste):
   **⤒ Mit vorherigem zusammenfuehren** haengt das Dokument an das vorherige - auch aus einer anderen
   Scan-Datei (beim Ablegen entsteht ein PDF, beide Originale werden archiviert). **✂ Ab dieser Seite
   trennen** beginnt ab der angezeigten Seite ein neues Dokument (wird neu erkannt). Rechtsklick auf einen
   Balken: dieses Dokument mit dem vorherigen zusammenfuehren.
   Reihenfolge von Hand: **▲/▼ Dokument** (Strg+↑/↓) und **▲/▼ Datei** (Strg+Umschalt+↑/↓, alle
   Dokumente einer Datei als Block) - z. B. um zwei Blaetter aus nicht benachbarten Scans nebeneinander
   zu stellen und dann zusammenzufuehren.
4. **✓ Geprueft – naechstes** (Strg+Enter) hakt ab; **Abgehakte ablegen** legt ab und archiviert
   Originale, deren Dokumente alle abgelegt sind. Kann ein Dokument nicht gespeichert werden, zeigt eine
   Meldung den betroffenen Ordner, den Grund und wo man es korrigiert (meist Datei > Profile verwalten >
   Empfaenger > Ablage).
   **Rueckgaengig** (Strg+Z, Tooltip nennt die Aktion) nimmt Schritt fuer Schritt alles zurueck: Werte,
   Abhaken, Zusammenfuehren, Trennen, Verschieben, Neu erkennen, Korrekturen lernen (gelernt.json usw.),
   Aenderungen an Positionen (Bereich, Spalten, Rollen, Zeilen, Zellen, Vorlage) und das Ablegen (Dateien
   loeschen, Originale aus dem Archiv zurueck).
5. Schalter **XML neben PDF speichern**: beim Ablegen eine .xml-Datei mit gleichem Namen neben das PDF
   (siehe "Angaben als XML").
6. **Korrekturen lernen** (Knopf rechts, aktiv sobald etwas geaendert ist): merkt die Aenderungen fuer
   diesen Lieferanten in `gelernt.json` - danach erkennt *Neu erkennen* und jede spaetere Erkennung sie
   von selbst:
   - Lieferant: erkannter Name wird weiterer Name des Ordners (`lieferanten.json`), IBAN -> Lieferant
   - Typ, Leistungsart, Leistung: Regel "wenn erkannt X, dann Y" je Lieferant
   - Nummer, Datum, Leistungsdatum, Betrag: die Beschriftung vor dem Wert (z. B. "Kunden-Nr.",
     "Lieferung", "Total inkl. MWST"); kuenftig wird der Wert dahinter gelesen
   Ohne Knopfdruck wird nichts gelernt. `gelernt.json` kann von Hand bearbeitet werden.
7. Fenster: Groesse, Position und Aufteilung werden gemerkt (`fenster.json`); passt das Fenster nicht
   mehr auf den Bildschirm (anderer Bildschirm, Laptop), wird es angepasst.

**Positionen**: Unten rechts stehen immer alle Positionen des Dokuments (auch beim Reiter *Angaben*).
Zum Anpassen *Bearbeiten…* bzw. Reiter *Positionen bearbeiten*.
Mehrzeilige Spaltenkoepfe ("Einzel-" / "preis", "Betrag" / "in CHF") und mehrzeilige Positionen werden
zusammengefuehrt: hat die Tabelle eine Spalte wie Pos. oder Datum, beginnt dort jede Position und die
Zeilen darunter gehoeren dazu.
Im Reiter *Positionen bearbeiten*: Tabelle der angezeigten Seite wird automatisch gesucht (blauer Rahmen,
rote Spaltengrenzen). *Bereich aufziehen* = Rechteck mit der Maus ziehen. Rote Linien direkt in der
Vorschau bearbeiten (ohne Knopf): Linie ziehen = verschieben, Doppelklick in den Bereich = neue Linie,
Linie aus dem Bereich ziehen oder Rechtsklick > *Spaltenlinie löschen* = entfernen. Linien rasten in die
Luecke zwischen Woertern ein (Umschalt gedrueckt = frei). Mit *Spalten* setzt schon ein einfacher Klick
eine neue Linie. In der ersten Rasterzeile jeder Spalte eine
Rolle geben (Menge, Einzelpreis, Betrag, ... oder *ignorieren*); Zellen lassen sich im Raster korrigieren.
Tabellen-Ende und mehrere Tabellen: Eine Tabelle endet vor der Total-Zeile, vor der naechsten Kopfzeile,
vor einem grossen Abstand (z. B. Fusszeile unten auf der Seite) und vor "Seite 1 / 3". Bei
Konto-Uebersichten (Belastungen/Gutschriften/Kontostand) gehoeren Total-Zeilen zur Tabelle. Hat eine Seite
mehrere Tabellen (z. B. Kontoauszug: "Ihr Konto auf einen Blick" und die Buchungen), werden alle erkannt:
Auswahl *Tabelle 1 / 2* im Reiter, oder in der Vorschau in die graue Tabelle klicken. *+ Tabelle* = weitere
Tabelle aufziehen, *Tabelle entfernen* = verwerfen (z. B. Uebersicht ohne Positionen). Voreingestellt ist die
Tabelle mit den meisten Positionen (Zeilen mit Datum/Pos.-Nr. und Betrag). In der Gesamtliste und im XML
steht bei mehreren Tabellen "Seite.Tabelle" (1.1, 1.2).
Korrigieren von Zeilen und Spalten (Reiter *Positionen bearbeiten*):
- Spalten zuerst: Linien im PDF verschieben/setzen/entfernen (*Spalten*) oder Rechtsklick auf einen
  Spaltenkopf: *leere Spalte links/rechts einfuegen*, *umbenennen*, *eingefuegte Spalte loeschen*,
  *mit rechter/linker Spalte im PDF zusammenfuehren*, *ignorieren*, *teilen*. *+ Spalte* fuegt am Ende
  ein. Eingefuegte Spalten (✎) sind leer und werden von Hand befuellt (z. B. Kostenstelle).
- Reihenfolge: Spaltenkopf mit der Maus an die gewuenschte Stelle ziehen (Drag & Drop) - gilt fuer
  Kopieren und XML; wird mit der Vorlage gemerkt (wie eingefuegte Spalten, ohne deren Werte).
- *Neue Position beginnt bei*: automatisch, jede Zeile, oder eine Spalte (z. B. Pos. oder Datum) - fuer
  mehrzeilige Positionen; wird mit der Vorlage des Lieferanten gemerkt.
- Danach Zeilen: Rechtsklick auf eine Zeile: *loeschen*, *mit Zeile darueber zusammenfuehren*, *teilen*,
  *leere Zeile einfuegen*; Zellen per Doppelklick aendern. (Werden danach Spalten geaendert, werden die
  Zeilen neu aus dem PDF gelesen.)
*Kopieren* legt die Tabelle tabulator-getrennt in die Zwischenablage (in Excel mit Strg+V einfuegen).
*Fuer <Lieferant> merken* speichert Spaltenaufteilung und Rollen (`tabellen_vorlagen.json`); die naechste
Rechnung dieses Lieferanten wird damit automatisch gleich aufgeteilt.

Unten rechts: **Positionen** - alle Seiten zusammen, so wie sie in die XML gehen,
mit Seitennummer. Je Seite steht, woher die Tabelle kommt (von Hand, Vorlage, automatisch, keine,
Zahlschein). *Seite ohne Tabelle* verwirft eine falsch erkannte Tabelle (*Automatisch erkennen*
holt sie zurueck). *Alle kopieren* legt alle Positionen in die Zwischenablage. Summenkontrolle: die Summe
der Spalte mit Rolle *Betrag* wird mit dem Betrag des Dokuments verglichen (Differenz z. B. MwSt).

Netzlaufwerke: PDFs auf einem Netzlaufwerk (N:\, \\server\...) werden beim Erkennen einmal lokal
kopiert (`%APPDATA%\rechnungs-sortierer\cache`, alte Kopien nach 7 Tagen geloescht); Vorschau, Positionen
und Ablegen lesen die Kopie. Massgeblich bleibt das Original (Protokoll, Archiv, Rueckgaengig). Auch die
Ordner der Ablage werden zwischengespeichert, statt bei jeder Aenderung neu gelesen.

Geschwindigkeit: Seitenbilder des aktuellen und der naechsten Dokumente werden im Hintergrund vorgeladen
(auch die Woerter fuer Positionen und *aus PDF*); Positionen werden nur gelesen, wenn der Reiter offen ist.

**Datei > Profile verwalten…** (auch Knopf *Profile verwalten*): Profile anlegen, kopieren, umbenennen,
loeschen, als Standard setzen (*Beim Start öffnen*); je Profil Eingang, Archiv, Ordner fuer Unbekanntes,
Dateinamen (Reiter *Dateinamen*: Standard des Profils und abweichend je Dokumenttyp, mit Beispiel);
Empfaenger mit Name, Ablage,
eigenem Unbekannt-Ordner, weiteren Schreibweisen und Adressen (je Zeile eine; Reihenfolge mit ▲▼ - der
erste gilt, wenn keiner erkannt wird). Gespeichert wird mit *Speichern*; fehlende Ordner koennen dabei
angelegt werden. Die aktuelle Liste bleibt erhalten.
**Datei > Nur Benutzerdaten exportieren/importieren…**: Datenpaket ohne Programm.
Wohin gespeichert wird, fragt die App jedes Mal und schlaegt den zuletzt gewaehlten Ordner vor (getrennt fuer
Installationspakete/Setup und fuer Benutzerdaten; gibt es ihn nicht mehr, z. B. USB-Stick abgezogen, den
Desktop). Auch *Datei > Programm bauen* fragt, wohin Paket und Setup kopiert werden.
Bildschirm: ab 1024x768 nutzbar; beim ersten Start passt sich das Fenster dem Bildschirm an.
Unerwartete Fehler stehen in `%APPDATA%\rechnungs-sortierer\fehler.log`.

### Protokolle klein halten (ab 1.2.3)
| Datei | Grenze |
|---|---|
| `debug.log` | bei `protokoll_max_mb` (5 MB) gewechselt, `protokoll_anzahl` (3) alte bleiben (`debug.log.1` …) |
| `fehler.log`, `haenger.log` | ebenso, aber schon bei 1 MB |
| alte Dateien (`*.log.1` …) | nach `protokoll_tage` (30) Tagen geloescht; die aktuelle Datei bleibt |
| `protokolle\ablage_*.csv` | **nie geloescht** (daran erkennt die App schon Abgelegtes). Aelter als `ablage_protokoll_monate` (3) Monate: je Jahr in `ablage_2025.csv` zusammengefuehrt, keine Zeile geht verloren |
| Log-Fenster unten | die letzten 5000 Zeilen; nach dem Neustart leer |

Aufgeraeumt wird beim Start hoechstens einmal am Tag still im Hintergrund (`protokoll_letzte_pflege`).
*Hilfe > Protokolle (Groesse, aufraeumen)…* zeigt die Groessen, *Jetzt aufraeumen* und *Ordner oeffnen*.
`rs --rueckgaengig letzte` nimmt nur ein einzelnes Ablegen zurueck, nie eine Jahresdatei. Modul: `app/logs.py`.

### Fensteraufteilung
Alle Bereiche lassen sich mit der Maus an den grauen Trenngriffen (blau beim Darueberfahren) in der Groesse
anpassen: Liste | Vorschau | rechte Seite, rechts Angaben/Positionen bearbeiten oben und Positionen unten, unten
das Protokoll. Kein Bereich klappt dabei ganz weg; wird es eng, scrollen die Inhalte. Die Aufteilung wird
gespeichert. *Hilfe > Fensteraufteilung zuruecksetzen* stellt die Standard-Aufteilung wieder her.

## Kurzanleitung Kommandozeile (mit eingerichtetem Profil)
    cd <Projektordner>                                            # Ordner mit dem Quellcode (git clone)
    .venv\Scripts\activate
    python -m app.cli --profile                                   # Profil "(aktiv)"?
    python -m app.cli --kurz --csv C:\Temp\vorschau.csv           # Probelauf, nichts wird veraendert
    python -m app.cli --kurz --ablegen --csv C:\Temp\ablage.csv   # wirklich ablegen + archivieren
    python -m app.cli --rueckgaengig letzte                       # letzten Lauf zuruecknehmen

Ohne Pfad wird der Eingangsordner des Profils verarbeitet. Mit Pfad nur dieser Ordner bzw. diese Datei:

    python -m app.cli "C:\Scans\Spezial" --kurz
    python -m app.cli "C:\pfad\zur\datei.pdf" --text --debug      # mit Text, Merkmalen, Trennbewertung

Weitere Schalter: `--rekursiv` (Unterordner, ohne `_...`), `--no-ocr` (ohne Texterkennung),
`--ablage PFAD` (andere Ablage nur fuer diesen Lauf, gilt fuer alle Empfaenger), `--kein-archiv`,
`--archiv PFAD`, `--profil NAME` (anderes Profil nur fuer diesen Lauf), `--positionen`, `--ki`.

Verwaltung: `--version`, `--systempruefung`, `--installieren ollama|tesseract`, `--daten-export [ZIEL]`,
`--daten-import ZIP`, `--app-export [ZIEL] [--ohne-daten] [--mit-modellen M …]`, `--modelle [--messungen X]`
(Modelle mit Groesse und Bewertungen), `--modelle-import ZIP`, `--modelle-laden M …` (`ollama pull`),
`--modelle-laden-liste ki-modelle.txt`, `--gelerntes-teilen [ORDNER]`, `--gelerntes-zusammenfuehren ORDNER …`,
`--gelerntes-an-git` (siehe *Gelerntes teilen*), `--profile-export`, `--profile-import` mit `--konflikt` und
`--pfad-ersetzen` (siehe *Profile exportieren und importieren*), `--datenordner [ORDNER|standard]`. Im fertigen Programm statt `python -m app.cli` einfach `rs` (PyInstaller)
bzw. `rs.cmd` (Nuitka).

## Profile exportieren und importieren
*Datei > Profile exportieren…*: Profile auswaehlen (Alle/Keine) -> `rechnungs-sortierer-profile_jjjj-mm-tt.json`
mit Eingang, Archiv, Unbekannt, Steuerordner, Empfaengern (Ablage, weitere Namen, Adressen) und Namensvorlagen.
Die Datei enthaelt Namen und Adressen - wie persoenliche Daten behandeln.
*Datei > Profile importieren…*: Datei waehlen, Profile auswaehlen, bei gleichem Namen *als «Name (2)»
dazunehmen*, *ersetzen* oder *ueberspringen*; **Pfade anpassen**: je Laufwerk/Freigabe der Datei (z. B. `N:\`,
`\\server\share\`) den neuen Anfang auf diesem Rechner eintragen. Danach meldet die App Ordner, die es nicht
gibt (anlegen oder unter *Profile verwalten* aendern). Kommandozeile:
`--profile-export DATEI [PROFIL …]`, `--profile-import DATEI [--konflikt umbenennen|ersetzen|ueberspringen]
[--pfad-ersetzen ALT=NEU …]`. Profile gehen ausserdem in jedem Benutzerdaten-Paket mit.

## Profile, Empfaenger und Adressen
Ein Profil hat einen Eingangsordner, ein Archiv, einen Ordner fuer unbekannte Dokumente und einen oder
mehrere Empfaenger. Jeder Empfaenger hat seine eigene Ablage und beliebig viele Adressen (z. B. alle
frueheren Wohnorte).

    python -m app.cli --profil Familie --empfaenger "Markus Zürcher" ablage="C:\Temp\Test KI" adresse="Baumgartenweg 1, 5300 Turgi;Brühlstrasse 17, 5412 Gebenstorf"
    python -m app.cli --profil Familie --empfaenger "Markus Zürcher" adresse+="Dorfstrasse 5, 5400 Baden"
    python -m app.cli --profil Familie --empfaenger "Anna Zürcher" ablage="D:\Ablage Anna" namen="A. Zürcher"
    python -m app.cli --profil Familie --einstellen eingang="C:\Scans" archiv="C:\Scans\Archiv" unbekannt="C:\Scans\Unbekannt"
    python -m app.cli --profil Familie --empfaenger-entfernen "Anna Zürcher"
    python -m app.cli --profile                      # alles anzeigen
    python -m app.cli --einstellen profil=Familie    # aktives Profil wechseln

Empfaenger-Angaben: `ablage=` (Ordner muss existieren), `unbekannt=` (eigener Unbekannt-Ordner),
`namen=` (weitere Schreibweisen, mit `;` getrennt, `namen+=` ergaenzt), `adresse=` (Liste mit `;`),
`adresse+=` (ergaenzen), `adresse-=` (entfernen). Wird ein Empfaenger erneut angegeben, bleiben die
nicht genannten Angaben erhalten. Die Ablage gehoert immer zum Empfaenger, nicht zum Profil.

Erkennung: Name auf der ersten Seite (auch "ZUERCHER MARKUS", Initialen, leichte Lesefehler); bei
gleichem Namen entscheidet die Adresse. Eine Adresse allein ohne Namen zaehlt nicht (Mitbewohner).
Alle Empfaenger-Namen gelten automatisch als "eigene Namen" (nie Lieferant).

Ohne Profil gilt die allgemeine Einstellung:

    python -m app.cli --einstellen ablage="C:\Temp\Test KI" eingang="C:\Temp\Eingang" archiv="C:\Temp\Archiv" name="Vorname Nachname"

## Angaben als XML
Schalter in der Oberflaeche oder `python -m app.cli --einstellen xml=ja` (aus: `xml=nein`). Beim Ablegen
entsteht neben jedem PDF eine XML-Datei mit gleichem Namen. Sie wird erst beim Ablegen geschrieben und
enthaelt deshalb immer den Stand der Maske:
- `angaben`: alle Felder mit dem aktuellen Wert; korrigierte Felder mit `geaendert="ja"` und dem
  urspruenglich erkannten Wert (`erkannt=`), nicht korrigierte mit der Sicherheit der Erkennung
- `ablage`: endgueltiger Pfad, Ablage-Wurzel und Ordner
- `quelle`: Scan-Datei(en), Seiten und Pruefsumme - nach Zusammenfuehren/Trennen der aktuelle Stand
- `positionen`: Tabellen aller Seiten mit Spaltenrollen; von Hand angepasste Tabellen (Bereich, Spalten,
  Rollen, Zellen im Raster) so wie bearbeitet, sonst die Vorlage des gewaehlten Lieferanten bzw. die
  automatische Erkennung
- `erkennung`: urspruengliche automatische Erkennung (Quelle, Alternativen, IBAN) - nur zur Nachverfolgung
Rueckgaengig loescht die XML-Dateien mit. Abgelegte Dokumente sind gesperrt; fuer Aenderungen:
Rueckgaengig, korrigieren, erneut ablegen.

**Je Profil:** Der Schalter *XML neben PDF speichern* (Werkzeugleiste oder Profil-Dialog) gilt fuer das
aktive Profil und wird dort gespeichert (`"metadaten_xml": true` im Profil). Profile ohne eigene Einstellung
verwenden die allgemeine.

## Unbekannt-Ordner (Profil und Empfaenger)
- **Unbekannt (Profil):** Dokumente, bei denen der *Empfaenger* nicht erkannt wird (mehrere Empfaenger im
  Profil), und Dokumente mit unbekanntem *Lieferanten* von Empfaengern ohne eigenen Unbekannt-Ordner.
- **Unbekannter Lieferant (je Empfaenger):** Dokumente *dieses* Empfaengers, deren Lieferant unbekannt ist.
  Leer = Unbekannt-Ordner des Profils.

Der Eingang darf innerhalb einer Ablage oder eines Unbekannt-Ordners liegen. Uebersprungen werden nur Dateien
in Ablage-/Unbekannt-Ordnern, die *im* Eingang liegen (damit Abgelegtes beim rekursiven Erkennen nicht
nochmals kommt). Findet die App nichts, sagt die Meldung warum (uebersprungen, nur Unterordner, nicht
unterstuetzte Dateiarten, leer).

## Wenn die App haengt
- **Office-Dateien** (xlsx, docx, pptx) werden fuer die Vorschau ueber Office umgewandelt - unsichtbar, ohne
  Makros, Passwort-Abfrage und Verknuepfungs-Rueckfragen. Antwortet Office nach 90 s nicht (z. B. ein
  versteckter Dialog), beendet die App das per Automation gestartete Office-Programm, nimmt die Text-Vorschau
  und merkt sich die Datei (`office_haenger.json` im Datenordner), damit es nicht bei jedem Start wieder
  passiert. Ein vom Benutzer geoeffnetes Excel bleibt unberuehrt.
- **Langsames Netzlaufwerk:** Pruefen des Eingangs, Laden der gespeicherten Liste und Einlesen beim Erkennen
  laufen im Hintergrund - das Fenster bleibt bedienbar. Ist der Eingang nicht erreichbar, steht das im
  Logfenster.
- **Lange Scans:** jede Seite wird nur noch *einmal* per Texterkennung gelesen (Text und Lage der Woerter
  zusammen; vorher zweimal). Nach der Texterkennung zeigt die Statuszeile 'Dokument 3 von 20 wird erkannt'.
- **Debug-Protokoll:** Menue *Hilfe > Debug-Protokoll aufzeichnen* schreibt fast alles mit Zeit (ms), Thread
  und Dauer in `debug.log` im Datenordner (5 MB, danach debug.log.1 ...): Meldungen, Aktionen, Einlesen,
  Holen vom Netzlaufwerk, Texterkennung, Erkennung je Dokument, KI-Anfragen, Vorschau, Speichern.
  `!! LANGSAM` markiert Schritte, die das Fenster ueber 0,5 s blockieren (im Hintergrund ab 5 s).
  *Hilfe > Debug-Protokoll oeffnen* zeigt die Datei. Macht die App etwas langsamer - nur zur Fehlersuche.
- **Netzlaufwerk im Hauptfenster vermieden:** Suche nach neuen Dateien, Laden der gespeicherten Liste (inkl.
  Holen der Dateien fuer die Vorschau) und die Erklaerungen ('Warum') wiederhergestellter Dokumente laufen im
  Hintergrund. Auf einem Netzlaufwerk wird der Eingang alle 60 s geprueft statt ueberwacht. Dateiangaben
  werden kurz zwischengespeichert, Pfade ohne Serverzugriff vereinheitlicht.
- **Profilwechsel und Speichern:** Lieferanten-Ordner werden in einem einzigen Zugriff und im Hintergrund
  gelesen (Auswahlliste wird danach ergaenzt); beim Speichern der Liste werden die beim Lesen erfassten
  Dateiangaben verwendet. Der Profil-Dialog prueft Ordner mit Zeitlimit (3 s).
- **Grosser Eingang auf dem Netzlaufwerk (0.9.26):** der Eingang wird mit *einer* Ordnerliste gelesen
  (Groesse und Aenderungszeit kommen mit; vorher eine Rueckfrage beim Server je Datei, ueber 80 s). Waehrend
  Start/Profilwechsel den Eingang lesen, sucht die App nicht zusaetzlich nach neuen Dateien (vorher lasen
  bis zu drei Durchgaenge denselben Ordner gleichzeitig); auf dem Netzlaufwerk nur noch der 60-s-Takt (nicht
  zusaetzlich alle 20 s), bei langsamem Lesen seltener (bis 10 min). Zielnamen: in neuen Ordnern keine
  Rueckfrage, sonst eine Ordnerliste statt einer Rueckfrage je Datei. Dateien der gespeicherten Liste werden
  zu viert gleichzeitig geholt. Im Hauptfenster: die Summe der Positionen wird nicht mehr nach jeder
  vorgeladenen Seite ueber alle Seiten neu berechnet, Erklaerungen werden gemerkt, und das Vorladen des alten
  Profils endet beim Profilwechsel.
- **Neue Scans auf dem Netzlaufwerk (0.9.29):** eine neue Datei wird erst gelesen, wenn sie bei zwei Suchen
  hintereinander gleich gross ist (der Scanner schreibt sonst evtl. noch). Aendert sie sich waehrend des
  Holens, wird die halbe Kopie verworfen. Liefert eine Datei keine einzige Seite, steht im Log «wird vermutlich
  noch geschrieben» - sie gilt NICHT als erledigt und wird erneut gelesen, sobald sie sich aendert (Knopf
  *Neue Dateien erkennen*: sofort). Vorher konnte so eine Datei mit «0 Dokument(e)» fuer immer aus der Liste
  verschwinden; solche Dateien aus aelteren gespeicherten Listen werden beim Start nochmals gelesen.
- **Haenger-Aufzeichnung:** reagiert die Oberflaeche laenger als 15 s nicht (auch schon beim Start), schreibt
  die App in `haenger.log` im Datenordner, wo sie gerade steht. Haengt sie laenger, wird alle 15 s erneut
  aufgezeichnet («Aufzeichnung 2» …, hoechstens 8 je Haenger) - so sieht man den Verlauf. Danach steht im
  Logfenster, wie lange sie hing. Die Datei hilft bei der Fehlersuche.
- **KI fragen ohne Warten (1.2.4):** Das Fenster *KI fragen* / *KI-Modelle vergleichen* oeffnet sofort; Modell-
  Liste und Faehigkeiten (Bild ja/nein) holt es im Hintergrund («Modelle werden geladen …»), *KI fragen* startet,
  sobald sie da sind. Die Faehigkeiten werden je Modell und Digest gemerkt (`ki_faehigkeiten.json`) und nur bei
  neuen oder neu geladenen Modellen gefragt (Wartezeit 3 s statt 10 s). Vorher fragte das Fenster beim Aufbauen
  jedes Modell einzeln, waehrend die App stand (bis ueber 100 s). Ausserdem: Ollama-Adresse `127.0.0.1` statt
  `localhost` - unter Windows versucht `localhost` zuerst IPv6, Ollama hoert nur auf IPv4, dann dauert jeder
  Verbindungsaufbau etwa 2 s (auch bei jeder KI-Anfrage). Debug-Protokoll: «KI fragen: Fenster aufgebaut»,
  «Ollama: Modell-Liste», «Ollama: Faehigkeiten», «KI fragen: Modelle geladen», «KI fragen: Vergleich gestartet»
  mit Dauer.
- **KI ohne Grafikkarte (1.2.4):** angepasste Werte im CPU-Betrieb, KI im Hintergrund, Abschalten nach zwei
  Zeitlimits - siehe [KI ohne Grafikkarte](#ki-ohne-grafikkarte-ab-124). *PC-Ausstattung fuer KI* sammelt die
  Angaben im Hintergrund (das Fenster bleibt bedienbar). Tests: ein installiertes Ollama auf dem Entwickler-PC
  beeinflusst sie nicht mehr (vorher hingen zwei Tests an einem unsichtbaren Modell-Dialog), Qt laeuft in den
  Tests immer `offscreen`.
- **Scans schneller lesen (1.2.5):** Die Texterkennung liest mehrere Scan-Seiten gleichzeitig (`ocr_parallel`,
  automatisch halbe Kernzahl, hoechstens 8; Tesseract dann je Prozess einthreadig). Gemessen: 16 Seiten nacheinander
  19 s, mit 4 gleichzeitig 7 s, mit 8 gleichzeitig 4.2 s. Ausserdem liest dieselbe Datei nur noch ein Thread: frueher
  konnten Erkennung und Positionen/Vorschau einen langen Scan gleichzeitig erkennen (zweimal 2-3 Minuten); jetzt
  wartet der zweite und nimmt das Ergebnis aus dem Seiten-Zwischenspeicher.
  Auf kleinen PCs (bis 8 Threads, z. B. Laptop mit 4 Kernen) hoechstens 2 Seiten gleichzeitig - dort rechnet oft
  auch die KI auf dem Prozessor, und der PC soll bedienbar bleiben.
- **Esc bricht ab (1.2.5):** zuerst das Markieren im PDF, sonst das laufende Erkennen, sonst die KI im Hintergrund.
  Der Abbruch wirkt sofort (gemessen 0.04-0.4 s), nicht erst nach der aktuellen Seite: laufende Texterkennung
  (tesseract.exe) wird beendet, eine laufende KI-Anfrage getrennt - Ollama hoert dann auf zu rechnen (vorher wurde das
  Ergebnis nur verworfen, Ollama rechnete ohne Grafikkarte bis zum Zeitlimit weiter). Ein Abbruch ist kein Fehler:
  keine Meldung je Datei, halb gelesene Seiten kommen nicht in den Zwischenspeicher, er zaehlt nicht als Zeitlimit
  und schaltet die KI nicht ab (app/cancel.py). Nach Esc werden die noch nicht erkannten Dateien nicht gleich wieder automatisch
  erkannt (vorher startete die Suche nach neuen Dateien sie 0.5 s spaeter erneut); *Neue Dateien erkennen* nimmt sie
  dazu, die Liste bleibt. Dialoge, Fortschrittsfenster und das Bearbeiten einer Zelle behandeln Esc wie bisher.
- **Haenger mit Lage des PCs (1.2.5):** `haenger.log` zeigt zu jedem Haenger auch die Rechenlast des ganzen PCs und
  der App, ob der Haupt-Thread selbst rechnet oder wartet, den freien Arbeitsspeicher, weitere laufende Instanzen der
  App und die Prozesse mit der meisten Rechenzeit (z. B. Synchronisierung, Virenscanner). So laesst sich
  unterscheiden, ob der PC von aussen ausgelastet war oder die App selbst haengt.
- **Grafikkarten-Erkennung (1.2.5):** mobile Radeon-Karten mit eigenem Speicher (z. B. «Radeon 530», R7 M265) und
  Intel Arc A/B gelten als eigene Grafikkarte; «Radeon Graphics», «Radeon 780M», «Arc Graphics» (Core Ultra) bleiben
  Onboard-Grafik.
- **KI-Modell laden ueber 2 GB (1.2.6, Issue #8):** *KI › Modell hinzufügen* stuerzte bei Modellen ueber 2.1 GB
  (z. B. qwen3.5:4b, 3.3 GB) mit `OverflowError` ab, *KI einrichten* brach die Installation mit derselben Meldung
  ab: der Fortschritt in Bytes passte nicht in Qts 32-Bit-Zahl. Jetzt als Python-Zahl uebergeben (auch beim
  Update-Download).
- **Fehlende Pfade:** Ist ein Ordner nicht erreichbar (Laufwerk nicht verbunden, umbenannt, keine Rechte),
  meldet die App das, statt abzustuerzen - beim Start, beim Lesen des Eingangs, beim Ablegen, Exportieren,
  Oeffnen von Ordnern usw.

## Bezahlt-Stempel
Feld **Bezahlt** in der Maske: Datum eintippen (`2026.12.24`, `24.12.2026`, `25. Dezember 2026`), 📅 Kalender,
*Heute*, *PDF* (Datum im PDF markieren, auch ausgeschrieben) oder ✕. Steht im Text z. B. «Betrag dankend
erhalten am 03.11.2026» oder «bezahlt am ...», erscheint darunter ein Vorschlag zum Uebernehmen (nicht bei
«zahlbar bis», «bitte bezahlen bis»).

Beim Ablegen kommt auf Seite 1 ein roter Stempel:

    Bezahlt: 2026.12.24
    ZurigoX

Die zweite Zeile ist der Windows-Benutzer (`USERNAME`). Anderer Name: `--einstellen stempel_name="Markus"`
(allgemein) oder `--profil P --einstellen stempel_name=...` (nur dieses Profil); `stempel_name=-` = ohne Namen.

**Ort:** *automatisch* (Standard) sucht eine Stelle, unter der nichts Sichtbares liegt - geprueft am Pixelbild
der Seite (auch Scans ohne Textebene, Logos, Bilder, Linien) und an Text, OCR-Woertern, Bildern und
Zeichnungen: **moeglichst oben** - gesucht wird von oben nach unten, jede Zeile von links nach rechts (die erste
freie Stelle gilt; ab 1.1.2, vorher zuerst die Ecken). Gibt es keinen
freien Platz, kommt der Stempel in die Ecke, die am wenigsten verdeckt, und im Logfenster steht ein Hinweis.
Je Dokument waehlbar unter *Ort* (Ecke) oder mit *PDF* daneben eine Stelle auf Seite 1 in der Vorschau
markieren. Standard fuer alle: `--einstellen stempel_ort="unten rechts"`.

Der Stempel ist eine PDF-Anmerkung: in jedem PDF-Programm sichtbar und gedruckt, wieder entfernbar; die Seite
selbst bleibt unveraendert. Er wird vor dem Speichern gesetzt - *Rueckgaengig* nach dem Ablegen funktioniert
normal. **Schon abgelegte PDFs:** Rechtsklick in der Liste > *Bezahlt-Stempel…* (Datum mit Kalender, Ort,
«Stempel entfernen»; die Kopie im Steuerordner wird mitgestempelt). Originale (Mail, Office) bekommen keinen
Stempel.

## Felder aendern und Zielpfad
Was man in ein Feld tippt, wird uebernommen, sobald man das Feld verlaesst (Enter, Tab, Klick) - und jetzt auch,
wenn man direkt weitergeht (Strg+Enter, anderes Dokument in der Liste, Bild-Taste, Scrollen in der Vorschau,
Ablegen, Schliessen). Vorher ging die Eingabe dann verloren und der Pfad blieb alt. Waehrend des Tippens zeigt
*Ablage* den Pfad schon als Vorschau.

**Betrag rechnen (ab 1.2.4):** Im Feld *Betrag* (rechts oder in der Liste) darf eine Rechnung stehen:
`12.50+7.30`, `3*19.90`, `(100-20)/2`, auch `x`/`×` fuer mal und `:`/`÷` fuer geteilt, Zahlen wie `1'234.50`
oder `12,50`. Beim Uebernehmen wird ausgerechnet und auf Rappen gerundet (`19.80`); im Logfenster steht
`Betrag gerechnet: 12.50+7.30 = 19.80`. Eine unvollstaendige Rechnung (`12+`) wird nicht uebernommen. Aus dem
PDF: *PDF* beim Betrag, ersten Betrag markieren, dann mit **gedrueckter Strg-Taste** weitere markieren - jeder
wird dazugezaehlt (Markieren bleibt an, Esc beendet). Eine Summe wird nicht als Fundstelle gelernt.

**Mehrfachauswahl in der Liste (ab 1.2.4):** Strg+Klick markiert einzelne, Umschalt+Klick einen Bereich, Strg+A
alle. Rechtsklick in die Markierung:

| Eintrag | Wirkung |
|---|---|
| Kopfzeile | Anzahl und **Summe der Betraege** (Dokumente ohne Betrag werden gezaehlt) |
| Summe der Betraege kopieren | Summe in die Zwischenablage |
| Alle abhaken / Haken bei allen entfernen | fuer alle nicht abgelegten |
| Zu einem Dokument zusammenfuehren | nur aufeinanderfolgende, nicht abgelegte |
| Wert fuer alle setzen | Empfaenger, Typ, Lieferant, Leistungsart, Waehrung (Auswahl oder eintippen), Steuerunterlage ja/nein |
| Pfade kopieren | alle Dateipfade, je Zeile einer |
| Ausblenden (Strg+H) / Loeschen beim Ablegen (Entf) | alle markierten |

Jede dieser Aktionen ist **ein** Schritt fuer Strg+Z. Rechts (Maske, Vorschau) steht weiterhin das zuletzt
angeklickte Dokument.

## Empfaenger und Unbekannt-Ordner
Der Empfaenger bestimmt die Ablage. Passt er zu keinem Empfaenger des Profils, kommt das Dokument in den
Unbekannt-Ordner - rechts unter *Ablage* steht dann ein ⚠-Hinweis. Namen werden tolerant zugeordnet: ohne
Umlaut (`Markus Zurcher`), mit `ue`, mit Zweitnamen (`Markus Daniel Zuercher`), umgekehrt oder leicht verlesen;
aus dem PDF markierte oder getippte Namen werden auf den Namen im Profil gesetzt.

## Erkennen: aktuelles Dokument oder alle
*Erkennen* fragt, wenn die Liste Dokumente hat: **Nur aktuelles Dokument** (wie *Neu erkennen*; Korrekturen
daran gehen verloren, Strg+Z holt sie zurueck) oder **Alle** (Eingang neu einlesen, Liste und Korrekturen gehen
verloren). Bei leerer Liste liest *Erkennen* wie bisher direkt den Eingang.

## Quer oder kopfueber eingescannte Seiten
Bei Seiten, die per Texterkennung gelesen werden (Scans), erkennt Tesseract zuerst die Lage (OSD, ca. 0.2 s je
Seite). Liegt die Seite quer oder auf dem Kopf, wird das Bild vor der Texterkennung aufrecht gedreht - der Text
wird dadurch erst richtig gelesen. Vorschau, Markieren im PDF, Stempel und das abgelegte PDF sind aufrecht
(verlustfrei: nur die Drehangabe der Seite wird gesetzt). Das Original im Eingang bleibt unveraendert; die
gedrehte Arbeitskopie liegt im Datenordner unter `gedreht\`. Braucht `osd.traineddata` (beim Windows-Installer
von Tesseract dabei). Ausschalten: `"ocr_drehen": false` in `settings.json`.

Ab 1.2.0 auch fuer **Seiten mit eigener Textebene** (vom Scanner schon per OCR gelesen - vorher blieben die
quer): die Lage kommt aus der Schreibrichtung der Textzeilen (sofort, ohne Texterkennung; auch eine falsch
gesetzte Drehangabe der Seite wird korrigiert). Ist sich Tesseract bei Scans unsicher (Sicherheit 0.3 bis 1),
wird nachgeprueft, ob die gedrehte Seite deutlich besser lesbar ist, statt die Drehung zu verwerfen. Schon
gelesene Dateien werden einmal neu gelesen (Seiten-Zwischenspeicher Version 3). Das Debug-Protokoll zeigt je Seite
«Lage-Erkennung (OSD)» mit Drehung und Sicherheit.

Ab 1.2.1: Liest der Scanner eine kopfueber/quer eingezogene Seite **ohne** sie zu drehen, liegt seine Textebene
zwar waagrecht, ist aber Kauderwelsch. Darum wird bei Seiten, die im Wesentlichen ein Bild sind (Scan, Bild deckt
mind. 60 % der Seite), die Lage zusaetzlich am Bild geprueft (ca. 0.3-1 s je Scan-Seite); muss gedreht werden,
liest die App die Seite aufrecht selbst (Debug-Protokoll: «Scan mit Textebene: Lage am Bild geprueft»). Findet
Tesseract zu wenig Text fuer die Lage-Erkennung (z. B. blasser Kassenzettel), wird geprueft, ob sich die Seite
kopfueber deutlich besser liest.

**Von Hand drehen:** Knoepfe **⟲** / **⟳** ueber der Vorschau (Strg+Umschalt+L / Strg+Umschalt+R) drehen die
angezeigte Seite um 90°; Rechtsklick in der Vorschau: Seite 180°, ganzes Dokument 90° oder 180°. Erkannte Woerter
(Markieren im PDF) drehen mit, Spaltenlinien der Positionen dieser Seite werden verworfen. Original bleibt
unveraendert, abgelegt wird aufrecht; Strg+Z nimmt es zurueck. Nur PDF-Seiten (nicht Mail/Office/Bild).

## Nach dem Ablegen / Zielordner oeffnen
- **Abgelegte ausblenden** (Haken in der Werkzeugleiste, Standard ein): nach dem Ablegen verschwinden die
  abgelegten Dokumente aus der Liste; die Auswahl springt zum naechsten offenen. *Rueckgaengig* holt sie
  zurueck. Nachtraeglich stempeln: Rechtsklick > *Abgelegtes PDF stempeln…* (Datei waehlen).
- **Zielordner oeffnen:** rechts unter *Ablage* steht hinter jedem Ziel (Ablage, Steuerordner, zweiter Ort)
  ein 📂 - einzeln oeffnen; der Knopf *Alle Zielordner oeffnen* oeffnet alle des Dokuments. Gibt es einen Ordner
  noch nicht (entsteht beim Ablegen), oeffnet sich der naechste vorhandene darueber. Rechtsklick in der Liste:
  *Zielordner aller Dokumente oeffnen* (je Ordner einmal; ab 9 Ordnern mit Rueckfrage).

## Orte aendern (✎ je Zielzeile)
Unter *Ablage* rechts steht jede Zielzeile mit 📂 (Ordner oeffnen) und ✎ (Ort aendern, ab 1.2.3):

| Zeile | ✎ bietet | gelernt? |
|---|---|---|
| Ablage | anderer Ordner nur fuer dieses Dokument; anderer Ordner gemerkt fuer Lieferant/Typ; eigenen Ort entfernen; gelernten Ort entfernen | ja (`ablage`, siehe *Ordner und Dateinamen*) |
| Steuerordner | anderer Ordner nur fuer dieses Dokument; zurueck auf den Steuerordner des Profils | nein |
| Zweiter Ort | Ordner nur fuer dieses Dokument; *Letzte Orte* (letzte 20); Ordner gemerkt fuer Lieferant/Typ; gelernten entfernen; keine Kopie | ja (`kopie`) |

Ein gelernter Ort steht mit `[gelernt: Lieferant / Typ]`, ein eigener mit `[nur dieses Dokument]` da. Fehlt ein
zweiter Ort, steht *+ Zweiter Ort hinzufuegen ✎*. Der gelernte zweite Ort liegt in `lieferanten.json`
(`{"Koller Liegenschaften AG": {"kopie": {"Kontoauszug": "D:\\Buchhaltung\\Belege"}}}`) - als voller Pfad
nur fuer diesen Rechner, darum wird er beim Teilen des Gelernten nicht mitgegeben. *Keine Kopie* gilt nur fuer das
Dokument (der gelernte Ort bleibt). Strg+Z nimmt jede Aenderung zurueck; eigene Orte bleiben beim Neustart
erhalten (gespeicherte Liste).

## Zweiter Ort (Kopie)
Zweiter Ort (✎ in der Zeile *Zweiter Ort*, siehe oben): beim Ablegen kommt zusaetzlich eine Kopie in diesen
Ordner - unabhaengig vom Haken *Steuerunterlage* (beides zusammen geht: Ablage + Steuerordner + zweiter Ort).
Bis 1.2.1 war das ein Auswahlfeld in der Maske. Die Kopie ist die gestempelte
Datei; ein spaeterer Bezahlt-Stempel (Rechtsklick) stempelt sie mit. *Rueckgaengig* nach dem Ablegen
loescht auch die Kopie (wie die Steuerkopie; nicht, wenn sie seither veraendert wurde).

## Dateien hineinziehen (Drag & Drop)
Dateien oder ganze Ordner aus dem Explorer auf die **Liste links** ziehen: sie werden erkannt und nach
Dateinamen eingereiht (Ordner samt Unterordnern; nicht unterstuetzte Dateien werden uebersprungen und im Log
genannt). Die Dateien bleiben an ihrem Ort; beim Ablegen werden ihre Originale wie Dateien aus dem Eingang
archiviert. Was schon in der Liste (oder ausgeblendet) ist, wird nicht doppelt aufgenommen.

**Direkt aus Outlook (ab 1.2.6):** Anhaenge aus einer Mail oder ganze Mails aus der Mail-Liste auf die Liste
ziehen. Outlook liefert dabei keine Datei, sondern nur den Inhalt ("virtuelle Datei"); die App speichert ihn
**direkt in den Eingang** (ohne Eingang: Datenordner `Aus Mail`) und erkennt ihn. So sind es gewoehnliche
Eingangsdateien: sie bleiben bei *Erkennen* und nach einem Neustart in der Liste und werden beim Ablegen
archiviert, auch wenn die Mail in Outlook geloescht wird. Mails kommen als `.msg` (Mailtext und PDF-Anhaenge
werden wie gewohnt zu Dokumenten). Die erste gezogene Datei liest die App aus dem Gezogenen selbst; bei mehreren
holt sie die uebrigen kurz danach ueber das laufende Outlook (gezogene Mails aus der Auswahl, Anhaenge aus der
offenen bzw. markierten Mail). Derselbe Anhang zweimal gezogen liegt nur einmal im Eingang. Nicht unterstuetzte
Anhaenge werden uebersprungen und im Log genannt. Getestet fuer das klassische Outlook; das neue Outlook
(Web-Variante) und andere Mailprogramme sind nicht geprueft - dort den Anhang zuerst speichern und hineinziehen.

## Ausblenden und Loeschen (Seiten, Dokumente, Dateien)
Rechtsklick in der Liste > *Ausblenden* bzw. *Loeschen (beim Ablegen)* > *Seite n dieses Dokuments* /
*Dokument* / *Ganze Datei*; in der Vorschau Rechtsklick auf eine Seite > *Diese Seite ausblenden/loeschen*.
Tasten in der Liste: **Strg+H** Dokument ausblenden, **Entf** Dokument zum Loeschen vormerken (bei
Mehrfachauswahl: alle markierten).
- **Ausblenden** gilt je Profil und bleibt gespeichert (auch nach einem Neustart; neue Dateisuchen nehmen
  ausgeblendete Dateien nicht wieder auf). Der Knopf **Neu einlesen** in der Werkzeugleiste (zeigt die Anzahl)
  holt alles zurueck: einzelne Seiten kommen als eigene Dokumente, ganze Dateien werden neu erkannt.
- **Loeschen** blendet sofort aus und merkt vor; ausgefuehrt wird es erst mit **Abgehakte ablegen** (vorher
  eine Rueckfrage mit der Anzahl): ganze Dateien kommen in den Papierkorb (Netzlaufwerk: `_Geloescht\jjjj.mm.tt`).
  Geloeschte Seiten/Dokumente werden beim Archivieren aus dem Original genommen und daneben als eigene PDF
  abgelegt: `<Original>__geloescht_S3+5__zu_<Dokument>.pdf` - Name und PDF-Eigenschaften (Betreff, Stichwoerter)
  sagen, zu welchem Dokument sie gehoerten. Das geschieht, sobald alle uebrigen Dokumente der Datei abgelegt
  sind; sind alle Seiten einer Datei geloescht, wird die ganze Datei geloescht.
- *Neu einlesen* fragt, ob auch Vorgemerktes zurueckkommen soll. **Rueckgaengig** (Strg+Z) nimmt Ausblenden,
  Vormerken und - nach dem Ablegen - das Loeschen zurueck (Dateien aus `_Geloescht`, Seiten wieder ins Original).
- **Abgelegtes Dokument loeschen** (Rechtsklick auf ein abgelegtes Dokument) entfernt sofort die abgelegte
  Datei samt XML, Steuerkopie und Kopie am zweiten Ort; das archivierte Original bleibt.

Geloescht wird wiederherstellbar: auf lokalen Laufwerken in den **Papierkorb**, auf Netzlaufwerken (dort gibt
es keinen Papierkorb) in den Ordner `_Geloescht\jjjj.mm.tt` im selben Eingang bzw. in der Ablage.

## Schliessen
Sind beim Schliessen abgehakte (gepruefte) Dokumente noch nicht abgelegt, fragt die App: *Ja* = jetzt
ablegen, *Nein* = in der Liste lassen (beim naechsten Start wieder da), *Abbrechen* = nicht schliessen.

## Unterordner je Lieferant
*Listen > Lieferanten > Unterordner nach*: was die Ordner unter dem Lieferanten-Ordner bestimmt - Leistungsart,
Leistung, Zusatz, «Zusatz, sonst Leistung», Typ\Leistung, Leistungsart\Leistung, Jahr oder selbst
eingetippt (Platzhalter `{Typ}` `{Leistungsart}` `{Leistung}` `{Zusatz}` `{Jahr}` `{Empfaenger}`, Ebenen mit
`\`, `{Zusatz|Leistung}` = Zusatz, wenn leer Leistung). Ersetzt die Typ-Unterordner dieses Lieferanten; leere
Teile entfallen (dann direkt in den Lieferanten-Ordner); bestehende Ordner werden wiederverwendet.
Gespeichert in lieferanten.json als `"unterordner": "{Zusatz|Leistung}"`.

## Steuerunterlagen
Haken **Steuerunterlage** in der Maske: das Dokument wird normal abgelegt und zusaetzlich in den
**Steuerordner des Profils** kopiert (*Listen > Empfaenger und Profile*: Steuerordner, Unterordner-Vorlage,
Standard `{Steuerjahr}`; weitere Platzhalter `{Jahr}`, `{Empfaenger}`, `{Lieferant}`, z. B.
`{Steuerjahr}\{Empfaenger}`). Ohne Steuerordner im Profil wird nur normal abgelegt (Hinweis).

- **Automatisch** gesetzt, wenn ein Marker im Text steht, z. B. «für das Ausfüllen Ihrer Steuererklärung»,
  «Steuerausweis», «Zinsausweis», «Lohnausweis», «Spendenbestätigung». Kurze Marker (1-2 Woerter) zaehlen nur
  als Ueberschrift (Kopf oder Zeilenanfang), nicht im Fliesstext.
- **Marker aus dem PDF:** neben dem Haken auf *PDF* klicken und den Text in der Vorschau markieren; vor dem
  Speichern laesst er sich kuerzen (z. B. Jahreszahl weg). Strg+Z nimmt Marker und Haken zurueck.
- **Bearbeiten:** *Listen > Steuerunterlagen (Marker)…* - Marker und Gegen-Marker (dann keine Steuerunterlage);
  gespeichert in `steuer_marker.json` im Datenordner.
- **Steuerjahr:** im Dokument genanntes Jahr (Steuerausweis 2025, per 31.12.2025, Steuerperiode 2025), sonst
  Jahr des Leistungsdatums, sonst des Dokumentdatums - bei Januar/Februar und Vorjahr im Text das Vorjahr.
- Rueckgaengig nach dem Ablegen loescht auch die Kopie im Steuerordner. Die Maske zeigt unter *Ablage* das
  zweite Ziel; *Warum?* nennt den gefundenen Marker. Kommandozeile (`--ablegen`) kopiert ebenso.

## Unbekannte Dokumente
- Lieferant nicht erkannt: direkt in den Unbekannt-Ordner (des Empfaengers, sonst des Profils, sonst
  allgemein `--einstellen unbekannt=...`); ohne Einstellung `<Ablage>\Unbekannt`.
- Empfaenger nicht erkannt (mehrere im Profil): in den Unbekannt-Ordner des Profils, darunter Lieferant;
  ohne Unbekannt-Ordner in die Ablage des ersten Empfaengers.

## Lieferant am Logo
Steht der Firmenname nur im Logo (Bild oder Grafik, z. B. «UBS»), fehlt er im Text der PDF. Darum:
- **Gelernte Logos:** Beim Ablegen und bei *Korrekturen lernen* merkt sich die App einen Fingerabdruck der
  Logos im Briefkopf der ersten Seite fuer den gewaehlten Lieferanten (unempfindlich gegen Groesse und
  Lage). Das naechste Dokument mit diesem Logo bekommt den Lieferanten sicher (*Warum?*: «Logo im
  Briefkopf erkannt»). Einmal von Hand waehlen und ablegen genuegt.
- **Logo-Schriftzug lesen:** Findet die App sonst keinen sicheren Lieferanten, liest sie die Logos per
  Texterkennung und vergleicht mit den bekannten Lieferanten (Ordner der Ablage, weitere Namen).
- Unter *Listen > Gelernte Regeln* stehen die Logos als Art *Logo* (Lieferant aendern oder loeschen).
- Gescannte Seiten (die ganze Seite ist ein Bild) haben keine einzelnen Logo-Grafiken; dort liest die
  normale Texterkennung den Schriftzug mit.

**Logos schneller lernen:**
- Beim Ablegen (bestaetigter Lieferant) - wie bisher.
- *KI > Logos lernen, wenn KI-Bild und Regeln einig sind* (Standard: ein): erkennt die KI auf dem Seitenbild
  denselben Lieferanten wie die Regeln (Text, IBAN), wird das Logo sofort gelernt - ohne Ablegen. Zwei
  unabhaengige Quellen; sagt nur die KI etwas, wird nichts gelernt (sonst wuerde sie ihre Fehler einpraegen).
- *KI > Logos aus der Ablage lernen…*: die neuesten N PDFs jedes Lieferanten-Ordners; der Ordnername ist der
  richtige Lieferant. Ohne KI, schnell, Rueckgaengig mit Strg+Z. Gleiche Grafik bei mehreren Lieferanten
  wird als mehrdeutig markiert und nicht verwendet.

**Logo gewinnt:** Ein gelerntes Logo geht vor dem Namen aus dem Text - auch wenn der Text sicher ist
(z. B. Logo «Credit Suisse», im Kleingedruckten «UBS Switzerland AG»). Mehrdeutige Logos zaehlen nicht.

## Erkennung mit der Lage auf der Seite
- **Gelernte Bereiche:** Wird ein Wert (Nummer, Datum, Leistungsdatum, Betrag) mit *PDF* markiert oder
  korrigiert und dann *Korrekturen lernen* gedrueckt, merkt sich die App fuer diesen Lieferanten, WO der Wert
  stand: relativ zur Beschriftung daneben oder darueber (z. B. «Belegnr.») und relativ zur Seite. Bei der
  naechsten Rechnung wird zuerst dort gelesen - auch wenn der Scan verschoben ist. *Warum?* zeigt dann
  «gelernter Bereich auf der Seite bei «Belegnr.»»; unter *Listen > Gelernte Regeln* als Art *Bereich*.
- **Wert neben/unter der Beschriftung:** Fehlt nach der Text-Erkennung Nummer, Datum oder Betrag, sucht die
  App rechts neben oder direkt unter ueblichen Beschriftungen (Rechnungsnummer, Rechnungsdatum, Total ...).
  Solche Werte sind gelb (unsicher) und in *Warum?* als «über die Lage gefunden» erkennbar.

## Zusatz im Dateinamen
Feld *Zusatz*: freier Text fuer den Dateinamen, z. B. die Behandlung beim Arzt ("Knie MRI"). Mit *PDF* aus
dem Dokument markierbar, wird nicht gelernt. Platzhalter `{Zusatz}`.

**Eines von beiden:** `{Zusatz|Leistung}` nimmt den Zusatz, wenn er leer ist die Leistung - nie beide.
Allgemein: `{A|B|C}` = das erste nicht leere Feld. Die Standardvorlagen nutzen `{Zusatz|Leistung}`
(`{Nummer}_{Datum}_{Zusatz|Leistung}_{Leistungsdatum}`); eigene Vorlagen eines Profils bleiben, wie sie sind.

## Listen bearbeiten und Erkennung erklaeren
Mouseover auf ein Feld (oder einen Spaltenkopf der Liste) erklaert, was hineingehoert.

**Menue Listen**: Masken fuer alles, was in den Auswahlfeldern steht:
- *Lieferanten*: alle Ordner der Ablagen plus eingetragene Lieferanten (📁 = Ordner vorhanden); je
  Lieferant weitere Namen/Webadressen (Alias) und Typ-Unterordner (automatisch/ja/nein). Neu, Umbenennen
  (der alte Name wird weiterer Name, gelernte Regeln und Tabellen-Vorlagen ziehen mit), Loeschen.
  Ordner in der Ablage werden nie umbenannt oder geloescht.
- *Dokumenttypen*: Stichwoerter (stark/schwach/gegen), Vorrang, Ordnername, ob Leistung bestimmt wird.
- *Leistungsarten und Leistungen*: Lieferanten, Stichwoerter, genauere Leistungen mit ihren Stichwoertern.
- *Gelernte Regeln*: alles aus *Korrekturen lernen* (wenn/dann, Beschriftungen, IBAN) ansehen, aendern,
  loeschen.
Nach dem Speichern bietet die App an, offene Dokumente ohne eigene Korrekturen neu zu erkennen;
*Rueckgaengig* nimmt die Aenderung zurueck. Wer im Feld *Lieferant* oder *Leistungsart* einen neuen Namen
eintippt, legt ihn gleich an - er steht sofort in der Auswahl. Bei einer neuen *Leistungsart* fragt die App
nach: meist ist das eher eine *Leistung* ("Als Leistung übernehmen").

Leistungsarten (Stand 8): Auto (Service, Reparatur, Versicherung, Verkehrssteuer, Treibstoff), Gesundheit
(Arzt, Spital, Zahnarzt, Apotheke), Krankenkasse, ÖV, Ferien & Reisen, Bank & Karten (Konto, Depot,
Kreditkarte), Internet & TV, Handy, Strom, Heizung & Gas, Wasser & Abfall, Miete & Nebenkosten,
Versicherung, Steuern, Abos & Medien, Handwerker & Haushalt, Einkauf, Bildung & Kinder, Mitgliedschaft &
Verein, Vorsorge. Beim Update werden die alten, unveraenderten Leistungsarten (Auto Service, Zahnarzt,
Kreditkarte ...) entfernt und gelernte Regeln umgestellt; selbst geaenderte bleiben stehen.

**Warum? – Erkennung erklaeren** (Knopf unter *Korrekturen lernen*, Strg+I, auch als Tooltip der Felder):
je Feld Wert, Sicherheit und die Regel dahinter (Briefkopf, Stichwoerter mit Punkte-Rangliste aller Typen
und Leistungsarten, Beschriftung wie "steht bei «Rechnungsnummer»", gelernte Regel). *Regel aendern*
oeffnet die passende Liste an der richtigen Stelle; *Beschriftung festlegen* merkt fuer diesen Lieferanten,
hinter welchem Text Nummer/Datum/Betrag stehen; *Gelernte Regel loeschen*. Das Fenster bleibt offen und
folgt dem gewaehlten Dokument.

Pakete: Fehlt nach einem Update ein Paket (z. B. extract-msg fuer .msg), fragt die App beim Start bzw.
nach dem Erkennen *Jetzt installieren?* und liest die betroffenen Dateien danach gleich.

### Vorrang
Bei Dokumenttypen und Leistungsarten: Zusatzpunkte, wenn ein *starkes* Stichwort trifft (Vorrang x Gewicht).
Fuer Faelle, in denen ein Dokument zu mehreren passt - z. B. Mahnung vor Rechnung (jede Mahnung enthaelt
'Rechnung'). 0 = kein Vorrang. Die Reihenfolge der *Leistungen* ist ein eigener Vorrang: bei mehreren
Treffern zuerst die obere.

### Gegenwoerter fuer Leistungen
Ein Stichwort mit `!` davor schliesst die Leistung aus: `"Provisorische Steuerrechnung {Jahr}":
["steuerrechnung", "!definitive"]`. **Anlernen:** Beim Ablegen/Lernen wird gemerkt, was die Regeln erkannt
hatten. *Listen > Leistungsarten > Gegenwoerter vorschlagen…* zeigt Woerter, die in falsch erkannten
Dokumenten standen, aber in keinem richtigen; vorangekreuzt sind Stichwoerter der richtigen Leistung.
Wirksam nach *Speichern*. (Fuer einen einzelnen Lieferanten reicht oft *Korrekturen lernen*: das merkt
eine wenn/dann-Regel nur fuer diesen Lieferanten.)

### Lernen beim Abhaken (Geprueft)
Sobald ein Dokument abgehakt wird (✓ Geprueft, Strg+Enter oder Haken in der Liste), lernt die App:
geaenderte Felder wie mit *Korrekturen lernen* (Namen, IBAN, wenn/dann fuer Typ/Leistungsart/Leistung -
auch 'nichts erkannt -> Leistung' -, Beschriftungen und Lage von Nummer/Datum/Betrag), das Logo und ein
KI-Beispiel. Die uebrigen Dokumente bekommen so mit *Neu erkennen* gleich die richtigen Werte. Strg+Z auf
'Abhaken' nimmt auch das Gelernte zurueck. Beim Ablegen wird nur nachgelernt, wenn sich seither etwas
geaendert hat. Abschaltbar: Menue *KI > Beim Abhaken (Geprueft) lernen*. Der Knopf *Korrekturen lernen*
lernt sofort, ohne abzuhaken.

### Gelerntes zuruecksetzen
*Listen > Gelerntes zuruecksetzen…*: Regeln/Beschriftungen/Lagen, IBAN, Logos, KI-Beispiele und
Tabellenvorlagen - alles oder nur fuer einen Lieferanten. Vorher wird nach `sicherung\gelernt-<Zeit>` im
Datenordner kopiert; *Sicherung zurueckspielen…* oder Strg+Z holt es zurueck. Die Listen bleiben.
Empfehlung: nicht alles loeschen, sondern gezielt den Lieferanten, bei dem die Erkennung falsch lernt.

### Gelerntes teilen (viele Benutzer)
*Listen > Gelerntes teilen*:
- **Mein Gelerntes teilen (exportieren)…** schreibt einen **Beitrag** `<beitrag_id>.json` in einen gemeinsamen
  Ordner (Netzlaufwerk, Git-Repo `gemeinsam\beitraege`). Erneutes Teilen ueberschreibt den eigenen Beitrag
  (eine Stimme je Benutzer).
  Enthalten ist nur Allgemeines: Lieferanten (weitere Namen/Webadressen, Unterordner), wenn/dann-Regeln,
  Beschriftungen und Lagen, Logo-Fingerabdruecke, Tabellenvorlagen, Dokumenttypen, Leistungsarten/Leistungen,
  Steuer-Marker. **Nicht** enthalten: IBAN, Empfaenger, Adressen, eigene Namen, Profile, Pfade, Einstellungen,
  KI-Beispiele (Text echter Dokumente). Eintraege mit Name/Adresse eines Empfaengers oder einer IBAN werden
  weggelassen (die Anzahl steht im Log).
- **Gelerntes anderer zusammenfuehren…** liest alle Beitraege eines Ordners. Je Eintrag (z. B. «Swisscom:
  Leistung wenn Internet») zaehlt jeder Beitrag eine Stimme, der eigene Stand auch; es gilt der Wert, den die
  meisten haben (**haeufigstes gewinnt**, bei Gleichstand bleibt der eigene). Listen (Steuer-Marker) werden
  vereinigt. Vorher zeigt die App, was neu ist und was sich aendert, und sichert (zurueck: *Gelerntes
  zuruecksetzen > Sicherung zurueckspielen*; Strg+Z).
- **Mein Gelerntes an Git senden** (nur in der Entwicklungsumgebung mit `.git` und installiertem git; auch
  `Gelerntes_an_git.bat` bzw. `python -m app.cli --gelerntes-an-git`): Beitrag nach `gemeinsam\beitraege`
  schreiben und nur diese Datei committen und pushen (`git add`, `git commit`, `git pull --rebase --autostash`,
  `git push`).
- Die **Download-Version** bringt die Beitraege aus `gemeinsam\beitraege` mit und uebernimmt sie beim ersten
  Start (wenn noch nichts gelernt ist).

## Andere Dateitypen (Mail, Office, Text, Bild)
Ausser PDFs werden im Eingang auch erkannt und abgelegt:

| Typ | Endungen | Vorschau / Erkennung |
|---|---|---|
| E-Mail | .eml, .msg (Outlook) | Kopf (Von, An, Datum, Betreff) und Mailtext; HTML-Mails wie im Mailprogramm (Tabellen, Formatierung, eingebettete Bilder; Bilder aus dem Internet werden nicht geladen); **Anhaenge werden einzeln erkannt** |
| Office | .docx .docm .xlsx .xlsm .pptx .odt .ods .odp .doc .xls .ppt | mit Microsoft Office originalgetreu (Word/Excel/PowerPoint, unsichtbar, nur lesend); ohne Office der Text der Datei (alte .doc/.ppt brauchen Office) |
| Text | .txt .csv .md .rtf .html .htm .log .tsv | Text als Seiten |
| Bild | .jpg .png .tif .bmp .gif .webp .heic | Texterkennung wie bei Scans (.heic braucht pillow-heif) |

- In der Ablage landet das **Original** (gleiche Endung), umbenannt nach dem Namensschema:
  `Swisscom\55-2_2026.12.03.docx`. Danach geht das Original wie bei PDFs ins Archiv.
- E-Mails: jeder Anhang (PDF, Word, Bild ...) ist ein eigenes Dokument und wird fuer sich abgelegt
  (PDF-Anhaenge werden wie gewohnt in Dokumente getrennt). Der Mailtext wird nur ein eigenes Dokument
  (als .eml/.msg abgelegt), wenn die Mail keine verwertbaren Anhaenge hat oder der Text laenger ist
  (ab etwa 300 Zeichen ohne Signatur/Zitat). Kleine Bilder (Logos, Signaturen) werden uebersprungen.
  Die Mail wird archiviert, sobald alle ihre Dokumente abgelegt sind. In der Liste: `Mail.msg › Rechnung.pdf`.
- Originale lassen sich nicht trennen oder mit anderen zusammenfuehren (nur PDFs).
- Vorschau-PDFs und ausgepackte Anhaenge liegen in `%APPDATA%\rechnungs-sortierer\vorschau` und `anhaenge`.
- Benoetigte Pakete (in `requirements.txt`): `extract-msg` (Outlook-Mails), `xlrd` (.xls ohne Excel),
  `pillow-heif` (iPhone-Fotos), `pywin32` (Vorschau ueber Microsoft Office). Fehlt eines, meldet die App
  das bei der betroffenen Datei; alles andere laeuft weiter.

## Ablegen, Archiv und Rueckgaengig
Ohne `--ablegen` ist jeder Lauf ein Probelauf. Mit `--ablegen`:
- Dokumente werden in die Ablage geschrieben; fehlende Unterordner werden angelegt, nie wird etwas
  ueberschrieben, alles kommt ins Protokoll (`protokolle\`).
- Danach wird das Original ins Archiv verschoben (`<Archiv>\JJJJ-MM\`; ohne Einstellung
  `<Eingang>\_Archiv`), aber nur wenn alle Dokumente der Datei abgelegt wurden. Ist das Original noch
  in einem anderen Programm geoeffnet, bleibt es im Eingang (Hinweis in der Ausgabe).
- Abgelegte PDFs sind durchsuchbar: Seiten, die per Texterkennung gelesen wurden (Scans), bekommen den
  erkannten Text als unsichtbare Textebene; Schriften mit "privaten" Zeichen (Bank-PDF/A) werden so
  repariert, dass Kopieren und Suchen lesbaren Text liefert. Das Original bleibt unveraendert.
  Ausschalten: `"ocr_textebene": false` in `settings.json`.
- Ein abgelegtes Original, das danach nicht mehr im Eingang liegt (archiviert oder weggenommen), ist
  vergessen: legt man dieselbe Datei wieder in den Eingang (z. B. aus dem Archiv zurueckgeholt), wird sie
  wie eine neue Datei erkannt - auch nach einem Neustart.
- Bereits abgelegte Seiten derselben Datei werden uebersprungen. Liegt dasselbe Dokument aus einer
  anderen Datei schon da (gleicher Name, gleiche Seitenzahl, fast gleicher Text, z. B. zwei
  Scan-Versionen), wird es als "Duplikat" nicht nochmals abgelegt.

`--rueckgaengig letzte` (oder `--rueckgaengig <Protokoll.csv>`) holt die Originale aus dem Archiv
zurueck, loescht die abgelegten Dateien und leere neue Ordner.
- Ist eine Datei noch geoeffnet (z. B. im PDF-Programm), fragt das Programm: dort schliessen und Enter
  = nochmals versuchen, `s` = ueberspringen. Hast du im PDF-Programm etwas geaendert, fragt dieses
  beim Schliessen selbst, ob gespeichert werden soll.
- Wurde eine abgelegte Datei seither veraendert und gespeichert, fragt das Programm, ob sie trotzdem
  geloescht werden soll (Standard: behalten).
- Uebersprungenes kann spaeter mit demselben Befehl nachgeholt werden; Erledigtes wird nicht doppelt
  gemacht.

## Ordner und Dateinamen
Vorlagen in `settings.json`:

    "ablage_vorlage": "{Lieferant}\\{Typ}"
    "name_lang": "{Lieferant}_{Typ}_{Nummer}_{Datum}_{Leistung}_{Leistungsdatum}"
    "name_kurz": "{Nummer}_{Datum}_{Leistung}_{Leistungsdatum}"
    "dateiname": "kurz"

Platzhalter: {Lieferant} {Typ} {Nummer} {Datum} {Leistung} {Leistungsart} {Inhalt} {Leistungsdatum}
{Jahr} {Monat} {Betrag} {Waehrung} {Empfaenger}. Leere Felder fallen samt Trennzeichen weg (auch leere
Klammern).

Je Profil (*Profile verwalten > Dateinamen*): eine eigene Standardvorlage und abweichende Vorlagen fuer
bestimmte Dokumenttypen, z. B. Standard `{Lieferant}_{Datum}_{Nummer}`, Kontoauszug
`{Lieferant}_{Jahr}-{Monat}`. Sie gehen den allgemeinen Vorlagen vor (gilt fuer den gewaehlten Namen
kurz/lang); leer = allgemeine Vorlage. {Leistung} = genaue Leistung (z. B. Internet + Festnetz),
{Inhalt} = Leistung, sonst Leistungsart. Datumsformat ueberall `jjjj.mm.tt`.

- Bestehende Ordner werden auf jeder Ebene erkannt ("Rechnung" -> "Rechnungen", "Vertrag" -> "Verträge",
  Kontoauszug -> "Auszüge", Steuerdokument -> "Steuern", Infoschreiben -> "Korrespondenz").
- Unterordner nach Dokumenttyp nur, wenn fuer den Lieferanten so bestimmt (`typ_unterordner`):
  "auto" = nur wenn der Lieferanten-Ordner schon Typ-Unterordner hat; je Lieferant in
  `lieferanten.json` ueberschreibbar, z. B. `{"Swisscom": {"typ_unterordner": true}}`.
- **Ablageort von Hand (ab 1.2.3; als Knopf ab 1.2.2):** ✎ hinter der Ablage-Zeile rechts (siehe *Orte aendern*): Ordner waehlen,
  in den das Dokument kommt - *nur fuer dieses Dokument* (wird nicht gelernt, gilt vor dem gelernten Ort) oder
  *merken fuer Lieferant/Typ*. Gelernt wird er je **Lieferant und Typ** (`lieferanten.json`, Schluessel `ablage`,
  z. B. `{"Koller Liegenschaften AG": {"ablage": {"Kontoauszug": "Koller Liegenschaften AG\\Bank"}}}`) und gilt
  sofort fuer alle Dokumente dieses Lieferanten/Typs in der Liste und kuenftig; danach kommt keine Vorlage und kein
  Typ-Unterordner mehr dazu, nur der Dateiname. Liegt der Ordner in der Ablage des Empfaengers, wird er relativ
  gespeichert (gilt auch fuer andere Benutzer und wird beim Teilen des Gelernten mitgegeben), sonst als voller
  Pfad (nur fuer diesen Rechner, wird nicht geteilt). Ohne Typ gilt er fuer alle Typen des Lieferanten (`*`).
  ✎ > *Gelernten Ort entfernen*. Strg+Z nimmt alles zurueck.

## Erkennung
- Dokumenttyp (Rechnung, Mahnung, Gutschrift, Vertrag, Police, Kontoauszug, Anleitung, Infoschreiben,
  ...): `dokumenttypen.json`, frei erweiterbar.
- Leistungsart (Internet & TV, Handy, Strom, Auto Service, ...) und genaue Leistung (z. B.
  "Halbtax-Abo"): `kategorien.json`. Reihenfolge fuer die Leistung: Woerterbuch -> Betreffzeile
  (z. B. "Wäschetrockner repariert") -> teuerste Position -> mit KI das lokale Sprachmodell.
- Neue Standardwerte werden bei Programm-Updates in diese Dateien uebernommen; eigene Aenderungen
  bleiben erhalten.
- PDFs aus dem E-Banking/Rechnungsportal (PDF/A, z. B. Sunrise), deren Text beim Kopieren nur aus
  Kaestchen/Punkten besteht: die Zeichen liegen im "privaten" Unicode-Bereich und werden zurueckuebersetzt;
  ist eine Schrift gar nicht lesbar, wird die Seite wie ein Scan per Texterkennung gelesen.
- Lieferanten: Briefkopf, Webadresse, Fusszeile, UID/IBAN; bestehende Ordner werden auch erkannt, wenn
  der Brief sie anders nennt (css.ch -> "CSS Versicherung", "Neue Aargauer Bank" -> "NAB") oder der Scan
  Lesefehler hat ("Bluewln" -> "Bluewin"). Weitere Namen eines Ordners in `lieferanten.json`:

      "Bänziger + Zollinger GMBH": {"aliase": ["Elektroberatungscenter", "elektroberatungscenter.ch"]}

- Aufteilung: Beilagen bleiben beim Hauptdokument (Seiten "2 von n", Kopien gemahnter Rechnungen,
  Seiten mit gemeinsamer Referenz oder ohne eigene Nummer). Kleine Dateien (bis 6 Seiten) werden
  vorsichtig getrennt; grosse Stapel-Scans (ab 20 Seiten) trennen eher, z. B. bei neuer Anschrift oder
  neuem Logo-Namen oben auf der Seite. `--debug` zeigt die Bewertung jeder Seitengrenze.

## Positionen (Rechnungszeilen)
    python -m app.cli "C:\pfad\rechnung.pdf" --kurz --positionen

Sucht eine Tabelle mit Spaltenkoepfen (Pos, Bezeichnung, Menge, Preis, Betrag, Datum, Tarif ...) bis zur
Total-Zeile, teilt sie anhand der Luecken in Spalten und haengt umgebrochene Beschreibungen an die Zeile
davor. Ausgabe tabulator-getrennt (laesst sich in Excel einfuegen). Funktioniert bei klaren Tabellen gut,
bei Steuerrechnungen und mehrzeiligen Koepfen nur teilweise - dafuer ist in der Oberflaeche das
Auswaehlen des Bereichs und Verschieben der Spaltengrenzen vorgesehen.

## KI (Ollama, optional)
Die KI wird nur gefragt mit `--ki` (bei unsicheren Dokumenten), `--ki-immer` (bei jedem Dokument) oder
dauerhaft mit `--einstellen ki=auto` (ausschalten: `ki=aus` oder einmalig `--ohne-ki`).
Voraussetzung: Ollama laeuft, Modell installiert (`ollama pull qwen2.5:7b`). Modell, Adresse und
Zeitlimit in `settings.json` (`ollama_model`, `ollama_url`, `ollama_timeout`). Am Ende des Laufs steht,
wie viele Anfragen es gab und ob das Modell auf der GPU oder der CPU lief (wie `ollama ps`).

**In der Oberflaeche:** Menue *KI* - Modus (aus / nur wenn unsicher / bei jedem Dokument), Textmodell,
Bildmodell, *Verbindung testen*. Knopf **KI fragen (Strg+K)**: oeffnet das KI-Fenster und fragt sofort die
zuletzt gewaehlten Modelle (eines oder mehrere; Variante mit Seitenbild / nur Text / beides - wird gemerkt).
Die KI liefert **alle Felder**: Empfaenger (aus dem Profil), Typ, Lieferant, Leistungsart, Leistung, Zusatz,
Nummer, Datum, Leistungsdatum, Betrag, Waehrung. Je Feld den gewuenschten Wert anklicken (✔), *Aktuell*
anklicken = behalten; leere Felder sind mit dem ersten Vorschlag vorbelegt. *Uebernehmen* setzt die Werte
(Strg+Z je Feld). Dasselbe Fenster dient zum Vergleichen und Bewerten (siehe unten).

**Bildmodell (empfohlen):** `ollama pull qwen2.5vl:7b` (Alternativen `gemma3:12b`, `llama3.2-vision`),
dann im Menue *KI > Bildmodell* waehlen. Damit sieht die KI die Seite als Bild - auch bei Fotos/Scans ohne
Text, bei unsicherem Lieferanten oder Dokumenttyp. Sie liefert Typ, Lieferant, Leistungsart, Leistung und
fuellt fehlende Nummer, Datum und Betrag (Hinweis "KI (Bild)").

**Welches Modell?** Am besten an den eigenen Dokumenten vergleichen (siehe *Modelle vergleichen* unten).
- `qwen2.5vl:7b` - bewaehrt, schnell, gutes Deutsch (Bildmodell).
- `qwen3.5:4b` / `qwen3.5:9b` - neuer, verstehen Text **und** Bild: als Text- und Bildmodell zugleich
  eintragen, dann bleibt nur ein Modell im Speicher.
- `qwen3-vl:4b-instruct` / `qwen3-vl:8b-instruct` - die *-instruct*-Variante nehmen; die Standardvariante
  denkt vor jeder Antwort lange nach und ist um ein Vielfaches langsamer.
- `glm-ocr` - reines Texterkennungsmodell (sehr klein, sehr gute Texterkennung), aber kein
  Gespraechsmodell: versteht die Fragen nach Lieferant, Leistung und Kategorie nicht zuverlaessig.
  Nicht als Text- oder Bildmodell eintragen.
Kontextlaenge: die App verlangt 16384 Tokens (`ollama_kontext` in settings.json). Der Ollama-Standard ist
zu klein fuer Text, Seitenaufbau und Seitenbild zusammen - Ollama schneidet dann still die Anweisungen ab.
Braucht die Grafikkarte dafuer zu viel Speicher, den Wert auf 8192 senken.
Liefert ein Modell keine verwertbare Antwort, steht der Grund in der Meldung bzw. unter der Tabelle von
`app.kivergleich` (Ollama-Fehler, Zeitlimit oder die Rohantwort des Modells).
Die App schaltet das 'Nachdenken' der Modelle ab (`think: false`); aeltere Ollama-Versionen ohne diesen
Schalter funktionieren weiter. Neue Modelle brauchen eine aktuelle Ollama-Version.

**Seitenaufbau:** Die KI bekommt nicht nur den Text, sondern auch den Aufbau der ersten Seite: jede Zeile
mit Lage (oben/mitte/unten, links/mitte/rechts) und Schriftgroesse im Vergleich zum Fliesstext
(`gross x1.4`, `GROSS x2.0`). So erkennt sie Briefkopf, Empfaenger und Ueberschriften - auch ohne Bildmodell.
Die Schriftgroesse kommt aus der Hoehe der Woerter (Text-PDF oder Texterkennung).

**Groesste Ueberschrift als Leistung (auch ohne KI):** Findet das Woerterbuch nichts, nimmt die Erkennung die
groesste Schrift unter dem Briefkopf als Leistung (Hinweis "groesste Schrift"). Nicht in Frage kommen:
Logo/Firmenname, Adresse, Beschriftungen (Datum, Nummer ...), Datum, Betrag und reine Dokumenttypen
('Rechnung Nr. 123'). Ist bereits ein Betreff erkannt, wird die Ueberschrift nur als Alternative angeboten.

**Logo markieren:** Wird beim Lieferanten-Picken ein Bereich ohne Text markiert (Logo), liest zuerst die
Texterkennung den Schriftzug; klappt das nicht, fragt die App das Bildmodell, wem das Logo gehoert.

**Aus Korrekturen lernen:** Jedes abgelegte bzw. gelernte Dokument wird mit den richtigen Werten in
`ki_beispiele.jsonl` gemerkt (max. 1000). Bei der naechsten Anfrage bekommt die KI die 3 aehnlichsten
Beispiele mit (Few-Shot) - das wirkt sofort, ohne Neutraining. Ein-/ausschalten und loeschen im Menue *KI*.
*Trainingsdaten exportieren…* schreibt die Beispiele als JSONL im Chat-Format; damit laesst sich ausserhalb
der App ein Modell feinabstimmen (z.B. Unsloth, braucht eine GPU) und danach in Ollama laden.

### KI-Modelle hinzufuegen und entfernen
*KI > Modell hinzufuegen (herunterladen)…*: Namen aus ollama.com/library waehlen oder eintippen (Vorschlaege
u. a. `qwen3.5:4b`, `qwen3.5:9b`, `gemma3:4b`, `qwen2.5vl:7b`); geladen wird ueber Ollama (wie `ollama pull`) im
Hintergrund mit Fortschritt (GB) und *Abbrechen*. Danach unter *KI > Textmodell/Bildmodell* einstellen.
*KI > Modell entfernen…* loescht ein installiertes Modell (wie `ollama rm`); ist es als Text- oder Bildmodell
eingestellt, sagt die Rueckfrage das. Ollama muss laufen.

### PC-Ausstattung fuer KI (welche Modelle passen?)
*KI > PC-Ausstattung fuer KI (Modelle bei Google finden)…* zeigt, was fuer ein lokales Modell zaehlt:
Betriebssystem, Prozessor (Kerne/Threads), Arbeitsspeicher (frei), Grafikkarte(n) mit Grafikspeicher (NVIDIA
ueber `nvidia-smi`, sonst aus der Windows-Registry; Onboard-Grafik teilt den Arbeitsspeicher), freier Platz im
Ordner der Ollama-Modelle (`OLLAMA_MODELS` bzw. `%USERPROFILE%\.ollama\models`), Ollama-Version und installierte
Modelle. Daraus wird eine Frage, die 8 Modelle fuer Ollama vorschlagen laesst: 2 schnelle, 2 schnelle und gute,
2 langsamere aber bessere, 2 nur auf Qualitaet - mit Namen fuer `ollama pull`, Groesse, Speicherbedarf, Vision
ja/nein und Dauer pro Seite. *In Google fragen* oeffnet Google im KI-Modus (`udm=50`; die normale Suche liest
nur 32 Woerter); *Frage kopieren* fuer Gemini/ChatGPT. Die Frage ist im Fenster aenderbar. Nur lesen, nichts
wird installiert; die Uebersicht steht auch im Debug-Protokoll. Modul: `app/hwinfo.py`.

### Nur vorhandene KI-Modelle
Ueberall, wo Modelle zur Auswahl stehen (KI fragen, KI-Modelle vergleichen, Text-/Bildmodell waehlen, Modelle
mitnehmen), erscheinen nur Modelle, die auf diesem Rechner wirklich installiert und vollstaendig sind.
Ausgeblendet werden Cloud-Modelle (Ollama listet sie, sie laufen aber nicht lokal) und abgebrochene Downloads
oder Kopien (Manifest da, Dateien fehlen); der Hinweis im Fenster nennt sie mit Grund. Ein eingestelltes Modell,
das fehlt, steht in der Auswahl als «(nicht installiert)». *Modell-Bewertungen*: Bewertungen nicht installierter
Modelle sind ausgeblendet (Haken «nur installierte Modelle»).

### KI-Zeitlimit und Kontextlaenge
*KI > Zeitlimit pro Anfrage* (Standard 120 s, 10-3600 s): so lange wartet die App hoechstens auf eine Antwort.
Die erste Anfrage laedt das Modell und dauert laenger; grosse Modelle (z. B. Bildmodelle) oder ein Rechner
ohne Grafikkarte brauchen mehr. *KI > Kontextlaenge* (num_ctx, Standard 16384). Beides steht auch in
`settings.json` (`ollama_timeout`, `ollama_kontext`).

### KI ohne Grafikkarte (ab 1.2.4)
Die App selbst braucht keine Grafikkarte (Texterkennung, PDF und Oberflaeche laufen auf dem Prozessor). Ollama
rechnet ohne eigene Grafikkarte (oder mit Onboard-Grafik) ebenfalls auf dem Prozessor - das geht, ist aber
deutlich langsamer. Gemessen mit `qwen3.5:4b` und einer Testrechnung (i9-13900HX, 24 Kerne, Grafikkarte per
`num_gpu=0` abgeschaltet):

| | Text, erste Anfrage | Text | Text+Bild, erste Anfrage | Text+Bild |
|---|---|---|---|---|
| Grafikkarte | 11 s | 1.4 s | 12 s | 1.7 s |
| nur Prozessor | 25 s | 11 s | 47 s | 12 s |

Ein Buero-PC mit 4-6 Kernen braucht ein Mehrfaches. Darum (Modul `app/llm/tuning.py`):
- **Rechner erkennen:** *KI › Rechner fuer KI*: *Automatisch erkennen* (Standard; eigene Grafikkarte mit
  mind. 2 GB Grafikspeicher laut `nvidia-smi`/Registry - nach der ersten Antwort zaehlt, was Ollama meldet, wie
  `ollama ps`), *Nur Prozessor* oder *Grafikkarte* (`ki_rechner` = `auto` / `cpu` / `gpu`).
- **Im CPU-Betrieb:** Zeitlimit mindestens 600 s, Kontextlaenge hoechstens 8192, Seitenbild 896 statt 1400 Pixel,
  Modell 30 Minuten im Speicher halten (`keep_alive`; Ollama entlaedt sonst nach 5 Minuten, Neuladen kostet
  15-60 s), beim Erkennen ein Seitenbild nur bei Dokumenten ohne brauchbaren Text (Scan, Foto). *KI fragen*
  (Strg+K) schickt das Bild weiterhin mit, wenn gewuenscht.
- **Zu langsam:** Zwei Zeitlimits hintereinander schalten die KI fuer den Lauf ab (Meldung im Logfenster bzw.
  `HINWEIS KI:` in der Kommandozeile) - vorher wartete jedes unsichere Dokument das volle Zeitlimit ab.
- **KI im Hintergrund** (Oberflaeche, `ki_hintergrund`, Standard an): Beim Erkennen gelten erst die Regeln und das
  Gelernte, die Liste ist sofort da. Danach fragt die App die KI fuer die vorgemerkten unsicheren Dokumente
  nacheinander (Statuszeile «KI: 3 von 12 …») und uebernimmt jedes Ergebnis sofort - aber nur, solange das
  Dokument nicht angefasst wurde (keine Aenderung, nicht abgehakt, nicht getrennt/zusammengefuehrt). Aus: KI
  waehrend des Erkennens wie bisher. Die Kommandozeile fragt immer waehrend des Laufs.
- **Anzeige:** *KI › Verbindung testen* nennt den Rechner fuer KI und wo das geladene Modell laeuft (Grafikkarte,
  teilweise oder nur Prozessor); geprueft werden Text- und Bildmodell mit genauem Namen.
- **Setup:** Hat der PC weniger als 8 GB Arbeitsspeicher, bietet das Setup *KI einrichten* nur noch nicht
  angekreuzt und mit Hinweis an. *KI › PC-Ausstattung fuer KI* warnt ebenfalls.

### KI einrichten: passende Modelle fuer diesen PC (ab 1.2.4)
*KI › KI einrichten (passende Modelle fuer diesen PC)…* und am Schluss des Setups (Haken *KI einrichten*, startet
`Rechnungs-Sortierer.exe --ki-einrichten [--modelle-liste DATEI]`). Das Fenster
- liest die Ausstattung (`app/hwinfo.py`: Grafikkarte mit Grafikspeicher, Arbeitsspeicher, Threads, Ollama,
  installierte Modelle) und holt die aktuellen Download-Groessen von ollama.com (Registry; ohne Angaben zum PC,
  ohne Internet gelten die Werte der Liste),
- bewertet eine Liste von Modellen, die Text und Bild verstehen (`app/llm/recommend.py`: qwen3.5 0.8b/2b/4b/9b/27b,
  gemma3 4b/12b, qwen3-vl 4b/8b-instruct, qwen2.5vl:7b): passt es ganz in den Grafikspeicher, teilweise oder nur in
  den Arbeitsspeicher (4 GB bleiben fuer Windows und Programme), geschaetzte Sekunden pro Seite (aus der Messung
  oben, skaliert mit Modellgroesse und Threads), Qualitaet (Sterne),
- empfiehlt das beste Modell, das hoechstens ca. 30 s pro Seite braucht (sonst das schnellste passende), dazu je
  eines *schneller* und *genauer (langsamer)*; unter 8 GB Arbeitsspeicher keines,
- installiert auf Wunsch Ollama (winget, notfalls ollama.com) und die angekreuzten Modelle (Fortschritt in GB,
  *Abbrechen*), stellt das gewaehlte Modell als Text- und Bildmodell ein und schaltet die KI auf *nur wenn unsicher*.
Wurde das Programm mit `--modelle M1 M2 --modelle-internet` gebaut, sind diese Modelle im Fenster vorgewaehlt.
*Weitere Vorschlaege (Google)…* oeffnet dieselbe Frage wie *PC-Ausstattung fuer KI*.

## Bedienhinweise
- **✕ neben jedem Feld** leert den Wert (Rueckgaengig mit Strg+Z).
- **Dateiliste:** Doppelklick oeffnet die Datei mit dem Standardprogramm; Rechtsklick: *Datei oeffnen*,
  *Im Ordner zeigen*, *Pfad kopieren* (auch Strg+Umschalt+C). Abgelegte Dokumente: die abgelegte Datei.
- Listen-, Profil-, Erklaer- und KI-Fenster merken sich Groesse und Position.
- **Logfenster** (unten): jede Aktion mit Uhrzeit; laengere Aktionen melden den Start (▶ …) sofort und das
  Ergebnis danach. Warnungen und Hinweise aus Meldungsfenstern stehen auch hier (⚠ / ℹ). Beim Erkennen eine
  Zeile je Datei.
- **Neu erkennen nach Listen-Aenderungen** mit Fortschritt (Balken in der Statuszeile, Fenster mit
  *Abbrechen*; bereits neu Erkanntes bleibt).
- **App-Symbol** in Fenster und Taskleiste (unter Windows mit eigener App-Kennung, auch beim Start mit
  Python); `packaging/icon.ico` wird fuer die gebauten Programme und das Setup verwendet.
- **Leistung** ist eine Auswahlliste mit den Leistungen der gewaehlten Leistungsart (frei editierbar).
- Aenderungen an den Listen (auch direkt in den JSON-Dateien) aktualisieren die Auswahllisten sofort.
- Die Vorschau oeffnet PDFs aus dem Speicher, die Dateien bleiben also nicht gesperrt. Ist eine Datei beim
  Archivieren trotzdem kurz belegt (Virenscanner, Indexdienst), versucht die App es bis zu dreimal erneut.

## Erkennung pruefen (Sollwerte)
1. `python -m app.cli "C:\Testordner" --kurz --csv C:\temp\soll.csv`
2. `soll.csv` in Excel oeffnen, **nur falsche Werte korrigieren**, speichern
   (unveraendert = richtig, leere Zelle = soll leer sein, `*` = egal, `a|b` = beides richtig;
   falsche Aufteilung: richtige Seiten in 'Seiten' eintragen, Zeilen loeschen/kopieren)
3. `python -m app.pruefen C:\temp\soll.csv --ablage "C:\Temp\Test KI" --bericht C:\temp\fehler.csv`
   (`--pdf-ordner` falls die PDFs verschoben wurden, `--nur Lieferant Datum` fuer einzelne Felder)

Zeigt die Trefferquote je Feld (mit Vergleich zum letzten Pruefungslauf) und alle Abweichungen.

### Modelle an einzelnen Dokumenten vergleichen (ohne Sollwerte)
    python -m app.kivergleich "C:\Temp\rechnung.pdf" --modelle qwen2.5:7b+qwen2.5vl:7b qwen3.5:9b qwen3.5:4b

Zeigt je Dokument eine Tabelle: was die Regeln erkannt haben und was jedes Modell sagt (Typ, Lieferant,
Leistung, Kategorie, Nummer, Datum, Betrag, Sicherheit, Sekunden). Mehrere Dateien oder ein Ordner gehen auch.
`text+bild` = Textmodell plus Bildmodell; nur ein Name = dasselbe Modell fuer beides (qwen3.5, qwen3-vl).
`--ohne-bild` schickt nur Text. Reine Textmodelle (qwen2.5:7b) mit `+bildmodell` oder `--ohne-bild` verwenden.

`--varianten beides` fragt jedes Modell mit und ohne Seitenbild (zeigt, was es allein aus Text und
Seitenaufbau schliesst); `--varianten text` = nur Text.

**In der Oberflaeche:** Menue *KI > KI-Modelle vergleichen…* - installierte Modelle ankreuzen (alle oder
einzelne), Variante waehlen (mit Bild / nur Text / beides). Je Modell eine Spalte neben den Werten der Maske:
gruen = gleich, hellgruen = aehnlich, rot = anders; im Kopf die Trefferzahl. Modelle ohne Bildverstaendnis
(laut Ollama) werden nur mit Text gefragt. *Als Text-/Bildmodell verwenden* uebernimmt das markierte Modell.
Tipp: zuerst die Maske korrigieren, dann vergleichen.

### Modelle bewerten
Im Fenster *KI-Modelle vergleichen* nach dem Lauf je Modell optional eine Note (1-5) waehlen und
*Bewertung speichern*. Gespeichert werden je Modell und Variante (Bild/Text): Treffer gegenueber der Maske,
die einzelnen Felder, Dauer und Note (`ki_bewertungen.jsonl` im Datenordner). Nochmals speichern im selben
Lauf ersetzt, zaehlt nicht doppelt. **Vorher die Maske korrigieren** - sie ist der Massstab.
Ab 1.2.0 speichert die App die Bewertungen beim **Uebernehmen** und beim **Schliessen** selbst (gleicher Lauf:
ersetzt). Beim Uebernehmen gilt als Massstab die Maske mit den uebernommenen Werten.

**Standard-Modelle fuer *KI fragen*:** *KI > KI fragen: Standard-Modelle…* (oder im Fenster *Als Standard merken*):
diese Modelle sind beim Oeffnen angekreuzt (`ki_fragen_standard`); ohne Standard wie bisher die zuletzt gewaehlten.

*Auswertung…* (oder Menue *KI > Modell-Bewertungen…*): je Modell der Durchschnitt aus den **letzten X**
Bewertungen (einstellbar, 0 = alle) - Treffer %, Note, Sekunden und die Trefferquote je Feld; beste zuerst,
Spalten sortierbar. Auf der Kommandozeile:

    python -m app.kivergleich --auswertung --letzte 20

### Modelle mit Sollwerten vergleichen (Trefferquote)
Mit derselben `soll.csv` nacheinander verschiedene Modelle pruefen (die Einstellungen bleiben unveraendert):

    python -m app.pruefen C:\temp\soll.csv --ki-immer --modell qwen2.5:7b --bildmodell qwen2.5vl:7b
    python -m app.pruefen C:\temp\soll.csv --ki-immer --modell qwen3.5:9b --bildmodell qwen3.5:9b
    python -m app.pruefen C:\temp\soll.csv --ki-immer --modell qwen3.5:4b --bildmodell -

`--ki-immer` fragt die KI bei jedem Dokument (sonst nur bei unsicheren), `--bildmodell -` = ohne Bild.
Am Ende stehen Trefferquote, Anzahl Anfragen und Dauer. Vorher `ollama pull <modell>`.

## Tests
    python -m pytest -q                       (alle; Oberflaeche ohne Bildschirm: QT_QPA_PLATFORM=offscreen)
    python -m pytest -q -k stempel            (nur Tests mit "stempel" im Namen)

Die Tests arbeiten nur mit synthetischen Dateien (erzeugte PDFs, nachgebautes Ollama, nachgebaute
Netzlaufwerke) in temporaeren Ordnern (`RS_DATA_DIR`) - echte Daten werden nie beruehrt. Einige Tests pruefen
Ablaeufe mit Threads; vor einer Weitergabe die Tests zweimal laufen lassen. Geprueft werden u. a. auch das
Setup-Skript (`setup.iss`: Kommentare, Funktionen, `#ifdef`, BOM), die Zeilenenden der PowerShell-Installer
(CRLF) und die Bau-Befehle. Nicht geprueft werden koennen ohne Windows: der echte Bau, Inno Setup, winget und
die Installation - dafuer *Testen* oben. GitHub Actions fuehrt Tests und Bau unter Windows aus.

Erkennung mit eigenen Dokumenten pruefen: siehe *Erkennung pruefen (Sollwerte)*.

## Datenschutz
Echte Rechnungen (`*.pdf`), `*.csv`, `*.db`, `settings.json` und `kategorien.json` sind per `.gitignore`
vom Repo ausgeschlossen. Vor jedem Commit `git status` pruefen.

Alles laeuft lokal; Ollama wird nur ueber die eingestellte Adresse gefragt (Standard: dieser Rechner).
Cloud-Modelle von Ollama werden nicht angeboten. **Benutzerdaten-Pakete** enthalten den ganzen Datenordner,
also auch Zwischenspeicher mit Inhalten echter Dokumente (`cache\`, `seitencache\`, `gedreht\`, `vorschau\`,
`anhaenge\`) und Protokolle - Pakete wie die Dokumente selbst behandeln (nicht per Mail verschicken, Stick
nach Gebrauch loeschen).
