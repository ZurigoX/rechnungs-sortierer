"""Startpunkt der Oberflaeche fuer PyInstaller/Nuitka (Rechnungs-Sortierer.exe)."""
import sys

if len(sys.argv) > 1 and sys.argv[1] == "cli":          # Nuitka: eine .exe fuer beides
    from app.cli import main as cli_main
    raise SystemExit(cli_main(sys.argv[2:]))

from app.gui.main import main

raise SystemExit(main())
