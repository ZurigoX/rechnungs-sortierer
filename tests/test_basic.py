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


def test_different_senders_are_split(tmp_path):
    pdf = tmp_path / "zahnarzt.pdf"
    make_pdf(pdf, [KASSE, PRAXIS, HERSTELLER])
    segs = propose_segments(read_pdf(pdf, Settings.load(), use_ocr=False))
    assert [(s.page_from, s.page_to) for s in segs] == [(1, 1), (2, 2), (3, 3)]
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
    make_pdf(pdf, [KASSE + "x " * 40, PRAXIS + "x " * 40 + "\n" + SLIP])
    segs = propose_segments(read_pdf(pdf, Settings.load(), use_ocr=False))
    assert len(segs) == 2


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
            "Auto Service",
        "Carrosserie Muster\nFahrzeug VW Golf\nReparatur Unfallschaden\nLackierung Stossstange\nErsatzteil":
            "Auto Reparatur",
        "Zahnärzte am Stadtturm GmbH\nLeistungsuebersicht\nZahnreinigung\nRöntgen": "Zahnarzt",
        "Helsana\nPrämienrechnung Januar\nGrundversicherung KVG\nFranchise 2500": "Krankenkasse",
        "SBB\nGeneralabonnement 2. Klasse\nGültig ab 01.01.2027": "ÖV & Reisen",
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
    (src / "notiz.txt").write_text("x")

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
    assert rows[1]["Leistungsart"] == "Handy" and rows[1]["Rechnungsnummer"] == '="H-9"'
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
    assert cat.name == "ÖV & Reisen" and s.name == "Halbtax-Abo" and s.confidence >= 0.8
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
    old = {"ÖV & Reisen": {"stark": ["meinwort"], "schwach": []}, "Velo": {"stark": ["velo"]}}
    p.write_text(json.dumps(old, ensure_ascii=False), encoding="utf-8")
    cats = load_categories(p)
    assert cats["ÖV & Reisen"]["stark"] == ["meinwort"]                    # eigene Aenderung bleibt
    assert "Halbtax-Abo" in cats["ÖV & Reisen"]["leistungen"]               # neu ergaenzt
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
