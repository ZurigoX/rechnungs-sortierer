"""Prototyp ohne Oberflaeche:  python -m app.cli datei.pdf [--no-ocr] [--text]"""
from __future__ import annotations

import argparse
import sys
from pathlib import Path

from app.pdf.reader import PdfProblem, read_pdf
from app.pdf.splitter import page_of, propose_segments
from app.recognition.fields import extract_all, find_ibans
from app.recognition.fields import find_invoice_number
from app.recognition.pagetypes import is_payment_slip, is_payment_slip_only, strip_payment_slip
from app.recognition.sender import fingerprint
from app.recognition.supplier import find_payee, find_supplier
from app.settings import Settings
from app.storage.folders import list_supplier_folders


def main(argv: list[str] | None = None) -> int:
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
    ap = argparse.ArgumentParser(description="PDF analysieren (Prototyp)")
    ap.add_argument("pdf", type=Path)
    ap.add_argument("--no-ocr", action="store_true", help="OCR ueberspringen")
    ap.add_argument("--debug", action="store_true", help="Merkmale je Seite anzeigen")
    ap.add_argument("--ablage", type=Path, help="Ablage-Wurzel mit Lieferanten-Ordnern (sonst aus Einstellungen)")
    ap.add_argument("--text", action="store_true", help="erkannten Text ausgeben")
    args = ap.parse_args(argv)

    settings = Settings.load()
    known = list_supplier_folders(args.ablage or settings.target_dir)
    print(f"Bekannte Lieferanten-Ordner: {len(known)}" if known else
          "Bekannte Lieferanten-Ordner: keine (mit --ablage PFAD angeben)")
    try:
        pages = read_pdf(args.pdf, settings, use_ocr=not args.no_ocr)
    except PdfProblem as e:
        print(f"FEHLER: {e}")
        return 2

    print(f"Datei: {args.pdf.name}  |  Seiten: {len(pages)}")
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

    segments = propose_segments(pages)
    print(f"\nVorgeschlagene Dokumente: {len(segments)}")
    by_no = {p.number: p for p in pages}
    for i, seg in enumerate(segments, 1):
        seg_pages = [by_no[n] for n in range(seg.page_from, seg.page_to + 1)]
        text = "\n".join(p.text for p in seg_pages)
        slips = [p.number for p in seg_pages if is_payment_slip(p.text)]
        main_text = "\n".join(strip_payment_slip(p.text) for p in seg_pages)
        print(f"\n--- Dokument {i}: Seiten {seg.page_from}-{seg.page_to} "
              f"(Trennsicherheit {seg.confidence:.0%}: {', '.join(seg.reasons)})")
        if slips:
            print(f"  Zahlschein auf Seite: {', '.join(map(str, slips))} (Teil ab Zahlschein wird fuers Datum ignoriert)")
        fields = extract_all(text, date_text=main_text)
        sup = find_supplier([p.text for p in seg_pages], known)
        if sup:
            where = (f"-> Ordner '{sup.folder}'" if sup.folder else
                     ("-> kein passender Ordner (neuer Lieferant?)" if known else ""))
            print(f"  {'Lieferant/Ersteller':19s}: {sup.name}  (Sicherheit {sup.confidence:.0%}, "
                  f"via {sup.source}) {where}")
            if sup.alternatives:
                print(f"  {'  Alternativen':19s}: {' | '.join(sup.alternatives)}")
        else:
            print(f"  {'Lieferant/Ersteller':19s}: nicht gefunden")
        payee = find_payee([p.text for p in seg_pages])
        if payee:
            print(f"  {'Zahlungsempfaenger':19s}: {payee}  (via QR-Zahlschein)")
        for key in ("Datum", "Leistungsdatum", "Rechnungsnummer", "Betrag", "Waehrung"):
            f = fields.get(key)
            print(f"  {key:19s}: " + (f"{f.display or f.value}  (Sicherheit {f.confidence:.0%}, via '{f.hint}')"
                                        if f else "nicht gefunden"))
        ibans = find_ibans(text)
        if ibans:
            print(f"  IBAN               : {', '.join(ibans)}")
        if args.text:
            print("  Text:\n" + "\n".join("    " + l for l in text.splitlines()[:40]))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
