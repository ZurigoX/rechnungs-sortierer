"""KI-Vorschlag ueber lokales Ollama (offline, nichts verlaesst den Rechner).

- Textmodell (settings.ollama_model): liest den Text des Dokuments.
- Bildmodell (settings.ollama_vision_model, z. B. qwen2.5vl): sieht zusaetzlich das Bild der ersten Seite -
  versteht so auch Dokumente ohne Text (Scans, Fotos) und erkennt Logos.
- Beispiele: bereits korrigierte Dokumente (app.llm.examples) werden als Beispiele mitgegeben. So 'lernt' die
  KI aus den Korrekturen, ohne dass das Modell neu trainiert werden muss.
Das Ergebnis ist immer ein Vorschlag (hoechstens 60 % Sicherheit, gelb markiert).
"""
from __future__ import annotations

import base64
import contextlib
import json
import re
import threading
import urllib.error
import urllib.request
import time
from pathlib import Path

from app.recognition.service import Position, ServiceGuess
from app.settings import Settings

from app import debuglog

MAX_TEXT = 3000
MAX_CONF = 0.6

SYSTEM = (
    "Du liest Rechnungen und Belege aus der Schweiz. Bestimme, welche Leistung oder welches Produkt "
    "in Rechnung gestellt wurde. Antworte ausschliesslich mit JSON."
)
PROMPT = """Bestimme fuer das folgende Dokument:
- "dokumenttyp": genau einer aus dieser Liste: {doctypes}
- "ersteller": Name der Firma, Behoerde oder Person, die das Dokument erstellt hat (nur der Name,
  ohne Adresse, ohne Rechtsform-Zusaetze wie Strasse oder Ort). Nicht der Empfaenger, nicht ein
  Leistungserbringer, der nur in einer Tabelle aufgefuehrt ist. Leer, wenn unklar.
  Massgebend ist der Name im Logo bzw. Briefkopf oben auf der Seite: steht im Text ein anderer Name
  (z. B. eine Muttergesellschaft im Kleingedruckten oder nach einer Uebernahme), gilt das Logo.
- "leistung": kurze deutsche Bezeichnung der bezogenen Leistung oder des Produkts, 1 bis 5 Woerter,
  ohne Firmennamen, Datum oder Betrag. Beispiele: "Halbtax-Abo", "Dentalhygiene", "Internet-Abo",
  "Reifenwechsel", "Kreditkartenabrechnung", "Definitive Steuerrechnung 2025". Bei mehreren Leistungen
  die wichtigsten (max. 3) mit " + " verbinden. Leer bei Dokumenten ohne Leistung (z. B. Lebenslauf).
  Haeufig ist die Leistung die groesste Ueberschrift im oberen Teil der Seite (im Seitenaufbau mit
  "gross"/"GROSS" markiert) - aber nicht der Firmenname bzw. das Logo im Briefkopf, nicht die Adresse und
  nicht nur das Wort "Rechnung".
- "kategorie": genau eine aus dieser Liste: {categories}
- "nummer": Rechnungs- bzw. Dokumentnummer (nicht Kunden- oder Vertragsnummer), leer wenn keine.
- "datum": Datum des Dokuments im Format TT.MM.JJJJ, leer wenn unklar.
- "betrag": zu bezahlender Gesamtbetrag als Zahl mit Punkt (z. B. 56.45), leer wenn keiner.
- "waehrung": Waehrung des Betrags als Code (CHF, EUR, USD ...), leer wenn kein Betrag.
- "leistungsdatum": wann die Leistung erbracht wurde (Behandlungs-, Liefer-, Termindatum) im Format
  TT.MM.JJJJ, oder ein Zeitraum TT.MM.JJJJ-TT.MM.JJJJ (Abrechnungsperiode). Leer, wenn nicht angegeben.
- "zusatz": optionale kurze Praezisierung zur Leistung (1 bis 4 Woerter), z. B. die Behandlung bei einer
  Arztrechnung oder das reparierte Geraet. Leer, wenn es nichts Besonderes gibt.
{recipients}- "sicherheit": Zahl von 0 bis 1, wie sicher du bist.
{known}{examples}{layout}
Rechnungspositionen (Text und Betrag):
{positions}

Dokumenttext (gekuerzt):
\"\"\"
{text}
\"\"\"
"""


class OllamaUnavailable(Exception):
    """Server nicht erreichbar oder Modell fehlt - fuer den restlichen Lauf abschalten."""


LAYOUT_NOTE = """
Seitenaufbau der ersten Seite, Zeile fuer Zeile von oben nach unten (Lage auf der Seite | Schriftgroesse
im Vergleich zum Fliesstext, leer = normal | Text). Der Briefkopf mit dem Firmennamen steht meist oben,
der Empfaenger oben links oder rechts in normaler Schrift:
\"\"\"
{layout}
\"\"\"
"""


IMAGE_NOTE = ("\nDas Bild zeigt die erste Seite des Dokuments. Nutze es vor allem fuer Logo, Briefkopf und "
              "Aufbau - auch wenn unten kein oder wenig Text steht.\n")


RECIPIENTS_NOTE = ('- "empfaenger": an wen das Dokument gerichtet ist - genau einer aus dieser Liste: {names}. '
                   'Leer, wenn keiner passt.\n')


def _schema(categories: list[str], doctypes: list[str]) -> dict:
    return {
        "type": "object",
        "properties": {
            "waehrung": {"type": "string"},
            "leistungsdatum": {"type": "string"},
            "zusatz": {"type": "string"},
            "empfaenger": {"type": "string"},
            "dokumenttyp": {"type": "string", "enum": doctypes},
            "ersteller": {"type": "string"},
            "leistung": {"type": "string"},
            "kategorie": {"type": "string", "enum": categories},
            "nummer": {"type": "string"},
            "datum": {"type": "string"},
            "betrag": {"type": "string"},
            "sicherheit": {"type": "number"},
        },
        "required": ["dokumenttyp", "ersteller", "leistung", "kategorie", "sicherheit"],
    }


def page_image(pdf: Path, page_no: int = 1, max_px: int = 1400) -> str:
    """Seite als PNG (Base64) fuer das Bildmodell; laengste Seite hoechstens max_px Pixel."""
    import pymupdf
    with pymupdf.open(str(pdf)) as doc:
        page = doc[page_no - 1]
        zoom = max_px / max(page.rect.width, page.rect.height)
        pix = page.get_pixmap(matrix=pymupdf.Matrix(zoom, zoom), alpha=False)
        return base64.b64encode(pix.tobytes("png")).decode()


def region_image(pdf: Path, page_no: int, rect, min_px: int = 300) -> str:
    """Ausschnitt (z. B. markiertes Logo) als PNG (Base64), mind. min_px breit."""
    import pymupdf
    with pymupdf.open(str(pdf)) as doc:
        page = doc[page_no - 1]
        r = pymupdf.Rect(rect)
        zoom = max(2.0, min_px / max(r.width, 1))
        pix = page.get_pixmap(matrix=pymupdf.Matrix(zoom, zoom), clip=r, alpha=False)
        return base64.b64encode(pix.tobytes("png")).decode()


def _known_block(known: list[str] | None) -> str:
    if not known:
        return ""
    names = ", ".join(sorted(set(known), key=str.casefold)[:200])
    return ("Bekannte Ersteller (wenn einer passt, genau diesen Namen verwenden): " + names + "\n")


def _examples_block(examples: list[dict] | None) -> str:
    if not examples:
        return ""
    out = ["\nBeispiele bereits geprüfter Dokumente (so wurden sie richtig eingeordnet):"]
    for ex in examples:
        v = ex.get("werte", {})
        out.append(f"- Text: \"{ex.get('text', '')[:400]}\"\n  Richtig: " + json.dumps(
            {"dokumenttyp": v.get("Typ", ""), "ersteller": v.get("Lieferant", ""), "leistung": v.get("Leistung", ""),
             "kategorie": v.get("Leistungsart", ""), **({"zusatz": v["Zusatz"]} if v.get("Zusatz") else {})},
            ensure_ascii=False))
    return "\n".join(out) + "\n"


hidden_models: list[tuple[str, str]] = []    # zuletzt ausgeblendet: (Name, Grund)
model_digests: dict[str, str] = {}            # zuletzt gemeldet: Name -> Digest (aendert sich bei neuem Download)


def _is_local_url(url: str) -> bool:
    from urllib.parse import urlparse
    host = (urlparse(url).hostname or "").casefold()
    return host in ("localhost", "127.0.0.1", "::1", "0.0.0.0", "")


def why_unusable(entry: dict, local: bool = True, root=None) -> str:
    """Grund, warum ein Eintrag aus /api/tags hier nicht wirklich vorhanden ist ('' = vorhanden).

    Ollama listet auch Cloud-Modelle (laufen nicht auf diesem Rechner, brauchen Anmeldung und Internet) und
    Modelle, deren Download oder Kopie abgebrochen ist (Manifest da, Dateien fehlen)."""
    name = entry.get("name") or entry.get("model") or ""
    if entry.get("remote_host") or entry.get("remote_model") or re.search(r"(^|[-:])cloud$", name):
        return "Cloud-Modell (nicht auf diesem Rechner)"
    if local:
        from app.llm import modelpack
        if modelpack.files_complete(name, root) is False:
            return "unvollständig (Dateien fehlen – Download/Kopie abgebrochen?)"
    return ""


def list_models(settings: Settings, timeout: int = 5, everything: bool = False) -> list[str]:
    """Ollama-Modelle, die auf diesem Rechner wirklich vorhanden und vollstaendig sind (fuer die Auswahl).

    Ausgeblendet (siehe hidden_models): Cloud-Modelle und unvollstaendige Modelle. everything=True: alles,
    was Ollama meldet."""
    global hidden_models
    from app import debuglog
    t0 = time.time()
    try:
        with urllib.request.urlopen(settings.ollama_url.rstrip("/") + "/api/tags", timeout=timeout) as resp:
            data = json.loads(resp.read().decode("utf-8"))
    except (urllib.error.URLError, OSError, ValueError) as e:
        raise OllamaUnavailable(f"Ollama nicht erreichbar unter {settings.ollama_url}") from e
    local = _is_local_url(settings.ollama_url)
    root = None
    if local and not everything:
        try:
            from app.llm import modelpack
            root = modelpack.models_dir()               # einmal suchen, nicht je Modell
        except Exception:
            local = False
    names, hidden = [], []
    for m in data.get("models", []) or []:
        name = m.get("name", "") if isinstance(m, dict) else ""
        if not name:
            continue
        why = "" if everything else why_unusable(m, local, root)
        (hidden.append((name, why)) if why else names.append(name))
        if isinstance(m, dict) and m.get("digest"):
            model_digests[name] = str(m["digest"])
    hidden_models = sorted(hidden)
    debuglog.log("Ollama: Modell-Liste", sekunden=round(time.time() - t0, 3), modelle=len(names))
    return sorted(dict.fromkeys(names))


def hidden_text() -> str:
    """'2 Modelle ausgeblendet: x (Cloud-Modell …), y (unvollständig …)' oder ''."""
    if not hidden_models:
        return ""
    return (f"{len(hidden_models)} Modell{'e' if len(hidden_models) != 1 else ''} ausgeblendet: "
            + "; ".join(f"{n} ({w})" for n, w in hidden_models))


CAPS_FILE = "ki_faehigkeiten.json"


def cached_capabilities(settings: Settings, names: list[str], timeout: float = 3) -> dict[str, set[str] | None]:
    """Faehigkeiten mehrerer Modelle; gemerkt je Modell und Digest in ki_faehigkeiten.json - gefragt wird nur bei
    neuen oder neu geladenen Modellen (vorher list_models aufrufen, das liefert die Digests)."""
    import json as _json
    from app import debuglog
    from app.settings import data_dir
    path = data_dir() / CAPS_FILE
    try:
        cache = _json.loads(path.read_text(encoding="utf-8"))
        if not isinstance(cache, dict):
            cache = {}
    except (OSError, ValueError):
        cache = {}
    out: dict[str, set[str] | None] = {}
    asked = changed = 0
    for n in names:
        digest = model_digests.get(n, "")
        hit = cache.get(n)
        if isinstance(hit, dict) and digest and hit.get("digest") == digest and isinstance(hit.get("caps"), list):
            out[n] = set(hit["caps"])
            continue
        t0 = time.time()
        caps = model_capabilities(settings, n, timeout)
        asked += 1
        debuglog.log("Ollama: Faehigkeiten gefragt", modell=n, sekunden=round(time.time() - t0, 3),
                     ergebnis=sorted(caps) if caps is not None else "unbekannt")
        out[n] = caps
        if caps is not None and digest:
            cache[n] = {"digest": digest, "caps": sorted(caps)}
            changed += 1
    if changed:
        try:
            from app.fsutil import write_text
            write_text(path, _json.dumps(cache, indent=1, ensure_ascii=False))
        except Exception:
            try:
                path.write_text(_json.dumps(cache, indent=1, ensure_ascii=False), encoding="utf-8")
            except OSError:
                pass
    debuglog.log("Ollama: Faehigkeiten", modelle=len(names), gefragt=asked, gemerkt=len(names) - asked)
    return out


def model_capabilities(settings: Settings, name: str, timeout: float = 3) -> set[str] | None:
    """Faehigkeiten eines Modells laut Ollama (/api/show), z. B. {"completion", "vision", "thinking"}.

    None, wenn unbekannt (aeltere Ollama-Version oder Fehler) - dann wird das Modell normal verwendet.
    """
    try:
        data = _post(settings.ollama_url.rstrip("/") + "/api/show", {"model": name}, timeout)
    except (urllib.error.URLError, OSError, ValueError):
        return None
    caps = data.get("capabilities")
    return set(caps) if isinstance(caps, list) else None


class Cancelled(Exception):
    """KI-Anfrage abgebrochen (Esc, KI im Hintergrund beendet) - kein Fehler, kein Zeitlimit."""


class CancelToken:
    """Abbruch fuer KI-Anfragen eines Threads: cancel() trennt die offene Verbindung zu Ollama sofort - Ollama
    bricht die Berechnung dann ab (sonst rechnete es ohne Grafikkarte bis zum Zeitlimit weiter, bis 10 Min.)."""

    def __init__(self):
        self.cancelled = False
        self._socks: set = set()
        self._lock = threading.Lock()

    def cancel(self) -> None:
        import socket
        with self._lock:
            self.cancelled = True
            socks = list(self._socks)
        for sk in socks:
            try:
                sk.shutdown(socket.SHUT_RDWR)
            except OSError:
                pass

    def _add(self, sk) -> None:
        with self._lock:
            self._socks.add(sk)

    def _discard(self, sk) -> None:
        with self._lock:
            self._socks.discard(sk)


_TLS = threading.local()


@contextlib.contextmanager
def cancellable(token: CancelToken | None):
    """KI-Anfragen dieses Threads ueber token abbrechbar machen."""
    old = getattr(_TLS, "token", None)
    _TLS.token = token
    try:
        yield token
    finally:
        _TLS.token = old


def _post(url: str, payload: dict, timeout: int) -> dict:
    token = getattr(_TLS, "token", None)
    body = json.dumps(payload).encode("utf-8")
    if token is None:
        req = urllib.request.Request(url, data=body, headers={"Content-Type": "application/json"})
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            return json.loads(resp.read().decode("utf-8"))
    return _post_cancellable(url, body, timeout, token)


def _post_cancellable(url: str, body: bytes, timeout: int, token: CancelToken) -> dict:
    """Wie _post, aber mit eigener Verbindung, die token.cancel() von aussen trennen kann. Fehler wie urllib:
    Verbindungsaufbau -> URLError, Zeitlimit -> TimeoutError, HTTP-Fehler -> HTTPError."""
    import http.client
    import io
    import urllib.parse
    if token.cancelled:
        raise Cancelled()
    u = urllib.parse.urlsplit(url)
    conn = http.client.HTTPConnection(u.hostname or "127.0.0.1", u.port or 80, timeout=timeout)
    sock = None
    try:
        try:
            conn.connect()
        except OSError as e:
            raise urllib.error.URLError(e) from e
        sock = conn.sock
        token._add(sock)
        if token.cancelled:
            raise Cancelled()
        path = u.path + ("?" + u.query if u.query else "")
        try:
            conn.request("POST", path or "/", body, {"Content-Type": "application/json"})
            resp = conn.getresponse()
            data = resp.read()
        except (OSError, http.client.HTTPException) as e:
            if token.cancelled:
                raise Cancelled() from e
            if isinstance(e, http.client.HTTPException) and not isinstance(e, OSError):
                raise urllib.error.URLError(e) from e
            raise
        if token.cancelled:
            raise Cancelled()
        if resp.status >= 400:
            raise urllib.error.HTTPError(url, resp.status, resp.reason, resp.headers, io.BytesIO(data))
        return json.loads(data.decode("utf-8"))
    finally:
        if sock is not None:
            token._discard(sock)
        conn.close()


last_problem = ""          # Grund der letzten fehlgeschlagenen Anfrage (fuer Anzeige/Diagnose)
last_timeout = False       # letzte Anfrage ist am Zeitlimit gescheitert (zaehlt fuer das Abschalten im Lauf)


def _http_detail(e: Exception) -> str:
    """Fehlermeldung von Ollama aus einem HTTP-Fehler lesen ({"error": "..."})."""
    try:
        body = e.read().decode("utf-8", "replace")      # type: ignore[attr-defined]
        return json.loads(body).get("error", body)[:300]
    except Exception:
        return str(e)[:300]


def _chat(url: str, payload: dict, timeout: int) -> dict:
    """/api/chat ohne 'Nachdenken'.

    Neuere Modelle (qwen3-vl, qwen3.5 ...) denken sonst vor jeder Antwort lange nach - fuer das Auslesen
    eines Dokuments bringt das wenig und dauert ein Vielfaches. Kennt das Modell oder die Ollama-Version
    den Schalter nicht (Fehler 400), wird ohne ihn wiederholt. Steht das Nachdenken trotzdem in der
    Antwort (<think>...</think>), wird es abgeschnitten.
    """
    payload = dict(payload, think=False)
    try:
        data = _post(url, payload, timeout)
    except urllib.error.HTTPError as e:
        if e.code != 400:
            raise
        payload.pop("think")
        data = _post(url, payload, timeout)
    msg = data.get("message") or {}
    content = msg.get("content") or ""
    if "</think>" in content:
        msg["content"] = content.split("</think>", 1)[1].strip()
    return data


def build_prompt(text: str, categories: list[str], doctypes: list[str], positions=None, known=None,
                 examples=None, with_image: bool = False, layout: str = "", recipients=None) -> str:
    """layout: Seitenaufbau aus app.recognition.pagelayout.describe (Lage und Schriftgroesse je Zeile)."""
    pos = "\n".join(f"- {p.text}: {p.amount}" for p in (positions or [])[:15]) or "(keine erkannt)"
    return (PROMPT.format(categories=", ".join(categories), doctypes=", ".join(doctypes), positions=pos,
                          text=(text or "(kein Text - nur das Bild)")[:MAX_TEXT], known=_known_block(known),
                          examples=_examples_block(examples),
                          layout=LAYOUT_NOTE.format(layout=layout) if layout else "",
                          recipients=RECIPIENTS_NOTE.format(names=", ".join(recipients)) if recipients else "")
            + (IMAGE_NOTE if with_image else ""))


def suggest_service(text: str, categories: list[str], positions: list[Position] | None = None,
                    settings: Settings | None = None, doctypes: list[str] | None = None,
                    images: list[str] | None = None, known: list[str] | None = None,
                    examples: list[dict] | None = None, layout: str = "",
                    recipients: list[str] | None = None) -> ServiceGuess | None:
    """Fragt Ollama nach Dokumenttyp, Ersteller, Leistung, Kategorie, Nummer, Datum und Betrag.

    images: Seitenbilder (Base64-PNG) fuer das Bildmodell; ohne Bildmodell wird nur der Text geschickt.
    layout: Seitenaufbau (Zeilen mit Lage und Schriftgroesse), damit die KI Ueberschriften erkennt.
    Wirft OllamaUnavailable, wenn Ollama fehlt.
    """
    with debuglog.timed('KI-Anfrage', bilder=len(images or [])):
        settings = settings or Settings.load()
        cats = list(categories) + ["Sonstiges"]
        types = list(dict.fromkeys(list(doctypes or ["Rechnung"]) + ["Sonstiges"]))
        vision = bool(images) and bool(getattr(settings, "ollama_vision_model", ""))
        model = settings.ollama_vision_model if vision else settings.ollama_model
        user = {"role": "user", "content": build_prompt(text, cats, types, positions, known, examples, vision,
                                                                layout, recipients)}
        if vision:
            user["images"] = list(images)
        from app.llm import tuning
        payload = {
            "model": model,
            "stream": False,
            "format": _schema(cats, types),
            "options": {"temperature": 0, "num_ctx": tuning.context(settings)},
            "messages": [{"role": "system", "content": SYSTEM}, user],
        }
        if tuning.keep_alive(settings):
            payload["keep_alive"] = tuning.keep_alive(settings)
        timeout = tuning.timeout(settings)
        url = settings.ollama_url.rstrip("/") + "/api/chat"
        global last_problem, last_timeout
        last_problem, last_timeout = "", False
        try:
            data = _chat(url, payload, timeout)
        except urllib.error.HTTPError as e:
            if e.code == 404:
                raise OllamaUnavailable(f"Modell '{model}' nicht gefunden "
                                        f"(installieren: ollama pull {model})") from e
            detail = _http_detail(e)
            if e.code == 400:   # aeltere Ollama-Version ohne JSON-Schema: einfaches JSON verlangen
                payload["format"] = "json"
                try:
                    data = _chat(url, payload, timeout)
                except urllib.error.HTTPError as e2:
                    last_problem = f"Ollama-Fehler {e2.code}: {_http_detail(e2)} (vorher: {detail})"
                    return None
                except (urllib.error.URLError, OSError, ValueError) as e2:
                    last_problem = f"{type(e2).__name__}: {e2}"
                    return None
            else:
                last_problem = f"Ollama-Fehler {e.code} ({model}): {detail}"
                return None
        except (urllib.error.URLError, ConnectionError) as e:
            if isinstance(getattr(e, "reason", None), TimeoutError):
                last_problem, last_timeout = f"Zeitlimit {timeout} s ueberschritten ({model})", True
                return None
            raise OllamaUnavailable(f"Ollama nicht erreichbar unter {settings.ollama_url} "
                                    f"(laeuft die Ollama-App?)") from e
        except TimeoutError:
            last_problem, last_timeout = f"Zeitlimit {timeout} s ueberschritten ({model})", True
            return None
        except (OSError, ValueError) as e:
            last_problem = f"{type(e).__name__}: {e}"
            return None
        _learn_processor(settings, model)
        g = parse_answer(data, cats, types, recipients)
        if g:
            g.via_image = vision
        else:
            msg = (data or {}).get("message") or {}
            raw = (msg.get("content") or "").strip() or (msg.get("thinking") or "").strip()
            last_problem = ("Antwort ist kein lesbares JSON: " + raw[:200].replace("\n", " ")) if raw \
                else f"leere Antwort von {model}" + (f" ({data.get('done_reason')})" if data.get("done_reason") else "")
        return g


LOGO_PROMPT = ("Das Bild zeigt einen Ausschnitt eines Briefes oder einer Rechnung (meist ein Firmenlogo). "
               "Welche Firma, Behoerde oder Organisation ist das? Antworte nur mit JSON: "
               "{{\"name\": \"...\", \"sicherheit\": 0.0}}. Leer, wenn nicht erkennbar.\n{known}")


def identify_logo(image_b64: str, settings: Settings | None = None, known: list[str] | None = None) -> str:
    """Firma eines Logos (Bildmodell). '' wenn unklar. Wirft OllamaUnavailable."""
    settings = settings or Settings.load()
    model = getattr(settings, "ollama_vision_model", "")
    if not model:
        raise OllamaUnavailable("Kein Bildmodell eingestellt (Menü KI › Bildmodell)")
    from app.llm import tuning
    payload = {"model": model, "stream": False,
               "options": {"temperature": 0, "num_ctx": tuning.context(settings)},
               "format": {"type": "object", "properties": {"name": {"type": "string"},
                                                            "sicherheit": {"type": "number"}},
                          "required": ["name"]},
               "messages": [{"role": "user", "content": LOGO_PROMPT.format(known=_known_block(known)),
                             "images": [image_b64]}]}
    if tuning.keep_alive(settings):
        payload["keep_alive"] = tuning.keep_alive(settings)
    try:
        data = _chat(settings.ollama_url.rstrip("/") + "/api/chat", payload, tuning.timeout(settings))
    except urllib.error.HTTPError as e:
        if e.code == 404:
            raise OllamaUnavailable(f"Modell '{model}' nicht gefunden (installieren: ollama pull {model})") from e
        return ""
    except (urllib.error.URLError, ConnectionError) as e:
        raise OllamaUnavailable(f"Ollama nicht erreichbar unter {settings.ollama_url}") from e
    except (TimeoutError, OSError, ValueError):
        return ""
    try:
        ans = json.loads(data["message"]["content"])
        name = str(ans.get("name") or "").strip().strip("\"'.")
    except (KeyError, TypeError, ValueError, AttributeError):
        return ""
    return name if 2 <= len(name) <= 60 and name.lower() not in ("unbekannt", "keine", "none", "-") else ""


def _json_from(text: str):
    """JSON aus einer Modellantwort: auch in ```json ... ``` oder mit Text davor/danach."""
    text = (text or "").strip()
    if "</think>" in text:
        text = text.split("</think>", 1)[1].strip()
    try:
        return json.loads(text)
    except ValueError:
        pass
    m = re.search(r"\{.*\}", text, re.S)
    if m:
        try:
            return json.loads(m.group(0))
        except ValueError:
            return None
    return None


def _date(v: str) -> str:
    """TT.MM.JJJJ -> jjjj.mm.tt ('' wenn kein Datum)."""
    m = re.fullmatch(r"(\d{1,2})\.(\d{1,2})\.(\d{4})", (v or "").strip())
    return f"{m.group(3)}.{int(m.group(2)):02d}.{int(m.group(1)):02d}" if m else ""


def _service_date(v: str) -> str:
    """'TT.MM.JJJJ' oder 'TT.MM.JJJJ-TT.MM.JJJJ' -> 'jjjj.mm.tt' bzw. 'jjjj.mm.tt-jjjj.mm.tt'."""
    parts = [p.strip() for p in re.split(r"\s*(?:-|–|bis)\s*", (v or "").strip()) if p.strip()]
    dates = [_date(p) for p in parts]
    if len(dates) == 1 and dates[0]:
        return dates[0]
    if len(dates) == 2 and all(dates):
        return dates[0] if dates[0] == dates[1] else f"{dates[0]}-{dates[1]}"
    return ""


def parse_answer(data: dict, categories: list[str], doctypes: list[str] | None = None,
                 recipients: list[str] | None = None) -> ServiceGuess | None:
    try:
        msg = data["message"]
        ans = _json_from(msg.get("content") or "")
        if ans is None and msg.get("thinking"):           # manche Modelle antworten im Denk-Feld
            ans = _json_from(msg["thinking"])
    except (KeyError, TypeError, AttributeError):
        return None
    if not isinstance(ans, dict):
        return None
    empty = {"", "unbekannt", "keine", "sonstiges", "n/a", "-", "none"}
    name = str(ans.get("leistung") or "").strip().strip("\"'.")
    if len(name) > 60 or name.lower() in empty:
        name = ""
    cat = ans.get("kategorie")
    cat = cat if cat in categories and cat != "Sonstiges" else None
    dt = ans.get("dokumenttyp")
    dt = dt if doctypes and dt in doctypes else None
    sup = str(ans.get("ersteller") or "").strip().strip("\"'.")
    sup = sup if 2 <= len(sup) <= 60 and sup.lower() not in empty else None
    def field(key: str, limit: int = 40) -> str:
        v = str(ans.get(key) or "").strip()
        return v if v and len(v) <= limit and v.lower() not in empty else ""
    number, date, amount = field("nummer"), field("datum", 12), field("betrag", 20)
    import re as _re
    m = _re.fullmatch(r"(\d{1,2})\.(\d{1,2})\.(\d{4})", date)
    date = f"{m.group(3)}.{int(m.group(2)):02d}.{int(m.group(1)):02d}" if m else ""
    amount = amount.replace("'", "").replace(" ", "").replace(",", ".")
    amount = amount if _re.fullmatch(r"-?\d+(\.\d{1,2})?", amount) else ""
    if amount and "." not in amount:
        amount += ".00"
    elif amount and len(amount.split(".")[1]) == 1:
        amount += "0"
    if not (name or dt or sup or number or amount):
        return None
    try:
        own = max(0.0, min(1.0, float(ans.get("sicherheit", 0.5))))
    except (TypeError, ValueError):
        own = 0.5
    cur = field("waehrung", 5).upper()
    cur = cur if re.fullmatch(r"[A-Z]{3}", cur) else ""
    extra = field("zusatz", 40)
    rec = field("empfaenger", 60)
    if recipients:
        rec = next((r for r in recipients if r.casefold() == rec.casefold()), "")
    else:
        rec = ""
    return ServiceGuess(name, round(min(MAX_CONF, 0.3 + 0.3 * own), 2), "KI (Ollama)", category=cat,
                        doctype=dt, supplier=sup, number=number, date=date, amount=amount,
                        service_date=_service_date(field("leistungsdatum", 30)), currency=cur,
                        extra=extra if extra.casefold() != name.casefold() else "", recipient=rec)


def _same_model(a: str, b: str) -> bool:
    """'qwen2.5:7b' == 'qwen2.5:7b', 'gemma3' == 'gemma3:latest' - aber nicht 'qwen2.5' == 'qwen2.5vl:7b'."""
    norm = lambda n: n if ":" in n else n + ":latest"
    return bool(a and b) and norm(a.strip()) == norm(b.strip())


def loaded_models(settings: Settings, timeout: int = 5) -> list[dict] | None:
    """Geladene Modelle laut /api/ps (wie 'ollama ps'); None, wenn Ollama nicht antwortet."""
    try:
        with urllib.request.urlopen(settings.ollama_url.rstrip("/") + "/api/ps", timeout=timeout) as resp:
            data = json.loads(resp.read().decode("utf-8"))
    except (urllib.error.URLError, OSError, ValueError):
        return None
    models = data.get("models") if isinstance(data, dict) else None
    return [m for m in models if isinstance(m, dict)] if isinstance(models, list) else []


def gpu_share(entry: dict) -> float | None:
    """Anteil eines geladenen Modells im Grafikspeicher (0..1), None wenn unbekannt."""
    try:
        size, vram = float(entry.get("size") or 0), float(entry.get("size_vram") or 0)
    except (TypeError, ValueError):
        return None
    return vram / size if size else None


_checked_processor: set[str] = set()     # Modelle, fuer die /api/ps schon gefragt wurde (einmal je Programmstart)


def _learn_processor(settings: Settings, model: str) -> None:
    """Nach der ersten Antwort eines Modells: lief es auf der Grafikkarte? -> app.llm.tuning (CPU-Betrieb)."""
    if model in _checked_processor:
        return
    _checked_processor.add(model)
    try:
        from app.llm import tuning
        for m in loaded_models(settings, timeout=3) or []:
            if _same_model(str(m.get("name") or m.get("model") or ""), model):
                tuning.note_share(gpu_share(m))
                debuglog.log("Ollama: Prozessor", modell=model, anteil_gpu=gpu_share(m))
                return
    except Exception:
        pass


def processor_info(settings: Settings, timeout: int = 5) -> str:
    """Laufen die eingestellten Modelle auf der Grafikkarte? Liest /api/ps (wie 'ollama ps')."""
    wanted = [m for m in (settings.ollama_model, getattr(settings, "ollama_vision_model", "")) if m]
    out = []
    for m in loaded_models(settings, timeout) or []:
        name = str(m.get("name") or m.get("model") or "")
        if not any(_same_model(name, w) for w in wanted) or name in [o[0] for o in out]:
            continue
        share = gpu_share(m)
        if share is None:
            continue
        vram = float(m.get("size_vram") or 0)
        if share >= 0.99:
            out.append((name, f"{name} laeuft vollstaendig auf der GPU ({vram / 1e9:.1f} GB Grafikspeicher)"))
        elif share <= 0.01:
            out.append((name, f"{name} laeuft nur auf der CPU (keine GPU genutzt) - langsam"))
        else:
            out.append((name, f"{name} laeuft {share:.0%} auf der GPU, Rest auf der CPU (Grafikspeicher zu klein)"))
    return "; ".join(o[1] for o in out)


# ---------------------------------------------------------------- Modelle hinzufuegen / entfernen (KI-Menue)
MODEL_NAME = re.compile(r"^[\w.\-]+(?:/[\w.\-]+)*(?::[\w.\-]+)?$")
SUGGESTED = ["qwen3.5:4b", "qwen3.5:9b", "gemma3:4b", "qwen2.5vl:7b", "qwen2.5:7b"]


def pull_model(settings: Settings, name: str, progress=None, cancelled=lambda: False,
               timeout: int = 60) -> tuple[bool, str]:
    """Modell ueber die Ollama-API laden (wie 'ollama pull'). progress(status, fertig_bytes, gesamt_bytes).
    Liefert (ok, Meldung). Abbrechen: cancelled() -> True (der Download bleibt bei Ollama angefangen)."""
    name = (name or "").strip()
    if not MODEL_NAME.match(name):
        return False, f"Ungültiger Modellname: {name!r}"
    req = urllib.request.Request(settings.ollama_url.rstrip("/") + "/api/pull",
                                 data=json.dumps({"model": name, "stream": True}).encode(),
                                 headers={"Content-Type": "application/json"}, method="POST")
    last = ""
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            for raw in resp:
                if cancelled():
                    return False, f"{name}: abgebrochen"
                try:
                    msg = json.loads(raw.decode("utf-8"))
                except ValueError:
                    continue
                if msg.get("error"):
                    return False, f"{name}: {msg['error']}"
                last = msg.get("status", last)
                if progress:
                    progress(last, int(msg.get("completed") or 0), int(msg.get("total") or 0))
    except urllib.error.HTTPError as e:
        try:
            detail = json.loads(e.read().decode("utf-8")).get("error", "")
        except Exception:
            detail = ""
        return False, f"{name}: {detail or e}"
    except (urllib.error.URLError, OSError) as e:
        return False, f"Ollama nicht erreichbar unter {settings.ollama_url} ({e})"
    ok = last == "success"
    return ok, f"{name}: geladen" if ok else f"{name}: unvollständig ({last or 'keine Antwort'})"


def delete_model(settings: Settings, name: str, timeout: int = 30) -> tuple[bool, str]:
    """Modell aus Ollama entfernen (wie 'ollama rm'). Liefert (ok, Meldung)."""
    name = (name or "").strip()
    if not MODEL_NAME.match(name):
        return False, f"Ungültiger Modellname: {name!r}"
    req = urllib.request.Request(settings.ollama_url.rstrip("/") + "/api/delete",
                                 data=json.dumps({"model": name}).encode(),
                                 headers={"Content-Type": "application/json"}, method="DELETE")
    try:
        with urllib.request.urlopen(req, timeout=timeout):
            pass
    except urllib.error.HTTPError as e:
        return False, f"{name}: " + ("nicht gefunden" if e.code == 404 else str(e))
    except (urllib.error.URLError, OSError) as e:
        return False, f"Ollama nicht erreichbar unter {settings.ollama_url} ({e})"
    return True, f"{name}: entfernt"
