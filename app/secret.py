"""Kleine Geheimnisse (GitHub-Token fuer Updates) verschluesselt in settings.json ablegen.

Windows: DPAPI (CryptProtectData) - nur derselbe Windows-Benutzer auf demselben Rechner kann es lesen; eine
kopierte settings.json nuetzt auf einem anderen Rechner nichts. Andere Systeme (Entwicklung/Tests): nur Base64,
also NICHT geschuetzt - gekennzeichnet mit 'b64:'.
"""
from __future__ import annotations

import base64
import sys


def _dpapi(data: bytes, protect: bool) -> bytes:
    import ctypes
    from ctypes import wintypes

    class BLOB(ctypes.Structure):
        _fields_ = [("cbData", wintypes.DWORD), ("pbData", ctypes.POINTER(ctypes.c_char))]
    buf = ctypes.create_string_buffer(data, len(data))
    src = BLOB(len(data), ctypes.cast(buf, ctypes.POINTER(ctypes.c_char)))
    out = BLOB()
    crypt32, kernel32 = ctypes.windll.crypt32, ctypes.windll.kernel32
    fn = crypt32.CryptProtectData if protect else crypt32.CryptUnprotectData
    if not fn(ctypes.byref(src), None, None, None, None, 0x01, ctypes.byref(out)):   # UI_FORBIDDEN
        raise OSError("DPAPI fehlgeschlagen")
    try:
        return ctypes.string_at(out.pbData, out.cbData)
    finally:
        kernel32.LocalFree(out.pbData)


def protect(text: str) -> str:
    if not text:
        return ""
    raw = text.encode("utf-8")
    if sys.platform == "win32":
        return "dpapi:" + base64.b64encode(_dpapi(raw, True)).decode("ascii")
    return "b64:" + base64.b64encode(raw).decode("ascii")


def unprotect(value: str) -> str:
    """'' wenn leer oder nicht lesbar (z. B. settings.json von einem anderen Rechner)."""
    try:
        if value.startswith("dpapi:") and sys.platform == "win32":
            return _dpapi(base64.b64decode(value[6:]), False).decode("utf-8")
        if value.startswith("b64:"):
            return base64.b64decode(value[4:]).decode("utf-8")
    except Exception:
        return ""
    return ""
