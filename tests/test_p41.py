"""Known-coordinate checks for FR-001/003/013 with synthetic GLB geometry."""
from contextlib import closing
from pathlib import Path
import sys
import tempfile
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import db
import engineering as eng
import measurement_window
from engine_demo import OBJECT, MODEL
from service import VDQSService, AppError


class Engineering(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.path = Path(tmp.name) / "scene.db"
        self.conn = db.init_db(self.path, seed=True)
        self.addCleanup(self.conn.close)
        self.s = VDQSService(self.conn)
        self.u = self.s.get_user_by_role("dqe")
        self.mid = self.scene()["active_model"]["id"]
        self.params = dict(translation_mm=[10, 20, 30], rotation_deg=[0, 0, 90])

    def scene(self):
        return self.s.get_scene_state(self.u, OBJECT, compact=True)

    def point(self, code):
        return next(p for p in self.scene()["points"] if p["point_code"] == code)

    def assertXYZ(self, actual, expected):
        self.assertEqual(len(actual), 3)
        for a, e in zip(actual, expected):
            self.assertAlmostEqual(a, e)

    def test_registration_and_versions(self):
        code = "BORE-01-XN"
        before = self.point(code)
        self.assertXYZ(before["vector3d"], [-1, 0, 0])
        revision = self.scene()["revision"]
        self.s.set_alignment(self.u, OBJECT, self.mid, self.params)
        self.assertGreater(self.scene()["revision"], revision)
        pt = self.point(code)
        self.assertXYZ(pt["model_xyz"], [10, -167, 140])
        self.assertXYZ(pt["vector3d"], [0, -1, 0])
        self.assertNotEqual(before["pos3d"], pt["pos3d"])
        for key in ("nom_x", "nom_y", "nom_z", "spc", "latest_dev"):
            self.assertEqual(before[key], pt[key])
        other = self.s.upload_cad_model(self.u, OBJECT, "v2", "second.glb", MODEL.read_bytes())
        self.assertNotEqual(self.mid, other["id"])
        self.assertXYZ(self.point(code)["model_xyz"], [-187, 0, 110])
        self.s.activate_cad_model(self.u, OBJECT, self.mid)
        self.assertEqual(self.scene()["active_model"]["alignment"], self.params)
        with closing(db.init_db(self.path)) as con:
            self.assertEqual(VDQSService(con).get_scene_state(self.u, OBJECT)["active_model"]["alignment"], self.params)
        self.assertXYZ(eng.rotate(eng.rotation([90, 90, 90]), [1, 2, 3]), [3, 2, -1])

    def test_csv_and_rollback(self):
        def upload(text):
            return self.s.import_points_csv(self.u, OBJECT, "test.csv", text)
        result = upload("point_code,axis,I,J,K\nA,Gap,3,4,0\nB,X,,,")
        self.assertEqual(result["normalized"], 1)
        upload("point_code,area\nA,Test")
        self.assertXYZ(self.point("A")["vector3d"], [.6, .8, 0])
        self.assertXYZ(self.point("B")["vector3d"], [1, 0, 0])
        for bad in ("0,0,0", "2,3,", "nan,1,0", "0,Inf,0"):
            with self.assertRaisesRegex(AppError, "第 3 行"):
                upload("point_code,vec_i,vec_j,vec_k\nA,0,0,1\nB," + bad)
            self.assertXYZ(self.point("A")["vector3d"], [.6, .8, 0])
        self.s.set_alignment(self.u, OBJECT, self.mid, self.params)
        self.assertXYZ(self.point("B")["vector3d"], [0, 1, 0])
        self.assertXYZ(self.point("A")["vector3d"], [-.8, .6, 0])

    def test_point_normal_independent_of_ecn(self):
        pt = self.s.create_point(self.u, OBJECT, dict(point_code="A", axis="X", vec_i=0, vec_j=0, vec_k=2))
        self.assertTrue(pt["normalized"])
        self.assertXYZ(self.point("A")["vector3d"], [0, 0, 1])
        with self.assertRaises(AppError):
            self.s.update_point(self.u, pt["id"], dict(vec_i=1))
        self.s.update_point(self.u, pt["id"], dict(vec_i=None, vec_j=None, vec_k=None))
        self.assertXYZ(self.point("A")["vector3d"], [1, 0, 0])
        self.assertEqual(self.conn.execute("SELECT action FROM audit_logs ORDER BY id DESC").fetchone()[0],
                         "POINT_NORMAL_UPDATE")
        self.s.create_point(self.u, OBJECT, dict(point_code="F", axis="Flush"))
        self.assertIsNone(self.point("F")["vector3d"])

    def test_access_and_validation(self):
        for user, oid in [(self.s.get_user_by_role("cmm"), OBJECT), (self.u, "obj_biw_cmm")]:
            with self.assertRaises(AppError):
                self.s.set_alignment(user, oid, self.mid, self.params)
        for value in ([1, 2], [0, False, 0], [0, 0, float("inf")], [361, 2, 3], None):
            with self.assertRaises(AppError):
                self.s.set_alignment(self.u, OBJECT, self.mid, dict(self.params, rotation_deg=value))
        self.assertEqual(self.scene()["active_model"]["alignment"]["translation_mm"], [0, 0, 0])

    def test_v4_backup_and_default_axis(self):
        path = self.path.with_name("v4.db")
        with closing(db.get_connection(path)) as old:
            old.execute("PRAGMA foreign_keys=OFF")
            old.executescript(db.SCHEMA_SQL)
            db.seed_database(old)
            db._migrate(old)
            measurement_window.install_index(old)
            db._install_v3(old)
            db._install_v4(old)
            old.execute("UPDATE measurement_points SET vec_j=3,vec_k=4 WHERE axis='Y'")
            old.commit()
        with closing(db.init_db(path)) as con:
            for axis, expected in [("X", [1, 0, 0]), ("Y", [0, .6, .8])]:
                row = con.execute("SELECT * FROM measurement_points WHERE axis=? LIMIT 1", (axis,)).fetchone()
                self.assertXYZ(eng.direction(row), expected)
                if axis == "Y":
                    self.assertXYZ([row[k] for k in eng.NORMAL_KEYS], expected)
            self.assertEqual(con.execute("PRAGMA user_version").fetchone()[0], db.SCHEMA_VERSION)
        with closing(db.get_connection(next(path.parent.glob("v4.db.*.bak")))) as backup:
            self.assertEqual(backup.execute("PRAGMA user_version").fetchone()[0], 4)
