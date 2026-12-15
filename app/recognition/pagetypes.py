"""Seitentypen erkennen, die nie ein eigenes Dokument beginnen (z.B. QR-Einzahlungsschein)."""
from __future__ import annotations

import re

# Typische Beschriftungen des Schweizer QR-Zahlteils / Einzahlungsscheins (de, fr, it, en)
_SLIP_MARKERS = [
    r"empf[aä]ngsschein", r"zahlteil", r"konto\s*/\s*zahlbar\s*an", r"zahlbar\s*durch",
    r"zus[aä]tzliche\s*informationen", r"annahmestelle", r"w[aä]hrung\s+betrag",
    r"r[eé]c[eé]piss[eé]", r"partie\s*paiement", r"compte\s*/\s*payable\s*[aà]", r"payable\s*par",
    r"point\s*de\s*d[eé]p[oô]t", r"informations\s*suppl[eé]mentaires",
    r"ricevuta", r"sezione\s*pagamento", r"conto\s*/\s*pagabile\s*a", r"pagabile\s*da",
    r"punto\s*di\s*accettazione", r"informazioni\s*aggiuntive",
    r"payment\s*part", r"account\s*/\s*payable\s*to", r"acceptance\s*point",
]
_SLIP_RES = [re.compile(m, re.I) for m in _SLIP_MARKERS]


def is_payment_slip(text: str, min_markers: int = 3) -> bool:
    """True, wenn mindestens `min_markers` verschiedene Zahlschein-Beschriftungen vorkommen.

    Ein Anschreiben, das nur das Wort 'Einzahlungsschein' erwaehnt, wird dadurch
    nicht faelschlich als Zahlschein erkannt.
    """
    return sum(1 for rx in _SLIP_RES if rx.search(text)) >= min_markers
