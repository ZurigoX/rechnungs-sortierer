"""Leistungsart (Kategorie) eines Dokuments erkennen: Internet & TV, Handy, Strom, ...

Die Kategorien stehen in kategorien.json im Datenverzeichnis
(%APPDATA%\\rechnungs-sortierer). Die Datei wird beim ersten Lauf mit Standardwerten
angelegt und kann frei bearbeitet werden (Kategorien hinzufuegen, umbenennen, loeschen).

Aufbau je Kategorie:
  "lieferanten": Namensteile von Lieferanten, die (fast) nur diese Leistung anbieten (+4)
  "stark":       eindeutige Stichwoerter (+3)
  "schwach":     Hinweise (+1)
  "kontext":     optional; Kategorie zaehlt nur, wenn mind. eines dieser Woerter vorkommt
  "gegen":       optional; Woerter, die gegen diese Kategorie sprechen (-3 je Treffer)
  "vorrang":     optional; Zusatzpunkte, wenn ein starkes Stichwort trifft
  "leistungen":  optional; genauere Leistung -> Stichwoerter, z. B. "Halbtax-Abo": ["halbtax"]
                 (Reihenfolge = Vorrang; mehrere Treffer werden mit ' + ' verbunden, max. 3)
                 Platzhalter {Jahr} im Namen wird mit dem Jahr aus dem Dokument gefuellt,
                 z. B. "Provisorische Steuerrechnung {Jahr}" -> "Provisorische Steuerrechnung 2026"
                 Woerter mit ! davor schliessen die Leistung aus:
                 "Provisorische Steuerrechnung {Jahr}": ["provisorische", "!definitive"]
Stichwoerter muessen am Wortanfang stehen ('strom' trifft 'Stromrechnung', nicht 'Ökostrom').
Mit * davor duerfen sie auch mitten im Wort stehen ('*strom' trifft auch 'Ökostrom').
Kurze Stichwoerter (bis 4 Zeichen, z. B. 'tv', 'kwh') muessen ein ganzes Wort sein.
Gross-/Kleinschreibung spielt keine Rolle.
"""
from __future__ import annotations

import json
import re
from dataclasses import dataclass, field
from pathlib import Path

W_SUPPLIER, W_STRONG, W_WEAK, W_AGAINST = 4, 3, 1, 3
MIN_SCORE = 3

_AUTO = ["fahrzeug", "kontrollschild", "kennzeichen", "km-stand", "kilometerstand", "fahrgestell",
         "garage", "auto", "pw ", "personenwagen", "chassis", "stammnummer", "typenschein",
         "bmw", "audi", "vw", "volkswagen", "mercedes", "toyota", "skoda", "škoda", "opel", "ford", "renault",
         "peugeot", "fiat", "tesla", "volvo", "hyundai", "kia", "mazda", "seat", "subaru", "nissan", "citroën",
         "porsche", "dacia", "suzuki", "mini", "cupra"]

DEFAULT_CATEGORIES: dict[str, dict[str, list[str]]] = {
    "Internet & TV": {
        "gegen": ["internetseite", "internetseiten", "internetauftritt"],
        "lieferanten": ["init7", "quickline", "netplus", "upc"],
        "stark": ["internet", "glasfaser", "breitband", "fernsehen", "blue tv", "festnetz", "router",
                  "tv-abo", "tv abo", "*internet-abo", "*kabelanschluss", "kabel-tv", "cable tv"],
        "schwach": ["tv", "fiber", "wlan", "wifi", "download", "mbit", "gbit"],
    },
    "Handy": {
        "lieferanten": ["yallo", "lebara", "m-budget mobile", "coop mobile", "aldi suisse mobile",
                        "talktalk", "digital republic"],
        "stark": ["mobile", "mobilabo", "mobil-abo", "handy", "natel", "roaming", "sim-karte", "esim",
                  "mobilnummer", "mobile services"],
        "schwach": ["sim", "sms", "anrufe", "datenvolumen", "gesprächsminuten", "*mobil"],
    },
    "Strom": {
        "lieferanten": ["ewz", "ekz", "bkw", "ckw", "iwb", "axpo", "groupe e", "romande energie",
                        "aew energie", "sak", "ebm", "elektrizitätswerk"],
        "stark": ["kwh", "stromrechnung", "elektrizität", "netznutzung", "energielieferung",
                  "*stromverbrauch", "hochtarif", "niedertarif"],
        "schwach": ["strom", "*strom", "energie", "zählerstand", "zähler"],
    },
    "Heizung & Gas": {
        "vorrang": 3,
        "lieferanten": ["erdgas", "energie 360", "migrol", "elcotherm", "elco", "fux tank"],
        "stark": ["heizöl", "fernwärme", "erdgas", "gasverbrauch", "heizkosten", "pellets", "kaminfeger",
                  "heizöltank", "heizoeltank", "tankrevision", "*kessel", "brenner", "heizungsanlage",
                  "wärmepumpe", "heizung"],
        "schwach": ["gas", "heizung", "wärme"],
    },
    "Wasser & Abfall": {
        "lieferanten": [],
        "stark": ["wasserverbrauch", "abwasser", "kehricht", "abfallgebühr", "grundgebühr wasser",
                  "wasserzins"],
        "schwach": ["wasser", "abfall", "m3"],
    },
    "Miete & Nebenkosten": {
        "lieferanten": ["verwaltung", "immobilien"],
        "stark": ["mietzins", "nebenkosten", "nebenkostenabrechnung", "heiz- und nebenkosten",
                  "mietvertrag", "parkplatzmiete"],
        "schwach": ["miete", "wohnung", "liegenschaft", "akonto"],
    },
    "Auto Service": {
        "kontext": _AUTO,
        "lieferanten": [],
        "stark": ["service", "inspektion", "ölwechsel", "wartung", "serviceintervall", "reifenwechsel",
                  "radwechsel", "räderwechsel", "pneuwechsel", "mfk-vorbereitung", "bremsflüssigkeit"],
        "gegen": ["diagnose", "tacho", "defekt", "probleme"],
        "schwach": ["motoröl", "luftfilter", "pollenfilter", "zündkerze", "pneu", "reifen"],
    },
    "Auto Reparatur": {
        "kontext": _AUTO,
        "lieferanten": ["carrosserie", "karosserie"],
        "stark": ["reparatur", "karosserie", "carrosserie", "instandsetzung", "lackierung",
                  "windschutzscheibe", "unfallschaden", "*reparatur", "diagnose", "tacho",
                  "instrumentenkombination", "aus- und einbauen", "einbauen", "fahrzeugtest", "steuergerät",
                  "testmodul", "werkstatt rechnung", "werkstattrechnung"],
        "schwach": ["ersatzteil", "defekt", "ersetzen", "ersetzt", "schaden", "austausch", "arbeitszeit"],
    },
    "Auto Versicherung & Steuer": {
        "kontext": _AUTO,
        "lieferanten": ["strassenverkehrsamt", "strassenverkehrs- und schifffahrtsamt"],
        "vorrang": 3,
        "stark": ["motorfahrzeugsteuer", "verkehrssteuer", "motorfahrzeugversicherung",
                  "autoversicherung", "teilkasko", "vollkasko", "fahrzeugausweis", "police", "prämienrechnung"],
        "schwach": ["haftpflicht", "kasko", "bonus"],
    },
    "Treibstoff & Laden": {
        "lieferanten": ["tankstelle", "avia", "socar", "agrola", "migrolino", "bp ", "shell", "eniwa",
                        "tamoil"],
        "stark": ["benzin", "diesel", "bleifrei", "ladestation", "ladevorgang", "treibstoff"],
        "schwach": ["liter", "zapfsäule", "laden"],
    },
    "ÖV & Reisen": {
        "lieferanten": ["sbb", "bls", "postauto", "zvv", "swiss pass", "swiss international", "easyjet",
                        "edelweiss"],
        "stark": ["generalabonnement", "halbtax", "billett", "fahrausweis", "verbundabo", "flug",
                  "*-ticket", "hotel"],
        "schwach": ["ga", "abo", "reise", "zug", "buchung"],
    },
    "Zahnarzt": {
        "lieferanten": ["zahnärztekasse", "zahnarztpraxis", "zahnärzte", "dentalhygiene"],
        "stark": ["zahnarzt", "zahnärzt", "dental", "implantat", "prophylaxe", "zahnreinigung",
                  "dentalhygiene", "zahnbehandlung", "kieferorthop", "sso-tarif"],
        "schwach": ["krone", "füllung", "zahn", "röntgen"],
    },
    "Arzt & Spital": {
        "lieferanten": ["ärztekasse", "spital", "klinik", "kantonsspital", "universitätsspital",
                        "physiotherapie", "radiologie"],
        "stark": ["tarmed", "tardoc", "konsultation", "arztbesuch", "hausarzt", "physiotherapie",
                  "labor", "spitalaufenthalt", "ambulant", "stationär", "physio", "massagetechniken",
                  "tp-rechnung", "patientenkopie"],
        "schwach": ["arzt", "ärztin", "praxis", "behandlung", "diagnose", "patient"],
    },
    "Apotheke": {
        "lieferanten": ["apotheke", "amavita", "sunstore", "coop vitality", "zur rose", "drogerie"],
        "stark": ["medikament", "rezept", "pharmacode", "packungsgrösse"],
        "schwach": ["tabletten", "dosierung"],
    },
    "Vorsorge": {
        "vorrang": 3,
        "lieferanten": ["asga", "pensionskasse", "vita sammelstiftung", "swiss life", "swisslife",
                        "auffangeinrichtung", "ausgleichskasse", "vorsorgestiftung"],
        "stark": ["vorsorgeausweis", "pensionskasse", "bvg", "altersguthaben", "alterskapital", "säule 3a",
                  "3. säule", "freizügigkeit", "altersvorsorge", "ahv-beitr"],
        "schwach": ["altersrente", "invalidenrente", "einkauf", "vorsorge"],
    },
    "Krankenkasse": {
        "lieferanten": ["css", "helsana", "swica", "sanitas", "concordia", "visana", "assura", "kpt",
                        "atupri", "ökk", "sympany", "groupe mutuel", "egk", "aquilana"],
        "stark": ["prämienrechnung", "grundversicherung", "kvg", "vvg", "zusatzversicherung",
                  "leistungsabrechnung", "franchise", "selbstbehalt", "krankenversicherung"],
        "schwach": ["prämie", "versicherte person", "kostenbeteiligung"],
    },
    "Versicherung": {
        "lieferanten": ["mobiliar", "axa", "zurich", "allianz", "generali", "baloise", "helvetia",
                        "vaudoise", "smile.direct", "tcs"],
        "stark": ["hausrat", "privathaftpflicht", "gebäudeversicherung", "rechtsschutz",
                  "lebensversicherung", "police", "versicherungsprämie", "reiseversicherung"],
        "schwach": ["versicherung", "prämie", "deckung"],
    },
    "Steuern": {
        "lieferanten": ["steueramt", "steuerverwaltung"],
        "stark": ["steuerrechnung", "staatssteuer", "gemeindesteuer", "bundessteuer", "direkte bundessteuer",
                  "steuerperiode", "provisorische rechnung", "schlussrechnung steuer", "steuererklärung"],
        "schwach": ["steuer", "steuerbares einkommen"],
    },
    "Kreditkarte": {
        "vorrang": 6,
        "lieferanten": ["topcard", "viseca", "swisscard", "cembra", "cornèrcard", "cornercard", "boncard",
                        "postfinance card", "american express"],
        "stark": ["kreditkartenabrechnung", "*kartenabrechnung", "kreditkarte", "kartennummer", "mastercard",
                  "visa", "american express", "amex", "kartenlimite"],
        "schwach": ["limite", "mindestzahlung", "transaktionen", "verfügbarer betrag", "fremdwährung"],
    },
    "Bank & Gebühren": {
        "lieferanten": ["ubs", "postfinance", "raiffeisen", "kantonalbank", "credit suisse", "migros bank"],
        "stark": ["kontoauszug", "kontoführung", "depotgebühr", "zinsabschluss", "vermögensausweis"],
        "schwach": ["gebühr", "saldo", "zins"],
        "gegen": ["kreditkartenabrechnung"],
    },
    "Abos & Medien": {
        "lieferanten": ["netflix", "spotify", "disney", "tamedia", "ringier", "nzz", "serafe", "zattoo", "billag"],
        "stark": ["zeitung", "zeitschrift", "streaming", "radio- und fernsehabgabe", "serafe",
                  "jahresabo", "digitalabo"],
        "schwach": ["abonnement", "ausgabe", "magazin"],
    },
    "Handwerker & Haushalt": {
        "lieferanten": ["sanitär", "elektro", "malerei", "schreinerei", "gartenbau", "reinigung"],
        "stark": ["montage", "regiearbeit", "arbeitsstunden", "anfahrt", "materialkosten", "installation",
                  "reinigung", "servicemonteur", "haushaltapparate", "haushaltgeräte", "waschmaschine",
                  "wäschetrockner", "trockner", "kühlschrank", "geschirrspüler", "backofen", "abfluss",
                  "boiler", "entkalk", "sanitär", "spenglerei", "elektrische hausinstallation", "sicherheitskontrolle",
                  "reparaturzeit", "anfahrtsweg"],
        "schwach": ["monteur", "material", "stunden"],
    },
    "Einkauf": {
        "lieferanten": ["digitec", "galaxus", "brack", "amazon", "zalando", "ikea", "microspot", "interdiscount",
                        "media markt", "jumbo", "hornbach", "coop", "migros"],
        "stark": ["lieferschein", "bestellnummer", "bestellung", "versandkosten", "artikelnummer",
                  "rücksendung", "bestellt am", "versendet am", "internet-bestellung", "webshop", "onlineshop"],
        "schwach": ["artikel", "menge", "lieferung", "versand"],
    },
    "Bildung & Kinder": {
        "lieferanten": ["schule", "kita", "krippe", "musikschule", "hort", "universität", "hochschule"],
        "stark": ["schulgeld", "kursgebühr", "semestergebühr", "betreuungskosten", "elternbeitrag",
                  "lager", "studiengebühr"],
        "schwach": ["kurs", "unterricht", "lektion", "betreuung"],
    },
    "Mitgliedschaft & Verein": {
        "lieferanten": ["verein", "club", "fitness", "verband"],
        "stark": ["mitgliederbeitrag", "mitgliedsbeitrag", "jahresbeitrag", "mitgliedschaft"],
        "schwach": ["mitglied", "beitrag", "saison"],
    },
}


# Genauere Leistung je Kategorie (Stichwoerter wie oben; Reihenfolge = Vorrang)
DEFAULT_SERVICES: dict[str, dict[str, list[str]]] = {
    "Internet & TV": {"Internet": ["internet", "glasfaser", "breitband", "!internetseite"],
                      "TV": ["tv", "blue tv", "tv-abo", "tv abo", "fernsehen"], "Festnetz": ["festnetz"],
                      "Kabelanschluss": ["kabelanschluss", "*kabelanschluss"], "Router": ["router"]},
    "Handy": {"Mobile-Abo": ["mobile abo", "mobilabo", "mobil-abo", "natel", "mobile unlimited", "abo mobile",
                             "mobile services"],
              "Roaming": ["roaming"], "Prepaid-Aufladung": ["aufladung", "prepaid"],
              "Handy-Kauf": ["smartphone", "iphone", "galaxy"]},
    "Strom": {"Akonto Strom": ["akontorechnung", "akonto-rechnung", "teilrechnung", "abschlagsrechnung"],
              "Stromverbrauch": ["kwh", "stromverbrauch", "energielieferung", "elektrizität", "!akontorechnung"]},
    "Heizung & Gas": {"Tankrevision": ["tankrevision", "tankreinigung"],
                      "Heizungsservice": ["service-abo", "serviceabo", "*vertragsrechnung", "wartungsvertrag"],
                      "Heizöl": ["heizöl", "!tankrevision"], "Fernwärme": ["fernwärme"], "Gas": ["erdgas", "gasverbrauch"],
                      "Kaminfeger": ["kaminfeger"], "Pellets": ["pellets"]},
    "Wasser & Abfall": {"Wasser": ["wasserverbrauch", "wasserzins"], "Abwasser": ["abwasser"],
                        "Kehricht": ["kehricht", "abfallgebühr"]},
    "Miete & Nebenkosten": {"Nebenkostenabrechnung {Jahr}": ["nebenkostenabrechnung", "heiz- und nebenkosten"],
                            "Mietzins": ["mietzins"], "Parkplatzmiete": ["parkplatzmiete", "einstellplatz"]},
    "Auto Service": {"MFK": ["mfk"], "Service": ["service", "inspektion", "wartung"], "Ölwechsel": ["ölwechsel"],
                     "Reifenwechsel": ["reifenwechsel", "radwechsel", "räderwechsel", "pneuwechsel"],
                     "Reifeneinlagerung": ["einlagerung"]},
    "Auto Reparatur": {"Tachoersatz": ["tacho", "instrumentenkombination"], "Karosseriereparatur": ["karosserie", "carrosserie", "spenglerei", "unfallschaden"],
                       "Scheibenersatz": ["windschutzscheibe"], "Bremsen": ["bremse"],
                       "Reparatur": ["reparatur", "instandsetzung"]},
    "Auto Versicherung & Steuer": {"Motorfahrzeugsteuer {Jahr}": ["motorfahrzeugsteuer", "verkehrssteuer"],
                                   "Autoversicherung": ["motorfahrzeugversicherung", "autoversicherung",
                                                        "teilkasko", "vollkasko", "prämienrechnung", "police"]},
    "Treibstoff & Laden": {"Benzin": ["benzin", "bleifrei"], "Diesel": ["diesel"],
                           "Laden E-Auto": ["ladevorgang", "ladestation"]},
    "ÖV & Reisen": {"Halbtax-Abo": ["halbtax", "demi-tarif", "metà-prezzo"],
                    "GA": ["generalabonnement", "ga 1. klasse", "ga 2. klasse", "ga erwachsene"],
                    "Verbundabo": ["verbundabo", "netzpass", "zvv-abo", "libero-abo"],
                    "Velo-Pass": ["velo-pass", "velopass"],
                    "Billett": ["billett", "einzelbillett", "!halbtax", "!generalabonnement"],
                    "Flug": ["flug", "flight"], "Hotel": ["hotel", "übernachtung"]},
    "Zahnarzt": {"Dentalhygiene": ["dentalhygiene", "zahnreinigung", "prophylaxe"], "Implantat": ["implantat"],
                 "Krone": ["krone"], "Füllung": ["füllung"], "Wurzelbehandlung": ["wurzelbehandlung"],
                 "Kontrolle": ["kontrolle", "jahreskontrolle", "befundaufnahme"],
                 "Kieferorthopädie": ["kieferorthop"]},
    "Arzt & Spital": {"Physiotherapie": ["physiotherapie", "physio", "massagetechniken"], "Labor": ["labor"], "Spitalaufenthalt":
                      ["spitalaufenthalt", "stationär"], "Konsultation": ["konsultation", "arztbesuch"]},
    "Krankenkasse": {"Prämie": ["prämienrechnung", "prämie"],
                     "Leistungsabrechnung": ["leistungsabrechnung", "kostenbeteiligung"]},
    "Versicherung": {"Hausrat": ["hausrat"], "Privathaftpflicht": ["privathaftpflicht"],
                     "Gebäudeversicherung": ["gebäudeversicherung"], "Rechtsschutz": ["rechtsschutz"],
                     "Lebensversicherung": ["lebensversicherung"], "Reiseversicherung": ["reiseversicherung"]},
    "Vorsorge": {"Vorsorgeausweis {Jahr}": ["vorsorgeausweis"],
                 "Einkauf Pensionskasse": ["freiwilliger einkauf", "einkauf in die pensionskasse"],
                 "AHV-Beiträge": ["ahv-beitr", "ausgleichskasse"]},
    "Steuern": {"Definitive Steuerrechnung {Jahr}": ["definitive steuerrechnung", "definitive rechnung",
                                                     "schlussrechnung", "definitive steuerveranlagung",
                                                     "definitive veranlagung", "!provisorische steuerrechnung"],
                "Provisorische Steuerrechnung {Jahr}": ["provisorische", "!definitive steuerrechnung",
                                                        "!definitive steuerveranlagung", "!schlussrechnung"],
                "Direkte Bundessteuer": ["bundessteuer"],
                "Staats- und Gemeindesteuer": ["staatssteuer", "gemeindesteuer", "!direkte bundessteuer"]},
    "Kreditkarte": {"Kreditkartenabrechnung": ["kreditkartenabrechnung", "*kartenabrechnung",
                                               "monatsabrechnung", "abrechnung"]},
    "Bank & Gebühren": {"Kontoauszug": ["kontoauszug"], "Kontoführung": ["kontoführung"],
                        "Depotgebühr": ["depotgebühr"], "Vermögensausweis": ["vermögensausweis"]},
    "Abos & Medien": {"Serafe-Abgabe": ["serafe", "radio- und fernsehabgabe"],
                      "Radio- und TV-Gebühr": ["billag", "empfangsgebühr", "empfangsgebühren"], "Zeitungsabo": ["zeitung"],
                      "Streaming-Abo": ["netflix", "spotify", "disney", "zattoo"], "Zeitschrift": ["zeitschrift"]},
    "Bildung & Kinder": {"Kita": ["kita", "krippe", "betreuungskosten"], "Musikschule": ["musikschule"],
                         "Kurs": ["kursgebühr", "kurs"], "Lager": ["lager"], "Studiengebühr": ["semestergebühr",
                                                                                              "studiengebühr"]},
    "Mitgliedschaft & Verein": {"Mitgliederbeitrag {Jahr}": ["mitgliederbeitrag", "mitgliedsbeitrag", "jahresbeitrag"],
                                "Fitness-Abo": ["fitness"]},
}
for _cat, _svc in DEFAULT_SERVICES.items():
    DEFAULT_CATEGORIES[_cat]["leistungen"] = _svc

CATEGORIES_VERSION = 7


@dataclass
class CategoryGuess:
    name: str
    confidence: float
    hits: list[str]                                   # gefundene Stichwoerter (zur Kontrolle)
    alternatives: list[str] = field(default_factory=list)


def categories_path() -> Path:
    from app.settings import data_dir
    return data_dir() / "kategorien.json"


_HISTORY_DIR = Path(__file__).parent / "standard_historie"


def upgrade_config(raw: dict, defaults: dict, history_files: list[str]) -> None:
    """Konfigurationsdatei auf neuen Standard bringen, ohne eigene Aenderungen zu ueberschreiben.

    - fehlende Eintraege werden ergaenzt
    - Eintraege, die unveraendert einem frueheren Standard entsprechen, werden durch den neuen ersetzt
    - selbst geaenderte Eintraege bekommen nur fehlende Schluessel dazu
    """
    old_defaults = []
    for fn in history_files:
        f = _HISTORY_DIR / fn
        if f.exists():
            old_defaults.append(json.loads(f.read_text(encoding="utf-8")))
    for name, spec in defaults.items():
        if name not in raw:
            raw[name] = spec
        elif any(raw[name] == old.get(name) for old in old_defaults):
            raw[name] = spec
        elif isinstance(raw[name], dict):
            for key, val in spec.items():
                raw[name].setdefault(key, val)


def load_categories(path: Path | None = None) -> dict[str, dict[str, list[str]]]:
    """kategorien.json laden; fehlt sie, wird sie mit den Standardwerten angelegt."""
    path = path or categories_path()
    hint = __doc__.split("Aufbau je Kategorie:")[1].strip().splitlines()
    if path.exists():
        raw = json.loads(path.read_text(encoding="utf-8"))
        if raw.get("_version", 1) < CATEGORIES_VERSION:
            if raw.get("_version", 1) < 3:                    # v2 -> v3: {Jahr} ergaenzen
                v3 = json.loads((_HISTORY_DIR / "kategorien_v3.json").read_text(encoding="utf-8"))
                for name, spec in v3.items():
                    if isinstance(raw.get(name), dict):
                        _add_year_placeholders(raw[name].get("leistungen"), spec.get("leistungen", {}))
            upgrade_config(raw, DEFAULT_CATEGORIES, ["kategorien_v3.json", "kategorien_v4.json",
                                                     "kategorien_v5.json", "kategorien_v6.json"])
            raw["_version"], raw["_hinweis"] = CATEGORIES_VERSION, hint
            path.write_text(json.dumps(raw, indent=2, ensure_ascii=False), encoding="utf-8")
        return {k: v for k, v in raw.items() if not k.startswith("_") and isinstance(v, dict)}
    data = {"_version": CATEGORIES_VERSION, "_hinweis": hint}
    data.update(DEFAULT_CATEGORIES)
    path.write_text(json.dumps(data, indent=2, ensure_ascii=False), encoding="utf-8")
    return dict(DEFAULT_CATEGORIES)


def _add_year_placeholders(user: dict | None, default: dict) -> None:
    """Version 3: Standard-Leistungen haben {Jahr} bekommen. Unveraenderte alte Eintraege umbenennen."""
    if not isinstance(user, dict):
        return
    for new_name, kws in default.items():
        old_name = new_name.replace(" {Jahr}", "")
        if old_name != new_name and old_name in user and new_name not in user and user[old_name] == kws:
            items = [(new_name if k == old_name else k, v) for k, v in user.items()]
            user.clear()
            user.update(items)


_pattern_cache: dict[str, re.Pattern] = {}


def _pattern(keyword: str) -> re.Pattern:
    p = _pattern_cache.get(keyword)
    if p is None:
        kw = keyword.lower()
        inside = kw.startswith("*")
        kw = kw.lstrip("*")
        core = r"\s+".join(re.escape(part) for part in kw.split())
        left = "" if inside else r"(?<![^\W_])"
        right = r"(?![^\W_])" if len(kw) <= 4 else ""
        p = re.compile(left + core + right, re.I)
        _pattern_cache[keyword] = p
    return p


def _found(keywords: list[str], text: str) -> list[str]:
    """Treffer der positiven Stichwoerter ('!wort' wird ignoriert)."""
    return [k for k in keywords if k.strip() and not k.strip().startswith("!") and _pattern(k.strip()).search(text)]


def _against(keywords: list[str], text: str) -> list[str]:
    """Treffer der Gegenwoerter: Eintraege mit '!' davor."""
    return [k for k in keywords if k.strip().startswith("!") and len(k.strip()) > 1
            and _pattern(k.strip()[1:]).search(text)]


def find_category(text: str, supplier: str = "",
                  categories: dict[str, dict[str, list[str]]] | None = None,
                  first_page: str | None = None) -> CategoryGuess | None:
    """Beste Kategorie fuer den Dokumenttext; supplier = erkannter Lieferant (optional).

    first_page: Stichwoerter, die nur auf Folgeseiten stehen (AGB, Beilagen), zaehlen 0.4-fach.
    """
    cats = categories if categories is not None else load_categories()
    scored = [x for x in score_categories(text, supplier, cats, first_page) if x[0] >= MIN_SCORE]
    if not scored:
        return None
    best, second = scored[0][0], (scored[1][0] if len(scored) > 1 else 0)
    conf = round(min(0.95, best / (best + second + 3)), 2)
    alts = [n for s, n, _ in scored[1:3] if s >= best * 0.5]
    return CategoryGuess(scored[0][1], conf, scored[0][2], alts)


def score_categories(text: str, supplier: str, cats: dict,
                     first_page: str | None = None) -> list[tuple[float, str, list[str]]]:
    """Punkte aller Leistungsarten (absteigend) mit Treffern - auch fuer 'Erkennung erklaeren'."""
    first = first_page if first_page is not None else text

    def w(k: str) -> float:
        return 1.0 if _found([k], first) else 0.4
    scored: list[tuple[int, str, list[str]]] = []
    for name, spec in cats.items():
        if spec.get("kontext") and not _found(spec["kontext"], text):
            continue
        hits: list[str] = []
        score = 0
        sup = _found(spec.get("lieferanten", []), supplier) if supplier else []
        sup = sup or _found(spec.get("lieferanten", []), text[:600])   # Briefkopf
        if sup:
            score += W_SUPPLIER
            hits.append(f"Lieferant:{sup[0]}")
        strong = _found(spec.get("stark", []), text)
        for k in strong:
            score += W_STRONG * w(k)
            hits.append(k)
        for k in _found(spec.get("schwach", []), text):
            score += W_WEAK * w(k)
            hits.append(k)
        if strong:
            score += float(spec.get("vorrang", 0)) * max(w(k) for k in strong)
        for k in _found(spec.get("gegen", []), text):
            score -= W_AGAINST * w(k)
            hits.append(f"gegen:{k}")
        if hits:
            scored.append((round(score, 1), name, hits))
    scored.sort(key=lambda x: -x[0])
    return scored
