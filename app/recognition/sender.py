"""Absender-Merkmale einer Seite: IBAN, Webadresse/E-Mail-Domain, UID/USt-ID.

Zwei Seiten mit voellig verschiedenen Merkmalen stammen sehr wahrscheinlich
von verschiedenen Absendern.
"""
from __future__ import annotations

import re

from app.recognition.fields import find_ibans

_FREEMAIL = {
    "gmail.com", "googlemail.com", "bluewin.ch", "hotmail.com", "outlook.com", "live.com",
    "gmx.ch", "gmx.net", "gmx.de", "yahoo.com", "icloud.com", "me.com", "proton.me",
    "protonmail.com", "sunrise.ch", "gmx.at", "web.de", "t-online.de",
    "hin.ch",          # Health Info Net: E-Mail-Dienst fuer Arztpraxen, kein Absender
}
_DOMAIN_RE = re.compile(r"(?:www\.|@|https?://)([a-z0-9][a-z0-9.\-]*\.[a-z]{2,})\b", re.I)
_UID_RE = re.compile(r"\bCHE[-\s]?(\d{3})\.?(\d{3})\.?(\d{3})\b", re.I)
_VAT_RE = re.compile(r"\b(DE\d{9}|ATU\d{8})\b")


def fingerprint(text: str) -> set[str]:
    out: set[str] = {f"iban:{i}" for i in find_ibans(text)}
    for m in _DOMAIN_RE.finditer(text):
        dom = ".".join(m.group(1).lower().strip(".").split(".")[-2:])
        if dom not in _FREEMAIL:
            out.add(f"dom:{dom}")
    for m in _UID_RE.finditer(text):
        out.add("uid:CHE" + "".join(m.groups()))
    for m in _VAT_RE.finditer(text):
        out.add(f"vat:{m.group(1)}")
    return out
