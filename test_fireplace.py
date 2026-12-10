"""Offline tests for the M3U, the guide and concat-list parsing (no ffmpeg needed)."""
import importlib
import os
import tempfile
import unittest
import xml.etree.ElementTree as ET
from unittest import mock


def load(**env):
    with mock.patch.dict(os.environ, env):
        import fireplace
        return importlib.reload(fireplace)


class FireplaceTests(unittest.TestCase):
    def test_m3u(self):
        f = load(CHANNEL_NAME="Rain & Fire", CHANNEL_NUMBER="7", BASE_URL="http://fp.example:8080/")
        self.assertEqual(f.m3u().splitlines()[2], "http://fp.example:8080/live.ts")
        self.assertIn('tvg-chno="7"', f.m3u())

    def test_epg_is_valid_xml(self):
        f = load(CHANNEL_NAME="Rain & <Fire>", GUIDE_DAYS="2", CHANNEL_DESC='"quoted" & more')
        root = ET.fromstring(f.epg())
        progs = root.findall("programme")
        self.assertEqual(len(progs), 48)
        self.assertEqual(progs[0].findtext("title"), "Rain & <Fire>")
        self.assertEqual(progs[0].get("stop"), progs[1].get("start"))

    def test_first_video_from_playlist(self):
        d = tempfile.mkdtemp()
        with open(os.path.join(d, "playlist.txt"), "w") as fh:
            fh.write("file 'part1.mp4'\ninpoint 8\noutpoint 100\nfile 'xfade1.mp4'\n")
        f = load(PLAYLIST=os.path.join(d, "playlist.txt"), VIDEO=os.path.join(d, "missing.mp4"))
        self.assertEqual(f.first_video(), os.path.join(d, "part1.mp4"))


if __name__ == "__main__":
    unittest.main()
