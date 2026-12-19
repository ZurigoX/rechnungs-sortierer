"""Aus Korrekturen lernen - fuer die KI.

Jedes abgelegte oder mit 'Korrekturen lernen' bestaetigte Dokument wird als Beispiel gemerkt
(%APPDATA%\\rechnungs-sortierer\\ki_beispiele.jsonl: Textanfang und richtige Werte). Bei einer neuen
KI-Anfrage werden die aehnlichsten Beispiele (gleicher Lieferant, aehnlicher Text) mitgeschickt
("Few-Shot"). So passt sich die KI an die eigenen Dokumente und Namen an - ohne das Modell neu zu
trainieren, sofort und ohne Grafikkarte.

Fuer echtes Nachtrainieren (Feinabstimmung, z. B. LoRA mit Unsloth auf einer Grafikkarte) laesst sich alles
als Trainingsdaten exportieren (export_training).
"""
from __future__ import annotations

import hashlib
import json
from pathlib import Path

MAX_EXAMPLES = 1000
TEXT_LEN = 1500
KEYS = ("Typ", "Lieferant", "Leistungsart", "Leistung", "Zusatz", "Nummer", "Datum", "Leistungsdatum", "Betrag",
        "Waehrung")


def path() -> Path:
    from app.settings import data_dir
    return data_dir() / "ki_beispiele.jsonl"


def load() -> list[dict]:
    try:
        lines = path().read_text(encoding="utf-8").splitlines()
    except OSError:
        return []
    out = []
    for ln in lines:
        try:
            out.append(json.loads(ln))
        except ValueError:
            continue
    return out


def _save(items: list[dict]) -> None:
    p = path()
    tmp = p.with_suffix(".tmp")
    tmp.write_text("".join(json.dumps(e, ensure_ascii=False) + "\n" for e in items[-MAX_EXAMPLES:]),
                   encoding="utf-8")
    from app.fsutil import replace
    replace(tmp, p)


def add(text: str, values: dict, detected: dict | None = None) -> bool:
    """Beispiel merken (gleicher Text: ersetzt). True = gespeichert.

    detected: was die Regeln erkannt hatten; abweichende Werte werden als 'erkannt' mitgespeichert
    (daraus schlaegt app.recognition.negatives Gegenwoerter vor).
    """
    text = " ".join((text or "").split())[:TEXT_LEN]
    werte = {k: values.get(k, "") for k in KEYS if values.get(k)}
    if len(text) < 30 or not werte.get("Lieferant"):
        return False
    key = hashlib.sha1(text.encode("utf-8")).hexdigest()[:16]
    items = [e for e in load() if e.get("id") != key]
    entry = {"id": key, "text": text, "werte": werte}
    wrong = {k: detected.get(k, "") for k in ("Leistung", "Leistungsart", "Typ", "Lieferant")
             if detected and detected.get(k, "") and detected.get(k, "") != values.get(k, "")}
    if wrong:
        entry["erkannt"] = wrong
    items.append(entry)
    _save(items)
    return True


def similar(text: str, supplier: str = "", k: int = 3) -> list[dict]:
    """Die k aehnlichsten Beispiele (gleicher Lieferant zaehlt mehr)."""
    from rapidfuzz import fuzz
    items = load()
    if not items:
        return []
    head = " ".join((text or "").split())[:TEXT_LEN]
    scored = []
    for e in items:
        s = fuzz.token_set_ratio(head, e.get("text", "")) if head else 0
        if supplier and e.get("werte", {}).get("Lieferant", "").casefold() == supplier.casefold():
            s += 30
        scored.append((s, e))
    scored.sort(key=lambda x: -x[0])
    return [e for s, e in scored[:k] if s >= 40]


def clear() -> int:
    n = len(load())
    try:
        path().unlink()
    except OSError:
        pass
    return n


def export_training(target: Path, categories: list[str], doctypes: list[str]) -> int:
    """Alle Beispiele als Trainingsdaten (JSONL im Chat-Format: system/user/assistant).

    Das Format verstehen gaengige Werkzeuge zum Feinabstimmen (Unsloth, Axolotl, LLaMA-Factory).
    """
    from app.llm.ollama import SYSTEM, build_prompt
    cats = list(categories) + ["Sonstiges"]
    types = list(dict.fromkeys(list(doctypes) + ["Sonstiges"]))
    n = 0
    with open(target, "w", encoding="utf-8") as f:
        for e in load():
            v = e.get("werte", {})
            answer = {"dokumenttyp": v.get("Typ", ""), "ersteller": v.get("Lieferant", ""),
                      "leistung": v.get("Leistung", ""), "kategorie": v.get("Leistungsart", ""),
                      "nummer": v.get("Nummer", ""), "datum": _ch_date(v.get("Datum", "")),
                      "betrag": v.get("Betrag", ""), "sicherheit": 1.0}
            msg = {"messages": [{"role": "system", "content": SYSTEM},
                                {"role": "user", "content": build_prompt(e.get("text", ""), cats, types)},
                                {"role": "assistant", "content": json.dumps(answer, ensure_ascii=False)}]}
            f.write(json.dumps(msg, ensure_ascii=False) + "\n")
            n += 1
    return n


def _ch_date(d: str) -> str:
    """'2026.12.01' -> '01.12.2026'."""
    parts = d.split(".")
    return f"{parts[2]}.{parts[1]}.{parts[0]}" if len(parts) == 3 and len(parts[0]) == 4 else d
