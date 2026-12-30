import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import preferences as prefs


class Settings(unittest.TestCase):
    def test_roundtrip(self):
        with (
            tempfile.TemporaryDirectory() as d,
            patch.object(prefs, "PATH", Path(d) / "options.json"),
        ):
            self.assertEqual(prefs.load(), prefs.DEFAULT)
            settings = dict(
                name="书房 & 电视",
                codec="hevc",
                rate=8,
                height=720,
                cores=1,
                copy=False,
                fps=30,
            )
            prefs.save(settings)
            self.assertEqual(prefs.load(), dict(prefs.DEFAULT, **settings))
            for bad in (
                dict(fps=0),
                dict(rate=41),
                dict(name=" "),
                dict(cores=0),
                dict(codec="jpeg"),
                dict(height=2160),
                dict(fallback=1),
            ):
                with self.assertRaises(ValueError):
                    prefs.save(bad)
            self.assertEqual(prefs.load()["name"], settings["name"])

    def test_title(self):
        self.assertEqual(
            prefs.title(
                '<item xmlns:dc="urn:dc"><dc:title>第 3 集</dc:title></item>', ""
            ),
            "第 3 集",
        )
        self.assertNotIn(
            "token", prefs.title("", "https://xfyvideo.online/m.php?token=test")
        )


if __name__ == "__main__":
    unittest.main()
