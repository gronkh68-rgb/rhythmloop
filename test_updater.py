import io
import json
import os
import subprocess
import sys
import tempfile
import unittest
import zipfile

import updater as up


class Resp(io.BytesIO):
    def __init__(self, data, url="https://github.com/x", length=True):
        super().__init__(data)
        self.headers = {"Content-Length": str(len(data))} if length else {}
        self._url = url

    def geturl(self):
        return self._url


def make_zip(path, files):
    with zipfile.ZipFile(path, "w") as z:
        for name, data in files.items():
            z.writestr(name, data)
    with open(path, "rb") as fh:
        return fh.read()


class FakeNet:
    """Ersetzt open_url: liefert vorbereitete Antworten je Adresse."""
    def __init__(self, routes):
        self.routes, self.calls = routes, []

    def __call__(self, url, timeout=20):
        self.calls.append(url)
        if not up.host_ok(url):
            raise up.UpdateError("nicht erlaubt")
        v = self.routes[url]
        return v() if callable(v) else Resp(v, url)


def release(tag="v9.9.9", zip_url="https://github.com/o/r/releases/download/%s/RhythmLoop-win64.zip", with_assets=True):
    a = [{"name": up.ASSET_ZIP, "browser_download_url": zip_url % tag, "size": 10},
         {"name": up.ASSET_SHA, "browser_download_url": zip_url % tag + ".sha256", "size": 87}] if with_assets else []
    return json.dumps({"tag_name": tag, "name": "RhythmLoop " + tag[1:], "body": "Neu: Updates", "html_url": "https://github.com/o/r/releases/tag/" + tag, "assets": a}).encode()


class TestVersion(unittest.TestCase):
    def test_parse_and_compare(self):
        self.assertEqual(up.parse_version("v3.5.0"), (3, 5, 0))
        self.assertEqual(up.parse_version("3.10"), (3, 10))
        self.assertEqual(up.parse_version("v4.0.0-rc1"), (4, 0, 0))
        self.assertIsNone(up.parse_version("kaputt"))
        self.assertIsNone(up.parse_version(""))
        self.assertTrue(up.is_newer("v3.10.0", "3.9.5"))          # numerisch, nicht als Text
        self.assertTrue(up.is_newer("v3.5.1", "3.5.0"))
        self.assertTrue(up.is_newer("v4", "3.9.9"))
        self.assertFalse(up.is_newer("v3.5.0", "3.5.0"))
        self.assertFalse(up.is_newer("v3.4.0", "3.5.0"))
        self.assertFalse(up.is_newer("v3.5", "3.5.0"))
        self.assertFalse(up.is_newer("murks", "3.5.0"))

    def test_host_check(self):
        for ok in ("https://api.github.com/repos/a/b/releases/latest", "https://github.com/a/b/releases/download/v1/x.zip",
                   "https://objects.githubusercontent.com/abc", "https://release-assets.githubusercontent.com/x"):
            self.assertTrue(up.host_ok(ok), ok)
        for bad in ("http://github.com/x", "https://evilgithub.com/x", "https://github.com.evil.org/x", "https://example.com/x",
                    "https://xgithubusercontent.com/x", "file:///etc/passwd", "ftp://github.com/x", "https://github.com@evil.org/x"):
            self.assertFalse(up.host_ok(bad), bad)

    def test_version_module_matches_format(self):
        from version import __version__
        self.assertIsNotNone(up.parse_version(__version__))


class TestFetch(unittest.TestCase):
    def test_newer_release_found(self):
        net = FakeNet({up.API_LATEST % "o/r": release("v9.9.9")})
        info = up.check("3.5.0", "o/r", net)
        self.assertEqual((info["tag"], info["notes"]), ("v9.9.9", "Neu: Updates"))
        self.assertTrue(info["zip_url"].endswith(".zip") and info["sha_url"].endswith(".sha256"))

    def test_same_or_older_is_none(self):
        for tag in ("v3.5.0", "v3.4.9"):
            self.assertIsNone(up.check("3.5.0", "o/r", FakeNet({up.API_LATEST % "o/r": release(tag)})))

    def test_errors_are_reported_not_raised_as_crash(self):
        def boom():
            raise OSError("offline")
        with self.assertRaises(up.UpdateError):
            up.fetch_latest("o/r", FakeNet({up.API_LATEST % "o/r": boom}))
        self.assertIsNone(up.fetch_latest("o/r", FakeNet({up.API_LATEST % "o/r": b"{}"})))      # kein Release
        self.assertIsNone(up.fetch_latest("o/r", FakeNet({up.API_LATEST % "o/r": b"[]"})))
        with self.assertRaises(up.UpdateError):
            up.fetch_latest("o/r", FakeNet({up.API_LATEST % "o/r": b"kein json"}))

    def test_release_without_assets(self):
        info = up.fetch_latest("o/r", FakeNet({up.API_LATEST % "o/r": release(with_assets=False)}))
        self.assertIsNone(info["zip_url"])
        with self.assertRaises(up.UpdateError):
            up.prepare(info)


class TestPrepare(unittest.TestCase):
    def setUp(self):
        self.d = tempfile.mkdtemp()
        self.zp = os.path.join(self.d, "src.zip")

    def routes(self, files, sha=None):
        data = make_zip(self.zp, files)
        import hashlib
        h = hashlib.sha256(data).hexdigest() if sha is None else sha
        z = "https://github.com/o/r/releases/download/v9/RhythmLoop-win64.zip"
        return {z: data, z + ".sha256": (h + " *RhythmLoop-win64.zip\n").encode()}, {"zip_url": z, "sha_url": z + ".sha256"}

    def good(self):
        return {"RhythmLoop/RhythmLoop.exe": b"MZ-neu", "RhythmLoop/_internal/a.dll": b"dll", "LIESMICH.txt": b"x"}

    def test_good_update_is_extracted(self):
        r, info = self.routes(self.good())
        prog = []
        work, src = up.prepare(info, None, lambda a, b: prog.append((a, b)), FakeNet(r))
        try:
            self.assertEqual(open(os.path.join(src, "RhythmLoop.exe"), "rb").read(), b"MZ-neu")
            self.assertTrue(os.path.isfile(os.path.join(src, "_internal", "a.dll")))
            self.assertTrue(prog and prog[-1][0] == prog[-1][1])             # Fortschritt bis 100 %
        finally:
            import shutil
            shutil.rmtree(work, ignore_errors=True)

    def test_wrong_checksum_rejected_and_cleaned(self):
        r, info = self.routes(self.good(), sha="0" * 64)
        before = {n for n in os.listdir(tempfile.gettempdir()) if n.startswith("rl_update_")}
        with self.assertRaisesRegex(up.UpdateError, "Pruefsumme"):
            up.prepare(info, None, None, FakeNet(r))
        after = {n for n in os.listdir(tempfile.gettempdir()) if n.startswith("rl_update_")}
        self.assertEqual(after - before, set(), "Arbeitsordner muss aufgeraeumt werden")

    def test_missing_or_garbage_checksum_rejected(self):
        r, info = self.routes(self.good())
        r[info["sha_url"]] = b"keine pruefsumme hier"
        with self.assertRaises(up.UpdateError):
            up.prepare(info, None, None, FakeNet(r))

    def test_zip_slip_rejected(self):
        r, info = self.routes({"../evil.txt": b"x", "RhythmLoop/RhythmLoop.exe": b"MZ"})
        with self.assertRaisesRegex(up.UpdateError, "Pfad"):
            up.prepare(info, None, None, FakeNet(r))
        self.assertFalse(os.path.exists(os.path.join(tempfile.gettempdir(), "evil.txt")))
        r, info = self.routes({"/abs/evil.txt": b"x", "RhythmLoop/RhythmLoop.exe": b"MZ"})
        with self.assertRaises(up.UpdateError):
            up.prepare(info, None, None, FakeNet(r))

    def test_zip_without_exe_rejected(self):
        r, info = self.routes({"RhythmLoop/readme.txt": b"x"})
        with self.assertRaisesRegex(up.UpdateError, "fehlt"):
            up.prepare(info, None, None, FakeNet(r))

    def test_redirect_to_foreign_host_rejected(self):
        """open_url prueft auch das Ziel nach Weiterleitungen."""
        import urllib.request
        real = urllib.request.urlopen
        urllib.request.urlopen = lambda req, timeout=0: Resp(b"x", "https://evil.example.org/x.zip")
        try:
            with self.assertRaisesRegex(up.UpdateError, "Weiterleitung"):
                up.open_url("https://github.com/o/r/releases/download/v9/RhythmLoop-win64.zip")
            urllib.request.urlopen = lambda req, timeout=0: Resp(b"x", "https://objects.githubusercontent.com/abc")
            with up.open_url("https://github.com/o/r/releases/download/v9/RhythmLoop-win64.zip") as r:
                self.assertEqual(r.read(), b"x")
        finally:
            urllib.request.urlopen = real
        with self.assertRaises(up.UpdateError):
            up.open_url("http://github.com/insecure")

    def test_download_size_limit(self):
        with self.assertRaisesRegex(up.UpdateError, "gross"):
            up.download("https://github.com/x", os.path.join(self.d, "o.bin"), None, FakeNet({"https://github.com/x": b"a" * 5000}), limit=1000)


class TestScript(unittest.TestCase):
    def test_script_content(self):
        t = up.script_text(r"C:\Prog Files\Rhythm Loop", r"C:\Temp\neu\RhythmLoop", r"C:\Temp\w", 4242, True)
        self.assertIn("\r\n", t)
        for needle in ('set "APP=C:\\Prog Files\\Rhythm Loop"', 'set "SRC=C:\\Temp\\neu\\RhythmLoop"', "PID eq 4242", "robocopy", 'start "" "%APP%\\RhythmLoop.exe"',
                       "if errorlevel 8 goto fail", 'rmdir /s /q "%WORK%"'):
            self.assertIn(needle, t)
        self.assertNotIn("/MIR", t)                                        # nie Dateien im Programmordner loeschen
        self.assertNotIn("start", up.script_text("a", "b", "c", 1, False).replace('"start', "").split(":done")[1].split("rmdir")[0])
        self.assertIn("%%", up.script_text("C:\\100%\\x", "b", "c", 1))       # Prozentzeichen in Pfaden maskiert

    def test_can_write(self):
        d = tempfile.mkdtemp()
        self.assertTrue(up.can_write(d))
        self.assertFalse(up.can_write(os.path.join(d, "gibtsnicht")))

    @unittest.skipUnless(sys.platform == "win32", "nur unter Windows")
    def test_script_really_replaces_files(self):
        import shutil
        base = tempfile.mkdtemp()
        app, work = os.path.join(base, "app"), os.path.join(base, "work")
        src = os.path.join(work, "neu", "RhythmLoop")
        os.makedirs(os.path.join(app, "_internal")), os.makedirs(os.path.join(src, "_internal"))
        for p, c in ((os.path.join(app, "RhythmLoop.exe"), "alt"), (os.path.join(app, "_internal", "a.dll"), "alt"), (os.path.join(app, "nutzer.txt"), "bleibt"),
                     (os.path.join(src, "RhythmLoop.exe"), "neu"), (os.path.join(src, "_internal", "a.dll"), "neu"), (os.path.join(src, "_internal", "b.dll"), "neu")):
            open(p, "w").write(c)
        cmd = os.path.join(base, "u.cmd")
        log = os.path.join(base, "u.log")
        open(cmd, "w", newline="").write(up.script_text(app, src, work, 999999, restart=False, log=log))      # PID gibt es nicht -> sofort los
        r = subprocess.run(["cmd.exe", "/c", cmd], capture_output=True, timeout=120)
        self.assertEqual(open(os.path.join(app, "RhythmLoop.exe")).read(), "neu", open(log).read() if os.path.exists(log) else r.stderr)
        self.assertEqual(open(os.path.join(app, "_internal", "b.dll")).read(), "neu")
        self.assertEqual(open(os.path.join(app, "nutzer.txt")).read(), "bleibt")
        self.assertFalse(os.path.exists(work), "Arbeitsordner muss aufgeraeumt sein")
        self.assertIn("OK", open(log).read())
        shutil.rmtree(base, ignore_errors=True)


if __name__ == "__main__":
    unittest.main()
