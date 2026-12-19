"""Ollama-Modelle auf einen anderen Rechner mitnehmen (ohne Internet, ohne 'ollama pull').

Ollama speichert jedes Modell als Beschreibung (manifests\\<Registry>\\<Namensraum>\\<Name>\\<Tag>, JSON) und
Bausteine (blobs\\sha256-<Pruefsumme>). Mehrere Modelle teilen sich Bausteine. Ort: Umgebungsvariable
OLLAMA_MODELS, sonst %USERPROFILE%\\.ollama\\models.

Export: die Beschreibungen der gewaehlten Modelle und alle ihre Bausteine (je Baustein einmal) - als
eigene ZIP-Datei 'rechnungs-sortierer-modelle_JJJJ-MM-TT.zip' (unkomprimiert: Modelle lassen sich nicht weiter
packen) oder direkt im Installationspaket (Ordner 'ki-modelle').
Import: in den Modell-Ordner des neuen Rechners kopieren; jeder Baustein wird anhand seiner Pruefsumme
kontrolliert, vorhandene Bausteine werden nicht nochmals kopiert. Ollama sieht die Modelle danach sofort
('ollama list'); Ollama selbst muss installiert sein, um sie zu benutzen.
"""
from __future__ import annotations

import hashlib
import json
import os
import shutil
import zipfile
from datetime import datetime
from pathlib import Path

MARKER = "rechnungs-sortierer-modelle.json"
PREFIX = "ki-modelle"
DEFAULT_REGISTRY = ("registry.ollama.ai", "library")


def _registry_env(name: str) -> list[str]:
    """Windows: Umgebungsvariable aus der Registry (Benutzer, dann System) - auch wenn sie erst nach dem Start
    der App gesetzt wurde (dann kennt der laufende Prozess sie nicht)."""
    if os.name != "nt":
        return []
    out = []
    try:
        import winreg
        for hive, key in ((winreg.HKEY_CURRENT_USER, "Environment"),
                          (winreg.HKEY_LOCAL_MACHINE,
                           r"SYSTEM\CurrentControlSet\Control\Session Manager\Environment")):
            try:
                with winreg.OpenKey(hive, key) as k:
                    val, _ = winreg.QueryValueEx(k, name)
                    if val:
                        out.append(os.path.expandvars(str(val)))
            except OSError:
                pass
    except ImportError:
        pass
    return out


def candidate_dirs() -> list[Path]:
    """Wo Ollama-Modelle liegen koennen, in dieser Reihenfolge: eigene Einstellung, OLLAMA_MODELS (Prozess,
    Registry), %USERPROFILE%\\.ollama\\models."""
    out: list[Path] = []
    try:
        from app.settings import Settings
        own = getattr(Settings.load(), "ollama_modelle_ordner", "")
        if own:
            out.append(Path(own))
    except Exception:
        pass
    for v in [os.environ.get("OLLAMA_MODELS", ""), *_registry_env("OLLAMA_MODELS")]:
        if v:
            out.append(Path(v))
    out.append(Path.home() / ".ollama" / "models")
    if os.name != "nt":
        out.append(Path("/usr/share/ollama/.ollama/models"))
    seen, uniq = set(), []
    for p in out:
        k = os.path.normcase(os.path.abspath(str(p)))
        if k not in seen:
            seen.add(k)
            uniq.append(p)
    return uniq


def models_dir() -> Path:
    """Modell-Ordner: der erste Kandidat mit Modellen (sonst der erste, in den Ollama schreiben wuerde)."""
    cands = candidate_dirs()
    for p in cands:
        if (p / "manifests").is_dir():
            return p
    env = os.environ.get("OLLAMA_MODELS") or next(iter(_registry_env("OLLAMA_MODELS")), "")
    return Path(env) if env else Path.home() / ".ollama" / "models"


def ollama_names(timeout: int = 3) -> list[str] | None:
    """Modelle laut laufendem Ollama ('ollama list'); None, wenn Ollama nicht erreichbar ist."""
    try:
        from app.llm.ollama import list_models as api_list
        from app.settings import Settings
        return api_list(Settings.load(), timeout=timeout)
    except Exception:
        return None


def _manifest_path(name: str, root: Path | None = None) -> Path:
    """'qwen3.5:9b' -> manifests/registry.ollama.ai/library/qwen3.5/9b; 'user/m:tag', 'hf.co/x/y:tag' auch."""
    root = root or models_dir()
    base, _, tag = name.partition(":")
    tag = tag or "latest"
    parts = base.split("/")
    if len(parts) == 1:
        parts = [*DEFAULT_REGISTRY, parts[0]]
    elif len(parts) == 2:
        parts = [DEFAULT_REGISTRY[0], *parts]
    return root.joinpath("manifests", *parts, tag)


def files_complete(name: str, root: Path | None = None) -> bool | None:
    """Liegen alle Dateien des Modells im Modell-Ordner? None = nicht feststellbar (kein Manifest hier, z. B.
    weil Ollama einen anderen Ordner nutzt) - dann gilt das Modell als vorhanden."""
    try:
        root = root or models_dir()
        m = _manifest_path(name, root)
        if not m.is_file():
            return None
        return all(_blob(d, root).is_file() for d in _digests(m))
    except Exception:
        return None


def _name_from(manifest: Path, root: Path) -> str:
    rel = manifest.relative_to(root / "manifests").parts
    *path, tag = rel
    if tuple(path[:2]) == DEFAULT_REGISTRY:
        path = path[2:]
    elif path and path[0] == DEFAULT_REGISTRY[0]:
        path = path[1:]
    return "/".join(path) + ":" + tag


def _digests(manifest: Path) -> list[str]:
    data = json.loads(manifest.read_text(encoding="utf-8"))
    out = [data.get("config", {}).get("digest")] + [l.get("digest") for l in data.get("layers", [])]
    return [d for d in out if d]


def _blob(digest: str, root: Path) -> Path:
    return root / "blobs" / digest.replace(":", "-")


def list_models(root: Path | None = None) -> list[dict]:
    """Installierte Modelle: [{'name', 'groesse' (Bytes), 'manifest', 'blobs'}], nach Namen sortiert."""
    root = root or models_dir()
    out = []
    mdir = root / "manifests"
    if not mdir.is_dir():
        return []
    for m in sorted(p for p in mdir.rglob("*") if p.is_file()):
        try:
            digests = _digests(m)
        except (OSError, ValueError, AttributeError):
            continue
        blobs = [_blob(d, root) for d in digests]
        size = sum(b.stat().st_size for b in blobs if b.exists())
        out.append({"name": _name_from(m, root), "groesse": size, "manifest": m, "blobs": blobs,
                    "vollstaendig": all(b.exists() for b in blobs)})
    return sorted(out, key=lambda x: x["name"].casefold())


def size_text(n: int) -> str:
    return f"{n / 1e9:.1f} GB" if n >= 1e8 else f"{n / 1e6:.0f} MB"


def _plan(names: list[str], root: Path) -> tuple[list[tuple[Path, str]], list[str]]:
    """[(Datei, Pfad im Paket)] fuer die Modelle (Bausteine je einmal) und die gefundenen Namen."""
    found = {m["name"]: m for m in list_models(root)}
    files: dict[str, Path] = {}
    names_ok = []
    for n in names:
        m = found.get(n) or found.get(n + ":latest")
        if m is None:
            raise FileNotFoundError(f"Modell nicht gefunden: {n} (in {root})")
        if not m["vollstaendig"]:
            raise FileNotFoundError(f"Modell unvollstaendig (Download abgebrochen?): {n}")
        names_ok.append(m["name"])
        files[m["manifest"].relative_to(root).as_posix()] = m["manifest"]
        for b in m["blobs"]:
            files[b.relative_to(root).as_posix()] = b
    return [(p, rel) for rel, p in sorted(files.items())], names_ok


def add_to_zip(z: zipfile.ZipFile, names: list[str], prefix: str = PREFIX, root: Path | None = None,
               progress=None) -> list[str]:
    """Modelle in ein offenes ZIP schreiben (unkomprimiert). progress(geschrieben, gesamt) in Bytes."""
    root = root or models_dir()
    files, names_ok = _plan(names, root)
    total, done = sum(p.stat().st_size for p, _ in files), 0
    z.writestr(f"{prefix}/{MARKER}", json.dumps(
        {"modelle": names_ok, "erstellt": datetime.now().isoformat(timespec="seconds"), "bytes": total},
        indent=2, ensure_ascii=False))
    for p, rel in files:
        z.write(p, f"{prefix}/{rel}", compress_type=zipfile.ZIP_STORED)
        done += p.stat().st_size
        if progress:
            progress(done, total)
    return names_ok


def default_export_path(folder: str | Path | None = None) -> Path:
    desk = Path.home() / "Desktop"
    base = Path(folder) if folder and Path(folder).is_dir() else (desk if desk.is_dir() else Path.home())
    return base / f"rechnungs-sortierer-modelle_{datetime.now():%Y-%m-%d}.zip"


def export_models(names: list[str], target: Path | None = None, root: Path | None = None, progress=None) -> Path:
    """Gewaehlte Modelle als eigene ZIP-Datei. Liefert den Pfad."""
    target = Path(target) if target else default_export_path()
    target.parent.mkdir(parents=True, exist_ok=True)
    tmp = target.with_suffix(".tmp")
    with zipfile.ZipFile(tmp, "w", zipfile.ZIP_STORED, allowZip64=True) as z:
        add_to_zip(z, names, PREFIX, root, progress)
    os.replace(tmp, target)
    return target


def _check(path_or_stream_hash: str, rel: str) -> bool:
    name = Path(rel).name
    return not name.startswith("sha256-") or name == "sha256-" + path_or_stream_hash


def import_models(source: Path, root: Path | None = None, progress=None) -> list[str]:
    """Modelle aus einer ZIP-Datei oder einem Ordner (mit 'ki-modelle') einspielen. Liefert Meldungen."""
    root = root or models_dir()
    source = Path(source)
    msgs: list[str] = []
    if source.is_dir():
        base = source / PREFIX if (source / PREFIX / MARKER).exists() else source
        if not (base / MARKER).exists():
            raise ValueError(f"Kein Modell-Paket: {source}")
        info = json.loads((base / MARKER).read_text(encoding="utf-8"))
        entries = [(p, p.relative_to(base).as_posix()) for p in sorted(base.rglob("*"))
                   if p.is_file() and p.name != MARKER]
        opener = lambda e: open(e[0], "rb")                       # noqa: E731
        size = lambda e: e[0].stat().st_size                      # noqa: E731
        z = None
    else:
        z = zipfile.ZipFile(source)
        names = z.namelist()
        mk = next((n for n in names if n.endswith("/" + MARKER) or n == MARKER), None)
        if mk is None:
            raise ValueError(f"Kein Modell-Paket: {source}")
        pre = mk[: -len(MARKER)]
        info = json.loads(z.read(mk).decode("utf-8"))
        entries = [(z.getinfo(n), n[len(pre):]) for n in names
                   if n.startswith(pre) and not n.endswith("/") and n != mk]
        opener = lambda e: z.open(e[0])                           # noqa: E731
        size = lambda e: e[0].file_size                           # noqa: E731
    try:
        # zuerst die Bausteine (geprueft), dann die Beschreibungen - so ist ein Modell erst sichtbar, wenn es ganz da ist
        entries.sort(key=lambda e: (not e[1].startswith("blobs/"), e[1]))
        total, done, copied, skipped = sum(size(e) for e in entries), 0, 0, 0
        for e in entries:
            rel = e[1]
            dst = root / rel
            if rel.startswith("blobs/") and dst.exists() and dst.stat().st_size == size(e):
                skipped += 1
                done += size(e)
                if progress:
                    progress(done, total)
                continue
            dst.parent.mkdir(parents=True, exist_ok=True)
            tmp = dst.with_name(dst.name + ".partial")
            h = hashlib.sha256()
            with opener(e) as fin, open(tmp, "wb") as fout:
                while True:
                    chunk = fin.read(1 << 22)
                    if not chunk:
                        break
                    h.update(chunk)
                    fout.write(chunk)
                    done += len(chunk)
                    if progress:
                        progress(done, total)
            if rel.startswith("blobs/") and not _check(h.hexdigest(), rel):
                tmp.unlink(missing_ok=True)
                raise ValueError(f"Baustein beschaedigt (Pruefsumme stimmt nicht): {rel}")
            os.replace(tmp, dst)
            copied += 1
    finally:
        if z is not None:
            z.close()
    names = info.get("modelle") or []
    msgs.append(f"KI-Modelle eingespielt nach {root}: {', '.join(names)}")
    msgs.append(f"{copied} Datei(en) kopiert, {skipped} Baustein(e) waren schon da.")
    if not shutil.which("ollama") and not (Path(os.environ.get("LOCALAPPDATA", "")) / "Programs" / "Ollama"
                                           / "ollama.exe").exists():
        msgs.append("Hinweis: Ollama ist auf diesem Rechner noch nicht installiert (https://ollama.com/download) - "
                    "die Modelle sind danach sofort da.")
    return msgs


def find_package(folder: Path) -> Path | None:
    """Modell-Paket neben dem Installer/Datenpaket: Ordner 'ki-modelle' oder rechnungs-sortierer-modelle*.zip."""
    folder = Path(folder)
    if (folder / PREFIX / MARKER).exists():
        return folder / PREFIX
    zips = sorted(folder.glob("rechnungs-sortierer-modelle*.zip"), key=lambda p: p.stat().st_mtime, reverse=True)
    return zips[0] if zips else None


# ---------------------------------------------------------------- aus dem Internet laden (ollama pull)
LIST_NAME = "ki-modelle.txt"


def find_ollama() -> str | None:
    """ollama.exe (PATH oder Standard-Installation unter %LOCALAPPDATA%\\Programs\\Ollama)."""
    exe = shutil.which("ollama")
    if exe:
        return exe
    cand = Path(os.environ.get("LOCALAPPDATA", "")) / "Programs" / "Ollama" / "ollama.exe"
    return str(cand) if os.environ.get("LOCALAPPDATA") and cand.exists() else None


def ensure_server(exe: str, wait: float = 30.0) -> bool:
    """Laeuft Ollama nicht (gleich nach der Installation), 'ollama serve' im Hintergrund starten und warten."""
    import subprocess
    import time
    import urllib.request
    from app.settings import Settings
    url = Settings.load().ollama_url.rstrip("/") + "/api/tags"

    def up() -> bool:
        try:
            with urllib.request.urlopen(url, timeout=2):
                return True
        except Exception:
            return False
    if up():
        return True
    try:
        flags = 0x00000008 | 0x00000200 if os.name == "nt" else 0     # DETACHED_PROCESS | NEW_PROCESS_GROUP
        subprocess.Popen([exe, "serve"], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                         creationflags=flags)
    except OSError:
        return False
    end = time.time() + wait
    while time.time() < end:
        if up():
            return True
        time.sleep(1)
    return False


def write_list(names: list[str], target: Path) -> Path:
    """Liste der Modelle fuer den neuen Rechner (eine Zeile je Modell)."""
    target = Path(target)
    target.write_text("# KI-Modelle fuer den Rechnungs-Sortierer (ollama pull)\n" + "\n".join(names) + "\n",
                      encoding="utf-8")
    return target


def read_list(path: Path) -> list[str]:
    return [ln.strip() for ln in Path(path).read_text(encoding="utf-8").splitlines()
            if ln.strip() and not ln.lstrip().startswith("#")]


def pull_models(names: list[str], runner=None, ollama: str | None = None) -> list[str]:
    """Modelle mit 'ollama pull' laden (Fortschritt erscheint im Konsolenfenster). Liefert Meldungen."""
    import subprocess
    exe = ollama or find_ollama()
    if not exe:
        return ["Ollama ist nicht installiert - zuerst https://ollama.com/download installieren, dann in der App "
                "(oder mit 'ollama pull NAME') die Modelle laden: " + ", ".join(names)]
    run = runner or (lambda cmd: subprocess.run(cmd).returncode)
    if runner is None:
        ensure_server(exe)
    msgs = []
    for n in names:
        print(f"\n=== KI-Modell laden: {n} ===", flush=True)
        code = run([exe, "pull", n])
        msgs.append(f"{n}: {'geladen' if code == 0 else f'FEHLER (Code {code})'}")
    return msgs
