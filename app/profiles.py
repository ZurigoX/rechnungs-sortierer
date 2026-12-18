"""Profile: mehrere Empfaenger mit je eigener Ablage.

Ein Profil (z. B. "Familie") hat einen Eingangsordner, ein Archiv, einen Ordner fuer unbekannte
Dokumente und einen oder mehrere Empfaenger. Jeder Empfaenger hat eine eigene Ablage.
Gespeichert in settings.json unter "profile":

    "aktives_profil": "Familie",
    "profile": {
      "Familie": {
        "name_vorlage": "{Lieferant}_{Datum}_{Nummer}",
        "name_typen": {"Kontoauszug": "{Lieferant}_{Jahr}-{Monat}"},
        "metadaten_xml": true,                 (optional; fehlt = allgemeine Einstellung)
        "steuer_ordner": "C:\\Steuern", "steuer_unterordner": "{Steuerjahr}",   (Steuerunterlagen, optional)
        "eingang": "C:\\Scans\\Eingang", "archiv": "C:\\Scans\\Archiv", "unbekannt": "C:\\Scans\\Unbekannt",
        "empfaenger": [
          {"name": "Markus Zürcher", "namen": ["M. Zürcher"],
           "adressen": ["Baumgartenweg 1, 5300 Turgi", "Brühlstrasse 17, 5412 Gebenstorf"],
           "ablage": "C:\\Temp\\Test KI", "unbekannt": ""},
          {"name": "Anna Zürcher", "ablage": "D:\\Ablage Anna"}
        ]
      }
    }

Leere Felder fallen auf die allgemeinen Einstellungen zurueck (eingang, archiv, unbekannt).
Ohne Profile gilt wie bisher: eine Ablage (target_dir) und die eigenen Namen (eigene_namen).
"""
from __future__ import annotations

import re
from dataclasses import asdict, dataclass, field

from rapidfuzz import fuzz

from app.recognition.pagetypes import strip_payment_slip
from app.recognition.supplier import _norm
from app.settings import Settings


@dataclass
class Recipient:
    name: str
    ablage: str = ""
    namen: list = field(default_factory=list)   # weitere Schreibweisen, z. B. "M. Zürcher", Firmenname
    adressen: list = field(default_factory=list)  # alle Wohnadressen (frueher und heute)
    unbekannt: str = ""                          # Ordner fuer Dokumente ohne erkannten Lieferanten

    def variants(self) -> list[str]:
        return [n for n in [self.name, *self.namen] if n and n.strip()]


@dataclass
class Profile:
    name: str
    eingang: str = ""
    archiv: str = ""
    unbekannt: str = ""
    empfaenger: list = field(default_factory=list)     # list[Recipient]
    # Dateinamen: eigene Vorlage (leer = allgemeine Einstellung), abweichend je Dokumenttyp
    name_vorlage: str = ""
    name_typen: dict = field(default_factory=dict)      # {"Kontoauszug": "{Lieferant}_{Datum}"}
    metadaten_xml: bool | None = None                   # XML neben PDF; None = allgemeine Einstellung
    steuer_ordner: str = ""                             # Steuerunterlagen zusaetzlich hierhin kopieren
    steuer_unterordner: str = "{Steuerjahr}"            # Unterordner im Steuerordner (Vorlage)
    stempel_name: str = ""                              # Name im Bezahlt-Stempel (leer = allgemeine Einstellung)

    def stamp_user(self, settings: Settings) -> str:
        """Zweite Zeile im Bezahlt-Stempel: Profil, sonst allgemein, sonst Windows-Benutzer ('-' = keiner)."""
        from app.pdf.stamp import user_name
        return user_name(self.stempel_name or getattr(settings, "stempel_name", ""))

    def xml_on(self, settings: Settings) -> bool:
        """XML neben dem PDF speichern? Profil-Einstellung, sonst die allgemeine."""
        return bool(settings.metadaten_xml if self.metadaten_xml is None else self.metadaten_xml)

    def own_names(self) -> list[str]:
        return [v for r in self.empfaenger for v in r.variants()]

    def to_json(self) -> dict:
        d = asdict(self)
        d.pop("name")
        if d.get("metadaten_xml") is None:
            d.pop("metadaten_xml", None)
        return d


def _recipient_from_json(r: dict) -> Recipient:
    r = dict(r)
    old = r.pop("adresse", "")                    # frueher: eine einzige Adresse als Text
    if old and not r.get("adressen"):
        r["adressen"] = [old]
    if isinstance(r.get("adressen"), str):
        r["adressen"] = [a.strip() for a in r["adressen"].split(";") if a.strip()]
    return Recipient(**{k: v for k, v in r.items() if k in Recipient.__dataclass_fields__})


def _from_json(name: str, raw: dict) -> Profile:
    recs = [_recipient_from_json(r) for r in raw.get("empfaenger", []) if isinstance(r, dict) and r.get("name")]
    types = raw.get("name_typen") if isinstance(raw.get("name_typen"), dict) else {}
    return Profile(name, raw.get("eingang", ""), raw.get("archiv", ""), raw.get("unbekannt", ""), recs,
                   str(raw.get("name_vorlage") or ""), {str(k): str(v) for k, v in types.items() if str(k).strip()},
                   raw["metadaten_xml"] if isinstance(raw.get("metadaten_xml"), bool) else None,
                   str(raw.get("steuer_ordner") or ""),
                   str(raw["steuer_unterordner"]) if isinstance(raw.get("steuer_unterordner"), str)
                   else "{Steuerjahr}", str(raw.get("stempel_name") or ""))


def apply_profile_names(settings: Settings, profile: Profile) -> None:
    """Namensvorlagen des Profils fuer die Zielberechnung bereitstellen (wird nicht gespeichert)."""
    settings.profil_namen = (profile.name_vorlage, dict(profile.name_typen))


def load_profiles(settings: Settings) -> dict[str, Profile]:
    return {n: _from_json(n, p) for n, p in (settings.profile or {}).items() if isinstance(p, dict)}


def save_profile(settings: Settings, profile: Profile) -> None:
    settings.profile = dict(settings.profile or {})
    settings.profile[profile.name] = profile.to_json()


def resolve_profile(settings: Settings, name: str | None = None) -> Profile:
    """Gewaehltes oder aktives Profil, Luecken aus den allgemeinen Einstellungen gefuellt.

    Ohne Profile: ein Empfaenger mit target_dir und eigene_namen (Verhalten wie bisher).
    """
    profiles = load_profiles(settings)
    name = name or settings.aktives_profil
    if name:
        if name not in profiles:
            raise KeyError(name)
        p = profiles[name]
    else:
        own = list(settings.eigene_namen or [])
        p = Profile("", empfaenger=[Recipient(own[0] if own else "", settings.target_dir, own[1:])])
    p.eingang = p.eingang or settings.input_dir
    p.archiv = p.archiv or settings.archive_dir
    p.unbekannt = p.unbekannt or settings.unbekannt_dir
    if not p.empfaenger:
        p.empfaenger = [Recipient("", settings.target_dir)]
    return p


def startup_profile(settings: Settings) -> str:
    """Profil beim Start der Oberflaeche: festgelegtes Standardprofil, sonst das zuletzt verwendete."""
    names = load_profiles(settings)
    for cand in (settings.start_profil, settings.letztes_profil, settings.aktives_profil):
        if cand and cand in names:
            return cand
    return sorted(names, key=str.casefold)[0] if names else ""


def remember_last_profile(name: str) -> None:
    """Zuletzt verwendetes Profil merken (ohne festes Standardprofil gilt es auch fuer die Kommandozeile)."""
    st = Settings.load()
    changed = False
    if name and st.letztes_profil != name:
        st.letztes_profil, changed = name, True
    if name and not st.start_profil and st.aktives_profil != name:
        st.aktives_profil, changed = name, True
    if changed:
        st.save()


# ---------------------------------------------------------------- Empfaenger erkennen
def _tokens(s: str) -> list[str]:
    return [t for t in _norm(s).split() if t]


def _word_match(t: str, w: str) -> bool:
    if len(t) == 1:
        return w.startswith(t)                       # Initiale: 'A. Zürcher'
    return t == w or (len(t) >= 5 and fuzz.ratio(t, w) >= 85)   # leicht verlesen (OCR)


def _name_in(variant: str, words: list[str]) -> bool:
    """Name als zusammenhaengende Wortfolge, auch umgekehrt ('ZUERCHER MARKUS')."""
    toks = _tokens(variant)
    if not toks or all(len(t) == 1 for t in toks):
        return False
    for seq in (toks, toks[::-1]):
        n = len(seq)
        for i in range(len(words) - n + 1):
            if all(_word_match(seq[k], words[i + k]) for k in range(n)):
                return True
    return False


def recipient_for_name(name: str, recipients: list[Recipient]) -> Recipient | None:
    """Empfaenger des Profils zu einem eingetippten/markierten Namen - auch ohne Umlaut ('Zurcher'), mit
    Zweitnamen ('Markus Daniel Zuercher'), umgekehrt oder leicht verlesen. None: keiner oder mehrdeutig."""
    name = (name or "").strip()
    if not name or name == "?":
        return None
    exact = [r for r in recipients if r.name == name]
    if exact:
        return exact[0]
    toks = _tokens(name)
    if not toks:
        return None

    def subseq(vt: list[str]) -> bool:
        k = 0
        for t in toks:
            if k < len(vt) and _word_match(vt[k], t):
                k += 1
        return k == len(vt)

    hits = []
    for r in recipients:
        for v in r.variants():
            vt = _tokens(v)
            if vt and not all(len(t) == 1 for t in vt) and (subseq(vt) or subseq(vt[::-1])):
                hits.append(r)
                break
    return hits[0] if len(hits) == 1 else None


def find_recipient(first_page: str, recipients: list[Recipient]) -> tuple[Recipient | None, str]:
    """Welcher Empfaenger des Profils ist angeschrieben? (Empfaenger, Begruendung)

    Name auf der ersten Seite = 2 Punkte, dazu Adresse (Strasse/PLZ) = 1 Punkt (entscheidet bei gleichem
    Namen). Ohne Namen zaehlt die Adresse nicht (andere Person im selben Haushalt).
    Nur ein Empfaenger im Profil: immer dieser. Unklar/keiner: None.
    """
    if len(recipients) == 1:
        return recipients[0], "einziger Empfaenger"
    lines = [l for l in strip_payment_slip(first_page).splitlines() if l.strip()][:60]
    words_list = _norm(" ".join(lines)).split()
    words = set(words_list)
    scored = []
    for r in recipients:
        score, why = 0, []
        if any(_name_in(v, words_list) for v in r.variants()):
            score, why = 2, ["Name"]
        for a in r.adressen:
            addr = [t for t in _tokens(a) if len(t) >= 2]
            if addr and sum(t in words for t in addr) / len(addr) >= 0.6:
                score += 1
                why.append(f"Adresse {a}")
                break
        scored.append((score, r, why))
    scored = [x for x in scored if "Name" in x[2]]     # Adresse allein reicht nicht (Mitbewohner)
    scored.sort(key=lambda x: -x[0])
    if not scored:
        return None, "kein Empfaenger des Profils gefunden"
    if len(scored) > 1 and scored[1][0] == scored[0][0]:
        return None, "mehrere Empfaenger passen gleich gut: " + ", ".join(
            s[1].name for s in scored if s[0] == scored[0][0])
    return scored[0][1], " + ".join(scored[0][2])
