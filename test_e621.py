import io
import json
import os
import tempfile
import unittest

import e621


def post(i, ext="gif", url=True, artists=("meister",), rating="s"):
    return {"id": i, "rating": rating, "score": {"total": 5}, "duration": 2.5,
            "file": {"url": ("https://static1.e621.net/data/aa/bb/x%d.%s" % (i, ext)) if url else None, "ext": ext, "size": 10, "width": 8, "height": 6},
            "preview": {"url": "https://static1.e621.net/data/preview/x%d.jpg" % i},
            "tags": {"artist": list(artists)}}


class Resp(io.BytesIO):
    def __enter__(self):
        return self

    def __exit__(self, *a):
        self.close()


class TestE621(unittest.TestCase):
    def test_query(self):
        q = e621.build_query("cat  dog", "s", ("gif",), 0, "")
        self.assertEqual(q, "cat dog rating:s type:gif")
        q = e621.build_query("", ["s", "q"], ("gif", "webm"), 10, "order:score")
        self.assertEqual(q, "~rating:s ~rating:q ~type:gif ~type:webm duration:<=10 order:score")
        self.assertEqual(len(e621.build_query(" ".join("t%d" % i for i in range(60)), "s", (), 0).split()), 38)
        self.assertEqual(e621.build_query("", "x", ("exe",), 0, "bogus"), "")

    def test_parse(self):
        data = {"posts": [post(1), post(2, url=False), post(3, ext="swf"), post(4, artists=("conditional_dnp", "unknown_artist")),
                          post(5, artists=("a", "b"))]}
        p = e621.parse_posts(data)
        self.assertEqual([x["id"] for x in p], [1, 4, 5])
        self.assertEqual((p[0]["artist"], p[1]["artist"], p[2]["artist"]), ("meister", "", "a, b"))
        self.assertEqual(p[0]["page"], "https://e621.net/posts/1")
        self.assertEqual(e621.clip_info(p[2])["source"], "https://e621.net/posts/5")
        self.assertEqual(e621.parse_posts(None), [])
        p1 = post(11)
        for odd in ([p1], {"posts": [p1, "x", 5, None, [1]]}, {"posts": "kaputt"}, {"success": False, "reason": "x"}, []):
            e621.parse_posts(odd)                                            # darf nie abstuerzen
        self.assertEqual([x["id"] for x in e621.parse_posts([p1])], [11])
        q = post(12)
        q["tags"], q["score"], q["preview"], q["file"]["size"] = ["liste"], 7, "kein dict", None
        r = e621.parse_posts({"posts": [q]})
        self.assertEqual((r[0]["artist"], r[0]["score"], r[0]["preview"]), ("", 7, None))
        bad = post(9)
        bad["file"]["url"] = "http://evil.example/x.gif"
        self.assertEqual(e621.parse_posts({"posts": [bad]}), [])

    def test_hosts_und_agent(self):
        self.assertTrue(e621.host_ok("https://e621.net/posts.json") and e621.host_ok("https://static1.e621.net/a"))
        for u in ("http://e621.net/", "https://e621.net.evil.com/", "https://evil.com/e621.net", "ftp://e621.net/"):
            self.assertFalse(e621.host_ok(u), u)
        with self.assertRaises(ValueError):
            e621.open_url("https://example.com/")
        self.assertTrue(e621.user_agent().startswith("RhythmLoop/") and "(" not in e621.user_agent())
        self.assertIn("by Anna on e621", e621.user_agent("Anna<>"))

    def test_client_tempo_header_download(self):
        calls, sleeps, now = [], [], [100.0]
        files = {"posts.json": json.dumps({"posts": [post(7)]}).encode(), "x7.gif": b"GIF89a" + b"0" * 50, "x7.jpg": b"jpg"}

        def opener(url, timeout, headers):
            calls.append((url, headers))
            for k, v in files.items():
                if url.split("?")[0].endswith(k):
                    return Resp(v)
            raise OSError("404")

        def sleep(s):
            sleeps.append(s)
            now[0] += s
        c = e621.Client("", "me", "key", opener, clock=lambda: now[0], sleep=sleep)
        res = c.search("cat rating:s", page=2, limit=500)
        self.assertEqual(len(res), 1)
        self.assertIn("limit=80", calls[0][0])
        self.assertIn("page=2", calls[0][0])
        self.assertTrue(calls[0][1]["Authorization"].startswith("Basic "))
        self.assertTrue(calls[0][1]["User-Agent"].startswith("RhythmLoop/"))
        self.assertEqual(c.preview(res[0]), b"jpg")
        self.assertEqual(sleeps and round(sleeps[0], 3), 1.0)                       # Abstand zwischen Anfragen
        with tempfile.TemporaryDirectory() as d:
            seen = []
            p = c.download(res[0], d, lambda a, b: seen.append(a))
            self.assertEqual(os.path.basename(p), "e621_7.gif")
            self.assertEqual(os.path.getsize(p), 56)
            self.assertTrue(seen and not any(n.endswith(".part") for n in os.listdir(d)))
            n = len(calls)
            self.assertEqual(c.download(res[0], d), p)
            self.assertEqual(len(calls), n, "vorhandene Datei wird nicht neu geladen")
            files["x7.gif"] = b""
            os.remove(p)
            with self.assertRaises(ValueError):
                c.download(res[0], d)
            self.assertEqual(os.listdir(d), [])
            c2 = e621.Client(opener=lambda *a: Resp(b""))
        self.assertIsNone(c2.preview({"preview": None}))
        self.assertNotIn("Authorization", c2.headers())


if __name__ == "__main__":
    unittest.main()
