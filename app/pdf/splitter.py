"""Trennstellen in Sammel-PDFs vorschlagen.

Signale (jeweils mit Gewicht, ab SPLIT_THRESHOLD wird getrennt):
  - 'Seite 1 von n' auf der Seite
  - vorherige Seite war 'Seite n von n' (Dokument abgeschlossen)
  - andere Rechnungsnummer als auf der Vorseite
  - reine Zahlschein-Seiten (QR-Rechnung) beginnen nie ein neues Dokument
  - Absender-Merkmale (IBAN, Domain, UID) komplett verschieden
  - Briefkopf (erste Zeilen) deutlich anders
Aufeinanderfolgende 'Seite k von n' -> 'Seite k+1 von n' ist ein Veto: gleiches Dokument.
Gegensignale (gleiches Dokument):
  - gemeinsames Absender-Merkmal (IBAN, Domain, UID)
  - Seite ohne eigene Belegmerkmale (keine Rechnungsnummer, kein beschriftetes Datum),
    z. B. AGB, Lieferschein-Rueckseite, Detailseite
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field

from rapidfuzz import fuzz

from app.pdf.reader import PageContent
from app.recognition.fields import find_date, find_invoice_number
from app.recognition.pagetypes import is_payment_slip_only
from app.recognition.sender import fingerprint

SPLIT_THRESHOLD = 0.5

_PAGE_OF_RE = re.compile(
    r"(?:seite|page|blatt)\s*(\d+)\s*(?:von|/|of)\s*(\d+)", re.I)


@dataclass
class Segment:
    page_from: int       # 1-basiert, inklusive
    page_to: int
    confidence: float    # Sicherheit der Startgrenze (1.0 fuer die erste)
    reasons: list[str] = field(default_factory=list)


def page_of(text: str) -> tuple[int, int] | None:
    m = _PAGE_OF_RE.search(text)
    if m:
        k, n = int(m.group(1)), int(m.group(2))
        if 1 <= k <= n:
            return k, n
    return None


def _header(text: str, lines: int = 5) -> str:
    ls = [l.strip() for l in text.splitlines() if l.strip()]
    return " ".join(ls[:lines]).lower()


def boundary_scores(pages: list[PageContent]) -> list[tuple[int, float, list[str]]]:
    """Bewertung jeder Seitengrenze: (Seite, Punkte, Gruende). Ab SPLIT_THRESHOLD beginnt dort ein Dokument."""
    out: list[tuple[int, float, list[str]]] = []
    for prev, cur in zip(pages, pages[1:]):
        p_prev, p_cur = page_of(prev.text), page_of(cur.text)

        # Veto: Zahlschein gehoert immer zur vorherigen Seite
        if is_payment_slip_only(cur.text):
            out.append((cur.number, 0.0, ["Veto: reine Zahlschein-Seite"]))
            continue

        # Veto: klare Fortsetzung
        if p_prev and p_cur and p_prev[1] == p_cur[1] and p_cur[0] == p_prev[0] + 1:
            out.append((cur.number, 0.0, [f"Veto: Seite {p_cur[0]} von {p_cur[1]} folgt"]))
            continue

        score, reasons = 0.0, []
        if p_cur and p_cur[0] == 1:
            # 'Seite 1 von 1' sagt wenig (auch Anlagen tragen es): nur schwaches Signal
            score += 0.6 if p_cur[1] > 1 else 0.3
            reasons.append(f"'Seite 1 von {p_cur[1]}'")
        if p_prev and p_prev[0] == p_prev[1]:
            # aus 'Seite 1 von 1' folgt wenig: Beilagen/AGB folgen oft ohne eigene Seitenzahl
            score += 0.5 if p_prev[1] > 1 else 0.15
            reasons.append("vorheriges Dokument vollstaendig")

        inv_prev, inv_cur = find_invoice_number(prev.text), find_invoice_number(cur.text)
        if inv_prev and inv_cur and inv_prev.value != inv_cur.value:
            score += 0.6
            reasons.append(f"Rechnungsnr. {inv_prev.value} -> {inv_cur.value}")

        if inv_cur and inv_cur.value in prev.text:
            score -= 0.6
            reasons.append("Rechnungsnr. steht schon auf der Vorseite (gleiches Dokument)")

        fp_prev, fp_cur = fingerprint(prev.text), fingerprint(cur.text)
        shared_sender = bool(fp_prev & fp_cur)
        if fp_prev and fp_cur and not shared_sender:
            score += 0.6
            reasons.append("anderer Absender (IBAN/Domain/UID)")

        if shared_sender:
            score -= 0.3
            reasons.append("gleicher Absender (IBAN/Domain/UID)")

        d_cur = find_date(cur.text)
        if not inv_cur and not (d_cur and d_cur.confidence >= 0.6):
            score -= 0.3
            reasons.append("keine eigene Rechnungsnr./Datum (Folgeseite?)")

        h_prev, h_cur = _header(prev.text), _header(cur.text)
        if (not shared_sender and h_prev and h_cur
                and fuzz.token_set_ratio(h_prev, h_cur) < 50):
            score += 0.3
            reasons.append("anderer Briefkopf")

        if not cur.text.strip():
            score, reasons = 0.0, ["Leerseite"]   # kein eigener Start
        out.append((cur.number, round(score, 2), reasons))
    return out


def propose_segments(pages: list[PageContent]) -> list[Segment]:
    if not pages:
        return []
    starts: list[tuple[int, float, list[str]]] = [(pages[0].number, 1.0, ["Dateianfang"])]
    for page, score, reasons in boundary_scores(pages):
        if score >= SPLIT_THRESHOLD:
            # nur die trennenden Gruende anzeigen
            starts.append((page, min(score, 1.0), [r for r in reasons if not r.startswith(
                ("gleicher", "keine eigene", "Rechnungsnr. steht"))] or reasons))

    segments: list[Segment] = []
    for i, (start, conf, reasons) in enumerate(starts):
        end = starts[i + 1][0] - 1 if i + 1 < len(starts) else pages[-1].number
        segments.append(Segment(start, end, conf, reasons))
    return segments
