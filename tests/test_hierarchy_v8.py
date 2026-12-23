import sqlite3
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


class TestHierarchyV8(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.db_path = Path(self.tmp.name) / "hierarchy.db"

    def test_seed_hierarchy_and_crud(self):
        with closing(db.init_db(self.db_path, seed=True)) as conn:
            self.assertEqual(conn.execute("PRAGMA user_version").fetchone()[0], db.SCHEMA_VERSION)
            svc = VDQSService(conn)
            dqe = svc.get_user_by_role("dqe")
            objs = {o["id"]: o for o in svc.list_objects(dqe)}
            self.assertEqual(objs["obj_biw_cmm"]["brand"], "星辰汽车 (Nova Auto)")
            self.assertEqual(objs["obj_biw_cmm"]["org_unit_type"], "WORKSHOP")
            self.assertEqual(objs["obj_biw_cmm"]["org_unit_name"], "车身车间 (Body Shop)")
            self.assertEqual(objs["obj_casting_arch"]["org_unit_type"], "SUPPLIER")
            self.assertEqual(objs["obj_casting_arch"]["org_unit_name"], "华东精工压铸示范有限公司")
            self.assertEqual(objs["obj_engine_i4"]["brand"], "猎户动力 (Orion Power)")

            created = svc.create_object(dqe, {
                "brand": "启航汽车 (Apex Mobility)",
                "project_code": "PRJ-APEX-X8",
                "project_name": "Apex X8 整车项目",
                "org_unit_type": "SUPPLIER",
                "org_unit_name": "华南外饰件示范有限公司",
                "name": "前保险杠总成检具",
                "vehicle": "Apex-X8",
                "plant": "示范二工厂",
                "supplier_code": "SUP-DEMO-08",
                "source_type": "COMPONENT",
                "default_interface_type": "STANDARD_CSV",
            })
            self.assertEqual(created["brand"], "启航汽车 (Apex Mobility)")
            self.assertEqual(created["org_unit_type"], "SUPPLIER")
            self.assertEqual(created["org_unit_name"], "华南外饰件示范有限公司")
            self.assertIn("启航汽车 (Apex Mobility) / PRJ-APEX-X8 / 华南外饰件示范有限公司 / 前保险杠总成检具", created["breadcrumb"])
            empty_scene = svc.get_scene_state(dqe, created["id"], compact=True)
            self.assertEqual(empty_scene["geometry_source"], "NONE")
            self.assertIsNone(empty_scene["active_model"])
            biw_scene = svc.get_scene_state(dqe, "obj_biw_cmm", compact=True)
            self.assertEqual(biw_scene["geometry_source"], "DEMO")

            updated = svc.update_object_ledger(dqe, created["id"], {
                "brand": "星辰汽车 (Nova Auto)",
                "org_unit_type": "WORKSHOP",
                "org_unit_name": "冲压车间 (Stamping)",
            })
            self.assertEqual(updated["brand"], "星辰汽车 (Nova Auto)")
            self.assertEqual(updated["org_unit_type"], "WORKSHOP")
            self.assertEqual(updated["org_unit_name"], "冲压车间 (Stamping)")

            with self.assertRaises(AppError):
                svc.create_object(dqe, {
                    "brand": "星辰汽车", "name": "非法类型测试", "org_unit_type": "INVALID",
                    "vehicle": "X", "plant": "P1",
                })

        self.assertIn(f"结构 v{db.SCHEMA_VERSION}", check_database(self.db_path))

    def test_v7_to_v8_migration_and_backup(self):
        # Create a fresh v8 DB, downgrade schema cleanly to simulate a v7 DB without v8 columns
        with closing(db.init_db(self.db_path, seed=True)) as conn:
            conn.execute("PRAGMA foreign_keys = OFF")
            conn.execute("""CREATE TABLE org_objects_v7 (
                id TEXT PRIMARY KEY, project_code TEXT NOT NULL, project_name TEXT NOT NULL,
                plant TEXT NOT NULL, workshop TEXT NOT NULL, vehicle TEXT NOT NULL,
                source_type TEXT NOT NULL, source_label TEXT NOT NULL, name TEXT NOT NULL,
                breadcrumb TEXT NOT NULL, tree_group_name TEXT NOT NULL, mesh_type TEXT NOT NULL,
                default_interface_type TEXT NOT NULL, point_file_name TEXT NOT NULL,
                point_file_updated_at TEXT NOT NULL, supplier_code TEXT,
                default_color_scale_id TEXT, default_pinned_json TEXT NOT NULL,
                status TEXT NOT NULL, created_at TEXT NOT NULL, production_line TEXT NOT NULL DEFAULT ''
            )""")
            conn.execute("""INSERT INTO org_objects_v7 SELECT
                id, project_code, project_name, plant, workshop, vehicle, source_type, source_label,
                name, breadcrumb, tree_group_name, mesh_type, default_interface_type, point_file_name,
                point_file_updated_at, supplier_code, default_color_scale_id, default_pinned_json,
                status, created_at, production_line FROM org_objects""")
            conn.execute("DROP TABLE org_objects")
            conn.execute("ALTER TABLE org_objects_v7 RENAME TO org_objects")
            conn.execute("PRAGMA user_version = 7")
            conn.commit()

        with closing(db.init_db(self.db_path, seed=False)) as conn:
            self.assertEqual(conn.execute("PRAGMA user_version").fetchone()[0], db.SCHEMA_VERSION)
            row = conn.execute(
                "SELECT brand, org_unit_type, org_unit_name FROM org_objects WHERE id='obj_casting_arch'"
            ).fetchone()
            self.assertEqual(row["brand"], "星辰汽车 (Nova Auto)")
            self.assertEqual(row["org_unit_type"], "SUPPLIER")
            self.assertEqual(row["org_unit_name"], "华东精工压铸示范有限公司")

        baks = list(self.db_path.parent.glob("hierarchy.db.*.bak"))
        self.assertEqual(len(baks), 1)
        with closing(sqlite3.connect(baks[0])) as bak:
            self.assertEqual(bak.execute("PRAGMA user_version").fetchone()[0], 7)

    def test_analytics_and_alerts_hierarchy_filters(self):
        with closing(db.init_db(self.db_path, seed=True)) as conn:
            svc = VDQSService(conn)
            dqe = svc.get_user_by_role("dqe")

            cp_nova = svc.get_cockpit(dqe, brand="星辰汽车 (Nova Auto)")
            self.assertTrue(cp_nova["objects"])
            self.assertTrue(all(o["brand"] == "星辰汽车 (Nova Auto)" for o in cp_nova["objects"]))

            cp_sup = svc.get_cockpit(dqe, org_unit_type="SUPPLIER")
            self.assertEqual([o["id"] for o in cp_sup["objects"]], ["obj_casting_arch"])

            bm_brand = svc.get_benchmark(dqe, dimension="brand")
            labels = {g["label"] for g in bm_brand["groups"]}
            self.assertTrue({"星辰汽车 (Nova Auto)", "启航汽车 (Apex Mobility)", "猎户动力 (Orion Power)"} <= labels)

            bm_ws = svc.get_benchmark(dqe, dimension="workshop", brand="启航汽车 (Apex Mobility)")
            self.assertEqual({g["label"] for g in bm_ws["groups"]}, {"车身车间 (Body Shop)", "总装车间 (Final Assembly)"})

            al_empty = svc.get_alerts_dashboard(dqe, brand="不存在的品牌")
            self.assertEqual(al_empty["summary"]["total"], 0)
            self.assertEqual(al_empty["alerts"], [])


if __name__ == "__main__":
    unittest.main()
