@echo off
rem Rechnungs-Sortierer (Oberflaeche) starten - Doppelklick oder Verknuepfung auf den Desktop
cd /d "%~dp0"
start "" ".venv\Scripts\pythonw.exe" -m app.gui %*
