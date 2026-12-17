@echo off
rem Fertiges Programm mit PyInstaller bauen (Modus "ein Ordner"). Ergebnis in dist\
cd /d "%~dp0.."
".venv\Scripts\python.exe" packaging\bauen.py pyinstaller --setup %*
pause
