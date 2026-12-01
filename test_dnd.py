import unittest

import dnd


class TestDrop(unittest.TestCase):
    def test_classify(self):
        r = dnd.classify_drop(["a.GIF", "b.mp4", "c.MP3", "d.wav", "e.rlp", "f.txt", "g.MOV", "h"])
        self.assertEqual(r["clips"], ["a.GIF", "b.mp4", "g.MOV"])
        self.assertEqual(r["audio"], ["c.MP3", "d.wav"])
        self.assertEqual(r["project"], ["e.rlp"])
        self.assertEqual(r["other"], ["f.txt", "h"])
        self.assertEqual(dnd.classify_drop([]), {"clips": [], "audio": [], "project": [], "other": []})

    def test_ohne_windows_ohne_wirkung(self):
        import sys
        if sys.platform == "win32":
            self.skipTest("nur ausserhalb von Windows")
        self.assertFalse(dnd.DropTarget(object(), lambda p: None).ok)


if __name__ == "__main__":
    unittest.main()
