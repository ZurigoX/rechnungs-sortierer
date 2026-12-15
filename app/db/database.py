"""SQLite-Zugriff: Verbindung, Schema anlegen, Standardtypen einspielen."""
from __future__ import annotations

import socket
import sqlite3
import uuid
from datetime import datetime, timezone
from pathlib import Path

from app.settings import data_dir

SCHEMA_FILE = Path(__file__).with_name("schema.sql")


def new_id() -> str:
    return str(uuid.uuid4())


def now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def machine_id() -> str:
    return socket.gethostname()


def db_path() -> Path:
    return data_dir() / "sortierer.db"


def connect(path: Path | str | None = None) -> sqlite3.Connection:
    con = sqlite3.connect(str(path or db_path()))
    con.row_factory = sqlite3.Row
    con.execute("PRAGMA foreign_keys = ON")
    return con


def init_db(con: sqlite3.Connection) -> None:
    con.executescript(SCHEMA_FILE.read_text(encoding="utf-8"))
    seed_defaults(con)
    con.commit()


# Standardtypen: nur Startwerte, alles spaeter in der Oberflaeche aenderbar.
# (Name, Namensvorlage, Ordnervorlage, Stichwoerter, [(key, label, typ, pflicht)])
DEFAULT_TYPES = [
    ("Rechnung", "{Datum}_{Lieferant}_{Rechnungsnummer}", "{Lieferant}",
     "Rechnung,Invoice,Rechnungsnummer",
     [("Datum", "Belegdatum", "date", 1),
      ("Leistungsdatum", "Leistungsdatum/-zeitraum", "daterange", 0),
      ("Rechnungsnummer", "Rechnungsnummer", "text", 1),
      ("Betrag", "Gesamtbetrag", "amount", 0),
      ("Waehrung", "Währung", "text", 0),
      ("Zahlungsempfaenger", "Zahlungsempfänger", "text", 0),
      ("Kundennummer", "Kundennummer", "text", 0),
      ("Leistungsart", "Leistungsart", "text", 0),
      ("Leistung", "Leistung (genauer)", "text", 0)]),
    ("Vertrag", "{Datum}_{Lieferant}_Vertrag_{Vertragsnummer}", "{Lieferant}",
     "Vertrag,Vereinbarung,Contract",
     [("Datum", "Vertragsdatum", "date", 1),
      ("Vertragsnummer", "Vertragsnummer", "text", 0),
      ("Laufzeit", "Laufzeit", "text", 0)]),
    ("Mahnung", "{Datum}_{Lieferant}_Mahnung", "{Lieferant}",
     "Mahnung,Zahlungserinnerung,Reminder",
     [("Datum", "Belegdatum", "date", 1),
      ("Rechnungsnummer", "Bezug Rechnungsnr.", "text", 0),
      ("Betrag", "Offener Betrag", "amount", 0)]),
    ("Kuendigung", "{Datum}_{Lieferant}_Kuendigung", "{Lieferant}",
     "Kündigung,Kuendigung,Cancellation",
     [("Datum", "Belegdatum", "date", 1)]),
    ("Sonstiges", "{Datum}_{Lieferant}", "{Lieferant}", "",
     [("Datum", "Belegdatum", "date", 0)]),
]


def seed_defaults(con: sqlite3.Connection) -> None:
    if con.execute("SELECT COUNT(*) FROM document_types").fetchone()[0]:
        return
    ts, mid = now(), machine_id()
    for name, ntpl, ftpl, kw, flds in DEFAULT_TYPES:
        tid = new_id()
        con.execute(
            "INSERT INTO document_types (id,name,name_template,folder_template,keywords,"
            "updated_at,origin_machine) VALUES (?,?,?,?,?,?,?)",
            (tid, name, ntpl, ftpl, kw, ts, mid),
        )
        for i, (key, label, dtype, req) in enumerate(flds):
            con.execute(
                "INSERT INTO field_definitions (id,document_type_id,key,label,data_type,"
                "required,sort_order,updated_at,origin_machine) VALUES (?,?,?,?,?,?,?,?,?)",
                (new_id(), tid, key, label, dtype, req, i, ts, mid),
            )
