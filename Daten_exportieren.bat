@echo off
rem Auf dem ALTEN Rechner: Benutzerdaten fuer den Umzug sichern (ZIP auf dem Desktop)
cd /d "%~dp0"
if exist ".venv\Scripts\python.exe" (
  ".venv\Scripts\python.exe" -m app.cli --daten-export %*
) else (
  python -m app.cli --daten-export %*
)
pause
