#!/usr/bin/env python3
"""e621-Suche und Download fuer RhythmLoop (ohne Oberflaeche, testbar mit eigenem `opener`).

Nutzt die oeffentliche JSON-Schnittstelle https://e621.net/posts.json. Regeln der Seite: hoechstens 1 Anfrage pro Sekunde,
ein aussagekraeftiger User-Agent. Standard-Altersfreigabe ist "safe"; andere Stufen muss man bewusst waehlen.
Zugangsdaten (optional) werden nur als HTTP-Basic-Header an e621.net gesendet.
"""
import base64
import json
import os
import re
import time
import urllib.request
from urllib.parse import quote, urlparse

from version import __version__

API = "https://e621.net/posts.json"
POST_URL = "https://e621.net/posts/%d"
MIN_GAP = 1.0                       # Sekunden zwischen zwei Anfragen
MAX_FILE = 200 * 1024 * 1024        # groessere Dateien werden nicht geladen
RATINGS = {"Safe": "s", "Questionable": "q", "Explicit": "e"}
TYPES = ("gif", "webm", "mp4")
ORDERS = {"Neueste": "", "Beste Bewertung": "order:score", "Zufall": "order:random"}
IGNORED_ARTISTS = {"conditional_dnp", "unknown_artist", "anonymous_artist", "unknown_artist_signature", "third-party_edit",
                   "sound_warning", "epilepsy_warning", "animated_gif", "avoid_posting", "conditional_dnp"}
UNSAFE = re.compile(r"[\\/:*?\"<>|\x00-\x1f]")


def host_ok(url):
    p = urlparse(url)
    h = (p.hostname or "").lower()
    return p.scheme == "https" and (h == "e621.net" or h.endswith(".e621.net"))


def user_agent(username=""):
    """Allgemeiner Client-Name; ein freiwillig eingetragener e621-Benutzername wird angehaengt (wie von der Seite gewuenscht)."""
    ua = "RhythmLoop/%s" % __version__
    username = re.sub(r"[^\w .-]", "", username or "").strip()
    return ua + (" (by %s on e621)" % username if username else "")


def open_url(url, timeout=30, headers=None):
    if not host_ok(url):
        raise ValueError("Nur https://e621.net ist erlaubt: %s" % url)
    req = urllib.request.Request(url, headers=headers or {})
    return urllib.request.urlopen(req, timeout=timeout)


def build_query(tags="", rating="s", types=("gif",), max_duration=0, order=""):
    """Suchtext fuer e621. rating: 's','q','e' oder eine Liste davon; types: Teilmenge von gif/webm/mp4; order: '' | order:score | order:random."""
    parts = [t for t in re.split(r"\s+", (tags or "").strip()) if t]
    ratings = [r for r in ([rating] if isinstance(rating, str) else list(rating or [])) if r in ("s", "q", "e")]
    if len(ratings) == 1:
        parts.append("rating:" + ratings[0])
    elif 1 < len(ratings) < 3:
        parts += ["~rating:" + r for r in ratings]
    types = [t for t in (types or ()) if t in TYPES]
    if len(types) == 1:
        parts.append("type:" + types[0])
    elif 1 < len(types) < len(TYPES) + 1:
        parts += ["~type:" + t for t in types]
    if max_duration and float(max_duration) > 0:
        parts.append("duration:<=%g" % float(max_duration))
    if order in ORDERS.values() and order:
        parts.append(order)
    return " ".join(parts[:38])


def _d(x):
    """Dict oder leeres Dict (die Schnittstelle liefert nicht immer die erwartete Form)."""
    return x if isinstance(x, dict) else {}


def _artists(post):
    tags = _d(post.get("tags")).get("artist")
    tags = tags if isinstance(tags, list) else []
    return [a for a in tags if isinstance(a, str) and a and a not in IGNORED_ARTISTS]


def parse_posts(data):
    """Antwort von posts.json -> Liste einfacher Dicts; Beitraege ohne Datei-Adresse (gesperrt) oder in unerwarteter Form fehlen."""
    posts = data if isinstance(data, list) else _d(data).get("posts")
    out = []
    for p in posts if isinstance(posts, list) else []:
        try:
            if not isinstance(p, dict):
                continue
            f = _d(p.get("file"))
            url, ext = f.get("url"), str(f.get("ext") or "").lower()
            if not url or ext not in TYPES or not host_ok(url):
                continue
            pre = _d(p.get("preview")).get("url") or _d(p.get("sample")).get("url")
            art = _artists(p)
            score = p.get("score")
            score = score.get("total") if isinstance(score, dict) else score
            out.append({"id": int(p["id"]), "url": url, "ext": ext, "size": int(f.get("size") or 0),
                        "width": int(f.get("width") or 0), "height": int(f.get("height") or 0),
                        "preview": pre if isinstance(pre, str) and host_ok(pre) else None,
                        "rating": str(p.get("rating") or "?"), "score": int(score or 0),
                        "duration": float(p.get("duration") or 0.0), "artists": art, "artist": ", ".join(art),
                        "page": POST_URL % int(p["id"])})
        except (KeyError, TypeError, ValueError):
            continue            # einzelner kaputter Beitrag darf die Suche nicht abbrechen
    return out


class Client:
    """Eine Sitzung: gemeinsames Anfrage-Tempo, User-Agent, optional Zugangsdaten. opener(url, timeout, headers) -> Datei-aehnliches Objekt."""

    def __init__(self, username="", login="", api_key="", opener=open_url, clock=time.monotonic, sleep=time.sleep):
        self.username, self.login, self.api_key = username, login, api_key
        self.opener, self.clock, self.sleep = opener, clock, sleep
        self._last = None

    def headers(self):
        h = {"User-Agent": user_agent(self.username), "Accept": "application/json"}
        if self.login and self.api_key:
            h["Authorization"] = "Basic " + base64.b64encode(("%s:%s" % (self.login, self.api_key)).encode("utf-8")).decode("ascii")
        return h

    def _wait(self):
        if self._last is not None:
            gap = MIN_GAP - (self.clock() - self._last)
            if gap > 0:
                self.sleep(gap)
        self._last = self.clock()

    def _get(self, url, timeout=30):
        self._wait()
        return self.opener(url, timeout, self.headers())

    def search(self, query, page=1, limit=30):
        """Liste der Treffer (parse_posts) fuer die Seite `page` (ab 1)."""
        url = "%s?tags=%s&limit=%d&page=%d" % (API, quote(query), max(1, min(80, int(limit))), max(1, int(page)))
        with self._get(url) as r:
            return parse_posts(json.loads(r.read(5 * 1024 * 1024).decode("utf-8")))

    def preview(self, post):
        """Vorschaubild-Bytes (oder None)."""
        if not post.get("preview"):
            return None
        try:
            with self._get(post["preview"], 20) as r:
                return r.read(2 * 1024 * 1024)
        except Exception:       # noqa: BLE001 - fehlendes Vorschaubild ist kein Fehler
            return None

    def download(self, post, folder, progress=None):
        """Datei nach folder/e621_<id>.<ext> laden (vorhandene Datei wird wiederverwendet). Rueckgabe: Pfad."""
        if not host_ok(post["url"]):
            raise ValueError("Unerlaubte Adresse")
        os.makedirs(folder, exist_ok=True)
        dest = os.path.join(folder, "e621_%d.%s" % (post["id"], post["ext"]))
        if os.path.exists(dest) and os.path.getsize(dest) > 0:
            return dest
        if post.get("size") and post["size"] > MAX_FILE:
            raise ValueError("Datei zu gross (%d MB)" % (post["size"] // 2 ** 20))
        tmp, got = dest + ".part", 0
        try:
            with self._get(post["url"], 60) as r, open(tmp, "wb") as out:
                while True:
                    b = r.read(1 << 16)
                    if not b:
                        break
                    got += len(b)
                    if got > MAX_FILE:
                        raise ValueError("Datei zu gross")
                    out.write(b)
                    if progress:
                        progress(got, post.get("size") or 0)
            if got == 0:
                raise ValueError("Leere Antwort")
            os.replace(tmp, dest)
        finally:
            if os.path.exists(tmp):
                os.remove(tmp)
        return dest


def clip_info(post):
    """Angaben fuer add_clips(info=...): Titel, Kuenstler, Quelle (Beitragsseite)."""
    return {"title": "e621 #%d" % post["id"], "artist": post["artist"], "source": post["page"], "credit": True}
