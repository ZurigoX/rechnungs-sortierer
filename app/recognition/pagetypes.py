"""Zahlschein-Erkennung (Schweizer QR-Rechnung / Einzahlungsschein).

Zwei Faelle:
  - reine Zahlschein-Seite  -> beginnt nie ein neues Dokument
  - Rechnung mit Zahlschein am Seitenende -> nur der Teil ab dem Zahlschein
    wird fuer Datum usw. ignoriert (dort steht meist die Zahlungsfrist)
"""
from __future__ import annotations

import re

# Beschriftungen, die einen Zahlschein einleiten (de, fr, it, en)
_ANCHORS = [
    r"empf[aä]ngsschein", r"zahlteil", r"r[eé]c[eé]piss[eé]", r"partie\s*paiement",
    r"ricevuta", r"sezione\s*pagamento", r"payment\s*part",
]
# weitere typische Beschriftungen
_OTHERS = [
    r"konto\s*[/1l|]?\s*zahlbar\s*an", r"zahlbar\s*durch", r"zus[aä]tzliche\s*informationen",
    r"annahmestelle", r"w[aä]hrung\s+betrag",
    r"compte\s*/\s*payable\s*[aà]", r"payable\s*par", r"point\s*de\s*d[eé]p[oô]t",
    r"informations\s*suppl[eé]mentaires",
    r"conto\s*/\s*pagabile\s*a", r"pagabile\s*da", r"punto\s*di\s*accettazione",
    r"informazioni\s*aggiuntive",
    r"account\s*/\s*payable\s*to", r"acceptance\s*point",
]
_ANCHOR_RES = [re.compile(m, re.I) for m in _ANCHORS]
_ALL_RES = _ANCHOR_RES + [re.compile(m, re.I) for m in _OTHERS]


def is_payment_slip(text: str, min_markers: int = 3) -> bool:
    """Enthaelt die Seite einen Zahlschein (mind. `min_markers` verschiedene Beschriftungen)?

    Ein Anschreiben, das nur das Wort 'Einzahlungsschein' erwaehnt, zaehlt nicht.
    """
    return sum(1 for rx in _ALL_RES if rx.search(text)) >= min_markers


def _slip_start_line(text: str) -> int | None:
    if not is_payment_slip(text):
        return None
    lines = text.splitlines()
    for regexes in (_ANCHOR_RES, _ALL_RES):
        for i, line in enumerate(lines):
            if any(rx.search(line) for rx in regexes):
                return i
    return None


def strip_payment_slip(text: str) -> str:
    """Text ohne den Zahlschein-Teil (alles ab der ersten Zahlschein-Zeile)."""
    start = _slip_start_line(text)
    if start is None:
        return text
    return "\n".join(text.splitlines()[:start])


def is_payment_slip_only(text: str, max_chars_before: int = 150) -> bool:
    """Reine Zahlschein-Seite: Zahlschein vorhanden, davor kaum eigener Inhalt."""
    start = _slip_start_line(text)
    if start is None:
        return False
    before = "\n".join(text.splitlines()[:start]).strip()
    return len(before) < max_chars_before
