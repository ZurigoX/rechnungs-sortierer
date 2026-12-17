"""Nachgebauter Kontoauszug (zwei Tabellen, Fusszeile) fuer Tests - keine echten Daten."""
import pymupdf


def make_statement(path, footer_gap: float = 120) -> None:
    doc = pymupdf.open()
    p = doc.new_page(width=595, height=842)

    def t(x, y, s, fs=9, right=False):
        if right:
            x -= pymupdf.get_text_length(s, fontsize=fs)
        p.insert_text((x, y), s, fontsize=fs)
    t(40, 50, "Kontoauszug", 20)
    t(40, 70, "01.07.2026 - 31.07.2026 / Monatlich: Nummer 7", 8)
    t(330, 70, "Erstellt am   1. August 2026", 8)
    # Tabelle 1: Konto auf einen Blick
    y = 100
    t(40, y, "Ihr Konto auf einen Blick"); t(300, y, "Belastungen", right=False); t(380, y, "Gutschriften")
    t(500, y, "Kontostand")
    for label, bel, gut, stand in (("Anfangssaldo", "", "", "87 882.83"), ("Total Gutschriften", "", "9 502.15", ""),
                                   ("Total Belastungen", "6 298.20", "", ""), ("Schlusssaldo", "", "", "91 086.78")):
        y += 13
        t(40, y, label)
        if bel: t(350, y, bel, right=True)
        if gut: t(440, y, gut, right=True)
        if stand: t(550, y, stand, right=True)
    # Tabelle 2: Buchungen
    y += 22
    t(40, y, "Datum"); t(80, y, "Informationen"); t(300, y, "Belastungen"); t(380, y, "Gutschriften")
    t(460, y, "Valuta"); t(500, y, "Kontostand")
    rows = [("01.07.26", ["E-BANKING-AUFTRAG", "STWEG BAUMGARTENWEG 1", "CH TURGI 5300"], "1 550.00", "", "01.07.26", "86 332.83"),
            ("06.07.26", ["ZAHLUNG DEBITKARTE", "Altstadt-Kebab", "5200 Brugg AG"], "13.00", "", "02.07.26", "86 319.83"),
            ("24.07.26", ["SALAEREINGANG", "GROSS GENERALUNTERNEHMUNG AG"], "", "9 502.15", "24.07.26", "94 570.98")]
    for d, info, bel, gut, val, stand in rows:
        y += 14
        t(40, y, d); t(80, y, info[0])
        if bel: t(350, y, bel, right=True)
        if gut: t(440, y, gut, right=True)
        t(460, y, val); t(550, y, stand, right=True)
        for extra in info[1:]:
            y += 11
            t(80, y, extra)
    # Fusszeile weit unten
    y += footer_gap
    t(40, y, "Formular ohne Unterschrift", 8); t(300, y, "UBS Helpetica", 8); t(520, y, "Seite 1 / 3", 8)
    t(40, y + 14, "GNZKOA01 / 001000 / UR9CEK", 6); t(300, y + 14, "31.07.2026", 6)
    doc.save(str(path))
