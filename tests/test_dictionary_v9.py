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


class TestDictionaryV9(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.db_path = Path(self.tmp.name) / "dict_v9.db"

    def test_empty_persistent_db_has_clean_dictionary_and_strict_enforcement(self):
        with closing(db.init_db(self.db_path, seed=False)) as conn:
            self.assertEqual(conn.execute("PRAGMA user_version").fetchone()[0], db.SCHEMA_VERSION)
            svc = VDQSService(conn)
            admin = svc.get_user_by_role("admin")
            self.assertTrue(admin["perms"].get("manageDictionary"))

            # Clean production DB starts with 0 dictionary items (3 domains, 11 types)
            res = svc.list_dictionary(admin)
            self.assertEqual(len(res["types"]), 11)
            self.assertEqual(len([t for t in res["types"] if t["domain"] == "ORG"]), 6)
            self.assertEqual(res["items"], [])

            # Strict object creation rejected before dictionary maintenance
            with self.assertRaises(AppError) as ctx:
                svc.create_object(
                    admin,
                    {
                        "brand": "示范品牌",
                        "project_code": "PRJ-G1",
                        "plant": "示范二工厂",
                        "org_unit_type": "WORKSHOP",
                        "org_unit_name": "车身车间",
                        "name": "BIW CMM",
                    },
                    strict_dictionary=True,
                )
            self.assertEqual(ctx.exception.status_code, 422)

            # Maintain all 6 hierarchical dictionary types
            brd = svc.create_dict_item(admin, {"dict_type": "BRAND", "code": "DEMO_BRD", "label": "启航示范", "sort_order": 10})
            prj = svc.create_dict_item(
                admin,
                {
                    "dict_type": "PROJECT",
                    "code": "PRJ-X5",
                    "label": "Apex X5 整车项目",
                    "parent_code": "DEMO_BRD",
                    "extra": {"vehicle": "Apex-X5"},
                },
            )
            plt = svc.create_dict_item(admin, {"dict_type": "PLANT", "code": "PLT-B1", "label": "示范二工厂"})
            ws = svc.create_dict_item(
                admin,
                {"dict_type": "WORKSHOP", "code": "WS-BIW", "label": "车身车间", "parent_code": "PLT-B1"},
            )
            sup = svc.create_dict_item(
                admin, {"dict_type": "SUPPLIER", "code": "SUP-DEMO-03", "label": "华南外饰件示范有限公司"}
            )
            line = svc.create_dict_item(
                admin, {"dict_type": "PRODUCTION_LINE", "code": "BIW-L1", "label": "焊装主线 1", "parent_code": "WS-BIW"}
            )

            # Duplicate code rejected with 409
            with self.assertRaises(AppError) as dup:
                svc.create_dict_item(admin, {"dict_type": "BRAND", "code": "DEMO_BRD", "label": "重复品牌"})
            self.assertEqual(dup.exception.status_code, 409)

            # Create workshop object via strict dictionary codes
            obj = svc.create_object(
                admin,
                {
                    "brand_code": brd["code"],
                    "project_code": prj["code"],
                    "plant_code": plt["code"],
                    "org_unit_type": "WORKSHOP",
                    "org_unit_code": ws["code"],
                    "production_line_code": line["code"],
                    "name": "白车身三坐标 CMM",
                    "source_type": "CMM",
                },
                strict_dictionary=True,
            )
            self.assertEqual(obj["brand"], "启航示范")
            self.assertEqual(obj["vehicle"], "Apex-X5")
            self.assertEqual(obj["production_line"], "BIW-L1")

            # Create supplier object auto-binds supplier_code
            obj_sup = svc.create_object(
                admin,
                {
                    "brand_code": "DEMO_BRD",
                    "project_code": "PRJ-X5",
                    "plant_code": "PLT-B1",
                    "org_unit_type": "SUPPLIER",
                    "org_unit_code": sup["code"],
                    "name": "前保险杠检具",
                    "source_type": "COMPONENT",
                },
                strict_dictionary=True,
            )
            self.assertEqual(obj_sup["supplier_code"], "SUP-DEMO-03")
            self.assertEqual(obj_sup["org_unit_name"], "华南外饰件示范有限公司")

            # Reference protection: referenced item cannot be deleted (409)
            with self.assertRaises(AppError) as del_err:
                svc.delete_dict_item(admin, ws["id"])
            self.assertEqual(del_err.exception.status_code, 409)

            # Unreferenced item can be deleted
            unused = svc.create_dict_item(admin, {"dict_type": "PLANT", "code": "TMP-P9", "label": "临时基地"})
            self.assertTrue(svc.delete_dict_item(admin, unused["id"])["deleted"])

            # Cascade rename syncs referencing org_objects & breadcrumbs
            upd_brd = svc.update_dict_item(admin, brd["id"], {"label": "启航汽车 (Apex)", "sync_objects": True})
            self.assertEqual(upd_brd["synced_objects"], 2)
            refreshed = {o["id"]: o for o in svc.list_objects(admin)}
            self.assertEqual(refreshed[obj["id"]]["brand"], "启航汽车 (Apex)")
            self.assertIn("启航汽车 (Apex) / PRJ-X5 / 车身车间", refreshed[obj["id"]]["breadcrumb"])

            # Disabling a referenced item blocks NEW objects, while existing objects can still edit other fields
            svc.update_dict_item(admin, ws["id"], {"status": "DISABLED"})
            with self.assertRaises(AppError) as dis_err:
                svc.create_object(
                    admin,
                    {
                        "brand_code": "DEMO_BRD",
                        "project_code": "PRJ-X5",
                        "plant_code": "PLT-B1",
                        "org_unit_type": "WORKSHOP",
                        "org_unit_code": "WS-BIW",
                        "name": "新对象不应允许选用停用车间",
                    },
                    strict_dictionary=True,
                )
            self.assertEqual(dis_err.exception.status_code, 422)

            edited = svc.update_object_ledger(
                admin,
                obj["id"],
                {"name": "白车身三坐标 CMM (改名)", "brand_code": "DEMO_BRD"},
                strict_dictionary=True,
            )
            self.assertEqual(edited["name"], "白车身三坐标 CMM (改名)")

            # Parent mismatch rejected (wrong brand for project)
            brd2 = svc.create_dict_item(admin, {"dict_type": "BRAND", "code": "NOVA", "label": "星辰汽车"})
            with self.assertRaises(AppError) as mm_err:
                svc.create_object(
                    admin,
                    {
                        "brand_code": brd2["code"],
                        "project_code": "PRJ-X5",
                        "plant_code": "PLT-B1",
                        "org_unit_type": "SUPPLIER",
                        "org_unit_code": "SUP-DEMO-03",
                        "name": "跨品牌错误挂接",
                    },
                    strict_dictionary=True,
                )
            self.assertEqual(mm_err.exception.status_code, 422)

        self.assertIn(f"结构 v{db.SCHEMA_VERSION}", check_database(self.db_path))

    def test_v8_to_v9_migration_backfills_dictionary_and_demo_seed(self):
        # First create a seeded DB and simulate v8 (drop dict_items & set user_version=8)
        with closing(db.init_db(self.db_path, seed=True)) as conn:
            svc = VDQSService(conn)
            dqe = svc.get_user_by_role("dqe")
            seeded_dict = svc.list_dictionary(dqe)
            for dtype in ("BRAND", "PROJECT", "PLANT", "WORKSHOP", "SUPPLIER", "PRODUCTION_LINE"):
                self.assertGreater(seeded_dict["counts"][dtype]["active"], 0, dtype)

            conn.execute("DROP TABLE dict_items")
            conn.execute("PRAGMA user_version = 8")
            conn.commit()

        # Re-open triggers automatic .bak + v8 -> v9 migration & backfill
        with closing(db.init_db(self.db_path, seed=False)) as conn:
            self.assertEqual(conn.execute("PRAGMA user_version").fetchone()[0], db.SCHEMA_VERSION)
            svc = VDQSService(conn)
            dqe = svc.get_user_by_role("dqe")
            migrated = svc.list_dictionary(dqe)
            brand_labels = {it["label"] for it in migrated["items"] if it["dict_type"] == "BRAND"}
            self.assertIn("星辰汽车 (Nova Auto)", brand_labels)
            self.assertIn("启航汽车 (Apex Mobility)", brand_labels)
            self.assertIn("猎户动力 (Orion Power)", brand_labels)
            sup_codes = {it["code"] for it in migrated["items"] if it["dict_type"] == "SUPPLIER"}
            self.assertIn("SUP-CAST-01", sup_codes)

        baks = list(self.db_path.parent.glob("dict_v9.db.*.bak"))
        self.assertEqual(len(baks), 1)


if __name__ == "__main__":
    unittest.main()
