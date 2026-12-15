"""Abgleich mit der bestehenden Ablage (Lieferanten-/Ersteller-Ordner)."""
from __future__ import annotations

from pathlib import Path


def list_supplier_folders(target_dir: str | Path | None) -> list[str]:
    """Namen der Ordner direkt unter der Ablage-Wurzel."""
    if not target_dir:
        return []
    root = Path(target_dir)
    if not root.is_dir():
        return []
    return sorted(d.name for d in root.iterdir()
                  if d.is_dir() and not d.name.startswith((".", "$", "_")))
