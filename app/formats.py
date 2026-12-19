"""Andere Dateitypen als PDF: E-Mails, Office-, Text- und Bilddateien.

Grundsatz: In der Ablage bleibt das **Original** (umbenannt nach dem Namensschema, Endung bleibt).
Fuer Erkennung und Vorschau wird eine Vorschau-PDF erzeugt und zwischengespeichert
(%APPDATA%\\rechnungs-sortierer\\vorschau). Alles Weitere (Texterkennung, Felder, Positionen, Markieren in
der Vorschau) laeuft wie bei PDFs.

Vorschau je Typ:
  - Bilder (.jpg .png .tif .bmp .gif .webp, .heic mit pillow-heif): Bild als PDF-Seite -> Texterkennung.
  - Office: unter Windows mit Microsoft Office originalgetreu ueber Word/Excel/PowerPoint ("Als PDF
    speichern", unsichtbar, nur lesend). Ohne Office: Text aus der Datei (.docx .xlsx .pptx .odt .ods .odp
    direkt, .xls ueber xlrd) als einfache Textseiten. Alte .doc/.ppt brauchen Word/PowerPoint.
  - Text (.txt .csv .md .rtf .html .htm): Text als Seiten.
  - E-Mails (.eml, .msg): Kopfzeilen (Von, An, Datum, Betreff) und Mailtext als Seiten. Anhaenge werden
    ausgepackt (%APPDATA%\\rechnungs-sortierer\\anhaenge) und jeder fuer sich erkannt und abgelegt.
"""
from __future__ import annotations

import hashlib
import html
import json
import os
import threading
import time
import re
import shutil
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path

import pymupdf

from app import debuglog

PDF = {".pdf"}
MAIL = {".eml", ".msg"}
WORD = {".docx", ".docm", ".doc", ".odt", ".dotx"}
EXCEL = {".xlsx", ".xlsm", ".xls", ".ods"}
POWERPOINT = {".pptx", ".ppt", ".odp"}
OFFICE = WORD | EXCEL | POWERPOINT
TEXT = {".txt", ".csv", ".md", ".rtf", ".html", ".htm", ".log", ".tsv"}
IMAGE = {".jpg", ".jpeg", ".png", ".tif", ".tiff", ".bmp", ".gif", ".webp", ".heic", ".heif"}
SUPPORTED = PDF | MAIL | OFFICE | TEXT | IMAGE
PREVIEW_VERSION = 2


class FormatProblem(RuntimeError):
    """Datei kann nicht gelesen/umgewandelt werden."""


def kind(path: str | Path) -> str | None:
    s = Path(path).suffix.lower()
    for name, group in (("pdf", PDF), ("mail", MAIL), ("office", OFFICE), ("text", TEXT), ("image", IMAGE)):
        if s in group:
            return name
    return None


def is_supported(path: str | Path) -> bool:
    p = Path(path)
    return kind(p) is not None and not p.name.startswith(("~$", "."))


def keeps_original(path: str | Path) -> bool:
    """Wird die Datei als Original abgelegt (nicht als ausgeschnittene PDF-Seiten)?"""
    return kind(path) not in (None, "pdf")


# ---------------------------------------------------------------- Zwischenspeicher
def _data_dir() -> Path:
    from app.settings import data_dir
    return data_dir()


def _stamp_key(path: Path, extra: str = "") -> str:
    from app import fscache
    try:
        st = fscache.stat(path)
        parts = [PREVIEW_VERSION, fscache.norm(path), st.st_size, st.st_mtime_ns, extra]
    except OSError as e:
        raise FormatProblem(f"Datei nicht lesbar: {e}") from e
    return hashlib.sha1(json.dumps(parts).encode()).hexdigest()[:20]


def preview_dir() -> Path:
    d = _data_dir() / "vorschau"
    d.mkdir(parents=True, exist_ok=True)
    return d


def attachments_dir() -> Path:
    d = _data_dir() / "anhaenge"
    d.mkdir(parents=True, exist_ok=True)
    return d


def preview_pdf(path: str | Path) -> Path:
    """PDF zum Lesen und Anzeigen. Bei PDFs die Datei selbst, sonst eine zwischengespeicherte Vorschau."""
    path = Path(path)
    k = kind(path)
    if k in (None, "pdf"):
        return path                        # PDF: nichts zu tun (nicht protokollieren - wird sehr oft gefragt)
    with debuglog.timed('Vorschau-PDF', datei=path.name):
        target = preview_dir() / f"{path.stem[:40]}_{_stamp_key(path)}.pdf"
        if target.exists():
            return target
        tmp = target.with_suffix(".tmp.pdf")
        if k == "image":
            _image_pdf(path, tmp)
        elif k == "text":
            _text_pdf(read_text_file(path), path.name, tmp)
        elif k == "mail":
            info = parse_mail(path)
            if not (info.html and _html_mail_pdf(info, path.name, tmp)):
                _text_pdf(info.as_text(), path.name, tmp)
        elif k == "office":
            _office_pdf(path, tmp)
        os.replace(tmp, target)
        return target


def cleanup(max_age_days: int = 90) -> None:
    import time
    limit = time.time() - max_age_days * 86400
    for d in (preview_dir(),):
        for p in d.glob("*.pdf"):
            try:
                if p.stat().st_mtime < limit:
                    p.unlink()
            except OSError:
                pass


# ---------------------------------------------------------------- Bilder
def _image_pdf(path: Path, out: Path) -> None:
    s = path.suffix.lower()
    try:
        if s in (".heic", ".heif"):
            try:
                import pillow_heif
                from PIL import Image
            except ImportError as e:
                raise FormatProblem("HEIC-Bilder brauchen das Paket pillow-heif (pip install pillow-heif)") from e
            pillow_heif.register_heif_opener()
            import io
            buf = io.BytesIO()
            Image.open(path).convert("RGB").save(buf, "PNG")
            img = pymupdf.open(stream=buf.getvalue(), filetype="png")
        else:
            img = pymupdf.open(str(path))
        pdf = pymupdf.open("pdf", img.convert_to_pdf())
        pdf.save(str(out))
    except FormatProblem:
        raise
    except Exception as e:
        raise FormatProblem(f"Bild nicht lesbar: {e}") from e


# ---------------------------------------------------------------- Text
def read_text_file(path: Path) -> str:
    raw = path.read_bytes()
    s = path.suffix.lower()
    text = decode_bytes(raw)
    if s == ".rtf":
        return rtf_to_text(text)
    if s in (".html", ".htm"):
        return html_to_text(text)
    return text


def decode_bytes(raw: bytes) -> str:
    if raw.startswith(b"\xef\xbb\xbf"):
        return raw[3:].decode("utf-8", "replace")
    if raw.startswith((b"\xff\xfe", b"\xfe\xff")):
        return raw.decode("utf-16", "replace")
    try:
        return raw.decode("utf-8")
    except UnicodeDecodeError:
        return raw.decode("cp1252", "replace")


def html_to_text(text: str) -> str:
    from html.parser import HTMLParser

    class P(HTMLParser):
        BLOCK = {"p", "div", "br", "tr", "li", "h1", "h2", "h3", "h4", "h5", "h6", "table", "section"}

        def __init__(self):
            super().__init__(convert_charrefs=True)
            self.out, self.skip = [], 0

        def handle_starttag(self, tag, attrs):
            if tag in ("script", "style", "head"):
                self.skip += 1
            elif tag in self.BLOCK:
                self.out.append("\n")
            elif tag in ("td", "th"):
                self.out.append("  ")

        def handle_endtag(self, tag):
            if tag in ("script", "style", "head"):
                self.skip = max(0, self.skip - 1)
            elif tag in self.BLOCK:
                self.out.append("\n")

        def handle_data(self, data):
            if not self.skip:
                self.out.append(data)
    p = P()
    p.feed(text)
    t = "".join(p.out).replace("\xa0", " ")
    t = re.sub(r"[ \t]+", " ", t)
    return re.sub(r"\n\s*\n\s*\n+", "\n\n", t).strip()


def rtf_to_text(text: str) -> str:
    """Einfacher RTF-Leser (Text ohne Formatierung)."""
    out, stack, ignore = [], [], False
    i, n = 0, len(text)
    skip_dest = {"fonttbl", "colortbl", "stylesheet", "info", "pict", "header", "footer", "object",
                 "themedata", "datastore", "latentstyles", "listtable", "listoverridetable", "rsidtbl",
                 "generator", "xmlnstbl", "mmathPr"}
    while i < n:
        c = text[i]
        if c == "{":
            stack.append(ignore)
            i += 1
        elif c == "}":
            ignore = stack.pop() if stack else False
            i += 1
        elif c == "\\":
            m = re.match(r"\\([a-zA-Z]+)(-?\d+)? ?|\\'([0-9a-fA-F]{2})|\\(.)", text[i:])
            if not m:
                i += 1
                continue
            i += m.end()
            word, arg, hexc, sym = m.groups()
            if hexc and not ignore:
                out.append(bytes([int(hexc, 16)]).decode("cp1252", "replace"))
            elif sym:
                if sym == "*":
                    ignore = True
                elif not ignore and sym in "\\{}":
                    out.append(sym)
                elif not ignore and sym == "~":
                    out.append(" ")
            elif word:
                if word in skip_dest:
                    ignore = True
                elif ignore:
                    pass
                elif word in ("par", "line", "row"):
                    out.append("\n")
                elif word in ("tab", "cell"):
                    out.append("\t")
                elif word == "u" and arg:
                    out.append(chr(int(arg) % 65536))
                    if i < n and text[i] == "?":
                        i += 1
        elif c in "\r\n":
            i += 1
        else:
            if not ignore:
                out.append(c)
            i += 1
    return re.sub(r"\n{3,}", "\n\n", "".join(out)).strip()


def _text_pdf(text: str, title: str, out: Path) -> None:
    """Text als einfache A4-Seiten (Vorschau und Erkennung)."""
    body = html.escape(text or "(kein Text)")
    doc_html = (f"<p style='font-family:sans-serif;font-size:8pt;color:#666'>{html.escape(title)}</p>"
                f"<pre style='font-family:monospace;font-size:9pt;white-space:pre-wrap'>{body}</pre>")
    try:
        story = pymupdf.Story(html=doc_html)
        writer = pymupdf.DocumentWriter(str(out))
        rect = pymupdf.paper_rect("a4")
        where = rect + (50, 50, -50, -50)
        more = True
        while more:
            dev = writer.begin_page(rect)
            more, _ = story.place(where)
            story.draw(dev)
            writer.end_page()
        writer.close()
    except Exception:                               # Rueckfall ohne Story
        doc = pymupdf.open()
        lines = (text or "(kein Text)").splitlines() or [""]
        for k in range(0, len(lines), 60):
            page = doc.new_page()
            page.insert_text((50, 60), "\n".join(lines[k:k + 60]), fontsize=9, fontname="cour")
        doc.save(str(out))


# ---------------------------------------------------------------- Office
OFFICE_TIMEOUT = 90          # Sekunden je Office-Datei; danach wird das Office-Programm beendet
_office_lock = threading.Lock()
last_office_problem = ""     # Grund, wenn Office nicht verwendet werden konnte (Meldung)


def _office_pdf(path: Path, out: Path) -> None:
    """Originalgetreu ueber Microsoft Office (Windows), sonst Text der Datei."""
    if os.name == "nt" and not _office_failed(path):
        try:
            if _office_com_guarded(path, out):
                return
        except Exception:
            pass                                    # z. B. Office fehlt: Text-Vorschau
    text = office_text(path)
    _text_pdf(text, path.name, out)


def _failed_path() -> Path:
    return _data_dir() / "office_haenger.json"


def _office_failed(path: Path) -> bool:
    """Hat Office bei genau dieser Datei (gleiche Groesse/Zeit) schon einmal nicht geantwortet?"""
    try:
        return _stamp_key(path) in json.loads(_failed_path().read_text(encoding="utf-8"))
    except (OSError, ValueError, TypeError):
        return False


def _remember_failed(path: Path) -> None:
    """Datei merken, damit Office nicht bei jedem Start erneut haengt (danach: Text-Vorschau)."""
    try:
        data = json.loads(_failed_path().read_text(encoding="utf-8"))
        data = data if isinstance(data, dict) else {}
    except (OSError, ValueError):
        data = {}
    data[_stamp_key(path)] = {"datei": str(path), "zeit": time.strftime("%Y-%m-%d %H:%M:%S")}
    try:
        _failed_path().write_text(json.dumps(data, ensure_ascii=False, indent=1), encoding="utf-8")
    except OSError:
        pass


def _office_com_guarded(path: Path, out: Path, timeout: float | None = None) -> bool:
    """Office-Umwandlung mit Zeitlimit.

    Office wartet bei einem unsichtbaren Dialog (Passwort, Makros, 'Datei gesperrt', Reparatur, Lizenz) sonst
    ewig - und die App mit. Laeuft die Umwandlung laenger als OFFICE_TIMEOUT, werden die per Automation
    gestarteten Office-Prozesse dieses Laufs beendet (nur solche mit '/automation' bzw. '-Embedding' in der
    Befehlszeile, gestartet nach Beginn der Umwandlung - ein vom Benutzer geoeffnetes Excel bleibt) und die
    Text-Vorschau verwendet. Umwandlungen laufen nacheinander.
    """
    global last_office_problem
    timeout = OFFICE_TIMEOUT if timeout is None else timeout
    with _office_lock:
        result: dict = {}
        started = time.time()

        def work():
            try:
                result["ok"] = _office_com_pdf(path, out)
            except Exception as e:                  # noqa: BLE001
                result["error"] = f"{type(e).__name__}: {e}"
        t = threading.Thread(target=work, daemon=True, name="office-pdf")
        t.start()
        t.join(timeout)
        if t.is_alive():
            last_office_problem = (f"{path.name}: Office antwortet nicht nach {timeout:.0f} s (Dialog? Passwort? "
                                   "Makros?) - Office beendet, Text-Vorschau verwendet")
            _remember_failed(path)
            _kill_automation_office(started)
            t.join(15)
            return False
        if result.get("error"):
            last_office_problem = f"{path.name}: {result['error']}"
        return bool(result.get("ok"))


def _kill_automation_office(since: float) -> list[int]:
    """Per Automation gestartete Office-Prozesse (seit 'since') beenden. Liefert die beendeten Prozess-Nummern."""
    if os.name != "nt":
        return []
    import subprocess
    stamp = time.strftime("%Y-%m-%dT%H:%M:%S", time.localtime(since - 2))
    ps = ("Get-CimInstance Win32_Process | Where-Object { $_.Name -in 'EXCEL.EXE','WINWORD.EXE','POWERPNT.EXE' "
          "-and $_.CommandLine -match 'automation|embedding' -and $_.CreationDate -ge [datetime]'" + stamp +
          "' } | ForEach-Object { $_.ProcessId }")
    try:
        res = subprocess.run(["powershell", "-NoProfile", "-NonInteractive", "-Command", ps], capture_output=True,
                             text=True, timeout=30, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        pids = [int(x) for x in res.stdout.split() if x.strip().isdigit()]
    except Exception:
        return []
    for pid in pids:
        try:
            subprocess.run(["taskkill", "/F", "/T", "/PID", str(pid)], capture_output=True, timeout=15,
                           creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        except Exception:
            pass
    return pids


def _office_com_pdf(path: Path, out: Path) -> bool:
    try:
        import pythoncom
        import win32com.client
    except ImportError:
        return False
    s = path.suffix.lower()
    pythoncom.CoInitialize()
    try:
        src, dst = str(path.resolve()), str(out.resolve())
        if s in WORD or s == ".rtf":
            app = win32com.client.DispatchEx("Word.Application")
            app.Visible, app.DisplayAlerts = False, 0
            try:
                app.AutomationSecurity = 3                       # Makros aus, keine Makro-Rueckfrage
            except Exception:
                pass
            try:
                # Passwort '' statt Abfrage: geschuetzte Dateien geben sofort einen Fehler (-> Text-Vorschau)
                doc = app.Documents.Open(src, ConfirmConversions=False, ReadOnly=True, AddToRecentFiles=False,
                                         PasswordDocument="", WritePasswordDocument="", Visible=False,
                                         NoEncodingDialog=True, OpenAndRepair=False)
                doc.ExportAsFixedFormat(dst, 17)                # wdExportFormatPDF
                doc.Close(0)
            finally:
                app.Quit(0)
            return out.exists()
        if s in EXCEL:
            app = win32com.client.DispatchEx("Excel.Application")
            app.Visible, app.DisplayAlerts = False, False
            for prop, val in (("AutomationSecurity", 3), ("AskToUpdateLinks", False), ("EnableEvents", False),
                              ("ScreenUpdating", False)):
                try:
                    setattr(app, prop, val)
                except Exception:
                    pass
            try:
                wb = app.Workbooks.Open(src, UpdateLinks=0, ReadOnly=True, AddToMru=False, Password="",
                                        WriteResPassword="", IgnoreReadOnlyRecommended=True, Notify=False,
                                        CorruptLoad=0)
                wb.ExportAsFixedFormat(0, dst)                  # xlTypePDF
                wb.Close(False)
            finally:
                app.Quit()
            return out.exists()
        if s in POWERPOINT:
            app = win32com.client.DispatchEx("PowerPoint.Application")
            try:
                app.AutomationSecurity = 3
            except Exception:
                pass
            try:
                pres = app.Presentations.Open(src, ReadOnly=True, WithWindow=False)
                pres.SaveAs(dst, 32)                            # ppSaveAsPDF
                pres.Close()
            finally:
                app.Quit()
            return out.exists()
    finally:
        pythoncom.CoUninitialize()
    return False


def _xml_text(data: bytes, para_tags: tuple[str, ...], text_tags: tuple[str, ...], tab_tags=()) -> str:
    import xml.etree.ElementTree as ET
    root = ET.fromstring(data)
    out: list[str] = []

    def local(tag: str) -> str:
        return tag.rsplit("}", 1)[-1]

    def walk(el):
        t = local(el.tag)
        if t in text_tags and el.text:
            out.append(el.text)
        elif t in tab_tags:
            out.append("\t")
        elif t in ("br", "cr", "line-break"):
            out.append("\n")
        for ch in el:
            walk(ch)
            if ch.tail and local(ch.tag) in ("span", "s", "tab", "a"):
                out.append(ch.tail)
        if t in para_tags:
            out.append("\n")
    walk(root)
    return "".join(out)


def office_text(path: Path) -> str:
    """Text einer Office-Datei ohne Office (OOXML, OpenDocument, .xls)."""
    import zipfile
    s = path.suffix.lower()
    try:
        if s in (".docx", ".docm", ".dotx"):
            with zipfile.ZipFile(path) as z:
                parts = ["word/document.xml"] + sorted(n for n in z.namelist()
                                                       if re.match(r"word/(header|footer)\d*\.xml", n))
                return "\n".join(_xml_text(z.read(p), ("p",), ("t",), ("tab",)) for p in parts if p in z.namelist())
        if s in (".xlsx", ".xlsm"):
            return _xlsx_text(path)
        if s == ".pptx":
            with zipfile.ZipFile(path) as z:
                slides = sorted((n for n in z.namelist() if re.match(r"ppt/slides/slide\d+\.xml$", n)),
                                key=lambda n: int(re.search(r"(\d+)", n.rsplit("/", 1)[1]).group(1)))
                return "\n\n".join(f"Folie {k}\n" + _xml_text(z.read(n), ("p",), ("t",))
                                   for k, n in enumerate(slides, 1))
        if s in (".odt", ".ods", ".odp"):
            with zipfile.ZipFile(path) as z:
                return _xml_text(z.read("content.xml"), ("p", "h", "table-row"), ("p", "h", "span", "a"),
                                 ("table-cell", "tab"))
        if s == ".xls":
            try:
                import xlrd
            except ImportError as e:
                raise FormatProblem("Alte Excel-Dateien (.xls) brauchen Microsoft Excel oder das Paket xlrd") from e
            book = xlrd.open_workbook(str(path))
            out = []
            for sh in book.sheets():
                out.append(f"Blatt {sh.name}")
                for r in range(sh.nrows):
                    out.append("\t".join(str(c.value) for c in sh.row(r)).rstrip())
            return "\n".join(out)
    except FormatProblem:
        raise
    except Exception as e:
        raise FormatProblem(f"Office-Datei nicht lesbar: {e}") from e
    raise FormatProblem(f"{s}-Dateien brauchen Microsoft Office (Word/Excel/PowerPoint) zum Lesen")


def _xlsx_text(path: Path) -> str:
    import xml.etree.ElementTree as ET
    import zipfile
    ns = "{http://schemas.openxmlformats.org/spreadsheetml/2006/main}"
    with zipfile.ZipFile(path) as z:
        shared = []
        if "xl/sharedStrings.xml" in z.namelist():
            for si in ET.fromstring(z.read("xl/sharedStrings.xml")).iter(ns + "si"):
                shared.append("".join(t.text or "" for t in si.iter(ns + "t")))
        names = {}
        if "xl/workbook.xml" in z.namelist():
            for k, sh in enumerate(ET.fromstring(z.read("xl/workbook.xml")).iter(ns + "sheet"), 1):
                names[k] = sh.get("name")
        sheets = sorted((n for n in z.namelist() if re.match(r"xl/worksheets/sheet\d+\.xml$", n)),
                        key=lambda n: int(re.search(r"sheet(\d+)", n).group(1)))
        out = []
        for n in sheets:
            k = int(re.search(r"sheet(\d+)", n).group(1))
            out.append(f"Blatt {names.get(k, k)}")
            for row in ET.fromstring(z.read(n)).iter(ns + "row"):
                cells = []
                for c in row.iter(ns + "c"):
                    v = c.find(ns + "v")
                    t = c.get("t")
                    if t == "s" and v is not None:
                        cells.append(shared[int(v.text)])
                    elif t == "inlineStr":
                        cells.append("".join(x.text or "" for x in c.iter(ns + "t")))
                    else:
                        cells.append(v.text if v is not None and v.text else "")
                line = "\t".join(cells).rstrip()
                if line:
                    out.append(line)
        return "\n".join(out)


# ---------------------------------------------------------------- E-Mails
@dataclass
class MailInfo:
    subject: str = ""
    sender: str = ""
    to: str = ""
    date: datetime | None = None
    body: str = ""
    attachments: list = field(default_factory=list)     # [(Dateiname, bytes)]
    html: str = ""                                       # HTML-Fassung des Mailtexts (fuer die Vorschau)
    inline: dict = field(default_factory=dict)           # Content-ID -> (bytes, Dateiendung) fuer cid:-Bilder

    def header_text(self) -> str:
        d = self.date.strftime("%d.%m.%Y %H:%M") if self.date else ""
        return f"Von: {self.sender}\nAn: {self.to}\nDatum: {d}\nBetreff: {self.subject}"

    def as_text(self) -> str:
        att = ("\nAnhänge: " + ", ".join(n for n, _ in self.attachments)) if self.attachments else ""
        return f"{self.header_text()}{att}\n\n{self.body}"


def parse_mail(path: Path) -> MailInfo:
    s = path.suffix.lower()
    try:
        return _parse_eml(path.read_bytes()) if s == ".eml" else _parse_msg(path)
    except FormatProblem:
        raise
    except Exception as e:
        raise FormatProblem(f"E-Mail nicht lesbar: {e}") from e


def _parse_eml(raw: bytes) -> MailInfo:
    from email import policy
    from email.parser import BytesParser
    from email.utils import parsedate_to_datetime
    msg = BytesParser(policy=policy.default).parsebytes(raw)
    info = MailInfo(str(msg.get("subject", "") or ""), str(msg.get("from", "") or ""), str(msg.get("to", "") or ""))
    try:
        info.date = parsedate_to_datetime(msg["date"]) if msg.get("date") else None
    except (TypeError, ValueError):
        info.date = None
    plain = msg.get_body(preferencelist=("plain",))
    html_part = msg.get_body(preferencelist=("html",))
    if html_part is not None:
        try:
            info.html = html_part.get_content()
        except (LookupError, ValueError):
            info.html = decode_bytes(html_part.get_payload(decode=True) or b"")
    if plain is not None:
        try:
            info.body = plain.get_content()
        except (LookupError, ValueError):
            info.body = decode_bytes(plain.get_payload(decode=True) or b"")
    if not info.body.strip() and info.html:
        info.body = html_to_text(info.html)
    referenced = _cids(info.html)
    for part in msg.walk():                         # eingebettete Bilder (cid:) fuer die Vorschau
        cid = (part.get("Content-ID") or "").strip().strip("<>")
        if cid and part.get_content_maintype() == "image":
            data = part.get_payload(decode=True)
            if data:
                info.inline[cid] = (data, part.get_content_subtype() or "png")
    for part in msg.iter_attachments():
        cid = (part.get("Content-ID") or "").strip().strip("<>")
        if cid and cid in referenced:
            continue                                # Bild im Mailtext, kein eigener Anhang
        name = part.get_filename()
        if part.get_content_type() == "message/rfc822" and not name:
            name = "Weitergeleitet.eml"
        if not name:
            continue
        payload = part.get_payload(decode=True)
        if payload is None and part.get_content_type() == "message/rfc822":
            inner = part.get_payload()
            payload = (inner[0] if isinstance(inner, list) else inner).as_bytes()
        if payload:
            info.attachments.append((name, payload))
    return info


def _parse_msg(path: Path) -> MailInfo:
    try:
        import extract_msg
    except ImportError as e:
        raise FormatProblem("Outlook-Mails (.msg) brauchen das Paket extract-msg (pip install extract-msg)") from e
    m = extract_msg.openMsg(str(path))
    try:
        info = MailInfo(m.subject or "", m.sender or "", m.to or "")
        try:
            info.date = m.date if isinstance(m.date, datetime) else None
        except Exception:
            info.date = None
        body = m.body or ""
        try:
            hb = m.htmlBody                          # auch aus RTF eingebettetes HTML (Outlook)
        except Exception:
            hb = None
        if hb:
            info.html = hb.decode("utf-8", "replace") if isinstance(hb, bytes) else str(hb)
        if not body.strip() and info.html:
            body = html_to_text(info.html)
        info.body = body
        referenced = _cids(info.html)
        for a in m.attachments:
            name = getattr(a, "longFilename", None) or getattr(a, "shortFilename", None) or getattr(a, "name", None)
            data = getattr(a, "data", None)
            cid = str(getattr(a, "cid", None) or getattr(a, "contentId", None) or "").strip("<>")
            if cid and cid in referenced and isinstance(data, (bytes, bytearray)):
                info.inline[cid] = (bytes(data), (Path(name).suffix.lstrip(".") if name else "") or "png")
                continue
            if hasattr(data, "exportBytes"):                   # angehaengte Mail
                try:
                    data = data.exportBytes()
                    name = (name or "Weitergeleitet") + ("" if str(name).lower().endswith(".msg") else ".msg")
                except Exception:
                    data = None
            if name and isinstance(data, (bytes, bytearray)) and data:
                info.attachments.append((name, bytes(data)))
        return info
    finally:
        m.close()


def _cids(html_text: str) -> set[str]:
    return {m.strip() for m in re.findall(r"cid:([^\"'\s>)]+)", html_text or "", re.I)}


_DROP_BLOCKS = re.compile(r"<(script|head|title|iframe|object|embed|form|noscript|svg)\b.*?</\1\s*>", re.I | re.S)
_DROP_TAGS = re.compile(r"<(link|meta|base|input|button|select|textarea)\b[^>]*>", re.I)
_CSS_AT = re.compile(r"@(media|import|font-face|supports|keyframes)[^{;]*(\{(?:[^{}]|\{[^{}]*\})*\}|;)", re.I)
_IMG = re.compile(r"<img\b[^>]*>", re.I)


def _clean_html(html_text: str, inline: dict, archive) -> str:
    """HTML fuer die Vorschau: ohne Skripte/Formulare, ohne Bilder aus dem Internet (Datenschutz,
    Zaehlpixel); eingebettete Bilder (cid:, data:) werden angezeigt."""
    import base64
    styles = "\n".join(re.findall(r"<style\b[^>]*>(.*?)</style\s*>", html_text, re.I | re.S))
    t = _DROP_BLOCKS.sub("", html_text)
    t = re.sub(r"<style\b[^>]*>.*?</style\s*>", "", t, flags=re.I | re.S)
    t = _DROP_TAGS.sub("", t)
    t = re.sub(r"\sbackground\s*=\s*([\"']).*?\1", "", t, flags=re.I)
    t = re.sub(r"url\([^)]*\)", "none", t, flags=re.I)
    counter = [0]

    def img(m):
        tag = m.group(0)
        src = re.search(r"\ssrc\s*=\s*([\"'])(.*?)\1", tag, re.I | re.S)
        alt = re.search(r"\salt\s*=\s*([\"'])(.*?)\1", tag, re.I | re.S)
        name = None
        if src:
            v = html.unescape(src.group(2).strip())
            if v.lower().startswith("cid:") and v[4:] in inline:
                data, ext = inline[v[4:]]
                counter[0] += 1
                name = f"bild{counter[0]}.{re.sub(r'[^a-z0-9]', '', ext.lower()) or 'png'}"
                archive.add(data, name)
            elif v.lower().startswith("data:image/") and ";base64," in v:
                try:
                    data = base64.b64decode(v.split(",", 1)[1])
                    counter[0] += 1
                    name = f"bild{counter[0]}.{v[11:v.index(';')].split('+')[0] or 'png'}"
                    archive.add(data, name)
                except (ValueError, TypeError):
                    name = None
        if not name:                                 # Bild aus dem Internet: nicht laden
            return html.escape(alt.group(2)) if alt and alt.group(2).strip() else ""
        rest = re.sub(r"\ssrc\s*=\s*([\"']).*?\1", "", tag[4:], flags=re.I | re.S)
        return f'<img src="{name}"{rest}'.replace("/>", ">")
    t = _IMG.sub(img, t)
    m = re.search(r"<body\b[^>]*>(.*)</body\s*>", t, re.I | re.S)
    body = m.group(1) if m else re.sub(r"</?html\b[^>]*>", "", t, flags=re.I)
    css = _CSS_AT.sub("", styles)
    return f"<style>{css}</style>" if css.strip() else "", body


def _mail_header_html(info: "MailInfo", title: str) -> str:
    d = info.date.strftime("%d.%m.%Y %H:%M") if info.date else ""
    rows = [("Von", info.sender), ("An", info.to), ("Datum", d), ("Betreff", info.subject)]
    if info.attachments:
        rows.append(("Anhänge", ", ".join(n for n, _ in info.attachments)))
    cells = "".join(f"<tr><td style='color:#555;padding-right:8px'>{k}:</td><td>{html.escape(v or '')}</td></tr>"
                    for k, v in rows)
    return (f"<div style='font-family:sans-serif;font-size:9pt;background:#eef2f7;padding:6px;margin-bottom:10px'>"
            f"<div style='color:#666;font-size:8pt'>{html.escape(title)}</div><table>{cells}</table></div>")


def _words(text: str) -> list[str]:
    return re.findall(r"\w+", text.lower())


def _html_mail_pdf(info: "MailInfo", title: str, out: Path) -> bool:
    """HTML-Mail wie im Mailprogramm darstellen (Tabellen, Fettschrift, eingebettete Bilder).

    Breite Mails (Newsletter-Layout 600-800 px) bekommen breitere Seiten, damit nichts abgeschnitten wird.
    Liefert False, wenn die Darstellung nicht gelingt (dann Text-Vorschau).
    """
    import io
    try:
        expected = set(_words(html_to_text(info.html)))
        best = None
        for width in (595, 760, 960, 1240):
            archive = pymupdf.Archive()
            css, body = _clean_html(info.html, info.inline, archive)
            doc_html = f"{css}{_mail_header_html(info, title)}<div>{body}</div>"
            # im Speicher schreiben: unter Windows hielt der DocumentWriter die Zwischendatei noch offen, das
            # Umbenennen scheiterte und die Mail kam ohne Bilder als reine Text-Vorschau
            buf = io.BytesIO()
            story = pymupdf.Story(html=doc_html, archive=archive)
            writer = pymupdf.DocumentWriter(buf)
            rect = pymupdf.Rect(0, 0, width, width * 1.414)
            where = rect + (36, 36, -36, -36)
            more, pages = True, 0
            while more and pages < 200:
                dev = writer.begin_page(rect)
                more, _ = story.place(where)
                story.draw(dev)
                writer.end_page()
                pages += 1
            writer.close()
            data = buf.getvalue()
            with pymupdf.open(stream=data, filetype="pdf") as d:
                got = set(_words(" ".join(p.get_text() for p in d)))
                right = max((w[2] for p in d for w in p.get_text("words")), default=0)
            share = len(expected & got) / max(len(expected), 1)
            if right > width - 40:                     # Text reicht bis an den Rand: evtl. abgeschnitten
                share -= 0.05
            if best is None or share > best[0]:
                best = (share, data)
            if share >= 0.97:                          # alles sichtbar
                break
        if best is None or best[0] < 0.6:
            return False
        out.write_bytes(best[1])
        return True
    except Exception as e:
        debuglog.log("HTML-Mail nicht darstellbar", fehler=f"{type(e).__name__}: {e}")
        return False


_SMALL_IMAGE = 15_000          # kleinere Bilder in Mails sind meist Logos/Signaturen


def _safe_name(name: str) -> str:
    name = re.sub(r'[<>:"/\\|?*\x00-\x1f]', "_", Path(name).name).strip(" .") or "Anhang"
    return name[:120]


def extract_attachments(mail: Path, info: MailInfo | None = None, origin: Path | None = None) -> list[Path]:
    """Anhaenge auspacken (einmal je Mail-Fassung). Liefert die Dateien, die erkannt werden koennen.

    Kleine Bilder (Logos, Signaturen) werden uebersprungen. origin: Pfad der Mail im Eingang (fuer das
    Archivieren); bei lokaler Kopie (Netzlaufwerk) unterscheidet er sich vom gelesenen Pfad.
    """
    info = info or parse_mail(mail)
    d = attachments_dir() / f"{mail.stem[:40]}_{_stamp_key(mail)}"
    manifest = d / "_mail.json"
    if not manifest.exists():
        d.mkdir(parents=True, exist_ok=True)
        used: set[str] = set()
        files = []
        for name, data in info.attachments:
            safe = _safe_name(name)
            base, ext = os.path.splitext(safe)
            k = 2
            while safe.lower() in used:
                safe = f"{base}_{k}{ext}"
                k += 1
            used.add(safe.lower())
            if kind(safe) == "image" and len(data) < _SMALL_IMAGE:
                continue
            (d / safe).write_bytes(data)
            files.append(safe)
        manifest.write_text(json.dumps({"mail": str(origin or mail), "dateien": files}, ensure_ascii=False),
                            encoding="utf-8")
    data = json.loads(manifest.read_text(encoding="utf-8"))
    if origin and data.get("mail") != str(origin):
        data["mail"] = str(origin)
        manifest.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
    return [d / f for f in data.get("dateien", []) if (d / f).exists() and is_supported(d / f)]


def origin_of(path: Path) -> Path:
    """Fuer einen ausgepackten Anhang: die Mail im Eingang; sonst die Datei selbst."""
    path = Path(path)
    if "anhaenge" not in path.parts:                 # schnell: kein ausgepackter Anhang
        return path
    try:
        if attachments_dir() in path.parents:
            manifest = path.parent / "_mail.json"
            data = json.loads(manifest.read_text(encoding="utf-8"))
            return origin_of(Path(data["mail"]))
    except (OSError, ValueError, KeyError):
        pass
    return path


def is_attachment(path: Path) -> bool:
    return origin_of(path) != Path(path)


def display_name(path: Path) -> str:
    """'Mail.msg › Rechnung.pdf' fuer Anhaenge, sonst der Dateiname."""
    o = origin_of(path)
    return f"{o.name} › {Path(path).name}" if o != Path(path) else Path(path).name


def body_relevant(info: MailInfo, has_documents: bool) -> bool:
    """Mailtext als eigenes Dokument? Immer ohne erkannte Anhaenge, sonst nur bei laengerem Text."""
    if not has_documents:
        return True
    text = re.split(r"\n(?:-- ?\n|Von: |From: |-----)", "\n" + (info.body or ""), maxsplit=1)[0]
    text = re.sub(r"\s+", " ", text).strip()
    return len(text) >= 300


def file_sha(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def copy_original(src: Path, target: Path) -> None:
    shutil.copy2(str(src), str(target))
