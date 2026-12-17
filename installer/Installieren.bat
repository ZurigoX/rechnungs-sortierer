@echo off
rem Rechnungs-Sortierer installieren (ohne Administratorrechte)
powershell.exe -NoProfile -ExecutionPolicy Bypass -File "%~dp0installer\install.ps1" %*
