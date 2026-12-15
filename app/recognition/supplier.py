"""Lieferant/Ersteller erkennen.

Lieferant/Ersteller = wer das Dokument erstellt hat (z. B. die Zahnarztpraxis).
Der Empfaenger im QR-Zahlschein ist der *Zahlungsempfaenger*; das kann ein
Abrechnungsdienst sein (z. B. Zahnaerztekasse AG). Er wird separat geliefert
(find_payee) und ist fuer den Ersteller nur Rueckfall.

Quellen fuer den Ersteller (nach Verlaesslichkeit):
  1. Briefkopf mit Rechtsform (AG, GmbH, ...)
  2. QR-Zahlschein-Empfaenger
  3. Briefkopf/Logo mit Organisationswort (Praxis, Kasse, Aerzte, ...)
  4. Fusszeile mit Rechtsform
  5. Webadresse/E-Mail-Domain
Stimmen zwei Quellen ueberein, steigt die Sicherheit.
Passt ein Name zu einem bestehenden Ablage-Ordner, wird dieser Ordnername verwendet.
"""
from __future__ import annotations

import re
import unicodedata
from dataclasses import dataclass, field

from rapidfuzz import fuzz

from app.recognition.fields import find_ibans
from app.recognition.pagetypes import strip_payment_slip
from app.recognition.sender import fingerprint

_LEGAL = re.compile(
    r"(?<![\w.])(?:AG|GmbH|SA|S[àa]rl|S\.A\.|Ltd\.?|Limited|Inc\.?|LLC|KG|OHG|UG|e\.V\.|eG|SE|BV|NV|"
    r"S\.r\.l\.|SRL|SpA)(?!\w)")
# Woerter, die auch als Wortende passen (Zahnarztpraxis, Zahnaerztekasse, ...)
_ORGWORD = re.compile(
    r"\w*(?:praxis|praxen|klinik|spital|versicherung(?:en)?|kasse|bank|stiftung|verein|"
    r"genossenschaft|schule|universit\w*|verlag|treuhand|apotheke|[aä]rzte|arzt|"
    r"steueramt|stadtwerke|gemeindeverwaltung)\b"
    # nur als ganzes Wort (sonst trifft 'stadt' auf 'Stadtturm', 'amt' auf 'Gesamtbetrag')
    r"|\b(?:stadt|gemeinde|amt|kanton)\b", re.I)
_SKIP_START = re.compile(
    r"^(bankverbindung|konto|iban|bic|swift|tel|fax|e-?mail|www|http|kundennummer|kunden-nr|"
    r"rechnungs|datum|seite|page|zahlbar|mwst|ust|uid|betrag|total|ihre?\b|herr|frau|sehr geehrte)", re.I)
_SPLIT = re.compile(r"\s[·•|*]+\.?\s|\s[-–—]\s|,\s|\s{2,}")
_TITLE_PREFIX = re.compile(r"^(rechnung|invoice|mahnung)\s+(?:der|des|von|vom|von der)\s+", re.I)
# Beschriftungen im Zahlschein: nie ein Name
_SLIP_LABEL = re.compile(
    r"^(?:empf[aä]ngsschein|zahlteil|konto\s*/\s*zahlbar\s*an|zahlbar\s*durch|referenz|"
    r"zus[aä]tzliche\s*informationen|w[aä]hrung|betrag|annahmestelle|"
    r"r[eé]c[eé]piss[eé]|partie\s*paiement|compte\s*/\s*payable\s*[aà]|payable\s*par|"
    r"r[eé]f[eé]rence|monnaie|montant|point\s*de\s*d[eé]p[oô]t|"
    r"ricevuta|sezione\s*pagamento|conto\s*/\s*pagabile\s*a|pagabile\s*da|riferimento|"
    r"valuta|importo|punto\s*di\s*accettazione|"
    r"receipt|payment\s*part|account\s*/\s*payable\s*to|payable\s*by|reference|"
    r"currency|amount|acceptance\s*point)\b", re.I)
# Zeilen, die mit einer Praeposition beginnen, sind Namensteile ('AM STADTTURM') oder Adressen
_PREP_START = re.compile(
    r"^(?:am|an|im|in|zum|zur|bei|beim|c/o|z\.\s*h\.?|zuhanden|f[uü]r|von|vom|auf|[uü]ber|unter|nach)\b",
    re.I)
_CRED_LABEL = re.compile(
    r"(konto\s*/\s*zahlbar\s*an|compte\s*/\s*payable\s*[aà]|conto\s*/\s*pagabile\s*a|"
    r"account\s*/\s*payable\s*to)", re.I)
_URL_OR_MAIL = re.compile(r"(?:https?://|www\.)\S+|\S+@\S+", re.I)


@dataclass
class SupplierGuess:
    name: str
    confidence: float
    source: str
    folder: str | None = None     # passender bestehender Ablage-Ordner
    detected: str = ""            # urspruenglich erkannter Name
    alternatives: list[str] = field(default_factory=list)   # weitere Kandidaten (Pruefmaske)


# einzelner Buchstabe am Anfang/Ende ohne Punkt (Logozeichen, OCR-Rest): 'A Zahnärzte ...'
_STRAY_START = re.compile(r"^(?:[^\W\d_]\s+)+(?=[^\W\d_]{2,})")
_STRAY_END = re.compile(r"(?<=[^\W\d_]{2})(?:\s+[^\W\d_])+$")


# Rollen, deren Namen NICHT der Ersteller sind (z. B. Leistungsabrechnung der Krankenkasse)
_ROLE_LABEL = re.compile(r"(leistungserbringer|behandelnde[rn]?\b|verordnende[rn]?\b|zuweisende[rn]?\b|"
                         r"[uü]berweisende[rn]?\b|versicherte[rn]?\s+person|patient)", re.I)
_MONEY_AT_END = re.compile(r"\d[.,]\d{2}\s*(?:chf|eur|fr\.)?\s*$", re.I)


def _clean(name: str) -> str:
    name = _TITLE_PREFIX.sub("", name.strip(" :;-–—"))
    name = re.sub(r"\s+", " ", name).strip()
    name = re.sub(r"^\d{1,3}[.)]?\s+(?=[^\W\d_])", "", name)        # Positionsnummer '1 Apotheke ...'
    m = _LEGAL.search(name)
    if m and m.start() > 0:
        name = name[:m.end()]           # nach der Rechtsform folgt Adresse o. ae.: 'Muster AG *. Strasse 1'
    name = re.sub(r"\s+[*·•|.\-]+$", "", name)
    name = _STRAY_START.sub("", name)
    if not _LEGAL.search(name.rsplit(" ", 1)[-1]):     # 'Muster SA' nicht anfassen
        name = _STRAY_END.sub("", name)
    return name.strip()


# ---------------------------------------------------------------- Zahlschein
def slip_creditor(text: str) -> str | None:
    """Empfaenger im QR-Zahlschein.

    Empfangsschein (links) und Zahlteil (rechts) haben verschiedene Zeilenabstaende,
    deshalb landen ihre Zeilen versetzt nebeneinander, z. B.:
        Empfangsschein  Zahlteil  Konto / Zahlbar an
        CH44 3199 ...
        Konto / Zahlbar an  Zahnaerztekasse AG
        CH44 3199 ...
        Zahnaerztekasse AG  Seestrasse 13
    Regel: alle Teilstuecke nach dem Label durchgehen, Beschriftungen und IBANs
    ueberspringen; der Name ist das erste brauchbare Teilstueck nach einer IBAN.
    """
    lines = text.splitlines()
    for i, line in enumerate(lines):
        m = _CRED_LABEL.search(line)
        if not m:
            continue
        seen_iban = False
        fallback = None
        for ln in [line[m.end():]] + lines[i + 1:i + 7]:
            for seg in re.split(r"\s{2,}", ln.strip()):
                seg = seg.strip(" :")
                if not seg or _SLIP_LABEL.match(seg) or _CRED_LABEL.search(seg):
                    continue
                if find_ibans(seg):
                    seen_iban = True
                    continue
                if not re.search(r"[^\W\d_]{3,}", seg):
                    continue
                if seen_iban:
                    return _clean(seg)
                fallback = fallback or _clean(seg)
        if fallback:
            return fallback
    return None


def find_payee(pages: list[str]) -> str | None:
    """Zahlungsempfaenger laut QR-Zahlschein (erste Seite mit Zahlschein)."""
    for t in pages:
        if (c := slip_creditor(t)):
            return c
    return None


# ---------------------------------------------------------------- Briefkopf
def _is_logo_line(line: str) -> bool:
    letters = [c for c in line if c.isalpha()]
    return (2 <= len(line) <= 30 and len(letters) >= 2 and not any(c.isdigit() for c in line)
            and sum(c.isupper() for c in letters) / len(letters) > 0.8)


_SMALL = {"am", "an", "im", "in", "der", "die", "das", "des", "und", "zum", "zur", "von", "bei",
          "de", "la", "le", "du", "di", "of", "the", "and"}


def _pretty(name: str) -> str:
    """'ZAHNÄRZTE AM STADTTURM' -> 'Zahnärzte am Stadtturm' (nur bei reinen Grossbuchstaben).

    Kurze Woerter mit Rechtsform/Abkuerzung (AG, SBB) bleiben gross.
    """
    letters = [c for c in name if c.isalpha()]
    if not letters or not all(c.isupper() for c in letters):
        return name
    out = []
    for i, w in enumerate(name.split()):
        lw = w.lower()
        if _LEGAL.fullmatch(w) or len(w) <= 3 and lw not in _SMALL:
            out.append(w)
        elif i and lw in _SMALL:
            out.append(lw)
        else:
            out.append(lw[:1].upper() + lw[1:])
    return " ".join(out)


def header_candidates(text: str, max_lines: int = 15) -> list[tuple[float, str]]:
    """Moegliche Absendernamen im Briefkopf, bewertet (hoeher = besser).

    Rechtsform = 3, Organisationswort = 2, abzueglich 0.01 je Zeile Abstand vom Seitenanfang.
    """
    lines = [_URL_OR_MAIL.sub(" ", l).strip() for l in text.splitlines() if l.strip()][:max_lines]
    out: list[tuple[float, str]] = []

    def consider(piece: str, idx: int, bonus: float = 0.0) -> None:
        piece = _clean(piece)
        if (not 3 <= len(piece) <= 60 or _PREP_START.match(piece) or _SKIP_START.match(piece)
                or _SLIP_LABEL.match(piece) or find_ibans(piece)):
            return
        if _LEGAL.search(piece):
            score = 3.0
        elif _ORGWORD.search(piece):
            score = 2.0
        else:
            return
        out.append((score + bonus - idx * 0.01, _pretty(piece)))

    blocked: set[int] = set()
    for idx, line in enumerate(lines):
        if _ROLE_LABEL.search(line):
            blocked.update((idx, idx + 1))          # Rolle + die Zeile danach
    for idx, line in enumerate(lines):
        if (not line or len(line) > 80 or _SKIP_START.match(line) or idx in blocked
                or _MONEY_AT_END.search(line)):     # Tabellenzeile mit Betrag ist kein Briefkopf
            continue
        for piece in _SPLIT.split(line):
            consider(piece, idx)
    # Logo auf mehrere Zeilen verteilt: 'ZAHNÄRZTE' + 'AM STADTTURM'
    i = 0
    while i < len(lines):
        j = i
        while j < len(lines) and _is_logo_line(lines[j]) and not _SKIP_START.match(lines[j]):
            j += 1
        if j - i >= 2:
            consider(" ".join(lines[i:min(j, i + 3)]), i, bonus=0.1)
        i = max(j, i + 1)
    return sorted(out, key=lambda x: -x[0])


def header_org(text: str, max_lines: int = 15) -> str | None:
    c = header_candidates(text, max_lines)
    return c[0][1] if c else None


def footer_org(text: str, max_lines: int = 10, header_lines: int = 15) -> str | None:
    """Fusszeile (ohne Zahlschein): nur Namen mit Rechtsform, keine Bankzeilen.

    Zeilen, die schon zum Briefkopf gehoeren, zaehlen nicht (sonst wuerde dieselbe
    Zeile zweimal gezaehlt und als 'zwei Quellen stimmen ueberein' gewertet).
    """
    body = strip_payment_slip(text)
    lines = [_URL_OR_MAIL.sub(" ", l).strip() for l in body.splitlines() if l.strip()]
    lines = lines[header_lines:][-max_lines:]
    for line in reversed(lines):
        if _SKIP_START.match(line) or find_ibans(line) or re.search(r"\bbank\b", line, re.I):
            continue
        for piece in _SPLIT.split(line):
            piece = _clean(piece)
            if 3 <= len(piece) <= 60 and _LEGAL.search(piece) and not _PREP_START.match(piece):
                return piece
    return None


# ---------------------------------------------------------------- Abgleich
def _domain_name(domain: str) -> str:
    label = domain.split(".")[0]
    return " ".join(w.capitalize() for w in re.split(r"[-_]", label) if w)


def _norm(s: str) -> str:
    s = s.lower()
    for a, b in (("ä", "a"), ("ö", "o"), ("ü", "u"), ("ß", "ss")):
        s = s.replace(a, b)
    s = "".join(c for c in unicodedata.normalize("NFKD", s) if not unicodedata.combining(c))
    s = s.replace(".", "")
    s = re.sub(r"\b(ag|gmbh|sa|sarl|ltd|limited|inc|llc|kg|ohg|ug|ev|eg|se|bv|nv|srl|spa)\b", " ", s)
    s = re.sub(r"ae|oe|ue", lambda m: m.group(0)[0], s)
    return re.sub(r"\s+", " ", re.sub(r"[^a-z0-9 ]+", " ", s)).strip()


def _matches_domain(name: str, domain: str) -> bool:
    """'Felix Emmenegger AG' ~ emmeneggerag.ch, 'CSS Versicherung AG' ~ css.ch."""
    label = re.sub(r"[^a-z0-9]", "", _norm(domain.split(".")[0]))
    n = _norm(name)
    if len(label) < 3 or not n:
        return False
    if label in n.replace(" ", ""):
        return True
    return any(len(w) >= 4 and w in label for w in n.split())


def _same(a: str, b: str) -> bool:
    na, nb = _norm(a), _norm(b)
    return bool(na and nb) and fuzz.token_set_ratio(na, nb) >= 90


def match_known(name: str, known: list[str], threshold: int = 88) -> str | None:
    n = _norm(name)
    if not n:
        return None
    best: tuple[tuple[float, float], str] | None = None
    for k in known:
        kn = _norm(k)
        if not kn:
            continue
        score = (fuzz.token_set_ratio(n, kn), fuzz.ratio(n, kn))
        if score[0] >= threshold and (best is None or score > best[0]):
            best = (score, k)
    return best[1] if best else None


def find_supplier(pages: list[str], known: list[str] | None = None) -> SupplierGuess | None:
    """Ersteller des Dokuments. pages: Texte der Seiten. known: Namen bestehender Ablage-Ordner."""
    known = known or []
    cands: list[SupplierGuess] = []   # Reihenfolge = Vorrang bei gleicher Sicherheit

    domains = [tok[4:] for t in pages for tok in sorted(fingerprint(t)) if tok.startswith("dom:")]
    for t in pages:
        hc = header_candidates(strip_payment_slip(t))
        if hc:
            # passt ein Kandidat zur Webadresse (css.ch -> 'CSS Versicherung AG'), hat er Vorrang
            dom_hit = next(((sc, n) for sc, n in hc if any(_matches_domain(n, d) for d in domains)), None)
            if dom_hit and not any(_matches_domain(hc[0][1], d) for d in domains):
                cands.append(SupplierGuess(dom_hit[1], 0.85, "Briefkopf + Webadresse", detected=dom_hit[1]))
            else:
                score, name = hc[0]
                conf = 0.85 if any(_matches_domain(name, d) for d in domains) else (0.8 if score >= 2.5 else 0.6)
                cands.append(SupplierGuess(name, conf, "Briefkopf", detected=name))
            break
    payee = find_payee(pages)
    if payee:
        # Briefkopf mit Rechtsform nennt einen anderen Namen -> Zahlungsempfaenger ist
        # vermutlich ein Abrechnungsdienst und nur Alternative (auch bei passendem Ordner)
        strong_header = cands and cands[0].confidence >= 0.8 and not _same(cands[0].detected, payee)
        if strong_header:
            cands.append(SupplierGuess(payee, 0.55, "QR-Zahlschein (Empfaenger, evtl. Abrechnungsdienst)",
                                       detected=payee))
        else:
            cands.append(SupplierGuess(payee, 0.75, "QR-Zahlschein (Empfaenger)", detected=payee))
    for t in pages:
        if (f := footer_org(t)):
            cands.append(SupplierGuess(f, 0.5, "Fusszeile", detected=f))
            break
    for t in pages:
        doms = sorted(tok[4:] for tok in fingerprint(t) if tok.startswith("dom:"))
        if doms:
            d = _domain_name(doms[0])
            cands.append(SupplierGuess(d, 0.3, "Webadresse", detected=d))
            break

    # Uebereinstimmung zweier Quellen erhoeht die Sicherheit
    for a in cands:
        if any(b is not a and _same(a.detected, b.detected) for b in cands):
            a.confidence = max(a.confidence, 0.9)

    if known:
        for c in cands:
            if (folder := match_known(c.detected, known)):
                c.folder, c.name = folder, folder
                # Domain + Ordner reicht nicht gegen einen Briefkopf mit Rechtsform (0.8)
                floor = (0.0 if "Abrechnungsdienst" in c.source
                         else 0.7 if c.source == "Webadresse" else 0.85)
                c.confidence = min(0.97, max(c.confidence + 0.15, floor))
        if not any(c.folder for c in cands):
            # Ordnername kommt als ganzes Wort im Briefkopf vor
            first_lines = [l for l in pages[0].splitlines() if l.strip()][:12] if pages else []
            head = _norm("\n".join(first_lines + [c.detected for c in cands]))
            hits = [k for k in known if len(_norm(k)) >= 3
                    and re.search(rf"\b{re.escape(_norm(k))}\b", head)]
            if hits:
                k = max(hits, key=lambda x: len(_norm(x)))
                cands.append(SupplierGuess(k, 0.85, "Ordnername im Briefkopf", folder=k, detected=k))

    if not cands:
        return None
    best = max(cands, key=lambda c: c.confidence)   # bei Gleichstand: erste Quelle
    seen = {_norm(best.name)}
    for c in cands:
        # Domainnamen ('zahngeld.ch' -> 'Zahngeld') sind keine Firmennamen:
        # nur anbieten, wenn sie zu einem bestehenden Ordner passen
        if c.source == "Webadresse" and not c.folder:
            continue
        if _norm(c.name) not in seen:
            seen.add(_norm(c.name))
            best.alternatives.append(c.name)
    return best
