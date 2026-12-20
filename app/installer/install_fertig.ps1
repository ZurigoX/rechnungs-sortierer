# Rechnungs-Sortierer (fertiges Programm, ohne Python) installieren - ohne Administratorrechte
# Wird von Installieren.bat gestartet. Kopiert den Ordner 'programm', legt Verknuepfungen an,
# uebernimmt ein Datenpaket (rechnungs-sortierer-daten_*.zip neben Installieren.bat).
param([switch]$OhneFragen)
$ErrorActionPreference = "Stop"
$Here       = Split-Path -Parent $MyInvocation.MyCommand.Path
$PaketDir   = Split-Path -Parent $Here
$Quelle     = Join-Path $PaketDir "programm"
$InstallDir = Join-Path $env:LOCALAPPDATA "Programs\Rechnungs-Sortierer"
$Log        = Join-Path $env:TEMP "rechnungs-sortierer-installation.log"
Start-Transcript -Path $Log -Force | Out-Null

function Schritt($text) { Write-Host ""; Write-Host "==> $text" -ForegroundColor Cyan }
function Info($text)    { Write-Host "    $text" }

function Cli {
    # Kommandozeile des fertigen Programms: rs.exe (PyInstaller) oder Rechnungs-Sortierer.exe cli (Nuitka)
    $rs = Join-Path $InstallDir "rs.exe"
    if (Test-Path $rs) { & $rs @args } else { & (Join-Path $InstallDir "Rechnungs-Sortierer.exe") cli @args }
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

try {
    Write-Host "Rechnungs-Sortierer - Installation (fertiges Programm)" -ForegroundColor Green
    if (-not (Test-Path (Join-Path $Quelle "Rechnungs-Sortierer.exe"))) {
        throw "Rechnungs-Sortierer.exe fehlt im Ordner 'programm' - bitte das ganze Paket entpacken."
    }

    $DataDir = Waehle-Datenordner
    Schritt "Programm kopieren"
    if (Test-Path $InstallDir) {
        Get-Process -Name "Rechnungs-Sortierer", "rs" -ErrorAction SilentlyContinue | Stop-Process -Force -ErrorAction SilentlyContinue
        Start-Sleep -Milliseconds 500
        Get-ChildItem $InstallDir -Exclude "uninstall.ps1" | Remove-Item -Recurse -Force
    }
    New-Item -ItemType Directory -Force -Path $InstallDir | Out-Null
    Copy-Item -Recurse -Force (Join-Path $Quelle "*") $InstallDir
    Copy-Item -Force (Join-Path $Here "uninstall.ps1") $InstallDir
    Info "Nach $InstallDir"
    Schreibe-Datenordner $DataDir

    Schritt "Benutzerdaten"
    $wahl = Frage-Benutzerdaten $DataDir
    $paket = Get-ChildItem -Path $PaketDir -Filter "rechnungs-sortierer-daten*.zip" -ErrorAction SilentlyContinue |
             Sort-Object LastWriteTime -Descending | Select-Object -First 1
    if ($wahl -eq "behalten") {
        Info "Vorhandene Benutzerdaten bleiben unveraendert."
    } elseif ($paket -and $wahl -eq "ueberschreiben") {
        Info "Datenpaket: $($paket.Name) - ersetzt die bisherigen Daten (Sicherung neben dem Datenordner)"
        Cli --daten-import $paket.FullName --ersetzen | Out-Host
    } elseif ($paket) {
        Info "Datenpaket: $($paket.Name)"
        $a = if ($OhneFragen) { "j" } else { Read-Host "    Daten uebernehmen? [J/n]" }
        if ([string]::IsNullOrWhiteSpace($a) -or $a.Trim().ToLower().StartsWith("j")) {
            Cli --daten-import $paket.FullName | Out-Host
        }
    } elseif ($wahl -eq "ueberschreiben") {
        Cli --daten-zuruecksetzen | Out-Host
    } else {
        Info "Kein Datenpaket gefunden - es wird leer gestartet."
    }

    $modelle = $null
    $mdir = Join-Path $PaketDir "ki-modelle"
    if (Test-Path (Join-Path $mdir "rechnungs-sortierer-modelle.json")) { $modelle = $mdir }
    else {
        $mz = Get-ChildItem -Path $PaketDir -Filter "rechnungs-sortierer-modelle*.zip" -ErrorAction SilentlyContinue |
              Sort-Object LastWriteTime -Descending | Select-Object -First 1
        if ($mz) { $modelle = $mz.FullName }
    }
    if ($modelle) {
        Schritt "KI-Modelle"
        $a = if ($OhneFragen) { "j" } else { Read-Host "    KI-Modelle aus dem Paket einspielen (ohne Internet)? [J/n]" }
        if ([string]::IsNullOrWhiteSpace($a) -or $a.Trim().ToLower().StartsWith("j")) {
            Cli --modelle-import $modelle | Out-Host
        }
    }
    # Ollama (KI) und Texterkennung: fehlen sie auf diesem Rechner, Installation anbieten
    $ollamaExe = Join-Path $env:LOCALAPPDATA "Programs\Ollama\ollama.exe"
    if (-not (Test-Path $ollamaExe) -and -not (Get-Command ollama -ErrorAction SilentlyContinue)) {
        Schritt "KI (Ollama)"
        $a = if ($OhneFragen) { "n" } else { Read-Host "    Ollama ist nicht installiert - jetzt installieren (Internet, ca. 1 GB)? [J/n]" }
        if ([string]::IsNullOrWhiteSpace($a) -or $a.Trim().ToLower().StartsWith("j")) {
            Cli --installieren ollama | Out-Host
        }
    }
    $tess = @((Join-Path $InstallDir "tesseract\tesseract.exe"), "C:\Program Files\Tesseract-OCR\tesseract.exe",
              (Join-Path $env:LOCALAPPDATA "Programs\Tesseract-OCR\tesseract.exe")) | Where-Object { Test-Path $_ }
    if (-not $tess) {
        Schritt "Texterkennung (Tesseract)"
        $a = if ($OhneFragen) { "n" } else { Read-Host "    Tesseract fehlt - jetzt installieren (Internet)? [J/n]" }
        if ([string]::IsNullOrWhiteSpace($a) -or $a.Trim().ToLower().StartsWith("j")) {
            Cli --installieren tesseract | Out-Host
        }
    }

    $liste = Join-Path $PaketDir "ki-modelle.txt"
    if (-not $modelle -and (Test-Path $liste)) {
        Schritt "KI-Modelle aus dem Internet"
        Info ("Vorgesehen: " + ((Get-Content $liste | Where-Object { $_ -and -not $_.StartsWith("#") }) -join ", "))
        $a = if ($OhneFragen) { "n" } else { Read-Host "    Jetzt laden (braucht Ollama und Internet, mehrere GB)? [J/n]" }
        if ([string]::IsNullOrWhiteSpace($a) -or $a.Trim().ToLower().StartsWith("j")) {
            Cli --modelle-laden-liste $liste | Out-Host
        }
    }

    Schritt "Verknuepfungen"
    $shell = New-Object -ComObject WScript.Shell
    $exe = Join-Path $InstallDir "Rechnungs-Sortierer.exe"
    $startmenu = Join-Path $env:APPDATA "Microsoft\Windows\Start Menu\Programs\Rechnungs-Sortierer"
    New-Item -ItemType Directory -Force -Path $startmenu | Out-Null
    foreach ($ziel in @((Join-Path ([Environment]::GetFolderPath("Desktop")) "Rechnungs-Sortierer.lnk"),
                        (Join-Path $startmenu "Rechnungs-Sortierer.lnk"))) {
        $l = $shell.CreateShortcut($ziel)
        $l.TargetPath = $exe
        $l.WorkingDirectory = $InstallDir
        $l.Save()
    }
    $key = "HKCU:\Software\Microsoft\Windows\CurrentVersion\Uninstall\RechnungsSortierer"
    New-Item -Path $key -Force | Out-Null
    Set-ItemProperty -Path $key -Name DisplayName -Value "Rechnungs-Sortierer"
    Set-ItemProperty -Path $key -Name InstallLocation -Value $InstallDir
    Set-ItemProperty -Path $key -Name DisplayIcon -Value $exe
    Set-ItemProperty -Path $key -Name UninstallString -Value "powershell.exe -NoProfile -ExecutionPolicy Bypass -File `"$InstallDir\uninstall.ps1`""
    Set-ItemProperty -Path $key -Name NoModify -Value 1 -Type DWord
    Set-ItemProperty -Path $key -Name NoRepair -Value 1 -Type DWord

    Schritt "Pruefen"
    Cli --version | Out-Host
    Write-Host ""
    Write-Host "Fertig. Start ueber das Symbol 'Rechnungs-Sortierer' auf dem Desktop." -ForegroundColor Green
}
catch {
    Write-Host "FEHLER: $($_.Exception.Message)" -ForegroundColor Red
    Write-Host "Details im Protokoll: $Log"
    Stop-Transcript | Out-Null
    if (-not $OhneFragen) { Read-Host "Enter zum Schliessen" | Out-Null }
    exit 1
}
Stop-Transcript | Out-Null
if (-not $OhneFragen) { Read-Host "Enter zum Schliessen" | Out-Null }
