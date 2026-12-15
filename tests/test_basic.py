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
