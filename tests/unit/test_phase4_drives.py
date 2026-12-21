"""Phase 4 drive manager + identify-missing tests."""

import json
import os
import tempfile
import unittest
from pathlib import Path

from canonical.db import open_canonical
from canonical.drives import (discover_drives, export_registry,
                              map_drive, registry_slots, sync_registry)
from canonical.identify import diagnose_folder, parse_folder


def fake_sysfs(root: Path):
    dev, sys_ = root / "dev", root / "sys"
    (dev / "disk" / "by-id").mkdir(parents=True)
    (dev / "sr0").touch(); (dev / "sr1").touch()
    os.symlink("../../sr1", dev / "disk" / "by-id" /
               "usb-ASUS_BC-12D2HT_032510230095-0:0")
    for name, vendor, model, sg in (
            ("sr0", "MATSHITA", "DVD-RAM UJ8E0", "sg2"),
            ("sr1", "ASUS", "BC-12D2HT", "sg4")):
        d = sys_ / "class" / "block" / name / "device"
        (d / "scsi_generic" / sg).mkdir(parents=True)
        (d / "vendor").write_text(vendor + "\n")
        (d / "model").write_text(model + "\n")
    return dev, sys_


class DiscoveryTest(unittest.TestCase):
    def test_discovery_identity_and_sg(self):
        with tempfile.TemporaryDirectory() as td:
            dev, sys_ = fake_sysfs(Path(td))
            drives = discover_drives(dev, sys_)
            self.assertEqual(len(drives), 2)
            asus = next(d for d in drives
                        if d["device_path"] == "/dev/sr1")
            self.assertTrue(asus["identity"].startswith("usb-ASUS"))
            self.assertEqual(asus["sg_path"], "/dev/sg4")
            self.assertEqual(asus["label_hint"], "ASUS BC-12D2HT")


class RegistryTest(unittest.TestCase):
    def test_auto_map_missing_and_remap(self):
        with tempfile.TemporaryDirectory() as td:
            db = Path(td) / "canonical.db"
            con = open_canonical(db)
            try:
                found = [
                    {"identity": "usb-A", "device_path": "/dev/sr0",
                     "sg_path": "/dev/sg2", "label_hint": "A"},
                    {"identity": "usb-B", "device_path": "/dev/sr1",
                     "sg_path": "/dev/sg4", "label_hint": "B"},
                ]
                drives = sync_registry(con, found)
                self.assertEqual(
                    [(d["identity"], d["mapped_worker"]) for d in drives],
                    [("usb-A", "ripper-1"), ("usb-B", "ripper-2")])
                # B unplugged, C plugged into sr1: B missing, C mapped
                # to next free (ripper-3; ripper-2 stays reserved for B).
                drives = sync_registry(con, [
                    found[0],
                    {"identity": "usb-C", "device_path": "/dev/sr1",
                     "sg_path": "/dev/sg4", "label_hint": "C"}])
                by_id = {d["identity"]: d for d in drives}
                self.assertEqual(by_id["usb-B"]["status"], "missing")
                self.assertEqual(by_id["usb-C"]["mapped_worker"],
                                 "ripper-3")
                slots = registry_slots(drives)
                self.assertEqual([s["worker"] for s in slots],
                                 ["ripper-1", "ripper-3"])
                # Manual remap steals the worker from the old drive.
                map_drive(con, "usb-C", "ripper-2")
                drives = sync_registry(con, [
                    found[0],
                    {"identity": "usb-C", "device_path": "/dev/sr1",
                     "sg_path": "/dev/sg4", "label_hint": "C"}])
                by_id = {d["identity"]: d for d in drives}
                self.assertEqual(by_id["usb-C"]["mapped_worker"],
                                 "ripper-2")
                self.assertIsNone(by_id["usb-B"]["mapped_worker"])
                path = export_registry(con, db)
                data = json.loads(path.read_text())
                self.assertEqual(len(data["slots"]), 2)
                with self.assertRaises(ValueError):
                    map_drive(con, "usb-C", "bogus")
            finally:
                con.close()


class IdentifyTest(unittest.TestCase):
    def test_parse_and_diagnose(self):
        self.assertEqual(parse_folder("Fast & Furious (2009)"),
                         ("Fast & Furious", 2009))
        self.assertEqual(parse_folder("Overboard"), ("Overboard", None))
        with tempfile.TemporaryDirectory() as td:
            movies = Path(td)
            folder = movies / "Overboard"
            folder.mkdir()
            (folder / "Overboard.mkv").touch()
            con = open_canonical(":memory:")
            try:
                report = diagnose_folder(con, movies, "Overboard", {})
                self.assertTrue(any("no (Year)" in p
                                    for p in report["problems"]))
                self.assertEqual(report["video_files"],
                                 ["Overboard.mkv"])
            finally:
                con.close()


if __name__ == "__main__":
    unittest.main()
