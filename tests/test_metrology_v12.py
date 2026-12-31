"""Comprehensive unit & HTTP E2E tests for Schema v12 (P0 & P1 Advanced Metrology Suite):
- P0-1: Process Events CRUD + Chart Overlays + Insight Correlation
- P0-2: BOM Tree Hierarchy + Cross-Process Error Contribution Attribution
- P1-3: MSA (Gauge R&R ANOVA & Bilateral OEM-vs-Supplier Bias)
- P1-4: Immutable Baseline Version Lock (SHA-256 Drift Detection) & Drift Forecast
"""

from __future__ import annotations

import json
import sys
import tempfile
import threading
import unittest
import urllib.error
import urllib.request
from contextlib import closing
from pathlib import Path

APP_DIR = Path(__file__).resolve().parents[1]
if str(APP_DIR) not in sys.path:
    sys.path.insert(0, str(APP_DIR))

import db
from metrology_advanced import compute_bilateral_bias, compute_grr_study
from server import create_server
from service import AppError, VDQSService
from spc_engine import compute_drift_forecast


class TestMetrologyV12(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.db_path = Path(self.tmp.name) / "test_v12.db"

    def tearDown(self):
        self.tmp.cleanup()

    def test_drift_forecast_math(self):
        # Monotonically drifting upward toward USL = 1.0 -> should flag IMMINENT/WARNING
        recs = [
            {"val": 0.10 + i * 0.055, "is_outlier": 0, "is_revoked": 0, "is_superseded": 0}
            for i in range(12)
        ]
        fc = compute_drift_forecast(recs, upp_tol=1.0, low_tol=-1.0, horizon=6)
        self.assertTrue(fc["available"])
        self.assertIn(fc["risk_level"], ("IMMINENT", "WARNING"))
        self.assertGreater(fc["slope_per_unit"], 0.04)
        self.assertEqual(fc["target_limit_label"], "USL")
        self.assertIsNotNone(fc["cycles_to_oot"])
        self.assertLessEqual(fc["cycles_to_oot"], 10)
        self.assertEqual(len(fc["forecast_vals"]), 6)

        # Flat stable readings -> STABLE
        stable = [
            {"val": (0.02 if i % 2 == 0 else -0.02), "is_outlier": 0, "is_revoked": 0, "is_superseded": 0}
            for i in range(15)
        ]
        fc_ok = compute_drift_forecast(stable, upp_tol=1.0, low_tol=-1.0)
        self.assertEqual(fc_ok["risk_level"], "STABLE")

    def test_msa_grr_and_bilateral_bias_math(self):
        # Clean GR&R with tiny repeatability/reproducibility vs large part variation -> PASS
        grr_raw = {
            "operators": ["OpA", "OpB"],
            "parts": ["P1", "P2", "P3", "P4", "P5"],
            "values": [
                [[0.00, 0.01, -0.01], [0.50, 0.51, 0.49], [-0.50, -0.49, -0.51], [0.80, 0.81, 0.79], [-0.80, -0.79, -0.81]],
                [[0.01, 0.00, 0.02], [0.51, 0.50, 0.52], [-0.49, -0.50, -0.48], [0.81, 0.80, 0.82], [-0.79, -0.80, -0.78]],
            ],
        }
        res = compute_grr_study(grr_raw, tolerance_span=2.0)
        self.assertEqual(res["verdict"], "PASS")
        self.assertLess(res["pct_grr_tv"], 10.0)
        self.assertGreaterEqual(res["ndc"], 5)

        # Bilateral Bias with significant systematic +0.25mm offset over 1.0mm tol -> FAIL
        bias_raw = {
            "oem_label": "OEM CMM",
            "supplier_label": "Tier-1 CMM",
            "pairs": [
                {"part": f"S{i}", "oem": 0.1 * i + 0.25, "supplier": 0.1 * i}
                for i in range(1, 9)
            ],
        }
        bres = compute_bilateral_bias(bias_raw, tolerance_span=1.0)
        self.assertEqual(bres["verdict"], "FAIL")
        self.assertAlmostEqual(bres["mean_bias"], 0.25, places=3)
        self.assertTrue(bres["bias_significant"])

    def test_v12_service_end_to_end_and_rbac(self):
        with closing(db.init_db(self.db_path, seed=True)) as conn:
            self.assertEqual(conn.execute("PRAGMA user_version").fetchone()[0], 12)
            svc = VDQSService(conn)
            dqe = svc.get_user_by_identity(username="dqe.demo")
            sqe = svc.get_user_by_identity(username="sqe.demo")

            # 1. Process events seeded & CRUD + overlays
            evts = svc.list_process_events(dqe, "obj_biw_cmm")
            self.assertGreaterEqual(len(evts), 3)
            created_evt = svc.create_process_event(dqe, {
                "object_id": "obj_biw_cmm",
                "event_type": "FIXTURE_ADJUST",
                "title": "测试夹具销紧固",
                "event_time": "2026-12-10 10:00:00",
                "station_code": "OP45",
                "area": "Side Area",
            })
            self.assertEqual(created_evt["station_code"], "OP45")
            with self.assertRaises(AppError):
                svc.create_process_event(sqe, {"object_id": "obj_biw_cmm", "event_type": "OTHER", "title": "越权"})

            # Overlays present in scene, six-pack, carpet, and insights
            scene = svc.get_scene_state(dqe, "obj_biw_cmm", window_n=30, compact=True)
            self.assertTrue(scene["process_events"])
            self.assertIsNotNone(scene["active_baseline"])
            self.assertTrue(scene["active_baseline"]["in_sync"])

            sp = svc.get_six_pack(dqe, "point", "pt_biw_04", window_n=30)
            self.assertTrue(sp["process_events"])
            self.assertTrue(sp["drift_forecast"]["available"])

            cp = svc.get_carpet_plot(dqe, "obj_biw_cmm", limit_vins=30, compact=True)
            self.assertTrue(cp["process_events"])

            ins = svc.get_object_insights(dqe, "obj_biw_cmm", window_n=30)
            self.assertIn("forecast_alerts", ins)
            self.assertIn("process_events", ins)

            svc.delete_process_event(dqe, created_evt["id"])

            # 2. BOM Hierarchy & Cross-Process Attribution
            tree = svc.get_bom_tree(dqe)
            self.assertTrue(tree["roots"])
            self.assertGreaterEqual(len(tree["links"]), 4)
            # Cycle guard
            with self.assertRaises(AppError):
                svc.update_object_parent(dqe, "obj_biw_cmm", "obj_casting_arch")

            attr = svc.analyze_bom_attribution(dqe, "obj_biw_cmm", window_n=30)
            self.assertGreaterEqual(len(attr["items"]), 1)
            first_item = attr["items"][0]
            self.assertAlmostEqual(
                first_item["upstream_total_pct"] + first_item["current_station_residual_pct"],
                100.0,
                places=0,
            )
            self.assertIn(first_item["owner_tag"], ("上游件主导", "上下游共同作用", "本工序主导"))

            # 3. MSA Studies (seeded + SQE scope isolation)
            dqe_msa = svc.list_msa_studies(dqe, "ALL")
            sqe_msa = svc.list_msa_studies(sqe, "ALL")
            self.assertGreaterEqual(len(dqe_msa), 2)
            self.assertTrue(all(m["object_id"] == "obj_casting_arch" for m in sqe_msa))

            # 4. Baseline Version Lock + Drift Detection after tolerance change
            bl_before = svc.list_baselines(dqe, "obj_biw_cmm")
            self.assertTrue(bl_before["drift_check"]["has_baseline"])
            self.assertTrue(bl_before["drift_check"]["in_sync"])

            # Tighten one point tolerance -> live fingerprint should now drift from locked baseline!
            conn.execute("UPDATE measurement_points SET upp_tol=0.65, low_tol=-0.65 WHERE id='pt_biw_04'")
            bl_drifted = svc.list_baselines(dqe, "obj_biw_cmm")
            self.assertFalse(bl_drifted["drift_check"]["in_sync"])
            self.assertTrue(bl_drifted["drift_check"]["diffs"])

            # Lock a new baseline snapshot -> back in sync!
            bl_after = svc.create_baseline_snapshot(dqe, {
                "object_id": "obj_biw_cmm",
                "baseline_code": "BL-NOVA-S1-V2.2",
                "title": "收紧 B 柱公差后新冻结基线",
            })
            self.assertTrue(bl_after["drift_check"]["in_sync"])
            self.assertEqual(bl_after["drift_check"]["active_baseline_code"], "BL-NOVA-S1-V2.2")

            # 5. Object Drift Forecast scanner
            fc_scan = svc.get_object_drift_forecast(dqe, "obj_biw_cmm", window_n=30)
            self.assertGreater(fc_scan["sample_count"], 0)
            self.assertIn("IMMINENT", fc_scan["summary"])

    def test_v12_http_api_routes(self):
        srv = create_server("127.0.0.1", 0, self.db_path, quiet=True, demo=True)
        port = srv.server_port
        thread = threading.Thread(target=srv.serve_forever, daemon=True)
        thread.start()
        try:
            opener = urllib.request.build_opener(urllib.request.HTTPCookieProcessor())
            base = f"http://127.0.0.1:{port}"

            def req(method, path, payload=None):
                data = json.dumps(payload).encode("utf-8") if payload is not None else None
                headers = {"Content-Type": "application/json"} if data else {}
                r = urllib.request.Request(base + path, data=data, headers=headers, method=method)
                with opener.open(r, timeout=10) as resp:
                    return resp.status, json.loads(resp.read().decode("utf-8"))

            st, _ = req("POST", "/api/v1/auth/login", {"username": "dqe.demo", "password": "dqms2026"})
            self.assertEqual(st, 200)

            st, pe = req("GET", "/api/v1/process-events?object_id=obj_biw_cmm")
            self.assertEqual(st, 200)
            self.assertGreaterEqual(len(pe["events"]), 3)

            st, bom = req("GET", "/api/v1/bom/tree")
            self.assertEqual(st, 200)
            self.assertTrue(bom["roots"])

            st, attr = req("GET", "/api/v1/analytics/bom-attribution?parent_object_id=obj_fvs_ext")
            self.assertEqual(st, 200)
            self.assertGreaterEqual(len(attr["items"]), 2)

            st, msa = req("GET", "/api/v1/msa/studies?object_id=ALL")
            self.assertEqual(st, 200)
            self.assertGreaterEqual(len(msa["studies"]), 2)

            st, bl = req("GET", "/api/v1/baselines?object_id=obj_biw_cmm")
            self.assertEqual(st, 200)
            self.assertTrue(bl["drift_check"]["in_sync"])

            st, fc = req("GET", "/api/v1/analytics/drift-forecast?object_id=obj_biw_cmm")
            self.assertEqual(st, 200)
            self.assertIn("items", fc)
        finally:
            srv.shutdown()
            srv.server_close()


if __name__ == "__main__":
    unittest.main()
