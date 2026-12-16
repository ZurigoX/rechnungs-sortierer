"""KI-Vorschlag ueber lokales Ollama (offline, nichts verlaesst den Rechner).

Nur als Rueckfall, wenn die Regeln unsicher sind. Das Ergebnis ist immer ein Vorschlag
und wird mit hoechstens 60 % Sicherheit bewertet.
"""
from __future__ import annotations

import json
import urllib.error
import urllib.request

from app.recognition.service import Position, ServiceGuess
from app.settings import Settings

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
- "leistung": kurze deutsche Bezeichnung der bezogenen Leistung oder des Produkts, 1 bis 5 Woerter,
  ohne Firmennamen, Datum oder Betrag. Beispiele: "Halbtax-Abo", "Dentalhygiene", "Internet-Abo",
  "Reifenwechsel", "Kreditkartenabrechnung", "Definitive Steuerrechnung 2025". Bei mehreren Leistungen
  die wichtigsten (max. 3) mit " + " verbinden. Leer bei Dokumenten ohne Leistung (z. B. Lebenslauf).
- "kategorie": genau eine aus dieser Liste: {categories}
- "sicherheit": Zahl von 0 bis 1, wie sicher du bist.

Rechnungspositionen (Text und Betrag):
{positions}

Dokumenttext (gekuerzt):
\"\"\"
{text}
\"\"\"
"""


class OllamaUnavailable(Exception):
    """Server nicht erreichbar oder Modell fehlt - fuer den restlichen Lauf abschalten."""


def _schema(categories: list[str], doctypes: list[str]) -> dict:
    return {
        "type": "object",
        "properties": {
            "dokumenttyp": {"type": "string", "enum": doctypes},
            "ersteller": {"type": "string"},
            "leistung": {"type": "string"},
            "kategorie": {"type": "string", "enum": categories},
            "sicherheit": {"type": "number"},
        },
        "required": ["dokumenttyp", "ersteller", "leistung", "kategorie", "sicherheit"],
    }


def _post(url: str, payload: dict, timeout: int) -> dict:
    req = urllib.request.Request(url, data=json.dumps(payload).encode("utf-8"),
                                 headers={"Content-Type": "application/json"})
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        return json.loads(resp.read().decode("utf-8"))


def suggest_service(text: str, categories: list[str], positions: list[Position] | None = None,
                    settings: Settings | None = None, doctypes: list[str] | None = None) -> ServiceGuess | None:
    """Fragt Ollama nach Dokumenttyp, Ersteller, Leistung und Kategorie.

    Wirft OllamaUnavailable, wenn Ollama fehlt.
    """
    settings = settings or Settings.load()
    cats = list(categories) + ["Sonstiges"]
    types = list(dict.fromkeys(list(doctypes or ["Rechnung"]) + ["Sonstiges"]))
    pos = "\n".join(f"- {p.text}: {p.amount}" for p in (positions or [])[:15]) or "(keine erkannt)"
    payload = {
        "model": settings.ollama_model,
        "stream": False,
        "format": _schema(cats, types),
        "options": {"temperature": 0},
        "messages": [
            {"role": "system", "content": SYSTEM},
            {"role": "user", "content": PROMPT.format(categories=", ".join(cats), doctypes=", ".join(types),
                                                      positions=pos, text=text[:MAX_TEXT])},
        ],
    }
    url = settings.ollama_url.rstrip("/") + "/api/chat"
    try:
        data = _post(url, payload, settings.ollama_timeout)
    except urllib.error.HTTPError as e:
        if e.code == 404:
            raise OllamaUnavailable(f"Modell '{settings.ollama_model}' nicht gefunden "
                                    f"(installieren: ollama pull {settings.ollama_model})") from e
        if e.code == 400:   # aeltere Ollama-Version ohne JSON-Schema: einfaches JSON verlangen
            payload["format"] = "json"
            try:
                data = _post(url, payload, settings.ollama_timeout)
            except (urllib.error.URLError, OSError, ValueError):
                return None
        else:
            return None
    except (urllib.error.URLError, ConnectionError) as e:
        raise OllamaUnavailable(f"Ollama nicht erreichbar unter {settings.ollama_url} "
                                f"(laeuft die Ollama-App?)") from e
    except (TimeoutError, OSError, ValueError):
        return None
    return parse_answer(data, cats, types)


def parse_answer(data: dict, categories: list[str], doctypes: list[str] | None = None) -> ServiceGuess | None:
    try:
        ans = json.loads(data["message"]["content"])
    except (KeyError, TypeError, ValueError):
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
    if not (name or dt or sup):
        return None
    try:
        own = max(0.0, min(1.0, float(ans.get("sicherheit", 0.5))))
    except (TypeError, ValueError):
        own = 0.5
    return ServiceGuess(name, round(min(MAX_CONF, 0.3 + 0.3 * own), 2), "KI (Ollama)", category=cat,
                        doctype=dt, supplier=sup)


def processor_info(settings: Settings, timeout: int = 5) -> str:
    """Laeuft das Modell auf der Grafikkarte? Liest /api/ps (wie 'ollama ps')."""
    try:
        with urllib.request.urlopen(settings.ollama_url.rstrip("/") + "/api/ps", timeout=timeout) as resp:
            data = json.loads(resp.read().decode("utf-8"))
    except (urllib.error.URLError, OSError, ValueError):
        return ""
    for m in data.get("models", []):
        if not str(m.get("name", "")).startswith(settings.ollama_model.split(":")[0]):
            continue
        size, vram = m.get("size") or 0, m.get("size_vram") or 0
        if not size:
            return ""
        share = vram / size
        if share >= 0.99:
            return f"{m['name']} laeuft vollstaendig auf der GPU ({vram / 1e9:.1f} GB Grafikspeicher)"
        if share <= 0.01:
            return f"{m['name']} laeuft nur auf der CPU (keine GPU genutzt) - langsam"
        return f"{m['name']} laeuft {share:.0%} auf der GPU, Rest auf der CPU (Grafikspeicher zu klein)"
    return ""
