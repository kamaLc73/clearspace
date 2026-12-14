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
        for route in ("ping", "system", "scan/status", "log", "schedule", "monitor"):
            with self.subTest(route=route):
                self.assertIsInstance(self.get(route), (dict, list))
        self.assertEqual(self.get("system")["version"], clearspace.__version__)

    def test_static_files_stay_inside_web(self):
        with self.assertRaises(urllib.error.HTTPError) as e:
            urllib.request.urlopen(self.base + "/..%5C..%5Capp.py")
        e.exception.close()


if __name__ == "__main__":
    unittest.main()


class Updates(unittest.TestCase):
    def test_version_compare(self):
        from clearspace.setup import updater
        self.assertTrue(updater.newer("v1.3.0", "1.2.1"))
        self.assertTrue(updater.newer("v1.10.0", "1.9.9"))
        self.assertFalse(updater.newer("v1.2.1", "1.2.1"))
        self.assertFalse(updater.newer("v1.2.0", "1.2.1"))
        self.assertFalse(updater.newer("", "1.2.1"))

    def test_verify_and_swap(self):
        import hashlib
        import tempfile
        from clearspace.setup import updater
        with tempfile.TemporaryDirectory() as d:
            exe, new = os.path.join(d, "Clearspace.exe"), os.path.join(d, "Clearspace.exe.new")
            with open(exe, "wb") as f:
                f.write(b"MZold")
            with open(new, "wb") as f:
                f.write(b"MZnew!")
            sha = hashlib.sha256(b"MZnew!").hexdigest()
            updater.verify(new, 6, "sha256:" + sha, sha)
            with self.assertRaises(RuntimeError):
                updater.verify(new, 7, "", sha)
            with self.assertRaises(RuntimeError):
                updater.verify(new, 6, "sha256:" + "0" * 64, sha)
            updater.swap(exe, new)
            with open(exe, "rb") as f:
                self.assertEqual(f.read(), b"MZnew!")
            self.assertTrue(os.path.isfile(os.path.join(d, "Clearspace.old")))
            self.assertFalse(os.path.exists(new))

    def test_install_refused_from_source(self):
        from clearspace.setup import updater
        with self.assertRaises(RuntimeError):
            updater.Updater().start()

    def test_window_check(self):
        from clearspace.core import winapi
        self.assertIsInstance(winapi.window_exists("no such window title 7f3a", "Chrome_WidgetWin_1"), bool)


class Extras(unittest.TestCase):
    def test_fans_send_only_known_bios_calls(self):
        from clearspace.speedup import fans
        self.assertEqual(sorted(fans.ALLOWED), [0x26, 0x27, 0x2D])  # read speeds, read and set Max fan
        with self.assertRaises(KeyError):
            fans._call(0x28)  # anything else is refused before PowerShell runs
        self.assertEqual(fans.run_cli("nothing"), 2)

    def test_driver_updates_offer_only_newer_drivers(self):
        from clearspace.maintain import drivers
        dev = {"version": "6.0.9900.1", "date": "2026-01-10"}
        rows = [{"version": "6.0.9800.1", "date": "2026-03-01"},   # lower version
                {"version": "6.0.10016.1", "date": "2025-12-01"},  # higher version but older
                {"version": "6.0.10016.1", "date": "2026-07-13"},  # the one to offer
                {"version": "6.0", "date": "2026-08-01"}]          # another numbering
        self.assertEqual(drivers._newest(dev, rows), rows[2])
        self.assertIsNone(drivers._newest({"version": "7.0.0.1", "date": "2026-09-01"}, rows))
        fits = lambda prod, cls="Drivers (Audio)": drivers._fits_this_pc({"products": prod, "classification": cls})
        self.assertTrue(fits("Windows 11 Client, version 24H2 and later, Servicing Drivers"))
        self.assertFalse(fits("Windows 11 Client, version 24H2 and later, Servicing Drivers ARM64"))
        self.assertFalse(fits("Windows Server 2022", "Drivers (Other Hardware)"))
        self.assertFalse(fits("Windows 11", "Security Updates"))
        self.assertTrue(drivers.GENERIC_ID.match(r"ACPI\PNP0C0A"))
        self.assertFalse(drivers.GENERIC_ID.match(r"PCI\VEN_10DE&DEV_25A2&SUBSYS_88F8103C&REV_A1"))
        self.assertEqual(drivers._queries(r"USB\VID_8087&PID_0026&REV_0002"), [r"USB\VID_8087&PID_0026&REV_0002", r"USB\VID_8087&PID_0026"])

    def test_right_click_path(self):
        from clearspace.setup import shellmenu
        self.assertEqual(shellmenu.clean_path('C:"'), "C:\\")
        self.assertEqual(shellmenu.clean_path("D:"), "D:\\")
        self.assertEqual(shellmenu.clean_path(r"C:\Users\me\Desktop"), r"C:\Users\me\Desktop")
        self.assertEqual(shellmenu.clean_path(""), "")

    def test_nvidia_version(self):
        from clearspace.maintain import drivers
        self.assertEqual(drivers.nvidia_version("32.0.15.6094"), "560.94")
        self.assertEqual(drivers.nvidia_version("32.0.16.1091"), "610.91")
        self.assertEqual(drivers.nvidia_version("odd"), "odd")
