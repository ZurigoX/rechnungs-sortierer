"""Prototyp ohne Oberflaeche.

    python -m app.cli PFAD [--rekursiv] [--kurz] [--csv uebersicht.csv] [--ki | --ki-immer]
                           [--ablage ABLAGE] [--ablegen] [--no-ocr] [--text] [--debug]
    python -m app.cli --rueckgaengig PROTOKOLL|letzte
    python -m app.cli --einstellen ablage="C:\\Temp\\Test KI" archiv="C:\\Temp\\Archiv" eingang="C:\\Scans"
    python -m app.cli --profil Familie --empfaenger "Vorname Name" ablage="C:\\Ablage" [unbekannt=...]
    python -m app.cli --profile

Ohne PFAD wird der Eingangsordner aus den Einstellungen verarbeitet.
Mit --ablegen werden die Originale danach ins Archiv verschoben (ausser mit --kein-archiv).

PFAD ist eine PDF-Datei oder ein Ordner (dann werden alle PDFs darin verarbeitet).
"""
from __future__ import annotations

import argparse
import csv
import sys
import os
from pathlib import Path

from app.pdf.reader import PdfProblem, read_pdf
from app.pdf.splitter import boundary_scores, page_of, propose_segments, split_threshold
from app.llm.ollama import OllamaUnavailable, suggest_service
from app.recognition.category import CategoryGuess, categories_path, find_category, load_categories
from app.recognition.doctype import DocTypeGuess, doctypes_path, find_doctype, load_doctypes
from app.recognition.service import ServiceGuess, find_positions, find_service
from app.recognition.fields import extract_all, find_ibans, find_invoice_number
from app.recognition.pagetypes import is_payment_slip, is_payment_slip_only, strip_payment_slip
from app.recognition.sender import fingerprint
from app.recognition.supplier import SupplierGuess, _same, find_payee, find_person, find_supplier, match_known
from app.profiles import (Profile, Recipient, apply_profile_names, find_recipient, load_profiles, resolve_profile,
                          save_profile)
from app.settings import Settings
from app.storage.folders import list_supplier_folders, load_supplier_settings, supplier_aliases
from app.storage.naming import NamePlanner, build_values, make_target, supplier_folder_name
from app.storage.writer import Writer, protocols_dir, undo

FIELD_KEYS = ("Datum", "Leistungsdatum", "Dokumentnummer", "Betrag", "Waehrung")
CSV_COLUMNS = ["Datei", "Link", "Dokument", "Seiten", "Trennsicherheit", "Empfaenger", "Ablage",
               "Zielpfad", "Zielordner",
               "Dateiname kurz", "Dateiname lang", "Dokumenttyp", "Dokumenttyp Sicherheit",
               "Dokumenttyp Alternativen", "Lieferant", "Lieferant Sicherheit",
               "Lieferant Quelle", "Ordner", "Alternativen", "Zahlungsempfaenger", "Leistungsart",
               "Leistungsart Sicherheit", "Leistungsart Alternativen", "Leistung", "Leistung Sicherheit",
               "Leistung Quelle", "Leistung Alternativen", "Datum", "Leistungsdatum",
               "Dokumentnummer", "Nummer Quelle", "Betrag", "Waehrung", "IBAN", "Ordner vorhanden",
               "Ablage-Status", "Abgelegt als", "Original archiviert", "Pfad", "Fehler"]


# Spalten, die Excel sonst umdeutet ('1-1' -> Datum, '03-2026' -> Datum, lange Nummern -> 1.2E+15)
_EXCEL_TEXT_COLUMNS = ("Seiten", "Dokumentnummer", "Datum", "Leistungsdatum")


def _excel_text(value) -> str:
    """Als Excel-Formel ="..." schreiben: Excel zeigt den Wert unveraendert als Text."""
    v = str(value or "")
    return f'="{v.replace(chr(34), chr(34) * 2)}"' if v else ""


def _file_cells(pdf: Path) -> dict:
    """Pfad und Excel-Link. HYPERLINK mit nur einem Argument: unabhaengig vom Listentrennzeichen."""
    path = os.path.abspath(str(pdf))
    return {"Datei": pdf.name, "Pfad": path, "Link": f'=HYPERLINK("{path}")'}


ROTATIONS: dict[Path, dict[int, int]] = {}         # beim Lesen erkannte Drehung je Datei (Seite -> Grad)


def _rotated_source(source: Path) -> Path:
    rots = ROTATIONS.get(Path(source))
    if not rots:
        return Path(source)
    from app.pdf.rotate import rotated_copy
    return rotated_copy(source, rots)


def settings_load():
    return Settings.load()


def collect_pdfs(path: Path, recursive: bool = False) -> list[Path]:
    """Alle verarbeitbaren Dateien eines Ordners (PDF, Mail, Office, Text, Bild; sortiert).

    Ordner mit '_' oder '.' am Anfang werden uebersprungen."""
    from app import fscache
    from app.formats import is_supported
    path = Path(path)
    out: list[Path] = []
    todo = [path]
    first = True
    while todo:
        folder = todo.pop()
        # os.scandir: Name, 'Datei?', Groesse und Aenderungszeit kommen unter Windows mit der Liste - EIN Zugriff
        # auf das Netzlaufwerk statt einer Rueckfrage je Datei (vorher bei grossen Eingaengen ueber 80 s)
        try:
            it = os.scandir(folder)
        except NotADirectoryError:
            if first:                                   # selbst eine Datei - oder ein Pfad 'unter' einer Datei
                try:
                    return [path] if path.is_file() else []
                except (OSError, ValueError):
                    return []
            continue
        except (OSError, ValueError):                   # Laufwerk weg, keine Rechte, ungueltiger Name
            if first:
                try:
                    return [path] if path.is_file() else []
                except (OSError, ValueError):
                    return []
            continue
        first = False
        with it:
            for e in it:
                try:
                    if e.is_dir():
                        if recursive and not e.name.startswith(("_", ".")):
                            todo.append(Path(e.path))
                        continue
                    if not e.is_file() or not is_supported(e.name):
                        continue
                    p = Path(e.path)
                    try:
                        fscache.put(p, e.stat())          # Windows: ohne weiteren Serverzugriff
                    except OSError:
                        pass
                    out.append(p)
                except OSError:
                    continue
    return sorted(out, key=lambda p: str(p).lower())


def skip_filed(files: list[Path], base: Path, roots: list[Path]) -> tuple[list[Path], list[Path], list[Path]]:
    """Dateien in Ablage-/Unbekannt-Ordnern ueberspringen - aber nur Ordner, die INNERHALB des Eingangs
    liegen (rekursives Erkennen soll Abgelegtes nicht nochmals holen).

    Liegt der Eingang selbst in einer Ablage oder einem Unbekannt-Ordner (z. B. Eingang
    N:\\Kontakte\\Verteilen\\Gescannt, Ablage N:\\Kontakte), wird nichts uebersprungen - sonst waere der
    Eingang immer leer. Liefert (behalten, uebersprungen, beteiligte Ordner).
    """
    try:
        b = Path(os.path.abspath(base if base.is_dir() else base.parent))
    except OSError:
        return list(files), [], []
    below = []
    for rt in roots:
        try:
            r = Path(os.path.abspath(rt))
        except OSError:
            continue
        if b in r.parents and r not in below:              # Ordner liegt im Eingang
            below.append(r)
    if not below:
        return list(files), [], []
    keep, skipped, hit = [], [], []
    for f in files:
        try:
            parents = Path(os.path.abspath(f)).parents
        except OSError:
            keep.append(f)
            continue
        r = next((r for r in below if r in parents), None)
        if r is None:
            keep.append(f)
        else:
            skipped.append(f)
            if r not in hit:
                hit.append(r)
    return keep, skipped, hit


def describe_empty(path: Path, skipped: list[Path], skipped_roots: list[Path]) -> str:
    """Warum im Eingang nichts zu erkennen ist (fuer die Meldung)."""
    from app.formats import is_supported
    if not Path(path).is_dir():
        return f"Eingang nicht gefunden: {path}"
    msg = f"Keine verarbeitbaren Dateien in {path}"
    if skipped:
        return (msg + f" - {len(skipped)} Datei(en) uebersprungen, weil sie in einem Ablage-/Unbekannt-Ordner "
                f"liegen: {', '.join(str(r) for r in skipped_roots)}")
    try:
        entries = list(Path(path).iterdir())
    except OSError as e:
        return msg + f" (Ordner nicht lesbar: {e})"
    files = [f for f in entries if f.is_file()]
    dirs = [f for f in entries if f.is_dir()]
    if not files and dirs:
        return msg + f" - nur Unterordner ({len(dirs)}); einen Unterordner als Eingang waehlen (Kommandozeile: --rekursiv)"
    other: dict[str, int] = {}
    for f in files:
        if not is_supported(f):
            other[f.suffix.lower() or "(ohne Endung)"] = other.get(f.suffix.lower() or "(ohne Endung)", 0) + 1
    if other:
        return msg + " - nicht unterstuetzt: " + ", ".join(f"{n}x {e}" for e, n in sorted(other.items()))
    return msg + " (Ordner ist leer)"


class KiState:
    """KI-Einstellung fuer einen Lauf: 'aus', 'auto' (nur wenn Regeln unsicher) oder 'immer'.

    defer=True (Oberflaeche, KI im Hintergrund): beim Erkennen nicht fragen, nur vormerken (r['ki_offen']);
    die Oberflaeche fragt danach Dokument fuer Dokument (Session.ki_row). timeouts: Zeitlimits hintereinander -
    ab tuning.TIMEOUTS_OFF wird die KI fuer den Lauf abgeschaltet (Rechner zu langsam fuer das Modell)."""

    def __init__(self, mode: str = "aus"):
        self.mode, self.error, self.calls = mode, "", 0
        self.timeouts, self.defer = 0, False

    @property
    def active(self) -> bool:
        return self.mode != "aus" and not self.error


def _apply_ki(r: dict, main_text: str, categories: dict, settings: Settings, ki: KiState,
              doctypes: dict, known: list[str], page_image=None, page_layout=None) -> None:
    """page_layout(): Woerter der ersten Seite mit Lage (fuer den Seitenaufbau in der Anfrage)."""
    svc, cat, dt, sup = r["service"], r["category"], r["doctype"], r["supplier"]
    wants = dt.spec.get("leistung", True) is not False      # bei 'Sonstiges' darf die KI eine Leistung nennen
    poor_text = len(main_text.strip()) < 80                  # Scan ohne Texterkennung, Foto, nur Logo
    unsure = ((wants and (svc is None or svc.confidence < 0.6 or cat is None))
              or dt.confidence < 0.5 or sup is None or sup.confidence < 0.6 or poor_text)
    if not ki.active or (ki.mode == "auto" and not unsure):
        return
    if ki.defer:                                         # Oberflaeche: KI fragt spaeter im Hintergrund
        r["ki_offen"] = True
        return
    from app.llm import tuning
    images = []
    if tuning.cpu_only(settings):                        # ohne Grafikkarte: Bild nur, wenn der Text nicht reicht
        want_image = poor_text
    else:
        want_image = ki.mode == "immer" or poor_text or sup is None or sup.confidence < 0.6 or dt.confidence < 0.5
    if page_image and getattr(settings, "ollama_vision_model", "") and want_image:
        try:
            images = [page_image()]                      # Bildmodell sieht die erste Seite
        except Exception:
            images = []
    examples = []
    if getattr(settings, "ki_beispiele", True):
        try:
            from app.llm.examples import similar
            examples = similar(main_text, sup.name if sup else "")
        except Exception:
            examples = []
    layout_text = ""
    if page_layout:
        try:
            from app.recognition.pagelayout import describe
            layout_text = describe(page_layout())
        except Exception:
            layout_text = ""
    try:
        ki.calls += 1
        g = suggest_service(main_text, list(categories), r["positions"], settings, list(doctypes),
                            images=images, known=known, examples=examples, layout=layout_text)
    except OllamaUnavailable as e:
        ki.error = str(e)
        print(f"\nHINWEIS KI: {e} - KI fuer den restlichen Lauf abgeschaltet.")
        return
    from app.llm import ollama as _ollama
    if g is None and _ollama.last_timeout:
        ki.timeouts += 1
        if ki.timeouts >= tuning.TIMEOUTS_OFF:
            ki.error = (f"{ki.timeouts}x keine Antwort im Zeitlimit ({tuning.timeout(settings)} s) - das Modell ist "
                        f"fuer diesen Rechner zu langsam (KI > Zeitlimit erhoehen oder ein kleineres Modell)")
            print(f"\nHINWEIS KI: {ki.error} - KI fuer den restlichen Lauf abgeschaltet.")
        return
    ki.timeouts = 0
    if g is None:
        return
    if g.via_image and g.supplier:                      # fuer das Lernen aus Uebereinstimmung (s. unten)
        r["ki_bild_lieferant"] = g.supplier if g.supplier in known else (match_known(g.supplier, known) or "")
    # Dokumenttyp: KI nur, wenn die Regeln unsicher sind
    if g.doctype and g.doctype != dt.name:
        if dt.confidence < 0.5:
            r["doctype"] = DocTypeGuess(g.doctype, 0.5, ["KI"], [dt.name], doctypes.get(g.doctype, {}))
            wants = r["doctype"].spec.get("leistung", True) is not False
        else:
            dt.alternatives.insert(0, f"{g.doctype} (KI)")
    # Ersteller: KI nur, wenn nichts oder wenig Sicheres gefunden wurde, sonst als Alternative
    if g.supplier:
        if sup is None or sup.confidence < 0.6:
            folder = match_known(g.supplier, known)
            new = SupplierGuess(folder or g.supplier, 0.55, "KI (Ollama)", folder=folder, detected=g.supplier)
            if sup:
                new.alternatives = [sup.name] + sup.alternatives
            r["supplier"] = new
        elif not _same(g.supplier, sup.detected) and g.supplier not in sup.alternatives:
            sup.alternatives.insert(0, f"{g.supplier} (KI)")
    # Nummer, Datum, Betrag: nur wo die Regeln nichts gefunden haben (z. B. Scan ohne Text)
    from app.recognition.learned import found_for
    for key, fkey, val in (("Nummer", "Dokumentnummer", g.number), ("Datum", "Datum", g.date),
                           ("Betrag", "Betrag", g.amount)):
        if val and fkey not in r["fields"]:
            r["fields"][fkey] = found_for(key, val, 0.5, "KI (Bild)" if g.via_image else "KI")
    if not wants:
        r["category"], r["service"] = None, None
        return
    if r["category"] is None and g.category:
        r["category"] = CategoryGuess(g.category, 0.5, ["KI"])
    if not g.name:
        return
    if svc is None or g.confidence > svc.confidence:
        if svc:
            g.alternatives = [svc.name] + [a for a in svc.alternatives if a != g.name][:2]
        r["service"] = g
    elif g.name not in [svc.name] + svc.alternatives:
        svc.alternatives.insert(0, f"{g.name} (KI)")


class Route:
    """Wohin ein Dokument gehoert: Empfaenger, Ablage, bekannte Lieferanten-Ordner, Namensplaner."""

    def __init__(self, recipient: str, root: Path | None, known: list[str], planner: NamePlanner | None,
                 unknown_root: Path | None, unknown_planner: NamePlanner | None, note: str = ""):
        self.recipient, self.root, self.known, self.planner = recipient, root, known, planner
        self.unknown_root, self.unknown_planner, self.note = unknown_root, unknown_planner, note


class Router:
    """Waehlt je Dokument den Empfaenger des Profils und damit die Ablage.

    - Empfaenger erkannt: seine Ablage; Lieferant unbekannt -> sein/des Profils Unbekannt-Ordner
      (sonst wie bisher <Ablage>\\Unbekannt).
    - Empfaenger nicht erkannt (mehrere im Profil): Unbekannt-Ordner des Profils mit Lieferant\\Typ
      darunter, ohne Unbekannt-Ordner: Ablage des ersten Empfaengers.
    """

    def __init__(self, profile: Profile, settings: Settings, type_folders: list[str], supplier_settings: dict):
        self.profile, self.settings = profile, settings
        self.type_folders, self.supplier_settings = type_folders, supplier_settings
        self._planners: dict[tuple[str, str], NamePlanner] = {}
        self._known: dict[str, list[str]] = {}

    def planner(self, root: Path | None, mode: str | None = None) -> NamePlanner | None:
        key = (str(root or ""), mode or self.settings.typ_unterordner)
        if key not in self._planners:
            self._planners[key] = NamePlanner(root, key[1], self.type_folders, self.supplier_settings)
        return self._planners[key]

    def known_cached(self, root: Path | None) -> list[str] | None:
        """Wie known(), aber nur aus dem Zwischenspeicher (None = noch nicht gelesen; kein Laufwerkszugriff)."""
        return self._known.get(str(root or ""))

    def known(self, root: Path | None) -> list[str]:
        k = str(root or "")
        if k not in self._known:
            names = list_supplier_folders(root)
            seen = {n.casefold() for n in names}
            # eingetragene Lieferanten ohne Ordner werden ebenfalls erkannt (Ordner entsteht beim Ablegen)
            self._known[k] = names + [n for n in self.registered() if n.casefold() not in seen]
        return self._known[k]

    def registered(self) -> list[str]:
        """Lieferanten aus lieferanten.json (auch ohne Ordner in der Ablage)."""
        return [k for k in self.supplier_settings if k != "Beispiel Lieferant"]

    def roots(self) -> list[Path]:
        out = [Path(r.ablage) for r in self.profile.empfaenger if r.ablage]
        out += [Path(d) for d in [self.profile.unbekannt] + [r.unbekannt for r in self.profile.empfaenger] if d]
        return out

    def route(self, first_page: str) -> Route:
        rec, note = find_recipient(first_page, self.profile.empfaenger)
        return self._route(rec, note)

    def route_for(self, name: str) -> Route:
        """Route fuer einen von Hand gewaehlten Empfaenger ('?' oder unbekannt = Unbekannt-Weg)."""
        from app.profiles import recipient_for_name
        rec = recipient_for_name(name, self.profile.empfaenger)   # auch 'Markus Zurcher' fuer 'Markus Zürcher'
        return self._route(rec, "von Hand" if rec else "")

    def reset_planners(self) -> None:
        self._planners.clear()

    def _route(self, rec, note: str) -> Route:
        if rec is not None:
            root = Path(rec.ablage) if rec.ablage else None
            unk = rec.unbekannt or self.profile.unbekannt
            unk_root = Path(unk) if unk else None
            return Route(rec.name, root, self.known(root), self.planner(root), unk_root,
                         self.planner(unk_root, "nie") if unk_root else None, note)
        # Empfaenger unklar: nicht in die Ablage einer anderen Person legen
        first = self.profile.empfaenger[0]
        if self.profile.unbekannt:
            root = Path(self.profile.unbekannt)
            known = self.known(Path(first.ablage)) if first.ablage else []
            return Route("?", root, known, self.planner(root, "nie"), root, self.planner(root, "nie"), note)
        root = Path(first.ablage) if first.ablage else None
        return Route("?", root, self.known(root), self.planner(root), None, None,
                     note + f" -> Ablage von {first.name or 'Standard'}")


def _target(r: dict, settings: Settings, planner: NamePlanner | None, route: Route | None = None,
            reserve: bool = True, ext: str = ".pdf"):
    sup, f, svc, cat, dt = r["supplier"], r["fields"], r["service"], r["category"], r["doctype"]
    if sup:
        supplier = sup.folder or supplier_folder_name(sup.name, settings.rechtsform_entfernen)
    else:
        supplier = "Unbekannt"
    d, sd = f.get("Datum"), f.get("Leistungsdatum")
    values = build_values(
        supplier=supplier, doctype=dt.folder, number=f["Dokumentnummer"].value if "Dokumentnummer" in f else "",
        date_iso=d.value if d else "", date_display=(d.display or d.value) if d else "",
        service=svc.name if svc else "", category=cat.name if cat else "",
        service_date=(sd.display or sd.value) if sd else "",
        amount=f["Betrag"].value if "Betrag" in f else "", currency=f["Waehrung"].value if "Waehrung" in f else "",
        recipient=r.get("recipient") or "")
    t = make_target(values, settings, dt.spec, doctype=dt.name)
    t.ext = ext                                   # Originale (Mail, Office, Bild) behalten ihre Endung
    r["root"] = route.root if route else None
    if not sup and route and route.unknown_root:
        # eigener Ordner fuer unbekannte Dokumente: direkt hinein, ohne Lieferant/Typ-Unterordner
        t.folder, t.type_part = [], None
        r["root"] = route.unknown_root
        return route.unknown_planner.reserve(t) if reserve else t
    return planner.reserve(t) if planner and reserve else t


def _supplier_from_logo(sup, logos, page_no: int, learned: dict, known: list[str], aliases: dict):
    """Gelerntes Logo geht vor der Erkennung aus dem Text (Logo gewinnt: z. B. Logo 'Credit Suisse',
    im Kleingedruckten 'UBS Switzerland AG'); ohne Lieferant wird der Logo-Schriftzug gelesen.
    Mehrdeutige Logos (gleiches Bild bei mehreren Lieferanten) zaehlen nicht (siehe learned_logo)."""
    from app.recognition.logo import learned_logo
    try:
        lgs = logos(page_no, False)
    except Exception:
        return sup, []
    hashes = [lg.hash for lg in lgs]
    if not lgs:
        return sup, hashes
    hit = learned_logo(lgs, learned)
    if hit:
        name = hit[0]
        if not sup or (sup.folder or sup.name) != name:
            alt = ([sup.name] + sup.alternatives) if sup else []
            folder = name if name in known else match_known(name, known)
            return SupplierGuess(name, 0.95, "gelernt (Logo)", folder=folder, detected=sup.detected if sup else "",
                                 alternatives=[a for a in alt if a != name][:3]), hashes
        return sup, hashes
    if sup and sup.confidence >= 0.6:
        return sup, hashes
    try:
        lgs = logos(page_no, True)                  # Schriftzug der Logos per Texterkennung
    except Exception:
        return sup, hashes
    low = {k.casefold(): v for k, v in (aliases or {}).items()}
    for lg in lgs:
        text = (lg.text or "").strip()
        if not text:
            continue
        folder = low.get(text.casefold()) or match_known(text, known)
        if not folder:
            for word in sorted(text.split(), key=len, reverse=True):     # 'UBS Switzerland' -> 'UBS'
                folder = low.get(word.casefold()) or (match_known(word, known) if len(word) >= 3 else None)
                if folder:
                    break
        if folder:
            alt = ([sup.name] + sup.alternatives) if sup else []
            return SupplierGuess(folder, 0.85, "Logo (Schriftzug)", folder=folder, detected=text,
                                 alternatives=[a for a in alt if a != folder][:3]), hashes
    return sup, hashes


def _fill_by_layout(r: dict, layout) -> None:
    """Fehlende Nummer/Datum/Betrag ueber die Lage suchen (Wert rechts neben oder unter der Beschriftung)."""
    from app.recognition.layout import value_near_label
    from app.recognition.learned import found_for
    missing = [(k, f) for k, f in (("Nummer", "Dokumentnummer"), ("Datum", "Datum"), ("Betrag", "Betrag"))
               if f not in r["fields"]]
    if not missing:
        return
    try:
        lay = layout(1)
    except Exception:
        return
    if not lay or not lay.words:
        return
    for key, fkey in missing:
        v, how = value_near_label(lay, key)
        if v:
            r["fields"][fkey] = found_for(key, v, 0.55, f"Lage: {how}")


def _cli_tax_copy(writer, r: dict, profile, settings: Settings, pdf: Path) -> str:
    """Kommandozeile: Steuerunterlage zusaetzlich in den Steuerordner des Profils kopieren."""
    from app.recognition.tax import target_dir
    from app.storage.metadata import row_values
    single = profile.empfaenger[0].name if len(profile.empfaenger) == 1 else ""
    vals, _ = row_values(r, settings, single)
    folder = target_dir(profile, vals, r["text"])
    if folder is None:
        print("  HINWEIS Steuerunterlage: kein Steuerordner im Profil - nur normal abgelegt")
        return ""
    res = writer.copy_tax(r["ablage"].path, folder, pdf, f"{r['seg'].page_from}-{r['seg'].page_to}")
    print(f"  Steuerordner: {res.path or res.message}")
    return str(res.path or "")


def _tax_marker(text: str) -> str:
    """Steuerunterlage? Gefundener Marker (app.recognition.tax) oder ''."""
    try:
        from app.recognition.tax import find_marker
        return find_marker(text)
    except Exception:
        return ""


def _learn_logo_if_agreed(sup, ki_folder: str, logos, page_no: int, settings: Settings) -> str:
    """Logo sofort lernen, wenn KI (Seitenbild) und Regeln unabhaengig denselben Lieferanten finden.

    Zwei unabhaengige Quellen sind sich einig -> das Logo im Briefkopf gehoert sehr wahrscheinlich zu diesem
    Lieferanten. Danach wird der Lieferant auch bei Scans ohne Text am Logo erkannt. Nur fuer bekannte
    Lieferanten-Ordner, nicht wenn der Lieferant schon ueber das Logo erkannt wurde, abschaltbar
    (Einstellung ki_logos_lernen). Liefert eine Meldung oder ''.
    """
    if not getattr(settings, "ki_logos_lernen", True) or not ki_folder or sup is None:
        return ""
    if sup.confidence < 0.6 or (sup.folder or "") != ki_folder or sup.source.startswith("gelernt (Logo)"):
        return ""
    from app.recognition.learned import load_learned, save_learned
    from app.recognition.logo import remember_logos
    try:
        lgs = logos(page_no, False)
    except Exception:
        return ""
    if not lgs:
        return ""
    data = load_learned()
    n = remember_logos(lgs, ki_folder, data)
    if not n:
        return ""
    save_learned(data)
    return f"Logo für {ki_folder} gelernt (KI-Bild und Regeln einig)"


def _service_from_headline(svc, seg_layout, sup, known: list[str], settings: Settings, payee=None):
    """Groesste Ueberschrift (kein Firmenname/Logo, keine Adresse) als Leistung, wenn die Regeln unsicher sind.

    Bei vielen Rechnungen steht die Leistung gross oben ('Zahnreinigung', 'Halbtax-Abo').
    """
    from app.recognition.pagelayout import find_headline
    try:
        lay = seg_layout(1)
    except Exception:
        return svc
    names = list(known) + list(settings.eigene_namen or [])
    if sup:
        names += [sup.name, sup.detected or ""] + list(sup.alternatives)
    if payee:
        names.append(getattr(payee, "name", "") or str(payee))
    hit = find_headline(lay, names)
    if not hit:
        return svc
    text, rel = hit
    if svc and svc.name.lower() == text.lower():
        svc.confidence = max(svc.confidence, 0.6)
        return svc
    if svc and svc.confidence >= 0.55:                 # Betreff gefunden: Ueberschrift nur als Alternative
        if text not in svc.alternatives:
            svc.alternatives.insert(0, text)
        return svc
    alts = ([svc.name] + [a for a in svc.alternatives if a != svc.name]) if svc else []
    return ServiceGuess(text, 0.6, f"groesste Schrift (x{rel:.1f})", alternatives=alts[:3])


def _page_image(pdf: Path, no: int, settings: Settings | None = None) -> str:
    from app import formats
    from app.llm import tuning
    from app.llm.ollama import page_image
    return page_image(formats.preview_pdf(pdf), no, tuning.image_px(settings or Settings.load()))


def logo_provider(pdf: Path, settings: Settings, use_ocr: bool = True):
    """(seite, schriftzug_lesen) -> Logos im Briefkopf; zwischengespeichert."""
    cache: dict = {}

    def get(no: int, read_text: bool = False):
        key = (no, bool(read_text and use_ocr))
        if key not in cache:
            from app import formats
            from app.recognition.logo import page_logos
            cache[key] = page_logos(formats.preview_pdf(pdf), no, settings, read_text=key[1])
        return cache[key]
    return get


def _cached_layout(pdf: Path, settings: Settings, use_ocr: bool):
    cache: dict = {}

    def get(no: int):
        if no not in cache:
            cache[no] = page_layout(pdf, no, settings, use_ocr)
        return cache[no]
    return get


def page_layout(pdf: Path, page_no: int, settings: Settings, use_ocr: bool = True):
    """Woerter mit Lage und Seitengroesse (fuer gelernte Bereiche); None, wenn die Seite fehlt."""
    import pymupdf
    from app import formats
    from app.pdf.tables import page_words
    from app.recognition.layout import Layout
    src = formats.preview_pdf(pdf)
    with pymupdf.open(str(src)) as doc:
        if not 1 <= page_no <= doc.page_count:
            return None
        rect = doc[page_no - 1].rect
    return Layout(page_words(src, page_no, settings, use_ocr), rect.width, rect.height)


def analyze_file(pdf: Path, settings: Settings, known: list[str], categories: dict,
                 use_ocr: bool = True, ki: KiState | None = None, doctypes: dict | None = None,
                 planner: NamePlanner | None = None, aliases: dict | None = None,
                 router: Router | None = None) -> tuple[list, list[dict]]:
    """Liefert (Seiten, Dokument-Zeilen). Wirft PdfProblem bei unlesbaren Dateien.

    Mit router: Empfaenger je Dokument erkennen; known/planner kommen dann von dessen Ablage.
    """
    doctypes = doctypes if doctypes is not None else load_doctypes()
    aliases = aliases if aliases is not None else supplier_aliases(load_supplier_settings())
    pages = read_pdf(pdf, settings, use_ocr=use_ocr)
    rots = {p.number: p.rotate for p in pages if getattr(p, "rotate", 0)}
    if rots:
        ROTATIONS[Path(pdf)] = rots                 # quer gescannte Seiten: beim Ablegen aufrecht
    rows = []
    from app.formats import keeps_original
    from app.pdf.splitter import Segment
    if keeps_original(pdf):                     # wird als Original abgelegt: ein Dokument
        segs, ext = [Segment(1, max(len(pages), 1), 1.0, ["ganze Datei"])], Path(pdf).suffix.lower()
    else:
        segs, ext = propose_segments(pages, settings.eigene_namen), ".pdf"
    for i, seg in enumerate(segs, 1):
        rows.append(analyze_segment(pages, seg, i, settings, known, categories, ki, doctypes, planner,
                                    aliases, router, ext=ext, layout=_cached_layout(pdf, settings, use_ocr),
                                    logos=logo_provider(pdf, settings, use_ocr),
                                    page_image=lambda no: _page_image(pdf, no, settings)))
    return pages, rows


def analyze_segment(pages: list, seg, nr: int, settings: Settings, known: list[str], categories: dict,
                    ki: KiState | None, doctypes: dict, planner: NamePlanner | None, aliases: dict,
                    router: Router | None = None, planned: bool = True, ext: str = ".pdf", layout=None,
                    logos=None, page_image=None) -> dict:
    """Ein Dokument (Seitenbereich seg) erkennen. planned=False: noch keinen Dateinamen reservieren."""
    by_no = {p.number: p for p in pages}
    seg_pages = [by_no[n] for n in range(seg.page_from, seg.page_to + 1)]
    texts = [p.text for p in seg_pages]
    text = "\n".join(texts)
    main_text = "\n".join(strip_payment_slip(t) for t in texts)
    first = strip_payment_slip(texts[0])
    route = router.route(texts[0]) if router else None
    if route:
        known, planner = route.known, route.planner
    fields = extract_all(text, date_text=main_text, first_page=first)
    dt = find_doctype(main_text, doctypes, first_page=first)
    sup = find_supplier(texts, known, aliases, settings.eigene_namen)
    from app.recognition.learned import apply_learned, learned_supplier, load_learned
    learned = load_learned()
    folder = learned_supplier(find_ibans(text), learned)
    if folder and (not sup or not sup.folder or sup.confidence < 0.8) and (not sup or sup.folder != folder):
        alt = [sup.name] if sup else []
        sup = SupplierGuess(folder, 0.95, "gelernt (IBAN)", folder=folder, detected=sup.detected if sup else "",
                            alternatives=alt)
    logo_hashes: list[str] = []
    if logos:                                       # Logo im Briefkopf (Bild/Grafik ohne Text)
        sup, logo_hashes = _supplier_from_logo(sup, logos, seg.page_from, learned, known, aliases)
    if dt.spec.get("ersteller") == "person":
        person = find_person(texts[0])
        if person:
            folder = aliases.get(person) or match_known(person, known)
            new = SupplierGuess(folder or person, 0.75, "Absender (Person)", folder=folder, detected=person)
            if sup:
                new.alternatives = [sup.name] + [a for a in sup.alternatives if a != person]
            sup = new
    if dt.wants_service:
        cat = find_category(main_text, sup.detected if sup else "", categories, first_page=first)
        sd, d = fields.get("Leistungsdatum"), fields.get("Datum")
        year = (sd.value[:4] if sd else None) or (d.value[:4] if d else None)
        svc = find_service(main_text, cat, categories, year, first_page=first,
                           doc_number=fields["Dokumentnummer"].value if "Dokumentnummer" in fields else "")
    else:
        cat = svc = None                    # z. B. Lebenslauf: keine Leistung
    r = {
        "seg": seg, "pages": seg_pages, "text": text, "fields": fields, "supplier": sup,
        "payee": find_payee(texts), "category": cat, "ibans": find_ibans(text), "doctype": dt,
        "slips": [p.number for p in seg_pages if is_payment_slip(p.text)], "nr": nr,
        "positions": find_positions(main_text), "service": svc,
        "recipient": route.recipient if route else "", "route_note": route.note if route else "",
        "steuer": _tax_marker(text),
    }
    # layout(seite im Dokument, 1-basiert) -> Woerter mit Lage; nur bei Bedarf geholt (Scans: Texterkennung)
    seg_layout = (lambda i: layout(seg.page_from + i - 1)) if layout else None
    if seg_layout and dt.wants_service and (svc is None or svc.confidence < 0.6):
        r["service"] = _service_from_headline(svc, seg_layout, sup, known, settings, r["payee"])
    if ki:
        _apply_ki(r, main_text, categories, settings, ki, doctypes, known,
                  (lambda: page_image(seg.page_from)) if page_image else None,
                  (lambda: seg_layout(1)) if seg_layout else None)
        if logos and r.get("ki_bild_lieferant"):
            r["ki_gelernt"] = _learn_logo_if_agreed(sup, r["ki_bild_lieferant"], logos, seg.page_from, settings)
    r["logos"] = logo_hashes                       # Fingerabdruecke der Logos (zum Lernen)
    r["learned"] = apply_learned(r, main_text, doctypes, categories, learned, seg_layout)   # Gelerntes geht vor
    if seg_layout:
        _fill_by_layout(r, seg_layout)
    r["route"] = route
    r["target"] = _target(r, settings, planner if planned else None, route, reserve=planned, ext=ext)
    return r


def _csv_row(pdf: Path, r: dict) -> dict:
    seg, sup, cat, f = r["seg"], r["supplier"], r["category"], r["fields"]
    row: dict = {
        **_file_cells(pdf), "Dokument": r["nr"],
        "Empfaenger": r.get("recipient", "") + (f" ({r['route_note']})" if r.get("recipient") == "?" else ""),
        "Ablage": str(r["root"]) if r.get("root") else "",
        "Zielpfad": r["target"].relative(), "Zielordner": "\\".join(r["target"].folder),
        "Dateiname kurz": r["target"].name_kurz + ".pdf", "Dateiname lang": r["target"].name_lang + ".pdf",
        "Dokumenttyp": r["doctype"].name, "Dokumenttyp Sicherheit": f"{r['doctype'].confidence:.0%}",
        "Dokumenttyp Alternativen": " | ".join(r["doctype"].alternatives),
        "Nummer Quelle": f["Dokumentnummer"].hint if "Dokumentnummer" in f else "",
        "Ordner vorhanden": ("ja" if not r["target"].new_folders else "neu: " + "\\".join(r["target"].new_folders))
        if r["target"].new_folders is not None else "",
        "Ablage-Status": r["ablage"].status if r.get("ablage") else "Trockenlauf",
        "Abgelegt als": str(r["ablage"].path) if r.get("ablage") and r["ablage"].path else "",
        "Original archiviert": str(r["archiv"].path) if r.get("archiv") and r["archiv"].path else "", "Seiten": f"{seg.page_from}-{seg.page_to}",
        "Trennsicherheit": f"{seg.confidence:.0%}",
        "Lieferant": sup.name if sup else "", "Lieferant Sicherheit": f"{sup.confidence:.0%}" if sup else "",
        "Lieferant Quelle": sup.source if sup else "", "Ordner": (sup.folder or "") if sup else "",
        "Alternativen": " | ".join(sup.alternatives) if sup else "",
        "Zahlungsempfaenger": r["payee"] or "",
        "Leistungsart": cat.name if cat else "", "Leistungsart Sicherheit": f"{cat.confidence:.0%}" if cat else "",
        "Leistungsart Alternativen": " | ".join(cat.alternatives) if cat else "",
        "Leistung": r["service"].name if r["service"] else "",
        "Leistung Sicherheit": f"{r['service'].confidence:.0%}" if r["service"] else "",
        "Leistung Quelle": r["service"].source if r["service"] else "",
        "Leistung Alternativen": " | ".join(r["service"].alternatives) if r["service"] else "",
        "IBAN": ", ".join(r["ibans"]), "Fehler": "",
    }
    for k in FIELD_KEYS:
        row[k] = (f[k].display or f[k].value) if k in f else ""
    for k in _EXCEL_TEXT_COLUMNS:
        row[k] = _excel_text(row.get(k))
    return row


def _print_positions(pdf: Path, r: dict, settings: Settings, use_ocr: bool) -> None:
    """Positionstabellen eines Dokuments (alle Seiten) tabulator-getrennt ausgeben."""
    from app.pdf.tables import auto_table, page_words
    seg, found = r["seg"], False
    for no in range(seg.page_from, seg.page_to + 1):
        t = auto_table(page_words(pdf, no, settings, use_ocr))
        if t and t.rows:
            found = True
            print(f"  Positionen Dok {r['nr']} Seite {no} ({len(t.rows)} Zeilen, {len(t.header)} Spalten):")
            print("\n".join("    " + l for l in t.to_tsv().splitlines()))
    if not found:
        print(f"  Positionen Dok {r['nr']}: keine Tabelle erkannt")


def print_file(pdf: Path, pages, rows: list[dict], settings: Settings, known: list[str], args) -> None:
    print(f"\n{'=' * 78}\nDatei: {pdf.name}  |  Seiten: {len(pages)}  |  Dokumente: {len(rows)}")
    if not args.kurz:
        for p in pages:
            print(f"  Seite {p.number}: {p.method:10s} {len(p.text.strip()):5d} Zeichen")
    if any(p.method == "ocr_failed" for p in pages):
        print("HINWEIS: Scan-Seiten gefunden, aber Tesseract nicht verfuegbar "
              f"(Pfad: '{settings.tesseract_cmd}').")
    if args.debug:
        print("\nMerkmale je Seite:")
        for p in pages:
            inv = find_invoice_number(p.text)
            po = page_of(p.text)
            slip = "nur Zahlschein" if is_payment_slip_only(p.text) else (
                "Zahlschein am Ende" if is_payment_slip(p.text) else "-")
            print(f"  Seite {p.number}: Seitenzahl={f'{po[0]}/{po[1]}' if po else '-'}  "
                  f"Rechnungsnr={inv.value if inv else '-'}  Zahlschein={slip}")
            print(f"     Absender-Merkmale: {', '.join(sorted(fingerprint(p.text))) or '-'}")
        thr = split_threshold(len(pages))
        print(f"\nTrennbewertung je Seitengrenze (ab {thr} wird getrennt):")
        for page, score, reasons in boundary_scores(pages, settings.eigene_namen):
            print(f"  vor Seite {page}: {score:+.2f}  {'TRENNEN' if score >= thr else 'zusammen'}  "
                  f"({'; '.join(reasons) or '-'})")

    for r in rows:
        seg, sup, cat, fields = r["seg"], r["supplier"], r["category"], r["fields"]
        if getattr(args, "positionen", False):
            _print_positions(pdf, r, settings, not args.no_ocr)
        if args.kurz:
            vals = [r["doctype"].name, sup.name if sup else "?", cat.name if cat else "?",
                    r["service"].name if r["service"] else "?"]
            vals += [(fields[k].display or fields[k].value) if k in fields else "-" for k in FIELD_KEYS]
            print(f"  Dok {r['nr']} S.{seg.page_from}-{seg.page_to}: " + "  |  ".join(vals))
            where = f"[{r['recipient']}] " if r.get("recipient") and getattr(args, "_multi", False) else ""
            print(f"      -> {where}{r['target'].relative()}{_folder_note(r['target'])}{_ablage_note(r)}")
            continue
        print(f"\n--- Dokument {r['nr']}: Seiten {seg.page_from}-{seg.page_to} "
              f"(Trennsicherheit {seg.confidence:.0%}: {', '.join(seg.reasons)})")
        dt = r["doctype"]
        alt = f"  Alternativen: {' | '.join(dt.alternatives)}" if dt.alternatives else ""
        print(f"  {'Dokumenttyp':19s}: {dt.name}  (Sicherheit {dt.confidence:.0%}, "
              f"via {', '.join(dt.hits[:4]) or '-'}){alt}")
        if r["slips"]:
            print(f"  Zahlschein auf Seite: {', '.join(map(str, r['slips']))} "
                  "(Teil ab Zahlschein wird fuers Datum ignoriert)")
        if sup:
            where = (f"-> Ordner '{sup.folder}'" if sup.folder else
                     ("-> kein passender Ordner (neuer Lieferant?)" if known else ""))
            print(f"  {'Lieferant/Ersteller':19s}: {sup.name}  (Sicherheit {sup.confidence:.0%}, "
                  f"via {sup.source}) {where}")
            if sup.alternatives:
                print(f"  {'  Alternativen':19s}: {' | '.join(sup.alternatives)}")
        else:
            print(f"  {'Lieferant/Ersteller':19s}: nicht gefunden")
        if r["payee"]:
            print(f"  {'Zahlungsempfaenger':19s}: {r['payee']}  (via QR-Zahlschein)")
        if cat:
            alt = f"  Alternativen: {' | '.join(cat.alternatives)}" if cat.alternatives else ""
            print(f"  {'Leistungsart':19s}: {cat.name}  (Sicherheit {cat.confidence:.0%}, "
                  f"via {', '.join(cat.hits[:5])}){alt}")
        else:
            print(f"  {'Leistungsart':19s}: nicht erkannt")
        svc = r["service"]
        if svc:
            alt = f"  Alternativen: {' | '.join(svc.alternatives)}" if svc.alternatives else ""
            print(f"  {'Leistung':19s}: {svc.name}  (Sicherheit {svc.confidence:.0%}, via {svc.source}){alt}")
        else:
            print(f"  {'Leistung':19s}: nicht erkannt")
        for key in FIELD_KEYS:
            f = fields.get(key)
            print(f"  {key:19s}: " + (f"{f.display or f.value}  (Sicherheit {f.confidence:.0%}, via '{f.hint}')"
                                        if f else "nicht gefunden"))
        if r["ibans"]:
            print(f"  IBAN               : {', '.join(r['ibans'])}")
        t = r["target"]
        if r.get("recipient"):
            print(f"  {'Empfaenger':19s}: {r['recipient']}  ({r.get('route_note', '')})")
        print(f"  {'Ablage (Vorschlag)':19s}: {r.get('root') or ''}{chr(92) if r.get('root') else ''}"
              f"{chr(92).join(t.folder)}{_folder_note(t)}{_ablage_note(r)}")
        print(f"  {'  Name kurz':19s}: {t.name_kurz}.pdf")
        print(f"  {'  Name lang':19s}: {t.name_lang}.pdf")
        if args.text:
            print("  Text:\n" + "\n".join("    " + l for l in r["text"].splitlines()[:40]))


def _folder_note(t) -> str:
    if t.new_folders is None:
        return ""
    return "  [Ordner vorhanden]" if not t.new_folders else f"  [NEUER Ordner: {chr(92).join(t.new_folders)}]"


def _ablage_note(r: dict) -> str:
    a = r.get("ablage")
    if not a:
        return ""
    return f"\n      => {a.status.upper()}: {a.path or a.message}"


_SETTING_KEYS = {"ablage": "target_dir", "archiv": "archive_dir", "eingang": "input_dir",
                 "unbekannt": "unbekannt_dir", "profil": "aktives_profil", "ki": "ki_modus",
                 "xml": "metadaten_xml",
                 "name": "eigene_namen", "eigene_namen": "eigene_namen", "dateiname": "dateiname",
                 "typ_unterordner": "typ_unterordner", "modell": "ollama_model",
                 "stempel_name": "stempel_name", "stempel_ort": "stempel_ort"}
_PROFILE_KEYS = {"eingang", "archiv", "unbekannt", "stempel_name"}
_RECIPIENT_KEYS = {"ablage", "unbekannt", "namen", "namen+", "adresse", "adresse+", "adresse-"}
_LIST_KEYS = {"namen": "namen", "adresse": "adressen"}       # Listen: mehrere Werte mit ; trennen


def _pairs(pairs: list[str], allowed: set[str] | dict) -> dict[str, str] | None:
    out = {}
    for p in pairs:
        if "=" not in p:
            print(f"FEHLER: '{p}' - erwartet SCHLUESSEL=WERT, z. B. ablage=\"C:\\Temp\\Test KI\"")
            return None
        key, val = p.split("=", 1)
        key = key.strip().lower()
        if key not in allowed:
            print(f"FEHLER: unbekannte Einstellung '{key}'. Moeglich: {', '.join(sorted(allowed))}")
            return None
        out[key] = val.strip().strip('"')
    return out


def _profile_or_new(st: Settings, name: str) -> Profile:
    return load_profiles(st).get(name) or Profile(name)


def _print_profiles(st: Settings) -> None:
    profiles = load_profiles(st)
    if not profiles:
        print("Keine Profile. Es gilt die allgemeine Ablage: " + (st.target_dir or "(nicht gesetzt)"))
        print('Anlegen: python -m app.cli --profil Privat --empfaenger "Vorname Name" ablage="C:\\Ablage"')
        return
    for name, p in profiles.items():
        mark = "  (aktiv)" if name == st.aktives_profil else ""
        print(f"Profil {name}{mark}")
        print(f"  eingang  : {p.eingang or '(allgemein: ' + (st.input_dir or '-') + ')'}")
        print(f"  archiv   : {p.archiv or '(allgemein: ' + (st.archive_dir or '<Eingang>' + chr(92) + '_Archiv') + ')'}")
        print(f"  unbekannt: {p.unbekannt or '(allgemein: ' + (st.unbekannt_dir or '<Ablage>' + chr(92) + 'Unbekannt') + ')'}")
        for r in p.empfaenger:
            extra = "".join(f"\n      {k}: {v}" for k, v in [("weitere Namen", "; ".join(r.namen)),
                                                             ("Adressen", "; ".join(r.adressen)),
                                                             ("unbekannt", r.unbekannt)] if v)
            print(f"  Empfaenger: {r.name}\n      ablage: {r.ablage or '(fehlt!)'}{extra}")


def _recipient_cmd(profile_name: str | None, values: list[str], remove: bool = False) -> int:
    st = Settings.load()
    name = profile_name or st.aktives_profil
    if not name:
        print("FEHLER: Profil angeben, z. B. --profil Privat")
        return 2
    p = _profile_or_new(st, name)
    who = values[0].strip()
    if remove:
        before = len(p.empfaenger)
        p.empfaenger = [r for r in p.empfaenger if r.name.lower() != who.lower()]
        if len(p.empfaenger) == before:
            print(f"FEHLER: Empfaenger '{who}' gibt es im Profil {name} nicht.")
            return 2
    else:
        kv = _pairs(values[1:], _RECIPIENT_KEYS)
        if kv is None:
            return 2
        r = next((r for r in p.empfaenger if r.name.lower() == who.lower()), None)
        if r is None:
            r = Recipient(who)
            p.empfaenger.append(r)
        for k, v in kv.items():
            base = k.rstrip("+-")
            if base not in _LIST_KEYS:
                setattr(r, k, v)
                continue
            attr, vals = _LIST_KEYS[base], [x.strip() for x in v.split(";") if x.strip()]
            cur = list(getattr(r, attr))
            if k.endswith("+"):            # hinzufuegen: adresse+="Neue Strasse 1, 8000 Zuerich"
                vals = cur + [x for x in vals if x.lower() not in {c.lower() for c in cur}]
            elif k.endswith("-"):          # entfernen: adresse-="Alte Strasse 1, 8000 Zuerich"
                drop = {x.lower() for x in vals}
                vals = [c for c in cur if c.lower() not in drop]
            setattr(r, attr, vals)
        if not r.ablage:
            print(f"HINWEIS: fuer '{who}' ist noch keine Ablage gesetzt (ablage=\"C:\\...\").")
    save_profile(st, p)
    if not st.aktives_profil:
        st.aktives_profil = name
    st.save()
    print(f"Gespeichert in {Settings.path()}:")
    _print_profiles(st)
    return 0


def _settings_cmd(pairs: list[str], profile_name: str | None = None) -> int:
    """Einstellungen setzen: ablage=..., archiv=..., eingang=..., name=... (mehrere Namen mit ;).

    Mit --profil NAME gelten eingang/archiv/unbekannt nur fuer dieses Profil.
    """
    st = Settings.load()
    if profile_name:
        kv = _pairs(pairs, _PROFILE_KEYS)
        if kv is None:
            return 2
        p = _profile_or_new(st, profile_name)
        for k, v in kv.items():
            setattr(p, k, v)
        save_profile(st, p)
        st.save()
        print(f"Gespeichert in {Settings.path()}:")
        _print_profiles(st)
        return 0
    for p in pairs:
        if "=" not in p:
            print(f"FEHLER: '{p}' - erwartet SCHLUESSEL=WERT, z. B. ablage=\"C:\\Temp\\Test KI\"")
            return 2
        key, val = p.split("=", 1)
        attr = _SETTING_KEYS.get(key.strip().lower())
        if not attr:
            print(f"FEHLER: unbekannte Einstellung '{key}'. Moeglich: {', '.join(sorted(_SETTING_KEYS))}")
            return 2
        val = val.strip().strip('"')
        if attr == "aktives_profil" and val and val not in load_profiles(st):
            print(f"FEHLER: Profil '{val}' gibt es nicht. Vorhanden: {', '.join(load_profiles(st)) or '-'}")
            return 2
        if attr == "metadaten_xml":
            if val.lower() not in ("ja", "nein", "an", "aus", "1", "0", "true", "false"):
                print("FEHLER: xml=ja oder xml=nein")
                return 2
            setattr(st, attr, val.lower() in ("ja", "an", "1", "true"))
            continue
        if attr == "stempel_ort":
            from app.pdf.stamp import POSITIONS
            if val not in POSITIONS:
                print(f"FEHLER: stempel_ort={' | '.join(POSITIONS)}")
                return 2
        if attr == "ki_modus" and val not in ("aus", "auto", "immer"):
            print("FEHLER: ki=aus, ki=auto (nur wenn unsicher) oder ki=immer")
            return 2
        setattr(st, attr, [v.strip() for v in val.split(";") if v.strip()] if attr == "eigene_namen" else val)
    st.save()
    print(f"Gespeichert in {Settings.path()}:")
    for k, attr in [("eingang", "input_dir"), ("ablage", "target_dir"), ("archiv", "archive_dir"),
                    ("unbekannt", "unbekannt_dir"), ("name", "eigene_namen"), ("profil", "aktives_profil"),
                    ("ki", "ki_modus"), ("xml", "metadaten_xml")]:
        v = getattr(st, attr)
        print(f"  {k:9s}: {('ja' if v else 'nein') if isinstance(v, bool) else (v or '(leer)')}")
    return 0


def _undo_cmd(which: str) -> int:
    if which == "letzte":
        from app.logs import STAMPED                # nicht die Jahresdateien (ablage_2025.csv)
        files = sorted(p for p in protocols_dir().glob("ablage_*.csv") if STAMPED.match(p.name))
        if not files:
            print("Kein Ablage-Protokoll gefunden.")
            return 2
        prot = files[-1]
    else:
        prot = Path(which)
    if not prot.exists():
        print(f"FEHLER: Protokoll nicht gefunden: {prot}")
        return 2
    print(f"Rueckgaengig: {prot}")
    msgs = undo(prot, ask=_ask_undo if sys.stdin and sys.stdin.isatty() else None)
    for m in msgs:
        print("  " + m)
    return 1 if any(m.startswith("UNVOLLSTAENDIG") for m in msgs) else 0


def _ask_undo(kind: str, path: Path) -> str:
    """Rueckfragen beim Rueckgaengig-Machen (nur wenn jemand am Bildschirm sitzt)."""
    if kind == "gesperrt":
        print(f"\n  Die Datei ist in einem anderen Programm geoeffnet:\n    {path}")
        print("  Bitte dort schliessen. Hast du darin etwas geaendert, fragt das Programm beim Schliessen,")
        print("  ob gespeichert werden soll.")
        a = input("  [Enter] = nochmals versuchen, s = diese Datei ueberspringen: ").strip().lower()
        return "s" if a.startswith("s") else "w"
    if kind == "veraendert":
        print(f"\n  Die Datei wurde seit dem Ablegen veraendert (z. B. Notizen gespeichert):\n    {path}")
        a = input("  Trotzdem loeschen? Die Aenderungen gehen verloren. j = loeschen, [Enter] = behalten: ")
        return "j" if a.strip().lower().startswith("j") else "n"
    return ""


def main(argv: list[str] | None = None) -> int:
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
    ap = argparse.ArgumentParser(description="PDFs analysieren (Prototyp)")
    ap.add_argument("pfad", type=Path, nargs="?", help="PDF-Datei oder Ordner mit PDFs")
    ap.add_argument("--ablegen", action="store_true",
                    help="Dokumente wirklich in die Ablage kopieren (Original bleibt unveraendert)")
    ap.add_argument("--archiv", type=Path, help="Archiv fuer verarbeitete Originale (sonst aus Einstellungen)")
    ap.add_argument("--kein-archiv", action="store_true", help="Originale nach dem Ablegen nicht verschieben")
    ap.add_argument("--einstellen", nargs="+", metavar="SCHLUESSEL=WERT",
                    help="Einstellungen speichern: ablage=..., archiv=..., eingang=..., name=...")
    ap.add_argument("--daten-export", nargs="?", const="", metavar="ZIEL.zip",
                    help="Benutzerdaten (Einstellungen, Gelerntes, Vorlagen, Protokolle) als ZIP sichern "
                         "(ohne Ziel: auf den Desktop)")
    ap.add_argument("--daten-import", metavar="PAKET.zip", help="Datenpaket von einem anderen Rechner einspielen")
    ap.add_argument("--ersetzen", action="store_true",
                    help="mit --daten-import: bisherige Benutzerdaten vorher ganz entfernen (nach Sicherung)")
    ap.add_argument("--daten-zuruecksetzen", action="store_true",
                    help="Benutzerdaten sichern (ZIP neben dem Datenordner) und leeren - Neubeginn mit Standardwerten")
    ap.add_argument("--app-export", nargs="?", const="", metavar="ZIEL.zip",
                    help="Ganze App als Installationspaket fuer einen anderen Rechner (mit Benutzerdaten; "
                         "ohne Ziel: auf den Desktop)")
    ap.add_argument("--ohne-daten", action="store_true", help="mit --app-export: ohne Benutzerdaten")
    ap.add_argument("--modelle", action="store_true",
                    help="installierte KI-Modelle (Ollama) mit Groesse und Durchschnitt aus den KI-Vergleichen")
    ap.add_argument("--messungen", type=int, default=None, metavar="X",
                    help="mit --modelle: Durchschnitt ueber die letzten X Messungen (0 = alle; Standard: Einstellung)")
    ap.add_argument("--mit-modellen", nargs="+", metavar="MODELL",
                    help="mit --app-export/--daten-export: diese KI-Modelle mitnehmen (z. B. qwen3.5:9b)")
    ap.add_argument("--modelle-laden", nargs="+", metavar="MODELL",
                    help="KI-Modelle aus dem Internet laden (ollama pull)")
    ap.add_argument("--modelle-laden-liste", metavar="DATEI",
                    help="KI-Modelle aus einer Liste laden (ki-modelle.txt, vom Setup verwendet)")
    ap.add_argument("--gelerntes-teilen", nargs="?", const="", metavar="ORDNER",
                    help="eigenes Gelerntes (nur Allgemeines) als Beitrag in ORDNER schreiben "
                         "(Standard: gemeinsam/beitraege im Programmordner)")
    ap.add_argument("--gelerntes-zusammenfuehren", nargs="+", metavar="ORDNER",
                    help="Beitraege anderer uebernehmen; je Eintrag gilt, was die meisten gelernt haben")
    ap.add_argument("--gelerntes-an-git", action="store_true",
                    help="Entwicklungsumgebung: Beitrag nach gemeinsam/beitraege schreiben, committen, pushen")
    ap.add_argument("--profile-export", nargs="+", metavar=("DATEI", "PROFIL"),
                    help="Profile in DATEI schreiben (ohne PROFIL: alle)")
    ap.add_argument("--profile-import", metavar="DATEI", help="Profile aus DATEI uebernehmen")
    ap.add_argument("--konflikt", choices=["umbenennen", "ersetzen", "ueberspringen"], default="umbenennen",
                    help="mit --profile-import: gleichnamige Profile (Standard: umbenennen)")
    ap.add_argument("--pfad-ersetzen", dest="pfad_ersetzen", action="append", metavar="ALT=NEU", default=[],
                    help="mit --profile-import: Pfadanfang ersetzen, z. B. --pfad-ersetzen N:\\=M:\\ (mehrfach moeglich)")
    ap.add_argument("--datenordner", nargs="?", const="", metavar="ORDNER",
                    help="Speicherort der Benutzerdaten anzeigen bzw. setzen (kopiert die Daten; 'standard' = "
                         "zurueck zu %%APPDATA%%)")
    ap.add_argument("--systempruefung", action="store_true",
                    help="pruefen: Texterkennung, Ollama, KI-Modelle, Ordner des Profils")
    ap.add_argument("--installieren", nargs="+", choices=["ollama", "tesseract"],
                    help="Ollama und/oder Tesseract installieren (winget, Ollama notfalls von ollama.com)")
    ap.add_argument("--modelle-import", metavar="PAKET",
                    help="KI-Modelle einspielen (rechnungs-sortierer-modelle_*.zip oder Ordner ki-modelle)")
    ap.add_argument("--version", action="store_true", help="Programmversion anzeigen")
    ap.add_argument("--positionen", action="store_true",
                    help="Positionstabellen erkennen und tabulator-getrennt ausgeben (zum Einfuegen in Excel)")
    ap.add_argument("--profil", help="Profil fuer diesen Lauf (sonst das aktive); mit --einstellen/--empfaenger: "
                                     "Profil, das geaendert wird")
    ap.add_argument("--profile", action="store_true", help="Profile und Empfaenger anzeigen")
    ap.add_argument("--empfaenger", nargs="+", metavar="NAME [SCHLUESSEL=WERT]",
                    help='Empfaenger im Profil anlegen/aendern: "Name" ablage=... [unbekannt=...] '
                         '[namen="Variante1;Variante2"] [adresse="Strasse, PLZ Ort;Alte Strasse, PLZ Ort"] '
                         '[adresse+="weitere Adresse"] [adresse-="Adresse entfernen"]')
    ap.add_argument("--empfaenger-entfernen", metavar="NAME", help="Empfaenger aus dem Profil entfernen")
    ap.add_argument("--rueckgaengig", metavar="PROTOKOLL",
                    help="Ablage-Lauf rueckgaengig machen ('letzte' = juengster Lauf)")
    ap.add_argument("--rekursiv", action="store_true", help="auch Unterordner durchsuchen")
    ap.add_argument("--kurz", action="store_true", help="eine Zeile pro Dokument")
    ap.add_argument("--csv", type=Path, help="Uebersicht als CSV speichern (fuer Excel, Trennzeichen ;)")
    g = ap.add_mutually_exclusive_group()
    g.add_argument("--ki", action="store_true", help="KI (Ollama) fragen, wenn die Regeln unsicher sind")
    g.add_argument("--ki-immer", action="store_true", help="KI bei jedem Dokument fragen (Vergleich)")
    g.add_argument("--ohne-ki", action="store_true", help="KI aus, auch wenn ki=auto eingestellt ist")
    ap.add_argument("--no-ocr", action="store_true", help="OCR ueberspringen")
    ap.add_argument("--debug", action="store_true", help="Merkmale je Seite anzeigen")
    ap.add_argument("--ablage", type=Path, help="Ablage-Wurzel mit Lieferanten-Ordnern (sonst aus Einstellungen)")
    ap.add_argument("--text", action="store_true", help="erkannten Text ausgeben")
    args = ap.parse_args(argv)
    if args.version:
        from app import __version__
        print(f"Rechnungs-Sortierer {__version__}")
        return 0
    if args.app_export is not None:
        from app.bundle import build
        path = build(Path(args.app_export) if args.app_export else None, with_data=not args.ohne_daten,
                     models=args.mit_modellen)
        print(f"Installationspaket gespeichert: {path}")
        print("Auf dem anderen Rechner entpacken und Installieren.bat doppelklicken.")
        return 0
    if args.daten_export is not None:
        from app.datenpaket import export_data
        path = export_data(Path(args.daten_export) if args.daten_export else None)
        print(f"Datenpaket gespeichert: {path}")
        if args.mit_modellen:
            from app.llm.modelpack import export_models
            mp = export_models(args.mit_modellen, path.with_name(path.name.replace("-daten", "-modelle")))
            print(f"KI-Modelle gespeichert: {mp}")
        else:
            print("KI-Modelle mitnehmen: python -m app.cli --modelle (Liste mit Durchschnittswerten), dann "
                  "--daten-export --mit-modellen NAME ... (oder in der App: Datei > Nur Benutzerdaten exportieren)")
        print("Auf dem neuen Rechner neben Installieren.bat legen (oder: --daten-import PFAD).")
        return 0
    if args.modelle:
        from app.llm import modelpack
        from app.llm.ratings import summary
        last = args.messungen if args.messungen is not None else int(getattr(settings_load(), "ki_export_messungen", 20))
        rows = summary(last)
        print(f"KI-Modelle in {modelpack.models_dir()} (Durchschnitt ueber die letzten "
              f"{last or 'alle'} Messungen):")
        for m in modelpack.list_models():
            vs = [r for r in rows if r["modell"] == m["name"]]
            print(f"  {m['name']:32s} {modelpack.size_text(m['groesse']):>8s}" +
                  ("" if m["vollstaendig"] else "  (unvollstaendig)"))
            for r in vs:
                print(f"      {r['variante']:6s} {r['anzahl']:>3d} Messungen  Treffer {r['prozent']}%  "
                      f"Note {r['note'] if r['note'] is not None else '-'}  {r['sekunden']} s")
            if not vs:
                print("      noch nicht verglichen")
        return 0
    if args.systempruefung:
        from app import system_check as sc
        from app.profiles import load_profiles
        try:
            st0 = Settings.load()
            prof = load_profiles(st0).get(args.profil or st0.aktives_profil)
        except Exception:
            prof = None
        items = sc.check(profile=prof)
        print(sc.text(items))
        return 0 if all(i.ok or i.warn_only for i in items) else 1
    if args.profile_export:
        from app import profile_io
        out, names = profile_io.export_profiles(Path(args.profile_export[0]), args.profile_export[1:] or None)
        print(f"Profile exportiert ({', '.join(names)}): {out}")
        return 0
    if args.profile_import:
        from app import profile_io
        mapping = [tuple(x.split("=", 1)) for x in args.pfad_ersetzen if "=" in x]
        rep = profile_io.import_profiles(profile_io.read_file(Path(args.profile_import)), None, args.konflikt,
                                         mapping)
        print(profile_io.describe(rep))
        return 0
    if args.datenordner is not None:
        from app import datadir
        from app.settings import data_dir, default_data_dir, set_data_dir
        if not args.datenordner:
            print(f"Benutzerdaten: {data_dir()}")
            return 0
        if args.datenordner.casefold() == "standard":
            set_data_dir(None)
            print(f"Speicherort zurueck auf den Standard: {default_data_dir()} (ab dem naechsten Start)")
            return 0
        pointer, n = datadir.move_to(Path(args.datenordner))
        print(f"Speicherort: {args.datenordner} ({n} Dateien kopiert, gilt ab dem naechsten Start) - {pointer}")
        return 0
    if args.gelerntes_teilen is not None:
        from app import shared
        out, n, dropped = shared.export(Path(args.gelerntes_teilen) if args.gelerntes_teilen else None)
        print(f"Beitrag: {out} ({n} Eintraege, {dropped} persoenliche weggelassen)")
        return 0
    if args.gelerntes_zusammenfuehren:
        from app import shared
        res = shared.merge([Path(x) for x in args.gelerntes_zusammenfuehren])
        print(shared.describe(res, limit=40))
        if res.get("sicherung"):
            print(f"Sicherung: {res['sicherung']}")
        return 0
    if args.gelerntes_an_git:
        from app import shared
        return 0 if shared.send_to_git() else 1
    if args.installieren:
        from app.system_check import main_install
        return main_install(args.installieren)
    if args.modelle_laden or args.modelle_laden_liste:
        from app.llm.modelpack import pull_models, read_list
        names = list(args.modelle_laden or []) + (read_list(Path(args.modelle_laden_liste))
                                                 if args.modelle_laden_liste else [])
        msgs = pull_models(names)
        print("\n".join(msgs))
        if sys.stdin and sys.stdin.isatty():        # Fenster vom Setup: offen lassen, bis gelesen
            try:
                input("\nFertig - Enter druecken zum Schliessen.")
            except EOFError:
                pass
        return 0 if all("FEHLER" not in m and "nicht installiert" not in m for m in msgs) else 2
    if args.modelle_import:
        from app.llm.modelpack import import_models
        try:
            for m in import_models(Path(args.modelle_import)):
                print(m)
        except (OSError, ValueError) as e:
            print(f"FEHLER: {e}")
            return 2
        return 0
    if args.daten_zuruecksetzen:
        from app.datenpaket import reset_data
        for m in reset_data():
            print(m)
        return 0
    if args.daten_import:
        from app.datenpaket import import_data
        try:
            for m in import_data(Path(args.daten_import), replace=args.ersetzen):
                print(m)
        except (OSError, ValueError) as e:
            print(f"FEHLER: {e}")
            return 2
        return 0
    if args.profile:
        _print_profiles(Settings.load())
        return 0
    if args.empfaenger:
        return _recipient_cmd(args.profil, args.empfaenger)
    if args.empfaenger_entfernen:
        return _recipient_cmd(args.profil, [args.empfaenger_entfernen], remove=True)
    if args.einstellen:
        return _settings_cmd(args.einstellen, args.profil)
    if args.rueckgaengig:
        return _undo_cmd(args.rueckgaengig)

    settings = Settings.load()
    try:
        profile = resolve_profile(settings, args.profil)
    except KeyError:
        print(f"FEHLER: Profil '{args.profil or settings.aktives_profil}' gibt es nicht "
              f"(vorhanden: {', '.join(load_profiles(settings)) or '-'}).")
        return 2
    if args.ablage:                                  # --ablage gilt fuer alle Empfaenger dieses Laufs
        for r in profile.empfaenger:
            r.ablage = str(args.ablage)
    apply_profile_names(settings, profile)
    # alle Empfaenger des Profils gelten als "eigene Namen" (nie Lieferant, Trennsignal "Anschrift")
    settings.eigene_namen = list(dict.fromkeys([*profile.own_names(), *(settings.eigene_namen or [])]))
    if args.pfad is None:
        if not profile.eingang:
            ap.error("PFAD fehlt (oder Eingangsordner setzen: --einstellen eingang=\"C:\\...\")")
        args.pfad = Path(profile.eingang)
    args._multi = len(profile.empfaenger) > 1

    categories = load_categories()
    doctypes = load_doctypes()
    supplier_settings = load_supplier_settings()
    aliases = supplier_aliases(supplier_settings)
    router = Router(profile, settings, sorted({spec.get("ordner") or name for name, spec in doctypes.items()}),
                    supplier_settings)
    first_root = next((Path(r.ablage) for r in profile.empfaenger if r.ablage), None)
    known = router.known(first_root)
    planner = router.planner(first_root)
    pdfs = collect_pdfs(args.pfad, args.rekursiv)
    writer = None
    archive_root = None
    if args.ablegen:
        roots = [Path(os.path.abspath(x)) for x in router.roots()]
        if not first_root:
            print("FEHLER: --ablegen braucht eine Ablage (--ablage PFAD, --einstellen ablage=... "
                  "oder Empfaenger mit ablage=... im Profil)")
            return 2
        missing = [r for r in profile.empfaenger if r.ablage and not Path(r.ablage).is_dir()]
        if missing:                       # Tippfehler im Pfad nicht still als neue Ablage anlegen
            for r in missing:
                print(f"FEHLER: Ablage von {r.name or 'Standard'} gibt es nicht: {r.ablage} "
                      "(Ordner bitte zuerst anlegen)")
            return 2
        pdfs, inside, _ = skip_filed(pdfs, args.pfad, roots)
        if inside:
            print(f"Hinweis: {len(inside)} Datei(en) liegen schon in der Ablage und werden uebersprungen.")
        writer = Writer(first_root, settings=settings, ocr=not args.no_ocr)
        writer.pages_path = _rotated_source
        if not args.kein_archiv:
            archive_root = args.archiv or (Path(profile.archiv) if profile.archiv else None) \
                or ((args.pfad if args.pfad.is_dir() else args.pfad.parent) / "_Archiv")
            archive_root = Path(archive_root)
            ar = Path(os.path.abspath(archive_root))
            if any(rt == ar or rt in ar.parents for rt in roots):
                print("FEHLER: Das Archiv darf nicht in einer Ablage liegen.")
                return 2
    if not pdfs:
        print(f"FEHLER: keine PDF gefunden unter '{args.pfad}'")
        return 2
    if profile.name:
        print(f"Profil: {profile.name}  |  Empfaenger: "
              + ", ".join(f"{r.name} -> {r.ablage or '(keine Ablage)'}" for r in profile.empfaenger))
    if profile.unbekannt:
        print(f"Unbekannte Dokumente: {profile.unbekannt}")
    print(f"Bekannte Lieferanten-Ordner: {len(known)}" if known else
          "Bekannte Lieferanten-Ordner: keine (mit --ablage PFAD angeben)")
    print(f"Kategorien: {len(categories)} (bearbeitbar in {categories_path()})")
    print(f"Dokumenttypen: {len(doctypes)} (bearbeitbar in {doctypes_path()})")
    print(f"Ablage: {settings.ablage_vorlage}  |  Name ({settings.dateiname}): "
          f"{settings.name_kurz if settings.dateiname == 'kurz' else settings.name_lang}  (Trockenlauf)")
    print(f"PDF-Dateien: {len(pdfs)}")
    if writer:
        print(f"Modus: ABLEGEN nach {', '.join(str(x) for x in dict.fromkeys(router.roots()))}")
        print(f"       Originale danach ins Archiv: {archive_root}" if archive_root
              else "       Originale bleiben liegen (--kein-archiv)")
    else:
        print("Modus: Trockenlauf (nichts wird kopiert oder verschoben)")
    ki_mode = ("immer" if args.ki_immer else "auto" if args.ki else "aus" if args.ohne_ki
               else settings.ki_modus if settings.ki_modus in ("auto", "immer") else "aus")
    ki = KiState(ki_mode)
    if ki.mode != "aus":
        print(f"KI: {settings.ollama_model} ({'bei jedem Dokument' if ki.mode == 'immer' else 'nur wenn unsicher'})")

    csv_rows: list[dict] = []
    n_docs = n_err = 0
    from app import formats

    def handle(pdf: Path):
        """Eine Quelle erkennen, ablegen, ausgeben. Liefert die Dokument-Zeilen (None bei Fehler)."""
        nonlocal n_docs, n_err
        try:
            pages, rows = analyze_file(pdf, settings, known, categories, use_ocr=not args.no_ocr, ki=ki,
                                       doctypes=doctypes, planner=planner, aliases=aliases, router=router)
        except PdfProblem as e:
            n_err += 1
            print(f"\nFEHLER in {pdf.name}: {e}")
            csv_rows.append({**_file_cells(pdf), "Fehler": str(e)})
            return None
        except Exception as e:   # eine kaputte Datei darf den Lauf nicht abbrechen
            n_err += 1
            print(f"\nFEHLER in {pdf.name}: {type(e).__name__}: {e}")
            csv_rows.append({**_file_cells(pdf), "Fehler": f"{type(e).__name__}: {e}"})
            return None
        n_docs += len(rows)
        if writer:
            for r in rows:
                t = r["target"]
                if not r.get("root"):
                    from app.storage.writer import WriteResult
                    r["ablage"] = WriteResult("Fehler", None, f"keine Ablage fuer Empfaenger {r.get('recipient')}")
                    n_err += 1
                    continue
                r["ablage"] = writer.file(pdf, r["seg"].page_from, r["seg"].page_to, t.folder, t.filename,
                                          root=r["root"])
                if r["ablage"].status == "abgelegt" and r.get("steuer"):
                    r["steuerkopie"] = _cli_tax_copy(writer, r, profile, settings, pdf)
                if r["ablage"].status == "Fehler":
                    n_err += 1
                elif r["ablage"].status == "abgelegt" and profile.xml_on(settings):
                    from app.storage.metadata import row_values
                    single = profile.empfaenger[0].name if len(profile.empfaenger) == 1 else ""
                    vals, conf = row_values(r, settings, single)
                    pg = f"{r['seg'].page_from}-{r['seg'].page_to}"
                    from app.pdf.tables import page_words, table_for
                    tables = []
                    for no in range(r["seg"].page_from, r["seg"].page_to + 1):
                        tb = table_for(page_words(pdf, no, settings, not args.no_ocr), vals["Lieferant"])
                        if tb and tb.rows:
                            tables.append((pdf, no, tb))
                    writer.write_metadata(r["ablage"].path, pdf, pg, values=vals, confidence=conf, row=r,
                                          parts=[(pdf, r["seg"].page_from, r["seg"].page_to, writer._sha_of(pdf))],
                                          tables=tables, profile=profile.name, target_root=r.get("root"),
                                          target_folder=r["target"].folder)
        done.append((pdf, pages, rows))
        return rows

    for k, item in enumerate(pdfs, 1):
        if len(pdfs) > 1:
            print(f"\n[{k}/{len(pdfs)}]", end="")
        done: list = []
        if formats.kind(item) == "mail":            # Anhaenge einzeln, Mailtext nur wenn er etwas hergibt
            try:
                info = formats.parse_mail(item)
                atts = formats.extract_attachments(item, info, origin=item)
            except formats.FormatProblem as e:
                n_err += 1
                print(f"\nFEHLER in {item.name}: {e}")
                csv_rows.append({**_file_cells(item), "Fehler": str(e)})
                continue
            print(f"\nE-Mail {item.name}: {len(atts)} Anhang/Anhänge")
            results = [handle(a) for a in atts]
            if formats.body_relevant(info, any(results)):
                results.append(handle(item))
        else:
            results = [handle(item)]
        if writer and archive_root and results and all(
                rows and all(r.get("ablage") and r["ablage"].status in ("abgelegt", "bereits abgelegt", "Duplikat")
                             for r in rows) for rows in results):
            arch = writer.archive(item, archive_root)
            for rows in results:
                for r in rows:
                    r["archiv"] = arch
            if arch.status == "Fehler":
                n_err += 1
                print(f"\nFEHLER beim Archivieren von {item.name}: {arch.message}")
        for src_file, pages, rows in done:
            print_file(src_file, pages, rows, settings, known, args)
            csv_rows.extend(_csv_row(src_file, r) for r in rows)

    print(f"\n{'=' * 78}\nFertig: {len(pdfs)} Datei(en), {n_docs} Dokument(e), {n_err} Fehler"
          + (f", {ki.calls} KI-Anfrage(n)" if ki.mode != "aus" else ""))
    if ki.calls and not ki.error:
        from app.llm.ollama import processor_info
        info = processor_info(settings)
        if info:
            print(f"KI: {info}")
    elif ki.mode != "aus" and not ki.calls:
        print("KI: nicht gebraucht (die Regeln waren bei allen Dokumenten sicher genug)")
    if writer and writer.protocol.exists():
        print(f"Protokoll: {writer.protocol}")
        print("Rueckgaengig machen:  python -m app.cli --rueckgaengig letzte")
    if args.csv:
        try:
            with open(args.csv, "w", newline="", encoding="utf-8-sig") as fh:
                w = csv.DictWriter(fh, fieldnames=CSV_COLUMNS, delimiter=";", extrasaction="ignore")
                w.writeheader()
                w.writerows(csv_rows)
            print(f"CSV gespeichert: {args.csv}")
        except OSError as e:
            print(f"FEHLER beim Speichern der CSV: {e} (Datei in Excel noch offen?)")
            return 1
    return 1 if n_err else 0


if __name__ == "__main__":
    raise SystemExit(main())
