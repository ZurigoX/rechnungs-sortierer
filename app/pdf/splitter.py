"""Trennstellen in Sammel-PDFs vorschlagen.

Signale (jeweils mit Gewicht, ab SPLIT_THRESHOLD wird getrennt):
  - 'Seite 1 von n' auf der Seite
  - vorherige Seite war 'Seite n von n' (Dokument abgeschlossen)
  - andere Rechnungsnummer als auf der Vorseite
  - Zahlschein-Seiten (QR-Rechnung) beginnen nie ein neues Dokument
  - Briefkopf (erste Zeilen) deutlich anders
Aufeinanderfolgende 'Seite k von n' -> 'Seite k+1 von n' ist ein Veto: gleiches Dokument.
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field

from rapidfuzz import fuzz

from app.pdf.reader import PageContent
from app.recognition.fields import find_invoice_number
from app.recognition.pagetypes import is_payment_slip

SPLIT_THRESHOLD = 0.5

_PAGE_OF_RE = re.compile(
    r"(?:seite|page|blatt)\s*(\d+)\s*(?:von|/|of)\s*(\d+)", re.I)


@dataclass
class Segment:
    page_from: int       # 1-basiert, inklusive
    page_to: int
    confidence: float    # Sicherheit der Startgrenze (1.0 fuer die erste)
    reasons: list[str] = field(default_factory=list)


def _page_of(text: str) -> tuple[int, int] | None:
    m = _PAGE_OF_RE.search(text)
    if m:
        k, n = int(m.group(1)), int(m.group(2))
        if 1 <= k <= n:
            return k, n
    return None


def _header(text: str, lines: int = 5) -> str:
    ls = [l.strip() for l in text.splitlines() if l.strip()]
    return " ".join(ls[:lines]).lower()


def propose_segments(pages: list[PageContent]) -> list[Segment]:
    if not pages:
        return []
    starts: list[tuple[int, float, list[str]]] = [(pages[0].number, 1.0, ["Dateianfang"])]

    for prev, cur in zip(pages, pages[1:]):
        p_prev, p_cur = _page_of(prev.text), _page_of(cur.text)

        # Veto: Zahlschein gehoert immer zur vorherigen Seite
        if is_payment_slip(cur.text):
            continue

        # Veto: klare Fortsetzung
        if p_prev and p_cur and p_prev[1] == p_cur[1] and p_cur[0] == p_prev[0] + 1:
            continue

        score, reasons = 0.0, []
        if p_cur and p_cur[0] == 1:
            # 'Seite 1 von 1' sagt wenig (auch Anlagen tragen es): nur schwaches Signal
            score += 0.6 if p_cur[1] > 1 else 0.3
            reasons.append(f"'Seite 1 von {p_cur[1]}'")
        if p_prev and p_prev[0] == p_prev[1]:
            score += 0.5
            reasons.append("vorheriges Dokument vollstaendig")

        inv_prev, inv_cur = find_invoice_number(prev.text), find_invoice_number(cur.text)
        if inv_prev and inv_cur and inv_prev.value != inv_cur.value:
            score += 0.6
            reasons.append(f"Rechnungsnr. {inv_prev.value} -> {inv_cur.value}")

        if inv_cur and inv_cur.value in prev.text:
            score -= 0.6
            reasons.append("Rechnungsnr. steht schon auf der Vorseite (gleiches Dokument)")

        h_prev, h_cur = _header(prev.text), _header(cur.text)
        if h_prev and h_cur and fuzz.token_set_ratio(h_prev, h_cur) < 50:
            score += 0.3
            reasons.append("anderer Briefkopf")

        if not cur.text.strip():
            score = 0.0   # Leerseite: kein eigener Start

        if score >= SPLIT_THRESHOLD:
            starts.append((cur.number, min(score, 1.0), reasons))

    segments: list[Segment] = []
    for i, (start, conf, reasons) in enumerate(starts):
        end = starts[i + 1][0] - 1 if i + 1 < len(starts) else pages[-1].number
        segments.append(Segment(start, end, conf, reasons))
    return segments
