import http.client
import json
import struct
import sys
import tempfile
import threading
import unittest
from contextlib import closing
from pathlib import Path

APP_DIR = Path(__file__).resolve().parents[1]
if str(APP_DIR) not in sys.path:
    sys.path.insert(0, str(APP_DIR))

import db
import server as srv


def _make_tiny_binary_stl() -> bytes:
    header = b"tiny-stl-test".ljust(80, b"\x00")
    tri = struct.pack(
        "<12fH",
        0.0, 0.0, 1.0,
        0.0, 0.0, 0.0,
        10.0, 0.0, 0.0,
        0.0, 10.0, 0.0,
        0,
    )
    return header + struct.pack("<I", 1) + tri


class TestProductionHardening(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.db_path = Path(self.tmp.name) / "prod_empty.sqlite3"
        with closing(db.init_db(self.db_path, seed=False)) as conn, conn:
            conn.execute(
                "UPDATE users SET password_hash=? WHERE username='sys.admin'",
                (db.hash_password("ProdPass#2026"),),
            )
        self.httpd = srv.VDQSHTTPServer(
            ("127.0.0.1", 0),
            srv.VDQSRequestHandler,
            self.db_path,
            APP_DIR / "static",
            Path(self.tmp.name) / "samples",
            demo=False,
        )
        self.httpd.quiet = True
        self.port = self.httpd.server_address[1]
        self.thread = threading.Thread(target=self.httpd.serve_forever, daemon=True)
        self.thread.start()
        self.addCleanup(self._stop_server)

    def _stop_server(self):
        self.httpd.shutdown()
        self.httpd.server_close()

    def _req(self, method, path, body=None, headers=None, cookie=""):
        conn = http.client.HTTPConnection("127.0.0.1", self.port, timeout=10)
        hdrs = dict(headers or {})
        if cookie:
            hdrs["Cookie"] = cookie
        payload = body
        if isinstance(body, dict):
            payload = json.dumps(body).encode("utf-8")
            hdrs.setdefault("Content-Type", "application/json")
        conn.request(method, path, body=payload, headers=hdrs)
        resp = conn.getresponse()
        raw = resp.read()
        resp_headers = dict(resp.getheaders())
        conn.close()
        return resp.status, resp_headers, raw

    def test_empty_persistent_db_ready_security_and_validation(self):
        # 1. /api/v1/ready works on idle persistent WAL DB and returns security headers
        status, headers, raw = self._req("GET", "/api/v1/ready")
        self.assertEqual(status, 200, raw.decode("utf-8", "replace"))
        self.assertEqual(json.loads(raw)["status"], "ready")
        self.assertEqual(headers.get("X-Frame-Options"), "DENY")
        self.assertEqual(headers.get("X-Content-Type-Options"), "nosniff")

        status, _, raw = self._req("GET", "/api/v1/health")
        self.assertEqual(status, 200)
        self.assertFalse(json.loads(raw)["demo"])

        # 2. Authenticate with newly set admin password
        status, headers, raw = self._req(
            "POST", "/api/v1/auth/login", {"username": "sys.admin", "password": "ProdPass#2026"}
        )
        self.assertEqual(status, 200, raw.decode("utf-8", "replace"))
        cookie = headers.get("Set-Cookie", "").split(";", 1)[0]
        self.assertTrue("vdqs" in cookie.lower() and "=" in cookie, repr(cookie))

        # 3. Core read endpoints succeed cleanly on 0-object persistent DB
        for ep in (
            "/api/v1/org-objects/tree",
            "/api/v1/analytics/cockpit",
            "/api/v1/analytics/benchmark",
            "/api/v1/alerts/dashboard",
            "/api/v1/color-scales",
            "/api/v1/audit-logs",
            "/api/v1/uploads/batches",
        ):
            st, _, body = self._req("GET", ep, cookie=cookie)
            self.assertEqual(st, 200, f"{ep} failed: {st} {body[:200]}")

        # 4. Invalid source_type returns 422 (not 409)
        st, _, raw = self._req(
            "POST",
            "/api/v1/org-objects",
            {
                "brand": "测试品牌",
                "project_code": "PRJ-P1",
                "project_name": "产线测试项目",
                "org_unit_type": "WORKSHOP",
                "org_unit_name": "车身车间",
                "name": "非法来源对象",
                "vehicle": "V1",
                "plant": "一工厂",
                "source_type": "INVALID_SRC",
            },
            cookie=cookie,
        )
        self.assertEqual(st, 422, raw.decode("utf-8", "replace"))

        # 4b. Unregistered dictionary values are strictly rejected with 422
        st, _, raw = self._req(
            "POST",
            "/api/v1/org-objects",
            {
                "brand": "未登记品牌",
                "project_code": "PRJ-UNREG",
                "project_name": "未登记项目",
                "org_unit_type": "WORKSHOP",
                "org_unit_name": "未登记车间",
                "name": "白车身三坐标",
                "vehicle": "V1",
                "plant": "未登记工厂",
                "source_type": "CMM",
            },
            cookie=cookie,
        )
        self.assertEqual(st, 422, raw.decode("utf-8", "replace"))

        # 5. Maintain dictionary items first, then create valid object & verify X-File-Name traversal strip
        for item in (
            {"dict_type": "BRAND", "code": "TEST_BRD", "label": "测试品牌"},
            {"dict_type": "PROJECT", "code": "PRJ-P1", "label": "产线测试项目", "parent_code": "TEST_BRD", "extra": {"vehicle": "V1"}},
            {"dict_type": "PLANT", "code": "PLT-1", "label": "一工厂"},
            {"dict_type": "WORKSHOP", "code": "WS-BIW", "label": "车身车间", "parent_code": "PLT-1"},
        ):
            st_d, _, raw_d = self._req("POST", "/api/v1/dictionary", item, cookie=cookie)
            self.assertEqual(st_d, 201, raw_d.decode("utf-8", "replace"))

        st, _, raw = self._req(
            "POST",
            "/api/v1/org-objects",
            {
                "brand_code": "TEST_BRD",
                "project_code": "PRJ-P1",
                "plant_code": "PLT-1",
                "org_unit_type": "WORKSHOP",
                "org_unit_code": "WS-BIW",
                "name": "白车身三坐标",
                "source_type": "CMM",
            },
            cookie=cookie,
        )
        self.assertEqual(st, 201, raw.decode("utf-8", "replace"))
        oid = json.loads(raw)["id"]

        st, _, raw = self._req(
            "POST",
            f"/api/v1/objects/{oid}/models/upload",
            body=_make_tiny_binary_stl(),
            headers={
                "Content-Type": "application/octet-stream",
                "X-Model-Version": "v1.0",
                "X-File-Name": "../../etc/evil_body.stl",
                "X-Unit-Scale": "1",
            },
            cookie=cookie,
        )
        self.assertEqual(st, 201, raw.decode("utf-8", "replace"))
        model = json.loads(raw)
        self.assertEqual(model["file_name"], "evil_body.stl")
        self.assertEqual(model["convert_status"], "READY")
        self.assertEqual(model["is_active"], 1)
        st, _, scene_raw = self._req("GET", f"/api/v1/objects/{oid}/scene-state?compact=1", cookie=cookie)
        self.assertEqual(st, 200)
        scene = json.loads(scene_raw)
        self.assertEqual(scene["geometry_source"], "GLB")
        self.assertEqual(scene["active_model"]["file_name"], "evil_body.stl")
        st, _, tree_raw = self._req("GET", "/api/v1/org-objects/tree", cookie=cookie)
        self.assertEqual(st, 200)
        objs = json.loads(tree_raw)["objects"]
        self.assertEqual(len(objs), 1)
        self.assertTrue(objs[0]["models"][0]["has_geometry"])


if __name__ == "__main__":
    unittest.main()
