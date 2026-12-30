"""Exercise the HTTP and DLNA surface on an ephemeral loopback port."""

import json
import os
import socket
import tempfile
import threading
import unittest
from unittest.mock import patch
from urllib.request import ProxyHandler, build_opener
from xml.etree import ElementTree as ET


class ServiceTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory()
        cls.addClassCleanup(cls.tmp.cleanup)
        with patch.dict(
            os.environ, LAN=socket.gethostbyname("localhost"), LAN_PREFIX="32"
        ):
            import server
        cls.server = server
        cls.addClassCleanup(server.ROOT.rmdir)
        cls.http = server.Server(("localhost", 0), server.Handler)
        cls.base = "http://localhost:" + str(cls.http.server_port)
        cls.opener = build_opener(ProxyHandler({}))
        cls.addClassCleanup(cls.http.server_close)
        threading.Thread(target=cls.http.serve_forever, daemon=True).start()
        cls.addClassCleanup(cls.http.shutdown)

    def read(self, path):
        with self.opener.open(self.base + path, timeout=3) as r:
            return r.read()

    def test_receiver(self):
        info = json.loads(self.read("/status"))
        self.assertEqual(info["app"], "CastFerry")
        self.assertEqual(info["state"], "STOPPED")
        dev = ET.fromstring(self.read("/desc.xml"))
        self.assertEqual(dev.findtext(".//{*}friendlyName"), info["name"])
        self.assertEqual(dev.findtext(".//{*}deviceType"), self.server.DEVICE)
        for service in self.server.services:
            ET.fromstring(self.read("/" + service + ".xml"))
        self.assertIn(
            self.server.BASE + "/desc.xml", self.server.advert(self.server.DEVICE)
        )

    def test_playlist(self):
        lines = self.read("/CastFerry.m3u").decode().splitlines()
        self.assertEqual(lines[0], "#EXTM3U")
        self.assertEqual(lines[-1], self.server.BASE + "/live.m3u8")

    def test_tv_and_server_discovery_agree(self):
        from pathlib import Path

        java = Path(__file__).with_name("CastFerryActivity.java").read_text("utf-8")
        source = Path(self.server.__file__).read_text("utf-8")
        for value in ("CASTFERRY/1", "CASTFERRY/1 18765"):
            self.assertIn('"' + value + '"', java)
            self.assertIn('b"' + value + '"', source)

    def test_proxy_media_type(self):
        url = self.server.proxy_url(
            "https://media.example/fragment.png?signature=sample"
        )
        self.assertTrue(url.endswith(".ts"))
        self.assertNotIn("signature", url)
