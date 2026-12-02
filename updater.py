#!/usr/bin/env python3
"""Selbst-Update der Windows-EXE aus den GitHub-Releases (ohne Zusatzpakete).

Ablauf: neuestes Release abfragen -> ZIP + SHA256-Datei laden -> Pruefsumme vergleichen -> sicher entpacken ->
ein kleines Skript wartet, bis RhythmLoop beendet ist, kopiert die neuen Dateien ueber den Programmordner und startet neu.

Sicherheit: nur HTTPS zu github.com / api.github.com / *.githubusercontent.com (auch nach Weiterleitungen); ohne passende
SHA256-Pruefsumme wird nichts installiert; Entpacken schuetzt vor Pfaden ausserhalb des Zielordners. Projekte und
Einstellungen (%APPDATA%) liegen ausserhalb des Programmordners und bleiben unberuehrt.
"""
import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import urllib.request
import zipfile
from urllib.parse import urlparse

from version import REPO, __version__

ASSET_ZIP = "RhythmLoop-win64.zip"
ASSET_SHA = ASSET_ZIP + ".sha256"
EXE_NAME = "RhythmLoop.exe"
API_LATEST = "https://api.github.com/repos/%s/releases/latest"
HOSTS = ("github.com", "api.github.com")
HOST_SUFFIX = (".githubusercontent.com",)
MAX_ZIP = 600 * 1024 * 1024


class UpdateError(Exception):
    pass


def parse_version(s):
    """'v3.5.0' -> (3, 5, 0); ungueltig -> None. Zusaetze wie '-rc1' werden ignoriert."""
    m = re.match(r"^[vV]?(\d+(?:\.\d+){0,3})", (s or "").strip())
    return tuple(int(x) for x in m.group(1).split(".")) if m else None


def is_newer(candidate, current):
    a, b = parse_version(candidate), parse_version(current)
    if a is None or b is None:
        return False
    n = max(len(a), len(b))
    return a + (0,) * (n - len(a)) > b + (0,) * (n - len(b))


def host_ok(url):
    u = urlparse(url)
    h = (u.hostname or "").lower()
    return u.scheme == "https" and (h in HOSTS or any(h.endswith(s) for s in HOST_SUFFIX))


def open_url(url, timeout=20):
    """HTTPS-Antwort oeffnen (Weiterleitungen werden danach auf erlaubte Hosts geprueft)."""
    if not host_ok(url):
        raise UpdateError("Adresse nicht erlaubt: %s" % url)
    req = urllib.request.Request(url, headers={"User-Agent": "RhythmLoop-Updater/%s" % __version__, "Accept": "application/vnd.github+json"})
    resp = urllib.request.urlopen(req, timeout=timeout)
    if not host_ok(resp.geturl()):
        resp.close()
        raise UpdateError("Weiterleitung auf nicht erlaubten Host")
    return resp


def fetch_latest(repo=REPO, opener=open_url):
    """Neuestes (nicht-Entwurf, nicht-Vorab-)Release: {tag, name, notes, page, zip_url, zip_size, sha_url} oder None."""
    try:
        with opener(API_LATEST % repo) as r:
            data = json.loads(r.read(2_000_000).decode("utf-8"))
    except UpdateError:
        raise
    except Exception as e:  # noqa: BLE001
        raise UpdateError("Keine Verbindung zu GitHub (%s)" % e) from e
    if not isinstance(data, dict) or not data.get("tag_name"):
        return None
    assets = {a.get("name"): a for a in data.get("assets") or [] if isinstance(a, dict)}
    z, s = assets.get(ASSET_ZIP), assets.get(ASSET_SHA)
    return {"tag": str(data["tag_name"]), "name": str(data.get("name") or data["tag_name"]), "notes": str(data.get("body") or ""),
            "page": str(data.get("html_url") or ""), "zip_url": z and z.get("browser_download_url"), "zip_size": z and z.get("size"),
            "sha_url": s and s.get("browser_download_url")}


def check(current=__version__, repo=REPO, opener=open_url):
    """Gibt die Release-Infos zurueck, wenn es eine neuere Version gibt, sonst None."""
    info = fetch_latest(repo, opener)
    return info if info and is_newer(info["tag"], current) else None


def sha256_file(path, block=1 << 20):
    h = hashlib.sha256()
    with open(path, "rb") as fh:
        for chunk in iter(lambda: fh.read(block), b""):
            h.update(chunk)
    return h.hexdigest()


def parse_sha_file(text):
    m = re.search(r"\b([0-9a-fA-F]{64})\b", text or "")
    return m.group(1).lower() if m else None


def download(url, dest, progress=None, opener=open_url, limit=MAX_ZIP):
    with opener(url, 60) as r, open(dest, "wb") as out:
        total = int(r.headers.get("Content-Length") or 0)
        got = 0
        while True:
            chunk = r.read(1 << 18)
            if not chunk:
                break
            got += len(chunk)
            if got > limit:
                raise UpdateError("Download zu gross")
            out.write(chunk)
            if progress:
                progress(got, total)
    return got


def safe_extract(zip_path, dest):
    """Entpackt nur Dateien innerhalb von `dest` (Schutz vor '../'-Pfaden und absoluten Pfaden)."""
    root = os.path.realpath(dest)
    with zipfile.ZipFile(zip_path) as z:
        bad = z.testzip()
        if bad:
            raise UpdateError("ZIP beschaedigt (%s)" % bad)
        for m in z.infolist():
            target = os.path.realpath(os.path.join(root, m.filename))
            if target != root and not target.startswith(root + os.sep):
                raise UpdateError("Unzulaessiger Pfad im ZIP: %s" % m.filename)
        z.extractall(root)


def prepare(info, workdir=None, progress=None, opener=open_url):
    """Laedt, prueft und entpackt das Update. Rueckgabe: (workdir, Ordner mit dem neuen Programm)."""
    if not info.get("zip_url") or not info.get("sha_url"):
        raise UpdateError("Das Release enthaelt kein ZIP mit Pruefsumme - kein automatisches Update moeglich.")
    work = workdir or tempfile.mkdtemp(prefix="rl_update_")
    try:
        with opener(info["sha_url"]) as r:
            want = parse_sha_file(r.read(4096).decode("utf-8", "replace"))
        if not want:
            raise UpdateError("Pruefsumme im Release nicht lesbar.")
        zp = os.path.join(work, ASSET_ZIP)
        download(info["zip_url"], zp, progress, opener)
        if sha256_file(zp) != want:
            raise UpdateError("Pruefsumme stimmt nicht - Download verworfen.")
        out = os.path.join(work, "neu")
        os.makedirs(out, exist_ok=True)
        safe_extract(zp, out)
        os.remove(zp)
        src = os.path.join(out, "RhythmLoop")
        if not os.path.isfile(os.path.join(src, EXE_NAME)):
            raise UpdateError("Im ZIP fehlt RhythmLoop\\%s." % EXE_NAME)
        return work, src
    except BaseException:
        shutil.rmtree(work, ignore_errors=True)
        raise


def can_write(folder):
    try:
        fd, p = tempfile.mkstemp(prefix=".rl_w", dir=folder)
        os.close(fd)
        os.remove(p)
        return True
    except OSError:
        return False


def is_frozen():
    return bool(getattr(sys, "frozen", False))


def app_dir():
    return os.path.dirname(os.path.abspath(sys.executable)) if is_frozen() else os.path.dirname(os.path.abspath(__file__))


def _q(p):
    return p.replace("%", "%%")


CREATE_NO_WINDOW = 0x08000000
CREATE_NEW_PROCESS_GROUP = 0x00000200


def script_text(app, src, work, pid=None, restart=True, exe=EXE_NAME, log=None):
    """Windows-Skript: kurz warten, `src` ueber `app` kopieren, neu starten, aufraeumen.

    Es wird NICHT auf eine PID gewartet (tasklist/find) - das hat in der Praxis endlos geschleift. Stattdessen kopiert robocopy
    mit Wiederholungen (/R:60 /W:1): Dateien, die das noch laufende Programm sperrt, werden uebernommen, sobald es beendet ist.
    `pid` steht nur im Protokoll."""
    log = log or os.path.join(tempfile.gettempdir(), "rhythmloop_update.log")
    lines = ["@echo off", "chcp 65001 >nul", 'set "APP=%s"' % _q(app), 'set "SRC=%s"' % _q(src), 'set "WORK=%s"' % _q(work), 'set "LOG=%s"' % _q(log),
             'echo Update startet (Programm-PID %s) > "%%LOG%%"' % (pid if pid is not None else "?"),
             "ping -n 3 127.0.0.1 >nul",
             'robocopy "%SRC%" "%APP%" /E /R:60 /W:1 /NFL /NDL /NJH /NJS /NP >> "%LOG%" 2>&1',
             "if errorlevel 8 goto fail", 'echo OK >> "%LOG%"', "goto done", ":fail", 'echo FEHLER: Dateien konnten nicht ersetzt werden >> "%LOG%"', ":done"]
    if restart:
        lines.append('start "" "%%APP%%\%s"' % exe)
    lines += ['rmdir /s /q "%WORK%" >nul 2>&1', '(goto) 2>nul & del "%~f0"']
    return "\r\n".join(lines) + "\r\n"


def launch_flags():
    """Nur CREATE_NO_WINDOW (+ eigene Prozessgruppe). NICHT mit DETACHED_PROCESS mischen: dann hat cmd.exe keine Konsole und jedes
    Hilfsprogramm darin (tasklist, find, ping, robocopy) oeffnet ein eigenes sichtbares Konsolenfenster."""
    return CREATE_NO_WINDOW | CREATE_NEW_PROCESS_GROUP


def launch(script_path):
    """Skript starten (laeuft nach dem Ende des Programms weiter). Umgebung ohne PyInstaller-Variablen, sonst haelt sich die neue EXE
    fuer den alten Entpackordner."""
    env = {k: v for k, v in os.environ.items() if not k.startswith("_PYI") and k != "_MEIPASS2"}
    subprocess.Popen(["cmd.exe", "/c", script_path], creationflags=launch_flags(), env=env, close_fds=True,
                     stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)


def install(work, src, pid=None, restart=True, app=None):
    """Skript schreiben und starten; danach muss das Programm sich beenden. Rueckgabe: Skriptpfad."""
    app = app or app_dir()
    path = os.path.join(tempfile.gettempdir(), "rl_update_%d.cmd" % os.getpid())     # ausserhalb von `work` (wird geloescht)
    with open(path, "w", encoding="utf-8", newline="") as fh:
        fh.write(script_text(app, src, work, pid or os.getpid(), restart))
    launch(path)
    return path
