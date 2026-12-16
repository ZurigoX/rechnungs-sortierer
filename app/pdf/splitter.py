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
from app.recognition.pagetypes import strip_payment_slip, is_payment_slip_only
from app.recognition.sender import fingerprint
from app.recognition.supplier import _norm, header_org

# lange Referenznummern (Adress-, Kunden-, Fallnummern), z. B. '2136.2166.06', '120-553-216-4'
_REF_RE = re.compile(r"(?<![\w.-])[A-Z]{0,4}\d[\d.\-/]{6,}\d(?![\w.-])")

SPLIT_THRESHOLD = 0.5
SPLIT_THRESHOLD_SMALL = 0.75   # Dateien bis SMALL_FILE_PAGES Seiten
SMALL_FILE_PAGES = 6
BATCH_FILE_PAGES = 20   # ab hier: vermutlich Stapel-Scan mit vielen Briefen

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


def _logo_word(text: str) -> str | None:
    """Name in Grossbuchstaben ganz oben (Logo), der auf der Seite mehrfach vorkommt."""
    for l in [l.strip() for l in text.splitlines() if l.strip()][:2]:
        words = l.split()
        if len(words) > 3:
            continue
        for w in words:
            w = w.strip(".,:;$*")
            if len(w) >= 4 and w.isalpha() and w.isupper():
                lw = w.lower()
                if text.lower().count(lw) >= 3:
                    return lw
    return None


def _refs(text: str) -> set[str]:
    from app.recognition.fields import _DATE_NUM_RE, find_ibans
    ibans = {i.replace(" ", "") for i in find_ibans(text)}
    out = set()
    for m in _REF_RE.finditer(text):
        v = m.group(0)
        if _DATE_NUM_RE.fullmatch(v) or v.replace(" ", "") in ibans or len(re.sub(r"\D", "", v)) < 7:
            continue
        out.add(v)
    return out


def _shares_ref(a: set[str], b: set[str]) -> bool:
    return any(x == y or (len(x) >= 9 and x in y) or (len(y) >= 9 and y in x) for x in a for y in b)


_SALUT_LINE = re.compile(r"^(?:herr|herrn|frau|familie|monsieur|madame)\b\.?\s*(.*)$", re.I)
_NAME_LINE = re.compile(r"^[A-ZÄÖÜ][\w.\-]+(?:\s+[A-ZÄÖÜ][\w.\-]+){1,3}")


def _addressed_to_me(text: str, own_tokens: set[str]) -> bool:
    """Oben auf der Seite steht eine Anschrift an den Empfaenger: 'Herr' + Name (eigener Name, falls bekannt)."""
    lines = [l.strip() for l in text.splitlines() if l.strip()][:18]
    for i, l in enumerate(lines):
        for piece in re.split(r"\s{2,}", l):
            m = _SALUT_LINE.match(piece)
            if not m:
                continue
            nxt = [m.group(1)] + [re.split(r"\s{2,}", x)[0] for x in lines[i + 1:i + 3]]
            for cand in nxt:
                if own_tokens:
                    if len(own_tokens & set(_norm(cand).split())) >= min(2, len(own_tokens)):
                        return True
                elif _NAME_LINE.match(cand or "") and not re.search(r"\d", cand):
                    return True
    if own_tokens:                                 # Name ohne 'Herr' davor, z. B. 'ZUERCHER MARKUS'
        for l in lines[:12]:
            if len(own_tokens & set(_norm(l).split())) >= min(2, len(own_tokens)) and len(l.split()) <= 6 \
                    and not re.search(r"\d", l):
                return True
    return False


def boundary_scores(pages: list[PageContent], own_names: list[str] | None = None) -> list[tuple[int, float, list[str]]]:
    """Bewertung jeder Seitengrenze: (Seite, Punkte, Gruende). Ab SPLIT_THRESHOLD beginnt dort ein Dokument.

    own_names: eigene Namen (Empfaenger). Eine Seite mit Anschrift an den Empfaenger beginnt meist einen
    neuen Brief; Beilagen (AGB, Tarifblaetter, Lieferscheine an Dritte) haben keine.
    """
    own_tokens: set[str] = set()
    for n in own_names or []:
        own_tokens |= set(_norm(n).split())
    own_tokens = {t for t in own_tokens if len(t) >= 3}
    # Sammel-Scan: weiche Zusammenfuehrungs-Signale nur halb so stark (viele Briefe desselben Absenders)
    soft = 0.5 if len(pages) >= BATCH_FILE_PAGES else 1.0
    out: list[tuple[int, float, list[str]]] = []
    seg_start = pages[0] if pages else None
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
        if p_cur and p_cur[0] > 1:
            score -= 0.8
            reasons.append(f"Seite {p_cur[0]} von {p_cur[1]} (Fortsetzung)")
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
            score += 0.8
            reasons.append(f"Rechnungsnr. {inv_prev.value} -> {inv_cur.value}")

        if inv_cur and inv_cur.value in prev.text:
            score -= 1.5
            reasons.append("Rechnungsnr. steht schon auf der Vorseite (gleiches Dokument)")

        fp_prev, fp_cur = fingerprint(prev.text), fingerprint(cur.text)
        shared_sender = bool(fp_prev & fp_cur)
        if fp_prev and fp_cur and not shared_sender:
            score += 0.6
            reasons.append("anderer Absender (IBAN/Domain/UID)")

        if shared_sender:
            score -= 0.3 * soft
            reasons.append("gleicher Absender (IBAN/Domain/UID)")

        d_cur = find_date(cur.text)
        if not inv_cur and not (d_cur and d_cur.confidence >= 0.6):
            score -= 0.4 * soft
            reasons.append("keine eigene Rechnungsnr./Datum (Folgeseite?)")

        h_prev, h_cur = _header(prev.text), _header(cur.text)
        if (not shared_sender and h_prev and h_cur
                and fuzz.token_set_ratio(h_prev, h_cur) < 50):
            score += 0.3
            reasons.append("anderer Briefkopf")

        # Logo-Name oben auf der Seite, der im bisherigen Dokument nie vorkommt: 'VALIANT'
        logo = _logo_word(cur.text)
        if (logo and not (p_cur and p_cur[0] > 1) and not shared_sender
                and logo not in prev.text.lower() and logo not in seg_start.text.lower()):
            score += 0.4
            reasons.append(f"neuer Name im Kopf ({logo})")

        # neue Anschrift an den Empfaenger: neuer Brief (ausser bei Folgeseiten 'k von n')
        if not (p_cur and p_cur[0] > 1) and _addressed_to_me(strip_payment_slip(cur.text), own_tokens):
            score += 0.7
            reasons.append("Anschrift an Empfaenger (neuer Brief)")

        # Beilage: Seite ist an den Absender der Vorseite adressiert (Labor-Lieferschein an die Praxis)
        for ref_page in {id(prev): prev, id(seg_start): seg_start}.values():
            org = header_org(ref_page.text) if ref_page else None
            core = _norm(org or "")
            if core and len(core) >= 6 and core in _norm(cur.text) and not (org and header_org(cur.text) == org):
                score -= 1.0
                reasons.append(f"Beilage (nennt '{org}')")
                break

        # gemeinsame Referenznummer, sofern sich die Rechnungsnummern nicht widersprechen
        if not (inv_prev and inv_cur and inv_prev.value != inv_cur.value) and _shares_ref(_refs(prev.text), _refs(cur.text)):
            score -= 0.5 * soft
            reasons.append("gemeinsame Referenznummer")

        first_line = next((l.strip() for l in cur.text.splitlines() if l.strip()), "")
        if re.match(r"(kopie|duplikat|copie|copy)\b", first_line, re.I):
            score -= 0.8
            reasons.append("Kopie/Duplikat der Vorseite")
        if re.match(r"[a-zäöü]", first_line):
            score -= 0.4
            reasons.append("Seite beginnt mitten im Satz")

        if not cur.text.strip():
            score, reasons = 0.0, ["Leerseite"]   # kein eigener Start
        if score >= SPLIT_THRESHOLD:
            seg_start = cur
        out.append((cur.number, round(score, 2), reasons))
    return out


def split_threshold(n_pages: int) -> float:
    """Kleine Dateien sind meist eine Sendung (Brief + Rechnung + Beilagen): dort erst bei klaren Signalen trennen."""
    return SPLIT_THRESHOLD_SMALL if n_pages <= SMALL_FILE_PAGES else SPLIT_THRESHOLD


def propose_segments(pages: list[PageContent], own_names: list[str] | None = None) -> list[Segment]:
    if not pages:
        return []
    starts: list[tuple[int, float, list[str]]] = [(pages[0].number, 1.0, ["Dateianfang"])]
    threshold = split_threshold(len(pages))
    for page, score, reasons in boundary_scores(pages, own_names):
        if score >= threshold:
            # nur die trennenden Gruende anzeigen
            starts.append((page, min(score, 1.0), [r for r in reasons if not r.startswith(
                ("gleicher", "keine eigene", "Rechnungsnr. steht", "Seite beginnt", "Beilage",
                 "gemeinsame", "Seite "))] or reasons))

    segments: list[Segment] = []
    for i, (start, conf, reasons) in enumerate(starts):
        end = starts[i + 1][0] - 1 if i + 1 < len(starts) else pages[-1].number
        segments.append(Segment(start, end, conf, reasons))
    return segments
