"""Dokumenttyp erkennen: Rechnung, Mahnung, Vertrag, Anleitung, Infoschreiben, ...

Die Typen stehen in dokumenttypen.json im Datenverzeichnis (%APPDATA%\\rechnungs-sortierer).
Die Datei wird beim ersten Lauf angelegt und kann frei bearbeitet werden.

Aufbau je Typ:
  "stark":    eindeutige Stichwoerter (+3, im Kopf der ersten Seite doppelt)
  "schwach":  Hinweise (+1, im Kopf doppelt)
  "vorrang":  optional, Zusatzpunkte wenn ein starkes Stichwort trifft (z. B. Mahnung vor Rechnung,
              weil eine Mahnung auch das Wort 'Rechnung' enthaelt)
  "gegen":    optional, Woerter, die gegen diesen Typ sprechen (-3 je Treffer, im Kopf doppelt),
              z. B. Infoschreiben gegen 'rechnungsnummer'
  "leistung": optional, false = keine Leistungsart/Leistung bestimmen (z. B. Lebenslauf)
  "ersteller": optional, "person" = Ersteller ist die Person im Kopf (Lebenslauf, Bewerbung)
Stichwoerter im Kopf zaehlen doppelt, auf Seite 1 einfach, nur auf Folgeseiten (AGB, Beilagen) 0.4-fach.
  "ordner":   optional, Ordnername in der Ablage (Standard: Name des Typs)
  "name_lang", "name_kurz": optional, eigene Namensvorlagen nur fuer diesen Typ
Stichwoerter wie in kategorien.json: am Wortanfang, mit * davor auch mitten im Wort,
kurze Woerter (bis 4 Zeichen) nur als ganzes Wort.
Trifft kein Typ, wird "Sonstiges" verwendet.
"""
from __future__ import annotations

import json
import re
from dataclasses import dataclass, field
from pathlib import Path

from app.recognition.category import _found, upgrade_config

W_STRONG, W_WEAK, W_AGAINST, HEAD_FACTOR, HEAD_LINES, LATER_FACTOR = 3, 1, 3, 2, 15, 0.4
MIN_SCORE = 3
FALLBACK = "Sonstiges"
DOCTYPES_VERSION = 5
_LETTER = re.compile(r"(sehr geehrte|guten tag|liebe kundin|lieber kunde|liebe mitglieder|liebe[r]? [A-ZÄÖÜ]|"
                     r"dear\s|madame, monsieur)", re.I)

DEFAULT_DOCTYPES: dict[str, dict] = {
    "Rechnung": {
        "stark": ["rechnung", "*steuerrechnung", "*prämienrechnung", "*schlussrechnung", "*teilrechnung",
                  "*jahresrechnung", "*stromrechnung", "*abrechnung", "invoice", "facture", "fattura",
                  "*schaftsrechnung", "*beitragsrechnung", "mitgliederrechnung", "*vertragsrechnung",
                  "honorarnote", "werkstatt rechnung", "werkstattrechnung", "*rechnung nr"],
        "schwach": ["zahlbar bis", "zahlbar innert", "zahlteil", "empfangsschein", "einzahlungsschein",
                    "total chf", "rechnungsbetrag", "betrag inkl", "mwst"],
    },
    "Mahnung": {
        "vorrang": 3,
        "stark": ["mahnung", "zahlungserinnerung", "letzte mahnung", "rappel", "sollecito", "payment reminder",
                  "betreibungsandrohung", "erinnerungsschreiben", "zahlungsaufforderung"],
        "schwach": ["überfällig", "ausstehend", "noch nicht beglichen", "mahngebühr", "offener betrag"],
    },
    "Gutschrift": {
        "vorrang": 3,
        "stark": ["gutschrift", "rückerstattung", "credit note", "note de crédit"],
        "schwach": ["zu ihren gunsten", "wird ihnen überwiesen", "erstattung"],
    },
    "Offerte": {
        "vorrang": 2,
        "stark": ["offerte", "kostenvoranschlag", "devis", "quotation", "angebot nr", "unser angebot vom"],
        "schwach": ["angebot", "gültig bis", "unverbindlich", "freibleibend"],
    },
    "Auftragsbestätigung": {
        "vorrang": 2,
        "stark": ["auftragsbestätigung", "bestellbestätigung", "buchungsbestätigung", "order confirmation",
                  "reservationsbestätigung"],
        "schwach": ["vielen dank für ihre bestellung", "ihre bestellung", "ihre buchung"],
    },
    "Lieferschein": {
        "vorrang": 2,
        "stark": ["lieferschein", "packzettel", "delivery note", "bulletin de livraison"],
        "schwach": ["geliefert", "lieferadresse", "anzahl kolli"],
    },
    "Quittung": {
        "vorrang": 1,
        "stark": ["quittung", "kassenbon", "kassenbeleg", "zahlungsbestätigung", "receipt"],
        "schwach": ["bar bezahlt", "betrag erhalten", "kartenzahlung"],
    },
    "Vertrag": {
        "vorrang": 1,
        "gegen": ["lebenslauf", "curriculum vitae", "*vertragsrechnung", "rechnungs-nr", "rechnungsnummer"],
        "stark": ["vertrag", "vereinbarung", "*vertrag", "contract", "contrat", "abonnementsvertrag"],
        "schwach": ["vertragsbeginn", "laufzeit", "unterschrift", "vertragsparteien", "kündigungsfrist"],
    },
    "Vertragsänderung": {
        "vorrang": 2,
        "stark": ["vertragsänderung", "änderung ihres abonnements", "abo-änderung", "nachtrag"],
        "schwach": ["ab sofort", "neu gilt"],
    },
    "Kündigung": {
        "vorrang": 3,
        "gegen": ["vollmacht", "verlängerung", "verlängert", "rechnungsbetrag"],
        "stark": ["kündigung", "kündigungsbestätigung", "résiliation", "disdetta", "cancellation"],
        "schwach": ["per ende", "kündigen", "beendigung"],
    },
    "Police": {
        "vorrang": 2,
        "stark": ["police", "versicherungspolice", "versicherungsnachweis", "versicherungsausweis",
                  "*police"],
        "gegen": ["prämienrechnung", "rechnungsperiode", "offener betrag", "zahlteil", "fällig am"],
        "schwach": ["versicherungsbeginn", "versicherungssumme", "deckung", "versicherte person"],
    },
    "Kontoauszug": {
        "vorrang": 2,
        "stark": ["kontoauszug", "*auszug", "vermögensausweis", "depotauszug", "zinsausweis",
                  "kontoabschluss", "account statement"],
        "schwach": ["saldo", "valuta", "buchungstext", "gutschrift"],
        # Kreditkarten-Monatsabrechnung gilt als Rechnung (wie TopCard)
        "gegen": ["kontolimite", "kartenlimite", "kartentotal", "rechnungssaldo", "kreditkartenabrechnung",
                  "monatsrechnung"],
    },
    "Lohnausweis": {
        "vorrang": 3,
        "stark": ["lohnausweis", "lohnabrechnung", "salärabrechnung", "*lohnabrechnung",
                  "rentenbescheinigung"],
        "schwach": ["bruttolohn", "nettolohn", "ahv", "pensionskasse"],
    },
    "Steuerdokument": {
        "vorrang": 2,
        "stark": ["veranlagungsverfügung", "steuererklärung", "einschätzungsentscheid", "steuerausweis",
                  "*veranlagung", "wertschriftenverzeichnis"],
        "schwach": ["steuerbares einkommen", "steuerperiode", "steuerverwaltung"],
    },
    "Bescheinigung": {
        "vorrang": 1,
        "stark": ["bescheinigung", "bestätigung", "zertifikat", "attest", "nachweis", "zeugnis",
                  "certificate"],
        "schwach": ["hiermit bestätigen", "wird bestätigt"],
    },
    "Garantie": {
        "vorrang": 2,
        "stark": ["garantieschein", "garantiekarte", "garantie", "warranty", "gewährleistung"],
        "schwach": ["seriennummer", "kaufdatum"],
    },
    "Anleitung": {
        "vorrang": 2,
        "stark": ["bedienungsanleitung", "gebrauchsanweisung", "anleitung", "benutzerhandbuch", "handbuch",
                  "installationsanleitung", "montageanleitung", "user manual", "quick start", "kurzanleitung",
                  "montage", "assembly", "stückliste", "parts list", "packungsbeilage", "fachinformation",
                  "patienteninformation", "beipackzettel", "hilfsstoffe", "dosierung/anwendung"],
        "schwach": ["sicherheitshinweise", "inbetriebnahme", "schritt 1", "fehlerbehebung", "technische daten"],
    },
    "Infoschreiben": {
        "stark": ["informationsschreiben", "wichtige informationen", "wir informieren", "newsletter",
                  "preisänderung", "preisanpassung", "änderung der agb", "änderungen der agb", "benachrichtigung",
                  "hauptversammlung", "generalversammlung", "merkblatt", "bekanntmachung", "rundschreiben",
                  "anteilinhaber", "einladung zur"],
        "schwach": ["information", "informieren", "mitteilung", "hinweis", "beachten sie", "sehr geehrte",
                    "freundliche grüsse", "freundlichen grüssen", "freundlichen grüßen"],
        "gegen": ["rechnungsnummer", "rechnungsdatum", "rechnungsbetrag", "total chf", "zahlbar bis",
                  "zahlbar innert", "zahlteil", "fällig"],
    },
    "Lebenslauf": {
        "vorrang": 6, "leistung": False, "ersteller": "person",
        "stark": ["lebenslauf", "curriculum vitae", "cv", "beruflicher werdegang", "berufserfahrung",
                  "berufliche erfahrung", "meine erfahrung", "was meine arbeitskollegen"],
        "schwach": ["personalien", "ausbildung", "weiterbildung", "sprachkenntnisse", "it-kenntnisse", "edv-kenntnisse",
                    "hobbys", "interessen", "geburtsdatum", "zivilstand", "nationalität", "referenzen"],
        "gegen": ["rechnungsnummer", "zahlbar bis"],
    },
    "Bewerbung": {
        "vorrang": 5, "leistung": False, "ersteller": "person",
        "stark": ["bewerbung", "bewerbungsschreiben", "motivationsschreiben", "bewerbe mich", "ihre stelle",
                  "berufseinstieg", "persönlich kennenlernen", "persönlich kennenzulernen", "meine bewerbung",
                  "stellenausschreibung"],
        "schwach": ["stelleninserat", "vorstellungsgespräch", "eintrittstermin", "studium", "praktikum",
                    "teamwork"],
    },
    "Ausweis": {
        "vorrang": 3,
        "stark": ["ausweis", "führerausweis", "permis de conduire", "driving licence", "identitätskarte",
                  "reisepass", "vorsorgeausweis"],
        "schwach": ["geburtsdatum", "ausstelldatum", "ablaufdatum", "ahv-nummer", "gültig bis", "mitgliederausweis"],
        "gegen": ["rechnungsnummer", "zahlbar bis", "zahlteil", "*schaftsrechnung", "einzahlungsschein",
                  "sehr geehrte", "sehr geehrter"],
    },
    "Gutschein": {
        "vorrang": 3, "leistung": False,
        "stark": ["gutschein", "voucher", "geschenkkarte", "bon cadeau", "geschenkgutschein"],
        "schwach": ["einlösbar", "geburtstag"],
    },
    "Formular": {
        "vorrang": 2, "leistung": False,
        "stark": ["formular", "antrag", "personalienblatt", "vollmacht", "einverständniserklärung",
                  "*erklärung für", "anmeldeformular", "bitte ausfüllen", "*vollmacht"],
        "schwach": ["ort, datum", "unterschrift", "bitte zurücksenden", "ausfüllen"],
        "gegen": ["sehr geehrte", "sehr geehrter"],
    },
    "Arbeitszeugnis": {
        "vorrang": 6, "leistung": False,
        "stark": ["arbeitszeugnis", "zwischenzeugnis", "arbeitsbestätigung", "schlusszeugnis"],
        "schwach": ["war vom", "tätig", "verlässt uns", "wünschen wir"],
    },
    "AGB": {
        "vorrang": 1,
        "stark": ["allgemeine geschäftsbedingungen", "agb", "nutzungsbedingungen", "datenschutzerklärung",
                  "versicherungsbedingungen", "avb"],
        "schwach": ["geltungsbereich", "haftung", "gerichtsstand"],
    },
    "Bericht": {
        "vorrang": 2,
        "stark": ["bericht", "*bericht", "befund", "gutachten", "protokoll", "prüfbericht", "arztbericht",
                  "sicherheitsnachweis"],
        "schwach": ["ergebnis", "beurteilung", "empfehlung"],
    },
}


@dataclass
class DocTypeGuess:
    name: str
    confidence: float
    hits: list[str]
    alternatives: list[str] = field(default_factory=list)
    spec: dict = field(default_factory=dict)        # Eintrag aus dokumenttypen.json (Ordner, Vorlagen)

    @property
    def folder(self) -> str:
        return self.spec.get("ordner") or self.name

    @property
    def wants_service(self) -> bool:
        if self.name == FALLBACK and "leistung" not in self.spec:
            return False                      # unbekannter Typ: keine Leistung raten
        return self.spec.get("leistung", True) is not False


def doctypes_path() -> Path:
    from app.settings import data_dir
    return data_dir() / "dokumenttypen.json"


def load_doctypes(path: Path | None = None) -> dict[str, dict]:
    path = path or doctypes_path()
    hint = __doc__.split("Aufbau je Typ:")[1].strip().splitlines()
    if path.exists():
        raw = json.loads(path.read_text(encoding="utf-8"))
        if raw.get("_version", 0) < DOCTYPES_VERSION:
            upgrade_config(raw, DEFAULT_DOCTYPES, ["dokumenttypen_v1.json", "dokumenttypen_v2.json",
                                                   "dokumenttypen_v3.json", "dokumenttypen_v4.json"])
            raw["_version"], raw["_hinweis"] = DOCTYPES_VERSION, hint
            path.write_text(json.dumps(raw, indent=2, ensure_ascii=False), encoding="utf-8")
        return {k: v for k, v in raw.items() if not k.startswith("_") and isinstance(v, dict)}
    data = {"_version": DOCTYPES_VERSION, "_hinweis": hint}
    data.update(DEFAULT_DOCTYPES)
    path.write_text(json.dumps(data, indent=2, ensure_ascii=False), encoding="utf-8")
    return dict(DEFAULT_DOCTYPES)


def add_doctype(name: str, path: Path | None = None) -> bool:
    """Neuen Dokumenttyp (von Hand in der Pruefmaske eingetragen) in dokumenttypen.json aufnehmen.

    Der Name selbst wird starkes Stichwort; weitere Stichwoerter koennen in der Datei ergaenzt werden.
    Liefert True, wenn neu angelegt.
    """
    name = name.strip()
    if not name:
        return False
    path = path or doctypes_path()
    load_doctypes(path)                                   # sorgt fuer eine aktuelle Datei
    raw = json.loads(path.read_text(encoding="utf-8"))
    if any(k.lower() == name.lower() for k in raw if not k.startswith("_")):
        return False
    raw[name] = {"stark": [name.lower()], "schwach": [], "gegen": [], "_angelegt": "von Hand in der Pruefmaske"}
    path.write_text(json.dumps(raw, indent=2, ensure_ascii=False), encoding="utf-8")
    return True


def _has_invoice_signal(text: str) -> bool:
    from app.recognition.fields import find_amount, find_invoice_number
    return bool(find_amount(text) or find_invoice_number(text))


def find_doctype(text: str, doctypes: dict[str, dict] | None = None, first_page: str | None = None) -> DocTypeGuess:
    """Bester Dokumenttyp; ohne Treffer 'Sonstiges' mit niedriger Sicherheit.

    first_page: Text der ersten Seite. Stichwoerter, die nur auf Folgeseiten stehen, zaehlen weniger.
    """
    types = doctypes if doctypes is not None else load_doctypes()
    first = first_page if first_page is not None else text
    head = "\n".join([l for l in first.splitlines() if l.strip()][:HEAD_LINES])
    scored = [x for x in score_doctypes(text, types, first) if x[0] >= MIN_SCORE]
    if not scored:
        # Brief ohne erkennbaren Typ (Anrede, keine Rechnungsmerkmale) -> Infoschreiben, unsicher
        if "Infoschreiben" in types and _LETTER.search(head) and not _found(
                types["Infoschreiben"].get("gegen", []), first):
            return DocTypeGuess("Infoschreiben", 0.3, ["Brief ohne Typmerkmale"], spec=types["Infoschreiben"])
        return DocTypeGuess(FALLBACK, 0.2, [], spec=types.get(FALLBACK, {}))
    best, second = scored[0][0], (scored[1][0] if len(scored) > 1 else 0)
    conf = round(min(0.95, best / (best + second + 3)), 2)
    alts = [n for s, n, _ in scored[1:3] if s >= best * 0.5]
    return DocTypeGuess(scored[0][1], conf, scored[0][2], alts, types[scored[0][1]])


def score_doctypes(text: str, types: dict, first_page: str | None = None) -> list[tuple[float, str, list[str]]]:
    """Punkte aller Typen (absteigend) mit den Treffern - auch fuer 'Erkennung erklaeren'."""
    first = first_page if first_page is not None else text
    head = "\n".join([l for l in first.splitlines() if l.strip()][:HEAD_LINES])

    def factor(k: str) -> float:
        if _found([k], head):
            return HEAD_FACTOR
        return 1.0 if _found([k], first) else LATER_FACTOR

    scored: list[tuple[float, str, list[str]]] = []
    for name, spec in types.items():
        score, hits = 0.0, []
        strong = _found(spec.get("stark", []), text)
        for k in strong:
            score += W_STRONG * factor(k)
            hits.append(k)
        for k in _found(spec.get("schwach", []), text):
            score += W_WEAK * factor(k)
            hits.append(k)
        if strong and any(factor(k) >= HEAD_FACTOR for k in strong):
            score += float(spec.get("vorrang", 0))      # Vorrang nur bei Titel/Kopf, nicht bei Erwaehnung im Text
        for k in _found(spec.get("gegen", []), text):
            score -= W_AGAINST * factor(k)
            hits.append(f"gegen:{k}")
        if name == "Rechnung" and score > 0 and not _has_invoice_signal(text):
            score = 0.0                             # weder Betrag noch Rechnungsnummer: keine Rechnung
            hits.append("kein Betrag/keine Nummer")
        if hits:
            scored.append((round(score, 1), name, hits))
    scored.sort(key=lambda x: -x[0])
    return scored
