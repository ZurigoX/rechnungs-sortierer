"""Lieferant am Logo erkennen.

Logos sind meist Bilder oder Vektorgrafik - ihr Schriftzug ('UBS') steht dann nicht im Text der PDF.
Zwei Wege:
  1. Gelernte Logos: Zu jedem Logo im Kopf der ersten Seite wird ein Fingerabdruck berechnet
     (Differenz-Hash, unempfindlich gegen Groesse und leichte Unschaerfe). Beim Ablegen und bei
     'Korrekturen lernen' merkt sich die App Fingerabdruck -> Lieferant (gelernt.json, '_logos').
     Beim naechsten Dokument mit demselben Logo ist der Lieferant damit sicher.
  2. Logo-Schriftzug lesen: Findet die Text-Erkennung keinen (sicheren) Lieferanten, wird der Bereich der
     Logos per Texterkennung gelesen ('UBS') und mit den bekannten Lieferanten verglichen.

Gescannte Seiten (ein Bild ueber die ganze Seite) haben keine einzelnen Logo-Grafiken; dort liest die
normale Texterkennung den Schriftzug mit.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path

HEAD_FRACTION = 0.28            # oberer Teil der Seite (Briefkopf)
MIN_AREA = 150.0                # pt^2 - kleiner: Linien, Punkte
MAX_DISTANCE = 6                # Hamming-Abstand der 64-Bit-Fingerabdruecke fuer "gleiches Logo"


@dataclass
class Logo:
    rect: tuple[float, float, float, float]
    hash: str                   # 16 Hex-Zeichen
    text: str = ""              # per Texterkennung gelesener Schriftzug (nur wenn noetig)
    page_size: tuple[float, float] = field(default=(595.0, 842.0))


def _merge(rects: list, gap: float = 6.0) -> list:
    rects = [list(r) for r in rects]
    changed = True
    while changed:
        changed = False
        out: list = []
        for r in rects:
            for o in out:
                if r[0] <= o[2] + gap and o[0] <= r[2] + gap and r[1] <= o[3] + gap and o[1] <= r[3] + gap:
                    o[0], o[1], o[2], o[3] = min(o[0], r[0]), min(o[1], r[1]), max(o[2], r[2]), max(o[3], r[3])
                    changed = True
                    break
            else:
                out.append(r)
        rects = out
    return [tuple(r) for r in rects]


def graphic_regions(page) -> list[tuple[float, float, float, float]]:
    """Bilder und Vektorgrafiken im Briefkopf (zusammengefasst), ohne Ganzseiten-Scans und Linien."""
    W, H = page.rect.width, page.rect.height
    limit = H * HEAD_FRACTION
    rects = []
    try:
        for info in page.get_image_info():
            x0, y0, x1, y1 = info["bbox"]
            if (x1 - x0) * (y1 - y0) > 0.5 * W * H:
                return []                             # Scan: ganze Seite ist ein Bild
            rects.append((x0, y0, x1, y1))
    except Exception:
        pass
    try:
        for d in page.get_drawings():
            r = d.get("rect")
            if r is not None and r.width > 2 and r.height > 2:   # keine Trennlinien
                rects.append((r.x0, r.y0, r.x1, r.y1))
    except Exception:
        pass
    rects = [r for r in rects if r[1] < limit]
    out = []
    for r in _merge(rects):
        w, h = r[2] - r[0], r[3] - r[1]
        if w * h < MIN_AREA or w > 0.6 * W or h > 0.25 * H:
            continue                                  # zu klein, oder Rahmen/Balken ueber die Breite
        out.append(r)
    return out


def dhash(pix) -> str:
    """64-Bit-Differenz-Hash eines Bildausschnitts (Graustufen 9x8)."""
    from PIL import Image
    img = Image.frombytes("RGB", (pix.width, pix.height), pix.samples).convert("L").resize((9, 8), Image.LANCZOS)
    px = list(img.tobytes())                       # 72 Grauwerte (9x8)
    bits = 0
    for y in range(8):
        for x in range(8):
            bits = (bits << 1) | (1 if px[y * 9 + x] > px[y * 9 + x + 1] else 0)
    return f"{bits:016x}"


def distance(a: str, b: str) -> int:
    try:
        return bin(int(a, 16) ^ int(b, 16)).count("1")
    except ValueError:
        return 64


def _blank(h: str) -> bool:
    return h in ("0000000000000000", "ffffffffffffffff")


def page_logos(pdf: Path, page_no: int = 1, settings=None, read_text: bool = False) -> list[Logo]:
    """Logos im Kopf einer Seite mit Fingerabdruck (und auf Wunsch gelesenem Schriftzug)."""
    import pymupdf
    out = []
    with pymupdf.open(str(pdf)) as doc:
        if not 1 <= page_no <= doc.page_count:
            return []
        page = doc[page_no - 1]
        for r in graphic_regions(page):
            clip = pymupdf.Rect(r)
            try:
                pix = page.get_pixmap(clip=clip, dpi=150, colorspace=pymupdf.csRGB, alpha=False)
            except Exception:
                continue
            h = dhash(pix)
            if _blank(h):
                continue
            text = _ocr(page, clip, settings) if read_text else ""
            out.append(Logo(r, h, text, (page.rect.width, page.rect.height)))
    return out


def _ocr(page, clip, settings) -> str:
    """Schriftzug eines Logos lesen (vergroessert, eine Zeile/ein Block)."""
    if settings is None or not getattr(settings, "tesseract_cmd", ""):
        return ""
    try:
        import pytesseract
        from PIL import Image
        import pymupdf
        pytesseract.pytesseract.tesseract_cmd = settings.tesseract_cmd
        big = pymupdf.Rect(clip.x0 - 4, clip.y0 - 4, clip.x1 + 4, clip.y1 + 4)
        pix = page.get_pixmap(clip=big, dpi=300, colorspace=pymupdf.csGRAY, alpha=False)
        img = Image.frombytes("L", (pix.width, pix.height), pix.samples)
        langs = getattr(settings, "ocr_languages", "deu+eng") or "deu+eng"
        from app.pdf.ocr import _with_tessdata, tessdata_for
        text = _with_tessdata(tessdata_for(settings, langs),
                              lambda: pytesseract.image_to_string(img, lang=langs, config="--psm 6"))
        return " ".join(text.split())
    except Exception:
        return ""


# ---------------------------------------------------------------- gelernte Logos
def learned_logo(logos: list[Logo], data: dict) -> tuple[str, str] | None:
    """(Lieferant, Fingerabdruck) des naechsten gelernten Logos, sonst None."""
    known = data.get("_logos") or {}
    best = None
    for lg in logos:
        for h, entry in known.items():
            if isinstance(entry, dict) and entry.get("mehrdeutig"):
                continue                               # z. B. Frankier-Stempel: bei mehreren Lieferanten
            d = distance(lg.hash, h)
            sup = entry.get("lieferant") if isinstance(entry, dict) else entry
            if d <= MAX_DISTANCE and sup and (best is None or d < best[0]):
                best = (d, sup, h)
    return (best[1], best[2]) if best else None


def remember_logos(logos: list[Logo], supplier: str, data: dict) -> int:
    """Fingerabdruecke einem Lieferanten zuordnen (veraendert data). Liefert die Zahl neuer/geaenderter."""
    if not supplier:
        return 0
    known = data.setdefault("_logos", {})
    n = 0
    for lg in logos:
        same = next((h for h in known if distance(h, lg.hash) <= 2), None)
        key = same or lg.hash
        entry = known.get(key) if isinstance(known.get(key), dict) else {}
        if not entry:
            known[key] = {"lieferant": supplier, "anzahl": 1}
            n += 1
        elif entry.get("lieferant") == supplier:
            entry["anzahl"] = int(entry.get("anzahl", 1)) + 1
        elif not entry.get("mehrdeutig"):
            # gleiche Grafik bei einem anderen Lieferanten (Frankierung, Zertifikat, Konzernlogo): nicht verwenden
            entry["mehrdeutig"] = True
            entry["auch"] = sorted({*entry.get("auch", []), supplier})
            n += 1
    return n
