"""Erkannte bzw. korrigierte Angaben als XML-Datei neben dem abgelegten PDF.

Einschalten:  python -m app.cli --einstellen xml=ja      (oder Schalter in der Oberflaeche)

Beispiel  Rechnungen\\2026-002_2026.12.01_Halbtax-Abo.xml :

    <dokument version="1">
      <pdf>2026-002_2026.12.01_Halbtax-Abo.pdf</pdf>
      <abgelegt>2026-12-16T15:02:11</abgelegt>
      <profil>Familie</profil>
      <quelle>
        <teil datei="C:\\Scans\\Scan 2.pdf" von="1" bis="1" sha256="..."/>
      </quelle>
      <angaben>
        <Lieferant erkannt="SBB" sicherheit="0.90">SBB</Lieferant>
        <Leistung erkannt="Halbtax-Abo" sicherheit="0.80" geaendert="ja">Halbtax</Leistung>
        ...
      </angaben>
      <erkennung> ... Quelle/Alternativen ... </erkennung>
      <positionen>
        <tabelle datei="..." seite="1" quelle="Vorlage SBB">
          <spalte nr="1" rolle="Beschreibung">Bezeichnung</spalte> ...
          <zeile><zelle nr="1">Halbtax</zelle> ...</zeile>
        </tabelle>
      </positionen>
    </dokument>

Feldnamen ohne Umlaute (Empfaenger, Waehrung), Datumsformat jjjj.mm.tt wie in den Dateinamen.
"""
from __future__ import annotations

import xml.etree.ElementTree as ET
from datetime import datetime
from pathlib import Path

FIELDS = ["Empfaenger", "Lieferant", "Typ", "Leistungsart", "Leistung", "Zusatz", "Nummer", "Datum", "Leistungsdatum",
          "Betrag", "Waehrung"]


def row_values(r: dict, settings, single_recipient: str = "") -> tuple[dict[str, str], dict[str, float]]:
    """Angaben und Sicherheiten aus einem Erkennungs-Ergebnis (cli.analyze_segment)."""
    from app.storage.naming import supplier_folder_name
    sup, f, dt, cat, svc = r["supplier"], r["fields"], r["doctype"], r["category"], r["service"]

    def fv(key: str) -> str:
        return (f[key].display or f[key].value) if key in f else ""
    values = {
        "Empfaenger": r.get("recipient") or single_recipient,
        "Lieferant": (sup.folder or supplier_folder_name(sup.name, settings.rechtsform_entfernen)) if sup else "",
        "Typ": dt.name, "Leistungsart": cat.name if cat else "", "Leistung": svc.name if svc else "",
        "Nummer": fv("Dokumentnummer"), "Datum": fv("Datum"), "Leistungsdatum": fv("Leistungsdatum"),
        "Betrag": fv("Betrag"), "Waehrung": fv("Waehrung"),
        "Steuer": "ja" if r.get("steuer") else "",          # Steuerunterlage (Haken in der Maske)
    }
    conf = {"Lieferant": sup.confidence if sup else 0.0, "Typ": dt.confidence,
            "Leistungsart": cat.confidence if cat else 1.0, "Leistung": svc.confidence if svc else 1.0}
    for key, k2 in (("Nummer", "Dokumentnummer"), ("Datum", "Datum"), ("Leistungsdatum", "Leistungsdatum"),
                    ("Betrag", "Betrag")):
        if k2 in f:
            conf[key] = f[k2].confidence
    return values, conf


def xml_path(pdf: Path) -> Path:
    return Path(pdf).with_suffix(".xml")


def build_xml(pdf: Path, values: dict, detected: dict | None = None, confidence: dict | None = None,
              row: dict | None = None, parts: list[tuple[Path, int, int, str]] | None = None,
              tables: list | None = None, profile: str = "", target_root: Path | None = None,
              target_folder: list[str] | None = None) -> ET.ElementTree:
    detected, confidence = detected or values, confidence or {}
    root = ET.Element("dokument", version="1")
    ET.SubElement(root, "pdf").text = Path(pdf).name
    ET.SubElement(root, "abgelegt").text = datetime.now().isoformat(timespec="seconds")
    if profile:
        ET.SubElement(root, "profil").text = profile
    ab = ET.SubElement(root, "ablage")
    ET.SubElement(ab, "pfad").text = str(pdf)
    if target_root is not None:
        ET.SubElement(ab, "wurzel").text = str(target_root)
    if target_folder is not None:
        ET.SubElement(ab, "ordner").text = "\\".join(target_folder)
    if parts:
        q = ET.SubElement(root, "quelle")
        for src, a, b, sha in parts:
            ET.SubElement(q, "teil", datei=str(src), von=str(a), bis=str(b), sha256=sha)
    ang = ET.SubElement(root, "angaben")
    for k in FIELDS:
        el = ET.SubElement(ang, k)
        el.text = values.get(k, "")
        if detected.get(k, "") != values.get(k, ""):
            el.set("geaendert", "ja")                       # von Hand korrigiert: gilt als sicher
            el.set("erkannt", detected.get(k, ""))
        elif k in confidence:
            el.set("sicherheit", f"{confidence[k]:.2f}")
    if row:
        er = ET.SubElement(root, "erkennung", hinweis="urspruengliche automatische Erkennung, vor Korrekturen")
        sup, dt, svc = row.get("supplier"), row.get("doctype"), row.get("service")
        if sup:
            ET.SubElement(er, "lieferant", quelle=sup.source, name=sup.detected or sup.name,
                          alternativen=" | ".join(sup.alternatives))
        if dt:
            ET.SubElement(er, "typ", alternativen=" | ".join(dt.alternatives))
        if svc:
            ET.SubElement(er, "leistung", quelle=svc.source, alternativen=" | ".join(svc.alternatives))
        if row.get("payee"):
            ET.SubElement(er, "zahlungsempfaenger").text = row["payee"]
        for iban in row.get("ibans") or []:
            ET.SubElement(er, "iban").text = iban
    if tables:
        pos = ET.SubElement(root, "positionen")
        for src, page, t in tables:
            te = ET.SubElement(pos, "tabelle", datei=Path(src).name, seite=str(page), quelle=t.source)
            cols = t.columns()
            roles = t.roles + [""] * (len(t.header) - len(t.roles))
            for n, k in enumerate(cols, 1):
                sp = ET.SubElement(te, "spalte", nr=str(n))
                if roles[k]:
                    sp.set("rolle", roles[k])
                sp.text = t.header[k]
            for r in t.rows:
                ze = ET.SubElement(te, "zeile")
                for n, k in enumerate(cols, 1):
                    ET.SubElement(ze, "zelle", nr=str(n)).text = r[k] if k < len(r) else ""
    tree = ET.ElementTree(root)
    ET.indent(tree, space="  ")
    return tree


def write_xml(pdf: Path, **kw) -> Path:
    """XML neben das PDF schreiben (gleicher Name, Endung .xml). Liefert den Pfad."""
    path = xml_path(pdf)
    build_xml(pdf, **kw).write(path, encoding="utf-8", xml_declaration=True)
    return path


def read_xml(path: Path) -> dict[str, str]:
    """Angaben aus einer solchen XML-Datei lesen (z. B. fuer andere Programme oder Tests)."""
    root = ET.parse(path).getroot()
    return {el.tag: el.text or "" for el in root.find("angaben")}
