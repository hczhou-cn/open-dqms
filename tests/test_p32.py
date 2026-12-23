"""FR-010/011: rule windows, aggregation, evidence, SoD and local notifications."""
import json
import os
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import db
import alert_delivery
from service import VDQSService, AppError


class AlertRules(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.path = Path(tmp.name) / "rules.db"
        self.c = db.init_db(self.path, seed=True)
        self.addCleanup(self.c.close)
        self.s = VDQSService(self.c)
        self.u = self.s.get_user_by_role("dqe")
        self.oid = self.s.create_object(self.u, dict(name="Test body"))["id"]
        self.admin = self.s.get_user_by_role("admin")
        for code in "AB":
            self.s.create_point(self.u, self.oid, dict(id=code, point_code=code, upp_tol=1, low_tol=-1))
        self.s.save_monitoring(self.admin, dict(window_n=5))

    def upload(self, *rows):
        text = "vin,point_code,deviation,measure_time\n" + "\n".join(
            f"V{n},{code},{val},2027-01-{day:02}" for n, code, val, day in rows
        )
        return self.s.upload_measurements(self.u, self.oid, "measure.csv", text, "STANDARD_CSV")

    def alerts(self, rule="ALL"):
        return self.s.get_alerts_dashboard(self.u, self.oid, rule_type=rule)["alerts"]

    def test_mid_batch_run_and_single_ticket(self):
        self.upload(*[(i, "A", x, i) for i, x in enumerate([1.1, 1.2, 1.3, 0.2], 1)])
        self.assertFalse(self.s.get_alerts_dashboard(self.u, self.oid)["signals"][0]["continuous"])
        a, = self.alerts("CONSECUTIVE_OOT")
        self.assertEqual((a["status"], a["severity"], a["repeat_count"]), ("Escalated", "PURPLE", 3))
        self.assertEqual([e["vin"] for e in a["events"]], ["V1", "V2", "V3"])
        self.assertFalse(self.alerts("SINGLE_OOT"))
        self.assertEqual(a["hits"][0]["vins"], ["V1", "V2", "V3"])
        self.assertEqual(len(self.alerts("LOW_PASS")), 1)
        self.assertEqual(self.alerts("LOW_PASS")[0]["repeat_count"], 3)
        self.assertEqual(self.alerts("CONSECUTIVE_OOT")[0]["repeat_count"], 3)
        with self.assertRaises(AppError):
            self.s.transition_alert(self.s.get_user_by_role("sqe"), a["id"], {"action":"ack"})

    def test_missing_and_acknowledged(self):
        self.upload((1,"A",1.1,1), (2,"B",0,2), (3,"A",1.1,3), (4,"A",1.1,4))
        a, = self.alerts("SINGLE_OOT")
        self.s.transition_alert(self.u, a["id"], dict(action="ack"))
        self.upload((5,"A",1.1,5))
        b, = self.alerts("CONSECUTIVE_OOT")
        self.assertEqual((b["id"], b["status"], b["assignee"]), (a["id"], "Acknowledged", self.u["username"]))
        self.assertEqual(b["hits"][0]["vins"], ["V3","V4","V5"])
        self.assertFalse(self.alerts("LOW_CPK"))

    def test_capability_with_in_spec_values_and_evidence(self):
        for i in range(1,7):
            self.upload((i,"A",.6*(-1)**i,i))
        a, = self.alerts()
        self.assertEqual((a["rule_type"], a["repeat_count"], len(a["events"])), ("LOW_CPK",2,6))
        self.assertLess(a["hits"][0]["metric"], 1)
        self.assertEqual(a["hits"][0]["vins"], ["V2","V3","V4","V5","V6"])
        self.assertEqual(len(self.s.trace_vin(self.u,"V1")["alerts"]), 1)
        for action in ["ack", "start_disposition"]:
            self.s.transition_alert(self.u, a["id"], {"action":action})
        self.s.transition_alert(self.u, a["id"], dict(action="submit_verify", disposition_type="MRB",
                                                       root_cause="fixture", action_note="contain"))
        with self.assertRaises(AppError):
            self.s.rollback_batch(self.u,a["events"][0]["batch_id"],"test")
        with self.assertRaises(AppError):
            self.s.transition_alert(self.u, a["id"], dict(action="close",verification_note="test"))
        self.s.transition_alert(self.admin, a["id"], dict(action="close",verification_note="checked"))
        self.upload((7,"A",-.6,7))
        self.assertEqual(len(self.alerts("LOW_CPK")),2)

    def test_rate_and_rejection_preserve_measurements(self):
        self.s.save_monitoring(self.admin,dict(pass_min=50))
        self.upload((1,"A",1.1,1), (1,"B",0,1))
        self.assertFalse(self.alerts("LOW_PASS"))
        self.s.save_monitoring(self.admin,dict(pass_min=51))
        self.upload((2,"A",1.1,2), (2,"B",.2,2))
        a, = self.alerts("LOW_PASS")
        self.assertIsNone(a["point_id"])
        self.assertEqual(a["hits"][0]["metric"],50)
        self.assertEqual(len(a["events"]),2)
        self.s.transition_alert(self.u, a["id"], dict(action="ack"))
        self.s.transition_alert(self.u, a["id"], dict(action="false_positive", reason="verified calibration"))
        self.assertEqual(self.c.execute("SELECT sum(is_outlier) FROM current_values WHERE object_id=?",(self.oid,)).fetchone()[0],0)

    def test_quarantine_remeasure_outlier_restore_and_rollback(self):
        self.upload((1,"A",1.1,1),(2,"A",1.1,2),(3,"A",1.1,3))
        a, = self.alerts("CONSECUTIVE_OOT")
        vid = a["events"][1]["value_id"]
        self.s.toggle_value_outlier(self.u, vid, True, "probe")
        self.assertTrue(self.alerts("CONSECUTIVE_OOT")[0]["hits"][0]["changed"])
        self.s.toggle_value_outlier(self.u, vid, False, "verified")
        self.assertEqual(len(self.alerts("CONSECUTIVE_OOT")[0]["hits"]),1)
        batch = self.upload((3,"A",0,4))
        self.assertEqual(batch["status"],"Quarantine")
        self.assertFalse(self.alerts("CONSECUTIVE_OOT")[0]["hits"][0]["changed"])
        bid=batch["batch_id"]
        item=self.c.execute("select id from quarantine_items where batch_id=?",(bid,)).fetchone()[0]
        self.s.resolve_quarantine_batch(self.u,bid,[dict(id=item,resolution="supersede")])
        self.assertTrue(self.alerts("CONSECUTIVE_OOT")[0]["hits"][0]["changed"])
        self.s.rollback_batch(self.u,bid,"cancel")
        old,=self.alerts("CONSECUTIVE_OOT")
        self.assertFalse(old["hits"][0]["changed"])
        self.assertEqual((old["repeat_count"],len(old["hits"])),(3,1))

    def test_delivery_on_upgrade_and_batch(self):
        with patch.dict(os.environ, VDQS_WEBHOOK_URL="http://127.0.0.1:39999/local"):
            self.s.save_monitoring(self.admin,dict(enabled=True,batch_severity="RED"))
            self.upload((1,"A",1.1,1),(2,"A",1.1,2),(3,"A",1.1,3),(4,"A",1.1,4))
            rows=[json.loads(r[0]) for r in self.c.execute("SELECT payload FROM webhook_deliveries WHERE status='PENDING'")]
            self.assertEqual(len(rows),2)
            self.assertEqual({r["rule_type"] for r in rows},{"CONSECUTIVE_OOT","LOW_PASS"})
            self.assertEqual({r["severity"] for r in rows},{"RED","PURPLE"})
            self.assertTrue(all(r["repeat_count"]==4 for r in rows))
            self.s.save_monitoring(self.admin,dict(poll_seconds=15))
            self.assertTrue(alert_delivery.settings(self.c)["enabled"])


    def test_removed_gap_and_late_insertion(self):
        self.upload((1,"A",1.1,1), (3,"A",1.1,3))
        gap = self.upload((2,"B",0,2))
        self.upload((4,"A",1.1,4))
        self.assertFalse(self.alerts("CONSECUTIVE_OOT"))
        self.s.rollback_batch(self.u, gap["batch_id"], "cancel")
        run, = self.alerts("CONSECUTIVE_OOT")
        self.assertEqual(run["hits"][0]["vins"], ["V1","V3","V4"])
        bid = self.upload((5,"B",0,2), (4,"B",0,4))["batch_id"]
        item = self.c.execute("SELECT id FROM quarantine_items WHERE batch_id=?", (bid,)).fetchone()[0]
        self.s.resolve_quarantine_batch(self.u, bid, [dict(id=item, resolution="remeasure_seq2")])
        self.assertTrue(self.alerts("CONSECUTIVE_OOT")[0]["hits"][0]["changed"])
        rates = self.alerts("LOW_PASS")
        self.assertTrue(any(h["changed"] for a in rates for h in a["hits"] if "V4" in h["vins"]))

    def test_v3_migration_with_alerts(self):
        from contextlib import closing
        import measurement_window
        path = self.path.with_name("v3.db")
        with closing(db.get_connection(path)) as c:
            c.executescript(db.SCHEMA_SQL)
            db.seed_database(c)
            db._migrate(c)
            measurement_window.install_index(c)
            db._install_v3(c)
            c.commit()
            alerts = list(map(tuple, c.execute("SELECT * FROM dimension_alerts ORDER BY id")))
            events = list(map(tuple, c.execute("SELECT * FROM alert_events ORDER BY alert_id,value_id")))
        with closing(db.init_db(path)) as new:
            self.assertEqual(new.execute("PRAGMA user_version").fetchone()[0], db.SCHEMA_VERSION)
            self.assertEqual(new.execute("PRAGMA foreign_keys").fetchone()[0], 1)
            self.assertFalse(new.execute("PRAGMA foreign_key_check").fetchall())
            self.assertEqual(alerts, list(map(tuple, new.execute("SELECT * FROM dimension_alerts ORDER BY id"))))
            self.assertEqual(events, list(map(tuple, new.execute("SELECT * FROM alert_events ORDER BY alert_id,value_id"))))
            self.assertEqual(new.execute("SELECT count(*) FROM rule_hits").fetchone()[0], 0)
        with closing(db.get_connection(next(path.parent.glob("v3.db.*.bak")))) as backup:
            self.assertEqual(backup.execute("PRAGMA user_version").fetchone()[0], 3)

    def test_robot_message_formats(self):
        import threading
        from http.server import ThreadingHTTPServer
        from test_p2 import Handler
        srv = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        srv.received, srv.mode = [], "ok"
        threading.Thread(target=srv.serve_forever, daemon=True).start()
        self.addCleanup(srv.server_close)
        self.addCleanup(srv.shutdown)
        with patch.dict(os.environ, VDQS_WEBHOOK_URL=f"http://127.0.0.1:{srv.server_port}/local"):
            for i, fmt in enumerate(["feishu","wecom"], 1):
                os.environ["VDQS_WEBHOOK_FORMAT"] = fmt
                self.assertFalse(alert_delivery.settings(self.c)["enabled"])
                self.s.save_monitoring(self.admin,dict(enabled=True))
                self.upload((i, "AB"[i-1], 1.2, i))
                self.assertTrue(alert_delivery.process_one(self.path))
                body = srv.received[-1][1]
                self.assertEqual(body.get("msg_type",body.get("msgtype")), "text")
                text = body["content"]["text"] if fmt=="feishu" else body["text"]["content"]
                self.assertIn(f"VIN V{i}", text)
                self.assertIn("工单 ALT", text)
            os.environ["VDQS_WEBHOOK_FORMAT"] = "unsupported"
            self.assertFalse(alert_delivery.settings(self.c)["configured"])

    def test_capability_compares_before_display_rounding(self):
        # This Cpk is just below 1, though the four-decimal display rounds to 1.
        # MR-bar 0.376 mm, mean 0.00004 mm.
        values = [-.1504, .2257, -.1503, .2256, -.1504]
        self.upload(*[(i, "A", val, i) for i, val in enumerate(values, 1)])
        a, = self.alerts("LOW_CPK")
        self.assertLess(a["hits"][0]["metric"], 1)
        self.assertEqual(round(a["hits"][0]["metric"],4), 1.0)

    def test_level_validation_and_late_run(self):
        with self.assertRaises(AppError):
            self.s.save_monitoring(self.admin, dict(run_severity="YELLOW"))
        with self.assertRaises(AppError):
            self.s.save_monitoring(self.u, dict(batch_severity="RED"))
        self.s.save_monitoring(self.admin, dict(run_severity="RED"))
        self.upload((1,"A",1.1,1), (3,"A",1.1,3))
        self.upload((2,"A",1.1,2))
        a, = self.alerts("CONSECUTIVE_OOT")
        self.assertEqual((a["severity"], a["vin"]), ("RED", "V3"))
        self.assertEqual(a["hits"][0]["vins"],["V1","V2","V3"])
