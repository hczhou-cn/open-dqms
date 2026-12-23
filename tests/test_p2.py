"""FR-001/003, FR-009/010, FR-015. All delivery tests use loopback."""

from pathlib import Path
import os, json, struct, sys, tempfile, threading, unittest, time
from unittest.mock import patch
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import db, alert_delivery
from service import VDQSService, AppError
from model_geometry import read_glb


def glb(length=1.0, last=2):
    raw = struct.pack("<9f3Hxx", 0, 0, 0, length, 0, 0, 0, 1, 0, 0, 1, last)
    doc = {
        "asset": {"version": "2.0"},
        "scene": 0,
        "scenes": [{"nodes": [0]}],
        "nodes": [{"translation": [1, 0, 0], "children": [1]}, {"mesh": 0, "translation": [0, 1, 0]}],
        "meshes": [{"primitives": [{"attributes": {"POSITION": 0}, "indices": 1}]}],
        "buffers": [{"byteLength": 42}],
        "bufferViews": [{"buffer": 0, "byteLength": 36}, {"buffer": 0, "byteOffset": 36, "byteLength": 6}],
        "accessors": [
            {"bufferView": 0, "componentType": 5126, "count": 3, "type": "VEC3"},
            {"bufferView": 1, "componentType": 5123, "count": 3, "type": "SCALAR"},
        ],
    }
    js = json.dumps(doc).encode()
    js += b" " * (-len(js) % 4)
    return (
        struct.pack("<4sIII4s", b"glTF", 2, 28 + len(js) + len(raw), len(js), b"JSON")
        + js
        + struct.pack("<I4s", len(raw), b"BIN\0")
        + raw
    )


class Handler(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def do_POST(self):
        self.server.received.append(
            (self.headers["Idempotency-Key"], json.loads(self.rfile.read(int(self.headers["Content-Length"]))))
        )
        if self.server.mode == "slow":
            time.sleep(0.2)
        self.send_response(503 if self.server.mode == "error" else 200)
        self.end_headers()
        try:
            self.wfile.write(b'{"code":1}' if self.server.mode == "rejected" else b'{"code":0}')
        except OSError:
            pass


class P2(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.path = Path(tmp.name) / "test.db"
        self.c = db.init_db(self.path, seed=True)
        self.addCleanup(self.c.close)
        self.s = VDQSService(self.c)
        self.u = self.s.get_user_by_role("dqe")
        self.admin = self.s.get_user_by_role("admin")
        self.oid = self.s.create_object(self.u, dict(name="P2"))["id"]
        for code in "ABCD":
            self.s.create_point(
                self.u,
                self.oid,
                dict(id=code, point_code=code, upp_tol=0.8, low_tol=-0.8, nom_x=1000, nom_y=1000, nom_z=0),
            )

    def upload(self, text):
        return self.s.upload_measurements(self.u, self.oid, "points.csv", text, "STANDARD_CSV")

    def test_v2_upgrade_and_backup(self):
        from contextlib import closing
        import measurement_window

        path = self.path.with_name("p1.db")
        with closing(db.get_connection(path)) as old:
            old.executescript(db.SCHEMA_SQL)
            db.seed_database(old)
            db._migrate(old)
            measurement_window.install_index(old)
            old.execute("PRAGMA user_version=2")
            old.commit()
            count = old.execute("SELECT COUNT(*) FROM sample_index").fetchone()[0]
        with closing(db.init_db(path)) as new:
            self.assertEqual(new.execute("PRAGMA user_version").fetchone()[0], db.SCHEMA_VERSION)
            self.assertEqual(new.execute("SELECT COUNT(*) FROM sample_index").fetchone()[0], count)
            self.assertFalse(alert_delivery.settings(new)["enabled"])
            self.assertFalse(new.execute("PRAGMA foreign_key_check").fetchall())
        with closing(db.get_connection(next(path.parent.glob("p1.db.*.bak")))) as backup:
            self.assertEqual(backup.execute("PRAGMA user_version").fetchone()[0], 2)

    def test_model_versions_and_stamp(self):
        s, u, o = self.s, self.u, self.oid
        mesh = read_glb(glb(), 1000)
        self.assertEqual(mesh["center_mm"], [1500, 1500, 0])
        first = s.upload_cad_model(u, o, "one", "first.glb", glb())
        scene = s.get_scene_state(u, o)
        self.assertEqual(scene["geometry_source"], "GLB")
        self.assertEqual(scene["points"][0]["pos3d"], mesh["parts"][0]["vertices"][0])
        stamp = dict(revision=scene["revision"], kind="PNG", scope={})
        self.assertIn(u["username"], s.export_stamp(u, o, stamp)["stamp"])
        with self.assertRaises(AppError):
            s.export_stamp(s.get_user_by_role("sqe"), o, stamp)
        for i, data in enumerate([glb()[:-4], b"not geometry" * 20, glb(last=5), glb(last=0), glb(float("nan"))]):
            self.assertFalse(s.upload_cad_model(u, o, "bad" + str(i), "wrong.glb", data)["is_active"])
        self.assertEqual(s.get_scene_state(u, o)["active_model"]["id"], first["id"])
        s.upload_cad_model(u, o, "two", "b.glb", glb(2))
        self.assertNotEqual(scene["points"][0]["pos3d"], s.get_scene_state(u, o)["points"][0]["pos3d"])
        s.activate_cad_model(u, o, first["id"])
        self.assertEqual(scene["points"][0]["pos3d"], s.get_scene_state(u, o)["points"][0]["pos3d"])
        with self.assertRaises(AppError):
            s.export_stamp(u, o, stamp)

    def test_spatial_geometry(self):
        s, u, o = self.s, self.u, self.oid
        header = "vin,point_code,deviation,measure_time,actual_x,actual_y,actual_z,coordinate_system\n"
        data = "V1,A,0,2026-01-01,0,0,0,F\nV1,B,0,2026-01-01,3,4,12,F\nV1,C,0,2026-01-01,0,0,0,F\nV1,D,0,2026-01-01,0,0,8,F"
        with self.assertRaises(AppError):
            self.upload(header + data.replace("3,4,12", "3,,12"))
        self.upload(header + data)
        trace = s.trace_vin(u, "V1")["measurements"]
        reading = next(row for row in trace if row["point_code"] == "B")
        self.assertEqual(
            (reading["actual_x"], reading["actual_y"], reading["actual_z"], reading["coordinate_system"]),
            (3, 4, 12, "F"),
        )
        self.upload(header + data.replace("V1", "V2").replace("01-01", "01-02").replace("12,F", "12,G"))
        expr = "D3({A},{B}) - Nominal"
        args = dict(calc_type="XYZ_DISTANCE", nominal=12.5)
        result = s.preview_formula(u, o, expr, **args)
        self.assertEqual((result["preview_value"], result["sample_vin"]), (0.5, "V1"))
        with self.assertRaises(AppError):
            s.preview_formula(u, o, expr, window_n=1, **args)
        self.assertEqual(
            s.preview_formula(u, o, "D3({A},{B}) - D3({C},{D})", calc_type="XYZ_DIAGONAL")["preview_value"], 5
        )
        fd = s.create_functional_dim(
            u, dict(object_id=o, func_code="D3AB", name="空间距离", formula_expr=expr, **args)
        )
        self.assertEqual((fd["recomputed_count"], fd["skipped_missing_count"]), (1, 1))
        m = self.c.execute("SELECT id FROM current_values WHERE point_id='A' AND vin='V1'").fetchone()[0]
        for deleted, expected in [(True, None), (False, 0.5)]:
            s.toggle_value_outlier(u, m, deleted, "P2")
            self.assertEqual(s.get_six_pack(u, "fd", fd["id"])["spc"]["last1"], expected)

    def test_monitoring_permissions_and_gaps(self):
        with self.assertRaises(AppError):
            self.s.save_monitoring(self.u, {})
        with self.assertRaises(AppError):
            self.s.save_monitoring(self.admin, dict(enabled=True), demo=True)
        self.s.save_monitoring(self.admin, dict(window_n=5, poll_seconds=15, run_length=3, outlier_mult=3))
        self.upload(
            "vin,point_code,deviation,measure_time\n"
            + "\n".join(f"V{i},A,{v},2026-01-0{i}" for i, v in enumerate([0.1, 0.2, 0.9, 1, 0.9], 1))
        )
        dash = self.s.get_alerts_dashboard(self.u, self.oid)
        self.assertFalse(dash["webhooks"])
        sig = dash["signals"][0]
        self.assertTrue(sig["low_pass"])
        self.assertEqual(sig["continuous"], ["A"])
        self.assertEqual(sig["low_cpk"][0]["code"], "A")
        m = self.c.execute("select id from current_values where point_id='A' and vin='V4'").fetchone()[0]
        self.s.toggle_value_outlier(self.u, m, True, "P2")
        sig = self.s.get_alerts_dashboard(self.u, self.oid)["signals"][0]
        self.assertFalse(sig["continuous"] or sig["low_cpk"])
        self.assertEqual(
            self.upload("vin,point_code,deviation,measure_time\nV6,A,2.6,2026-01-06")["status"], "Quarantine"
        )

    def test_outbox_timeout_retry_manual(self):
        srv = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        srv.received = []
        threading.Thread(target=srv.serve_forever, daemon=True).start()
        self.addCleanup(srv.server_close)
        self.addCleanup(srv.shutdown)
        with patch.dict(os.environ, VDQS_WEBHOOK_URL=f"http://127.0.0.1:{srv.server_port}/local"):
            self.s.save_monitoring(self.admin, dict(enabled=True))
            self.upload("vin,point_code,deviation,measure_time\nV1,A,1,2026-01-01")

            def state():
                return self.c.execute("select * from webhook_deliveries order by id desc").fetchone()

            self.assertEqual(state()["status"], "PENDING")
            for t, mode in [(0, "slow"), (10, "error"), (70, "rejected"), (370, "error")]:
                srv.mode = mode
                self.assertFalse(alert_delivery.process_one(self.path, t - 1))
                self.assertTrue(alert_delivery.process_one(self.path, t, timeout=0.08))
            self.assertEqual(state()["status"], "PUSH_FAILED")
            self.s.retry_webhook(self.u, state()["id"])
            self.assertEqual(state()["status"], "PENDING")
            srv.mode = "ok"
            alert_delivery.process_one(self.path, 371)
            self.assertEqual(state()["status"], "DELIVERED")
            self.assertEqual(len(set(k for k, v in srv.received)), 1)
            self.assertEqual(self.c.execute("select count(*) from delivery_receipts").fetchone()[0], 5)
            self.assertNotIn("127.0.0.1", str(self.s.get_alerts_dashboard(self.u, self.oid)))
