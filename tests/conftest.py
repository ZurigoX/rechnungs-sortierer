import os, tempfile
from pathlib import Path

import pytest

# Tests duerfen nie die echte Datenbank/Einstellungen beruehren
os.environ["RS_DATA_DIR"] = tempfile.mkdtemp(prefix="rs_test_")
# ... und kein Fenster auf dem Bildschirm oeffnen (ein vergessener Dialog wuerde den Lauf sonst anhalten)
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

_TEST_HOME = Path(tempfile.mkdtemp(prefix="rs_test_home_"))


@pytest.fixture(autouse=True)
def _ohne_echtes_ollama(monkeypatch):
    """Ein installiertes Ollama mit Modellen auf dem Entwickler-PC darf die Tests nicht beeinflussen.

    Sonst findet z. B. 'Ganze App exportieren' die echten Modelle (Ollama unter 127.0.0.1:11434, Dateien unter
    %USERPROFILE%\\.ollama\\models, OLLAMA_MODELS in der Registry) und oeffnet den Modell-Dialog - der Test haengt.
    Tests, die Modelle brauchen, setzen OLLAMA_MODELS bzw. ollama_names selbst (ihr monkeypatch gilt danach).
    """
    from app.llm import modelpack, tuning
    monkeypatch.delenv("OLLAMA_MODELS", raising=False)
    monkeypatch.setenv("USERPROFILE", str(_TEST_HOME))
    monkeypatch.setenv("HOME", str(_TEST_HOME))
    monkeypatch.setattr(modelpack, "_registry_env", lambda name: [])
    monkeypatch.setattr(modelpack, "ollama_names", lambda timeout=3: None)
    # KI-Anpassung fuer Rechner ohne Grafikkarte: in den Tests wie mit Grafikkarte (unabhaengig vom Test-PC);
    # Tests zum CPU-Betrieb setzen ki_rechner bzw. tuning._hw_gpu selbst
    monkeypatch.setattr(tuning, "_hw_gpu", True)
    monkeypatch.setattr(tuning, "_seen_cpu", None)
