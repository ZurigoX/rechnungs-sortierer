# Rechnungs-Sortierer

Lokales Windows-Programm: PDFs erkennen, aufteilen, zusammenfuehren und in die
bestehende Lieferanten-Ordnerstruktur ablegen. Alles offline (PyMuPDF, Tesseract, Ollama).

## Einrichtung
    py -3.13 -m venv .venv
    .venv\Scripts\Activate.ps1
    pip install -r requirements.txt

## Prototyp
    python -m app.cli "C:\pfad\zur\datei.pdf"
    python -m app.cli "C:\pfad\zur\datei.pdf" --text      # mit erkanntem Text
    python -m app.cli "C:\pfad\zur\datei.pdf" --no-ocr    # ohne OCR

## Tests
    python -m pytest

## Datenschutz
Echte Rechnungen, `*.db` und `settings.json` sind per `.gitignore` vom Repo ausgeschlossen.
Daten liegen unter `%APPDATA%\rechnungs-sortierer`.
