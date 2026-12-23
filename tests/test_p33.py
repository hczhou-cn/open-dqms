"""Isolation and deployment regressions, using disposable local databases and sockets."""
from contextlib import closing
from concurrent.futures import ThreadPoolExecutor
from http.client import HTTPConnection, HTTPSConnection
import json
from pathlib import Path
import shutil
import ssl
import subprocess
import sys
import tempfile
import threading
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import db
from database_tool import check_database
from device_check import check_samples, verify
from analysis_cache import AnalysisCache
from server import create_server


class Deployment(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.path = Path(tmp.name) / "isolated.db"

    def test_read_only_preflight(self):
        with self.assertRaises(FileNotFoundError):
            check_database(self.path)
        self.assertFalse(self.path.exists())
        with closing(db.init_db(self.path)):
            pass
        before = self.path.read_bytes()
        self.assertIn("快速检查与外键检查通过", check_database(self.path))
        self.assertEqual(before, self.path.read_bytes())
        with closing(db.get_connection(self.path)) as conn:
            conn.execute("PRAGMA user_version=999")
        with self.assertRaises(ValueError):
            check_database(self.path)

    def test_device_reports(self):
        results = check_samples()
        self.assertEqual(len({r["interface"] for r in results}), 6)
        self.assertTrue(all(r["status"] == "matched" and r["checked"] == 5 for r in results))
        self.assertFalse(self.path.exists())

    def test_reference_nonzero_nominal_bad_count_and_mismatch(self):
        f = self.path.with_suffix(".csv")
        f.write_bytes(("vin,point_code,actual_val,nominal,measure_time,shift\n"
                       "V1,A,12.506,12.5,2026-11-01,B班\n").encode("gb18030"))
        row = dict(vin="V1", point_code="A", actual_val=12.506, nominal=12.5, deviation=.006, shift="B班")
        expected = dict(interface="STANDARD_CSV", records=1, checks=[row])
        self.assertEqual(verify(f, encoding="gb18030")["status"], "parsed_only")
        self.assertEqual(verify(f, expected, "gb18030")["status"], "matched")
        for bad in [dict(expected, records=2), dict(expected, checks=[dict(row, deviation=-.006)]),
                    dict(expected, checks=[row, row]), dict(expected, checks=[])]:
            with self.assertRaises(ValueError):
                verify(f, bad, "gb18030")

    def test_cache_limits_and_deduplication(self):
        cache = AnalysisCache(limit=5)
        calls = []
        with ThreadPoolExecutor(max_workers=8) as pool:
            rows = list(pool.map(lambda i: cache.get("a", lambda: calls.append(i) or b"abc"), range(20)))
        self.assertEqual(rows, [b"abc"] * 20)
        self.assertEqual(len(calls), 1)
        cache.get("b", lambda: b"def")
        self.assertEqual(cache.size, 3)
        self.assertNotIn("a", cache.entries)
        cache.get("big", lambda: b"123456")
        self.assertNotIn("big", cache.entries)
        with patch("analysis_cache.time.monotonic", return_value=float("inf")):
            self.assertEqual(cache.get("b", lambda: b"x"), b"x")

    def start(self, tls=False):
        srv = create_server(port=0, db_path=self.path, demo=True, quiet=True)
        self.addCleanup(srv.server_close)
        self.ctx = None
        if tls:
            cert, key, config = [self.path.with_suffix(s) for s in (".crt", ".key", ".cnf")]
            config.write_text("[req]\ndistinguished_name=dn\nx509_extensions=ext\nprompt=no\n"
                              "[dn]\nCN=localhost\n[ext]\nsubjectAltName=DNS:localhost\n")
            subprocess.run(["openssl", "req", "-x509", "-newkey", "rsa:2048", "-nodes", "-days", "1",
                            "-config", str(config), "-keyout", str(key), "-out", str(cert)],
                           capture_output=True, check=True)
            ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
            ctx.load_cert_chain(cert, key)
            srv.socket = ctx.wrap_socket(srv.socket, server_side=True, do_handshake_on_connect=False)
            self.ctx = ssl.create_default_context(cafile=str(cert))
        thread = threading.Thread(target=srv.serve_forever, daemon=True)
        thread.start()
        self.addCleanup(thread.join)
        self.addCleanup(srv.shutdown)
        self.port = srv.server_port
        self.cookie = ""
        status, body = self.req("auth/login", dict(username="dqe.demo", password="dqms2026"))
        self.assertEqual(status, 200)
        return srv

    def req(self, path, data=None):
        client = (HTTPSConnection("localhost", self.port, context=self.ctx, timeout=8) if self.ctx
                  else HTTPConnection("127.0.0.1", self.port, timeout=8))
        with closing(client):
            headers = {"Content-Type": "application/json", "Cookie": self.cookie}
            client.request("POST" if data else "GET", "/api/v1/"+path, json.dumps(data) if data else None, headers)
            res = client.getresponse()
            if res.getheader("Set-Cookie"):
                self.header = res.getheader("Set-Cookie")
                self.cookie = self.header.split(";")[0]
            return res.status, json.loads(res.read())

    @unittest.skipUnless(shutil.which("openssl"), "local openssl is needed for an ephemeral certificate")
    def test_https_session_and_ready(self):
        self.start(tls=True)
        self.assertIn("; Secure", self.header)
        self.assertIn("HttpOnly", self.header)
        self.assertEqual(self.req("auth/me")[0], 200)
        self.assertEqual(self.req("ready"), (200, {"status": "ready"}))

    def test_cached_read_authorization_and_revision(self):
        srv = self.start()
        self.assertNotIn("; Secure", self.header)
        route = "objects/obj_engine_i4/scene-state?compact=1&window_n=30"
        status, before = self.req(route)
        self.assertEqual(status, 200)
        self.assertTrue(srv.analysis_cache.entries)
        self.assertEqual(self.req(route)[1], before)
        self.assertEqual(len(self.req(route.replace("=30", "=2"))[1]["vins"]), 2)
        status, out = self.req("uploads/measurements", dict(object_id="obj_engine_i4", file_name="new.csv",
                                interface_type="STANDARD_CSV",
                                content="vin,point_code,deviation,measure_time\nNEW33,DECK-03-Z,0,2027-01-01"))
        self.assertEqual(status, 201)
        self.assertEqual(out["status"], "Committed")
        _, after = self.req(route)
        self.assertGreater(after["revision"], before["revision"])
        self.assertEqual(after["active_vin"], "NEW33")
        # Simulate loss of scope without changing the revision to exercise the warm-hit path.
        with closing(db.get_connection(self.path)) as c, c:
            c.execute("UPDATE users SET allowed_object_ids_json='[]' WHERE username='dqe.demo'")
        self.assertEqual(self.req(route)[0], 403)

    def test_overlapping_windows_match_uncached_responses(self):
        srv = self.start()
        route = "objects/obj_engine_i4/scene-state?compact=1&window_n="
        self.assertEqual(self.req(route + "30")[0], 200)
        self.assertIsNotNone(srv.analysis_cache.window)
        with patch("measurement_window.records", side_effect=AssertionError("expected reuse")):
            status, smaller = self.req(route + "4")
            self.assertEqual(status, 200)
        srv.analysis_cache = AnalysisCache()
        self.assertEqual(self.req(route + "4"), (200, smaller))
        self.assertEqual(self.req(route + "4&shift=NO_SUCH_SHIFT")[1]["vins"], [])

    def test_incomplete_upload_does_not_lock_database(self):
        self.start()
        with closing(HTTPConnection("127.0.0.1", self.port, timeout=4)) as client:
            client.putrequest("POST", "/api/v1/uploads/measurements")
            client.putheader("Cookie", self.cookie)
            client.putheader("Content-Length", "2")
            client.endheaders()
            client.send(b"{")
            try:
                self.assertEqual(self.req("ready")[0], 200)
                with closing(db.get_connection(self.path)) as c:
                    c.execute("PRAGMA busy_timeout=500")
                    c.execute("BEGIN IMMEDIATE")
                    c.rollback()
            finally:
                client.send(b"}")
                client.getresponse().read()

