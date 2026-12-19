# Rechnungs-Sortierer entfernen. Benutzerdaten (%APPDATA%\rechnungs-sortierer) bleiben, ausser man bestaetigt.
$ErrorActionPreference = "Continue"
$InstallDir = Join-Path $env:LOCALAPPDATA "Programs\Rechnungs-Sortierer"
$DataDir    = Join-Path $env:APPDATA "rechnungs-sortierer"
$zeiger     = Join-Path $InstallDir "datenordner.txt"          # bei der Installation gewaehlter Speicherort
if (Test-Path $zeiger) {
    $v = Get-Content $zeiger -Encoding UTF8 | Where-Object { $_.Trim() -and -not $_.Trim().StartsWith("#") } | Select-Object -First 1
    if ($v) { $DataDir = $v.Trim().Trim('"') }
}
Write-Host "Rechnungs-Sortierer entfernen" -ForegroundColor Cyan
$a = Read-Host "Programm wirklich entfernen? [j/N]"
if (-not $a.Trim().ToLower().StartsWith("j")) { exit 0 }
Remove-Item -Force -ErrorAction SilentlyContinue (Join-Path ([Environment]::GetFolderPath("Desktop")) "Rechnungs-Sortierer.lnk")
Remove-Item -Recurse -Force -ErrorAction SilentlyContinue (Join-Path $env:APPDATA "Microsoft\Windows\Start Menu\Programs\Rechnungs-Sortierer")
Remove-Item -Path "HKCU:\Software\Microsoft\Windows\CurrentVersion\Uninstall\RechnungsSortierer" -Recurse -Force -ErrorAction SilentlyContinue
$b = Read-Host "Auch Benutzerdaten (Einstellungen, Gelerntes, Vorlagen, Protokolle) loeschen? [j/N]"
if ($b.Trim().ToLower().StartsWith("j")) { Remove-Item -Recurse -Force -ErrorAction SilentlyContinue $DataDir; Write-Host "Benutzerdaten geloescht." }
else { Write-Host "Benutzerdaten bleiben in $DataDir" }
Set-Location $env:TEMP
Remove-Item -Recurse -Force -ErrorAction SilentlyContinue $InstallDir
Write-Host "Entfernt. (Python, Tesseract und Ollama bleiben installiert.)" -ForegroundColor Green
Read-Host "Enter zum Schliessen" | Out-Null
