"""P4-3 controlled comparisons, including a known ECN between engine lots."""
from pathlib import Path
import sys
import tempfile
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import db
from engine_demo import OBJECT, PIN
from service import VDQSService, AppError
from improvement import metrics, compare


class PeriodComparison(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.c = db.init_db(Path(tmp.name) / "periods.db", seed=True)
        self.addCleanup(self.c.close)
        self.s = VDQSService(self.c)
        self.u = self.s.get_user_by_role("dqe")
        self.pid = self.c.execute("SELECT id FROM measurement_points WHERE object_id=? AND point_code=?",
                                  (OBJECT, PIN)).fetchone()[0]

    def run_case(self, params, **scope):
        return self.s.compare_periods(self.u, OBJECT, params, **scope)

    def test_fixed_spec_vs_historical(self):
        original = self.c.total_changes
        args = dict(point_id=self.pid, mode="split", split_at="2026-12-08T00:00")
        now = self.run_case(args)["items"][0]
        self.assertEqual((now["a"]["n"], now["b"]["n"]), (15, 15))
        self.assertTrue(now["small"])
        self.assertAlmostEqual(now["delta"]["cpk"], -1.880143)
        self.assertEqual(now["delta"]["pass_rate"], -20)
        self.assertEqual(now["change"]["old"]["pass_rate"], 100)
        self.assertEqual(now["change"]["new"]["pass_rate"], 80)
        self.assertEqual(len(now["history"]), 2)
        before = self.run_case(dict(args, basis="previous"))["items"][0]
        self.assertEqual(before["b"]["pass_rate"], 100)
        self.assertEqual(before["b"]["mean"], now["b"]["mean"])
        recorded = self.run_case(dict(args, basis="recorded"))["items"][0]
        self.assertEqual(recorded["a"]["cpk"], before["a"]["cpk"])
        self.assertEqual(recorded["b"]["cpk"], now["b"]["cpk"])
        self.assertIsNone(recorded["delta"]["cpk"])
        self.assertEqual(recorded["verdict"], "公差不同")
        self.assertEqual(original, self.c.total_changes)

    def test_independent_ranges_and_boundary(self):
        params = dict(mode="ranges", a_start="2026-12-01", a_end="2026-12-07",
                      b_start="2026-12-08", b_end="2026-12-14")
        data = self.run_case(params, window_n=5, start_time="2030-01-01")
        self.assertEqual([p["count"] for p in data["periods"]], [15, 15])
        self.assertEqual(len(data["items"]), 48)
        for bad in [dict(a_end="2026-12-08"), dict(b_end="2026-12-07"), dict(a_start="2026-02-30"),
                    dict(b_start=""), dict(mode="invalid"), dict(basis="invalid")]:
            with self.assertRaises(AppError):
                self.run_case(dict(params, **bad))
        split = self.run_case(dict(mode="split", split_at=data["periods"][1]["start"]))
        self.assertEqual(data["periods"], split["periods"])

    def test_cohorts_and_filters(self):
        data = self.run_case(dict(mode="shifts", point_id=self.pid), shift="A班")
        self.assertEqual(sum(p["count"] for p in data["periods"]), 30)
        self.assertTrue(all(p["count"] for p in data["periods"]))
        self.assertEqual(self.run_case({}, remeasure_seq=2)["periods"][0]["count"], 0)
        self.assertEqual(self.run_case({}, device_code="OTHER")["periods"][1]["count"], 0)
        partial = self.run_case({}, window_n=5, last1_vin="DEMO-ENG-0016")
        self.assertEqual([p["count"] for p in partial["periods"]], [2, 3])
        self.assertEqual(partial["periods"][1]["end"], "2026-12-08 05:00:00")
        self.assertEqual(len(self.run_case(dict(basis="previous"))["items"]), 1)

    def test_missing_point_and_outlier_do_not_move_split(self):
        self.c.execute("UPDATE measurement_values SET is_outlier=1 WHERE point_id=? AND vin IN "
                       "('DEMO-ENG-0014','DEMO-ENG-0015')", (self.pid,))
        result = self.run_case(dict(point_id=self.pid))["items"][0]
        self.assertEqual(result["excluded"], [2, 0])
        self.assertEqual(result["a"]["n"], 13)
        self.assertEqual(result["series"][1][0]["vin"], "DEMO-ENG-0016")

    def test_mixed_versions_and_one_sided_limits(self):
        mixed = self.run_case(dict(mode="split", split_at="2026-12-10", basis="recorded",
                                   point_id=self.pid))["items"][0]
        self.assertEqual(mixed["verdict"], "混合公差")
        self.assertIsNone(mixed["a"]["cpk"])
        self.assertEqual(mixed["a"]["pass_rate"], 100)
        rows = [dict(val=v) for v in (-2, 0, .5, 1.1)]
        upper = metrics(rows, (1, -1, "UNILATERAL_UPPER"), {}, False)
        lower = metrics(rows, (1, -1, "UNILATERAL_LOWER"), {}, False)
        self.assertEqual(upper["pass_rate"], 75)
        self.assertEqual(lower["pass_rate"], 75)
        self.assertIsNone(compare(upper, lower)["delta"]["cpk"])
        constant = metrics([dict(val=0)] * 5, (1, -1, "UNILATERAL_UPPER"), {}, False)
        self.assertEqual(compare(upper, constant)["verdict"], "无组内波动")
        empty = metrics([], (1, -1, "BILATERAL"), {}, False)
        self.assertIsNone(empty["pass_rate"])
        self.assertEqual(compare(upper, empty)["verdict"], "样本不足")

    def test_access_and_unknown_point(self):
        with self.assertRaises(AppError):
            self.run_case(dict(point_id="pt_biw_01"))
        user = self.s.get_user_by_role("dqe")
        with self.assertRaises(AppError):
            self.s.compare_periods(dict(user, allowed_object_ids=[]), OBJECT, {})
        with self.assertRaises(AppError):
            self.s.compare_periods(dict(user, perms=dict(user["perms"], viewAnalytics=False)), OBJECT, {})
