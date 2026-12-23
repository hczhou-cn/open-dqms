"""Device/version isolation and carpet-plot runs on synthetic measurement data."""
import sys
import tempfile
from pathlib import Path
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import db
from analysis_cache import AnalysisCache
from analysis_service import abnormal_runs
from service import VDQSService, AppError


class UnifiedScope(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.c = db.init_db(Path(tmp.name) / "scope.db", seed=True)
        self.addCleanup(self.c.close)
        self.s = VDQSService(self.c)
        self.u = self.s.get_user_by_role("dqe")
        self.oid = self.s.create_object(self.u, dict(name="P4-2"))["id"]
        for code, level in (("A", "CC"), ("B", "SC")):
            self.s.create_point(self.u, self.oid, dict(id=code, point_code=code, area="Roof", kpc_level=level,
                                                      upp_tol=1, low_tol=-1))
        self.upload("CMM-A", [(i, code, val) for i in range(1, 6) for code, val in
                              (("A", 1.2 if i < 5 else 0), ("B", 0.2))])
        self.s.analysis_cache = AnalysisCache()

    def upload(self, device, rows, resolution="remeasure_seq2"):
        text = "vin,point_code,deviation,measure_time,shift,device_code\n" + "\n".join(
            f"V{i},{code},{val},2027-01-{i:02} {'08' if device == 'CMM-A' else 20}:00:00,"
            f"{'A班' if device == 'CMM-A' else 'B班'},{device}" for i, code, val in rows
        )
        result = self.s.upload_measurements(self.u, self.oid, "p42.csv", text, "STANDARD_CSV")
        bid = result["batch_id"]
        if result["status"] == "Quarantine":
            items = self.c.execute("SELECT id FROM quarantine_items WHERE batch_id=?", (bid,))
            self.s.resolve_quarantine_batch(self.u, bid, [dict(id=r[0], resolution=resolution) for r in items])
        return bid

    def test_vision_first_and_repeat_demo(self):
        s, u, o = self.s, self.u, "obj_biw_vision"
        options = s.list_object_samples(u, o)
        self.assertEqual(options["versions"], [1, 2])
        self.assertEqual(options["devices"], ["VISION-LINE-01", "VISION-LINE-02"])
        first = s.get_carpet_plot(u, o, device_code="VISION-LINE-01", only_runs=True, compact=True)
        self.assertEqual(first["rows"][0]["code"], "4105M_RRL_Z")
        self.assertEqual(first["rows"][0]["runs"], [[0, 2]])
        self.assertEqual(first["sources"][first["rows"][0]["cells"][0][3]], ("VISION-LINE-01", 1))
        self.assertEqual(len(s.get_scene_state(u, o)["vins"]), 30)
        repeat = s.get_six_pack(u, "point", "pt_vis_03", remeasure_seq=2)
        self.assertEqual(repeat["spc"]["n"], 3)
        self.assertTrue(all(not r["is_oot"] for r in repeat["records"]))

    def test_runs_filters_and_footer(self):
        s, u, o = self.s, self.u, self.oid
        d = s.get_carpet_plot(u, o, kpc_level="CC", only_runs=True, compact=True)
        self.assertEqual((d["run_length"], d["run_rows"], d["run_count"]), (3, 1, 1))
        self.assertEqual(d["rows"][0]["runs"], [[0, 3]])
        self.assertEqual(d["vin_pass_rates"]["V1"], 0)
        self.assertFalse(s.get_carpet_plot(u, o, kpc_level="SC", only_runs=True)["rows"])
        self.assertFalse(s.get_carpet_plot(u, o, limit_vins=3, only_runs=True)["rows"])
        self.assertEqual(s.get_carpet_plot(u, o, last1_vin="V3")["rows"][0]["runs"], [[0, 2]])
        self.assertEqual(s.get_carpet_plot(u, o, include_fd=False)["vin_pass_rates"]["V1"], 50)

    def test_versions_across_views_and_cache(self):
        s, u, o = self.s, self.u, self.oid
        self.upload("CMM-B", [(2, "A", -.3), (3, "A", .4)])
        meta = s.list_object_samples(u, o)
        self.assertEqual(meta["devices"], ["CMM-A", "CMM-B"])
        self.assertEqual(meta["versions"], [1, 2])
        for scope, n, val in [({}, 5, -.3), (dict(remeasure_seq="1"), 5, 1.2),
                              (dict(device_code="CMM-A"), 5, 1.2), (dict(remeasure_seq=2), 2, -.3),
                              (dict(device_code="CMM-B"), 2, -.3), ({}, 5, -.3)]:
            scene = s.get_scene_state(u, o, vin="V2", compact=True, **scope)
            self.assertEqual(len(scene["vins"]), n)
            self.assertEqual(scene["points"][0]["latest_dev"], val)
            self.assertEqual(s.get_playback_frame(u, o, "V2", **scope)["points"]["A"][0], val)
            self.assertEqual(s.get_carpet_plot(u, o, **scope)["rows"][0]["cells"]["V2"]["val"], val)
            six = s.get_six_pack(u, "point", "A", **scope)
            self.assertEqual(next(r["val"] for r in six["records"] if r["vin"] == "V2"), val)
            self.assertEqual(next(r for r in s.get_batch_spc(u, o, **scope)["items"]
                                  if r["point_id"] == "A")["spc"]["n"], n)
            trend = s.get_card_details(u, o, ["A"], **scope)["points"]["A"]["recent_trend"]
            self.assertEqual(next(r["val"] for r in trend if r["vin"] == "V2"), val)
        self.assertFalse(s.get_six_pack(u, "point", "B", remeasure_seq=2)["records"])
        self.assertFalse(s.list_object_samples(u, o, device_code="CMM-B", shift="A班")["vins"])
        self.assertFalse(s.get_carpet_plot(u, o, device_code="CMM-B", remeasure_seq=1)["vins"])
        with self.assertRaises(AppError):
            s.get_scene_state(u, o, last1_vin="V1", remeasure_seq=2)
        for bad in ("0", "-2", "1.5", "x"):
            with self.assertRaises(AppError):
                s.get_carpet_plot(u, o, remeasure_seq=bad)

    def test_fd_recomputed_without_changing_current(self):
        s, u, o = self.s, self.u, self.oid
        s.create_functional_dim(u, dict(object_id=o, func_code="F", name="A-B", formula_expr="{A}-{B}",
                                        calc_type="CUSTOM", kpc_level="CC", upp_tol=2, low_tol=-2))
        self.upload("CMM-B", [(2, "A", .4), (2, "B", .3), (3, "A", .5)])
        fid = s.list_functional_dims(u, o)[0]["id"]
        for seq, n, val in [(2, 1, .1), (1, 5, 1.), (None, 4, .1)]:
            scope = dict(remeasure_seq=seq)
            records = s.get_six_pack(u, "fd", fid, **scope)["records"]
            self.assertEqual(len(records), n)
            self.assertAlmostEqual(s.get_playback_frame(u, o, "V2", **scope)["functional_dims"][fid][0], val)
            plot = s.get_carpet_plot(u, o, **scope)
            self.assertAlmostEqual(plot["rows"][-1]["cells"]["V2"]["val"], val)
            self.assertEqual(len(s.get_carpet_plot(u, o, include_fd=False, **scope)["rows"]), 2)

    def test_superseded_and_revoked(self):
        s, u, o = self.s, self.u, self.oid
        bid = self.upload("CMM-B", [(2, "A", .3)], "supersede")
        self.assertNotIn("V2", s.get_carpet_plot(u, o, device_code="CMM-A")["rows"][0]["cells"])
        s.rollback_batch(u, bid, "test")
        self.assertFalse(s.list_object_samples(u, o, device_code="CMM-B")["vins"])
        self.assertEqual(s.get_carpet_plot(u, o, device_code="CMM-A")["rows"][0]["cells"]["V2"]["val"], 1.2)

    def test_runs_break_at_outliers_gaps_and_one_sided_pass(self):
        vins = [dict(vin=i) for i in range(12)]
        cells = {i: dict(val=2, is_outlier=i == 3) for i in range(12) if i != 6}
        cells[8]["val"] = -2
        row = dict(cells=cells, upp_tol=1, low_tol=-1, tol_type="UNILATERAL_UPPER")
        self.assertEqual(abnormal_runs(row, vins, 3), [[0, 2], [9, 11]])
