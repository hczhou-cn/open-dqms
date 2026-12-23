from pathlib import Path
import sys
import tempfile
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import db
from engine_demo import OBJECT
from service import VDQSService, AppError


class QualityCockpit(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.c = db.init_db(Path(tmp.name) / "cockpit.db", seed=True)
        self.addCleanup(self.c.close)
        self.s = VDQSService(self.c)
        self.u = self.s.get_user_by_role("dqe")

    def test_combined_from_raw_counts_and_point_distribution(self):
        original = self.c.total_changes
        data = self.s.get_cockpit(self.u)
        self.assertEqual(self.c.total_changes, original)
        total = data["summary"]
        self.assertEqual((len(data["objects"]), total["sample_count"], total["valid_count"]), (5, 150, 17040))
        points = []
        for obj in data["objects"]:
            batch = self.s.get_batch_spc(self.u, obj["id"], window_n=30, compact=True)
            for field, value in batch["summary"].items():
                self.assertEqual(obj[field], value)
            points.extend(batch["items"])
        six = sorted(p["spc"]["six_sigma"] for p in points)
        self.assertEqual(total["cii"], six[int(len(six) * .95)])
        for key, field in [(False, "avg_pass_rate"), (True, "key_pass_rate")]:
            stats = [p["spc"] for p in points if not key or p["kpc_level"] in ("CC", "SC", "KPC")]
            n = sum(p["n"] for p in stats)
            self.assertEqual(total[field], round(100 * sum(p["pass_count"] for p in stats) / n, 2))
            self.assertEqual(n, sum(d["key_valid_count" if key else "valid_count"] for d in data["daily"]))
        self.assertEqual(sum(d["pass_count"] for d in data["daily"]), total["pass_count"])
        self.assertEqual(sum(d["total_points"] for d in data["levels"]), total["total_points"])

    def test_access(self):
        sqe = self.s.get_user_by_role("sqe")
        data = self.s.get_cockpit(sqe)
        self.assertEqual([o["id"] for o in data["objects"]], ["obj_casting_arch"])
        for row in data["alerts"] + data["risks"]:
            self.assertEqual(row["object_id"], "obj_casting_arch")
        self.assertFalse(self.s.get_cockpit(sqe, vehicle="Apex-X2")["objects"])
        with self.assertRaises(AppError):
            self.s.get_cockpit(sqe, OBJECT)
        with self.assertRaises(AppError):
            self.s.get_cockpit(dict(self.u, perms={}))

    def test_vehicle_and_window(self):
        data = self.s.get_cockpit(self.u, vehicle="Apex-X2", window_n=4, shift="A班")
        self.assertEqual(len(data["objects"]), 2)
        self.assertEqual(data["summary"]["sample_count"], 8)
        self.assertEqual(data["summary"]["small_count"], 14)
        for args in (dict(window_n=-1), dict(device_code="OTHER"), dict(last1_vin="wrong"),
                     dict(remeasure_seq=1), dict(start_time="2026-12-20", end_time="2026-12-01")):
            with self.assertRaises(AppError):
                self.s.get_cockpit(self.u, **args)

    def test_empty_and_sparse(self):
        data = self.s.get_cockpit(self.u, start_time="2099-01-01")
        self.assertEqual(len(data["objects"]), 5)
        for field in ("cii", "avg_pass_rate", "key_pass_rate", "cpk_ok_rate"):
            self.assertIsNone(data["summary"][field])
        self.assertFalse(data["alerts"] or data["risks"] or data["daily"])
        data = self.s.get_cockpit(self.u, "obj_biw_vision", remeasure_seq=2)
        self.assertEqual(data["summary"]["valid_count"], 3)
        self.assertEqual(sum(x["valid_count"] for x in data["vins"]), 3)

    def test_evidence_and_last1(self):
        engine = self.s.get_cockpit(self.u, OBJECT)
        self.assertEqual(engine["summary"]["alert_count"], 3)
        self.assertEqual(len({a["id"] for a in engine["alerts"]}), 3)
        filtered = self.s.get_cockpit(self.u, OBJECT, window_n=1, last1_vin="DEMO-ENG-0016")
        self.assertEqual([a["rule_type"] for a in filtered["alerts"]], ["LOW_CPK"])
        self.assertEqual(filtered["vins"][0]["pass_rate"], filtered["summary"]["avg_pass_rate"])
        self.assertIsNone(filtered["summary"]["cpk_ok_rate"])
        self.assertIsNone(filtered["summary"]["cii"])
        self.c.execute("UPDATE measurement_values SET is_outlier=1 WHERE object_id=? AND vin=?", (OBJECT, "DEMO-ENG-0016"))
        filtered = self.s.get_cockpit(self.u, OBJECT, window_n=1, last1_vin="DEMO-ENG-0016")
        self.assertEqual(filtered["summary"]["valid_count"], 0)
        self.assertFalse(filtered["alerts"])
