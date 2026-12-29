"""Tests for DQMS Schema v11 & Grounded AI Workbench Service (Phase 1)."""

import json
import sys
import tempfile
import unittest
from contextlib import closing
from pathlib import Path
from unittest.mock import patch

APP_DIR = Path(__file__).resolve().parent.parent
if str(APP_DIR) not in sys.path:
    sys.path.insert(0, str(APP_DIR))

import db
from database_tool import check_database
from service import VDQSService
from service_core import AppError


class TestAIWorkbenchV11(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.db_path = Path(self.tmp.name) / "ai_v11.db"

    def test_grounded_pipelines_and_nl2formula_and_rbac_isolation(self):
        with closing(db.init_db(self.db_path, seed=True)) as conn:
            self.assertEqual(conn.execute("PRAGMA user_version").fetchone()[0], db.SCHEMA_VERSION)
            svc = VDQSService(conn)
            dqe = svc.get_user_by_role("dqe")
            sqe = svc.get_user_by_role("sqe")
            admin = svc.get_user_by_role("admin")

            # 1. Overview returns proactive tasks, templates, and safe settings
            ov = svc.get_ai_overview(dqe, "obj_biw_cmm")
            self.assertEqual(ov["settings"]["provider"], "BUILTIN")
            self.assertGreaterEqual(len(ov["proactive_tasks"]), 1)
            self.assertGreaterEqual(len(ov["templates"]), 5)

            # 2. Morning Briefing (full DQE scope)
            res_b = svc.ai_chat(dqe, {"message": "生成今日全厂尺寸质量早会简报", "context": {"object_id": "obj_biw_cmm"}})
            self.assertEqual(res_b["intent"], "MORNING_BRIEFING")
            self.assertEqual(res_b["engine_mode"], "BUILTIN")
            self.assertTrue(any(c["type"] == "report_doc" for c in res_b["message"]["cards"]))
            self.assertTrue(len(res_b["message"]["tool_trace"]) >= 3)
            sid = res_b["session_id"]

            # 3. Root-Cause Diagnosis combining insights + fixtures + ontology
            res_rc = svc.ai_chat(
                dqe,
                {
                    "session_id": sid,
                    "message": "请针对报警 ALT202612150001 做质量本体与统计联合根因诊断",
                    "context": {"object_id": "obj_biw_cmm", "alert_id": "ALT202612150001"},
                },
            )
            self.assertEqual(res_rc["intent"], "ROOT_CAUSE")
            diag_cards = [c for c in res_rc["message"]["cards"] if c["type"] == "diagnosis"]
            self.assertEqual(len(diag_cards), 1)
            self.assertGreaterEqual(len(diag_cards[0]["root_causes"]), 1)
            self.assertTrue(any(a["type"] == "highlight_3d" for a in res_rc["message"]["actions"]))

            # 4. 8D Report Draft
            res_8d = svc.ai_chat(
                dqe,
                {"session_id": sid, "message": "针对报警 ALT202612150001 起草 8D 诊断报告", "context": {"object_id": "obj_biw_cmm"}},
            )
            self.assertEqual(res_8d["intent"], "REPORT_8D")
            doc_card = next(c for c in res_8d["message"]["cards"] if c["type"] == "report_doc")
            self.assertIn("D2", doc_card["markdown"])
            self.assertIn("ALT202612150001", doc_card["markdown"])

            # 5. NL2Formula builds safe AST formula + live preview + real creation
            res_fd = svc.ai_chat(
                dqe,
                {"message": "帮我创建一个 A柱铰链左右对称度功能尺寸，公差 ±0.85", "context": {"object_id": "obj_biw_cmm"}},
            )
            self.assertEqual(res_fd["intent"], "NL2FORMULA")
            fd_card = next(c for c in res_fd["message"]["cards"] if c["type"] == "nl2formula")
            self.assertEqual(fd_card["calc_type"], "SYMMETRY")
            self.assertAlmostEqual(fd_card["upp_tol"], 0.85)
            self.assertGreater(fd_card["preview"]["valid_samples"], 0)
            created_fd = svc.create_functional_dim(
                dqe,
                {
                    "object_id": fd_card["object_id"],
                    "func_code": fd_card["func_code"],
                    "name": fd_card["name"],
                    "area": fd_card["area"],
                    "kpc_level": "CC",
                    "calc_type": fd_card["calc_type"],
                    "formula_expr": fd_card["formula_expr"],
                    "upp_tol": fd_card["upp_tol"],
                    "low_tol": fd_card["low_tol"],
                },
            )
            self.assertEqual(created_fd["func_code"], fd_card["func_code"])

            # 6. 3D Point Query + Shift Analysis + VIN Trace
            res_q = svc.ai_chat(
                dqe, {"message": "找出 Side Area 超差或 Cpk < 1.0 的测点，弹出前 4 张卡片", "context": {"object_id": "obj_biw_cmm"}}
            )
            self.assertEqual(res_q["intent"], "QUERY_3D_POINTS")
            self.assertTrue(any(a["type"] == "pin_cards" and len(a["point_ids"]) <= 4 for a in res_q["message"]["actions"]))

            res_vin = svc.ai_chat(dqe, {"message": "追溯 VIN XDMNOVAS26008130"})
            self.assertEqual(res_vin["intent"], "VIN_TRACE")
            self.assertTrue(any(c["type"] == "kpi_strip" for c in res_vin["message"]["cards"]))

            # 7. Session isolation: SQE cannot access or delete DQE's session (403)
            with self.assertRaises(AppError) as s_err:
                svc.get_ai_session(sqe, sid)
            self.assertEqual(s_err.exception.status_code, 403)
            with self.assertRaises(AppError) as d_err:
                svc.delete_ai_session(sqe, sid)
            self.assertEqual(d_err.exception.status_code, 403)

            # 8. SQE RBAC object isolation: cannot ask AI about unauthorized BIW object (403)
            with self.assertRaises(AppError) as sqe_err:
                svc.ai_chat(sqe, {"message": "分析超差点", "context": {"object_id": "obj_biw_cmm"}})
            self.assertEqual(sqe_err.exception.status_code, 403)

            # SQE morning briefing only sees its authorized casting object, never BIW
            res_sqe_b = svc.ai_chat(sqe, {"message": "生成今日质量早会简报"})
            sqe_doc = next(c for c in res_sqe_b["message"]["cards"] if c["type"] == "report_doc")
            self.assertIn("P0202707", sqe_doc["markdown"])
            self.assertNotIn("BIW 白车身总成", sqe_doc["markdown"])

            # 9. AI Settings RBAC, SSRF guard, key masking, and graceful LLM fallback
            with self.assertRaises(AppError) as perm_err:
                svc.save_ai_settings(dqe, {"provider": "BUILTIN"})
            self.assertEqual(perm_err.exception.status_code, 403)

            with self.assertRaises(AppError) as ssrf_err:
                svc.save_ai_settings(
                    admin,
                    {"provider": "OPENAI_COMPATIBLE", "base_url": "http://169.254.169.254/latest", "model_name": "x"},
                )
            self.assertEqual(ssrf_err.exception.status_code, 422)

            saved = svc.save_ai_settings(
                admin,
                {
                    "provider": "OPENAI_COMPATIBLE",
                    "base_url": "https://api.example.invalid/v1",
                    "model_name": "deepseek-chat",
                    "api_key": "sk-secret-demo-9876543210",
                },
            )
            self.assertTrue(saved["has_api_key"])
            self.assertNotIn("secret", json.dumps(saved))
            self.assertNotIn("9876543210", json.dumps(saved))

            # Simulate LLM network error -> graceful BUILTIN_FALLBACK preserving real cards
            with patch.object(
                VDQSService, "_call_openai_compatible", return_value=(False, "", "timeout")
            ):
                fb = svc.ai_chat(dqe, {"message": "找出超差测点", "context": {"object_id": "obj_biw_cmm"}})
                self.assertEqual(fb["engine_mode"], "BUILTIN_FALLBACK")
                self.assertTrue(len(fb["message"]["cards"]) >= 1)

            # Simulate LLM success -> LLM_GROUNDED preserving deterministic cards
            with patch.object(
                VDQSService, "_call_openai_compatible", return_value=(True, "基于实测数据，B柱测点需重点排查定位销。", "")
            ):
                ok_llm = svc.ai_chat(dqe, {"message": "找出超差测点", "context": {"object_id": "obj_biw_cmm"}})
                self.assertEqual(ok_llm["engine_mode"], "LLM_GROUNDED")
                self.assertIn("定位销", ok_llm["message"]["content"])
                self.assertTrue(len(ok_llm["message"]["cards"]) >= 1)

            # Restore BUILTIN & verify session deletion
            svc.save_ai_settings(admin, {"provider": "BUILTIN", "clear_api_key": True})
            self.assertTrue(svc.delete_ai_session(dqe, sid)["deleted"])

        self.assertIn(f"结构 v{db.SCHEMA_VERSION}", check_database(self.db_path))

    def test_v10_to_v11_migration_creates_backup_and_ai_tables(self):
        with closing(db.init_db(self.db_path, seed=True)) as conn:
            conn.execute("DROP TABLE ai_messages")
            conn.execute("DROP TABLE ai_sessions")
            conn.execute("DROP TABLE ai_settings")
            conn.execute("PRAGMA user_version = 10")
            conn.commit()

        with closing(db.init_db(self.db_path, seed=False)) as conn:
            self.assertEqual(conn.execute("PRAGMA user_version").fetchone()[0], db.SCHEMA_VERSION)
            row = conn.execute("SELECT provider FROM ai_settings WHERE id = 1").fetchone()
            self.assertEqual(row["provider"], "BUILTIN")

        baks = list(self.db_path.parent.glob("ai_v11.db.*.bak"))
        self.assertEqual(len(baks), 1)


if __name__ == "__main__":
    unittest.main()
