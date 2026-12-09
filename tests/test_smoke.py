"""Checks that need no administrator rights and change nothing on the PC.

Run from the project folder:  python -m unittest
"""
import importlib
import json
import os
import pkgutil
import re
import threading
import unittest
import urllib.request

import clearspace
from clearspace import server
from clearspace.core import cleaner


class Layout(unittest.TestCase):
    def test_every_module_imports(self):
        names = [m.name for m in pkgutil.walk_packages(clearspace.__path__, "clearspace.")]
        self.assertGreater(len(names), 30)
        for name in names:
            with self.subTest(module=name):
                importlib.import_module(name)

    def test_shipped_files_exist(self):
        self.assertTrue(os.path.isfile(cleaner.RULES_FILE))
        for f in ("index.html", "app.js", "maint.js", "app.css", "icon.png"):
            self.assertTrue(os.path.isfile(os.path.join(server.WEB, f)), f)

    def test_source_runs_write_to_data(self):
        self.assertEqual(cleaner.DATA_DIR, os.path.join(cleaner.ROOT, "data"))

    def test_version(self):
        self.assertRegex(clearspace.__version__, r"^\d+\.\d+\.\d+$")


class Rules(unittest.TestCase):
    def test_rules_are_valid(self):
        rules = cleaner.load_rules()
        self.assertTrue(rules)
        ids = [r["id"] for r in rules]
        self.assertEqual(len(ids), len(set(ids)), "rule ids must be unique")


class Api(unittest.TestCase):
    """The local server answers read-only requests, and refuses requests without its token."""

    @classmethod
    def setUpClass(cls):
        cls.httpd = server.Server(("127.0.0.1", 0), server.Handler)
        cls.httpd.window = False
        cls.base = f"http://127.0.0.1:{cls.httpd.server_port}"
        threading.Thread(target=cls.httpd.serve_forever, daemon=True).start()
        html = urllib.request.urlopen(cls.base + "/").read().decode()
        cls.token = re.search(r'name="token" content="([^"]+)"', html).group(1)

    @classmethod
    def tearDownClass(cls):
        cls.httpd.shutdown()
        cls.httpd.server_close()

    def get(self, route, token=True):
        req = urllib.request.Request(f"{self.base}/api/{route}", headers={"X-Token": self.token} if token else {})
        with urllib.request.urlopen(req, timeout=120) as r:
            return json.loads(r.read())

    def test_needs_token(self):
        with self.assertRaises(urllib.error.HTTPError) as e:
            self.get("system", token=False)
        self.assertEqual(e.exception.code, 403)

    def test_read_only_routes(self):
        for route in ("ping", "system", "scan/status", "log", "schedule", "sysfiles", "monitor"):
            with self.subTest(route=route):
                self.assertIsInstance(self.get(route), (dict, list))
        self.assertEqual(self.get("system")["version"], clearspace.__version__)

    def test_static_files_stay_inside_web(self):
        with self.assertRaises(urllib.error.HTTPError) as e:
            urllib.request.urlopen(self.base + "/..%5C..%5Capp.py")
        e.exception.close()


if __name__ == "__main__":
    unittest.main()
