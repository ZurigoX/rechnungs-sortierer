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
import re
import shutil
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path

import pymupdf

PDF = {".pdf"}
MAIL = {".eml", ".msg"}
WORD = {".docx", ".docm", ".doc", ".odt", ".dotx"}
EXCEL = {".xlsx", ".xlsm", ".xls", ".ods"}
POWERPOINT = {".pptx", ".ppt", ".odp"}
OFFICE = WORD | EXCEL | POWERPOINT
TEXT = {".txt", ".csv", ".md", ".rtf", ".html", ".htm", ".log", ".tsv"}
IMAGE = {".jpg", ".jpeg", ".png", ".tif", ".tiff", ".bmp", ".gif", ".webp", ".heic", ".heif"}
SUPPORTED = PDF | MAIL | OFFICE | TEXT | IMAGE
PREVIEW_VERSION = 1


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
    try:
        st = path.stat()
        parts = [PREVIEW_VERSION, os.path.normcase(str(path.resolve())), st.st_size, st.st_mtime_ns, extra]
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
        return path
    target = preview_dir() / f"{path.stem[:40]}_{_stamp_key(path)}.pdf"
    if target.exists():
        return target
    tmp = target.with_suffix(".tmp.pdf")
    if k == "image":
        _image_pdf(path, tmp)
    elif k == "text":
        _text_pdf(read_text_file(path), path.name, tmp)
    elif k == "mail":
        _text_pdf(parse_mail(path).as_text(), path.name, tmp)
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
def _office_pdf(path: Path, out: Path) -> None:
    """Originalgetreu ueber Microsoft Office (Windows), sonst Text der Datei."""
    if os.name == "nt":
        try:
            if _office_com_pdf(path, out):
                return
        except Exception:
            pass                                    # z. B. Office fehlt: Text-Vorschau
    text = office_text(path)
    _text_pdf(text, path.name, out)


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
                doc = app.Documents.Open(src, ConfirmConversions=False, ReadOnly=True, AddToRecentFiles=False,
                                         Visible=False, NoEncodingDialog=True)
                doc.ExportAsFixedFormat(dst, 17)                # wdExportFormatPDF
                doc.Close(0)
            finally:
                app.Quit(0)
            return out.exists()
        if s in EXCEL:
            app = win32com.client.DispatchEx("Excel.Application")
            app.Visible, app.DisplayAlerts = False, False
            try:
                wb = app.Workbooks.Open(src, UpdateLinks=0, ReadOnly=True, AddToMru=False)
                wb.ExportAsFixedFormat(0, dst)                  # xlTypePDF
                wb.Close(False)
            finally:
                app.Quit()
            return out.exists()
        if s in POWERPOINT:
            app = win32com.client.DispatchEx("PowerPoint.Application")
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
    body = msg.get_body(preferencelist=("plain", "html"))
    if body is not None:
        text = body.get_content()
        info.body = html_to_text(text) if body.get_content_type() == "text/html" else text
    for part in msg.iter_attachments():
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
        if not body.strip() and getattr(m, "htmlBody", None):
            hb = m.htmlBody
            body = html_to_text(hb.decode("utf-8", "replace") if isinstance(hb, bytes) else hb)
        info.body = body
        for a in m.attachments:
            name = getattr(a, "longFilename", None) or getattr(a, "shortFilename", None) or getattr(a, "name", None)
            data = getattr(a, "data", None)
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
