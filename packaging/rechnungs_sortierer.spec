# PyInstaller-Bauplan, Modus "ein Ordner":  python packaging/bauen.py pyinstaller
# Ergebnis: dist/Rechnungs-Sortierer/  mit  Rechnungs-Sortierer.exe (Oberflaeche) und rs.exe (Kommandozeile)
import os
from pathlib import Path

ROOT = Path(SPECPATH).parent
datas = [
    (str(ROOT / "app" / "recognition" / "standard_historie"), "app/recognition/standard_historie"),
    (str(ROOT / "app" / "recognition" / "standard_kategorien.json"), "app/recognition"),
    (str(ROOT / "app" / "installer"), "app/installer"),
    (str(ROOT / "app" / "gui" / "assets"), "app/gui/assets"),
    (str(ROOT / "app" / "db" / "schema.sql"), "app/db"),
    (str(ROOT / "README.md"), "."),
    (str(ROOT / "app" / "docs"), "app/docs"),          # Handbuch (Hilfe > Handbuch)
]
hidden = ["app.gui.main", "app.gui.profiles_dialog", "app.gui.positions", "app.gui.pageview", "app.gui.preload",
          "app.pruefen", "app.bundle", "app.datenpaket", "rapidfuzz.fuzz", "rapidfuzz.process", "app.formats"]
# andere Dateitypen (nur wenn installiert): Outlook-Mails, .xls, HEIC-Fotos, Word/Excel-Vorschau ueber Office
import importlib.util as _iu


def _have(mod):
    try:
        return _iu.find_spec(mod) is not None
    except ImportError:                       # z. B. win32com fehlt ganz (nicht Windows)
        return False


hidden += [m for m in ("extract_msg", "xlrd", "pillow_heif", "win32com.client", "pythoncom") if _have(m)]
# numpy/pandas/scipy wuerden nur ueber optionale Importe (pytesseract) mitkommen - braucht das Programm nicht
excludes = ["tkinter", "matplotlib", "pytest", "IPython", "numpy", "pandas", "scipy", "pymupdf.layout",
            "onnxruntime", "PIL.ImageQt", "PySide6.QtWebEngineCore", "PySide6.QtWebEngineWidgets",
            "PySide6.Qt3DCore", "PySide6.QtQuick", "PySide6.QtQml", "PySide6.QtMultimedia", "PySide6.QtCharts",
            "PySide6.QtDataVisualization", "PySide6.QtPdf"]

a_gui = Analysis([str(ROOT / "packaging" / "entry_gui.py")], pathex=[str(ROOT)], datas=datas,
                 hiddenimports=hidden, excludes=excludes, noarchive=False)
a_cli = Analysis([str(ROOT / "packaging" / "entry_cli.py")], pathex=[str(ROOT)], datas=[],
                 hiddenimports=["app.pruefen", "app.bundle", "app.datenpaket", "app.formats"]
                 + [m for m in hidden if not m.startswith(("app.", "rapidfuzz"))], excludes=excludes + ["PySide6"])
pyz_gui = PYZ(a_gui.pure)
pyz_cli = PYZ(a_cli.pure)
icon = str(ROOT / "packaging" / "icon.ico") if (ROOT / "packaging" / "icon.ico").exists() else None
exe_gui = EXE(pyz_gui, a_gui.scripts, [], exclude_binaries=True, name="Rechnungs-Sortierer", console=False,
              icon=icon, upx=False)
exe_cli = EXE(pyz_cli, a_cli.scripts, [], exclude_binaries=True, name="rs", console=True, icon=icon, upx=False)
coll = COLLECT(exe_gui, a_gui.binaries, a_gui.datas, exe_cli, a_cli.binaries, a_cli.datas,
               name="Rechnungs-Sortierer", upx=False)

# Nicht benoetigte Teile entfernen (Groesse)
import shutil as _sh
_out = Path(DISTPATH) / "Rechnungs-Sortierer" / "_internal"
for _p in ("pymupdf/layout", "pymupdf/mupdf-devel", "PySide6/Qt/qml", "PySide6/qml"):
    _sh.rmtree(_out / _p, ignore_errors=True)
