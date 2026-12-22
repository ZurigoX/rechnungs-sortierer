"""KI-Modelle an eigenen Dokumenten vergleichen - ohne Sollwerte.

    python -m app.kivergleich "C:\\Temp\\rechnung.pdf" --modelle qwen2.5:7b+qwen2.5vl:7b qwen3.5:9b qwen3.5:4b

Fuer jedes Dokument (auch mehrere Dateien oder ein ganzer Ordner) wird jedes Modell gefragt; danach steht eine
Tabelle: was die Regeln erkannt haben und was jedes Modell sagt, mit Sicherheit und Dauer.

Modell-Angabe: 'text+bild' (Textmodell und Bildmodell), oder nur ein Name - dann wird dasselbe Modell fuer
beides verwendet (Modelle, die Text und Bild verstehen, wie qwen3.5 oder qwen3-vl). Mit --ohne-bild wird
nur Text geschickt; mit --varianten beides wird jedes Modell mit und ohne Seitenbild gefragt (zeigt, was das
Modell allein aus Text und Seitenaufbau schliesst). Die Einstellungen der App bleiben unveraendert.
Gleiches in der Oberflaeche: Menue KI > KI-Modelle vergleichen...

Ein Modell, das nur Text versteht (z. B. qwen2.5:7b), immer mit einem Bildmodell kombinieren
(qwen2.5:7b+qwen2.5vl:7b) oder --ohne-bild verwenden.
"""
from __future__ import annotations

import argparse
import copy
import difflib
import sys
import time
from pathlib import Path

FIELDS = ["Typ", "Lieferant", "Leistung", "Zusatz", "Kategorie", "Nummer", "Datum", "Leistungsdatum", "Betrag",
          "Waehrung", "Sicherheit", "Sekunden"]


def collect(paths: list[Path]) -> tuple[list[Path], list[str]]:
    """Dateien sammeln; fuer nicht gefundene Pfade einen Hinweis mit aehnlichen Dateinamen."""
    from app import formats
    files, problems = [], []
    for p in paths:
        if p.is_dir():
            files += sorted(f for f in p.rglob("*") if f.is_file() and formats.is_supported(f))
        elif p.is_file():
            files.append(p)
        else:
            msg = f"nicht gefunden: {p}"
            if p.parent.is_dir():
                names = [f.name for f in p.parent.iterdir() if f.is_file()]
                close = difflib.get_close_matches(p.name, names, n=3, cutoff=0.5)
                msg += ("\n   aehnliche Dateien im Ordner: " + ", ".join(close)) if close else \
                       f"\n   ({len(names)} Dateien im Ordner, keine aehnliche)"
            else:
                msg += f"\n   Ordner gibt es nicht: {p.parent}"
            problems.append(msg)
    return files, problems


def parse_model(spec: str, without_image: bool) -> tuple[str, str]:
    text, _, image = spec.partition("+")
    return text.strip(), ("" if without_image else (image.strip() or text.strip()))


def rule_values(r: dict) -> dict:
    f = r["fields"]
    get = lambda k: f[k].value if k in f else ""                    # noqa: E731
    return {"Typ": r["doctype"].name if r["doctype"] else "", "Lieferant": r["supplier"].name if r["supplier"] else "",
            "Leistung": r["service"].name if r["service"] else "",
            "Kategorie": r["category"].name if r["category"] else "",
            "Nummer": get("Dokumentnummer"), "Datum": get("Datum"), "Betrag": get("Betrag"),
            "Leistungsdatum": get("Leistungsdatum"), "Waehrung": get("Waehrung"),
            "Sicherheit": "", "Sekunden": ""}


def ask(model: tuple[str, str], r: dict, pdf: Path, settings, known: list[str], categories: dict,
        doctypes: dict, use_ocr: bool) -> dict:
    """Ein Modell zu einem Dokument fragen; Fehler stehen in der Spalte 'Typ'."""
    from app import cli
    from app.llm import ollama
    from app.llm.ollama import OllamaUnavailable, suggest_service
    from app.recognition.pagelayout import describe
    st = copy.copy(settings)
    st.ollama_model, st.ollama_vision_model = model
    first = r["seg"].page_from
    try:
        layout = describe(cli.page_layout(pdf, first, settings, use_ocr))
    except Exception:
        layout = ""
    images = []
    if st.ollama_vision_model:
        try:
            images = [cli._page_image(pdf, first, st)]
        except Exception:
            images = []
    t0 = time.time()
    try:
        g = suggest_service(r["text"], list(categories), r["positions"], st, list(doctypes), images=images,
                            known=known, layout=layout)
    except OllamaUnavailable as e:
        return {"Typ": "FEHLER - siehe unten", "Sekunden": f"{time.time() - t0:.0f}", "_problem": str(e)}
    secs = f"{time.time() - t0:.1f}"
    if g is None:
        return {"Typ": "(keine Antwort - siehe unten)", "Sekunden": secs,
                "_problem": ollama.last_problem or "unbekannter Grund"}
    return {"Typ": g.doctype or "", "Lieferant": g.supplier or "", "Leistung": g.name or "",
            "Kategorie": g.category or "", "Nummer": g.number, "Datum": g.date, "Betrag": g.amount,
            "Zusatz": g.extra, "Leistungsdatum": g.service_date, "Waehrung": g.currency,
            "Sicherheit": f"{g.confidence:.2f}", "Sekunden": secs + (" (Bild)" if g.via_image else "")}


def table(cols: list[tuple[str, dict]], width: int = 28) -> str:
    head = f"{'':11s}" + "".join(f"| {n[:width]:{width}s} " for n, _ in cols)
    lines = [head, "-" * len(head)]
    for f in FIELDS:
        lines.append(f"{f:11s}" + "".join(f"| {str(v.get(f, ''))[:width]:{width}s} " for _, v in cols))
    return "\n".join(lines)


def main(argv: list[str] | None = None) -> int:
    from app import cli
    from app.recognition.category import load_categories
    from app.recognition.doctype import load_doctypes
    from app.settings import Settings
    from app.storage.folders import list_supplier_folders
    ap = argparse.ArgumentParser(prog="python -m app.kivergleich", description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("dateien", nargs="*", type=Path, help="PDFs/Dateien oder Ordner")
    ap.add_argument("--modelle", nargs="+", help="z. B. qwen2.5:7b+qwen2.5vl:7b qwen3.5:9b")
    ap.add_argument("--auswertung", action="store_true",
                    help="gespeicherte Bewertungen zeigen (aus 'KI-Modelle vergleichen' in der Oberflaeche)")
    ap.add_argument("--letzte", type=int, default=0, help="mit --auswertung: Durchschnitt der letzten X je Modell")
    ap.add_argument("--ohne-bild", action="store_true", help="nur Text schicken (kein Seitenbild)")
    ap.add_argument("--varianten", choices=["bild", "text", "beides"], default="bild",
                    help="bild = mit Seitenbild (Standard), text = nur Text, beides = jedes Modell zweimal")
    ap.add_argument("--ablage", type=Path, help="Ablage-Wurzel (bekannte Lieferanten); sonst aus den Einstellungen")
    ap.add_argument("--breite", type=int, default=28, help="Spaltenbreite der Tabelle")
    ap.add_argument("--zeitlimit", type=int, default=300,
                    help="Sekunden pro Anfrage (Standard 300; das erste Laden eines Modells dauert)")
    ap.add_argument("--no-ocr", action="store_true")
    args = ap.parse_args(argv)
    if args.auswertung:
        from app.llm.ratings import format_table, summary
        print(("Durchschnitt der letzten %d Bewertungen je Modell\n" % args.letzte if args.letzte else
               "Alle Bewertungen\n") + format_table(summary(args.letzte)))
        return 0
    if not args.dateien or not args.modelle:
        ap.error("Dateien und --modelle angeben (oder --auswertung)")
    files, problems = collect(args.dateien)
    for p in problems:
        print("FEHLER " + p)
    if not files:
        return 2
    settings = Settings.load()
    settings.ollama_timeout = max(settings.ollama_timeout, args.zeitlimit)
    known = list_supplier_folders(args.ablage or settings.target_dir)
    categories, doctypes = load_categories(), load_doctypes()
    variant = "text" if args.ohne_bild else args.varianten
    jobs = []                                         # (Spaltenname, (Textmodell, Bildmodell))
    for spec in args.modelle:
        text_model, image_model = parse_model(spec, False)
        if variant in ("bild", "beides") and image_model:
            jobs.append((spec + (" (Bild)" if variant == "beides" else ""), (text_model, image_model)))
        if variant in ("text", "beides"):
            jobs.append((spec + (" (Text)" if variant == "beides" else ""), (text_model, "")))
    totals = {name: 0.0 for name, _ in jobs}
    for pdf in files:
        try:
            _, rows = cli.analyze_file(pdf, settings, known, categories, use_ocr=not args.no_ocr, doctypes=doctypes)
        except Exception as e:
            print(f"\nFEHLER {pdf.name}: {e}")
            continue
        for r in rows:
            seg = r["seg"]
            print(f"\n=== {pdf.name}  (Seiten {seg.page_from}-{seg.page_to})")
            cols = [("Regeln (ohne KI)", rule_values(r))]
            for spec, m in jobs:
                print(f"   frage {spec} ...", end="", flush=True)
                v = ask(m, r, pdf, settings, known, categories, doctypes, not args.no_ocr)
                print(f" {v.get('Sekunden', '')} s")
                try:
                    totals[spec] += float(str(v.get("Sekunden", "0")).split()[0])
                except ValueError:
                    pass
                cols.append((spec, v))
            print(table(cols, args.breite))
            for name, v in cols:
                if v.get("_problem"):
                    print(f"   {name}: {v['_problem']}")
    if len(files) > 1 or len(jobs) > 1:
        print("\nGesamtdauer: " + ", ".join(f"{k} {v:.0f} s" for k, v in totals.items()))
    return 0


if __name__ == "__main__":
    sys.exit(main())
