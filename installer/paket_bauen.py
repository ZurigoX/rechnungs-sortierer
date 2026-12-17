"""Installationspaket bauen (ohne Benutzerdaten):  python installer/paket_bauen.py [ZIELORDNER]

Gleich wie  python -m app.cli --app-export ZIEL --ohne-daten  (siehe app/bundle.py).
"""
from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from app.bundle import build, default_target  # noqa: E402


def main() -> None:
    out = Path(sys.argv[1]) if len(sys.argv) > 1 else Path(__file__).resolve().parent.parent / "dist"
    out.mkdir(parents=True, exist_ok=True)
    path = build(out / default_target(False).name, with_data=False)
    print(f"Installationspaket: {path}")


if __name__ == "__main__":
    main()
