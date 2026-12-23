"""End-to-End Automated Test Suite for VDQS (FR-001 ~ FR-015 / TC-001 ~ TC-038)."""

from __future__ import annotations

import json
import sqlite3
import sys
import tempfile
import threading
import unittest
from pathlib import Path
from urllib.error import HTTPError
from urllib.request import Request, urlopen

APP_DIR = Path(__file__).resolve().parent.parent
if str(APP_DIR) not in sys.path:
    sys.path.insert(0, str(APP_DIR))

from cmm_parsers import INTERFACE_PROFILES, build_sample_contents
from server import create_server
from spc_engine import compute_spc


class VDQSE2ETestCase(unittest.TestCase):
    def setUp(self) -> None:
        self.tmpdir = tempfile.TemporaryDirectory()
        self.db_path = Path(self.tmpdir.name) / "test_vdqs.sqlite3"
        self.srv = create_server("127.0.0.1", 0, db_path=self.db_path, quiet=True, demo=True)
        self.cookies = {}
        self.conn = sqlite3.connect(str(self.db_path))
        self.conn.row_factory = sqlite3.Row
        self.port = self.srv.server_address[1]
        self.base_url = f"http://127.0.0.1:{self.port}"
        self.thread = threading.Thread(target=self.srv.serve_forever, daemon=True)
        self.thread.start()

    def tearDown(self) -> None:
        self.srv.shutdown()
        self.srv.server_close()
        self.conn.close()
        self.tmpdir.cleanup()

    def req(self, method: str, path: str, body=None, role: str = "dqe", username: str = ""):
        data = json.dumps(body).encode("utf-8") if body is not None else None
        username = (
            username
            or dict(
                admin="sys.admin",
                dqe="dqe.demo",
                shop_qa="qa.demo",
                qm_manager="qm.demo",
                cmm="cmm.demo",
                sqe="sqe.demo",
            )[role]
        )
        if username not in self.cookies:
            credentials = {
                "username": username,
                "password": "test-viewer-2026" if username == "viewer.demo" else "dqms2026",
            }
            login = Request(
                self.base_url + "/api/v1/auth/login",
                json.dumps(credentials).encode(),
                {"Content-Type": "application/json"},
            )
            with urlopen(login, timeout=10) as response:
                self.cookies[username] = response.headers["Set-Cookie"].split(";")[0]
        headers = {"Cookie": self.cookies[username]}
        if data is not None:
            headers["Content-Type"] = "application/json"
        r = Request(self.base_url + path, data=data, headers=headers, method=method)
        try:
            with urlopen(r, timeout=10) as resp:
                raw = resp.read().decode("utf-8")
                ctype = resp.headers.get("Content-Type", "")
                return resp.status, (json.loads(raw) if "application/json" in ctype else raw)
        except HTTPError as err:
            raw = err.read().decode("utf-8")
            try:
                payload = json.loads(raw)
            except Exception:
                payload = {"raw": raw}
            return err.code, payload

    # --- TC-001, TC-002: Lightweight CAD 3D Scene & Safe Failure Protection (FR-001) ---
    def test_01_scene_state_and_cad_converter_protection(self):
        st, body = self.req("GET", "/api/v1/objects/obj_biw_cmm/scene-state")
        self.assertEqual(st, 200)
        self.assertEqual(len(body["points"]), 500)
        self.assertEqual(body["active_model"]["version"], "v2.1")
        # Verify callout card trend entries carry measurement ID for right-click delete & immediate recalc
        pt0 = body["points"][0]
        self.assertGreater(len(pt0["recent_trend"]), 0)
        self.assertIn("id", pt0["recent_trend"][0])
        sample_id = pt0["recent_trend"][-1]["id"]
        st_del, _ = self.req("PATCH", f"/api/v1/measurements/{sample_id}/outlier", {"is_outlier": True, "reason": "右键剔除测试"})
        self.assertEqual(st_del, 200)
        _, body_after = self.req("GET", "/api/v1/objects/obj_biw_cmm/scene-state")
        pt0_after = [p for p in body_after["points"] if p["id"] == pt0["id"]][0]
        self.assertEqual(pt0_after["spc"]["n"], pt0["spc"]["n"] - 1)
        # Restore sample so subsequent assertions stay deterministic
        st_res, _ = self.req("PATCH", f"/api/v1/measurements/{sample_id}/outlier", {"is_outlier": False, "reason": "恢复测试"})
        self.assertEqual(st_res, 200)

        # EX-05: Proprietary binary .jt without commercial SDK fails cleanly & keeps v2.1 active
        st_jt, jt_res = self.req(
            "POST", "/api/v1/objects/obj_biw_cmm/models",
            {"version": "v9.9-jt", "file_name": "secret.jt", "content_text": "BINARY_PROPRIETARY_JT_HEADER_XYZ"},
        )
        self.assertEqual(st_jt, 201)
        self.assertEqual(jt_res["convert_status"], "FAILED")
        self.assertEqual(jt_res["is_active"], 0)

        # Verify old v2.1 is still active
        _, scene2 = self.req("GET", "/api/v1/objects/obj_biw_cmm/scene-state")
        self.assertEqual(scene2["active_model"]["version"], "v2.1")

    # --- TC-009, TC-010: All 6 Mainstream CMM Interfaces + SHA-256 409 Idempotency (FR-004) ---
    def test_02_all_six_cmm_interfaces_and_duplicate_409(self):
        st, ifaces = self.req("GET", "/api/v1/measurement-interfaces")
        self.assertEqual(st, 200)
        self.assertEqual(len(ifaces["interfaces"]), 6)

        samples = build_sample_contents()
        for prof in INTERFACE_PROFILES:
            code = prof["code"]
            fname = prof["sample_file"]
            content = samples[fname]
            st_up, res = self.req(
                "POST", "/api/v1/uploads/measurements",
                {"object_id": "obj_biw_cmm", "interface_type": code, "file_name": fname, "content": content},
                role="cmm",
            )
            self.assertEqual(st_up, 201, f"Interface {code} failed: {res}")
            self.assertEqual(res["interface_type"], code)
            self.assertEqual(res["status"], "Committed")
            self.assertEqual(res["record_count"], 5)

        # TC-010 / RULE-007: Re-uploading identical Q-DAS DFQ triggers 409 Conflict
        st_dup, dup_res = self.req(
            "POST", "/api/v1/uploads/measurements",
            {"object_id": "obj_biw_cmm", "interface_type": "QDAS_DFQ", "file_name": "sample_qdas.dfq", "content": samples["sample_qdas.dfq"]},
            role="cmm",
        )
        self.assertEqual(st_dup, 409)
        self.assertIn("409", dup_res["error"])

    # --- TC-011, TC-012, TC-013: Quarantine Resolution, MRB Lock 422 & Clean Rollback (FR-005) ---
    def test_03_quarantine_and_batch_rollback_guards(self):
        # Resolve seeded Quarantine batch BAT-20261215-Q03
        st_r, res = self.req(
            "POST",
            "/api/v1/uploads/BAT-20261215-Q03/resolve",
            {
                "decisions": [
                    {"id": "QITEM-01", "resolution": "map_alias", "target_point_id": "pt_biw_04"},
                    {"id": "QITEM-02", "resolution": "remeasure_seq2"},
                    {"id": "QITEM-03", "resolution": "mark_outlier"},
                ]
            },
        )
        self.assertEqual(st_r, 200)
        self.assertEqual(res["status"], "Committed")
        self.assertEqual(res["resolved_count"], 3)

        # Verify alias saved & remeasure_seq=2 persisted & outlier marked
        alias_cnt = self.conn.execute(
            "SELECT COUNT(*) AS c FROM point_aliases WHERE alias_code='2000B12_10810_Y_OLD'"
        ).fetchone()["c"]
        self.assertEqual(alias_cnt, 1)
        seq2 = self.conn.execute(
            "SELECT MAX(remeasure_seq) AS s FROM measurement_values WHERE vin='XDMNOVAS26008130'"
        ).fetchone()["s"]
        self.assertGreaterEqual(seq2, 2)

        # TC-012 / RULE-009: BAT-20261214-002 has an unclosed MRB/8D alert -> rollback blocked 422
        st_blk, blk = self.req("POST", "/api/v1/uploads/BAT-20261214-002/rollback", {"reason": "test"}, role="qm_manager")
        self.assertEqual(st_blk, 422)
        self.assertIn("RULE-009", blk["error"])

        # TC-013 / RULE-010: BAT-20261208-001 has no MRB lock -> logical revoke succeeds without deleting rows
        st_ok, ok = self.req(
            "POST", "/api/v1/uploads/BAT-20261208-001/rollback", {"reason": "误传测试"}, role="qm_manager"
        )
        self.assertEqual(st_ok, 200)
        self.assertEqual(ok["status"], "RolledBack")
        revoked = self.conn.execute(
            "SELECT COUNT(*) AS c FROM measurement_values WHERE batch_id='BAT-20261208-001' AND is_revoked=1"
        ).fetchone()["c"]
        self.assertEqual(revoked, 7500)

    # --- TC-014, TC-016, TC-017, TC-019, TC-020: Carpet Plot, 6-Pack Precision, Nelson & Edge Cases ---
    def test_04_spc_precision_sixpack_carpet_and_nelson(self):
        # TC-016: Direct mathematical verification against known AIAG-VDA reference series
        ref_vals = [0.1, 0.2, 0.0, -0.1, 0.3, 0.1, -0.2, 0.0, 0.1, 0.2]
        recs = [{"val": v, "is_outlier": False, "is_revoked": False, "is_superseded": False} for v in ref_vals]
        spc = compute_spc(recs, 1.0, -1.0)
        self.assertAlmostEqual(spc["mean"], 0.07, places=3)
        self.assertAlmostEqual(spc["std_overall"], 0.14944, places=3)
        self.assertAlmostEqual(spc["pp"], 2.2305, places=3)
        self.assertAlmostEqual(spc["ppk"], 2.0744, places=3)

        # TC-017: Zero-variance safety & unilateral tolerance
        flat = [{"val": 0.2, "is_outlier": False, "is_revoked": False, "is_superseded": False} for _ in range(10)]
        spc_flat = compute_spc(flat, 1.0, -1.0)
        self.assertIsNone(spc_flat["cp"])
        self.assertTrue(spc_flat["small_sample_warning"])
        spc_uni = compute_spc(recs, 1.0, -1.0, tol_type="UNILATERAL_UPPER")
        self.assertIsNone(spc_uni["cp"])
        self.assertIsNotNone(spc_uni["cpk"])

        # TC-020: Nelson R3 (6 strictly increasing)
        inc_recs = [{"val": i * 0.1, "is_outlier": False, "is_revoked": False, "is_superseded": False} for i in range(8)]
        spc_inc = compute_spc(inc_recs, 2.0, -2.0)
        self.assertIn("R3:连续6点趋势", spc_inc["nelson_flags"])

        # Live Carpet Plot, 6-Pack & Batch SPC APIs
        st_cp, cp = self.req("GET", "/api/v1/analytics/carpet-plot?object_id=obj_biw_cmm")
        self.assertEqual(st_cp, 200)
        self.assertGreaterEqual(len(cp["vins"]), 30)
        st_sp, sp = self.req("GET", "/api/v1/analytics/six-pack?target_type=point&target_id=pt_biw_04")
        self.assertEqual(st_sp, 200)
        self.assertEqual(sp["spc"]["n"], 30)
        st_bs, bs = self.req("GET", "/api/v1/analytics/spc-batch?object_id=obj_biw_cmm")
        self.assertEqual(st_bs, 200)
        self.assertGreater(bs["summary"]["cii"], 0)

    # --- TC-021, TC-022, TC-023: Custom Functional Dimensions, AST Injection Block & Missing-Point Skip ---
    def test_05_functional_dimensions_ast_security_and_skip_missing(self):
        # TC-022 / RULE-015: Code injection blocked 422
        st_inj, inj = self.req(
            "POST", "/api/v1/functional-dims/preview",
            {"object_id": "obj_biw_cmm", "formula_expr": "__import__('os').system('echo hacked')"},
        )
        self.assertEqual(st_inj, 422)
        self.assertIn("RULE-015", inj["error"])

        # TC-021: Create safe formula & verify historical recomputation
        st_cr, fd = self.req(
            "POST", "/api/v1/functional-dims",
            {
                "object_id": "obj_biw_cmm", "func_code": "FD-SHOCK-Z-DIFF", "name": "左右减震塔Z向差",
                "calc_type": "GAP", "formula_expr": "{4000F01-30110_Z} - {4000F01-30111_Z}",
                "upp_tol": 0.6, "low_tol": -0.6,
            },
        )
        self.assertEqual(st_cr, 201)
        self.assertEqual(fd["recomputed_count"], 30)

        # TC-023 / EX-06: Mark one source point measurement as outlier -> VIN skipped (N drops 30 -> 29)
        val_id = self.conn.execute("SELECT id FROM measurement_values WHERE point_id='pt_biw_09' LIMIT 1").fetchone()[
            "id"
        ]
        st_out, _ = self.req("PATCH", f"/api/v1/measurements/{val_id}/outlier", {"is_outlier": True, "reason": "探针飞点"})
        self.assertEqual(st_out, 200)
        _, sp_fd = self.req("GET", f"/api/v1/analytics/six-pack?target_type=fd&target_id={fd['id']}")
        self.assertEqual(sp_fd["spc"]["n"], 29)

    # --- TC-025, TC-027, TC-028, TC-029: Alert Aggregation, State Machine, SoD 403 & FalsePositive ---
    def test_06_alert_aggregation_state_machine_and_sod(self):
        # TC-027: Illegal jump Open -> close blocked 422
        st_bad, _ = self.req("POST", "/api/v1/alerts/ALT202612150001/transition", {"action": "close"}, role="qm_manager")
        self.assertEqual(st_bad, 422)

        # TC-028 / RULE-018: PendingVerify PURPLE MRB alert ALT202612150002 (submitted by qa.demo)
        st_self, _ = self.req("POST", "/api/v1/alerts/ALT202612150002/transition", {"action": "close"}, role="shop_qa")
        self.assertEqual(st_self, 403)
        st_dqe, _ = self.req("POST", "/api/v1/alerts/ALT202612150002/transition", {"action": "close"}, role="dqe")
        self.assertEqual(st_dqe, 403)
        st_qm, closed = self.req(
            "POST",
            "/api/v1/alerts/ALT202612150002/transition",
            {"action": "close", "verification_note": "复测报告 QA-01 合格"},
            role="qm_manager",
        )
        self.assertEqual(st_qm, 200)
        self.assertEqual(closed["status"], "Closed")

        # TC-029 / EX-07: Quality Manager Reopen Closed alert
        st_re, reop = self.req("POST", "/api/v1/alerts/ALT202612150002/transition", {"action": "reopen", "reason": "次日抽检复发"}, role="qm_manager")
        self.assertEqual(st_re, 200)
        self.assertEqual(reop["status"], "Reopened")

        # TC-029: FalsePositive feeds back outlier=1 into measurement_values
        st_fp, fp = self.req(
            "POST", "/api/v1/alerts/ALT202612150003/transition",
            {"action": "false_positive", "reason": "现场复检确认三坐标探针撞击误报"}, role="dqe",
        )
        self.assertEqual(st_fp, 200)
        self.assertEqual(fp["status"], "FalsePositive")
        out_flag = self.conn.execute(
            "SELECT is_outlier FROM measurement_values WHERE point_id='pt_biw_02' AND vin='XDMNOVAS26008129'"
        ).fetchone()["is_outlier"]
        self.assertEqual(out_flag, 1)

        # TC-025 / RULE-017: Consecutive OOT upload aggregates & upgrades RED -> PURPLE
        csv_oot = "vin,point_code,deviation,measure_time,shift\nXDMNOVAS26008199,2000B12-10810_Y,1.450,2026-12-15 13:00:00,A班\n"
        before_cnt = self.conn.execute(
            "SELECT repeat_count FROM dimension_alerts WHERE id='ALT202612150001'"
        ).fetchone()["repeat_count"]
        st_u, _ = self.req("POST", "/api/v1/uploads/measurements", {"object_id": "obj_biw_cmm", "interface_type": "STANDARD_CSV", "file_name": "oot_agg.csv", "content": csv_oot})
        self.assertEqual(st_u, 201)
        after_cnt = self.conn.execute(
            "SELECT repeat_count FROM dimension_alerts WHERE id='ALT202612150001'"
        ).fetchone()["repeat_count"]
        self.assertEqual(after_cnt, before_cnt + 1)

    # --- TC-031, TC-033, TC-035, TC-036, TC-037, TC-038: Master Data, Color Scales, SQE Isolation & Audit Trigger ---
    def test_07_master_data_color_scales_sqe_isolation_and_audit_immutability(self):
        # TC-031 / RULE-019: Deleting object with historical data blocked 422
        st_del, _ = self.req("DELETE", "/api/v1/org-objects/obj_biw_cmm")
        self.assertEqual(st_del, 422)

        # TC-033 / RULE-020 & RULE-021: Tolerance update requires upp > low and non-empty ECN reason
        st_t1, _ = self.req("PUT", "/api/v1/points/pt_biw_01", {"upp_tol": -1.0, "low_tol": 1.0, "change_reason": "bad"})
        self.assertEqual(st_t1, 422)
        st_t2, _ = self.req("PUT", "/api/v1/points/pt_biw_01", {"upp_tol": 0.9, "low_tol": -0.9, "change_reason": ""})
        self.assertEqual(st_t2, 422)
        st_t3, _ = self.req("PUT", "/api/v1/points/pt_biw_01", {"upp_tol": 0.9, "low_tol": -0.9, "change_reason": "ECN-2026-205"})
        self.assertEqual(st_t3, 200)

        # TC-035 / RULE-022: Discontinuous color scale bands blocked 422; builtin delete blocked 422
        st_cs, _ = self.req("POST", "/api/v1/color-scales", {
            "name": "BadGapScale", "metric_type": "TOL_PCT",
            "bands": [{"label": "A", "min": 0, "max": 50, "color": "#16a34a"}, {"label": "B", "min": 65, "max": 100, "color": "#ef4444"}],
        })
        self.assertEqual(st_cs, 422)
        st_csd, _ = self.req("DELETE", "/api/v1/color-scales/cs_tol_pct")
        self.assertEqual(st_csd, 422)

        # TC-036: SQE role strictly isolated to outsourced casting object (403 on BIW)
        st_sqe_list, sqe_objs = self.req("GET", "/api/v1/org-objects/tree", role="sqe")
        self.assertEqual(st_sqe_list, 200)
        self.assertEqual([o["id"] for o in sqe_objs["objects"]], ["obj_casting_arch"])
        st_sqe_403, _ = self.req("GET", "/api/v1/objects/obj_biw_cmm/scene-state", role="sqe")
        self.assertEqual(st_sqe_403, 403)

        # TC-038: VIN forward traceability
        st_tr, tr = self.req("GET", "/api/v1/trace/vin/XDMNOVAS26008130")
        self.assertEqual(st_tr, 200)
        self.assertGreaterEqual(tr["measurement_count"], 20)
        self.assertGreaterEqual(len(tr["alerts"]), 1)

        # TC-037 / RULE-023: SQLite BEFORE UPDATE/DELETE trigger makes audit_logs strictly append-only
        with self.assertRaises(sqlite3.IntegrityError):
            self.conn.execute("UPDATE audit_logs SET summary='tampered' WHERE id=1")
        with self.assertRaises(sqlite3.IntegrityError):
            self.conn.execute("DELETE FROM audit_logs WHERE id=1")

    # --- Project -> Measurement Object Ledger, Interface Binding & Point CSV Import ---
    def test_08_project_object_ledger_interface_and_point_csv_import(self):
        # Strictly maintain project in Data Dictionary before creating measurement object
        st_d, _ = self.req("POST", "/api/v1/dictionary", {
            "dict_type": "PROJECT", "code": "PRJ-NOVA-S9", "label": "Nova S9 旗舰项目",
            "parent_code": "NOVA", "extra": {"vehicle": "Nova-S9"},
        })
        self.assertEqual(st_d, 201)
        st_c, obj = self.req("POST", "/api/v1/org-objects", {
            "brand_code": "NOVA", "project_code": "PRJ-NOVA-S9",
            "plant_code": "PLT-A1", "org_unit_type": "WORKSHOP", "org_unit_code": "WS-BODY",
            "name": "四门两盖总成 CMM",
            "source_type": "CMM", "source_label": "CMM-CLOSURE", "default_interface_type": "ZEISS_CALYPSO",
        })
        self.assertEqual(st_c, 201)
        self.assertEqual(obj["project_code"], "PRJ-NOVA-S9")
        self.assertEqual(obj["default_interface_type"], "ZEISS_CALYPSO")

        # Update measurement interface on ledger
        st_u, updated = self.req("PUT", f"/api/v1/org-objects/{obj['id']}", {"default_interface_type": "METROLOG_X4"})
        self.assertEqual(st_u, 200)
        self.assertEqual(updated["default_interface_type"], "METROLOG_X4")

        # Upload point definition CSV file to this measurement object
        csv_pts = "\n".join([
            "point_code,feature_desc,area,axis,kpc_level,nom_x,nom_y,nom_z,upp_tol,low_tol",
            "NS9-D01_X,FRONT DOOR HINGE LH,Side Area,X,CC,2300.0,-780.0,950.0,0.75,-0.75",
            "NS9-D02_Y,REAR DOOR LOCK RH,Side Area,Y,SC,3400.0,790.0,920.0,0.80,-0.80",
        ]) + "\n"
        st_imp, imp = self.req("POST", f"/api/v1/objects/{obj['id']}/points/import", {
            "file_name": "NovaS9_Closures_Points_v1.csv", "content": csv_pts,
        })
        self.assertEqual(st_imp, 201)
        self.assertEqual(imp["inserted"], 2)

        # Verify ledger records uploaded point file & point count
        _, tree = self.req("GET", "/api/v1/org-objects/tree")
        match = [o for o in tree["objects"] if o["id"] == obj["id"]][0]
        self.assertEqual(match["point_count"], 2)
        self.assertEqual(match["point_file_name"], "NovaS9_Closures_Points_v1.csv")

        # Invalid tolerance in point CSV blocked 422
        bad_csv = "point_code,upp_tol,low_tol\nBAD-PT,-0.5,0.5\n"
        st_bad, _ = self.req("POST", f"/api/v1/objects/{obj['id']}/points/import", {"file_name": "bad.csv", "content": bad_csv})
        self.assertEqual(st_bad, 422)

    # --- RBAC User Management & Custom Role Feature Permissions ---
    def test_09_rbac_custom_roles_users_and_live_feature_enforcement(self):
        # DQE without manageRbac cannot create custom roles or users
        st_403, _ = self.req("POST", "/api/v1/rbac/roles", {"id": "viewer1", "name": "只读角色", "perms": {"view3d": True}}, role="dqe")
        self.assertEqual(st_403, 403)

        # Admin creates custom role 'spc_viewer' (view3d + viewAnalytics only, upload=False)
        st_r, role_obj = self.req("POST", "/api/v1/rbac/roles", {
            "id": "spc_viewer", "name": "工艺数据分析员", "description": "仅看3D与SPC，不可上传",
            "perms": {"view3d": True, "viewAnalytics": True, "upload": False},
        }, role="admin")
        self.assertEqual(st_r, 201)
        self.assertEqual(role_obj["id"], "spc_viewer")

        # Admin creates new user 'viewer.demo' bound to 'spc_viewer' with scope limited to obj_biw_cmm
        st_u, usr = self.req(
            "POST",
            "/api/v1/rbac/users",
            {
                "username": "viewer.demo",
                "password": "test-viewer-2026",
                "emp_no": "3088",
                "display_name": "工艺分析员",
                "role_id": "spc_viewer",
                "allowed_object_ids": ["obj_biw_cmm"],
            },
            role="admin",
        )
        self.assertEqual(st_u, 201)
        self.assertEqual(usr["role_id"], "spc_viewer")

        # Act as newly created user 'viewer.demo': allowed on obj_biw_cmm, 403 on obj_fvs_ext, 403 on upload!
        st_ok, _ = self.req("GET", "/api/v1/objects/obj_biw_cmm/scene-state", username="viewer.demo")
        self.assertEqual(st_ok, 200)
        st_scope, _ = self.req("GET", "/api/v1/objects/obj_fvs_ext/scene-state", username="viewer.demo")
        self.assertEqual(st_scope, 403)
        st_perm, _ = self.req("POST", "/api/v1/uploads/measurements", {
            "object_id": "obj_biw_cmm", "interface_type": "STANDARD_CSV", "file_name": "t.csv",
            "content": "vin,point_code,deviation\nV1,1000G41-40352_X,0.1\n",
        }, username="viewer.demo")
        self.assertEqual(st_perm, 403)

        # Deleting a role still assigned to viewer.demo is blocked 422
        st_del_blk, _ = self.req("DELETE", "/api/v1/rbac/roles/spc_viewer", role="admin")
        self.assertEqual(st_del_blk, 422)

        # Admin grants upload=True to 'spc_viewer' -> viewer.demo immediately gains upload permission!
        st_up_role, _ = self.req("PUT", "/api/v1/rbac/roles/spc_viewer", {
            "perms": {"view3d": True, "viewAnalytics": True, "upload": True},
        }, role="admin")
        self.assertEqual(st_up_role, 200)
        st_now_ok, _ = self.req("POST", "/api/v1/uploads/measurements", {
            "object_id": "obj_biw_cmm", "interface_type": "STANDARD_CSV", "file_name": "t_ok.csv",
            "content": "vin,point_code,deviation\nXDMDEMOT260001,1000G41-40352_X,0.12\n",
        }, username="viewer.demo")
        self.assertEqual(st_now_ok, 201)

    # --- All 8 Consumer Analytics & UX Features: Insights, Correlations, Search, Playback, Before/After, Compare, Bookmarks ---
    def test_10_consumer_insights_search_playback_compare_and_bookmarks(self):
        # 1. Auto-Insight Engine (Change-Point, Symmetry, Shift Disparity, Co-Variation)
        st_i, ins = self.req("GET", "/api/v1/analytics/insights?object_id=obj_biw_cmm")
        self.assertEqual(st_i, 200)
        self.assertEqual(ins["summary"]["scanned_points"], 500)
        self.assertIn("change_points", ins)
        self.assertIn("symmetry_issues", ins)
        self.assertIn("shift_diffs", ins)
        self.assertIn("covar_pairs", ins)

        # 2. Point Co-Variation Correlations
        st_c, corr = self.req("GET", "/api/v1/analytics/correlations?object_id=obj_biw_cmm&point_id=pt_biw_04&min_r=0.3")
        self.assertEqual(st_c, 200)
        self.assertEqual(corr["source"]["id"], "pt_biw_04")
        self.assertIsInstance(corr["correlations"], list)

        # 3. Object Samples List + Sample Scope (latest_n, date_range, designated Last 1 VIN) + Single-VIN Playback
        st_smp, smp = self.req("GET", "/api/v1/objects/obj_biw_cmm/samples")
        self.assertEqual(st_smp, 200)
        self.assertEqual(smp["total_vins"], 30)
        anchor_vin = smp["vins"][14]["vin"]  # 15th car as designated Last 1
        st_l1, l1_scene = self.req("GET", f"/api/v1/objects/obj_biw_cmm/scene-state?sample_mode=latest_n&window_n=10&last1_vin={anchor_vin}")
        self.assertEqual(st_l1, 200)
        self.assertEqual(l1_scene["sample_scope"]["effective_last1"], anchor_vin)
        self.assertEqual(l1_scene["sample_scope"]["matched_vins"], 10)
        self.assertEqual(l1_scene["points"][0]["spc"]["n"], 10)

        # Date range sample scope
        d_start = smp["vins"][5]["measure_time"][:10]
        d_end = smp["vins"][19]["measure_time"][:10]
        st_dr, dr_scene = self.req("GET", f"/api/v1/objects/obj_biw_cmm/scene-state?sample_mode=date_range&start_time={d_start}&end_time={d_end}")
        self.assertEqual(st_dr, 200)
        self.assertGreater(dr_scene["sample_scope"]["matched_vins"], 0)
        self.assertLessEqual(dr_scene["sample_scope"]["matched_vins"], 30)

        st_sc, sc = self.req("GET", "/api/v1/objects/obj_biw_cmm/scene-state?window_n=10&shift=A%E7%8F%AD")
        self.assertEqual(st_sc, 200)
        self.assertGreater(len(sc["vins"]), 0)
        first_vin = sc["vins"][0]["vin"]
        st_pb, pb = self.req("GET", f"/api/v1/objects/obj_biw_cmm/scene-state?vin={first_vin}")
        self.assertEqual(st_pb, 200)
        self.assertEqual(pb["playback_vin"], first_vin)
        self.assertIn("excluded_count", pb["points"][0])

        # 4. Before vs After in Six-Pack
        st_ba, ba = self.req("GET", "/api/v1/analytics/six-pack?target_type=point&target_id=pt_biw_04&split_idx=12")
        self.assertEqual(st_ba, 200)
        self.assertIsNotNone(ba["before_after"])
        self.assertEqual(ba["before_after"]["split_idx"], 12)
        self.assertEqual(ba["before_after"]["before_n"], 12)

        # 5. Multi-Point Overlay Trend Comparison + Correlation Matrix
        st_cmp, cmp_res = self.req("POST", "/api/v1/analytics/compare-points", {
            "object_id": "obj_biw_cmm", "point_ids": ["pt_biw_01", "pt_biw_02", "pt_biw_04"],
        })
        self.assertEqual(st_cmp, 200)
        self.assertEqual(len(cmp_res["series"]), 3)
        self.assertEqual(len(cmp_res["correlation_matrix"]), 3)
        self.assertEqual(cmp_res["correlation_matrix"][0][0], 1.0)

        # 6. Global ⌘K Search (with RBAC scope enforcement)
        st_s, sr = self.req("GET", "/api/v1/search?q=10810")
        self.assertEqual(st_s, 200)
        self.assertGreaterEqual(len(sr["points"]), 1)
        st_sqe_s, sqe_sr = self.req("GET", "/api/v1/search?q=10810", role="sqe")
        self.assertEqual(st_sqe_s, 200)
        self.assertEqual(len(sqe_sr["points"]), 0)  # SQE cannot see BIW points

        # 7. Viewpoint Bookmarks CRUD
        st_bm, bm = self.req("POST", "/api/v1/objects/obj_biw_cmm/bookmarks", {
            "name": "早会-B柱侧围偏差视角", "state": {"camera": {"yaw": -0.5, "pitch": 0.4}, "pinnedCards": {"pt_biw_04": {"x": 20, "y": 60, "type": "point"}}},
        })
        self.assertEqual(st_bm, 201)
        st_bml, bml = self.req("GET", "/api/v1/objects/obj_biw_cmm/bookmarks")
        self.assertEqual(st_bml, 200)
        self.assertTrue(any(x["id"] == bm["id"] for x in bml["bookmarks"]))
        st_bmd, _ = self.req("DELETE", f"/api/v1/bookmarks/{bm['id']}")
        self.assertEqual(st_bmd, 200)

    def test_p1_compact_gzip_and_scope(self):
        import gzip
        from urllib.parse import urlencode

        root = "/api/v1/objects/obj_biw_cmm/"
        path = root + "scene-state?compact=1&window_n=3"
        status, scene = self.req("GET", path)
        self.assertEqual(status, 200)
        self.assertNotIn("recent_trend", scene["points"][0])
        cookie = self.cookies["dqe.demo"]
        req = Request(self.base_url + path, headers={"Cookie": cookie, "Accept-Encoding": "gzip"})
        with urlopen(req, timeout=10) as response:
            self.assertEqual(response.headers.get("Content-Encoding"), "gzip")
            self.assertEqual(json.loads(gzip.decompress(response.read())), scene)
        for url in [
            root + "scene-frame?window_n=3",
            root + "card-details?" + urlencode({"ids": json.dumps([scene["points"][0]["id"]]), "window_n": 3}),
        ]:
            self.assertEqual(self.req("GET", url)[0], 200)
            self.assertEqual(self.req("GET", url, role="sqe")[0], 403)
        self.assertEqual(self.req("GET", root + "card-details?ids=bad")[0], 422)

    def test_p31_binary_model_upload(self):
        from test_p2 import glb

        path = self.base_url + "/api/v1/objects/obj_biw_cmm/models/glb"
        for role, username, expected in (("sqe", "sqe.demo", 403), ("dqe", "dqe.demo", 201)):
            _, session = self.req("GET", "/api/v1/auth/me", role=role)
            self.assertEqual(session["glb"], {"bytes": 200 * 1024**2, "faces": 500000})
            headers = {"Cookie": self.cookies[username], "Content-Type": "model/gltf-binary",
                       "X-File-Name": "BIW.glb", "X-Model-Version": "B%201"}
            req = Request(path, glb(), headers)
            if expected == 403:
                with self.assertRaises(HTTPError) as error:
                    urlopen(req, timeout=10)
                self.assertEqual(error.exception.code, 403)
            else:
                with urlopen(req, timeout=10) as result:
                    self.assertEqual(result.status, 201)
                    model = json.load(result)
                    self.assertEqual(model["version"], "B 1")
                    self.assertTrue(model["is_active"])
        for size in (0, 200 * 1024**2 + 1):
            headers["Content-Length"] = str(size)
            with self.assertRaises(HTTPError) as error:
                urlopen(Request(path, b"", headers), timeout=10)
            self.assertEqual(error.exception.code, 413)

    def test_p2_geometry_and_authorized_exports(self):
        # FR-001 / FR-003 / FR-015
        import base64
        from test_p2 import glb

        root = "/api/v1/objects/obj_biw_cmm/"
        body = dict(version="sample-2026", file_name="sample.glb", content_base64=base64.b64encode(glb()).decode())
        st, model = self.req("POST", root + "models", body)
        self.assertEqual(st, 201)
        path = root + "models/" + model["id"] + "/geometry"
        self.assertEqual(self.req("GET", path, role="sqe")[0], 403)
        st, geometry = self.req("GET", path)
        self.assertEqual(st, 200)
        self.assertEqual(geometry["parts"][0]["indices"], [0, 1, 2])
        self.assertNotIn("content_base64", geometry)
        scene = self.req("GET", root + "scene-state?compact=1&window_n=3")[1]
        stamp = dict(kind="PNG", scope={"window_n": 3}, vin=scene["active_vin"], revision=scene["revision"])
        self.assertEqual(self.req("POST", root + "export-stamp", stamp, role="sqe")[0], 403)
        status, receipt = self.req("POST", root + "export-stamp", stamp)
        self.assertEqual(status, 200)
        audit = self.conn.execute(
            "SELECT after_json FROM audit_logs WHERE audit_no=? AND action='VIEW_EXPORT'", (receipt["audit_no"],)
        ).fetchone()
        self.assertEqual(json.loads(audit[0])["sample_count"], 3)
        self.assertEqual(self.req("POST", root + "export-stamp", dict(stamp, vin="other"))[0], 422)
        self.assertEqual(self.req("PUT", "/api/v1/monitoring", dict(poll_seconds=15))[0], 403)
        self.assertEqual(self.req("PUT", "/api/v1/monitoring", dict(enabled=True), role="admin")[0], 422)
        self.assertEqual(self.req("PUT", "/api/v1/monitoring", dict(poll_seconds=15), role="admin")[0], 200)
        _, dash = self.req("GET", "/api/v1/alerts/dashboard")
        self.assertEqual(dash["monitoring"]["poll_seconds"], 15)
        self.assertFalse(dash["monitoring"]["enabled"])
        self.assertTrue(all("target_url" not in event for event in dash["webhooks"]))
        self.assertEqual(
            self.req("GET", "/api/v1/alerts/dashboard?counts_only=1")[1]["summary"]["open"], dash["summary"]["open"]
        )

    def test_session_and_read_permissions(self):
        request = Request(self.base_url + "/api/v1/auth/me", headers={"X-VDQS-Role": "admin"})
        with self.assertRaises(HTTPError) as ctx:
            urlopen(request, timeout=5)
        self.assertEqual(ctx.exception.code, 401)
        for path in ["/api/v1/audit-logs", "/api/v1/rbac/users", "/api/v1/uploads/batches"]:
            self.assertEqual(self.req("GET", path, role="sqe")[0], 403)
        self.assertEqual(self.req("GET", "/api/v1/rbac/users", role="qm_manager")[0], 403)
        self.assertEqual(self.req("GET", "/api/v1/audit-logs", role="qm_manager")[0], 200)
        self.assertEqual(self.req("POST", "/api/v1/auth/logout", {}, role="sqe")[0], 200)
        self.assertEqual(self.req("GET", "/api/v1/auth/me", role="sqe")[0], 401)
        self.assertEqual(self.req("GET", "/api/v1/auth/me")[0], 200)
        self.conn.execute("UPDATE users SET status='DISABLED' WHERE username='dqe.demo'")
        self.conn.commit()
        self.assertEqual(self.req("GET", "/api/v1/auth/me")[0], 403)


if __name__ == "__main__":
    unittest.main()
