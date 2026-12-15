# Rechnungs-Sortierer

Lokales Windows-Programm: PDFs erkennen, aufteilen, zusammenfuehren und in die
bestehende Lieferanten-Ordnerstruktur ablegen. Alles offline (PyMuPDF, Tesseract, Ollama).

## Einrichtung
    py -3.13 -m venv .venv
    .venv\Scripts\Activate.ps1
    pip install -r requirements.txt

## Prototyp
    python -m app.cli "C:\pfad\zur\datei.pdf"
    python -m app.cli "C:\pfad\zum\ordner"                    # alle PDFs im Ordner
    python -m app.cli "C:\pfad\zum\ordner" --rekursiv         # inkl. Unterordner (ohne _... und .…)
    python -m app.cli "C:\pfad\zum\ordner" --kurz             # eine Zeile pro Dokument
    python -m app.cli "C:\pfad\zum\ordner" --csv C:\temp\uebersicht.csv   # Uebersicht fuer Excel
    python -m app.cli "C:\pfad\zur\datei.pdf" --text --debug  # mit erkanntem Text und Merkmalen
    python -m app.cli "C:\pfad\zur\datei.pdf" --no-ocr        # ohne OCR

## Leistungsart (Kategorien)
Die Kategorien (Internet & TV, Handy, Strom, Auto Service, ...) stehen in
`%APPDATA%\rechnungs-sortierer\kategorien.json`. Die Datei wird beim ersten Lauf angelegt
und kann frei bearbeitet werden; Aufbau siehe `_hinweis` in der Datei.

## Leistung (genauer) und KI
Zusaetzlich zur Leistungsart wird die genauere Leistung vorgeschlagen (z. B. "Halbtax-Abo"):
1. Woerterbuch `leistungen` je Kategorie in `kategorien.json`
2. sonst Text der teuersten Rechnungsposition
3. mit `--ki`: lokales Ollama, wenn die Regeln unsicher sind (`--ki-immer`: bei jedem Dokument)

    python -m app.cli "C:\Eingang" --kurz --ki --csv C:\temp\uebersicht.csv

Voraussetzung: Ollama-App laeuft, Modell installiert (`ollama pull qwen2.5:7b`).
Modell, Adresse und Zeitlimit stehen in `settings.json` (`ollama_model`, `ollama_url`, `ollama_timeout`).

## Tests
    python -m pytest

## Datenschutz
Echte Rechnungen, `*.db` und `settings.json` sind per `.gitignore` vom Repo ausgeschlossen.
Daten liegen unter `%APPDATA%\rechnungs-sortierer`.
