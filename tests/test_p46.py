from pathlib import Path
import sys
import tempfile
import unittest
from contextlib import closing

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import db
import measurement_window
from rule_profiles import Profiles
from service import VDQSService, AppError


class AlertProfiles(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.path = Path(tmp.name) / "rules.db"
        self.c = db.init_db(self.path, seed=True)
        self.addCleanup(self.c.close)
        self.s = VDQSService(self.c)
        self.u = self.s.get_user_by_role("dqe")
        self.oid = self.s.create_object(self.u, dict(name="Test body", vehicle="TEST"))["id"]
        self.admin = self.s.get_user_by_role("admin")
        for code in "AB":
            self.s.create_point(self.u, self.oid, dict(id=code, point_code=code, upp_tol=1, low_tol=-1, area="Roof", kpc_level="CC" if code=="A" else "SC"))
        self.s.save_monitoring(self.admin, dict(window_n=5))

    def upload(self, *rows):
        text = "vin,point_code,deviation,measure_time\n" + "\n".join(
            f"V{n},{code},{val},2027-01-{day:02}" for n, code, val, day in rows
        )
        return self.s.upload_measurements(self.u, self.oid, "measure.csv", text, "STANDARD_CSV")

    def alerts(self, rule="ALL"):
        return self.s.get_alerts_dashboard(self.u, self.oid, rule_type=rule)["alerts"]

    def draft(self, level, params, enabled=True):
        data = self.s.rule_center(self.admin, self.oid)
        return dict(revision=data["revision"], vehicle=data["vehicle"], level=level, params=params, enabled=enabled,
                    area="Roof" if "area" in level else "", kpc="CC" if "kpc" in level else "")

    def save(self, level, **params):
        return self.s.save_rules(self.admin, self.oid, self.draft(level, params))

    def signal(self):
        return self.s.get_alerts_dashboard(self.u, self.oid)["signals"][0]

    def test_priority_per_field_and_reset(self):
        self.save("global", run_length=9, drift_n=8)
        self.save("vehicle", run_length=7, window_n=10)
        self.save("object", run_length=6, pass_min=80)
        self.save("kpc", run_length=5, cpk_min=1.2)
        self.save("area", run_length=4)
        self.save("area_kpc", run_length=2)
        point = dict(area="Roof", kpc_level="CC")
        rules = Profiles(self.c, self.oid).resolve(point)
        self.assertEqual([rules[k] for k in ("run_length","window_n","drift_n","cpk_min","pass_min")], [2,10,8,1.2,80])
        self.assertEqual(rules["sources"]["cpk_min"], "kpc")
        self.s.save_rules(self.admin, self.oid, self.draft("area_kpc", dict(run_length=2), False))
        self.assertEqual(Profiles(self.c, self.oid).resolve(point)["run_length"], 4)
        self.save("area")
        self.assertEqual(Profiles(self.c, self.oid).resolve(point)["run_length"], 5)
        self.assertEqual(Profiles(self.c, "obj_biw_cmm").resolve(point)["run_length"], 9)

    def test_preview_no_history(self):
        self.upload((1,"A",.1,1),(2,"A",.2,2),(3,"A",.3,3))
        draft = self.draft("kpc", dict(drift_enabled=True, drift_n=3, drift_delta=.2))
        original = self.c.total_changes
        view = self.s.preview_rules(self.u, self.oid, draft)
        self.assertEqual(view["matched"], 1)
        self.assertEqual(view["signal"]["drift"][0]["code"], "A")
        self.assertEqual(self.c.total_changes, original)
        self.s.save_rules(self.admin, self.oid, draft)
        self.assertTrue(self.signal()["drift"])
        self.assertFalse(self.alerts("DRIFT"))
        self.upload((4,"A",.45,4))
        self.assertEqual(len(self.alerts("DRIFT")), 1)

    def test_drift_both_directions_and_gaps(self):
        self.save("area", drift_enabled=True, drift_n=3, drift_delta=.2, drift_severity="RED")
        self.upload(*[(i,"A",x,i) for i,x in enumerate([.3,.2,.1,.1,.2,.31,.2],1)],
                    (1,"B",0,1),(3,"B",.2,3),(4,"B",.4,4))
        a, = self.alerts("DRIFT")
        self.assertEqual(a["severity"], "RED")
        self.assertEqual([h["vins"] for h in a["hits"]], [["V4","V5","V6"],["V1","V2","V3"]])
        self.assertLess(a["hits"][1]["metric"], 0)
        self.assertFalse(self.signal()["drift"])
        vid = a["hits"][0]["value_ids"][1]
        self.s.toggle_value_outlier(self.u, vid, True, "probe")
        self.assertTrue(self.alerts("DRIFT")[0]["hits"][0]["changed"])
        self.s.toggle_value_outlier(self.u, vid, False, "verified")
        self.assertEqual(len(self.alerts("DRIFT")[0]["hits"]), 2)

    def test_grading_and_carpet(self):
        self.save("kpc", warning_pct=55, purple_pct=120, run_length=2)
        self.upload((1,"A",.6,1),(1,"B",.6,1))
        self.assertEqual([a["feature"] for a in self.alerts("SINGLE_OOT")],["A"])
        frame=self.s.get_playback_frame(self.u, self.oid, "V1")
        self.assertEqual(frame["points"]["A"][2],"YELLOW")
        self.assertEqual(frame["points"]["B"][2],"OK")
        self.upload((2,"A",1.3,2),(2,"B",1.3,2))
        self.assertEqual({a["feature"]:a["severity"] for a in self.alerts()},{"A":"PURPLE","B":"RED","单车合格率":"YELLOW"})
        trial = self.s.preview_rules(self.u,self.oid,self.draft("kpc",{}))["signal"]
        self.assertEqual(trial["single"],[dict(code="A",severity="RED")])
        self.assertEqual(trial["valid"],2)
        self.upload((3,"A",1.1,3),(3,"B",1.1,3))
        self.assertEqual(self.signal()["continuous"],["A"])
        rows = self.s.get_carpet_plot(self.u,self.oid,only_runs=True)["rows"]
        self.assertEqual([r["code"] for r in rows],["A"])

    def test_cpk_and_rate(self):
        self.save("object", pass_min=50)
        self.save("kpc", window_n=5, cpk_min=2.0, batch_severity="RED")
        self.save("area", cpk_min=.01)
        self.save("area_kpc", cpk_min=2.0)
        self.upload(*[(i,p,x,i) for i,x in enumerate([.3,-.3,.3,-.3,.3],1) for p in "AB"])
        a, = self.alerts("LOW_CPK")
        self.assertEqual((a["feature"],a["severity"],a["hits"][0]["threshold"]),("A","RED",2))
        self.upload((6,"A",1.1,6),(6,"B",0,6))
        self.assertFalse(self.alerts("LOW_PASS"))
        self.assertEqual(self.signal()["pass_min"],50)

    def test_invalid_values_scope_and_revision(self):
        for params in (dict(run_length=1),dict(window_n=1.5),dict(drift_enabled=1),dict(pass_min=100),
                       dict(drift_delta=0),dict(purple_pct=90),dict(drift_n=2),dict(cpk_min=float("nan")),
                       dict(run_severity="YELLOW"),dict(unknown=1)):
            with self.assertRaises(AppError):
                self.save("kpc", **params)
        draft = self.draft("area",dict(run_length=3))
        with self.assertRaises(AppError):
            self.s.save_rules(self.u,self.oid,draft)
        with self.assertRaises(AppError):
            self.s.rule_center(self.s.get_user_by_role("sqe"),self.oid)
        with self.assertRaises(AppError):
            self.s.save_rules(self.admin,self.oid,dict(draft,area="Bogus"))
        self.save("area",run_length=2)
        with self.assertRaises(AppError) as stale:
            self.s.save_rules(self.admin,self.oid,draft)
        self.assertEqual(stale.exception.status_code,409)

    def test_v6_migration(self):
        path=self.path.with_name("v6.db")
        with closing(db.get_connection(path)) as old:
            old.execute("PRAGMA foreign_keys=OFF")
            old.executescript(db.SCHEMA_SQL)
            db.seed_database(old)
            db._migrate(old)
            measurement_window.install_index(old)
            db._install_v3(old)
            db._install_v4(old)
            db._install_v5(old)
            old.execute("ALTER TABLE org_objects ADD COLUMN production_line TEXT NOT NULL DEFAULT ''")
            old.execute("UPDATE monitoring SET run_length=8")
            old.execute("PRAGMA user_version=6")
            old.commit()
        with closing(db.init_db(path)) as new:
            conf=Profiles(new,"obj_biw_cmm").resolve()
            self.assertEqual(conf["run_length"],8)
            self.assertFalse(conf["drift_enabled"])
            self.assertFalse(new.execute("PRAGMA foreign_key_check").fetchall())
        with closing(db.get_connection(next(path.parent.glob("v6.db.*.bak")))) as backup:
            self.assertEqual(backup.execute("PRAGMA user_version").fetchone()[0],6)
