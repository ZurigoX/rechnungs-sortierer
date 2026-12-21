"""Gelerntes vieler Benutzer teilen und zusammenfuehren ('gemeinsames Gelerntes').

Jeder Benutzer schreibt einen **Beitrag** (eine JSON-Datei, `<beitrag-id>.json`) mit dem, was er gelernt hat - nur
Allgemeines, nichts Persoenliches:

  mit:   Lieferanten (weitere Namen/Webadressen, Unterordner-Einstellungen), wenn/dann-Regeln (Typ,
         Leistungsart, Leistung), Beschriftungen und Lagen von Nummer/Datum/Betrag, Logo-Fingerabdruecke,
         Tabellenvorlagen, Dokumenttypen, Leistungsarten/Leistungen, Steuer-Marker
  ohne:  IBAN, Empfaenger, Adressen, eigene Namen, Profile, Pfade, Einstellungen, KI-Beispiele (enthalten Text
         echter Dokumente), Sitzungen, Protokolle. Eintraege, in denen ein Name/eine Adresse eines Empfaengers
         oder eine IBAN vorkommt, werden weggelassen.

Viele Beitraege (z. B. im Git-Repo unter `gemeinsam/beitraege/`) werden **zusammengefuehrt**: je Eintrag (z. B.
'Swisscom: Leistung wenn Internet') zaehlt jeder Beitrag eine Stimme - auch der eigene Stand. Es gilt der Wert,
den die meisten haben ('haeufigstes gewinnt'); bei Gleichstand bleibt der eigene. Listen-Eintraege (Steuer-Marker,
Stichwoerter) werden vereinigt. Vorher wird gesichert (Listen > Sicherung zurueckspielen).
"""
from __future__ import annotations

import json
import re
import shutil
import time
import uuid
from collections import Counter
from pathlib import Path

FORMAT = "rechnungs-sortierer-gelerntes"
VERSION = 1
FILES = ("gelernt.json", "lieferanten.json", "tabellen_vorlagen.json", "dokumenttypen.json", "kategorien.json",
         "steuer_marker.json")
IBAN = re.compile(r"\b[A-Z]{2}\d{2}(?:\s?[0-9A-Z]{4}){3,7}\b")


def _dir() -> Path:
    from app.settings import data_dir
    return data_dir()


def _read(name: str, base: Path | None = None) -> dict:
    try:
        raw = json.loads(((base or _dir()) / name).read_text(encoding="utf-8"))
        return raw if isinstance(raw, dict) else {}
    except (OSError, ValueError):
        return {}


def _canon(v) -> str:
    return json.dumps(v, ensure_ascii=False, sort_keys=True)


def contributor_id() -> str:
    """Eigene Beitrags-ID (einmal erzeugt, in settings.json); macht den eigenen Beitrag beim erneuten Teilen
    zur selben Datei (eine Stimme je Benutzer)."""
    from app.settings import Settings
    st = Settings.load()
    cid = getattr(st, "beitrag_id", "") or ""
    if not re.fullmatch(r"[0-9a-f]{12}", cid):
        cid = uuid.uuid4().hex[:12]
        st.beitrag_id = cid
        st.save()
    return cid


def personal_terms(settings=None) -> list[str]:
    """Namen und Adressen aus den Profilen (Empfaenger, weitere Namen, Adressen, eigene Namen)."""
    from app.settings import Settings
    st = settings or Settings.load()
    terms: list[str] = list(getattr(st, "eigene_namen", None) or [])
    for prof in (getattr(st, "profile", None) or {}).values() if isinstance(getattr(st, "profile", None), dict) else []:
        for r in (prof.get("empfaenger") or []) if isinstance(prof, dict) else []:
            if not isinstance(r, dict):
                continue
            terms.append(str(r.get("name") or ""))
            for key in ("namen", "aliase", "adressen", "weitere_namen"):
                for x in r.get(key) or []:
                    terms.append(str(x))
        if isinstance(prof, dict):
            terms += [str(x) for x in prof.get("eigene_namen") or []]
    out = []
    for t in terms:
        for line in re.split(r"[\n;]", t):
            line = line.strip()
            if len(line) >= 4:
                out.append(line.casefold())
            for word in line.split():                    # Nachnamen auch einzeln (ab 4 Zeichen)
                if len(word) >= 4 and word[0].isupper():
                    out.append(word.casefold())
    return sorted(set(out))


def _is_personal(key: str, value, terms: list[str]) -> bool:
    text = (key + " " + _canon(value)).casefold()
    if IBAN.search(key + " " + _canon(value)):
        return True
    return any(t in text for t in terms)


# ---------------------------------------------------------------- flach machen / zurueckschreiben
def flatten(base: Path | None = None) -> dict[str, object]:
    """Gelerntes als {Eintrag: Wert}. Eintraege mit '+' am Ende sind Listen-Mitglieder (werden vereinigt)."""
    from app.recognition.learned import LABEL_FIELDS, RULE_FIELDS
    out: dict[str, object] = {}
    learned = _read("gelernt.json", base)
    for sup, spec in learned.items():
        if sup.startswith("_") or not isinstance(spec, dict):
            continue
        for fld, val in spec.items():
            if fld in RULE_FIELDS and isinstance(val, list):
                for rule in val:
                    if isinstance(rule, dict) and rule.get("dann"):
                        out[f"regel|{sup}|{fld}|{rule.get('wenn', '')}"] = rule["dann"]
            elif fld in LABEL_FIELDS and isinstance(val, dict):
                out[f"label|{sup}|{fld}"] = val
            else:
                out[f"gelernt|{sup}|{fld}"] = val
    for h, v in (learned.get("_logos") or {}).items():
        out[f"logo|{h}"] = v
    for folder, spec in _read("lieferanten.json", base).items():
        if folder.startswith("_") or not isinstance(spec, dict):
            continue
        for k, v in spec.items():
            if k == "aliase" and isinstance(v, list):
                for a in v:
                    if str(a).strip():
                        out[f"alias|{str(a).strip()}"] = folder
            elif k == "kopie":                                 # zweiter Ort: volle Pfade dieses Rechners
                continue
            elif k == "ablage" and isinstance(v, dict):    # gelernter Ablageort: nur relative (persoenlich sonst)
                from app.session import _is_abs
                rel = {t: p for t, p in v.items() if isinstance(p, str) and p and not _is_abs(p)}
                if rel:
                    out[f"lieferant|{folder}|{k}"] = rel
            else:
                out[f"lieferant|{folder}|{k}"] = v
    for sup, v in _read("tabellen_vorlagen.json", base).items():
        if not sup.startswith("_"):
            out[f"tabelle|{sup}"] = v
    for name, pre in (("dokumenttypen.json", "typ"), ("kategorien.json", "leistungsart")):
        for k, v in _read(name, base).items():
            if not k.startswith("_"):
                out[f"{pre}|{k}"] = v
    tax = _read("steuer_marker.json", base)
    for kind in ("marker", "gegen"):
        for m in tax.get(kind) or []:
            if str(m).strip():
                out[f"steuer|{kind}|{str(m).strip()}+"] = True
    return out


def _apply(entries: dict[str, object], base: Path | None = None) -> None:
    """Eintraege in die Dateien des Datenordners schreiben (vorhandenes bleibt, Eintraege ueberschreiben)."""
    from app.recognition.learned import save_learned
    base = base or _dir()
    learned = _read("gelernt.json", base)
    sups = _read("lieferanten.json", base)
    tables = _read("tabellen_vorlagen.json", base)
    lists = {"typ": _read("dokumenttypen.json", base), "leistungsart": _read("kategorien.json", base)}
    tax = _read("steuer_marker.json", base)
    touched = set()
    for key, val in entries.items():
        kind, _, rest = key.partition("|")
        if kind == "regel":
            sup, fld, wenn = rest.split("|", 2)
            rules = learned.setdefault(sup, {}).setdefault(fld, [])
            rules[:] = [r for r in rules if not (isinstance(r, dict) and r.get("wenn", "") == wenn)]
            rules.append({"wenn": wenn, "dann": val})
            touched.add("gelernt.json")
        elif kind in ("label", "gelernt"):
            sup, fld = rest.split("|", 1)
            learned.setdefault(sup, {})[fld] = val
            touched.add("gelernt.json")
        elif kind == "logo":
            learned.setdefault("_logos", {})[rest] = val
            touched.add("gelernt.json")
        elif kind == "alias":
            for folder, spec in sups.items():               # Name gehoert nur zu einem Ordner
                if isinstance(spec, dict) and rest in (spec.get("aliase") or []) and folder != val:
                    spec["aliase"] = [a for a in spec["aliase"] if a != rest]
            spec = sups.setdefault(str(val), {})
            if rest not in spec.setdefault("aliase", []):
                spec["aliase"].append(rest)
            touched.add("lieferanten.json")
        elif kind == "lieferant":
            folder, k = rest.split("|", 1)
            sups.setdefault(folder, {})[k] = val
            touched.add("lieferanten.json")
        elif kind == "tabelle":
            tables[rest] = val
            touched.add("tabellen_vorlagen.json")
        elif kind in lists:
            lists[kind][rest] = val
            touched.add("dokumenttypen.json" if kind == "typ" else "kategorien.json")
        elif kind == "steuer":
            which, _, text = rest.rstrip("+").partition("|")
            lst = tax.setdefault(which, [])
            if text not in lst:
                lst.append(text)
            touched.add("steuer_marker.json")
    if "gelernt.json" in touched:
        save_learned(learned, base / "gelernt.json")
    for name, data in (("lieferanten.json", sups), ("tabellen_vorlagen.json", tables),
                       ("dokumenttypen.json", lists["typ"]), ("kategorien.json", lists["leistungsart"]),
                       ("steuer_marker.json", tax)):
        if name in touched:
            (base / name).write_text(json.dumps(data, ensure_ascii=False, indent=1), encoding="utf-8")


# ---------------------------------------------------------------- teilen
def default_folder() -> Path | None:
    """gemeinsam/beitraege im Programmordner (Entwicklungsumgebung/Git-Repo bzw. mitgeliefert)."""
    from app.settings import program_dir
    return program_dir() / "gemeinsam" / "beitraege"


def export(folder: Path | None = None, settings=None) -> tuple[Path, int, int]:
    """Eigenen Beitrag schreiben. Liefert (Datei, Eintraege, weggelassen wegen persoenlicher Angaben)."""
    from app import __version__
    folder = Path(folder or default_folder())
    folder.mkdir(parents=True, exist_ok=True)
    terms = personal_terms(settings)
    entries, dropped = {}, 0
    for k, v in flatten().items():
        if _is_personal(k, v, terms):
            dropped += 1
        else:
            entries[k] = v
    cid = contributor_id()
    data = {"format": FORMAT, "version": VERSION, "beitrag": cid, "app": __version__,
            "erstellt": time.strftime("%Y.%m.%d %H:%M"), "eintraege": dict(sorted(entries.items()))}
    out = folder / f"{cid}.json"
    tmp = out.with_suffix(".tmp")
    tmp.write_text(json.dumps(data, ensure_ascii=False, indent=1), encoding="utf-8")
    from app.fsutil import replace
    replace(tmp, out)
    return out, len(entries), dropped


def load_contributions(folders: list[Path]) -> list[dict]:
    """Alle Beitraege (*.json) aus den Ordnern; je Beitrags-ID nur der neueste."""
    found: dict[str, dict] = {}
    for folder in folders:
        try:
            files = sorted(Path(folder).glob("*.json"))
        except OSError:
            continue
        for f in files:
            try:
                raw = json.loads(f.read_text(encoding="utf-8"))
            except (OSError, ValueError):
                continue
            if not isinstance(raw, dict) or raw.get("format") != FORMAT or not isinstance(raw.get("eintraege"), dict):
                continue
            cid = str(raw.get("beitrag") or f.stem)
            if cid not in found or str(raw.get("erstellt", "")) >= str(found[cid].get("erstellt", "")):
                raw["_datei"] = str(f)
                found[cid] = raw
    return list(found.values())


def plan(folders: list[Path], include_own_file: bool = False) -> dict:
    """Was das Zusammenfuehren aendern wuerde: {'neu': {...}, 'geaendert': {k: (alt, neu, stimmen)},
    'beitraege': n, 'eintraege': {...}}."""
    own_id = contributor_id()
    contribs = [c for c in load_contributions(folders) if include_own_file or c.get("beitrag") != own_id]
    local = flatten()
    terms = personal_terms()
    votes: dict[str, Counter] = {}
    values: dict[str, object] = {}
    for c in contribs:
        for k, v in c["eintraege"].items():
            if _is_personal(k, v, terms):
                continue
            cv = _canon(v)
            votes.setdefault(k, Counter())[cv] += 1
            values[cv] = v
    new, changed, result = {}, {}, {}
    for k, cnt in votes.items():
        mine = _canon(local[k]) if k in local else None
        if mine is not None:
            cnt = cnt.copy()
            cnt[mine] += 1                                   # der eigene Stand zaehlt als eine Stimme
            values[mine] = local[k]
        best = max(cnt.values())
        top = sorted(cv for cv, n in cnt.items() if n == best)
        win = mine if mine in top else top[0]
        if k.endswith("+"):                                   # Listen-Mitglied: vereinigen
            if mine is None:
                new[k] = True
                result[k] = True
            continue
        if mine is None:
            new[k] = values[win]
            result[k] = values[win]
        elif win != mine:
            changed[k] = (local[k], values[win], f"{cnt[win]} von {sum(cnt.values())}")
            result[k] = values[win]
    return {"neu": new, "geaendert": changed, "beitraege": len(contribs), "eintraege": result}


def backup() -> Path:
    target = _dir() / "sicherung" / time.strftime("gelernt-%Y%m%d-%H%M%S")
    k = 1
    while target.exists():
        target = target.with_name(target.name.split("_")[0] + f"_{k}")
        k += 1
    target.mkdir(parents=True)
    for name in FILES + ("ki_beispiele.jsonl",):
        src = _dir() / name
        if src.exists():
            shutil.copy2(src, target / name)
    return target


def merge(folders: list[Path], include_own_file: bool = False) -> dict:
    """Zusammenfuehren (mit Sicherung). Liefert plan() + 'sicherung'."""
    p = plan(folders, include_own_file)
    p["sicherung"] = None
    if p["eintraege"]:
        p["sicherung"] = backup()
        _apply(p["eintraege"])
    return p


def describe(p: dict, limit: int = 12) -> str:
    def short(k: str) -> str:
        kind, _, rest = k.rstrip("+").partition("|")
        names = {"regel": "Regel", "label": "Beschriftung", "gelernt": "Gelernt", "logo": "Logo",
                 "alias": "weiterer Name", "lieferant": "Lieferant", "tabelle": "Tabellenvorlage",
                 "typ": "Dokumenttyp", "leistungsart": "Leistungsart", "steuer": "Steuer-Marker"}
        return f"{names.get(kind, kind)}: {rest.replace('|', ' › ')}"
    lines = [f"{p['beitraege']} Beitrag/Beiträge; {len(p['neu'])} neue Einträge, {len(p['geaendert'])} geändert "
             "(häufigstes gewinnt)."]
    for k, (old, new, votes) in list(p["geaendert"].items())[:limit]:
        o = old if isinstance(old, str) else "…"
        n = new if isinstance(new, str) else "…"
        lines.append(f"  geändert: {short(k)}: «{o}» → «{n}» ({votes} Stimmen)")
    if len(p["geaendert"]) > limit:
        lines.append(f"  … und {len(p['geaendert']) - limit} weitere Änderungen")
    for k in list(p["neu"])[:limit]:
        lines.append(f"  neu: {short(k)}")
    if len(p["neu"]) > limit:
        lines.append(f"  … und {len(p['neu']) - limit} weitere neue Einträge")
    return "\n".join(lines)


# ---------------------------------------------------------------- an Git senden (Entwicklungsumgebung)
def git_repo() -> Path | None:
    from app.settings import program_dir
    root = program_dir()
    return root if (root / ".git").exists() and shutil.which("git") else None


def git_commands(file: Path) -> list[list[str]]:
    rel = str(Path(file).relative_to(git_repo() or Path(file).parent)).replace("\\", "/")
    return [["git", "add", "--", rel],
            ["git", "commit", "-m", f"Gelerntes: Beitrag {Path(file).stem}", "--", rel],
            ["git", "pull", "--rebase", "--autostash"],
            ["git", "push"]]


def send_to_git(runner=None, log=print) -> bool:
    """Eigenen Beitrag nach gemeinsam/beitraege schreiben, committen und pushen (nur diese Datei)."""
    import subprocess
    repo = git_repo()
    if repo is None:
        log("Kein Git-Repo (Entwicklungsumgebung) oder git nicht installiert.")
        return False
    out, n, dropped = export(repo / "gemeinsam" / "beitraege")
    log(f"Beitrag geschrieben: {out} ({n} Einträge, {dropped} persönliche weggelassen)")

    def run(cmd):
        if runner:
            return runner(cmd)
        res = subprocess.run(cmd, cwd=str(repo), capture_output=True, text=True, errors="replace")
        for line in (res.stdout + res.stderr).splitlines():
            if line.strip():
                log("  " + line)
        return res.returncode
    for cmd in git_commands(out):
        log("> " + " ".join(cmd))
        rc = run(cmd)
        if rc and cmd[1] == "commit":
            log("  (nichts Neues zu committen – weiter)")
            continue
        if rc:
            log(f"FEHLER: {' '.join(cmd)} (Code {rc})")
            return False
    return True


def first_start_import() -> str:
    """Neue Installation (noch nichts gelernt) mit mitgeliefertem gemeinsamem Gelerntem: einmal uebernehmen."""
    folder = default_folder()
    if not folder or not folder.is_dir() or (_dir() / "gelernt.json").exists():
        return ""
    try:
        p = merge([folder], include_own_file=True)
    except Exception as e:                                     # nie den Start verhindern
        return f"Gemeinsames Gelerntes nicht übernommen: {type(e).__name__}: {e}"
    return f"Gemeinsames Gelerntes übernommen: {len(p['neu'])} Einträge aus {p['beitraege']} Beitrag/Beiträgen." \
        if p["beitraege"] else ""
