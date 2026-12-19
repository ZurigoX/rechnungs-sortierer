# Gemeinsames Gelerntes

`beitraege/<id>.json` – je Benutzer ein Beitrag mit allgemeinem Gelerntem (Lieferanten, Regeln, Lagen, Logos,
Typen, Leistungen, Steuer-Marker) **ohne** IBAN, Namen, Adressen, Pfade.

- Beitrag schreiben und senden (Entwicklungsumgebung): `Gelerntes_an_git.bat` oder in der App
  *Listen › Gelerntes teilen › Mein Gelerntes an Git senden*.
- Übernehmen: *Listen › Gelerntes teilen › Gelerntes anderer zusammenführen…* (Ordner `gemeinsam\beitraege`) oder
  `python -m app.cli --gelerntes-zusammenfuehren gemeinsam\beitraege`. Je Eintrag gilt, was die meisten gelernt haben.
- Die Download-Version (GitHub-Release) bringt diese Beiträge mit und übernimmt sie beim ersten Start.
