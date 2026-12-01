#!/usr/bin/env python3
"""Rauchtest fuer die fertige Anwendung: startet sie, laedt ein GIF hoch, analysiert und rendert (mp4 + gif).

Nutzung: python smoke_exe.py <pfad-zur-RhythmLoop(.exe)> <pfad-zu-ffmpeg>   (ffmpeg nur zum Erzeugen des Test-GIFs)
Nur Standardbibliothek.
"""
import json
import os
import socket
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.request

exe, ffmpeg = sys.argv[1], sys.argv[2]
with socket.socket() as _s:  # freien Port selbst waehlen: nie mit einer alten Instanz sprechen
    _s.bind(("127.0.0.1", 0))
    PORT = _s.getsockname()[1]
BASE = "http://127.0.0.1:%d" % PORT


def call(path, data=None, method=None):
    req = urllib.request.Request(BASE + path, data=data, method=method or ("POST" if data is not None else "GET"))
    with urllib.request.urlopen(req, timeout=120) as r:
        return r.read()


def j(path, data=None):
    return json.loads(call(path, data, "POST" if data is not None or path.startswith("/api/") else None))


tmp = tempfile.mkdtemp()
gif = os.path.join(tmp, "t.gif")
subprocess.run([ffmpeg, "-v", "error", "-y", "-f", "lavfi", "-i", "testsrc=size=96x64:rate=25:duration=2", gif], check=True)

proc = subprocess.Popen([exe, "--port", str(PORT), "--no-browser"], stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
try:
    for _ in range(80):  # onefile entpackt beim ersten Start: bis ~40 s warten
        try:
            html = call("/").decode()
            break
        except (urllib.error.URLError, ConnectionError, OSError):
            if proc.poll() is not None:
                raise SystemExit("Programm vorzeitig beendet:\n" + proc.stdout.read().decode(errors="replace"))
            time.sleep(0.5)
    else:
        raise SystemExit("Server startet nicht")
    assert "RHYTHMLOOP" in html, "index.html fehlt/leer"
    uid = j("/api/upload?name=t.gif", open(gif, "rb").read())["id"]
    ana = j("/api/analyze?id=" + uid, b"")
    assert ana["loop"]["length"] > 0 and ana["width"] == 96, ana
    for fmt in ("mp4", "gif"):
        r = j("/api/render?id=%s&bpm=120&beats=4&format=%s&aspect=9:16&fade=0.2&pp=1" % (uid, fmt), b"")
        data = call(r["url"])
        assert len(data) > 1000, (fmt, len(data))
        print("%s ok: %s bytes, %s" % (fmt, len(data), r["size"]))
    try:  # GIF hat keine Tonspur: die Server-Meldung 422 ist hier das erwartete Ergebnis, kein Absturz
        j("/api/wave?id=%s&n=100" % uid, b"")
    except urllib.error.HTTPError as e:
        assert e.code == 422, e.code
    print("SMOKE OK")
finally:
    # onefile startet einen Kindprozess: unter Windows den ganzen Prozessbaum beenden
    if os.name == "nt":
        subprocess.run(["taskkill", "/F", "/T", "/PID", str(proc.pid)], capture_output=True)
    else:
        proc.terminate()
    try:
        proc.wait(15)
    except subprocess.TimeoutExpired:
        proc.kill()
