"""Check the I4 demo through scene, scope, SPC and alarm APIs."""
from contextlib import closing
from pathlib import Path
import sys
import tempfile
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import db
from engine_demo import OBJECT, PIN
from service import VDQSService, AppError


class EngineDemoTest(unittest.TestCase):
    def test_demo_scene_and_scope(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "demo.db"
            with closing(db.init_db(path, seed=True)) as conn:
                svc = VDQSService(conn)
                for role in ("dqe", "cmm", "qm_manager", "admin"):
                    self.assertIn(OBJECT, svc.get_user_by_role(role)["allowed_object_ids"])
                for role in ("shop_qa", "sqe"):
                    with self.assertRaises(AppError) as denied:
                        svc.get_scene_state(svc.get_user_by_role(role), OBJECT)
                    self.assertEqual(denied.exception.status_code, 403)
                user = svc.get_user_by_role("dqe")
                scene = svc.get_scene_state(user, OBJECT)
                self.assertEqual(scene["geometry_source"], "GLB")
                self.assertEqual(len(scene["vins"]), 30)
                self.assertEqual(len(scene["points"]), 48)
                self.assertTrue(all(p["spc"]["n"] == 30 for p in scene["points"]))
                self.assertEqual(len(scene["functional_dims"]), 2)
                self.assertTrue(all(f["spc"]["n"] == 30 for f in scene["functional_dims"]))
                self.assertEqual(len(svc.get_scene_state(user, "obj_biw_cmm")["points"]), 500)
                self.assertEqual(len(svc.get_scene_state(user, OBJECT, shift="A班")["vins"]) +
                                 len(svc.get_scene_state(user, OBJECT, shift="B班")["vins"]), 30)
                pin = next(p for p in scene["points"] if p["point_code"] == PIN)
                self.assertEqual(scene["object"]["default_pinned"], [pin["id"]])
                self.assertTrue(pin["is_oot"])
                alarms = svc.get_alerts_dashboard(user, OBJECT)["alerts"]
                self.assertEqual({(a["rule_type"], a["feature"]) for a in alarms}, {
                    ("CONSECUTIVE_OOT", PIN), ("LOW_CPK", "BOLT-08-X"), ("SINGLE_OOT", "MOUNT-02-Y")})
                self.assertFalse(conn.execute("PRAGMA foreign_key_check").fetchall())
            with closing(db.init_db(path, seed=True)) as reopened:
                self.assertEqual(reopened.execute(
                    "SELECT count(*) FROM measurement_values WHERE object_id=?", (OBJECT,)
                ).fetchone()[0], 1440)

    def test_persistent_database_is_empty(self):
        with tempfile.TemporaryDirectory() as tmp, closing(db.init_db(Path(tmp) / "new.db")) as conn:
            for table in ("org_objects", "measurement_values", "cad_models", "dimension_alerts"):
                self.assertEqual(conn.execute(f"SELECT count(*) FROM {table}").fetchone()[0], 0)

