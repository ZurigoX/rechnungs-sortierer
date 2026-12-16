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

## Dokumenttyp, Ablage und Dateinamen (Trockenlauf)
Der Dokumenttyp (Rechnung, Mahnung, Vertrag, Police, Anleitung, Infoschreiben, ...) wird ueber
`%APPDATA%\rechnungs-sortierer\dokumenttypen.json` erkannt (frei erweiterbar, je Typ eigener
Ordnername und eigene Namensvorlagen moeglich).

Vorlagen in `settings.json`:

    "ablage_vorlage": "{Lieferant}\\{Typ}"
    "name_lang": "{Lieferant}_{Typ}_{Nummer}_{Datum}_{Leistung}_{Leistungsdatum}"
    "name_kurz": "{Nummer}_{Datum}_{Leistung}_{Leistungsdatum}"
    "dateiname": "kurz"

Platzhalter: {Lieferant} {Typ} {Nummer} {Datum} {Inhalt} {Leistung} {Leistungsart}
{Leistungsdatum} {Jahr} {Monat} {Betrag} {Waehrung}. {Leistung} = genauere Leistung (z. B. Internet + Festnetz, Implantat);
{Inhalt} = Leistung, sonst Leistungsart.
Die CLI zeigt nur Vorschlaege (Spalten Zielpfad, Dateiname kurz/lang); es wird nichts verschoben.

## Ablegen und Archiv
Einmal einstellen (wird in settings.json gespeichert):

    python -m app.cli --einstellen ablage="C:\Temp\Test KI" eingang="C:\Temp\Eingang" archiv="C:\Temp\Archiv"

Danach genuegt `python -m app.cli --kurz --ablegen` (ohne Pfad wird der Eingang verarbeitet).
Ohne `--ablegen` ist jeder Lauf ein Trockenlauf. Mit `--ablegen` werden die Dokumente in die Ablage
geschrieben (fehlende Ordner werden angelegt, nie ueberschreiben, Protokoll). Danach wird das Original
ins Archiv verschoben (`<Archiv>\JJJJ-MM\`; ohne Einstellung `<Eingang>\_Archiv`), aber nur wenn alle
Dokumente der Datei abgelegt wurden. `--kein-archiv` laesst die Originale liegen.

    python -m app.cli "C:\Eingang" --ablage "C:\Temp\Test KI" --kurz --csv C:\temp\u.csv            # Vorschau
    python -m app.cli "C:\Eingang" --ablage "C:\Temp\Test KI" --kurz --csv C:\temp\u.csv --ablegen   # ablegen
    python -m app.cli --rueckgaengig letzte                                                          # letzten Lauf zuruecknehmen

Bestehende Ordner werden auf jeder Ebene erkannt ("Rechnung" -> "Rechnungen", "Vertrag" -> "Verträge").
Unterordner nach Dokumenttyp nur, wenn fuer den Lieferanten so bestimmt (`typ_unterordner` in settings.json):
"auto" = nur wenn der Lieferanten-Ordner schon Typ-Unterordner hat; je Lieferant ueberschreibbar in
`%APPDATA%\rechnungs-sortierer\lieferanten.json`, z. B. `{"Swisscom": {"typ_unterordner": true}}`.
Bereits abgelegte Seiten derselben Datei werden uebersprungen. Liegt dasselbe Dokument aus einer
anderen Datei schon da (gleicher Name, gleiche Seitenzahl, fast gleicher Text, z. B. zwei Scan-Versionen),
wird es als "Duplikat" nicht nochmals abgelegt.
Typ-Ordner mit anderem Namen werden erkannt: Kontoauszug -> "Auszüge", Steuerdokument -> "Steuern",
Infoschreiben -> "Korrespondenz".
Protokolle: `%APPDATA%\rechnungs-sortierer\protokolle`.

## Profile, Empfaenger und unbekannte Dokumente
Ein Profil hat einen oder mehrere Empfaenger, jeder mit eigener Ablage. Das Programm erkennt am Namen
auf der ersten Seite, an wen ein Dokument geht (auch "ZUERCHER MARKUS", Initialen, leichte Lesefehler);
bei gleichem Namen entscheidet die Adresse. Jeder Empfaenger kann beliebig viele Adressen haben
(`adresse="A;B;C"` setzt die Liste, `adresse+=` ergaenzt, `adresse-=` entfernt).

    python -m app.cli --profil Familie --empfaenger "Markus Zürcher" ablage="C:\Temp\Test KI" adresse="Baumgartenweg 1, 5300 Turgi"
    python -m app.cli --profil Familie --empfaenger "Markus Zürcher" adresse+="Brühlstrasse 17, 5412 Gebenstorf"   # weitere (fruehere) Adresse
    python -m app.cli --profil Familie --empfaenger "Anna Zürcher" ablage="D:\Ablage Anna" namen="A. Zürcher"
    python -m app.cli --profil Familie --einstellen eingang="C:\Scans" archiv="C:\Scans\Archiv" unbekannt="C:\Scans\Unbekannt"
    python -m app.cli --profile                      # anzeigen
    python -m app.cli --einstellen profil=Familie    # aktives Profil wechseln
    python -m app.cli --profil Firma --kurz          # einmalig mit anderem Profil arbeiten

Unbekannte Dokumente:
- Lieferant nicht erkannt: direkt in den Unbekannt-Ordner (des Empfaengers, sonst des Profils, sonst
  allgemein `--einstellen unbekannt=...`); ohne Einstellung wie bisher `<Ablage>\Unbekannt`.
- Empfaenger nicht erkannt (mehrere im Profil): in den Unbekannt-Ordner des Profils, darunter Lieferant;
  ohne Unbekannt-Ordner in die Ablage des ersten Empfaengers.
Die Ablage jedes Empfaengers muss existieren; Unterordner und der Unbekannt-Ordner werden angelegt.

## KI (Ollama)
Die KI wird nur mit `--ki` (nur bei unsicheren Dokumenten) oder `--ki-immer` gefragt, oder dauerhaft
mit `--einstellen ki=auto`. Am Ende des Laufs steht, wie viele Anfragen es gab und ob das Modell auf der
GPU oder der CPU lief (dasselbe zeigt `ollama ps` in einem zweiten Fenster).

## Aufteilung und Beilagen
Beilagen bleiben beim Hauptdokument: Seiten "2 von n", Kopien der gemahnten Rechnung, Lieferscheine an
den Absender der Vorseite (z. B. Labor an die Praxis), Seiten mit gemeinsamer Referenznummer und Seiten
ohne eigene Nummer/eigenes Datum. `--debug` zeigt die Bewertung jeder Seitengrenze.
Kleine Dateien (bis 6 Seiten) werden vorsichtiger getrennt; grosse Stapel-Scans (ab 20 Seiten) trennen
eher, z. B. bei neuer Anschrift an den Empfaenger oder einem neuen Logo-Namen oben auf der Seite.

## Leistung aus der Betreffzeile
Findet das Woerterbuch keine Leistung, wird die Betreffzeile genommen (Zeile vor der Anrede oder erste
Textzeile nach der Rechnungsnummer), z. B. "Wäschetrockner repariert"; sonst die teuerste Position.

## Eigene Namen und Aliase
- `settings.json` -> `"eigene_namen": ["Vorname Nachname"]`: der Empfaenger wird nie als Lieferant erkannt.
- `lieferanten.json` -> weitere Namen/Webadressen eines bestehenden Ordners:

      "Bänziger + Zollinger GMBH": {"aliase": ["Elektroberatungscenter", "elektroberatungscenter.ch"]},
      "ICH": {"aliase": ["Vorname Nachname"]}

Bestehende Ordner werden auch erkannt, wenn der Brief sie anders nennt: ueber die Webadresse
(css.ch -> "CSS Versicherung") und ueber das erste Wort im Logo/Absender ("asga" -> "ASGA Pensionskasse").

## Erkennung pruefen (Sollwerte)
1. `python -m app.cli "C:\Testordner" --kurz --csv C:\temp\soll.csv`
2. `soll.csv` in Excel oeffnen, **nur falsche Werte korrigieren**, speichern
   (unveraendert = richtig, leere Zelle = soll leer sein, `*` = egal;
   falsche Aufteilung: richtige Seiten in 'Seiten' eintragen, Zeilen loeschen/kopieren)
3. `python -m app.pruefen C:\temp\soll.csv --ablage "C:\Temp\Test KI" --bericht C:\temp\fehler.csv`

Zeigt die Trefferquote je Feld (mit Vergleich zum letzten Pruefungslauf) und alle Abweichungen.

## Tests
    python -m pytest

## Datenschutz
Echte Rechnungen, `*.db` und `settings.json` sind per `.gitignore` vom Repo ausgeschlossen.
Daten liegen unter `%APPDATA%\rechnungs-sortierer`.
