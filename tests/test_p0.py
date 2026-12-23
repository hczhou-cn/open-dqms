"""P0 regression tests. Only temporary databases.

FR-004/005 TC-009..013 ingestion, quarantine, versioning and rollback.
FR-006..009 TC-016/020/024 samples, limits, SPC and functional dimensions.
FR-010/011 TC-025/027/028 alert evidence, state transitions and MRB.
FR-013/015 TC-032/036..038 ECN history, data scope and trace.
"""

import sys
import sqlite3
import tempfile
import unittest
from pathlib import Path
from concurrent.futures import ThreadPoolExecutor

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import db
from service import AppError, VDQSService
from cmm_parsers import parse_measurement_file
from spc_engine import compute_spc


class P0(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.path = Path(tmp.name) / "test.db"
        self.c = db.init_db(self.path, seed=True)
        self.addCleanup(self.c.close)
        self.s = VDQSService(self.c)
        self.u = self.s.get_user_by_role("dqe")
        self.o = self.s.create_object(self.u, {"name": "test car"})["id"]
        for code in ["A", "B"]:
            self.s.create_point(self.u, self.o, dict(id=code, point_code=code, upp_tol=0.8, low_tol=-0.2))

    def sql(self, sql, *args):
        return self.c.execute(sql, args).fetchone()[0]

    def upload(self, *lines):
        text = "vin,point_code,nominal,actual_val,measure_time\n" + "\n".join(lines)
        return self.s.upload_measurements(self.u, self.o, "test.csv", text, "STANDARD_CSV")["batch_id"]

    def resolve(self, bid, action, **kw):
        item = self.sql("select id from quarantine_items where batch_id=?", bid)
        return self.s.resolve_quarantine_batch(self.u, bid, [dict(id=item, resolution=action, **kw)])

    def test_legacy_preserved(self):
        p = self.path.with_name("legacy.db")
        c = sqlite3.connect(p)
        c.execute("create table legacy(vin text)")
        c.close()
        with self.assertRaises(RuntimeError):
            db.init_db(p)
        with sqlite3.connect(p) as c:
            c.execute("select * from legacy")
        c.close()

    def test_atomic_csv(self):
        with self.assertRaises(AppError):
            self.s.import_points_csv(self.u, self.o, "a.csv", "point_code,upp_tol,low_tol\nX,1,-1\nY,1,2")
        self.s.create_bookmark(self.u, self.o, "after", {})
        self.assertEqual(self.sql("select count(*) from measurement_points where point_code='X'"), 0)

    def test_mixed_batch(self):
        b = self.upload("V1,A,10,9.7,2026-01-01", "V1,OLD,10,10.2,2026-01-01")
        self.assertEqual(self.s.get_six_pack(self.u, "point", "A")["spc"]["n"], 0)
        with self.assertRaises(AppError):
            self.resolve(b, "map_alias")
        with self.assertRaises(AppError):
            self.resolve(b, "map_alias", target_point_id="pt_biw_01")
        self.resolve(b, "map_alias", target_point_id="B")
        self.assertEqual(self.sql('select actual_val from measurement_values where point_id="B"'), 10.2)
        self.assertEqual(self.sql("select count(*) from dimension_alerts where point_id='A'"), 1)
        self.assertEqual(self.sql("select point_id from point_aliases where alias_code='OLD'"), "B")

    def test_reject(self):
        b = self.upload("V2,A,10,10.2,2026-01-02", "V2,OLD,10,10.2,2026-01-02")
        self.s.reject_batch(self.u, b, "bad probe")
        self.assertEqual(self.sql("select count(*) from measurement_values where batch_id=?", b), 0)
        with self.assertRaises(AppError):
            self.resolve(b, "ignore")

    def test_remeasure(self):
        self.upload("V1,A,10,10.15,2026-01-01")
        b = self.upload("V1,A,10,11.3,2026-01-02")
        self.resolve(b, "supersede")
        self.assertEqual(self.sql("select actual_val from measurement_values where batch_id=?", b), 11.3)
        self.s.rollback_batch(self.u, b, "bad version")
        self.assertEqual(self.s.get_six_pack(self.u, "point", "A")["spc"]["last1"], 0.15)

    def test_multi_vin_and_duplicates(self):
        txt = (
            "K2001/1 A\nK2101/1 10\nK0014 V1\nK0004 2026-01-01\nK0001/1 10.1\nK0014 V2\nK0004 2026-01-02\nK0001/1 10.2"
        )
        rows = parse_measurement_file(txt, "QDAS_DFQ")[1]
        self.assertEqual([(r.vin, r.measure_time) for r in rows], [("V1", "2026-01-01"), ("V2", "2026-01-02")])
        with self.assertRaises(AppError):
            self.upload(*["V1,A,10,10.1,2026-01-01"] * 2)
        with self.assertRaises(AppError):
            self.upload("V1,A,10,nan,2026-01-01")

    def test_scope(self):
        self.upload("V1,A,10,10.13,2026-01-01", "V1,B,10,10.1,2026-01-01", "V2,A,10,10.5,2026-01-02")
        expr = "{A}-{B}"
        self.assertEqual(self.s.preview_formula(self.u, self.o, expr)["preview_value"], 0.03)
        self.s.create_functional_dim(self.u, dict(object_id=self.o, name="test", func_code="DIFF", formula_expr=expr))
        scene = self.s.get_scene_state(self.u, self.o, window_n=1, vin="V2")
        self.assertEqual(scene["functional_dims"][0]["spc"]["n"], 0)
        self.assertIsNone(scene["points"][1]["latest_dev"])
        self.assertIsNone(scene["functional_dims"][0]["latest_dev"])
        self.assertEqual(self.s.get_batch_spc(self.u, self.o, window_n=1)["items"][-1]["spc"]["n"], 0)
        blank = self.s.get_scene_state(self.u, self.o, start_time="2099-01-01")
        self.assertTrue(all(p["level"] == "MISSING" for p in blank["points"]))

    def test_boundary(self):
        for n in [13, 14, 15]:
            flags = compute_spc([{"val": i % 2} for i in range(n)], 1, -1)["nelson_flags"]
            self.assertEqual(any(f.startswith("R4") for f in flags), n >= 14)
        self.s.update_point(self.u, "B", dict(tol_type="UNILATERAL_UPPER", change_reason="test"))
        self.upload("V1,A,10,9.7,2099-01-01", "V1,B,10,9.7,2099-01-01")
        self.assertEqual(self.sql("select count(*) from dimension_alerts where object_id=? and rule_type='SINGLE_OOT'", self.o), 1)
        self.assertEqual(self.sql("select count(*) from dimension_alerts where object_id=? and rule_type='LOW_PASS'", self.o), 1)
        self.assertEqual(self.s.get_carpet_plot(self.u, self.o)["vin_pass_rates"]["V1"], 50)

    def test_mrb(self):
        b1 = self.upload("V1,A,0,.9,2026-01-01")
        b2 = self.upload("V2,A,0,1.3,2026-01-02")
        alert = self.s.trace_vin(self.u, "V1")["alerts"][0]["id"]
        self.assertEqual(self.s.trace_vin(self.u, "V2")["alerts"][0]["id"], alert)
        self.s.transition_alert(self.u, alert, dict(action="ack"))
        with self.assertRaises(AppError):
            self.s.transition_alert(
                self.u, alert, dict(action="submit_verify", root_cause="cause", action_note="bad jump")
            )
        self.s.transition_alert(self.u, alert, dict(action="start_disposition"))
        self.s.transition_alert(
            self.u,
            alert,
            dict(action="submit_verify", disposition_type="MRB", root_cause="cause", action_note="review"),
        )
        manager = self.s.get_user_by_role("admin")
        with self.assertRaises(AppError):
            self.s.transition_alert(manager, alert, dict(action="close"))
        for b in [b1, b2]:
            with self.assertRaises(AppError):
                self.s.rollback_batch(self.u, b, "blocked")

    def test_real_empty_and_migration(self):
        from contextlib import closing

        real = self.path.with_name("real.db")
        with closing(db.init_db(real)) as c:
            self.assertEqual(c.execute("select count(*) from measurement_values").fetchone()[0], 0)
            self.assertEqual(c.execute("select username from users").fetchone()[0], "sys.admin")
            with self.assertRaises(AppError):
                VDQSService(c).authenticate("sys.admin", "dqms2026")
        p = self.path.with_name("v0.db")
        with closing(db.get_connection(p)) as c:
            c.executescript(db.SCHEMA_SQL)
            db.seed_database(c)
            c.commit()
            total = c.execute("select count(*) from measurement_values").fetchone()[0]
        with closing(db.init_db(p)) as c:
            self.assertEqual(c.execute("pragma user_version").fetchone()[0], db.SCHEMA_VERSION)
            self.assertEqual(c.execute("select count(*) from measurement_values").fetchone()[0], total)
            self.assertFalse(c.execute("pragma foreign_key_check").fetchall())
        saves = list(p.parent.glob("v0.db.*.bak"))
        self.assertEqual(len(saves), 1)
        restored = p.with_name("restore.db")
        db.backup_database(saves[0], restored)
        with closing(sqlite3.connect(restored)) as c:
            self.assertEqual(c.execute("pragma user_version").fetchone()[0], 0)
            self.assertEqual(c.execute("select count(*) from measurement_values").fetchone()[0], total)
        with self.assertRaises(FileExistsError):
            db.backup_database(saves[0], restored)

    def test_race_and_cad_version(self):
        from contextlib import closing
        from threading import Barrier

        barrier = Barrier(2)

        def upload(_):
            with closing(db.get_connection(self.path)) as c:
                svc = VDQSService(c, initialize=False)
                barrier.wait(timeout=10)
                try:
                    return svc.upload_measurements(
                        self.u,
                        self.o,
                        "same.csv",
                        "vin,point_code,nominal,actual_val,measure_time\nV1,A,10,10.1,2026-01-01",
                        "STANDARD_CSV",
                    )["status"]
                except AppError as exc:
                    return str(exc.status_code)

        with ThreadPoolExecutor(max_workers=2) as pool:
            self.assertEqual(sorted(pool.map(upload, [1, 2])), ["409", "Committed"])
        self.assertEqual(self.sql("select count(*) from measurement_values where object_id=?", self.o), 1)
        with self.assertRaises(AppError) as ctx:
            self.s.upload_cad_model(self.u, "obj_biw_cmm", "v2.1", "body.glb", b"G" * 64)
        self.assertEqual(ctx.exception.status_code, 409)
        self.s.create_bookmark(self.u, self.o, "after", {})
        with closing(db.init_db(self.path)) as c:
            self.assertEqual(
                c.execute("select version from cad_models where object_id='obj_biw_cmm' and is_active=1").fetchone()[
                    0
                ],
                "v2.1",
            )

    def test_ecn_trace(self):
        self.upload("V1,A,10,10.7,2026-01-01")
        with self.assertRaises(AppError):
            self.s.import_points_csv(self.u, self.o, "m.csv", "point_code,upp_tol\nA,0.6")
        self.s.import_points_csv(self.u, self.o, "m.csv", "point_code,upp_tol,ecn\nA,0.6,ECN-1")
        self.upload("V2,A,10,10.7,2099-01-01")
        old, new = [self.s.trace_vin(self.u, v)["measurements"][0] for v in ["V1", "V2"]]
        self.assertEqual((old["source_line"], old["upp_tol"], old["is_oot"]), (2, 0.8, 0))
        self.assertEqual((new["tolerance_reason"], new["upp_tol"], new["is_oot"]), ("ECN-1", 0.6, 1))
        self.assertNotEqual(new["tolerance_id"], old["tolerance_id"])

    def test_chain_and_empty_scope(self):
        self.upload("V1,A,10,10.7,2026-01-01")
        b = self.upload("V1,A,10,10.5,2026-01-02")
        self.resolve(b, "supersede")
        c = self.upload("V1,A,10,10.4,2026-01-03")
        self.resolve(c, "supersede")
        with self.assertRaises(AppError):
            self.s.rollback_batch(self.u, b, "reverse order")
        for bid in [c, b]:
            self.s.rollback_batch(self.u, bid, "wrong measurement")
        self.assertEqual([x["is_revoked"] for x in self.s.trace_vin(self.u, "V1")["measurements"]], [0, 1, 1])
        d = self.upload("V1,A,10,10.2,2026-01-04")
        self.resolve(d, "remeasure_seq2")
        self.assertEqual(self.sql("select remeasure_seq from measurement_values where batch_id=?", d), 4)
        scope = dict(start_time="2099-01-01")
        self.assertFalse(self.s.get_carpet_plot(self.u, self.o, **scope)["vins"])
        self.assertFalse(self.s.compare_points(self.u, self.o, ["A", "B"], **scope)["vins"])
        self.assertIsNone(self.s.get_batch_spc(self.u, self.o, **scope)["summary"]["avg_pass_rate"])
        with self.assertRaises(AppError):
            self.s.preview_formula(self.u, self.o, "{A}", **scope)

    def test_no_implicit_grants(self):
        admin = self.s.get_user_by_role("admin")
        self.s.create_rbac_user(
            admin,
            dict(username="newuser", emp_no="X1", password="test0123456789", role_id="dqe", allowed_object_ids=[]),
        )
        self.s.create_object(self.u, {"name": "another"})
        new = self.s.get_user_by_identity("newuser")
        self.assertEqual(self.s.list_objects(new), [])
        self.assertEqual(self.s.list_batches(new)["batches"], [])
        with self.assertRaises(AppError):
            self.s.get_scene_state(new, self.o)

    def test_fresh_admin_password(self):
        import database_tool
        from contextlib import closing
        from unittest.mock import patch
        from secrets import token_urlsafe

        password = token_urlsafe(24)
        path = self.path.with_name("new.db")
        with (
            patch.object(database_tool, "getpass", return_value=password),
            patch.object(sys, "argv", ["database_tool.py", "password", str(path), "sys.admin"]),
        ):
            database_tool.main()
        with closing(db.init_db(path)) as c:
            svc = VDQSService(c)
            user = svc.authenticate("sys.admin", password)
            self.assertEqual(svc.list_objects(user), [])
            self.assertNotIn(password, str(svc.list_audit_logs(user)))
            obj = svc.create_object(user, {"name": "first project"})
            self.assertEqual(len(svc.list_objects(user)), 1)
            self.assertFalse(svc.get_scene_state(user, obj["id"])["points"])
            name, template = svc.get_point_import_template()
            self.assertIn("change_reason", template)
            self.assertEqual(svc.import_points_csv(user, obj["id"], name, template)["inserted"], 3)

    def test_same_run_and_locked_8d(self):
        self.upload("V1,A,10,10.9,2026-01-01")
        b = self.upload("V1,A,10,10.3,2026-01-02", "V1,B,10,10.1,2026-01-02")
        decisions = [
            dict(id=row["id"], resolution="remeasure_seq2")
            for row in self.c.execute("SELECT id FROM quarantine_items WHERE batch_id=?", (b,))
        ]
        self.s.resolve_quarantine_batch(self.u, b, decisions)
        self.assertEqual(self.s.preview_formula(self.u, self.o, "{A}-{B}")["preview_value"], 0.2)
        self.assertEqual(
            self.sql("select count(distinct remeasure_seq) from measurement_values where batch_id=?", b), 1
        )
        b2 = self.upload("V2,A,10,11.4,2026-01-03")
        alert = self.s.trace_vin(self.u, "V2")["alerts"][0]
        self.assertEqual(alert["batch_id"], b2)
        for action in ["ack", "start_disposition"]:
            self.s.transition_alert(self.u, alert["id"], dict(action=action))
        self.s.transition_alert(
            self.u,
            alert["id"],
            dict(
                action="submit_verify",
                disposition_type="8D",
                root_cause="cause",
                action_note="review",
                external_ref_no="8D-01",
            ),
        )
        with self.assertRaises(AppError):
            self.s.rollback_batch(self.u, b2, "8D active")
