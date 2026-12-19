@echo off
rem Eigenes Gelerntes (ohne IBAN, Namen, Adressen) nach gemeinsam\beitraege schreiben, committen, pushen
cd /d "%~dp0"
if exist .venv\Scripts\python.exe (set PY=.venv\Scripts\python.exe) else (set PY=python)
%PY% -m app.cli --gelerntes-an-git
pause
