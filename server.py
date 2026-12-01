#!/usr/bin/env python3
"""Web-Oberflaeche fuer rhythmloop (nur Standardbibliothek + rhythmloop.py).

Start:  python3 server.py [--host 0.0.0.0] [--port 8080]
Env:    RHYTHMLOOP_TOKEN  - wenn gesetzt, muss jede API-Anfrage ?token=... bzw. Header X-Token tragen
"""
import argparse
import json
import os
import re
import sys
import tempfile
import threading
import time
import uuid
import zipfile
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlparse

import rhythmloop as rl

HERE = getattr(sys, "_MEIPASS", None) or os.path.dirname(os.path.abspath(__file__))
WORK = os.path.join(tempfile.gettempdir(), "rhythmloop-work")
MAX_UPLOAD = 200 * 1024 * 1024
ALLOWED_IN = {".gif", ".mp4", ".mov", ".webm", ".mkv", ".avi", ".mp3", ".wav", ".m4a", ".ogg", ".flac"}
ID_RE = re.compile(r"^[0-9a-f]{32}$")
RENDER_LOCK = threading.Semaphore(2)  # max. 2 gleichzeitige Renderjobs
TOKEN = os.environ.get("RHYTHMLOOP_TOKEN")


def find_upload(uid):
    if not ID_RE.match(uid or ""):
        return None
    for f in os.listdir(WORK):
        if f.startswith(uid + "."):
            return os.path.join(WORK, f)
    return None


class H(BaseHTTPRequestHandler):
    server_version = "rhythmloop"

    def log_message(self, *a):
        pass

    def _json(self, obj, code=200):
        b = json.dumps(obj).encode()
        self.send_response(code)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(b)))
        self.end_headers()
        self.wfile.write(b)

    def _auth(self, q):
        if TOKEN and (q.get("token", [""])[0] != TOKEN and self.headers.get("X-Token") != TOKEN):
            self._json({"error": "Nicht autorisiert"}, 401)
            return False
        return True

    def do_GET(self):
        u = urlparse(self.path)
        q = parse_qs(u.query)
        if u.path in ("/", "/index.html"):
            b = open(os.path.join(HERE, "index.html"), "rb").read()
            self.send_response(200)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("Content-Length", str(len(b)))
            self.end_headers()
            self.wfile.write(b)
        elif u.path == "/api/zip":
            if not self._auth(q):
                return
            items = []  # ids=<oid>.<ext>,...  names=<Dateiname>,... (Namen werden bereinigt)
            ids, names = q.get("ids", [""])[0].split(","), q.get("names", [""])[0].split(",")
            for i, fid in enumerate(ids):
                m = re.match(r"^([0-9a-f]{32})\.(mp4|gif)$", fid)
                fp = os.path.join(WORK, m.group(1) + "_out." + m.group(2)) if m else None
                if fp and os.path.isfile(fp):
                    base = re.sub(r"[^A-Za-z0-9_.-]", "_", os.path.splitext(os.path.basename(names[i] if i < len(names) else ""))[0]) or "clip"
                    items.append((fp, "%02d_%s.%s" % (i + 1, base, m.group(2))))
            if not items:
                return self._json({"error": "keine Dateien"}, 404)
            tmp = os.path.join(WORK, uuid.uuid4().hex + "_zip.tmp")
            with zipfile.ZipFile(tmp, "w", zipfile.ZIP_STORED) as z:  # Medien sind schon komprimiert
                for fp, arc in items:
                    z.write(fp, arc)
            size = os.path.getsize(tmp)
            self.send_response(200)
            self.send_header("Content-Type", "application/zip")
            self.send_header("Content-Length", str(size))
            self.send_header("Content-Disposition", 'attachment; filename="rhythmloop.zip"')
            self.end_headers()
            with open(tmp, "rb") as f:
                self.wfile.write(f.read())
            os.remove(tmp)
        elif u.path.startswith("/files/"):
            if not self._auth(q):
                return
            m = re.match(r"^/files/([0-9a-f]{32})\.(mp4|gif)$", u.path)
            fp = os.path.join(WORK, m.group(1) + "_out." + m.group(2)) if m else None
            if not fp or not os.path.isfile(fp):
                return self._json({"error": "nicht gefunden"}, 404)
            size = os.path.getsize(fp)
            ctype = "video/mp4" if fp.endswith(".mp4") else "image/gif"
            rng = re.match(r"bytes=(\d+)-(\d*)", self.headers.get("Range", ""))
            start, end = (int(rng.group(1)), int(rng.group(2) or size - 1)) if rng else (0, size - 1)
            end = min(end, size - 1)
            self.send_response(206 if rng else 200)
            self.send_header("Content-Type", ctype)
            self.send_header("Accept-Ranges", "bytes")
            self.send_header("Content-Length", str(end - start + 1))
            if rng:
                self.send_header("Content-Range", "bytes %d-%d/%d" % (start, end, size))
            if q.get("dl"):
                self.send_header("Content-Disposition", 'attachment; filename="rhythmloop.%s"' % fp[-3:])
            self.end_headers()
            with open(fp, "rb") as f:
                f.seek(start)
                self.wfile.write(f.read(end - start + 1))
        else:
            self._json({"error": "nicht gefunden"}, 404)

    def do_POST(self):
        u = urlparse(self.path)
        q = {k: v[0] for k, v in parse_qs(u.query).items()}
        if not self._auth(parse_qs(u.query)):
            return
        try:
            if u.path == "/api/upload":
                ext = os.path.splitext(q.get("name", ""))[1].lower()
                if ext not in ALLOWED_IN:
                    return self._json({"error": "Dateityp nicht erlaubt"}, 400)
                n = int(self.headers.get("Content-Length", 0))
                if n <= 0 or n > MAX_UPLOAD:
                    return self._json({"error": "Dateigroesse ungueltig (max 200 MB)"}, 413)
                uid = uuid.uuid4().hex
                left = n
                with open(os.path.join(WORK, uid + ext), "wb") as f:
                    while left:
                        chunk = self.rfile.read(min(1 << 20, left))
                        if not chunk:
                            break
                        f.write(chunk)
                        left -= len(chunk)
                return self._json({"id": uid})
            if u.path == "/api/analyze":
                fp = find_upload(q.get("id"))
                if not fp:
                    return self._json({"error": "Upload unbekannt"}, 404)
                return self._json(rl.analyze(fp))
            if u.path == "/api/bpm":
                fp = find_upload(q.get("id"))
                if not fp:
                    return self._json({"error": "Upload unbekannt"}, 404)
                return self._json(rl.estimate_bpm(fp))
            if u.path == "/api/wave":
                fp = find_upload(q.get("id"))
                if not fp:
                    return self._json({"error": "Upload unbekannt"}, 404)
                n = max(50, min(int(q.get("n", 800)), 4000))
                return self._json({"peaks": rl.waveform(fp, n, float(q.get("start", 0)),
                                                         float(q["dur"]) if q.get("dur") else None)})
            if u.path == "/api/render":
                fp = find_upload(q.get("id"))
                if not fp:
                    return self._json({"error": "Upload unbekannt"}, 404)
                audio = find_upload(q["audio"]) if q.get("audio") else None
                fmt = "gif" if q.get("format") == "gif" else "mp4"
                oid = uuid.uuid4().hex
                out = os.path.join(WORK, oid + "_out." + fmt)
                bpm = float(q.get("bpm", 120))
                if not 30 <= bpm <= 300:
                    return self._json({"error": "BPM muss 30..300 sein"}, 400)
                ana, bpl = None, int(q["bpl"]) if q.get("bpl") else None
                if q.get("bar") and bpl is None:  # an den Takt des Liedes anpassen
                    ana = rl.analyze(fp)
                    bpl = rl.fit_bpl(ana["suggested_beats_per_loop"], int(q["bar"]))
                with RENDER_LOCK:
                    res = rl.render(
                        fp, out, bpm, analysis=ana,
                        beats_per_loop=bpl,
                        total_beats=int(q["beats"]) if q.get("beats") else None,
                        anchor=int(q["anchor"]) if q.get("anchor") else None,
                        fps=float(q["fps"]) if q.get("fps") else None,
                        max_width=int(q.get("width", 640)),
                        audio=audio, audio_offset=float(q.get("offset", 0)),
                        snap=q.get("snap", "1") != "0",
                        aspect=q.get("aspect", "orig"), fit=q.get("fit", "cover"),
                        pingpong=q.get("pp") == "1", fade=max(0.0, min(float(q.get("fade", 0)), 10.0)))
                res["url"] = "/files/%s.%s" % (oid, fmt)
                return self._json(res)
            return self._json({"error": "nicht gefunden"}, 404)
        except SystemExit as e:  # rhythmloop meldet Fehler per SystemExit
            sys.stderr.write("Fehler bei %s:\n%s\n" % (u.path, e))  # Details nur ins Server-Log
            return self._json({"error": "Datei nicht lesbar oder kein gültiges Format (%s)" % str(e).split("\n")[0].rstrip(":")}, 422)
        except (ValueError, KeyError) as e:
            return self._json({"error": "Ungueltige Parameter: %s" % e}, 400)


def cleanup(max_age=24 * 3600):
    """Alte Uploads/Ergebnisse im Arbeitsordner entfernen."""
    now = time.time()
    for f in os.listdir(WORK):
        fp = os.path.join(WORK, f)
        try:
            if os.path.isfile(fp) and now - os.path.getmtime(fp) > max_age:
                os.remove(fp)
        except OSError:
            pass


def make_server(host="127.0.0.1", port=8080):
    os.makedirs(WORK, exist_ok=True)
    cleanup()
    return ThreadingHTTPServer((host, port), H)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--host", default="127.0.0.1")
    ap.add_argument("--port", type=int, default=8080)
    a = ap.parse_args()
    if a.host not in ("127.0.0.1", "localhost") and not TOKEN:
        print("WARNUNG: Oeffentlich erreichbar ohne RHYTHMLOOP_TOKEN - jeder kann Dateien hochladen und rendern.")
    srv = make_server(a.host, a.port)
    print("rhythmloop laeuft auf http://%s:%d" % (a.host, a.port))
    srv.serve_forever()


if __name__ == "__main__":
    main()
