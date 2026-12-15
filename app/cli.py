"""Prototyp ohne Oberflaeche:  python -m app.cli datei.pdf [--no-ocr] [--text]"""
from __future__ import annotations

import argparse
import sys
from pathlib import Path

from app.pdf.reader import PdfProblem, read_pdf
from app.pdf.splitter import propose_segments
from app.recognition.fields import extract_all, find_ibans
from app.recognition.pagetypes import is_payment_slip
from app.settings import Settings


def main(argv: list[str] | None = None) -> int:
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
    ap = argparse.ArgumentParser(description="PDF analysieren (Prototyp)")
    ap.add_argument("pdf", type=Path)
    ap.add_argument("--no-ocr", action="store_true", help="OCR ueberspringen")
    ap.add_argument("--text", action="store_true", help="erkannten Text ausgeben")
    args = ap.parse_args(argv)

    settings = Settings.load()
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

    segments = propose_segments(pages)
    print(f"\nVorgeschlagene Dokumente: {len(segments)}")
    by_no = {p.number: p for p in pages}
    for i, seg in enumerate(segments, 1):
        seg_pages = [by_no[n] for n in range(seg.page_from, seg.page_to + 1)]
        text = "\n".join(p.text for p in seg_pages)
        slips = [p.number for p in seg_pages if is_payment_slip(p.text)]
        main_text = "\n".join(p.text for p in seg_pages if p.number not in slips) or text
        print(f"\n--- Dokument {i}: Seiten {seg.page_from}-{seg.page_to} "
              f"(Trennsicherheit {seg.confidence:.0%}: {', '.join(seg.reasons)})")
        if slips:
            print(f"  Zahlschein-Seiten: {', '.join(map(str, slips))} (nicht fuers Datum genutzt)")
        fields = extract_all(text, date_text=main_text)
        for key in ("Datum", "Rechnungsnummer", "Betrag", "Waehrung"):
            f = fields.get(key)
            print(f"  {key:16s}: " + (f"{f.display or f.value}  (Sicherheit {f.confidence:.0%}, via '{f.hint}')"
                                        if f else "nicht gefunden"))
        ibans = find_ibans(text)
        if ibans:
            print(f"  IBAN             : {', '.join(ibans)}")
        if args.text:
            print("  Text:\n" + "\n".join("    " + l for l in text.splitlines()[:40]))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
