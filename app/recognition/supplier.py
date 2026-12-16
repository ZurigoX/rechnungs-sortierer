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
    r"\w*(?:praxis|praxen|klinik|spital|werke|elektrizität|wasserversorgung|versicherung(?:en)?|kasse|bank|stiftung|verein|"
    r"genossenschaft|schule|universit\w*|verlag|treuhand|apotheke|[aä]rzte|arzt|"
    r"steueramt|stadtwerke|gemeindeverwaltung)\b"
    # nur als ganzes Wort (sonst trifft 'stadt' auf 'Stadtturm', 'amt' auf 'Gesamtbetrag')
    r"|\b(?:stadt|gemeinde|amt|kanton)\b", re.I)
_SKIP_START = re.compile(
    r"^(bankverbindung|konto|iban|bic|swift|tel|fax|e-?mail|www|http|kundennummer|kunden-nr|"
    r"rechnungs|datum|seite|page|zahlbar|mwst|ust|uid|betrag|total|ihre?[mnrs]?\b|herr|frau|sehr geehrte|"
    r"mitglied\b|member\b|zsr|gln|eidg\.?\s|dipl\.?\s)", re.I)
# Kein Firmenname: Telefonnummer, Mailadresse, PLZ + Ort, Webadresse mit OCR-Fehlern
_JUNK = re.compile(r"^\+\s?\d|^\+?\d[\d\s/'.-]{5,}|@|\bwww\b|^www[_.]|_|^(?:ch-)?\d{4}\s+[^\W\d_]|~|\?$|^(?:zsr|gln)\b|^e[il1]dg\.?\s", re.I)
# Werbezusatz vor dem eigentlichen Namen: 'Offizieller MINI Händler Daniel Kohler'
_TAGLINE = re.compile(r"^mitglied\s+(?:der|des|von)\s+|^(?:offizieller?|ihr|autorisierter?|vertragsh[aä]ndler)\b.*?\b(?:h[aä]ndler|partner|vertretung)\s+", re.I)
_SPLIT = re.compile(r"\s[·•|*]+\.?\s|\s[-–—]\s|,\s|\s{2,}")
_TITLE_PREFIX = re.compile(r"^(rechnung|invoice|mahnung)\s+(?:der|des|von|vom|von der)\s+", re.I)
# Beschriftungen im Zahlschein: nie ein Name
_SLIP_LABEL = re.compile(
    r"^(?:empf[aä]ngsschein|zahlteil|konto\s*[/1l|]?\s*zahlbar\s*an|zahlbar\s*durch|referenz|"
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
    r"(konto\s*[/1l|]?\s*zahlbar\s*an|compte\s*/\s*payable\s*[aà]|conto\s*/\s*pagabile\s*a|"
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
_ROLE_LABEL = re.compile(r"(leistungserbringer|rechnungsstelle\b|rechtlicher\s+sitz|behandelnde[rn]?\b|verordnende[rn]?\b|zuweisende[rn]?\b|"
                         r"[uü]berweisende[rn]?\b|versicherte[rn]?\s+person|patient|verrechnungsstelle|abrechnungsstelle|inkasso\s*stelle)", re.I)
# Empfaenger-Adressblock (Herr/Frau + 3 Zeilen) und Frankierzeilen sind nie der Absender
_RECIPIENT_START = re.compile(r"^(?:herr|herrn|frau|familie|monsieur|madame|mr\.?|mrs\.?|ms\.?)\b", re.I)
_FRANKING = re.compile(r"(post\s*ch\s*ag|\bp\.\s?p\.|a-?priority|b-?economy|\bpriority\b|\beconomy\b)", re.I)


def letter_lines(text: str, max_lines: int | None = None) -> list[str]:
    """Nicht-leere Zeilen ohne Empfaengerblock und Frankierzeilen."""
    lines = [l.strip() for l in text.splitlines() if l.strip()]
    out, skip = [], 0
    for l in lines:
        if _RECIPIENT_START.match(l):
            skip = 4
        if skip:
            skip -= 1
            continue
        if _FRANKING.search(l):
            continue
        out.append(l)
    return out[:max_lines] if max_lines else out


_MONEY_AT_END = re.compile(r"\d[.,]\d{2}\s*(?:chf|eur|fr\.)?\s*$", re.I)


def ocr_fix(name: str) -> str:
    """Typische OCR-Fehler in Namen: 'iiiGENERALI' -> 'GENERALI', 'MIGR0L' -> 'MIGROL', 'B1llag' -> 'Billag'."""
    name = re.sub(r"(?<![^\W\d_])[a-z~]{1,3}(?=[A-ZÄÖÜ]{4,}\b)", "", name)
    def word(m: re.Match) -> str:
        w = m.group(0)
        if sum(c.isalpha() for c in w) < 3 or not re.search(r"[^\W\d_]", w[-1] + w[0]):
            return w
        up = sum(c.isupper() for c in w if c.isalpha()) > sum(c.islower() for c in w if c.isalpha())
        return w.replace("0", "O" if up else "o").replace("1", "I" if up else "i").replace("5", "S" if up else "s")
    return re.sub(r"\b(?=\w*[^\W\d_]\w*[^\W\d_])(?=\w*[015])\w+\b", word, name)


def _clean(name: str) -> str:
    name = _TAGLINE.sub("", ocr_fix(name.strip(" :;-–—")))
    name = _TITLE_PREFIX.sub("", name)
    name = re.sub(r"\s+", " ", name).strip()
    if ":" in name and name.split(":")[-1].strip():
        name = name.split(":")[-1].strip()                         # 'Rechtlicher Sitz: Sunrise GmbH'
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
    lines = [_URL_OR_MAIL.sub(" ", l).strip() for l in letter_lines(text, max_lines)]
    out: list[tuple[float, str]] = []

    def consider(piece: str, idx: int, bonus: float = 0.0) -> None:
        piece = _clean(piece)
        if (not 3 <= len(piece) <= 60 or _PREP_START.match(piece) or _SKIP_START.match(piece)
                or _SLIP_LABEL.match(piece) or find_ibans(piece) or _JUNK.search(piece)):
            return
        core = _LEGAL.sub(" ", piece)
        if len(re.findall(r"[^\W\d_]", core)) < 3:
            return                                  # nur Rechtsform/Kuerzel, z. B. 'AG/AG2'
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
    out.sort(key=lambda x: -x[0])
    for k, (sc, name) in enumerate(out):
        longer = [(s2, n2) for s2, n2 in out if n2 != name and _norm(name) in _norm(n2) and s2 >= sc - 0.05]
        if longer:
            out[k] = (sc - 0.06, name)              # Teil eines laengeren Namens: der laengere gewinnt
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
    s = re.sub(r"(?<=[a-z])\.(?=[a-z]{2})", " ", s)     # 'smile.direct' -> 'smile direct', 'brack.ch' -> 'brack ch'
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
    # Wort des Namens am Anfang der Webadresse: 'emmenegger' ~ emmeneggerag.ch (nicht 'enter' ~ ...center.ch)
    return any(len(w) >= 4 and w not in _GENERIC and label.startswith(w) for w in n.split())


def _same(a: str, b: str) -> bool:
    na, nb = _norm(a), _norm(b)
    return bool(na and nb) and fuzz.token_set_ratio(na, nb) >= 90


def _token_match(n: str, kn: str) -> bool:
    """Alle (mind. 2) Woerter des Namens finden sich, hoechstens leicht verlesen, im Ordnernamen."""
    a = [w for w in n.split() if len(w) >= 4 and w not in _GENERIC]
    b = [w for w in kn.split() if len(w) >= 4]
    if len(a) < 2 or not b:
        return False
    best = [max(fuzz.ratio(w, v) for v in b) for w in a]
    return min(best) >= 80 and max(best) == 100


def _ocr_norm(s: str) -> str:
    return re.sub(r"[l1|!]", "i", s.replace("rn", "m").replace("0", "o").replace("vv", "w"))


def _acronym(name: str) -> str:
    words = [w for w in _norm(name).split() if w not in _SMALL and not _LEGAL.fullmatch(w)]
    return "".join(w[0] for w in words) if len(words) >= 2 else ""


def match_known(name: str, known: list[str], threshold: int = 88) -> str | None:
    n = _norm(name)
    if not n:
        return None
    # 'Neue Aargauer Bank AG' <-> Ordner 'NAB' (und umgekehrt)
    acr = _acronym(name)
    for k in known:
        kn = _norm(k)
        if acr and len(acr) >= 3 and kn == acr:
            return k
        if re.fullmatch(r"[a-z]{3,5}", n) and name.strip().isupper() and _acronym(k) == n:
            return k
    best: tuple[tuple[float, float], str] | None = None
    for k in known:
        kn = _norm(k)
        if not kn:
            continue
        score = (fuzz.token_set_ratio(n, kn), fuzz.ratio(n, kn))
        if score[0] < threshold and _token_match(n, kn):
            score = (threshold, fuzz.ratio(n, kn))   # 'Daniel Kahler' (OCR) ~ 'Daniel Kohler Garage'
        if score[0] < threshold:
            # OCR-Verwechslungen (l/i/1, rn/m, 0/o) ausgleichen: 'Bluewln' ~ 'Bluewin'
            on, ok = _ocr_norm(n), _ocr_norm(kn)
            score = (max(score[0], fuzz.token_set_ratio(on, ok) - 1), fuzz.ratio(on, ok))
        if score[0] >= threshold and (best is None or score > best[0]):
            best = (score, k)
    if best:
        return best[1]
    # OCR-Reste vor dem Namen: 'Iigenerali' -> 'generali'
    m = re.match(r"^[il1|!]{1,3}(?=[a-z]{5})", n)
    if m:
        return match_known(n[m.end():], known, threshold)
    return None


# Woerter, die in Ordnernamen zu allgemein sind, um daran einen Lieferanten zu erkennen
_GENERIC = set("""ag gmbh sa sarl ltd inc llc kg co se nv bv srl spa holding group gruppe international
garage praxis gemeinde stadt kanton immobilie immobilien versicherung versicherungen krankenkasse schweiz swiss
suisse service services center bank dr med dent und der die das fur von neuer neu ordner alt archiv allgemein
verwaltung wohnung the shop online software tools systems technology technologies schule klinik spital
apotheke polizei departement amt bundesamt verlag club ch de com net www info mail""".split())


_STREET = re.compile(r"(strasse|str|weg|gasse|platz|allee|rain|halde|ring)$")


def _tokens(name: str) -> list[str]:
    return [t for t in _norm(name).split() if t]


def _distinctive(folder: str) -> list[str]:
    """Markante Woerter eines Ordnernamens: >= 4 Zeichen, oder Kuerzel in Grossbuchstaben (CSS, TCS)."""
    upper = {w.lower() for w in re.findall(r"\b[A-ZÄÖÜ]{3,}\b", folder)}
    out = []
    for t in _tokens(folder):
        if t in _GENERIC or t.isdigit() or _STREET.search(t):
            continue
        if len(t) >= 4 or (len(t) == 3 and t in upper):
            out.append(t)
    return out


def _folder_from_top_lines(pages: list[str], known: list[str], own: set[str]) -> str | None:
    """Erstes markantes Wort eines Ordners steht in den ersten 3 Briefzeilen (Logo/Absender).

    'asga' -> 'ASGA Pensionskasse', 'Fidelity Funds' -> 'Fidelity Investments Luxembourg S.A'.
    """
    if not pages:
        return None
    top = [l for l in letter_lines(pages[0], 5) if not _ROLE_LABEL.search(l)][:3]
    top = [re.sub(r"\b(?:[A-Z]{1,2}-)?\d{4,5}\s+[^\W\d_][\w.-]*", " ", l) for l in top]   # PLZ + Ort weg
    # nur erstes Wort kurzer Bloecke (Logo/Absender: hoechstens 4 Woerter, Spalten durch 2+ Leerzeichen)
    pieces = [p for l in top for p in re.split(r"\s{2,}", l) if p.strip()]
    short = [p for p in pieces if _tokens(p) and len(p.split()) <= 4]
    words = {_tokens(p)[0] for p in short}
    words |= {w.lower() for p in short for w in re.findall(r"\b[A-ZÄÖÜ]{3,}\b", p)}   # Kuerzel: SBB, CSS
    upper_words = {w.lower() for w in re.findall(r"\b[A-ZÄÖÜ]{3,}\b", " ".join(top))}
    hits = []
    for k in known:
        d = _distinctive(k)
        if not d or d[0] in own:
            continue
        lead = [t for t in _tokens(k) if t not in _GENERIC and len(t) >= 2]
        if not lead or lead[0] != d[0]:
            continue                       # erstes Wort zu kurz/allgemein ('Joy Baden'): nicht eindeutig
        first = d[0]
        if first in words and (len(first) >= 4 or first in upper_words):
            hits.append((sum(t in words for t in d), -len(k), k))
    return max(hits)[2] if hits else None


def _folder_from_domain(domains: list[str], known: list[str], prefer: str = "") -> str | None:
    for d in domains:
        hits = [k for k in known if _distinctive(k) and _matches_domain(k, d)]
        if hits:
            if prefer:
                m = match_known(prefer, hits)
                if m:
                    return m
            return min(hits, key=len)
    return None


def find_supplier(pages: list[str], known: list[str] | None = None, aliases: dict[str, str] | None = None,
                  own_names: list[str] | None = None) -> SupplierGuess | None:
    """Ersteller des Dokuments.

    pages: Texte der Seiten. known: Namen bestehender Ablage-Ordner.
    aliases: Name -> Ordner (aus lieferanten.json), z. B. {'Elektroberatungscenter': 'Bänziger + Zollinger GMBH'}.
    own_names: eigene Namen (Empfaenger), die nie als Lieferant gelten.
    """
    known = known or []
    aliases = {_norm(a): f for a, f in (aliases or {}).items() if _norm(a)}
    own = {t for n in (own_names or []) for t in _tokens(n)}
    cands: list[SupplierGuess] = []   # Reihenfolge = Vorrang bei gleicher Sicherheit

    domains = [tok[4:] for t in pages for tok in sorted(fingerprint(t)) if tok.startswith("dom:")]
    # 'RechnungsstellerIn' (Tiers-garant-Rechnung): die Zeile darunter ist der Ersteller
    if pages:
        ls = letter_lines(pages[0], 25)
        for i, l in enumerate(ls[:-1]):
            if re.match(r"rechnungssteller(?:in)?\b", l, re.I):
                name = _clean(re.split(r"\s{2,}", ls[i + 1])[0])
                if len(re.findall(r"[^\W\d_]", name)) >= 4:
                    cands.append(SupplierGuess(name, 0.85, "Rechnungssteller", detected=name))
                break
    for t in pages:
        hc = [(sc, n) for sc, n in header_candidates(strip_payment_slip(t))
              if not (own and set(_tokens(n)) <= own)]
        if not any(any(_matches_domain(n, d) for d in domains) for _, n in hc):
            # Name ohne Rechtsform im Kopf, der zur Webadresse passt ('Voegtlin-Meyer' ~ voegtlin-meyer.ch)
            for l in letter_lines(t, 6):
                if _ROLE_LABEL.search(l):
                    continue                        # 'Rechnungsstelle: ...' ist nicht der Ersteller
                for piece in _SPLIT.split(_URL_OR_MAIL.sub(" ", l)):
                    piece = _clean(piece)
                    if 3 <= len(piece) <= 40 and any(_matches_domain(piece, d) for d in domains):
                        hc.insert(0, (3.5, _pretty(piece)))
                        break
                else:
                    continue
                break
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

    # Telefonnummern, Mailadressen, 'PLZ Ort' usw. sind nie ein Lieferant (egal aus welcher Quelle)
    for c in cands:
        c.detected = c.name = _pretty(ocr_fix(c.detected))
    cands = [c for c in cands if c.detected and not _JUNK.search(c.detected)
             and len(re.findall(r"[^\W\d_]", c.detected)) >= 3]

    # Uebereinstimmung zweier Quellen erhoeht die Sicherheit
    for a in cands:
        if any(b is not a and _same(a.detected, b.detected) for b in cands):
            a.confidence = max(a.confidence, 0.9)

    # Aliase aus lieferanten.json (Name oder Webadresse -> Ordner)
    if aliases:
        labels = {_norm(d.split(".")[0]) for d in domains}
        for c in cands:
            key = _norm(c.detected)
            folder = aliases.get(key) or next((f for a, f in aliases.items() if _same(a, c.detected)), None)
            if folder:
                c.folder, c.name, c.confidence = folder, folder, max(c.confidence, 0.95)
        if not any(c.folder for c in cands):
            hit = next((f for a, f in aliases.items() if a.replace(" ", "") in labels), None)
            if hit:
                cands.insert(0, SupplierGuess(hit, 0.95, "Alias (Webadresse)", folder=hit, detected=hit))

    role_text = _norm(" ".join(l for l in (letter_lines(pages[0], 25) if pages else []) if _ROLE_LABEL.search(l)))
    if known:
        for c in cands:
            if c.folder:
                continue
            if c.source == "Webadresse" and set(_tokens(c.detected)) & set(role_text.split()):
                continue                     # Webadresse der Rechnungsstelle, nicht des Erstellers
            if (folder := match_known(c.detected, known)):
                c.folder, c.name = folder, folder
                # Domain + Ordner reicht nicht gegen einen Briefkopf mit Rechtsform (0.8)
                floor = (0.0 if "Abrechnungsdienst" in c.source
                         else 0.7 if c.source == "Webadresse" else 0.85)
                c.confidence = min(0.97, max(c.confidence + 0.15, floor))
        # Logo/erste Zeilen nennen einen bestehenden Ordner (staerkstes Signal)
        top = _folder_from_top_lines(pages, known, own)
        if top and not any(c.folder == top for c in cands):
            cands.insert(0, SupplierGuess(top, 0.96, "Ordner (Kopfzeilen)", folder=top, detected=top))
        elif top:
            for c in cands:
                if c.folder == top:
                    c.confidence = max(c.confidence, 0.96)
        # Webadresse passt zu einem bestehenden Ordner (css.ch -> 'CSS Versicherung', yallo.ch -> 'yallo')
        dom = _folder_from_domain(domains, known, cands[0].detected if cands else "")
        if dom and _distinctive(dom) and _distinctive(dom)[0] in role_text.split():
            dom = None                       # Webadresse gehoert der Rechnungsstelle, nicht dem Ersteller
        if dom and not any(c.folder == dom for c in cands):
            cands.insert(0, SupplierGuess(dom, 0.88, "Ordner (Webadresse)", folder=dom, detected=dom))
        if not any(c.folder for c in cands) and pages:
            # ganzer Ordnername (mehrere Woerter) im Briefkopf
            head = _norm("\n".join(l for l in letter_lines(pages[0], 12) if not _ROLE_LABEL.search(l)))
            hits = [k for k in known if len(_tokens(k)) >= 2 and _distinctive(k)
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


_PERSON_WORD = re.compile(r"^[A-ZÄÖÜ][a-zäöüéèàß]+(?:-[A-ZÄÖÜ][a-zäöüéèàß]+)?$|^[A-ZÄÖÜ]{2,}$")


def find_person(text: str) -> str | None:
    """Absender als Person (Lebenslauf, Bewerbung): 2-3 grossgeschriebene Woerter in den ersten Zeilen."""
    for line in letter_lines(text, 4):
        for piece in re.split(r"\s{2,}|,\s", line):
            words = piece.split()
            if 2 <= len(words) <= 3 and all(_PERSON_WORD.match(w) for w in words) \
                    and not _LEGAL.search(piece) and not _ORGWORD.search(piece):
                return _pretty(piece)
    return None
