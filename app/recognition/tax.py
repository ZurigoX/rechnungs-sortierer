"""Steuerunterlagen: erkennen, Steuerjahr bestimmen, Kopie in den Steuerordner des Profils.

Ein Dokument ist eine Steuerunterlage, wenn einer der Marker im Text steht (Gross/klein und Zeilenumbrueche
egal), z. B. 'für das Ausfüllen Ihrer Steuererklärung'. Kurze Marker (ein, zwei Woerter wie 'Lohnausweis')
zaehlen nur als Ueberschrift (Kopf des Dokuments oder Zeilenanfang), nicht mitten im Fliesstext. Die Marker stehen in
<Datenordner>\\steuer_marker.json:

    {"marker": ["für das ausfüllen ihrer steuererklärung", "steuerausweis", ...],
     "gegen":  ["keine steuerunterlage"]}

'gegen' (optional): steht so ein Text im Dokument, ist es keine Steuerunterlage. Marker lassen sich in der
Oberflaeche aus dem PDF uebernehmen (beim Haken 'Steuerunterlage' auf 'PDF' klicken und den Text markieren)
und unter Listen > Steuerunterlagen bearbeiten.

Steuerunterlagen werden normal abgelegt und zusaetzlich in den Steuerordner des Profils kopiert:
<steuer_ordner>\\<steuer_unterordner>\\<Dateiname>, Unterordner-Vorlage Standard '{Steuerjahr}'.
Steuerjahr: ausdruecklich genanntes Jahr ('Steuerausweis 2025', 'per 31.12.2025', 'Steuerperiode 2025'),
sonst das Jahr des Leistungsdatums (Ende des Zeitraums), sonst das des Dokumentdatums - bei einem Datum im
Januar/Februar, wenn das Vorjahr im Text steht, das Vorjahr (Jahresbescheinigungen kommen Anfang Jahr).
"""
from __future__ import annotations

import json
import re
from pathlib import Path

DEFAULT_MARKERS = [
    "für das ausfüllen ihrer steuererklärung",
    "für ihre steuererklärung",
    "zuhanden ihrer steuererklärung",
    "beilage zur steuererklärung",
    "steuerausweis",
    "steuerbescheinigung",
    "steuerbestätigung",
    "steuerverzeichnis",
    "zinsausweis",
    "lohnausweis",
    "vermögensausweis",
    "vermögensverzeichnis",
    "spendenbestätigung",
    "spendenbescheinigung",
    "zuwendungsbestätigung",
    "beitragsbescheinigung säule 3a",
    "bescheinigung über vorsorgebeiträge",
    "für steuerzwecke",
    "steuerlich abzugsfähig",
]
DEFAULT_SUBFOLDER = "{Steuerjahr}"


def path() -> Path:
    from app.settings import data_dir
    return data_dir() / "steuer_marker.json"


def norm(text: str) -> str:
    """Vergleichsform: klein, Silbentrennung am Zeilenende entfernt, Leerraum zusammengefasst."""
    t = re.sub(r"(\w)-\s*\n\s*(\w)", r"\1\2", text or "")
    return re.sub(r"\s+", " ", t).strip().casefold()


def load() -> dict:
    """{"marker": [...], "gegen": [...]}; beim ersten Mal mit den Standard-Markern angelegt."""
    p = path()
    try:
        raw = json.loads(p.read_text(encoding="utf-8"))
        if isinstance(raw, dict):
            return {"marker": [norm(m) for m in raw.get("marker", []) if norm(m)],
                    "gegen": [norm(m) for m in raw.get("gegen", []) if norm(m)]}
    except (OSError, ValueError):
        pass
    data = {"marker": list(DEFAULT_MARKERS), "gegen": []}
    save(data)
    return data


def save(data: dict) -> None:
    p = path()
    p.parent.mkdir(parents=True, exist_ok=True)
    out = {"_hinweis": ["Steuerunterlagen: steht ein Marker im Dokument, wird es zusaetzlich in den Steuerordner "
                        "des Profils kopiert. 'gegen': kein Steuerdokument. Gross/klein egal."],
           "marker": sorted({norm(m) for m in data.get("marker", []) if norm(m)}),
           "gegen": sorted({norm(m) for m in data.get("gegen", []) if norm(m)})}
    p.write_text(json.dumps(out, ensure_ascii=False, indent=1), encoding="utf-8")


def add_marker(text: str) -> str:
    """Marker merken (aus dem PDF uebernommen). Liefert den gespeicherten Marker oder ''."""
    m = norm(text)[:120]
    if len(m) < 4:
        return ""
    data = load()
    if m not in data["marker"]:
        data["marker"].append(m)
        save(data)
    return m


HEAD_CHARS = 500


def find_marker(text: str, data: dict | None = None) -> str:
    """Gefundener Marker ('' = keine Steuerunterlage).

    Formulierungen ab drei Woertern ('fuer das Ausfuellen Ihrer Steuererklaerung') zaehlen ueberall.
    Kurze Marker (ein, zwei Woerter: 'Lohnausweis') nur als Ueberschrift - im Kopf des Dokuments oder am
    Zeilenanfang -, nicht im Fliesstext ('... die letzten 2 Lohnausweise des Arbeitgebers').
    """
    data = data or load()
    t = norm(text)
    if any(g in t for g in data.get("gegen", [])):
        return ""
    head = t[:HEAD_CHARS]
    lines = [norm(ln) for ln in re.sub(r"(\w)-\s*\n\s*(\w)", r"\1\2", text or "").splitlines()]
    hits = []
    for m in data.get("marker", []):
        if not m or m not in t:
            continue
        if len(m.split()) >= 3 or m in head or any(ln.startswith(m) for ln in lines):
            hits.append(m)
    return max(hits, key=len) if hits else ""


_YEAR_EXPLICIT = [
    re.compile(r"steuer(?:jahr|periode)\s*:?\s*(20\d\d)", re.I),
    re.compile(r"per\s+31\.\s*12\.\s*(20\d\d)", re.I),
    re.compile(r"(?:ausweis|bescheinigung|bestätigung|bestaetigung|verzeichnis|erklärung|erklaerung)\s+"
               r"(?:für\s+|fuer\s+)?(?:das\s+)?(?:jahr\s+|steuerjahr\s+)?(20\d\d)", re.I),
    re.compile(r"(?:für|fuer)\s+das\s+(?:jahr|steuerjahr)\s+(20\d\d)", re.I),
]


def tax_year(text: str, date: str = "", service_date: str = "") -> str:
    """Steuerjahr (siehe Modul-Beschreibung). date/service_date im Format jjjj.mm.tt (Zeitraum mit '-')."""
    for rx in _YEAR_EXPLICIT:
        m = rx.search(text or "")
        if m:
            return m.group(1)
    if service_date:
        years = re.findall(r"(20\d\d)\.\d\d\.\d\d", service_date)
        if years:
            return years[-1]
    m = re.match(r"(20\d\d)\.(\d\d)\.\d\d", date or "")
    if m:
        year, month = int(m.group(1)), int(m.group(2))
        if month <= 2 and str(year - 1) in (text or ""):
            return str(year - 1)
        return str(year)
    return ""


def subfolder(template: str, values: dict, text: str) -> list[str]:
    """Unterordner aus der Vorlage ({Steuerjahr}, {Jahr}, {Empfaenger}, {Lieferant}); leere Teile entfallen."""
    from app.storage.naming import clean_part
    vals = {"Steuerjahr": tax_year(text, values.get("Datum", ""), values.get("Leistungsdatum", "")),
            "Jahr": (values.get("Datum", "") or "")[:4], "Empfaenger": values.get("Empfaenger", ""),
            "Lieferant": values.get("Lieferant", "")}
    out = []
    for part in re.split(r"[\\/]+", template or ""):
        name = re.sub(r"\{(\w+)\}", lambda m: vals.get(m.group(1), ""), part).strip()
        if name:
            out.append(clean_part(name))
    return out


def target_dir(profile, values: dict, text: str) -> Path | None:
    """Zielordner der Steuerkopie (None ohne Steuerordner im Profil)."""
    base = (getattr(profile, "steuer_ordner", "") or "").strip()
    if not base:
        return None
    tpl = getattr(profile, "steuer_unterordner", None)
    return Path(base).joinpath(*subfolder(DEFAULT_SUBFOLDER if tpl is None else tpl, values, text))
