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
