"""OCR ueber Tesseract. Sprachdaten liegen im eigenen tessdata-Ordner."""
from __future__ import annotations

import shutil
from contextlib import contextmanager
from pathlib import Path

from app.settings import Settings


class OcrUnavailable(RuntimeError):
    pass


def available_languages(settings: Settings) -> list[str]:
    langs = {p.stem for p in settings.tessdata_dir.glob("*.traineddata")}
    return sorted(langs)


def add_language(settings: Settings, traineddata_file: str | Path) -> str:
    """Kopiert eine heruntergeladene .traineddata-Datei in den eigenen Ordner."""
    src = Path(traineddata_file)
    if src.suffix != ".traineddata":
        raise ValueError("Erwartet wird eine .traineddata-Datei")
    shutil.copy2(src, settings.tessdata_dir / src.name)
    return src.stem


def _langs_in(folder: Path | None) -> set[str]:
    try:
        return {p.stem for p in Path(folder).glob("*.traineddata")} if folder else set()
    except OSError:
        return set()


def install_tessdata(settings: Settings) -> Path | None:
    """tessdata-Ordner der Tesseract-Installation (neben tesseract.exe bzw. TESSDATA_PREFIX)."""
    import os
    cands = []
    if os.environ.get("TESSDATA_PREFIX"):
        cands.append(Path(os.environ["TESSDATA_PREFIX"]))
    if settings.tesseract_cmd:
        exe = Path(settings.tesseract_cmd)
        cands += [exe.parent / "tessdata", exe.parent.parent / "share" / "tessdata"]
    return next((c for c in cands if _langs_in(c)), None)


def tessdata_for(settings: Settings, langs: str | None = None) -> Path | None:
    """Welcher tessdata-Ordner fuer diese Sprachen? None = der Standard der Tesseract-Installation.

    Tesseract kann nur EINEN Ordner benutzen. Der eigene (im Datenordner) wird nur genommen, wenn dort ALLE
    benoetigten Sprachen liegen - sonst die Installation (frueher reichte irgendeine Datei im eigenen Ordner,
    z. B. aus einem Datenpaket nur osd, und Deutsch/Englisch fehlten: 'Failed loading language deu')."""
    need = {x for x in (langs or settings.ocr_languages or "deu+eng").split("+") if x}
    own = settings.tessdata_dir
    have_own = _langs_in(own)
    if need <= have_own:
        return own
    inst = install_tessdata(settings)
    if inst is None or need <= _langs_in(inst):
        return None
    return own if len(need & have_own) > len(need & _langs_in(inst)) else None


_ENV_LOCK = __import__("threading").RLock()
_TLS = __import__("threading").local()


@contextmanager
def single_thread():
    """Tesseract ohne eigene Rechen-Threads (OMP_THREAD_LIMIT=1) - wenn mehrere Seiten gleichzeitig erkannt
    werden, ist das schneller als viele Threads je Prozess, die sich gegenseitig ausbremsen."""
    old = getattr(_TLS, "omp", None)
    _TLS.omp = "1"
    try:
        yield
    finally:
        _TLS.omp = old


def _env_hook() -> bool:
    """pytesseract startet tesseract.exe mit env=os.environ. Haken davor: je Thread eigene Umgebung (Sprachdaten-
    Ordner, Thread-Grenze) - so koennen mehrere Seiten gleichzeitig erkannt werden, ohne os.environ zu aendern."""
    try:
        import pytesseract.pytesseract as pt
    except ImportError:  # pragma: no cover
        return False
    if getattr(pt, "_rs_env_hook", False):
        return True
    orig = getattr(pt, "subprocess_args", None)
    if orig is None:  # pragma: no cover - andere pytesseract-Version
        return False

    def subprocess_args(*a, **k):
        kw = orig(*a, **k)
        extra = getattr(_TLS, "env", None)
        if extra:
            import os
            kw["env"] = {**os.environ, **extra}
        return kw
    pt.subprocess_args = subprocess_args
    pt.subprocess = _AbortableSubprocess(pt.subprocess)
    pt._rs_env_hook = True
    return True


class _AbortableSubprocess:
    """subprocess fuer pytesseract: jedes gestartete tesseract.exe wird beim Abbruch-Token des Threads angemeldet
    (app.cancel) - Esc beendet es sofort, statt die Seite fertig erkennen zu lassen (1-3 s, ohne OSD mehr)."""

    def __init__(self, real):
        self._real = real

    def __getattr__(self, name):
        return getattr(self._real, name)

    def Popen(self, *a, **k):  # noqa: N802 - Name wie subprocess.Popen
        from app import cancel
        tok = cancel.current()
        if tok is not None:
            tok.check()                           # schon abgebrochen: gar nicht erst starten
        proc = self._real.Popen(*a, **k)
        if tok is not None:
            tok.add_process(proc)
        return proc


def _with_tessdata(folder: Path | None, fn):
    """fn() mit TESSDATA_PREFIX=folder ausfuehren. Ueber die Umgebung statt '--tessdata-dir "..."': pytesseract
    zerlegt die Optionen unter Windows ohne Anfuehrungszeichen zu entfernen - Tesseract suchte dann in
    '"C:\\...\\tessdata"/deu.traineddata' (mit den Anfuehrungszeichen) und fand nichts.

    Die Umgebung gilt nur fuer den aufrufenden Thread (siehe _env_hook): frueher wurde os.environ unter einer
    Sperre geaendert - dann lief immer nur EINE Texterkennung, auch wenn mehrere Seiten gleichzeitig dran waren."""
    import os
    _env_hook()                                 # auch fuer den Abbruch (Esc) noetig, nicht nur fuer die Umgebung
    extra = {}
    if folder is not None:
        extra["TESSDATA_PREFIX"] = str(folder)
    if getattr(_TLS, "omp", None):
        extra["OMP_THREAD_LIMIT"] = _TLS.omp
    if not extra:
        return fn()
    if _env_hook():
        old = getattr(_TLS, "env", None)
        _TLS.env = extra
        try:
            return fn()
        finally:
            _TLS.env = old
    with _ENV_LOCK:                             # pragma: no cover - Rueckfall ohne Haken
        saved = {k: os.environ.get(k) for k in extra}
        os.environ.update(extra)
        try:
            return fn()
        finally:
            for k, v in saved.items():
                if v is None:
                    os.environ.pop(k, None)
                else:
                    os.environ[k] = v


def _tess_config(settings: Settings) -> str:
    return ""                                 # Sprachdaten-Ordner: siehe tessdata_for/_with_tessdata


def ocr_image_data(image, settings: Settings, language: str | None = None) -> tuple[str, list[tuple]]:
    """Texterkennung EINMAL: Text (Zeilen, Leerzeile zwischen Absaetzen - wie image_to_string) und die Woerter
    mit Lage in Bildpunkten [(links, oben, rechts, unten, Wort)].

    Vorher wurde jede Scan-Seite zweimal erkannt (Text, danach noch einmal fuer die Lage der Woerter) -
    bei langen Scans viele Minuten ohne sichtbaren Fortschritt."""
    try:
        import pytesseract
    except ImportError as e:  # pragma: no cover
        raise OcrUnavailable("pytesseract ist nicht installiert") from e
    if not settings.tesseract_cmd:
        raise OcrUnavailable("Tesseract nicht gefunden. Pfad in den Einstellungen setzen.")
    pytesseract.pytesseract.tesseract_cmd = settings.tesseract_cmd
    try:
        lang = language or settings.ocr_languages
        data = _with_tessdata(tessdata_for(settings, lang), lambda: pytesseract.image_to_data(
            image, lang=lang, config=_tess_config(settings), output_type=pytesseract.Output.DICT))
    except pytesseract.TesseractNotFoundError as e:
        raise OcrUnavailable(f"Tesseract nicht startbar: {settings.tesseract_cmd}") from e
    lines: list[list[str]] = []
    words: list[tuple] = []
    last_line = last_par = None
    for i, t in enumerate(data["text"]):
        t = (t or "").strip()
        if not t:
            continue
        try:
            if float(data["conf"][i]) < 0:
                continue
        except (TypeError, ValueError):
            pass
        par = (data["block_num"][i], data["par_num"][i])
        line = par + (data["line_num"][i],)
        if line != last_line:
            if last_par is not None and par != last_par:
                lines.append([])                         # Leerzeile zwischen Absaetzen
            lines.append([])
            last_line, last_par = line, par
        lines[-1].append(t)
        x, y, w, h = data["left"][i], data["top"][i], data["width"][i], data["height"][i]
        words.append((x, y, x + w, y + h, t))
    return "\n".join(" ".join(ln) for ln in lines), words


def ocr_image(image, settings: Settings, language: str | None = None) -> str:
    try:
        import pytesseract
    except ImportError as e:  # pragma: no cover
        raise OcrUnavailable("pytesseract ist nicht installiert") from e

    if not settings.tesseract_cmd:
        raise OcrUnavailable("Tesseract nicht gefunden. Pfad in den Einstellungen setzen.")
    pytesseract.pytesseract.tesseract_cmd = settings.tesseract_cmd
    try:
        return pytesseract.image_to_string(
            image, lang=language or settings.ocr_languages, config=_tess_config(settings)
        )
    except pytesseract.TesseractNotFoundError as e:
        raise OcrUnavailable(f"Tesseract nicht startbar: {settings.tesseract_cmd}") from e


def detect_rotation(image, settings: Settings, min_conf: float = 1.0) -> int:
    """Wie muss das Seitenbild gedreht werden, damit der Text aufrecht steht? (0, 90, 180, 270 Grad im
    Uhrzeigersinn; 0 auch, wenn Tesseract es nicht sicher sagt oder die Orientierungserkennung fehlt).

    Tesseract 'OSD' (osd.traineddata, beim Windows-Installer dabei; ca. 0.2 s je Seite)."""
    try:
        import pytesseract
    except ImportError:  # pragma: no cover
        return 0
    if not settings.tesseract_cmd:
        return 0
    pytesseract.pytesseract.tesseract_cmd = settings.tesseract_cmd
    cfg = "--psm 0 -c min_characters_to_try=5"
    try:
        osd = _with_tessdata(tessdata_for(settings, "osd"), lambda: pytesseract.image_to_osd(
            image, config=cfg, output_type=pytesseract.Output.DICT))
        rot, conf = int(osd.get("rotate", 0)) % 360, float(osd.get("orientation_conf", 0))
    except Exception as e:                  # zu wenig Text, OSD-Daten fehlen, ...
        from app import debuglog
        debuglog.log("Lage-Erkennung (OSD) nicht moeglich", fehler=f"{type(e).__name__}: {str(e)[:200]}")
        # z. B. Kassenzettel mit blassem Thermodruck: kopfueber eingezogen ist der haeufigste Fall -> nachpruefen
        if _reads_better(image, 180, settings):
            debuglog.log("Lage-Erkennung: kopfueber liest sich besser", drehen=180)
            return 180
        return 0
    from app import debuglog
    debuglog.log("Lage-Erkennung (OSD)", drehen=rot, sicherheit=round(conf, 2))
    if rot not in (90, 180, 270):
        return 0
    if conf >= min_conf:
        return rot
    if _reads_better(image, rot, settings):     # unsicher: nachpruefen statt verwerfen
        debuglog.log("Lage-Erkennung: gedreht liest sich besser", drehen=rot)
        return rot
    return 0


def _reads_better(image, rot: int, settings: Settings) -> bool:
    """Bei unsicherer Lage-Erkennung: liest die Texterkennung die gedrehte Seite deutlich besser?
    (Anzahl sicher erkannter Woerter, auf halber Groesse - schnell)."""
    try:
        import pytesseract
        small = image.reduce(2) if min(image.size) > 1200 else image

        def good(img) -> int:
            data = _with_tessdata(tessdata_for(settings), lambda: pytesseract.image_to_data(
                img, lang=settings.ocr_languages, output_type=pytesseract.Output.DICT))
            return sum(1 for t, c in zip(data["text"], data["conf"])
                       if t.strip() and len(t.strip()) > 2 and float(c) >= 70)
        now, turned = good(small), good(small.rotate(-rot, expand=True))
    except Exception:
        return False
    return turned >= 5 and turned > 1.5 * now
