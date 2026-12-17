"""Leistungsart (Kategorie) eines Dokuments erkennen: Internet & TV, Handy, Strom, ...

Die Kategorien stehen in kategorien.json im Datenverzeichnis
(%APPDATA%\\rechnungs-sortierer). Die Datei wird beim ersten Lauf mit Standardwerten
angelegt und kann frei bearbeitet werden (Kategorien hinzufuegen, umbenennen, loeschen).

Aufbau je Kategorie:
  "lieferanten": Namensteile von Lieferanten, die (fast) nur diese Leistung anbieten (+4)
  "stark":       eindeutige Stichwoerter (+3)
  "schwach":     Hinweise (+1)
  "kontext":     optional; Kategorie zaehlt nur, wenn mind. eines dieser Woerter vorkommt
  "gegen":       optional; Woerter, die gegen diese Kategorie sprechen (-3 je Treffer)
  "vorrang":     optional; Zusatzpunkte, wenn ein starkes Stichwort trifft
  "leistungen":  optional; genauere Leistung -> Stichwoerter, z. B. "Halbtax-Abo": ["halbtax"]
                 (Reihenfolge = Vorrang; mehrere Treffer werden mit ' + ' verbunden, max. 3)
                 Platzhalter {Jahr} im Namen wird mit dem Jahr aus dem Dokument gefuellt,
                 z. B. "Provisorische Steuerrechnung {Jahr}" -> "Provisorische Steuerrechnung 2026"
                 Woerter mit ! davor schliessen die Leistung aus:
                 "Provisorische Steuerrechnung {Jahr}": ["provisorische", "!definitive"]
Stichwoerter muessen am Wortanfang stehen ('strom' trifft 'Stromrechnung', nicht 'Ökostrom').
Mit * davor duerfen sie auch mitten im Wort stehen ('*strom' trifft auch 'Ökostrom').
Kurze Stichwoerter (bis 4 Zeichen, z. B. 'tv', 'kwh') muessen ein ganzes Wort sein.
Gross-/Kleinschreibung spielt keine Rolle.
"""
from __future__ import annotations

import json
import re
from dataclasses import dataclass, field
from pathlib import Path

W_SUPPLIER, W_STRONG, W_WEAK, W_AGAINST = 4, 3, 1, 3
MIN_SCORE = 3

# Standard-Leistungsarten (mit Leistungen) stehen in standard_kategorien.json neben diesem Modul.
DEFAULT_CATEGORIES: dict[str, dict] = json.loads(
    (Path(__file__).parent / "standard_kategorien.json").read_text(encoding="utf-8"))

# Version 8: Leistungsarten zusammengelegt (alter Name -> neuer). Unveraenderte alte Eintraege werden
# entfernt, gelernte Regeln umgestellt; selbst geaenderte bleiben stehen (unter Listen loeschbar).
MERGED_V8 = {"Auto Service": "Auto", "Auto Reparatur": "Auto", "Auto Versicherung & Steuer": "Auto",
             "Treibstoff & Laden": "Auto", "Arzt & Spital": "Gesundheit", "Zahnarzt": "Gesundheit",
             "Apotheke": "Gesundheit", "Bank & Gebühren": "Bank & Karten", "Kreditkarte": "Bank & Karten",
             "ÖV & Reisen": "ÖV"}
RENAMED_SERVICES_V8 = {"Radio- und TV-Gebühr": "Serafe-Abgabe"}

CATEGORIES_VERSION = 8


@dataclass
class CategoryGuess:
    name: str
    confidence: float
    hits: list[str]                                   # gefundene Stichwoerter (zur Kontrolle)
    alternatives: list[str] = field(default_factory=list)


def categories_path() -> Path:
    from app.settings import data_dir
    return data_dir() / "kategorien.json"


_HISTORY_DIR = Path(__file__).parent / "standard_historie"


def upgrade_config(raw: dict, defaults: dict, history_files: list[str]) -> None:
    """Konfigurationsdatei auf neuen Standard bringen, ohne eigene Aenderungen zu ueberschreiben.

    - fehlende Eintraege werden ergaenzt
    - Eintraege, die unveraendert einem frueheren Standard entsprechen, werden durch den neuen ersetzt
    - selbst geaenderte Eintraege bekommen nur fehlende Schluessel dazu
    """
    old_defaults = []
    for fn in history_files:
        f = _HISTORY_DIR / fn
        if f.exists():
            old_defaults.append(json.loads(f.read_text(encoding="utf-8")))
    for name, spec in defaults.items():
        if name not in raw:
            raw[name] = spec
        elif any(raw[name] == old.get(name) for old in old_defaults):
            raw[name] = spec
        elif isinstance(raw[name], dict):
            for key, val in spec.items():
                raw[name].setdefault(key, val)


def load_categories(path: Path | None = None) -> dict[str, dict[str, list[str]]]:
    """kategorien.json laden; fehlt sie, wird sie mit den Standardwerten angelegt."""
    path = path or categories_path()
    hint = __doc__.split("Aufbau je Kategorie:")[1].strip().splitlines()
    if path.exists():
        raw = json.loads(path.read_text(encoding="utf-8"))
        if raw.get("_version", 1) < CATEGORIES_VERSION:
            if raw.get("_version", 1) < 3:                    # v2 -> v3: {Jahr} ergaenzen
                v3 = json.loads((_HISTORY_DIR / "kategorien_v3.json").read_text(encoding="utf-8"))
                for name, spec in v3.items():
                    if isinstance(raw.get(name), dict):
                        _add_year_placeholders(raw[name].get("leistungen"), spec.get("leistungen", {}))
            if raw.get("_version", 1) < 8:
                _merge_v8(raw)
            upgrade_config(raw, DEFAULT_CATEGORIES, ["kategorien_v3.json", "kategorien_v4.json",
                                                     "kategorien_v5.json", "kategorien_v6.json",
                                                     "kategorien_v7.json"])
            raw["_version"], raw["_hinweis"] = CATEGORIES_VERSION, hint
            path.write_text(json.dumps(raw, indent=2, ensure_ascii=False), encoding="utf-8")
        return {k: v for k, v in raw.items() if not k.startswith("_") and isinstance(v, dict)}
    data = {"_version": CATEGORIES_VERSION, "_hinweis": hint}
    data.update(DEFAULT_CATEGORIES)
    path.write_text(json.dumps(data, indent=2, ensure_ascii=False), encoding="utf-8")
    return dict(DEFAULT_CATEGORIES)


def _merge_v8(raw: dict) -> None:
    """Version 8: zusammengelegte Leistungsarten. Unveraenderte alte Standard-Eintraege entfernen, gelernte
    Regeln (gelernt.json) auf die neuen Namen umstellen."""
    old_defaults = []
    for fn in ("kategorien_v3.json", "kategorien_v4.json", "kategorien_v5.json", "kategorien_v6.json",
               "kategorien_v7.json"):
        f = _HISTORY_DIR / fn
        if f.exists():
            old_defaults.append(json.loads(f.read_text(encoding="utf-8")))
    for old in MERGED_V8:
        if old in raw and any(raw[old] == d.get(old) for d in old_defaults):
            del raw[old]
    try:
        from app.recognition.learned import load_learned, save_learned
        data = load_learned()
        changed = False
        for sup, rules in data.items():
            if sup.startswith("_") or not isinstance(rules, dict):
                continue
            for key, mapping in (("Leistungsart", MERGED_V8), ("Leistung", RENAMED_SERVICES_V8)):
                for r in rules.get(key, []):
                    for f in ("wenn", "dann"):
                        if r.get(f) in mapping:
                            r[f] = mapping[r[f]]
                            changed = True
        if changed:
            save_learned(data)
    except Exception:                                  # Umstellung der Regeln ist nur ein Zusatz
        pass


def _add_year_placeholders(user: dict | None, default: dict) -> None:
    """Version 3: Standard-Leistungen haben {Jahr} bekommen. Unveraenderte alte Eintraege umbenennen."""
    if not isinstance(user, dict):
        return
    for new_name, kws in default.items():
        old_name = new_name.replace(" {Jahr}", "")
        if old_name != new_name and old_name in user and new_name not in user and user[old_name] == kws:
            items = [(new_name if k == old_name else k, v) for k, v in user.items()]
            user.clear()
            user.update(items)


_pattern_cache: dict[str, re.Pattern] = {}


def _pattern(keyword: str) -> re.Pattern:
    p = _pattern_cache.get(keyword)
    if p is None:
        kw = keyword.lower()
        inside = kw.startswith("*")
        kw = kw.lstrip("*")
        core = r"\s+".join(re.escape(part) for part in kw.split())
        left = "" if inside else r"(?<![^\W_])"
        right = r"(?![^\W_])" if len(kw) <= 4 else ""
        p = re.compile(left + core + right, re.I)
        _pattern_cache[keyword] = p
    return p


def _found(keywords: list[str], text: str) -> list[str]:
    """Treffer der positiven Stichwoerter ('!wort' wird ignoriert)."""
    return [k for k in keywords if k.strip() and not k.strip().startswith("!") and _pattern(k.strip()).search(text)]


def _against(keywords: list[str], text: str) -> list[str]:
    """Treffer der Gegenwoerter: Eintraege mit '!' davor."""
    return [k for k in keywords if k.strip().startswith("!") and len(k.strip()) > 1
            and _pattern(k.strip()[1:]).search(text)]


def find_category(text: str, supplier: str = "",
                  categories: dict[str, dict[str, list[str]]] | None = None,
                  first_page: str | None = None) -> CategoryGuess | None:
    """Beste Kategorie fuer den Dokumenttext; supplier = erkannter Lieferant (optional).

    first_page: Stichwoerter, die nur auf Folgeseiten stehen (AGB, Beilagen), zaehlen 0.4-fach.
    """
    cats = categories if categories is not None else load_categories()
    scored = [x for x in score_categories(text, supplier, cats, first_page) if x[0] >= MIN_SCORE]
    if not scored:
        return None
    best, second = scored[0][0], (scored[1][0] if len(scored) > 1 else 0)
    conf = round(min(0.95, best / (best + second + 3)), 2)
    alts = [n for s, n, _ in scored[1:3] if s >= best * 0.5]
    return CategoryGuess(scored[0][1], conf, scored[0][2], alts)


def score_categories(text: str, supplier: str, cats: dict,
                     first_page: str | None = None) -> list[tuple[float, str, list[str]]]:
    """Punkte aller Leistungsarten (absteigend) mit Treffern - auch fuer 'Erkennung erklaeren'."""
    first = first_page if first_page is not None else text

    def w(k: str) -> float:
        return 1.0 if _found([k], first) else 0.4
    scored: list[tuple[int, str, list[str]]] = []
    for name, spec in cats.items():
        if spec.get("kontext") and not _found(spec["kontext"], text):
            continue
        hits: list[str] = []
        score = 0
        sup = _found(spec.get("lieferanten", []), supplier) if supplier else []
        sup = sup or _found(spec.get("lieferanten", []), text[:600])   # Briefkopf
        if sup:
            score += W_SUPPLIER
            hits.append(f"Lieferant:{sup[0]}")
        strong = _found(spec.get("stark", []), text)
        for k in strong:
            score += W_STRONG * w(k)
            hits.append(k)
        for k in _found(spec.get("schwach", []), text):
            score += W_WEAK * w(k)
            hits.append(k)
        if strong:
            score += float(spec.get("vorrang", 0)) * max(w(k) for k in strong)
        for k in _found(spec.get("gegen", []), text):
            score -= W_AGAINST * w(k)
            hits.append(f"gegen:{k}")
        if hits:
            scored.append((round(score, 1), name, hits))
    scored.sort(key=lambda x: -x[0])
    return scored
