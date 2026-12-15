"""Prototyp ohne Oberflaeche.

    python -m app.cli PFAD [--rekursiv] [--kurz] [--csv uebersicht.csv] [--ki | --ki-immer]
                           [--no-ocr] [--text] [--debug]

PFAD ist eine PDF-Datei oder ein Ordner (dann werden alle PDFs darin verarbeitet).
"""
from __future__ import annotations

import argparse
import csv
import sys
from pathlib import Path

from app.pdf.reader import PdfProblem, read_pdf
from app.pdf.splitter import boundary_scores, page_of, propose_segments
from app.llm.ollama import OllamaUnavailable, suggest_service
from app.recognition.category import CategoryGuess, categories_path, find_category, load_categories
from app.recognition.service import find_positions, find_service
from app.recognition.fields import extract_all, find_ibans, find_invoice_number
from app.recognition.pagetypes import is_payment_slip, is_payment_slip_only, strip_payment_slip
from app.recognition.sender import fingerprint
from app.recognition.supplier import find_payee, find_supplier
from app.settings import Settings
from app.storage.folders import list_supplier_folders

FIELD_KEYS = ("Datum", "Leistungsdatum", "Rechnungsnummer", "Betrag", "Waehrung")
CSV_COLUMNS = ["Datei", "Link", "Dokument", "Seiten", "Trennsicherheit", "Lieferant", "Lieferant Sicherheit",
               "Lieferant Quelle", "Ordner", "Alternativen", "Zahlungsempfaenger", "Leistungsart",
               "Leistungsart Sicherheit", "Leistungsart Alternativen", "Leistung", "Leistung Sicherheit",
               "Leistung Quelle", "Leistung Alternativen", "Datum", "Leistungsdatum",
               "Rechnungsnummer", "Betrag", "Waehrung", "IBAN", "Pfad", "Fehler"]


# Spalten, die Excel sonst umdeutet ('1-1' -> Datum, '03-2026' -> Datum, lange Nummern -> 1.2E+15)
_EXCEL_TEXT_COLUMNS = ("Seiten", "Rechnungsnummer", "Datum", "Leistungsdatum")


def _excel_text(value) -> str:
    """Als Excel-Formel ="..." schreiben: Excel zeigt den Wert unveraendert als Text."""
    v = str(value or "")
    return f'="{v.replace(chr(34), chr(34) * 2)}"' if v else ""


def _file_cells(pdf: Path) -> dict:
    """Pfad und Excel-Link. HYPERLINK mit nur einem Argument: unabhaengig vom Listentrennzeichen."""
    path = str(pdf.resolve())
    return {"Datei": pdf.name, "Pfad": path, "Link": f'=HYPERLINK("{path}")'}


def collect_pdfs(path: Path, recursive: bool = False) -> list[Path]:
    """Alle PDFs eines Ordners (sortiert). Ordner mit '_' oder '.' am Anfang werden uebersprungen."""
    if path.is_file():
        return [path]
    if not path.is_dir():
        return []
    files = path.rglob("*") if recursive else path.glob("*")
    out = []
    for f in files:
        rel = f.relative_to(path).parts
        if any(p.startswith(("_", ".")) for p in rel[:-1]):
            continue
        if f.is_file() and f.suffix.lower() == ".pdf" and not f.name.startswith("~$"):
            out.append(f)
    return sorted(out, key=lambda p: str(p).lower())


class KiState:
    """KI-Einstellung fuer einen Lauf: 'aus', 'auto' (nur wenn Regeln unsicher) oder 'immer'."""

    def __init__(self, mode: str = "aus"):
        self.mode, self.error, self.calls = mode, "", 0

    @property
    def active(self) -> bool:
        return self.mode != "aus" and not self.error


def _apply_ki(r: dict, main_text: str, categories: dict, settings: Settings, ki: KiState) -> None:
    svc, cat = r["service"], r["category"]
    unsure = svc is None or svc.confidence < 0.6 or cat is None
    if not ki.active or (ki.mode == "auto" and not unsure):
        return
    try:
        ki.calls += 1
        g = suggest_service(main_text, list(categories), r["positions"], settings)
    except OllamaUnavailable as e:
        ki.error = str(e)
        print(f"\nHINWEIS KI: {e} - KI fuer den restlichen Lauf abgeschaltet.")
        return
    if g is None:
        return
    if cat is None and g.category:
        r["category"] = CategoryGuess(g.category, 0.5, ["KI"])
    if svc is None or g.confidence > svc.confidence:
        if svc:
            g.alternatives = [svc.name] + [a for a in svc.alternatives if a != g.name][:2]
        r["service"] = g
    elif g.name not in [svc.name] + svc.alternatives:
        svc.alternatives.insert(0, f"{g.name} (KI)")


def analyze_file(pdf: Path, settings: Settings, known: list[str], categories: dict,
                 use_ocr: bool = True, ki: KiState | None = None) -> tuple[list, list[dict]]:
    """Liefert (Seiten, Dokument-Zeilen). Wirft PdfProblem bei unlesbaren Dateien."""
    pages = read_pdf(pdf, settings, use_ocr=use_ocr)
    rows = []
    by_no = {p.number: p for p in pages}
    for i, seg in enumerate(propose_segments(pages), 1):
        seg_pages = [by_no[n] for n in range(seg.page_from, seg.page_to + 1)]
        texts = [p.text for p in seg_pages]
        text = "\n".join(texts)
        main_text = "\n".join(strip_payment_slip(t) for t in texts)
        fields = extract_all(text, date_text=main_text)
        sup = find_supplier(texts, known)
        cat = find_category(main_text, sup.detected if sup else "", categories)
        r = {
            "seg": seg, "pages": seg_pages, "text": text, "fields": fields, "supplier": sup,
            "payee": find_payee(texts), "category": cat, "ibans": find_ibans(text),
            "slips": [p.number for p in seg_pages if is_payment_slip(p.text)], "nr": i,
            "positions": find_positions(main_text), "service": find_service(main_text, cat, categories,
                                   fields["Datum"].value[:4] if "Datum" in fields else None),
        }
        if ki:
            _apply_ki(r, main_text, categories, settings, ki)
        rows.append(r)
    return pages, rows


def _csv_row(pdf: Path, r: dict) -> dict:
    seg, sup, cat, f = r["seg"], r["supplier"], r["category"], r["fields"]
    row = {
        **_file_cells(pdf), "Dokument": r["nr"], "Seiten": f"{seg.page_from}-{seg.page_to}",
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
        print("\nTrennbewertung je Seitengrenze (ab 0.5 wird getrennt):")
        for page, score, reasons in boundary_scores(pages):
            print(f"  vor Seite {page}: {score:+.2f}  {'TRENNEN' if score >= 0.5 else 'zusammen'}  "
                  f"({'; '.join(reasons) or '-'})")

    for r in rows:
        seg, sup, cat, fields = r["seg"], r["supplier"], r["category"], r["fields"]
        if args.kurz:
            vals = [sup.name if sup else "?", cat.name if cat else "?",
                    r["service"].name if r["service"] else "?"]
            vals += [(fields[k].display or fields[k].value) if k in fields else "-" for k in FIELD_KEYS]
            print(f"  Dok {r['nr']} S.{seg.page_from}-{seg.page_to}: " + "  |  ".join(vals))
            continue
        print(f"\n--- Dokument {r['nr']}: Seiten {seg.page_from}-{seg.page_to} "
              f"(Trennsicherheit {seg.confidence:.0%}: {', '.join(seg.reasons)})")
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
        if args.text:
            print("  Text:\n" + "\n".join("    " + l for l in r["text"].splitlines()[:40]))


def main(argv: list[str] | None = None) -> int:
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
    ap = argparse.ArgumentParser(description="PDFs analysieren (Prototyp)")
    ap.add_argument("pfad", type=Path, help="PDF-Datei oder Ordner mit PDFs")
    ap.add_argument("--rekursiv", action="store_true", help="auch Unterordner durchsuchen")
    ap.add_argument("--kurz", action="store_true", help="eine Zeile pro Dokument")
    ap.add_argument("--csv", type=Path, help="Uebersicht als CSV speichern (fuer Excel, Trennzeichen ;)")
    g = ap.add_mutually_exclusive_group()
    g.add_argument("--ki", action="store_true", help="KI (Ollama) fragen, wenn die Regeln unsicher sind")
    g.add_argument("--ki-immer", action="store_true", help="KI bei jedem Dokument fragen (Vergleich)")
    ap.add_argument("--no-ocr", action="store_true", help="OCR ueberspringen")
    ap.add_argument("--debug", action="store_true", help="Merkmale je Seite anzeigen")
    ap.add_argument("--ablage", type=Path, help="Ablage-Wurzel mit Lieferanten-Ordnern (sonst aus Einstellungen)")
    ap.add_argument("--text", action="store_true", help="erkannten Text ausgeben")
    args = ap.parse_args(argv)

    settings = Settings.load()
    known = list_supplier_folders(args.ablage or settings.target_dir)
    categories = load_categories()
    pdfs = collect_pdfs(args.pfad, args.rekursiv)
    if not pdfs:
        print(f"FEHLER: keine PDF gefunden unter '{args.pfad}'")
        return 2
    print(f"Bekannte Lieferanten-Ordner: {len(known)}" if known else
          "Bekannte Lieferanten-Ordner: keine (mit --ablage PFAD angeben)")
    print(f"Kategorien: {len(categories)} (bearbeitbar in {categories_path()})")
    print(f"PDF-Dateien: {len(pdfs)}")
    ki = KiState("immer" if args.ki_immer else "auto" if args.ki else "aus")
    if ki.mode != "aus":
        print(f"KI: {settings.ollama_model} ({'bei jedem Dokument' if ki.mode == 'immer' else 'nur wenn unsicher'})")

    csv_rows: list[dict] = []
    n_docs = n_err = 0
    for k, pdf in enumerate(pdfs, 1):
        if len(pdfs) > 1:
            print(f"\n[{k}/{len(pdfs)}]", end="")
        try:
            pages, rows = analyze_file(pdf, settings, known, categories, use_ocr=not args.no_ocr, ki=ki)
        except PdfProblem as e:
            n_err += 1
            print(f"\nFEHLER in {pdf.name}: {e}")
            csv_rows.append({**_file_cells(pdf), "Fehler": str(e)})
            continue
        except Exception as e:   # eine kaputte Datei darf den Lauf nicht abbrechen
            n_err += 1
            print(f"\nFEHLER in {pdf.name}: {type(e).__name__}: {e}")
            csv_rows.append({**_file_cells(pdf), "Fehler": f"{type(e).__name__}: {e}"})
            continue
        n_docs += len(rows)
        print_file(pdf, pages, rows, settings, known, args)
        csv_rows += [_csv_row(pdf, r) for r in rows]

    print(f"\n{'=' * 78}\nFertig: {len(pdfs)} Datei(en), {n_docs} Dokument(e), {n_err} Fehler"
          + (f", {ki.calls} KI-Anfrage(n)" if ki.mode != "aus" else ""))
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
