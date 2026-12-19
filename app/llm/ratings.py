"""Bewertungen der KI-Modelle (aus 'KI-Modelle vergleichen') speichern und auswerten.

Gespeichert in <Datenordner>\\ki_bewertungen.jsonl, eine Zeile je Modell und Dokument:

    {"zeit": "2026-12-17T19:40:00", "lauf": "a1b2...", "dokument": "Wertschriftenabrechnung ... .pdf",
     "modell": "qwen3.5:9b", "variante": "Bild", "treffer": 5, "verglichen": 6, "prozent": 83.3,
     "sekunden": 22.5, "note": 4, "felder": {"Lieferant": "anders", "Leistung": "gleich", ...}}

treffer/verglichen: gleiche oder aehnliche Werte gegenueber der (korrigierten) Maske - nur Felder, die dort
gefuellt sind. note: eigene Bewertung 1-5 (optional). Gleiches Modell im gleichen Vergleichslauf wird beim
erneuten Speichern ersetzt, nicht doppelt gezaehlt.

summary(letzte=X): je Modell und Variante der Durchschnitt aus den letzten X Bewertungen.
"""
from __future__ import annotations

import json
import time
from pathlib import Path

FIELDS = ["Empfaenger", "Typ", "Lieferant", "Leistungsart", "Leistung", "Nummer", "Datum", "Leistungsdatum",
          "Betrag", "Waehrung"]
MAX = 5000


def path() -> Path:
    from app.settings import data_dir
    return data_dir() / "ki_bewertungen.jsonl"


def load() -> list[dict]:
    try:
        lines = path().read_text(encoding="utf-8").splitlines()
    except OSError:
        return []
    out = []
    for ln in lines:
        try:
            e = json.loads(ln)
        except ValueError:
            continue
        if isinstance(e, dict) and e.get("modell"):
            out.append(e)
    return out


def _save(items: list[dict]) -> None:
    p = path()
    p.parent.mkdir(parents=True, exist_ok=True)
    tmp = p.with_suffix(".tmp")
    tmp.write_text("".join(json.dumps(e, ensure_ascii=False) + "\n" for e in items[-MAX:]), encoding="utf-8")
    from app.fsutil import replace
    replace(tmp, p)


def make(run: str, document: str, model: str, variant: str, fields: dict[str, str], seconds: float | None,
         note: int | None = None) -> dict:
    """Eine Bewertung bauen. fields: {Feld: 'gleich'|'aehnlich'|'anders'|'leer'} (nur verglichene Felder)."""
    hits = sum(v in ("gleich", "aehnlich") for v in fields.values())
    n = len(fields)
    return {"zeit": time.strftime("%Y-%m-%dT%H:%M:%S"), "lauf": run, "dokument": document, "modell": model,
            "variante": variant, "treffer": hits, "verglichen": n,
            "prozent": round(100.0 * hits / n, 1) if n else None,
            "sekunden": round(seconds, 1) if seconds is not None else None,
            "note": note if note in (1, 2, 3, 4, 5) else None, "felder": dict(fields)}


def add(entries: list[dict]) -> int:
    """Bewertungen speichern (gleicher Lauf + Modell + Variante: ersetzt). Liefert die Anzahl."""
    keys = {(e["lauf"], e["modell"], e["variante"]) for e in entries}
    items = [e for e in load() if (e.get("lauf"), e.get("modell"), e.get("variante")) not in keys]
    items += entries
    _save(items)
    return len(entries)


def clear(model: str = "") -> int:
    items = load()
    keep = [e for e in items if model and e.get("modell") != model]
    if keep:
        _save(keep)
    else:
        try:
            path().unlink()
        except OSError:
            pass
    return len(items) - len(keep)


def _avg(values: list) -> float | None:
    vals = [v for v in values if isinstance(v, (int, float))]
    return round(sum(vals) / len(vals), 1) if vals else None


def summary(last: int = 0, items: list[dict] | None = None) -> list[dict]:
    """Je (Modell, Variante): Durchschnitt aus den letzten `last` Bewertungen (0 = alle), beste zuerst.

    Liefert {"modell", "variante", "anzahl", "prozent", "note", "sekunden", "felder": {Feld: % richtig},
    "von", "bis"}.
    """
    groups: dict[tuple[str, str], list[dict]] = {}
    for e in items if items is not None else load():
        groups.setdefault((e["modell"], e.get("variante", "")), []).append(e)
    out = []
    for (model, variant), es in groups.items():
        es = sorted(es, key=lambda e: e.get("zeit", ""))
        if last > 0:
            es = es[-last:]
        fields = {}
        for f in FIELDS:
            vals = [e["felder"][f] for e in es if f in (e.get("felder") or {})]
            if vals:
                fields[f] = round(100.0 * sum(v in ("gleich", "aehnlich") for v in vals) / len(vals))
        hits, n = sum(e.get("treffer", 0) for e in es), sum(e.get("verglichen", 0) for e in es)
        out.append({"modell": model, "variante": variant, "anzahl": len(es),
                    "prozent": round(100.0 * hits / n, 1) if n else None,
                    "note": _avg([e.get("note") for e in es]), "sekunden": _avg([e.get("sekunden") for e in es]),
                    "felder": fields, "von": es[0].get("zeit", "")[:10], "bis": es[-1].get("zeit", "")[:10]})
    out.sort(key=lambda r: (-(r["prozent"] or 0), -(r["note"] or 0), r["sekunden"] or 9e9))
    return out


def format_table(rows: list[dict]) -> str:
    """Auswertung als Text (Kommandozeile)."""
    if not rows:
        return "Noch keine Bewertungen (KI > KI-Modelle vergleichen > Bewertung speichern)."
    head = f"{'Modell':28s} {'Var.':5s} {'Anz.':>4s} {'Treffer':>8s} {'Note':>5s} {'Sek.':>6s}  " + \
        " ".join(f"{f[:8]:>8s}" for f in FIELDS)
    lines = [head, "-" * len(head)]
    for r in rows:
        pct = f"{r['prozent']:.1f}%" if r["prozent"] is not None else "-"
        lines.append(f"{r['modell'][:28]:28s} {r['variante'][:5]:5s} {r['anzahl']:>4d} {pct:>8s} "
                     f"{(str(r['note']) if r['note'] is not None else '-'):>5s} "
                     f"{(str(r['sekunden']) if r['sekunden'] is not None else '-'):>6s}  "
                     + " ".join(f"{(str(r['felder'][f]) + '%') if f in r['felder'] else '-':>8s}" for f in FIELDS))
    return "\n".join(lines)
