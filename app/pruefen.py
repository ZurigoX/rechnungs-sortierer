"""Erkennung gegen eine korrigierte CSV pruefen (Sollwerte).

Ablauf:
  1. python -m app.cli ORDNER --csv soll.csv           (Uebersicht erzeugen)
  2. soll.csv in Excel oeffnen, FALSCHE Werte korrigieren, speichern
     - unveraenderte Werte gelten als richtig
     - leere Zelle = Feld soll leer sein
     - *  = egal, wird nicht geprueft
     - a|b = beide Werte gelten als richtig (z. B. 'TCS|Touring club schweiz')
     - stimmt die Aufteilung nicht: in 'Seiten' die richtigen Seiten eintragen (z. B. 1-2),
       fuer zusammengehoerende Zeilen eine Zeile loeschen bzw. fuer fehlende eine Zeile kopieren
  3. python -m app.pruefen soll.csv [--pdf-ordner ORDNER] [--ablage ABLAGE] [--bericht fehler.csv]

Ausgabe: Trefferquote je Feld, Liste der Abweichungen, Vergleich mit dem letzten Pruefungslauf.
"""
from __future__ import annotations

import argparse
import csv
import json
import re
import sys
from collections import defaultdict
from datetime import datetime
from pathlib import Path

from app.recognition.fields import dates_in_line, parse_amount
from app.recognition.supplier import _norm

FIELDS = ["Seiten", "Dokumenttyp", "Lieferant", "Leistungsart", "Leistung", "Datum", "Leistungsdatum",
          "Dokumentnummer", "Betrag", "Waehrung", "Zielordner", "Zielpfad"]
# Spalte mit der Begruendung/Quelle der Erkennung (fuer den Fehlerbericht)
HINT = {"Lieferant": "Lieferant Quelle", "Leistung": "Leistung Quelle", "Dokumentnummer": "Nummer Quelle",
        "Dokumenttyp": "Dokumenttyp Alternativen", "Leistungsart": "Leistungsart Alternativen"}
SKIP = "*"


# ------------------------------------------------------------------ CSV lesen
def read_csv(path: Path) -> list[dict]:
    """CSV lesen, egal ob Excel sie als UTF-8 oder ANSI gespeichert hat, mit ; oder , getrennt."""
    raw = path.read_bytes()
    for enc in ("utf-8-sig", "cp1252", "latin-1"):
        try:
            text = raw.decode(enc)
            break
        except UnicodeDecodeError:
            continue
    first = text.splitlines()[0] if text else ""
    delim = ";" if first.count(";") >= first.count(",") else ","
    rows = list(csv.DictReader(text.splitlines(), delimiter=delim))
    return [{(k or "").strip(): _unwrap(v) for k, v in r.items()} for r in rows]


def _unwrap(v) -> str:
    """'="1-1"' -> '1-1' (so schreibt die CLI Textspalten fuer Excel)."""
    v = "" if v is None else str(v).strip()
    m = re.fullmatch(r'="(.*)"', v)
    return m.group(1).replace('""', '"') if m else v


# ------------------------------------------------------------------ Vergleich
def _date_key(v: str) -> str:
    """'2026.12.01', '01.12.2026', '2026-12-01' und Zeitraeume vergleichbar machen."""
    v = v.strip()
    m = re.fullmatch(r"(\d{4})[.\-/](\d{2})[.\-/](\d{2})", v)
    if m:
        return "-".join(m.groups())
    parts = re.split(r"\s*(?:/|–|—|\s-\s|(?<=\d{2})-(?=\d{4}[.\-]))\s*", v)
    if len(parts) == 2 and all(parts):
        return "/".join(_date_key(p) for p in parts)
    d = dates_in_line(v)
    if len(d) == 1:
        return d[0][1]
    if len(d) == 2:
        return f"{d[0][1]}/{d[1][1]}"
    return v.lower()


def same(field: str, expected: str, actual: str) -> bool:
    if "|" in (expected or "") and field != "Seiten":
        return any(_same_one(field, alt, actual) for alt in expected.split("|"))
    return _same_one(field, expected, actual)


def _same_one(field: str, expected: str, actual: str) -> bool:
    e, a = (expected or "").strip(), (actual or "").strip()
    if e == a:
        return True
    if not e or not a:
        return False
    if field == "Betrag":
        x, y = parse_amount(e.replace(" ", "")), parse_amount(a.replace(" ", ""))
        return x is not None and x == y
    if field in ("Datum", "Leistungsdatum"):
        return _date_key(e) == _date_key(a)
    if field == "Lieferant":
        return _norm(e) == _norm(a)
    if field in ("Zielpfad", "Zielordner"):
        return e.replace("/", "\\").lower() == a.replace("/", "\\").lower()
    return re.sub(r"\s+", " ", e).lower() == re.sub(r"\s+", " ", a).lower()


# ------------------------------------------------------------------ PDFs finden und neu erkennen
def find_pdf(row: dict, pdf_dir: Path | None, index: dict[str, list[Path]]) -> Path | None:
    p = Path(row.get("Pfad", "")) if row.get("Pfad") else None
    if p and p.exists():
        return p
    hits = index.get(row.get("Datei", "").lower(), [])
    return hits[0] if hits else None


def analyze(pdf: Path, settings, known, categories, doctypes, planner, use_ocr: bool, ki) -> list[dict]:
    from app.cli import _csv_row, analyze_file
    _, rows = analyze_file(pdf, settings, known, categories, use_ocr=use_ocr, ki=ki,
                           doctypes=doctypes, planner=planner)
    return [{k: _unwrap(v) for k, v in _csv_row(pdf, r).items()} for r in rows]


def compare(expected_rows: list[dict], pdf_dir: Path | None, ablage: Path | None, use_ocr: bool = True,
            ki_mode: str = "aus", models: dict | None = None) -> dict:
    """models: Einstellungen nur fuer diesen Lauf, z. B. {"ollama_model": "qwen3.5:4b"} (Modellvergleich)."""
    from app.cli import KiState
    from app.recognition.category import load_categories
    from app.recognition.doctype import load_doctypes
    from app.settings import Settings
    from app.storage.folders import list_supplier_folders, load_supplier_settings
    from app.storage.naming import NamePlanner

    settings = Settings.load()
    for k, v in (models or {}).items():
        if v is not None:
            setattr(settings, k, v)
    root = ablage or (Path(settings.target_dir) if settings.target_dir else None)
    known = list_supplier_folders(root)
    categories, doctypes = load_categories(), load_doctypes()
    planner = NamePlanner(root, settings.typ_unterordner,
                          sorted({s.get("ordner") or n for n, s in doctypes.items()}), load_supplier_settings())
    ki = KiState(ki_mode)
    index: dict[str, list[Path]] = defaultdict(list)
    if pdf_dir and pdf_dir.is_dir():
        for f in pdf_dir.rglob("*"):
            if f.suffix.lower() == ".pdf":
                index[f.name.lower()].append(f)

    by_file: dict[str, list[dict]] = defaultdict(list)
    for r in expected_rows:
        if r.get("Datei"):
            by_file[r["Datei"]].append(r)

    stats = {f: [0, 0] for f in FIELDS}          # [richtig, geprueft]
    diffs: list[dict] = []
    missing: list[str] = []
    for name, exp in by_file.items():
        pdf = find_pdf(exp[0], pdf_dir, index)
        if not pdf:
            missing.append(name)
            continue
        try:
            act = analyze(pdf, settings, known, categories, doctypes, planner, use_ocr, ki)
        except Exception as e:
            diffs.append({"Datei": name, "Seiten": "", "Feld": "Fehler", "Erwartet": "",
                          "Erkannt": f"{type(e).__name__}: {e}", "Hinweis": ""})
            continue
        act_by_pages = {a["Seiten"]: a for a in act}
        # Aufteilung: stimmen die Seitenbereiche?
        exp_pages = [e.get("Seiten", "") for e in exp if e.get("Seiten", "") != SKIP]
        stats["Seiten"][1] += 1
        if sorted(exp_pages) == sorted(act_by_pages):
            stats["Seiten"][0] += 1
        else:
            diffs.append({"Datei": name, "Seiten": "", "Feld": "Seiten (Aufteilung)",
                          "Erwartet": ", ".join(exp_pages), "Erkannt": ", ".join(act_by_pages), "Hinweis": ""})
        for e in exp:
            a = act_by_pages.get(e.get("Seiten", ""))
            if a is None:
                continue                         # Dokument wurde anders aufgeteilt: Felder nicht vergleichbar
            for f in FIELDS[1:]:
                if f not in e or e[f] == SKIP:
                    continue
                stats[f][1] += 1
                if same(f, e[f], a.get(f, "")):
                    stats[f][0] += 1
                else:
                    diffs.append({"Datei": name, "Seiten": e.get("Seiten", ""), "Feld": f, "Erwartet": e[f],
                                  "Erkannt": a.get(f, ""), "Hinweis": a.get(HINT.get(f, ""), "")})
    return {"stats": stats, "diffs": diffs, "missing": missing, "files": len(by_file), "ki": ki}


# ------------------------------------------------------------------ Ausgabe
def _history_path() -> Path:
    from app.settings import data_dir
    return data_dir() / "pruefung_verlauf.json"


def print_report(res: dict, soll: Path, save_history: bool = True) -> None:
    stats = res["stats"]
    hist_path = _history_path()
    try:
        history = json.loads(hist_path.read_text(encoding="utf-8")) if hist_path.exists() else []
    except ValueError:
        history = []
    prev = next((h for h in reversed(history) if h.get("soll") == str(soll)), None)

    print(f"\nGepruefte Dateien: {res['files'] - len(res['missing'])} von {res['files']}")
    if res["missing"]:
        print(f"PDF nicht gefunden ({len(res['missing'])}): {', '.join(res['missing'][:10])}"
              + (" ..." if len(res["missing"]) > 10 else "") + "   -> --pdf-ordner angeben")
    print(f"\n{'Feld':22s} {'richtig':>8s} {'geprueft':>9s} {'Quote':>7s}  {'vorher':>7s}")
    total = [0, 0]
    now = {}
    for f, (ok, n) in stats.items():
        if not n:
            continue
        total[0] += ok
        total[1] += n
        q = ok / n
        now[f] = q
        before = f"{prev['quoten'][f]:.0%}" if prev and f in prev.get("quoten", {}) else "-"
        print(f"{f:22s} {ok:8d} {n:9d} {q:7.0%}  {before:>7s}")
    if total[1]:
        print(f"{'GESAMT':22s} {total[0]:8d} {total[1]:9d} {total[0] / total[1]:7.0%}")

    if res["diffs"]:
        print(f"\nAbweichungen ({len(res['diffs'])}):")
        for d in res["diffs"]:
            hint = f"   [{d['Hinweis']}]" if d["Hinweis"] else ""
            print(f"  {d['Datei']} S.{d['Seiten'] or '-'}  {d['Feld']}:\n"
                  f"      erwartet: {d['Erwartet'] or '(leer)'}\n      erkannt:  {d['Erkannt'] or '(leer)'}{hint}")
    else:
        print("\nKeine Abweichungen.")
    if save_history and total[1]:
        history.append({"zeit": datetime.now().isoformat(timespec="seconds"), "soll": str(soll), "quoten": now})
        hist_path.write_text(json.dumps(history[-50:], indent=1, ensure_ascii=False), encoding="utf-8")


def main(argv: list[str] | None = None) -> int:
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
    ap = argparse.ArgumentParser(description="Erkennung gegen korrigierte CSV pruefen")
    ap.add_argument("soll", type=Path, help="korrigierte CSV (aus python -m app.cli ... --csv)")
    ap.add_argument("--pdf-ordner", type=Path, help="Ordner mit den PDFs (falls der Pfad in der CSV nicht stimmt)")
    ap.add_argument("--ablage", type=Path, help="Ablage-Wurzel (fuer Lieferanten-Ordner und Zielpfad)")
    ap.add_argument("--bericht", type=Path, help="Abweichungen als CSV speichern")
    ap.add_argument("--nur", nargs="+", choices=FIELDS, help="nur diese Felder pruefen")
    ap.add_argument("--ki", action="store_true", help="mit KI (Ollama) wie bei python -m app.cli --ki")
    ap.add_argument("--ki-immer", action="store_true", help="KI bei jedem Dokument fragen (fuer Modellvergleich)")
    ap.add_argument("--modell", help="Textmodell nur fuer diesen Lauf, z. B. qwen3.5:9b")
    ap.add_argument("--bildmodell", help="Bildmodell nur fuer diesen Lauf, z. B. qwen3-vl:4b-instruct "
                                         "('-' = ohne Bildmodell)")
    ap.add_argument("--no-ocr", action="store_true")
    args = ap.parse_args(argv)
    if args.soll.suffix.lower() != ".csv":
        print(f"FEHLER: app.pruefen braucht eine Sollwerte-Datei (.csv), nicht {args.soll.name}.\n"
              f"Modelle an einzelnen Dokumenten vergleichen (ohne Sollwerte):\n"
              f'   python -m app.kivergleich "{args.soll}" --modelle qwen2.5:7b+qwen2.5vl:7b qwen3.5:9b')
        return 2
    if not args.soll.exists():
        print(f"FEHLER: {args.soll} nicht gefunden")
        return 2
    rows = read_csv(args.soll)
    if args.nur:
        rows = [{k: (v if k in args.nur or k not in FIELDS else SKIP) for k, v in r.items()} for r in rows]
    import time
    models = {"ollama_model": args.modell,
              "ollama_vision_model": ("" if args.bildmodell == "-" else args.bildmodell)}
    mode = "immer" if args.ki_immer else ("auto" if args.ki or args.modell or args.bildmodell else "aus")
    t0 = time.time()
    res = compare(rows, args.pdf_ordner, args.ablage, use_ocr=not args.no_ocr, ki_mode=mode, models=models)
    print_report(res, args.soll.resolve())
    if mode != "aus":
        ki = res.get("ki")
        print(f"\nKI: Textmodell {args.modell or '(Einstellung)'}, Bildmodell "
              f"{args.bildmodell or '(Einstellung)'} - {ki.calls if ki else '?'} Anfragen, "
              f"{time.time() - t0:.0f} s" + (f" - {ki.error}" if ki and ki.error else ""))
    if args.bericht:
        with open(args.bericht, "w", newline="", encoding="utf-8-sig") as fh:
            w = csv.DictWriter(fh, fieldnames=["Datei", "Seiten", "Feld", "Erwartet", "Erkannt", "Hinweis"],
                               delimiter=";")
            w.writeheader()
            w.writerows(res["diffs"])
        print(f"\nBericht gespeichert: {args.bericht}")
    return 1 if res["diffs"] else 0


if __name__ == "__main__":
    raise SystemExit(main())
