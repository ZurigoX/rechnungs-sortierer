"""Erkennung erklaeren: welche Regel hat zu welchem Wert gefuehrt - und wo man sie aendert.

Je Feld: erkannter Wert, Sicherheit, Begruendung (Stichwoerter, Beschriftung, gelernte Regel ...),
bei Typ und Leistungsart auch die Rangliste der Kandidaten mit Punkten. 'ziel' sagt der Oberflaeche,
welche Liste/Regel zum Aendern geoeffnet wird:
  ('lieferant', Name) ('typ', Typ) ('leistungsart', Leistungsart) ('leistung', Leistungsart)
  ('beschriftung', Feld) ('gelernt', Lieferant) ('profil', '')
"""
from __future__ import annotations

from dataclasses import dataclass, field

FIELD_KEYS = {"Nummer": "Dokumentnummer", "Datum": "Datum", "Leistungsdatum": "Leistungsdatum",
              "Betrag": "Betrag", "Waehrung": "Waehrung"}
SOURCES = {"Briefkopf": "Name im Briefkopf (oberer Teil der ersten Seite)",
           "Ordner (Kopfzeilen)": "Name eines Ordners der Ablage steht im Kopf",
           "Ordner (Webadresse)": "Webadresse passt zu einem Ordner der Ablage",
           "Ordnername im Briefkopf": "Name eines Ordners der Ablage steht im Briefkopf",
           "Alias (Webadresse)": "weiterer Name/Webadresse aus Listen › Lieferanten",
           "gelernt (IBAN)": "IBAN gehört zu diesem Lieferanten (gelernt)",
           "Rechnungssteller": "steht als Rechnungssteller im Text", "Fusszeile": "Name in der Fusszeile",
           "Webadresse": "Webadresse im Text", "KI (Ollama)": "von der KI vorgeschlagen",
           "gelernt (Logo)": "Logo im Briefkopf erkannt (gelernt beim Ablegen)",
           "Logo (Schriftzug)": "Schriftzug des Logos gelesen (Texterkennung)"}


def _source(src: str) -> str:
    return SOURCES.get(src, src)


@dataclass
class Explanation:
    key: str
    value: str
    confidence: float | None
    reason: str
    details: list[str] = field(default_factory=list)
    target: tuple[str, str] | None = None
    learned: bool = False           # Wert stammt aus einer gelernten Regel
    changed: bool = False           # von Hand geaendert


def _pct(c) -> str:
    return f"{round(c * 100)} %" if isinstance(c, (int, float)) else ""


def _hits(hits: list[str]) -> str:
    out = []
    for h in hits:
        if h.startswith("Lieferant:"):
            out.append(f"Lieferant «{h.split(':', 1)[1]}»")
        elif h.startswith("gegen:"):
            out.append(f"gegen «{h.split(':', 1)[1]}»")
        else:
            out.append(f"«{h}»")
    return ", ".join(out)


def explain(row: dict, values: dict, detected: dict, doctypes: dict, categories: dict) -> list[Explanation]:
    from app.recognition.category import score_categories
    from app.recognition.doctype import score_doctypes
    from app.recognition.pagetypes import strip_payment_slip
    out: list[Explanation] = []
    learned = set(row.get("learned") or [])
    supplier = values.get("Lieferant", "")
    changed = {k for k in values if values.get(k, "") != detected.get(k, "")}

    # Empfaenger
    note = (row.get("route_note") or "").replace("Empfaenger", "Empfänger")
    out.append(Explanation("Empfaenger", values.get("Empfaenger", ""), None, note,
                           ["Erkannt am Namen (und bei gleichem Namen an der Adresse) auf der ersten Seite."],
                           ("profil", ""), changed="Empfaenger" in changed))
    # Lieferant
    sup = row.get("supplier")
    if sup:
        src = _source(sup.source)
        det = [f"Erkannter Name: {sup.detected or sup.name}"]
        if sup.folder:
            det.append(f"Ordner in der Ablage: {sup.folder}")
        if sup.alternatives:
            det.append("Weitere Kandidaten: " + ", ".join(sup.alternatives))
        out.append(Explanation("Lieferant", values.get("Lieferant", ""), sup.confidence, src, det,
                               ("gelernt", supplier) if sup.source.startswith("gelernt")
                               else ("lieferant", supplier or sup.folder or sup.name),
                               sup.source.startswith("gelernt"), "Lieferant" in changed))
    else:
        out.append(Explanation("Lieferant", values.get("Lieferant", ""), 0.0, "kein Lieferant erkannt",
                               ["Tipp: Lieferant von Hand wählen und 'Korrekturen lernen' – oder in "
                                "'Listen › Lieferanten' einen weiteren Namen (Alias) eintragen."],
                               ("lieferant", supplier), changed="Lieferant" in changed))

    pages = row.get("pages") or []
    texts = [p.text for p in pages]
    main_text = "\n".join(strip_payment_slip(t) for t in texts) or row.get("text", "")
    first = strip_payment_slip(texts[0]) if texts else main_text

    # Typ
    dt = row.get("doctype")
    if dt:
        ranking = score_doctypes(main_text, doctypes, first)[:5]
        det = [f"{n}: {s:g} Punkte – {_hits(h)}" for s, n, h in ranking]
        if "Typ" in learned or dt.hits == ["gelernt"]:
            reason = f"gelernte Regel für {supplier}"
        elif dt.hits:
            reason = "Stichwörter: " + _hits(dt.hits)
        else:
            reason = "kein Typ passte – Standard"
        out.append(Explanation("Typ", values.get("Typ", ""), dt.confidence, reason,
                               det + ["Stichwörter im Kopf zählen doppelt, nur auf Folgeseiten 0.4-fach."],
                               ("gelernt", supplier) if "Typ" in learned else ("typ", values.get("Typ") or dt.name),
                               "Typ" in learned, "Typ" in changed))
    # Leistungsart
    cat = row.get("category")
    ranking = score_categories(main_text, (sup.name if sup else ""), categories, first)[:5]
    det = [f"{n}: {s:g} Punkte – {_hits(h)}" for s, n, h in ranking]
    if cat:
        reason = f"gelernte Regel für {supplier}" if "Leistungsart" in learned else "Stichwörter: " + _hits(cat.hits)
        out.append(Explanation("Leistungsart", values.get("Leistungsart", ""), cat.confidence, reason, det,
                               ("gelernt", supplier) if "Leistungsart" in learned
                               else ("leistungsart", values.get("Leistungsart") or cat.name),
                               "Leistungsart" in learned, "Leistungsart" in changed))
    else:
        out.append(Explanation("Leistungsart", values.get("Leistungsart", ""), None,
                               "keine Leistungsart erreichte genug Punkte (mind. 3)", det,
                               ("leistungsart", values.get("Leistungsart", "")), changed="Leistungsart" in changed))
    # Leistung
    svc = row.get("service")
    if svc:
        reason = {"gelernt": f"gelernte Regel für {supplier}", "Betreff": "aus dem Betreff",
                  "teuerste Position": "teuerste Position der Rechnung"}.get(svc.source, svc.source)
        if reason.startswith("Woerterbuch ("):
            reason = f"Stichwörter der Leistungen von «{reason[13:-1]}»"
        det = ["Weitere Vorschläge: " + " | ".join(svc.alternatives)] if svc.alternatives else []
        out.append(Explanation("Leistung", values.get("Leistung", ""), svc.confidence, reason, det,
                               ("gelernt", supplier) if svc.source == "gelernt"
                               else ("leistung", values.get("Leistungsart", "")),
                               svc.source == "gelernt", "Leistung" in changed))
    # Felder mit Beschriftung
    fields = row.get("fields") or {}
    for key, fkey in FIELD_KEYS.items():
        f = fields.get(fkey)
        if f is None:
            out.append(Explanation(key, values.get(key, ""), None, "nicht gefunden",
                                   ["Tipp: Wert mit 'PDF' in der Vorschau markieren und 'Korrekturen lernen' – "
                                    "oder unten 'Beschriftung festlegen'."] if key != "Waehrung" else [],
                                   ("beschriftung", key) if key != "Waehrung" else None,
                                   changed=key in changed))
            continue
        hint = f.hint or ""
        is_learned = hint.startswith("gelernt")
        reason = (f"gelernter Bereich auf der Seite {hint.split('Bereich', 1)[1].strip()}"
                  if hint.startswith("gelernt: Bereich")
                  else f"über die Lage gefunden: {hint[5:].strip()}" if hint.startswith("Lage:")
                  else f"gelernte Beschriftung «{hint.split(':', 1)[1].strip()}»" if is_learned
                  else "häufigste Währung im Text" if hint == "Haeufigkeit"
                  else f"steht bei «{hint}»" if hint else "Muster im Text")
        out.append(Explanation(key, values.get(key, ""), f.confidence, reason, [],
                               ("beschriftung", key) if key != "Waehrung" else None, is_learned, key in changed))
    # Steuerunterlage
    marker = row.get("steuer") or ""
    if values.get("Steuer") == "ja" or marker:
        out.append(Explanation(
            "Steuer", "ja" if values.get("Steuer") == "ja" else "nein", None,
            f"Marker im Text: «{marker}»" if marker else "von Hand gesetzt",
            ["Steuerunterlagen werden normal abgelegt und zusätzlich in den Steuerordner des Profils kopiert.",
             "Marker: Listen › Steuerunterlagen, oder beim Haken 'Steuerunterlage' auf 'PDF' klicken und den "
             "Text im Dokument markieren."], ("steuer", marker), changed="Steuer" in changed))
    return out


def as_text(items: list[Explanation]) -> str:
    """Fuer Kopieren/Protokoll."""
    lines = []
    for e in items:
        lines.append(f"{e.key}: {e.value or '(leer)'}  [{_pct(e.confidence)}]  {e.reason}"
                     + ("  (von Hand geändert)" if e.changed else ""))
        lines += [f"    {d}" for d in e.details]
    return "\n".join(lines)
