@echo off
rem Fertiges Programm mit Nuitka bauen (nach C uebersetzt, dauert 20-60 Minuten). Ergebnis in dist\
cd /d "%~dp0.."
".venv\Scripts\python.exe" packaging\bauen.py nuitka --setup %*
pause
