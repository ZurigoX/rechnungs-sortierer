from pathlib import Path
import pymupdf as fitz
import pytest

from app.db.database import connect, init_db
from app.pdf.reader import read_pdf
from app.pdf.splitter import propose_segments
from app.recognition.fields import find_amount, find_date, find_invoice_number, parse_amount
from app.settings import Settings


def make_pdf(path, pages):
    doc = fitz.open()
    for text in pages:
        page = doc.new_page()
        page.insert_text((50, 72), text, fontsize=11)
    doc.save(str(path))
    doc.close()


def inv(firma, nr, k, n, datum="15.03.2026", betrag="1.234,56"):
    return (f"{firma}\nMusterstrasse 1\n12345 Musterstadt\n\n"
            f"Rechnungsnummer: {nr}\nRechnungsdatum: {datum}\n"
            f"Gesamtbetrag: {betrag} EUR\n\nSeite {k} von {n}\n" + "Text " * 20)


def test_fields():
    t = inv("Firma A", "RE-4711", 1, 1)
    assert find_date(t).value == "2026-03-15"
    assert find_invoice_number(t).value == "RE-4711"
    assert find_amount(t).value == "1234.56"
    assert parse_amount("1'234.50") == parse_amount("1.234,50")


def test_split_multi_document(tmp_path):
    pdf = tmp_path / "sammel.pdf"
    make_pdf(pdf, [
        inv("Strom AG", "S-1", 1, 2), inv("Strom AG", "S-1", 2, 2),
        inv("Handy GmbH", "H-9", 1, 1),
        inv("Strom AG", "S-2", 1, 1),
    ])
    pages = read_pdf(pdf, Settings.load(), use_ocr=False)
    segs = propose_segments(pages)
    assert [(s.page_from, s.page_to) for s in segs] == [(1, 2), (3, 3), (4, 4)]


def test_split_by_invoice_number_without_page_numbers(tmp_path):
    pdf = tmp_path / "x.pdf"
    a = "Rechnungsnummer: A-100\nDatum: 01.01.2026\n" + "x " * 40
    b = "Rechnungsnummer: B-200\nDatum: 02.01.2026\n" + "x " * 40
    make_pdf(pdf, [a, b])
    segs = propose_segments(read_pdf(pdf, Settings.load(), use_ocr=False))
    assert len(segs) == 2


def test_db_seed_and_fts():
    con = connect(":memory:")
    init_db(con)
    names = {r["name"] for r in con.execute("SELECT name FROM document_types")}
    assert {"Rechnung", "Vertrag"} <= names
    con.execute("INSERT INTO document_fts (document_id, text) VALUES ('1', 'Stromrechnung Dezember')")
    assert con.execute("SELECT COUNT(*) FROM document_fts WHERE document_fts MATCH 'Strom*'").fetchone()[0] == 1
    init_db(con)  # zweiter Aufruf darf nichts duplizieren
    assert con.execute("SELECT COUNT(*) FROM document_types").fetchone()[0] == 5


def test_labels_and_values_in_separate_blocks(tmp_path):
    """Nachbau: PDF speichert erst alle Labels, dann alle Werte (Spaltenlayout)."""
    import pymupdf
    doc = pymupdf.open()
    page = doc.new_page()
    rows = [("Rechnungsnummer", "2012916011"), ("Rechnungsperiode", "01.11.2026 - 30.11.2026"),
            ("Rechnungsdatum", "01.12.2026"), ("Total exkl. MWST", "CHF 29.51"),
            ("MWST 8.1%", "CHF 2.39"), ("Rechnungstotal", "CHF 31.90")]
    for i, (label, _) in enumerate(rows):
        page.insert_text((50, 100 + 20 * i), label, fontsize=11)
    page.insert_text((50, 60), "Yallo Rechnung " + "x " * 20, fontsize=11)
    for i, (_, value) in enumerate(rows):
        page.insert_text((300, 100 + 20 * i), value, fontsize=11)
    pdf = tmp_path / "spalten.pdf"
    doc.save(str(pdf)); doc.close()

    text = read_pdf(pdf, Settings.load(), use_ocr=False)[0].text
    assert find_invoice_number(text).value == "2012916011"
    assert find_date(text).value == "2026-12-01"
    amt = find_amount(text)
    assert amt.value == "31.90"
    from app.recognition.fields import find_currency
    assert find_currency(text).value == "CHF"


def test_written_out_dates_and_display_format():
    from app.recognition.fields import format_date
    for text in ("Zürich, 04. Dezember 2026", "4 Dez. 2026", "Genève, le 4 décembre 2026",
                 "December 4, 2026", "Milano, 4 dicembre 2026"):
        assert find_date(text).value == "2026-12-04", text
    assert find_date("Zürich, 04. Dezember 2026").display == "2026.12.04"
    assert format_date("2026-12-01") == "2026.12.01"


def test_written_date_beats_bare_numeric_date():
    text = "Kundennummer 5 Stand 01.12.2026\nZürich, 04. Dezember 2026"
    assert find_date(text).value == "2026-12-04"
    # ein Rechnungsdatum-Label bleibt aber staerker
    assert find_date(text + "\nRechnungsdatum: 03.12.2026").value == "2026-12-03"
    # Periodenzeilen zaehlen nicht
    assert find_date("Rechnungsperiode: 01.11.2026 - 30.11.2026") .confidence < 0.2


SLIP = ("Empfangsschein\nKonto / Zahlbar an\nCH63 3000 0008 3000 5691 6\nSBB AG\n"
        "Zahlbar durch\nWaehrung Betrag\nCHF 175.00\nAnnahmestelle\n"
        "Zahlteil\nZahlbar bis 13. Dezember 2026\n")
LETTER = ("SBB AG\nKundenservice\nPostfach\n3000 Bern\nBern, 08.12.2026\n"
          "Ihr Abonnement. Den Einzahlungsschein finden Sie anbei.\n" + "Text " * 10)
INVOICE = ("SBB AG\nKundenservice\nPostfach\n3000 Bern\nRechnungsnummer: 4017373235\n"
           "Rechnungsbetrag CHF 175.00\nSeite 1 von 1\n" + "Text " * 10)


def test_payment_slip_detection():
    from app.recognition.pagetypes import is_payment_slip
    assert is_payment_slip(SLIP)
    assert not is_payment_slip(LETTER)      # erwaehnt nur das Wort
    assert not is_payment_slip(INVOICE)


def test_letter_invoice_slip_is_one_document(tmp_path):
    pdf = tmp_path / "bundle.pdf"
    make_pdf(pdf, [LETTER, INVOICE, SLIP])
    segs = propose_segments(read_pdf(pdf, Settings.load(), use_ocr=False))
    assert [(s.page_from, s.page_to) for s in segs] == [(1, 3)]


def test_due_date_on_slip_is_ignored_for_document_date():
    from app.recognition.fields import extract_all
    main = LETTER + "\n" + INVOICE
    res = extract_all(main + "\n" + SLIP, date_text=main)
    assert res["Datum"].value == "2026-12-08"
    assert res["Betrag"].value == "175.00"


# ---------- Absender, Zahlschein am Seitenende ----------
KASSE = ("Aerztekasse AG\nwww.aerztekasse.ch\nRechnung fuer Behandlung\nRechnungsdatum: 02.12.2026\n"
         "IBAN CH93 0076 2011 6238 5295 7\nGesamtbetrag CHF 1'450.00\n")
PRAXIS = ("Zahnarztpraxis Muster\nwww.praxis-muster.ch\nLeistungsuebersicht\n"
          "IBAN CH56 0483 5012 3456 7800 9\nPosition 1 Beratung\nPosition 2 Behandlung\n")
HERSTELLER = ("Implantat AG\ninfo@implantat.com\nRechnung Implantat\nCHE-123.456.789 MWST\n"
              "Position 1 Implantat\nPosition 2 Aufbau\n")


def test_fingerprint():
    from app.recognition.sender import fingerprint
    fp = fingerprint(KASSE + HERSTELLER)
    assert "dom:aerztekasse.ch" in fp and "dom:implantat.com" in fp
    assert "uid:CHE123456789" in fp
    assert any(x.startswith("iban:CH93") for x in fp)
    assert fingerprint("Mail an hans@gmail.com") == set()   # Freemail zaehlt nicht



# Fuellseiten: macht aus einer kleinen Datei einen Sammel-Scan (> 6 Seiten)
FILL = ["Muster GmbH\nwww.muster-fill.ch\nRechnung Nr. F-{0}\nRechnungsdatum: 0{0}.03.2026\nTotal CHF 10.00".format(i)
        for i in range(1, 6)]


def test_different_senders_are_split(tmp_path):
    """Kleine Datei = eine Sendung (Rechnung + Leistungsuebersicht + Beilage) bleibt zusammen;
    im Sammel-Scan werden die drei Absender getrennt."""
    pdf = tmp_path / "zahnarzt.pdf"
    make_pdf(pdf, [KASSE, PRAXIS, HERSTELLER])
    segs = propose_segments(read_pdf(pdf, Settings.load(), use_ocr=False))
    assert [(s.page_from, s.page_to) for s in segs] == [(1, 3)]
    make_pdf(pdf, [KASSE, PRAXIS, HERSTELLER] + FILL)
    segs = propose_segments(read_pdf(pdf, Settings.load(), use_ocr=False))
    assert [(s.page_from, s.page_to) for s in segs][:3] == [(1, 1), (2, 2), (3, 3)]
    assert "anderer Absender" in " ".join(segs[1].reasons)


def test_same_sender_is_not_split(tmp_path):
    pdf = tmp_path / "gleich.pdf"
    a = "Praxis Muster\nwww.praxis-muster.ch\nBrief an Patient\n" + "Text " * 10
    b = "Praxis Muster Rechnung\nwww.praxis-muster.ch\nIBAN CH56 0483 5012 3456 7800 9\n" + "Text " * 10
    make_pdf(pdf, [a, b])
    assert len(propose_segments(read_pdf(pdf, Settings.load(), use_ocr=False))) == 1


def test_invoice_with_slip_at_bottom_still_splits(tmp_path):
    """Rechnung MIT Zahlschein am Seitenende darf eine Trennung nicht verhindern."""
    pdf = tmp_path / "zwei.pdf"
    make_pdf(pdf, [KASSE + "x " * 40, PRAXIS + "x " * 40 + "\n" + SLIP] + FILL)
    segs = propose_segments(read_pdf(pdf, Settings.load(), use_ocr=False))
    assert [(s.page_from, s.page_to) for s in segs][:2] == [(1, 1), (2, 2)]


def test_invoice_date_kept_when_slip_on_same_page():
    from app.recognition.fields import extract_all
    from app.recognition.pagetypes import is_payment_slip_only, strip_payment_slip
    page = KASSE + "x " * 40 + "\n" + SLIP
    assert not is_payment_slip_only(page)
    assert "13. Dezember" not in strip_payment_slip(page)
    res = extract_all(page, date_text=strip_payment_slip(page))
    assert res["Datum"].value == "2026-12-02"


def test_invoice_number_variants():
    f = find_invoice_number("Rechnung Nr. Praxis" + " " * 44 + ":226078048")
    assert f.value == "226078048" and "Praxis" in f.hint
    cases = {
        "Rechnungsnummer: 2012916011": "2012916011",
        "Rechnungsnummer 2012916011": "2012916011",
        "Rechnung Nr. 4711 Uhrzeit 12:30": "4711",
        "Invoice No. INV-2026-001": "INV-2026-001",
        "Beleg-Nr.: B/2026/17": "B/2026/17",
        "Rechnungsnr. RE-4711.": "RE-4711",
    }
    for text, expected in cases.items():
        assert find_invoice_number(text).value == expected, text
    # keine Treffer: reine Woerter oder Daten
    assert find_invoice_number("Rechnungsnummer\nRechnungsperiode: 01.11.2026 - 30.11.2026") is None
    assert find_invoice_number("Rechnungsnummer Rechnungsdatum 01.12.2026") is None


# ---------- Leistungsdatum ----------
def test_service_date_variants():
    from app.recognition.fields import find_service_date
    cases = {
        "Rechnungsperiode: 01.11.2026 - 30.11.2026": ("2026-11-01/2026-11-30", "2026.11.01-2026.11.30"),
        "Leistungszeitraum 01.-30.11.2026": ("2026-11-01/2026-11-30", None),
        "Leistungszeitraum: 1. bis 30. November 2026": ("2026-11-01/2026-11-30", None),
        "Leistungsmonat: Dezember 2026": ("2026-12-01/2026-12-31", None),
        "Behandlungsdatum: 13.11.2026": ("2026-11-13", "2026.11.13"),
        "Lieferdatum 05.03.2026": ("2026-03-05", None),
    }
    for text, (value, display) in cases.items():
        f = find_service_date(text)
        assert f is not None and f.value == value, text
        if display:
            assert f.display == display, text


def test_service_date_table_fallback_and_no_pollution():
    from app.recognition.fields import find_service_date
    tab = "Leistungsuebersicht\n13.11.2026 Beratung 50.00\n20.11.2026 Behandlung 120.00\n"
    f = find_service_date(tab)
    assert f.value == "2026-11-13/2026-11-20" and f.confidence < 0.5
    assert find_service_date("Bern, 08.12.2026\nRechnungsdatum: 02.12.2026") is None
    assert find_date("Behandlungsdatum: 13.11.2026\nRechnungsdatum: 02.12.2026").value == "2026-12-02"
    assert find_date("Behandlungsdatum: 13.11.2026").confidence < 0.2


# ---------- Lieferant / Ersteller ----------
def test_supplier_sources():
    from app.recognition.supplier import find_supplier, header_org, slip_creditor
    slip = ("Empfangsschein  Zahlteil\nKonto / Zahlbar an  Konto / Zahlbar an\n"
            "CH63 3000 0008 3000 5691 6  CH63 3000 0008 3000 5691 6\nSBB AG  SBB AG\nBern  Bern\n")
    assert slip_creditor(slip) == "SBB AG"
    assert header_org("Aerztekasse AG\nPostfach\n8000 Zuerich\nRechnung") == "Aerztekasse AG"
    assert header_org("Muster Zahnarztpraxis AG · Postfach 12 · 8000 Zürich\nRechnung") \
        == "Muster Zahnarztpraxis AG"
    assert header_org("Rechnung der Implantat AG\nSeite 1") == "Implantat AG"
    assert header_org("Markus Zürcher\nMusterweg 1\n8000 Zürich\nRechnung 4711") is None
    assert find_supplier(["Text www.praxis-muster.ch Rechnung"]).name == "Praxis Muster"
    assert find_supplier([slip + "Aerztekasse AG\n"]).source.startswith("QR-Zahlschein")
    assert find_supplier(["Hallo\nWelt"]) is None


def test_supplier_matches_existing_folder():
    from app.recognition.supplier import find_supplier
    known = ["Aerztekasse", "SBB", "Swisscom"]
    g = find_supplier(["Ärztekasse AG\nPostfach\nRechnung"], known)
    assert g.folder == "Aerztekasse" and g.name == "Aerztekasse" and g.confidence >= 0.9
    g = find_supplier(["Schweizerische Bundesbahnen SBB\nKundenservice\nRechnung"], known)
    assert g is not None and g.folder == "SBB"
    g = find_supplier(["Neue Firma GmbH\nRechnung"], known)
    assert g.name == "Neue Firma GmbH" and g.folder is None


def test_list_supplier_folders(tmp_path):
    from app.storage.folders import list_supplier_folders
    for n in ("SBB", "Swisscom", ".git", "_archiv"):
        (tmp_path / n).mkdir()
    (tmp_path / "datei.txt").write_text("x")
    assert list_supplier_folders(tmp_path) == ["SBB", "Swisscom"]
    assert list_supplier_folders("") == [] and list_supplier_folders(tmp_path / "gibtsnicht") == []


# ---------- Lieferant: echtes QR-Layout, Logo ueber zwei Zeilen ----------
def _qr_invoice_pdf(path, header=True):
    """Nachbau mit Positionen/Schriftgroessen nach SIX-Norm (Empfangsschein 6/8 pt, Zahlteil 8/10 pt)."""
    import pymupdf
    mm = 72 / 25.4
    doc = pymupdf.open()
    p = doc.new_page()

    def put(x, y, t, s):
        p.insert_text((x * mm, y * mm), t, fontsize=s)
    if header:
        put(20, 20, "ZAHNÄRZTE", 16)
        put(20, 27, "AM STADTTURM", 12)
        put(20, 40, "Zahnärzte am Stadtturm GmbH · Turmweg 2 · 8400 Winterthur", 8)
    put(120, 50, "Herr Max Muster", 10)
    put(120, 55, "Musterweg 1", 10)
    put(20, 80, "Rechnung Nr. Praxis :226078048", 10)
    put(20, 86, "Rechnungsdatum: 02.12.2026", 10)
    y = 192
    put(5, y + 10, "Empfangsschein", 11)
    put(5, y + 17, "Konto / Zahlbar an", 6)
    for k, t in enumerate(["CH44 3199 9123 0008 8901 2", "Zahnärztekasse AG", "Seestrasse 13", "8820 Wädenswil"]):
        put(5, y + 20.5 + 3.5 * k, t, 8)
        put(118, y + 14.5 + 4.5 * k, t, 10)
    put(67, y + 10, "Zahlteil", 11)
    put(118, y + 10, "Konto / Zahlbar an", 8)
    put(118, y + 36, "Referenz", 8)
    put(5, y + 40, "Zahlbar durch", 6)
    put(5, y + 70, "Währung  Betrag", 6)
    put(67, y + 70, "Währung  Betrag", 8)
    put(40, y + 85, "Annahmestelle", 6)
    doc.save(str(path))
    doc.close()


def test_slip_creditor_real_layout_skips_labels(tmp_path):
    from app.recognition.supplier import find_payee, slip_creditor
    pdf = tmp_path / "qr.pdf"
    _qr_invoice_pdf(pdf)
    text = read_pdf(pdf, Settings.load(), use_ocr=False)[0].text
    assert slip_creditor(text) == "Zahnärztekasse AG"
    assert find_payee([text]) == "Zahnärztekasse AG"
    # Label-Zeile direkt unter dem Label (versetzte Spalten) ist nie ein Name
    assert slip_creditor("Empfangsschein  Zahlteil  Konto / Zahlbar an\nCH44 3199 9123 0008 8901 2\n"
                         "Konto / Zahlbar an  Muster AG\nCH44 3199 9123 0008 8901 2\n") == "Muster AG"
    # franzoesisch
    assert slip_creditor("Récépissé  Partie paiement  Compte / Payable à\nCH44 3199 9123 0008 8901 2\n"
                         "Compte / Payable à  Exemple SA\n") == "Exemple SA"


def test_supplier_is_creator_not_billing_service(tmp_path):
    from app.recognition.supplier import find_supplier
    pdf = tmp_path / "qr.pdf"
    _qr_invoice_pdf(pdf)
    text = read_pdf(pdf, Settings.load(), use_ocr=False)[0].text
    g = find_supplier([text])
    assert g.name == "Zahnärzte am Stadtturm GmbH" and g.source == "Briefkopf"
    assert "Zahnärztekasse AG" in g.alternatives
    assert g.confidence < 0.9          # nur eine Quelle, keine Doppelzaehlung derselben Zeile
    # ohne Briefkopf: QR-Empfaenger als Rueckfall
    pdf2 = tmp_path / "ohne_kopf.pdf"
    _qr_invoice_pdf(pdf2, header=False)
    g = find_supplier([read_pdf(pdf2, Settings.load(), use_ocr=False)[0].text])
    assert g.name == "Zahnärztekasse AG" and g.source.startswith("QR-Zahlschein")


def test_logo_split_over_lines_and_prepositions():
    from app.recognition.supplier import header_org
    assert header_org("ZAHNÄRZTE\nAM STADTTURM\nHerr Max Muster\nRechnung") == "Zahnärzte am Stadtturm"
    assert header_org("AM STADTTURM\nHerr Max Muster") is None
    assert header_org("Muster\nGesamtbetrag CHF 100.00") is None          # 'amt' nicht in 'Gesamt'
    assert header_org("Stadt Winterthur\nSteueramt") == "Stadt Winterthur"
    assert header_org("SBB AG\nRechnung") == "SBB AG"


def test_header_and_slip_agree_raises_confidence():
    from app.recognition.supplier import find_supplier
    slip = ("Empfangsschein  Zahlteil  Konto / Zahlbar an\nCH63 3000 0008 3000 5691 6\n"
            "Konto / Zahlbar an  SBB AG\nCH63 3000 0008 3000 5691 6\nSBB AG  Bern\n"
            "Zahlbar durch\nWährung  Betrag\nAnnahmestelle\n")
    g = find_supplier(["SBB AG\nKundenservice\nRechnung\n" + "x " * 80 + "\n" + slip])
    assert g.name == "SBB AG" and g.confidence >= 0.9 and g.alternatives == []


def test_existing_payee_folder_does_not_override_creator(tmp_path):
    from app.recognition.supplier import find_supplier
    pdf = tmp_path / "qr.pdf"
    _qr_invoice_pdf(pdf)
    text = read_pdf(pdf, Settings.load(), use_ocr=False)[0].text
    g = find_supplier([text], ["Zahnaerztekasse", "SBB"])
    assert g.name == "Zahnärzte am Stadtturm GmbH" and g.folder is None
    assert "Zahnaerztekasse" in g.alternatives
    g = find_supplier([text], ["Zahnaerztekasse", "Zahnaerzte am Stadtturm"])
    assert g.folder == "Zahnaerzte am Stadtturm"


def test_stray_letter_and_no_domain_alternative():
    from app.recognition.supplier import find_supplier, header_org
    # Logozeichen 'A' vor dem Namen
    assert header_org("A ZAHNÄRZTE\nAM STADTTURM\nLeistungsuebersicht") == "Zahnärzte am Stadtturm"
    assert header_org("A Zahnärzte am Stadtturm\nLeistungsuebersicht") == "Zahnärzte am Stadtturm"
    assert header_org("Zahnarztpraxis Muster X\nRechnung") == "Zahnarztpraxis Muster"
    # Rechtsform/Abkuerzungen bleiben
    assert header_org("Exemple SA\nFacture") == "Exemple SA"
    assert header_org("A. Muster AG\nRechnung") == "A. Muster AG"
    # Domain nicht als Alternative
    g = find_supplier(["Zahnärzte am Stadtturm GmbH\nwww.zahngeld.ch\nRechnung"])
    assert g.name == "Zahnärzte am Stadtturm GmbH" and g.alternatives == []
    g = find_supplier(["Zahnärzte am Stadtturm GmbH\nwww.zahngeld.ch\nRechnung"], ["Zahngeld"])
    assert "Zahngeld" in g.alternatives
    # nur Domain vorhanden: bleibt als Hauptvorschlag
    assert find_supplier(["Text www.praxis-muster.ch Rechnung"]).name == "Praxis Muster"


def test_appointment_date_is_service_date_not_document_date():
    from app.recognition.fields import find_service_date
    f = find_service_date("Termindatum 29.04.26/07:00:00")
    assert f.value == "2026-04-29" and f.display == "2026.04.29" and f.confidence >= 0.9
    # Termindatum ist nie das Belegdatum
    assert find_date("Termindatum 29.04.26/07:00:00").confidence < 0.2
    assert find_date("Termindatum 29.04.26/07:00:00\nRechnungsdatum: 02.12.2026").value == "2026-12-02"
    # mehrere Termine -> Zeitraum
    f = find_service_date("Termindatum 29.04.26/07:00:00\nPos 1\nTermindatum 13.05.26/08:30:00\n")
    assert f.value == "2026-04-29/2026-05-13" and f.display == "2026.04.29-2026.05.13"
    # naechster Termin zaehlt nicht
    assert find_service_date("Termindatum 29.04.26/07:00:00\nNächster Termin: 15.01.27").value == "2026-04-29"
    assert find_service_date("Ihr nächster Termin: 15.01.2027") is None
    for t in ("Konsultation vom 03.03.2026", "Sitzungsdatum: 03.03.2026", "Untersuchungsdatum 03.03.26"):
        assert find_service_date(t).value == "2026-03-03", t


def test_service_date_from_range_column(tmp_path):
    from app.recognition.fields import find_service_date
    col = ("Position  Bezeichnung  Zeitraum  Betrag\n"
           "1  Grundgebuehr  31.12.25-03.06.26  10.00\n"
           "2  Zuschlag  03.06.26- 30.06.26  5.00\n"
           "3  Grundgebuehr  31.12.25-03.06.26  10.00\n"
           "4  Zuschlag  03.06.26- 30.06.26  5.00\n")
    f = find_service_date(col)
    assert f.value == "2025-12-31/2026-06-30" and f.display == "2025.12.31-2026.06.30"
    assert f.confidence < 0.3 and f.hint == "Spalte Zeitraum"
    # Ueberschrift allein auf eigener Zeile
    f = find_service_date("Zeitraum\n31.12.25-03.06.26\n03.06.26- 30.06.26\n")
    assert f.value == "2025-12-31/2026-06-30"
    # ohne Ueberschrift: nur Positionszeilen (Betrag am Ende), keine Vertragslaufzeit
    assert find_service_date("1  Gebuehr  31.12.25-03.06.26  10.00").hint == "Positionen"
    assert find_service_date("Hinweis 31.12.25-03.06.26 bitte beachten") is None
    assert find_service_date("Vertragslaufzeit 01.01.25 - 31.12.27  0.00") is None
    assert find_service_date("Gerät Raten  01.01.25 - 31.12.27  20.00") is None       # > 400 Tage
    assert find_service_date("Leistungsdatum 15.05.2026\n" + col).value == "2026-05-15"
    # Datumsbereiche duerfen das Belegdatum nicht verdraengen
    assert find_date("Rechnungsdatum: 02.07.2026\n" + col).value == "2026-07-02"
    # als PDF mit echter Spaltenlage
    import pymupdf
    doc = pymupdf.open(); p = doc.new_page()
    p.insert_text((50, 100), "Bezeichnung", fontsize=10); p.insert_text((250, 100), "Zeitraum", fontsize=10)
    for i, (b, z) in enumerate([("Grundgebuehr", "31.12.25-03.06.26"), ("Zuschlag", "03.06.26- 30.06.26")]):
        p.insert_text((50, 120 + 15 * i), b, fontsize=10); p.insert_text((250, 120 + 15 * i), z, fontsize=10)
    pdf = tmp_path / "spalte.pdf"; doc.save(str(pdf)); doc.close()
    text = read_pdf(pdf, Settings.load(), use_ocr=False)[0].text
    assert find_service_date(text).value == "2025-12-31/2026-06-30"


# ---------- Leistungsart ----------
def test_category_examples():
    from app.recognition.category import DEFAULT_CATEGORIES, find_category
    c = DEFAULT_CATEGORIES
    cases = {
        "Swisscom\nInternet L\nblue TV Start\nRouter-Miete\nRechnungsdatum 01.12.2026": "Internet & TV",
        "Yallo Rechnung\nMobile Abo Unlimited\nRoaming EU 2.50": "Handy",
        "ewz\nStromrechnung\nVerbrauch Hochtarif 1'234 kWh\nNetznutzung": "Strom",
        "Garage Muster AG\nFahrzeug: VW Golf, Kontrollschild ZH 12345\nService 30'000 km\nÖlwechsel\nLuftfilter":
            "Auto",
        "Carrosserie Muster\nFahrzeug VW Golf\nReparatur Unfallschaden\nLackierung Stossstange\nErsatzteil":
            "Auto",
        "Zahnärzte am Stadtturm GmbH\nLeistungsuebersicht\nZahnreinigung\nRöntgen": "Gesundheit",
        "Helsana\nPrämienrechnung Januar\nGrundversicherung KVG\nFranchise 2500": "Krankenkasse",
        "SBB\nGeneralabonnement 2. Klasse\nGültig ab 01.01.2027": "ÖV",
    }
    for text, expected in cases.items():
        g = find_category(text, categories=c)
        assert g is not None and g.name == expected, (text, g)
    # Service ohne Auto-Bezug ist kein Auto Service
    g = find_category("Kundenservice\nService-Hotline 0800\nInternet Abo\nRouter", categories=c)
    assert g.name == "Internet & TV"
    # nichts Eindeutiges -> keine Kategorie
    assert find_category("Hallo Welt\nRechnung 4711", categories=c) is None


def test_category_supplier_and_wordstart():
    from app.recognition.category import find_category
    cats = {"Strom": {"lieferanten": ["ewz"], "stark": ["strom"], "schwach": []},
            "Oeko": {"stark": ["*strom"], "schwach": []}}
    assert find_category("Ökostrom Zertifikat", categories=cats).name == "Oeko"   # nur *strom trifft
    g = find_category("Stromrechnung", supplier="ewz", categories=cats)
    assert g.name == "Strom" and "Lieferant:ewz" in g.hits
    # kurze Stichwoerter nur als ganzes Wort
    assert find_category("Aktivierung", categories={"TV": {"stark": ["tv"]}}) is None
    assert find_category("Blue TV", categories={"TV": {"stark": ["tv"]}}).name == "TV"


def test_category_file_created_and_editable(tmp_path):
    import json
    from app.recognition.category import find_category, load_categories
    p = tmp_path / "kategorien.json"
    cats = load_categories(p)
    assert p.exists() and "Strom" in cats and "_hinweis" not in cats
    data = json.loads(p.read_text(encoding="utf-8"))
    data["Velo"] = {"stark": ["velo", "fahrrad"], "schwach": []}
    p.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
    assert find_category("Velo Service Kette", categories=load_categories(p)).name == "Velo"


# ---------- Ordner verarbeiten ----------
def test_cli_processes_folder_and_writes_csv(tmp_path, capsys):
    import csv as _csv
    from app.cli import collect_pdfs, main
    src = tmp_path / "eingang"
    (src / "unter").mkdir(parents=True)
    (src / "_archiv").mkdir()
    make_pdf(src / "a.pdf", [inv("Strom AG", "S-1", 1, 1) + "\nStromrechnung 300 kWh"])
    make_pdf(src / "B.PDF", [inv("Handy GmbH", "H-9", 1, 1) + "\nMobile Abo Roaming"])
    make_pdf(src / "unter" / "c.pdf", [inv("Firma C", "C-3", 1, 1)])
    make_pdf(src / "_archiv" / "alt.pdf", [inv("Alt AG", "X-1", 1, 1)])
    (src / "kaputt.pdf").write_bytes(b"kein pdf")
    (src / "notiz.xyz").write_text("x")                 # unbekannter Typ

    assert [p.name for p in collect_pdfs(src)] == ["a.pdf", "B.PDF", "kaputt.pdf"]
    assert [p.name for p in collect_pdfs(src, recursive=True)] == ["a.pdf", "B.PDF", "kaputt.pdf", "c.pdf"]

    out = tmp_path / "uebersicht.csv"
    rc = main([str(src), "--no-ocr", "--kurz", "--csv", str(out)])
    text = capsys.readouterr().out
    assert rc == 1                                  # eine kaputte Datei -> Rueckgabe 1, Lauf geht weiter
    assert "Fertig: 3 Datei(en), 2 Dokument(e), 1 Fehler" in text
    rows = list(_csv.DictReader(open(out, encoding="utf-8-sig"), delimiter=";"))
    assert [r["Datei"] for r in rows] == ["a.pdf", "B.PDF", "kaputt.pdf"]
    assert rows[0]["Leistungsart"] == "Strom" and rows[0]["Datum"] == '="2026.03.15"'
    assert rows[1]["Leistungsart"] == "Handy" and rows[1]["Dokumentnummer"] == '="H-9"'
    assert rows[0]["Seiten"] == '="1-1"'               # Excel darf daraus kein Datum machen
    assert rows[2]["Fehler"]
    assert main([str(tmp_path / "gibtsnicht"), "--no-ocr"]) == 2


# ---------- Leistung (genauer) ----------
def test_service_from_dictionary():
    from app.recognition.category import DEFAULT_CATEGORIES as C, find_category
    from app.recognition.service import find_service
    sbb = ("SBB AG\nRechnung\nPos  Bezeichnung  Betrag\n1  Halbtax 1 Jahr, 2. Klasse  190.00\n"
           "2  Bearbeitungsgebühr  5.00\nTotal CHF 195.00\n")
    cat = find_category(sbb, "SBB AG", C)
    s = find_service(sbb, cat, C)
    assert cat.name == "ÖV" and s.name == "Halbtax-Abo" and s.confidence >= 0.8
    assert "Halbtax 1 Jahr, 2. Klasse" in s.alternatives          # Position als Alternative
    zahn = "Zahnarztpraxis Muster\n13.11.2026  Dentalhygiene 30 Min  120.00\n13.11.2026  Jahreskontrolle  60.00\n"
    s = find_service(zahn, find_category(zahn, "", C), C)
    assert s.name == "Dentalhygiene + Kontrolle"
    swc = "Swisscom\nblue Internet L  49.00\nblue TV Start  20.00\nRouter-Miete  5.00\nGlasfaser"
    assert find_service(swc, find_category(swc, "", C), C).name == "Internet + TV + Router"


def test_service_from_positions_fallback():
    from app.recognition.category import CategoryGuess
    from app.recognition.service import find_positions, find_service
    t = ("Malerei Muster GmbH\nPos  Bezeichnung  Menge  Preis  Betrag\n"
         "1  Wohnzimmer streichen  1  850.00  850.00\n2  Abdeckmaterial  1  45.00  45.00\n"
         "Zwischensumme 895.00\nMWST 8.1% 72.50\nTotal CHF 967.50\nIBAN CH44 3199 9123 0008 8901 2\n")
    assert [p.text for p in find_positions(t)] == ["Wohnzimmer streichen", "Abdeckmaterial"]
    s = find_service(t, CategoryGuess("Handwerker & Haushalt", 0.5, []), {"Handwerker & Haushalt": {}})
    assert s.name == "Wohnzimmer streichen" and s.source == "teuerste Position" and s.confidence < 0.6
    assert s.alternatives == ["Abdeckmaterial"]
    # Daten/Mengen werden nicht zu Beschreibung oder Betrag
    p = find_positions("13.11.2026  4.0010  Zahnreinigung 30 Min  1  120.00\n2 x  12.50  Rasenmähen  25.00")
    assert [(x.text, str(x.amount)) for x in p] == [("Zahnreinigung", "120.00"), ("Rasenmähen", "25.00")]
    assert find_service("Hallo Welt", None, {}) is None


def test_categories_file_upgrade_keeps_user_changes(tmp_path):
    import json
    from app.recognition.category import CATEGORIES_VERSION, load_categories
    p = tmp_path / "kategorien.json"
    old = {"ÖV": {"stark": ["meinwort"], "schwach": []}, "Velo": {"stark": ["velo"]},
           "Auto Service": {"stark": ["meins"]}}
    p.write_text(json.dumps(old, ensure_ascii=False), encoding="utf-8")
    cats = load_categories(p)
    assert cats["ÖV"]["stark"] == ["meinwort"]                             # eigene Aenderung bleibt
    assert "Halbtax-Abo" in cats["ÖV"]["leistungen"]                       # neu ergaenzt
    assert cats["Auto Service"] == {"stark": ["meins"]} and "Auto" in cats  # selbst geaenderte alte bleibt
    assert "Velo" in cats and "Strom" in cats
    assert json.loads(p.read_text(encoding="utf-8"))["_version"] == CATEGORIES_VERSION


# ---------- KI (Ollama), mit Schein-Server ----------
def _fake_ollama(answer, status=200):
    import json, threading
    from http.server import BaseHTTPRequestHandler, HTTPServer
    seen = []

    class H(BaseHTTPRequestHandler):
        def do_POST(self):
            body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
            seen.append(body)
            self.send_response(status)
            self.send_header("Content-Type", "application/json")
            self.end_headers()
            self.wfile.write(json.dumps({"message": {"content": json.dumps(answer)}}).encode())

        def log_message(self, *a):
            pass
    srv = HTTPServer(("127.0.0.1", 0), H)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    return srv, seen


def test_ki_suggestion_via_fake_ollama():
    from app.llm.ollama import suggest_service
    from app.recognition.service import Position
    srv, seen = _fake_ollama({"leistung": "Halbtax-Abo", "kategorie": "ÖV & Reisen", "sicherheit": 0.9})
    try:
        st = Settings(ollama_url=f"http://127.0.0.1:{srv.server_port}", ollama_timeout=5)
        g = suggest_service("SBB Rechnung ...", ["ÖV & Reisen", "Strom"],
                            [Position("Halbtax 1 Jahr", 190)], st)
    finally:
        srv.shutdown()
    assert g.name == "Halbtax-Abo" and g.category == "ÖV & Reisen" and g.confidence <= 0.6
    req = seen[0]
    assert req["model"] == st.ollama_model and req["stream"] is False
    assert "Halbtax 1 Jahr" in req["messages"][1]["content"]
    assert req["format"]["properties"]["kategorie"]["enum"][-1] == "Sonstiges"


def test_ki_answer_validation():
    import json
    from app.llm.ollama import parse_answer
    mk = lambda a: {"message": {"content": json.dumps(a)}}
    assert parse_answer(mk({"leistung": "unbekannt", "kategorie": "Strom"}), ["Strom"]) is None
    assert parse_answer({"message": {"content": "kein json"}}, ["Strom"]) is None
    g = parse_answer(mk({"leistung": "Reifenwechsel", "kategorie": "Erfunden", "sicherheit": "x"}), ["Strom"])
    assert g.name == "Reifenwechsel" and g.category is None


def test_ki_unreachable_is_switched_off(tmp_path, capsys):
    import socket
    from app.cli import main
    s = socket.socket(); s.bind(("127.0.0.1", 0)); port = s.getsockname()[1]; s.close()   # freier Port
    st = Settings.load(); st.ollama_url = f"http://127.0.0.1:{port}"; st.save()
    try:
        src = tmp_path / "e"; src.mkdir()
        make_pdf(src / "a.pdf", ["Firma A AG\nHallo\nRechnungsdatum 01.12.2026\n" + "x " * 20])
        make_pdf(src / "b.pdf", ["Firma B AG\nHallo\nRechnungsdatum 02.12.2026\n" + "x " * 20])
        main([str(src), "--no-ocr", "--kurz", "--ki"])
        out = capsys.readouterr().out
        assert out.count("nicht erreichbar") == 1 and "1 KI-Anfrage(n)" in out
    finally:
        Settings().save()


def test_cli_ki_fills_unknown_service(tmp_path, capsys):
    from app.cli import main
    srv, seen = _fake_ollama({"leistung": "Gartenpflege", "kategorie": "Handwerker & Haushalt", "sicherheit": 1})
    st = Settings.load(); st.ollama_url = f"http://127.0.0.1:{srv.server_port}"; st.save()
    try:
        pdf = tmp_path / "g.pdf"
        make_pdf(pdf, ["Gruen GmbH\nRechnungsdatum 01.12.2026\nArbeiten im Juni\n" + "x " * 20,])
        out_csv = tmp_path / "u.csv"
        main([str(pdf), "--no-ocr", "--kurz", "--ki", "--csv", str(out_csv)])
        import csv as _csv
        row = next(_csv.DictReader(open(out_csv, encoding="utf-8-sig"), delimiter=";"))
        assert row["Leistung"] == "Gartenpflege" and row["Leistung Quelle"] == "KI (Ollama)"
        assert row["Leistungsart"] == "Handwerker & Haushalt"
        # ohne --ki keine Anfrage
        n = len(seen)
        main([str(pdf), "--no-ocr", "--kurz"])
        assert len(seen) == n
    finally:
        srv.shutdown()
        Settings().save()


# ---------- Rueckmeldungen Testlauf 3 ----------
def test_csv_has_path_and_link(tmp_path):
    import csv as _csv
    from app.cli import main
    make_pdf(tmp_path / "a b.pdf", [inv("Strom AG", "S-1", 1, 1)])
    out = tmp_path / "u.csv"
    main([str(tmp_path / "a b.pdf"), "--no-ocr", "--kurz", "--csv", str(out)])
    row = next(_csv.DictReader(open(out, encoding="utf-8-sig"), delimiter=";"))
    assert row["Pfad"] == str((tmp_path / "a b.pdf").resolve())
    assert row["Link"] == f'=HYPERLINK("{row["Pfad"]}")'


def test_followup_page_without_own_markers_stays(tmp_path):
    """Nachbau Migrol: Rechnung 'Seite 1 von 1', danach Seite ohne Rechnungsnr./Datum (AGB/Details)."""
    p1 = ("Migrol AG\nBadenerstrasse 23\nRechnung Nr. 4711-22\nRechnungsdatum: 01.02.2018\n"
          "Heizöl 2000 l  1'840.00\nTotal CHF 1'840.00\nSeite 1 von 1\n")
    p2 = ("Allgemeine Geschäftsbedingungen\n1. Geltungsbereich\nDie Lieferung erfolgt ...\n"
          "2. Zahlung\nInnert 30 Tagen netto.\n")
    pdf = tmp_path / "migrol.pdf"
    make_pdf(pdf, [p1, p2])
    segs = propose_segments(read_pdf(pdf, Settings.load(), use_ocr=False))
    assert len(segs) == 1
    # Folgeseite mit gleichem Absender (Domain), aber anderem Kopf und eigener Nummer: zusammen
    p2b = "Lieferschein\nwww.migrol.ch\nLieferschein-Nr. 998877\n" + "x " * 20
    make_pdf(pdf, [p1 + "www.migrol.ch\n", p2b])
    assert len(propose_segments(read_pdf(pdf, Settings.load(), use_ocr=False))) == 1


def test_boundary_scores_explain_decision(tmp_path):
    from app.pdf.splitter import boundary_scores
    pdf = tmp_path / "x.pdf"
    make_pdf(pdf, [inv("Strom AG", "S-1", 1, 1), inv("Handy GmbH", "H-9", 1, 1)])
    sc = boundary_scores(read_pdf(pdf, Settings.load(), use_ocr=False))
    assert sc[0][0] == 2 and sc[0][1] >= 0.5 and any("Rechnungsnr." in r for r in sc[0][2])


def test_service_period_in_positions():
    from app.recognition.fields import find_service_date
    t = ("Rechnung 1664630880\nUp Connect L\n"
         "Up Internet L  01.12.26 - 31.12.26  49.00\nBasic TV  01.12.26 - 31.12.26  0.00\n"
         "Up Phone  01.12.26 - 31.12.26  5.00\nTotal CHF 54.00\n")
    f = find_service_date(t)
    assert f.value == "2026-12-01/2026-12-31" and f.display == "2026.12.01-2026.12.31"
    assert f.hint == "Positionen"


def test_service_year_placeholder():
    from app.recognition.category import DEFAULT_CATEGORIES as C, CategoryGuess
    from app.recognition.service import find_service
    st = CategoryGuess("Steuern", 0.8, [])
    assert find_service("PROVISORISCHE STEUERRECHNUNG 2026\nStaatssteuer", st, C).name.startswith(
        "Provisorische Steuerrechnung 2026")
    # Jahr aus 'Steuerperiode', nicht aus einem Datum
    t = "Provisorische Rechnung vom 15.03.2026\nSteuerperiode 2025\n"
    assert find_service(t, st, C).name == "Provisorische Steuerrechnung 2025"
    # sonst Belegdatum, sonst ohne Jahr
    assert find_service("Provisorische Rechnung", st, C, "2027").name == "Provisorische Steuerrechnung 2027"
    assert find_service("Provisorische Rechnung", st, C).name == "Provisorische Steuerrechnung"


def test_categories_upgrade_adds_year_placeholder(tmp_path):
    import json
    from app.recognition.category import load_categories
    p = tmp_path / "kategorien.json"
    v2 = {"_version": 2, "Steuern": {"stark": ["steuerrechnung"], "leistungen": {
        "Provisorische Steuerrechnung": ["provisorische"], "Meine Leistung": ["xyz"],
        "Schlussrechnung Steuern": ["schlussrechnung", "eigenes wort"]}}}
    p.write_text(json.dumps(v2, ensure_ascii=False), encoding="utf-8")
    l = load_categories(p)["Steuern"]["leistungen"]
    assert list(l) == ["Provisorische Steuerrechnung {Jahr}", "Meine Leistung", "Schlussrechnung Steuern"]


# ---------- Dokumenttyp ----------
def test_doctype_examples():
    from app.recognition.doctype import DEFAULT_DOCTYPES as D, find_doctype
    cases = {
        "Swisscom\nRechnung\nRechnungsnummer 1664630880\nTotal CHF 54.00\nZahlbar bis 31.12.2026": "Rechnung",
        "Swisscom\nZahlungserinnerung\nUnsere Rechnung vom 01.11.2026 ist noch offen\nRechnungsnummer 123\n"
        "Offener Betrag CHF 54": "Mahnung",
        "Helsana\nVersicherungspolice 2027\nVersicherte Person: Max\nDeckung": "Police",
        "Bedienungsanleitung\nSicherheitshinweise\nInbetriebnahme\nSchritt 1": "Anleitung",
        "Swisscom\nWichtige Informationen zu Ihrem Abonnement\nSehr geehrte Damen und Herren\n"
        "Freundliche Grüsse": "Infoschreiben",
        "Kantonales Steueramt\nPROVISORISCHE STEUERRECHNUNG 2026\nTotal CHF 9 163.00\nZahlbar bis 30.09.2026": "Rechnung",
        "Sunrise\nKündigungsbestätigung\nWir bestätigen die Kündigung per Ende Dezember": "Kündigung",
        "Garage Muster\nOfferte Nr. 55\nKostenvoranschlag\ngültig bis 31.01.2027": "Offerte",
    }
    for text, expected in cases.items():
        assert find_doctype(text, D).name == expected, text
    # Rechnung, deren AGB 'Mahnung' erwaehnt, bleibt Rechnung
    t = ("Swisscom\nRechnung\nRechnungsnummer 1\nTotal CHF 54.00\nZahlbar bis 31.12.2026\n" + "x\n" * 20
         + "Bei Zahlungsverzug erfolgt eine Mahnung, Mahngebühr CHF 20")
    assert find_doctype(t, D).name == "Rechnung"
    g = find_doctype("Hallo Welt", D)
    assert g.name == "Sonstiges" and g.confidence < 0.3


def test_doctypes_file_created_and_custom_folder(tmp_path):
    import json
    from app.recognition.doctype import find_doctype, load_doctypes
    p = tmp_path / "dokumenttypen.json"
    types = load_doctypes(p)
    assert p.exists() and "Anleitung" in types
    data = json.loads(p.read_text(encoding="utf-8"))
    data["Rechnung"]["ordner"] = "Rechnungen"
    data["Rezept"] = {"stark": ["rezept"], "name_kurz": "{Datum}_Rezept"}
    p.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
    types = load_doctypes(p)
    assert find_doctype("Rechnung Nr. 1\nTotal CHF 5.00", types).folder == "Rechnungen"
    assert find_doctype("Rezept für Max", types).spec["name_kurz"] == "{Datum}_Rezept"


def test_document_number_fallbacks():
    from app.recognition.fields import find_document_number
    assert find_document_number("Rechnung Nr. 4711\nKundennummer 889912").value == "4711"
    assert find_document_number("Policen-Nr. 12.345.678").value == "12.345.678"
    assert find_document_number("Vertragsnummer: V-2026-17").value == "V-2026-17"
    f = find_document_number("Ihre Kundennummer: 889912")
    assert f.value == "889912" and f.confidence < 0.5
    assert find_document_number("Hallo") is None


# ---------- Dateinamen / Zielordner ----------
def test_naming_templates():
    from app.storage.naming import build_values, make_target, render, supplier_folder_name
    st = Settings()
    v = build_values(supplier="Swisscom", doctype="Rechnung", number="1664630880", date_iso="2026-12-01",
                     date_display="2026.12.01", service="Internet + TV", category="Internet & TV",
                     service_date="2026.12.01-2026.12.31")
    t = make_target(v, st)
    assert t.folder == ["Swisscom", "Rechnung"]
    assert t.name_lang == "Swisscom_Rechnung_1664630880_2026.12.01_Internet + TV_2026.12.01-2026.12.31"
    assert t.name_kurz == "1664630880_2026.12.01_Internet + TV_2026.12.01-2026.12.31"
    assert t.relative() == "Swisscom\\Rechnung\\1664630880_2026.12.01_Internet + TV_2026.12.01-2026.12.31.pdf"
    # Name nutzt die Leistung, nie die Leistungsart; fehlt die Leistung, faellt sie samt Trennzeichen weg
    v = build_values(supplier="Swisscom", doctype="Infoschreiben", date_iso="2026-12-01",
                     date_display="2026.12.01", category="Internet & TV")
    assert make_target(v, st).name_kurz == "2026.12.01"
    assert make_target(v, st).name_lang == "Swisscom_Infoschreiben_2026.12.01"
    # {Inhalt} bleibt als Platzhalter mit Rueckfall verfuegbar
    assert render("{Datum}_{Inhalt}", v) == "2026.12.01_Internet & TV"
    # ungueltige Zeichen, reservierte Namen, Rechtsform
    assert render("{Nummer}_{Datum}", {"Nummer": "B/2026/17", "Datum": "2026.01.02"}) == "B-2026-17_2026.01.02"
    assert render("{Nummer}", {"Nummer": "CON"}) == "CON_"
    assert supplier_folder_name("Zahnärzte am Stadtturm GmbH") == "Zahnärzte am Stadtturm"
    assert supplier_folder_name("SBB AG") == "SBB" and supplier_folder_name("AG", True) == "AG"
    assert supplier_folder_name("Muster AG", remove_legal_form=False) == "Muster AG"
    # langer Name wird gekuerzt; nichts vorhanden -> Datum oder 'Dokument'
    st.max_dateiname = 20
    assert len(make_target(build_values(number="1" * 50), st).name_kurz) == 20
    assert make_target(build_values(), Settings()).name_kurz == "Dokument"
    # Vorlage je Dokumenttyp
    t = make_target(build_values(supplier="X", doctype="Rezept", date_display="2026.01.01"), Settings(),
                    {"name_kurz": "{Datum}_Rezept", "ablage_vorlage": "Gesundheit\\{Lieferant}"})
    assert t.name_kurz == "2026.01.01_Rezept" and t.folder == ["Gesundheit", "X"]


def test_name_conflicts(tmp_path):
    from app.storage.naming import NamePlanner, build_values, make_target
    (tmp_path / "Swisscom" / "Rechnung").mkdir(parents=True)
    (tmp_path / "Swisscom" / "Rechnung" / "1_2026.12.01.pdf").write_bytes(b"x")
    pl = NamePlanner(tmp_path, type_folders=["Rechnung"])
    v = build_values(supplier="Swisscom", doctype="Rechnung", number="1", date_display="2026.12.01")
    a = pl.reserve(make_target(v, Settings()))
    b = pl.reserve(make_target(v, Settings()))
    assert a.name_kurz == "1_2026.12.01_2" and b.name_kurz == "1_2026.12.01_3"   # Datei existiert bereits


def test_cli_dry_run_columns(tmp_path):
    import csv as _csv
    from app.cli import main
    pdf = tmp_path / "x.pdf"
    make_pdf(pdf, ["SBB AG\nRechnung\nRechnungsnummer: 2026-555\nRechnungsdatum: 01.12.2026\n"
                   "1  Halbtax 1 Jahr  190.00\nTotal CHF 190.00\n"])
    out = tmp_path / "u.csv"
    main([str(pdf), "--no-ocr", "--kurz", "--csv", str(out), "--ablage", str(tmp_path / "ablage")])
    row = next(_csv.DictReader(open(out, encoding="utf-8-sig"), delimiter=";"))
    assert row["Dokumenttyp"] == "Rechnung"
    assert row["Zielordner"] == "SBB"                          # neuer Lieferant: kein Typ-Unterordner
    assert row["Dateiname kurz"] == "2026-555_2026.12.01_Halbtax-Abo.pdf"
    assert row["Dateiname lang"] == "SBB_Rechnung_2026-555_2026.12.01_Halbtax-Abo.pdf"
    assert row["Zielpfad"] == "SBB\\2026-555_2026.12.01_Halbtax-Abo.pdf"
    assert not (tmp_path / "ablage").exists()                  # Trockenlauf: nichts angelegt


def test_old_name_templates_are_migrated():
    import json
    p = Settings.path()
    try:
        p.write_text(json.dumps({"name_kurz": "{Nummer}_{Datum}_{Inhalt}_{Leistungsdatum}",
                                 "name_lang": "{Typ}_{Inhalt}"}), encoding="utf-8")
        st = Settings.load()
        assert st.name_kurz == "{Nummer}_{Datum}_{Zusatz|Leistung}_{Leistungsdatum}"   # alter Standard -> neu
        assert st.name_lang == "{Typ}_{Inhalt}"                                 # eigene Vorlage bleibt
    finally:
        Settings().save()


# ---------- Rueckmeldungen Testlauf 4 ----------
def test_supplier_name_cleanup_and_roles():
    from app.recognition.supplier import find_supplier, header_org
    assert header_org("Felix Emmenegger AG *. Grubenstrasse 1 · 6000 Luzern\nRechnung") == "Felix Emmenegger AG"
    g = find_supplier(["Felix Emmenegger AG *. Grubenstrasse 1\nwww.emmeneggerag.ch\nRechnung Nr. 3459416"])
    assert g.name == "Felix Emmenegger AG" and g.confidence >= 0.85          # passt zur Webadresse
    # Leistungsabrechnung der Krankenkasse: Leistungserbringer/Tabellenzeile ist nicht der Ersteller
    t = ("Leistungsabrechnung\nwww.css.ch\nHerr Max Muster\nMusterweg 1\nLeistungserbringer\n"
         "1 Apotheke am Wasserschloss AG  32.85\nCSS Kranken-Versicherung AG\nTotal 32.85")
    assert find_supplier([t]).name == "CSS Kranken-Versicherung AG"
    t = "Leistungsabrechnung\nwww.css.ch\n1 Apotheke am Wasserschloss AG\nCSS Kranken-Versicherung AG, Luzern"
    g = find_supplier([t])
    assert g.name == "CSS Kranken-Versicherung AG" and g.source == "Briefkopf + Webadresse"
    g = find_supplier([t], ["CSS", "Swisscom"])
    assert g.folder == "CSS"


def test_doctype_invoice_not_info_letter_and_cv():
    from app.recognition.doctype import DEFAULT_DOCTYPES as D, find_doctype
    t = ("Sunrise GmbH\nWichtige Informationen zu Ihrer Rechnung\nRechnungsnummer 1638759545\n"
         "Rechnungsdatum 06.08.2026\nInternet  59.00\nTotal CHF 71.45\nZahlbar bis 05.09.2026\n"
         "Weitere Information unter sunrise.ch")
    assert find_doctype(t, D).name == "Rechnung"
    cv = ("Markus Muster\nLebenslauf\nPersonalien\nGeburtsdatum 11.10.1972\nBeruflicher Werdegang\n"
          "2015-2020 Kraftwerk Group AG, Vertrag\nAusbildung\nSprachkenntnisse")
    g = find_doctype(cv, D)
    assert g.name == "Lebenslauf" and not g.wants_service
    # echte Infoschreiben bleiben Infoschreiben
    assert find_doctype("Swisscom\nWichtige Informationen zu Ihrem Abonnement\nSehr geehrte Damen und Herren\n"
                        "Freundliche Grüsse", D).name == "Infoschreiben"


def test_cli_cv_has_no_service(tmp_path):
    import csv as _csv
    from app.cli import main
    make_pdf(tmp_path / "cv.pdf", ["Markus Muster\nLebenslauf\nPersonalien\nBeruflicher Werdegang\n"
                                   "Kraftwerk Group AG: Internet und Festnetz Projekte\nAusbildung"])
    out = tmp_path / "u.csv"
    main([str(tmp_path / "cv.pdf"), "--no-ocr", "--kurz", "--csv", str(out)])
    row = next(_csv.DictReader(open(out, encoding="utf-8-sig"), delimiter=";"))
    assert row["Dokumenttyp"] == "Lebenslauf" and row["Leistung"] == "" and row["Leistungsart"] == ""


def test_negative_keywords_tax_and_credit_card():
    from app.recognition.category import DEFAULT_CATEGORIES as C, CategoryGuess, find_category
    from app.recognition.service import find_service
    t = ("Steueramt des Kantons Aargau\nDefinitive Steuerrechnung 2025\nDirekte Bundessteuer\nSchlussrechnung\n"
         "abzüglich provisorische Rechnung 2025  1000.00\nTotal CHF 200.00")
    s = find_service(t, CategoryGuess("Steuern", 0.8, []), C)
    assert s.name == "Definitive Steuerrechnung 2025 + Direkte Bundessteuer"
    t = "Provisorische Steuerrechnung 2026\nStaatssteuer"
    assert find_service(t, CategoryGuess("Steuern", 0.8, []), C).name.startswith("Provisorische Steuerrechnung 2026")
    cc = ("TopCard Service AG\nKreditkartenabrechnung in CHF\nKartennummer 5555 xxxx\nHotel Adler  320.00\n"
          "Swisscom Mobile  45.00\nSBB Billett  20.00\nTotal 2926.60")
    c = find_category(cc, "TopCard Service AG", C)
    assert c.name == "Bank & Karten" and find_service(cc, c, C).name == "Kreditkartenabrechnung"
    # 'gegen' wirkt bei Kategorien
    cats = {"A": {"stark": ["wort"], "gegen": ["nein"]}, "B": {"stark": ["wort"]}}
    assert find_category("wort nein", categories=cats).name == "B"


def test_categories_v3_upgrade_replaces_untouched_keeps_custom(tmp_path):
    import json
    from app.recognition.category import _HISTORY_DIR, load_categories
    v3 = json.loads((_HISTORY_DIR / "kategorien_v3.json").read_text(encoding="utf-8"))
    v3["_version"] = 3
    v3["Strom"]["stark"].append("mein-eigenes-wort")          # selbst geaendert
    p = tmp_path / "kategorien.json"
    p.write_text(json.dumps(v3, ensure_ascii=False), encoding="utf-8")
    cats = load_categories(p)
    assert "Definitive Steuerrechnung {Jahr}" in cats["Steuern"]["leistungen"]   # unveraendert -> neu
    assert "Bank & Karten" in cats and "Kreditkarte" not in cats and "Bank & Gebühren" not in cats  # v8
    assert "mein-eigenes-wort" in cats["Strom"]["stark"]                          # eigenes bleibt


# ---------- bestehende Ordner, Ablegen, Rueckgaengig ----------
def test_match_existing_folders(tmp_path):
    from app.storage.naming import NamePlanner, build_values, make_target, match_folder
    assert match_folder("Rechnung", ["Rechnungen", "Verträge"]) == "Rechnungen"
    assert match_folder("Vertrag", ["Rechnungen", "Verträge"]) == "Verträge"
    assert match_folder("Police", ["Policen"]) == "Policen"
    assert match_folder("Mahnung", ["Rechnungen"]) is None
    (tmp_path / "Swisscom" / "Rechnungen").mkdir(parents=True)
    (tmp_path / "Sunrise" / "2025").mkdir(parents=True)
    types = ["Rechnung", "Mahnung", "Vertrag"]
    pl = NamePlanner(tmp_path, type_folders=types)
    mk = lambda sup, typ: pl.reserve(make_target(build_values(supplier=sup, doctype=typ, number="1"), Settings()))
    t = mk("swisscom", "Rechnung")
    assert t.folder == ["Swisscom", "Rechnungen"] and t.new_folders == []
    t = mk("Swisscom", "Mahnung")                # Swisscom nutzt Typ-Ordner -> neuer Typ-Ordner
    assert t.folder == ["Swisscom", "Mahnung"] and t.new_folders == ["Mahnung"]
    t = mk("Sunrise", "Rechnung")                # Sunrise hat keine Typ-Ordner -> direkt hinein
    assert t.folder == ["Sunrise"] and t.new_folders == []
    t = mk("Neu", "Rechnung")                    # neuer Lieferant -> nur Lieferanten-Ordner
    assert t.folder == ["Neu"] and t.new_folders == ["Neu"]
    # lieferanten.json und Modi
    pl = NamePlanner(tmp_path, type_folders=types, suppliers={"Sunrise": {"typ_unterordner": True},
                                                              "Swisscom": {"typ_unterordner": False}})
    assert pl.reserve(make_target(build_values(supplier="Sunrise", doctype="Rechnung"), Settings())).folder \
        == ["Sunrise", "Rechnung"]
    assert pl.reserve(make_target(build_values(supplier="Swisscom", doctype="Rechnung"), Settings())).folder \
        == ["Swisscom"]
    pl = NamePlanner(tmp_path, type_mode="immer", type_folders=types)
    assert pl.reserve(make_target(build_values(supplier="Neu", doctype="Vertrag"), Settings())).folder \
        == ["Neu", "Vertrag"]
    pl = NamePlanner(tmp_path, type_mode="nie", type_folders=types)
    assert pl.reserve(make_target(build_values(supplier="Swisscom", doctype="Rechnung"), Settings())).folder \
        == ["Swisscom"]


def test_writer_files_skips_duplicates_and_undo(tmp_path):
    from app.storage.writer import Writer, undo
    src = tmp_path / "quelle.pdf"
    make_pdf(src, ["Seite A", "Seite B", "Seite C"])
    root = tmp_path / "ablage"
    root.mkdir()
    w = Writer(root)
    r1 = w.file(src, 2, 3, ["Firma", "Rechnungen"], "x.pdf")
    assert r1.status == "abgelegt" and r1.path == root / "Firma" / "Rechnungen" / "x.pdf"
    import pymupdf
    d = pymupdf.open(str(r1.path)); assert d.page_count == 2 and "Seite B" in d[0].get_text(); d.close()
    assert src.exists()                                            # Original unveraendert
    r2 = w.file(src, 1, 1, ["Firma", "Rechnungen"], "x.pdf")
    assert r2.path.name == "x_2.pdf"                               # nie ueberschreiben
    # zweiter Lauf: gleiche Seiten werden uebersprungen
    w2 = Writer(root)
    assert w2.file(src, 2, 3, ["Firma", "Rechnungen"], "x.pdf").status == "bereits abgelegt"
    # rueckgaengig: veraenderte Datei bleibt, Rest wird entfernt
    r2.path.write_bytes(b"veraendert")
    msgs = undo(w.protocol)
    assert not r1.path.exists() and r2.path.exists()
    assert any("NICHT geloescht" in m for m in msgs)
    # nach Rueckgaengig darf neu abgelegt werden
    assert Writer(root).file(src, 2, 3, ["Firma", "Rechnungen"], "x.pdf").status == "abgelegt"


def test_cli_ablegen_end_to_end(tmp_path, capsys, monkeypatch):
    import csv as _csv
    import shutil
    from app.cli import main
    monkeypatch.setenv("RS_DATA_DIR", str(tmp_path / "data"))    # eigene Protokolle (nicht die anderer Tests)
    root = tmp_path / "ablage"
    (root / "SBB" / "Rechnungen").mkdir(parents=True)
    src = tmp_path / "eingang"
    src.mkdir()
    make_pdf(src / "sbb.pdf", ["SBB AG\nRechnung\nRechnungsnummer: 2026-555\nRechnungsdatum: 01.12.2026\n"
                               "1  Halbtax 1 Jahr  190.00\nTotal CHF 190.00\n"])
    keep = tmp_path / "kopie.pdf"
    shutil.copy(src / "sbb.pdf", keep)
    out = tmp_path / "u.csv"
    assert main([str(src), "--no-ocr", "--kurz", "--ablage", str(root), "--ablegen", "--csv", str(out)]) == 0
    target = root / "SBB" / "Rechnungen" / "2026-555_2026.12.01_Halbtax-Abo.pdf"
    assert target.exists()
    # Original ist im Archiv (Standard: _Archiv im Eingangsordner), nicht mehr im Eingang
    assert not (src / "sbb.pdf").exists()
    archived = list((src / "_Archiv").rglob("sbb.pdf"))
    assert len(archived) == 1
    row = next(_csv.DictReader(open(out, encoding="utf-8-sig"), delimiter=";"))
    assert row["Ablage-Status"] == "abgelegt" and row["Ordner vorhanden"] == "ja"
    assert row["Original archiviert"] == str(archived[0])
    # _Archiv wird beim naechsten Lauf nicht verarbeitet
    assert main([str(src), "--no-ocr", "--kurz", "--ablage", str(root), "--ablegen"]) == 2
    # dieselbe Datei nochmals im Eingang: bereits abgelegt, kein _2, wird trotzdem archiviert
    shutil.copy(keep, src / "sbb.pdf")
    main([str(src), "--no-ocr", "--kurz", "--ablage", str(root), "--ablegen"])
    assert "BEREITS ABGELEGT" in capsys.readouterr().out
    assert not (root / "SBB" / "Rechnungen" / "2026-555_2026.12.01_Halbtax-Abo_2.pdf").exists()
    assert len(list((src / "_Archiv").rglob("sbb*.pdf"))) == 2
    # rueckgaengig (erster Lauf): abgelegte Datei weg, Original zurueck im Eingang
    from app.storage.writer import protocols_dir
    first = sorted(protocols_dir().glob("ablage_*.csv"))
    main(["--rueckgaengig", str(first[0])])
    assert not target.exists() and (root / "SBB" / "Rechnungen").exists()   # bestehender Ordner bleibt
    assert (src / "sbb.pdf").exists()
    # --kein-archiv laesst das Original liegen
    (src / "sbb.pdf").unlink()
    shutil.copy(keep, src / "neu.pdf")
    main([str(src), "--no-ocr", "--kurz", "--ablage", str(root), "--ablegen", "--kein-archiv"])
    assert (src / "neu.pdf").exists()
    # ohne Ablage: Fehler; Archiv in der Ablage: Fehler
    assert main([str(src), "--no-ocr", "--ablegen", "--ablage", str(tmp_path / "gibtsnicht")]) == 2
    assert main([str(src), "--no-ocr", "--ablegen", "--ablage", str(root), "--archiv", str(root / "_A")]) == 2


def test_settings_command(capsys):
    from app.cli import main
    try:
        assert main(["--einstellen", "ablage=C:\\Temp\\Test KI", "archiv=C:\\Temp\\Archiv",
                     "name=Markus Zürcher; Markus Daniel Zürcher"]) == 0
        st = Settings.load()
        assert st.target_dir == "C:\\Temp\\Test KI" and st.archive_dir == "C:\\Temp\\Archiv"
        assert st.eigene_namen == ["Markus Zürcher", "Markus Daniel Zürcher"]
        assert main(["--einstellen", "falsch=1"]) == 2
    finally:
        Settings().save()


def test_ki_doctype_and_supplier_via_fake_ollama(tmp_path):
    import csv as _csv
    from app.cli import main
    srv, seen = _fake_ollama({"dokumenttyp": "Lebenslauf", "ersteller": "Markus Muster", "leistung": "",
                              "kategorie": "Sonstiges", "sicherheit": 0.9})
    st = Settings.load(); st.ollama_url = f"http://127.0.0.1:{srv.server_port}"; st.save()
    try:
        make_pdf(tmp_path / "x.pdf", ["Markus Muster\nMusterweg 1\n2010-2020 Projektleiter\n" + "x " * 20])
        out = tmp_path / "u.csv"
        main([str(tmp_path / "x.pdf"), "--no-ocr", "--kurz", "--ki", "--csv", str(out)])
        row = next(_csv.DictReader(open(out, encoding="utf-8-sig"), delimiter=";"))
        assert row["Dokumenttyp"] == "Lebenslauf" and row["Lieferant"] == "Markus Muster"
        assert row["Leistung"] == ""
        assert "Lebenslauf" in seen[0]["format"]["properties"]["dokumenttyp"]["enum"]
    finally:
        srv.shutdown()
        Settings().save()


def test_service_period_von_bis_columns():
    from app.recognition.fields import find_service_date
    t = ("Sunrise GmbH\nRechnungsdatum 07.01.2025\nBeschreibung  Von  Bis  Betrag\n"
         "Internet  01.01.25  31.12.25  600.00\nTV  01.01.25  31.12.25  300.00\n"
         "Festnetz  15.01.25  31.12.25  41.85\nTotal CHF 1441.85\nZahlbar bis 06.02.2025")
    f = find_service_date(t)
    assert f.value == "2025-01-01/2025-12-31" and f.hint == "Spalten Von/Bis"
    assert find_service_date("Rechnungsdatum 07.01.2025  Fällig 06.02.2025  0.00") is None


def test_supplier_settings_file(tmp_path):
    import json
    from app.storage.folders import load_supplier_settings
    p = tmp_path / "lieferanten.json"
    assert load_supplier_settings(p) == {} and p.exists()
    data = json.loads(p.read_text(encoding="utf-8"))
    data["Swisscom"] = {"typ_unterordner": True}
    p.write_text(json.dumps(data), encoding="utf-8")
    assert load_supplier_settings(p) == {"Swisscom": {"typ_unterordner": True}}


# ---------- Pruefskript ----------
def test_pruefen_end_to_end(tmp_path, capsys):
    import csv as _csv
    from app.cli import main as cli
    from app.pruefen import main as pruefen, read_csv, same
    src = tmp_path / "pdfs"
    src.mkdir()
    make_pdf(src / "sbb.pdf", ["SBB AG\nRechnung\nRechnungsnummer: 2026-555\nRechnungsdatum: 01.12.2026\n"
                               "1  Halbtax 1 Jahr  190.00\nTotal CHF 190.00\n"])
    make_pdf(src / "zwei.pdf", [inv("Strom AG", "S-1", 1, 1), inv("Handy GmbH", "H-9", 1, 1)])
    out = tmp_path / "soll.csv"
    cli([str(src), "--no-ocr", "--kurz", "--csv", str(out)])
    capsys.readouterr()

    # unveraendert -> alles richtig
    assert pruefen([str(out), "--no-ocr"]) == 0
    assert "Keine Abweichungen" in capsys.readouterr().out

    # wie Excel: ANSI, ohne ="...", Betrag mit Komma, Datum anders geschrieben; zwei Werte korrigiert
    rows = read_csv(out)
    rows[0]["Betrag"] = "190,00"
    rows[0]["Datum"] = "01.12.2026"
    rows[0]["Leistung"] = "Halbtax Abo 2. Klasse"          # Korrektur -> Abweichung
    rows[1]["Lieferant"] = "*"                              # egal
    rows[2]["Seiten"] = "1-2"                               # Aufteilung falsch: eigentlich ein Dokument
    del rows[1]
    soll = tmp_path / "korrigiert.csv"
    with open(soll, "w", newline="", encoding="cp1252") as fh:
        w = _csv.DictWriter(fh, fieldnames=list(rows[0]), delimiter=";")
        w.writeheader()
        w.writerows(rows)
    bericht = tmp_path / "fehler.csv"
    assert pruefen([str(soll), "--no-ocr", "--pdf-ordner", str(src), "--bericht", str(bericht)]) == 1
    text = capsys.readouterr().out
    assert "Halbtax Abo 2. Klasse" in text and "Seiten (Aufteilung)" in text
    fehler = list(_csv.DictReader(open(bericht, encoding="utf-8-sig"), delimiter=";"))
    assert {f["Feld"] for f in fehler} == {"Leistung", "Seiten (Aufteilung)"}
    # zweiter Lauf zeigt Vergleich mit vorher
    pruefen([str(soll), "--no-ocr", "--pdf-ordner", str(src)])
    assert "vorher" in capsys.readouterr().out

    # Vergleichsregeln
    assert same("Betrag", "1'441.85", "1441.85") and same("Datum", "01.12.2026", "2026.12.01")
    assert same("Leistungsdatum", "01.12.26 - 31.12.26", "2026.12.01-2026.12.31")
    assert same("Lieferant", "Sunrise GmbH", "Sunrise") and not same("Lieferant", "CSS", "Apotheke")
    assert not same("Leistung", "", "Internet")


# ---------- Paket 1 (echte Dokumente, hier als Nachbau) ----------
FOLDERS = ["ASGA Pensionskasse", "CSS Versicherung", "Fidelity Investments Luxembourg S.A", "Joy Baden",
           "Turgi", "Wissen", "Martin Zürcher", "TCS", "Touring club schweiz", "tecTake", "Enter Air",
           "Felix Emmenegger AG", "Garage Felix Emmenegger AG", "Gross AG", "Migros", "Stadt Aarau",
           "Bänziger + Zollinger GMBH"]


def test_letter_lines_skip_recipient_and_franking():
    from app.recognition.supplier import letter_lines
    t = "asga Rosenbergstrasse 16\nCH-9001  Post CH AG\nP.P. St. Gallen  B -ECONOMY\nHerr\nMarkus Muster\nWeg 1\n5300 Turgi\nText"
    assert letter_lines(t) == ["asga Rosenbergstrasse 16", "Text"]


def test_supplier_from_existing_folders():
    from app.recognition.supplier import find_supplier
    own = ["Markus Zürcher"]
    # Logo-Wort in den ersten Zeilen -> bestehender Ordner, auch gegen Arbeitgeber mit Rechtsform in der Tabelle
    t = ("asga\nd pensionskasse\nVorsorgeausweis\nHerr\nMarkus Zürcher\nBaumgartenweg 1\n5300 Turgi\n"
         "Gross Generalunternehmung AG  Mitglied-Nummer  AA 55732")
    assert find_supplier([t], FOLDERS, own_names=own).folder == "ASGA Pensionskasse"
    t = "Fidelity Funds\nSociete d'Investissement\n2a rue Albert\nHerrn Markus Zürcher\nBaumgartenweg 1\nCH-5300 Turgi"
    assert find_supplier([t], FOLDERS, own_names=own).folder == "Fidelity Investments Luxembourg S.A"
    # Webadresse -> Ordner
    t = "CSS  Ihr direkter Kontakt\nwww.css.ch\nHerr\nMarkus Zürcher\n1  Markus Zürcher\nApotheke am Wasserschloss AG, Gebenstorf"
    assert find_supplier([t], FOLDERS, own_names=own).folder == "CSS Versicherung"
    # Ortsname nach PLZ und kurzes erstes Ordnerwort zaehlen nicht ('Joy Baden', 'Stadt Aarau', 'Turgi')
    t = "CSS\nAgentur Baden\nMellingerstrasse 18\n5400 Baden\nwww.css.ch"
    assert find_supplier([t], FOLDERS).folder == "CSS Versicherung"
    t = ("STEUERAMT DES KANTONS AARGAU\nSektion Bezug 5001 Aarau\nHerr\nMarkus Zürcher\nBaumgartenweg 1\n5300 Turgi\n"
         "Wissen Sie schon, dass Sie online bezahlen können?")
    g = find_supplier([t], FOLDERS, own_names=own)
    assert g.folder not in ("Stadt Aarau", "Turgi", "Wissen")
    # 'enter' darf nicht in '...center.ch' gefunden werden
    t = "Geplante Stromabschaltung\nText\nzollinger@elektroberatungscenter.ch"
    g = find_supplier([t], FOLDERS)
    assert g is None or g.folder != "Enter Air"
    # Alias aus lieferanten.json
    g = find_supplier([t], FOLDERS, aliases={"Elektroberatungscenter": "Bänziger + Zollinger GMBH"})
    assert g.folder == "Bänziger + Zollinger GMBH"
    # nur Rechtsform ist kein Name
    from app.recognition.supplier import header_org
    assert header_org("AG/AG2\n012520799") is None


def test_person_as_creator():
    from app.recognition.supplier import find_person
    assert find_person("MARKUS ZÜRCHER\nBrühlstrasse 17\n5412 Gebenstorf") == "Markus Zürcher"
    assert find_person("Marc Jordan  38678 Clausthal-Zellerfeld  +4915256122745\nmarc@gmx.de") == "Marc Jordan"
    assert find_person("Muster AG\nRechnung") is None


def test_fields_from_package1():
    from app.recognition.fields import find_amount, find_currency, find_document_number, find_service_date
    # Label direkt vor dem Datum zaehlt, nicht die ganze Zeile
    t = "Veranlagungsperiode:  2025  Datum:  30.10.2026\nZahlungen berücksichtigt bis 12.10.2026  4 624.00-"
    assert find_date(t).value == "2026-10-30"
    assert find_service_date(t).value == "2025-01-01/2025-12-31"
    # Nummern
    assert find_document_number("Kundennummer Leistungsempfänger:  733-04-689\n"
                                "Abrechnungsnummer:  1 517 341 309").value == "1517341309"
    assert find_document_number("Rechnung:  54816180\nReferenz-Nr:  300534031").value == "54816180"
    assert find_document_number("Kontrollbericht  Nummer  47174.26.01  Seite 1 von 3").value == "47174.26.01"
    assert find_document_number("PERSONALIENBLATT\nNr. B2610101322618-01 (10.10.2026)").value == "B2610101322618-01"
    assert find_document_number("Kopf\n" * 20 + "Superpunkte für Supercard Nummer 2501 64XX") is None
    # Betrag: was Sie bezahlen; Tausender mit Komma
    assert find_amount("Total CHF  32.85  3.30\nSie bezahlen CHF  3.30").value == "3.30"
    assert find_amount("Total inkl. MwSt.  CHF  2,137.50").value == "2137.50"
    # Waehrung ausdruecklich genannt
    assert find_currency("Kreditkartenabrechnung in CHF\nHotel 120.00 EUR\nRestaurant 30.00 EUR").value == "CHF"
    # Von/Bis-Spalten, Zeile endet mit MwSt-Satz
    t = ("Position  Anzahl Einheit Von  Bis  Preis (CHF) Total MWST\n"
         "3-in-1 Kabelanschluss  3.00 monatlich 01.01.2025 31.12.2025  34.71 1'249.56  8.1 %")
    assert find_service_date(t).value == "2025-01-01/2025-12-31"


def test_doctype_package1():
    from app.recognition.doctype import DEFAULT_DOCTYPES as D, find_doctype
    p1 = "Migrol AG\nNummer 20734751\nAuftragsbestätigung\nSehr geehrter Herr\nHeizöl 1,500 L\nTotal inkl. MwSt. CHF 2,137.50"
    agb = "\nAllgemeine Geschäftsbedingungen\nGeltungsbereich\nHaftung\nGerichtsstand\nVertrag\nMahnung\n" * 3
    assert find_doctype(p1 + agb, D, first_page=p1).name == "Auftragsbestätigung"
    letter = "MIGROS\nHerr\nMarkus\nZürich, Anfang November 2026\nEine starke Migros\nSehr geehrter Herr Zürcher\nText"
    assert find_doctype(letter, D).name == "Infoschreiben"
    t = ("asga pensionskasse\nOptimierung Ihrer Altersvorsorge\nSehr geehrter Herr\nAuf Ihrem Vorsorgeausweis sehen Sie\n"
         "Das Formular finden Sie unter www.asga.ch")
    assert find_doctype(t, D).name == "Infoschreiben"
    tcs = ("Touring Club Schweiz\nIhre TCS-Mitgliedschaftsrechnung\nWir senden Ihnen Ihren neuen Mitgliederausweis\n"
           "Gültig bis 31.12.2027\nRechnungsnummer 50015276778")
    assert find_doctype(tcs, D).name == "Rechnung"
    for text, typ in {"Führerausweis-Permis de conduire\n1. Muster\n3. 11.10.1972": "Ausweis",
                      "GUTSCHEIN\nEin VR-Erlebnis": "Gutschein",
                      "netvoip\nVollmacht für Rufnummernportierung\nKündigung des Telefondienstes": "Formular",
                      "Kontrollbericht  Nummer 47174.26.01\nMängel": "Bericht",
                      "ASSEMBLY/MONTAGE/ASSEMBLAGE\nSTÜCKLISTE/PARTS LIST": "Anleitung"}.items():
        assert find_doctype(text, D).name == typ, text


def test_split_continues_mid_sentence(tmp_path):
    a = "Fidelity Funds\nwww.fidelity.lu\nSehr geehrte Anteilinhaber\n" + "Text " * 30
    b = "und ihre Stimme abzugeben. Weitere Angaben\nwww.fil.com\n" + "Text " * 30
    pdf = tmp_path / "f.pdf"
    make_pdf(pdf, [a, b])
    assert len(propose_segments(read_pdf(pdf, Settings.load(), use_ocr=False))) == 1


def test_category_and_service_package1():
    from app.recognition.category import DEFAULT_CATEGORIES as C, find_category
    from app.recognition.service import find_service
    t = ("EMMENEGGER  BMW Service\nWerkstatt Rechnung\nKontrollschild AG 325463\nKW: Tacho ers.\n"
         "6211280  Instrumentenkombination aus- und einbauen und Diagnose  282.06")
    c = find_category(t, "Felix Emmenegger AG", C)
    assert c.name == "Auto" and find_service(t, c, C).name == "Tachoersatz"
    p1 = "Migrol AG\nAuftragsbestätigung\nHeizöl Greenlife 1,500 L  2,137.50\nLieferung ab 03.12.2026"
    rest = "\nAGB: Lieferung von Pellets, Bestellung, Versand, Lieferschein, Menge\n"
    c = find_category(p1 + rest, "Migrol AG", C, first_page=p1)
    assert c.name == "Heizung & Gas" and find_service(p1 + rest, c, C, first_page=p1).name == "Heizöl"
    t = "Rechnung\nInternet, Festnetz und TV  71.45"
    assert find_service(t, find_category(t, "", C), C).name == "Internet + TV + Festnetz"
    t = "Bilder auf Internetseiten, Social Media, Broschüren"
    assert find_category(t, "", C) is None
    t = "asga pensionskasse\nVorsorgeausweis\nAltersguthaben\nGross Generalunternehmung AG  Mitglied-Nummer"
    c = find_category(t, "ASGA Pensionskasse", C)
    assert c.name == "Vorsorge" and find_service(t, c, C, "2026").name == "Vorsorgeausweis 2026"
    # Jahr aus dem Leistungszeitraum (TCS 2027), nicht aus dem Rechnungsdatum (2026)
    t = "TCS Mitgliedschaft Motorisiert  99.00\nMitgliederbeitrag"
    c = find_category(t, "TCS", C)
    assert find_service(t, c, C, "2027").name == "Mitgliederbeitrag 2027"


def test_categories_v4_upgrade_keeps_year_off_bundessteuer(tmp_path):
    import json
    from app.recognition.category import _HISTORY_DIR, load_categories
    v4 = json.loads((_HISTORY_DIR / "kategorien_v4.json").read_text(encoding="utf-8"))
    v4["_version"] = 4
    p = tmp_path / "kategorien.json"
    p.write_text(json.dumps(v4, ensure_ascii=False), encoding="utf-8")
    cats = load_categories(p)
    assert "Direkte Bundessteuer" in cats["Steuern"]["leistungen"] and "Vorsorge" in cats


def test_pruefen_alternatives_and_folder():
    from app.pruefen import same
    assert same("Lieferant", "TCS|Touring club schweiz", "Touring Club Schweiz")
    assert same("Zielordner", "TCS|Touring club schweiz", "TCS") and not same("Zielordner", "TCS", "Migros")


def test_no_ablage_means_folder_state_unknown():
    from app.storage.naming import NamePlanner, build_values, make_target
    t = NamePlanner(None).reserve(make_target(build_values(supplier="X", doctype="Rechnung"), Settings()))
    assert t.new_folders is None


# ---------- Paket 2 (Nachbau) ----------
def test_fields_package2():
    from app.recognition.fields import find_amount, find_document_number, find_invoice_number, find_service_date
    assert find_invoice_number("Rechnung RE-05194  Seite 1 von 2").value == "RE-05194"
    assert find_invoice_number("Rechnung 4051009  Seite 1 / 2").value == "4051009"
    assert find_invoice_number("Rechnung vom 12.03.2026") is None
    assert find_invoice_number("P.P. CH-7324 Vilters  Rechnungs-Nr:\n28581621 / 2025").value == "28581621"
    assert find_invoice_number("Rechnungsnr.  Debitornr.\n3457437  DEB18970").value == "3457437"
    assert find_invoice_number("Mahnung  Debitorennr.\nRMAHN010241  DEB18970").value == "RMAHN010241"
    assert find_document_number("Policennummer\n3649041").value == "3649041"
    assert find_document_number("Police 1514997  BMW 325i").value == "1514997"
    assert find_amount("Total  281.05\nZzgL MWST 8.10%  22.77\n303.80 11:40:15\nBetrag inkl. MWST").value == "303.80"
    assert find_amount("Rechnungsbetrag CHF 32.85\nBetrag  Franchise Selbstbehalt Sie bezahlen\n"
                       "Sie bezahlen CHF 3.30").value == "3.30"
    assert find_date("Rechnung 2026.1552 / 11383.00  Wettingen, 30.06.2026 / lke\nAusgeführt  25.06.2026").value \
        == "2026-06-30"
    assert find_service_date("Ausgeführt  25.06.2026").value == "2026-06-25"
    assert find_date("Interne Referenz:  Datum:\nHerr  9813298179  02.09.2025").value == "2025-09-02"
    assert find_date("Datum  Anz.  Beschreibung\n15.09.2026  1  x  Arbeit  350.00\nMellingen, 16. September 2026") \
        .value == "2026-09-16"
    assert find_service_date("IHRE RECHNUNG  vom 01.01.2026 bis 30.06.2026").value == "2026-01-01/2026-06-30"
    t = ("Pos Anzahl  Datum  Bezeichnung\n1  6  13.05.2026 Massagetechniken, pro 5 Minuten  11.68  70.08\n"
         "9  6  17.08.2026 Massagetechniken, pro 5 Minuten  11.68  70.08")
    assert find_service_date(t).value == "2026-05-13/2026-08-17"
    assert find_service_date("Details Steuerveranlagung 2025\n01.01.2025 - 31.12.2025  Markus").value \
        == "2025-01-01/2025-12-31"


def test_letter_spaced_title():
    from app.pdf.reader import _join_spaced
    assert _join_spaced("PROVISORISCHE S T E U E R R E C H N U N G 2026") == "PROVISORISCHE STEUERRECHNUNG 2026"
    assert _join_spaced("A B Muster") == "A B Muster"


def test_supplier_package2():
    from app.recognition.supplier import find_supplier
    F = FOLDERS + ["yallo", "Sunrise", "smile", "Brack.ch", "Immobilie Baumgartenweg 1 Turgi", "swiss-parfum.ch",
                   "Regionalwerke Baden", "Dr. B. Hollinger"]
    own = ["Markus Zürcher"]
    # Marke mit eigenem Ordner schlaegt die Fusszeile der Mutterfirma
    t = ("Rechnungsnummer  2009421608\nwww.yallo.ch/kontakt\nc/o Sunrise GmbH  Postfach\nHerr\nMarkus Zürcher\n"
         "Weg 1\n5300 Turgi\nRechtlicher Sitz: Sunrise GmbH, Thurgauerstrasse 101B")
    assert find_supplier([t], F, own_names=own).folder == "yallo"
    # eigene Adresse ohne 'Herr' davor ist kein Ordner; 'smile.direct' passt zu 'smile'
    t = ("Brz. 2026.09.21\nMarkus Zürcher\nBaumgartenweg 1\n5300 Turgi\nPrämienrechnung\n"
         "Empfangsschein  Zahlteil  Konto / Zahlbar an\nCH92 3000 0001 1635 9460 7\n"
         "Konto / Zahlbar an  smile.direct versicherungen\nCH92 3000 0001 1635 9460 7  Zürichstrasse 130\n")
    assert find_supplier([t], F, own_names=own).folder == "smile"
    assert find_supplier(["Bestellung\nBrack AG, Hintermättlistrasse 3, 5506 Mägenwil"], F).folder == "Brack.ch"
    # 'swiss' allein verbindet keine Webadresse mit einem Ordner
    g = find_supplier(["Rizatriptan\nMepha Pharma AG\nhttps://swissmedicinfo-pro.ch/showText"], F)
    assert g.folder != "swiss-parfum.ch"
    # Rechnungsstelle ist nicht der Ersteller
    t = ("Elektrizität Wasser Neuenhof ewn, Zürcherstrasse 107, CH-5432 Neuenhof\nCHE-430.141.802 MWST\n"
         "Rechnungsstelle: Regionalwerke AG Baden, Haselstrasse 15, CH-5401 Baden\nRechnungsnummer 558596\n"
         "info@regionalwerke.ch")
    g = find_supplier([t], F)
    assert g.name == "Elektrizität Wasser Neuenhof ewn" and g.folder is None
    # RechnungsstellerIn (Patientenkopie)
    t = ("Patientenkopie der TP-Rechnung\nRechnungsstellerIn\nDr. med. B. Hollinger\nAllgemeine Medizin FMH\n"
         "zbb@hin.ch")
    assert find_supplier([t], F).folder == "Dr. B. Hollinger"
    # Logo zweigeteilt: der laengere Name gewinnt
    from app.recognition.supplier import header_org
    assert header_org("XS I Leibundgut\nHaushaltapparate AG\nLeibundgut Haushaltapparate AG, Seetalstrasse 3") \
        == "Leibundgut Haushaltapparate AG"


def test_subject_as_service():
    from app.recognition.service import find_service, find_subject
    p = ("Leibundgut Haushaltapparate AG, Seetalstrasse 3, 5706 Boniswil\nHerr\nMarkus Zürcher\nWeg 1\n5300 Turgi\n"
         "Rechnung RE-05194  Seite 1 von 2\nWäschetrockner repariert, Zürcherstrasse 54 / Neuenhof\n"
         "Datum:  13.11.2026\nSehr geehrte Damen und Herren")
    assert find_subject(p, "RE-05194") == "Wäschetrockner repariert"
    p = ("Mellingen, 16. September 2026\nRECHNUNG  Nr. 26-38394  CHE-109.853.676  MWST\nRef-Nr.  553 611\n"
         "Kontrolle der elektrischen Hausinstallationen\nLiegenschaft:  Baumgartenweg 1, 5300 Turgi")
    s = find_service(p, None, {}, first_page=p, doc_number="26-38394")
    assert s.name == "Kontrolle der elektrischen Hausinstallationen" and s.source == "Betreff"
    p = "asga\nSt. Gallen, 16. September 2026\nOptimierung Ihrer Altersvorsorge\nSehr geehrter Herr Zürcher\nText"
    assert find_subject(p) == "Optimierung Ihrer Altersvorsorge"


def test_doctype_package2():
    from app.recognition.doctype import DEFAULT_DOCTYPES as D, find_doctype
    p1 = ("SBB Contact Center\nBern, 08.12.2026\nDie automatische Verlängerung Ihres Halbtax steht bevor.\n"
          "Guten Tag\nbitten wir Sie, die beiliegende Rechnung zu bezahlen\n" + "Text\n" * 10 +
          "Ihr Abo bis spätestens 04.01.2027 zu kündigen. ohne Ihre rechtzeitige Kündigung\n")
    p2 = "Rechnungsnr.  4017373235\nHalbtax mit Treuerabatt\nRechnungsbetrag  CHF 175.00"
    assert find_doctype(p1 + p2, D, first_page=p1).name == "Rechnung"
    t = "Prämienrechnung\nPolice 1514997  BMW 325i\nRechnungsperiode 14.11.2026 - 13.11.2027\nOffener Betrag  CHF 931.70"
    assert find_doctype(t, D).name == "Rechnung"
    t = "Elcotherm AG\nVERTRAGSRECHNUNG\nRechnungs-Nr:\n28581621 / 2025\nWartungsvertragsnummer:\nTotal CHF 802.20"
    assert find_doctype(t, D).name == "Rechnung"
    t = "Smart Meter - Umstellung\nDie Rechnungsstellung erfolgt per Stichtag\nStromabrechnung wird einfacher"
    assert find_doctype(t, D).name != "Rechnung"
    t = "Rizatriptan-Mepha oro\nMepha Pharma AG\nZusammensetzung\nWirkstoffe\nHilfsstoffe\nDosierung/Anwendung"
    assert find_doctype(t, D).name == "Anleitung"


def test_split_package2(tmp_path):
    from app.pdf.splitter import boundary_scores
    def scores(pages):
        pdf = tmp_path / "x.pdf"
        make_pdf(pdf, pages)
        return [s for _, s, _ in boundary_scores(read_pdf(pdf, Settings.load(), use_ocr=False))]
    # 'Seite 2/4' ohne Seitenzahl auf Seite 1
    assert scores(["EWN\nRechnungsnummer 558596\nIBAN CH14 3076 1645 5364 3200 1\n" + "x " * 30,
                   "Objekt: Allgemein  Seite 2/4\nwww.regionalwerke.ch\n" + "x " * 30])[0] < 0.5
    # Mahnung mit Kopie der Rechnung
    assert scores(["Mahnung\nRMAHN010241\nRech. 3457437 / Markus  660.05\n" + "x " * 30,
                   "Werkstatt Rechnung\nRechnungsnr.  Debitornr.\n3457437  DEB18970\nSeite 1/2\nwww.other.ch\n"
                   + "x " * 30])[0] < 0.5
    # Labor-Lieferschein an die Praxis = Beilage
    assert scores(["Zahnärzte am Stadtturm GmbH\nRechnung Nr. 226078048\nwww.zahngeld.ch\n" + "x " * 30,
                   "CERA-TECH AG\nPraxis\nZahnärzte am Stadtturm\nLieferschein  Beleg-Nr. 11300109\nwww.cera.ch\n"
                   + "x " * 30])[0] < 0.5
    # gemeinsame Referenznummer
    assert scores(["Steuerkommission Baden\nAdr-Nr.: 2136.2166.06\nDEFINITIVE STEUERVERANLAGUNG 2025\n" + "x " * 30,
                   "Stadt Baden Steuern  Seite 1 von 3\nDetails Steuerveranlagung 2025  2136.2166.06\n" + "x " * 30])[0] < 0.5
    # zwei verschiedene Rechnungen desselben Absenders werden weiter getrennt
    assert scores([inv("Sunrise GmbH", "1651664124", 1, 1), inv("Sunrise GmbH", "1658073649", 1, 1)])[0] >= 0.5


# ---------------------------------------------------------------- Paket 3 (Stapel-Scans 2013/2015)
def test_duplicate_scan_version_is_not_filed_twice(tmp_path, monkeypatch):
    """Derselbe Brief aus zwei Scan-Versionen (andere Datei, gleicher Inhalt) -> 'Duplikat'."""
    from app.storage.writer import Writer
    a, b = tmp_path / "scan_v1.pdf", tmp_path / "scan_v2.pdf"
    text = "Muster AG\nRechnung Nr. 4711\nRechnungsdatum: 01.02.2013\nTotal CHF 99.00"
    make_pdf(a, [text])
    make_pdf(b, [text, "ganz anderes Blatt"])          # andere Datei (anderer Hash)
    monkeypatch.setenv("RS_DATA_DIR", str(tmp_path / "data"))
    w = Writer(tmp_path / "ablage")
    r1 = w.file(a, 1, 1, ["Muster"], "4711_2013.02.01.pdf")
    r2 = w.file(b, 1, 1, ["Muster"], "4711_2013.02.01_2.pdf")
    assert r1.status == "abgelegt" and r2.status == "Duplikat" and r2.path == r1.path
    # anderer Inhalt unter gleichem Namen ist kein Duplikat
    r3 = w.file(b, 2, 2, ["Muster"], "4711_2013.02.01_2.pdf")
    assert r3.status == "abgelegt"


def test_supplier_folder_matching_ocr_and_acronyms():
    from app.recognition.supplier import match_known, ocr_fix, _clean, _JUNK
    known = ["NAB", "Bluewin", "Generali Versicherung", "Daniel Kohler Garage", "UBS", "Illnau Bau"]
    assert match_known("Neue Aargauer Bank AG", known) == "NAB"
    assert match_known("NEUE AARGAUER BANtC", known) == "NAB"
    assert match_known("Bluewln", known) == "Bluewin"
    assert match_known("Iigenerali", known) == "Generali Versicherung"
    assert match_known("Daniel Kahler AG", known) == "Daniel Kohler Garage"
    assert match_known("Daniel Meier AG", known) is None
    assert ocr_fix("iiiGENERALI") == "GENERALI" and ocr_fix("MIGR0L") == "MIGROL" and ocr_fix("B1llag") == "Billag"
    assert _clean("Mitglied der Groupe Mutuel") == "Groupe Mutuel"
    assert _clean("Offizieller MINI Händler Daniel Kohler AG") == "Daniel Kohler AG"
    for junk in ["+41 4f 785 11 08 LTEC", "E-Mail info@ibb.ch", "5405 Dättwil AG", "ZSR-Nr.",
                 "Was bietet Ihnen diese Versicherung?", "eldg. dipl Zahnarzt", "• www_cru1secenter eh"]:
        assert _JUNK.search(junk), junk
    assert not _JUNK.search("CSS Versicherung AG")


def test_type_folder_synonyms(tmp_path):
    from app.storage.naming import match_type_folder, NamePlanner, Target
    assert match_type_folder("Kontoauszug", ["Auszüge", "Depot"]) == "Auszüge"
    assert match_type_folder("Steuerdokument", ["Steuern"]) == "Steuern"
    assert match_type_folder("Rechnung", ["Auszüge"]) is None
    (tmp_path / "NAB" / "Auszüge").mkdir(parents=True)
    t = Target(["NAB", "Kontoauszug"], "lang", "kurz", "kurz", type_part=1, supplier="NAB")
    NamePlanner(tmp_path, "auto", ["Kontoauszug", "Rechnung"]).resolve_folders(t)
    assert t.folder == ["NAB", "Auszüge"] and t.new_folders == []


def test_reminder_and_credit_card_statement_types():
    from app.recognition.doctype import find_doctype, DEFAULT_DOCTYPES
    erinnerung = ("smile.direct\nErinnerungsschreiben\nSehr geehrter Herr Muster\n"
                  "Leider haben wir Ihre Zahlung noch nicht erhalten. Prämie CHF 120.00")
    assert find_doctype(erinnerung, DEFAULT_DOCTYPES).name == "Mahnung"
    visa = ("UBS VISA\nKontonummer 0000 4000\nKontolimite CHF 10'000.00\nCHF Auszug\nDatum 21.10.2012\n"
            "Saldovortrag Total Belastungen Rechnungssaldo\nBitte prüfen Sie die vorliegende Rechnung.\n"
            "Kartentotal CHF 5.26")
    assert find_doctype(visa, DEFAULT_DOCTYPES).name == "Rechnung"


def test_batch_scan_splits_on_new_logo_name(tmp_path):
    """Stapel-Scan: Verfuegung (2 Seiten), dann Aktionaersbrief mit Logo 'VALIANT' ohne eigene Nummer."""
    verf = ["Strassenverkehrsamt\ndes Kantons Aargau\nPostfach, 5001 Aarau\nHerr\nMax Muster\nDorfstr. 1\n"
            "5400 Baden\nVERFÜGUNG\nvom 06.09.2012\nDie Kosten betragen Fr. 250.00.",
            "Bisherige Massnahmen:\nkeine\nRechtsmittelbelehrung\nGegen diese Verfügung kann Beschwerde erhoben werden."]
    val = ["VALIANT\nAn unsere Aktionärinnen und Aktionäre\nValiant hat im ersten Semester stabil gearbeitet.\n"
           "Valiant bleibt vorsichtig.\nValiant Holding AG, Laupenstrasse 7, 3001 Bern",
           "VALIANT\nWeitere Informationen\nDer Kurs der Valiant Aktie\nValiant Holding AG, 3001 Bern"]
    pdf = tmp_path / "stapel.pdf"
    make_pdf(pdf, verf + val + FILL * 5)
    pages = read_pdf(pdf, use_ocr=False)
    segs = [(s.page_from, s.page_to) for s in propose_segments(pages, ["Max Muster"])]
    assert segs[0] == (1, 2) and segs[1][0] == 3


# ---------------------------------------------------------------- Profile / Empfaenger
def test_find_recipient():
    from app.profiles import Recipient, find_recipient
    markus = Recipient("Markus Zürcher", "A", adressen=["Baumgartenweg 1, 5300 Turgi"])
    anna = Recipient("Anna Zürcher", "B", namen=["A. Zürcher"])
    alt = Recipient("Markus Zürcher", "C", adressen=["Brühlstrasse 17, 5412 Gebenstorf"])
    head = "SBB AG\nRechnung\n{}\nRechnungsdatum: 01.12.2026\nTotal CHF 190.00"
    assert find_recipient(head.format("Herr\nMARKUS ZUERCHER\nBaumgartenweg 1\n5300 Turgi"), [markus, anna])[0] is markus
    assert find_recipient(head.format("Frau\nA. Zürcher\nBaumgartenweg 1"), [markus, anna])[0] is anna
    assert find_recipient(head.format("Herr\nMarkus Zurcber"), [markus, anna])[0] is markus   # OCR
    assert find_recipient(head.format("Herr\nPeter Muster"), [markus, anna])[0] is None
    # gleicher Name, alte/neue Adresse: die Adresse entscheidet
    assert find_recipient(head.format("Herr\nMarkus Zürcher\nBrühlstrasse 17\n5412 Gebenstorf"),
                          [markus, alt])[0] is alt
    # nur ein Empfaenger im Profil: immer dieser
    assert find_recipient(head.format("Herr\nPeter Muster"), [markus])[0] is markus


def test_profile_routes_documents_per_recipient(tmp_path, monkeypatch, capsys):
    import csv as _csv
    from app.cli import main
    monkeypatch.setenv("RS_DATA_DIR", str(tmp_path / "data"))
    a, b, unk, src = tmp_path / "Ablage Markus", tmp_path / "Ablage Anna", tmp_path / "Unbekannt", tmp_path / "in"
    (a / "SBB").mkdir(parents=True)
    b.mkdir()
    src.mkdir()
    assert main(["--profil", "Familie", "--empfaenger", "Markus Zürcher", f"ablage={a}",
                 "adresse=Baumgartenweg 1, 5300 Turgi"]) == 0
    assert main(["--profil", "Familie", "--empfaenger", "Anna Zürcher", f"ablage={b}", "namen=A. Zürcher"]) == 0
    assert main(["--profil", "Familie", "--einstellen", f"eingang={src}", f"unbekannt={unk}",
                 f"archiv={tmp_path / 'Archiv'}"]) == 0
    assert main(["--profile"]) == 0
    assert "Profil Familie  (aktiv)" in capsys.readouterr().out
    sbb = "SBB AG\nRechnung\nHerr\n{}\nBaumgartenweg 1\n5300 Turgi\nRechnungsnummer: {}\n" \
          "Rechnungsdatum: 01.12.2026\n1  Halbtax 1 Jahr  190.00\nTotal CHF 190.00\n"
    make_pdf(src / "m.pdf", [sbb.format("Markus Zürcher", "2026-001")])
    make_pdf(src / "a.pdf", [sbb.format("Anna Zürcher", "2026-002")])
    make_pdf(src / "x.pdf", [sbb.format("Peter Muster", "2026-003")])
    make_pdf(src / "u.pdf", ["Herr\nMarkus Zürcher\nBaumgartenweg 1\n5300 Turgi\n\n"
                             "Datum: 03.12.2026\nbitte beachten Sie die Beilage.\nfreundliche Grüsse"])
    out = tmp_path / "u.csv"
    assert main(["--no-ocr", "--kurz", "--ablegen", "--csv", str(out)]) == 0
    rows = {r["Datei"]: r for r in _csv.DictReader(open(out, encoding="utf-8-sig"), delimiter=";")}
    assert rows["m.pdf"]["Empfaenger"] == "Markus Zürcher" and rows["m.pdf"]["Ablage"] == str(a)
    assert (a / "SBB" / "2026-001_2026.12.01_Halbtax-Abo.pdf").exists()
    assert rows["a.pdf"]["Empfaenger"] == "Anna Zürcher"
    assert (b / "SBB" / "2026-002_2026.12.01_Halbtax-Abo.pdf").exists()          # neuer Ordner bei Anna
    # Empfaenger unbekannt -> Unbekannt-Ordner des Profils (mit Lieferant darunter)
    assert rows["x.pdf"]["Empfaenger"].startswith("?")
    assert (unk / "SBB" / "2026-003_2026.12.01_Halbtax-Abo.pdf").exists()
    # Lieferant unbekannt -> direkt in den Unbekannt-Ordner
    assert rows["u.pdf"]["Lieferant"] == "" and rows["u.pdf"]["Ablage"] == str(unk)
    assert rows["u.pdf"]["Zielordner"] == "" and list(unk.glob("*.pdf"))
    assert not list(src.glob("*.pdf"))                                           # alles archiviert
    assert main(["--rueckgaengig", "letzte"]) == 0
    assert len(list(src.glob("*.pdf"))) == 4 and not (b / "SBB").exists()


def test_settings_ki_mode_and_unknown_dir(tmp_path, monkeypatch):
    from app.cli import main
    monkeypatch.setenv("RS_DATA_DIR", str(tmp_path / "data"))
    assert main(["--einstellen", "ki=vielleicht"]) == 2
    assert main(["--einstellen", "ki=auto", f"unbekannt={tmp_path / 'U'}"]) == 0
    st = Settings.load()
    assert st.ki_modus == "auto" and st.unbekannt_dir == str(tmp_path / "U")
    assert main(["--einstellen", "profil=GibtsNicht"]) == 2


def test_ollama_processor_info(monkeypatch):
    import io, json as _json
    from app.llm import ollama
    st = Settings()
    def fake(vram):
        body = _json.dumps({"models": [{"name": "qwen2.5:7b", "size": 6e9, "size_vram": vram}]}).encode()
        class R(io.BytesIO):
            def __enter__(self): return self
            def __exit__(self, *a): return False
        return lambda *a, **k: R(body)
    monkeypatch.setattr(ollama.urllib.request, "urlopen", fake(6e9))
    assert "vollstaendig auf der GPU" in ollama.processor_info(st)
    monkeypatch.setattr(ollama.urllib.request, "urlopen", fake(0))
    assert "nur auf der CPU" in ollama.processor_info(st)


def test_recipient_with_several_addresses(tmp_path, monkeypatch):
    """Eine Person, viele Wohnorte: jede ihrer Adressen zaehlt; adresse+= / adresse-= aendern die Liste."""
    from app.cli import main
    from app.profiles import find_recipient, load_profiles
    monkeypatch.setenv("RS_DATA_DIR", str(tmp_path / "data"))
    assert main(["--profil", "P", "--empfaenger", "Markus Zürcher", f"ablage={tmp_path}",
                 "adresse=Baumgartenweg 1, 5300 Turgi;Brühlstrasse 17, 5412 Gebenstorf"]) == 0
    assert main(["--profil", "P", "--empfaenger", "Markus Zürcher", "adresse+=Dorfstrasse 5, 5400 Baden"]) == 0
    assert main(["--profil", "P", "--empfaenger", "Markus Zürcher", "adresse-=Baumgartenweg 1, 5300 Turgi"]) == 0
    assert main(["--profil", "P", "--empfaenger", "Markus Zürcher (Firma)", f"ablage={tmp_path}",
                 "namen=Markus Zürcher", "adresse=Industriestrasse 9, 5000 Aarau"]) == 0
    p = load_profiles(Settings.load())["P"]
    me, firma = p.empfaenger
    assert me.adressen == ["Brühlstrasse 17, 5412 Gebenstorf", "Dorfstrasse 5, 5400 Baden"]
    assert me.ablage == str(tmp_path)                       # beim Ergaenzen nicht verloren
    letter = "Firma AG\nHerr\nMarkus Zürcher\n{}\nRechnung Nr. 1\nTotal CHF 10.00"
    assert find_recipient(letter.format("Dorfstrasse 5\n5400 Baden"), p.empfaenger)[0] is me
    assert find_recipient(letter.format("Brühlstrasse 17\n5412 Gebenstorf"), p.empfaenger)[0] is me
    assert find_recipient(letter.format("Industriestrasse 9\n5000 Aarau"), p.empfaenger)[0] is firma
    # alte settings.json mit "adresse" als Text wird weiter gelesen
    st = Settings.load()
    st.profile["Alt"] = {"empfaenger": [{"name": "X Y", "ablage": "C", "adresse": "Weg 1, 1000 Ort"}]}
    assert load_profiles(st)["Alt"].empfaenger[0].adressen == ["Weg 1, 1000 Ort"]


def test_undo_with_open_and_changed_files(tmp_path, monkeypatch):
    """Rueckgaengig, waehrend eine abgelegte Datei geoeffnet ist (Windows sperrt sie) bzw. veraendert wurde."""
    from pathlib import Path as _P
    from app.storage.writer import Writer, undo
    monkeypatch.setenv("RS_DATA_DIR", str(tmp_path / "data"))
    src = tmp_path / "in.pdf"
    make_pdf(src, ["Muster AG\nRechnung 1", "Muster AG\nRechnung 2"])
    w = Writer(tmp_path / "ablage")
    a = w.file(src, 1, 1, ["Muster"], "a.pdf").path
    b = w.file(src, 2, 2, ["Muster"], "b.pdf").path
    b.write_bytes(b.read_bytes() + b"\n% Notiz")                 # b veraendert
    real_unlink = _P.unlink
    locked = {a}
    def fake_unlink(self, *x, **k):
        if self in locked:
            raise PermissionError(32, "wird von einem anderen Prozess verwendet")
        return real_unlink(self, *x, **k)
    monkeypatch.setattr(_P, "unlink", fake_unlink)
    # 1) ohne Rueckfrage: nichts stuerzt ab, a uebersprungen, b behalten
    msgs = undo(w.protocol)
    assert a.exists() and b.exists() and any(m.startswith("UNVOLLSTAENDIG") for m in msgs)
    # 2) mit Rueckfrage: Benutzer schliesst die Datei und bestaetigt das Loeschen der veraenderten
    asked = []
    def ask(kind, path):
        asked.append(kind)
        if kind == "gesperrt":
            locked.clear()                                       # "Datei geschlossen"
            return "w"
        return "j"
    msgs = undo(w.protocol, ask=ask)
    assert not a.exists() and not b.exists() and asked == ["gesperrt", "veraendert"]
    assert not any(m.startswith("UNVOLLSTAENDIG") for m in msgs)
    # 3) nochmals: nichts mehr offen, keine Fehler
    assert not any(m.startswith(("UNVOLLSTAENDIG", "FEHLER")) for m in undo(w.protocol))


# ---------------------------------------------------------------- Positionstabellen
def _table_pdf(path):
    doc = fitz.open()
    p = doc.new_page()
    def row(y, cells):
        for x, t in cells:
            p.insert_text((x, y), t, fontsize=10)
    row(60, [(50, "Muster AG")])
    row(80, [(50, "Rechnung Nr. 4711")])
    row(120, [(50, "Pos"), (80, "Bezeichnung"), (300, "Menge"), (360, "Preis"), (450, "Betrag")])
    row(140, [(50, "1"), (80, "Heizungsservice inkl."), (310, "1"), (360, "180.00"), (450, "180.00")])
    row(152, [(80, "Brennerkontrolle und Reinigung")])
    row(170, [(50, "2"), (80, "Kleinmaterial"), (310, "3"), (365, "12.50"), (455, "37.50")])
    row(190, [(50, "3"), (80, "Fahrspesen Pauschale"), (310, "1"), (365, "45.00"), (455, "45.00")])
    row(215, [(300, "Total CHF"), (450, "262.50")])
    doc.save(str(path))
    doc.close()


def test_position_table_auto(tmp_path):
    from app.pdf.tables import page_words, auto_table, extract_table
    pdf = tmp_path / "t.pdf"
    _table_pdf(pdf)
    words = page_words(pdf, 1, use_ocr=False)
    t = auto_table(words)
    assert t.header == ["Pos", "Bezeichnung", "Menge", "Preis", "Betrag"]
    assert t.rows == [["1", "Heizungsservice inkl. Brennerkontrolle und Reinigung", "1", "180.00", "180.00"],
                      ["2", "Kleinmaterial", "3", "12.50", "37.50"],
                      ["3", "Fahrspesen Pauschale", "1", "45.00", "45.00"]]
    assert t.to_tsv().splitlines()[1].split("\t")[4] == "180.00"
    # Spaltengrenzen von Hand (wie spaeter in der Oberflaeche): Menge/Preis zusammenlegen
    t2 = extract_table(words, t.area, [t.bounds[0], t.bounds[1], t.bounds[3]], merge_wrapped=False)
    assert t2.rows[0][2] == "1 180.00" and len(t2.rows) == 4      # ohne Zusammenfuehren: Umbruchzeile einzeln


def test_cli_positionen(tmp_path, capsys):
    from app.cli import main
    pdf = tmp_path / "t.pdf"
    _table_pdf(pdf)
    assert main([str(pdf), "--no-ocr", "--kurz", "--positionen"]) == 0
    out = capsys.readouterr().out
    assert "Positionen Dok 1 Seite 1 (3 Zeilen, 5 Spalten)" in out and "2\tKleinmaterial\t3\t12.50\t37.50" in out


# ---------------------------------------------------------------- Sitzung (Grundlage der Oberflaeche)
def _session_setup(tmp_path, monkeypatch):
    from app.cli import main
    monkeypatch.setenv("RS_DATA_DIR", str(tmp_path / "data"))
    abl, src = tmp_path / "Ablage", tmp_path / "Eingang"
    (abl / "SBB").mkdir(parents=True)
    (abl / "Swisscom").mkdir()
    src.mkdir()
    assert main(["--profil", "P", "--empfaenger", "Markus Zürcher", f"ablage={abl}"]) == 0
    sbb = ("SBB AG\nRechnung\nHerr\nMarkus Zürcher\nBaumgartenweg 1\n5300 Turgi\nRechnungsnummer: {}\n"
           "Rechnungsdatum: 01.12.2026\n1  Halbtax 1 Jahr  190.00\nTotal CHF 190.00\n")
    make_pdf(src / "Scan 10.pdf", [sbb.format("2026-010")])
    make_pdf(src / "Scan 2.pdf", [sbb.format("2026-002")])
    make_pdf(src / "scan 1.pdf", [sbb.format("2026-001"), "Seite 2 von 2\nweitere Bedingungen " * 3])
    return abl, src


def test_session_order_edit_merge_split_file_undo(tmp_path, monkeypatch):
    from app.session import Session
    abl, src = _session_setup(tmp_path, monkeypatch)
    s = Session(use_ocr=False)
    pdfs = s.collect(src)
    assert [p.name for p in pdfs] == ["scan 1.pdf", "Scan 2.pdf", "Scan 10.pdf"]   # nach Namen, natuerlich
    s.analyze(pdfs)
    assert [d.label for d in s.docs] == ["scan 1.pdf S.1-2", "Scan 2.pdf S.1", "Scan 10.pdf S.1"]
    d = s.docs[1]
    assert d.values["Lieferant"] == "SBB" and d.values["Nummer"] == "2026-002"
    assert s.target_text(d) == str(abl / "SBB" / "2026-002_2026.12.01_Halbtax-Abo.pdf")
    # Wert aendern -> Ziel neu
    s.set_value(1, "Leistung", "Halbtax")
    assert s.docs[1].target.filename == "2026-002_2026.12.01_Halbtax.pdf" and s.docs[1].changed() == ["Leistung"]
    # gleiche Namen bekommen _2 in Listenreihenfolge
    s.set_value(2, "Nummer", "2026-002")
    s.set_value(2, "Leistung", "Halbtax")
    assert s.docs[2].target.filename == "2026-002_2026.12.01_Halbtax_2.pdf"
    # zusammenfuehren ueber Dateien hinweg, dann wieder trennen
    s.merge_with_previous(2)
    assert len(s.docs) == 2 and s.docs[1].label == "Scan 2.pdf S.1 + Scan 10.pdf S.1"
    assert s.docs[1].target.filename == "2026-002_2026.12.01_Halbtax.pdf"
    s.split(1, 1)
    assert [d.label for d in s.docs] == ["scan 1.pdf S.1-2", "Scan 2.pdf S.1", "Scan 10.pdf S.1"]
    assert s.docs[2].values["Nummer"] == "2026-010"                 # hinterer Teil neu erkannt
    # erneut zusammenfuehren und ablegen: ein PDF aus zwei Dateien, beide Originale archiviert
    s.merge_with_previous(2)
    s.docs[0].checked = s.docs[1].checked = True
    msgs = s.file()
    assert all(d.status == "abgelegt" for d in s.docs), msgs
    merged = s.docs[1].path
    assert fitz.open(str(merged)).page_count == 2
    assert not list(src.glob("*.pdf")) and len(list((src / "_Archiv").rglob("*.pdf"))) == 3
    # rueckgaengig: alles wieder wie vorher
    s.undo_last()
    assert len(list(src.glob("*.pdf"))) == 3 and not merged.exists()
    assert all(d.status == "offen" for d in s.docs)
    # nochmals ablegen geht (Teile gelten nach dem Rueckgaengig nicht mehr als abgelegt)
    s.docs[1].checked = True
    s.file()
    assert s.docs[1].status == "abgelegt"


def test_session_learns_supplier_alias(tmp_path, monkeypatch):
    from app.session import Session
    from app.storage.folders import load_supplier_settings
    abl, src = _session_setup(tmp_path, monkeypatch)
    for f in src.glob("*.pdf"):
        f.unlink()
    make_pdf(src / "x.pdf", ["Muster Telecom GmbH\nHerr\nMarkus Zürcher\nRechnung Nr. 55\n"
                             "Rechnungsdatum: 02.12.2026\nTotal CHF 20.00"])
    s = Session(use_ocr=False)
    s.analyze(s.collect(src))
    assert s.docs[0].values["Lieferant"] != "Swisscom"
    s.set_value(0, "Lieferant", "Swisscom")
    s.set_value(0, "Leistung", "Mobile Abo")
    s.set_value(0, "Typ", "Rechnung")
    msgs = s.learn_doc(0)
    assert any("Muster Telecom" in a for a in load_supplier_settings()["Swisscom"]["aliase"]), msgs
    # neu erkennen: Lieferant und Leistung kommen jetzt von selbst
    s.reanalyze(0)
    d = s.docs[0]
    assert d.values["Lieferant"] == "Swisscom" and d.values["Leistung"] == "Mobile Abo" and not d.changed()
    # und auch bei einer neuen Rechnung desselben Absenders
    make_pdf(src / "y.pdf", ["Muster Telecom GmbH\nHerr\nMarkus Zürcher\nRechnung Nr. 56\n"
                             "Rechnungsdatum: 02.01.2027\nTotal CHF 20.00"])
    s2 = Session(use_ocr=False)
    s2.analyze([src / "y.pdf"])
    assert s2.docs[0].values["Lieferant"] == "Swisscom" and s2.docs[0].values["Leistung"] == "Mobile Abo"


# ---------------------------------------------------------------- Oberflaeche (ohne Bildschirm)
def _qt():
    import os
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    pytest.importorskip("PySide6")
    from PySide6.QtWidgets import QApplication
    return QApplication.instance() or QApplication([])


def test_gui_flow(tmp_path, monkeypatch):
    app = _qt()
    from app.gui.main import MainWindow
    from PySide6.QtWidgets import QMessageBox
    monkeypatch.setattr(QMessageBox, "question", lambda *a, **k: QMessageBox.StandardButton.Yes)
    abl, src = _session_setup(tmp_path, monkeypatch)
    _table_pdf(src / "Scan 3.pdf")
    w = MainWindow(use_ocr=False)
    w.show()
    w.session.input_dir = src
    w.run(wait=True)
    s = w.session
    assert [d.label for d in s.docs] == ["scan 1.pdf S.1-2", "Scan 2.pdf S.1", "Scan 3.pdf S.1", "Scan 10.pdf S.1"]
    assert w.model.rowCount() == 4 and w.model.data(w.model.index(1, 4)) == "SBB"
    # Dokument 2 auswaehlen, Leistung aendern -> Ziel und Liste aktualisiert
    w.table.selectRow(1)
    app.processEvents()
    assert "Scan 2.pdf S.1" in w.lbl_page.text()
    w.inputs["Leistung"].setCurrentText("Halbtax")
    w._edited("Leistung")
    assert s.docs[1].target.filename.endswith("_Halbtax.pdf") and "Halbtax.pdf" in w.lbl_target.text()
    # zusammenfuehren mit vorherigem, Seite 2 anzeigen, wieder trennen
    w.table.selectRow(3)
    app.processEvents()
    w.merge()
    assert len(s.docs) == 3 and s.docs[2].label == "Scan 3.pdf S.1 + Scan 10.pdf S.1"
    w.goto_page(1)
    w.split_here()
    assert len(s.docs) == 4
    # Positionen der Tabellen-Rechnung: automatisch erkannt, Rolle setzen, kopieren, Vorlage merken
    w.table.selectRow(2)
    app.processEvents()
    w.tabs.setCurrentWidget(w.pos_tab)
    p = w.positions
    assert p.table and len(p.table.rows) == 3 and w.view.show_table
    p._set_role(0, p_roles_index("ignorieren"))
    assert p.tsv().splitlines()[1].startswith("Heizungsservice inkl. Brennerkontrolle")
    p.copy()
    assert "Kleinmaterial\t3\t12.50\t37.50" in app.clipboard().text()
    w.inputs["Lieferant"].setCurrentText("Heizung Muster")
    w._edited("Lieferant")
    p.save()
    from app.pdf.tables import load_templates
    assert load_templates()["Heizung Muster"]["rollen"][0] == "ignorieren"
    p.load(*s.docs[2].pages[0], "Heizung Muster", force=True)
    assert p.table.source == "Vorlage Heizung Muster"
    # Spaltengrenze von Hand entfernen (wie Rechtsklick)
    p.set_bounds(p.table.bounds[1:])
    assert len(p.table.header) == 4
    # abhaken + ablegen, dann rueckgaengig
    w.table.selectRow(0)
    app.processEvents()
    w.check_and_next()
    assert s.docs[0].checked and w.current() == 1
    w.check_and_next()
    w.session.settings.abgelegte_ausblenden = False                # hier: abgelegte in der Liste pruefen
    w.file_checked()
    assert s.docs[0].status == "abgelegt" and s.docs[1].status == "abgelegt"
    assert w.model.data(w.model.index(0, 9)) == "abgelegt"
    w.undo()
    assert s.docs[0].status == "offen"
    w.close()


def p_roles_index(name):
    from app.pdf.tables import ROLES
    return ROLES.index(name)


def test_pageview_columns(tmp_path):
    app = _qt()
    from app.gui.pageview import PageView
    pdf = tmp_path / "t.pdf"
    _table_pdf(pdf)
    v = PageView()
    v.resize(600, 800)
    v.show()
    v.set_page(pdf, 1)
    got = []
    v.boundsChanged.connect(got.append)
    v.set_table((50, 110, 480, 195), [68.0, 246.5], visible=True)
    assert len(v._overlay) == 7                 # Rahmen + 2 Linien mit je 2 Griffen
    # Maus: Bereich aufziehen, Linie per Klick setzen, per Rechtsklick entfernen
    from PySide6.QtCore import QPoint, QPointF
    from PySide6.QtTest import QTest
    from PySide6.QtCore import Qt as _Qt
    from app.gui.pageview import SCALE
    def vp(x, y):
        return v.mapFromScene(QPointF(x * SCALE, y * SCALE))
    areas = []
    v.areaChanged.connect(lambda page, r: areas.append(r))
    v.set_mode("area")
    QTest.mousePress(v.viewport(), _Qt.MouseButton.LeftButton, pos=vp(45, 105))
    QTest.mouseMove(v.viewport(), vp(300, 150))
    QTest.mouseMove(v.viewport(), vp(485, 200))
    QTest.mouseRelease(v.viewport(), _Qt.MouseButton.LeftButton, pos=vp(485, 200))
    assert areas and abs(areas[-1][0] - 45) < 2 and abs(areas[-1][3] - 200) < 2
    v.set_mode("columns")
    QTest.mouseClick(v.viewport(), _Qt.MouseButton.LeftButton, pos=vp(400, 150))
    assert got and any(abs(b - 400) < 2 for b in got[-1])
    QTest.mousePress(v.viewport(), _Qt.MouseButton.RightButton, pos=vp(400, 150))   # Menue: Linie loeschen
    acts = [a for a in v._last_menu.actions() if a.text().startswith("Spaltenlinie löschen")]
    acts[0].trigger()
    v._last_menu.close()
    assert not any(abs(b - 400) < 2 for b in got[-1])
    # ohne Modus 'Spalten': Doppelklick = neue Linie, Ziehen = verschieben, hinausziehen = loeschen
    v.set_mode("none")
    n = len(v.bounds)
    QTest.mouseDClick(v.viewport(), _Qt.MouseButton.LeftButton, pos=vp(350, 150))
    assert len(v.bounds) == n + 1 and any(abs(b - 350) < 2 for b in v.bounds)
    QTest.mousePress(v.viewport(), _Qt.MouseButton.LeftButton, pos=vp(350, 150))
    QTest.mouseMove(v.viewport(), vp(370, 150))
    QTest.mouseRelease(v.viewport(), _Qt.MouseButton.LeftButton, pos=vp(370, 150))
    assert any(abs(b - 370) < 2 for b in got[-1]) and not any(abs(b - 350) < 2 for b in got[-1])
    QTest.mousePress(v.viewport(), _Qt.MouseButton.LeftButton, pos=vp(370, 150))
    QTest.mouseMove(v.viewport(), vp(430, 150))
    QTest.mouseMove(v.viewport(), vp(520, 150))                  # rechts aus dem Bereich
    QTest.mouseRelease(v.viewport(), _Qt.MouseButton.LeftButton, pos=vp(520, 150))
    assert len(got[-1]) == n and not any(b > 480 for b in got[-1])
    # Einrasten: Linie mitten in ein Wort -> an den Wortrand
    v.snap = lambda x, area: 300.0 if 290 < x < 310 else x
    QTest.mouseDClick(v.viewport(), _Qt.MouseButton.LeftButton, pos=vp(296, 150))
    assert any(abs(b - 300) < 0.2 for b in got[-1])
    v.set_page(None)
    assert v._overlay == []


def test_gui_autostart(tmp_path, monkeypatch):
    app = _qt()
    import time
    from app.gui.main import MainWindow
    from app.cli import main as cli_main
    abl, src = _session_setup(tmp_path, monkeypatch)
    assert cli_main(["--profil", "P", "--einstellen", f"eingang={src}"]) == 0
    w = MainWindow(use_ocr=False)
    w.show()
    w.autostart()
    end = time.time() + 20
    while time.time() < end and (len(w.session.docs) < 3 or (w.thread and w.thread.isRunning())):
        app.processEvents()
        time.sleep(0.05)
    app.processEvents()
    assert len(w.session.docs) == 3 and w.current() == 0
    w.close()


def test_gui_pick_edit_list_xml_and_theme(tmp_path, monkeypatch):
    app = _qt()
    from PySide6.QtCore import QPointF, Qt as _Qt
    from PySide6.QtTest import QTest
    from PySide6.QtWidgets import QMessageBox
    from app.gui.main import MainWindow, apply_theme, light_palette
    from app.gui.pageview import SCALE
    from app.storage.metadata import read_xml
    from app.storage.writer import undo
    monkeypatch.setattr(QMessageBox, "question", lambda *a, **k: QMessageBox.StandardButton.Yes)
    abl, src = _session_setup(tmp_path, monkeypatch)
    _table_pdf(src / "Scan 3.pdf")
    apply_theme(app)
    assert app.palette().color(light_palette().ColorRole.Text).name() == "#000000"
    w = MainWindow(use_ocr=False)
    w.resize(1400, 900)
    w.show()
    w.session.input_dir = src
    w.run(wait=True)
    s = w.session
    # Liste: Schrift immer schwarz, Werte direkt in der Liste aendern
    m = w.model
    assert m.data(m.index(0, 4), _Qt.ItemDataRole.ForegroundRole).color().name() == "#000000"
    assert m.flags(m.index(1, 6)) & _Qt.ItemFlag.ItemIsEditable
    assert m.setData(m.index(1, 6), "Halbtax Jahresabo")
    assert s.docs[1].values["Leistung"] == "Halbtax Jahresabo" and "Halbtax Jahresabo" in s.docs[1].target.filename
    # Wert aus dem PDF markieren: Nummer der Tabellen-Rechnung (Zeile 'Rechnung Nr. 4711' bei y=80)
    w.table.selectRow(2)
    app.processEvents()
    w.start_pick("Nummer")
    assert w.view.mode == "pick"
    v = w.view
    off = v._offs[w._start[2]]                     # Vorschau zeigt alle Dokumente untereinander
    def vp(x, y):
        return v.mapFromScene(QPointF(x * SCALE, y * SCALE + off))
    QTest.mousePress(v.viewport(), _Qt.MouseButton.LeftButton, pos=vp(45, 70))
    QTest.mouseMove(v.viewport(), vp(200, 84))
    QTest.mouseRelease(v.viewport(), _Qt.MouseButton.LeftButton, pos=vp(200, 84))
    assert s.docs[2].values["Nummer"] == "4711" and w.view.mode == "none"
    m.setData(m.index(2, 6), "Heizungsservice 2026")
    assert "Leistung" in s.docs[2].changed()
    # Betrag aus der Total-Zeile (y=215)
    w.start_pick("Betrag")
    w._picked(w._start[2], (290, 205, 490, 220))
    assert s.docs[2].values["Betrag"] == "262.50"
    # XML einschalten, Positionen anpassen: Rolle, Zelle korrigieren - alles muss in die XML
    w.chk_xml.setChecked(True)
    st = Settings.load()                                  # im aktiven Profil gespeichert, nicht allgemein
    assert st.profile["P"]["metadaten_xml"] is True and st.metadaten_xml is False and w.session.xml_on
    w.tabs.setCurrentWidget(w.pos_tab)
    app.processEvents()
    p = w.positions
    p._set_role(4, p_roles_index("Betrag"))
    p._set_role(0, p_roles_index("ignorieren"))
    p.grid.item(2, 1).setText("Kleinmaterial (korrigiert)")
    assert p.table.rows[1][1] == "Kleinmaterial (korrigiert)"
    assert s.docs[2].tables and next(iter(s.docs[2].tables.values())) == [p.table]
    s.docs[2].checked = True
    w.session.settings.abgelegte_ausblenden = False
    w.file_checked()
    d = s.docs[2]
    assert d.status == "abgelegt" and d.xml and d.xml.exists() and d.xml.with_suffix(".pdf") == d.path
    vals = read_xml(d.xml)
    assert vals["Nummer"] == "4711" and vals["Betrag"] == "262.50"
    import xml.etree.ElementTree as ET
    root = ET.parse(d.xml).getroot()
    assert root.find("angaben/Leistung").get("geaendert") == "ja"
    assert root.find("angaben/Leistung").text == "Heizungsservice 2026"
    assert len(root.findall("positionen/tabelle/zeile")) == 3
    tab = root.find("positionen/tabelle")
    assert [sp.get("rolle") for sp in tab.findall("spalte")] == [None, None, None, "Betrag"]   # Pos ignoriert
    assert tab.findall("zeile")[1].find("zelle").text == "Kleinmaterial (korrigiert)"
    assert root.find("ablage/pfad").text == str(d.path)
    assert root.find("angaben/Leistung").get("sicherheit") is None     # korrigiert: keine Sicherheit mehr
    # Rueckgaengig loescht auch die XML-Datei
    w.undo()
    assert not d.xml.exists() if d.xml else True
    assert not list(abl.rglob("*.xml"))
    w.close()


def test_cli_writes_xml_when_switched_on(tmp_path, monkeypatch):
    from app.cli import main
    from app.storage.metadata import read_xml
    abl, src = _session_setup(tmp_path, monkeypatch)
    assert main(["--einstellen", "xml=ja"]) == 0
    assert main([str(src), "--no-ocr", "--kurz", "--ablegen"]) == 0
    xmls = sorted(abl.rglob("*.xml"))
    assert len(xmls) == 3 and all(x.with_suffix(".pdf").exists() for x in xmls)
    assert read_xml(xmls[0])["Lieferant"] == "SBB"
    import xml.etree.ElementTree as ET
    assert ET.parse(xmls[0]).getroot().find("ablage/ordner").text == "SBB"
    assert main(["--rueckgaengig", "letzte"]) == 0
    assert not list(abl.rglob("*.xml"))
    assert main(["--einstellen", "xml=vielleicht"]) == 2


def test_xml_positions_follow_current_supplier_and_template(tmp_path, monkeypatch):
    """Ohne Oberflaeche: Positionen kommen immer in die XML - mit der Vorlage des zuletzt gewaehlten Lieferanten."""
    import xml.etree.ElementTree as ET
    from app.pdf.tables import auto_table, save_template
    from app.session import Session
    abl, src = _session_setup(tmp_path, monkeypatch)
    for f in src.glob("*.pdf"):
        f.unlink()
    _table_pdf(src / "t.pdf")
    st = Settings.load()
    st.metadaten_xml = True
    st.save()
    s = Session(use_ocr=False)
    s.analyze(s.collect(src))
    words = s.words_for(src / "t.pdf", 1)
    t = auto_table(words)
    t.roles = ["ignorieren", "Beschreibung", "Menge", "Einzelpreis", "Betrag"]
    save_template("Heizung Muster", t, words)
    s.set_value(0, "Lieferant", "Heizung Muster")          # erst jetzt gewaehlt -> dessen Vorlage gilt
    s.file([0])
    tab = ET.parse(s.docs[0].xml).getroot().find("positionen/tabelle")
    assert tab.get("quelle") == "Vorlage Heizung Muster"
    assert [sp.get("rolle") for sp in tab.findall("spalte")] == ["Beschreibung", "Menge", "Einzelpreis", "Betrag"]
    assert ET.parse(s.docs[0].xml).getroot().find("angaben/Lieferant").text == "Heizung Muster"


def test_gui_types_preload_and_document_positions(tmp_path, monkeypatch):
    app = _qt()
    import time
    from PySide6.QtWidgets import QMessageBox
    from app.gui.main import MainWindow
    from app.recognition.doctype import load_doctypes
    monkeypatch.setattr(QMessageBox, "question", lambda *a, **k: QMessageBox.StandardButton.Yes)
    abl, src = _session_setup(tmp_path, monkeypatch)
    _table_pdf(src / "Scan 3.pdf")
    w = MainWindow(use_ocr=False)
    w.show()
    w.session.input_dir = src
    w.run(wait=True)
    s = w.session
    # Typen alphabetisch, neuer Typ wird dauerhaft angelegt
    cb = w.inputs["Typ"]
    names = [cb.itemText(i) for i in range(cb.count())]
    assert names == sorted(names, key=str.casefold) and cb.isEditable()
    w.table.selectRow(1)
    app.processEvents()
    cb.setCurrentText("Arztzeugnis")
    w._edited("Typ")
    assert s.docs[1].values["Typ"] == "Arztzeugnis" and "Arztzeugnis" in load_doctypes()
    assert load_doctypes()["Arztzeugnis"]["stark"] == ["arztzeugnis"]
    w._fill_choices()
    assert "Arztzeugnis" in [cb.itemText(i) for i in range(cb.count())]
    # Vorladen: Seiten des naechsten Dokuments liegen bald im Zwischenspeicher
    nxt = s.docs[2].pages[0]
    end = time.time() + 10
    while time.time() < end and nxt not in w.images:
        app.processEvents()
        time.sleep(0.02)
    assert nxt in w.images
    # Positionen werden nur gelesen, wenn der Reiter offen ist
    w.table.selectRow(2)
    app.processEvents()
    assert w.positions._loaded is None or w.positions._loaded != s.docs[2].pages[0]
    w.tabs.setCurrentWidget(w.pos_tab)
    app.processEvents()
    assert w.positions.table and w.all_grid.rowCount() == 3
    assert w.all_grid.horizontalHeaderItem(0).text() == "Seite"
    w.inputs["Betrag"].setText("262.50")
    w._edited("Betrag")
    w.positions._set_role(4, p_roles_index("Betrag"))
    assert "= Betrag 262.50" in w.lbl_sum.text()
    w.copy_all_positions()
    assert app.clipboard().text().splitlines()[0].startswith("Seite\t")
    # falsche Tabelle verwerfen -> nicht mehr in den Positionen des Dokuments
    w.no_table_here()
    assert w.all_grid.rowCount() == 0 and "ausgeschlossen" in w.lbl_pages.text()
    assert s.positions_for(s.docs[2]) == []
    w.positions.auto()                                  # zurueckholen
    assert s.positions_for(s.docs[2])
    w.close()


def test_position_table_multiline_header_and_rows(tmp_path):
    from app.pdf.tables import page_words, auto_table
    doc = fitz.open()
    p = doc.new_page()
    def row(y, cells):
        for x, t in cells:
            p.insert_text((x, y), t, fontsize=10)
    row(60, [(50, "Muster AG")])
    row(118, [(300, "Anzahl"), (360, "Einzel-"), (450, "Betrag")])
    row(130, [(50, "Pos"), (80, "Bezeichnung"), (300, "Std."), (360, "preis"), (450, "in CHF")])
    row(150, [(50, "1"), (80, "Heizungsservice"), (310, "1"), (360, "180.00"), (450, "180.00")])
    row(162, [(80, "Brennerkontrolle,")])
    row(174, [(80, "Reinigung Kessel"), (300, "inkl. Messung")])
    row(192, [(50, "2"), (80, "Kleinmaterial"), (310, "3"), (365, "12.50"), (455, "37.50")])
    row(210, [(50, "3"), (80, "Fahrspesen"), (310, "1"), (365, "45.00"), (455, "45.00")])
    row(222, [(80, "Pauschale Region")])
    row(245, [(300, "Total CHF"), (450, "262.50")])
    pdf = tmp_path / "m.pdf"
    doc.save(str(pdf))
    t = auto_table(page_words(pdf, 1, use_ocr=False))
    assert t.header == ["Pos", "Bezeichnung", "Anzahl Std.", "Einzelpreis", "Betrag in CHF"]
    assert t.rows == [["1", "Heizungsservice Brennerkontrolle, Reinigung Kessel", "1 inkl. Messung", "180.00", "180.00"],
                      ["2", "Kleinmaterial", "3", "12.50", "37.50"],
                      ["3", "Fahrspesen Pauschale Region", "1", "45.00", "45.00"]]


def test_learn_labels_and_iban(tmp_path, monkeypatch):
    """Nummer/Datum/Betrag: Beschriftung lernen; IBAN -> Lieferant."""
    from app.session import Session
    abl, src = _session_setup(tmp_path, monkeypatch)
    for f in src.glob("*.pdf"):
        f.unlink()
    text = ("Kleinfirma\nHerr\nMarkus Zürcher\nRechnung\nAuftrag 77-1\nKunden-Nr. K-4471\n"
            "Erstellt am 03.12.2026\nLieferung 28.11.2026\nZwischensumme 100.00\nSumme fällig 108.10\n"
            "Zahlbar an IBAN CH93 0076 2011 6238 5295 7")
    make_pdf(src / "a.pdf", [text])
    s = Session(use_ocr=False)
    s.analyze([src / "a.pdf"])
    d = s.docs[0]
    s.set_value(0, "Lieferant", "Swisscom")
    assert d.values["Nummer"] == "K-4471" and d.values["Datum"] == "2026.12.03"
    # dieser Absender: Auftragsnummer, Lieferdatum und Zwischensumme sind gewollt
    s.set_value(0, "Nummer", "77-1")
    s.set_value(0, "Datum", "2026.11.28")
    s.set_value(0, "Betrag", "100.00")
    msgs = s.learn_doc(0)
    assert any("nach 'Auftrag'" in m for m in msgs) and any("nach 'Lieferung'" in m for m in msgs), msgs
    assert any("nach 'Zwischensumme'" in m for m in msgs) and any("IBAN" in m for m in msgs), msgs
    # andere Rechnung desselben Absenders, anderer Name im Kopf, gleiche IBAN und Beschriftungen
    make_pdf(src / "b.pdf", [text.replace("Kleinfirma", "Kleinfirma Service").replace("77-1", "81-4")
                             .replace("28.11.2026", "02.01.2027").replace("100.00", "50.00")])
    s2 = Session(use_ocr=False)
    s2.analyze([src / "b.pdf"])
    v = s2.docs[0].values
    assert v["Lieferant"] == "Swisscom" and v["Nummer"] == "81-4"
    assert v["Datum"] == "2027.01.02" and v["Betrag"] == "50.00"


def test_gui_learn_summary_and_window_memory(tmp_path, monkeypatch):
    app = _qt()
    import time
    from PySide6.QtGui import QGuiApplication
    from PySide6.QtWidgets import QMessageBox
    from app.gui.main import MainWindow
    monkeypatch.setattr(QMessageBox, "question", lambda *a, **k: QMessageBox.StandardButton.Yes)
    abl, src = _session_setup(tmp_path, monkeypatch)
    _table_pdf(src / "Scan 3.pdf")
    w = MainWindow(use_ocr=False)
    w.show()
    w.session.input_dir = src
    w.run(wait=True)
    s = w.session
    # Positionen sind auch auf dem Reiter 'Angaben' sichtbar
    w.table.selectRow(2)
    app.processEvents()
    end = time.time() + 5
    while time.time() < end and w.all_grid.rowCount() == 0:
        app.processEvents()
        time.sleep(0.02)
    assert w.tabs.currentIndex() == 0 and w.all_grid.rowCount() == 3
    # Korrektur lernen, neu erkennen -> kommt von selbst
    assert not w.btn_learn.isEnabled()
    w.inputs["Lieferant"].setCurrentText("Heizung Muster")
    w._edited("Lieferant")
    w.inputs["Leistung"].setCurrentText("Heizungsservice")
    w._edited("Leistung")
    assert w.btn_learn.isEnabled()
    w.learn_corrections()
    assert "Gelernt" in w.log.toPlainText()
    w.reanalyze()
    d = s.docs[2]
    assert d.values["Lieferant"] == "Heizung Muster" and d.values["Leistung"] == "Heizungsservice"
    assert not d.changed()
    # Fenster merken und wiederherstellen; zu gross -> auf den Bildschirm anpassen
    w.resize(w.minimumSizeHint().width(), 600)       # Testbildschirm ist nur 800x800 gross
    w.move(10, 30)
    w.split.setSizes([200, 300, 400])
    app.processEvents()
    sizes = w.split.sizes()
    w.close()
    w2 = MainWindow(use_ocr=False)
    w2.show()
    app.processEvents()
    got = w2.split.sizes()
    assert w2.height() == 600 and got[0] == sizes[0] and got[2] == sizes[2]   # Mitte nimmt den Rest
    avail = QGuiApplication.primaryScreen().availableGeometry()
    w2.resize(avail.width() + 800, avail.height() + 800)
    w2.fit_to_screen()
    assert w2.width() <= max(avail.width(), w2.minimumSizeHint().width()) and w2.height() <= avail.height()
    assert w2.frameGeometry().top() >= avail.top() and w2.frameGeometry().left() >= avail.left()
    w2.close()


def test_gui_continuous_pages(tmp_path, monkeypatch):
    """Vorschau: alle Dokumente als ein Streifen; Scrollen ueber das Ende waehlt das naechste Dokument."""
    app = _qt()
    from PySide6.QtWidgets import QMessageBox
    from app.gui.main import MainWindow
    monkeypatch.setattr(QMessageBox, "question", lambda *a, **k: QMessageBox.StandardButton.Yes)
    abl, src = _session_setup(tmp_path, monkeypatch)
    w = MainWindow(use_ocr=False)
    w.resize(1400, 900)
    w.show()
    w.session.input_dir = src
    w.run(wait=True)
    w.table.selectRow(0)                       # scan 1.pdf: 2 Seiten, dann Scan 2, Scan 10
    app.processEvents()
    v = w.view
    assert len(v.pages) == 4 and len(v.groups) == 3 and w._start == [0, 2, 3] and w.page_index == 0
    assert "Dokument 2" in v.groups[1][1] and "Scan 2.pdf" in v.groups[1][1]
    # Knoepfe: Seite 2 von Dokument 1, dann weiter ins Dokument 2 (Liste folgt)
    w.btn_next.click()
    app.processEvents()
    assert w.current() == 0 and w.page_index == 1 and "Seite 2/2" in w.lbl_page.text()
    w.btn_next.click()
    app.processEvents()
    assert w.current() == 1 and w.page_index == 0 and "Dok. 2" in w.lbl_page.text()
    # Scrollen ganz ans Ende: letztes Dokument ausgewaehlt
    v.verticalScrollBar().setValue(v.verticalScrollBar().maximum())
    app.processEvents()
    assert w.current() == 2
    # Auswahl in der Liste springt in der Vorschau zum Dokument
    w.table.selectRow(0)
    app.processEvents()
    assert v.current == 0 and w.current() == 0
    # Markieren auf Seite 2 liest die Woerter von Seite 2
    w.start_pick("Leistung")
    w._picked(1, (40, 50, 500, 90))
    assert "Bedingungen" in w.session.docs[0].values["Leistung"]
    # zusammenfuehren per Balken-Menue (Dokument 3 an 2) und trennen per Seiten-Menue
    w.merge_doc(2)
    assert len(w.session.docs) == 2 and len(v.groups) == 2 and w._start == [0, 2]
    w.split_at(3)
    assert len(w.session.docs) == 3 and w._start == [0, 2, 3]
    # manuelle Reihenfolge: Scan 10 vor Scan 2, dann Datei wieder nach unten
    w.table.selectRow(2)
    app.processEvents()
    w.move_doc(-1)
    assert [d.parts[0].pdf.name for d in w.session.docs] == ["scan 1.pdf", "Scan 10.pdf", "Scan 2.pdf"]
    assert w.current() == 1 and "Scan 10.pdf" in v.groups[1][1]
    w.move_file(+1)
    assert [d.parts[0].pdf.name for d in w.session.docs] == ["scan 1.pdf", "Scan 2.pdf", "Scan 10.pdf"]
    w.table.selectRow(0)
    app.processEvents()
    w.move_file(+1)                                   # Datei mit 1 Dokument hinter Scan 2
    assert [d.parts[0].pdf.name for d in w.session.docs] == ["Scan 2.pdf", "scan 1.pdf", "Scan 10.pdf"]
    w.close()

def test_positions_row_and_column_corrections(tmp_path):
    app = _qt()
    from app.gui.positions import PositionsPanel
    pdf = tmp_path / "t.pdf"
    _table_pdf(pdf)
    p = PositionsPanel(Settings(), use_ocr=False)
    p.load(pdf, 1, "")
    t = p.table
    assert len(t.rows) == 3 and len(t.header) == 5
    # Zeile teilen, wieder zusammenfuehren, loeschen, einfuegen
    p.split_row(0)
    assert len(p.table.rows) == 4 and p.table.source == "von Hand"
    p.merge_row_up(1)
    assert len(p.table.rows) == 3 and p.table.rows[0][1].startswith("Heizungsservice")
    p.delete_row(2)
    assert [r[1] for r in p.table.rows] == ["Heizungsservice inkl. Brennerkontrolle und Reinigung", "Kleinmaterial"]
    p.insert_row(2)
    p.grid.item(3, 1).setText("Rabatt")
    assert p.table.rows[2][1] == "Rabatt" and "Rabatt" in p.tsv()
    # Spalten: Menge und Preis zusammenfuehren
    p.merge_columns(2)
    assert len(p.table.header) == 4 and p.table.rows[0][2] == "1 180.00"
    # Anker: jede Zeile eine Position -> Umbruchzeile steht einzeln
    p._anchor_chosen(1)
    assert p.table.anchor == -1 and len(p.table.rows) == 4
    p._anchor_chosen(2)                                   # Spalte 1 (Pos) beginnt jede Position
    assert p.table.anchor == 0 and len(p.table.rows) == 3


def test_session_move_file_blocks(tmp_path, monkeypatch):
    from app.session import Session
    abl, src = _session_setup(tmp_path, monkeypatch)
    sbb = "SBB AG\\nRechnung\\nHerr\\nMarkus Zürcher\\nRechnungsnummer: {}\\nRechnungsdatum: 01.12.2026\\nTotal CHF 9.00\\n"
    make_pdf(src / "Scan 2.pdf", [sbb.format("A-1"), "Swisscom AG\\nRechnung\\nHerr\\nMarkus Zürcher\\n"
                                  "Rechnungsnummer: B-2\\nRechnungsdatum: 02.12.2026\\nTotal CHF 5.00\\n"])
    s = Session(use_ocr=False)
    s.analyze(s.collect(src))
    names = lambda: [(d.parts[0].pdf.name, d.parts[0].page_from) for d in s.docs]
    assert names() == [("scan 1.pdf", 1), ("Scan 2.pdf", 1), ("Scan 2.pdf", 2), ("Scan 10.pdf", 1)]
    new = s.move_file(2, -1)                    # ganze Datei 'Scan 2' vor 'scan 1'
    assert names() == [("Scan 2.pdf", 1), ("Scan 2.pdf", 2), ("scan 1.pdf", 1), ("Scan 10.pdf", 1)] and new == 1
    new = s.move_file(0, +1)                    # und wieder hinter 'scan 1'
    assert names()[0] == ("scan 1.pdf", 1) and new == 1
    assert s.move(3, 0) == 0 and names()[0] == ("Scan 10.pdf", 1)


def test_data_export_import(tmp_path, monkeypatch):
    """Datenpaket: alter Rechner -> neuer Rechner, inkl. Sicherung und Pfadpruefung."""
    import zipfile
    from app.cli import main
    old, new = tmp_path / "alt", tmp_path / "neu"
    monkeypatch.setenv("RS_DATA_DIR", str(old))
    abl = tmp_path / "Ablage"
    abl.mkdir()
    assert main(["--profil", "Familie", "--empfaenger", "Markus Zürcher", f"ablage={abl}"]) == 0
    assert main(["--profil", "Familie", "--einstellen", f"eingang={tmp_path / 'gibtsnicht'}"]) == 0
    (old / "gelernt.json").write_text('{"SBB": {"Leistung": [{"wenn": "", "dann": "Halbtax"}]}}', encoding="utf-8")
    (old / "protokolle").mkdir(exist_ok=True)
    (old / "protokolle" / "ablage_1.csv").write_text("x", encoding="utf-8")
    (old / "fehler.log").write_text("alt", encoding="utf-8")
    pkg = tmp_path / "daten.zip"
    assert main(["--daten-export", str(pkg)]) == 0
    names = zipfile.ZipFile(pkg).namelist()
    assert "settings.json" in names and "gelernt.json" in names and "protokolle/ablage_1.csv" in names
    assert "fehler.log" not in names
    # neuer Rechner mit eigenen (anderen) Daten -> werden gesichert
    monkeypatch.setenv("RS_DATA_DIR", str(new))
    new.mkdir()
    (new / "gelernt.json").write_text("{}", encoding="utf-8")
    from app.datenpaket import import_data
    msgs = import_data(pkg)
    assert any("gesichert" in m for m in msgs) and list(tmp_path.glob("neu-sicherung_*.zip"))
    assert any("gibtsnicht" in m for m in msgs)                  # fehlender Eingang wird gemeldet
    assert "Halbtax" in (new / "gelernt.json").read_text(encoding="utf-8")
    st = Settings.load()
    assert st.aktives_profil == "Familie" and st.profile["Familie"]["empfaenger"][0]["ablage"] == str(abl)
    bad = tmp_path / "x.zip"
    zipfile.ZipFile(bad, "w").writestr("a.txt", "x")
    assert main(["--daten-import", str(bad)]) == 2


def test_installer_package(tmp_path, monkeypatch):
    import zipfile
    from app.cli import main
    monkeypatch.setenv("RS_DATA_DIR", str(tmp_path / "data"))
    (tmp_path / "data").mkdir()
    (tmp_path / "data" / "gelernt.json").write_text("{}", encoding="utf-8")
    target = tmp_path / "komplett.zip"
    assert main(["--app-export", str(target)]) == 0
    z = zipfile.ZipFile(target)
    names = z.namelist()
    top = "Rechnungs-Sortierer-Installer/"
    for n in ("Installieren.bat", "LIESMICH.txt", "installer/install.ps1", "installer/uninstall.ps1",
              "programm/requirements.txt", "programm/app/gui/main.py", "programm/app/datenpaket.py",
              "programm/app/installer/install.ps1", "programm/Daten_exportieren.bat"):
        assert top + n in names, n
    data = [n for n in names if n.startswith(top + "rechnungs-sortierer-daten_")]
    assert len(data) == 1                                       # Datenpaket liegt neben Installieren.bat
    assert any("standard_historie" in n for n in names)
    assert not any("__pycache__" in n or "/tests/" in n or n.endswith(".pdf") for n in names)
    ps = z.read(top + "installer/install.ps1")
    assert ps.startswith(b"\xef\xbb\xbf") and b"\r\n" in ps          # Windows PowerShell 5.1: UTF-8 mit BOM
    # ohne Daten
    assert main(["--app-export", str(tmp_path / "ohne.zip"), "--ohne-daten"]) == 0
    assert not [n for n in zipfile.ZipFile(tmp_path / "ohne.zip").namelist() if "daten_" in n]

def test_positions_insert_and_reorder_columns(tmp_path, monkeypatch):
    app = _qt()
    monkeypatch.setenv("RS_DATA_DIR", str(tmp_path / "data"))
    from app.gui.positions import PositionsPanel
    from app.pdf.tables import load_templates, page_words, table_for
    pdf = tmp_path / "t.pdf"
    _table_pdf(pdf)
    p = PositionsPanel(Settings(), use_ocr=False)
    p.load(pdf, 1, "Heizung Muster")
    # Spalte einfuegen (zwischen Bezeichnung und Menge), Wert eintragen
    p.insert_column(2, "Kostenstelle")
    t = p.table
    assert t.output_header()[:3] == ["Pos", "Bezeichnung", "Kostenstelle"] and t.manual_columns() == [5]
    p.grid.item(1, 2).setText("Haus")
    assert t.rows[0][5] == "Haus" and p.tsv().splitlines()[1].split("\t")[2] == "Haus"
    # Drag & Drop: Betrag (Anzeige 5) ganz nach vorne
    hh = p.grid.horizontalHeader()
    hh.moveSection(5, 0)
    assert p.table.output_header()[0] == "Betrag" and hh.visualIndex(0) == 0     # Raster neu aufgebaut
    assert p.tsv().splitlines()[1].split("\t")[:2] == ["180.00", "1"]
    # Spaltengrenzen aendern: eingefuegte Spalte (inkl. Wert) und Reihenfolge bleiben
    p.set_bounds(list(p.table.bounds))
    assert p.table.output_header()[0] == "Betrag" and "Kostenstelle" in p.table.output_header()
    assert p.table.rows[0][p.table.header.index("Kostenstelle")] == "Haus"
    # Vorlage merken -> naechste Rechnung hat dieselbe Spalte (leer) und Reihenfolge
    p.save()
    tpl = load_templates()["Heizung Muster"]
    assert tpl["zusatzspalten"] == ["Kostenstelle"] and tpl["reihenfolge"][0] == 4
    t2 = table_for(page_words(pdf, 1, use_ocr=False), "Heizung Muster")
    assert t2.output_header()[0] == "Betrag" and "Kostenstelle" in t2.output_header()
    # eingefuegte Spalte wieder loeschen
    k = p.table.header.index("Kostenstelle")
    p.delete_column(k)
    assert "Kostenstelle" not in p.table.header and p.table.output_header()[0] == "Betrag"


def test_profiles_dialog(tmp_path, monkeypatch):
    app = _qt()
    from PySide6.QtWidgets import QMessageBox
    from app.cli import main
    from app.gui.profiles_dialog import ProfilesDialog
    from app.profiles import load_profiles
    monkeypatch.setenv("RS_DATA_DIR", str(tmp_path / "data"))
    monkeypatch.setattr(QMessageBox, "question", lambda *a, **k: QMessageBox.StandardButton.Yes)
    abl = tmp_path / "Ablage"
    abl.mkdir()
    assert main(["--profil", "Familie", "--empfaenger", "Markus Zürcher", f"ablage={abl}"]) == 0
    d = ProfilesDialog()
    assert d.active == "" and d.current_profile().name == "Familie"      # kein Standard: zuletzt verwendetes
    # Profil-Angaben und Empfaenger aendern
    d.ed_in.setText(str(tmp_path / "Scans"))
    d.ed_in.editingFinished.emit()
    d.ed_addr.setPlainText("Baumgartenweg 1, 5300 Turgi\nBrühlstrasse 17, 5412 Gebenstorf")
    d.ed_names.setPlainText("M. Zürcher")
    d.new_recipient()
    d.ed_rname.setText("Anna Zürcher")
    d.ed_rname.editingFinished.emit()
    d.ed_rabl.setText(str(tmp_path / "Anna"))
    d.ed_rabl.editingFinished.emit()
    d.move_recipient(-1)                                  # Anna zuerst
    # neues Profil, kopieren, umbenennen, loeschen, aktiv setzen
    d.new_profile("Firma")
    d.ed_rname.setText("Muster GmbH")
    d.ed_rname.editingFinished.emit()
    d.ed_rabl.setText(str(abl))
    d.ed_rabl.editingFinished.emit()
    d.copy_profile("Firma alt")
    d.rename_profile("Firma 2020")
    assert set(d.profiles) == {"Familie", "Firma", "Firma 2020"}
    d.delete_profile(confirm=False)
    assert set(d.profiles) == {"Familie", "Firma"}
    d.lst_prof.setCurrentRow(1)                           # Firma
    d.set_active()
    # Fehler: Empfaenger ohne Namen -> nicht speichern
    d.new_recipient()
    errors, missing = d.problems()
    assert errors and any("Namen" in e for e in errors)
    d.delete_recipient()
    errors, missing = d.problems()
    assert not errors and tmp_path / "Anna" in missing and tmp_path / "Scans" in missing
    d.accept()                                            # fehlende Ordner werden angelegt
    assert (tmp_path / "Anna").is_dir() and (tmp_path / "Scans").is_dir()
    st = Settings.load()
    prof = load_profiles(st)
    assert st.start_profil == "Firma" and st.aktives_profil == "Firma" and set(prof) == {"Familie", "Firma"}
    fam = prof["Familie"]
    assert fam.eingang == str(tmp_path / "Scans") and [r.name for r in fam.empfaenger] == ["Anna Zürcher", "Markus Zürcher"]
    markus = fam.empfaenger[1]
    assert markus.adressen == ["Baumgartenweg 1, 5300 Turgi", "Brühlstrasse 17, 5412 Gebenstorf"]
    assert markus.namen == ["M. Zürcher"] and prof["Firma"].empfaenger[0].name == "Muster GmbH"


def test_gui_export_app_and_profiles_reload(tmp_path, monkeypatch):
    app = _qt()
    import zipfile
    from PySide6.QtWidgets import QFileDialog, QMessageBox
    from app.gui.main import MainWindow
    monkeypatch.setattr(QMessageBox, "question", lambda *a, **k: QMessageBox.StandardButton.Yes)
    monkeypatch.setattr(QMessageBox, "information", lambda *a, **k: None)
    abl, src = _session_setup(tmp_path, monkeypatch)
    target = tmp_path / "app.zip"
    monkeypatch.setattr(QFileDialog, "getSaveFileName", lambda *a, **k: (str(target), ""))
    w = MainWindow(use_ocr=False)
    w.session.input_dir = src
    w.run(wait=True)
    w.export_app()
    names = zipfile.ZipFile(target).namelist()
    assert any(n.endswith("Installieren.bat") for n in names) and any("rechnungs-sortierer-daten_" in n for n in names)
    # Profile neu laden: Liste und Korrekturen bleiben
    w.session.set_value(0, "Leistung", "Test")
    w._reload_session("P")
    assert len(w.session.docs) == 3 and w.session.docs[0].values["Leistung"] == "Test"
    w.close()


def test_session_split_robust_and_undo_all_actions(tmp_path, monkeypatch):
    from app.session import Session
    from app.settings import data_dir
    abl, src = _session_setup(tmp_path, monkeypatch)
    s = Session(use_ocr=False)
    s.analyze(s.collect(src))
    labels = lambda: [d.label for d in s.docs]
    start = labels()
    # Trennen, obwohl die Seiten nicht mehr im Speicher sind (z. B. nach Profilwechsel) -> liest neu
    s.pages.clear()
    s.split(0, 1)
    assert labels() == ["scan 1.pdf S.1", "scan 1.pdf S.2", "Scan 2.pdf S.1", "Scan 10.pdf S.1"]
    # Rueckgaengig Schritt fuer Schritt
    s2 = Session(use_ocr=False)
    s2.analyze(s2.collect(src))
    s2.set_value(1, "Leistung", "Halbtax")
    s2.set_checked(1, True)
    s2.move(2, 0)
    s2.merge_with_previous(1)
    g = data_dir() / "gelernt.json"
    before = g.read_text(encoding="utf-8") if g.exists() else None     # Abhaken hat schon gelernt
    s2.learn_doc(0)
    assert g.exists()
    assert s2.undo_label() == "Korrekturen lernen"
    s2.undo()
    assert (g.read_text(encoding="utf-8") if g.exists() else None) == before    # Stand davor
    s2.undo()                                                  # Zusammenfuehren
    assert len(s2.docs) == 3
    s2.undo()                                                  # Verschieben
    assert [d.parts[0].pdf.name for d in s2.docs] == ["scan 1.pdf", "Scan 2.pdf", "Scan 10.pdf"]
    s2.undo()                                                  # Abhaken
    assert not s2.docs[1].checked and s2.docs[1].values["Leistung"] == "Halbtax"
    s2.undo()                                                  # Wert
    assert s2.docs[1].values["Leistung"] == "Halbtax-Abo" and not s2.undo_stack
    # Ablegen und rueckgaengig ueber denselben Stapel
    s2.set_checked(0, True)
    s2.file()
    assert s2.docs[0].status == "abgelegt" and s2.undo_label() == "Ablegen"
    path = s2.docs[0].path
    s2.undo()
    assert not path.exists() and s2.docs[0].status == "offen" and s2.docs[0].checked
    assert len(list(src.glob("*.pdf"))) == 3


def test_split_failure_keeps_state(tmp_path, monkeypatch):
    from app.session import Session
    abl, src = _session_setup(tmp_path, monkeypatch)
    s = Session(use_ocr=False)
    s.analyze(s.collect(src))
    before = [d.label for d in s.docs]
    def boom(parts):
        raise RuntimeError("kaputt")
    monkeypatch.setattr(s, "_analyze_parts", boom)
    with pytest.raises(RuntimeError):
        s.split(0, 1)
    assert [d.label for d in s.docs] == before and not s.undo_stack


def test_network_files_are_read_from_local_copy(tmp_path, monkeypatch):
    from app.session import Session
    abl, src = _session_setup(tmp_path, monkeypatch)
    monkeypatch.setenv("RS_NETZ_TEST", str(src))               # Eingang gilt als Netzlaufwerk
    s = Session(use_ocr=False)
    pdfs = s.collect(src)
    s.analyze(pdfs)
    local = s.local_path(pdfs[1])
    assert local != pdfs[1] and local.exists() and "cache" in str(local)
    assert s.words_for(pdfs[1], 1)                             # liest die Kopie
    s.set_checked(1, True)
    s.file()
    d = s.docs[1]
    assert d.status == "abgelegt"
    import csv as _csv
    rows = list(_csv.DictReader(open(s.last_protocol, encoding="utf-8-sig"), delimiter=";"))
    assert any(r["Quelle"] == str(pdfs[1]) for r in rows)      # Protokoll nennt das Original
    assert not pdfs[1].exists()                                # Original archiviert (nicht die Kopie)


def test_gui_page_progress_errors_and_undo(tmp_path, monkeypatch):
    app = _qt()
    from PySide6.QtWidgets import QMessageBox
    from app.gui.main import AnalyzeThread, MainWindow
    monkeypatch.setattr(QMessageBox, "question", lambda *a, **k: QMessageBox.StandardButton.Yes)
    warnings = []
    monkeypatch.setattr(QMessageBox, "warning", lambda *a, **k: warnings.append(a[2]))
    abl, src = _session_setup(tmp_path, monkeypatch)
    w = MainWindow(use_ocr=False)
    w.session.input_dir = src
    # Fortschritt je Seite: 'Seite x von y aus Datei k von n'
    th = AnalyzeThread(w.session, w.session.collect(src))
    seen = []
    th.pageProgress.connect(lambda *a: seen.append(a))
    th.run()
    texts = [f"Seite {a[0]} von {a[1]} aus Datei {a[2]} von {a[3]}" for a in seen]
    assert "Seite 1 von 2 aus Datei 1 von 3" in texts and "Seite 2 von 2 aus Datei 1 von 3" in texts
    assert "Seite 1 von 1 aus Datei 3 von 3" in texts and seen[-1][4] == seen[-1][5] == 4
    w.run(wait=True)
    assert "Datei" in w.lbl_progress.text() or not w.lbl_progress.isVisible()
    # Fehler beim Ablegen: Ablage verschwunden -> Meldung mit Ordner und Hinweis
    import shutil
    shutil.rmtree(abl)
    w.session.set_checked(1, True)
    w.file_checked()
    assert warnings and "Profile verwalten" in warnings[0] and str(abl) in warnings[0]
    # Rueckgaengig in der Oberflaeche: Haken, dann Wert
    w.table.selectRow(2)
    w.inputs["Leistung"].setCurrentText("Halbtax")
    w._edited("Leistung")
    assert "Leistung ändern" in w.act_undo.toolTip()
    w.undo()
    assert w.session.docs[2].values["Leistung"] == "Halbtax-Abo"
    # Positionen bearbeiten -> rueckgaengig
    w.close()


def test_gui_positions_undo(tmp_path, monkeypatch):
    app = _qt()
    from PySide6.QtWidgets import QMessageBox
    from app.gui.main import MainWindow
    monkeypatch.setattr(QMessageBox, "question", lambda *a, **k: QMessageBox.StandardButton.Yes)
    abl, src = _session_setup(tmp_path, monkeypatch)
    _table_pdf(src / "Scan 3.pdf")
    w = MainWindow(use_ocr=False)
    w.session.input_dir = src
    w.run(wait=True)
    w.table.selectRow(2)
    app.processEvents()
    w.tabs.setCurrentWidget(w.pos_tab)
    app.processEvents()
    p = w.positions
    assert len(p.table.rows) == 3
    p.delete_row(0)
    assert len(p.table.rows) == 2 and "Zeile löschen" in w.act_undo.toolTip()
    # anderes Dokument und zurueck: bearbeitete Tabelle bleibt
    w.table.selectRow(1)
    app.processEvents()
    w.table.selectRow(2)
    app.processEvents()
    assert len(w.positions.table.rows) == 2
    w.undo()
    assert len(w.positions.table.rows) == 3
    w.close()


def test_gui_new_files_in_input(tmp_path, monkeypatch):
    app = _qt()
    import os
    import time
    from PySide6.QtWidgets import QMessageBox
    from app.gui.main import MainWindow
    monkeypatch.setattr(QMessageBox, "question", lambda *a, **k: QMessageBox.StandardButton.Yes)
    abl, src = _session_setup(tmp_path, monkeypatch)
    w = MainWindow(use_ocr=False)
    w.session.input_dir = src
    w.run(wait=True)
    w.table.selectRow(2)                                  # Scan 10 ausgewaehlt
    app.processEvents()
    w.session.set_value(0, "Leistung", "von Hand")        # Korrektur bleibt beim Dazunehmen
    sbb = ("SBB AG\nRechnung\nHerr\nMarkus Zürcher\nRechnungsnummer: {}\nRechnungsdatum: 01.12.2026\n"
           "Total CHF 9.00\n")
    make_pdf(src / "Scan 3.pdf", [sbb.format("2026-003")])
    old = time.time() - 10
    os.utime(src / "Scan 3.pdf", (old, old))              # fertig geschrieben
    # ohne Automatik: nur angezeigt
    w.chk_auto.setChecked(False)
    w.check_new(wait=True)
    assert "(1)" in w.act_new.text() and len(w.session.docs) == 3
    # Knopf: wird erkannt und nach Namen eingereiht, Auswahl bleibt bei Scan 10
    w.check_new(force=True, wait=True)
    w.thread.wait()
    app.processEvents()
    names = [d.parts[0].pdf.name for d in w.session.docs]
    assert names == ["scan 1.pdf", "Scan 2.pdf", "Scan 3.pdf", "Scan 10.pdf"]
    assert w.session.docs[0].values["Leistung"] == "von Hand"
    assert w.session.docs[w.current()].parts[0].pdf.name == "Scan 10.pdf"
    # automatisch: Datei, die noch geschrieben wird, wartet; danach wird sie erkannt
    w.chk_auto.setChecked(True)
    make_pdf(src / "Scan 4.pdf", [sbb.format("2026-004")])
    files, busy = w.new_files()
    assert not files and busy
    os.utime(src / "Scan 4.pdf", (old, old))
    w.check_new(wait=True)
    w.thread.wait()
    app.processEvents()
    assert [d.parts[0].pdf.name for d in w.session.docs][3] == "Scan 4.pdf"
    assert Settings.load().neue_automatisch is True
    w.close()


def test_private_use_font_text_is_decoded(tmp_path):
    """Bank-/Rechnungs-PDF/A, deren Text nur aus 'privaten' Zeichen besteht (U+E000 + Zeichen)."""
    from app.pdf.reader import decode_pua, unreadable_share
    enc = "".join(chr(0xE000 + ord(c)) for c in "Sunrise GmbH Rechnungsnummer 1664630880")
    assert decode_pua(enc) == "Sunrise GmbH Rechnungsnummer 1664630880"
    assert unreadable_share(enc) == 1.0 and unreadable_share(decode_pua(enc)) == 0.0
    assert unreadable_share("\ue900\ue901\ue902 ab") > 0.3          # nicht entschluesselbar -> Texterkennung
    # echtes PDF wie die Sunrise-Rechnung aus dem E-Banking: Erkennung wie bei normalem Text
    import sys
    sys.path.insert(0, str(Path(__file__).parent))
    from pua_pdf import make_pua_pdf
    from app.pdf.reader import read_pdf
    from app.pdf.tables import page_words
    pdf = tmp_path / "bank.pdf"
    make_pua_pdf(pdf, ["Sunrise GmbH", "Herr", "Markus Zuercher", "Rechnungsnummer  1664630880",
                       "Rechnungsdatum  04.12.2026", "Rechnungsbetrag  56.45"])
    import pymupdf
    assert "\ue053" in pymupdf.open(str(pdf))[0].get_text()           # so liest es jedes Programm heraus
    text = read_pdf(pdf, use_ocr=False)[0].text
    assert "Rechnungsnummer 1664630880" in text and "Sunrise GmbH" in text
    words = [w.text for w in page_words(pdf, 1, use_ocr=False)]
    assert "1664630880" in words and "Sunrise" in words                # Woerter fuer Positionen/Markieren


def test_gui_scans_on_profile_switch_and_new_input(tmp_path, monkeypatch):
    app = _qt()
    import time
    from PySide6.QtWidgets import QMessageBox
    from app.cli import main
    from app.gui.main import MainWindow
    monkeypatch.setattr(QMessageBox, "question", lambda *a, **k: QMessageBox.StandardButton.Yes)
    abl, src = _session_setup(tmp_path, monkeypatch)            # Profil P, Eingang src (3 Dateien)
    other = tmp_path / "Eingang Firma"
    other.mkdir()
    make_pdf(other / "f1.pdf", ["SBB AG\nRechnung\nHerr\nMarkus Zürcher\nRechnungsnummer: F-1\nTotal CHF 1.00"])
    assert main(["--profil", "P", "--einstellen", f"eingang={src}"]) == 0
    assert main(["--profil", "Firma", "--empfaenger", "Markus Zürcher", f"ablage={abl}"]) == 0
    assert main(["--profil", "Firma", "--einstellen", f"eingang={other}"]) == 0

    def wait_done(n=1):
        """bis alle Laeufe fertig sind (Windows-Runner sind langsam: Lesen und Erkennen laufen nacheinander
        in mehreren Durchgaengen; ein einzelnes thread.wait() reicht dort nicht)"""
        end = time.time() + 60
        while time.time() < end:
            app.processEvents()
            busy = bool(w.thread and w.thread.isRunning()) or bool(getattr(w, "_startup", None)
                                                                   and w._startup.isRunning())
            if not busy and len(w.session.docs) >= n:
                break
            time.sleep(0.05)
        for _ in range(5):
            app.processEvents()
    w = MainWindow(use_ocr=False)
    w.show()
    w.run(wait=True)
    assert len(w.session.docs) == 3
    # Profil wechseln -> Eingang des neuen Profils wird ohne Klick gelesen
    w.cb_profile.setCurrentText("Firma")
    w._profile_changed()
    wait_done()
    assert [d.parts[0].pdf.name for d in w.session.docs] == ["f1.pdf"]
    # Eingangsordner aendern -> sofort gelesen
    w.set_input(src)
    wait_done(3)
    assert len(w.session.docs) == 3 and w.session.input_dir == src
    w.close()


def test_frozen_export_package(tmp_path, monkeypatch):
    """Fertiges Programm (PyInstaller/Nuitka): Export verpackt den Programmordner, Installer ohne Python."""
    import zipfile
    from app import bundle, settings as st_mod
    monkeypatch.setenv("RS_DATA_DIR", str(tmp_path / "data"))
    prog = tmp_path / "Rechnungs-Sortierer"
    (prog / "_internal" / "app").mkdir(parents=True)
    (prog / "Rechnungs-Sortierer.exe").write_bytes(b"MZ")
    (prog / "rs.exe").write_bytes(b"MZ")
    (prog / "tesseract").mkdir()
    (prog / "tesseract" / "tesseract.exe").write_bytes(b"MZ")
    monkeypatch.setattr(st_mod, "is_frozen", lambda: True)
    monkeypatch.setattr(st_mod, "program_dir", lambda: prog)
    out = bundle.build(tmp_path / "x.zip", with_data=True)
    names = zipfile.ZipFile(out).namelist()
    top = "Rechnungs-Sortierer-Installer/"
    for n in ("Installieren.bat", "installer/install_fertig.ps1", "installer/uninstall.ps1",
              "programm/Rechnungs-Sortierer.exe", "programm/rs.exe", "programm/tesseract/tesseract.exe"):
        assert top + n in names, n
    assert any("rechnungs-sortierer-daten_" in n for n in names)
    assert not any(n.endswith(".py") for n in names)                 # kein Python-Quellcode noetig
    bat = zipfile.ZipFile(out).read(top + "Installieren.bat").decode()
    assert "install_fertig.ps1" in bat
    # mitgelieferte Texterkennung wird bevorzugt
    assert st_mod.find_tesseract() == str(prog / "tesseract" / "tesseract.exe")


def test_packaging_files_present():
    from pathlib import Path as _P
    root = _P(__file__).resolve().parent.parent
    spec = (root / "packaging" / "rechnungs_sortierer.spec").read_text(encoding="utf-8")
    assert "standard_historie" in spec and 'name="rs"' in spec and "console=False" in spec
    iss = (root / "packaging" / "setup.iss").read_text(encoding="utf-8")
    assert "PrivilegesRequired=lowest" in iss and "--daten-import" in iss
    assert (root / "app" / "installer" / "install_fertig.ps1").read_bytes().startswith(b"\xef\xbb\xbf")


def test_gui_profile_switch_during_long_scan(tmp_path, monkeypatch):
    """Profilwechsel, waehrend eine lange Datei (viele Seiten OCR) gelesen wird: neuer Eingang wird trotzdem
    gleich erkannt (frueher wartete der alte Lauf bis zum Dateiende und blockierte das neue Erkennen)."""
    app = _qt()
    import time
    from PySide6.QtWidgets import QMessageBox
    from app import session as sess_mod
    from app.cli import main
    from app.gui.main import VERSION, MainWindow
    monkeypatch.setattr(QMessageBox, "question", lambda *a, **k: QMessageBox.StandardButton.Yes)
    abl, src = _session_setup(tmp_path, monkeypatch)
    other = tmp_path / "Eingang Firma"
    other.mkdir()
    make_pdf(other / "f1.pdf", ["SBB AG\nRechnung\nHerr\nMarkus Zürcher\nRechnungsnummer: F-1\nTotal CHF 1.00"])
    assert main(["--profil", "P", "--einstellen", f"eingang={src}"]) == 0
    assert main(["--profil", "Firma", "--empfaenger", "Markus Zürcher", f"ablage={abl}"]) == 0
    assert main(["--profil", "Firma", "--einstellen", f"eingang={other}"]) == 0
    real = sess_mod.read_pdf

    def slow(path, settings=None, use_ocr=True, progress=None):
        if Path(path).parent == src:                  # Eingang von P: jede Seite dauert (wie OCR)
            for i in range(300):                     # 30 s je Datei
                if progress:
                    progress(i, 300)
                time.sleep(0.1)
        return real(path, settings, use_ocr=use_ocr, progress=progress)
    monkeypatch.setattr(sess_mod, "read_pdf", slow)
    w = MainWindow(profile="P", use_ocr=False)
    w.show()
    assert VERSION in w.windowTitle() and VERSION in w.lbl_version.text() and VERSION in w.about_text()
    w.run()
    time.sleep(0.4)
    app.processEvents()
    assert w.thread.isRunning()
    t0 = time.time()
    w.cb_profile.setCurrentText("Firma")
    w.cb_profile.activated.emit(w.cb_profile.currentIndex())
    end = time.time() + 10
    while time.time() < end and not w.session.docs:
        app.processEvents()
        time.sleep(0.05)
    assert w.session.profile.name == "Firma"
    assert [d.parts[0].pdf.name for d in w.session.docs] == ["f1.pdf"]
    assert time.time() - t0 < 5                       # nicht erst nach 300 Seiten
    # Eingang waehrend eines laufenden Erkennens aendern: neuer Ordner wird gelesen
    w.set_input(src)
    time.sleep(0.3)
    app.processEvents()
    w.set_input(other)
    end = time.time() + 10
    while time.time() < end and (w.thread is None or w.thread.isRunning() or not w.session.docs):
        app.processEvents()
        time.sleep(0.05)
    assert w.session.input_dir == other and [d.parts[0].pdf.name for d in w.session.docs] == ["f1.pdf"]
    w.close()


def test_snap_column_line_to_gap():
    from app.pdf.tables import Word, snap_to_gap
    words = [Word(100, 10, 160, 20, "MwSt.-Satz"), Word(175, 10, 230, 20, "Betrag"),
             Word(120, 30, 150, 40, "8.1"), Word(152, 30, 158, 40, "%"), Word(190, 30, 230, 40, "56.45")]
    area = (90, 5, 240, 45)
    x = snap_to_gap(words, area, 156)            # mitten durch '%' und 'MwSt.-Satz'
    assert 160 < x < 175
    assert snap_to_gap(words, area, 168) == 168   # schon in der Luecke
    assert snap_to_gap(words, area, 200, max_shift=3) == 200   # zu weit weg: bleibt


def test_profile_name_templates(tmp_path, monkeypatch):
    """Namensschema im Profil: Standard, abweichend je Dokumenttyp, leere Felder fallen weg."""
    from app.cli import main
    from app.profiles import load_profiles, save_profile
    from app.session import Session
    from app.storage.naming import build_values, make_target, profile_template, render
    assert render("{Lieferant}_{Leistungsdatum}_{Nummer}", {"Lieferant": "SBB", "Nummer": "7"}) == "SBB_7"
    assert render("{Datum} ({Leistung})", {"Datum": "2026.12.01"}) == "2026.12.01"
    pn = ("{Lieferant}_{Datum}", {"kontoauszug": "{Lieferant}_{Jahr}-{Monat}", "Brief": ""})
    assert profile_template(pn, "Kontoauszug") == "{Lieferant}_{Jahr}-{Monat}"   # Gross/klein egal
    assert profile_template(pn, "Brief") == "{Lieferant}_{Datum}"                # leer -> Standard
    assert profile_template(None, "Rechnung") == ""
    st = Settings()
    st.profil_namen = pn
    v = build_values(supplier="UBS", doctype="Kontoauszug", number="", date_iso="2026-11-30",
                     date_display="2026.11.30", recipient="Anna")
    assert make_target(v, st, doctype="Kontoauszug").filename == "UBS_2026-11.pdf"
    assert make_target(v, st, doctype="Rechnung").filename == "UBS_2026.11.30.pdf"
    st.profil_namen = ("{Empfaenger}_{Lieferant}_{Nummer}", {})
    assert make_target(v, st, doctype="Rechnung").filename == "Anna_UBS.pdf"
    # im Profil gespeichert und in der Sitzung angewandt
    abl, src = _session_setup(tmp_path, monkeypatch)
    st = Settings.load()
    p = load_profiles(st)["P"]
    p.name_vorlage = "{Lieferant}_{Nummer}_{Leistungsdatum}"
    p.name_typen = {"Rechnung": "R_{Nummer}_{Datum}"}
    save_profile(st, p)
    st.save()
    assert load_profiles(Settings.load())["P"].name_typen == {"Rechnung": "R_{Nummer}_{Datum}"}
    s = Session(profile="P", use_ocr=False)
    s.analyze(s.collect(src))
    d = s.docs[1]
    assert d.values["Typ"] == "Rechnung" and d.target.filename == "R_2026-002_2026.12.01.pdf"
    s.set_value(1, "Typ", "Brief")                               # anderer Typ: Standard des Profils
    assert s.docs[1].target.filename == "SBB_2026-002.pdf"
    # Kommandozeile nutzt dieselben Vorlagen
    assert main(["--profil", "P", str(src / "Scan 2.pdf")]) == 0


def test_profiles_dialog_names_and_start_profile(tmp_path, monkeypatch):
    app = _qt()
    from PySide6.QtWidgets import QInputDialog, QMessageBox
    from app.cli import main
    from app.gui.profiles_dialog import LAST, ProfilesDialog
    from app.profiles import load_profiles, remember_last_profile, startup_profile
    monkeypatch.setenv("RS_DATA_DIR", str(tmp_path / "data"))
    monkeypatch.setattr(QMessageBox, "question", lambda *a, **k: QMessageBox.StandardButton.Yes)
    abl = tmp_path / "Ablage"
    abl.mkdir()
    for n in ("Familie", "Firma"):
        assert main(["--profil", n, "--empfaenger", "Markus Zürcher", f"ablage={abl}"]) == 0
    # ohne Standard: zuletzt verwendetes
    remember_last_profile("Firma")
    st = Settings.load()
    assert startup_profile(st) == "Firma" and st.aktives_profil == "Firma" and st.start_profil == ""
    d = ProfilesDialog()
    assert d.cb_start.currentText() == LAST and d.current_profile().name == "Firma"
    # Dateinamen: Standard + abweichend fuer Kontoauszug
    d.ed_name.setText("{Lieferant}")
    d.insert_field("Datum")
    assert d.ed_name.text() == "{Lieferant}_{Datum}"
    assert "Swisscom_2026.12.04.pdf" in d.lbl_example.text()
    monkeypatch.setattr(QInputDialog, "getItem", lambda *a, **k: ("Kontoauszug", True))
    d.add_type_template()
    d.tbl_types.item(0, 1).setText("{Lieferant}_{Jahr}-{Monat}")
    d.tbl_types.setCurrentCell(0, 1)
    assert "Kontoauszug: Swisscom_2026-12.pdf" in d.lbl_example.text()
    # Standardprofil festlegen
    d.lst_prof.setCurrentRow(0)                              # Familie
    d.set_active()
    assert d.active == "Familie" and d.cb_start.currentText() == "Familie"
    d.accept()
    st = Settings.load()
    prof = load_profiles(st)
    assert prof["Firma"].name_vorlage == "{Lieferant}_{Datum}"
    assert prof["Firma"].name_typen == {"Kontoauszug": "{Lieferant}_{Jahr}-{Monat}"}
    assert st.start_profil == "Familie" and st.aktives_profil == "Familie"
    remember_last_profile("Firma")                            # Standard gilt trotzdem
    assert startup_profile(Settings.load()) == "Familie" and Settings.load().aktives_profil == "Familie"
    # Standard wieder aufheben (Auswahl 'zuletzt verwendet')
    d = ProfilesDialog()
    d.cb_start.setCurrentIndex(0)
    d._start_chosen()
    d.accept()
    assert Settings.load().start_profil == "" and startup_profile(Settings.load()) == "Firma"


def test_gui_starts_with_last_or_standard_profile(tmp_path, monkeypatch):
    app = _qt()
    from app.cli import main
    from app.gui.main import MainWindow
    abl, src = _session_setup(tmp_path, monkeypatch)
    assert main(["--profil", "Firma", "--empfaenger", "Markus Zürcher", f"ablage={abl}"]) == 0
    w = MainWindow(profile="Firma", use_ocr=False)
    w.close()
    w = MainWindow(use_ocr=False)
    assert w.session.profile.name == "Firma"                  # zuletzt verwendet
    w.close()
    st = Settings.load()
    st.start_profil = "P"
    st.save()
    w = MainWindow(use_ocr=False)
    assert w.session.profile.name == "P"                      # festes Standardprofil
    w.close()


def test_list_saved_and_restored_without_rereading(tmp_path, monkeypatch):
    """Erkannte Liste wird beim Schliessen gespeichert; beim Oeffnen nur neue/geaenderte Dateien erkennen."""
    app = _qt()
    import time
    from PySide6.QtWidgets import QMessageBox
    from app import session as sess_mod
    from app.gui.main import MainWindow
    from app.pdf.tables import Table
    monkeypatch.setattr(QMessageBox, "question", lambda *a, **k: QMessageBox.StandardButton.Yes)
    abl, src = _session_setup(tmp_path, monkeypatch)
    from app.cli import main
    assert main(["--profil", "P", "--einstellen", f"eingang={src}"]) == 0
    reads = []
    real = sess_mod.read_pdf
    monkeypatch.setattr(sess_mod, "read_pdf", lambda p, *a, **k: reads.append(Path(p).name) or real(p, *a, **k))
    w = MainWindow(profile="P", use_ocr=False)
    w.run(wait=True)
    assert len(w.session.docs) == 3 and len(reads) == 3
    s = w.session
    s.set_value(0, "Leistung", "Halbtax korrigiert")
    s.set_checked(1, True)
    s.move(2, 0)                                              # eigene Reihenfolge
    s.docs[1].tables[(s.docs[1].parts[0].pdf, 1)] = Table((10, 20, 300, 400), [100.0], ["A", "B"], [["1", "2"]])
    order = [d.label for d in s.docs]
    w._closing_asked = True                                   # ohne Ablegen-Rueckfrage (eigener Test)
    w.close()                                                 # speichert
    assert (Settings.load().path().parent / "sitzungen" / "P.json").exists()
    # neue Datei kommt dazu, eine verschwindet
    make_pdf(src / "Scan 3.pdf", ["SBB AG\nRechnung\nHerr\nMarkus Zürcher\nRechnungsnummer: 2026-003\n"
                                  "Rechnungsdatum: 01.12.2026\nTotal CHF 9.00\n"])
    time.sleep(0.05)
    reads.clear()
    w = MainWindow(profile="P", use_ocr=False)
    w.show()
    w.autostart()
    end = time.time() + 10
    while time.time() < end and (len(w.session.docs) < 4 or (w.thread and w.thread.isRunning())):
        app.processEvents()
        time.sleep(0.05)
    app.processEvents()
    s = w.session
    assert reads == ["Scan 3.pdf"]                              # nur die neue Datei gelesen
    labels = [d.label for d in s.docs]
    assert set(order) < set(labels) and "Scan 3.pdf S.1" in labels
    assert [l for l in labels if l in order] == order          # Reihenfolge blieb
    d0 = next(d for d in s.docs if d.label == order[1])
    assert d0.values["Leistung"] == "Halbtax korrigiert" and d0.detected["Leistung"] != "Halbtax korrigiert"
    assert next(d for d in s.docs if d.label == order[2]).checked
    tabd = next(d for d in s.docs if d.tables)
    assert list(tabd.tables.values())[0][0].rows == [["1", "2"]]
    # Vorschlaege/XML: Erkennungsergebnis wird erst bei Bedarf berechnet (aus dem Seiten-Zwischenspeicher)
    assert d0.row.get("supplier") is not None and reads == ["Scan 3.pdf"]
    w.close()
    # Datei geaendert -> nur diese neu
    make_pdf(src / "Scan 2.pdf", ["SBB AG\nRechnung\nHerr\nMarkus Zürcher\nRechnungsnummer: 2026-222\n"
                                  "Rechnungsdatum: 01.12.2026\nTotal CHF 9.00\n"])
    reads.clear()
    w = MainWindow(profile="P", use_ocr=False)
    w.autostart()
    end = time.time() + 10
    while time.time() < end and (len(w.session.docs) < 4 or (w.thread and w.thread.isRunning())):
        app.processEvents()
        time.sleep(0.05)
    assert reads == ["Scan 2.pdf"] and any(d.values["Nummer"] == "2026-222" for d in w.session.docs)
    # 'Erkennen' liest alles neu, aber ohne Texterkennung (Seiten-Zwischenspeicher)
    reads.clear()
    w.run(wait=True)
    assert reads == [] and len(w.session.docs) == 4
    w.close()


def test_filed_pdf_is_searchable(tmp_path, monkeypatch):
    """Abgelegte PDFs enthalten lesbaren Text: Bank-PDF/A (private Zeichen) und Scans (OCR-Textebene)."""
    import sys
    import pymupdf
    sys.path.insert(0, str(Path(__file__).parent))
    from pua_pdf import make_pua_pdf
    from app.pdf.tables import Word
    from app.pdf.textlayer import fix_cmap, make_searchable
    from app.storage.writer import Writer
    monkeypatch.setenv("RS_DATA_DIR", str(tmp_path / "data"))
    assert fix_cmap("beginbfchar <20> <E020>\n<41> <F041> endbfchar beginbfrange <61> <7A> <E061>\n"
                    "<30> <31> [<E030> <E031>] endbfrange") == \
        "beginbfchar <20> <0020>\n<41> <0041> endbfchar beginbfrange <61> <7A> <0061>\n<30> <31> [<0030> <0031>] endbfrange"
    pua = tmp_path / "bank.pdf"
    make_pua_pdf(pua, ["Sunrise GmbH", "Rechnungsnummer 1664630880", "Total CHF 56.45"])
    # Scan: nur ein Bild, Woerter aus der Texterkennung kommen von der Sitzung
    scan = tmp_path / "scan.pdf"
    tmp = pymupdf.open()
    tmp.new_page().insert_text((72, 100), "Rechnung 4711 Total 12.50", fontsize=14)
    pix = tmp[0].get_pixmap(dpi=100)
    doc = pymupdf.open()
    doc.new_page().insert_image(doc[0].rect, pixmap=pix)
    doc.save(str(scan))
    st = Settings.load()
    words = [Word(72, 88, 140, 102, "Rechnung"), Word(145, 88, 180, 102, "4711")]
    w = Writer(tmp_path / "Ablage", settings=st, ocr=False,
               words_for=lambda pdf, no: words if pdf.name == "scan.pdf" else None)
    r1 = w.file(pua, 1, 1, ["Sunrise"], "a.pdf")
    r2 = w.file_parts([(scan, 1, 1), (pua, 1, 1)], ["X"], "b.pdf")
    t1 = pymupdf.open(str(r1.path))[0].get_text()
    assert "Rechnungsnummer 1664630880" in t1 and not any("\ue000" <= c <= "\uf8ff" for c in t1)
    with pymupdf.open(str(r2.path)) as out:
        t2 = out[0].get_text()
        assert "Rechnung" in t2 and "4711" in t2                # unsichtbare Textebene
        assert [round(x) for x in out[0].search_for("4711")[0]][:1] == [145]
        assert "Sunrise GmbH" in out[1].get_text()
    assert w.searchable == {"schriften": 2, "seiten": 1}
    # Original bleibt unveraendert
    assert "\ue053" in pymupdf.open(str(pua))[0].get_text()
    # ausgeschaltet: wie bisher
    st.ocr_textebene = False
    pua2 = tmp_path / "bank2.pdf"
    make_pua_pdf(pua2, ["Sunrise GmbH", "Rechnungsnummer 999"])
    w2 = Writer(tmp_path / "Ablage2", settings=st, ocr=False)
    r3 = w2.file(pua2, 1, 1, [], "c.pdf")
    assert "\ue053" in pymupdf.open(str(r3.path))[0].get_text()
    # echte Texterkennung beim Ablegen (ohne Woerter aus der Sitzung), wenn Tesseract da ist
    if st.tesseract_cmd:
        st.ocr_textebene = True
        st.ocr_languages = "eng"
        out = pymupdf.open()
        out.insert_pdf(pymupdf.open(str(scan)))
        assert make_searchable(out, st)["seiten"] == 1 and "4711" in out[0].get_text()


def test_session_files_scans_with_ocr_text(tmp_path, monkeypatch):
    """Sitzung: Seite per Texterkennung gelesen -> abgelegtes PDF hat die erkannten Woerter als Text."""
    import pymupdf
    from app import session as sess_mod
    from app.pdf.reader import PageContent
    from app.pdf.tables import Word
    from app.session import Session
    abl, src = _session_setup(tmp_path, monkeypatch)
    for f in src.glob("*.pdf"):
        f.unlink()
    scan = src / "scan.pdf"
    doc = pymupdf.open()
    page = doc.new_page()
    page.insert_image(page.rect, pixmap=pymupdf.Pixmap(pymupdf.csRGB, pymupdf.IRect(0, 0, 50, 50), 0))
    doc.save(str(scan))
    text = "SBB AG\nRechnung\nHerr\nMarkus Zürcher\nRechnungsnummer: 2026-777\nTotal CHF 5.00"
    monkeypatch.setattr(sess_mod, "read_pdf", lambda p, *a, **k: [PageContent(1, text, "ocr")])
    import app.pdf.tables as tab_mod
    monkeypatch.setattr(tab_mod, "page_words", lambda *a, **k: [Word(50, 60, 120, 75, "Rechnungsnummer:"),
                                                                Word(125, 60, 180, 75, "2026-777")])
    s = Session(use_ocr=True)
    s.analyze(s.collect(src))
    assert s.needs_ocr_words(scan, 1)
    s.set_checked(0, True)
    s.file(archive=False)
    d = s.docs[0]
    assert d.status == "abgelegt"
    assert "2026-777" in pymupdf.open(str(d.path))[0].get_text()
    # Woerter der Texterkennung liegen im Seiten-Zwischenspeicher (kein zweites OCR)
    from app.pdf import pagecache
    assert [w.text for w in pagecache.load_words(scan, 1, s.settings, True)] == ["Rechnungsnummer:", "2026-777"]


def test_gui_build_menu(tmp_path, monkeypatch):
    app = _qt()
    import sys
    import time
    from PySide6.QtWidgets import QMessageBox
    from app import buildtools as bt
    from app.gui.main import MainWindow
    monkeypatch.setattr(QMessageBox, "question", lambda *a, **k: QMessageBox.StandardButton.Yes)
    abl, src = _session_setup(tmp_path, monkeypatch)
    w = MainWindow(profile="P", use_ocr=False)
    assert w.build_menu.toolTipsVisible()
    tips = {v: a.toolTip() for v, a in w.build_actions.items()}
    assert "ein Ordner" in w.build_actions["pyinstaller"].text() and "Minuten" in tips["pyinstaller"]
    assert "C" in tips["nuitka"] and "Setup" in w.act_build_setup.toolTip()
    assert bt.build_command("nuitka", True)[-2:] == ["nuitka", "--setup"]
    assert bt.build_command("pyinstaller", False)[-1] == "pyinstaller"
    # Einstellung 'mit Setup' bleibt gespeichert
    w.act_build_setup.setChecked(False)
    assert Settings.load().bau_setup is False
    # Bauen laeuft als eigener Prozess; Ergebnis wird gemeldet
    target = tmp_path / "Pakete"
    target.mkdir()
    from PySide6.QtWidgets import QFileDialog
    asked = []
    monkeypatch.setattr(QFileDialog, "getExistingDirectory", lambda *a: asked.append(a[2]) or str(target))
    w.choose_models = lambda **k: []
    monkeypatch.setattr(bt, "build_command", lambda v, s, t=None, *a, **k: [sys.executable, "-c",
                        "print('Programmordner: C:/dist/X'); print('Paket: C:/dist/X.zip')"])
    shown = []
    monkeypatch.setattr(QMessageBox, "show", lambda self: shown.append(self.text()))
    assert w.build_program("pyinstaller")
    end = time.time() + 20
    while time.time() < end and w.build_proc is not None:
        app.processEvents()
        time.sleep(0.05)
    assert shown and "C:/dist/X.zip" in shown[0] and "Programm gebaut" in w.log.toPlainText()
    assert Settings.load().ordner_installation == str(target)     # Ordner gemerkt ...
    w._ask_build_target()
    assert asked[-1] == str(target)                               # ... und beim naechsten Mal vorgeschlagen
    assert bt.__dict__["build_command"] is not None
    # im fertigen Programm nicht moeglich (dort: Ganze App exportieren)
    from app import settings as st_mod
    monkeypatch.setattr(bt, "is_frozen", lambda: True)
    ok, why = bt.can_build()
    assert not ok and "Ganze App exportieren" in why
    w.close()


# ---------- andere Dateitypen (Mail, Office, Text, Bild) ----------
def _docx(path, paragraphs):
    import zipfile
    body = "".join(f"<w:p><w:r><w:t xml:space='preserve'>{p}</w:t></w:r></w:p>" for p in paragraphs)
    with zipfile.ZipFile(path, "w") as z:
        z.writestr("[Content_Types].xml", "<Types xmlns='http://schemas.openxmlformats.org/package/2006/content-types'/>")
        z.writestr("word/document.xml", "<w:document xmlns:w='http://schemas.openxmlformats.org/wordprocessingml/"
                                        f"2006/main'><w:body>{body}</w:body></w:document>")


def _eml(path, body, attachments):
    from email.message import EmailMessage
    m = EmailMessage()
    m["From"] = "SBB <noreply@sbb.ch>"
    m["To"] = "Markus Zürcher <markus@example.ch>"
    m["Subject"] = "Ihre Rechnung"
    m["Date"] = "Tue, 01 Dec 2026 10:00:00 +0100"
    m.set_content(body)
    for name, data, mt in attachments:
        main_t, sub_t = mt.split("/")
        m.add_attachment(data, maintype=main_t, subtype=sub_t, filename=name)
    path.write_bytes(m.as_bytes())


def test_formats_text_extraction(tmp_path, monkeypatch):
    from app import formats
    monkeypatch.setenv("RS_DATA_DIR", str(tmp_path / "data"))
    assert formats.kind("a.PDF") == "pdf" and formats.kind("m.msg") == "mail" and formats.kind("x.xlsx") == "office"
    assert formats.kind("f.HEIC") == "image" and formats.kind("n.txt") == "text" and formats.kind("z.zip") is None
    assert not formats.is_supported(tmp_path / "~$Rechnung.docx")
    assert formats.rtf_to_text(r"{\rtf1\ansi{\fonttbl{\f0 Arial;}}\f0 Rechnung Nr.\~4711\par Betrag 12.50 \'e4\u8364?}") \
        == "Rechnung Nr. 4711\nBetrag 12.50 ä€"
    assert formats.html_to_text("<html><style>x{}</style><p>Rechnung</p><table><tr><td>Total</td><td>9.00</td>"
                                "</tr></table></html>").split() == ["Rechnung", "Total", "9.00"]
    assert formats.decode_bytes("Grüsse".encode("cp1252")) == "Grüsse"
    d = tmp_path / "r.docx"
    _docx(d, ["Swisscom (Schweiz) AG", "Rechnung Nr. 99-1", "Total CHF 49.00"])
    assert "Rechnung Nr. 99-1" in formats.office_text(d)
    with pytest.raises(formats.FormatProblem):
        (tmp_path / "alt.doc").write_bytes(b"\xd0\xcf\x11\xe0 kein Word")
        formats.office_text(tmp_path / "alt.doc")
    openpyxl = pytest.importorskip("openpyxl")
    wb = openpyxl.Workbook()
    wb.active.title = "Rechnung"
    wb.active.append(["Position", "Betrag"])
    wb.active.append(["Miete Dezember", 1850.5])
    wb.save(tmp_path / "m.xlsx")
    t = formats.office_text(tmp_path / "m.xlsx")
    assert "Blatt Rechnung" in t and "Miete Dezember\t1850.5" in t


def test_formats_preview_and_mail(tmp_path, monkeypatch):
    import pymupdf
    from app import formats
    from app.pdf.reader import read_pdf
    monkeypatch.setenv("RS_DATA_DIR", str(tmp_path / "data"))
    txt = tmp_path / "notiz.txt"
    txt.write_text("SBB AG\nRechnung\nRechnungsnummer: 2026-7\n" + "Zeile\n" * 120, encoding="utf-8")
    prev = formats.preview_pdf(txt)
    assert prev.suffix == ".pdf" and prev.parent.name == "vorschau" and formats.preview_pdf(txt) == prev
    assert pymupdf.open(str(prev)).page_count >= 2
    pages = read_pdf(txt, use_ocr=False)
    assert "Rechnungsnummer: 2026-7" in pages[0].text
    # Mail mit PDF-Anhang und kleinem Logo
    att = tmp_path / "a.pdf"
    make_pdf(att, ["SBB AG\nRechnung\nRechnungsnummer: 2026-9\nTotal CHF 5.00"])
    mail = tmp_path / "mail.eml"
    _eml(mail, "Guten Tag\nim Anhang Ihre Rechnung.\nFreundliche Grüsse", [
        ("Rechnung 2026-9.pdf", att.read_bytes(), "application/pdf"), ("logo.png", b"\x89PNG" + b"0" * 100, "image/png")])
    info = formats.parse_mail(mail)
    assert info.subject == "Ihre Rechnung" and "noreply@sbb.ch" in info.sender and info.date.day == 1
    assert [n for n, _ in info.attachments] == ["Rechnung 2026-9.pdf", "logo.png"]
    files = formats.extract_attachments(mail, info)
    assert [f.name for f in files] == ["Rechnung 2026-9.pdf"]            # Logo uebersprungen
    assert formats.origin_of(files[0]) == mail and formats.is_attachment(files[0])
    assert formats.display_name(files[0]) == "mail.eml › Rechnung 2026-9.pdf"
    assert not formats.body_relevant(info, True) and formats.body_relevant(info, False)
    assert "Betreff: Ihre Rechnung" in read_pdf(mail, use_ocr=False)[0].text
    # Outlook .msg (ueber extract-msg; hier nachgebildet)
    pytest.importorskip("extract_msg")
    import extract_msg

    class FakeAtt:
        longFilename, data = "Rechnung.pdf", att.read_bytes()

    class FakeMsg:
        subject, sender, to, body, htmlBody = "Rechnung Dezember", "Swisscom <x@swisscom.ch>", "M", "", b"<p>Hallo</p>"
        from datetime import datetime as _d
        date = _d(2026, 12, 3, 9, 0)
        attachments = [FakeAtt()]

        def close(self):
            pass
    monkeypatch.setattr(extract_msg, "openMsg", lambda p: FakeMsg())
    msg = tmp_path / "m.msg"
    msg.write_bytes(b"x")
    info = formats.parse_mail(msg)
    assert info.body == "Hallo" and info.attachments[0][0] == "Rechnung.pdf" and info.date.month == 12


def test_image_preview_with_ocr(tmp_path, monkeypatch):
    import pymupdf
    from app import formats
    from app.pdf.reader import read_pdf
    monkeypatch.setenv("RS_DATA_DIR", str(tmp_path / "data"))
    doc = pymupdf.open()
    doc.new_page(width=400, height=200).insert_text((30, 80), "Rechnung 4711 Total 12.50", fontsize=20)
    doc[0].get_pixmap(dpi=150).save(str(tmp_path / "foto.png"))
    prev = formats.preview_pdf(tmp_path / "foto.png")
    assert pymupdf.open(str(prev))[0].get_images()
    st = Settings.load()
    if not st.tesseract_cmd:
        pytest.skip("Tesseract fehlt")
    st.ocr_languages = "eng"
    pages = read_pdf(tmp_path / "foto.png", st)
    assert pages[0].method == "ocr" and "4711" in pages[0].text


def test_session_mail_office_text_files_kept_as_original(tmp_path, monkeypatch):
    """Eingang mit PDF, Mail (Anhang), Word- und Textdatei: Anhaenge einzeln, Originale umbenannt abgelegt."""
    import hashlib
    from app.session import Session
    abl, src = _session_setup(tmp_path, monkeypatch)
    for f in src.glob("*.pdf"):
        f.unlink()
    att = tmp_path / "att.pdf"
    make_pdf(att, ["SBB AG\nRechnung\nHerr\nMarkus Zürcher\nRechnungsnummer: 2026-101\nRechnungsdatum: 01.12.2026\n"
                   "1  Halbtax 1 Jahr  190.00\nTotal CHF 190.00\n"])
    _eml(src / "Mail SBB.eml", "Guten Tag, im Anhang die Rechnung.", [("Rechnung.pdf", att.read_bytes(), "application/pdf")])
    _docx(src / "Brief.docx", ["Swisscom (Schweiz) AG", "Herr Markus Zürcher", "Rechnung", "Rechnungsnummer: 55-2",
                               "Rechnungsdatum: 03.12.2026", "Total CHF 49.00"])
    (src / "Notiz.txt").write_text("SBB AG\nRechnung\nHerr Markus Zürcher\nRechnungsnummer: 2026-103\n"
                                  "Rechnungsdatum: 02.12.2026\nTotal CHF 3.00\n", encoding="utf-8")
    s = Session(profile="P", use_ocr=False)
    pdfs = s.collect(src)
    assert [p.name for p in pdfs] == ["Brief.docx", "Mail SBB.eml", "Notiz.txt"]
    s.analyze(pdfs)
    labels = [d.label for d in s.docs]
    assert labels == ["Brief.docx", "Mail SBB.eml › Rechnung.pdf S.1", "Notiz.txt"]    # Mailtext ohne Inhalt: weg
    brief, rech, notiz = s.docs
    assert brief.values["Nummer"] == "55-2" and brief.target.filename.endswith(".docx")
    assert rech.values["Nummer"] == "2026-101" and rech.target.filename.endswith(".pdf")
    assert notiz.target.filename.startswith("2026-103_2026.12.02") and notiz.target.filename.endswith(".txt")
    with pytest.raises(ValueError):
        s.merge_with_previous(1)                         # Original + PDF: nicht zusammenfuehren
    for i in range(3):
        s.set_checked(i, True)
    msgs = s.file()
    assert all(d.status == "abgelegt" for d in s.docs), msgs
    sha = lambda p: hashlib.sha256(Path(p).read_bytes()).hexdigest()
    assert brief.path.suffix == ".docx" and brief.path.name.startswith("55-2_2026.12.03")
    assert notiz.path.suffix == ".txt" and notiz.path.read_text(encoding="utf-8").startswith("SBB AG")
    # Originale: Mail, Word und Text wurden ins Archiv verschoben, der Anhang nicht
    archived = sorted(p.name for p in (src / "_Archiv").rglob("*") if p.is_file())
    assert archived == ["Brief.docx", "Mail SBB.eml", "Notiz.txt"]
    assert sha(brief.path) == sha(next((src / "_Archiv").rglob("Brief.docx")))
    # Rueckgaengig: Originale zurueck, abgelegte Dateien weg
    s.undo_last()
    assert (src / "Mail SBB.eml").exists() and (src / "Brief.docx").exists() and not notiz.path.exists()


def test_mail_with_long_text_and_no_attachment(tmp_path, monkeypatch):
    from app.session import Session
    abl, src = _session_setup(tmp_path, monkeypatch)
    for f in src.glob("*.pdf"):
        f.unlink()
    body = ("Sehr geehrter Herr Zürcher\nWir bestätigen Ihre Kündigung des Abos per 31.12.2026. "
            "Rechnungsnummer: K-77\n" + "Weitere Informationen zu Ihrem Vertrag. " * 10)
    _eml(src / "Kuendigung.eml", body, [])
    s = Session(profile="P", use_ocr=False)
    s.analyze(s.collect(src))
    assert [d.label for d in s.docs] == ["Kuendigung.eml"] and s.docs[0].target.filename.endswith(".eml")


def test_cli_files_mail_attachments_and_archives_mail(tmp_path, monkeypatch):
    from app.cli import main
    monkeypatch.setenv("RS_DATA_DIR", str(tmp_path / "data"))
    src, root = tmp_path / "eingang", tmp_path / "ablage"
    src.mkdir()
    root.mkdir()
    att = tmp_path / "att.pdf"
    make_pdf(att, ["SBB AG\nRechnung\nRechnungsnummer: 2026-201\nRechnungsdatum: 01.12.2026\nTotal CHF 9.00\n"])
    _eml(src / "m.eml", "Siehe Anhang.", [("Rechnung.pdf", att.read_bytes(), "application/pdf")])
    _docx(src / "w.docx", ["Swisscom (Schweiz) AG", "Rechnung", "Rechnungsnummer: 55-9", "Rechnungsdatum: 03.12.2026",
                           "Total CHF 49.00"])
    assert main([str(src), "--no-ocr", "--kurz", "--ablage", str(root), "--ablegen"]) == 0
    files = sorted(p.name for p in root.rglob("*") if p.is_file())
    assert any(f.startswith("2026-201") and f.endswith(".pdf") for f in files)
    assert any(f.startswith("55-9") and f.endswith(".docx") for f in files)
    assert not (src / "m.eml").exists() and list((src / "_Archiv").rglob("m.eml"))


def test_gui_shows_mail_and_office_files(tmp_path, monkeypatch):
    app = _qt()
    import time
    from app.gui.main import MainWindow
    abl, src = _session_setup(tmp_path, monkeypatch)
    att = tmp_path / "att.pdf"
    make_pdf(att, ["SBB AG\nRechnung\nHerr\nMarkus Zürcher\nRechnungsnummer: 2026-301\nTotal CHF 9.00\n"])
    _eml(src / "Mail.eml", "Siehe Anhang.", [("Rechnung.pdf", att.read_bytes(), "application/pdf")])
    _docx(src / "Brief.docx", ["Swisscom (Schweiz) AG", "Rechnung", "Rechnungsnummer: 55-3", "Total CHF 1.00"])
    from app.cli import main
    assert main(["--profil", "P", "--einstellen", f"eingang={src}"]) == 0
    w = MainWindow(profile="P", use_ocr=False)
    w.show()
    w.run(wait=True)
    labels = [d.label for d in w.session.docs]
    assert "Brief.docx" in labels and "Mail.eml › Rechnung.pdf S.1" in labels and len(labels) == 5
    row = labels.index("Brief.docx")
    w.table.selectRow(row)
    w.show_doc(row)
    app.processEvents()
    assert not w.btn_split.isEnabled() and not w.btn_merge.isEnabled()      # Original: nicht trennen/zusammen
    assert w.view.pages and w.session.target_text(w.session.docs[row]).endswith(".docx")
    w.close()
    # gespeicherte Liste: Anhang bleibt, Mail wird nicht neu gelesen
    w = MainWindow(profile="P", use_ocr=False)
    w.autostart(wait=True)
    end = time.time() + 5
    while time.time() < end and (w.thread and w.thread.isRunning()):
        app.processEvents()
        time.sleep(0.05)
    assert [d.label for d in w.session.docs] == labels
    w.close()


# ---------- Listen, Erklaerung, Pakete ----------
def test_new_supplier_appears_in_dropdown_immediately(tmp_path, monkeypatch):
    app = _qt()
    from PySide6.QtWidgets import QMessageBox
    from app.gui.main import MainWindow
    monkeypatch.setattr(QMessageBox, "question", lambda *a, **k: QMessageBox.StandardButton.Yes)
    abl, src = _session_setup(tmp_path, monkeypatch)
    w = MainWindow(profile="P", use_ocr=False)
    w.session.input_dir = src
    w.run(wait=True)
    w.table.selectRow(0)
    w.show_doc(0)
    cb = w.inputs["Lieferant"]
    assert cb.findText("Muster Elektro AG") < 0
    cb.setCurrentText("Muster Elektro AG")
    w._edited("Lieferant")
    assert cb.findText("Muster Elektro AG") >= 0 and cb.currentText() == "Muster Elektro AG"
    assert "Muster Elektro AG" in w.session.known_folders()
    assert "neuer Lieferant" in w.log.toPlainText()
    # auch in der Liste (Tabelle) und in einer neuen Sitzung (lieferanten.json)
    from app.session import Session
    assert "Muster Elektro AG" in Session(profile="P", use_ocr=False).known_folders()
    # neue Leistungsart: Rueckfrage - als Leistung uebernehmen oder neu anlegen
    monkeypatch.setattr(w, "_ask_new_category", lambda name: "leistung")
    w.inputs["Leistungsart"].setCurrentText("Kühlschrank-Reparatur")
    w._edited("Leistungsart")
    assert w.session.docs[0].values["Leistung"] == "Kühlschrank-Reparatur"
    assert w.inputs["Leistungsart"].currentText() == w.session.docs[0].values["Leistungsart"]
    assert "Kühlschrank-Reparatur" not in w.session.category_names()
    monkeypatch.setattr(w, "_ask_new_category", lambda name: "neu")
    w.inputs["Leistungsart"].setCurrentText("Elektro-Service")
    w._edited("Leistungsart")
    assert w.inputs["Leistungsart"].findText("Elektro-Service") >= 0
    assert "Elektro-Service" in w.session.category_names()
    # Rueckgaengig nimmt die Eintraege wieder heraus
    w.undo()
    w.undo()
    w.undo()
    assert "Muster Elektro AG" not in w.session.known_folders()
    w.close()


def test_lists_dialog_edit_rename_delete(tmp_path, monkeypatch):
    app = _qt()
    from PySide6.QtWidgets import QMessageBox
    from app import lists
    from app.gui.lists_dialog import ListsDialog
    from app.recognition.category import load_categories
    from app.recognition.doctype import load_doctypes
    from app.recognition.learned import load_learned, save_learned
    from app.cli import main
    monkeypatch.setattr(QMessageBox, "question", lambda *a, **k: QMessageBox.StandardButton.Yes)
    abl, src = _session_setup(tmp_path, monkeypatch)
    save_learned({"SBB": {"Typ": [{"wenn": "Rechnung", "dann": "Quittung"}], "Betrag": {"label": "Total"}},
                  "_iban": {"CH9300762011623852957": "SBB"}})
    st = Settings.load()
    from app.profiles import load_profiles, save_profile
    p = load_profiles(st)["P"]
    p.name_typen = {"Quittung": "{Lieferant}_{Datum}"}
    save_profile(st, p)
    st.save()
    d = ListsDialog([abl])
    names = [d.sup_list.item(i).data(0x0100) for i in range(d.sup_list.count())]
    assert names == ["SBB", "Swisscom"]                              # Ordner der Ablage
    # Lieferant: weitere Namen, Typ-Unterordner, neu, umbenennen
    d.open_at("lieferanten", "SBB")
    d.sup_aliases.setPlainText("Schweizerische Bundesbahnen\nsbb.ch")
    d.sup_sub.setCurrentIndex(1)
    d._commit_supplier()
    d.new_supplier("Muster AG")
    d.rename_supplier("Muster Elektro AG")
    d.open_at("lieferanten", "SBB")
    d.rename_supplier("SBB CFF FFS")
    assert all(r["lieferant"] == "SBB CFF FFS" for r in d.rules)
    # Dokumenttyp: Stichwoerter, umbenennen (Regeln und Profil-Vorlagen ziehen nach), neu, loeschen
    d.open_at("typen", "Quittung")
    d.type_strong.setPlainText("quittung\nkassenzettel")
    d.rename_type("Beleg")
    d.new_type("Garantieschein")
    d.open_at("typen", "Lebenslauf")
    d.delete_type(confirm=False)
    # Leistungsart mit Leistungen
    d.open_at("leistungsarten", "Strom")
    d.add_service("Solarstrom", "solar, photovoltaik")
    d.rename_cat("Elektrizität")
    # Regel aendern
    d.open_at("regeln")
    k = next(i for i, r in enumerate(d._rule_rows) if r["art"] == "Beschriftung")
    d.rule_table.item(k, 4).setText("Total CHF")
    d.accept()
    sup = lists.entries(lists.supplier_settings_raw())
    assert sup["SBB CFF FFS"]["aliase"] == ["Schweizerische Bundesbahnen", "sbb.ch", "SBB"]
    assert sup["SBB CFF FFS"]["typ_unterordner"] is True and "Muster Elektro AG" in sup and "SBB" not in sup
    types = load_doctypes()
    assert "Beleg" in types and "Quittung" not in types and types["Beleg"]["stark"] == ["quittung", "kassenzettel"]
    assert "Garantieschein" in types and "Lebenslauf" not in types
    cats = load_categories()
    assert "Elektrizität" in cats and cats["Elektrizität"]["leistungen"]["Solarstrom"] == ["solar", "photovoltaik"]
    learned = load_learned()
    assert learned["SBB CFF FFS"]["Typ"] == [{"wenn": "Rechnung", "dann": "Beleg"}]
    assert learned["SBB CFF FFS"]["Betrag"] == {"label": "Total CHF"} and "SBB" not in learned
    assert learned["_iban"]["CH9300762011623852957"] == "SBB CFF FFS"
    assert load_profiles(Settings.load())["P"].name_typen == {"Beleg": "{Lieferant}_{Datum}"}
    # Erkennung nutzt den neuen Namen ueber den weiteren Namen
    from app.session import Session
    s = Session(profile="P", use_ocr=False)
    assert "SBB CFF FFS" in s.known_folders() and s.aliases.get("SBB") == "SBB CFF FFS"


def test_explain_recognition_and_change_rules(tmp_path, monkeypatch):
    app = _qt()
    from PySide6.QtWidgets import QInputDialog, QMessageBox
    from app.explain import as_text
    from app.gui.main import MainWindow
    from app.recognition.learned import load_learned
    monkeypatch.setattr(QMessageBox, "question", lambda *a, **k: QMessageBox.StandardButton.Yes)
    abl, src = _session_setup(tmp_path, monkeypatch)
    w = MainWindow(profile="P", use_ocr=False)
    w.session.input_dir = src
    w.run(wait=True)
    w.table.selectRow(1)
    w.show_doc(1)
    items = {e.key: e for e in w.explain_items(1)}
    assert items["Lieferant"].value == "SBB" and items["Lieferant"].target == ("lieferant", "SBB")
    assert "rechnung" in items["Typ"].reason and items["Typ"].target == ("typ", "Rechnung")
    assert any(line.startswith("Rechnung:") and "Punkte" in line for line in items["Typ"].details)
    assert items["Nummer"].value == "2026-002" and "Rechnungsnummer" in items["Nummer"].reason
    assert items["Betrag"].target == ("beschriftung", "Betrag")
    assert "Warum:" in w.inputs["Typ"].toolTip()
    txt = as_text(list(items.values()))
    assert "Typ: Rechnung" in txt and "%" in txt
    # Dialog: Beschriftung festlegen -> gelernte Regel -> neu erkennen -> als gelernt markiert
    w.explain_current()
    dlg = w._explain
    assert dlg.isVisible() and dlg.table.rowCount() == len(items)
    k = [e.key for e in dlg.items].index("Nummer")
    dlg.table.setCurrentCell(k, 0)
    assert dlg.btn_label.isEnabled()
    monkeypatch.setattr(QInputDialog, "getText", lambda *a, **k: ("Rechnungsnummer", True))
    assert dlg.set_label()
    assert load_learned()["SBB"]["Nummer"] == {"label": "Rechnungsnummer"}
    e = {x.key: x for x in w.explain_items(1)}["Nummer"]
    assert e.learned and "gelernte Beschriftung" in e.reason              # alle unveraenderten neu erkannt
    # gelernte Regel wieder loeschen
    dlg.show_items("x", w.explain_items(1), "SBB")
    dlg.table.setCurrentCell(k, 0)
    assert dlg.btn_forget.isEnabled()
    dlg.forget(confirm=False)
    assert "Nummer" not in load_learned().get("SBB", {})
    # Rueckgaengig stellt die Regel wieder her
    w.undo()
    assert load_learned()["SBB"]["Nummer"] == {"label": "Rechnungsnummer"}
    # 'Regel aendern' beim Typ oeffnet die Liste der Dokumenttypen an der richtigen Stelle
    opened = []
    monkeypatch.setattr(w, "open_lists", lambda tab, name="": opened.append((tab, name)))
    dlg.table.setCurrentCell([x.key for x in dlg.items].index("Typ"), 0)
    dlg.change_rule()
    assert opened == [("typen", "Rechnung")]
    w.close()


def test_missing_packages_check(tmp_path, monkeypatch):
    from app import deps
    monkeypatch.setenv("RS_DATA_DIR", str(tmp_path / "data"))
    req = tmp_path / "requirements.txt"
    req.write_text("pymupdf\nextract-msg>=0.40\nnichtda-paket\npywin32; sys_platform == \"win32\"\npytest\n")
    monkeypatch.setattr(deps, "requirements_file", lambda: req)
    names = deps.requirements()
    assert "extract-msg" in names and "pytest" in names and ("pywin32" in names) == (deps.sys.platform == "win32")
    assert deps.missing() == ["nichtda-paket"] if deps.sys.platform != "win32" else "nichtda-paket" in deps.missing()
    assert deps.needs_check()
    deps.mark_checked()
    assert not deps.needs_check()
    req.write_text("pymupdf\nneu\n")
    assert deps.needs_check()                                   # requirements.txt geaendert
    assert deps.package_from_message("Outlook-Mails (.msg) brauchen das Paket extract-msg (pip install "
                                     "extract-msg)") == "extract-msg"
    cmd = deps.install_command(["extract-msg"])
    assert cmd[1:4] == ["-m", "pip", "install"] and cmd[-1] == "extract-msg"


def test_gui_offers_install_when_package_missing(tmp_path, monkeypatch):
    app = _qt()
    from PySide6.QtWidgets import QMessageBox
    from app import deps, formats
    from app.gui.main import MainWindow
    monkeypatch.setattr(QMessageBox, "question", lambda *a, **k: QMessageBox.StandardButton.Yes)
    abl, src = _session_setup(tmp_path, monkeypatch)
    (src / "Ein schwieriger Satz.msg").write_bytes(b"x")
    real = formats._parse_msg
    state = {"installed": False}

    def fake_parse(path):
        if not state["installed"]:
            raise formats.FormatProblem("Outlook-Mails (.msg) brauchen das Paket extract-msg (pip install extract-msg)")
        return formats.MailInfo("Rechnung", "SBB <a@sbb.ch>", "", None, "SBB AG\nRechnung\nRechnungsnummer: M-1\n"
                                "Herr Markus Zürcher\n" + "Text " * 80, [])
    monkeypatch.setattr(formats, "_parse_msg", fake_parse)
    calls = []

    def fake_install(names):
        calls.append(names)
        state["installed"] = True
        return True, "ok"
    monkeypatch.setattr(deps, "install", fake_install)
    w = MainWindow(profile="P", use_ocr=False)
    w.session.input_dir = src
    w.run(wait=True)
    assert calls == [["extract-msg"]]
    import time
    end = time.time() + 10
    while time.time() < end and not any(d.label.endswith(".msg") for d in w.session.docs):
        app.processEvents()
        time.sleep(0.05)
    assert any(d.label == "Ein schwieriger Satz.msg" for d in w.session.docs)   # danach gleich gelesen
    w.close()


def _html_mail(path, html, logo=None, plain=None, attachments=()):
    from email.message import EmailMessage
    m = EmailMessage()
    m["From"] = "Sunrise <rechnung@sunrise.ch>"
    m["To"] = "Markus Zürcher <markus@example.ch>"
    m["Subject"] = "Ihre Rechnung Dezember"
    m["Date"] = "Fri, 04 Dec 2026 08:00:00 +0100"
    if plain is not None:
        m.set_content(plain)
        m.add_alternative(html, subtype="html")
        html_part = m.get_payload()[1]
    else:
        m.set_content(html, subtype="html")
        html_part = m
    if logo:
        html_part.add_related(logo, maintype="image", subtype="png", cid="<logo123>")
    for name, data, mt in attachments:
        a, b = mt.split("/")
        m.add_attachment(data, maintype=a, subtype=b, filename=name)
    path.write_bytes(m.as_bytes())


HTML_INVOICE = """<html><head><style>.r{text-align:right} @media (max-width:600px){.x{display:none}}</style>
<script>alert(1)</script></head><body>
<table width="680" style="width:680px;border:1px solid #ccc"><tr><td><img src="cid:logo123" width="120" alt="Logo">
</td><td class="r"><b>Ihre Rechnung</b></td></tr>
<tr><td>Herr Markus Zürcher</td><td></td></tr>
<tr><td>Rechnungsnummer</td><td class="r">1664630880</td></tr><tr><td>Rechnungsdatum</td><td class="r">04.12.2026</td></tr>
<tr><td>Internet, Festnetz und TV</td><td class="r">56.45</td></tr>
<tr><td><b>Total CHF</b></td><td class="r"><b>56.45</b></td></tr></table>
<p>Freundliche Grüsse<br>Sunrise GmbH</p><img src="https://track.example.com/pixel.gif" alt=""></body></html>"""


def test_html_mail_rendered_and_recognized(tmp_path, monkeypatch):
    import pymupdf
    from app import formats
    from app.pdf.reader import read_pdf
    from app.session import Session
    abl, src = _session_setup(tmp_path, monkeypatch)
    for f in src.glob("*.pdf"):
        f.unlink()
    pix = pymupdf.Pixmap(pymupdf.csRGB, pymupdf.IRect(0, 0, 240, 60), 0)
    pix.set_rect(pix.irect, (200, 30, 30))
    _html_mail(src / "Sunrise.eml", HTML_INVOICE, logo=pix.tobytes("png"), plain="Ihre Rechnung (Textfassung)")
    info = formats.parse_mail(src / "Sunrise.eml")
    assert "logo123" in info.inline and info.attachments == []         # eingebettetes Logo ist kein Anhang
    assert info.html and info.body.startswith("Ihre Rechnung (Textfassung)")
    prev = formats.preview_pdf(src / "Sunrise.eml")
    with pymupdf.open(str(prev)) as d:
        page = d[0]
        assert len(page.get_images()) == 1                              # Logo ja, Zaehlpixel nein
        assert page.rect.width > 595                                    # breite Mail: breitere Seite, nichts abgeschnitten
        assert max(w[2] for w in page.get_text("words")) < page.rect.width - 36
    text = read_pdf(src / "Sunrise.eml", use_ocr=False)[0].text
    assert "Betreff: Ihre Rechnung Dezember" in text                    # Ligatur 'ff' aufgeloest
    import re as _re
    assert _re.search(r"Rechnungsnummer\s+1664630880", text) and _re.search(r"Total CHF\s+56.45", text)
    assert "alert" not in text and "max-width" not in text
    s = Session(profile="P", use_ocr=False)
    s.analyze(s.collect(src))
    (d,) = s.docs
    assert d.values["Nummer"] == "1664630880" and d.values["Betrag"] == "56.45"
    assert d.values["Datum"] == "2026.12.04" and d.target.filename.endswith(".eml")


def test_html_only_mail_and_msg_html(tmp_path, monkeypatch):
    from app import formats
    from app.pdf.reader import read_pdf
    monkeypatch.setenv("RS_DATA_DIR", str(tmp_path / "data"))
    _html_mail(tmp_path / "nur_html.eml", HTML_INVOICE)              # ohne Textfassung
    info = formats.parse_mail(tmp_path / "nur_html.eml")
    assert "Rechnungsnummer" in info.body and "<td" not in info.body
    import re as _re
    assert _re.search(r"Total CHF\s+56.45", read_pdf(tmp_path / "nur_html.eml", use_ocr=False)[0].text)
    # data:-Bild wird angezeigt, kaputtes HTML faellt auf Text zurueck
    import base64
    import pymupdf
    pix = pymupdf.Pixmap(pymupdf.csRGB, pymupdf.IRect(0, 0, 40, 40), 0)
    data_img = "data:image/png;base64," + base64.b64encode(pix.tobytes("png")).decode()
    arch = pymupdf.Archive()
    css, body = formats._clean_html(f'<p>A<img src="{data_img}"></p><img src="http://x/y.png" alt="Logo X">', {}, arch)
    assert "bild1.png" in body and "Logo X" in body and "http" not in body
    # Outlook .msg mit HTML und eingebettetem Bild (nachgebildet)
    pytest.importorskip("extract_msg")
    import extract_msg

    class Att:
        def __init__(self, name, data, cid=None):
            self.longFilename, self.data, self.cid = name, data, cid

    class Msg:
        subject, sender, to, body = "Rechnung", "Swisscom <x@swisscom.ch>", "M", ""
        htmlBody = HTML_INVOICE.encode()
        date = None
        attachments = [Att("image001.png", pix.tobytes("png"), "logo123"), Att("Rechnung.pdf", b"%PDF-1.4 x")]

        def close(self):
            pass
    monkeypatch.setattr(extract_msg, "openMsg", lambda p: Msg())
    (tmp_path / "m.msg").write_bytes(b"x")
    info = formats.parse_mail(tmp_path / "m.msg")
    assert list(info.inline) == ["logo123"] and [n for n, _ in info.attachments] == ["Rechnung.pdf"]
    assert _re.search(r"Rechnungsnummer\s+1664630880", read_pdf(tmp_path / "m.msg", use_ocr=False)[0].text)


# ---------- Lage auf der Seite, Zusatzfeld, Vorschau, Leistungsarten v8 ----------
def _layout_pdf(path, items, size=(595, 842)):
    """PDF mit Text an festen Stellen: items = [(x, y, text, groesse), ...]."""
    import pymupdf
    doc = pymupdf.open()
    page = doc.new_page(width=size[0], height=size[1])
    for x, y, text, fs in items:
        page.insert_text((x, y), text, fontsize=fs)
    doc.save(str(path))


def _elektro(path, nr, dy=0, betrag="120.00"):
    _layout_pdf(path, [(50, 60, "Muster Elektro AG", 16), (50, 80, "Hauptstrasse 5, 5400 Baden", 9),
                       (50, 160 + dy, "Herr Markus Zürcher", 10), (50, 175 + dy, "Baumgartenweg 1, 5300 Turgi", 10),
                       (380, 150 + dy, "Belegnr.", 9), (470, 150 + dy, "Kunde", 9),
                       (380, 163 + dy, nr, 10), (470, 163 + dy, "K-99812", 10),
                       (50, 260 + dy, "Rechnung", 14), (50, 300 + dy, "Installation Steckdose", 10),
                       (450, 300 + dy, betrag, 10), (50, 340 + dy, "Total CHF", 11), (450, 340 + dy, betrag, 11)])


def test_learned_zone_reads_value_at_same_place(tmp_path, monkeypatch):
    from app.recognition.learned import load_learned
    from app.session import Session
    abl, src = _session_setup(tmp_path, monkeypatch)
    for f in src.glob("*.pdf"):
        f.unlink()
    _elektro(src / "a.pdf", "E-1001")
    s = Session(profile="P", use_ocr=False)
    s.analyze(s.collect(src))
    d = s.docs[0]
    # Wert im PDF markieren (wie der Knopf 'PDF') und lernen; erkannt war etwas anderes
    d.detected["Nummer"] = d.values["Nummer"] = "K-99812"
    d.picks["Nummer"] = (src / "a.pdf", 1, (375, 152, 440, 166))
    s.set_value(0, "Nummer", "E-1001")
    s.set_value(0, "Lieferant", "Muster Elektro AG")
    msgs = s.learn_doc(0)
    assert any("Bereich gemerkt" in m for m in msgs), msgs
    zone = load_learned()["Muster Elektro AG"]["Nummer"]["bereich"]
    assert zone["anker"] == "Belegnr." and zone["seite"] == 1 and len(zone["rel"]) == 4
    # naechste Rechnung: alles 60 Punkte tiefer (anderer Briefkopf/Scan) -> ueber den Anker gefunden
    for f in src.glob("*.pdf"):
        f.unlink()
    _elektro(src / "b.pdf", "E-2002", dy=60)
    s2 = Session(profile="P", use_ocr=False)
    s2.analyze(s2.collect(src))
    d2 = s2.docs[0]
    assert d2.values["Lieferant"] == "Muster Elektro AG" and d2.values["Nummer"] == "E-2002"
    hint = d2.row["fields"]["Dokumentnummer"].hint
    assert hint == "gelernt: Bereich bei «Belegnr.»"
    from app.explain import explain
    e = {x.key: x for x in explain(d2.row, d2.values, d2.detected, s2.doctypes, s2.categories)}["Nummer"]
    assert e.learned and "gelernter Bereich" in e.reason
    # Regel-Liste zeigt den Bereich; Speichern der Liste behaelt ihn
    from app import lists
    rows = lists.learned_rules()
    assert any(r["art"] == "Bereich" and r["feld"] == "Nummer" for r in rows)
    lists.save_learned_rules(rows)
    assert load_learned()["Muster Elektro AG"]["Nummer"]["bereich"] == zone


def test_learn_zone_from_typed_value_and_layout_fallback(tmp_path, monkeypatch):
    from app.recognition.layout import Layout, find_phrase, locate_value, value_near_label, zone_from_rect, read_zone
    from app.pdf.tables import Word
    words = [Word(380, 140, 420, 150, "Belegnr."), Word(380, 155, 430, 166, "E-1001"),
             Word(50, 300, 100, 311, "Total"), Word(105, 300, 130, 311, "CHF"), Word(450, 300, 490, 311, "120.00"),
             Word(300, 100, 380, 110, "Rechnungsdatum"), Word(300, 113, 360, 123, "04.12.2026")]
    lay = Layout(words, 595, 842)
    assert find_phrase(words, "Total CHF") == [(50, 300, 130, 311)]
    rect = locate_value(lay, "Nummer", "E-1001")
    assert rect == (380, 155, 430, 166)
    z = zone_from_rect(lay, rect)
    assert z["anker"] == "Belegnr." and z["versatz"][:2] == [0.0, 15.0]
    assert read_zone(lay, z, "Nummer") == ("E-1001", "bei «Belegnr.»")
    lay2 = Layout([Word(380, 400, 430, 412, "E-7")], 595, 842)                 # ohne Anker: Lage auf der Seite
    z2 = {"seite": 1, "rel": [380 / 595, 398 / 842, 430 / 595, 412 / 842]}
    assert read_zone(lay2, z2, "Nummer") == ("E-7", "an gleicher Stelle der Seite")
    assert value_near_label(lay, "Betrag") == ("120.00", "rechts neben «total chf»")
    assert value_near_label(lay, "Datum") == ("2026.12.04", "unter «rechnungsdatum»")


def test_zusatz_field_in_filename_not_learned(tmp_path, monkeypatch):
    app = _qt()
    from app.gui.main import HELP, MainWindow
    from app.recognition.learned import load_learned
    abl, src = _session_setup(tmp_path, monkeypatch)
    w = MainWindow(profile="P", use_ocr=False)
    w.session.input_dir = src
    w.run(wait=True)
    w.table.selectRow(1)
    w.show_doc(1)
    assert "Zusatz" in w.inputs and "Zusatz" in w.pick_buttons
    w.inputs["Zusatz"].setText("Knie MRI")
    w._edited("Zusatz")
    d = w.session.docs[1]
    assert d.target.filename == "2026-002_2026.12.01_Knie MRI.pdf"            # Zusatz ersetzt die Leistung
    w.inputs["Zusatz"].setText("")
    w._edited("Zusatz")
    assert d.target.filename == "2026-002_2026.12.01_Halbtax-Abo.pdf"        # leer: dann die Leistung
    w.inputs["Zusatz"].setText("Knie MRI")
    w._edited("Zusatz")
    w.session.learn_doc(1)
    assert "Zusatz" not in str(load_learned())
    # Erklaerung per Mouseover
    assert HELP["Leistungsart"] in w.inputs["Leistungsart"].toolTip()
    from PySide6.QtCore import Qt
    tip = w.model.headerData(3, Qt.Orientation.Horizontal, Qt.ItemDataRole.ToolTipRole)   # Spalte 'Typ'
    assert tip == HELP["Typ"]
    w.close()


def test_preview_mixed_portrait_landscape(tmp_path):
    app = _qt()
    import pymupdf
    from app.gui.pageview import PageView
    pdf = tmp_path / "mix.pdf"
    d = pymupdf.open()
    for w, h in ((595, 842), (842, 595), (420, 595)):
        d.new_page(width=w, height=h).insert_text((40, 60), "Text", fontsize=20)
    d.save(str(pdf))
    v = PageView()
    v.resize(600, 800)
    v.show()
    long = "Dokument 1 · " + "LA02720000243786_Ertragsabrechnung_20251002094137138745" * 2 + ".pdf"
    v.set_pages([(pdf, 1), (pdf, 2), (pdf, 3)], groups=[(0, long, "#2f5f9e")])
    widths = [round(s[0]) for s in v._sizes]
    assert widths[0] == widths[1]                                     # Querformat gleich breit wie Hochformat
    assert widths[2] < widths[0] and round(v._x[2]) == round((widths[0] - widths[2]) / 2)   # A5 mittig
    # Umrechnung Seite <-> Szene stimmt auch auf der verkleinerten Querseite
    from PySide6.QtCore import QPointF
    sp = v.to_scene(1, 421, 297)
    assert abs(sp.x() - widths[1] / 2) < 1
    texts = [it for it in v.scene().items() if hasattr(it, "text") and it.text().startswith("Dokument")]
    assert texts and "…" in texts[0].text() and texts[0].boundingRect().width() <= widths[0]


def test_categories_v8_merge_and_learned_rules(tmp_path, monkeypatch):
    import json
    from app.recognition.category import _HISTORY_DIR, CATEGORIES_VERSION, load_categories
    from app.recognition.learned import load_learned, save_learned
    monkeypatch.setenv("RS_DATA_DIR", str(tmp_path / "data"))
    v7 = json.loads((_HISTORY_DIR / "kategorien_v7.json").read_text(encoding="utf-8"))
    v7["_version"] = 7
    v7["Zahnarzt"]["stark"].append("mein-wort")                      # selbst geaendert: bleibt
    v7["Eigene Sache"] = {"stark": ["xyz"]}
    p = tmp_path / "data" / "kategorien.json"
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(json.dumps(v7, ensure_ascii=False), encoding="utf-8")
    save_learned({"Garage Meier": {"Leistungsart": [{"wenn": "", "dann": "Auto Service"}],
                                   "Leistung": [{"wenn": "", "dann": "Radio- und TV-Gebühr"}]}})
    cats = load_categories()
    assert json.loads(p.read_text(encoding="utf-8"))["_version"] == CATEGORIES_VERSION == 8
    for gone in ("Auto Service", "Auto Reparatur", "Auto Versicherung & Steuer", "Treibstoff & Laden",
                 "Arzt & Spital", "Apotheke", "Bank & Gebühren", "Kreditkarte", "ÖV & Reisen"):
        assert gone not in cats, gone
    for new in ("Auto", "Gesundheit", "Bank & Karten", "ÖV", "Ferien & Reisen"):
        assert new in cats, new
    assert "mein-wort" in cats["Zahnarzt"]["stark"] and "Eigene Sache" in cats
    rules = load_learned()["Garage Meier"]
    assert rules["Leistungsart"] == [{"wenn": "", "dann": "Auto"}]
    assert rules["Leistung"] == [{"wenn": "", "dann": "Serafe-Abgabe"}]
    # Aufgeraeumt: keine doppelten Stichwoerter innerhalb einer Leistungsart
    from app.recognition.category import DEFAULT_CATEGORIES as D
    for name, c in D.items():
        kws = [w.strip().lstrip("*").lower() for k in ("lieferanten", "stark", "schwach") for w in c.get(k, [])]
        assert len(kws) == len(set(kws)), name
        assert all(w == w.strip() for k in ("lieferanten", "stark", "schwach", "kontext") for w in c.get(k, [])), name


# ---------- mehrere Tabellen je Seite, Tabellenende ----------
def test_tables_stop_before_footer_and_split_at_new_header(tmp_path):
    import sys
    sys.path.insert(0, str(Path(__file__).parent))
    from bank_pdf import make_statement
    from app.pdf.tables import auto_tables, find_table_areas, page_words
    pdf = tmp_path / "konto.pdf"
    make_statement(pdf)
    words = page_words(pdf, 1, use_ocr=False)
    areas = find_table_areas(words)
    assert len(areas) == 2                                   # Uebersicht und Buchungen getrennt
    foot_y = next(w.y0 for w in words if w.text == "Formular")
    assert all(a[3] < foot_y - 20 for a in areas)            # Fusszeile gehoert nicht dazu
    t1, t2 = auto_tables(words)
    assert [r[0] for r in t1.rows] == ["Anfangssaldo", "Total Gutschriften", "Total Belastungen", "Schlusssaldo"]
    assert t1.rows[2][1] == "6 298.20" and t1.rows[3][-1] == "91 086.78"
    assert len(t2.rows) == 3 and t2.rows[-1][-1] == "94 570.98" and "SALAEREINGANG" in t2.rows[-1][0]
    assert not any("Formular" in c or "Seite" in c for r in t2.rows for c in r)


def test_positions_panel_multiple_tables(tmp_path, monkeypatch):
    app = _qt()
    import sys
    sys.path.insert(0, str(Path(__file__).parent))
    from bank_pdf import make_statement
    from app.gui.main import MainWindow
    from PySide6.QtWidgets import QMessageBox
    monkeypatch.setattr(QMessageBox, "question", lambda *a, **k: QMessageBox.StandardButton.Yes)
    abl, src = _session_setup(tmp_path, monkeypatch)
    for f in src.glob("*.pdf"):
        f.unlink()
    make_statement(src / "Kontoauszug Juli.pdf")
    w = MainWindow(profile="P", use_ocr=False)
    w.show()
    w.session.input_dir = src
    w.run(wait=True)
    w.table.selectRow(0)
    w.show_doc(0)
    w.tabs.setCurrentIndex(1)                                  # Reiter Positionen
    w._load_positions(force=True)
    p = w.positions
    assert len(p.tables) == 2 and p.cur == 1                   # Standard: Buchungen (meiste Zeilen)
    assert p.cb_table.count() == 2 and p.cb_table.isEnabled()
    assert w.view.others == [(0, p.tables[0].area)]           # andere Tabelle grau in der Vorschau
    w.view.tableClicked.emit(0)                                # Klick in die Uebersicht
    assert p.cur == 0 and len(p.table.rows) == 4
    # Uebersicht entfernen -> nur noch Buchungen, bleibt beim Dokument gespeichert
    p.delete_table()
    assert len(p.tables) == 1 and len(p.table.rows) == 3
    d = w.session.docs[0]
    key = d.pages[0]
    assert len(d.tables[key]) == 1
    cols, rows, notes = w.session.all_positions(d)
    assert len(rows) == 3
    # weitere Tabelle von Hand: Bereich aufziehen
    p.add_table()
    assert p._adding and p.btn_area.isChecked()
    p.set_area(p.tables[0].area[:1] + (90, 560, 156))
    assert len(p.tables) == 2 and p.cur == 0 and len(d.tables[key]) == 2
    cols, rows, notes = w.session.all_positions(d)
    assert {r[0] for r in rows} == {"1.1", "1.2"}             # Seite.Tabelle
    # gespeichert und wiederhergestellt
    w.close()
    w2 = MainWindow(profile="P", use_ocr=False)
    w2.session.input_dir = src
    assert w2.session.restore_state() is not None
    assert len(w2.session.docs[0].tables[key]) == 2
    w2.close()


def test_name_alternative_placeholder():
    from app.storage.naming import render
    tpl = "{Nummer}_{Datum}_{Zusatz|Leistung}_{Leistungsdatum}"
    v = {"Nummer": "7", "Datum": "2026.12.01", "Leistung": "Konsultation", "Zusatz": ""}
    assert render(tpl, v) == "7_2026.12.01_Konsultation"
    assert render(tpl, {**v, "Zusatz": "Knie MRI"}) == "7_2026.12.01_Knie MRI"          # nie beide
    assert render(tpl, {**v, "Leistung": ""}) == "7_2026.12.01"                         # beide leer: weg
    assert render("{Zusatz | Leistung | Leistungsart}", {"Leistungsart": "Gesundheit"}) == "Gesundheit"


def test_export_folders_are_remembered(tmp_path, monkeypatch):
    app = _qt()
    from PySide6.QtWidgets import QFileDialog, QMessageBox
    from app.gui.main import MainWindow
    abl, src = _session_setup(tmp_path, monkeypatch)
    w = MainWindow(profile="P", use_ocr=False)
    stick = tmp_path / "USB-Stick"
    stick.mkdir()
    seen = []

    def save_dialog(parent, title, start, flt):
        seen.append(start)
        return str(stick / Path(start).name), flt
    monkeypatch.setattr(QFileDialog, "getSaveFileName", save_dialog)
    monkeypatch.setattr(QMessageBox, "question", lambda *a, **k: QMessageBox.StandardButton.No)
    monkeypatch.setattr(QMessageBox, "information", lambda *a, **k: None)
    w.export_data()
    assert list(stick.glob("rechnungs-sortierer-daten_*.zip"))
    w.export_data()
    assert Path(seen[-1]).parent == stick and Settings.load().ordner_daten == str(stick)
    import app.bundle as bundle_mod
    monkeypatch.setattr(bundle_mod, "build", lambda path, with_data=True, **k: path)
    w.export_app()
    w.export_app()
    assert Path(seen[-1]).parent == stick and Settings.load().ordner_installation == str(stick)
    # Ordner weg (z. B. USB-Stick abgezogen): wieder Desktop/Benutzerordner
    import shutil
    shutil.rmtree(stick)
    w.export_data()
    assert Path(seen[-1]).parent != stick
    w.close()


# ---------- Lieferant am Logo ----------
def _logo_png(text="UBS", color=(0.75, 0.1, 0.15)):
    import pymupdf
    d = pymupdf.open()
    p = d.new_page(width=170, height=60)
    p.draw_rect(pymupdf.Rect(4, 8, 40, 52), color=(0, 0, 0), fill=(0.1, 0.1, 0.1))     # Schluessel-Symbol
    p.insert_text((48, 46), text, fontsize=38, fontname="tibo", color=color)
    return p.get_pixmap(dpi=200).tobytes("png")


def _bank_letter(path, logo: bytes, nr: str, logo_rect=(60, 40, 230, 100)):
    import pymupdf
    d = pymupdf.open()
    p = d.new_page(width=595, height=842)
    p.insert_image(pymupdf.Rect(*logo_rect), stream=logo)
    p.insert_text((300, 60), f"Kundennummer: {nr}", fontsize=10)
    p.insert_text((300, 74), "Lautend auf: Markus Zürcher", fontsize=10)
    p.insert_text((60, 200), "Herr Markus Zürcher", fontsize=10)
    p.insert_text((60, 214), "Baumgartenweg 1, 5300 Turgi", fontsize=10)
    p.insert_text((60, 300), "Kontoauszug Privatkonto", fontsize=14)
    p.insert_text((60, 330), "Saldo per 30.06.2026   CHF 1 234.50", fontsize=10)
    d.save(str(path))


def test_logo_regions_and_fingerprint(tmp_path):
    import pymupdf
    from app.recognition.logo import distance, graphic_regions, page_logos
    pdf = tmp_path / "a.pdf"
    _bank_letter(pdf, _logo_png(), "0882")
    with pymupdf.open(str(pdf)) as d:
        regs = graphic_regions(d[0])
    assert len(regs) == 1 and abs(regs[0][0] - 60) < 1
    a = page_logos(pdf)[0]
    # gleiches Logo kleiner und an anderer Stelle: (fast) gleicher Fingerabdruck; anderes Logo: weit weg
    pdf2 = tmp_path / "b.pdf"
    _bank_letter(pdf2, _logo_png(), "0999", logo_rect=(50, 30, 186, 78))
    b = page_logos(pdf2)[0]
    pdf3 = tmp_path / "c.pdf"
    _bank_letter(pdf3, _logo_png("PostFinance", (0.9, 0.7, 0.0)), "1")
    c = page_logos(pdf3)[0]
    assert distance(a.hash, b.hash) <= 6 < distance(a.hash, c.hash)
    # gleiche Grafik bei zwei Lieferanten (z. B. Frankier-Stempel): wird nicht mehr verwendet
    from app.recognition.logo import learned_logo, remember_logos
    data = {}
    assert remember_logos([a], "UBS", data) == 1 and learned_logo([b], data)[0] == "UBS"
    remember_logos([a], "UBS", data)
    assert list(data["_logos"].values())[0]["anzahl"] == 2
    remember_logos([a], "Post", data)
    assert learned_logo([b], data) is None and list(data["_logos"].values())[0]["mehrdeutig"]
    # Scan (ganze Seite ein Bild): keine Logo-Bereiche
    scan = tmp_path / "scan.pdf"
    d = pymupdf.open()
    pg = d.new_page()
    pg.insert_image(pg.rect, stream=_logo_png())
    d.save(str(scan))
    assert page_logos(scan) == []


def test_supplier_learned_from_logo_when_filing(tmp_path, monkeypatch):
    from app.recognition.learned import load_learned
    from app.session import Session
    abl, src = _session_setup(tmp_path, monkeypatch)
    (abl / "UBS").mkdir()
    for f in src.glob("*.pdf"):
        f.unlink()
    _bank_letter(src / "auszug1.pdf", _logo_png(), "088208127645")
    s = Session(profile="P", use_ocr=False)
    s.analyze(s.collect(src))
    d = s.docs[0]
    assert d.values["Lieferant"] != "UBS"                     # Schriftzug nur im Logo-Bild
    s.set_value(0, "Lieferant", "UBS")
    s.set_checked(0, True)
    s.file(archive=False)
    assert d.status == "abgelegt"
    logos = load_learned()["_logos"]
    assert [v["lieferant"] for v in logos.values()] == ["UBS"]
    # naechster Auszug: Logo etwas kleiner/verschoben -> UBS erkannt
    _bank_letter(src / "auszug2.pdf", _logo_png(), "088208127645", logo_rect=(50, 30, 186, 78))
    s2 = Session(profile="P", use_ocr=False)
    s2.analyze([src / "auszug2.pdf"])
    d2 = s2.docs[0]
    assert d2.values["Lieferant"] == "UBS" and d2.row["supplier"].source == "gelernt (Logo)"
    from app.explain import explain
    e = {x.key: x for x in explain(d2.row, d2.values, d2.detected, s2.doctypes, s2.categories)}["Lieferant"]
    assert "Logo" in e.reason and e.learned
    # in der Regel-Liste sichtbar, Umbenennen zieht mit, Loeschen entfernt
    from app import lists
    assert any(r["art"] == "Logo" and r["dann"] == "UBS" for r in lists.learned_rules())
    lists.save_learned_rules(lists.learned_rules())
    assert [v["lieferant"] for v in load_learned()["_logos"].values()] == ["UBS"]
    lists.rename_supplier("UBS", "UBS Switzerland AG")
    assert [v["lieferant"] for v in load_learned()["_logos"].values()] == ["UBS Switzerland AG"]
    lists.delete_supplier("UBS Switzerland AG")
    assert not load_learned().get("_logos")


def test_supplier_from_logo_text_ocr(tmp_path, monkeypatch):
    from app.session import Session
    abl, src = _session_setup(tmp_path, monkeypatch)
    if not Settings.load().tesseract_cmd:
        pytest.skip("Tesseract fehlt")
    (abl / "UBS").mkdir()
    for f in src.glob("*.pdf"):
        f.unlink()
    _bank_letter(src / "auszug.pdf", _logo_png(), "088208127645")
    s = Session(profile="P", use_ocr=True)
    s.analyze(s.collect(src))
    d = s.docs[0]
    assert d.values["Lieferant"] == "UBS" and d.row["supplier"].source == "Logo (Schriftzug)"


# ---------- KI (Ollama, hier nachgebildet), Logo per Markieren, Listen-Datei, Archiv-Sperre ----------
class _FakeOllama:
    """Kleiner HTTP-Server wie Ollama: /api/tags und /api/chat (Antwort einstellbar)."""

    def __init__(self, answer: dict, models=("qwen2.5:7b", "qwen2.5vl:7b")):
        import http.server
        import json as _json
        import threading
        self.answer, self.requests = answer, []
        self.shows, self.show_delay, self.digest_suffix = [], 0.0, ""
        outer = self

        class H(http.server.BaseHTTPRequestHandler):
            def log_message(self, *a):
                pass

            def _send(self, obj):
                body = _json.dumps(obj).encode()
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

            def do_GET(self):
                self._send({"models": [{"name": m, "digest": "sha256:" + m + outer.digest_suffix} for m in models]})

            def do_POST(self):
                data = _json.loads(self.rfile.read(int(self.headers["Content-Length"])))
                if self.path.endswith("/api/show"):          # Faehigkeiten: 'vl'/'3.5' verstehen Bilder
                    name = data.get("model", "")
                    outer.shows.append(name)
                    if outer.show_delay:
                        import time as _t
                        _t.sleep(outer.show_delay)
                    caps = ["embedding"] if "embed" in name else (
                        ["completion"] + (["vision"] if ("vl" in name or "3.5" in name) else []))
                    self._send({"capabilities": caps})
                    return
                outer.requests.append(data)
                ans = outer.answer(data) if callable(outer.answer) else outer.answer
                self._send({"message": {"role": "assistant", "content": _json.dumps(ans)}})
        self.srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), H)
        self.url = f"http://127.0.0.1:{self.srv.server_address[1]}"
        threading.Thread(target=self.srv.serve_forever, daemon=True).start()

    def close(self):
        self.srv.shutdown()


def _ki_settings(url, vision="qwen2.5vl:7b"):
    st = Settings.load()
    st.ollama_url, st.ollama_vision_model, st.ki_modus = url, vision, "auto"
    st.save()
    return st


def test_ki_vision_reads_document_without_text(tmp_path, monkeypatch):
    from app.session import Session
    abl, src = _session_setup(tmp_path, monkeypatch)
    (abl / "UBS").mkdir()
    for f in src.glob("*.pdf"):
        f.unlink()
    import pymupdf
    d = pymupdf.open()                                         # nur ein Bild (Foto), kein Text
    pg = d.new_page()
    pg.insert_image(pg.rect, stream=_logo_png())
    d.save(str(src / "foto.pdf"))
    srv = _FakeOllama({"dokumenttyp": "Kontoauszug", "ersteller": "UBS Switzerland AG", "leistung": "",
                       "kategorie": "Bank & Karten", "nummer": "", "datum": "30.06.2026", "betrag": "",
                       "sicherheit": 0.9})
    try:
        _ki_settings(srv.url)
        s = Session(profile="P", use_ocr=False)
        s.analyze(s.collect(src))
        doc = s.docs[0]
        req = srv.requests[-1]
        assert req["model"] == "qwen2.5vl:7b" and req["messages"][1]["images"]      # Seitenbild geschickt
        assert "UBS" in req["messages"][1]["content"]                               # bekannte Lieferanten
        assert doc.values["Lieferant"] == "UBS" and doc.values["Typ"] == "Kontoauszug"
        assert doc.values["Datum"] == "2026.06.30" and doc.row["fields"]["Datum"].hint == "KI (Bild)"
    finally:
        srv.close()


def test_ki_learns_from_corrections_via_examples(tmp_path, monkeypatch):
    import json
    from app.llm import examples
    from app.session import Session
    abl, src = _session_setup(tmp_path, monkeypatch)
    s = Session(profile="P", use_ocr=False)
    s.analyze(s.collect(src))
    d = s.docs[1]
    s.set_value(1, "Leistung", "Halbtax-Abo 2. Klasse")
    s.set_checked(1, True)
    s.file(archive=False)
    ex = examples.load()
    assert len(ex) == 1 and ex[0]["werte"]["Leistung"] == "Halbtax-Abo 2. Klasse"
    assert examples.similar(d.row["text"], "SBB")[0]["werte"]["Lieferant"] == "SBB"
    out = tmp_path / "train.jsonl"
    assert examples.export_training(out, s.category_names(), s.doctype_names()) == 1
    msg = json.loads(out.read_text(encoding="utf-8").splitlines()[0])["messages"]
    assert [m["role"] for m in msg] == ["system", "user", "assistant"]
    assert json.loads(msg[2]["content"])["leistung"] == "Halbtax-Abo 2. Klasse"
    # naechste Anfrage an die KI enthaelt das Beispiel
    srv = _FakeOllama({"dokumenttyp": "Rechnung", "ersteller": "SBB", "leistung": "Halbtax-Abo 2. Klasse",
                       "kategorie": "ÖV", "nummer": "2026-002", "datum": "01.12.2026", "betrag": "190",
                       "sicherheit": 0.8})
    try:
        _ki_settings(srv.url, vision="")
        s2 = Session(profile="P", use_ocr=False)
        s2.analyze(s2.collect(src))
        g = s2.ask_ki(1)
        req = srv.requests[-1]
        assert "Beispiele bereits geprüfter Dokumente" in req["messages"][1]["content"]
        assert "images" not in req["messages"][1]                                    # ohne Bildmodell: nur Text
        assert g.name == "Halbtax-Abo 2. Klasse" and g.amount == "190.00" and g.date == "2026.12.01"
    finally:
        srv.close()


def test_gui_ki_button_and_logo_pick_and_clear(tmp_path, monkeypatch):
    app = _qt()
    import time
    from PySide6.QtWidgets import QDialog, QMessageBox
    from app.gui.main import MainWindow
    monkeypatch.setattr(QMessageBox, "question", lambda *a, **k: QMessageBox.StandardButton.Yes)
    abl, src = _session_setup(tmp_path, monkeypatch)
    (abl / "UBS").mkdir()
    _bank_letter(src / "zz_ubs.pdf", _logo_png(), "088208127645")
    srv = _FakeOllama(lambda req: {"name": "UBS Switzerland AG", "sicherheit": 0.9} if "name" in
                      req["format"]["properties"] else
                      {"dokumenttyp": "Rechnung", "ersteller": "SBB", "leistung": "GA 2. Klasse", "kategorie": "ÖV",
                       "nummer": "", "datum": "", "betrag": "", "sicherheit": 0.7})
    try:
        _ki_settings(srv.url)
        w = MainWindow(profile="P", use_ocr=False)
        w.session.input_dir = src
        w.run(wait=True)
        w._update_ki_menu()
        assert w.act_ki_vision.text() == "Bildmodell: qwen2.5vl:7b…" and w.ki_actions["auto"].isChecked()

        def wait(pred, sec=10):
            end = time.time() + sec
            while time.time() < end and not pred():
                app.processEvents()
                time.sleep(0.05)
        # KI fragen: Vorschlag uebernehmen
        w.table.selectRow(1)
        w.show_doc(1)

        from app.gui.ki_compare import KiCompareDialog

        def make(row, autostart=False):
            dlg = KiCompareDialog(w.session, row, w, autostart=autostart)
            dlg.wait_models()

            def run():                                    # statt exec: warten, Wert waehlen, uebernehmen
                wait(lambda: dlg.worker is not None and not dlg.worker.isRunning() and dlg.results)
                app.processEvents()
                dlg.pick("Leistung", 1)
                dlg.apply()
                return QDialog.DialogCode.Accepted
            dlg.exec = run
            return dlg
        monkeypatch.setattr(w, "_make_compare_dialog", make)
        w.ask_ki()
        assert w.session.docs[1].values["Leistung"] == "GA 2. Klasse"
        # Feld leeren
        w.clear_field("Leistung")
        assert w.session.docs[1].values["Leistung"] == ""
        w.undo()
        assert w.session.docs[1].values["Leistung"] == "GA 2. Klasse"
        # Logo markieren (kein Text): Texterkennung, sonst Bildmodell
        row = next(i for i, d in enumerate(w.session.docs) if d.label.startswith("zz_ubs"))
        w.table.selectRow(row)
        w.show_doc(row)
        import app.recognition.logo as logo_mod
        monkeypatch.setattr(logo_mod, "_ocr", lambda *a, **k: "")          # Schriftzug nicht lesbar
        w.start_pick("Lieferant")
        gp = next(i for i, (r, p) in enumerate(w._gp) if r == row)
        w._picked(gp, (60, 40, 230, 100))
        wait(lambda: getattr(w, "_logo_worker", None) is None)
        assert w.session.docs[row].values["Lieferant"] == "UBS"
        assert any("images" in r["messages"][-1] and "name" in r["format"]["properties"] for r in srv.requests)
        w.close()
    finally:
        srv.close()


def test_dropdowns_follow_list_file_changes(tmp_path, monkeypatch):
    app = _qt()
    import json
    from app.gui.main import MainWindow
    from app.recognition.category import categories_path
    abl, src = _session_setup(tmp_path, monkeypatch)
    w = MainWindow(profile="P", use_ocr=False)
    w.session.input_dir = src
    w.run(wait=True)
    w.table.selectRow(1)
    w.show_doc(1)
    assert str(categories_path()) in w.list_watcher.files()
    raw = json.loads(categories_path().read_text(encoding="utf-8"))
    raw["Haustiere"] = {"stark": ["tierarzt"], "leistungen": {"Impfung": ["impfung"]}}
    raw["ÖV"]["leistungen"]["Swiss Travel Pass"] = ["travel pass"]
    categories_path().write_text(json.dumps(raw, ensure_ascii=False), encoding="utf-8")
    w._lists_changed_on_disk()                                 # (sonst vom Dateiwaechter ausgeloest)
    items = lambda k: [w.inputs[k].itemText(i) for i in range(w.inputs[k].count())]
    assert "Haustiere" in items("Leistungsart")
    assert w.inputs["Leistungsart"].currentText() == "ÖV" and "Swiss Travel Pass" in items("Leistung")
    w.close()


def test_archive_retries_when_file_briefly_locked(tmp_path, monkeypatch):
    import shutil
    from app.storage import writer as wmod
    from app.storage.writer import Writer
    from app.gui.preload import DocCache
    src = tmp_path / "a.pdf"
    make_pdf(src, ["Rechnung 1"])
    c = DocCache()
    doc = c.get(src)
    assert doc.page_count == 1 and not doc.name                 # aus dem Speicher: Datei nicht offen
    real, calls, released = shutil.move, [], []

    def flaky(a, b):
        calls.append(a)
        if len(calls) == 1:
            e = PermissionError(13, "Der Prozess kann nicht auf die Datei zugreifen")
            e.winerror = 32
            raise e
        return real(a, b)
    monkeypatch.setattr(wmod.shutil, "move", flaky)
    monkeypatch.setattr(Writer, "RETRY_DELAYS", (0.01, 0.01, 0.01))
    w = Writer(tmp_path / "Ablage")
    w.release = lambda p: released.append(p)
    res = w.archive(src, tmp_path / "Archiv")
    assert res.status == "archiviert" and len(calls) == 2 and released == [src]


# ---------- Seitenaufbau: Schriftgroesse und Lage ----------
def _headline_pdf(path, title="Zahnreinigung und Kontrolle", logo="AVADENT", firm="Zahnarztpraxis Muster AG"):
    import pymupdf
    d = pymupdf.open()
    p = d.new_page()
    p.insert_text((50, 60), logo, fontsize=30)                         # Logo-Schriftzug im Briefkopf
    p.insert_text((50, 85), f"{firm}, Bahnhofstrasse 1, 8000 Zürich", fontsize=8)
    p.insert_text((50, 150), "Herr Markus Muster", fontsize=10)
    p.insert_text((50, 163), "Baumgartenweg 1", fontsize=10)
    p.insert_text((50, 176), "5300 Turgi", fontsize=10)
    p.insert_text((50, 260), "Rechnung Nr. 2026-0815", fontsize=14)
    if title:
        p.insert_text((50, 290), title, fontsize=20)
    y = 330
    for t in ["Datum: 01.12.2026", "Sehr geehrter Herr Muster", "Wir danken Ihnen fuer Ihren Besuch.",
              "Behandlung gemaess Tarif, siehe Rueckseite.", "Total CHF 180.00"]:
        p.insert_text((50, y), t, fontsize=10)
        y += 14
    d.save(str(path))


def test_pagelayout_describe_and_headline(tmp_path):
    from app.cli import page_layout
    from app.recognition.pagelayout import clean_headline, describe, find_headline
    from app.settings import Settings
    f = tmp_path / "a.pdf"
    _headline_pdf(f)
    lay = page_layout(f, 1, Settings.load(), False)
    txt = describe(lay)
    assert "| GROSS x2.0 | Zahnreinigung und Kontrolle" in txt
    assert txt.splitlines()[0].startswith("oben links") and "GROSS" in txt.splitlines()[0]   # Logo oben
    assert "|            | Baumgartenweg 1" in txt                                           # normale Schrift
    hit = find_headline(lay, ["Zahnarztpraxis Muster"])
    assert hit[0] == "Zahnreinigung und Kontrolle" and 1.9 < hit[1] < 2.1
    # ohne Leistungs-Ueberschrift: 'Rechnung Nr. ...' ist nur Dokumenttyp, Logo/Firma zaehlt nicht
    _headline_pdf(f, title="")
    assert find_headline(page_layout(f, 1, Settings.load(), False), ["Zahnarztpraxis Muster"]) is None
    _headline_pdf(f, title="Zahnarztpraxis Muster")
    assert find_headline(page_layout(f, 1, Settings.load(), False), ["Zahnarztpraxis Muster AG"]) is None
    assert clean_headline("Rechnung 2026-77: Reifenwechsel") == "Reifenwechsel"
    assert clean_headline("2. Klasse GA") == "2. Klasse GA" and clean_headline("Faktura 12345") == ""


def test_headline_becomes_service_and_goes_to_ki(tmp_path, monkeypatch):
    from app.session import Session
    abl, src = _session_setup(tmp_path, monkeypatch)
    for f in src.glob("*.pdf"):
        f.unlink()
    _headline_pdf(src / "praxis.pdf", title="Schienenanpassung Nacht")
    s = Session(profile="P", use_ocr=False)
    s.analyze(s.collect(src))
    d = s.docs[0]
    assert d.values["Leistung"] == "Schienenanpassung Nacht"
    assert d.row["service"].confidence >= 0.6           # Betreff und groesste Schrift stimmen ueberein
    import app.recognition.service as svc_mod
    monkeypatch.setattr(svc_mod, "find_subject", lambda *a, **k: None)     # nur die Ueberschrift
    s2 = Session(profile="P", use_ocr=False)
    s2.analyze(s2.collect(src))
    assert s2.docs[0].values["Leistung"] == "Schienenanpassung Nacht"
    assert s2.docs[0].row["service"].source.startswith("groesste Schrift")
    srv = _FakeOllama({"dokumenttyp": "Rechnung", "ersteller": "Zahnarztpraxis Muster",
                       "leistung": "Schienenanpassung Nacht", "kategorie": "Sonstiges", "nummer": "",
                       "datum": "", "betrag": "", "sicherheit": 0.8})
    try:
        s.settings = _ki_settings(srv.url, vision="")
        s.ask_ki(0)
        prompt = srv.requests[-1]["messages"][1]["content"]
        assert "Seitenaufbau der ersten Seite" in prompt
        assert "GROSS x2.0 | Schienenanpassung Nacht" in prompt
        assert "groesste Ueberschrift" in prompt
    finally:
        srv.close()


def test_ki_without_thinking_and_fallback(monkeypatch):
    import json
    import urllib.error
    from app.llm import ollama
    from app.settings import Settings
    sent = []

    def post(url, payload, timeout):
        sent.append(dict(payload))
        if payload.get("think") is False and len(sent) == 1:
            raise urllib.error.HTTPError(url, 400, "think not supported", {}, None)   # alte Ollama-Version
        ans = {"dokumenttyp": "Rechnung", "ersteller": "SBB", "leistung": "GA", "kategorie": "ÖV",
               "nummer": "", "datum": "", "betrag": "", "sicherheit": 0.9}
        return {"message": {"content": "<think>hmm, eine Rechnung ...</think>\n" + json.dumps(ans)}}
    monkeypatch.setattr(ollama, "_post", post)
    g = ollama.suggest_service("Rechnung SBB GA 2. Klasse " * 5, ["ÖV"], settings=Settings())
    assert sent[0]["think"] is False and "think" not in sent[1]       # erst ohne Nachdenken, dann ohne Schalter
    assert g.name == "GA" and g.supplier == "SBB"                     # <think>-Teil abgeschnitten


def test_pruefen_compares_models(tmp_path, monkeypatch, capsys):
    from app import pruefen
    seen = []
    real = pruefen.compare

    def spy(rows, pdf_dir, ablage, use_ocr=True, ki_mode="aus", models=None):
        from app.settings import Settings
        seen.append((ki_mode, models))
        return {"stats": {}, "diffs": [], "missing": [], "files": 0, "ki": None}
    monkeypatch.setattr(pruefen, "compare", spy)
    monkeypatch.setattr(pruefen, "print_report", lambda *a, **k: None)
    soll = tmp_path / "soll.csv"
    soll.write_text("Datei;Seiten\n", encoding="utf-8-sig")
    pruefen.main([str(soll), "--ki-immer", "--modell", "qwen3.5:9b", "--bildmodell", "-"])
    assert seen[-1] == ("immer", {"ollama_model": "qwen3.5:9b", "ollama_vision_model": ""})
    pruefen.main([str(soll), "--bildmodell", "qwen3-vl:4b-instruct"])
    assert seen[-1] == ("auto", {"ollama_model": None, "ollama_vision_model": "qwen3-vl:4b-instruct"})
    assert "Bildmodell qwen3-vl:4b-instruct" in capsys.readouterr().out


def test_kivergleich_table_and_hints(tmp_path, monkeypatch, capsys):
    from app import kivergleich, pruefen
    abl, src = _session_setup(tmp_path, monkeypatch)
    pdf = sorted(src.glob("*.pdf"))[0]
    srv = _FakeOllama(lambda req: {"dokumenttyp": "Rechnung", "ersteller": "SBB " + req["model"],
                                   "leistung": "GA", "kategorie": "ÖV", "nummer": "77", "datum": "01.12.2026",
                                   "betrag": "12.5", "sicherheit": 0.8})
    try:
        _ki_settings(srv.url, vision="")
        assert kivergleich.main([str(pdf), "--modelle", "qwen2.5:7b+qwen2.5vl:7b", "qwen3.5:4b", "--no-ocr",
                                 "--ablage", str(abl), "--breite", "40"]) == 0
        out = capsys.readouterr().out
        assert "Regeln (ohne KI)" in out and "| qwen3.5:4b" in out
        assert "SBB qwen2.5vl:7b" in out and "SBB qwen3.5:4b" in out          # Bildmodell bzw. ein Modell fuer beides
        assert "2026.12.01" in out and "12.50" in out and "(Bild)" in out
        models = [r["model"] for r in srv.requests]
        assert models == ["qwen2.5vl:7b", "qwen3.5:4b"] * (len(models) // 2) and all(r["think"] is False
                                                                                       for r in srv.requests)
        kivergleich.main([str(pdf), "--modelle", "qwen2.5:7b", "--ohne-bild", "--no-ocr"])
        assert srv.requests[-1]["model"] == "qwen2.5:7b" and "images" not in srv.requests[-1]["messages"][1]
    finally:
        srv.close()
    # Tippfehler im Namen: aehnliche Dateien vorschlagen
    assert kivergleich.main([str(pdf.with_name(pdf.stem + "x.pdf")), "--modelle", "a"]) == 2
    assert f"aehnliche Dateien im Ordner: {pdf.name}" in capsys.readouterr().out
    # PDF an app.pruefen: Hinweis auf kivergleich
    assert pruefen.main([str(pdf), "--ki-immer"]) == 2
    assert "python -m app.kivergleich" in capsys.readouterr().out


def test_ki_reports_reason_and_reads_messy_json(monkeypatch):
    import io
    import json
    import urllib.error
    from app.llm import ollama
    from app.settings import Settings
    ans = {"dokumenttyp": "Rechnung", "ersteller": "UBS", "leistung": "Depotgebühr", "kategorie": "ÖV",
           "nummer": "", "datum": "", "betrag": "", "sicherheit": 0.7}
    replies = iter([
        {"message": {"content": "Hier ist das Ergebnis:\n```json\n" + json.dumps(ans) + "\n```"}},
        {"message": {"content": "", "thinking": json.dumps(ans)}},
        {"message": {"content": "Ich weiss es nicht."}},
        {"message": {"content": ""}, "done_reason": "length"},
    ])
    sent = []
    monkeypatch.setattr(ollama, "_post", lambda u, p, t: sent.append(p) or next(replies))
    st = Settings()
    assert ollama.suggest_service("x" * 100, ["ÖV"], settings=st).name == "Depotgebühr"   # ```json-Block
    assert sent[0]["options"]["num_ctx"] == 16384                                        # genug Kontext
    assert ollama.suggest_service("x" * 100, ["ÖV"], settings=st).supplier == "UBS"      # im Denk-Feld
    assert ollama.suggest_service("x" * 100, ["ÖV"], settings=st) is None
    assert ollama.last_problem.startswith("Antwort ist kein lesbares JSON: Ich weiss")
    assert ollama.suggest_service("x" * 100, ["ÖV"], settings=st) is None
    assert "leere Antwort" in ollama.last_problem and "length" in ollama.last_problem

    def boom(u, p, t):
        raise urllib.error.HTTPError(u, 500, "x", {}, io.BytesIO(b'{"error":"model requires more system memory"}'))
    monkeypatch.setattr(ollama, "_post", boom)
    assert ollama.suggest_service("x" * 100, ["ÖV"], settings=st) is None
    assert ollama.last_problem == "Ollama-Fehler 500 (qwen2.5:7b): model requires more system memory"


# ---------- KI-Vergleich in der Oberflaeche, Dateiliste, Fenster merken, XML je Profil ----------
def test_ki_compare_helpers():
    from app.gui.ki_compare import plan_jobs, score, similarity
    assert similarity("UBS", "UBS Switzerland AG", "Lieferant") == "gleich"        # Rechtsform/Land egal
    assert similarity("Credit Suisse", "Credit Suisse Private Banking", "Lieferant") == "aehnlich"
    assert similarity("Credit Suisse", "UBS", "Lieferant") == "anders"
    assert similarity("51.60", "51.6", "Betrag") == "gleich" and similarity("x", "", "Typ") == "leer"
    assert score({"Lieferant": "Credit Suisse", "Betrag": "51.60", "Nummer": ""},
                 {"Lieferant": "UBS", "Betrag": "51.6", "Nummer": "1"}) == (1, 2)
    vision = {"qwen3.5:9b": True, "qwen2.5:7b": False, "x": None}
    assert plan_jobs(["qwen3.5:9b", "qwen2.5:7b", "x"], "bild", vision) == [
        ("qwen3.5:9b (Bild)", "qwen3.5:9b", "qwen3.5:9b"), ("qwen2.5:7b (Text)", "qwen2.5:7b", ""),
        ("x (Bild)", "x", "x")]
    assert [j[0] for j in plan_jobs(["qwen3.5:9b"], "beides", vision)] == ["qwen3.5:9b (Bild)", "qwen3.5:9b (Text)"]
    assert plan_jobs(["qwen3.5:9b"], "text", vision) == [("qwen3.5:9b (Text)", "qwen3.5:9b", "")]


def test_gui_ki_compare_dialog(tmp_path, monkeypatch):
    app = _qt()
    import time
    from PySide6.QtCore import Qt as _Qt
    from app.gui.main import MainWindow
    abl, src = _session_setup(tmp_path, monkeypatch)
    answers = {"qwen3.5:9b": "SBB", "qwen2.5:7b": "Swisscom"}
    srv = _FakeOllama(lambda req: {"dokumenttyp": "Rechnung", "ersteller": answers.get(req["model"], "SBB"),
                                   "leistung": "", "kategorie": "ÖV", "nummer": "", "datum": "", "betrag": "",
                                   "sicherheit": 0.7},
                      models=("nomic-embed-text", "qwen2.5:7b", "qwen3.5:9b"))
    try:
        _ki_settings(srv.url, vision="")
        w = MainWindow(profile="P", use_ocr=False)
        w.session.input_dir = src
        w.run(wait=True)
        w.table.selectRow(1)
        w.show_doc(1)
        dlg = w._make_compare_dialog(1)
        dlg.wait_models()
        names = [dlg.models.item(k).text() for k in range(dlg.models.count())]
        assert names == ["qwen2.5:7b", "qwen3.5:9b  (Bild)"]                 # Embedding-Modell weggelassen
        dlg._check_all(True)
        dlg.variant.setCurrentIndex(2)                                       # beides
        dlg.start()
        end = time.time() + 15
        while time.time() < end and dlg.worker.isRunning():
            app.processEvents()
            time.sleep(0.05)
        app.processEvents()
        heads = [dlg.table.horizontalHeaderItem(c).text() for c in range(dlg.table.columnCount())]
        assert heads[0] == "Aktuell (Maske)" and len(heads) == 4            # 2.5 nur Text, 3.5 Bild + Text
        assert heads[1].startswith("qwen2.5:7b (Text)") and heads[2].startswith("qwen3.5:9b (Bild)")
        from app.gui.ki_compare import ROWS
        sup = lambda c: dlg.table.item(ROWS.index("Lieferant"), c)           # noqa: E731
        assert sup(1).text() in ("Swisscom", "✔ Swisscom") and sup(2).text() == "SBB"
        assert sup(2).background().color().name() == "#c8f0c8" and sup(1).background().color().name() == "#f6cccc"
        hits = [int(h.split("\n")[1].split("/")[0]) for h in heads[1:]]
        assert hits[1] == hits[0] + 1                                       # Lieferant trifft nur bei 3.5
        assert any("images" in r["messages"][1] for r in srv.requests if r["model"] == "qwen3.5:9b")
        assert not any("images" in r["messages"][1] for r in srv.requests if r["model"] == "qwen2.5:7b")
        got = []
        dlg.useModel.connect(lambda k, n: got.append((k, n)))
        dlg.table.selectColumn(2)
        assert dlg.btn_image.isEnabled()
        dlg._use("bild")
        dlg.table.selectColumn(1)
        assert not dlg.btn_image.isEnabled()                                 # 2.5 versteht keine Bilder
        assert got == [("bild", "qwen3.5:9b")]
        dlg.reject()
        w.close()
    finally:
        srv.close()


def test_kivergleich_variants(tmp_path, monkeypatch, capsys):
    from app import kivergleich
    abl, src = _session_setup(tmp_path, monkeypatch)
    pdf = sorted(src.glob("*.pdf"))[0]
    srv = _FakeOllama({"dokumenttyp": "Rechnung", "ersteller": "SBB", "leistung": "GA", "kategorie": "ÖV",
                       "nummer": "", "datum": "", "betrag": "", "sicherheit": 0.8})
    try:
        _ki_settings(srv.url, vision="")
        kivergleich.main([str(pdf), "--modelle", "qwen3.5:9b", "--varianten", "beides", "--no-ocr", "--breite", "22"])
        out = capsys.readouterr().out
        assert "qwen3.5:9b (Bild)" in out and "qwen3.5:9b (Text)" in out
        with_img = ["images" in r["messages"][1] for r in srv.requests]
        assert with_img == [True, False]
    finally:
        srv.close()


def test_gui_file_list_copy_open_and_dialog_geometry(tmp_path, monkeypatch):
    app = _qt()
    from PySide6.QtCore import QUrl
    from PySide6.QtGui import QDesktopServices
    from app.gui.geometry import remember_geometry
    from app.gui.lists_dialog import ListsDialog
    from app.gui.main import MainWindow
    abl, src = _session_setup(tmp_path, monkeypatch)
    opened = []
    monkeypatch.setattr(QDesktopServices, "openUrl", staticmethod(lambda url: opened.append(url.toLocalFile())))
    w = MainWindow(profile="P", use_ocr=False)
    w.session.input_dir = src
    w.run(wait=True)
    w.table.selectRow(1)
    path = str(w.session.docs[1].parts[0].pdf)
    assert w.copy_doc_path() == path and QApplication_clip() == path
    w.table.doubleClicked.emit(w.model.index(1, 2))
    assert [Path(p) for p in opened] == [Path(path)]           # Windows: QUrl liefert C:/... mit /
    # Listenfenster: Groesse/Position bleiben
    d1 = ListsDialog([abl])
    remember_geometry(d1, "listen")
    d1.resize(700, 455)
    d1.move(40, 60)
    d1.reject()
    d2 = ListsDialog([abl])
    remember_geometry(d2, "listen")
    assert (d2.width(), d2.height()) == (700, 455)
    w.save_layout()                                        # Hauptfenster ueberschreibt die Dialoge nicht
    d3 = ListsDialog([abl])
    remember_geometry(d3, "listen")
    assert d3.width() == 700
    w.close()


def QApplication_clip():
    from PySide6.QtWidgets import QApplication
    return QApplication.clipboard().text()


def test_xml_setting_per_profile(tmp_path, monkeypatch):
    app = _qt()
    from app.gui.profiles_dialog import ProfilesDialog
    from app.profiles import load_profiles
    from app.session import Session
    abl, src = _session_setup(tmp_path, monkeypatch)
    st = Settings.load()
    st.profile["Q"] = {"empfaenger": [{"name": "Anna", "ablage": str(abl)}]}
    st.metadaten_xml = False
    st.save()
    s = Session(profile="P", use_ocr=False)
    assert not s.xml_on
    s.set_xml(True)
    assert Session(profile="P", use_ocr=False).xml_on and not Session(profile="Q", use_ocr=False).xml_on
    assert Settings.load().metadaten_xml is False
    dlg = ProfilesDialog()
    names = sorted(dlg.profiles, key=str.casefold)
    dlg.lst_prof.setCurrentRow(names.index("Q"))
    assert not dlg.chk_xml.isChecked()
    dlg.chk_xml.setChecked(True)
    dlg.lst_prof.setCurrentRow(names.index("P"))
    assert dlg.chk_xml.isChecked()
    dlg.accept()
    assert load_profiles(Settings.load())["Q"].metadaten_xml is True
    # Ablegen mit XML (Profil P)
    s = Session(profile="P", use_ocr=False)
    s.analyze(s.collect(src))
    s.set_checked(0, True)
    s.file(archive=False)
    assert s.docs[0].xml and s.docs[0].xml.exists()


# ---------- Gegenwoerter aus Korrekturen, Gelerntes zuruecksetzen ----------
def _neg_categories():
    return {"Steuern": {"stark": ["steuer"], "leistungen": {
        "Provisorische Steuerrechnung {Jahr}": ["steuerrechnung"],
        "Definitive Steuerrechnung {Jahr}": ["definitive"]}}}


def _neg_examples():
    base = "Gemeinde Turgi Steueramt Steuerrechnung Staats- und Gemeindesteuern Steuerperiode "
    return [
        {"text": base + "definitive Veranlagung Nachzahlung Verzugszins", "werte": {
            "Lieferant": "Gemeinde Turgi", "Leistung": "Definitive Steuerrechnung 2024"},
         "erkannt": {"Leistung": "Provisorische Steuerrechnung 2024"}},
        {"text": base + "definitive Schlussabrechnung Rueckerstattung Verzugszins", "werte": {
            "Lieferant": "Gemeinde Turgi", "Leistung": "Definitive Steuerrechnung 2023"},
         "erkannt": {"Leistung": "Provisorische Steuerrechnung 2023"}},
        {"text": base + "provisorische Rechnung Ratenzahlung Akontozahlung", "werte": {
            "Lieferant": "Gemeinde Turgi", "Leistung": "Provisorische Steuerrechnung 2025"}},
    ]


def test_negatives_suggest_and_apply():
    from app.recognition.negatives import apply, suggest
    from app.recognition.service import find_service
    cats = _neg_categories()
    sug = suggest(_neg_examples(), cats)
    assert sug and all(s.service == "Provisorische Steuerrechnung {Jahr}" for s in sug)
    first = sug[0]
    assert first.word == "definitive" and first.keyword_of == "Definitive Steuerrechnung 2024"
    assert first.wrong == 2 and first.right == 1 and "in keinem der 1 richtigen" in first.reason
    words = [s.word for s in sug]
    assert "verzugszins" in words                               # in beiden falschen, nie im richtigen
    assert not set(words) & {"ratenzahlung", "steueramt", "steuerrechnung"}    # im richtigen bzw. Stichwort
    assert apply(cats, [first]) == 1 and apply(cats, [first]) == 0             # doppelt: nicht nochmals
    assert cats["Steuern"]["leistungen"]["Provisorische Steuerrechnung {Jahr}"] == ["steuerrechnung", "!definitive"]
    text = "Steueramt Turgi Steuerrechnung 2024 definitive Veranlagung"
    from app.recognition.category import CategoryGuess
    g = find_service(text, CategoryGuess("Steuern", 0.9, []), cats, "2024")
    assert g.name == "Definitive Steuerrechnung 2024"           # Gegenwort wirkt


def test_examples_store_detected_and_lists_dialog_negatives(tmp_path, monkeypatch):
    app = _qt()
    import json
    from app.gui.lists_dialog import ListsDialog
    from app.llm import examples
    from app.recognition.category import categories_path
    abl, src = _session_setup(tmp_path, monkeypatch)
    assert examples.add("x " * 40, {"Lieferant": "A", "Leistung": "Neu"}, {"Leistung": "Alt", "Typ": "Rechnung"})
    assert examples.load()[-1]["erkannt"] == {"Leistung": "Alt", "Typ": "Rechnung"}
    examples.clear()
    for e in _neg_examples():
        examples.add(e["text"], e["werte"], e.get("erkannt"))
    from app.recognition.category import load_categories
    load_categories()                                          # legt kategorien.json an
    raw = json.loads(categories_path().read_text(encoding="utf-8"))
    raw.update(_neg_categories())
    categories_path().write_text(json.dumps(raw, ensure_ascii=False), encoding="utf-8")
    dlg = ListsDialog([abl])
    assert dlg.suggest_negatives(ask=False) == 1               # vorangekreuzt: nur 'definitive'
    dlg.accept()
    raw = json.loads(categories_path().read_text(encoding="utf-8"))
    assert "!definitive" in raw["Steuern"]["leistungen"]["Provisorische Steuerrechnung {Jahr}"]


def test_reset_learned_with_backup_and_restore(tmp_path, monkeypatch):
    import json
    from app import reset
    from app.llm import examples
    from app.pdf.tables import templates_path
    from app.recognition.learned import load_learned, save_learned
    _session_setup(tmp_path, monkeypatch)
    save_learned({"SBB": {"Leistung": [{"wenn": "", "dann": "GA"}]}, "Swisscom": {"Datum": {"label": "Datum"}},
                  "_iban": {"CH1": "SBB", "CH2": "Swisscom"},
                  "_logos": {"abc": {"lieferant": "SBB"}, "def": {"lieferant": "Swisscom"}}})
    templates_path().write_text(json.dumps({"SBB": {"spalten": []}}), encoding="utf-8")
    examples.add("Text SBB " * 10, {"Lieferant": "SBB"})
    examples.add("Text Swisscom " * 10, {"Lieferant": "Swisscom"})
    assert reset.counts("SBB") == {"regeln": 1, "iban": 1, "logos": 1, "beispiele": 1, "tabellen": 1}
    folder, removed = reset.reset({"regeln", "iban", "logos", "beispiele", "tabellen"}, "SBB")
    assert removed == {"regeln": 1, "iban": 1, "logos": 1, "beispiele": 1, "tabellen": 1}
    data = load_learned()
    assert "SBB" not in data and "Swisscom" in data and data["_iban"] == {"CH2": "Swisscom"}
    assert list(data["_logos"]) == ["def"] and [e["werte"]["Lieferant"] for e in examples.load()] == ["Swisscom"]
    assert (folder / "gelernt.json").exists() and (folder / "ki_beispiele.jsonl").exists()
    reset.reset({"regeln", "iban", "logos"})                     # alle
    data = load_learned()
    assert not [k for k in data if not k.startswith("_hinweis")]
    assert len(examples.load()) == 1                             # Beispiele nicht gewaehlt: bleiben
    reset.restore(folder)                                        # erste Sicherung zurueck
    assert "SBB" in load_learned() and len(examples.load()) == 2


def test_gui_reset_dialog(tmp_path, monkeypatch):
    app = _qt()
    from PySide6.QtWidgets import QDialog, QMessageBox
    from app.gui.main import MainWindow
    from app.recognition.learned import load_learned, save_learned
    abl, src = _session_setup(tmp_path, monkeypatch)
    save_learned({"SBB": {"Leistung": [{"wenn": "", "dann": "GA"}]}, "_iban": {"CH1": "SBB"}})
    monkeypatch.setattr(QMessageBox, "question", lambda *a, **k: QMessageBox.StandardButton.Yes)
    w = MainWindow(profile="P", use_ocr=False)
    dlg_holder = {}

    def make():
        from app.gui.reset_dialog import ResetDialog
        d = ResetDialog(w.session.known_folders(), w)
        d.exec = lambda: QDialog.DialogCode.Accepted
        dlg_holder["d"] = d
        return d
    monkeypatch.setattr(w, "_make_reset_dialog", make)
    w.reset_learned()
    d = dlg_holder["d"]
    assert "(1)" in d.checks["regeln"].text()
    assert "SBB" not in load_learned() and "Sicherung" in w.statusBar().currentMessage()
    w.undo()                                                     # Strg+Z stellt Gelerntes wieder her
    assert "SBB" in load_learned()
    w.close()


# ---------- Bewertungen der KI-Modelle ----------
def test_ratings_summary_last_n(tmp_path, monkeypatch, capsys):
    from app import kivergleich
    from app.llm import ratings
    monkeypatch.setenv("RS_DATA_DIR", str(tmp_path / "data"))
    full = {"Lieferant": "gleich", "Leistung": "gleich"}
    half = {"Lieferant": "anders", "Leistung": "aehnlich"}
    for k in range(6):                                          # alt: schlecht, neu: gut
        ratings.add([ratings.make(f"r{k}", f"d{k}.pdf", "qwen3.5:9b", "Bild", half if k < 3 else full, 20 + k,
                                  note=2 if k < 3 else 5)])
    ratings.add([ratings.make("r9", "x.pdf", "qwen2.5:7b", "Text", {"Lieferant": "leer"}, 5.0)])
    items = ratings.load()
    for k, e in enumerate(items):                               # eindeutige Zeiten (Reihenfolge)
        e["zeit"] = f"2026-12-17T10:00:{k:02d}"
    allr = {r["modell"]: r for r in ratings.summary(0, items)}
    assert allr["qwen3.5:9b"]["anzahl"] == 6 and allr["qwen3.5:9b"]["prozent"] == 75.0
    assert allr["qwen3.5:9b"]["note"] == 3.5 and allr["qwen3.5:9b"]["felder"] == {"Lieferant": 50, "Leistung": 100}
    last3 = {r["modell"]: r for r in ratings.summary(3, items)}
    assert last3["qwen3.5:9b"]["prozent"] == 100.0 and last3["qwen3.5:9b"]["note"] == 5.0
    assert last3["qwen3.5:9b"]["sekunden"] == 24.0 and last3["qwen2.5:7b"]["prozent"] == 0.0
    assert [r["modell"] for r in ratings.summary(3, items)] == ["qwen3.5:9b", "qwen2.5:7b"]   # beste zuerst
    # gleicher Lauf nochmals gespeichert: ersetzt
    ratings.add([ratings.make("r9", "x.pdf", "qwen2.5:7b", "Text", {"Lieferant": "gleich"}, 5.0)])
    assert len(ratings.load()) == 7
    assert kivergleich.main(["--auswertung", "--letzte", "3"]) == 0
    out = capsys.readouterr().out
    assert "letzten 3" in out and "qwen3.5:9b" in out and "100.0%" in out


def test_gui_compare_save_ratings_and_stats(tmp_path, monkeypatch):
    app = _qt()
    import time
    from app.gui.ki_compare import RatingsDialog
    from app.gui.main import MainWindow
    from app.llm import ratings
    abl, src = _session_setup(tmp_path, monkeypatch)
    srv = _FakeOllama(lambda req: {"dokumenttyp": "Rechnung", "ersteller": "SBB" if "3.5" in req["model"] else "Swisscom",
                                   "leistung": "", "kategorie": "ÖV", "nummer": "", "datum": "", "betrag": "",
                                   "sicherheit": 0.7}, models=("qwen2.5:7b", "qwen3.5:9b"))
    try:
        _ki_settings(srv.url, vision="")
        w = MainWindow(profile="P", use_ocr=False)
        w.session.input_dir = src
        w.run(wait=True)
        w.table.selectRow(1)
        w.show_doc(1)
        dlg = w._make_compare_dialog(1)
        dlg.wait_models()
        dlg._check_all(True)
        dlg.start()
        end = time.time() + 15
        while time.time() < end and dlg.worker.isRunning():
            app.processEvents()
            time.sleep(0.05)
        app.processEvents()
        assert dlg.btn_save.isEnabled()
        dlg.set_note(1, 2)
        dlg.set_note(2, 5)
        assert dlg.save_ratings() == 2
        assert dlg.save_ratings() == 2 and len(ratings.load()) == 2          # gleicher Lauf: ersetzt
        by = {e["modell"]: e for e in ratings.load()}
        assert by["qwen3.5:9b"]["variante"] == "Bild" and by["qwen3.5:9b"]["note"] == 5
        assert by["qwen2.5:7b"]["variante"] == "Text" and by["qwen2.5:7b"]["felder"]["Lieferant"] == "anders"
        assert by["qwen3.5:9b"]["felder"]["Lieferant"] == "gleich"
        st = RatingsDialog(dlg)
        assert st.table.item(0, 0).text() == "qwen3.5:9b"                   # beste zuerst
        st.last.setValue(1)
        assert st.table.rowCount() == 2
        dlg.reject()
        w.close()
    finally:
        srv.close()


# ---------- Lernen mit der KI-Bilderkennung und aus der Ablage ----------
def _ubs_letter_with_text(path):
    import pymupdf
    _bank_letter(path, _logo_png(), "088208127645")
    d = pymupdf.open(str(path))
    d[0].insert_text((300, 88), "UBS Switzerland AG, Bahnhofstrasse 45, 8001 Zürich", fontsize=10)
    d.save(str(path) + ".tmp.pdf")
    d.close()
    import os
    os.replace(str(path) + ".tmp.pdf", str(path))


def test_logo_learned_when_ki_image_and_rules_agree(tmp_path, monkeypatch):
    from app.recognition.learned import load_learned
    from app.session import Session
    abl, src = _session_setup(tmp_path, monkeypatch)
    (abl / "UBS").mkdir()
    for f in src.glob("*.pdf"):
        f.unlink()
    _ubs_letter_with_text(src / "ubs.pdf")
    srv = _FakeOllama({"dokumenttyp": "Kontoauszug", "ersteller": "UBS Switzerland AG", "leistung": "",
                       "kategorie": "Bank & Karten", "nummer": "", "datum": "", "betrag": "", "sicherheit": 0.9})
    try:
        st = _ki_settings(srv.url)
        st.ki_modus = "immer"
        st.save()
        s = Session(profile="P", use_ocr=False)
        s.analyze(s.collect(src))
        assert s.docs[0].values["Lieferant"] == "UBS"
        logos = load_learned().get("_logos") or {}
        assert [e["lieferant"] for e in logos.values()] == ["UBS"]
        assert s.ki_learned == ["Logo für UBS gelernt (KI-Bild und Regeln einig)"]
        # zweites Mal: Logo schon bekannt -> nichts Neues
        s2 = Session(profile="P", use_ocr=False)
        s2.analyze(s2.collect(src))
        assert s2.docs[0].values["Lieferant"] == "UBS" and not s2.ki_learned
        # abgeschaltet: nichts lernen
        from app.recognition.learned import save_learned
        save_learned({})
        st = Settings.load()
        st.ki_logos_lernen = False
        st.save()
        s3 = Session(profile="P", use_ocr=False)
        s3.analyze(s3.collect(src))
        assert not (load_learned().get("_logos") or {}) and not s3.ki_learned
    finally:
        srv.close()


def test_logo_not_learned_when_ki_and_rules_disagree(tmp_path, monkeypatch):
    from app.recognition.learned import load_learned
    from app.session import Session
    abl, src = _session_setup(tmp_path, monkeypatch)
    (abl / "UBS").mkdir()
    (abl / "Credit Suisse").mkdir()
    for f in src.glob("*.pdf"):
        f.unlink()
    _ubs_letter_with_text(src / "ubs.pdf")
    srv = _FakeOllama({"dokumenttyp": "Kontoauszug", "ersteller": "Credit Suisse", "leistung": "",
                       "kategorie": "Bank & Karten", "nummer": "", "datum": "", "betrag": "", "sicherheit": 0.9})
    try:
        st = _ki_settings(srv.url)
        st.ki_modus = "immer"
        st.save()
        s = Session(profile="P", use_ocr=False)
        s.analyze(s.collect(src))
        assert not (load_learned().get("_logos") or {}) and not s.ki_learned     # nur eine Quelle: nicht lernen
    finally:
        srv.close()


def test_learn_logos_from_archive(tmp_path, monkeypatch):
    app = _qt()
    from app.gui.main import MainWindow
    from app.recognition.learned import load_learned
    from app.session import Session
    abl, src = _session_setup(tmp_path, monkeypatch)
    for name, logo in (("UBS", _logo_png()), ("Swisscom", _logo_png("SWC", (0.1, 0.2, 0.7)))):
        (abl / name / "2026").mkdir(parents=True)
        for k in range(3):
            _bank_letter(abl / name / "2026" / f"{name}_{k}.pdf", logo, f"{k}")
    s = Session(profile="P", use_ocr=False)
    calls = []
    res = s.learn_logos_from_archive(2, lambda i, n, name: calls.append(name) or True)
    assert res["lieferanten"] == 2 and res["dateien"] == 4 and res["neu"] == 2 and not res["abgebrochen"]
    sups = sorted(e["lieferant"] for e in load_learned()["_logos"].values())
    assert sups == ["Swisscom", "UBS"] and "UBS" in calls
    # danach: Scan ohne Text nur mit Logo -> Lieferant ueber das Logo
    for f in src.glob("*.pdf"):
        f.unlink()
    import pymupdf
    d = pymupdf.open()
    p = d.new_page(width=595, height=842)
    p.insert_image(pymupdf.Rect(60, 40, 230, 100), stream=_logo_png("SWC", (0.1, 0.2, 0.7)))
    d.save(str(src / "scan.pdf"))
    s2 = Session(profile="P", use_ocr=False)
    s2.analyze(s2.collect(src))
    assert s2.docs[0].values["Lieferant"] == "Swisscom"
    # Abbrechen und Rueckgaengig in der Oberflaeche
    s.undo()
    assert not (load_learned().get("_logos") or {})
    res = s.learn_logos_from_archive(2, lambda i, n, name: False)
    assert res["abgebrochen"] and res["neu"] == 0


# ---------- Lernen beim Ablegen, alle Felder von der KI, KI fragen mit Uebernehmen ----------
def test_learn_when_checked(tmp_path, monkeypatch):
    from app.recognition.learned import load_learned
    from app.session import Session
    abl, src = _session_setup(tmp_path, monkeypatch)
    s = Session(profile="P", use_ocr=False)
    s.analyze(s.collect(src))
    s.set_value(1, "Leistung", "Halbtax Jahresabo")             # erkannt war 'Halbtax-Abo'
    s.set_checked(1, True)                                      # Geprueft: sofort gelernt (ohne Ablegen)
    rules = load_learned()["SBB"]["Leistung"]
    assert {"wenn": "Halbtax-Abo", "dann": "Halbtax Jahresabo"} in rules
    assert any("Halbtax Jahresabo" in m for m in s.auto_learned)
    s.auto_learned.clear()
    s.file(archive=False)                                       # Ablegen: nicht nochmals
    assert not s.auto_learned
    # Rueckgaengig 'Abhaken' nimmt auch das Gelernte zurueck
    s2 = Session(profile="P", use_ocr=False)
    s2.analyze(s2.collect(src))
    s2.set_value(0, "Nummer", "ZZZ-1")
    s2.set_checked(0, True)
    assert "Nummer" in load_learned()["SBB"] or any("Nummer" in m for m in s2.auto_learned)
    s2.undo()
    assert not s2.docs[0].checked
    # auch ohne erkannte Leistung wird gelernt (keine Ausnahme mehr)
    from app.recognition.learned import learn
    p = tmp_path / "g.json"
    learn({"Lieferant": "X", "Leistung": "GA"}, {"Lieferant": "X", "Leistung": ""}, {}, "", path=p)
    assert load_learned(p)["X"]["Leistung"] == [{"wenn": "", "dann": "GA"}]
    # abgeschaltet: beim Abhaken nichts, beim Ablegen nur Logo/Beispiel
    st = Settings.load()
    st.lernen_beim_pruefen = False
    st.save()
    s3 = Session(profile="P", use_ocr=False)
    s3.analyze(s3.collect(src))
    s3.set_value(2, "Leistung", "Spezial")
    s3.set_checked(2, True)
    s3.file(archive=False)
    assert not s3.auto_learned and not any(r.get("dann") == "Spezial" for r in load_learned()["SBB"]["Leistung"])
    # frueherer Name der Einstellung wird uebernommen
    import json
    raw = json.loads(Settings.path().read_text(encoding="utf-8"))
    raw.pop("lernen_beim_pruefen")
    raw["lernen_beim_ablegen"] = False
    Settings.path().write_text(json.dumps(raw), encoding="utf-8")
    assert Settings.load().lernen_beim_pruefen is False


def test_ki_all_fields_parsed():
    import json
    from app.llm import ollama
    from app.settings import Settings
    ans = {"dokumenttyp": "Rechnung", "ersteller": "Praxis Muster", "leistung": "Zahnreinigung",
           "kategorie": "Gesundheit", "nummer": "77", "datum": "01.12.2026", "betrag": "180",
           "waehrung": "chf", "leistungsdatum": "03.11.2026 - 05.11.2026", "zusatz": "Füllung 36",
           "empfaenger": "anna zürcher", "sicherheit": 0.8}
    sent = []
    import app.llm.ollama as om
    orig = om._post
    om._post = lambda u, p, t: sent.append(p) or {"message": {"content": json.dumps(ans)}}
    try:
        g = ollama.suggest_service("x" * 100, ["Gesundheit"], settings=Settings(),
                                   recipients=["Markus Zürcher", "Anna Zürcher"])
    finally:
        om._post = orig
    assert (g.currency, g.service_date, g.extra, g.recipient) == ("CHF", "2026.11.03-2026.11.05", "Füllung 36",
                                                                 "Anna Zürcher")
    prompt = sent[0]["messages"][1]["content"]
    assert "Markus Zürcher, Anna Zürcher" in prompt and '"zusatz"' in prompt and '"leistungsdatum"' in prompt
    assert ollama._service_date("1.2.2026") == "2026.02.01" and ollama._service_date("x") == ""
    g2 = ollama.parse_answer({"message": {"content": json.dumps(dict(ans, empfaenger="Fremd"))}}, ["Gesundheit"],
                             None, ["Markus Zürcher"])
    assert g2.recipient == ""                                   # nur Empfaenger aus dem Profil


def test_gui_ki_ask_picks_and_applies(tmp_path, monkeypatch):
    app = _qt()
    import time
    from app.gui.ki_compare import APPLY, KiCompareDialog, ROWS
    from app.gui.main import MainWindow
    abl, src = _session_setup(tmp_path, monkeypatch)
    srv = _FakeOllama(lambda req: {"dokumenttyp": "Rechnung", "ersteller": "SBB",
                                   "leistung": "GA 2. Klasse" if "3.5" in req["model"] else "Halbtax",
                                   "kategorie": "ÖV", "nummer": "", "datum": "", "betrag": "",
                                   "waehrung": "CHF", "leistungsdatum": "01.12.2026-30.11.2027",
                                   "zusatz": "2. Klasse", "sicherheit": 0.7},
                      models=("qwen2.5:7b", "qwen3.5:9b"))
    try:
        st = _ki_settings(srv.url, vision="")
        st.ki_fragen_modelle, st.ki_fragen_variante = ["qwen2.5:7b", "qwen3.5:9b"], "text"
        st.save()
        w = MainWindow(profile="P", use_ocr=False)
        w.session.input_dir = src
        w.run(wait=True)
        w.table.selectRow(1)
        w.show_doc(1)
        dlg = KiCompareDialog(w.session, 1, w, autostart=True)
        dlg.wait_models()
        assert dlg.chosen() == ["qwen2.5:7b", "qwen3.5:9b"] and dlg.variant.currentData() == "text"
        end = time.time() + 15
        while time.time() < end and (dlg.worker is None or dlg.worker.isRunning()):
            app.processEvents()
            time.sleep(0.05)
        app.processEvents()
        assert [j[0] for j in dlg.jobs] == ["qwen2.5:7b (Text)", "qwen3.5:9b (Text)"]
        cur = w.session.docs[1].values
        # leere Felder der Maske: erster Vorschlag vorbelegt; volle Felder: nicht
        assert dlg.picks.get("Zusatz") == 1 and dlg.picks.get("Leistungsdatum") == 1 and not cur["Leistungsdatum"]
        assert "Leistung" not in dlg.picks and cur["Leistung"] == "Halbtax-Abo"
        dlg.pick("Leistung", 2)                                   # Wert von qwen3.5 waehlen
        assert dlg.table.item(ROWS.index("Leistung"), 2).text() == "✔ GA 2. Klasse"
        dlg.pick("Zusatz", 0)                                     # Zusatz: aktuellen (leeren) behalten
        vals = dlg.chosen_values()
        assert vals["Leistung"] == "GA 2. Klasse" and "Zusatz" not in vals and "Lieferant" not in vals
        got = []
        dlg.applyValues.connect(lambda v: got.append(v))
        dlg.apply()
        assert got == [vals]
        w.apply_ki_values(w.session.docs[1].uid, vals)
        assert w.session.docs[1].values["Leistung"] == "GA 2. Klasse"
        w.undo()
        assert w.session.docs[1].values["Leistung"] == "GA 2. Klasse"           # ein Schritt je Feld
        while w.session.docs[1].values["Leistung"] != "Halbtax-Abo" and w.session.undo_label():
            w.undo()
        assert w.session.docs[1].values["Leistung"] == "Halbtax-Abo" and not w.session.docs[1].values["Leistungsdatum"]
        # Auswahl gemerkt
        dlg2 = KiCompareDialog(w.session, 1, w)
        dlg2.wait_models()
        dlg2.variant.setCurrentIndex(2)
        dlg2._check_all(False)
        dlg2.models.item(1).setCheckState(__import__("PySide6.QtCore", fromlist=["Qt"]).Qt.CheckState.Checked)
        dlg2.start()
        assert Settings.load().ki_fragen_modelle == ["qwen3.5:9b"] and Settings.load().ki_fragen_variante == "beides"
        dlg2.reject()
        w.close()
    finally:
        srv.close()


# ---------- App-Symbol, Fortschritt beim Neu-Erkennen ----------
def test_app_icon_and_taskbar_identity():
    app = _qt()
    import sys
    from pathlib import Path
    from app.gui.main import ICON, app_icon, set_taskbar_identity
    assert ICON.exists() and not app_icon().isNull()
    assert (Path(__file__).resolve().parents[1] / "packaging" / "icon.ico").exists()
    assert set_taskbar_identity() is (sys.platform == "win32")


def test_reanalyze_untouched_progress_and_cancel(tmp_path, monkeypatch):
    app = _qt()
    from app.gui.main import MainWindow
    from app.session import Session
    abl, src = _session_setup(tmp_path, monkeypatch)
    s = Session(profile="P", use_ocr=False)
    s.analyze(s.collect(src))
    s.set_value(0, "Leistung", "Eigene")                       # korrigiert: wird nicht neu erkannt
    seen = []
    assert s.reanalyze_untouched(progress=lambda k, n, label: seen.append((k, n)) or True) == 2
    assert seen == [(0, 2), (1, 2)]
    assert s.reanalyze_untouched(progress=lambda k, n, label: k < 1) == 1          # nach dem ersten abbrechen
    w = MainWindow(profile="P", use_ocr=False)
    w.session.input_dir = src
    w.run(wait=True)
    w.lists_saved(ask=False)
    assert "Dokumente mit den geänderten Regeln neu erkannt." in w.statusBar().currentMessage()
    assert not w.progress.isVisible()
    w.close()


def test_log_messages_before_and_after_actions(tmp_path, monkeypatch):
    app = _qt()
    import re
    from PySide6.QtWidgets import QMessageBox
    from app.gui.main import MainWindow
    abl, src = _session_setup(tmp_path, monkeypatch)
    w = MainWindow(profile="P", use_ocr=False)
    w.session.input_dir = src
    w.run(wait=True)
    log = lambda: w.log.toPlainText()                          # noqa: E731
    assert re.search(r"^\d\d:\d\d:\d\d  Erkenne 3 Datei", log(), re.M)       # mit Uhrzeit
    assert "1/3 scan 1.pdf: 1 Dokument(e)" in log()
    # Start wird geschrieben, BEVOR die Arbeit laeuft
    seen = []
    orig = w.session.reanalyze
    monkeypatch.setattr(w.session, "reanalyze", lambda i: seen.append(log()) or orig(i))
    w.table.selectRow(1)
    w.reanalyze()
    assert "▶ Neu erkennen: Scan 2.pdf S.1 …" in seen[0] and "Neu erkannt: Scan 2.pdf" in log()
    w.check_and_next()
    assert "Geprüft: " in log()
    w.table.selectRow(1)
    w.clear_field("Leistung")
    assert "Leistung geleert" in log()
    w.move_doc(+1)
    assert "Dokument nach unten verschoben" in log()
    files = []
    orig_file = w.session.file
    monkeypatch.setattr(w.session, "file", lambda *a, **k: files.append(log()) or orig_file(*a, **k))
    w.file_checked()
    assert "▶ Ablegen: 1 Dokument(e) …" in files[0]
    monkeypatch.setattr(QMessageBox, "warning", staticmethod(lambda *a, **k: QMessageBox.StandardButton.Ok))
    w.warn("Test", "Etwas ging schief\nDetails")
    assert "⚠ Test: Etwas ging schief" in log()
    # mehrzeilige Meldung: Folgezeilen eingerueckt
    w.say("Zeile 1\nZeile 2")
    assert "\n          Zeile 2" in log()
    w.close()


# ---------- Steuerunterlagen ----------
def test_tax_markers_and_year(tmp_path, monkeypatch):
    monkeypatch.setenv("RS_DATA_DIR", str(tmp_path / "data"))
    from app.recognition import tax
    t = "Diese Bescheinigung dient\nfür das Ausfüllen Ihrer\nSteuer-\nerklärung 2025."
    assert tax.find_marker(t) == "für das ausfüllen ihrer steuererklärung"      # Umbruch, Trennstrich
    assert tax.find_marker("Rechnung Zahnreinigung") == ""
    assert tax.add_marker("  Beilage  zur\nPensionskassen-Erklärung ") == "beilage zur pensionskassen-erklärung"
    assert tax.find_marker("... beilage zur pensionskassen-erklärung ...")
    data = tax.load()
    data["gegen"] = ["muster - nicht verwenden"]
    tax.save(data)
    assert tax.find_marker("Steuerausweis MUSTER - nicht verwenden") == ""
    assert tax.tax_year("Steuerausweis 2025 per 31.12.2025", "2026.01.15") == "2025"
    assert tax.tax_year("Zinsausweis", "2026.01.20") == "2026"
    assert tax.tax_year("Spenden im Jahr 2025 – Bestätigung", "2026.02.03") == "2025"      # Jan/Feb + Vorjahr
    assert tax.tax_year("Rechnung", "2026.05.03", "2026.01.01-2026.03.31") == "2026"
    assert tax.subfolder("{Steuerjahr}\\{Empfaenger}", {"Datum": "2026.01.10", "Empfaenger": "Anna"},
                         "Steuerperiode 2025") == ["2025", "Anna"]
    assert tax.subfolder("", {}, "") == []


def _tax_setup(tmp_path, monkeypatch, steuer=True):
    abl, src = _session_setup(tmp_path, monkeypatch)
    make_pdf(src / "zins.pdf", ["UBS Switzerland AG\nZinsausweis 2025\nHerr Markus Zürcher\nBaumgartenweg 1\n"
                                "5300 Turgi\nDatum: 15.01.2026\nDiese Unterlagen benötigen Sie für das Ausfüllen "
                                "Ihrer Steuererklärung.\nZinsertrag CHF 12.40\n"])
    (abl / "UBS").mkdir()
    if steuer:
        st = Settings.load()
        st.profile["P"]["steuer_ordner"] = str(tmp_path / "Steuern")
        st.save()
    return abl, src


def test_tax_document_filed_and_copied(tmp_path, monkeypatch):
    from app.session import Session
    abl, src = _tax_setup(tmp_path, monkeypatch)
    s = Session(profile="P", use_ocr=False)
    s.analyze(s.collect(src))
    z = next(i for i, d in enumerate(s.docs) if d.label.startswith("zins"))
    assert s.docs[z].values["Steuer"] == "ja" and s.docs[z].row["steuer"]
    assert all(d.values["Steuer"] == "" for i, d in enumerate(s.docs) if i != z)
    assert s.tax_dir(s.docs[z]) == tmp_path / "Steuern" / "2025"
    s.set_checked(z, True)
    s.file(archive=False)
    d = s.docs[z]
    assert d.status == "abgelegt" and d.path.exists()
    assert d.tax_path == tmp_path / "Steuern" / "2025" / d.path.name and d.tax_path.exists()
    assert d.tax_path.read_bytes() == d.path.read_bytes() and "Steuerordner" in d.message
    s.undo()                                                     # Ablegen rueckgaengig: Kopie und Ordner weg
    assert not (tmp_path / "Steuern" / "2025" / d.path.name).exists()
    assert not (tmp_path / "Steuern" / "2025").exists()
    # von Hand: Haken weg -> nur normal ablegen; Haken bleibt beim Neu-Erkennen
    s.set_value(z, "Steuer", "")
    assert "Steuer" in s.docs[z].changed()
    s.reanalyze_untouched()
    assert s.docs[z].values["Steuer"] == ""


def test_tax_without_folder_and_cli(tmp_path, monkeypatch, capsys):
    from app.cli import main
    from app.session import Session
    abl, src = _tax_setup(tmp_path, monkeypatch, steuer=False)
    s = Session(profile="P", use_ocr=False)
    s.analyze(s.collect(src))
    z = next(i for i, d in enumerate(s.docs) if d.label.startswith("zins"))
    s.set_checked(z, True)
    s.file(archive=False)
    assert s.docs[z].status == "abgelegt" and "kein Steuerordner" in s.docs[z].message
    # Kommandozeile
    st = Settings.load()
    st.profile["P"]["steuer_ordner"] = str(tmp_path / "Steuern")
    st.profile["P"]["steuer_unterordner"] = "{Steuerjahr}\\{Lieferant}"
    st.save()
    make_pdf(src / "zins2.pdf", ["UBS Switzerland AG\nZinsausweis 2024\nHerr Markus Zürcher\n"
                                 "Datum: 10.01.2025\nfür Ihre Steuererklärung\n"])
    main([str(src), "--profil", "P", "--no-ocr", "--kurz", "--ablegen", "--kein-archiv"])
    assert list((tmp_path / "Steuern" / "2024" / "UBS").glob("*.pdf"))
    assert "Steuerordner:" in capsys.readouterr().out


def test_gui_tax_checkbox_pick_marker_and_profile(tmp_path, monkeypatch):
    app = _qt()
    from app.gui.main import MainWindow
    from app.gui.profiles_dialog import ProfilesDialog
    from app.profiles import load_profiles
    from app.recognition import tax
    abl, src = _tax_setup(tmp_path, monkeypatch)
    w = MainWindow(profile="P", use_ocr=False)
    w.session.input_dir = src
    w.run(wait=True)
    z = next(i for i, d in enumerate(w.session.docs) if d.label.startswith("zins"))
    w.table.selectRow(z)
    w.show_doc(z)
    assert w.chk_tax.isChecked() and "Steuern" in w.lbl_target.text() and "Marker" in w.chk_tax.toolTip()
    w.chk_tax.setChecked(False)
    assert w.session.docs[z].values["Steuer"] == "" and "Steuerunterlage nein" in w.log.toPlainText()
    w.undo()
    assert w.session.docs[z].values["Steuer"] == "ja"
    # Marker aus dem PDF: SBB-Dokument markieren
    w.table.selectRow(1)
    w.show_doc(1)
    assert not w.chk_tax.isChecked()
    monkeypatch.setattr(w, "_ask_tax_marker", lambda text: "Halbtax 1 Jahr")
    w.start_pick("Steuer")
    assert w.pick_key == "Steuer"
    gp = next(i for i, (r, p) in enumerate(w._gp) if r == 1)
    w._picked(gp, (0, 0, 600, 842))
    assert "halbtax 1 jahr" in tax.load()["marker"] and w.session.docs[1].values["Steuer"] == "ja"
    assert w.chk_tax.isChecked() and "Steuer-Marker gemerkt" in w.log.toPlainText()
    w.undo()                                                     # Marker und Haken zurueck
    assert "halbtax 1 jahr" not in tax.load()["marker"] and w.session.docs[1].values["Steuer"] == ""
    w.close()
    # Profil-Dialog: Steuerordner und Unterordner
    dlg = ProfilesDialog()
    dlg.lst_prof.setCurrentRow(sorted(dlg.profiles, key=str.casefold).index("P"))
    assert dlg.ed_tax.text() == str(tmp_path / "Steuern") and dlg.ed_tax_sub.text() == "{Steuerjahr}"
    dlg.ed_tax_sub.setText("{Steuerjahr}\\{Empfaenger}")
    dlg.ed_tax_sub.editingFinished.emit()
    dlg.save()
    assert load_profiles(Settings.load())["P"].steuer_unterordner == "{Steuerjahr}\\{Empfaenger}"


def test_tax_short_markers_only_as_heading(tmp_path, monkeypatch):
    monkeypatch.setenv("RS_DATA_DIR", str(tmp_path / "data"))
    from app.recognition import tax
    filler = "Allgemeine Informationen zu Ihrem Vertrag und den Bedingungen. " * 12
    assert tax.find_marker("Lohnausweis 2025\nArbeitgeber AG\n" + filler) == "lohnausweis"
    assert tax.find_marker(filler + "\nLohnausweis\nweitere Angaben") == "lohnausweis"          # Zeilenanfang
    assert tax.find_marker(filler + " Bitte senden Sie die letzten 2 Lohnausweise des Arbeitgebers.") == ""
    assert tax.find_marker(filler + " Im Folgejahr erhalten Sie die Steuerbescheinigung.") == ""
    assert tax.find_marker(filler + " Diese Angaben brauchen Sie für das Ausfüllen Ihrer Steuererklärung.")


# ---------- Eingang innerhalb von Ablage/Unbekannt ----------
def test_input_inside_filing_or_unknown_folder(tmp_path, monkeypatch):
    from app import cli
    from app.session import Session
    abl, src = _session_setup(tmp_path, monkeypatch)
    # Eingang liegt IN der Ablage bzw. im Unbekannt-Ordner (wie N:\000 Kontakte\000Verteilen\Gescannt\...)
    inbox = abl / "000Verteilen" / "Gescannt" / "Noch OCR durchführen"
    inbox.mkdir(parents=True)
    for f in src.glob("*.pdf"):
        f.rename(inbox / f.name)
    (inbox / "liste.xlsx").write_bytes(b"PK")
    st = Settings.load()
    st.profile["P"]["unbekannt"] = str(abl / "000Verteilen")
    st.save()
    s = Session(profile="P", use_ocr=False)
    files = s.collect(inbox)
    assert len(files) == 4 and not s.collect_note                     # nichts mehr faelschlich uebersprungen
    # Ablage INNERHALB des Eingangs (rekursiv): Abgelegtes wird weiterhin uebersprungen
    keep, skipped, hit = cli.skip_filed([abl / "SBB" / "x.pdf", src / "a.pdf"], tmp_path, [abl])
    assert keep == [src / "a.pdf"] and skipped == [abl / "SBB" / "x.pdf"] and hit == [abl.resolve()]
    # Meldungen, wenn nichts da ist
    empty = tmp_path / "leer"
    (empty / "Unterordner").mkdir(parents=True)
    assert "nur Unterordner (1)" in cli.describe_empty(empty, [], [])
    (empty / "plan.dwg").write_text("x")
    assert "nicht unterstuetzt: 1x .dwg" in cli.describe_empty(empty, [], [])
    assert "uebersprungen" in cli.describe_empty(empty, [abl / "x.pdf"], [abl])
    assert s.collect(empty) == [] and "nicht unterstuetzt" in s.collect_note


# ---------- Office haengt, Haenger-Aufzeichnung ----------
def test_office_conversion_timeout_and_memory(tmp_path, monkeypatch):
    import time
    monkeypatch.setenv("RS_DATA_DIR", str(tmp_path / "data"))
    from app import formats
    f = tmp_path / "liste.xlsx"
    f.write_bytes(b"PK")
    killed = []
    monkeypatch.setattr(formats, "_kill_automation_office", lambda since: killed.append(since) or [])
    monkeypatch.setattr(formats, "_office_com_pdf", lambda p, o: time.sleep(1.5) or True)   # Excel 'haengt'
    t0 = time.time()
    assert formats._office_com_guarded(f, tmp_path / "out.pdf", timeout=0.3) is False
    assert time.time() - t0 < 3 and killed                         # Zeitlimit: Office beendet
    assert "antwortet nicht" in formats.last_office_problem and formats._office_failed(f)
    other = tmp_path / "andere.xlsx"
    other.write_bytes(b"PK")
    assert not formats._office_failed(other)
    monkeypatch.setattr(formats, "_office_com_pdf", lambda p, o: (_ for _ in ()).throw(RuntimeError("Passwort")))
    formats.last_office_problem = ""
    assert formats._office_com_guarded(other, tmp_path / "o2.pdf", timeout=2) is False
    assert "RuntimeError: Passwort" in formats.last_office_problem and not formats._office_failed(other)
    assert formats._kill_automation_office.__name__ == "<lambda>"
    monkeypatch.undo()
    import os as _os
    assert formats._kill_automation_office(time.time()) == [] or _os.name == "nt"


def test_hangwatch_records_and_reports(tmp_path, monkeypatch):
    import threading
    import time
    monkeypatch.setenv("RS_DATA_DIR", str(tmp_path / "data"))
    from app.gui.hangwatch import HangWatch, log_path
    w = HangWatch(limit=0.3, check_every=0.05).start()
    block = threading.Event()

    def busy_main_work():                           # steht fuer 'Oberflaeche blockiert'
        block.wait(1.0)
    busy_main_work()
    assert log_path().exists()
    text = log_path().read_text(encoding="utf-8")
    assert "Oberflaeche reagiert seit" in text and "busy_main_work" in text
    w.heartbeat()
    assert "reagierte" in w.take_report() and w.take_report() == ""
    w.stop()


# ---------- langsames Netzlaufwerk: nichts im Hauptfenster, Fortschritt nach der Texterkennung ----------
def test_slow_input_does_not_block_window(tmp_path, monkeypatch):
    app = _qt()
    import threading
    import time
    from app.gui.main import MainWindow
    from app.session import Session
    abl, src = _session_setup(tmp_path, monkeypatch)
    gate = threading.Event()
    orig = Session.collect

    def slow_collect(self, path, recursive=False):         # Netzlaufwerk antwortet erst spaeter
        gate.wait(5)
        return orig(self, path, recursive)
    monkeypatch.setattr(Session, "collect", slow_collect)
    w = MainWindow(profile="P", use_ocr=False)
    w.session.input_dir = src
    t0 = time.time()
    w.autostart()
    assert time.time() - t0 < 1.0                            # Fenster blockiert nicht
    assert "▶ Eingang prüfen" in w.log.toPlainText()
    gate.set()
    end = time.time() + 15
    while time.time() < end and (len(w.session.docs) < 3 or (w.thread and w.thread.isRunning())):
        app.processEvents()
        time.sleep(0.05)
    app.processEvents()
    assert len(w.session.docs) == 3 and "Erkenne 3 Datei(en)" in w.log.toPlainText()
    w.close()


def test_missing_input_reported(tmp_path, monkeypatch):
    app = _qt()
    from app.gui.main import MainWindow
    abl, src = _session_setup(tmp_path, monkeypatch)
    w = MainWindow(profile="P", use_ocr=False)
    w.session.input_dir = tmp_path / "gibt-es-nicht"
    w.autostart(wait=True)
    assert "Eingang nicht erreichbar" in w.log.toPlainText()
    w.close()


def test_status_per_document_after_ocr(tmp_path, monkeypatch):
    from app.session import Session
    abl, src = _session_setup(tmp_path, monkeypatch)
    s = Session(profile="P", use_ocr=False)
    pdf = sorted(src.glob("*.pdf"))[0]
    seen = []
    s.analyze_pdf(pdf, status=seen.append)
    assert seen and seen[0].startswith(f"{pdf.name}: Dokument 1 von") and "wird erkannt (Seite 1" in seen[0]


def test_ocr_once_gives_text_and_words(tmp_path, monkeypatch):
    """Scan-Seite: eine Texterkennung liefert Text UND Lage; die Lage wird nicht nochmals erkannt."""
    import shutil
    if not shutil.which("tesseract"):
        import pytest
        pytest.skip("Tesseract fehlt")
    from PIL import Image, ImageDraw, ImageFont
    import pymupdf
    from app.pdf import ocr as ocr_mod
    from app.session import Session
    abl, src = _session_setup(tmp_path, monkeypatch)
    for f in src.glob("*.pdf"):
        f.unlink()
    img = Image.new("RGB", (1240, 1754), "white")
    d = ImageDraw.Draw(img)
    try:
        font = ImageFont.truetype("DejaVuSans.ttf", 40)
    except OSError:
        font = ImageFont.load_default()
    for k, line in enumerate(["SBB CFF FFS", "Rechnung Nr. 2026-777", "Halbtax-Abo 2. Klasse",
                              "Rechnungsdatum 01.12.2026", "Total CHF 190.00"]):
        d.text((120, 150 + k * 90), line, fill="black", font=font)
    png = tmp_path / "scan.png"
    img.save(png)
    doc = pymupdf.open()
    page = doc.new_page(width=595, height=842)
    page.insert_image(page.rect, filename=str(png))
    doc.save(str(src / "scan.pdf"))
    calls = []
    orig = ocr_mod.ocr_image_data
    monkeypatch.setattr(ocr_mod, "ocr_image_data", lambda *a, **k: calls.append(1) or orig(*a, **k))
    import app.pdf.reader as reader_mod
    monkeypatch.setattr(reader_mod, "ocr_image_data", ocr_mod.ocr_image_data)
    s = Session(profile="P", use_ocr=True)
    pages = s.read_pages(src / "scan.pdf")
    assert "2026-777" in pages[0].text and len(calls) == 1
    words = s.words_for(src / "scan.pdf", 1)
    assert any("2026-777" in w.text for w in words) and len(calls) == 1        # keine zweite Erkennung
    w = next(w for w in words if "2026-777" in w.text)
    assert 40 < w.x0 < 300 and 40 < w.y0 < 200                                   # Lage in PDF-Punkten


# ---------- Debug-Protokoll, Dateiangaben-Zwischenspeicher, Hauptfenster ohne Netzzugriffe ----------
def test_debuglog_records_messages_and_slow_main_steps(tmp_path, monkeypatch):
    import time
    monkeypatch.setenv("RS_DATA_DIR", str(tmp_path / "data"))
    from app import debuglog
    debuglog.enable(True)
    try:
        debuglog.log("Hallo", datei="a.pdf")
        with debuglog.timed("Schritt schnell"):
            pass
        with debuglog.timed("Schritt langsam", seite=3):
            time.sleep(0.6)                                      # Hauptthread: ab 0.5 s 'LANGSAM'
        text = debuglog.path().read_text(encoding="utf-8")
        assert "Debug-Protokoll eingeschaltet" in text and "[HAUPT" in text and "Hallo datei=a.pdf" in text
        assert "✔ Schritt schnell" in text and "!! LANGSAM ✔ Schritt langsam 0.6" in text and "seite=3" in text
        debuglog.enable(False)
        debuglog.log("nicht mehr")
        assert "nicht mehr" not in debuglog.path().read_text(encoding="utf-8")
    finally:
        debuglog.enable(False)


def test_gui_debug_menu_and_say(tmp_path, monkeypatch):
    app = _qt()
    from app import debuglog
    from app.gui.main import MainWindow
    abl, src = _session_setup(tmp_path, monkeypatch)
    w = MainWindow(profile="P", use_ocr=False)
    try:
        w.act_debug.setChecked(True)
        w.toggle_debug()
        assert Settings.load().debug_protokoll is True and debuglog.enabled()
        w.session.input_dir = src
        w.run(wait=True)
        text = debuglog.path().read_text(encoding="utf-8")
        assert "MELDUNG" in text and "Erkenne 3 Datei" in text and "✔ Eingang lesen" in text
        assert "✔ Dokument erkennen" in text and "✔ Erkennen starten" in text
        w.act_debug.setChecked(False)
        w.toggle_debug()
        assert not debuglog.enabled()
    finally:
        debuglog.enable(False)
        w.close()


def test_fscache_stat_and_forget(tmp_path):
    from app import fscache
    f = tmp_path / "a.pdf"
    f.write_bytes(b"123")
    assert fscache.stat(f).st_size == 3
    f.write_bytes(b"123456")
    assert fscache.stat(f).st_size == 3                          # gemerkt (kein Serverzugriff)
    fscache.forget(f)
    assert fscache.stat(f).st_size == 6
    import pytest
    with pytest.raises(OSError):
        fscache.stat(tmp_path / "fehlt.pdf")
    assert fscache.norm(tmp_path / "x" / ".." / "a.pdf") == fscache.norm(f)


def test_restored_list_loads_explanation_in_background(tmp_path, monkeypatch):
    app = _qt()
    import threading
    import time
    from app.gui.main import MainWindow
    from app.session import LazyRow, row_ready
    abl, src = _session_setup(tmp_path, monkeypatch)
    w = MainWindow(profile="P", use_ocr=False)
    w.session.input_dir = src
    w.run(wait=True)
    w.close()                                                    # Liste gespeichert
    main = threading.main_thread()
    loaded_in = []
    orig_load = LazyRow._load

    def spy(self):
        if not self.loaded:
            loaded_in.append(threading.current_thread())
        return orig_load(self)
    monkeypatch.setattr(LazyRow, "_load", spy)
    w = MainWindow(profile="P", use_ocr=False)
    w.session.input_dir = src
    w.autostart(wait=True)
    d = w.session.docs[0]
    assert isinstance(d.row, LazyRow)
    w.table.selectRow(0)
    w.show_doc(0)                                                # darf nicht im Hauptfenster rechnen
    end = time.time() + 10
    while time.time() < end and not row_ready(d):
        app.processEvents()
        time.sleep(0.02)
    app.processEvents()
    assert row_ready(d) and loaded_in and all(t is not main for t in loaded_in)     # nie im Hauptfenster
    assert "Warum:" in w.inputs["Lieferant"].toolTip()
    w.close()


def test_network_input_polled_not_watched(tmp_path, monkeypatch):
    app = _qt()
    from app.gui.main import MainWindow
    abl, src = _session_setup(tmp_path, monkeypatch)
    monkeypatch.setenv("RS_NETZ_TEST", str(src))
    w = MainWindow(profile="P", use_ocr=False)
    w.session.input_dir = src
    w._watch_input()
    assert not w.watcher.directories() and w._net_poll.isActive() and w._net_poll.interval() == 60_000
    monkeypatch.delenv("RS_NETZ_TEST")
    w.session.local._remote.clear()
    w._watch_input()
    assert w.watcher.directories() and not w._net_poll.isActive()
    w.close()


# ---------- Profilwechsel ohne Netzzugriff im Hauptfenster ----------
def test_supplier_folders_one_listing(tmp_path):
    from app.storage.folders import list_supplier_folders
    for n in ("SBB", "Swisscom", "_Archiv", ".x", "$RECYCLE"):
        (tmp_path / n).mkdir()
    (tmp_path / "datei.pdf").write_bytes(b"x")
    assert list_supplier_folders(tmp_path) == ["SBB", "Swisscom"]
    assert list_supplier_folders(tmp_path / "fehlt") == []


def test_profile_switch_reads_folders_in_background(tmp_path, monkeypatch):
    app = _qt()
    import threading
    import time
    import app.cli as cli_mod
    from app.gui.main import MainWindow
    abl, src = _session_setup(tmp_path, monkeypatch)
    (abl / "Zahnarzt Muster").mkdir()
    st = Settings.load()
    st.profile["Q"] = {"empfaenger": [{"name": "Anna", "ablage": str(abl)}]}
    st.save()
    w = MainWindow(profile="P", use_ocr=False)
    gate, where = threading.Event(), []
    real = cli_mod.list_supplier_folders

    def slow(root):
        where.append(threading.current_thread() is threading.main_thread())
        gate.wait(5)
        return real(root)
    monkeypatch.setattr(cli_mod, "list_supplier_folders", slow)
    t0 = time.time()
    w.cb_profile.setCurrentText("Q")
    w.cb_profile.activated.emit(w.cb_profile.currentIndex())
    assert time.time() - t0 < 1.5 and w.session.profile.name == "Q"            # Fenster blockiert nicht
    gate.set()
    end = time.time() + 10
    items = lambda: [w.inputs["Lieferant"].itemText(i) for i in range(w.inputs["Lieferant"].count())]   # noqa
    while time.time() < end and "Zahnarzt Muster" not in items():
        app.processEvents()
        time.sleep(0.05)
    assert "Zahnarzt Muster" in items() and where and not any(where)            # nur im Hintergrund gelesen
    w.close()


def test_save_state_uses_remembered_stamps(tmp_path, monkeypatch):
    import app.pdf.pagecache as pc
    from app.session import Session
    abl, src = _session_setup(tmp_path, monkeypatch)
    s = Session(profile="P", use_ocr=False)
    s.analyze(s.collect(src))
    calls = []
    real = pc.file_stamp
    monkeypatch.setattr(pc, "file_stamp", lambda p: calls.append(p) or real(p))
    assert s.save_state() and not calls                                         # keine Abfrage je Datei


def test_profile_dialog_missing_dir_timeout(tmp_path, monkeypatch):
    import threading
    import time
    from pathlib import Path
    from app.gui.profiles_dialog import _missing_dir
    assert _missing_dir(tmp_path / "fehlt") is True and _missing_dir(tmp_path) is False
    gate = threading.Event()
    monkeypatch.setattr(Path, "is_dir", lambda self: gate.wait(3) or False)     # Netzlaufwerk antwortet nicht
    t0 = time.time()
    assert _missing_dir(tmp_path / "x", timeout=0.2) is False and time.time() - t0 < 1
    gate.set()


# ---------- Unterordner je Lieferant ----------
def test_supplier_subfolder_template(tmp_path, monkeypatch):
    import json
    from app.session import Session
    from app.storage.folders import suppliers_path
    abl, src = _session_setup(tmp_path, monkeypatch)
    (abl / "SBB" / "Rechnungen").mkdir(parents=True, exist_ok=True)
    raw = json.loads(suppliers_path().read_text(encoding="utf-8")) if suppliers_path().exists() else {}
    raw["SBB"] = {"unterordner": "{Zusatz|Leistung}"}
    suppliers_path().write_text(json.dumps(raw), encoding="utf-8")
    s = Session(profile="P", use_ocr=False)
    s.analyze(s.collect(src))
    i = next(k for k, d in enumerate(s.docs) if d.values["Lieferant"] == "SBB")
    assert s.docs[i].target.folder == ["SBB", "Halbtax-Abo"]                   # statt SBB\Rechnungen
    s.set_value(i, "Zusatz", "2. Klasse / Jahr")
    assert s.docs[i].target.folder == ["SBB", "2. Klasse - Jahr"]              # Zusatz geht vor; '/' ersetzt
    s.set_value(i, "Zusatz", "")
    s.set_value(i, "Leistung", "")
    assert s.docs[i].target.folder == ["SBB"]                                  # leer: direkt in den Lieferanten
    raw["SBB"] = {"unterordner": "{Typ}\\{Leistung}"}
    suppliers_path().write_text(json.dumps(raw), encoding="utf-8")
    s2 = Session(profile="P", use_ocr=False)
    s2.analyze(s2.collect(src))
    j = next(k for k, d in enumerate(s2.docs) if d.values["Lieferant"] == "SBB")
    assert s2.docs[j].target.folder == ["SBB", "Rechnungen", "Halbtax-Abo"]   # bestehender Typ-Ordner genutzt


def test_lists_dialog_supplier_subfolder(tmp_path, monkeypatch):
    app = _qt()
    import json
    from app.gui.lists_dialog import ListsDialog
    from app.storage.folders import suppliers_path
    abl, src = _session_setup(tmp_path, monkeypatch)
    (abl / "SBB").mkdir(exist_ok=True)
    dlg = ListsDialog([abl])
    dlg.open_at("lieferanten", "SBB")
    k = dlg.sup_folder.findData("{Leistungsart}\\{Leistung}")
    dlg.sup_folder.setCurrentIndex(k)
    assert not dlg.sup_sub.isEnabled()
    dlg.accept()
    assert json.loads(suppliers_path().read_text(encoding="utf-8"))["SBB"]["unterordner"] == "{Leistungsart}\\{Leistung}"
    dlg = ListsDialog([abl])
    dlg.open_at("lieferanten", "SBB")
    dlg.sup_folder.setEditText("{Jahr}\\{Zusatz}")                            # selbst eingetippt
    dlg._commit_supplier()
    dlg.sup_folder.setCurrentIndex(0)                                          # wieder Standard
    dlg.accept()
    assert "unterordner" not in json.loads(suppliers_path().read_text(encoding="utf-8"))["SBB"]


# ---------- Bezahlt-Stempel ----------
def test_paid_stamp_apply_read_remove(tmp_path):
    import pymupdf
    from app.pdf import stamp
    assert stamp.normalize_date("24.12.2026") == "2026.12.24" == stamp.normalize_date("2026-12-24")
    assert stamp.normalize_date("1.2.26") == "2026.02.01" and stamp.normalize_date("31.02.2026") == ""
    f = tmp_path / "r.pdf"
    make_pdf(f, ["Rechnung\n" + "Text " * 40])
    doc = pymupdf.open(str(f))
    words = [pymupdf.Rect(w[:4]) for w in doc[0].get_text("words")]
    assert stamp.apply(doc, "2026.12.24") and stamp.read(doc) == "2026.12.24"
    page = doc[0]                                                              # Seite festhalten (PyMuPDF)
    rect = pymupdf.Rect(page.first_annot.rect)
    assert not any(rect.intersects(w) for w in words)                          # kein Text verdeckt
    assert stamp.apply(doc, "2027.01.05")
    page = doc[0]
    assert len(list(page.annots())) == 1                                       # ersetzt, nicht doppelt
    stamp.apply(doc, "")
    page = doc[0]
    assert stamp.read(doc) == "" and page.first_annot is None
    doc.close()
    stamp.stamp_file(f, "2026.12.24")
    with pymupdf.open(str(f)) as d2:
        p2 = d2[0]
        assert stamp.read(d2) == "2026.12.24" and "Bezahlt: 2026.12.24" in p2.first_annot.info["content"]


def test_paid_stamp_when_filing_and_undo(tmp_path, monkeypatch):
    import pymupdf
    from app.pdf import stamp
    from app.session import Session
    abl, src = _session_setup(tmp_path, monkeypatch)
    s = Session(profile="P", use_ocr=False)
    s.analyze(s.collect(src))
    s.set_value(1, "Bezahlt", "2026.12.24")
    assert "Bezahlt" in s.docs[1].changed()
    s.set_checked(1, True)
    s.file(archive=False)
    d = s.docs[1]
    with pymupdf.open(str(d.path)) as doc:
        assert stamp.read(doc) == "2026.12.24"
    path = d.path
    s.undo()                                                                    # Ablegen rueckgaengig
    assert not path.exists()                                                    # Stempel stoert Rueckgaengig nicht
    # abgelegt, danach stempeln
    s.set_value(1, "Bezahlt", "")
    s.set_checked(1, True)
    s.file(archive=False)
    assert "gesetzt" in s.stamp_filed(1, "2027.01.10")
    with pymupdf.open(str(s.docs[1].path)) as doc:
        assert stamp.read(doc) == "2027.01.10"
    assert "entfernt" in s.stamp_filed(1, "")
    assert "nur auf abgelegte" in s.stamp_filed(0, "2027.01.10")


def test_gui_paid_field_and_context(tmp_path, monkeypatch):
    app = _qt()
    import datetime
    from PySide6.QtWidgets import QInputDialog
    from app.gui.main import MainWindow
    abl, src = _session_setup(tmp_path, monkeypatch)
    w = MainWindow(profile="P", use_ocr=False)
    w.session.input_dir = src
    w.run(wait=True)
    w.table.selectRow(1)
    w.show_doc(1)
    w.ed_paid.setText("24.12.2026")
    w._paid_edited()
    assert w.session.docs[1].values["Bezahlt"] == "2026.12.24" and "Bezahlt: 2026.12.24" in w.lbl_target.text()
    w.ed_paid.setText("morgen")
    w._paid_edited()
    assert w.session.docs[1].values["Bezahlt"] == "2026.12.24" and "Kein gültiges Datum" in w.log.toPlainText()
    w.btn_paid_today.click()
    assert w.session.docs[1].values["Bezahlt"] == datetime.date.today().strftime("%Y.%m.%d")
    w.btn_paid_clear.click()
    assert w.session.docs[1].values["Bezahlt"] == ""
    w.undo()
    assert w.session.docs[1].values["Bezahlt"]
    w.close()


def test_filed_file_back_in_input_is_new_again(tmp_path, monkeypatch):
    """0.9.26: abgelegte Datei wieder aus dem Archiv in den Eingang -> wird erneut erkannt (auch nach Neustart)."""
    import os
    import shutil
    import time
    from app.session import Session
    abl, src = _session_setup(tmp_path, monkeypatch)
    s = Session(use_ocr=False)
    s.analyze(s.collect(src))
    for i in range(len(s.docs)):
        s.set_checked(i, True)
    s.file()
    assert not list(src.glob("*.pdf"))                               # alle archiviert
    arch = next((src / "_Archiv").rglob("Scan 2.pdf"))
    assert src / "Scan 2.pdf" not in s.known_files()                 # vergessen
    shutil.copy2(arch, src / "Scan 2.pdf")                           # Benutzer holt sie zurueck (gleiche Zeit)
    new = [p for p in s.collect(src) if p not in s.known_files()]
    assert [p.name for p in new] == ["Scan 2.pdf"]
    s.analyze(new)
    assert src / "Scan 2.pdf" in s.known_files()                     # gelesen: wieder bekannt
    # Liste speichern und neu starten: Datei liegt (unveraendert) im Eingang, ihr Dokument ist offen
    s.save_state()
    s2 = Session(use_ocr=False)
    s2.input_dir = src
    pending = s2.restore_state()
    assert pending == [] and [d.parts[0].pdf.name for d in s2.docs] == ["Scan 2.pdf"]
    # ohne Archiv abgelegt, Datei bleibt liegen -> bekannt; vom Benutzer weggenommen -> vergessen
    s2.set_checked(0, True)
    s2.file(archive=False)
    assert (src / "Scan 2.pdf").exists() and src / "Scan 2.pdf" in s2.known_files()
    assert s2.note_listing(s2.collect(src)) == []
    shutil.move(src / "Scan 2.pdf", tmp_path / "weg.pdf")
    assert [p.name for p in s2.note_listing(s2.collect(src))] == ["Scan 2.pdf"]
    s2.save_state()
    shutil.move(tmp_path / "weg.pdf", src / "Scan 2.pdf")
    s3 = Session(use_ocr=False)
    s3.input_dir = src
    assert [p.name for p in s3.restore_state()] == ["Scan 2.pdf"]   # nach Neustart: neu


def test_gui_refiles_file_from_archive(tmp_path, monkeypatch):
    app = _qt()
    import os
    import shutil
    import time
    from PySide6.QtWidgets import QMessageBox
    from app.gui.main import MainWindow
    monkeypatch.setattr(QMessageBox, "question", lambda *a, **k: QMessageBox.StandardButton.Yes)
    abl, src = _session_setup(tmp_path, monkeypatch)
    w = MainWindow(use_ocr=False)
    w.session.input_dir = src
    w.run(wait=True)
    for i in range(len(w.session.docs)):
        w.session.set_checked(i, True)
    w.session.file()
    arch = next((src / "_Archiv").rglob("Scan 2.pdf"))
    shutil.copy2(arch, src / "Scan 2.pdf")
    old = time.time() - 10
    os.utime(src / "Scan 2.pdf", (old, old))
    w.chk_auto.setChecked(False)
    w.check_new(force=True, wait=True)
    w.thread.wait()
    app.processEvents()
    open_docs = [d.parts[0].pdf.name for d in w.session.docs if not d.filed]
    assert open_docs == ["Scan 2.pdf"]                               # nicht 'keine neuen Dateien'
    w.close()


def test_collect_uses_one_listing_and_fills_stat_cache(tmp_path, monkeypatch):
    """Debug-Log 0.9.25: 'Eingang lesen' 86-106 s auf N: - jetzt eine Ordnerliste, keine Rueckfrage je Datei."""
    import os
    from app import fscache
    from app.cli import collect_pdfs
    src = tmp_path / "in"
    (src / "sub").mkdir(parents=True)
    (src / "_alt").mkdir()
    for n in ("a.pdf", "B.PDF", "notiz.xyz"):
        (src / n).write_bytes(b"%PDF-1.4 x")
    (src / "sub" / "c.pdf").write_bytes(b"%PDF")
    (src / "_alt" / "d.pdf").write_bytes(b"%PDF")
    fscache.forget()
    assert [p.name for p in collect_pdfs(src)] == ["a.pdf", "B.PDF"]
    assert [p.name for p in collect_pdfs(src, recursive=True)] == ["a.pdf", "B.PDF", "c.pdf"]
    assert collect_pdfs(src / "a.pdf") == [src / "a.pdf"] and collect_pdfs(tmp_path / "fehlt") == []
    real = os.stat
    monkeypatch.setattr(fscache.os, "stat", lambda *a, **k: (_ for _ in ()).throw(AssertionError("Serverzugriff")))
    assert fscache.stat(src / "a.pdf").st_size == 10                   # aus der Liste
    monkeypatch.setattr(fscache.os, "stat", real)


def test_target_names_need_no_access_for_new_folders(tmp_path):
    from app.storage import naming
    root = tmp_path / "Ablage"
    (root / "SBB").mkdir(parents=True)
    (root / "SBB" / "a.pdf").write_bytes(b"x")
    naming.FS.clear()
    pl = naming.NamePlanner(root)
    calls = []
    orig = naming._listnames
    naming._listnames = lambda p: calls.append(p) or orig(p)
    try:
        t = naming.Target(folder=["Neu AG"], name_lang="a", name_kurz="a", chosen="lang", new_folders=["Neu AG"])
        assert pl._exists("Neu AG\\a.pdf", t) is False
        assert calls == []                                              # neuer Ordner: kein Zugriff
        assert pl._exists("SBB\\a.pdf") and not pl._exists("SBB\\b.pdf")
        assert calls == [root / "SBB"]                                  # eine Liste fuer beide Fragen
    finally:
        naming._listnames = orig


# ---------- Bezahlt-Stempel 0.9.26 ----------
def test_paid_stamp_user_line_and_dates(monkeypatch):
    import pymupdf
    from app.pdf import stamp
    monkeypatch.setenv("USERNAME", "ZurigoX")
    assert stamp.default_user() == "ZurigoX" and stamp.user_name("") == "ZurigoX"
    assert stamp.user_name("Markus") == "Markus" and stamp.user_name("-") == ""
    assert stamp.text_for("2026.12.24", "ZurigoX") == "Bezahlt: 2026.12.24\nZurigoX"
    w1, h1 = stamp.size_for(stamp.text_for("2026.12.24"))
    w2, h2 = stamp.size_for(stamp.text_for("2026.12.24", "ZurigoX"))
    assert h2 > h1 and w2 == w1 == stamp.WIDTH
    assert stamp.size_for(stamp.text_for("2026.12.24", "Sehr langer Benutzername Muster"))[0] > stamp.WIDTH
    # ausgeschriebene Daten (aus dem PDF markiert)
    assert stamp.normalize_date("25. Dezember 2026") == "2026.12.25"
    assert stamp.normalize_date("bezahlt am 3. März 2026") == "2026.03.03"
    assert stamp.normalize_date("Dec 25, 2026") == "2026.12.25" and stamp.normalize_date("morgen") == ""
    # Vorschlag aus dem Text
    assert stamp.find_paid_date("Rechnung\nBetrag dankend erhalten: 03.11.2026\n") == "2026.11.03"
    assert stamp.find_paid_date("Bezahlt am 25. Dezember 2026") == "2026.12.25"
    assert stamp.find_paid_date("Bitte bezahlen bis 31.01.2027\nZahlbar bis 31.01.2027") == ""
    doc = pymupdf.open()
    doc.new_page()
    assert stamp.apply(doc, "2026.12.24", "ZurigoX")
    page = doc[0]
    assert page.first_annot.info["content"] == "Bezahlt: 2026.12.24\nZurigoX"
    assert stamp.read(doc) == "2026.12.24"
    assert abs(page.first_annot.rect.height - h2) <= 2.5                      # + Rahmen


def _scan_page(tmp_path, texts):
    """Seite als Bild (wie ein Scan, ohne Textebene)."""
    import pymupdf
    src = pymupdf.open()
    p = src.new_page()
    for (x, y), t, size in texts:
        p.insert_text((x, y), t, fontsize=size)
    pix = p.get_pixmap(dpi=100)
    out = pymupdf.open()
    sp = out.new_page(width=p.rect.width, height=p.rect.height)
    sp.insert_image(sp.rect, pixmap=pix)
    return out


def test_paid_stamp_finds_free_place_on_scans_images_and_drawings(tmp_path):
    import pymupdf
    from app.pdf import stamp
    # Scan ohne Textebene: oben links und oben rechts beschrieben -> nicht dorthin
    doc = _scan_page(tmp_path, [((40, 60), "LOGO LINKS GROSS", 20), ((380, 60), "Absender rechts", 20)])
    r = stamp.apply(doc, "2026.12.24", "X")
    # moeglichst oben: gleich unter der beschriebenen Zeile, nicht unten auf der Seite
    assert r.free and 62 <= r.rect.y0 < 200 and r.where.startswith("freie Stelle oben")
    # Bild oben rechts, Linie oben links -> moeglichst weit oben daneben/darunter (nicht unten)
    doc = pymupdf.open()
    page = doc.new_page()
    pix = pymupdf.Pixmap(pymupdf.csRGB, pymupdf.IRect(0, 0, 40, 20), False)
    pix.set_rect(pix.irect, (0, 0, 200))
    page.insert_image(pymupdf.Rect(420, 20, 580, 80), pixmap=pix)
    page.draw_line((20, 40), (250, 40), color=(0, 0, 0), width=1)
    r = stamp.apply(doc, "2026.12.24")
    assert r.free and r.rect.y0 < 200 and "oben" in r.where
    assert not r.rect.intersects(pymupdf.Rect(420, 20, 580, 80)) and not r.rect.intersects(pymupdf.Rect(19, 39, 251, 41))
    # OCR-Woerter als weitere Hindernisse (falls das Pixelbild nichts zeigt)
    doc = pymupdf.open()
    doc.new_page()
    ocr = [pymupdf.Rect(400, 30, 560, 50), pymupdf.Rect(30, 30, 200, 50)]
    r = stamp.apply(doc, "2026.12.24", extra=ocr)
    assert r.free and r.rect.y0 < 200 and not any(r.rect.intersects(o) for o in ocr)
    # ganz voll: Ecke mit Hinweis
    doc = pymupdf.open()
    page = doc.new_page()
    for y in range(30, 830, 14):
        page.insert_text((10, y), "X" * 120, fontsize=11)
    r = stamp.apply(doc, "2026.12.24")
    assert r and not r.free and "kein freier Platz" in r.note
    # fester Ort und markierte Stelle
    doc = pymupdf.open()
    page = doc.new_page()
    page.insert_text((300, 800), "Fuss", fontsize=11)
    assert stamp.apply(doc, "2026.12.24", position="unten rechts").where == "unten rechts"
    r = stamp.apply(doc, "2026.12.24", position="100,200")
    assert (round(r.rect.x0), round(r.rect.y0)) == (100, 200) and r.free
    r = stamp.apply(doc, "2026.12.24", position="9999,9999")                  # bleibt auf der Seite
    page = doc[0]
    assert page.rect.contains(r.rect)


def test_paid_stamp_settings_profile_and_filing_note(tmp_path, monkeypatch):
    import pymupdf
    from app.cli import main
    from app.pdf import stamp
    from app.session import Session
    abl, src = _session_setup(tmp_path, monkeypatch)
    monkeypatch.setenv("USERNAME", "ZurigoX")
    assert main(["--einstellen", "stempel_ort=mitte"]) == 2
    assert main(["--einstellen", "stempel_ort=unten links", "stempel_name=Buchhaltung"]) == 0
    st = Settings.load()
    assert st.stempel_ort == "unten links" and st.stempel_name == "Buchhaltung"
    s = Session(profile="P", use_ocr=False)
    assert s.stamp_user() == "Buchhaltung"
    assert main(["--profil", "P", "--einstellen", "stempel_name=Markus"]) == 0
    s = Session(profile="P", use_ocr=False)
    assert s.stamp_user() == "Markus"
    s.analyze(s.collect(src))
    s.set_value(1, "Bezahlt", "2026.12.24")
    assert s.stamp_position(s.docs[1]) == "unten links"
    s.set_stamp_pos(1, "oben rechts")
    s.undo()
    assert s.docs[1].stamp_pos == ""                                           # Rueckgaengig
    s.set_stamp_pos(1, "oben rechts")
    s.set_checked(1, True)
    s.file(archive=False)
    d = s.docs[1]
    with pymupdf.open(str(d.path)) as doc:
        page = doc[0]
        a = page.first_annot
        assert a.info["content"] == "Bezahlt: 2026.12.24\nMarkus"
        assert a.rect.x1 > page.rect.width / 2 and a.rect.y0 < 100               # oben rechts
    # nachtraeglich: anderer Ort, Steuerkopie nicht vorhanden
    msg = s.stamp_filed(1, "2027.01.10", "unten links")
    assert "gesetzt (unten links)" in msg and s.docs[1].stamp_pos == "unten links"
    # volle Seite: Hinweis in der Meldung beim Ablegen
    full = src / "voll.pdf"
    make_pdf(full, [""])
    with pymupdf.open(str(full)) as doc:
        page = doc[0]
        for y in range(30, 830, 14):
            page.insert_text((10, y), "SBB AG Rechnung " * 8, fontsize=11)
        doc.saveIncr()
    s.analyze([full])
    i = next(k for k, x in enumerate(s.docs) if x.parts[0].pdf == full)
    s.set_value(i, "Bezahlt", "2026.12.24")
    s.set_stamp_pos(i, "automatisch")
    s.set_checked(i, True)
    s.file(indices=[i], archive=False)
    assert "kein freier Platz" in s.docs[i].message
    # Ort wird mit der Liste gespeichert
    s.docs[0].stamp_pos = "120,300"
    s.save_state()
    s2 = Session(profile="P", use_ocr=False)
    s2.input_dir = src
    s2.restore_state()
    assert any(x.stamp_pos == "120,300" for x in s2.docs)


def test_gui_paid_calendar_pick_position_hint_dialog(tmp_path, monkeypatch):
    app = _qt()
    from PySide6.QtCore import QDate
    from app.gui.main import MainWindow
    from app.gui.stamp_dialog import StampDialog
    abl, src = _session_setup(tmp_path, monkeypatch)
    make_pdf(src / "Scan 5.pdf", ["SBB AG\nRechnung\nHerr\nMarkus Zürcher\nRechnungsnummer: 2026-005\n"
                                  "Rechnungsdatum: 01.12.2026\nBetrag dankend erhalten am 25. Dezember 2026\n"
                                  "Total CHF 9.00\n"])
    w = MainWindow(profile="P", use_ocr=False)
    w.session.input_dir = src
    w.run(wait=True)
    row = next(k for k, d in enumerate(w.session.docs) if d.parts[0].pdf.name == "Scan 5.pdf")
    w.table.selectRow(row)
    w.show_doc(row)
    # Vorschlag aus dem Text
    assert w.btn_paid_hint.isVisibleTo(w) and "2026.12.25" in w.btn_paid_hint.text()
    w.btn_paid_hint.click()
    assert w.session.docs[row].values["Bezahlt"] == "2026.12.25" and not w.btn_paid_hint.isVisibleTo(w)
    # Kalender
    w._paid_calendar()
    w._paid_cal.clicked.emit(QDate(2026, 11, 3))
    assert w.session.docs[row].values["Bezahlt"] == "2026.11.03"
    # aus dem PDF markieren (Datum ausgeschrieben)
    g = w._start[row]
    page = w.session.docs[row].pages[0]
    words = w.positions.words_for(*page)
    line = [x for x in words if x.text in ("25.", "Dezember")]
    w.start_pick("Bezahlt")
    w._picked(g, (0, min(x.y0 for x in line) - 1, 600, max(x.y1 for x in line) + 1))
    assert w.session.docs[row].values["Bezahlt"] == "2026.12.25"
    # Ort: Auswahl und Stelle in der Vorschau
    w.cb_paid_pos.setCurrentIndex(w.cb_paid_pos.findData("unten links"))
    w.cb_paid_pos.activated.emit(w.cb_paid_pos.currentIndex())
    assert w.session.docs[row].stamp_pos == "unten links" and "(unten links)" in w.lbl_target.text()
    w.start_pick("Stempelort")
    w._picked(g, (200, 300, 380, 340))
    assert w.session.docs[row].stamp_pos == "200,300" and "markiert" in w.cb_paid_pos.currentText()
    # Dialog fuer abgelegte PDFs
    dlg = StampDialog(w, "2026.12.24", "oben links", "ZurigoX")
    assert dlg.result_values() == ("2026.12.24", "oben links")
    dlg.chk_remove.setChecked(True)
    assert dlg.result_values()[0] == ""
    dlg = StampDialog(w, "", "50,60", "")
    assert dlg.result_values()[1] == "50,60"
    w.session.set_checked(row, True)
    w.session.file(indices=[row], archive=False)
    assert "gesetzt" in w.stamp_filed(row, "2027.01.02", "oben rechts")
    w.close()


def test_delete_doc_from_list_and_disk_with_undo(tmp_path, monkeypatch):
    from app.session import Session
    from app.storage import trash
    monkeypatch.setattr(trash, "_recycle", lambda path: False)      # wie Netzlaufwerk: _Geloescht (auch Windows)
    abl, src = _session_setup(tmp_path, monkeypatch)
    sbb = ("SBB AG\nRechnung\nHerr\nMarkus Zürcher\nRechnungsnummer: {}\nRechnungsdatum: 01.12.2026\n"
           "Total CHF 9.00\n")
    make_pdf(src / "Sammel.pdf", [sbb.format("2026-101"), sbb.format("2026-102")])
    s = Session(use_ocr=False)
    s.analyze(s.collect(src))
    labels = [d.label for d in s.docs]
    # offenes Dokument: Original wandert nach _Geloescht (Linux/Netz: kein Papierkorb), Liste ohne Eintrag
    i = labels.index("Scan 2.pdf S.1")
    files, kept = s.delete_plan(i)
    assert files == [src / "Scan 2.pdf"] and kept == []
    msgs = s.delete_doc(i)
    assert not (src / "Scan 2.pdf").exists() and "Scan 2.pdf S.1" not in [d.label for d in s.docs]
    moved = list((src / trash.FOLDER).rglob("Scan 2.pdf"))
    assert len(moved) == 1 and "Gelöscht" in msgs[0]
    assert src / "Scan 2.pdf" not in s.collect(src)                         # _Geloescht wird nicht eingelesen
    s.undo()                                                                 # zurueck: Liste und Datei
    assert (src / "Scan 2.pdf").exists() and "Scan 2.pdf S.1" in [d.label for d in s.docs]
    # Datei mit zwei Dokumenten: erstes loeschen -> Datei bleibt; zweites dann -> Datei weg
    k = [d.label for d in s.docs].index("Sammel.pdf S.1")
    assert s.delete_plan(k) == ([], [src / "Sammel.pdf"])
    assert "Datei bleibt" in s.delete_doc(k)[0] and (src / "Sammel.pdf").exists()
    k = [d.label for d in s.docs].index("Sammel.pdf S.2")
    s.delete_doc(k)
    assert not (src / "Sammel.pdf").exists()
    # abgelegtes Dokument: abgelegte Datei (in der Ablage nach _Geloescht)
    j = [d.label for d in s.docs].index("Scan 10.pdf S.1")
    s.set_checked(j, True)
    s.file(indices=[j], archive=False)
    filed = s.docs[j].path
    assert s.delete_plan(j)[0] == [filed]
    s.delete_doc(j)
    assert not filed.exists() and list((abl / trash.FOLDER).rglob(filed.name))
    assert (src / "Scan 10.pdf").exists()                                    # Original bleibt


def test_second_location_copy_history_and_tax(tmp_path, monkeypatch):
    import pymupdf
    from app import session as sess
    from app.pdf import stamp
    from app.session import Session
    abl, src = _session_setup(tmp_path, monkeypatch)
    s = Session(profile="P", use_ocr=False)
    s.analyze(s.collect(src))
    second = tmp_path / "Zweiter Ort" / "Buchhaltung"
    s.set_copy_dir(1, str(second))
    assert sess.copy_history() == [str(second)]
    for n in range(25):                                                       # nur die letzten 20
        sess.remember_copy_dir(str(tmp_path / f"o{n}"))
    sess.remember_copy_dir(str(second))
    hist = sess.copy_history()
    assert len(hist) == 20 and hist[0] == str(second) and hist.count(str(second)) == 1
    s.undo()
    assert s.docs[1].copy_dir == ""
    s.set_copy_dir(1, str(second))
    s.set_value(1, "Steuer", "ja")                                            # zusammen mit Steuer
    s.set_value(1, "Bezahlt", "2026.12.24")
    s.set_checked(1, True)
    s.file(indices=[1], archive=False)
    d = s.docs[1]
    assert d.copy_path == second / d.path.name and d.copy_path.exists()
    assert "Kopie:" in d.message and "Steuer" in d.message                    # Steuer: hier ohne Steuerordner
    with pymupdf.open(str(d.copy_path)) as doc:
        assert stamp.read(doc) == "2026.12.24"                                # Kopie der gestempelten Datei
    name = d.path.name
    s.undo_last()                                                             # Ablegen rueckgaengig: Kopie weg
    assert not (second / name).exists() and not s.docs[1].filed
    s.set_checked(1, True)
    s.file(indices=[1], archive=False)
    s.stamp_filed(1, "2027.01.05")
    with pymupdf.open(str(s.docs[1].copy_path)) as doc:
        assert stamp.read(doc) == "2027.01.05"                                # nachtraeglich mitgestempelt


def test_gui_second_location_delete_and_close_prompt(tmp_path, monkeypatch):
    app = _qt()
    from PySide6.QtWidgets import QFileDialog, QMessageBox
    from app.gui.main import MainWindow
    abl, src = _session_setup(tmp_path, monkeypatch)
    answers = []
    monkeypatch.setattr(QMessageBox, "question", lambda *a, **k: answers.pop(0))
    w = MainWindow(profile="P", use_ocr=False)
    w.session.input_dir = src
    w.run(wait=True)
    w.table.selectRow(1)
    w.show_doc(1)
    # zweiter Ort: neuen Ordner waehlen, dann steht er in der Auswahl
    folder = tmp_path / "Kopie"
    monkeypatch.setattr(QFileDialog, "getExistingDirectory", lambda *a, **k: str(folder))
    assert "Zweiter Ort hinzufügen" in w.lbl_target.text() and "aendern:kopie" in w.lbl_target.text()
    m = w.place_menu("kopie")
    next(a for a in m.actions() if a.text().startswith("Ordner wählen – nur")).trigger()
    assert w.session.docs[1].copy_dir == str(folder)
    assert "+ Zweiter Ort: " + str(folder) in w.lbl_target.text()
    w.table.selectRow(0)
    w.show_doc(0)
    m = w.place_menu("kopie")
    recent = next(a for a in m.actions() if a.menu() is not None).menu()
    assert [a.text() for a in recent.actions()] == [str(folder)] and w.session.docs[0].copy_dir == ""
    # loeschen mit Rueckfrage: Nein -> nichts; Ja -> weg
    n = len(w.session.docs)
    answers[:] = [QMessageBox.StandardButton.No]
    assert w.delete_doc(0) == [] and len(w.session.docs) == n
    answers[:] = [QMessageBox.StandardButton.Yes]
    assert w.delete_doc(0) and len(w.session.docs) == n - 1
    # Schliessen: geprueftes Dokument -> Abbrechen bleibt offen, Ja legt ab
    w.session.set_checked(0, True)
    answers[:] = [QMessageBox.StandardButton.Cancel]
    assert w._ask_file_on_close() is False
    answers[:] = [QMessageBox.StandardButton.Yes]
    first = w.session.docs[0]
    assert w._ask_file_on_close() is True and first.filed
    assert first not in w.session.docs and first in w.session.filed_docs    # abgelegt: aus der Liste
    w._closing_asked = True
    w.close()


def test_delete_key_only_in_list():
    app = _qt()
    from PySide6.QtCore import Qt
    from app.gui.main import MainWindow
    w = MainWindow(use_ocr=False)
    assert w.sc_delete.context() == Qt.ShortcutContext.WidgetShortcut and w.sc_delete.parent() is w.table
    w._closing_asked = True
    w.close()


def test_gui_filed_docs_leave_list_and_undo_brings_back(tmp_path, monkeypatch):
    app = _qt()
    import pymupdf
    from PySide6.QtWidgets import QMessageBox
    from app.pdf import stamp
    from app.gui.main import MainWindow
    monkeypatch.setattr(QMessageBox, "question", lambda *a, **k: QMessageBox.StandardButton.Yes)
    abl, src = _session_setup(tmp_path, monkeypatch)
    w = MainWindow(profile="P", use_ocr=False)
    w.session.input_dir = src
    w.run(wait=True)
    assert w.chk_hide_filed.isChecked()
    w.session.set_checked(1, True)
    w.table.selectRow(2)
    w.show_doc(2)
    w.file_checked()
    s = w.session
    assert [d.label for d in s.docs] == ["scan 1.pdf S.1-2", "Scan 10.pdf S.1"] and len(s.filed_docs) == 1
    assert s.docs[w.current()].label == "Scan 10.pdf S.1"                     # Auswahl bleibt
    filed = s.filed_docs[0].path
    assert src / "Scan 2.pdf" in s.known_files() or not (src / "Scan 2.pdf").exists()
    # nachtraeglich stempeln, obwohl nicht mehr in der Liste
    assert "gesetzt" in w.stamp_any_pdf(str(filed), "2026.12.24", "oben links")
    with pymupdf.open(str(filed)) as doc:
        assert stamp.read(doc) == "2026.12.24"
    w.undo()                                     # Ablegen rueckgaengig: wieder da (gestempelte Datei bleibt, s. Log)
    assert "Scan 2.pdf S.1" in [d.label for d in s.docs] and not s.filed_docs
    # ausschalten: abgelegte bleiben sichtbar (Einstellung gespeichert)
    w.chk_hide_filed.setChecked(False)
    assert Settings.load().abgelegte_ausblenden is False
    i = [d.label for d in s.docs].index("Scan 2.pdf S.1")
    s.set_checked(i, True)
    w.file_checked()
    assert s.docs[i].filed and not s.filed_docs
    w._closing_asked = True
    w.close()


def test_gui_open_target_folders(tmp_path, monkeypatch):
    app = _qt()
    from app.gui.main import MainWindow
    abl, src = _session_setup(tmp_path, monkeypatch)
    w = MainWindow(profile="P", use_ocr=False)
    w.session.input_dir = src
    w.run(wait=True)
    opened = []
    w._open_folder = lambda folder, select=None: opened.append((folder, select))
    w.table.selectRow(1)
    w.show_doc(1)
    second = tmp_path / "Zweit" / "neu"                       # gibt es noch nicht
    w._set_copy_dir(str(second))
    assert [lbl for lbl, _f, _x in w._target_dirs] == ["Ablage", "Zweiter Ort"]
    assert "ordner:0" in w.lbl_target.text() and "ordner:1" in w.lbl_target.text()
    assert "Alle 2" in w.btn_open_targets.text()
    w._target_link("ordner:0")                                # einzeln
    assert opened == [(abl / "SBB", None)]
    opened.clear()
    w.btn_open_targets.click()                                # alle zusammen
    assert [f for f, _ in opened] == [abl / "SBB", tmp_path]  # zweiter Ort fehlt noch: naechster vorhandener
    assert "noch nicht vorhanden" in w.log.toPlainText()
    opened.clear()
    assert w.open_all_target_dirs() == [abl / "SBB", tmp_path]  # ganze Liste, je Ordner einmal
    # abgelegt: Ordner mit markierter Datei
    w.session.settings.abgelegte_ausblenden = False
    w.session.set_checked(1, True)
    w.file_checked()
    w.table.selectRow(1)
    w.show_doc(1)
    opened.clear()
    w.open_target_dirs()
    d = w.session.docs[1]
    assert opened[0] == (d.path.parent, d.path) and opened[1] == (second, d.copy_path)
    w._closing_asked = True
    w.close()


def _osd_ok() -> bool:
    import shutil
    import subprocess
    exe = Settings().tesseract_cmd or shutil.which("tesseract")
    if not exe:
        return False
    try:
        return "osd" in subprocess.run([exe, "--list-langs"], capture_output=True, text=True, timeout=20).stdout
    except Exception:
        return False


def _rotated_scan(path, angle):
    """Rechnung als Scan, um angle Grad gegen den Uhrzeigersinn gedreht (wie schief eingelegt)."""
    import io
    import pymupdf
    from PIL import Image
    src = pymupdf.open()
    p = src.new_page()
    y = 72
    for ln in ["SBB AG", "Rechnung", "Herr Markus Zürcher", "Baumgartenweg 1", "5300 Turgi",
               "Rechnungsnummer: 2026-001", "Rechnungsdatum: 01.12.2026", "Halbtax 1 Jahr 190.00",
               "Total CHF 190.00", "Vielen Dank für Ihre Zahlung und freundliche Grüsse"]:
        p.insert_text((60, y), ln, fontsize=12)
        y += 20
    im = Image.open(io.BytesIO(p.get_pixmap(dpi=150).tobytes("png"))).rotate(angle, expand=True)
    out = pymupdf.open()
    sp = out.new_page(width=im.width * 72 / 150, height=im.height * 72 / 150)
    b = io.BytesIO()
    im.save(b, "PNG")
    sp.insert_image(sp.rect, stream=b.getvalue())
    out.save(str(path))


@pytest.mark.skipif(not _osd_ok(), reason="Tesseract mit OSD (osd.traineddata) fehlt")
def test_rotated_scans_are_read_shown_and_filed_upright(tmp_path, monkeypatch):
    import pymupdf
    from app.pdf import stamp
    from app.session import Session
    abl, src = _session_setup(tmp_path, monkeypatch)
    for f in list(src.glob("*.pdf")):
        f.unlink()
    _rotated_scan(src / "quer.pdf", 90)
    _rotated_scan(src / "kopf.pdf", 180)
    s = Session(profile="P", use_ocr=True)
    s.analyze(s.collect(src))
    by = {d.parts[0].pdf.name: d for d in s.docs}
    assert s.rotations(src / "quer.pdf") == {1: 90} and s.rotations(src / "kopf.pdf") == {1: 180}
    for d in by.values():
        assert d.values["Lieferant"] == "SBB" and d.values["Nummer"] == "2026-001"      # Text richtig gelesen
    with pymupdf.open(str(s.local_path(src / "quer.pdf"))) as doc:                         # Vorschau aufrecht
        page = doc[0]
        assert page.rect.height > page.rect.width
    assert pymupdf.open(str(src / "quer.pdf"))[0].rotation == 0                           # Original unveraendert
    i = s.docs.index(by["quer.pdf"])
    s.set_value(i, "Bezahlt", "2026.12.24")
    s.set_checked(i, True)
    s.file(indices=[i], archive=False)
    with pymupdf.open(str(s.docs[i].path)) as doc:
        page = doc[0]
        assert page.rotation == 90 and page.rect.height > page.rect.width                 # aufrecht abgelegt
        assert page.search_for("Halbtax")                                                  # durchsuchbar
        a = page.first_annot
        assert stamp.read(doc) == "2026.12.24"
        assert (a.rect * page.rotation_matrix).y0 < 120                                    # oben in der Ansicht
    # gespeicherte Liste: Drehung bleibt (Vorschau gleich aufrecht, ohne neu zu lesen)
    s.save_state()
    s2 = Session(profile="P", use_ocr=True)
    s2.input_dir = src
    s2.restore_state()
    assert s2.rotations(src / "kopf.pdf") == {1: 180}
    # ausschaltbar
    st = Settings.load()
    st.ocr_drehen = False
    from app.pdf.reader import read_pdf
    assert read_pdf(src / "kopf.pdf", st)[0].rotate == 0


def test_rotated_copy_and_pagecache_keep_rotation(tmp_path, monkeypatch):
    import pymupdf
    from app.pdf import pagecache
    from app.pdf.reader import PageContent
    from app.pdf.rotate import rotated_copy
    monkeypatch.setenv("RS_DATA_DIR", str(tmp_path / "data"))
    f = tmp_path / "a.pdf"
    make_pdf(f, ["eins", "zwei"])
    assert rotated_copy(f, {}) == f
    c = rotated_copy(f, {2: 270})
    assert c != f and rotated_copy(f, {2: 270}) == c
    with pymupdf.open(str(c)) as doc:
        assert [p.rotation for p in doc] == [0, 270]
    st = Settings.load()
    pagecache.save_pages(f, st, True, [PageContent(1, "x", "ocr"), PageContent(2, "y", "ocr", rotate=90)])
    assert [p.rotate for p in pagecache.load_pages(f, st, True)] == [0, 90]


_HALF_PDF = (b"%PDF-1.7\n1 0 obj\n<< /Type /Catalog /Pages 2 0 R >>\nendobj\n"
             b"2 0 obj\n<< /Type /Pages /Kids [] /Count 0 >>\nendobj\n")     # Scanner hat erst den Kopf geschrieben


def test_half_written_scan_is_retried_not_swallowed(tmp_path, monkeypatch):
    """Debug-Log 2026.12.18 11:18: neue Datei gemeldet, '0 Dokument(e)', danach nie wieder versucht."""
    import os
    import time
    from app.pdf import pagecache
    from app.pdf.reader import PdfProblem
    from app.session import Session
    abl, src = _session_setup(tmp_path, monkeypatch)
    f = src / "E77676A2X113106_01012018_000124_000226.pdf"
    f.write_bytes(_HALF_PDF)
    s = Session(profile="P", use_ocr=False)
    with pytest.raises(PdfProblem, match="noch geschrieben"):
        s.analyze_pdf(f)
    assert f not in s.known_files() and f in s.not_ready                       # nicht 'erledigt'
    assert pagecache.load_pages(f, s.settings, False) is None                   # nicht als leer gemerkt
    # Scanner fertig: gleiche Datei, jetzt mit Seite -> wird gelesen
    make_pdf(f, ["SBB AG\nRechnung\nHerr\nMarkus Zürcher\nRechnungsnummer: 2026-124\n"
                 "Rechnungsdatum: 01.12.2026\nTotal CHF 9.00\n"])
    old = time.time() - 10
    os.utime(f, (old, old))
    docs = s.analyze_pdf(f)
    assert len(docs) == 1 and f not in s.not_ready


def test_gui_half_written_scan_on_network_waits_then_appears(tmp_path, monkeypatch):
    app = _qt()
    import os
    import time
    from PySide6.QtWidgets import QMessageBox
    from app.gui.main import MainWindow
    monkeypatch.setattr(QMessageBox, "question", lambda *a, **k: QMessageBox.StandardButton.Yes)
    abl, src = _session_setup(tmp_path, monkeypatch)
    monkeypatch.setenv("RS_NETZ_TEST", str(src))                                 # Eingang 'auf N:'
    w = MainWindow(profile="P", use_ocr=False)
    w.session.input_dir = src
    w.run(wait=True)
    n = len(w.session.docs)
    f = src / "E77676A2X113106_01012018_000124_000226.pdf"
    f.write_bytes(_HALF_PDF)
    old = time.time() - 10
    os.utime(f, (old, old))
    w.chk_auto.setChecked(True)
    w.check_new(wait=True)                    # 1. Suche: neu, aber noch nicht zweimal gleich -> warten
    assert len(w.session.docs) == n and not (w.thread and w.thread.isRunning())
    w.check_new(wait=True)                    # 2. Suche: gleich geblieben -> lesen; 0 Seiten -> Meldung, kein Haken
    if w.thread:
        w.thread.wait()
    app.processEvents()
    assert "noch geschrieben" in w.log.toPlainText() and f not in w.session.known_files()
    w.check_new(wait=True)                    # unveraendert: nicht dauernd neu versuchen
    assert not (w.thread and w.thread.isRunning() and f in (w.thread.pdfs or []))
    # Scanner fertig
    make_pdf(f, ["SBB AG\nRechnung\nHerr\nMarkus Zürcher\nRechnungsnummer: 2026-124\n"
                 "Rechnungsdatum: 01.12.2026\nTotal CHF 9.00\n"])
    os.utime(f, (old, old))
    for _ in range(2):                        # zweimal sehen (fertig?), dann lesen
        w.check_new(wait=True)
        if w.thread:
            w.thread.wait()
        app.processEvents()
    assert any(d.parts[0].pdf == f for d in w.session.docs)
    w._closing_asked = True
    w.close()


def test_restored_list_rereads_file_that_had_no_pages(tmp_path, monkeypatch):
    """Alte Liste (vor 0.9.29) mit einer Datei ohne Dokument und ohne gelesene Seiten: beim Start nochmals."""
    import json
    from app.pdf.pagecache import file_stamp
    from app.session import Session
    abl, src = _session_setup(tmp_path, monkeypatch)
    s = Session(profile="P", use_ocr=False)
    s.input_dir = src
    s.analyze(s.collect(src))
    s.save_state()
    p = s.state_path()
    data = json.loads(p.read_text(encoding="utf-8"))
    f = src / "neu.pdf"
    make_pdf(f, ["SBB AG\nRechnung\nRechnungsnummer: 2026-777\nTotal CHF 1.00\n"])
    data["dateien"][str(f)] = list(file_stamp(f))                              # 'bekannt', aber nie gelesen
    p.write_text(json.dumps(data), encoding="utf-8")
    s2 = Session(profile="P", use_ocr=False)
    s2.input_dir = src
    assert s2.restore_state() == [f]


def test_gui_typed_value_is_kept_and_target_updates(tmp_path, monkeypatch):
    """Wert getippt und ohne das Feld zu verlassen weiter (Strg+Enter, anderes Dokument): Wert und Pfad stimmen."""
    app = _qt()
    from app.gui.main import MainWindow
    abl, src = _session_setup(tmp_path, monkeypatch)
    w = MainWindow(profile="P", use_ocr=False)
    w.session.input_dir = src
    w.run(wait=True)
    s = w.session
    w.table.selectRow(1)
    w.show_doc(1)
    ed = w.inputs["Nummer"]
    ed.setText("X-99")
    ed.textEdited.emit("X-99")                           # wie Tippen (ohne Enter)
    w._preview_target()
    assert "X-99" in w.lbl_target.text() and "Vorschau" in w.lbl_target.text()
    assert s.docs[1].values["Nummer"] == "2026-002"     # noch nicht uebernommen
    w.check_and_next()                                   # Strg+Enter
    assert s.docs[1].values["Nummer"] == "X-99" and "X-99" in s.target_text(s.docs[1])
    assert s.docs[1].checked
    # anderes Dokument waehlen, waehrend getippt wird: Wert gehoert zum alten Dokument
    w.table.selectRow(0)
    w.show_doc(0)
    led = w.inputs["Lieferant"].lineEdit()
    led.setText("Swisscom")
    led.textEdited.emit("Swisscom")
    w.table.selectRow(2)
    w.show_doc(2)
    assert s.docs[0].values["Lieferant"] == "Swisscom" and "Swisscom" in s.target_text(s.docs[0])
    assert s.docs[2].values["Lieferant"] == "SBB"
    assert w.inputs["Lieferant"].currentText() == "SBB"
    w.undo()                                             # einzeln rueckgaengig
    assert s.docs[0].values["Lieferant"] == "SBB"
    w._closing_asked = True
    w.close()


def test_gui_recognize_asks_current_or_all(tmp_path, monkeypatch):
    app = _qt()
    from app.gui.main import MainWindow
    abl, src = _session_setup(tmp_path, monkeypatch)
    w = MainWindow(profile="P", use_ocr=False)
    w.session.input_dir = src
    w.run(wait=True)
    s = w.session
    w.table.selectRow(1)
    w.show_doc(1)
    s.set_value(1, "Leistung", "von Hand")
    s.set_value(0, "Leistung", "auch von Hand")
    asked = []
    w._ask_run_scope = lambda label, n: asked.append((label, n)) or "aktuell"
    w.run_menu()
    assert asked == [("Scan 2.pdf S.1", 3)]
    assert s.docs[1].values["Leistung"] != "von Hand" and s.docs[0].values["Leistung"] == "auch von Hand"
    w._ask_run_scope = lambda label, n: None             # Abbrechen
    assert w.run_menu() is False and s.docs[0].values["Leistung"] == "auch von Hand"
    w._ask_run_scope = lambda label, n: "alle"           # alle: ohne zweite Rueckfrage neu einlesen
    w.run_menu()
    w.thread.wait()
    app.processEvents()
    assert len(s.docs) == 3 and s.docs[0].values["Leistung"] != "auch von Hand"
    w._closing_asked = True
    w.close()


def test_recipient_name_without_umlaut_still_routes_to_own_ablage(tmp_path, monkeypatch):
    """Screenshot 2026.12.18: Empfaenger 'Markus Zurcher' (aus dem Scan) -> landete im Unbekannt-Ordner."""
    from app.cli import main
    from app.profiles import Recipient, recipient_for_name
    from app.session import Session
    mz, kz = Recipient("Markus Zürcher", "A", ["M. Zürcher"]), Recipient("Karl Zürcher", "B")
    for n in ("Markus Zürcher", "Markus Zurcher", "MARKUS ZUERCHER", "Markus Daniel Zurcher", "Zürcher Markus",
              "Markus Zürchet"):
        assert recipient_for_name(n, [mz, kz]) is mz, n
    assert recipient_for_name("Zürcher", [mz, kz]) is None and recipient_for_name("Peter Muster", [mz, kz]) is None
    assert recipient_for_name("?", [mz]) is None
    abl, src = _session_setup(tmp_path, monkeypatch)
    unk = tmp_path / "Unbekannte"
    assert main(["--profil", "P", "--einstellen", f"unbekannt={unk}"]) == 0
    s = Session(profile="P", use_ocr=False)
    s.analyze(s.collect(src))
    s.docs[1].values["Empfaenger"] = "Markus Zurcher"          # alter Wert (z. B. gespeicherte Liste)
    s.replan()
    assert s.target_text(s.docs[1]).startswith(str(abl)) and not s.recipient_problem(s.docs[1])
    s.set_value(1, "Empfaenger", "Markus Daniel Zurcher")       # markiert/eingetippt -> richtiger Name
    assert s.docs[1].values["Empfaenger"] == "Markus Zürcher"
    s.set_value(1, "Empfaenger", "Peter Muster")
    assert s.target_text(s.docs[1]).startswith(str(unk))
    assert "gehört nicht zum Profil" in s.recipient_problem(s.docs[1])


def _fake_ollama_models(root):
    """Zwei Modelle wie bei Ollama: gemeinsamer Baustein, je ein eigener."""
    import hashlib
    import json

    def blob(data: bytes) -> str:
        d = "sha256:" + hashlib.sha256(data).hexdigest()
        (root / "blobs").mkdir(parents=True, exist_ok=True)
        (root / "blobs" / d.replace(":", "-")).write_bytes(data)
        return d
    shared = blob(b"gemeinsame Gewichte " * 1000)
    for name, tag, own in (("qwen3.5", "9b", b"A" * 3000), ("gemma3", "4b", b"B" * 2000)):
        m = root / "manifests" / "registry.ollama.ai" / "library" / name
        m.mkdir(parents=True, exist_ok=True)
        (m / tag).write_text(json.dumps({"config": {"digest": blob(own + b"cfg")},
                                         "layers": [{"digest": shared}, {"digest": blob(own)}]}))


def test_model_pack_export_import(tmp_path, monkeypatch):
    import zipfile
    from app.llm import modelpack
    monkeypatch.setenv("RS_DATA_DIR", str(tmp_path / "data"))
    old, new = tmp_path / "alt" / "models", tmp_path / "neu" / "models"
    _fake_ollama_models(old)
    monkeypatch.setenv("OLLAMA_MODELS", str(old))
    ms = modelpack.list_models()
    assert [m["name"] for m in ms] == ["gemma3:4b", "qwen3.5:9b"] and all(m["vollstaendig"] for m in ms)
    out = modelpack.export_models(["qwen3.5:9b"], tmp_path / "rechnungs-sortierer-modelle_x.zip")
    with zipfile.ZipFile(out) as z:
        names = z.namelist()
        assert all(i.compress_type == zipfile.ZIP_STORED for i in z.infolist())
    assert len([n for n in names if "/blobs/" in n]) == 3 and not any("gemma3" in n for n in names)
    with pytest.raises(FileNotFoundError):
        modelpack.export_models(["gibtsnicht:1b"], tmp_path / "x.zip")
    # neuer Rechner
    msgs = modelpack.import_models(out, root=new)
    assert "qwen3.5:9b" in msgs[0]
    assert [m["name"] for m in modelpack.list_models(new)] == ["qwen3.5:9b"]
    assert modelpack.list_models(new)[0]["vollstaendig"]
    # zweites Modell: gemeinsamer Baustein wird nicht nochmals kopiert
    out2 = modelpack.export_models(["gemma3:4b"], tmp_path / "m2.zip")
    assert "1 Baustein(e) waren schon da" in modelpack.import_models(out2, root=new)[1]
    # beschaedigter Baustein wird erkannt
    bad = tmp_path / "bad.zip"
    with zipfile.ZipFile(out2) as zin, zipfile.ZipFile(bad, "w") as zout:
        for i in zin.infolist():
            data = zin.read(i)
            if "/blobs/" in i.filename and len(data) == 2000:
                data = b"C" * 2000
            zout.writestr(i, data)
    with pytest.raises(ValueError, match="beschaedigt"):
        modelpack.import_models(bad, root=tmp_path / "drei")


def test_app_export_with_models_and_installer_folder(tmp_path, monkeypatch):
    import zipfile
    from app.bundle import TOP, build
    from app.llm import modelpack
    monkeypatch.setenv("RS_DATA_DIR", str(tmp_path / "data"))
    _fake_ollama_models(tmp_path / "models")
    monkeypatch.setenv("OLLAMA_MODELS", str(tmp_path / "models"))
    seen = []
    pkg = build(tmp_path / "paket.zip", with_data=False, models=["gemma3:4b"], progress=lambda d, t: seen.append(d))
    assert seen and seen[-1] > 0
    with zipfile.ZipFile(pkg) as z:
        assert f"{TOP}/ki-modelle/{modelpack.MARKER}" in z.namelist()
        z.extractall(tmp_path / "entpackt")
    found = modelpack.find_package(tmp_path / "entpackt" / TOP)                  # wie der Installer sucht
    assert found.name == "ki-modelle"
    modelpack.import_models(found, root=tmp_path / "ziel")
    assert [m["name"] for m in modelpack.list_models(tmp_path / "ziel")] == ["gemma3:4b"]
    ps = (Path(__file__).parent.parent / "app" / "installer" / "install.ps1").read_text(encoding="utf-8")
    assert "--modelle-import" in ps and "ki-modelle" in ps


def test_models_dialog_shows_averages_over_last_x(tmp_path, monkeypatch):
    app = _qt()
    from app.cli import main
    from app.gui.models_dialog import ModelsDialog
    from app.llm import ratings
    monkeypatch.setenv("RS_DATA_DIR", str(tmp_path / "data"))
    _fake_ollama_models(tmp_path / "models")
    monkeypatch.setenv("OLLAMA_MODELS", str(tmp_path / "models"))
    st = Settings.load()
    st.ollama_model = "qwen3.5:9b"
    st.save()
    # qwen: alte Messungen schlecht, neue gut
    es = []
    for k, ok in enumerate([False] * 4 + [True] * 2):
        e = ratings.make(f"lauf{k}", "d.pdf", "qwen3.5:9b", "Bild", {"Lieferant": "gleich" if ok else "anders",
                                                                     "Betrag": "gleich"}, 10.0 + k)
        e["zeit"] = f"2026-12-{10 + k:02d}T10:00:00"
        es.append(e)
    ratings.add(es)
    dlg = ModelsDialog()
    assert dlg.selected() == ["qwen3.5:9b"]                                     # eingestelltes Modell vorgewaehlt
    dlg.last.setValue(2)
    top = next(dlg.tree.topLevelItem(i) for i in range(2) if dlg.tree.topLevelItem(i).text(0) == "qwen3.5:9b")
    assert top.text(3) == "2" and top.text(4) == "100.0"                       # nur die letzten 2
    dlg.last.setValue(0)
    top = next(dlg.tree.topLevelItem(i) for i in range(2) if dlg.tree.topLevelItem(i).text(0) == "qwen3.5:9b")
    assert top.text(3) == "6" and top.text(4) == "66.7"                        # alle 6
    gem = next(dlg.tree.topLevelItem(i) for i in range(2) if dlg.tree.topLevelItem(i).text(0) == "gemma3:4b")
    assert gem.text(2) == "noch nicht verglichen"
    assert dlg.selected() == ["qwen3.5:9b"]                                     # Auswahl bleibt beim Umstellen
    dlg.last.setValue(5)
    dlg._accept()
    assert Settings.load().ki_export_messungen == 5
    assert main(["--modelle", "--messungen", "2"]) == 0


def test_gui_export_data_with_models_and_import_offers_them(tmp_path, monkeypatch):
    app = _qt()
    from PySide6.QtWidgets import QFileDialog, QMessageBox
    from app.gui.main import MainWindow
    from app.llm import modelpack
    monkeypatch.setenv("RS_DATA_DIR", str(tmp_path / "data"))
    _fake_ollama_models(tmp_path / "models")
    monkeypatch.setenv("OLLAMA_MODELS", str(tmp_path / "models"))
    monkeypatch.setattr(QMessageBox, "question", lambda *a, **k: QMessageBox.StandardButton.Yes)
    w = MainWindow(use_ocr=False)
    target = tmp_path / "usb" / "rechnungs-sortierer-daten_2026-12-18.zip"
    target.parent.mkdir()
    monkeypatch.setattr(QFileDialog, "getSaveFileName", lambda *a, **k: (str(target), ""))
    w.choose_models = lambda: ["qwen3.5:9b"]
    w.export_data()
    mz = target.with_name("rechnungs-sortierer-modelle_2026-12-18.zip")
    assert target.exists() and mz.exists()
    # 'neuer Rechner': Import des Datenpakets bietet die Modelle daneben an
    monkeypatch.setenv("OLLAMA_MODELS", str(tmp_path / "neu"))
    monkeypatch.setattr(QFileDialog, "getOpenFileName", lambda *a, **k: (str(target), ""))
    w.import_data()
    assert [m["name"] for m in modelpack.list_models(tmp_path / "neu")] == ["qwen3.5:9b"]
    w._closing_asked = True
    w.close()


def test_models_dialog_when_files_not_found_then_folder_chosen(tmp_path, monkeypatch):
    """Rueckmeldung 2026.12.18: kein Dialog, keine Statistik - Modell-Dateien lagen nicht am erwarteten Ort."""
    app = _qt()
    from app.gui.main import MainWindow
    from app.gui.models_dialog import ModelsDialog
    from app.llm import modelpack, ratings
    monkeypatch.setenv("RS_DATA_DIR", str(tmp_path / "data"))
    monkeypatch.setenv("HOME", str(tmp_path / "home"))
    monkeypatch.setenv("USERPROFILE", str(tmp_path / "home"))
    monkeypatch.delenv("OLLAMA_MODELS", raising=False)
    monkeypatch.setattr(modelpack, "ollama_names", lambda timeout=3: ["qwen3.5:9b", "gemma3:4b"])
    elsewhere = tmp_path / "D" / "OllamaModels"                  # z. B. OLLAMA_MODELS erst nach dem Start gesetzt
    _fake_ollama_models(elsewhere)
    ratings.add([ratings.make("l1", "d.pdf", "qwen3.5:9b", "Bild", {"Betrag": "gleich"}, 5.0)])
    assert modelpack.list_models() == []
    # die App zeigt den Dialog trotzdem (vorher: still ohne Modelle exportiert)
    w = MainWindow(use_ocr=False)
    shown = []
    monkeypatch.setattr(ModelsDialog, "exec", lambda self: shown.append(self) or 1)
    assert w.choose_models() == [] and shown
    dlg = shown[0]
    assert "Keine Modell-Dateien gefunden" in dlg.where.text()
    names = {dlg.tree.topLevelItem(i).text(0): dlg.tree.topLevelItem(i) for i in range(dlg.tree.topLevelItemCount())}
    assert names["qwen3.5:9b"].text(1) == "Dateien nicht gefunden" and names["qwen3.5:9b"].text(4) == "100.0"
    dlg.choose_dir(str(elsewhere))                                # Ordner waehlen -> Modelle waehlbar, gemerkt
    assert Settings.load().ollama_modelle_ordner == str(elsewhere)
    assert modelpack.models_dir() == elsewhere
    assert "Modell-Ordner" in dlg.where.text() and dlg.selected() == []
    top = next(dlg.tree.topLevelItem(i) for i in range(dlg.tree.topLevelItemCount())
               if dlg.tree.topLevelItem(i).text(0) == "qwen3.5:9b")
    from PySide6.QtCore import Qt
    top.setCheckState(0, Qt.CheckState.Checked)
    assert dlg.selected() == ["qwen3.5:9b"] and "GB" in dlg.total.text() or "MB" in dlg.total.text()
    w._closing_asked = True
    w.close()



def test_build_program_asks_for_models_and_packs_them(tmp_path, monkeypatch):
    """Rueckmeldung 2026.12.18: bei 'Programm bauen › PyInstaller (Ordner)' kam keine Abfrage der Modelle."""
    app = _qt()
    import importlib.util
    import sys
    import zipfile
    from PySide6.QtWidgets import QFileDialog, QMessageBox
    from app import buildtools as bt
    from app.gui.main import MainWindow
    from app.llm import modelpack
    monkeypatch.setenv("RS_DATA_DIR", str(tmp_path / "data"))
    _fake_ollama_models(tmp_path / "models")
    monkeypatch.setenv("OLLAMA_MODELS", str(tmp_path / "models"))
    monkeypatch.setattr(QMessageBox, "question", lambda *a, **k: QMessageBox.StandardButton.Yes)
    monkeypatch.setattr(QFileDialog, "getExistingDirectory", lambda *a: str(tmp_path / "Pakete"))
    assert bt.build_command("pyinstaller", False, None, True, ["a:1b", "b:2b"])[-4:] == \
        ["--daten", "--modelle", "a:1b", "b:2b"]
    w = MainWindow(use_ocr=False)
    asked, cmds = [], []
    w.choose_models = lambda **k: asked.append(k) or ["gemma3:4b"]
    monkeypatch.setattr(bt, "build_command", lambda *a: cmds.append(a) or [sys.executable, "-c",
                                                                          "print('Paket: C:/dist/X.zip')"])
    monkeypatch.setattr(QMessageBox, "show", lambda self: None)
    assert w.build_program("pyinstaller", ask=False)
    assert asked == [{"with_mode": True}] and cmds[0][3:5] == (True, ["gemma3:4b"])   # Daten + Modelle
    import time
    end = time.time() + 20
    while time.time() < end and w.build_proc is not None:
        app.processEvents()
        time.sleep(0.05)
    assert w.build_proc is None
    # bauen.py: Modelle ins Paket (ki-modelle) bzw. neben die Setup.exe
    spec = importlib.util.spec_from_file_location("bauen", Path(__file__).parent.parent / "packaging" / "bauen.py")
    bauen = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(bauen)
    prog = tmp_path / "prog"
    prog.mkdir()
    (prog / "Rechnungs-Sortierer.exe").write_bytes(b"MZ")
    monkeypatch.setattr(bauen, "DIST", tmp_path / "dist")
    (tmp_path / "dist").mkdir()
    pkg = bauen.make_zip(prog, "pyinstaller", with_data=True, models=["gemma3:4b"])
    with zipfile.ZipFile(pkg) as z:
        names = z.namelist()
    assert any(n.endswith("ki-modelle/" + modelpack.MARKER) for n in names)
    assert any("rechnungs-sortierer-daten_" in n for n in names)
    extras = bauen.extras_for_setup(tmp_path / "dist", ["gemma3:4b"])
    assert [x.name.split("_")[0] for x in extras] == ["rechnungs-sortierer-modelle"]  # Daten: in der Setup.exe
    iss = (Path(__file__).parent.parent / "packaging" / "setup.iss").read_text(encoding="utf-8")
    assert "--modelle-import" in iss and "rechnungs-sortierer-modelle*.zip" in iss
    w._closing_asked = True
    w.close()


def _bauen_module(monkeypatch, tmp_path):
    import importlib.util
    spec = importlib.util.spec_from_file_location("bauen", Path(__file__).parent.parent / "packaging" / "bauen.py")
    bauen = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(bauen)
    prog = tmp_path / "prog"
    prog.mkdir(exist_ok=True)
    (prog / "Rechnungs-Sortierer.exe").write_bytes(b"MZ")
    monkeypatch.setattr(bauen, "DIST", tmp_path / "dist")
    monkeypatch.setattr(bauen, "build_pyinstaller", lambda: prog)
    monkeypatch.setattr(bauen, "add_tesseract", lambda out: True)
    monkeypatch.setattr(bauen, "smoke_test", lambda out: None)
    return bauen


def test_setup_is_one_file_with_data_models_beside_or_from_internet(tmp_path, monkeypatch, capsys):
    """Wunsch 2026.12.18: eine Setup.exe wie ein normales Setup; Daten darin, Modelle daneben oder aus dem Netz."""
    import shutil
    from app import buildtools
    monkeypatch.setenv("RS_DATA_DIR", str(tmp_path / "data"))
    _fake_ollama_models(tmp_path / "models")
    monkeypatch.setenv("OLLAMA_MODELS", str(tmp_path / "models"))
    import sys
    bauen = _bauen_module(monkeypatch, tmp_path)
    calls = []

    def fake_iscc(cmd):                                   # Inno Setup: erzeugt die EXE, merkt sich die Angaben
        calls.append(cmd)
        d = dict(a[2:].split("=", 1) for a in cmd if a.startswith("/D"))
        if "DataZip" in d:
            assert Path(d["DataZip"]).exists()
        if "ModelList" in d:
            assert Path(d["ModelList"]).read_text(encoding="utf-8").splitlines()[1:] == ["gemma3:4b"]
        Path(d["OutDir"], d["OutName"] + ".exe").write_bytes(b"MZ setup")
    monkeypatch.setattr(bauen, "run", fake_iscc)
    monkeypatch.setattr(buildtools, "find_iscc", lambda: "ISCC.exe")
    ziel = tmp_path / "USB"
    # Modelle als Datei: Setup.exe (mit Daten) + Modell-ZIP, beides im Ziel; kein ZIP-Paket
    assert bauen.main(["pyinstaller", "--setup", "--daten", "--modelle", "gemma3:4b", "--ziel", str(ziel)]) == 0
    out = capsys.readouterr().out
    steps = [ln for ln in out.splitlines() if ln.startswith("SCHRITT ")]
    assert steps[0].startswith("SCHRITT 1/6") and steps[-1].startswith("SCHRITT 6/6")   # + Modelle, + kopieren
    assert "FORTSCHRITT: KI-Modelle schreiben 100 %" in out
    assert "KI-Modelle geprueft: gemma3:4b - 3 Bausteine" in out              # Kontrolle: wirklich drin
    names = sorted(p.name for p in ziel.iterdir())
    assert names[0].startswith("Rechnungs-Sortierer-Setup_") and names[0].endswith("_pyinstaller_mit-Daten.exe")
    assert names[1].startswith("rechnungs-sortierer-modelle_") and len(names) == 2
    assert "/DDataZip=" in " ".join(calls[0]) and "/DModelList=" not in " ".join(calls[0])
    res = buildtools.parse_result(out)
    assert Path(res["Setup"]).parent == ziel and "Paket" not in res
    # Modelle aus dem Internet: nur EINE Datei
    shutil.rmtree(ziel)
    assert bauen.main(["pyinstaller", "--setup", "--daten", "--modelle", "gemma3:4b", "--modelle-internet",
                       "--ziel", str(ziel)]) == 0
    assert len(list(ziel.iterdir())) == 1 and "/DModelList=" in " ".join(calls[-1])
    # Kopieren scheitert (z. B. FAT32 > 4 GB): klare Meldung, Dateien bleiben in dist
    def boom(*a, **k):
        raise OSError(27, "File too large")
    monkeypatch.setattr(bauen, "copy_with_progress", boom)
    assert bauen.main(["pyinstaller", "--setup", "--ziel", str(tmp_path / "USB2")]) == 3
    out = capsys.readouterr().out
    assert "FEHLER: Kopieren nach" in out and "Liegt in:" in out
    iss = (Path(__file__).parent.parent / "packaging" / "setup.iss").read_text(encoding="utf-8")
    assert "#ifdef DataZip" in iss and "CanPullModels" in iss and "--ki-einrichten{code:ModelListArg}" in iss


def test_pull_models_and_zip_package_with_list(tmp_path, monkeypatch, capsys):
    import zipfile
    from app.bundle import TOP, build
    from app.cli import main
    from app.llm import modelpack
    monkeypatch.setenv("RS_DATA_DIR", str(tmp_path / "data"))
    ran = []
    assert modelpack.pull_models(["a:1b", "b:2b"], runner=lambda c: ran.append(c) or 0, ollama="ollama") == \
        ["a:1b: geladen", "b:2b: geladen"] and ran[1] == ["ollama", "pull", "b:2b"]
    monkeypatch.setattr(modelpack, "find_ollama", lambda: None)
    assert "nicht installiert" in modelpack.pull_models(["a:1b"])[0]
    lst = modelpack.write_list(["a:1b", "b:2b"], tmp_path / "ki-modelle.txt")
    assert modelpack.read_list(lst) == ["a:1b", "b:2b"]
    assert main(["--modelle-laden-liste", str(lst)]) == 2                    # ohne Ollama: Fehlercode, Hinweis
    assert "ollama.com/download" in capsys.readouterr().out
    pkg = build(tmp_path / "p.zip", with_data=False, pull=["a:1b"])        # ZIP-Paket: nur die Liste
    with zipfile.ZipFile(pkg) as z:
        assert z.read(f"{TOP}/ki-modelle.txt").decode().splitlines()[1:] == ["a:1b"]
    for f in ("install.ps1", "install_fertig.ps1"):
        ps = (Path(__file__).parent.parent / "app" / "installer" / f).read_bytes()
        assert b"ki-modelle.txt" in ps and ps.count(b"\r\n") == ps.count(b"\n")   # Windows-Zeilenenden


def test_fat32_warning_and_open_built_folder(tmp_path, monkeypatch):
    app = _qt()
    import sys
    from PySide6.QtWidgets import QFileDialog, QMessageBox
    from app import buildtools as bt
    from app.gui.main import MainWindow
    from app.gui.models_dialog import ModelsDialog
    from app.storage import volume
    assert volume.too_big_for("E:\\", 5 * 1024 ** 3, fs="FAT32") and not volume.too_big_for("E:\\", 10, fs="FAT32")
    assert not volume.too_big_for("E:\\", 5 * 1024 ** 3, fs="exFAT")
    monkeypatch.setenv("RS_DATA_DIR", str(tmp_path / "data"))
    _fake_ollama_models(tmp_path / "models")
    monkeypatch.setenv("OLLAMA_MODELS", str(tmp_path / "models"))
    # Modell-Dialog beim Bauen: Datei oder Internet (gemerkt)
    dlg = ModelsDialog(None, with_mode=True)
    dlg.cb_mode.setCurrentIndex(dlg.cb_mode.findData("internet"))
    assert dlg.mode == "internet" and "Internet" in dlg.total.text() or not dlg.selected()
    dlg._accept()
    assert Settings.load().ki_export_art == "internet"
    w = MainWindow(use_ocr=False)
    w.act_build_setup.setChecked(False)
    answers = [QMessageBox.StandardButton.Yes, QMessageBox.StandardButton.No]   # Daten ja, FAT32: abbrechen
    monkeypatch.setattr(QMessageBox, "question", lambda *a, **k: answers.pop(0))
    monkeypatch.setattr(QFileDialog, "getExistingDirectory", lambda *a: str(tmp_path / "USB"))
    monkeypatch.setattr(volume, "filesystem", lambda p: "FAT32")

    def pick(**k):
        w._models_internet, w._models_bytes = False, 6 * 1024 ** 3
        return ["qwen3.5:9b"]
    w.choose_models = pick
    cmds = []
    monkeypatch.setattr(bt, "build_command", lambda *a: cmds.append(a) or [sys.executable, "-c", "print(1)"])
    assert w.build_program("pyinstaller", ask=False) is False and not cmds   # gewarnt, nicht gebaut
    assert "FAT32" in w.log.toPlainText()
    # Fertig-Dialog: 'Ordner öffnen' oeffnet den Ordner, in dem die Setup.exe wirklich liegt
    opened = []
    w._open_folder = lambda f, select=None: opened.append(f)
    (tmp_path / "USB").mkdir()
    monkeypatch.setattr(QMessageBox, "show", lambda self: None)
    w._build_out = [f"Setup:          {tmp_path / 'USB' / 'Rechnungs-Sortierer-Setup_1_pyinstaller.exe'}"]
    w.build_proc = None
    w._build_finished("pyinstaller", 0)
    w.open_built_folder()
    assert opened == [tmp_path / "USB"]
    w._closing_asked = True
    w.close()



def test_zip_package_with_models_written_directly_to_target_with_feedback(tmp_path, monkeypatch, capsys):
    monkeypatch.setenv("RS_DATA_DIR", str(tmp_path / "data"))
    _fake_ollama_models(tmp_path / "models")
    monkeypatch.setenv("OLLAMA_MODELS", str(tmp_path / "models"))
    import sys
    bauen = _bauen_module(monkeypatch, tmp_path)
    ziel = tmp_path / "USB"
    assert bauen.main(["pyinstaller", "--modelle", "qwen3.5:9b", "--ziel", str(ziel)]) == 0
    out = capsys.readouterr().out
    zips = list(ziel.glob("*.zip"))
    assert len(zips) == 1 and not list((tmp_path / "dist").glob("*.zip"))     # direkt ins Ziel, nicht doppelt
    assert "FORTSCHRITT: KI-Modelle ins Paket 100 %" in out and "KI-Modelle geprueft: qwen3.5:9b" in out
    assert [ln for ln in out.splitlines() if ln.startswith("SCHRITT ")][-1].startswith("SCHRITT 4/4")
    # Herzschlag bei langen stillen Arbeiten
    import time
    with bauen.still_running("Test", every=0.05):
        time.sleep(0.2)
    assert "... laeuft noch: Test" in capsys.readouterr().out
    # Modell-Pruefung meldet auch, wenn nichts drin ist
    import zipfile
    empty = tmp_path / "leer.zip"
    with zipfile.ZipFile(empty, "w") as z:
        z.writestr("x.txt", "x")
    assert "KEINE" in bauen.check_models(empty)


def test_gui_build_shows_step_progress_and_elapsed(tmp_path, monkeypatch):
    app = _qt()
    from app.gui.main import MainWindow
    w = MainWindow(use_ocr=False)
    w._build_out = []
    w._build_progress_start("PyInstaller")
    assert w.bar_build.maximum() == 0 and "läuft seit 0:0" in w.lbl_build.text()
    w._build_parse("SCHRITT 2/6: Texterkennung (Tesseract) mitkopieren")
    assert "Schritt 2/6" in w.lbl_build.text()
    w._build_parse("FORTSCHRITT: KI-Modelle schreiben 37 % (2.2 von 6.0 GB)")
    assert w.bar_build.value() == 37 and "2.2 von 6.0 GB" in w.lbl_build.text()
    w._build_last_output -= 45                               # lange still: Hinweis, dass noch gearbeitet wird
    w._build_t0 -= 125
    w._build_tick()
    assert "läuft seit 2:0" in w.lbl_build.text() and "letzte Meldung vor 4" in w.lbl_build.text()
    w._build_progress_stop()
    assert w.lbl_build.isHidden()
    w._closing_asked = True
    w.close()


def test_models_dialog_sort_and_all_none(tmp_path, monkeypatch):
    app = _qt()
    from PySide6.QtCore import Qt
    from app.gui.models_dialog import ModelsDialog
    from app.llm import ratings
    monkeypatch.setenv("RS_DATA_DIR", str(tmp_path / "data"))
    _fake_ollama_models(tmp_path / "models")
    monkeypatch.setenv("OLLAMA_MODELS", str(tmp_path / "models"))
    ratings.add([ratings.make("l", "d.pdf", "gemma3:4b", "Bild", {"Betrag": "gleich"}, 3.0)])
    dlg = ModelsDialog(None, preselect=[], known=["fehlt:1b"])
    names = lambda: [dlg.tree.topLevelItem(i).text(0) for i in range(dlg.tree.topLevelItemCount())]  # noqa: E731
    assert names() == ["fehlt:1b", "gemma3:4b", "qwen3.5:9b"]
    dlg.tree.sortByColumn(1, Qt.SortOrder.DescendingOrder)               # nach Groesse (Zahl, nicht Text)
    assert names()[:2] == ["qwen3.5:9b", "gemma3:4b"] and names()[-1] == "fehlt:1b"   # ohne Groesse ans Ende
    dlg.tree.sortByColumn(4, Qt.SortOrder.DescendingOrder)               # nach Treffer %
    assert names()[0] == "gemma3:4b"
    dlg.check_all(True)
    assert sorted(dlg.selected()) == ["gemma3:4b", "qwen3.5:9b"]          # ohne Dateien: nicht waehlbar
    dlg.last.setValue(3)                                                  # Auswahl bleibt beim Neuberechnen
    assert sorted(dlg.selected()) == ["gemma3:4b", "qwen3.5:9b"]
    dlg.check_all(False)
    assert dlg.selected() == [] and "Kein Modell" in dlg.total.text()


def test_system_check_reports_missing_and_installs(tmp_path, monkeypatch, capsys):
    """Rueckmeldung 2026.12.18: auf dem neuen Rechner fehlten Ollama, Tesseract - und die Modelle waren unsichtbar."""
    app = _qt()
    from app import system_check as sc
    from app.cli import main
    from app.llm import modelpack
    from app.profiles import Profile, Recipient
    monkeypatch.setenv("RS_DATA_DIR", str(tmp_path / "data"))
    _fake_ollama_models(tmp_path / "models")
    monkeypatch.setenv("OLLAMA_MODELS", str(tmp_path / "models"))
    st = Settings.load()
    st.tesseract_cmd = str(tmp_path / "gibtsnicht" / "tesseract.exe")
    st.ollama_model = "qwen3.5:9b"
    st.ki_fragen_modelle = ["fehlt:7b"]
    monkeypatch.setattr(modelpack, "find_ollama", lambda: None)
    monkeypatch.setattr(modelpack, "ollama_names", lambda timeout=3: None)     # Ollama nicht da
    prof = Profile("P", eingang=str(tmp_path / "N" / "Eingang"),
                   empfaenger=[Recipient("Markus", str(tmp_path))], steuer_ordner="Q:\\\\gibts\\\\nicht")
    items = {i.name: i for i in sc.check(st, prof)}
    assert not items["Texterkennung (Tesseract)"].ok and items["Texterkennung (Tesseract)"].install == "tesseract"
    assert not items["KI (Ollama)"].ok and items["KI (Ollama)"].install == "ollama"
    km = items["KI-Modelle"]
    assert "2 Modell(e)" in km.detail and "Ollama läuft nicht" in km.detail and km.extra["fehlen"] == ["fehlt:7b"]
    assert not items["Ordner: Eingang"].ok and items["Ordner: Ablage Markus"].ok and not items["Ordner: Steuerordner"].ok
    assert "✘ Texterkennung" in sc.text(list(items.values()))
    # Installieren: winget-Aufruf; Ollama notfalls direkt (hier nicht Windows -> False)
    ran = []
    assert sc.install("ollama", runner=lambda c: ran.append(c) or 0, log=lambda m: None)
    assert ran[0][:5] == ["winget", "install", "-e", "--id", "Ollama.Ollama"]
    assert not sc.install("tesseract", runner=lambda c: 1, log=lambda m: None)
    # Kommandozeile
    monkeypatch.setattr(Settings, "load", classmethod(lambda cls: st))
    assert main(["--systempruefung"]) == 1 and "✘ KI (Ollama)" in capsys.readouterr().out
    iss = (Path(__file__).parent.parent / "packaging" / "setup.iss").read_text(encoding="utf-8")
    assert "NeedOllama" in iss and "OfferKiSetup" in iss and "NeedTesseract" in iss   # Ollama: im KI-Einrichten
    ps = (Path(__file__).parent.parent / "app" / "installer" / "install_fertig.ps1").read_bytes()
    assert b"--installieren ollama" in ps and ps.count(b"\r\n") == ps.count(b"\n")


def test_gui_system_check_dialog_and_first_start(tmp_path, monkeypatch):
    app = _qt()
    from app import system_check as sc
    from app.gui.main import VERSION, MainWindow
    from app.gui.syscheck_dialog import SysCheckDialog
    monkeypatch.setenv("RS_DATA_DIR", str(tmp_path / "data"))
    w = MainWindow(use_ocr=False)
    missing = [sc.Item("KI (Ollama)", False, "nicht installiert", "ollama"), sc.Item("X", True, "ok")]
    monkeypatch.setattr(sc, "check", lambda *a, **k: missing)
    shown = []
    monkeypatch.setattr(SysCheckDialog, "exec", lambda self: shown.append(self) or 1)
    w._first_start_check()                                    # fehlt etwas -> Dialog beim ersten Start
    assert len(shown) == 1 and "ollama" in shown[0].buttons
    assert Settings.load().systempruefung_version == VERSION
    w._first_start_check()                                    # gleiche Version: nicht nochmals
    assert len(shown) == 1
    monkeypatch.setattr(sc, "install", lambda what, log=print, runner=None: log("ok") or True)
    assert shown[0].install("ollama", shown[0].buttons["ollama"]) and shown[0].changed
    assert "Installiert" in shown[0].buttons["ollama"].text()
    # alles da: beim ersten Start kein Dialog, nur Protokoll
    monkeypatch.setattr(sc, "check", lambda *a, **k: [sc.Item("X", True, "ok"), sc.Item("Y", False, "w", warn_only=True)])
    w.system_check(only_if_missing=True)
    assert len(shown) == 1 and "Systemprüfung" in w.log.toPlainText()
    monkeypatch.setattr(sc, "check", lambda *a, **k: (_ for _ in ()).throw(OSError("kaputt")))
    assert w.system_check() == [] and "nicht möglich" in w.log.toPlainText()    # nie Absturz
    w._closing_asked = True
    w.close()


def _unreachable_profile(tmp_path, monkeypatch, inbox_ok: bool = True):
    """Wie auf dem neuen Rechner: N: nicht verbunden - alle Ordner des Profils unerreichbar (unter einer DATEI,
    damit auch Anlegen scheitert)."""
    from app.cli import main
    monkeypatch.setenv("RS_DATA_DIR", str(tmp_path / "data"))
    blocker = tmp_path / "N_nicht_verbunden"
    blocker.write_text("kein Ordner")
    src = tmp_path / "Eingang"
    src.mkdir()
    sbb = ("SBB AG\nRechnung\nHerr\nMarkus Zürcher\nRechnungsnummer: {}\nRechnungsdatum: 01.12.2026\n"
           "Total CHF 190.00\n")
    make_pdf(src / "Scan 1.pdf", [sbb.format("2026-001")])
    make_pdf(src / "Scan 2.pdf", [sbb.format("2026-002")])
    eingang = src if inbox_ok else blocker / "Eingang"
    assert main(["--profil", "P", "--empfaenger", "Markus Zürcher", f"ablage={blocker / 'Ablage'}"]) == 0
    assert main(["--profil", "P", "--einstellen", f"eingang={eingang}", f"unbekannt={blocker / 'Unbekannt'}",
                 f"archiv={blocker / 'Archiv'}"]) == 0
    st = Settings.load()
    st.ollama_modelle_ordner = str(blocker / "models")
    st.kopie_verlauf = [str(blocker / "Kopie")]
    st.tesseract_cmd = str(blocker / "tesseract.exe")
    st.save()
    from app.profiles import load_profiles, save_profile
    prof = load_profiles(st)["P"]
    prof.steuer_ordner = str(blocker / "Steuern")
    save_profile(st, prof)
    return blocker, src


def test_missing_paths_never_crash_gui(tmp_path, monkeypatch):
    """Wunsch 2026.12.18: fehlende Pfade duerfen nicht zu Abstuerzen fuehren."""
    app = _qt()
    import sys
    from PySide6.QtWidgets import QFileDialog, QMessageBox
    from app.gui.main import MainWindow
    from app.gui.models_dialog import ModelsDialog
    from app.gui.syscheck_dialog import SysCheckDialog
    from app.llm import modelpack
    errors = []
    monkeypatch.setattr(sys, "excepthook", lambda *a: errors.append(a))
    monkeypatch.setattr(QMessageBox, "question", lambda *a, **k: QMessageBox.StandardButton.Yes)
    monkeypatch.setattr(QMessageBox, "warning", lambda *a, **k: QMessageBox.StandardButton.Ok)
    monkeypatch.setattr(QMessageBox, "information", lambda *a, **k: QMessageBox.StandardButton.Ok)
    monkeypatch.setattr(QMessageBox, "critical", lambda *a, **k: QMessageBox.StandardButton.Ok)
    monkeypatch.setattr(QMessageBox, "exec", lambda self: 0)
    monkeypatch.setattr(ModelsDialog, "exec", lambda self: 1)
    monkeypatch.setattr(SysCheckDialog, "exec", lambda self: 1)
    monkeypatch.setattr(modelpack, "ollama_names", lambda timeout=3: None)
    blocker, src = _unreachable_profile(tmp_path, monkeypatch)
    w = MainWindow(profile="P", use_ocr=False)
    w._open_folder = lambda *a, **k: None
    w.autostart(wait=True)                             # liest den Eingang (Erkennen laeuft dabei schon)
    if w.thread:
        w.thread.wait()
    app.processEvents()
    s = w.session
    assert len(s.docs) == 2, w.log.toPlainText()
    for i in range(len(s.docs)):
        w.table.selectRow(i)
        w.show_doc(i)
    w.open_target_dirs()
    w.open_all_target_dirs()
    s.set_value(0, "Steuer", "ja")
    w._set_copy_dir(str(blocker / "Kopie"))
    w._set_paid("2026.12.24")
    w.show_doc(0)
    w.check_new(force=True, wait=True)
    if w.thread:
        w.thread.wait()
    app.processEvents()
    for i in range(len(s.docs)):
        s.set_checked(i, True)
    w.file_checked()                                   # Ablage unerreichbar: Fehler melden, nicht abstuerzen
    assert not any(d.filed for d in s.docs + s.filed_docs)
    assert "Fehler" in w.log.toPlainText() or "nicht" in w.log.toPlainText()
    w.system_check()
    w.choose_models()
    w.stamp_any_pdf(str(blocker / "x.pdf"), "2026.12.24", "oben links")
    w.import_models(str(blocker / "modelle.zip"))
    w.delete_doc(0, confirm=False)
    w.save_state()
    monkeypatch.setattr(QFileDialog, "getSaveFileName", lambda *a, **k: (str(blocker / "daten.zip"), ""))
    w.export_data()
    assert errors == [], errors
    w._closing_asked = True
    w.close()


def test_missing_inbox_and_everything_never_crash(tmp_path, monkeypatch):
    app = _qt()
    import sys
    from PySide6.QtWidgets import QMessageBox
    from app.gui.main import MainWindow
    from app.session import Session
    errors = []
    monkeypatch.setattr(sys, "excepthook", lambda *a: errors.append(a))
    monkeypatch.setattr(QMessageBox, "question", lambda *a, **k: QMessageBox.StandardButton.Yes)
    blocker, src = _unreachable_profile(tmp_path, monkeypatch, inbox_ok=False)
    # Kommandozeile/Session
    s = Session(profile="P", use_ocr=False)
    assert s.collect(s.input_dir) == []
    assert s.restore_state() is None or True
    s.replan()
    w = MainWindow(profile="P", use_ocr=False)
    w.autostart(wait=True)
    app.processEvents()
    w.check_new(force=True, wait=True)
    w.run(wait=True)
    if w.thread:
        w.thread.wait()
    app.processEvents()
    assert "nicht erreichbar" in w.log.toPlainText() or "nicht lesbar" in w.log.toPlainText() \
        or "Kein" in w.log.toPlainText()
    assert errors == [], errors
    w._closing_asked = True
    w.close()


def test_setup_iss_pascal_code_is_well_formed():
    raw = (Path(__file__).parent.parent / "packaging" / "setup.iss").read_bytes()
    assert raw.startswith(b"\xef\xbb\xbf"), "setup.iss braucht UTF-8 mit BOM, sonst zeigt Inno Setup Umlaute falsch"
    iss = raw.decode("utf-8-sig")
    code = iss.split("[Code]", 1)[1]
    from app.build_check import iss_problems, pascal_problems as _pascal_problems
    assert _pascal_problems(code) == [] and iss_problems() == []
    # der Fehler aus 0.9.37: Konstante in einem {...}-Kommentar
    assert _pascal_problems("begin\n  { mitgeliefert ({app}\\tesseract) }\nend;")
    assert _pascal_problems("begin\n  // mitgeliefert ({app}\\tesseract)\nend;") == []
    # jede {code:Name}-Funktion und jede Check:-Funktion gibt es auch
    import re
    for name in set(re.findall(r"\{code:(\w+)\}", iss)) | set(re.findall(r"Check:\s*(\w+)", iss)):
        assert re.search(rf"function\s+{name}\s*\(", code), name
    # Praeprozessor: #ifdef/#ifndef und #endif gehen auf
    assert len(re.findall(r"^\s*#if", iss, re.M)) == len(re.findall(r"^\s*#endif", iss, re.M))


def test_bauen_run_shows_tool_error_instead_of_traceback(capsys, monkeypatch, tmp_path):
    import sys
    bauen = _bauen_module(monkeypatch, tmp_path)
    script = "import sys; print('Compiling [Code] section'); print('Error on line 171 in setup.iss: Column 3: Unknown identifier'); sys.exit(2)"
    with pytest.raises(SystemExit) as e:
        bauen.run([sys.executable, "-c", script])
    msg = str(e.value)
    assert "Code 2" in msg and "line 171" in msg and "Traceback" not in msg
    assert "Compiling" in capsys.readouterr().out          # Ausgabe wird weitergereicht (Fortschritt)
    bauen.run([sys.executable, "-c", "print('ok')"])        # Erfolg: kein Fehler


def test_right_side_panes_resizable_and_never_collapse(tmp_path, monkeypatch):
    monkeypatch.setenv("RS_DATA_DIR", str(tmp_path / "data"))
    app = _qt()
    from app.gui.main import MainWindow
    w = MainWindow(use_ocr=False)
    w.resize(1500, 900)
    w.show()
    app.processEvents()
    for sp in (w.split, w.right, w.central):
        assert not sp.childrenCollapsible() and sp.handleWidth() >= 6
    w.right.moveSplitter(5, 1)                         # ganz nach oben ziehen: Angaben bleiben sichtbar
    app.processEvents()
    assert min(w.right.sizes()) >= w.MIN_PANE
    w.right.moveSplitter(5000, 1)                      # ganz nach unten: Positionen bleiben sichtbar
    app.processEvents()
    top, bottom = w.right.sizes()
    assert bottom >= w.MIN_PANE and top > 3 * bottom   # Angaben lassen sich deutlich groesser machen
    w.split.moveSplitter(5000, 2)                      # rechte Seite schmal, aber nicht weg
    app.processEvents()
    assert w.split.sizes()[2] >= 150
    w.split.moveSplitter(10, 1)                        # rechte Seite breit
    w.split.moveSplitter(10, 2)
    app.processEvents()
    assert w.split.sizes()[2] > 900
    w.central.moveSplitter(300, 1)                     # Protokoll unten: auch gross moeglich
    app.processEvents()
    assert w.central.sizes()[1] > 300
    w.tabs.setCurrentWidget(w.pos_tab)
    assert w.tabs.currentWidget() is w.pos_tab
    # gespeichert und wieder geladen; frueher zugeklappte (0) Bereiche werden nicht uebernommen
    w.save_layout()
    import json
    data = json.loads(w._layout_path().read_text(encoding="utf-8"))
    data["rechts"] = [700, 0]
    w._layout_path().write_text(json.dumps(data), encoding="utf-8")
    w2 = MainWindow(use_ocr=False)
    assert all(sp is not w2.right for sp, _ in w2._pending_sizes)
    w2.reset_layout()
    assert min(w2.right.sizes()) >= w2.MIN_PANE
    w.close()
    w2.close()


def test_ki_timeout_and_context_in_menu(tmp_path, monkeypatch):
    monkeypatch.setenv("RS_DATA_DIR", str(tmp_path / "data"))
    app = _qt()
    from app.gui.main import MainWindow
    from app.settings import Settings
    w = MainWindow(use_ocr=False)
    w._update_ki_menu()
    assert "Zeitlimit pro Anfrage: 120 s" in w.act_ki_timeout.text()
    assert w.choose_ki_timeout(300) == 300
    assert Settings.load().ollama_timeout == 300 and w.session.settings.ollama_timeout == 300
    assert "300 s" in w.act_ki_timeout.text()
    assert w.choose_ki_timeout(1) == 10 and w.choose_ki_timeout(99999) == 3600
    from PySide6.QtWidgets import QInputDialog
    monkeypatch.setattr(QInputDialog, "getInt", staticmethod(lambda *a, **k: (240, True)))
    assert w.choose_ki_timeout() == 240
    monkeypatch.setattr(QInputDialog, "getInt", staticmethod(lambda *a, **k: (999, False)))
    assert w.choose_ki_timeout() is None and Settings.load().ollama_timeout == 240
    assert w.choose_ki_context(32768) == 32768 and Settings.load().ollama_kontext == 32768
    w.close()


def test_only_really_installed_models_are_offered(tmp_path, monkeypatch):
    """Cloud-Modelle und abgebrochene Downloads (Manifest ohne Dateien) erscheinen nirgends als Modell."""
    import http.server
    import json as _json
    import threading
    monkeypatch.setenv("RS_DATA_DIR", str(tmp_path / "data"))
    root = tmp_path / "models"
    _fake_ollama_models(root)                          # qwen3.5:9b und gemma3:4b, vollstaendig
    m = root / "manifests" / "registry.ollama.ai" / "library" / "llava"   # abgebrochen: Datei fehlt
    m.mkdir(parents=True)
    (m / "7b").write_text(_json.dumps({"config": {"digest": "sha256:" + "0" * 64}, "layers": []}))
    monkeypatch.setenv("OLLAMA_MODELS", str(root))
    tags = [{"name": "qwen3.5:9b"}, {"name": "gemma3:4b"}, {"name": "llava:7b"},
            {"name": "gpt-oss:120b-cloud", "remote_host": "https://ollama.com:443", "remote_model": "gpt-oss:120b"},
            {"name": "deepseek-v3.1:671b-cloud"}, {"name": "mistral:7b"}]   # mistral: Dateien anderswo -> bleibt

    class H(http.server.BaseHTTPRequestHandler):
        def log_message(self, *a):
            pass

        def _send(self, obj):
            body = _json.dumps(obj).encode()
            self.send_response(200)
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def do_GET(self):
            self._send({"models": tags})

        def do_POST(self):
            self.rfile.read(int(self.headers["Content-Length"]))
            self._send({"capabilities": ["completion"]})
    srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), H)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    try:
        from app.llm import ollama, ratings
        from app.settings import Settings
        st = Settings.load()
        st.ollama_url = f"http://127.0.0.1:{srv.server_address[1]}"
        st.ollama_model = "qwen3.5:9b"
        st.ki_fragen_modelle = ["gpt-oss:120b-cloud", "llava:7b", "gemma3:4b"]
        st.save()
        assert ollama.list_models(st) == ["gemma3:4b", "mistral:7b", "qwen3.5:9b"]
        assert {n for n, _ in ollama.hidden_models} == {"llava:7b", "gpt-oss:120b-cloud", "deepseek-v3.1:671b-cloud"}
        assert "3 Modelle ausgeblendet" in ollama.hidden_text() and "Cloud" in ollama.hidden_text()
        assert len(ollama.list_models(st, everything=True)) == 6
        # KI fragen / vergleichen: nur vorhandene Modelle, gemerkte Auswahl ohne die fehlenden
        app = _qt()
        from PySide6.QtCore import Qt
        from app.gui.ki_compare import KiCompareDialog, RatingsDialog
        from app.session import Session
        src = tmp_path / "in"
        src.mkdir()
        _headline_pdf(src / "a.pdf")
        s = Session(use_ocr=False)
        s.analyze(s.collect(src))
        s.settings = Settings.load()
        dlg = KiCompareDialog(s, 0)
        dlg.wait_models()
        shown = [dlg.models.item(k).data(Qt.ItemDataRole.UserRole) for k in range(dlg.models.count())]
        assert shown == ["gemma3:4b", "mistral:7b", "qwen3.5:9b"]
        assert dlg.chosen() == ["gemma3:4b"] and "ausgeblendet" in dlg.status.text()
        dlg.close()
        # Auswertung: Bewertungen nicht installierter Modelle ausgeblendet (umschaltbar)
        ratings.add([ratings.make("r1", "a.pdf", mod, "bild", {"Typ": "gleich"}, 3.0)
                     for mod in ("qwen3.5:9b", "llava:7b", "altes-modell:3b")])
        rd = RatingsDialog()
        assert [r["modell"] for r in rd.refresh()] == ["qwen3.5:9b"] and "2 Modell(e) nicht installiert" in rd.info.text()
        rd.only_installed.setChecked(False)
        assert len(rd.refresh()) == 3
        rd.close()
        # Modelle mitnehmen: abgebrochene nicht, nur bewertete auch nicht
        from app.gui.models_dialog import ModelsDialog
        md = ModelsDialog(None, None, known=ollama.list_models(st))
        names = [x["name"] for x in md.models]
        assert "llava:7b" not in names and "altes-modell:3b" not in names and "gpt-oss:120b-cloud" not in names
        assert {"qwen3.5:9b", "gemma3:4b", "mistral:7b"} <= set(names)
        md.close()
    finally:
        srv.shutdown()


def test_iss_problems_finds_typical_mistakes(tmp_path):
    from app.build_check import iss_problems
    good = (Path(__file__).parent.parent / "packaging" / "setup.iss").read_bytes()
    bad = tmp_path / "setup.iss"
    bad.write_bytes(good.replace(b"// Ollama fehlt", b"{ Ollama fehlt ({app}) }", 1))
    assert any("endet zu frueh" in p for p in iss_problems(bad))
    bad.write_bytes(good[3:])                                         # ohne BOM
    assert any("BOM" in p for p in iss_problems(bad))
    bad.write_bytes(good.replace(b"function OfferKiSetup()", b"function OfferKiSetupX()"))   # Check: ohne Funktion
    assert any("OfferKiSetup" in p for p in iss_problems(bad))
    import re as _re
    rec = _re.sub(rb"  end;(\r?\n)+function GlobalMemoryStatusEx", b"\nfunction GlobalMemoryStatusEx", good)
    assert rec != good                                                # record ohne end
    bad.write_bytes(rec)
    assert any("begin/end" in p for p in iss_problems(bad))
    bad.write_bytes(good.replace(b"#endif", b"", 1))
    assert any("#endif" in p for p in iss_problems(bad))
    assert iss_problems(tmp_path / "fehlt.iss")


def test_build_check_items_and_fake_iscc(tmp_path, monkeypatch):
    import os
    import stat
    from app import build_check
    monkeypatch.setenv("RS_DATA_DIR", str(tmp_path / "data"))
    # nachgebautes ISCC: scheitert, sobald Daten mitkommen (wie ein Fehler in einem #ifdef-Zweig)
    import os
    import sys

    def fake_iscc(body: str) -> str:
        script = tmp_path / "iscc_fake.py"
        script.write_text(body, encoding="utf-8")
        if os.name == "nt":
            starter = tmp_path / "ISCC.cmd"
            starter.write_text(f'@"{sys.executable}" "{script}" %*\r\n', encoding="utf-8")
        else:
            starter = tmp_path / "ISCC"
            starter.write_text(f'#!/bin/sh\nexec "{sys.executable}" "{script}" "$@"\n', encoding="utf-8")
            starter.chmod(starter.stat().st_mode | stat.S_IEXEC)
        return str(starter)
    fake = fake_iscc("import sys\nif any(a.startswith('/DDataZip=') for a in sys.argv):\n"
                     "    print('Error on line 52 in setup.iss: Column 1: Unknown identifier'); sys.exit(2)\n")
    ok, msg = build_check.iscc_test_compile(fake)
    assert not ok and "line 52" in msg and "mit Daten" in msg
    assert build_check.iscc_test_compile(fake_iscc("pass\n"))[0]
    items = build_check.check(iscc=False)
    names = {i.name for i in items}
    assert {"Windows", "Python", "Pakete (requirements.txt)", "Setup-Skript (setup.iss)", "Bau-Dateien (packaging\\)",
            "Inno Setup 6 (für die Setup.exe)"} <= names
    assert next(i for i in items if i.name == "Setup-Skript (setup.iss)").ok
    assert "FEHLT" in build_check.text(items) or "OK" in build_check.text(items)
    # Inno Setup fehlt -> Installieren-Knopf (winget JRSoftware.InnoSetup)
    monkeypatch.setattr("app.buildtools.find_iscc", lambda: None)
    inno = next(i for i in build_check.check(iscc=False) if i.name.startswith("Inno"))
    assert not inno.ok and inno.install == "innosetup"
    from app import system_check
    calls = []
    assert system_check.install("innosetup", runner=lambda cmd: calls.append(cmd) or 0, log=lambda m: None)
    assert "JRSoftware.InnoSetup" in calls[0]


def test_bauen_pruefen_command(monkeypatch, tmp_path, capsys):
    bauen = _bauen_module(monkeypatch, tmp_path)
    monkeypatch.setattr("app.buildtools.find_iscc", lambda: None)
    code = bauen.main(["pruefen", "--ohne-iscc"])
    out = capsys.readouterr().out
    assert "Setup-Skript (setup.iss)" in out and "Inno Setup" in out
    assert code in (0, 1)


def test_gui_build_requirements_and_broken_iss_stops_build(tmp_path, monkeypatch):
    monkeypatch.setenv("RS_DATA_DIR", str(tmp_path / "data"))
    app = _qt()
    from app.gui.main import MainWindow
    from app.gui import syscheck_dialog
    shown = []
    monkeypatch.setattr(syscheck_dialog.SysCheckDialog, "exec", lambda self: shown.append(self.windowTitle()) or 0)
    w = MainWindow(use_ocr=False)
    items = w.check_build_requirements(iscc=False)
    assert items and shown == ["Programm bauen – Voraussetzungen"]
    assert "Voraussetzungen fürs Bauen" in w.log.toPlainText()
    warned = []
    monkeypatch.setattr(w, "warn", lambda t, m: warned.append(m))
    monkeypatch.setattr("app.build_check.iss_problems", lambda path=None: ["Zeile 140: Kommentar endet zu frueh"])
    w.act_build_setup.setChecked(True)
    assert w.build_program("pyinstaller", ask=False) is False
    assert warned and "Zeile 140" in warned[0] and w.build_proc is None
    w.close()


def _menu_paths(w):
    out = []

    def walk(menu, path):
        for a in menu.actions():
            t = a.text().replace("&", "")
            if a.menu():
                walk(a.menu(), path + [t])
            elif t:
                out.append(" › ".join(path + [t]))
    for a in w.menuBar().actions():
        walk(a.menu(), [a.text().replace("&", "")])
    return out


def test_handbook_complete_links_and_menus(tmp_path, monkeypatch):
    """Handbuch: vorhanden, Inhaltsverzeichnis-Links fuehren zu Ueberschriften, genannte Menues gibt es."""
    import re
    from app.gui.handbook import handbook_path, headings
    md = handbook_path().read_text(encoding="utf-8")
    anchors = headings(md)
    links = re.findall(r"\]\(#([^)]+)\)", md)
    assert len(links) >= 28 and [l for l in links if l not in anchors] == []
    for chap in ("Teil 1 – Benutzer", "Teil 2 – Administratoren", "Tastenkürzel", "Fehlersuche",
                 "Profile und Empfänger", "KI einrichten (Ollama)", "Programm bauen und weitergeben"):
        assert chap in md
    assert "jjjj.mm.tt" in md
    monkeypatch.setenv("RS_DATA_DIR", str(tmp_path / "data"))
    app = _qt()
    from app.gui.main import MainWindow
    w = MainWindow(use_ocr=False)
    paths = [re.sub(r"[…\s]+", " ", p).strip().lower() for p in _menu_paths(w)]
    in_dialogs = {"Hilfe › Systemprüfung › Installieren", "Listen › Lieferanten › Unterordner nach"}
    refs = set(re.findall(r"\*\*?((?:Datei|Listen|KI|Hilfe) › [^*]+?)\*\*?", md)) - in_dialogs
    assert refs
    missing = [r for r in refs if not any(re.sub(r"[…\s]+", " ", r).strip().lower() in p for p in paths)]
    assert missing == []
    assert w.act_handbook.shortcut().toString() == "F1"
    w.close()


def test_readme_links_and_documented_options():
    """README: Inhaltsverzeichnis-Links stimmen; alle Schalter der Kommandozeile und alle Einstellungen sind
    beschrieben."""
    import re
    from app.gui.handbook import headings
    root = Path(__file__).parent.parent
    md = (root / "README.md").read_text(encoding="utf-8")
    anchors = headings(md)
    assert [l for l in re.findall(r"\]\(#([^)]+)\)", md) if l not in anchors] == []
    assert "app/docs/Handbuch.md" in md
    cli = (root / "app" / "cli.py").read_text(encoding="utf-8")
    flags = set(re.findall(r'add_argument\(\s*"(--[\w-]+)"', cli))
    assert [f for f in sorted(flags) if f not in md] == []
    st = (root / "app" / "settings.py").read_text(encoding="utf-8")
    fields = re.findall(r"^    (\w+): [\w\[\], |]+ = ", st, re.M)
    assert [f for f in fields if f"`{f}`" not in md] == []
    for needed in ("Voraussetzungen", "bauen.py pruefen", "Testen", "Fehler beheben", "Inno Setup",
                   "Windows-Sandbox", "/LOG="):
        assert needed in md


def test_handbook_dialog_navigation_and_search(tmp_path, monkeypatch):
    monkeypatch.setenv("RS_DATA_DIR", str(tmp_path / "data"))
    app = _qt()
    from PySide6.QtCore import QUrl
    from app.gui.main import MainWindow
    w = MainWindow(use_ocr=False)
    w.resize(1200, 800)
    dlg = w.show_handbook()
    assert dlg.isVisible() and w.show_handbook() is dlg         # F1 nochmals: dasselbe Fenster
    app.processEvents()
    assert "Teil 2 – Administratoren" in dlg.view.toPlainText()
    # jede Ueberschrift wird angezeigt (ein '<Wort>' im Text verschluckte frueher den Rest des Handbuchs)
    doc, shown, b = dlg.view.document(), [], None
    b = doc.begin()
    while b.isValid():
        if b.blockFormat().headingLevel():
            shown.append(b.text())
        b = b.next()
    assert shown == list(dlg.anchors.values())
    from app.gui.handbook import markdown_safe
    assert markdown_safe("a <Lieferant> `x <y>`") == "a &lt;Lieferant> `x <y>`"
    assert markdown_safe("```powershell\ngit clone <Adresse>\n```\nb <c>") == "```powershell\ngit clone <Adresse>\n```\nb &lt;c>"
    assert "git clone <Adresse-des-Repos> rechnungs-sortierer" in dlg.view.toPlainText()     # PowerShell-Block
    bar = dlg.view.verticalScrollBar()
    bar.setValue(0)
    dlg.follow(QUrl("#26-fehlersuche"))
    app.processEvents()
    assert bar.value() > 0 and dlg.view.textCursor().selectedText() == "26. Fehlersuche"
    dlg.search.setText("haenger.log")
    assert dlg.find_next() and dlg.view.textCursor().selectedText() == "haenger.log"
    dlg.search.setText("gibt es sicher nicht xyz")
    assert not dlg.find_next() and dlg.hint.text() == "nicht gefunden"
    from app.gui.handbook import HandbookDialog
    missing = HandbookDialog(None, tmp_path / "fehlt.md")       # fehlende Datei: Hinweis statt Absturz
    assert "nicht gefunden" in missing.view.toPlainText()
    dlg.close()
    w.close()


def test_handbook_goes_with_every_export(tmp_path, monkeypatch):
    import zipfile
    monkeypatch.setenv("RS_DATA_DIR", str(tmp_path / "data"))
    root = Path(__file__).parent.parent
    assert '"app" / "docs"' in (root / "packaging" / "rechnungs_sortierer.spec").read_text(encoding="utf-8")
    assert "--include-data-dir=app/docs=app/docs" in (root / "packaging" / "bauen.py").read_text(encoding="utf-8")
    from app import bundle
    pkg = bundle.build(tmp_path / "paket.zip", with_data=False)            # Python-Version (Ganze App exportieren)
    names = zipfile.ZipFile(pkg).namelist()
    assert any(n.endswith("programm/app/docs/Handbuch.md") for n in names)
    prog = tmp_path / "prog"                                               # fertiges Programm (PyInstaller-Ordner)
    (prog / "_internal" / "app" / "docs").mkdir(parents=True)
    (prog / "_internal" / "app" / "docs" / "Handbuch.md").write_text("# H", encoding="utf-8")
    (prog / "Rechnungs-Sortierer.exe").write_bytes(b"MZ")
    frozen = bundle.build_frozen(tmp_path / "fertig.zip", with_data=False, program=prog)
    assert any(n.endswith("_internal/app/docs/Handbuch.md") for n in zipfile.ZipFile(frozen).namelist())
    assert "Hilfe > Handbuch" in zipfile.ZipFile(frozen).read(
        next(n for n in zipfile.ZipFile(frozen).namelist() if n.endswith("LIESMICH.txt"))).decode("utf-8-sig")


def test_hide_and_reread_pages_docs_files(tmp_path, monkeypatch):
    """Ausblenden je Profil: Seite, Dokument, Datei; bleibt nach Neustart weg; 'Neu einlesen' holt es zurueck."""
    from app.session import Session
    abl, src = _session_setup(tmp_path, monkeypatch)
    sbb = ("SBB AG\nRechnung\nHerr\nMarkus Zürcher\nRechnungsnummer: {}\nRechnungsdatum: 01.12.2026\n"
           "Total CHF 9.00\n")
    make_pdf(src / "Sammel.pdf", [sbb.format("2026-101"), sbb.format("2026-102"), sbb.format("2026-103")])
    s = Session(use_ocr=False)
    s.input_dir = src
    s.analyze(s.collect(src))
    n0 = len(s.docs)
    labels = lambda: [d.label for d in s.docs]
    assert "Sammel.pdf S.2" in labels()
    s.hide(labels().index("Sammel.pdf S.2"), "seite")                    # Seite (hier = ganzes Dokument)
    assert "Sammel.pdf S.2" not in labels() and (src / "Sammel.pdf", 2) in s.hidden_pages
    s.hide(labels().index("Scan 2.pdf S.1"), "datei")                    # ganze Datei
    assert not any(l.startswith("Scan 2.pdf") for l in labels()) and src / "Scan 2.pdf" in s.hidden_files
    assert s.hidden_count() == {"dateien": 1, "seiten": 1, "loeschen_dateien": 0, "loeschen_seiten": 0}
    assert (src / "Scan 2.pdf").exists()                                  # nur ausgeblendet
    s.save_state()
    s2 = Session(use_ocr=False)                                           # Neustart: bleibt ausgeblendet
    s2.input_dir = src
    todo = s2.restore_state()
    assert todo == [] and len(s2.docs) == n0 - 2 and s2.hidden_files == {src / "Scan 2.pdf"}
    assert src / "Scan 2.pdf" in s2.known_files()
    files = s2.reread_hidden()                                            # Neu einlesen
    assert files == [src / "Scan 2.pdf"] and "Sammel.pdf S.2" in [d.label for d in s2.docs]
    s2.analyze(files)
    assert len(s2.docs) == n0 and not s2.hidden_files and not s2.hidden_pages
    s2.undo()                                                             # Strg+Z: Neu einlesen zurueck
    assert s2.hidden_files == {src / "Scan 2.pdf"}
    # anderes Profil sieht nichts davon (Zustand je Profil)
    assert s2.state_path().name.endswith(".json")


def test_delete_marked_executed_when_filing(tmp_path, monkeypatch):
    """Loeschen = ausblenden + vormerken; beim Ablegen: Dateien in den Papierkorb, Seiten aus dem archivierten
    Original, daneben als PDF mit Vermerk. Rueckgaengig setzt alles zurueck."""
    import pymupdf
    from app.session import Session
    from app.storage import trash
    monkeypatch.setattr(trash, "_recycle", lambda path: False)      # wie Netzlaufwerk: _Geloescht (auch Windows)
    abl, src = _session_setup(tmp_path, monkeypatch)
    sbb = ("SBB AG\nRechnung\nHerr\nMarkus Zürcher\nRechnungsnummer: {}\nRechnungsdatum: 01.12.2026\n"
           "Total CHF 9.00\n")
    make_pdf(src / "Sammel.pdf", [sbb.format("2026-101"), sbb.format("2026-102")])
    s = Session(use_ocr=False)
    s.input_dir = src
    s.analyze(s.collect(src))
    labels = lambda: [d.label for d in s.docs]
    s.hide(labels().index("Scan 2.pdf S.1"), "datei", delete=True)       # ganze Datei loeschen
    k = labels().index("Sammel.pdf S.2")
    ref = s.docs[k].target.filename
    s.hide(k, "dokument", delete=True)                                    # Dokument (Seite 2) loeschen
    assert (src / "Scan 2.pdf").exists() and (src / "Sammel.pdf").exists()   # noch nichts geloescht
    assert s.hidden_count()["loeschen_dateien"] == 1 and s.hidden_count()["loeschen_seiten"] == 1
    for i, d in enumerate(s.docs):
        if d.label.startswith("Sammel.pdf"):
            s.set_checked(i, True)
    msgs = s.file()
    assert not (src / "Scan 2.pdf").exists() and list((src / trash.FOLDER).rglob("Scan 2.pdf"))
    assert any("Gelöscht" in m for m in msgs)
    arch = list((src / "_Archiv").rglob("Sammel.pdf"))
    assert len(arch) == 1 and len(pymupdf.open(arch[0])) == 1             # Original ohne geloeschte Seite
    gone = list((src / "_Archiv").rglob("Sammel__geloescht_S2__zu_*.pdf"))
    assert len(gone) == 1 and ref.rsplit(".", 1)[0][:20] in gone[0].name
    with pymupdf.open(gone[0]) as g:
        assert len(g) == 1 and "2026-102" in g[0].get_text() and "Gehörten zu Dokument" in g.metadata["subject"]
    assert not s.delete_files and not s.delete_pages
    s.undo()                                                              # alles zurueck
    assert (src / "Sammel.pdf").exists() and (src / "Scan 2.pdf").exists() and not gone[0].exists()
    with pymupdf.open(src / "Sammel.pdf") as d:
        assert len(d) == 2 and "2026-102" in d[1].get_text()
    # nur Loeschen vorgemerkt, nichts abgehakt: Ablegen loescht trotzdem
    s3 = Session(use_ocr=False)
    s3.input_dir = src
    s3.analyze(s3.collect(src))
    s3.hide([d.label for d in s3.docs].index("Scan 2.pdf S.1"), "dokument", delete=True)
    assert src / "Scan 2.pdf" in s3.delete_files                          # einziges Dokument -> ganze Datei
    s3.file()
    assert not (src / "Scan 2.pdf").exists()


def test_gui_drop_hide_delete_reread(tmp_path, monkeypatch):
    app = _qt()
    from PySide6.QtCore import QMimeData, QPointF, Qt, QUrl
    from PySide6.QtGui import QDropEvent
    from PySide6.QtWidgets import QMessageBox
    from app.gui.main import MainWindow
    from app.storage import trash
    monkeypatch.setattr(trash, "_recycle", lambda path: False)      # wie Netzlaufwerk: _Geloescht (auch Windows)
    abl, src = _session_setup(tmp_path, monkeypatch)
    answers = []
    monkeypatch.setattr(QMessageBox, "question", lambda *a, **k: answers.pop(0))
    w = MainWindow(profile="P", use_ocr=False)
    w.session.input_dir = src
    w.run(wait=True)
    n0 = len(w.session.docs)
    # Drag & Drop: Datei von ausserhalb des Eingangs und ein Ordner
    other = tmp_path / "Downloads"
    (other / "sub").mkdir(parents=True)
    sbb = ("SBB AG\nRechnung\nHerr\nMarkus Zürcher\nRechnungsnummer: {}\nRechnungsdatum: 01.12.2026\n"
           "Total CHF 9.00\n")
    make_pdf(other / "Neu.pdf", [sbb.format("2026-501")])
    make_pdf(other / "sub" / "Auch.pdf", [sbb.format("2026-502")])
    (other / "liesmich.xyz").write_text("x")
    mime = QMimeData()
    mime.setUrls([QUrl.fromLocalFile(str(other / "Neu.pdf")), QUrl.fromLocalFile(str(other / "sub")),
                  QUrl.fromLocalFile(str(other / "liesmich.xyz"))])
    added = []
    monkeypatch.setattr(w, "add_dropped", lambda paths: added.append(paths) or MainWindow.add_dropped(w, paths, wait=True))
    ev = QDropEvent(QPointF(5, 5), Qt.DropAction.CopyAction, mime, Qt.MouseButton.LeftButton,
                    Qt.KeyboardModifier.NoModifier)
    assert w.eventFilter(w.table.viewport(), ev) is True
    app.processEvents()
    labels = [d.label for d in w.session.docs]
    assert "Neu.pdf S.1" in labels and "Auch.pdf S.1" in labels and len(labels) == n0 + 2
    assert "übersprungen" in w.log.toPlainText()
    assert MainWindow.add_dropped(w, [other / "Neu.pdf"]) == []          # schon da
    # ausblenden: Dokument, dann Knopf 'Neu einlesen'
    k = labels.index("Neu.pdf S.1")
    w.hide_item("dokument", k)
    assert "Neu.pdf S.1" not in [d.label for d in w.session.docs]
    assert w.act_reread.isEnabled() and "1 ausgeblendet" in w.act_reread.text()
    # loeschen vormerken (Entf) und ablegen: Rueckfrage zeigt die Loeschung
    k = [d.label for d in w.session.docs].index("Auch.pdf S.1")
    w.table.selectRow(k)
    w.show_doc(k)
    w.sc_delete.activated.emit()
    assert (other / "sub" / "Auch.pdf").exists() and "zum Löschen" in w.act_reread.text()
    answers[:] = [QMessageBox.StandardButton.No]                          # Ablegen? Nein -> nichts
    w.file_checked()
    assert (other / "sub" / "Auch.pdf").exists()
    answers[:] = [QMessageBox.StandardButton.Yes]
    w.file_checked()
    assert not (other / "sub" / "Auch.pdf").exists()
    answers[:] = [QMessageBox.StandardButton.Yes] * 3
    w.undo()
    assert (other / "sub" / "Auch.pdf").exists()
    # Neu einlesen: mit Rueckfrage zu den vorgemerkten -> Ja holt alles
    answers[:] = [QMessageBox.StandardButton.Yes]
    w.reread_hidden()
    w.thread.wait()
    app.processEvents()
    labels = [d.label for d in w.session.docs]
    assert "Neu.pdf S.1" in labels and "Auch.pdf S.1" in labels and not w.act_reread.isEnabled()
    w._closing_asked = True
    w.close()


def _learned_user(data_root, rules, alias=None, iban=None):
    """Datenordner eines (nachgebauten) Benutzers mit Gelerntem."""
    import json
    data_root.mkdir(parents=True, exist_ok=True)
    learned = {"Swisscom": {"Leistung": [{"wenn": "Internet", "dann": rules}],
                            "Nummer": {"label": "Kundennummer"}}}
    if iban:
        learned["_iban"] = {iban: "Swisscom"}
    (data_root / "gelernt.json").write_text(json.dumps(learned), encoding="utf-8")
    if alias:
        (data_root / "lieferanten.json").write_text(json.dumps({"Swisscom": {"aliase": [alias]}}), encoding="utf-8")


def test_shared_learning_export_without_personal_and_merge_majority(tmp_path, monkeypatch):
    import json
    from app import shared
    from app.recognition.learned import load_learned
    from app.settings import Settings
    share = tmp_path / "gemeinsam"
    # drei andere Benutzer: zwei sagen 'Internet + TV', einer 'Internet + Festnetz'
    for k, val in enumerate(["Internet + TV", "Internet + TV", "Internet + Festnetz"]):
        d = tmp_path / f"user{k}"
        monkeypatch.setenv("RS_DATA_DIR", str(d))
        _learned_user(d, val, alias=f"Swisscom (Schweiz) AG {k}", iban="CH9300762011623852957")
        st = Settings.load()
        st.profile = {"P": {"empfaenger": [{"name": "Markus Zürcher", "adressen": ["Baumgartenweg 1"]}]}}
        st.save()
        out, n, dropped = shared.export(share)
        raw = json.loads(out.read_text(encoding="utf-8"))
        assert raw["format"] == shared.FORMAT and "CH93" not in out.read_text(encoding="utf-8")
        assert not any("iban" in key for key in raw["eintraege"])
        out2, _, _ = shared.export(share)
        assert out2 == out                                                   # erneut teilen: gleiche Datei
    assert len(list(share.glob("*.json"))) == 3
    # persoenliches faellt weg: Eintrag mit Empfaengername
    d = tmp_path / "user9"
    monkeypatch.setenv("RS_DATA_DIR", str(d))
    _learned_user(d, "Rechnung an Markus Zürcher")
    st = Settings.load()
    st.profile = {"P": {"empfaenger": [{"name": "Markus Zürcher"}]}}
    st.save()
    _, n9, dropped9 = shared.export(tmp_path / "andere")
    assert dropped9 == 1
    # ich: habe 'Internet + Festnetz' gelernt -> 1 (ich) + 1 vs. 2 -> Gleichstand: meins bleibt
    me = tmp_path / "ich"
    monkeypatch.setenv("RS_DATA_DIR", str(me))
    _learned_user(me, "Internet + Festnetz")
    p = shared.plan([share])
    assert p["beitraege"] == 3 and "regel|Swisscom|Leistung|Internet" not in p["geaendert"]
    assert any(k.startswith("alias|Swisscom (Schweiz) AG") for k in p["neu"])
    # ein weiterer Benutzer mit 'Internet + TV' -> 3 gegen 2: haeufigstes gewinnt (auch gegen meins)
    d = tmp_path / "user3"
    monkeypatch.setenv("RS_DATA_DIR", str(d))
    _learned_user(d, "Internet + TV")
    shared.export(share)
    monkeypatch.setenv("RS_DATA_DIR", str(me))
    res = shared.merge([share])
    assert res["sicherung"] and (res["sicherung"] / "gelernt.json").exists()
    rules = load_learned()["Swisscom"]["Leistung"]
    assert rules == [{"wenn": "Internet", "dann": "Internet + TV"}]
    assert "_iban" not in load_learned()
    sups = json.loads((me / "lieferanten.json").read_text(encoding="utf-8"))
    assert len(sups["Swisscom"]["aliase"]) == 3
    assert "häufigstes gewinnt" in shared.describe(res)
    # Neue Installation: mitgeliefertes Gelerntes einmal uebernehmen
    fresh = tmp_path / "neu"
    monkeypatch.setenv("RS_DATA_DIR", str(fresh))
    monkeypatch.setattr(shared, "default_folder", lambda: share)
    assert "übernommen" in shared.first_start_import()
    assert load_learned()["Swisscom"]["Leistung"] == [{"wenn": "Internet", "dann": "Internet + TV"}]
    assert shared.first_start_import() == ""                                 # nur einmal


def test_shared_learning_send_to_git(tmp_path, monkeypatch):
    from app import shared
    repo = tmp_path / "repo"
    (repo / ".git").mkdir(parents=True)
    monkeypatch.setenv("RS_DATA_DIR", str(tmp_path / "data"))
    _learned_user(tmp_path / "data", "Internet + TV")
    monkeypatch.setattr("app.settings.program_dir", lambda: repo)
    monkeypatch.setattr(shared.shutil, "which", lambda name: "/usr/bin/git")
    calls, log = [], []
    assert shared.send_to_git(runner=lambda cmd: calls.append(cmd) or 0, log=log.append)
    f = next((repo / "gemeinsam" / "beitraege").glob("*.json"))
    assert [c[1] for c in calls] == ["add", "commit", "pull", "push"]
    assert calls[0][-1] == f"gemeinsam/beitraege/{f.name}" and calls[1][-1] == calls[0][-1]
    calls.clear()
    assert not shared.send_to_git(runner=lambda cmd: calls.append(cmd) or (1 if cmd[1] == "push" else 0),
                                  log=log.append)
    assert "FEHLER: git push" in log[-1]


def _pull_server(models):
    """Nachgebautes Ollama: /api/tags, /api/pull (gestreamt), /api/delete."""
    import http.server
    import json as _json
    import threading

    class H(http.server.BaseHTTPRequestHandler):
        def log_message(self, *a):
            pass

        def _body(self):
            return _json.loads(self.rfile.read(int(self.headers.get("Content-Length") or 0)) or b"{}")

        def _send(self, code, obj=None, lines=None):
            body = b"".join(_json.dumps(x).encode() + b"\n" for x in lines) if lines else _json.dumps(obj or {}).encode()
            self.send_response(code)
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def do_GET(self):
            self._send(200, {"models": [{"name": m} for m in sorted(models)]})

        def do_POST(self):
            req = self._body()
            if self.path == "/api/pull":
                if req["model"].startswith("gibtsnicht"):
                    return self._send(200, lines=[{"status": "pulling manifest"},
                                                  {"error": "pull model manifest: file does not exist"}])
                models.add(req["model"])
                return self._send(200, lines=[{"status": "pulling manifest"},
                                              {"status": "pulling abc", "total": 3400, "completed": 1700},
                                              {"status": "pulling abc", "total": 3400, "completed": 3400},
                                              {"status": "success"}])
            self._send(200, {"capabilities": ["completion", "vision"]})

        def do_DELETE(self):
            req = self._body()
            if req["model"] in models:
                models.discard(req["model"])
                return self._send(200)
            self._send(404, {"error": "model not found"})
    srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), H)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    return srv


def test_ki_menu_add_and_remove_models(tmp_path, monkeypatch):
    monkeypatch.setenv("RS_DATA_DIR", str(tmp_path / "data"))
    monkeypatch.setenv("OLLAMA_MODELS", str(tmp_path / "keine-modelle"))
    models = {"gemma3:4b"}
    srv = _pull_server(models)
    try:
        from app.llm import ollama
        from app.settings import Settings
        st = Settings.load()
        st.ollama_url = f"http://127.0.0.1:{srv.server_address[1]}"
        st.ollama_model = "gemma3:4b"
        st.save()
        steps = []
        assert ollama.pull_model(st, "qwen3.5:4b", progress=lambda *a: steps.append(a)) == (True, "qwen3.5:4b: geladen")
        assert ("pulling abc", 1700, 3400) in steps and "qwen3.5:4b" in models
        ok, msg = ollama.pull_model(st, "gibtsnicht:1b")
        assert not ok and "does not exist" in msg
        assert ollama.pull_model(st, "x; rm -rf /")[0] is False
        assert ollama.delete_model(st, "nix:1b") == (False, "nix:1b: nicht gefunden")
        app = _qt()
        from PySide6.QtWidgets import QInputDialog, QMessageBox
        from app.gui.main import MainWindow
        w = MainWindow(use_ocr=False)
        assert {"Modell hinzufügen (herunterladen)", "Modell entfernen"} <= {
            p.split(" › ")[-1].rstrip("…") for p in _menu_paths(w) if p.startswith("KI")}
        monkeypatch.setattr(QInputDialog, "getItem", staticmethod(lambda *a, **k: ("qwen3.5:9b", True)))
        w.add_ki_model(wait=True)
        app.processEvents()
        assert w._pull_result == (True, "qwen3.5:9b: geladen") and "qwen3.5:9b" in models
        answers = [QMessageBox.StandardButton.No, QMessageBox.StandardButton.Yes]
        texts = []
        monkeypatch.setattr(QMessageBox, "question", lambda s, t, text, *a, **k: texts.append(text) or answers.pop(0))
        assert w.remove_ki_model("gemma3:4b") is False and "gemma3:4b" in models      # Nein
        assert "als Textmodell eingestellt" in texts[0]
        assert w.remove_ki_model("gemma3:4b") is True and "gemma3:4b" not in models
        w.close()
    finally:
        srv.shutdown()


def test_download_version_build_and_first_start(tmp_path, monkeypatch, capsys):
    """GitHub-Download: Setup ohne Benutzerdaten, Profil 'Standard', qwen3.5:4b fuer Text und Bild."""
    import json
    from app import buildtools
    monkeypatch.setenv("RS_DATA_DIR", str(tmp_path / "data"))
    bauen = _bauen_module(monkeypatch, tmp_path)
    calls = []

    def fake_iscc(cmd):
        calls.append(cmd)
        d = dict(a[2:].split("=", 1) for a in cmd if a.startswith("/D"))
        assert "DataZip" not in d                                          # keine Benutzerdaten
        assert Path(d["ModelList"]).read_text(encoding="utf-8").splitlines()[1:] == ["qwen3.5:4b"]
        Path(d["OutDir"], d["OutName"] + ".exe").write_bytes(b"MZ setup")
    monkeypatch.setattr(bauen, "run", fake_iscc)
    monkeypatch.setattr(buildtools, "find_iscc", lambda: "ISCC.exe")
    assert bauen.main(["pyinstaller", "--download"]) == 0
    out = capsys.readouterr().out
    assert (tmp_path / "dist" / "Rechnungs-Sortierer-Setup.exe").exists()
    prog = tmp_path / "prog"
    tpl = prog / "standard_einstellungen.json"
    assert tpl.exists() and "Download-Version" in out
    raw = json.loads(tpl.read_text(encoding="utf-8"))
    assert raw["ollama_model"] == raw["ollama_vision_model"] == "qwen3.5:4b" and list(raw["profile"]) == ["Standard"]
    with pytest.raises(SystemExit):
        bauen.main(["pyinstaller", "--download", "--daten"])
    # Workflow: Release mit fester Datei
    wf = (Path(__file__).parent.parent / ".github" / "workflows" / "release.yml").read_text(encoding="utf-8")
    assert "bauen.py pyinstaller --download" in wf and "dist/Rechnungs-Sortierer-Setup.exe" in wf
    assert "contents: write" in wf and "qwen3.5:4b" in wf
    # erster Start: Einstellungen aus der Vorlage, Ordner angelegt; zweiter Start aendert nichts
    from app import defaults
    from app.settings import Settings
    home = tmp_path / "home"
    monkeypatch.setenv("USERPROFILE", str(home))
    msg = defaults.apply_first_start(tpl)
    st = Settings.load()
    assert "Profil Standard" in msg and "qwen3.5:4b" in msg
    assert st.ollama_model == st.ollama_vision_model == "qwen3.5:4b" and st.aktives_profil == "Standard"
    assert list(st.profile) == ["Standard"]
    eingang = Path(st.profile["Standard"]["eingang"].replace("\\", "/"))
    assert str(home) in str(eingang) and "%" not in st.profile["Standard"]["eingang"]
    st.ollama_model = "eigenes:1b"
    st.save()
    assert defaults.apply_first_start(tpl) == "" and Settings.load().ollama_model == "eigenes:1b"


def test_find_iscc_prefers_real_install_over_chocolatey_shim(tmp_path, monkeypatch):
    """GitHub-Lauf 2026.12.19: ISCC im PATH war nur der Chocolatey-Starter (ohne Languages\\German.isl)."""
    from app import build_check, buildtools
    shim = tmp_path / "Chocolatey" / "bin"
    shim.mkdir(parents=True)
    (shim / "ISCC.exe").write_bytes(b"MZ")
    real = tmp_path / "Inno Setup 6"
    (real / "Languages").mkdir(parents=True)
    (real / "ISCC.exe").write_bytes(b"MZ")
    (real / "Languages" / "German.isl").write_text("x")
    monkeypatch.setattr(buildtools.shutil, "which", lambda name: str(shim / "ISCC.exe"))
    monkeypatch.setattr(buildtools, "iscc_candidates", lambda: [real / "ISCC.exe"])
    assert buildtools.find_iscc() == str(real / "ISCC.exe")
    assert buildtools.iscc_language(str(shim / "ISCC.exe")) == real / "Languages" / "German.isl"
    monkeypatch.setattr(buildtools, "iscc_candidates", lambda: [tmp_path / "fehlt" / "ISCC.exe"])
    assert buildtools.find_iscc() == str(shim / "ISCC.exe")                 # nur der Starter: trotzdem nehmen
    assert buildtools.iscc_language(str(shim / "ISCC.exe")) is None
    inno = next(i for i in build_check.check(iscc=False) if i.name.startswith("Inno"))
    assert not inno.ok and "German.isl" in inno.detail
    monkeypatch.setattr(buildtools, "iscc_candidates", lambda: [real / "ISCC.exe"])
    inno = next(i for i in build_check.check(iscc=False) if i.name.startswith("Inno"))
    assert inno.ok and inno.detail == str(real / "ISCC.exe")


def test_data_dir_chosen_at_setup_pointer_adopt_and_move(tmp_path, monkeypatch):
    """Speicherort der Benutzerdaten: datenordner.txt im Programmordner (Setup), Uebernahme, Umzug."""
    from app import datadir, settings as st_mod
    prog = tmp_path / "Programm"
    prog.mkdir()
    monkeypatch.setattr(st_mod, "program_dir", lambda: prog)
    monkeypatch.delenv("RS_DATA_DIR", raising=False)
    monkeypatch.setenv("APPDATA", str(tmp_path / "AppData"))
    monkeypatch.setenv("MEINLAUFWERK", str(tmp_path / "D"))
    default = tmp_path / "AppData" / "rechnungs-sortierer"
    assert st_mod.data_dir() == default and st_mod.pointed_data_dir(refresh=True) is None
    (default / "settings.json").write_text("{}", encoding="utf-8")
    (default / "gelernt.json").write_text('{"x": 1}', encoding="utf-8")
    # wie Inno Setup (UTF-8 mit BOM, Kommentarzeile), mit Umgebungsvariable
    (prog / "datenordner.txt").write_bytes(b"\xef\xbb\xbf# Kommentar\r\n%MEINLAUFWERK%\\Daten \xc3\xbc\r\n")
    target = st_mod.pointed_data_dir(refresh=True)
    assert target is not None and target.name.endswith("Daten ü") and "%" not in str(target)
    assert st_mod.data_dir() == target
    msg = datadir.adopt_previous()                               # neuer Ort leer: Daten vom Standard-Ort
    assert "übernommen" in msg and (target / "gelernt.json").read_text(encoding="utf-8") == '{"x": 1}'
    assert (default / "gelernt.json").exists() and datadir.adopt_previous() == ""     # alter bleibt; nur einmal
    # ANSI-Datei (aelteres Inno) wird auch gelesen
    (prog / "datenordner.txt").write_bytes(str(tmp_path / "Ansi ä").encode("cp1252"))
    assert st_mod.pointed_data_dir(refresh=True) == tmp_path / "Ansi ä"
    # Umzug aus der App: kopiert, gilt ab naechstem Start; 'standard' -> Datei weg
    (prog / "datenordner.txt").unlink()
    st_mod.pointed_data_dir(refresh=True)
    pointer, n = datadir.move_to(tmp_path / "Neu")
    assert n >= 2 and (tmp_path / "Neu" / "settings.json").exists() and pointer.exists()
    assert st_mod.pointed_data_dir() == tmp_path / "Neu" and st_mod.data_dir() == tmp_path / "Neu"
    st_mod.set_data_dir(None)
    assert not pointer.exists() and st_mod.data_dir() == default
    # RS_DATA_DIR geht immer vor
    monkeypatch.setenv("RS_DATA_DIR", str(tmp_path / "test"))
    assert st_mod.data_dir() == tmp_path / "test"


def test_profiles_export_import_conflicts_paths(tmp_path, monkeypatch, capsys):
    import json
    from app import profile_io
    from app.cli import main
    from app.settings import Settings
    monkeypatch.setenv("RS_DATA_DIR", str(tmp_path / "data"))
    abl = tmp_path / "N" / "Ablage"
    abl.mkdir(parents=True)
    assert main(["--profil", "Familie", "--empfaenger", "Markus Zürcher", f"ablage={abl}"]) == 0
    assert main(["--profil", "Familie", "--einstellen", f"eingang={tmp_path / 'N' / 'Scans'}"]) == 0
    assert main(["--profil", "Firma", "--empfaenger", "Muster AG", f"ablage={abl}"]) == 0
    out, names = profile_io.export_profiles(tmp_path / "profile", ["Familie"])
    assert out.suffix == ".json" and names == ["Familie"]
    raw = json.loads(out.read_text(encoding="utf-8"))
    assert raw["format"] == profile_io.FORMAT and list(raw["profile"]) == ["Familie"]
    assert main(["--profile-export", str(tmp_path / "alle.json")]) == 0
    assert set(profile_io.read_file(tmp_path / "alle.json")) == {"Familie", "Firma"}
    with pytest.raises(ValueError):
        profile_io.read_file(tmp_path / "data" / "settings.json")             # falsche Datei
    # anderer Rechner: anderer Datenordner, Pfade anders
    monkeypatch.setenv("RS_DATA_DIR", str(tmp_path / "data2"))
    new_root = tmp_path / "M"
    (new_root / "Ablage").mkdir(parents=True)
    profiles = profile_io.read_file(out)
    rs = profile_io.roots(profiles)
    assert rs and all(isinstance(r, str) for r in rs)
    old_prefix = str(tmp_path / "N")
    rep = profile_io.import_profiles(profiles, None, "umbenennen", [(old_prefix, str(new_root))])
    assert rep["neu"] == ["Familie"]
    st = Settings.load()
    assert st.profile["Familie"]["empfaenger"][0]["ablage"] == str(new_root / "Ablage")
    assert rep["fehlende_ordner"]["Familie"] == [str(new_root / "Scans")]      # Eingang gibt es noch nicht
    assert "gibt es auf diesem Rechner nicht" in profile_io.describe(rep)
    rep = profile_io.import_profiles(profiles, None, "umbenennen")             # nochmals: als 'Familie (2)'
    assert rep["umbenannt"] == {"Familie": "Familie (2)"}
    rep = profile_io.import_profiles(profiles, None, "ueberspringen")
    assert rep["uebersprungen"] == ["Familie"]
    rep = profile_io.import_profiles(profiles, None, "ersetzen")
    assert rep["ersetzt"] == ["Familie"] and set(Settings.load().profile) == {"Familie", "Familie (2)"}
    assert main(["--profile-import", str(tmp_path / "alle.json"), "--konflikt", "ueberspringen",
                 "--pfad-ersetzen", f"{old_prefix}={new_root}"]) == 0
    assert "Firma" in Settings.load().profile and "Übersprungen" in capsys.readouterr().out


def test_gui_profiles_export_import_and_data_dir(tmp_path, monkeypatch):
    app = _qt()
    from PySide6.QtCore import Qt
    from PySide6.QtWidgets import QDialog
    from app import settings as st_mod
    from app.cli import main
    from app.gui.main import MainWindow
    from app.gui.profile_io_dialog import ProfileImportDialog
    abl, src = _session_setup(tmp_path, monkeypatch)
    assert main(["--profil", "Zweit", "--empfaenger", "Muster AG", f"ablage={abl}"]) == 0
    w = MainWindow(profile="P", use_ocr=False)
    assert {"Datei › Profile exportieren…", "Datei › Profile importieren…",
            "Datei › Speicherort der Benutzerdaten…"} <= set(_menu_paths(w))
    out = w.export_profiles(["P", "Zweit"], tmp_path / "p.json")
    assert out.exists() and "Profile exportiert" in w.log.toPlainText()
    # Dialog: Auswahl, Konflikt-Modus, Pfade
    dlg = ProfileImportDialog(w, ["P", "Zweit"], {"P"}, ["C:\\", "N:\\"])
    assert "(gibt es schon)" in dlg.list.item(0).text() and dlg.selected() == ["P", "Zweit"]
    dlg.check_all(False)
    dlg.list.item(1).setCheckState(Qt.CheckState.Checked)
    dlg.paths.item(1, 1).setText("M:\\")
    dlg.mode.setCurrentIndex(1)
    assert dlg.selected() == ["Zweit"] and dlg.mapping() == [("N:\\", "M:\\")] and dlg.chosen_mode() == "ersetzen"
    warned = []
    monkeypatch.setattr(w, "warn", lambda t, m: warned.append(m))
    rep = w.import_profiles(out, ["P"], "umbenennen", [])
    assert rep["umbenannt"] == {"P": "P (2)"} and "P (2)" in [w.cb_profile.itemText(k) for k in
                                                               range(w.cb_profile.count())]
    bad = tmp_path / "x.json"
    bad.write_text("{}", encoding="utf-8")
    assert w.import_profiles(bad) is None and "keine Profil-Datei" in warned[-1]
    # Speicherort der Benutzerdaten aendern (gilt ab naechstem Start)
    prog = tmp_path / "Programm"
    prog.mkdir()
    monkeypatch.setattr(st_mod, "program_dir", lambda: prog)
    pointer = w.choose_data_dir(tmp_path / "Daten neu", confirm=False)
    assert pointer == prog / "datenordner.txt" and (tmp_path / "Daten neu" / "settings.json").exists()
    assert "ab dem nächsten Start" in w.log.toPlainText()
    w.close()


def test_setup_and_installers_ask_for_data_dir():
    root = Path(__file__).parent.parent
    iss = (root / "packaging" / "setup.iss").read_text(encoding="utf-8-sig")
    assert "CreateInputDirPage(wpSelectDir" in iss and "datenordner.txt" in iss and "ssInstall" in iss
    assert "[UninstallDelete]" in iss and "{param:DATENORDNER|" in iss
    for name in ("install.ps1", "install_fertig.ps1"):
        raw = (root / "app" / "installer" / name).read_bytes()
        txt = raw.decode("utf-8-sig")
        assert raw.startswith(b"\xef\xbb\xbf") and raw.count(b"\r\n") == raw.count(b"\n")
        assert "Waehle-Datenordner" in txt and "Schreibe-Datenordner $DataDir" in txt
    un = (root / "app" / "installer" / "uninstall.ps1").read_text(encoding="utf-8-sig")
    assert "datenordner.txt" in un


def test_replace_retries_when_windows_locks_target(tmp_path, monkeypatch):
    """GitHub-Lauf 2026.12.19: WinError 5 beim Ersetzen von lieferanten.json (Datei gerade von anderem Thread
    gelesen). Ersetzen versucht es nochmals; geht es gar nicht, wird direkt geschrieben."""
    import os as _os
    from app import fsutil, lists
    target = tmp_path / "lieferanten.json"
    target.write_text("alt", encoding="utf-8")
    real = _os.replace
    fails = [3]

    def flaky(a, b):
        if fails[0]:
            fails[0] -= 1
            raise PermissionError(13, "Access is denied")
        return real(a, b)
    monkeypatch.setattr(fsutil.os, "replace", flaky)
    lists._write(target, {"Swisscom": {}})
    assert '"Swisscom"' in target.read_text(encoding="utf-8") and fails[0] == 0
    monkeypatch.setattr(fsutil.os, "replace", lambda a, b: (_ for _ in ()).throw(PermissionError(13, "nein")))
    monkeypatch.setattr(fsutil.time, "sleep", lambda s: None)
    fsutil.write_text(target, "neu")
    assert target.read_text(encoding="utf-8") == "neu" and not list(tmp_path.glob("*.tmp"))


def test_ocr_uses_folder_with_all_languages_not_partial_own(tmp_path, monkeypatch):
    """Neuer Rechner 2026.12.20: im eigenen tessdata-Ordner lag nur ein Teil der Sprachen (aus dem Datenpaket),
    die Erkennung nahm trotzdem diesen Ordner ('Failed loading language deu'), die Systempruefung war gruen.
    Ausserdem landeten unter Windows die Anfuehrungszeichen von --tessdata-dir im Pfad."""
    import os as _os
    import shutil as _sh
    from app.pdf import ocr
    from app.settings import Settings
    from app import system_check
    monkeypatch.setenv("RS_DATA_DIR", str(tmp_path / "data"))
    monkeypatch.delenv("TESSDATA_PREFIX", raising=False)
    inst = tmp_path / "Tesseract-OCR"
    (inst / "tessdata").mkdir(parents=True)
    for l in ("deu", "eng", "osd"):
        (inst / "tessdata" / f"{l}.traineddata").write_bytes(b"x")
    (inst / "tesseract.exe").write_bytes(b"MZ")
    st = Settings.load()
    st.tesseract_cmd = str(inst / "tesseract.exe")
    st.ocr_languages = "deu+eng"
    own = st.tessdata_dir
    (own / "osd.traineddata").write_bytes(b"x")                       # nur ein Teil im eigenen Ordner
    assert ocr.tessdata_for(st) is None                               # -> Sprachdaten der Installation
    assert ocr.tessdata_for(st, "osd") == own
    (own / "deu.traineddata").write_bytes(b"x")
    (own / "eng.traineddata").write_bytes(b"x")
    assert ocr.tessdata_for(st) == own                                # alles da -> eigener Ordner
    seen = []
    import pytesseract.pytesseract as _pt
    assert ocr._with_tessdata(own, lambda: seen.append(_pt.subprocess_args()["env"].get("TESSDATA_PREFIX")) or 7) == 7
    assert seen == [str(own)] and "TESSDATA_PREFIX" not in _os.environ   # Tesseract bekommt ihn, global nie gesetzt
    assert ocr._tess_config(st) == ""                                  # kein '--tessdata-dir "..."' mehr
    # Systempruefung prueft den Ordner, den die Erkennung nimmt
    (own / "deu.traineddata").unlink()
    (own / "eng.traineddata").unlink()
    (inst / "tessdata" / "deu.traineddata").unlink()
    monkeypatch.setattr(system_check, "tesseract_langs", lambda exe, folder, timeout=15: None)
    item = system_check.check(st, ping_ollama=False)[0]
    assert not item.ok and "deu" in item.detail and item.install == "tesseract"
    # echtes Tesseract (wenn vorhanden): Erkennung klappt trotz unvollstaendigem eigenem Ordner
    real = _sh.which("tesseract")
    if real:
        from PIL import Image, ImageDraw
        st.tesseract_cmd = real
        img = Image.new("L", (600, 120), 255)
        ImageDraw.Draw(img).text((10, 40), "Rechnung 12345", fill=0)
        img = img.resize((1800, 360))
        text, words = ocr.ocr_image_data(img, st, language="eng")
        assert "12345" in text.replace(" ", "")
        langs = system_check.tesseract_langs(real, None)
        assert langs is None or "eng" in langs


def test_install_keep_or_overwrite_user_data(tmp_path, monkeypatch, capsys):
    """Setup/Installieren.bat: vorhandene Benutzerdaten behalten oder alles ueberschreiben (vorher gesichert)."""
    import zipfile
    from app.cli import main
    from app.datenpaket import export_data
    old = tmp_path / "alt"
    monkeypatch.setenv("RS_DATA_DIR", str(old))
    old.mkdir()
    (old / "settings.json").write_text('{"ki_modus": "immer"}', encoding="utf-8")
    (old / "gelernt.json").write_text('{"Alt": {}}', encoding="utf-8")
    pkg = export_data(tmp_path / "paket.zip")
    cur = tmp_path / "rechnungs-sortierer"
    monkeypatch.setenv("RS_DATA_DIR", str(cur))
    cur.mkdir()
    (cur / "settings.json").write_text('{"ki_modus": "aus"}', encoding="utf-8")
    (cur / "nur_hier.json").write_text("{}", encoding="utf-8")
    assert main(["--daten-import", str(pkg)]) == 0                       # Standard: Paket-Dateien drueber
    assert (cur / "nur_hier.json").exists() and "immer" in (cur / "settings.json").read_text(encoding="utf-8")
    assert main(["--daten-import", str(pkg), "--ersetzen"]) == 0         # alles ueberschreiben
    assert not (cur / "nur_hier.json").exists() and (cur / "gelernt.json").exists()
    backups = sorted(tmp_path.glob("rechnungs-sortierer-sicherung_*.zip"))
    assert backups and "nur_hier.json" in zipfile.ZipFile(backups[0]).namelist()
    assert "ersetzt" in capsys.readouterr().out
    assert main(["--daten-zuruecksetzen"]) == 0                          # ohne Paket: neu beginnen
    assert not any(cur.iterdir())
    assert len(list(tmp_path.glob("rechnungs-sortierer-sicherung_*.zip"))) >= 2
    root = Path(__file__).parent.parent
    iss = (root / "packaging" / "setup.iss").read_text(encoding="utf-8-sig")
    for needed in ("CreateInputOptionPage(DataDirPage.ID", "function ShouldSkipPage", "Check: ImportData",
                   "Check: ResetData", "--daten-zuruecksetzen", "{code:ImportMode}", "{param:BENUTZERDATEN|"):
        assert needed in iss
    for name in ("install.ps1", "install_fertig.ps1"):
        txt = (root / "app" / "installer" / name).read_text(encoding="utf-8-sig")
        assert "Frage-Benutzerdaten $DataDir" in txt and "--ersetzen" in txt and "--daten-zuruecksetzen" in txt


class _FakeResp:
    def __init__(self, body: bytes, headers=None):
        import io
        self._b = io.BytesIO(body)
        self.headers = headers or {"Content-Length": str(len(body))}

    def read(self, n=-1):
        return self._b.read(n)

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False


def test_updater_latest_compare_download(tmp_path):
    import hashlib
    import json
    import urllib.error
    from app import updater
    assert updater.parse_version("v1.0.2") == (1, 0, 2) and updater.parse_version("1.0 (x)") == (1, 0, 0)
    assert updater.is_newer("v1.0.3", "1.0.2 (2026-12-20)") and not updater.is_newer("v1.0.2", "1.0.2 (2026-12-20)")
    assert not updater.is_newer("v0.9.45", "1.0.2") and not updater.is_newer("nightly", "1.0.2")
    body = b"MZ" + b"x" * 5000
    rel_json = {"tag_name": "v1.0.3", "name": "Rechnungs-Sortierer v1.0.3", "body": "Neu: Update-Knopf",
                "html_url": "https://github.com/ZurigoX/rechnungs-sortierer/releases/tag/v1.0.3",
                "assets": [{"name": "Rechnungs-Sortierer-Setup.exe", "size": len(body),
                            "browser_download_url": "https://example.invalid/setup.exe",
                            "digest": "sha256:" + hashlib.sha256(body).hexdigest()}]}
    seen = []

    def opener(req, timeout=0):
        seen.append(req.full_url)
        if "api.github.com" in req.full_url:
            return _FakeResp(json.dumps(rel_json).encode())
        return _FakeResp(body)
    rel = updater.latest("ZurigoX/rechnungs-sortierer", opener=opener)
    assert seen[0] == "https://api.github.com/repos/ZurigoX/rechnungs-sortierer/releases/latest"
    assert rel.tag == "v1.0.3" and rel.size == len(body) and rel.notes == "Neu: Update-Knopf"
    steps = []
    out = updater.download(rel, tmp_path, progress=lambda a, b: steps.append((a, b)), opener=opener)
    assert out.read_bytes() == body and steps[-1] == (len(body), len(body)) and not list(tmp_path.glob("*.part"))
    rel.digest = "sha256:" + "0" * 64                                   # falsche Pruefsumme
    with pytest.raises(updater.UpdateError, match="Prüfsumme"):
        updater.download(rel, tmp_path / "b", opener=opener)
    with pytest.raises(updater.UpdateError, match="Abgebrochen"):
        updater.download(rel, tmp_path / "c", opener=opener, cancelled=lambda: True)
    args = updater.installer_args(out, tmp_path / "Daten")
    assert "/BENUTZERDATEN=behalten" in args and f"/DATENORDNER={tmp_path / 'Daten'}" in args

    def missing(req, timeout=0):
        raise urllib.error.HTTPError(req.full_url, 404, "Not Found", {}, None)
    with pytest.raises(updater.UpdateError, match="Kein veröffentlichtes Release"):
        updater.latest("ZurigoX/rechnungs-sortierer", opener=missing)
    rel_json["assets"] = []
    with pytest.raises(updater.UpdateError, match="fehlt Rechnungs-Sortierer-Setup.exe"):
        updater.latest("ZurigoX/rechnungs-sortierer", opener=opener)
    with pytest.raises(updater.UpdateError, match="Ungültiges Repo"):
        updater.latest("kein repo")


def test_gui_update_button_download_and_start_setup(tmp_path, monkeypatch):
    app = _qt()
    from PySide6.QtWidgets import QApplication, QMessageBox
    from app import updater
    from app.gui import main as gm
    monkeypatch.setenv("RS_DATA_DIR", str(tmp_path / "data"))
    rel = updater.Release(tag="v9.9.9", version=(9, 9, 9), name="v9.9.9", notes="Neu", url="https://x.invalid",
                          asset_url="https://x.invalid/s.exe", size=10, digest="")
    monkeypatch.setattr(updater, "latest", lambda repo, timeout=15, opener=None, channel="release": rel)
    setup = tmp_path / "Rechnungs-Sortierer-Setup_v9.9.9.exe"
    setup.write_bytes(b"MZ")
    monkeypatch.setattr(updater, "download", lambda r, folder=None, progress=None, cancelled=None: setup)
    started = []
    monkeypatch.setattr(updater, "start_installer", lambda s, d: started.append((s, d)))
    monkeypatch.setattr(QApplication, "quit", staticmethod(lambda: started.append("quit")))
    monkeypatch.setattr("app.settings.is_frozen", lambda: True)
    monkeypatch.setattr(QMessageBox, "exec", lambda self: QMessageBox.StandardButton.Yes)
    w = gm.MainWindow(use_ocr=False)
    assert "Hilfe › Nach Updates suchen…" in _menu_paths(w) and not w.act_update_tb.isVisible()
    # beim Start: still suchen -> Knopf erscheint (einmal am Tag)
    w.auto_update_check()
    w._update_job.wait()
    app.processEvents()
    assert w.act_update_tb.text() == "⬆ Update v9.9.9" and "Neue Version auf GitHub" in w.log.toPlainText()
    assert w.session.settings.update_letzte_pruefung
    w._update_job = None
    w.auto_update_check()                                        # heute schon geprueft: nichts
    assert w._update_job is None
    # Knopf: herunterladen, App schliessen, Setup mit 'Benutzerdaten behalten' starten
    monkeypatch.setattr(w, "close", lambda: True)
    w.check_update()
    w._update_get.wait()
    app.processEvents()
    assert started and started[0][0] == setup and started[-1] == "quit"
    # Python-Version: nur Release-Seite anbieten
    opened = []
    monkeypatch.setattr("app.settings.is_frozen", lambda: False)
    monkeypatch.setattr(QMessageBox, "question", lambda *a, **k: QMessageBox.StandardButton.Yes)
    monkeypatch.setattr("PySide6.QtGui.QDesktopServices.openUrl", lambda url: opened.append(url.toString()))
    assert w.offer_update(rel) is None and opened == ["https://x.invalid"]
    # aktuell / Fehler
    monkeypatch.setattr(updater, "latest", lambda repo, timeout=15, opener=None, channel="release": (_ for _ in ()).throw(
        updater.UpdateError("Keine Verbindung zu GitHub")))
    warned = []
    monkeypatch.setattr(w, "warn", lambda t, m: warned.append(m))
    w._update_rel = None
    w.check_update(wait=True)
    app.processEvents()
    assert warned and "Keine Verbindung" in warned[0]


def test_updater_private_repo_with_token(tmp_path, monkeypatch):
    """Privates Repo: Token im Kopf der API-Anfragen; Datei ueber die API, Weiterleitung OHNE Token."""
    import json
    import urllib.error
    from email.message import Message
    from app import secret, updater
    from app.settings import Settings
    monkeypatch.setenv("RS_DATA_DIR", str(tmp_path / "data"))
    monkeypatch.delenv("RS_GITHUB_TOKEN", raising=False)
    monkeypatch.setattr("app.settings.program_dir", lambda: tmp_path / "prog")
    (tmp_path / "prog").mkdir()
    assert updater.token() == "" and updater.token_source() == ""
    (tmp_path / "prog" / "update_token.txt").write_text("# Kommentar\ngithub_pat_beim_bauen\n", encoding="utf-8")
    assert updater.token() == "github_pat_beim_bauen" and "update_token.txt" in updater.token_source()
    monkeypatch.setenv("RS_GITHUB_TOKEN", "github_pat_env")
    assert updater.token() == "github_pat_env"
    st = Settings.load()
    st.update_token = secret.protect("github_pat_app")
    st.save()
    assert updater.token() == "github_pat_app" and st.update_token != "github_pat_app"   # nicht im Klartext
    assert secret.unprotect("dpapi:kaputt") == "" and secret.protect("") == ""
    body = b"MZ" + b"y" * 3000
    rel_json = {"tag_name": "v2.0.0", "html_url": "https://github.com/x/y/releases/tag/v2.0.0",
                "assets": [{"name": updater.ASSET, "size": len(body),
                            "url": "https://api.github.com/repos/x/y/releases/assets/42",
                            "browser_download_url": "https://github.com/x/y/releases/download/v2.0.0/s.exe"}]}
    calls = []

    def opener(req, timeout=0):
        h = {k.lower(): v for k, v in req.header_items()}
        calls.append((req.full_url, h.get("authorization"), h.get("accept")))
        if req.full_url.endswith("/releases/latest"):
            if h.get("authorization") != "Bearer github_pat_app":
                raise urllib.error.HTTPError(req.full_url, 404, "Not Found", Message(), None)
            return _FakeResp(json.dumps(rel_json).encode())
        if req.full_url.endswith("/assets/42"):
            hdr = Message()
            hdr["Location"] = "https://objects.githubusercontent.com/signiert?x=1"
            raise urllib.error.HTTPError(req.full_url, 302, "Found", hdr, None)
        if "objects.githubusercontent.com" in req.full_url:
            return _FakeResp(body)
        raise AssertionError(req.full_url)
    rel = updater.latest("x/y", opener=opener)
    assert calls[0][1] == "Bearer github_pat_app" and rel.api_asset_url.endswith("/assets/42")
    out = updater.download(rel, tmp_path / "dl", opener=opener)
    assert out.read_bytes() == body
    api_call = next(c for c in calls if c[0].endswith("/assets/42"))
    store_call = next(c for c in calls if "objects.githubusercontent" in c[0])
    assert api_call[1] == "Bearer github_pat_app" and api_call[2] == "application/octet-stream"
    assert store_call[1] is None                                           # Token nicht an den Speicher
    with pytest.raises(updater.UpdateError, match="Privates Repo"):
        updater.latest("x/y", opener=opener, tok="")

    def denied(req, timeout=0):
        raise urllib.error.HTTPError(req.full_url, 401, "Bad credentials", Message(), None)
    with pytest.raises(updater.UpdateError, match="lehnt den Token ab"):
        updater.latest("x/y", opener=denied)


def test_gui_update_token_and_build_embeds_token(tmp_path, monkeypatch, capsys):
    app = _qt()
    from PySide6.QtWidgets import QInputDialog, QMessageBox
    from app import secret, updater
    from app.gui.main import MainWindow
    from app.settings import Settings
    monkeypatch.setenv("RS_DATA_DIR", str(tmp_path / "data"))
    monkeypatch.delenv("RS_GITHUB_TOKEN", raising=False)
    w = MainWindow(use_ocr=False)
    assert "Hilfe › Update-Zugang (GitHub-Token)…" in _menu_paths(w)
    rel = updater.Release(tag="v2.0.0", version=(2, 0, 0), name="", notes="", url="", asset_url="", size=1)
    monkeypatch.setattr(updater, "latest", lambda repo, timeout=15, opener=None, tok=None: rel)
    monkeypatch.setattr(QInputDialog, "getText", staticmethod(lambda *a, **k: ("github_pat_123", True)))
    assert w.set_update_token() is True
    raw = Settings.load().update_token
    assert raw and "github_pat_123" not in raw and secret.unprotect(raw) == "github_pat_123"
    assert "neuestes Release v2.0.0" in w.log.toPlainText()
    monkeypatch.setattr(updater, "latest", lambda repo, timeout=15, opener=None, tok=None: (_ for _ in ()).throw(
        updater.UpdateError("GitHub lehnt den Token ab")))
    monkeypatch.setattr(QMessageBox, "question", lambda *a, **k: QMessageBox.StandardButton.No)
    assert w.set_update_token("falsch") is False and secret.unprotect(Settings.load().update_token) == "github_pat_123"
    assert w.set_update_token("", test=False) is True and Settings.load().update_token == ""
    w.close()
    # Bauen: Token aus RS_UPDATE_TOKEN ins Programm
    bauen = _bauen_module(monkeypatch, tmp_path)
    monkeypatch.setenv("RS_UPDATE_TOKEN", "github_pat_ci")
    assert bauen.main(["pyinstaller"]) == 0
    tok = (tmp_path / "prog" / "update_token.txt").read_text(encoding="utf-8")
    assert "github_pat_ci" in tok and "Achtung" in tok and "HINWEIS: Update-Token" in capsys.readouterr().out
    wf = (Path(__file__).parent.parent / ".github" / "workflows" / "release.yml").read_text(encoding="utf-8")
    assert "secrets.RS_UPDATE_TOKEN" in wf



def test_paid_stamp_searches_from_top_left_to_right(tmp_path):
    """Issue 2026.12.20: Stempel moeglichst oben; Suche von oben nach unten, je Zeile von links nach rechts."""
    import pymupdf
    from app.pdf import stamp
    doc = pymupdf.open()
    page = doc.new_page()                                               # leer: ganz oben links
    r = stamp.apply(doc, "2026.12.24")
    assert r.rect.y0 <= 40 and r.rect.x0 <= 40 and r.where == "freie Stelle oben links"
    doc = pymupdf.open()
    page = doc.new_page()
    page.insert_text((30, 50), "Firma Muster AG, Bahnhofstrasse 1", fontsize=11)   # oben links belegt
    r = stamp.apply(doc, "2026.12.24")
    assert r.rect.y0 < 60 and r.rect.x0 > 200                           # gleiche Hoehe, weiter rechts
    doc = pymupdf.open()
    page = doc.new_page()
    for y in range(40, 300, 14):                                        # ganze obere Haelfte voll Text
        page.insert_text((20, y), "Zeile " * 20, fontsize=11)
    r = stamp.apply(doc, "2026.12.24")
    assert r.free and r.rect.y0 > 290                                   # erste freie Stelle darunter
    assert all(not r.rect.intersects(pymupdf.Rect(w[:4])) for w in doc[0].get_text("words")
               if w[4].startswith("Zeile"))


def test_filed_docs_leave_list_and_stay_away_after_restart(tmp_path, monkeypatch):
    """Issue 2026.12.20: abgelegte Dokumente blieben in der Liste (u. a. aus einer gespeicherten Liste, in der sie
    noch standen)."""
    import json
    app = _qt()
    from app.gui.main import MainWindow
    abl, src = _session_setup(tmp_path, monkeypatch)
    w = MainWindow(profile="P", use_ocr=False)
    w.session.input_dir = src
    w.run(wait=True)
    n0 = len(w.session.docs)
    w.session.set_checked(0, True)
    w.session.set_checked(1, True)
    w.file_checked()
    assert len(w.session.docs) == n0 - 2 and not any(d.filed for d in w.session.docs)
    state = json.loads(w.session.state_path().read_text(encoding="utf-8"))
    assert len(state["dokumente"]) == n0 - 2                      # gleich gespeichert, nicht erst beim Schliessen
    # Haken aus: bleiben, mit Hinweis; Haken wieder an: sofort weg
    w.chk_hide_filed.setChecked(False)
    k = next(i for i, d in enumerate(w.session.docs) if not d.filed)
    w.session.set_checked(k, True)
    w.file_checked()
    assert any(d.filed for d in w.session.docs) and "«Abgelegte ausblenden»" in w.log.toPlainText()
    w.chk_hide_filed.setChecked(True)
    assert not any(d.filed for d in w.session.docs)
    w._closing_asked = True
    w.close()


def test_gitattributes_pins_line_endings():
    root = Path(__file__).parent.parent
    ga = (root / ".gitattributes").read_text(encoding="utf-8")
    for rule in ("*.ps1 text eol=crlf", "*.bat text eol=crlf", "*.iss text eol=crlf", "*.py   text eol=lf",
                 "*.ico binary"):
        assert rule in ga


def test_rotation_from_text_layer_and_unsure_osd(tmp_path, monkeypatch):
    """Scans, die der Scanner schon mit Textebene liefert, wurden nicht gedreht (Lage-Erkennung nur bei Seiten
    ohne Text). Jetzt: Schreibrichtung der Textebene; unsichere OSD wird nachgeprueft statt verworfen."""
    import pymupdf
    from app.pdf import ocr
    from app.pdf.reader import read_pdf, text_rotation
    from app.settings import Settings
    monkeypatch.setenv("RS_DATA_DIR", str(tmp_path / "data"))
    line = "Rechnung Nummer 2026-123 Swisscom Schweiz AG Total CHF 89.00"
    for r, want in ((0, 0), (90, 90), (180, 180), (270, 270)):
        doc = pymupdf.open()
        p = doc.new_page()
        for k in range(4):
            p.insert_text((300, 200 + 30 * k) if r in (0, 180) else (200 + 30 * k, 400), line, fontsize=10,
                          rotate=r)
        assert text_rotation(p) == want, r
        doc.save(str(tmp_path / f"t{r}.pdf"))
        st = Settings.load()
        assert read_pdf(tmp_path / f"t{r}.pdf", st, use_ocr=False)[0].rotate == want
    doc = pymupdf.open()                                           # aufrechter Text, Seite aber mit /Rotate 90
    p = doc.new_page()
    for k in range(3):
        p.insert_text((60, 80 + 20 * k), line, fontsize=10)
    p.set_rotation(90)
    assert text_rotation(p) == 270                                  # 90 + 270 = wieder aufrecht
    st.ocr_drehen = False
    assert read_pdf(tmp_path / "t90.pdf", st, use_ocr=False)[0].rotate == 0
    # unsichere OSD (Sicherheit 0.5): nur drehen, wenn die gedrehte Seite deutlich besser lesbar ist
    import pytesseract
    st = Settings.load()
    st.tesseract_cmd = "tesseract"
    monkeypatch.setattr(pytesseract, "image_to_osd", lambda *a, **k: {"rotate": 90, "orientation_conf": 0.5})
    monkeypatch.setattr(ocr, "_reads_better", lambda img, rot, s: True)
    assert ocr.detect_rotation(object(), st) == 90
    monkeypatch.setattr(ocr, "_reads_better", lambda img, rot, s: False)
    assert ocr.detect_rotation(object(), st) == 0
    monkeypatch.setattr(pytesseract, "image_to_osd", lambda *a, **k: {"rotate": 180, "orientation_conf": 0.1})
    monkeypatch.setattr(ocr, "_reads_better", lambda img, rot, s: True)
    assert ocr.detect_rotation(object(), st) == 180                 # sehr unsicher, aber nachgeprueft
    monkeypatch.setattr(ocr, "_reads_better", lambda img, rot, s: False)
    assert ocr.detect_rotation(object(), st) == 0

    def no_osd(*a, **k):
        raise RuntimeError("Too few characters. Skipping this page")
    monkeypatch.setattr(pytesseract, "image_to_osd", no_osd)          # z. B. blasser Kassenzettel
    asked = []
    monkeypatch.setattr(ocr, "_reads_better", lambda img, rot, s: asked.append(rot) or True)
    assert ocr.detect_rotation(object(), st) == 180 and asked == [180]
    monkeypatch.setattr(ocr, "_reads_better", lambda img, rot, s: False)
    assert ocr.detect_rotation(object(), st) == 0


@pytest.mark.skipif(not _osd_ok(), reason="Tesseract mit OSD (osd.traineddata) fehlt")
def test_upside_down_scan_with_scanner_text_layer_is_turned_and_read(tmp_path, monkeypatch):
    """Kassenzettel kopfueber gescannt, der Scanner hat eine (waagrechte, unbrauchbare) Textebene darueber gelegt:
    die Lage wird am Bild geprueft und die Seite aufrecht selbst gelesen. Aufrechte Scans mit Textebene behalten
    ihren Text."""
    import io
    import shutil
    import pymupdf
    from PIL import Image
    from app.pdf.reader import is_scan, read_pdf
    from app.settings import Settings
    monkeypatch.setenv("RS_DATA_DIR", str(tmp_path / "data"))

    def make(path, angle, layer):
        _rotated_scan(tmp_path / "img.pdf", 0)
        src = pymupdf.open(str(tmp_path / "img.pdf"))
        im = Image.open(io.BytesIO(src[0].get_pixmap(dpi=200).tobytes("png"))).rotate(angle)
        out = pymupdf.open()
        sp = out.new_page(width=src[0].rect.width, height=src[0].rect.height)
        b = io.BytesIO()
        im.save(b, "PNG")
        sp.insert_image(sp.rect, stream=b.getvalue())
        for k in range(12):
            sp.insert_text((40, 60 + 14 * k), layer, fontsize=7, render_mode=3)   # unsichtbar, wie Scanner-OCR
        out.save(str(path))
    st = Settings.load()
    st.tesseract_cmd = Settings().tesseract_cmd or shutil.which("tesseract")
    make(tmp_path / "down.pdf", 180, "l x 2.60 seqosebeyT shymS lnT")
    doc = pymupdf.open(str(tmp_path / "down.pdf"))
    assert is_scan(doc[0])
    p = read_pdf(tmp_path / "down.pdf", st)[0]
    assert p.rotate == 180 and p.method == "ocr" and "Rechnungsnummer" in p.text
    make(tmp_path / "up.pdf", 0, "SBB AG Rechnung Rechnungsnummer 2026-001 Total CHF 190.00")
    p = read_pdf(tmp_path / "up.pdf", st)[0]
    assert p.rotate == 0 and p.method == "text" and "SBB AG Rechnung" in p.text


def test_manual_rotate_page_and_document_with_undo(tmp_path, monkeypatch):
    import pymupdf
    from app.session import Session
    abl, src = _session_setup(tmp_path, monkeypatch)
    s = Session(profile="P", use_ocr=False)
    s.analyze(s.collect(src))
    i = 0
    d = s.docs[i]
    f, no = d.pages[0]
    with pymupdf.open(str(s.local_path(f))) as doc:
        w0, h0 = doc[no - 1].rect.width, doc[no - 1].rect.height
    s._words[(f, no)] = [__import__("app.pdf.tables", fromlist=["Word"]).Word(10, 20, 60, 30, "Rechnung")]
    msgs = s.rotate(i, 90, 0)
    assert "um 90° gedreht" in msgs[0] and s.rotations(f) == {no: 90}
    with pymupdf.open(str(s.local_path(f))) as doc:
        assert doc[no - 1].rotation == 90 and abs(doc[no - 1].rect.width - h0) < 1
    wd = s._words[(f, no)][0]
    assert (wd.x0, wd.y0, wd.x1, wd.y1) == (h0 - 30, 10, h0 - 20, 60)  # Wort mitgedreht
    s.rotate(i, 270, 0)                                              # wieder zurueck
    assert s.rotations(f) == {} and s._words[(f, no)][0].x0 == 10
    s.rotate(i, 180, None)                                           # ganzes Dokument
    assert all(s.rotations(pf).get(n) == 180 for pf, n in d.pages)
    s.undo()
    assert s.rotations(f) == {} and abs(s._words[(f, no)][0].y0 - 20) < 0.01
    s.rotate(i, 90, 0)
    s.set_checked(i, True)
    s.file()
    with pymupdf.open(str(s.docs[i].path)) as out:                 # gedreht abgelegt, Original unveraendert
        assert out[0].rotation == 90
    with pymupdf.open(str(next((src / "_Archiv").rglob(f.name)))) as orig:
        assert orig[no - 1].rotation == 0
    with pytest.raises(ValueError):
        s.rotate(i, 90, 0)                                           # abgelegt: nicht mehr


def test_gui_rotate_buttons(tmp_path, monkeypatch):
    app = _qt()
    from app.gui.main import MainWindow
    abl, src = _session_setup(tmp_path, monkeypatch)
    w = MainWindow(profile="P", use_ocr=False)
    w.session.input_dir = src
    w.run(wait=True)
    w.table.selectRow(0)
    w.show_doc(0)
    f, no = w.session.docs[0].pages[0]
    w.btn_rot_r.click()
    assert w.session.rotations(f) == {no: 90} and "gedreht" in w.log.toPlainText()
    w.btn_rot_l.click()
    assert w.session.rotations(f) == {}
    assert w.btn_rot_l.toolTip().startswith("Angezeigte Seite 90° nach links")
    w._closing_asked = True
    w.close()


def test_ki_ask_default_models_and_ratings_saved_automatically(tmp_path, monkeypatch):
    """KI fragen: Standard-Modelle (Einstellung); Bewertungen werden beim Uebernehmen und Schliessen gespeichert -
    beim Uebernehmen gegen die uebernommenen Werte."""
    app = _qt()
    import time
    from PySide6.QtCore import Qt
    from app.gui.main import MainWindow
    from app.llm import ratings
    from app.settings import Settings
    abl, src = _session_setup(tmp_path, monkeypatch)
    srv = _FakeOllama(lambda req: {"dokumenttyp": "Rechnung", "ersteller": "SBB" if "3.5" in req["model"] else "Swisscom",
                                   "leistung": "", "kategorie": "ÖV", "nummer": "", "datum": "", "betrag": "",
                                   "sicherheit": 0.7}, models=("qwen2.5:7b", "qwen3.5:9b", "gemma3:4b"))
    try:
        _ki_settings(srv.url, vision="")
        w = MainWindow(profile="P", use_ocr=False)
        assert "KI › KI fragen: Standard-Modelle…" in _menu_paths(w)
        assert w.choose_ki_default_models(["qwen3.5:9b", "gemma3:4b"]) == ["qwen3.5:9b", "gemma3:4b"]
        assert Settings.load().ki_fragen_standard == ["qwen3.5:9b", "gemma3:4b"]
        w.session.input_dir = src
        w.run(wait=True)
        w.table.selectRow(1)
        w.show_doc(1)
        dlg = w._make_compare_dialog(1)
        dlg.wait_models()
        assert sorted(dlg.chosen()) == ["gemma3:4b", "qwen3.5:9b"]          # Standard angekreuzt
        dlg._check_all(False)
        dlg.models.item(0).setCheckState(Qt.CheckState.Checked)
        assert dlg.remember_default() == [dlg.models.item(0).data(Qt.ItemDataRole.UserRole)]
        assert Settings.load().ki_fragen_standard == dlg.chosen()
        dlg._check_all(True)

        def run(d):
            d.start()
            end = time.time() + 15
            while time.time() < end and d.worker.isRunning():
                app.processEvents()
                time.sleep(0.05)
            app.processEvents()
        run(dlg)
        assert ratings.load() == []
        dlg.reject()                                                       # Schliessen: gespeichert
        assert len(ratings.load()) == 3
        dlg2 = w._make_compare_dialog(1)
        dlg2.wait_models()
        dlg2._check_all(True)
        run(dlg2)
        col = next(k + 1 for k, (name, tm, im) in enumerate(dlg2.jobs) if "3.5" in tm)
        dlg2.pick("Lieferant", col)                                       # 'SBB' uebernehmen
        dlg2.apply()
        rs = ratings.load()
        assert len(rs) == 6
        last = {e["modell"]: e for e in rs if e["lauf"] == dlg2.run_id}
        assert last["qwen3.5:9b"]["felder"]["Lieferant"] == "gleich"      # gegen den uebernommenen Wert
        assert last["qwen2.5:7b"]["felder"]["Lieferant"] == "anders"
        w.close()
    finally:
        srv.close()


def test_choose_place_is_learned_per_supplier_and_type(tmp_path, monkeypatch):
    """Ablageort von Hand waehlen: wird fuer Lieferant/Typ gelernt (lieferanten.json 'ablage', relativ zur Ablage),
    gilt sofort fuer gleiche Dokumente, wird beim Ablegen benutzt; entfernen und Strg+Z gehen."""
    import json
    from app.session import Session
    from app.settings import data_dir
    from app import shared
    abl, src = _session_setup(tmp_path, monkeypatch)
    (abl / "SBB" / "Abos" / "Halbtax").mkdir(parents=True)
    s = Session(use_ocr=False)
    s.analyze(s.collect(src))
    typ = s.docs[1].values["Typ"]
    assert typ and s.place_for(s.docs[1].values) == ""
    msg = s.set_place(1, str(abl / "SBB" / "Abos" / "Halbtax"))
    assert "gelernt" in msg and any("Ablageort" in m for m in s.learned)
    raw = json.loads((data_dir() / "lieferanten.json").read_text(encoding="utf-8"))
    key = next(k for k, v in raw.items() if isinstance(v, dict) and "ablage" in v)
    assert raw[key]["ablage"] == {typ: "SBB\\Abos\\Halbtax"}                 # relativ: gilt auch bei anderen
    for d in s.docs:                                                        # alle SBB-Rechnungen
        assert s.target_text(d).startswith(str(abl / "SBB" / "Abos" / "Halbtax")), s.target_text(d)
    assert any(k.startswith(f"lieferant|{key}|ablage") for k in shared.flatten())   # wird mit geteilt
    s.set_value(2, "Typ", "Mahnung")                                       # anderer Typ: normal
    assert s.target_text(s.docs[2]).startswith(str(abl / "SBB")) and "Abos" not in s.target_text(s.docs[2])
    s.undo()
    s.undo()
    assert s.place_for(s.docs[1].values) == "" and "Abos" not in s.target_text(s.docs[1])
    other = tmp_path / "Anderswo"
    other.mkdir()
    s.set_place(1, str(other))                                             # ausserhalb der Ablage: absolut
    assert s.place_for(s.docs[1].values) == str(other)
    assert s.target_text(s.docs[1]) == str(other / s.docs[1].target.filename)
    s.docs[1].checked = True
    msgs = s.file()
    assert s.docs[1].status == "abgelegt" and Path(s.docs[1].path).parent == other, msgs
    s.set_place(0, "")
    assert s.place_for(s.docs[0].values) == ""
    import pytest
    with pytest.raises(ValueError):
        s.set_place(0, str(abl))                                           # die Ablage selbst
    s.set_value(0, "Lieferant", "")
    with pytest.raises(ValueError):
        s.set_place(0, str(other))


def test_gui_place_button_and_hw_info_for_google(tmp_path, monkeypatch):
    app = _qt()
    from app import hwinfo
    from app.gui.main import MainWindow
    abl, src = _session_setup(tmp_path, monkeypatch)
    (abl / "SBB" / "Bahn").mkdir()
    w = MainWindow(profile="P", use_ocr=False)
    w.session.input_dir = src
    w.run(wait=True)
    w.table.selectRow(1)
    w.show_doc(1)
    def acts(kind):
        return {a.text(): a for a in w.place_menu(kind).actions() if a.text()}
    assert "aendern:ablage" in w.lbl_target.text()
    assert not acts("ablage")["Gelernten Ort entfernen (wieder nach Vorlage)"].isEnabled()
    assert "gelernt" in w.choose_place(str(abl / "SBB" / "Bahn"))
    assert "[gelernt: SBB / " in w.lbl_target.text()
    assert acts("ablage")["Gelernten Ort entfernen (wieder nach Vorlage)"].isEnabled()
    assert w.choose_place("").startswith("Gelernter Ablageort")
    assert not acts("ablage")["Gelernten Ort entfernen (wieder nach Vorlage)"].isEnabled()
    # nur fuer dieses Dokument, Steuerordner, zweiter Ort gelernt - alles ueber ✎
    from PySide6.QtWidgets import QFileDialog
    own = tmp_path / "Eigen"
    own.mkdir()
    monkeypatch.setattr(QFileDialog, "getExistingDirectory", lambda *a, **k: str(own))
    acts("ablage")["Anderen Ordner – nur für dieses Dokument…"].trigger()
    assert "[nur dieses Dokument]" in w.lbl_target.text() and str(own) in w.lbl_target.text()
    acts("ablage")["Eigenen Ort dieses Dokuments entfernen"].trigger()
    assert "[nur dieses Dokument]" not in w.lbl_target.text()
    w.session.set_value(1, "Steuer", "ja")
    w._show_target(w.session.docs[1])
    assert "aendern:steuer" in w.lbl_target.text()
    assert not acts("steuer")["Zurück auf den Steuerordner des Profils"].isEnabled()
    acts("steuer")["Anderen Ordner für dieses Dokument…"].trigger()
    assert w.session.docs[1].tax_dir_override == str(own)
    k = next(t for t in acts("kopie") if t.startswith("Ordner wählen – merken für SBB"))
    acts("kopie")[k].trigger()
    assert "+ Zweiter Ort: " + str(own) in w.lbl_target.text() and "[gelernt: SBB" in w.lbl_target.text()
    acts("kopie")["Keine Kopie (dieses Dokument)"].trigger()
    assert "Zweiter Ort hinzufügen" in w.lbl_target.text()
    # PC-Ausstattung: echte Abfrage laeuft ohne Fehler; Fenster mit festen Werten
    real = hwinfo.collect(w.session.settings)
    assert real.os and real.cpu and "Betriebssystem" in hwinfo.summary(real)
    fake = hwinfo.HwInfo(os="Windows 11 Pro 24H2", cpu="AMD Ryzen 7 7700", cores=8, threads=16, ram_gb=32.0,
                         ram_free_gb=20.0, gpus=[hwinfo.Gpu("NVIDIA GeForce RTX 4060", 8.0),
                                                 hwinfo.Gpu("AMD Radeon(TM) Graphics", None, True)],
                         disk_free_gb=300.0, ollama="Ollama 0.13.0", models=["qwen3.5:4b"])
    monkeypatch.setattr(hwinfo, "collect", lambda st=None: fake)
    assert "PC-Ausstattung für KI (Modelle bei Google finden)…" in " ".join(_menu_paths(w))
    opened = []
    from PySide6.QtGui import QDesktopServices
    monkeypatch.setattr(QDesktopServices, "openUrl", lambda u: opened.append(u.toString()))
    dlg = w.hw_info(show=False)
    text = dlg.prompt.toPlainText()
    for part in ("RTX 4060 (8 GB VRAM)", "32 GB RAM", "8 Kerne/16 Threads", "genau 8", "2 schnelle",
                 "2 schnelle und gute", "2 langsamere aber bessere", "nur auf Qualität", "ollama pull",
                 "qwen3.5:4b"):
        assert part in text, part
    assert "Onboard" in dlg.summary.toPlainText()
    dlg.open_google()
    assert opened and opened[0].startswith("https://www.google.com/search?udm=50&q=")
    dlg.copy("x")
    dlg.close()
    w.close()


def test_update_channel_release_or_release_candidate(tmp_path, monkeypatch):
    """Update-Kanal: 'release' nur stabile Versionen (GitHub latest), 'rc' auch Release Candidates."""
    import json
    from app import updater
    assert updater.version_key("1.2.2-rc1") < updater.version_key("v1.2.2-rc2") < updater.version_key("v1.2.2") \
        < updater.version_key("1.2.3-rc1")
    assert updater.is_newer("v1.2.2", "1.2.2-rc1 (2026-12-21)") and not updater.is_newer("v1.2.2-rc1", "1.2.2")
    assert updater.is_newer("v1.2.2-rc1", "1.2.1 (2026-12-21)") and updater.is_rc("v1.2.2-RC1")
    assert not updater.is_rc("v1.2.2")

    def rel(tag, pre, asset=True, draft=False):
        return {"tag_name": tag, "prerelease": pre, "draft": draft, "html_url": "u", "body": "",
                "assets": [{"name": updater.ASSET, "size": 3, "browser_download_url": "d"}] if asset else []}
    data = [rel("v1.2.1", False), rel("v1.2.2-rc1", True), rel("v1.2.3-rc1", True, asset=False),
            rel("v1.3.0-rc1", True, draft=True)]
    seen = []

    def opener(req, timeout=0):
        seen.append(req.full_url)
        return _FakeResp(json.dumps(data if "releases?" in req.full_url else data[0]).encode())
    r = updater.latest("ZurigoX/rechnungs-sortierer", opener=opener, tok="", channel="rc")
    assert seen[-1].endswith("/releases?per_page=30") and r.tag == "v1.2.2-rc1" and r.prerelease
    r = updater.latest("ZurigoX/rechnungs-sortierer", opener=opener, tok="")
    assert seen[-1].endswith("/releases/latest") and r.tag == "v1.2.1" and not r.prerelease
    data.append(rel("v1.2.2", False))                                     # endgueltige schlaegt ihren RC
    assert updater.latest("x/y", opener=opener, tok="", channel="rc").tag == "v1.2.2"
    # Menue
    app = _qt()
    from app.gui.main import MainWindow
    from app.settings import Settings
    monkeypatch.setenv("RS_DATA_DIR", str(tmp_path / "data"))
    w = MainWindow(use_ocr=False)
    assert any("Update-Kanal" in p for p in _menu_paths(w))
    assert w.update_channel_actions["release"].isChecked()
    w.set_update_channel("rc")
    assert Settings.load().update_kanal == "rc" and w.update_channel_actions["rc"].isChecked()
    got = []
    monkeypatch.setattr(updater, "latest", lambda repo, **k: got.append(k.get("channel")) or updater.Release(
        "v9.0.0-rc1", (9, 0, 0), "n", "", "u", "d", 1, prerelease=True))
    monkeypatch.setattr(w, "offer_update", lambda r: None)
    w.check_update(wait=True)
    assert got == ["rc"] and "(RC)" in w.act_update_tb.text()
    w.set_update_channel("release")
    assert Settings.load().update_kanal == "release"
    w.close()


def test_places_per_document_tax_and_learned_second_place(tmp_path, monkeypatch):
    """✎ je Zielzeile: Ablage nur fuer ein Dokument (nichts gelernt), Steuerordner nur fuer ein Dokument (nie
    gelernt), zweiter Ort gelernt je Lieferant/Typ (nicht geteilt), 'keine Kopie' nur fuers Dokument; Strg+Z;
    bleibt nach Neustart (gespeicherte Liste); wird beim Ablegen benutzt."""
    import json
    from app import shared
    from app.session import Session
    from app.settings import data_dir
    abl, src = _session_setup(tmp_path, monkeypatch)
    s = Session(use_ocr=False)
    s.analyze(s.collect(src))
    own, tax, second = tmp_path / "Nur hier", tmp_path / "Steuer anders", tmp_path / "Buchhaltung"
    for f in (own, tax, second):
        f.mkdir()
    # Ablage nur fuer Dokument 1
    assert "nur für" in s.set_doc_place(1, str(own))
    assert s.place_source(s.docs[1]) == "dokument" and s.target_text(s.docs[1]).startswith(str(own))
    assert not s.target_text(s.docs[2]).startswith(str(own))              # andere: unveraendert
    assert "ablage" not in json.dumps(json.loads((data_dir() / "lieferanten.json").read_text(encoding="utf-8")))
    s.undo()
    assert s.docs[1].place_dir == "" and not s.target_text(s.docs[1]).startswith(str(own))
    s.set_doc_place(1, str(own))
    # Steuerordner nur fuer dieses Dokument
    s.set_value(1, "Steuer", "ja")
    assert "Steuerordner nur für" in s.set_doc_tax_dir(1, str(tax)) and s.tax_dir(s.docs[1]) == tax
    assert s.set_doc_tax_dir(1, "").startswith("Steuerordner wieder") and s.tax_dir(s.docs[1]) != tax
    s.set_doc_tax_dir(1, str(tax))
    # zweiter Ort gelernt fuer SBB / Typ -> gilt fuer alle SBB-Dokumente dieses Typs
    assert "Zweiter Ort für" in s.set_copy_learned(2, str(second))
    for d in s.docs:
        assert s.copy_dir_for(d) == str(second) and s.copy_source(d) == "gelernt"
    assert not any("|kopie" in k for k in shared.flatten())               # voller Pfad: nicht teilen
    s.set_copy_dir(0, "")                                                  # keine Kopie nur hier
    assert s.copy_dir_for(s.docs[0]) == "" and s.copy_dir_for(s.docs[2]) == str(second)
    # ablegen: Dokument 1 -> eigener Ort, Steuer anders, Kopie am gelernten Ort
    s.docs[1].checked = True
    msgs = s.file()
    d = s.docs[1]
    assert d.status == "abgelegt", msgs
    assert Path(d.path).parent == own and Path(d.tax_path).parent == tax and Path(d.copy_path).parent == second
    assert "Gelernter Zweiter Ort" in s.set_copy_learned(2, "")
    assert s.copy_dir_for(s.docs[2]) == ""


def test_session_state_keeps_own_places_after_restart(tmp_path, monkeypatch):
    from app.session import Session
    abl, src = _session_setup(tmp_path, monkeypatch)
    s = Session(profile="P", use_ocr=False)
    s.input_dir = src
    s.analyze(s.collect(src))
    own = tmp_path / "Eigen"
    own.mkdir()
    s.set_doc_place(1, str(own))
    s.set_value(1, "Steuer", "ja")
    s.set_doc_tax_dir(1, str(tmp_path / "St"))
    s.set_copy_dir(2, "")
    s.save_state()
    s2 = Session(profile="P", use_ocr=False)
    s2.input_dir = src
    rest = s2.restore_state()
    assert rest == [] and len(s2.docs) == 3
    assert s2.docs[1].place_dir == str(own) and s2.docs[1].tax_dir_override == str(tmp_path / "St")
    assert s2.docs[2].copy_off and s2.target_text(s2.docs[1]).startswith(str(own))


def test_logs_are_kept_small(tmp_path, monkeypatch):
    import os
    import time
    from datetime import datetime
    from app import logs
    from app.settings import Settings, data_dir
    from app.storage.writer import PROTOCOL_COLUMNS, protocols_dir
    monkeypatch.setenv("RS_DATA_DIR", str(tmp_path / "data"))
    base = data_dir()
    base.mkdir(parents=True, exist_ok=True)
    st = Settings.load()
    assert logs.limits(st) == (5, 3, 30, 3)
    # fehler.log: ab 1 MB gewechselt, 3 alte bleiben
    f = base / "fehler.log"
    for k in range(6):
        logs.append(f, "x" * 700_000 + "\n", max_mb=1, keep=3)
    names = sorted(p.name for p in base.glob("fehler.log*"))
    assert names == ["fehler.log", "fehler.log.1", "fehler.log.2", "fehler.log.3"]
    assert all(p.stat().st_size <= 1024 * 1024 for p in base.glob("fehler.log*"))
    # alte gewechselte Dateien nach 30 Tagen weg, die aktuelle bleibt
    old = time.time() - 40 * 86400
    os.utime(base / "fehler.log.3", (old, old))
    (base / "debug.log.2").write_text("alt")
    os.utime(base / "debug.log.2", (old, old))
    os.utime(f, (old, old))
    # Ablage-Protokolle: alte je Jahr zusammenfuehren, neue bleiben, Duplikat-Erkennung bleibt
    import csv
    pd = protocols_dir()

    def prot(name, src):
        with open(pd / name, "w", encoding="utf-8-sig", newline="") as fh:
            w = csv.DictWriter(fh, fieldnames=PROTOCOL_COLUMNS, delimiter=";")
            w.writeheader()
            w.writerow({"Zeit": "x", "Aktion": "abgelegt", "Quelle": src, "Quelle SHA256": "sha-" + src,
                        "Seiten": "1-1", "Ziel": "Z\\" + src, "Ziel SHA256": "t"})
    prot("ablage_20250105_101010_000001.csv", "a")
    prot("ablage_20250610_101010_000001.csv", "b")
    prot("ablage_20240301_101010_000001.csv", "c")
    prot("ablage_20261201_101010_000001.csv", "neu")
    from app.storage.writer import Writer
    before = Writer._already_filed()
    res = logs.cleanup(st, now=datetime(2026, 12, 21).timestamp())
    assert res["geloescht"] == 2 and res["zusammengefuehrt"] == 3
    assert sorted(p.name for p in pd.glob("*.csv")) == ["ablage_2024.csv", "ablage_2025.csv",
                                                       "ablage_20261201_101010_000001.csv"]
    assert f.exists() and not (base / "fehler.log.3").exists() and not (base / "debug.log.2").exists()
    assert Writer._already_filed() == before                                   # nichts verloren
    prot("ablage_20250901_101010_000001.csv", "d")                             # spaeter: anhaengen
    logs.cleanup(st, now=datetime(2026, 12, 21).timestamp())
    with open(pd / "ablage_2025.csv", encoding="utf-8-sig") as fh:
        assert [r["Quelle"] for r in csv.DictReader(fh, delimiter=";")] == ["a", "b", "d"]
    # rs --rueckgaengig letzte nimmt nie eine Jahresdatei
    from app.logs import STAMPED
    assert not STAMPED.match("ablage_2025.csv") and STAMPED.match("ablage_20261201_101010_000001.csv")
    assert "Ablage-Protokolle" in logs.text(st)
    # Oberflaeche: Log-Fenster begrenzt, Hilfe > Protokolle, einmal am Tag automatisch
    app = _qt()
    from app.gui.main import MainWindow
    w = MainWindow(use_ocr=False)
    assert w.log.maximumBlockCount() == logs.LOG_LINES == 5000
    assert any("Protokolle (Grösse, aufräumen)" in p for p in _menu_paths(w))
    dlg = w.show_logs(show=False)
    assert "debug.log" in dlg.label.text()
    assert isinstance(dlg.clean(), dict) and "Protokolle aufgeräumt" in w.log.toPlainText()
    t = w.auto_cleanup_logs(wait=True)
    assert t is not None and Settings.load().protokoll_letzte_pflege
    assert w.auto_cleanup_logs() is None                                      # heute schon
    dlg.close()
    w.close()


def test_ki_dialog_opens_at_once_and_remembers_capabilities(tmp_path, monkeypatch):
    """KI fragen: Fenster sofort da (Modelle im Hintergrund), Faehigkeiten je Modell+Digest gemerkt, localhost ->
    127.0.0.1 (Windows: IPv6-Umweg ~2 s je Verbindung), Haenger-Waechter zeichnet lange Haenger mehrfach auf."""
    import json
    import time
    app = _qt()
    from PySide6.QtCore import Qt
    from app.gui.ki_compare import KiCompareDialog
    from app.llm import ollama
    from app.session import Session
    from app.settings import Settings, data_dir, ipv4_localhost
    monkeypatch.setenv("RS_DATA_DIR", str(tmp_path / "data"))
    assert Settings().ollama_url == "http://127.0.0.1:11434"
    assert ipv4_localhost("http://localhost:11434") == "http://127.0.0.1:11434"
    assert ipv4_localhost("http://LocalHost/") == "http://127.0.0.1/"
    assert ipv4_localhost("http://192.168.1.5:11434") == "http://192.168.1.5:11434"
    assert ipv4_localhost("http://localhost.firma.ch:11434") == "http://localhost.firma.ch:11434"
    data_dir().mkdir(parents=True, exist_ok=True)
    Settings.path().write_text(json.dumps({"ollama_url": "http://localhost:11434"}), encoding="utf-8")
    assert Settings.load().ollama_url == "http://127.0.0.1:11434"          # alte Einstellung umgestellt
    srv = _FakeOllama({}, models=("qwen2.5:7b", "qwen3.5:9b", "nomic-embed:latest"))
    try:
        st = _ki_settings(srv.url, vision="")
        st.ki_fragen_standard = ["qwen3.5:9b"]
        st.save()
        names = ollama.list_models(st)
        caps = ollama.cached_capabilities(st, names)
        assert caps["qwen3.5:9b"] == {"completion", "vision"} and len(srv.shows) == 3
        assert set(ollama.cached_capabilities(st, names)) == set(names) and len(srv.shows) == 3   # gemerkt
        srv.digest_suffix = "-neu"                                            # Modell neu geladen
        ollama.list_models(st)
        ollama.cached_capabilities(st, names)
        assert len(srv.shows) == 6
        assert (data_dir() / ollama.CAPS_FILE).exists()
        # Fenster: sofort da, auch wenn Ollama langsam antwortet
        (data_dir() / ollama.CAPS_FILE).unlink()
        srv.show_delay = 0.4
        src = tmp_path / "in"
        src.mkdir()
        _headline_pdf(src / "a.pdf")
        s = Session(use_ocr=False)
        s.analyze(s.collect(src))
        s.settings = Settings.load()
        t0 = time.time()
        dlg = KiCompareDialog(s, 0, autostart=False)
        assert time.time() - t0 < 0.5 and "geladen" in dlg.status.text() and not dlg.btn_start.isEnabled()
        assert dlg.wait_models() and dlg.btn_start.isEnabled()
        shown = [dlg.models.item(k).data(Qt.ItemDataRole.UserRole) for k in range(dlg.models.count())]
        assert shown == ["qwen2.5:7b", "qwen3.5:9b"] and dlg.chosen() == ["qwen3.5:9b"]   # Embedding nicht
        dlg.close()
    finally:
        srv.close()
    # Haenger-Waechter: lange Haenger mehrfach aufgezeichnet
    import threading
    from app.gui import hangwatch
    monkeypatch.setattr(hangwatch, "REPEAT", 0.3)
    monkeypatch.setattr(hangwatch, "situation", lambda samples, first=True: "--- Lage des PCs ---\nLast: test\n")
    w = hangwatch.HangWatch(limit=0.3, check_every=0.05).start()
    threading.Event().wait(1.3)
    text = hangwatch.log_path().read_text(encoding="utf-8")
    assert "(Aufzeichnung 2)" in text and text.count("Oberflaeche reagiert seit") <= hangwatch.MAX_DUMPS
    w.heartbeat()
    w.stop()


def test_amount_field_calculates():
    from decimal import Decimal
    from app.recognition.fields import calc_amount, is_formula
    cases = {"12.50+7.30": "19.80", "3*19.90": "59.70", "(100-20)/2": "40.00", "1'234.50 + 12,50": "1247.00",
             "10/3": "3.33", "2x3": "6.00", "2 × 3,5": "7.00", "100:4": "25.00", "-12.50+2": "-10.50",
             "1-2-3": "-4.00", "1,234.50-34.50": "1200.00", "-(5+5)": "-10.00"}
    for t, want in cases.items():
        assert is_formula(t), t
        assert calc_amount(t) == Decimal(want), (t, calc_amount(t))
    for t in ("56.45", "-5", "1'234.50", "12,50"):
        assert not is_formula(t), t
    for t in ("12+", "10/0", "(1+2", "abc+1", "1++", "2026.12.21+1"):
        assert calc_amount(t) is None, t


def test_amount_formula_in_session_and_batch_undo(tmp_path, monkeypatch):
    import pytest
    from app.session import Session
    abl, src = _session_setup(tmp_path, monkeypatch)
    s = Session(use_ocr=False)
    s.analyze(s.collect(src))
    s.set_value(0, "Betrag", "12.50 + 7.30")
    assert s.docs[0].values["Betrag"] == "19.80" and s.last_calc == "12.50 + 7.30 = 19.80"
    with pytest.raises(ValueError):
        s.set_value(0, "Betrag", "12+")
    assert s.docs[0].values["Betrag"] == "19.80"
    n = len(s.undo_stack)
    with s.batch("Typ für 3 Dokumente"):
        for i in range(3):
            s.set_value(i, "Typ", "Mahnung")
    assert len(s.undo_stack) == n + 1 and all(d.values["Typ"] == "Mahnung" for d in s.docs)
    s.undo()
    assert not any(d.values["Typ"] == "Mahnung" for d in s.docs)


def test_gui_multiselect_list_and_amount_calc(tmp_path, monkeypatch):
    app = _qt()
    from PySide6.QtWidgets import QAbstractItemView
    from app.gui.main import MainWindow
    abl, src = _session_setup(tmp_path, monkeypatch)
    w = MainWindow(profile="P", use_ocr=False)
    w.session.input_dir = src
    w.run(wait=True)
    assert w.table.selectionMode() == QAbstractItemView.SelectionMode.ExtendedSelection
    n = len(w.session.docs)
    assert n >= 3
    for i, amt in enumerate(("10.00", "20.50", "")):
        w.session.docs[i].values["Betrag"] = amt
    w.select_rows([0, 1, 2])
    assert w.selected_rows() == [0, 1, 2]
    total, missing = w.amount_sum([0, 1, 2])
    assert f"{total:.2f}" == "30.50" and missing == 1
    m = w._multi_menu([0, 1, 2])
    texts = [a.text() for a in m.actions()]
    assert texts[0].startswith("3 Dokumente markiert · Summe Beträge 30.50 (1 ohne Betrag)")
    assert any(t.startswith("Alle abhaken") for t in texts) and any(t.startswith("Zu einem Dokument") for t in texts)
    assert w.copy_amount_sum([0, 1, 2]) == "30.50"
    # Wert fuer alle - ein Schritt fuer Strg+Z
    assert w.set_value_rows([0, 1, 2], "Typ", "Mahnung") == 3
    assert all(w.session.docs[i].values["Typ"] == "Mahnung" for i in range(3))
    assert w.selected_rows() == [0, 1, 2]
    w.session.undo()
    assert not any(w.session.docs[i].values["Typ"] == "Mahnung" for i in range(3))
    assert w.check_rows([0, 2], True) == 2 and w.session.docs[0].checked and w.session.docs[2].checked
    assert w.check_rows([0, 2], False) == 2 and not w.session.docs[0].checked
    # nicht zusammenhaengend: Zusammenfuehren aus
    m = w._multi_menu([0, 2])
    assert not next(a for a in m.actions() if a.text().startswith("Zu einem Dokument")).isEnabled()
    # Betrag rechnen in der Maske
    w.table.selectRow(1)
    w.show_doc(1)
    w.inputs["Betrag"].setText("20.50*2-1")
    w._edited("Betrag")
    assert w.session.docs[1].values["Betrag"] == "40.00" and w.inputs["Betrag"].text() == "40.00"
    assert "Betrag gerechnet: 20.50*2-1 = 40.00" in w.log.toPlainText()
    w.inputs["Betrag"].setText("40+")
    w._edited("Betrag")
    assert w.session.docs[1].values["Betrag"] == "40.00" and w.inputs["Betrag"].text() == "40.00"
    # Strg + markieren: dazuzaehlen
    assert w._add_picked_amount(1, "7.30", "CHF 7.30") == "47.30"
    assert w.session.docs[1].values["Betrag"] == "47.30" and "Betrag" not in w.session.docs[1].picks
    # in der Liste rechnen (Spalte Betrag)
    idx = w.model.index(0, 7)
    assert w.model.setData(idx, "5+5")
    assert w.session.docs[0].values["Betrag"] == "10.00"
    assert not w.model.setData(idx, "5+")
    # mehrere ausblenden (Strg+H) und zusammenfuehren
    w.select_rows([0, 1])
    before = len(w.session.docs)
    assert w.merge_rows([0, 1]) and len(w.session.docs) == before - 1
    w.session.undo()
    w.model.refresh()
    assert len(w.session.docs) == before
    w.select_rows([0, 1])
    msgs = w.hide_selected()
    assert len(w.session.docs) == before - 2 and msgs
    w.close()


# ---------------------------------------------------------------- 1.2.4-rc3: KI auf PCs ohne Grafikkarte
def test_tuning_cpu_mode_values(monkeypatch):
    from app.llm import tuning
    st = Settings()
    assert not tuning.cpu_only(st) and tuning.timeout(st) == 120 and tuning.context(st) == 16384   # Grafikkarte
    assert tuning.image_px(st) == 1400 and tuning.keep_alive(st) is None
    monkeypatch.setattr(tuning, "_hw_gpu", False)                    # keine Grafikkarte erkannt
    assert tuning.cpu_only(st) and tuning.timeout(st) == 600 and tuning.context(st) == 8192
    assert tuning.image_px(st) == 896 and tuning.keep_alive(st) == "30m"
    st.ollama_timeout, st.ollama_kontext = 900, 4096                 # eigene Werte: laenger bzw. kleiner bleiben
    assert tuning.timeout(st) == 900 and tuning.context(st) == 4096
    tuning.note_share(1.0)                                           # Ollama meldet: laeuft auf der Grafikkarte
    assert not tuning.cpu_only(st)
    tuning.note_share(0.0)                                           # ... bzw. nur auf dem Prozessor
    assert tuning.cpu_only(st) and "laut Ollama" in tuning.describe(st)
    st.ki_rechner = "gpu"                                            # Einstellung geht vor
    assert not tuning.cpu_only(st)
    monkeypatch.setattr(tuning, "_seen_cpu", None)
    monkeypatch.setattr(tuning, "_hw_gpu", True)
    st.ki_rechner = "cpu"
    assert tuning.cpu_only(st) and "eingestellt" in tuning.describe(st)
    st.ki_rechner = "auto"
    monkeypatch.setattr(tuning, "_hw_gpu", None)
    assert not tuning.cpu_only(st, detect=False)                     # Menue: Hardware nicht im Fenster-Thread suchen


def test_hwinfo_dedicated_gpu():
    from app.hwinfo import Gpu, has_dedicated_gpu
    assert not has_dedicated_gpu([])
    assert not has_dedicated_gpu([Gpu("Intel(R) UHD Graphics 770", 1.0, shared=True)])    # Onboard
    assert not has_dedicated_gpu([Gpu("Grafik", None)])                                     # Speicher unbekannt
    assert has_dedicated_gpu([Gpu("Intel UHD", 1.0, True), Gpu("NVIDIA GeForce RTX 3060", 12.0)])


def test_suggest_service_cpu_payload_and_timeout_flag(monkeypatch):
    import json
    import urllib.error
    from app.llm import ollama, tuning
    monkeypatch.setattr(tuning, "_hw_gpu", False)
    monkeypatch.setattr(ollama, "_learn_processor", lambda *a: None)
    sent = []

    def post(url, payload, timeout):
        sent.append((payload, timeout))
        return {"message": {"content": json.dumps({"dokumenttyp": "Rechnung", "ersteller": "SBB", "leistung": "GA",
                                                   "kategorie": "ÖV", "sicherheit": 0.9})}}
    monkeypatch.setattr(ollama, "_post", post)
    g = ollama.suggest_service("Rechnung SBB GA " * 5, ["ÖV"], settings=Settings())
    payload, timeout = sent[0]
    assert g.name == "GA" and timeout == 600 and payload["options"]["num_ctx"] == 8192
    assert payload["keep_alive"] == "30m" and not ollama.last_timeout

    def slow(url, payload, timeout):
        raise urllib.error.URLError(TimeoutError("timed out"))
    monkeypatch.setattr(ollama, "_post", slow)
    monkeypatch.setattr(ollama, "last_timeout", False)
    assert ollama.suggest_service("x" * 100, ["ÖV"], settings=Settings()) is None
    assert ollama.last_timeout and "600 s" in ollama.last_problem


def test_processor_info_text_and_image_model_exact(monkeypatch):
    from app.llm import ollama, tuning
    st = Settings()
    st.ollama_model, st.ollama_vision_model = "qwen2.5:7b", "gemma3"
    loaded = [{"name": "qwen2.5vl:7b", "size": 6e9, "size_vram": 6e9},     # gleicher Anfang, anderes Modell
              {"name": "gemma3:latest", "size": 4e9, "size_vram": 0}]
    monkeypatch.setattr(ollama, "loaded_models", lambda s, timeout=5: loaded)
    info = ollama.processor_info(st)
    assert "qwen2.5vl" not in info and "gemma3:latest laeuft nur auf der CPU" in info
    monkeypatch.setattr(ollama, "_checked_processor", set())        # nach der ersten Antwort: CPU-Betrieb merken
    ollama._learn_processor(st, "gemma3")
    assert tuning.seen_by_ollama() is True and tuning.cpu_only(st)


def test_ki_switched_off_after_two_timeouts(tmp_path, monkeypatch):
    from app import cli
    from app.llm import ollama
    from app.session import Session
    abl, src = _session_setup(tmp_path, monkeypatch)
    monkeypatch.setattr(ollama, "last_timeout", False)
    calls = []

    def fake(*a, **k):
        calls.append(1)
        ollama.last_timeout = True
        return None
    monkeypatch.setattr(cli, "suggest_service", fake)
    st = Settings.load()
    st.ki_modus = "immer"
    st.save()
    s = Session(profile="P", use_ocr=False)
    s.analyze(s.collect(src))
    assert len(s.docs) == 3 and len(calls) == 2                       # 3 Dokumente, nach 2 Zeitlimits Schluss
    assert "zu langsam" in s.ki.error and not s.ki.active


def test_cpu_mode_sends_page_image_only_for_scans(tmp_path, monkeypatch):
    from app import cli
    from app.llm import tuning
    from app.session import Session
    abl, src = _session_setup(tmp_path, monkeypatch)
    seen = []
    monkeypatch.setattr(cli, "suggest_service", lambda *a, **k: seen.append(bool(k.get("images"))) or None)
    st = Settings.load()
    st.ki_modus, st.ollama_vision_model = "immer", "qwen2.5vl:7b"
    st.save()
    s = Session(profile="P", use_ocr=False)
    s.analyze(s.collect(src))
    assert seen and all(seen)                                         # Grafikkarte: Seitenbild bei 'immer'
    seen.clear()
    monkeypatch.setattr(tuning, "_hw_gpu", False)
    s = Session(profile="P", use_ocr=False)
    s.analyze(s.collect(src))
    assert seen and not any(seen)                                     # ohne: Text reicht, kein Seitenbild


def test_ki_background_marks_then_fills_untouched_docs(tmp_path, monkeypatch):
    from app import cli
    from app.session import Session
    abl, src = _session_setup(tmp_path, monkeypatch)
    asked = []
    monkeypatch.setattr(cli, "suggest_service", lambda *a, **k: asked.append(1) or None)
    st = Settings.load()
    st.ki_modus = "immer"
    st.save()
    s = Session(profile="P", use_ocr=False)
    s.ki.defer = True
    s.analyze(s.collect(src))
    assert not asked and len(s.ki_pending()) == 3                     # nur vorgemerkt: Liste sofort da
    s.set_value(1, "Leistung", "von Hand")                             # angefasst: bleibt, wie es ist
    s.set_checked(2, True)                                             # abgehakt: auch
    uids = s.ki_pending()
    assert uids == [s.docs[0].uid]
    old = s.docs[0]
    row = s.ki_row(uids[0])
    assert row is not None and len(asked) == 1 and s.ki.calls == 1
    assert s.apply_ki_row(uids[0], row) == 0 and s.docs[0] is not old and s.docs[0].uid == old.uid
    assert not s.ki_pending() and s.docs[1].values["Leistung"] == "von Hand"
    # waehrend die KI rechnet, wird das Dokument geaendert: Ergebnis verwerfen
    s2 = Session(profile="P", use_ocr=False)
    s2.ki.defer = True
    s2.analyze(s2.collect(src))
    uid = s2.docs[0].uid
    row = s2.ki_row(uid)
    s2.set_value(0, "Leistung", "schneller")
    assert s2.apply_ki_row(uid, row) == -1 and s2.docs[0].values["Leistung"] == "schneller"
    assert s2.ki_row(uid) is None                                     # angefasst: nicht mehr fragen


def test_gui_ki_background_fills_list_after_run(tmp_path, monkeypatch):
    app = _qt()
    from PySide6.QtWidgets import QApplication
    from app import cli
    from app.gui.main import MainWindow
    abl, src = _session_setup(tmp_path, monkeypatch)
    asked = []
    monkeypatch.setattr(cli, "suggest_service", lambda *a, **k: asked.append(1) or None)
    st = Settings.load()
    st.ki_modus = "immer"
    st.save()
    w = MainWindow(use_ocr=False)
    w.session.input_dir = src
    w.run(wait=True)
    job = w._ki_bg
    assert job is not None and len(w.session.docs) == 3 and w.lbl_ki_bg.isVisibleTo(w)
    job.wait(30)
    import time
    end = time.time() + 10
    while time.time() < end and w._ki_bg is not None:
        QApplication.processEvents()
    assert len(asked) == 3 and w._ki_bg is None and not w.session.ki_pending()
    assert not w.lbl_ki_bg.isVisibleTo(w)
    w.act_ki_bg.setChecked(False)                                     # aus: KI waehrend des Erkennens
    w.toggle_ki_background()
    asked.clear()
    w.run(wait=True, ask=False)
    assert len(asked) == 3 and getattr(w, "_ki_bg", None) is None
    w.close()


# ---------------------------------------------------------------- KI einrichten (passende Modelle fuer diesen PC)
def test_recommend_models_for_hardware():
    from app.hwinfo import Gpu, HwInfo
    from app.llm import recommend
    gpu = recommend.plan(HwInfo(ram_gb=16, threads=12, gpus=[Gpu("NVIDIA GeForce RTX 3060", 12.0)]))
    assert gpu.recommended.model.name == "qwen3.5:9b" and gpu.recommended.where == "Grafikkarte"
    assert {c.role for c in gpu.choices} >= {"empfohlen", "schneller", "genauer"}
    assert "Grafikkarte" in gpu.summary and gpu.choices[0] is gpu.recommended
    cpu = recommend.plan(HwInfo(ram_gb=15.7, threads=12, gpus=[Gpu("Intel(R) UHD Graphics 770", 1.0, True)]))
    assert cpu.recommended.model.name == "qwen3.5:4b" and cpu.recommended.where == "Prozessor"
    assert "Prozessor" in cpu.summary and cpu.recommended.seconds < recommend.GOOD_SECONDS
    big = next(c for c in cpu.choices if c.model.name == "qwen3.5:27b")
    assert not big.fits and "braucht ca." in big.reason                     # passt nicht in 16 GB
    small = recommend.plan(HwInfo(ram_gb=7.7, threads=8))                    # 8-GB-PC meldet 7.7 GB
    assert small.enough_ram and small.recommended.model.name == "qwen3.5:2b"
    old = recommend.plan(HwInfo(ram_gb=4, threads=4))
    assert not old.enough_ram and old.recommended is None and "ohne KI" in old.summary
    mine = recommend.plan(HwInfo(ram_gb=32, threads=32, models=["qwen3.5:4b"]))
    assert next(c for c in mine.choices if c.model.name == "qwen3.5:4b").installed


def test_recommend_fetch_sizes_from_registry(monkeypatch):
    import io
    import json
    import urllib.request
    from app.llm import recommend
    seen = []

    def fake(req, timeout=0):
        seen.append(req.full_url)
        if "gemma3" in req.full_url:
            raise OSError("offline")
        return io.BytesIO(json.dumps({"layers": [{"size": 3_000_000_000}, {"size": 320_000_000}]}).encode())
    monkeypatch.setattr(urllib.request, "urlopen", fake)
    sizes = recommend.fetch_sizes(["qwen3.5:4b", "gemma3:4b"])
    assert sizes == {"qwen3.5:4b": 3.32} and any("library/qwen3.5/manifests/4b" in u for u in seen)
    cat = recommend.with_sizes({"qwen3.5:4b": 3.5})
    assert next(m for m in cat if m.name == "qwen3.5:4b").size_gb == 3.5


def test_ki_setup_dialog_installs_ollama_and_model(tmp_path, monkeypatch):
    app = _qt()
    from app import hwinfo, system_check
    from app.gui.ki_setup_dialog import KiSetupDialog
    from app.hwinfo import HwInfo
    from app.llm import modelpack, ollama, recommend
    monkeypatch.setenv("RS_DATA_DIR", str(tmp_path / "data"))
    monkeypatch.setattr(hwinfo, "collect", lambda st=None: HwInfo(cpu="Testprozessor", ram_gb=15.7, threads=12,
                                                                  ollama="Ollama nicht installiert"))
    monkeypatch.setattr(recommend, "fetch_sizes", lambda names, timeout=5: {})
    did = []
    monkeypatch.setattr(system_check, "install", lambda what, log=print: did.append(what) or True)
    monkeypatch.setattr(modelpack, "find_ollama", lambda: "ollama.exe")
    monkeypatch.setattr(modelpack, "ensure_server", lambda exe, wait=30: True)

    def pull(st, name, progress=None, cancelled=lambda: False, timeout=60):
        progress("pulling", 1, 2)
        did.append(name)
        return True, f"{name}: geladen"
    monkeypatch.setattr(ollama, "pull_model", pull)
    dlg = KiSetupDialog(None, preselect=["mein-modell:1b"])
    dlg.wait_ready()
    assert dlg.plan.recommended.model.name == "qwen3.5:4b"
    assert dlg.checked() == ["qwen3.5:4b", "mein-modell:1b"]               # Empfehlung + vom Admin vorgegeben
    assert not dlg.chk_ollama.isHidden() and dlg.chk_ollama.isChecked()
    assert dlg.cb_use.currentText() == "qwen3.5:4b" and "Testprozessor" in dlg.lbl_hw.text()
    dlg.set_checked(["qwen3.5:4b"])
    dlg.install(wait=True)
    assert did == ["ollama", "qwen3.5:4b"] and dlg.loaded == ["qwen3.5:4b"]
    st = Settings.load()
    assert st.ollama_model == st.ollama_vision_model == "qwen3.5:4b" and st.ki_modus == "auto"
    assert "Eingestellt: qwen3.5:4b" in dlg.out.toPlainText()
    # zu wenig Arbeitsspeicher: nichts vorgewaehlt, KI nicht einschalten
    monkeypatch.setattr(hwinfo, "collect", lambda st=None: HwInfo(ram_gb=4, threads=4, ollama="Ollama 0.40"))
    dlg2 = KiSetupDialog(None)
    dlg2.wait_ready()
    assert dlg2.checked() == [] and not dlg2.chk_on.isChecked() and "zu wenig" in dlg2.lbl_summary.text()


def test_gui_ki_setup_menu_and_standalone(tmp_path, monkeypatch):
    app = _qt()
    from app import hwinfo
    from app.gui import ki_setup_dialog
    from app.gui.main import MainWindow
    from app.hwinfo import HwInfo
    from app.llm import recommend
    monkeypatch.setattr(hwinfo, "collect", lambda st=None: HwInfo(ram_gb=32, threads=16, ollama="Ollama 0.40",
                                                                  models=["qwen3.5:9b"]))
    monkeypatch.setattr(recommend, "fetch_sizes", lambda names, timeout=5: {})
    w = MainWindow(use_ocr=False)
    dlg = w.ki_setup(show=False)
    dlg.wait_ready()
    dlg.cb_use.setCurrentText("qwen3.5:9b")                              # schon installiert: nur einstellen
    dlg.set_checked([])
    dlg.install()
    assert w.session.settings.ollama_model == "qwen3.5:9b" and w.session.ki.mode == "auto"
    assert w.ki_actions["auto"].isChecked()
    w.close()
    lst = tmp_path / "ki-modelle.txt"
    lst.write_text("# Liste\nqwen3.5:2b\n", encoding="utf-8")
    shown = []
    monkeypatch.setattr(ki_setup_dialog.KiSetupDialog, "exec", lambda self: shown.append(self.preselect) or 0)
    assert ki_setup_dialog.run_standalone(str(lst)) == 0 and shown == [["qwen3.5:2b"]]


def _image_pdf(path, n):
    """PDF aus n Bildseiten ohne Textebene (wie ein Scan)."""
    import pymupdf
    doc = pymupdf.open()
    for _ in range(n):
        pg = doc.new_page(width=200, height=280)
        pg.insert_image(pg.rect, pixmap=pymupdf.Pixmap(pymupdf.csRGB, pymupdf.IRect(0, 0, 40, 56), 0))
    doc.save(path)
    return path


def test_ocr_pages_run_in_parallel_and_keep_order(tmp_path, monkeypatch):
    import threading
    import time
    from app.pdf import ocr, reader
    pdf = _image_pdf(tmp_path / "scan.pdf", 6)
    st = Settings.load()
    st.ocr_parallel = 3
    st.ocr_dpi = 30
    lock, now, peak, omp = threading.Lock(), [0], [0], []

    def fake_ocr(img, settings, language=None):
        with lock:
            now[0] += 1
            peak[0] = max(peak[0], now[0])
            omp.append(getattr(ocr._TLS, "omp", None))
        time.sleep(0.15)
        with lock:
            now[0] -= 1
            n = len(omp)
        return f"Seite {n}", [(10, 10, 50, 30, "Wort")]

    monkeypatch.setattr(reader, "ocr_image_data", fake_ocr)
    monkeypatch.setattr(reader, "detect_rotation", lambda img, s: 0)
    seen = []
    t = time.perf_counter()
    pages = reader.read_pdf(pdf, st, use_ocr=True, progress=lambda a, b: seen.append((a, b)))
    took = time.perf_counter() - t
    assert [p.number for p in pages] == [1, 2, 3, 4, 5, 6]
    assert all(p.method == "ocr" and p.words for p in pages)
    assert peak[0] == 3 and set(omp) == {"1"}          # 3 gleichzeitig, Tesseract je Prozess einthreadig
    assert took < 6 * 0.15                              # schneller als nacheinander
    assert seen[-1] == (6, 6) and [a for a, _ in seen] == sorted(a for a, _ in seen)
    # eine Seite auf einmal: wie bisher, ohne Thread-Grenze
    st.ocr_parallel, omp[:] = 1, []
    peak[0] = 0
    assert len(reader.read_pdf(pdf, st, use_ocr=True)) == 6 and peak[0] == 1 and set(omp) == {None}
    st.ocr_parallel = 0
    assert 1 <= reader.ocr_workers(st) <= 8


def test_tessdata_env_is_per_thread(tmp_path):
    import os
    import threading
    import pytesseract.pytesseract as pt
    from app.pdf import ocr
    before = os.environ.get("TESSDATA_PREFIX")
    got, barrier = {}, threading.Barrier(2)

    def work(name):
        def fn():
            barrier.wait(timeout=5)                     # beide gleichzeitig in fn (frueher: eine Sperre)
            return pt.subprocess_args()["env"]
        with ocr.single_thread():
            env = ocr._with_tessdata(tmp_path / name, fn)
        got[name] = (env["TESSDATA_PREFIX"], env.get("OMP_THREAD_LIMIT"))

    ts = [threading.Thread(target=work, args=(n,)) for n in ("a", "b")]
    [t.start() for t in ts]
    [t.join(10) for t in ts]
    assert got == {"a": (str(tmp_path / "a"), "1"), "b": (str(tmp_path / "b"), "1")}
    assert os.environ.get("TESSDATA_PREFIX") == before   # globale Umgebung unveraendert
    assert pt.subprocess_args()["env"] is os.environ      # ausserhalb: wie pytesseract es vorsieht


def test_same_file_is_read_only_once_by_two_threads(tmp_path, monkeypatch):
    import threading
    import time
    from app import session as sess_mod
    from app.session import Session
    pdf = tmp_path / "a.pdf"
    make_pdf(pdf, ["SBB AG\nRechnung\nTotal CHF 9.00\n"])
    calls = []
    real = sess_mod.read_pdf

    def slow(p, *a, **k):
        calls.append(Path(p).name)
        time.sleep(0.3)
        return real(p, *a, **k)

    monkeypatch.setattr(sess_mod, "read_pdf", slow)
    s1, s2 = Session(use_ocr=False), Session(use_ocr=False)
    out = []
    ts = [threading.Thread(target=lambda s=s: out.append(s.read_pages(pdf))) for s in (s1, s2)]
    [t.start() for t in ts]
    [t.join(10) for t in ts]
    assert len(out) == 2 and out[0][0].text == out[1][0].text
    assert calls == ["a.pdf"]                            # zweiter Thread wartet und nimmt den Zwischenspeicher


def test_ocr_workers_small_pc_at_most_two(monkeypatch):
    import os
    from app.pdf import reader
    st = Settings.load()
    st.ocr_parallel = 0
    for threads, want in ((2, 1), (4, 2), (8, 2), (12, 6), (32, 8)):
        monkeypatch.setattr(os, "cpu_count", lambda t=threads: t)
        assert reader.ocr_workers(st) == want, threads
    st.ocr_parallel = 5                                   # von Hand: gilt wie eingestellt
    assert reader.ocr_workers(st) == 5


def test_gpu_onboard_or_dedicated_by_name():
    from app.hwinfo import _is_onboard
    dedicated = ["Radeon 530 Series", "AMD Radeon(TM) 540", "AMD Radeon R7 M265", "AMD Radeon R9 380 Series",
                 "AMD Radeon HD 7750", "AMD Radeon RX 6600", "Radeon Pro W5500", "AMD Radeon VII",
                 "Intel(R) Arc(TM) A770 Graphics", "Intel(R) Arc(TM) B580 Graphics", "NVIDIA GeForce RTX 4060"]
    onboard = ["AMD Radeon(TM) Graphics", "AMD Radeon(TM) Vega 8 Graphics", "AMD Radeon 780M Graphics",
               "AMD Radeon 610M", "AMD Radeon R7 Graphics", "Intel(R) UHD Graphics", "Intel(R) Iris(R) Xe Graphics",
               "Intel(R) Arc(TM) Graphics", "Intel(R) Arc(TM) 140V GPU"]
    assert [n for n in dedicated if _is_onboard(n)] == []
    assert [n for n in onboard if not _is_onboard(n)] == []


def test_hangwatch_situation_shows_load_and_memory():
    import sys
    import threading
    import time
    from app.gui import hangwatch
    mid = threading.main_thread().native_id
    a = hangwatch.sample(mid)
    t = time.perf_counter()
    while time.perf_counter() - t < 0.3:                  # Haupt-Thread rechnet
        pass
    b = hangwatch.sample(mid)
    text = hangwatch.load_text([a, b])
    assert "diese App" in text
    if sys.platform == "win32":
        assert "PC gesamt" in text and "Haupt-Thread" in text and "rechnet selbst" in text
        assert "Arbeitsspeicher" in hangwatch.situation([a, b], first=False)
        top = hangwatch.top_processes(window=0.3)
        assert top == "" or top.startswith("Meiste Rechenzeit")


class _SlowOllama:
    """HTTP-Server, der auf /api/chat erst nach 'delay' Sekunden antwortet; merkt sich getrennte Verbindungen."""

    def __init__(self, delay: float = 5.0):
        import http.server
        import threading
        outer = self
        self.aborted = threading.Event()
        self.delay = delay

        class H(http.server.BaseHTTPRequestHandler):
            def log_message(self, *a):
                pass

            def do_POST(self):
                import json as _j
                import select
                self.rfile.read(int(self.headers.get("Content-Length", 0)))
                end = time.time() + outer.delay
                while time.time() < end:                 # wie Ollama: bemerkt, wenn der Client trennt
                    r, _, _ = select.select([self.connection], [], [], 0.05)
                    if r and not self.connection.recv(1, __import__("socket").MSG_PEEK):
                        outer.aborted.set()
                        return
                body = _j.dumps({"message": {"content": "{}"}, "done": True}).encode()
                self.send_response(200)
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

        import time
        self.srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), H)
        self.url = f"http://127.0.0.1:{self.srv.server_address[1]}"
        threading.Thread(target=self.srv.serve_forever, daemon=True).start()

    def close(self):
        self.srv.shutdown()


def test_ki_request_cancel_disconnects_at_once():
    import threading
    import time
    from app.llm import ollama
    srv = _SlowOllama(delay=5)
    try:
        tok = ollama.CancelToken()
        out = {}

        def ask():
            with ollama.cancellable(tok):
                try:
                    ollama._post(srv.url + "/api/chat", {"x": 1}, 30)
                    out["r"] = "antwort"
                except Exception as e:                   # noqa: BLE001
                    out["r"] = type(e).__name__
        t = threading.Thread(target=ask)
        t0 = time.time()
        t.start()
        time.sleep(0.4)
        tok.cancel()
        t.join(5)
        assert out["r"] == "Cancelled" and time.time() - t0 < 2.5
        assert srv.aborted.wait(3)                        # Server (Ollama) hat den Abbruch bemerkt
        # ohne Abbruch: normale Antwort, Fehler wie bei urllib
        srv.delay = 0
        with ollama.cancellable(ollama.CancelToken()):
            assert ollama._post(srv.url + "/api/chat", {}, 5)["done"] is True
            import urllib.error
            with pytest.raises(urllib.error.URLError):
                ollama._post("http://127.0.0.1:1/api/chat", {}, 2)
        with pytest.raises(ollama.Cancelled):             # schon abgebrochen: gar nicht erst fragen
            with ollama.cancellable(tok):
                ollama._post(srv.url + "/api/chat", {}, 5)
    finally:
        srv.close()


def _press_esc(w):
    """Esc wie am Bildschirm: Fenster aktiv, Taste an das Widget mit dem Fokus."""
    from PySide6.QtCore import Qt
    from PySide6.QtTest import QTest
    from PySide6.QtWidgets import QApplication
    w.show()
    w.activateWindow()
    QApplication.processEvents()
    QTest.keyClick(QApplication.focusWidget() or w, Qt.Key.Key_Escape)
    QApplication.processEvents()


def test_esc_cancels_run_and_does_not_restart_rest(tmp_path, monkeypatch):
    import threading
    import time
    app = _qt()
    from PySide6.QtCore import Qt
    from PySide6.QtTest import QTest
    from app import session as sess_mod
    from app.gui.main import MainWindow
    abl, src = _session_setup(tmp_path, monkeypatch)
    for k in range(4):
        make_pdf(src / f"Scan {k + 10}.pdf", [f"SBB AG\nRechnung\nRechnungsnummer: 2026-1{k}\nTotal CHF 9.00\n"])
    import os
    for f in src.glob("*.pdf"):                           # fertig geschrieben (nicht «wird noch geschrieben»)
        os.utime(f, (time.time() - 120, time.time() - 120))
    from app.cli import main
    assert main(["--profil", "P", "--einstellen", f"eingang={src}"]) == 0
    gate, started = threading.Event(), threading.Event()
    real = sess_mod.read_pdf

    def slow(p, *a, **k):
        started.set()
        gate.wait(10)
        return real(p, *a, **k)

    monkeypatch.setattr(sess_mod, "read_pdf", slow)
    w = MainWindow(profile="P", use_ocr=False)
    w.chk_auto.setChecked(True)
    auto_runs, real_new = [], w.analyze_new
    w.analyze_new = lambda pdfs, wait=False: auto_runs.append(len(pdfs)) or real_new(pdfs, wait)
    w.run(ask=False)
    assert started.wait(10)
    _press_esc(w)                                         # Esc: Erkennen abbrechen
    assert w.thread.stop and w.thread.user_cancelled and w.thread.token.cancelled
    gate.set()
    w.thread.wait(10000)
    app.processEvents()
    for _ in range(50):                                   # _run_finished, dann die Suche nach neuen Dateien
        app.processEvents()
        if getattr(w, "_newfiles", None) is not None and not w._newfiles.isRunning():
            break
        time.sleep(0.05)
    w.check_new(wait=True)
    app.processEvents()
    n = len(w.session.docs)
    assert n < 7 and auto_runs == []                       # Rest nicht automatisch neu gestartet
    assert "Abgebrochen" in w.log.toPlainText()
    # ausdruecklich: «Neue Dateien erkennen» nimmt den Rest dazu
    monkeypatch.setattr(sess_mod, "read_pdf", real)
    w.check_new(force=True, wait=True)
    app.processEvents()
    if w.thread:
        w.thread.wait(10000)
    app.processEvents()
    assert len(w.session.docs) > n and auto_runs, w.log.toPlainText()[-1500:]
    w._closing_asked = True
    w.close()


def test_esc_first_ends_pick_then_stops_ki_background(tmp_path, monkeypatch):
    app = _qt()
    from PySide6.QtCore import Qt
    from PySide6.QtTest import QTest
    from app.gui.main import MainWindow
    abl, src = _session_setup(tmp_path, monkeypatch)
    w = MainWindow(profile="P", use_ocr=False)
    w.pick_key = "Betrag"
    w.view.set_mode("pick")

    class Job:
        cancelled = False

        def cancel(self):
            self.cancelled = True
    job = w._ki_bg = Job()
    _press_esc(w)
    assert w.pick_key is None and not job.cancelled       # zuerst nur das Markieren
    _press_esc(w)
    assert job.cancelled and w._ki_bg is None              # dann die KI im Hintergrund
    w._closing_asked = True
    w.close()


def test_cancel_kills_tesseract_process_at_once():
    import sys
    import threading
    import time
    import pytesseract.pytesseract as pt
    from app import cancel
    from app.pdf import ocr
    ocr._env_hook()
    tok = cancel.CancelToken()
    out = {}

    def run():
        with cancel.active(tok):
            p = pt.subprocess.Popen([sys.executable, "-c", "import time; time.sleep(30)"])
            out["rc"] = p.wait(20)
    t = threading.Thread(target=run)
    t.start()
    time.sleep(0.5)
    t0 = time.time()
    tok.cancel()
    t.join(10)
    assert "rc" in out and out["rc"] != 0 and time.time() - t0 < 3
    with cancel.active(tok), pytest.raises(cancel.Cancelled):   # nach dem Abbruch startet keiner mehr
        pt.subprocess.Popen([sys.executable, "-c", "pass"])
    p = pt.subprocess.Popen([sys.executable, "-c", "pass"])     # ohne Token: wie immer
    assert p.wait(20) == 0


def test_read_pdf_cancel_stops_running_ocr_without_error(tmp_path, monkeypatch):
    import sys
    import threading
    import time
    import pytesseract.pytesseract as pt
    from app import cancel
    from app.pdf import ocr, reader
    ocr._env_hook()
    pdf = _image_pdf(tmp_path / "scan.pdf", 6)
    started = threading.Event()

    def slow_ocr(img, settings, language=None):          # wie Tesseract: eigener Prozess, der lange rechnet
        started.set()
        p = pt.subprocess.Popen([sys.executable, "-c", "import time; time.sleep(30)"])
        if p.wait(40):
            raise RuntimeError("tesseract beendet")
        return "x", []

    monkeypatch.setattr(reader, "ocr_image_data", slow_ocr)
    monkeypatch.setattr(reader, "detect_rotation", lambda img, s: 0)
    for par in (1, 3):
        st = Settings.load()
        st.ocr_parallel, st.ocr_dpi = par, 30
        tok, res = cancel.CancelToken(), {}
        started.clear()

        def go():
            with cancel.active(tok):
                try:
                    reader.read_pdf(pdf, st, use_ocr=True)
                    res["r"] = "fertig"
                except cancel.Cancelled:
                    res["r"] = "abgebrochen"
                except Exception as e:                    # noqa: BLE001
                    res["r"] = f"Fehler {e}"
        t = threading.Thread(target=go)
        t.start()
        assert started.wait(10)
        time.sleep(0.3)
        t0 = time.time()
        tok.cancel()
        t.join(10)
        assert res == {"r": "abgebrochen"} and time.time() - t0 < 3, (par, res)


def _descriptor(names, wide=True):
    """FILEGROUPDESCRIPTOR(W) wie von Outlook."""
    import struct
    size, enc, n = (592, "utf-16-le", 520) if wide else (332, "latin-1", 260)
    out = struct.pack("<I", len(names))
    for name in names:
        rec = bytearray(size)
        raw = name.encode(enc)[: n - 2]
        rec[72:72 + len(raw)] = raw
        out += bytes(rec)
    return out


class _Mime:
    """Wie QMimeData aus einem Outlook-Ziehen: nur virtuelle Dateien, keine Pfade."""

    def __init__(self, names, first=b"", wide=True):
        from app import maildrop
        self.d = {maildrop.qt_format("FileGroupDescriptorW" if wide else "FileGroupDescriptor"): _descriptor(names, wide)}
        if first:
            self.d[maildrop.qt_format("FileContents")] = first

    def formats(self):
        return list(self.d)

    def data(self, fmt):
        return self.d.get(fmt, b"")

    def hasUrls(self):
        return False


def test_maildrop_descriptor_and_names(tmp_path):
    from app import maildrop
    m = _Mime(["Rechnung 2026-12.pdf", "RE: Offerte 12/2026.msg"])
    assert maildrop.is_mail_drop(m) and maildrop.names(m) == ["Rechnung 2026-12.pdf", "RE: Offerte 12/2026.msg"]
    assert maildrop.names(_Mime(["Beleg.pdf"], wide=False)) == ["Beleg.pdf"]
    assert not maildrop.is_mail_drop(type("M", (), {"formats": lambda self: ["text/uri-list"]})())
    assert maildrop.safe_name("RE: Offerte 12/2026.msg") == "RE_ Offerte 12_2026.msg"
    (tmp_path / "Beleg.pdf").write_bytes(b"x")
    assert maildrop.unique_path(tmp_path, "Beleg.pdf").name == "Beleg (2).pdf"
    assert maildrop.save_first(_Mime(["a.pdf"]), tmp_path, ["a.pdf"]) == []          # kein Inhalt: nichts
    got = maildrop.save_first(_Mime(["a.pdf"], b"%PDF"), tmp_path, ["a.pdf"])
    assert got == [tmp_path / "a.pdf"] and got[0].read_bytes() == b"%PDF"


class _FakeOutlook:
    """Outlook-Schnittstelle: markierte Mails (SaveAs) mit Anhaengen (SaveAsFile)."""

    class Seq:
        def __init__(self, items):
            self.items = items
            self.Count = len(items)

        def Item(self, k):
            return self.items[k - 1]

    class Att:
        def __init__(self, name, data):
            self.FileName, self.data = name, data

        def SaveAsFile(self, path):
            Path(path).write_bytes(self.data)

    class Mail:
        def __init__(self, subject, data, atts=()):
            self.Subject, self.data = subject, data
            self.Attachments = _FakeOutlook.Seq(list(atts))

        def SaveAs(self, path, fmt):
            assert fmt == 3
            Path(path).write_bytes(self.data)

    def __init__(self, selection, inspector=None):
        sel = _FakeOutlook.Seq(selection)
        self.ActiveExplorer = lambda: type("E", (), {"Selection": sel})()
        self.ActiveInspector = lambda: inspector


def test_maildrop_rest_from_outlook(tmp_path):
    from app import maildrop
    a1, a2 = _FakeOutlook.Att("Rechnung.pdf", b"R"), _FakeOutlook.Att("Beilage.pdf", b"B")
    m1 = _FakeOutlook.Mail("Rechnung Dezember", b"M1", [a1, a2])
    m2 = _FakeOutlook.Mail("RE: Offerte", b"M2")
    ol = _FakeOutlook([m1, m2])
    saved, missing = maildrop.save_from_outlook(["Beilage.pdf", "Fehlt.pdf"], tmp_path, ol)
    assert [p.name for p in saved] == ["Beilage.pdf"] and missing == ["Fehlt.pdf"]
    saved, missing = maildrop.save_from_outlook(["RE_ Offerte.msg", "Rechnung Dezember.msg"], tmp_path, ol)
    assert {p.name: p.read_bytes() for p in saved} == {"RE_ Offerte.msg": b"M2", "Rechnung Dezember.msg": b"M1"}
    assert missing == []
    import pytest as _pt
    with _pt.MonkeyPatch.context() as mp:                 # Outlook laeuft nicht: alles als fehlend melden
        mp.setattr(maildrop, "_outlook", lambda: None)
        assert maildrop.save_from_outlook(["x.pdf"], tmp_path) == ([], ["x.pdf"])
    # derselbe Anhang nochmals: kein zweites Exemplar
    again, _ = maildrop.save_from_outlook(["Beilage.pdf"], tmp_path, _FakeOutlook([m1]))
    assert again == [tmp_path / "Beilage.pdf"] and not (tmp_path / "Beilage (2).pdf").exists()


def test_gui_drop_from_outlook_saves_into_inbox_and_recognizes(tmp_path, monkeypatch):
    app = _qt()
    from app import maildrop
    from app.gui.main import MainWindow
    abl, src = _session_setup(tmp_path, monkeypatch)
    from app.cli import main
    assert main(["--profil", "P", "--einstellen", f"eingang={src}"]) == 0
    w = MainWindow(profile="P", use_ocr=False)
    w.run(wait=True, ask=False)
    before = len(w.session.docs)
    pdf1, pdf2 = tmp_path / "x1.pdf", tmp_path / "x2.pdf"
    make_pdf(pdf1, ["SBB AG\nRechnung\nRechnungsnummer: 2026-551\nTotal CHF 9.00\n"])
    make_pdf(pdf2, ["Swisscom (Schweiz) AG\nRechnung\nRechnungsnummer: 2026-552\nTotal CHF 19.00\n"])
    ol = _FakeOutlook([_FakeOutlook.Mail("Rechnungen", b"",
                                         [_FakeOutlook.Att("Rechnung SBB.pdf", pdf1.read_bytes()),
                                          _FakeOutlook.Att("Rechnung Swisscom.pdf", pdf2.read_bytes())])])
    monkeypatch.setattr(maildrop, "_outlook", lambda: ol)
    mime = _Mime(["Rechnung SBB.pdf", "Rechnung Swisscom.pdf", "Bild.xyz"], first=pdf1.read_bytes())
    got = w.add_from_mail(mime, wait=True)
    if w.thread:
        w.thread.wait(10000)
    app.processEvents()
    assert {p.name for p in got} == {"Rechnung SBB.pdf", "Rechnung Swisscom.pdf"}
    assert all(p.parent == src for p in got)                        # direkt im Eingang
    assert len(w.session.docs) == before + 2
    log = w.log.toPlainText()
    assert "Aus Mail gespeichert" in log and "übersprungen" in log and "Bild.xyz" in log
    # derselbe Anhang nochmals: kein Doppel im Eingang, nicht nochmals in der Liste
    n = len(w.session.docs)
    assert w.add_from_mail(_Mime(["Rechnung SBB.pdf"], first=pdf1.read_bytes()), wait=True) == []
    assert not (src / "Rechnung SBB (2).pdf").exists() and len(w.session.docs) == n
    # Outlook nicht erreichbar: erste Datei kommt trotzdem, Rest wird gemeldet
    monkeypatch.setattr(maildrop, "_outlook", lambda: None)
    pdf3 = tmp_path / "x3.pdf"
    make_pdf(pdf3, ["SBB AG\nRechnung\nRechnungsnummer: 2026-553\nTotal CHF 7.00\n"])
    got = w.add_from_mail(_Mime(["Rechnung SBB.pdf", "Zweite.pdf"], first=pdf3.read_bytes()), wait=True)
    if w.thread:
        w.thread.wait(10000)
    app.processEvents()
    assert [p.name for p in got] == ["Rechnung SBB (2).pdf"] and "nicht aus Outlook geholt" in w.log.toPlainText()
    w._closing_asked = True
    w.close()


def test_model_download_progress_over_2gb_no_overflow(tmp_path, monkeypatch):
    """Issue #8: qwen3.5:4b ist 3.3 GB - Fortschritt in Bytes passt nicht in Qts int (OverflowError)."""
    import sys
    app = _qt()
    from app.llm import ollama
    from app.gui.main import MainWindow
    from app.gui.ki_setup_dialog import _Bridge
    abl, src = _session_setup(tmp_path, monkeypatch)
    big = 3_560_000_000

    def fake_pull(settings, name, progress=None, cancelled=lambda: False, **k):
        for done in (0, big // 2, big - 1, big):
            progress("Herunterladen", done, big)
        return True, f"{name} geladen"

    monkeypatch.setattr(ollama, "pull_model", fake_pull)
    monkeypatch.setattr(ollama, "MODEL_NAME", __import__("re").compile(r".+"))
    w = MainWindow(profile="P", use_ocr=False)
    errors = []
    monkeypatch.setattr(sys, "excepthook", lambda *a: errors.append(a[1]))
    w.add_ki_model("qwen3.5:4b", wait=True)
    for _ in range(20):
        app.processEvents()
    assert errors == [] and w._pull_result == (True, "qwen3.5:4b geladen")
    # KI einrichten: dieselben Zahlen ueber die Bruecke
    got = []
    b = _Bridge()
    b.progress.connect(lambda n, d, t: got.append((d, t)))
    import threading
    t = threading.Thread(target=lambda: b.progress.emit("qwen3.5:4b", big - 1, big))
    t.start()
    t.join(5)
    for _ in range(20):
        app.processEvents()
    assert got == [(big - 1, big)]
    w._closing_asked = True
    w.close()
