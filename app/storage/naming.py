"""Zielordner und Dateinamen aus Vorlagen bilden (Trockenlauf: es wird nichts verschoben).

Vorlagen (settings.json, je Dokumenttyp in dokumenttypen.json ueberschreibbar):
  ablage_vorlage  z. B. "{Lieferant}\\{Typ}"
  name_lang       z. B. "{Lieferant}_{Typ}_{Nummer}_{Datum}_{Leistung}_{Leistungsdatum}"
  name_kurz       z. B. "{Nummer}_{Datum}_{Leistung}_{Leistungsdatum}"
Leere Platzhalter fallen samt Trennzeichen weg. Datum im Format jjjj.mm.tt.

Profile koennen eigene Namensvorlagen haben (Profil.name_vorlage, abweichend je Dokumenttyp in
Profil.name_typen). Sie gehen den allgemeinen Vorlagen vor und gelten fuer den gewaehlten Dateinamen.
"""
from __future__ import annotations

import re
from dataclasses import dataclass
from pathlib import Path, PureWindowsPath

_INVALID = re.compile(r'[<>:"/\\|?*\x00-\x1f]')
_RESERVED = {"CON", "PRN", "AUX", "NUL", *(f"COM{i}" for i in range(1, 10)), *(f"LPT{i}" for i in range(1, 10))}
_PLACEHOLDER = re.compile(r"\{([^{}]+)\}")
_SEP_RUN = re.compile(r"([_\-])(?:\s*[_\-])+")
_EMPTY_BRACKETS = re.compile(r"\(\s*\)|\[\s*\]")
_LEGAL_END = re.compile(
    r"[\s,]+(?:AG|GmbH|SA|S[àa]rl|S\.A\.|Ltd\.?|Limited|Inc\.?|LLC|KG|OHG|UG|e\.V\.|eG|SE|BV|NV|"
    r"S\.r\.l\.|SRL|SpA|Genossenschaft)\.?$")


def clean_part(value: str) -> str:
    """Ein Wert fuer Datei-/Ordnernamen: ungueltige Zeichen ersetzen, Leerraum glaetten."""
    v = _INVALID.sub("-", str(value or ""))
    v = re.sub(r"\s+", " ", v).strip(" .")
    return v


def supplier_folder_name(name: str, remove_legal_form: bool = True) -> str:
    n = name.strip()
    if remove_legal_form:
        n = _LEGAL_END.sub("", n).strip() or n
    return clean_part(n)


def _pick(spec: str, values: dict[str, str]) -> str:
    """'{Zusatz|Leistung}': der erste nicht leere Wert (nie beide)."""
    for name in spec.split("|"):
        v = clean_part(values.get(name.strip(), ""))
        if v:
            return v
    return ""


def render(template: str, values: dict[str, str]) -> str:
    """Platzhalter fuellen; leere fallen samt doppeltem Trennzeichen weg.

    {A|B}: A, wenn A leer ist B (z. B. {Zusatz|Leistung}: der Zusatz ersetzt die Leistung).
    """
    out = _PLACEHOLDER.sub(lambda m: _pick(m.group(1), values), template)
    out = _EMPTY_BRACKETS.sub("", out)
    out = _SEP_RUN.sub(r"\1", out)
    out = re.sub(r"\s+([_\-])\s+", r" \1 ", out)
    out = re.sub(r"\s{2,}", " ", out).strip(" _-.,")
    if out.upper().split(".")[0] in _RESERVED:
        out += "_"
    return out


def render_folder(template: str, values: dict[str, str]) -> tuple[list[str], int | None]:
    """Ordnerteile und Index des Teils, der aus {Typ} entsteht (fuer optionale Typ-Unterordner)."""
    out, type_idx = [], None
    for t in re.split(r"[\\/]+", template):
        r = render(t, values)
        if r:
            if "{Typ}" in t:
                type_idx = len(out)
            out.append(r)
    return out, type_idx


def shorten(name: str, max_len: int) -> str:
    if len(name) <= max_len:
        return name
    return name[:max_len].rstrip(" _-.")


@dataclass
class Target:
    folder: list[str]          # Ordnerteile unterhalb der Ablage-Wurzel
    name_lang: str             # ohne .pdf
    name_kurz: str
    chosen: str                # "kurz" oder "lang"
    new_folders: list[str] | None = None   # Ordnerteile, die es in der Ablage noch nicht gibt
    type_part: int | None = None           # Index des Typ-Unterordners in folder
    supplier: str = ""                     # fuer lieferanten.json
    ext: str = ".pdf"                      # Endung: andere Dateitypen werden als Original abgelegt
    values: dict | None = None             # Werte (fuer Unterordner je Lieferant)
    supplier_part: int | None = None       # Index des Lieferanten-Ordners in folder

    @property
    def filename(self) -> str:
        return (self.name_kurz if self.chosen == "kurz" else self.name_lang) + self.ext

    def relative(self) -> str:
        return str(PureWindowsPath(*self.folder, self.filename))


def build_values(*, supplier: str = "", doctype: str = "", number: str = "", date_iso: str = "",
                 date_display: str = "", service: str = "", category: str = "", service_date: str = "",
                 amount: str = "", currency: str = "", recipient: str = "", extra: str = "") -> dict[str, str]:
    return {
        "Zusatz": extra,
        "Empfaenger": recipient if recipient != "?" else "",
        "Lieferant": supplier, "Typ": doctype, "Nummer": number, "Datum": date_display,
        "Inhalt": service or category, "Leistung": service, "Leistungsart": category,
        "Leistungsdatum": service_date, "Jahr": date_iso[:4], "Monat": date_iso[5:7],
        "Betrag": amount, "Waehrung": currency,
    }


PLACEHOLDERS = ["Lieferant", "Typ", "Nummer", "Datum", "Leistung", "Zusatz", "Leistungsart", "Inhalt",
                "Leistungsdatum",
                "Jahr", "Monat", "Betrag", "Waehrung", "Empfaenger"]


def profile_template(profile_names, doctype: str = "") -> str:
    """Namensvorlage des Profils fuer diesen Dokumenttyp ('' = keine eigene).

    profile_names: (Standardvorlage, {Dokumenttyp: Vorlage}) - siehe Profil.name_vorlage/name_typen.
    """
    if not profile_names:
        return ""
    default, per_type = profile_names
    per_type = per_type or {}
    if doctype:
        hit = per_type.get(doctype)
        if hit is None:                     # Gross-/Kleinschreibung egal
            hit = next((v for k, v in per_type.items() if k.casefold() == doctype.casefold()), None)
        if hit and hit.strip():
            return hit.strip()
    return (default or "").strip()


def make_target(values: dict[str, str], settings, type_spec: dict | None = None, doctype: str = "") -> Target:
    """doctype: Name des Dokumenttyps (fuer abweichende Namensvorlagen des Profils)."""
    spec = type_spec or {}
    folder, type_idx = render_folder(spec.get("ablage_vorlage") or settings.ablage_vorlage, values)
    lang = shorten(render(spec.get("name_lang") or settings.name_lang, values), settings.max_dateiname)
    kurz = shorten(render(spec.get("name_kurz") or settings.name_kurz, values), settings.max_dateiname)
    own = profile_template(getattr(settings, "profil_namen", None), doctype or values.get("Typ", ""))
    if own:
        name = shorten(render(own, values), settings.max_dateiname)
        if name:
            if settings.dateiname == "lang":
                lang = name
            else:
                kurz = name
    fallback = values.get("Datum") or "Dokument"
    sup_idx = None
    tpl_parts = [t for t in re.split(r"[\\/]+", spec.get("ablage_vorlage") or settings.ablage_vorlage)
                 if render(t, values)]
    for i, t in enumerate(tpl_parts):
        if "{Lieferant}" in t:
            sup_idx = i
            break
    return Target(folder, lang or fallback, kurz or lang or fallback,
                  "lang" if settings.dateiname == "lang" else "kurz", type_part=type_idx,
                  supplier=values.get("Lieferant", ""), values=dict(values), supplier_part=sup_idx)


def _folder_key(name: str) -> str:
    s = name.lower()
    for a, b in (("ä", "a"), ("ö", "o"), ("ü", "u"), ("ae", "a"), ("oe", "o"), ("ue", "u"), ("ß", "ss")):
        s = s.replace(a, b)
    return re.sub(r"[^a-z0-9]", "", s)


def match_folder(name: str, existing: list[str]) -> str | None:
    """Bestehenden Ordner fuer einen Namen finden: gleich, Ein-/Mehrzahl, kleine Abweichungen.

    'Rechnung' -> 'Rechnungen', 'Vertrag' -> 'Verträge', 'Police' -> 'Policen'.
    """
    from rapidfuzz import fuzz
    key = _folder_key(name)
    if not key:
        return None
    best: tuple[float, str] | None = None
    for e in existing:
        ek = _folder_key(e)
        if not ek:
            continue
        if ek == key:
            return e
        short, long_ = sorted((key, ek), key=len)
        if len(short) >= 4 and long_.startswith(short) and len(long_) - len(short) <= 3:
            score = 95.0                       # Mehrzahl: Rechnung -> Rechnungen
        else:
            score = fuzz.ratio(key, ek)
        if score >= 85 and (best is None or score > best[0]):
            best = (score, e)
    return best[1] if best else None


# Andere uebliche Ordnernamen fuer einen Dokumenttyp (bestehende Ablage wird bevorzugt)
TYPE_SYNONYMS = {
    "kontoauszug": ["Auszüge", "Auszug", "Kontoauszüge", "Bankauszüge"],
    "steuerdokument": ["Steuern", "Steuer", "Steuererklärung"],
    "infoschreiben": ["Korrespondenz", "Korespondenz", "Briefe", "Schreiben"],
    "gutschrift": ["Gutschriften"],
    "anleitung": ["Anleitungen", "Bedienungsanleitungen", "Handbücher"],
    "police": ["Policen", "Versicherungspolicen"],
}


def match_type_folder(name: str, existing: list[str]) -> str | None:
    """Wie match_folder, kennt aber zusaetzlich Synonyme des Dokumenttyps."""
    hit = match_folder(name, existing)
    if hit:
        return hit
    key = _folder_key(name)
    for typ, syns in TYPE_SYNONYMS.items():
        if _folder_key(typ) != key:
            continue
        for syn in syns:
            hit = match_folder(syn, existing)
            if hit:
                return hit
    return None


class FsCache:
    """Zwischenspeicher fuer Ordnerlisten und Existenz-Pruefungen der Ablage.

    Auf Netzlaufwerken ist jeder Zugriff langsam; beim Neuberechnen aller Ziele (nach jeder Aenderung)
    wuerde sonst jedes Mal die Ablage neu gelesen. Eintraege gelten 'ttl' Sekunden; nach dem Ablegen
    wird der Speicher geleert.
    """

    def __init__(self, ttl: float = 120.0):
        self.ttl = ttl
        self._d: dict[tuple[str, str], tuple[float, object]] = {}

    def get(self, kind: str, path: Path, fn):
        import time
        key = (kind, str(path))
        hit = self._d.get(key)
        now = time.monotonic()
        if hit and now - hit[0] < self.ttl:
            return hit[1]
        val = fn()
        self._d[key] = (now, val)
        return val

    def clear(self) -> None:
        self._d.clear()


FS = FsCache()


def _listdir(path: Path) -> list[str]:
    """Unterordner (os.scandir: ein Zugriff auf das Netzlaufwerk statt einer Rueckfrage je Eintrag)."""
    import os
    try:
        with os.scandir(path) as it:
            return [e.name for e in it if not e.name.startswith(".") and e.is_dir()]
    except OSError:
        return []


def _listnames(path: Path) -> set[str] | None:
    """Alle Namen eines Ordners (ein Zugriff fuer alle Zieldateien darin statt einer Rueckfrage je Datei)."""
    import os
    try:
        with os.scandir(path) as it:
            return {os.path.normcase(e.name) for e in it}
    except OSError:
        return None


class NamePlanner:
    """Verhindert gleiche Zielnamen und nutzt bestehende Ordner der Ablage."""

    def __init__(self, root: str | Path | None = None, type_mode: str = "auto",
                 type_folders: list[str] | None = None, suppliers: dict | None = None):
        """type_mode: 'auto' | 'immer' | 'nie'; type_folders: Ordnernamen aller Dokumenttypen;
        suppliers: Inhalt von lieferanten.json ({"Swisscom": {"typ_unterordner": true}})."""
        self.root = Path(root) if root else None
        self.used: set[str] = set()
        self._dirs: dict[Path, list[str]] = {}
        self.type_mode = type_mode
        self.type_folders = type_folders or []
        self.suppliers = {_folder_key(k): v for k, v in (suppliers or {}).items() if isinstance(v, dict)}

    def _subdirs(self, path: Path) -> list[str]:
        return FS.get("dirs", path, lambda: _listdir(path))

    @staticmethod
    def _is_dir(path: Path) -> bool:
        return FS.get("isdir", path, path.is_dir)

    def _keep_type_folder(self, target: Target) -> bool:
        """Typ-Unterordner nur, wenn fuer diesen Lieferanten so bestimmt."""
        own = self.suppliers.get(_folder_key(target.supplier), {}).get("typ_unterordner")
        if isinstance(own, bool):
            return own
        if self.type_mode == "immer":
            return True
        if self.type_mode == "nie" or not self.root:
            return False
        # auto: hat der Lieferanten-Ordner schon Unterordner, die nach einem Dokumenttyp heissen?
        cur = self.root
        for part in target.folder[:target.type_part]:
            hit = match_folder(part, self._subdirs(cur)) if self._is_dir(cur) else None
            if not hit:
                return False
            cur = cur / hit
        subs = self._subdirs(cur)
        return any(match_type_folder(tf, subs) for tf in self.type_folders)

    def own_subfolders(self, target: Target) -> bool:
        """Unterordner je Lieferant (lieferanten.json 'unterordner', z. B. '{Leistung}' oder
        '{Typ}\\{Leistungsart}'): ersetzt die Ordner unter dem Lieferanten-Ordner. Leere Teile entfallen.
        Liefert True, wenn eine Vorlage galt."""
        tpl = (self.suppliers.get(_folder_key(target.supplier), {}) or {}).get("unterordner")
        if not tpl or target.values is None or target.supplier_part is None:
            return False
        sub, tidx = render_folder(str(tpl), target.values)
        sub = [clean_part(x) for x in sub]                # z. B. '/' aus einer Leistung
        keep = target.folder[:target.supplier_part + 1]
        target.folder = keep + sub
        target.type_part = (len(keep) + tidx) if tidx is not None else None
        return True

    def resolve_folders(self, target: Target) -> Target:
        """Ordnerteile auf bestehende Ordner abbilden; fehlende als neu markieren."""
        own = self.own_subfolders(target)
        type_idx = None
        if target.type_part is not None and target.type_part < len(target.folder):
            if not own and not self._keep_type_folder(target):   # eigene Vorlage: {Typ} ausdruecklich gewollt
                del target.folder[target.type_part]
            else:
                type_idx = target.type_part
            target.type_part = None
        if not self.root:
            target.new_folders = None          # ohne Ablage: unbekannt, ob der Ordner existiert
            return target
        cur, parts, new = self.root, [], []
        exists = self._is_dir(self.root)
        for i, part in enumerate(target.folder):
            matcher = match_type_folder if i == type_idx else match_folder
            hit = matcher(part, self._subdirs(cur)) if exists else None
            if hit:
                parts.append(hit)
                cur = cur / hit
            else:
                parts.append(part)
                new.append(part)
                exists = False
                cur = cur / part
        target.folder, target.new_folders = parts, new
        return target

    def _exists(self, rel: str, target: Target | None = None) -> bool:
        if rel.lower() in self.used:
            return True
        if not self.root:
            return False
        if target is not None and target.new_folders:
            return False                       # Ordner gibt es noch nicht: die Datei auch nicht (kein Zugriff)
        p = self.root / Path(*PureWindowsPath(rel).parts)
        names = FS.get("files", p.parent, lambda: _listnames(p.parent))
        if names is None:                      # Ordner nicht lesbar: einzeln nachsehen
            return FS.get("exists", p, p.exists)
        import os
        return os.path.normcase(p.name) in names

    def reserve(self, target: Target) -> Target:
        self.resolve_folders(target)
        base_l, base_k = target.name_lang, target.name_kurz
        n = 1
        while self._exists(target.relative(), target):
            n += 1
            target.name_lang, target.name_kurz = f"{base_l}_{n}", f"{base_k}_{n}"
        self.used.add(target.relative().lower())
        return target
