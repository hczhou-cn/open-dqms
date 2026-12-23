"""Window, detail, incremental recalculation and migration regression cases."""

import json
import sys
import tempfile
import unittest
from pathlib import Path
from contextlib import closing

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import db
from service import AppError, VDQSService
from spc_engine import compute_spc


class P1(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.path = Path(tmp.name) / "test.db"
        self.c = db.init_db(self.path, seed=True)
        self.addCleanup(self.c.close)
        self.s = VDQSService(self.c)
        self.u = self.s.get_user_by_role("dqe")
        self.oid = "obj_biw_cmm"

    def test_window_details_frames(self):
        s, u, o = self.s, self.u, self.oid
        samples = s.list_object_samples(u, o)["vins"]
        anchor = samples[-4]
        kwargs = dict(window_n=6, shift=anchor["shift"], last1_vin=anchor["vin"])
        scene = s.get_scene_state(u, o, compact=True, **kwargs)
        self.assertEqual(scene["active_vin"], anchor["vin"])
        self.assertEqual(len(scene["vins"]), 6)
        vin = scene["vins"][0]["vin"]
        full = s.get_scene_state(u, o, vin=vin, **kwargs)
        frame = s.get_playback_frame(u, o, vin, **kwargs)
        self.assertEqual(frame["revision"], scene["revision"])
        self.assertLess(len(json.dumps(frame)), len(json.dumps(scene)) // 5)
        for group in ("points", "functional_dims"):
            for item in full[group]:
                cell = frame[group].get(item["id"], [None, "#cbd5e1", "MISSING", False, None])
                self.assertEqual((cell[0], cell[1], cell[3]), (item["latest_dev"], item["color"], item["is_oot"]))
                if group == "points":
                    self.assertEqual((cell[2], cell[4]), (item["level"], item["tol_pct"]))
        ids = [p["id"] for p in scene["points"][:3]]
        details = s.get_card_details(u, o, ids, **kwargs)["points"]
        for p in full["points"][:3]:
            for key in ("recent_trend", "excluded_samples"):
                self.assertNotIn(key, scene["points"][0])
                self.assertEqual(p[key], details[p["id"]][key])
        with self.assertRaises(AppError):
            s.get_playback_frame(u, o, samples[-1]["vin"], **kwargs)
        with self.assertRaises(AppError):
            s.get_playback_frame(u, o, "", start_time="2099-01-01")
        for invalid in [[], ids + ["no-such-point"], ids * 34, "point"]:
            with self.assertRaises(AppError):
                s.get_card_details(u, o, invalid)

    def test_capability_and_excluded(self):
        s, u, o = self.s, self.u, self.oid
        scale = self.c.execute("select id from color_scales where metric_type='CPK'").fetchone()[0]
        scene = s.get_scene_state(u, o, compact=True, color_scale_id=scale)
        pt = next(p for p in scene["points"] if p["latest_dev"] is not None)
        self.assertEqual(pt["color"], pt["capability_style"][0])
        pid = pt["id"]
        mid = self.c.execute(
            "select id from current_values where vin=? and point_id=?", (scene["active_vin"], pid)
        ).fetchone()[0]
        s.toggle_value_outlier(u, mid, True, "P1")
        frame = s.get_playback_frame(u, o, "")
        self.assertGreater(frame["revision"], scene["revision"])
        self.assertNotIn(pid, frame["points"])
        detail = s.get_card_details(u, o, [pid])["points"][pid]
        self.assertIn(mid, [ex["id"] for ex in detail["excluded_samples"]])
        self.assertTrue(detail["recent_trend"][-1]["is_outlier"])

    def test_batch_and_carpet_equivalence(self):
        s, u, o = self.s, self.u, self.oid
        small = s.get_batch_spc(u, o, window_n=10, compact=True)
        full = s.get_batch_spc(u, o, window_n=10)
        self.assertEqual(small["summary"], full["summary"])
        for a, b in zip(small["items"], full["items"]):
            self.assertEqual(a["point_id"], b["point_id"])
            for key, value in a["spc"].items():
                self.assertEqual(b["spc"][key], value)
        for only in (True, False):
            a, b = [s.get_carpet_plot(u, o, compact=flag, only_oot=only, limit_vins=7) for flag in (False, True)]
            self.assertEqual(a["vin_pass_rates"], b["vin_pass_rates"])
            self.assertEqual(len(a["rows"]), len(b["rows"]))
            for left, right in zip(a["rows"], b["rows"]):
                self.assertEqual(left["id"], right["id"])
                for sample, packed in zip(b["vins"], right["cells"]):
                    cell = left["cells"].get(sample["vin"])
                    if not cell:
                        self.assertIsNone(packed)
                        continue
                    self.assertEqual((packed[0], bool(packed[2])), (cell["val"], cell["is_outlier"]))
                    self.assertEqual(
                        tuple(b["palette"][packed[1]]), (cell["color"], cell["text_color"], cell["label"])
                    )

    def small_object(self):
        self.oid = self.s.create_object(self.u, {"name": "P1 test"})["id"]
        for code in "ABC":
            self.s.create_point(self.u, self.oid, dict(id=code, point_code=code, upp_tol=0.8, low_tol=-0.2))

    def upload(self, lines):
        text = "vin,point_code,nominal,actual_val,measure_time\n" + "\n".join(lines)
        return self.s.upload_measurements(self.u, self.oid, "test.csv", text, "STANDARD_CSV")["batch_id"]

    def test_kpi_and_ecn(self):
        self.small_object()
        self.upload(["V1,A,10,10.7,2026-01-01"] + [f"V{i},B,10,10.9,2026-01-0{i}" for i in range(1, 10)])
        s, u, o = self.s, self.u, self.oid
        k = s.get_batch_spc(u, o, compact=True)["summary"]
        self.assertEqual(
            (k["avg_pass_rate"], k["point_avg_pass_rate"], k["coverage_rate"], k["valid_count"]), (10, 50, 66.67, 10)
        )
        self.assertEqual(s.list_object_samples(u, o)["vins"][0]["oot_count"], 1)
        s.import_points_csv(u, o, "p.csv", "point_code,upp_tol,ecn\nA,0.6,P1-ECN")
        self.assertEqual(s.list_object_samples(u, o)["vins"][0]["oot_count"], 2)
        k = s.get_batch_spc(u, o, compact=True, start_time="2099-01-01")["summary"]
        self.assertEqual((k["avg_pass_rate"], k["point_avg_pass_rate"], k["coverage_rate"]), (None, None, 0))

    def test_incremental_matches_rebuild(self):
        self.small_object()
        s, u, o = self.s, self.u, self.oid
        self.upload([f"V{i},{code},10,10.{j},2026-01-0{i}" for i in (1, 2, 3) for j, code in enumerate("ABC", 1)])

        def formula(code, expr):
            return s.create_functional_dim(u, dict(object_id=o, name=code, func_code=code, formula_expr=expr))["id"]

        ab = formula("AB", "{A}-{B}")
        bc = formula("BC", "{B}-{C}")

        def rows():
            return {
                (fd, vin): (value, t, shift)
                for fd, vin, value, t, shift in self.c.execute(
                    "select func_dim_id,vin,deviation,measure_time,shift from functional_dim_values where object_id=?",
                    (o,),
                )
            }

        def compare():
            current = rows()
            vins = s.list_object_samples(u, o)["vins"]
            s.refresh_sample_index(o)
            s.recompute_object_func_dims(o)
            self.assertEqual(rows(), current)
            self.assertEqual(vins, s.list_object_samples(u, o)["vins"])

        def unchanged():
            return list(
                map(
                    tuple,
                    self.c.execute(
                        "select id,vin from functional_dim_values where object_id=? and (func_dim_id=? or vin!='V1') order by id",
                        (o, bc),
                    ),
                )
            )

        keep = unchanged()
        mid = self.c.execute("select id from current_values where point_id='A' and vin='V1'").fetchone()[0]
        s.toggle_value_outlier(u, mid, True, "P1")
        self.assertEqual(keep, unchanged())
        self.assertNotIn((ab, "V1"), rows())
        compare()
        s.toggle_value_outlier(u, mid, False)
        self.assertIn((ab, "V1"), rows())
        compare()
        bid = self.upload(["V1,A,10,10.4,2026-02-01", "V1,B,10,10.1,2026-02-01"])
        decisions = [
            dict(id=r[0], resolution="remeasure_seq2")
            for r in self.c.execute("select id from quarantine_items where batch_id=?", (bid,))
        ]
        s.resolve_quarantine_batch(u, bid, decisions)
        self.assertAlmostEqual(rows()[ab, "V1"][0], 0.3)
        self.assertNotIn((bc, "V1"), rows())
        compare()
        s.rollback_batch(u, bid, "P1")
        compare()
        self.assertEqual(len(rows()), 6)

    def test_nelson_alternation(self):
        for values, hit in [([0, 1] * 7, True), ([0, 1] * 6 + [1, 0], False), ([0, 1] * 6 + [0], False)]:
            records = [dict(val=x) for x in values]
            flags = compute_spc(records, 2, -2, compact=True)["nelson_flags"]
            self.assertEqual(flags, compute_spc(records, 2, -2)["nelson_flags"])
            self.assertEqual(any(f.startswith("R4:") for f in flags), hit)

    def test_v1_upgrade_preserves_rows(self):
        path = self.path.with_name("v1.db")
        with closing(db.get_connection(path)) as conn:
            conn.executescript(db.SCHEMA_SQL)
            db.seed_database(conn)
            db._migrate(conn)
            conn.commit()
            old = conn.execute("select count(*) from measurement_values").fetchone()[0]
        with closing(db.init_db(path)) as conn:
            self.assertEqual(conn.execute("pragma user_version").fetchone()[0], db.SCHEMA_VERSION)
            self.assertEqual(conn.execute("select count(*) from measurement_values").fetchone()[0], old)
            self.assertEqual(conn.execute("pragma integrity_check").fetchone()[0], "ok")
            service = VDQSService(conn)
            user = service.get_user_by_role("dqe")
            self.assertEqual(len(service.list_object_samples(user, self.oid)["vins"]), 30)
        self.assertEqual(len(list(path.parent.glob("v1.db.*.bak"))), 1)
