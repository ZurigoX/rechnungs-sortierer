"""Gegenwoerter fuer Leistungen aus Korrekturen vorschlagen.

Gegenwoerter stehen in kategorien.json mit ! vor dem Stichwort und schliessen eine Leistung aus:

    "Provisorische Steuerrechnung {Jahr}": ["provisorische", "!definitive"]

Woher die Vorschlaege kommen: Jedes abgelegte bzw. gelernte Dokument wird als Beispiel gemerkt
(ki_beispiele.jsonl), mit den richtigen Werten und - wenn korrigiert - mit dem, was die Regeln erkannt
hatten. Fuer jede Leistung X, die die Regeln vorgeschlagen haben, die aber falsch war, werden Woerter gesucht,
die in diesen 'falschen' Dokumenten stehen, aber in keinem Dokument, in dem X richtig war.

Bevorzugt werden Woerter, die Stichwort der richtigen Leistung sind (z. B. 'definitive', wenn statt
'Provisorische Steuerrechnung' 'Definitive Steuerrechnung' richtig war), danach Woerter, die in moeglichst
vielen falschen Dokumenten vorkommen. Uebernommen wird nur, was man in der Liste ankreuzt.
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field

MIN_LEN = 5
PER_SERVICE = 5
STOP = set("""rechnung rechnungen datum betrag total zahlbar zahlung bitte freundliche gruesse grüsse danke
herzlichen besten seite kunde kunden nummer konto bank franken schweiz strasse telefon email internet
mehrwertsteuer mwst inklusive exklusive betreff sehr geehrte geehrter damen herren unsere unser ihrer ihren
ihnen wurde werden haben diese dieser dieses einen einer eines sowie unter innerhalb gemäss gemaess""".split())


@dataclass
class Suggestion:
    category: str
    service: str                  # Name wie in der Liste (evtl. mit {Jahr})
    word: str
    wrong: int                    # in so vielen falsch erkannten Dokumenten
    right: int                    # so viele Dokumente mit richtiger Leistung (Wort kommt dort nie vor)
    instead: list = field(default_factory=list)    # was dort richtig gewesen waere
    keyword_of: str = ""          # Wort ist Stichwort dieser (richtigen) Leistung

    @property
    def reason(self) -> str:
        r = f"stand in {self.wrong} falsch erkannten Dok."
        r += f", in keinem der {self.right} richtigen" if self.right else ""
        if self.keyword_of:
            r += f"; Stichwort von «{self.keyword_of}»"
        elif self.instead:
            r += f"; richtig war: {', '.join(self.instead[:2])}"
        return r


def _template_re(name: str):
    return re.compile("^" + re.escape(name).replace(re.escape("{Jahr}"), r"\d{4}") + "$", re.I)


def _parts(value: str) -> list[str]:
    return [p.strip() for p in (value or "").split(" + ") if p.strip()]


def _find_service(value: str, categories: dict) -> tuple[str, str] | None:
    """Leistung (konkreter Wert, z. B. mit Jahreszahl) -> (Leistungsart, Name in der Liste)."""
    for cat, spec in categories.items():
        for name in (spec.get("leistungen") or {}):
            if _template_re(name).match(value):
                return cat, name
    return None


def _words(text: str) -> set[str]:
    return {w for w in re.findall(r"[a-zäöüéèà]+", (text or "").casefold()) if len(w) >= MIN_LEN} - STOP


def suggest(examples: list[dict], categories: dict) -> list[Suggestion]:
    wrong: dict[tuple[str, str], list[dict]] = {}
    right: dict[tuple[str, str], list[dict]] = {}
    for e in examples:
        final = _parts(e.get("werte", {}).get("Leistung", ""))
        for v in final:
            hit = _find_service(v, categories)
            if hit:
                right.setdefault(hit, []).append(e)
        detected = _parts((e.get("erkannt") or {}).get("Leistung", ""))
        for v in detected:
            if v in final:
                continue
            hit = _find_service(v, categories)
            if hit:
                wrong.setdefault(hit, []).append(e)
    out: list[Suggestion] = []
    for (cat, name), bad in wrong.items():
        spec_kw = [k.lstrip("*!").casefold() for k in categories[cat]["leistungen"][name]]
        good_words = set().union(*(_words(e.get("text", "")) for e in right.get((cat, name), []))) \
            if right.get((cat, name)) else set()
        count: dict[str, int] = {}
        for e in bad:
            for w in _words(e.get("text", "")) - good_words:
                if not any(w.startswith(k) or k.startswith(w) for k in spec_kw if k):
                    count[w] = count.get(w, 0) + 1
        instead = []
        kw_of: dict[str, str] = {}
        for e in bad:
            for v in _parts(e.get("werte", {}).get("Leistung", "")):
                if v not in instead:
                    instead.append(v)
                hit = _find_service(v, categories)
                if hit:
                    for k in categories[hit[0]]["leistungen"][hit[1]]:
                        if not k.startswith("!"):
                            kw_of.setdefault(k.lstrip("*").casefold(), v)
        ranked = sorted(count, key=lambda w: (-(w in kw_of or any(w.startswith(k) for k in kw_of)),
                                              -count[w], len(w), w))
        for w in ranked[:PER_SERVICE]:
            of = kw_of.get(w) or next((v for k, v in kw_of.items() if w.startswith(k)), "")
            out.append(Suggestion(cat, name, w, count[w], len(right.get((cat, name), [])), instead, of))
    out.sort(key=lambda s: (s.category.casefold(), s.service.casefold(), -bool(s.keyword_of), -s.wrong))
    return out


def apply(categories: dict, chosen: list[Suggestion]) -> int:
    """Gewaehlte Gegenwoerter als '!wort' eintragen (in die uebergebene Liste). Liefert die Anzahl."""
    n = 0
    for s in chosen:
        kws = categories.get(s.category, {}).get("leistungen", {}).get(s.service)
        if kws is None or f"!{s.word}" in kws:
            continue
        kws.append(f"!{s.word}")
        n += 1
    return n
