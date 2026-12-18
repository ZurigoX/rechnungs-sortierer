"""OCR ueber Tesseract. Sprachdaten liegen im eigenen tessdata-Ordner."""
from __future__ import annotations

import shutil
from pathlib import Path

from app.settings import Settings


class OcrUnavailable(RuntimeError):
    pass


def available_languages(settings: Settings) -> list[str]:
    langs = {p.stem for p in settings.tessdata_dir.glob("*.traineddata")}
    return sorted(langs)


def add_language(settings: Settings, traineddata_file: str | Path) -> str:
    """Kopiert eine heruntergeladene .traineddata-Datei in den eigenen Ordner."""
    src = Path(traineddata_file)
    if src.suffix != ".traineddata":
        raise ValueError("Erwartet wird eine .traineddata-Datei")
    shutil.copy2(src, settings.tessdata_dir / src.name)
    return src.stem


def _tess_config(settings: Settings) -> str:
    # Eigenen Ordner nur nutzen, wenn dort Sprachdaten liegen,
    # sonst gilt der Standard der Tesseract-Installation.
    if any(settings.tessdata_dir.glob("*.traineddata")):
        return f'--tessdata-dir "{settings.tessdata_dir}"'
    return ""


def ocr_image_data(image, settings: Settings, language: str | None = None) -> tuple[str, list[tuple]]:
    """Texterkennung EINMAL: Text (Zeilen, Leerzeile zwischen Absaetzen - wie image_to_string) und die Woerter
    mit Lage in Bildpunkten [(links, oben, rechts, unten, Wort)].

    Vorher wurde jede Scan-Seite zweimal erkannt (Text, danach noch einmal fuer die Lage der Woerter) -
    bei langen Scans viele Minuten ohne sichtbaren Fortschritt."""
    try:
        import pytesseract
    except ImportError as e:  # pragma: no cover
        raise OcrUnavailable("pytesseract ist nicht installiert") from e
    if not settings.tesseract_cmd:
        raise OcrUnavailable("Tesseract nicht gefunden. Pfad in den Einstellungen setzen.")
    pytesseract.pytesseract.tesseract_cmd = settings.tesseract_cmd
    try:
        data = pytesseract.image_to_data(image, lang=language or settings.ocr_languages,
                                         config=_tess_config(settings), output_type=pytesseract.Output.DICT)
    except pytesseract.TesseractNotFoundError as e:
        raise OcrUnavailable(f"Tesseract nicht startbar: {settings.tesseract_cmd}") from e
    lines: list[list[str]] = []
    words: list[tuple] = []
    last_line = last_par = None
    for i, t in enumerate(data["text"]):
        t = (t or "").strip()
        if not t:
            continue
        try:
            if float(data["conf"][i]) < 0:
                continue
        except (TypeError, ValueError):
            pass
        par = (data["block_num"][i], data["par_num"][i])
        line = par + (data["line_num"][i],)
        if line != last_line:
            if last_par is not None and par != last_par:
                lines.append([])                         # Leerzeile zwischen Absaetzen
            lines.append([])
            last_line, last_par = line, par
        lines[-1].append(t)
        x, y, w, h = data["left"][i], data["top"][i], data["width"][i], data["height"][i]
        words.append((x, y, x + w, y + h, t))
    return "\n".join(" ".join(ln) for ln in lines), words


def ocr_image(image, settings: Settings, language: str | None = None) -> str:
    try:
        import pytesseract
    except ImportError as e:  # pragma: no cover
        raise OcrUnavailable("pytesseract ist nicht installiert") from e

    if not settings.tesseract_cmd:
        raise OcrUnavailable("Tesseract nicht gefunden. Pfad in den Einstellungen setzen.")
    pytesseract.pytesseract.tesseract_cmd = settings.tesseract_cmd
    try:
        return pytesseract.image_to_string(
            image, lang=language or settings.ocr_languages, config=_tess_config(settings)
        )
    except pytesseract.TesseractNotFoundError as e:
        raise OcrUnavailable(f"Tesseract nicht startbar: {settings.tesseract_cmd}") from e


def detect_rotation(image, settings: Settings, min_conf: float = 1.0) -> int:
    """Wie muss das Seitenbild gedreht werden, damit der Text aufrecht steht? (0, 90, 180, 270 Grad im
    Uhrzeigersinn; 0 auch, wenn Tesseract es nicht sicher sagt oder die Orientierungserkennung fehlt).

    Tesseract 'OSD' (osd.traineddata, beim Windows-Installer dabei; ca. 0.2 s je Seite)."""
    try:
        import pytesseract
    except ImportError:  # pragma: no cover
        return 0
    if not settings.tesseract_cmd:
        return 0
    pytesseract.pytesseract.tesseract_cmd = settings.tesseract_cmd
    cfg = "--psm 0 -c min_characters_to_try=5"
    if (settings.tessdata_dir / "osd.traineddata").exists():
        cfg += f' --tessdata-dir "{settings.tessdata_dir}"'
    try:
        osd = pytesseract.image_to_osd(image, config=cfg, output_type=pytesseract.Output.DICT)
        rot, conf = int(osd.get("rotate", 0)) % 360, float(osd.get("orientation_conf", 0))
    except Exception:                       # zu wenig Text, OSD-Daten fehlen, ...
        return 0
    return rot if rot in (90, 180, 270) and conf >= min_conf else 0
