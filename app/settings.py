"""Einstellungen: Pfade, OCR-Sprachen, Ollama-Modell.

Gespeichert als settings.json im Datenverzeichnis (nicht im Repo).
"""
from __future__ import annotations

import json
import os
import re
import shutil
import sys
from dataclasses import asdict, dataclass, field, fields
from pathlib import Path

APP_NAME = "rechnungs-sortierer"
DEFAULT_TESSERACT = r"C:\Program Files\Tesseract-OCR\tesseract.exe"


_DATA_DIRS: set[str] = set()


POINTER = "datenordner.txt"          # im Programmordner: gewaehlter Speicherort der Benutzerdaten (Setup)
_POINTERS: dict[str, Path | None] = {}


def default_data_dir() -> Path:
    """Standard-Speicherort: %APPDATA%\\rechnungs-sortierer (sonst ~/.rechnungs-sortierer)."""
    if os.environ.get("APPDATA"):
        return Path(os.environ["APPDATA"]) / APP_NAME
    return Path.home() / f".{APP_NAME}"


def pointer_path() -> Path:
    return program_dir() / POINTER


def _expand_env(text: str) -> str:
    return re.sub(r"%(\w+)%", lambda m: os.environ.get(m.group(1), m.group(0)), os.path.expanduser(text))


def pointed_data_dir(refresh: bool = False) -> Path | None:
    """Speicherort aus datenordner.txt im Programmordner (beim Setup gewaehlt) oder None."""
    p = pointer_path()
    key = str(p)
    if refresh or key not in _POINTERS:
        val = None
        try:
            raw = p.read_bytes()
        except OSError:
            raw = b""
        text = ""
        for enc in ("utf-8-sig", "mbcs", "cp1252", "latin-1"):
            try:
                text = raw.decode(enc)
                break
            except (UnicodeDecodeError, LookupError):
                continue
        line = next((ln.strip().strip('"') for ln in text.splitlines()
                     if ln.strip() and not ln.strip().startswith("#")), "")
        if line:
            val = Path(_expand_env(line))
        _POINTERS[key] = val
    return _POINTERS[key]


def set_data_dir(folder: str | Path | None) -> Path:
    """Speicherort der Benutzerdaten festlegen (None/'' oder Standard: datenordner.txt entfernen).
    Gilt ab dem naechsten Start. Liefert die Zeiger-Datei."""
    p = pointer_path()
    if not folder or Path(folder) == default_data_dir():
        p.unlink(missing_ok=True)
    else:
        p.write_text("# Speicherort der Benutzerdaten (Rechnungs-Sortierer)\n" + str(folder) + "\n", encoding="utf-8")
    _POINTERS.pop(str(p), None)
    return p


def data_dir() -> Path:
    """Datenverzeichnis (Datenbank, Einstellungen, eigener tessdata-Ordner).

    Reihenfolge: Umgebungsvariable RS_DATA_DIR, beim Setup gewaehlter Ort (datenordner.txt im Programmordner),
    sonst %APPDATA%\\rechnungs-sortierer.
    Wird sehr oft gebraucht: angelegt wird es nur beim ersten Mal (je Pfad), nicht bei jedem Aufruf."""
    override = os.environ.get("RS_DATA_DIR")
    if override:
        base = Path(override)
    else:
        base = pointed_data_dir() or default_data_dir()
    key = str(base)
    if key not in _DATA_DIRS or not base.is_dir():
        base.mkdir(parents=True, exist_ok=True)
        _DATA_DIRS.add(key)
    return base


def is_frozen() -> bool:
    """Als fertiges Programm gestartet (PyInstaller- oder Nuitka-Ordner, kein Python noetig)?"""
    return bool(getattr(sys, "frozen", False)) or "__compiled__" in globals()


def program_dir() -> Path:
    """Ordner des Programms: bei PyInstaller/Nuitka der Ordner der .exe, sonst der Projektordner."""
    if is_frozen():
        return Path(sys.executable).resolve().parent
    return Path(__file__).resolve().parent.parent


def find_tesseract() -> str:
    bundled = program_dir() / "tesseract" / "tesseract.exe"
    if is_frozen() and bundled.exists():           # fertiges Programm: mitgelieferte Texterkennung zuerst
        return str(bundled)
    found = shutil.which("tesseract")
    if found:
        return found
    candidates = [str(program_dir() / "tesseract" / "tesseract.exe"),   # mitgeliefert (fertiges Programm)
                  DEFAULT_TESSERACT, r"C:\Program Files (x86)\Tesseract-OCR\tesseract.exe"]
    if os.environ.get("LOCALAPPDATA"):
        candidates.append(str(Path(os.environ["LOCALAPPDATA"]) / "Programs" / "Tesseract-OCR" / "tesseract.exe"))
    return next((c for c in candidates if Path(c).exists()), "")


_OLD_NAME_DEFAULTS = {         # fruehere Standardvorlagen -> auf die aktuelle umstellen
    "name_lang": ["{Lieferant}_{Typ}_{Nummer}_{Datum}_{Inhalt}_{Leistungsdatum}",
                  "{Lieferant}_{Typ}_{Nummer}_{Datum}_{Leistung}_{Leistungsdatum}",
                  "{Lieferant}_{Typ}_{Nummer}_{Datum}_{Leistung}_{Zusatz}_{Leistungsdatum}"],
    "name_kurz": ["{Nummer}_{Datum}_{Inhalt}_{Leistungsdatum}", "{Nummer}_{Datum}_{Leistung}_{Leistungsdatum}",
                  "{Nummer}_{Datum}_{Leistung}_{Zusatz}_{Leistungsdatum}"],
}


def ipv4_localhost(url: str) -> str:
    """'http://localhost:11434' -> 'http://127.0.0.1:11434'. Unter Windows wird 'localhost' zuerst ueber IPv6
    (::1) versucht; Ollama hoert nur auf IPv4 - dann dauert jeder Verbindungsaufbau ~2 s. Andere Adressen
    (anderer Rechner) bleiben."""
    import re
    return re.sub(r"^(\w+://)localhost(?=[:/]|$)", r"\g<1>127.0.0.1", (url or "").strip(), flags=re.I)


@dataclass
class Settings:
    input_dir: str = ""        # Eingangsordner (PDFs zum Verarbeiten)
    target_dir: str = ""       # Wurzel der bestehenden Ablage (Lieferanten-Ordner)
    archive_dir: str = ""      # Hierhin werden verarbeitete Originale verschoben
    unbekannt_dir: str = ""    # Dokumente ohne erkannten Lieferanten (leer = <Ablage>\Unbekannt)
    # Profile mit mehreren Empfaengern und je eigener Ablage (siehe app/profiles.py)
    profile: dict = field(default_factory=dict)
    aktives_profil: str = ""   # Standard fuer die Kommandozeile (ohne --profil)
    start_profil: str = ""     # Oberflaeche: immer mit diesem Profil starten ("" = zuletzt verwendetes)
    letztes_profil: str = ""   # zuletzt in der Oberflaeche verwendetes Profil
    ocr_languages: str = "deu+eng"
    tesseract_cmd: str = ""    # leer = automatisch suchen
    ollama_model: str = "qwen2.5:7b"
    # Bildmodell: liest Seitenbilder und Logos (auch ohne Text im Dokument), z. B. qwen2.5vl:7b,
    # gemma3:12b, llama3.2-vision. Leer = nur Text an das Textmodell.
    ollama_vision_model: str = ""
    debug_protokoll: bool = False  # Debug-Protokoll (debug.log) aufzeichnen
    protokoll_max_mb: int = 5      # debug.log wird ab dieser Groesse gewechselt (fehler.log/haenger.log: 1 MB)
    protokoll_anzahl: int = 3      # so viele alte Dateien bleiben (debug.log.1 ...)
    protokoll_tage: int = 30       # alte Dateien (debug.log.1 ...) nach so vielen Tagen loeschen
    ablage_protokoll_monate: int = 3   # Ablage-Protokolle aelter als das je Jahr zusammenfuehren (nie loeschen)
    protokoll_letzte_pflege: str = ""  # Datum des letzten automatischen Aufraeumens (einmal am Tag)
    lernen_beim_pruefen: bool = True  # beim Abhaken (Geprueft) lernen: Korrekturen, Logo, KI-Beispiel
    ki_fragen_modelle: list = field(default_factory=list)  # 'KI fragen': zuletzt gewaehlte Modelle
    ki_fragen_standard: list = field(default_factory=list)  # 'KI fragen': standardmaessig angekreuzt (KI-Menue)
    ollama_modelle_ordner: str = ""  # Ordner der Ollama-Modelle, falls nicht automatisch gefunden
    systempruefung_version: str = ""   # Systempruefung beim ersten Start dieser Version schon gezeigt
    ki_export_messungen: int = 20
    ki_export_art: str = "datei"       # Programm bauen: Modelle als Datei mitnehmen | "internet" (ollama pull)  # Export der KI-Modelle: Durchschnitt ueber die letzten X Messungen (0 = alle)
    update_repo: str = "ZurigoX/rechnungs-sortierer"   # Updates: GitHub-Repo mit den Releases
    update_pruefen: bool = True           # beim Start (hoechstens einmal am Tag) nach Updates suchen
    update_kanal: str = "release"         # Updates: 'release' (stabil) oder 'rc' (auch Release Candidates)
    update_letzte_pruefung: str = ""      # jjjj.mm.tt der letzten Suche
    update_token: str = ""                # GitHub-Token fuer private Repos (Windows: mit DPAPI verschluesselt)
    beitrag_id: str = ""                  # Gelerntes teilen: eigene Beitrags-ID (Datei <id>.json)
    gemeinsam_ordner: str = ""            # Gelerntes teilen/zusammenfuehren: zuletzt gewaehlter Ordner
    ki_fragen_variante: str = "bild"  # 'KI fragen': bild | text | beides
    ki_beispiele: bool = True  # Korrekturen als Beispiele an die KI geben (lernt ohne Training)
    ki_logos_lernen: bool = True  # Logo sofort lernen, wenn KI (Bild) und Regeln denselben Lieferanten finden
    ollama_url: str = "http://127.0.0.1:11434"   # nicht 'localhost': Windows versucht zuerst IPv6 (je ~2 s)
    ollama_timeout: int = 120  # Sekunden pro Anfrage (erste Anfrage laedt das Modell)
    ollama_kontext: int = 16384  # Kontextlaenge (num_ctx); Ollama-Standard ist zu klein fuer Text+Bild+Aufbau
    ki_rechner: str = "auto"   # KI rechnet auf: auto (erkennen) | cpu (nur Prozessor) | gpu - siehe app/llm/tuning.py
    ki_hintergrund: bool = True  # Oberflaeche: Liste sofort zeigen, KI fuellt unsichere Dokumente danach nach
    neue_automatisch: bool = True  # Oberflaeche: neue Dateien im Eingang selbst erkennen
    ocr_textebene: bool = True  # abgelegte PDFs durchsuchbar: OCR-Text unsichtbar, kaputte Schriften repariert
    bau_setup: bool = True     # Datei > Programm bauen: zusaetzlich Setup.exe (Inno Setup)
    ordner_installation: str = ""   # zuletzt gewaehlter Ordner fuer Installationspakete / Setup
    ordner_daten: str = ""          # zuletzt gewaehlter Ordner fuer Benutzerdaten (Export/Import)
    metadaten_xml: bool = False  # Angaben als .xml neben dem abgelegten PDF speichern
    stempel_name: str = ""     # zweite Zeile im Bezahlt-Stempel: leer = Windows-Benutzer, "-" = kein Name
    stempel_ort: str = "automatisch"   # automatisch | oben rechts | oben links | unten rechts | unten links
    abgelegte_ausblenden: bool = True   # Oberflaeche: abgelegte Dokumente nach dem Ablegen aus der Liste nehmen
    kopie_verlauf: list = field(default_factory=list)   # zweiter Ort: die letzten 20 Ordner (neueste zuerst)
    ki_modus: str = "aus"      # Standard ohne --ki: "aus", "auto" (nur wenn unsicher) oder "immer"
    ocr_dpi: int = 300
    ocr_drehen: bool = True    # quer/kopfueber eingescannte Seiten erkennen (Tesseract OSD) und aufrecht ablegen
    ocr_parallel: int = 0      # so viele Scan-Seiten gleichzeitig erkennen (0 = automatisch: halbe Kernzahl, hoechstens 8)
    # Ablage und Dateinamen. Platzhalter: {Lieferant} {Typ} {Nummer} {Datum} {Inhalt} {Leistung}
    # {Leistungsart} {Leistungsdatum} {Jahr} {Monat} {Betrag} {Waehrung}
    # {Leistung} = genauere Leistung (z. B. 'Internet + Festnetz'); {Inhalt} = Leistung, sonst Leistungsart
    ablage_vorlage: str = "{Lieferant}\\{Typ}"
    # {Zusatz|Leistung}: steht etwas im Zusatz (z. B. Behandlung beim Arzt), dann der Zusatz, sonst die Leistung
    name_lang: str = "{Lieferant}_{Typ}_{Nummer}_{Datum}_{Zusatz|Leistung}_{Leistungsdatum}"
    name_kurz: str = "{Nummer}_{Datum}_{Zusatz|Leistung}_{Leistungsdatum}"
    dateiname: str = "kurz"            # welcher Vorschlag fuer den Zielpfad gilt: "kurz" oder "lang"
    # Unterordner nach Dokumenttyp ({Typ} in ablage_vorlage):
    #   "auto"  = nur wenn der Lieferanten-Ordner schon Typ-Unterordner hat (oder lieferanten.json es sagt)
    #   "immer" / "nie"
    typ_unterordner: str = "auto"
    # eigene Namen (Empfaenger), die nie als Lieferant/Ersteller gelten, z. B. ["Markus Zürcher"]
    eigene_namen: list = field(default_factory=list)
    rechtsform_entfernen: bool = True  # neue Lieferanten-Ordner ohne 'AG', 'GmbH', ...
    max_dateiname: int = 150           # Zeichen ohne .pdf
    min_text_chars: int = 30   # weniger Zeichen pro Seite => Scan => OCR

    @property
    def tessdata_dir(self) -> Path:
        d = data_dir() / "tessdata"
        d.mkdir(parents=True, exist_ok=True)
        return d

    @classmethod
    def path(cls) -> Path:
        return data_dir() / "settings.json"

    @classmethod
    def load(cls) -> "Settings":
        p = cls.path()
        s = cls()
        if p.exists():
            raw = json.loads(p.read_text(encoding="utf-8"))
            known = {f.name for f in fields(cls)}
            for k, v in raw.items():
                if k in known:
                    setattr(s, k, v)
            if "lernen_beim_ablegen" in raw and "lernen_beim_pruefen" not in raw:    # frueherer Name
                s.lernen_beim_pruefen = bool(raw["lernen_beim_ablegen"])
        # alte Standardvorlagen ({Inhalt} = Leistungsart als Rueckfall) auf {Leistung} umstellen
        for attr, old_defaults in _OLD_NAME_DEFAULTS.items():
            if getattr(s, attr) in old_defaults:
                setattr(s, attr, getattr(cls(), attr))
        if not s.tesseract_cmd or not Path(s.tesseract_cmd).exists():
            s.tesseract_cmd = find_tesseract()    # z. B. nach Umzug auf einen neuen Rechner
        s.ollama_url = ipv4_localhost(s.ollama_url)
        return s

    def save(self) -> None:
        self.path().write_text(
            json.dumps(asdict(self), indent=2, ensure_ascii=False), encoding="utf-8"
        )
