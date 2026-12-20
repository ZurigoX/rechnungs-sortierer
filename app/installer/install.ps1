# Rechnungs-Sortierer - Installation fuer Windows 10/11 (ohne Administratorrechte)
#
# Wird von Installieren.bat gestartet. Schritte:
#   1. Python 3.13 suchen, sonst installieren (winget, sonst python.org)
#   2. Programm nach %LOCALAPPDATA%\Programs\Rechnungs-Sortierer kopieren, eigene Python-Umgebung (.venv)
#   3. Tesseract (Texterkennung) und deutsche/englische Sprachdaten
#   4. Datenpaket vom alten Rechner uebernehmen (rechnungs-sortierer-daten_*.zip neben Installieren.bat)
#   5. optional Ollama (lokale KI)
#   6. Verknuepfungen (Desktop, Startmenue), Eintrag unter "Apps & Features"
# Protokoll: %TEMP%\rechnungs-sortierer-installation.log
param([switch]$OhneFragen)

$ErrorActionPreference = "Stop"
$ProgressPreference = "SilentlyContinue"          # Downloads sonst sehr langsam
$Here       = Split-Path -Parent $MyInvocation.MyCommand.Path
$PaketDir   = Split-Path -Parent $Here
$Quelle     = Join-Path $PaketDir "programm"
$InstallDir = Join-Path $env:LOCALAPPDATA "Programs\Rechnungs-Sortierer"
$DataDir    = Join-Path $env:APPDATA "rechnungs-sortierer"
$Log        = Join-Path $env:TEMP "rechnungs-sortierer-installation.log"
$PyVersion  = "3.13.1"

Start-Transcript -Path $Log -Force | Out-Null

function Schritt($text) { Write-Host ""; Write-Host "==> $text" -ForegroundColor Cyan }
function Info($text)    { Write-Host "    $text" }
function Warnung($text) { Write-Host "    ACHTUNG: $text" -ForegroundColor Yellow }

function Frage($text, $standard) {
    if ($OhneFragen) { return $standard }
    $hint = if ($standard) { "[J/n]" } else { "[j/N]" }
    $a = Read-Host "    $text $hint"
    if ([string]::IsNullOrWhiteSpace($a)) { return $standard }
    return $a.Trim().ToLower().StartsWith("j")
}

function Waehle-Datenordner {
    # Speicherort der Benutzerdaten: bisherige Wahl (datenordner.txt) oder %APPDATA%\rechnungs-sortierer
    $standard = Join-Path $env:APPDATA "rechnungs-sortierer"
    $alt = Join-Path $InstallDir "datenordner.txt"
    if (Test-Path $alt) {
        $v = Get-Content $alt -Encoding UTF8 | Where-Object { $_.Trim() -and -not $_.Trim().StartsWith("#") } | Select-Object -First 1
        if ($v) { $standard = $v.Trim().Trim('"') }
    }
    if ($OhneFragen) { return $standard }
    Write-Host ""
    Write-Host "==> Speicherort der Benutzerdaten (Einstellungen, Profile, Gelerntes, Protokolle)" -ForegroundColor Cyan
    $a = Read-Host "    Ordner [Enter = $standard]"
    if ([string]::IsNullOrWhiteSpace($a)) { return $standard }
    return $a.Trim().Trim('"')
}

function Frage-Benutzerdaten($dir) {
    # liegen am Speicherort schon Daten: behalten (Standard) oder alles ueberschreiben?
    if (-not (Test-Path (Join-Path $dir "settings.json"))) { return "leer" }
    if ($OhneFragen) { return "behalten" }
    Write-Host "    Am Speicherort liegen schon Benutzerdaten: $dir"
    $a = Read-Host "    [B]ehalten (nur Programm installieren/aktualisieren) oder alles [U]eberschreiben (vorher gesichert)? [B/u]"
    if ($a -and $a.Trim().ToLower().StartsWith("u")) { return "ueberschreiben" }
    return "behalten"
}

function Schreibe-Datenordner($dir) {
    New-Item -ItemType Directory -Force -Path $dir | Out-Null
    $zeilen = @("# Speicherort der Benutzerdaten (Rechnungs-Sortierer, bei der Installation gewaehlt)", $dir)
    [System.IO.File]::WriteAllLines((Join-Path $InstallDir "datenordner.txt"), $zeilen, (New-Object System.Text.UTF8Encoding($true)))
    Info "Benutzerdaten: $dir"
}

function Hat-Winget { return [bool](Get-Command winget -ErrorAction SilentlyContinue) }

function Python-Version($exe, $vorArgs) {
    try {
        $out = & $exe @vorArgs -c "import sys; print('%d.%d' % sys.version_info[:2])" 2>$null
        if ($LASTEXITCODE -eq 0 -and $out) { return [version]($out | Select-Object -Last 1) }
    } catch { }
    return $null
}

function Finde-Python {
    $kandidaten = @(
        @{ exe = "py";     args = @("-3.13") },
        @{ exe = "py";     args = @("-3.12") },
        @{ exe = (Join-Path $env:LOCALAPPDATA "Programs\Python\Python313\python.exe"); args = @() },
        @{ exe = (Join-Path $env:LOCALAPPDATA "Programs\Python\Python312\python.exe"); args = @() },
        @{ exe = "python"; args = @() }
    )
    foreach ($k in $kandidaten) {
        if (($k.exe -like "*\*") -and -not (Test-Path $k.exe)) { continue }
        $v = Python-Version $k.exe $k.args
        if ($v -and $v -ge [version]"3.12") {
            $a = $k.args
            $exe = & $k.exe @a -c "import sys; print(sys.executable)"
            return ($exe | Select-Object -Last 1)
        }
    }
    return $null
}

try {
    Write-Host "Rechnungs-Sortierer - Installation" -ForegroundColor Green
    Write-Host "Ziel: $InstallDir"
    if (-not (Test-Path (Join-Path $Quelle "app"))) { throw "Ordner 'programm' fehlt neben Installieren.bat - bitte das ganze Paket entpacken." }

    # ------------------------------------------------------------------ 1. Python
    Schritt "Python suchen"
    $py = Finde-Python
    if (-not $py) {
        Info "Python 3.12 oder neuer nicht gefunden - wird installiert."
        $ok = $false
        if (Hat-Winget) {
            Info "Installation mit winget ..."
            winget install -e --id Python.Python.3.13 --scope user --silent --accept-package-agreements --accept-source-agreements | Out-Host
            $ok = ($LASTEXITCODE -eq 0)
        }
        if (-not $ok) {
            $url = "https://www.python.org/ftp/python/$PyVersion/python-$PyVersion-amd64.exe"
            $setup = Join-Path $env:TEMP "python-$PyVersion-amd64.exe"
            Info "Download $url"
            Invoke-WebRequest -Uri $url -OutFile $setup -UseBasicParsing
            Info "Installation (nur fuer diesen Benutzer) ..."
            $p = Start-Process -FilePath $setup -ArgumentList "/quiet InstallAllUsers=0 PrependPath=1 Include_launcher=1 Include_test=0" -Wait -PassThru
            if ($p.ExitCode -ne 0) { throw "Python-Installation fehlgeschlagen (Code $($p.ExitCode))." }
        }
        $py = Finde-Python
        if (-not $py) { throw "Python wurde installiert, aber nicht gefunden. Bitte den Rechner neu anmelden und Installieren.bat nochmals starten." }
    }
    Info "Python: $py"

    # ------------------------------------------------------------------ 2. Programm
    $DataDir = Waehle-Datenordner
    Schritt "Programm kopieren"
    $update = Test-Path (Join-Path $InstallDir "app")
    New-Item -ItemType Directory -Force -Path $InstallDir | Out-Null
    if ($update) {
        Info "Vorhandene Installation wird aktualisiert (Benutzerdaten bleiben)."
        Remove-Item -Recurse -Force (Join-Path $InstallDir "app")
    }
    Copy-Item -Recurse -Force (Join-Path $Quelle "*") $InstallDir
    Copy-Item -Force (Join-Path $Here "uninstall.ps1") $InstallDir
    Info "Kopiert nach $InstallDir"
    Schreibe-Datenordner $DataDir

    Schritt "Python-Umgebung einrichten (dauert beim ersten Mal einige Minuten)"
    $venvPy = Join-Path $InstallDir ".venv\Scripts\python.exe"
    if (-not (Test-Path $venvPy)) {
        & $py -m venv (Join-Path $InstallDir ".venv")
        if ($LASTEXITCODE -ne 0) { throw "Python-Umgebung konnte nicht erstellt werden." }
    }
    & $venvPy -m pip install --upgrade pip --disable-pip-version-check | Out-Host
    & $venvPy -m pip install -r (Join-Path $InstallDir "requirements.txt") --disable-pip-version-check | Out-Host
    if ($LASTEXITCODE -ne 0) { throw "Pakete konnten nicht installiert werden (Internetverbindung?)." }
    & $venvPy -c "import pymupdf, PySide6, rapidfuzz, pytesseract; print('Pakete ok')" | Out-Host
    if ($LASTEXITCODE -ne 0) { throw "Pakete fehlen nach der Installation." }

    # ------------------------------------------------------------------ 3. Tesseract
    Schritt "Texterkennung (Tesseract)"
    $tess = $null
    $cmd = Get-Command tesseract -ErrorAction SilentlyContinue
    if ($cmd) { $tess = $cmd.Source }
    foreach ($c in @("C:\Program Files\Tesseract-OCR\tesseract.exe", "C:\Program Files (x86)\Tesseract-OCR\tesseract.exe",
                     (Join-Path $env:LOCALAPPDATA "Programs\Tesseract-OCR\tesseract.exe"))) {
        if (-not $tess -and (Test-Path $c)) { $tess = $c }
    }
    if ($tess) {
        Info "Gefunden: $tess"
    } elseif (Frage "Tesseract fehlt (noetig fuer gescannte PDFs). Jetzt installieren?" $true) {
        if (Hat-Winget) {
            winget install -e --id UB-Mannheim.TesseractOCR --silent --accept-package-agreements --accept-source-agreements | Out-Host
            if ($LASTEXITCODE -ne 0) { Warnung "Installation nicht erfolgreich - spaeter von https://github.com/UB-Mannheim/tesseract/wiki installieren." }
        } else {
            Warnung "winget fehlt. Bitte Tesseract von https://github.com/UB-Mannheim/tesseract/wiki installieren."
        }
    }
    # Sprachdaten Deutsch + Englisch in den eigenen Ordner (unabhaengig von der Tesseract-Installation)
    $tessdata = Join-Path $DataDir "tessdata"
    New-Item -ItemType Directory -Force -Path $tessdata | Out-Null
    foreach ($lang in @("deu", "eng")) {
        $f = Join-Path $tessdata "$lang.traineddata"
        if (-not (Test-Path $f)) {
            try {
                Invoke-WebRequest -Uri "https://github.com/tesseract-ocr/tessdata_fast/raw/main/$lang.traineddata" -OutFile $f -UseBasicParsing
                Info "Sprachdaten $lang geladen."
            } catch { Warnung "Sprachdaten $lang konnten nicht geladen werden: $($_.Exception.Message)" }
        }
    }

    # ------------------------------------------------------------------ 4. Datenpaket
    Schritt "Benutzerdaten vom alten Rechner"
    $wahl = Frage-Benutzerdaten $DataDir
    $paket = Get-ChildItem -Path $PaketDir -Filter "rechnungs-sortierer-daten*.zip" -ErrorAction SilentlyContinue |
             Sort-Object LastWriteTime -Descending | Select-Object -First 1
    if ($wahl -eq "behalten") {
        Info "Vorhandene Benutzerdaten bleiben unveraendert."
    } elseif ($wahl -eq "ueberschreiben") {
        Push-Location $InstallDir
        if ($paket) {
            Info "Datenpaket: $($paket.Name) - ersetzt die bisherigen Daten (Sicherung neben dem Datenordner)"
            & $venvPy -m app.cli --daten-import $paket.FullName --ersetzen | Out-Host
        } else {
            & $venvPy -m app.cli --daten-zuruecksetzen | Out-Host
        }
        Pop-Location
    } elseif ($paket) {
        Info "Datenpaket gefunden: $($paket.Name)"
        if (Frage "Einstellungen, Profile, Gelerntes und Vorlagen daraus uebernehmen?" $true) {
            Push-Location $InstallDir
            & $venvPy -m app.cli --daten-import $paket.FullName | Out-Host
            Pop-Location
        }
    } else {
        Info "Kein Datenpaket gefunden (rechnungs-sortierer-daten_*.zip neben Installieren.bat) - es wird leer gestartet."
        Info "Spaeter einspielen: Startmenue > Rechnungs-Sortierer Kommandozeile > python -m app.cli --daten-import PFAD.zip"
    }

    # ------------------------------------------------------------------ 4b. KI-Modelle (vom alten Rechner)
    $modelle = $null
    $mdir = Join-Path $PaketDir "ki-modelle"
    if (Test-Path (Join-Path $mdir "rechnungs-sortierer-modelle.json")) { $modelle = $mdir }
    else {
        $mz = Get-ChildItem -Path $PaketDir -Filter "rechnungs-sortierer-modelle*.zip" -ErrorAction SilentlyContinue |
              Sort-Object LastWriteTime -Descending | Select-Object -First 1
        if ($mz) { $modelle = $mz.FullName }
    }
    $modelleDa = $false
    if ($modelle) {
        Schritt "KI-Modelle vom alten Rechner"
        if (Frage "KI-Modelle aus dem Paket einspielen (ohne Internet)?" $true) {
            Push-Location $InstallDir
            & $venvPy -m app.cli --modelle-import $modelle | Out-Host
            Pop-Location
            $modelleDa = $true
        }
    }

    # ------------------------------------------------------------------ 5. Ollama (optional)
    Schritt "Lokale KI (Ollama, optional)"
    $ollama = Get-Command ollama -ErrorAction SilentlyContinue
    $ollamaExe = if ($ollama) { $ollama.Source } else { Join-Path $env:LOCALAPPDATA "Programs\Ollama\ollama.exe" }
    if (Test-Path $ollamaExe) {
        Info "Ollama gefunden: $ollamaExe"
    } elseif (Frage "Ollama installieren? (nur fuer --ki, ca. 5 GB mit Modell)" $false) {
        if (Hat-Winget) {
            winget install -e --id Ollama.Ollama --silent --accept-package-agreements --accept-source-agreements | Out-Host
        } else { Warnung "winget fehlt. Ollama von https://ollama.com/download installieren." }
    }
    $liste = Join-Path $PaketDir "ki-modelle.txt"
    if ((Test-Path $ollamaExe) -and -not $modelleDa -and (Test-Path $liste)) {
        $namen = Get-Content $liste | Where-Object { $_ -and -not $_.StartsWith("#") }
        if (Frage ("KI-Modelle aus dem Internet laden (" + ($namen -join ", ") + ")?") $true) {
            foreach ($n in $namen) { & $ollamaExe pull $n }
            $modelleDa = $true
        }
    }
    if ((Test-Path $ollamaExe) -and -not $modelleDa -and (Frage "KI-Modell herunterladen (qwen2.5:7b, ca. 4.7 GB)?" $false)) {
        & $ollamaExe pull qwen2.5:7b | Out-Host
    }

    # ------------------------------------------------------------------ 6. Verknuepfungen
    Schritt "Verknuepfungen anlegen"
    $shell = New-Object -ComObject WScript.Shell
    $pyw = Join-Path $InstallDir ".venv\Scripts\pythonw.exe"
    $startmenu = Join-Path $env:APPDATA "Microsoft\Windows\Start Menu\Programs\Rechnungs-Sortierer"
    New-Item -ItemType Directory -Force -Path $startmenu | Out-Null
    $desktop = [Environment]::GetFolderPath("Desktop")
    foreach ($ziel in @((Join-Path $desktop "Rechnungs-Sortierer.lnk"), (Join-Path $startmenu "Rechnungs-Sortierer.lnk"))) {
        $l = $shell.CreateShortcut($ziel)
        $l.TargetPath = $pyw
        $l.Arguments = "-m app.gui"
        $l.WorkingDirectory = $InstallDir
        $l.Description = "Rechnungen erkennen und ablegen"
        $l.Save()
    }
    $l = $shell.CreateShortcut((Join-Path $startmenu "Rechnungs-Sortierer Kommandozeile.lnk"))
    $l.TargetPath = "$env:WINDIR\System32\cmd.exe"
    $l.Arguments = "/k `"cd /d `"$InstallDir`" && .venv\Scripts\activate.bat && python -m app.cli --version`""
    $l.WorkingDirectory = $InstallDir
    $l.Save()
    $l = $shell.CreateShortcut((Join-Path $startmenu "Daten exportieren (fuer neuen Rechner).lnk"))
    $l.TargetPath = "$env:WINDIR\System32\cmd.exe"
    $l.Arguments = "/k `"cd /d `"$InstallDir`" && .venv\Scripts\python.exe -m app.cli --daten-export`""
    $l.WorkingDirectory = $InstallDir
    $l.Save()
    Info "Desktop und Startmenue: Rechnungs-Sortierer"

    # Eintrag unter Einstellungen > Apps (Deinstallieren)
    $version = (& $venvPy -c "import app; print(app.__version__)" | Select-Object -Last 1)
    $key = "HKCU:\Software\Microsoft\Windows\CurrentVersion\Uninstall\RechnungsSortierer"
    New-Item -Path $key -Force | Out-Null
    Set-ItemProperty -Path $key -Name DisplayName -Value "Rechnungs-Sortierer"
    Set-ItemProperty -Path $key -Name DisplayVersion -Value $version
    Set-ItemProperty -Path $key -Name Publisher -Value "privat"
    Set-ItemProperty -Path $key -Name InstallLocation -Value $InstallDir
    Set-ItemProperty -Path $key -Name UninstallString -Value "powershell.exe -NoProfile -ExecutionPolicy Bypass -File `"$InstallDir\uninstall.ps1`""
    Set-ItemProperty -Path $key -Name NoModify -Value 1 -Type DWord
    Set-ItemProperty -Path $key -Name NoRepair -Value 1 -Type DWord

    Schritt "Pruefen"
    Push-Location $InstallDir
    & $venvPy -m app.cli --version | Out-Host
    & $venvPy -m app.cli --profile | Out-Host
    Pop-Location

    Write-Host ""
    Write-Host "Fertig. Start ueber das Symbol 'Rechnungs-Sortierer' auf dem Desktop." -ForegroundColor Green
    Write-Host "Protokoll der Installation: $Log"
}
catch {
    Write-Host ""
    Write-Host "FEHLER: $($_.Exception.Message)" -ForegroundColor Red
    Write-Host "Details im Protokoll: $Log"
    Stop-Transcript | Out-Null
    if (-not $OhneFragen) { Read-Host "Enter zum Schliessen" | Out-Null }
    exit 1
}
Stop-Transcript | Out-Null
if (-not $OhneFragen) { Read-Host "Enter zum Schliessen" | Out-Null }
