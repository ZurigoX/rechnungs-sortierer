"""Update von GitHub: neueste Version suchen, Setup herunterladen und starten (Hilfe > Nach Updates suchen).

Quelle: die Releases des Repos (Einstellung `update_repo`, Standard ZurigoX/rechnungs-sortierer), Datei
`Rechnungs-Sortierer-Setup.exe` (die Download-Version, siehe .github/workflows/release.yml). Das Setup laeuft
mit 'Benutzerdaten behalten' und dem bisherigen Speicherort - Einstellungen, Profile und Gelerntes bleiben.
Nur im fertigen Programm (Setup/Installieren.bat); in der Python-Version: git pull bzw. neues Paket.

Privates Repo: mit einem GitHub-Token (fein granuliert, nur dieses Repo, Recht 'Contents: Read-only').
Woher der Token kommt (erstes gewinnt): Hilfe > Update-Zugang (verschluesselt in settings.json), Umgebungsvariable
RS_GITHUB_TOKEN, Datei update_token.txt im Programmordner (beim Bauen mitgegeben). Mit Token laedt die App die
Datei ueber die API (Accept: application/octet-stream); die Weiterleitung zum Speicher von GitHub wird OHNE Token
aufgerufen (sonst lehnt der Speicher ab und der Token ginge an einen fremden Rechner).
"""
from __future__ import annotations

import hashlib
import json
import re
import subprocess
import sys
import tempfile
import urllib.error
import urllib.request
from dataclasses import dataclass
from pathlib import Path

ASSET = "Rechnungs-Sortierer-Setup.exe"
DEFAULT_REPO = "ZurigoX/rechnungs-sortierer"
API = "https://api.github.com/repos/{repo}/releases/latest"
API_ALL = "https://api.github.com/repos/{repo}/releases?per_page=30"
CHANNELS = {"release": "Release (stabil)", "rc": "Release Candidate (Vorabversion zum Testen)"}


class UpdateError(RuntimeError):
    pass


def token(settings=None) -> str:
    """GitHub-Token fuer private Repos ('' = ohne)."""
    import os
    from app import secret
    from app.settings import Settings, program_dir
    st = settings or Settings.load()
    t = secret.unprotect(getattr(st, "update_token", "") or "")
    if t:
        return t
    if os.environ.get("RS_GITHUB_TOKEN"):
        return os.environ["RS_GITHUB_TOKEN"].strip()
    try:
        lines = (program_dir() / "update_token.txt").read_text(encoding="utf-8").splitlines()
    except OSError:
        return ""
    return next((ln.strip() for ln in lines if ln.strip() and not ln.strip().startswith("#")), "")


def token_source(settings=None) -> str:
    import os
    from app import secret
    from app.settings import Settings, program_dir
    st = settings or Settings.load()
    if secret.unprotect(getattr(st, "update_token", "") or ""):
        return "in der App eingetragen"
    if os.environ.get("RS_GITHUB_TOKEN"):
        return "Umgebungsvariable RS_GITHUB_TOKEN"
    if (program_dir() / "update_token.txt").exists():
        return "beim Bauen mitgegeben (update_token.txt)"
    return ""


def _headers(tok: str, accept: str = "application/vnd.github+json") -> dict:
    h = {"Accept": accept, "User-Agent": "Rechnungs-Sortierer-Update", "X-GitHub-Api-Version": "2022-11-28"}
    if tok:
        h["Authorization"] = f"Bearer {tok}"
    return h


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None                                   # selbst folgen - ohne Token


def _no_redirect_open(req, timeout=60):
    return urllib.request.build_opener(_NoRedirect).open(req, timeout=timeout)


@dataclass
class Release:
    tag: str
    version: tuple
    name: str
    notes: str
    url: str                       # Seite des Releases
    asset_url: str
    size: int
    api_asset_url: str = ""        # fuer private Repos (mit Token)
    digest: str = ""               # "sha256:..." (GitHub gibt es seit 2025 mit) oder ""
    prerelease: bool = False       # Release Candidate (auf GitHub als 'Pre-release' markiert)


def parse_version(text: str) -> tuple:
    """'v1.0.2', '1.0.2 (2026-12-20)' -> (1, 0, 2); nicht lesbar -> ()."""
    m = re.search(r"(\d+)\.(\d+)(?:\.(\d+))?", text or "")
    return tuple(int(x or 0) for x in m.groups()) if m else ()


_RC = re.compile(r"(\d+)\.(\d+)(?:\.(\d+))?(?:[-_. ]?(rc|beta|b|alpha|a)[-_. ]?(\d*))?", re.I)


def version_key(text: str) -> tuple:
    """Zum Vergleichen: '1.2.2-rc1' < '1.2.2-rc2' < '1.2.2' < '1.2.3-rc1'. Nicht lesbar -> ()."""
    m = _RC.search(text or "")
    if not m:
        return ()
    base = tuple(int(x or 0) for x in m.groups()[:3])
    if not m.group(4):
        return base + (1, 0)                      # endgueltige Version: nach allen Vorabversionen
    return base + (0, int(m.group(5) or 0))


def is_rc(text: str) -> bool:
    m = _RC.search(text or "")
    return bool(m and m.group(4))


def is_newer(tag: str, current: str) -> bool:
    new, cur = version_key(tag), version_key(current)
    return bool(new) and (not cur or new > cur)


def latest(repo: str = DEFAULT_REPO, timeout: int = 15, opener=None, tok: str | None = None,
           channel: str = "release") -> Release:
    """Neuestes Release mit Setup-Datei. channel 'release': nur endgueltige (GitHub 'latest' - ohne Pre-releases);
    'rc': das neueste ueberhaupt, Release Candidates eingeschlossen. UpdateError mit verstaendlicher Meldung."""
    if not re.fullmatch(r"[\w.-]+/[\w.-]+", repo or ""):
        raise UpdateError(f"Ungültiges Repo: {repo!r} (erwartet: besitzer/name)")
    tok = token() if tok is None else tok
    url = (API_ALL if channel == "rc" else API).format(repo=repo)
    req = urllib.request.Request(url, headers=_headers(tok))
    try:
        with (opener or urllib.request.urlopen)(req, timeout=timeout) as resp:
            data = json.loads(resp.read().decode("utf-8"))
    except urllib.error.HTTPError as e:
        if e.code == 404 and not tok:
            raise UpdateError(f"Kein veröffentlichtes Release gefunden (github.com/{repo}). Privates Repo? Dann "
                              "unter Hilfe › Update-Zugang (GitHub-Token) einen Token eintragen.") from e
        if e.code == 404:
            raise UpdateError(f"Nichts gefunden (github.com/{repo}): noch kein Release – oder der Token hat keinen "
                              "Zugriff auf dieses Repo.") from e
        if e.code == 401:
            raise UpdateError("GitHub lehnt den Token ab (falsch oder abgelaufen) – Hilfe › Update-Zugang.") from e
        if e.code == 403 and tok:
            raise UpdateError("Der Token darf das nicht (Recht «Contents: Read-only» für dieses Repo nötig) – "
                              "oder zu viele Anfragen.") from e
        if e.code == 403:
            raise UpdateError("GitHub hat die Anfrage abgelehnt (zu viele Anfragen?) – später nochmals.") from e
        raise UpdateError(f"GitHub antwortet nicht wie erwartet ({e.code}).") from e
    except (urllib.error.URLError, OSError, ValueError) as e:
        raise UpdateError(f"Keine Verbindung zu GitHub ({e}).") from e
    if isinstance(data, list):                        # Kanal rc: alle Releases, neueste Version mit Setup-Datei
        cands = [r for r in data if isinstance(r, dict) and not r.get("draft") and version_key(r.get("tag_name", ""))
                 and any(a.get("name") == ASSET for a in r.get("assets") or [])]
        if not cands:
            raise UpdateError(f"Kein Release mit {ASSET} gefunden (github.com/{repo}).")
        data = max(cands, key=lambda r: version_key(r.get("tag_name", "")))
    asset = next((a for a in data.get("assets") or [] if a.get("name") == ASSET), None)
    if not asset:
        raise UpdateError(f"Im neuesten Release ({data.get('tag_name', '?')}) fehlt {ASSET}.")
    return Release(prerelease=bool(data.get("prerelease")) or is_rc(data.get("tag_name", "")),tag=data.get("tag_name", ""), version=parse_version(data.get("tag_name", "")),
                   name=data.get("name") or data.get("tag_name", ""), notes=data.get("body") or "",
                   url=data.get("html_url", ""), asset_url=asset.get("browser_download_url", ""),
                   size=int(asset.get("size") or 0), digest=asset.get("digest") or "",
                   api_asset_url=asset.get("url", ""))


def _open_asset(rel: Release, tok: str, opener, timeout: int):
    """Antwort mit dem Inhalt der Setup-Datei. Mit Token ueber die API; der Weiterleitung ohne Token folgen."""
    if not tok or not rel.api_asset_url:
        req = urllib.request.Request(rel.asset_url, headers={"User-Agent": "Rechnungs-Sortierer-Update"})
        return (opener or urllib.request.urlopen)(req, timeout=timeout)
    req = urllib.request.Request(rel.api_asset_url, headers=_headers(tok, "application/octet-stream"))
    try:
        return (opener or _no_redirect_open)(req, timeout=timeout)
    except urllib.error.HTTPError as e:
        loc = e.headers.get("Location") if e.headers else None
        if e.code in (301, 302, 303, 307, 308) and loc:
            nxt = urllib.request.Request(loc, headers={"User-Agent": "Rechnungs-Sortierer-Update"})
            return (opener or urllib.request.urlopen)(nxt, timeout=timeout)
        if e.code in (401, 403, 404):
            raise UpdateError(f"Download abgelehnt ({e.code}) – Token prüfen (Hilfe › Update-Zugang).") from e
        raise


def download(rel: Release, folder: Path | None = None, progress=None, cancelled=lambda: False,
             opener=None, timeout: int = 60, tok: str | None = None) -> Path:
    """Setup herunterladen und pruefen (Groesse, SHA-256 wenn GitHub sie nennt)."""
    tok = token() if tok is None else tok
    folder = Path(folder or tempfile.mkdtemp(prefix="rs-update-"))
    folder.mkdir(parents=True, exist_ok=True)
    target = folder / f"Rechnungs-Sortierer-Setup_{rel.tag or 'neu'}.exe"
    part = target.with_suffix(".part")
    sha = hashlib.sha256()
    done = 0
    try:
        with _open_asset(rel, tok, opener, timeout) as resp, open(part, "wb") as out:
            total = int(resp.headers.get("Content-Length") or rel.size or 0)
            while True:
                if cancelled():
                    raise UpdateError("Abgebrochen.")
                chunk = resp.read(1 << 20)
                if not chunk:
                    break
                out.write(chunk)
                sha.update(chunk)
                done += len(chunk)
                if progress:
                    progress(done, total)
    except UpdateError:
        part.unlink(missing_ok=True)
        raise
    except (urllib.error.URLError, OSError) as e:
        part.unlink(missing_ok=True)
        raise UpdateError(f"Download fehlgeschlagen ({e}).") from e
    if rel.size and done != rel.size:
        part.unlink(missing_ok=True)
        raise UpdateError(f"Download unvollständig ({done} von {rel.size} Bytes).")
    if rel.digest.startswith("sha256:") and sha.hexdigest() != rel.digest.split(":", 1)[1].lower():
        part.unlink(missing_ok=True)
        raise UpdateError("Prüfsumme stimmt nicht – Datei nicht verwenden.")
    part.replace(target)
    return target


def installer_args(setup: Path, data_dir: Path) -> list[str]:
    """Setup mit 'Benutzerdaten behalten' und dem bisherigen Speicherort (Seiten werden trotzdem gezeigt)."""
    return [str(setup), "/BENUTZERDATEN=behalten", f"/DATENORDNER={data_dir}"]


def start_installer(setup: Path, data_dir: Path) -> None:
    """Setup unabhaengig von der App starten (die App beendet sich danach)."""
    flags = 0
    if sys.platform == "win32":
        flags = 0x00000008 | 0x00000200          # DETACHED_PROCESS | CREATE_NEW_PROCESS_GROUP
    subprocess.Popen(installer_args(setup, data_dir), creationflags=flags, close_fds=True)
