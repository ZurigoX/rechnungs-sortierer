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
- "leistung": kurze deutsche Bezeichnung der bezogenen Leistung oder des Produkts, 1 bis 5 Woerter,
  ohne Firmennamen, Datum oder Betrag. Beispiele: "Halbtax-Abo", "Dentalhygiene", "Internet-Abo",
  "Reifenwechsel", "Nebenkostenabrechnung 2025", "Hausratversicherung".
  Bei mehreren Leistungen die wichtigsten (max. 3) mit " + " verbinden.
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


def _schema(categories: list[str]) -> dict:
    return {
        "type": "object",
        "properties": {
            "leistung": {"type": "string"},
            "kategorie": {"type": "string", "enum": categories},
            "sicherheit": {"type": "number"},
        },
        "required": ["leistung", "kategorie", "sicherheit"],
    }


def _post(url: str, payload: dict, timeout: int) -> dict:
    req = urllib.request.Request(url, data=json.dumps(payload).encode("utf-8"),
                                 headers={"Content-Type": "application/json"})
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        return json.loads(resp.read().decode("utf-8"))


def suggest_service(text: str, categories: list[str], positions: list[Position] | None = None,
                    settings: Settings | None = None) -> ServiceGuess | None:
    """Fragt Ollama nach Leistung und Kategorie. Wirft OllamaUnavailable, wenn Ollama fehlt."""
    settings = settings or Settings.load()
    cats = list(categories) + ["Sonstiges"]
    pos = "\n".join(f"- {p.text}: {p.amount}" for p in (positions or [])[:15]) or "(keine erkannt)"
    payload = {
        "model": settings.ollama_model,
        "stream": False,
        "format": _schema(cats),
        "options": {"temperature": 0},
        "messages": [
            {"role": "system", "content": SYSTEM},
            {"role": "user", "content": PROMPT.format(categories=", ".join(cats), positions=pos,
                                                      text=text[:MAX_TEXT])},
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
    return parse_answer(data, cats)


def parse_answer(data: dict, categories: list[str]) -> ServiceGuess | None:
    try:
        ans = json.loads(data["message"]["content"])
    except (KeyError, TypeError, ValueError):
        return None
    if not isinstance(ans, dict):
        return None
    name = str(ans.get("leistung") or "").strip().strip("\"'.")
    if not name or len(name) > 60 or name.lower() in {"unbekannt", "keine", "sonstiges", "n/a"}:
        return None
    cat = ans.get("kategorie")
    cat = cat if cat in categories and cat != "Sonstiges" else None
    try:
        own = max(0.0, min(1.0, float(ans.get("sicherheit", 0.5))))
    except (TypeError, ValueError):
        own = 0.5
    return ServiceGuess(name, round(min(MAX_CONF, 0.3 + 0.3 * own), 2), "KI (Ollama)", category=cat)
