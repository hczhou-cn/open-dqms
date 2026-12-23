from pathlib import Path
import sys
import tempfile
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import db
from engine_demo import OBJECT
from contextlib import closing
import json
import measurement_window
from service import VDQSService, AppError


class Benchmark(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.c = db.init_db(Path(tmp.name) / "cockpit.db", seed=True)
        self.addCleanup(self.c.close)
        self.s = VDQSService(self.c)
        self.u = self.s.get_user_by_role("dqe")

    def groups(self, dimension, **kw):
        return self.s.get_benchmark(self.u, dimension, **kw)["groups"]

    def test_rollup(self):
        original = self.c.total_changes
        for dimension, count in (("vehicle", 4), ("plant", 2), ("line", 5), ("supplier", 3)):
            rows = self.groups(dimension)
            self.assertEqual(len(rows), count)
            self.assertEqual(sum(r["valid_count"] for r in rows), 17040)
        ec = self.groups("vehicle", vehicle="Apex-X2")[0]
        self.assertEqual(len(ec["members"]), 2)
        cockpit = self.s.get_cockpit(self.u, vehicle="Apex-X2")
        for key, value in cockpit["summary"].items():
            self.assertEqual(ec[key], value)
        self.assertEqual(self.c.total_changes, original)

    def test_device_remeasure(self):
        oid = "obj_biw_vision"
        devices = self.groups("device", object_id=oid)
        self.assertEqual([r["valid_count"] for r in devices], [3, 180])
        for row in devices:
            detail = self.s.get_cockpit(self.u, oid, device_code=row["label"])
            for key, value in detail["summary"].items():
                self.assertEqual(row[key], value)
        self.assertEqual(devices[0]["small_count"], 1)
        self.assertIsNone(self.groups("device", object_id=OBJECT, window_n=1)[0]["cpk_ok_rate"])

    def test_windows(self):
        partial = self.groups("plant", window_n=3, shift="A班")
        self.assertEqual(sum(r["sample_count"] for r in partial), 15)
        for row in self.groups("device", start_time="2099-01-01"):
            self.assertIsNone(row["avg_pass_rate"])
            self.assertEqual(row["alert_count"], 0)
        for args in (dict(dimension="unknown"), dict(window_n=-1), dict(last1_vin="a"),
                     dict(device_code="b"), dict(remeasure_seq=1), dict(shift="xx")):
            with self.assertRaises(AppError):
                self.s.get_benchmark(self.u, **args)

    def test_permissions(self):
        sqe = self.s.get_user_by_role("sqe")
        for dim in ("vehicle", "plant", "line", "device", "supplier"):
            data = self.s.get_benchmark(sqe, dim)
            self.assertEqual([o["id"] for g in data["groups"] for o in g["members"]], ["obj_casting_arch"])
            self.assertNotIn("SUP-DEMO", str(data))
        with self.assertRaises(AppError):
            self.s.get_benchmark(sqe, object_id=OBJECT)
        with self.assertRaises(AppError):
            self.s.get_benchmark(dict(self.u, perms={}))
        with self.assertRaises(AppError):
            self.s.update_object_ledger(sqe, "obj_casting_arch", {"plant": "Other"})

    def test_ledger(self):
        fields = dict(plant="Plant 2", vehicle="Series 2", production_line="BIW-01", supplier_code="Y")
        self.s.update_object_ledger(self.u, OBJECT, fields)
        saved = self.s.update_object_ledger(self.u, OBJECT, {"default_interface_type": "STANDARD_CSV"})
        self.assertEqual(fields, {k:saved[k] for k in fields})
        self.assertEqual(len([r for r in self.groups("line") if r["label"] == "BIW-01"]), 2)
        for key in ("production_line", "supplier_code"):
            self.s.update_object_ledger(self.u, OBJECT, {key:""})
        self.assertFalse(self.groups("line", object_id=OBJECT)[0]["assigned"])
        self.assertFalse(self.groups("supplier", object_id=OBJECT)[0]["assigned"])
        audit = self.c.execute("SELECT before_json,after_json FROM audit_logs WHERE action='OBJECT_LEDGER_UPDATE' ORDER BY id DESC").fetchone()
        self.assertEqual([json.loads(v)["supplier_code"] for v in audit], ["Y",""])
        for payload in (dict(plant=" "), dict(vehicle=[]), dict(production_line="x"*121)):
            with self.assertRaises(AppError):
                self.s.update_object_ledger(self.u, OBJECT, payload)

    def test_v5_preserved(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "legacy.db"
            with closing(db.get_connection(path)) as old:
                old.execute("PRAGMA foreign_keys=OFF")
                old.executescript(db.SCHEMA_SQL)
                db.seed_database(old)
                db._migrate(old)
                measurement_window.install_index(old)
                db._install_v3(old)
                db._install_v4(old)
                db._install_v5(old)
                old.commit()
                rows = old.execute("SELECT count(*) FROM measurement_values").fetchone()[0]
            with closing(db.init_db(path)) as new:
                self.assertEqual(new.execute("PRAGMA user_version").fetchone()[0], db.SCHEMA_VERSION)
                self.assertEqual(new.execute("SELECT COUNT(*) FROM org_objects WHERE production_line=''").fetchone()[0], 4)
                self.assertEqual(new.execute("SELECT count(*) FROM measurement_values").fetchone()[0], rows)
                self.assertFalse(new.execute("PRAGMA foreign_key_check").fetchall())
            with closing(db.get_connection(next(path.parent.glob("*.bak")))) as backup:
                self.assertEqual(backup.execute("PRAGMA user_version").fetchone()[0], 5)
