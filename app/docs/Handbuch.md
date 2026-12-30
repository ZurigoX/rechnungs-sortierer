# Rechnungs-Sortierer – Handbuch

Für Benutzerinnen und Benutzer (Teil 1) und für Administratoren, die die App einrichten, weitergeben und
betreuen (Teil 2). In der App: **Hilfe › Handbuch** (F1). Technische Einzelheiten stehen im `README.md`
des Programms.

**Teil 1 – Benutzer**
1. [Was die App macht](#1-was-die-app-macht)
2. [Das Fenster](#2-das-fenster)
3. [Der tägliche Ablauf](#3-der-tägliche-ablauf)
4. [Die Felder](#4-die-felder)
5. [Werte korrigieren](#5-werte-korrigieren)
6. [Dokumente zusammenführen, trennen, sortieren, löschen](#6-dokumente-zusammenführen-trennen-sortieren-löschen)
7. [Ablegen, Archiv und Rückgängig](#7-ablegen-archiv-und-rückgängig)
8. [Bezahlt-Stempel](#8-bezahlt-stempel)
9. [Steuerunterlagen und zweiter Ort](#9-steuerunterlagen-und-zweiter-ort)
10. [Positionen (Rechnungszeilen)](#10-positionen-rechnungszeilen)
11. [Die App lernt mit](#11-die-app-lernt-mit)
12. [KI fragen](#12-ki-fragen)
13. [Mails, Office-Dateien und Fotos](#13-mails-office-dateien-und-fotos)
14. [Tastenkürzel](#14-tastenkürzel)
15. [Häufige Fragen](#15-häufige-fragen)

**Teil 2 – Administratoren**
16. [Voraussetzungen und Installation](#16-voraussetzungen-und-installation)
17. [Erster Start und Systemprüfung](#17-erster-start-und-systemprüfung)
18. [Profile und Empfänger](#18-profile-und-empfänger)
19. [Ordner und Dateinamen](#19-ordner-und-dateinamen)
20. [Listen und Gelerntes pflegen](#20-listen-und-gelerntes-pflegen)
21. [KI einrichten (Ollama)](#21-ki-einrichten-ollama)
22. [Netzlaufwerke](#22-netzlaufwerke)
23. [Daten sichern und auf einen anderen Rechner umziehen](#23-daten-sichern-und-auf-einen-anderen-rechner-umziehen)
24. [Neue Version installieren](#24-neue-version-installieren)
25. [Programm bauen und weitergeben](#25-programm-bauen-und-weitergeben)
26. [Fehlersuche](#26-fehlersuche)
27. [Datenordner, Einstellungen, Kommandozeile](#27-datenordner-einstellungen-kommandozeile)
28. [Datenschutz](#28-datenschutz)

---

# Teil 1 – Benutzer

## 1. Was die App macht
Gescannte und heruntergeladene Rechnungen, Mahnungen, Verträge, Kontoauszüge usw. landen in einem
**Eingangsordner**. Die App

- liest jedes Dokument (auch Scans, per Texterkennung) und trennt Stapel-Scans in einzelne Dokumente,
- erkennt Empfänger, Dokumenttyp, Lieferant, Leistung, Nummer, Datum, Betrag usw.,
- schlägt Ordner und Dateinamen in Ihrer bestehenden Ablage vor,
- legt die Dokumente nach Ihrer Prüfung dort ab und verschiebt die Originale ins Archiv.

Alles läuft auf Ihrem Rechner; nichts geht ins Internet. Jeder Schritt lässt sich rückgängig machen.

## 2. Das Fenster

| Bereich | Inhalt |
|---|---|
| **Werkzeugleiste** (oben) | Profil, *Ordner wählen…*, *Erkennen*, *Abgehakte ablegen*, *Rückgängig*, *Neue Dateien erkennen* mit Haken *automatisch*, *XML neben PDF speichern*, *Abgelegte ausblenden* |
| **Liste** (links) | alle erkannten Dokumente; **gelb** = bitte prüfen; Dokumente aus derselben Datei haben dieselbe Hintergrundfarbe; Haken = geprüft |
| **Vorschau** (Mitte) | alle Dokumente als ein Seitenstreifen; Mausrad blättert, Strg+Mausrad zoomt; vor jedem Dokument ein farbiger Balken |
| **Rechte Seite** | Reiter *Angaben* (die Felder, darunter *Ablage* mit dem Zielpfad) und *Positionen bearbeiten*; unten immer die Positionen des Dokuments |
| **Protokoll** (unten) | jede Aktion mit Uhrzeit, Warnungen (⚠) und Hinweise (ℹ) |

**Größe anpassen:** Zwischen den Bereichen liegen graue Trenngriffe (blau, wenn die Maus darüber ist). Ziehen
ändert die Größe; kein Bereich verschwindet ganz. Die Aufteilung wird gespeichert. **Hilfe › Fensteraufteilung
zurücksetzen** stellt die Standard-Aufteilung wieder her.

Fährt man mit der Maus über ein Feld oder einen Knopf, erklärt ein Hinweis, wozu er dient.

## 3. Der tägliche Ablauf
1. **Scannen** bzw. PDFs in den Eingangsordner legen. Ist *automatisch* angehakt, erscheinen neue Dateien von
   selbst in der Liste (sonst *Neue Dateien erkennen*). Beim Start liest die App den Eingang selbst.
2. **Dokument prüfen:** links ein Dokument wählen, in der Vorschau ansehen, rechts die Felder kontrollieren.
   Gelbe Felder sind unsicher. Unter *Ablage* steht, wohin das Dokument kommt.
3. **Korrigieren**, wo nötig (Kapitel 5).
4. **✓ Geprüft – nächstes** (Strg+Enter) hakt ab und springt zum nächsten Dokument. Dabei lernt die App Ihre
   Korrekturen (Kapitel 11).
5. **Abgehakte ablegen:** alle abgehakten Dokumente werden abgelegt, die Originale archiviert. Abgelegte
   Dokumente verschwinden aus der Liste (*Abgelegte ausblenden*).
6. Beim **Schliessen** fragt die App, falls abgehakte Dokumente noch nicht abgelegt sind: *Ja* = jetzt ablegen,
   *Nein* = für das nächste Mal in der Liste lassen, *Abbrechen* = nicht schliessen.

Die Liste bleibt mit allen Korrekturen gespeichert; beim nächsten Start ist sie sofort wieder da.

## 4. Die Felder

| Feld | Bedeutung |
|---|---|
| **Empfänger** | wem das Dokument gehört – bestimmt die Ablage. Passt er zu keinem Empfänger des Profils, geht das Dokument in den Unbekannt-Ordner (⚠-Hinweis unter *Ablage*). |
| **Typ** | Rechnung, Mahnung, Gutschrift, Vertrag, Police, Kontoauszug … |
| **Lieferant** | Absender; entspricht dem Ordner in der Ablage. Ein neuer Name ergibt einen neuen Ordner. |
| **Leistungsart** | Gruppe, z. B. *Internet & TV*, *Gesundheit*, *Auto* |
| **Leistung** | genauer, z. B. *Halbtax-Abo*, *Internet + Festnetz* (Auswahl passend zur Leistungsart) |
| **Zusatz** | freier Text für den Dateinamen, z. B. «Knie MRI»; ersetzt im Dateinamen die Leistung |
| **Nummer**, **Datum**, **Leistungsdatum**, **Betrag**, **Währung** | Datum immer als `jjjj.mm.tt` |
| **Steuer** | Haken: zusätzlich eine Kopie in den Steuerordner (Kapitel 9) |
| **Bezahlt** | Datum für den Bezahlt-Stempel (Kapitel 8) |
| **Ablage** | Ergebnis: Ordner und Dateiname, Steuerordner, zweiter Ort; 📂 öffnet den Ordner, ✎ ändert ihn (Kapitel 7 und 9) |

## 5. Werte korrigieren
- **Eintippen** – rechts im Feld oder direkt in der Liste (Doppelklick oder F2). Übernommen wird beim Verlassen
  des Feldes oder wenn Sie weitergehen; der Zielpfad unter *Ablage* ändert sich sofort.
- **Aus dem PDF holen** – Knopf *PDF* neben dem Feld, dann in der Vorschau einen Rahmen um den Wert ziehen.
  Datum und Betrag werden dabei richtig umgeformt (`25. Dezember 2026` → `2026.12.25`). Esc bricht ab.
- **✕** neben dem Feld leert es.
- **Betrag rechnen:** Im Feld *Betrag* darf eine Rechnung stehen, z. B. `12.50+7.30`, `3*19.90` oder
  `(100-20)/2`. Mit Enter wird ausgerechnet (`19.80`). Mehrere Beträge aus dem PDF zusammenzählen: *PDF* beim
  Betrag, den ersten Betrag markieren, dann **mit gedrückter Strg-Taste** die weiteren – jeder wird dazugezählt.
  Esc beendet das Markieren.
- **Warum?** (Strg+I) zeigt je Feld, woher der Wert kommt und wie sicher er ist; dort lassen sich Regeln ändern.
- **Neu erkennen** liest das aktuelle Dokument nochmals. *Erkennen* in der Werkzeugleiste fragt, ob nur das
  aktuelle Dokument oder alle neu gelesen werden sollen (alle: Korrekturen gehen verloren).
- **Rückgängig** (Strg+Z) nimmt jeden Schritt zurück, auch mehrere hintereinander.

## 6. Dokumente zusammenführen, trennen, sortieren, löschen
- **Mehrere markieren:** In der Liste mit Strg+Klick einzelne, mit Umschalt+Klick einen Bereich markieren
  (Strg+A: alle). Rechtsklick in die Markierung zeigt oben die **Summe der Beträge** und bietet: alle abhaken,
  zu einem Dokument zusammenführen (nur aufeinanderfolgende), *Wert für alle setzen* (Empfänger, Typ,
  Lieferant, Leistungsart, Währung, Steuerunterlage), Pfade kopieren, ausblenden, löschen. Strg+Z nimmt das
  in einem Schritt zurück.
- **⤒ Zusammenführen:** hängt das Dokument an das vorherige – auch aus einer anderen Scan-Datei. Gut, wenn ein
  Blatt in einem zweiten Scan gelandet ist.
- **✂ Ab hier trennen:** ab der angezeigten Seite beginnt ein neues Dokument.
- **Drehen:** Quer oder kopfüber gescannte Seiten richtet die App selbst auf. Wenn nicht: **⟲ / ⟳** über der
  Vorschau drehen die angezeigte Seite um 90° (Strg+Umschalt+L / R); Rechtsklick in der Vorschau dreht um 180°
  oder das ganze Dokument. Abgelegt wird aufrecht, das Original bleibt; Strg+Z nimmt es zurück.
- **Reihenfolge:** Strg+↑/↓ verschiebt ein Dokument, Strg+Umschalt+↑/↓ eine ganze Datei.
- **Hineinziehen:** Dateien oder ganze Ordner aus dem Explorer auf die Liste links ziehen – sie werden erkannt und
  eingereiht. Die Dateien bleiben, wo sie sind; beim Ablegen werden sie wie Scans aus dem Eingang archiviert.
- **Aus Outlook hineinziehen:** Anhänge aus einer Mail oder ganze Mails aus der Mail-Liste direkt auf die Liste
  ziehen. Sie werden im Eingang gespeichert und erkannt – auch wenn die Mail später gelöscht wird, bleibt der Beleg.
  Derselbe Anhang zweimal gezogen liegt nur einmal im Eingang. (Klassisches Outlook; bei anderen Mailprogrammen den
  Anhang zuerst speichern.)
- **Ausblenden:** Rechtsklick › *Ausblenden* › *Seite …* / *Dokument* / *Ganze Datei* (Dokument: Strg+H; eine Seite
  auch per Rechtsklick in der Vorschau). Ausgeblendetes bleibt für dieses Profil weg – auch nach einem Neustart.
  Der Knopf **Neu einlesen** oben (mit Anzahl) holt alles zurück.
- **Löschen:** Rechtsklick › *Löschen (beim Ablegen)* › *Seite …* / *Dokument* / *Ganze Datei*, oder Taste Entf
  (Dokument). Es wird zuerst nur ausgeblendet und vorgemerkt; gelöscht wird beim nächsten **Abgehakte ablegen**
  (mit Rückfrage). Ganze Dateien kommen in den Papierkorb (Netzlaufwerk: Ordner `_Geloescht\jjjj.mm.tt`).
  Gelöschte Seiten werden beim Archivieren aus dem Original genommen und daneben als eigene PDF abgelegt – der
  Name sagt, zu welchem Dokument sie gehörten (`…__geloescht_S3__zu_<Dokument>.pdf`). Bis zum Ablegen holt
  *Neu einlesen* Vorgemerktes zurück; danach Strg+Z.
- **Abgelegtes Dokument löschen:** Rechtsklick auf ein abgelegtes Dokument › *Abgelegtes Dokument löschen…* –
  sofort, mit Rückfrage; Strg+Z holt es zurück.
- Rechtsklick in der Liste bietet ausserdem: *Datei öffnen*, *Im Ordner zeigen*, *Pfad kopieren*,
  *Zielordner öffnen*, *Bezahlt-Stempel…*.

## 7. Ablegen, Archiv und Rückgängig
- Beim Ablegen werden fehlende Ordner angelegt; vorhandene Dateien werden **nie überschrieben**.
- Das Original kommt ins Archiv, sobald alle Dokumente seiner Datei abgelegt sind.
- Abgelegte Scans sind durchsuchbar (unsichtbare Textebene).
- Bereits abgelegte Dokumente (gleicher Inhalt) werden als «Duplikat» nicht nochmals abgelegt.
- **Rückgängig** nach dem Ablegen löscht die abgelegten Dateien (samt Kopien) und holt die Originale aus dem
  Archiv zurück. Eine Datei, die seither verändert wurde, bleibt.
- Abgelegte Dokumente sind gesperrt. Ändern: Rückgängig, korrigieren, erneut ablegen.
- **Eigener Ablageort:** Unter *Ablage* rechts auf **✎** hinter dem Ziel klicken:
  - *Anderen Ordner – nur für dieses Dokument…*: gilt nur hier, nichts wird gelernt.
  - *Anderen Ordner – merken für Lieferant / Typ…*: die App merkt sich den Ort für diesen **Lieferanten und Typ**
    (z. B. Koller Liegenschaften / Kontoauszug) – er gilt sofort für die gleichen Dokumente in der Liste und
    künftig. Zuerst Lieferant und Typ richtig stellen, dann den Ort wählen.
  - *Eigenen Ort entfernen* / *Gelernten Ort entfernen*: wieder wie vorher.
  Hinter dem Ziel steht dann [nur dieses Dokument] bzw. [gelernt: Lieferant / Typ].

## 8. Bezahlt-Stempel
Im Feld **Bezahlt** ein Datum eintragen (`2026.12.24`, `24.12.2026`, `25. Dezember 2026`), über 📅 wählen,
*Heute* drücken oder mit *PDF* aus dem Dokument holen. Steht im Dokument «dankend erhalten am …», schlägt die
App das Datum vor. Beim Ablegen kommt auf Seite 1 ein roter Stempel «Bezahlt: jjjj.mm.tt» mit Ihrem Namen.

Der Stempel sucht sich eine freie Stelle, möglichst weit oben: von oben nach unten, jede Zeile von links nach
rechts. Unter *Ort* lässt sich eine Ecke wählen oder mit *PDF* eine Stelle
markieren. Bereits abgelegte PDFs: Rechtsklick › *Bezahlt-Stempel…* (auch entfernen). Der Stempel ist eine
Anmerkung, die Seite selbst bleibt unverändert.

## 9. Steuerunterlagen und zweiter Ort
- **Steuer:** Haken setzen (bei Steuerausweisen, Zinsausweisen, Spendenbestätigungen setzt die App ihn selbst).
  Das Dokument wird normal abgelegt und zusätzlich in den Steuerordner des Profils kopiert, z. B. `…\2026\`.
  Anderer Steuerordner für ein einzelnes Dokument: **✎** hinter der Zeile *Steuerordner* (wird nicht gemerkt;
  *Zurück auf den Steuerordner des Profils* hebt es auf).
- **Zweiter Ort:** **✎** hinter *+ Zweiter Ort hinzufügen* bzw. hinter dem zweiten Ort: Ordner nur für dieses
  Dokument, einer der *Letzten Orte*, oder *merken für Lieferant / Typ* (dann bekommt z. B. jeder Kontoauszug von
  Koller automatisch eine Kopie dort). *Keine Kopie* gilt nur für dieses Dokument. Geht zusammen mit dem
  Steuer-Haken.
- Rückgängig entfernt auch diese Kopien.

## 10. Positionen (Rechnungszeilen)
Unten rechts stehen die Positionen des Dokuments. *Kopieren* legt sie in die Zwischenablage (in Excel mit
Strg+V einfügen). Passt die Tabelle nicht: *Bearbeiten…* bzw. Reiter *Positionen bearbeiten* – Bereich
aufziehen, rote Spaltenlinien in der Vorschau verschieben (Doppelklick = neue Linie), Spalten eine Rolle geben
(Menge, Betrag …). *Für «Lieferant» merken* verwendet die Aufteilung künftig automatisch.

## 11. Die App lernt mit
- **Beim Abhaken** (✓ Geprüft) merkt sich die App Ihre Korrekturen für diesen Lieferanten: andere
  Schreibweisen, wenn/dann-Regeln, wo Nummer, Datum und Betrag stehen, das Logo. Strg+Z nimmt auch das Gelernte
  zurück. Abschaltbar unter *KI › Beim Abhaken (Geprüft) lernen*.
- **Korrekturen lernen** (Knopf) lernt sofort, ohne abzuhaken.
- Lernt die App etwas Falsches: *Listen › Gelernte Regeln* (einzeln löschen) oder *Listen › Gelerntes
  zurücksetzen…* für einen Lieferanten.

## 12. KI fragen
Wenn ein Administrator Ollama eingerichtet hat (Kapitel 21): **KI fragen** (Strg+K) schickt das Dokument an
eines oder mehrere Modelle. In der Tabelle je Feld den gewünschten Vorschlag anklicken (✔), *Aktuell* =
behalten, dann *Übernehmen*. Grün = gleich wie jetzt, rot = anders. Angeboten werden nur Modelle, die auf
diesem Rechner installiert sind. Die KI ist langsamer als die normale Erkennung (Sekunden bis Minuten).

Welche Modelle beim Öffnen angekreuzt sind, legt **KI › KI fragen: Standard-Modelle…** fest (oder im Fenster
*Als Standard merken*). Wählt man unten je Modell eine Note, wird die Bewertung beim Übernehmen und beim
Schliessen automatisch gespeichert.

## 13. Mails, Office-Dateien und Fotos
Ausser PDFs werden auch `.eml`/`.msg` (jeder Anhang einzeln), Word/Excel/PowerPoint, Textdateien und Fotos
erkannt und abgelegt. Abgelegt wird das Original unter dem neuen Namen. Zusammenführen und Trennen geht nur
bei PDFs.

## 14. Tastenkürzel

| Taste | Wirkung |
|---|---|
| Strg+Enter | Geprüft – nächstes |
| Strg+Z | Rückgängig |
| Strg+K | KI fragen |
| Strg+I | Warum? – Erkennung erklären |
| F2 / Doppelklick | Wert in der Liste ändern |
| Entf | Dokument zum Löschen vormerken (in der Liste; gelöscht wird beim Ablegen; mehrere: alle markierten) |
| Strg+H | Dokument ausblenden (in der Liste; bei Mehrfachauswahl alle markierten) |
| Strg+Klick / Umschalt+Klick | in der Liste mehrere Dokumente markieren (Rechtsklick: für alle) |
| Strg+Umschalt+L / R | angezeigte Seite 90° nach links / rechts drehen |
| Strg+↑ / Strg+↓ | Dokument nach oben/unten |
| Strg+Umschalt+↑ / ↓ | ganze Datei nach oben/unten |
| Strg+Umschalt+C | Pfad kopieren |
| Strg+Umschalt+P | Profile verwalten |
| Bild↑ / Bild↓ | Seite zurück/weiter |
| Strg+Mausrad | Vorschau zoomen |
| Esc | abbrechen: zuerst das Markieren im PDF, sonst das laufende Erkennen (auch eine laufende KI-Anfrage), sonst die KI im Hintergrund – sofort, auch mitten in einer Seite. Bereits Erkanntes bleibt in der Liste; die übrigen Dateien bleiben im Eingang und werden erst mit *Neue Dateien erkennen* dazugenommen. In Fenstern und beim Bearbeiten einer Zelle schliesst bzw. verwirft Esc wie gewohnt. |
| F1 | dieses Handbuch |

## 15. Häufige Fragen
**Ein neuer Scan erscheint nicht.** Wird er noch geschrieben, wartet die App, bis die Datei fertig ist.
*Neue Dateien erkennen* sucht sofort. Im Protokoll steht, was mit der Datei ist.

**Das Dokument soll in «Unbekannt».** Der Empfänger oder der Lieferant wurde nicht erkannt. Feld korrigieren –
der Pfad ändert sich sofort. Der ⚠-Hinweis unter *Ablage* nennt den Grund.

**Der Pfad ändert sich nicht.** Das Feld verlassen (Enter oder Tab). Bleibt er gleich, bestimmt das Feld den
Pfad nicht (siehe Vorlage des Profils).

**Ich habe falsch abgelegt.** Strg+Z (auch mehrmals). Ist die App schon geschlossen: Administrator, Kapitel 26.

**Ein Dokument ist aus der Liste verschwunden.** Wahrscheinlich ausgeblendet oder zum Löschen vorgemerkt:
Knopf **Neu einlesen** (oben) oder Strg+Z.

**Eine Meldung sagt, ein Ordner sei nicht erreichbar.** Netzlaufwerk verbinden (z. B. N:) und nochmals. Die App
stürzt deswegen nicht ab.

**Die Erkennung ist bei einem Lieferanten immer falsch.** Einmal korrigieren und abhaken – beim nächsten
Dokument dieses Lieferanten stimmt es meist. Sonst *Warum?* ansehen oder den Administrator fragen.

---

# Teil 2 – Administratoren

## 16. Voraussetzungen und Installation
**Zielrechner:** Windows 10 oder 11 (64 Bit), etwa 1 GB frei, keine Administratorrechte nötig. Für KI zusätzlich
Ollama und genug Arbeitsspeicher (mind. 8 GB, für 7–9b-Modelle ab 16 GB RAM empfohlen; eine Grafikkarte
beschleunigt, ist aber nicht nötig – siehe Kapitel 21, *PC ohne Grafikkarte*).
Für automatische Installationen: `winget` (*App-Installer*, bei Windows 11 dabei) und Internet.

**Installation – drei Möglichkeiten:**

| Paket | So installieren |
|---|---|
| `Rechnungs-Sortierer-Setup_<Version>_….exe` | Doppelklick. Mit `_mit-Daten` im Namen werden Einstellungen und Gelerntes gleich übernommen. Liegt `rechnungs-sortierer-modelle_….zip` daneben, werden die KI-Modelle eingespielt. Am Schluss bietet das Setup an, Tesseract zu installieren (falls es fehlt) und die **KI einzurichten** (Kapitel 21). |
| ZIP mit `Installieren.bat` (fertiges Programm) | entpacken, `Installieren.bat` doppelklicken; ohne Internet |
| ZIP mit `Installieren.bat` (Python-Version) | entpacken, `Installieren.bat`; braucht Internet (installiert Python 3.13, Pakete, Tesseract) |

**Download-Version (GitHub):** Unter *Releases* des Repos liegt `Rechnungs-Sortierer-Setup.exe`. Sie enthält keine
Benutzerdaten. Beim ersten Start ist ein Profil **Standard** mit Ordnern unter `Dokumente\Rechnungs-Sortierer`
eingerichtet; als KI-Modell für Text und Bild ist **qwen3.5:4b** eingestellt. Am Schluss des Setups (Haken *KI
einrichten*) schlägt die App passende Modelle für diesen PC vor und installiert auf Wunsch Ollama und das gewählte
Modell. Danach unter
*Datei › Profile verwalten* den Empfänger-Namen und die Ordner anpassen.

**Neu installieren über eine bestehende Installation:** Liegen am gewählten Speicherort schon Benutzerdaten,
fragt das Setup (und `Installieren.bat`): *Benutzerdaten behalten* (empfohlen – nur das Programm wird erneuert)
oder *Alles überschreiben* (mit den Daten aus dem Setup bzw. leeren Standard-Einstellungen). Beim Überschreiben
wird vorher eine Sicherung `rechnungs-sortierer-sicherung_….zip` neben dem Datenordner angelegt.

Meldet Windows «Der Computer wurde durch Windows geschützt»: *Weitere Informationen › Trotzdem ausführen*.

Installiert wird nach `%LOCALAPPDATA%\Programs\Rechnungs-Sortierer`, die Daten liegen in
`%APPDATA%\rechnungs-sortierer`. Deinstallieren: *Einstellungen › Apps › Rechnungs-Sortierer*. Die Daten
bleiben dabei erhalten (die Deinstallation der ZIP-Version fragt, ob sie mit gelöscht werden sollen).

## 17. Erster Start und Systemprüfung
Beim ersten Start einer neuen Version prüft die App selbst, ob alles da ist, und zeigt die **Systemprüfung**,
wenn etwas Wichtiges fehlt. Jederzeit: **Hilfe › Systemprüfung**.

| Punkt | Bedeutung | Wenn ✘ |
|---|---|---|
| Texterkennung (Tesseract) | nötig für Scans; Sprachen Deutsch und Englisch | *Installieren* |
| Lage-Erkennung (osd) | dreht quer eingescannte Seiten | Tesseract neu installieren (bei UB-Mannheim dabei) |
| KI (Ollama) | nur für KI-Funktionen | *Installieren*; installiert, aber nicht gestartet: Ollama aus dem Startmenü starten |
| KI-Modelle | eingestellte Modelle vorhanden? | Modelle importieren oder `ollama pull <name>` |
| Ordner des Profils | Eingang, Ablagen, Unbekannt, Archiv, Steuerordner | Laufwerk verbinden oder Pfade in *Profile verwalten* ändern |

Ohne laufendes Ollama sieht die App keine KI-Modelle, auch wenn die Dateien da sind.

## 18. Profile und Empfänger
**Datei › Profile verwalten…** (Strg+Umschalt+P). Ein **Profil** ist z. B. «Familie» oder «Firma» und hat:

- **Eingang** (wo die Scans landen), **Archiv** (wohin die Originale kommen), **Unbekannt** (Dokumente ohne
  erkannten Empfänger oder Lieferanten), **Steuerordner** mit Unterordner-Vorlage (Standard `{Steuerjahr}`),
- **Dateinamen** (Reiter): Standardvorlage des Profils und abweichende Vorlagen je Dokumenttyp,
- einen oder mehrere **Empfänger** mit: Name, **Ablage** (Wurzel der Lieferanten-Ordner), eigenem
  Unbekannt-Ordner, weiteren Schreibweisen und Adressen (je Zeile eine, z. B. frühere Wohnorte).

Der Empfänger wird am Namen auf Seite 1 erkannt (tolerant: ohne Umlaut, umgekehrt, mit Zweitnamen); bei
gleichem Namen entscheidet die Adresse. Der erste Empfänger (Reihenfolge mit ▲▼) gilt, wenn keiner erkannt
wird – nur bei einem Empfänger im Profil. Fehlende Ordner kann die App beim Speichern anlegen.
*Beim Start öffnen* (★) bestimmt das Startprofil. Name im Bezahlt-Stempel je Profil:
`rs --profil NAME --einstellen stempel_name="Vorname"`.

## 19. Ordner und Dateinamen
Ordner: `<Ablage des Empfängers>\<Lieferant>\[Unterordner]\<Dateiname>`. Bestehende Ordner werden erkannt,
auch wenn sie leicht anders heissen («Rechnungen» für Typ «Rechnung»).

Dateinamen-Vorlagen (Standard kurz): `{Nummer}_{Datum}_{Zusatz|Leistung}_{Leistungsdatum}`. Platzhalter:
`{Lieferant} {Typ} {Nummer} {Datum} {Leistung} {Leistungsart} {Inhalt} {Zusatz} {Leistungsdatum} {Jahr}
{Monat} {Betrag} {Waehrung} {Empfaenger}`. `{A|B}` = A, wenn leer B. Leere Felder fallen samt Trennzeichen weg.

**Unterordner je Lieferant:** *Listen › Lieferanten › Unterordner nach* (z. B. nach Leistung oder Jahr).
Typ-Unterordner (`Rechnungen`, `Verträge`) entstehen automatisch nur, wenn der Lieferanten-Ordner schon so
aufgebaut ist.

## 20. Listen und Gelerntes pflegen
Menü **Listen**:
- *Lieferanten*: weitere Namen und Webadressen je Ordner, Umbenennen (alte Namen ziehen mit), Unterordner.
  Ordner in der Ablage werden nie umbenannt oder gelöscht.
- *Dokumenttypen* und *Leistungsarten und Leistungen*: Stichwörter (stark/schwach/gegen) und Vorrang.
- *Steuerunterlagen (Marker)*: Texte, an denen Steuerdokumente erkannt werden.
- *Gelernte Regeln*: alles, was die App gelernt hat – ansehen, ändern, löschen.
- *Gelerntes zurücksetzen…*: alles oder nur für einen Lieferanten. Vorher wird eine Sicherung angelegt
  (*Sicherung zurückspielen…*). Empfehlung: gezielt den Lieferanten zurücksetzen, der falsch lernt.

Nach dem Speichern einer Liste bietet die App an, offene Dokumente neu zu erkennen.

**Gelerntes vieler Benutzer zusammenführen** – Menü *Listen › Gelerntes teilen*:
1. Jeder Benutzer: *Mein Gelerntes teilen (exportieren)…* in einen gemeinsamen Ordner (z. B. Netzlaufwerk). Es
   entsteht eine Datei je Benutzer. Mit dabei sind nur allgemeine Dinge (Lieferanten, Regeln, Lagen, Logos,
   Typen, Leistungen, Steuer-Marker) – **keine** IBAN, Namen, Adressen, Profile oder Pfade.
2. Jeder Benutzer (oder einmal der Administrator): *Gelerntes anderer zusammenführen…* und denselben Ordner
   wählen. Die App zeigt, was neu ist und was sich ändert; je Eintrag gilt, was **die meisten** gelernt haben.
   Vorher wird gesichert.
3. In der Entwicklungsumgebung: *Mein Gelerntes an Git senden* (oder `Gelerntes_an_git.bat`) schreibt den
   Beitrag nach `gemeinsam\beitraege` im Repo und pusht ihn. Die nächste Download-Version bringt alle Beiträge mit.

## 21. KI einrichten (Ollama)
**Am einfachsten:** *KI › KI einrichten (passende Modelle für diesen PC)…* (auch am Schluss des Setups). Das Fenster
prüft Grafikkarte, Arbeitsspeicher und Prozessor und zeigt, welche Modelle auf diesem PC laufen – mit ungefährer
Dauer pro Seite und Qualität. Die Empfehlung ist vorgewählt (dazu je ein schnelleres und ein genaueres Modell);
*Installieren und einstellen* lädt Ollama (falls es fehlt) und die angekreuzten Modelle, stellt das gewählte Modell
als Text- und Bildmodell ein und schaltet die KI ein (*nur wenn unsicher*).

Von Hand:
1. Ollama installieren (*Hilfe › Systemprüfung › Installieren* oder https://ollama.com).
2. Modell laden: **KI › Modell hinzufügen (herunterladen)…**, z. B. `qwen3.5:4b` (ca. 3.4 GB, liest auch Bilder)
   – mit Fortschritt; oder in der Eingabeaufforderung `ollama pull qwen3.5:4b`; oder aus einem Export
   einspielen (*Datei › KI-Modelle importieren…*). Nicht mehr gebrauchte Modelle: **KI › Modell entfernen…**.
3. Menü **KI**: *Textmodell* und *Bildmodell* wählen, *Verbindung testen*, Modus wählen:
   *Aus* / *Nur wenn unsicher* / *Bei jedem Dokument*.
4. **Zeitlimit pro Anfrage** (Standard 120 s) und **Kontextlänge** (Standard 16384) im Menü *KI*. Auf
   langsamen Rechnern oder mit grossen Bildmodellen das Zeitlimit erhöhen; reicht der Grafikspeicher nicht, die
   Kontextlänge auf 8192 senken.

**PC ohne Grafikkarte:** Die App funktioniert ohne Grafikkarte vollständig; nur die KI ist dann langsamer (etwa
10 Sekunden bis über eine Minute pro Dokument, je nach Prozessor). Die App erkennt das selbst (*KI › Rechner für
KI › Automatisch erkennen*) und stellt sich darauf ein: längeres Zeitlimit, kleineres Seitenbild, Seitenbild nur
bei Scans, Modell bleibt 30 Minuten geladen. Mit **KI › KI im Hintergrund** (Standard) erscheint die Liste sofort;
die KI ergänzt unsichere Dokumente danach nacheinander (Statuszeile «KI: 3 von 12 …»). Was du schon geändert oder
abgehakt hast, lässt sie in Ruhe. Antwortet die KI zweimal nicht im Zeitlimit, schaltet die App sie für diesen
Durchgang ab und sagt es im Logfenster. Mit weniger als 8 GB Arbeitsspeicher besser ohne KI arbeiten
(*KI › Aus*).

**Welches Modell?** *KI › KI-Modelle vergleichen…*: mehrere Modelle am selben, vorher korrigierten Dokument
fragen, Note geben, *Bewertung speichern*. *KI › Modell-Bewertungen…* zeigt je Modell den Durchschnitt über die
letzten X Bewertungen. Cloud-Modelle und unvollständig geladene Modelle werden nicht angeboten.

**Welche Modelle passen auf diesen PC?** *KI › PC-Ausstattung für KI (Modelle bei Google finden)…* zeigt
Prozessor, Arbeitsspeicher, Grafikkarte mit Grafikspeicher, freien Platz und Ollama. *In Google fragen* öffnet
Google im KI-Modus mit einer fertigen Frage, die 8 Modelle vorschlägt (2 schnelle, 2 schnelle und gute, 2
langsamere und bessere, 2 nur auf Qualität). Die vorgeschlagenen Namen dann bei *KI › Modell hinzufügen…*
eingeben und mit *KI › KI-Modelle vergleichen…* am eigenen Dokument prüfen.

## 22. Netzlaufwerke
Eingang und Ablage dürfen auf einem Netzlaufwerk liegen (`N:\`, `\\server\…`). Die App kopiert Dateien zum
Lesen kurz lokal, prüft den Eingang dort alle 60 s statt ihn zu überwachen und wartet, bis ein Scan fertig
geschrieben ist. Ist das Laufwerk nicht verbunden, meldet die App den Ordner, statt abzustürzen. Gelöschte
Dateien kommen dort in `_Geloescht\jjjj.mm.tt` (Netzlaufwerke haben keinen Papierkorb).

## 23. Daten sichern und auf einen anderen Rechner umziehen
**Profile allein weitergeben:** *Datei › Profile exportieren…* (Profile auswählen) schreibt eine Datei; auf dem
anderen Rechner *Datei › Profile importieren…*: Profile auswählen, festlegen, was mit gleichnamigen geschieht
(dazunehmen als «Name (2)», ersetzen, überspringen) und **Pfade anpassen** – z. B. `N:\` → `M:\`, wenn das
Netzlaufwerk dort einen anderen Buchstaben hat. Fehlende Ordner meldet die App danach. Die Datei enthält Namen und
Adressen der Empfänger.

**Speicherort der Benutzerdaten:** Das Setup fragt danach (Seite *Speicherort der Benutzerdaten*, Standard
`%APPDATA%\rechnungs-sortierer`), ebenso `Installieren.bat`. Später ändern: *Datei › Speicherort der
Benutzerdaten…* – die Daten werden dorthin kopiert, der neue Ort gilt ab dem nächsten Start. Gut z. B. für einen
Ordner, der täglich gesichert wird. Nicht für mehrere Benutzer gleichzeitig denselben Ordner verwenden.

- **Datei › Nur Benutzerdaten exportieren…** schreibt `rechnungs-sortierer-daten_jjjj-mm-tt.zip`: Einstellungen,
  Profile, Listen, Gelerntes, Vorlagen, Protokolle, KI-Beispiele und -Bewertungen. Wenn Modelle installiert
  sind, fragt die App, welche KI-Modelle mitkommen (mit Grösse und Bewertungen, sortierbar, *Alle*/*Keine*).
- **Datei › Benutzerdaten importieren…** spielt ein Paket ein; die bisherigen Daten werden vorher gesichert.
- **Datei › Ganze App exportieren…** schreibt ein Installationspaket mit Programm, Daten, Handbuch und auf Wunsch
  den KI-Modellen.
- Als regelmässige Sicherung genügt der Export der Benutzerdaten. Die abgelegten Dokumente selbst sichern Sie
  mit Ihrer normalen Datensicherung.

Auf dem neuen Rechner nach der Installation: *Hilfe › Systemprüfung* und die Ordner in *Profile verwalten*
kontrollieren (Laufwerksbuchstaben können anders sein).

## 24. Neue Version installieren
**Am einfachsten:** *Hilfe › Nach Updates suchen…* oder – wenn die App beim Start eine neue Version gefunden hat –
der Knopf **⬆ Update** oben. Die App zeigt, was neu ist, lädt das Setup von GitHub herunter, schliesst sich und
startet es; Einstellungen, Profile und Gelerntes bleiben (Setup mit «Benutzerdaten behalten»). Das Setup bietet am
Schluss evtl. an, ein KI-Modell zu laden – den Haken weglassen, wenn die Modelle schon da sind.

**Release oder Release Candidate:** Unter **Hilfe › Update-Kanal** wählen: *Release (stabil)* (Standard) bietet nur
fertige Versionen an. *Release Candidate* bietet zusätzlich Vorabversionen zum Testen an (z. B. `v1.2.2-rc1`,
am Knopf «(RC)»). Wer zurück auf *Release* wechselt, bekommt die nächste fertige Version, sobald sie erscheint.

**Privates Repo:** Ohne Zugang meldet die App «Kein veröffentlichtes Release». Dann auf GitHub einen Token anlegen
(*Settings › Developer settings › Personal access tokens › Fine-grained tokens › Generate new token*: nur dieses
Repo, *Contents: Read-only*) und in der App unter **Hilfe › Update-Zugang (GitHub-Token)…** eintragen – die App
prüft ihn und speichert ihn verschlüsselt. Alternativ beim Bauen für alle mitgeben (Secret `RS_UPDATE_TOKEN`,
siehe README); dann kann jeder mit dem Programm den Token lesen – nur Leserecht vergeben.

Von Hand:
Neue Setup.exe einfach über die bestehende Installation ausführen (bzw. das neue Paket mit `Installieren.bat`).
Die Daten in `%APPDATA%\rechnungs-sortierer` bleiben erhalten; neue Standardwerte der Listen werden ergänzt,
eigene Änderungen bleiben. Vorher zur Sicherheit *Nur Benutzerdaten exportieren*. Die Version steht im
Fenstertitel und unter *Hilfe › Über*.

## 25. Programm bauen und weitergeben
Nur in der Python-Version der App: **Datei › Programm bauen**.
1. *Voraussetzungen prüfen…* – zeigt, ob Python, Pakete, PyInstaller/Nuitka, Inno Setup (für die Setup.exe),
   Tesseract und genug Platz vorhanden sind, und übersetzt das Setup-Skript probeweise. Fehlendes Inno Setup
   oder Tesseract per Knopf installieren.
2. Variante wählen: **PyInstaller** (wenige Minuten, empfohlen) oder **Nuitka** (20–60 Minuten). Haken *mit
   Setup* = eine Setup.exe.
3. Fragen beantworten: Benutzerdaten mitnehmen? Welche KI-Modelle – als Datei oder auf dem Zielrechner aus dem
   Internet laden? Wohin speichern?
4. Fortschritt in der Statuszeile; am Schluss *Ordner öffnen*.

Ergebnis: eine Setup.exe (mit Daten) und, wenn Modelle als Datei mitkommen, daneben eine Modell-ZIP. Für einen
USB-Stick: Dateien über 4 GB gehen nicht auf FAT32 – die App warnt vorher. Testen und Fehler beheben: README,
Kapitel *Weitergeben*.

### Bau-Rechner einrichten (PowerShell)
PowerShell öffnen (*Start › «PowerShell»*; keine Administratorrechte nötig). Nach den `winget`-Befehlen ein
**neues** PowerShell-Fenster öffnen, damit die neuen Programme gefunden werden.

```powershell
# 1. Programme (winget ist bei Windows 11 dabei; sonst «App-Installer» aus dem Microsoft Store)
winget install --id Python.Python.3.13 -e          # Python 3.13
winget install --id Git.Git -e                     # Git (Projekt holen, Gelerntes an Git senden)
winget install --id JRSoftware.InnoSetup -e        # Inno Setup 6 (für die Setup.exe)
winget install --id UB-Mannheim.TesseractOCR -e    # Texterkennung (wird ins Programm gepackt)
winget install --id Ollama.Ollama -e               # optional: KI, nur zum Mitnehmen von Modellen

# 2. Projekt holen und Python-Umgebung einrichten
git clone <Adresse-des-Repos> rechnungs-sortierer
cd rechnungs-sortierer
py -3.13 -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m pip install --upgrade pip
pip install -r requirements.txt
pip install "pyinstaller>=6.10"                    # optional: bauen.py installiert es sonst selbst

# 3. Prüfen, testen, bauen
python -m pytest -q                                # alle Tests
python packaging\bauen.py pruefen                 # Voraussetzungen + Probe-Übersetzung setup.iss
python packaging\bauen.py pyinstaller --setup     # Setup.exe in dist\
python packaging\bauen.py pyinstaller --download  # wie die GitHub-Download-Version

# 4. Download-Version auf GitHub veröffentlichen (baut GitHub selbst)
git tag v1.0.0
git push origin v1.0.0
# ... oder als Release Candidate (Version in app\__init__.py z. B. "1.2.2-rc1 (...)"):
git tag v1.2.2-rc1
git push origin v1.2.2-rc1
```

Meldet `Activate.ps1` «Die Ausführung von Skripts ist auf diesem System deaktiviert», einmal
`Set-ExecutionPolicy -Scope CurrentUser RemoteSigned` ausführen und nochmals. Prüfen, ob alles gefunden wird:
`python --version`, `git --version`, `tesseract --version`, `ollama --version`. Für Nuitka lädt `bauen.py` beim
ersten Mal einen C-Compiler selbst (braucht Internet).

## 26. Fehlersuche

| Was | Wo |
|---|---|
| Was die App gerade tut, Warnungen | Protokoll unten im Fenster |
| unerwartete Fehler | `%APPDATA%\rechnungs-sortierer\fehler.log` |
| ausführliche Aufzeichnung | *Hilfe › Debug-Protokoll aufzeichnen*, Problem nachstellen, *Debug-Protokoll öffnen* (`debug.log`); danach wieder ausschalten (macht die App langsamer) |
| App reagiert nicht | `haenger.log` (wird ab 15 s Stillstand selbst geschrieben, bei langem Stillstand alle 15 s erneut) |
| «KI fragen» braucht lange | Das Fenster erscheint sofort und zeigt «Modelle werden geladen …». Die Fähigkeiten der Modelle merkt sich die App; ab dem zweiten Mal geht es schneller. Die Ollama-Adresse steht in `settings.json` (`ollama_url`); `http://127.0.0.1:11434` ist auf Windows schneller als `localhost` (stellt die App selbst um) |
| Protokolle zu gross? | *Hilfe › Protokolle (Grösse, aufräumen)…*: Grössen, *Jetzt aufräumen*. Die App räumt auch selbst auf (einmal am Tag): `debug.log` max. 5 MB, `fehler.log`/`haenger.log` max. 1 MB, je 3 alte Dateien, alte nach 30 Tagen weg; Ablage-Protokolle werden nie gelöscht, nach 3 Monaten je Jahr zusammengefasst; das Protokoll unten im Fenster zeigt die letzten 5000 Zeilen und ist nach dem Neustart leer |
| Ablage-Protokolle | `protokolle\` im Datenordner; Rückgängig nach dem Schliessen: `rs --rueckgaengig letzte` |
| fehlende Programme, Ordner, Modelle | *Hilfe › Systemprüfung* |

**Häufige Probleme**
- *Scans werden nicht gelesen* – Tesseract fehlt: Systemprüfung › Installieren. Meldet das Protokoll «Failed
  loading language 'deu'», fehlen die deutschen Sprachdaten im Ordner, den die Texterkennung benutzt – die
  Systemprüfung zeigt diesen Ordner an (ab Version 1.0.2).
- *KI-Modelle fehlen* – Ollama läuft nicht oder ist nicht installiert: Systemprüfung; `ollama list`.
- *KI bricht mit «Zeitlimit überschritten» ab* – *KI › Zeitlimit pro Anfrage* erhöhen.
- *Ordner nicht erreichbar* – Laufwerk verbinden oder Pfade in *Profile verwalten* korrigieren.
- *Office-Datei hängt* – nach 90 s bricht die App ab und merkt sich die Datei (`office_haenger.json`).
- *Fenster passt nicht auf den Bildschirm* – *Hilfe › Fensteraufteilung zurücksetzen*.

Bei Fehlern, die Sie melden: Version (*Hilfe › Über*), `fehler.log` und wenn möglich `debug.log` mitschicken –
**ohne** echte Rechnungen.

## 27. Datenordner, Einstellungen, Kommandozeile
**Datenordner** `%APPDATA%\rechnungs-sortierer` (Pfad unter *Hilfe › Über*): `settings.json` (Einstellungen und
Profile), Listen (`lieferanten.json`, `kategorien.json`, `dokumenttypen.json`, `steuer_marker.json`), Gelerntes
(`gelernt.json`, `tabellen_vorlagen.json`, `ki_beispiele.jsonl`), gespeicherte Listen (`sitzungen\`),
Protokolle, Zwischenspeicher und Logs. Dateien nur bei geschlossener App von Hand bearbeiten.

Die wichtigsten Einstellungen sind in der App erreichbar. Die vollständige Liste der Einstellungen steht im
README (*Einstellungen*).

**Kommandozeile** (fertiges Programm: `rs`, Python-Version: `python -m app.cli`):

    rs --version
    rs --profile                                   Profile anzeigen
    rs --systempruefung
    rs --kurz --csv C:\Temp\vorschau.csv           Probelauf, nichts wird verändert
    rs --kurz --ablegen                            wirklich ablegen
    rs --rueckgaengig letzte
    rs --daten-export D:\Sicherung
    rs --profil Familie --einstellen eingang="C:\Scans"

## 28. Datenschutz
Die App arbeitet nur lokal. KI-Anfragen gehen an Ollama auf diesem Rechner (bzw. an die eingestellte Adresse);
Cloud-Modelle werden nicht angeboten. **Benutzerdaten-Pakete enthalten Zwischenspeicher mit Inhalten echter
Dokumente** (z. B. Texterkennung, Vorschauen) – behandeln Sie diese Pakete wie die Dokumente selbst: nicht per
Mail verschicken, USB-Stick nach dem Umzug löschen.
