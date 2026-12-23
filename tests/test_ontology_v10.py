import sys
import tempfile
import unittest
from contextlib import closing
from pathlib import Path

APP_DIR = Path(__file__).resolve().parents[1]
if str(APP_DIR) not in sys.path:
    sys.path.insert(0, str(APP_DIR))

import db
from database_tool import check_database
from service import AppError, VDQSService


class TestQualityOntologyV10(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.db_path = Path(self.tmp.name) / "ontology_v10.db"

    def test_bootstrap_links_graph_fixtures_and_closed_loop_learning(self):
        # 1. Clean persistent DB starts empty; 1-click bootstrap loads industry standard quality KB idempotently
        with closing(db.init_db(self.db_path, seed=False)) as conn:
            self.assertEqual(conn.execute("PRAGMA user_version").fetchone()[0], db.SCHEMA_VERSION)
            svc = VDQSService(conn)
            admin = svc.get_user_by_role("admin")
            self.assertEqual(svc.list_dictionary(admin)["items"], [])

            b1 = svc.bootstrap_quality_standards(admin)
            self.assertGreaterEqual(b1["items_added"], 20)
            self.assertGreaterEqual(b1["links_added"], 15)
            b2 = svc.bootstrap_quality_standards(admin)
            self.assertEqual(b2["items_added"], 0)
            self.assertEqual(b2["links_added"], 0)

            # Reference protection: dictionary item with semantic links cannot be deleted (409)
            fm_item = [x for x in svc.list_dictionary(admin, dict_type="FAILURE_MODE")["items"] if x["code"] == "FM_MEAN_SHIFT"][0]
            self.assertGreater(fm_item["link_refs"], 0)
            with self.assertRaises(AppError) as err:
                svc.delete_dict_item(admin, fm_item["id"])
            self.assertEqual(err.exception.status_code, 409)

            # Graph returns nodes & semantic edges for QUALITY domain
            g = svc.get_ontology_graph(admin, domain="QUALITY")
            self.assertGreater(len(g["nodes"]), 10)
            self.assertGreater(len(g["edges"]), 10)

            # Create custom semantic link, block duplicate & self-loop, then delete cleanly
            new_rc = svc.create_dict_item(admin, {"dict_type": "ROOT_CAUSE", "code": "RC_CUSTOM_01", "label": "自定义工艺根因"})
            lnk = svc.create_ontology_link(
                admin,
                {
                    "src_kind": "DICT", "src_type": "FAILURE_MODE", "src_id": "FM_MEAN_SHIFT",
                    "relation": "CAUSED_BY",
                    "dst_kind": "DICT", "dst_type": "ROOT_CAUSE", "dst_id": new_rc["code"],
                    "weight": 1.5, "note": "试点验证根因",
                },
            )
            self.assertEqual(lnk["relation"], "CAUSED_BY")
            with self.assertRaises(AppError) as dup:
                svc.create_ontology_link(
                    admin,
                    {
                        "src_kind": "DICT", "src_type": "FAILURE_MODE", "src_id": "FM_MEAN_SHIFT",
                        "relation": "CAUSED_BY",
                        "dst_kind": "DICT", "dst_type": "ROOT_CAUSE", "dst_id": new_rc["code"],
                    },
                )
            self.assertEqual(dup.exception.status_code, 409)
            self.assertTrue(svc.delete_ontology_link(admin, lnk["id"])["deleted"])
            # Now unreferenced custom root cause can be deleted
            self.assertTrue(svc.delete_dict_item(admin, new_rc["id"])["deleted"])

    def test_demo_ontology_fixtures_recommendations_and_reinforcement(self):
        with closing(db.init_db(self.db_path, seed=True)) as conn:
            svc = VDQSService(conn)
            dqe = svc.get_user_by_role("dqe")
            qm = svc.get_user_by_role("qm_manager")

            # Verify point fixture binding & list_points enrichment
            pts = {p["id"]: p for p in svc.list_points(dqe, "obj_biw_cmm")}
            self.assertTrue(any(f["code"] == "RPS-BIW-SIDE-LH" for f in pts["pt_biw_04"]["fixtures"]))

            svc.set_point_fixtures(dqe, "pt_biw_01", {"fixture_codes": ["RPS-BIW-FRONT", "RPS-BIW-SIDE-LH"]})
            pts_after = {p["id"]: p for p in svc.list_points(dqe, "obj_biw_cmm")}
            self.assertEqual({f["code"] for f in pts_after["pt_biw_01"]["fixtures"]}, {"RPS-BIW-FRONT", "RPS-BIW-SIDE-LH"})

            # Pick an Open/Escalated BIW alert, check recommendations (fixtures + impact chain + ranked FMEA causes)
            dash = svc.get_alerts_dashboard(dqe, object_id="obj_biw_cmm", status="ALL")
            target = next(a for a in dash["alerts"] if a["status"] in ("Open", "Escalated") and a["point_id"])
            svc.set_point_fixtures(dqe, target["point_id"], {"fixture_codes": ["RPS-BIW-SIDE-LH"]})

            rec = svc.recommend_alert_knowledge(dqe, target["id"])
            self.assertTrue(any(f["code"] == "RPS-BIW-SIDE-LH" for f in rec["fixtures"]))
            self.assertTrue(rec["impact_chain"]["upstream"])
            self.assertTrue(rec["impact_chain"]["downstream"])
            self.assertTrue(rec["recommendations"])

            top_fm = rec["suggested_failure_mode"] or "FM_CONSECUTIVE_OOT"
            top_rc = rec["recommendations"][0]["code"]
            top_act = rec["recommendations"][0]["actions"][0]["code"]
            before_hits = conn.execute(
                """SELECT hit_count FROM ontology_links
                   WHERE src_type='FAILURE_MODE' AND src_id=? AND relation='CAUSED_BY' AND dst_type='ROOT_CAUSE' AND dst_id=?""",
                (top_fm, top_rc),
            ).fetchone()["hit_count"]

            # Walk alert through ack -> start_disposition -> submit_verify (with ontology codes) -> close (QM SoD)
            svc.transition_alert(dqe, target["id"], {"action": "ack"})
            svc.transition_alert(dqe, target["id"], {"action": "start_disposition"})
            svc.transition_alert(
                dqe,
                target["id"],
                {
                    "action": "submit_verify",
                    "disposition_type": "REWORK",
                    "failure_mode_code": top_fm,
                    "root_cause_code": top_rc,
                    "action_template_code": top_act,
                    "root_cause": "",  # auto-populated from ontology!
                    "action_note": "",
                },
            )
            closed = svc.transition_alert(qm, target["id"], {"action": "close", "verification_note": "复测 3 台全合格"})
            self.assertEqual(closed["status"], "Closed")
            self.assertEqual(closed["ontology_reinforced"], 2)

            after_hits = conn.execute(
                """SELECT hit_count FROM ontology_links
                   WHERE src_type='FAILURE_MODE' AND src_id=? AND relation='CAUSED_BY' AND dst_type='ROOT_CAUSE' AND dst_id=?""",
                (top_fm, top_rc),
            ).fetchone()["hit_count"]
            self.assertEqual(after_hits, before_hits + 1)

        self.assertIn(f"结构 v{db.SCHEMA_VERSION}", check_database(self.db_path))


if __name__ == "__main__":
    unittest.main()
