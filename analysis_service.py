from __future__ import annotations

import measurement_window as window
from rule_profiles import Profiles
from improvement import ImprovementService
from cockpit import CockpitService
from benchmarking import BenchmarkService
from typing import Any, Dict, Optional
from spc_engine import summarize_points, compute_spc, compute_drift_forecast, is_oot, evaluate_color
from service_core import AppError


def abnormal_runs(row, vins, threshold):
    """Maximal consecutive OOT spans in displayed VIN order. Missing/outlier breaks continuity."""
    cells = row["cells"]
    spans = []
    start = None
    for i in range(len(vins) + 1):
        c = cells.get(vins[i]["vin"]) if i < len(vins) else None
        if c and not c["is_outlier"] and is_oot(c["val"], row["upp_tol"], row["low_tol"],
                                                 row.get("tol_type", "BILATERAL")):
            if start is None:
                start = i
        elif start is not None:
            if i - start >= threshold:
                spans.append([start, i - 1])
            start = None
    return spans


class AnalysisService(ImprovementService, CockpitService, BenchmarkService):
    # --- Carpet Plot / 6-Pack / Batch SPC (FR-006, FR-007, FR-008) ---
    def get_carpet_plot(
        self,
        user: Dict[str, Any],
        object_id: str,
        color_scale_id: Optional[str] = None,
        area: str = "ALL",
        only_oot: bool = False,
        limit_vins: int = 30,
        shift="ALL",
        compact=False,
        kpc_level="ALL",
        only_runs=False,
        include_fd=True,
        **scope,
    ) -> Dict[str, Any]:
        obj_row = self.check_object_scope(user, object_id)
        cs = self.get_color_scale(color_scale_id or obj_row["default_color_scale_id"])

        _, samples = self._samples(object_id, shift, limit_vins, **scope)
        vins = [dict(v, mtime=v["measure_time"]) for v in samples]
        vin_set = {v["vin"] for v in vins}

        pts = self.list_points(user, object_id)
        fds = self.list_functional_dims(
            user, object_id, cs["id"], vin_set, shift=shift, compact=True, include_values=True, scope=scope
        ) if include_fd else []
        areas = sorted({p["area"] for p in pts + fds})
        levels = sorted({p["kpc_level"].upper() for p in pts + fds})
        profiles = Profiles(self.conn, object_id)
        threshold = profiles.resolve()["run_length"]

        def matches(p):
            return (area == "ALL" or p["area"] == area) and (
                kpc_level == "ALL" or p["kpc_level"].upper() == kpc_level.upper()
            )

        selected = [p["id"] for p in pts if matches(p)] if area != "ALL" or kpc_level != "ALL" else None
        grouped = self._bulk_records(
            object_id, shift, vin_set, selected if selected is None or len(selected) <= 500 else None, scope=scope
        )
        rows_out = []

        for pt in pts:
            if not matches(pt):
                continue
            recs = grouped.get(pt["id"], [])
            spc = compute_spc(recs, pt["upp_tol"], pt["low_tol"], pt["tol_type"], compact=True, nelson=False)
            by_vin = {}
            has_oot = False
            for r in recs:
                col = evaluate_color(r["val"], pt["upp_tol"], pt["low_tol"], cs, spc["cpk"], pt["tol_type"])
                if not r["is_outlier"] and is_oot(r["val"], pt["upp_tol"], pt["low_tol"], pt["tol_type"]):
                    has_oot = True
                by_vin[r["vin"]] = {
                    "id": r["id"], "val": r["val"], "seq": r["remeasure_seq"],
                    "device_code": r["device_code"],
                    "is_outlier": bool(r["is_outlier"]), "outlier_reason": r["outlier_reason"],
                    "color": col["color"], "text_color": col["textColor"], "label": col["label"],
                }
            if only_oot and not has_oot:
                continue
            rows_out.append(
                {
                    "tol_type": pt["tol_type"],
                    "type": "point",
                    "id": pt["id"],
                    "code": pt["point_code"],
                    "kpc_level": pt["kpc_level"].upper(),
                    "area": pt["area"],
                    "upp_tol": pt["upp_tol"],
                    "low_tol": pt["low_tol"],
                    "cpk": spc["cpk"],
                    "pass_rate": spc["pass_rate"],
                    "mean": spc["mean"],
                    "cells": by_vin,
                }
            )

        # Append custom functional dimensions
        for fd in fds:
            if not matches(fd):
                continue
            fvals = fd["values"]
            by_vin = {}
            has_oot = False
            for fv in fvals:
                if fv["vin"] not in vin_set:
                    continue
                col = evaluate_color(fv["val"], fd["upp_tol"], fd["low_tol"], cs, fd["spc"]["cpk"])
                if fv["val"] > fd["upp_tol"] or fv["val"] < fd["low_tol"]:
                    has_oot = True
                by_vin[fv["vin"]] = {
                    "val": fv["val"],
                    "is_outlier": False,
                    "outlier_reason": "",
                    "color": col["color"],
                    "text_color": col["textColor"],
                    "label": col["label"],
                }
            if only_oot and not has_oot:
                continue
            rows_out.append({
                "kpc_level": fd["kpc_level"].upper(),
                "type": "fd", "id": fd["id"], "code": "[FD] " + fd["func_code"], "area": fd["area"],
                "upp_tol": fd["upp_tol"], "low_tol": fd["low_tol"],
                "cpk": fd["spc"]["cpk"], "pass_rate": fd["spc"]["pass_rate"], "mean": fd["spc"]["mean"],
                "cells": by_vin,
            })

        for row in rows_out:
            row["run_length"] = profiles.resolve(row)["run_length"] if row["type"] == "point" else threshold
            row["runs"] = abnormal_runs(row, vins, row["run_length"])
        lengths = sorted({row["run_length"] for row in rows_out})
        if only_runs:
            rows_out = [row for row in rows_out if row["runs"]]
        extra = dict(kpc_levels=levels, run_lengths=lengths, run_length=threshold, run_rows=sum(bool(r["runs"]) for r in rows_out),
                     run_count=sum(len(r["runs"]) for r in rows_out))
        # Compute per-VIN pass rate footer
        vin_pass_rates = {}
        for v in vins:
            ok, tot = 0, 0
            for r in rows_out:
                c = r["cells"].get(v["vin"])
                if c and not c["is_outlier"]:
                    tot += 1
                    if not is_oot(c["val"], r["upp_tol"], r["low_tol"], r.get("tol_type", "BILATERAL")):
                        ok += 1
            vin_pass_rates[v["vin"]] = round((ok / tot) * 100.0, 1) if tot else None

        process_events = self._events_for_samples(object_id, samples)
        if compact:
            # Store each distinct style once. Null cells represent missing readings.
            palette, sources = {}, {}
            for row in rows_out:
                packed = []
                for v in vins:
                    c = row["cells"].get(v["vin"])
                    if not c:
                        packed.append(None)
                        continue
                    key = (c["color"], c["text_color"], c["label"])
                    cell = [c["val"], palette.setdefault(key, len(palette)), int(c["is_outlier"])]
                    if row["type"] == "point":
                        source = (c["device_code"], c["seq"])
                        cell.append(sources.setdefault(source, len(sources)))
                        if c["is_outlier"]:
                            cell.append(c["outlier_reason"])
                    packed.append(cell)
                row["cells"] = packed
            return dict(**extra, palette=list(palette), sources=list(sources), areas=areas, vins=vins,
                        rows=rows_out, vin_pass_rates=vin_pass_rates, process_events=process_events)
        return {
            **extra, "color_scale": cs, "areas": areas, "vins": vins, "rows": rows_out,
            "vin_pass_rates": vin_pass_rates, "process_events": process_events
        }

    def get_six_pack(
        self,
        user: Dict[str, Any],
        target_type: str,
        target_id: str,
        window_n: int = 0,
        shift: str = "ALL",
        split_idx: int = 0,
        **scope,
    ) -> Dict[str, Any]:
        if target_type == "fd":
            fd = self.conn.execute("SELECT * FROM functional_dimensions WHERE id = ?", (target_id,)).fetchone()
            if not fd:
                raise AppError(404, "功能尺寸不存在")
            self.check_object_scope(user, fd["object_id"])
            upp, low, tol_type = fd["upp_tol"], fd["low_tol"], "BILATERAL"
            meta = {"id": fd["id"], "code": fd["func_code"], "desc": fd["name"], "area": fd["area"],
                    "upp_tol": upp, "low_tol": low, "tol_type": tol_type}
            obj_id = fd["object_id"]
        else:
            pt = self.conn.execute("SELECT * FROM measurement_points WHERE id = ?", (target_id,)).fetchone()
            if not pt:
                raise AppError(404, "测点不存在")
            self.check_object_scope(user, pt["object_id"])
            upp, low, tol_type = pt["upp_tol"], pt["low_tol"], pt["tol_type"]
            meta = {"id": pt["id"], "code": pt["point_code"], "desc": pt["feature_desc"], "area": pt["area"],
                    "upp_tol": upp, "low_tol": low, "tol_type": tol_type}
            obj_id = pt["object_id"]

        _, samples = self._samples(obj_id, shift, window_n, **scope)
        vins = {r["vin"] for r in samples}
        if target_type == "fd":
            recs = self._fd_readings(fd, shift, vins, scope)
        else:
            recs = self._load_point_records(obj_id, target_id, shift, vins, scope)
        recs = [dict(r, is_oot=is_oot(r["val"], upp, low, tol_type)) for r in recs if r["vin"] in vins]
        spc = compute_spc(recs, upp, low, tol_type)

        # Before vs After dual-period comparison
        valid_recs = [r for r in recs if not r["is_outlier"]]
        n_valid = len(valid_recs)
        eff_split = split_idx if (2 <= split_idx <= n_valid - 2) else (n_valid // 2)
        before_after = None
        if n_valid >= 4 and 2 <= eff_split <= n_valid - 2:
            b_recs = valid_recs[:eff_split]
            a_recs = valid_recs[eff_split:]
            b_spc = compute_spc(b_recs, upp, low, tol_type)
            a_spc = compute_spc(a_recs, upp, low, tol_type)
            before_after = {
                "split_idx": eff_split,
                "split_vin": a_recs[0]["vin"],
                "before_n": b_spc["n"],
                "after_n": a_spc["n"],
                "before_vals": [r["val"] for r in b_recs],
                "after_vals": [r["val"] for r in a_recs],
                "before_spc": b_spc,
                "after_spc": a_spc,
                "delta_mean": round(a_spc["mean"] - b_spc["mean"], 4),
                "delta_6s": round(a_spc["six_sigma"] - b_spc["six_sigma"], 4),
                "delta_cpk": round(a_spc["cpk"] - b_spc["cpk"], 3) if (a_spc["cpk"] is not None and b_spc["cpk"] is not None) else None,
                "delta_pass": round(a_spc["pass_rate"] - b_spc["pass_rate"], 2),
            }

        tolerance_changes = []
        if target_type == "point":
            trows = self.conn.execute(
                """SELECT id, effective_at, upp_tol, low_tol, tol_type, reason, operator
                   FROM tolerance_versions WHERE point_id = ?
                   ORDER BY effective_at ASC, id ASC""",
                (target_id,),
            ).fetchall()
            prev = None
            for tr in trows:
                if prev is not None and tr["effective_at"]:
                    tolerance_changes.append({
                        "id": tr["id"],
                        "effective_at": tr["effective_at"],
                        "prev_low_tol": prev["low_tol"],
                        "prev_upp_tol": prev["upp_tol"],
                        "prev_tol_type": prev["tol_type"],
                        "low_tol": tr["low_tol"],
                        "upp_tol": tr["upp_tol"],
                        "tol_type": tr["tol_type"],
                        "reason": tr["reason"],
                        "operator": tr["operator"],
                    })
                prev = tr

        process_events = self._events_for_samples(obj_id, samples)
        drift_forecast = compute_drift_forecast(recs, upp, low, tol_type, horizon=6)
        return {
            "target_type": target_type,
            "object_id": obj_id,
            "sample_vins": [v["vin"] for v in samples],
            "meta": meta,
            "records": recs,
            "spc": spc,
            "tolerance_changes": tolerance_changes,
            "process_events": process_events,
            "drift_forecast": drift_forecast,
            "before_after": before_after,
            "window_n": window_n,
            "shift": shift or "ALL",
        }

    def get_batch_spc(
        self, user: Dict[str, Any], object_id: str, shift: str = "ALL", window_n: int = 0, compact=False, **scope
    ) -> Dict[str, Any]:
        self.check_object_scope(user, object_id)
        pts = self.list_points(user, object_id)
        _, samples = self._samples(object_id, shift, window_n, **scope)
        vins = {r["vin"] for r in samples}
        grouped = self._bulk_records(object_id, shift, vins, scope=scope)
        items = []
        for pt in pts:
            recs = [r for r in grouped.get(pt["id"], []) if not r["is_outlier"]]
            spc = compute_spc(recs, pt["upp_tol"], pt["low_tol"], pt["tol_type"], compact=compact)
            half = len(recs) // 2
            spc_prev = (
                compute_spc(recs[:half], pt["upp_tol"], pt["low_tol"], pt["tol_type"], compact=True, nelson=False)
                if half >= 2
                else None
            )
            spc_curr = (
                compute_spc(recs[half:], pt["upp_tol"], pt["low_tol"], pt["tol_type"], compact=True, nelson=False)
                if half >= 2
                else None
            )
            delta_cpk = None
            delta_mean = None
            if spc_prev and spc_curr:
                delta_mean = round(spc_curr["mean"] - spc_prev["mean"], 4)
                if spc_prev["cpk"] is not None and spc_curr["cpk"] is not None:
                    delta_cpk = round(spc_curr["cpk"] - spc_prev["cpk"], 3)
            items.append(
                {
                    "point_id": pt["id"],
                    "point_code": pt["point_code"],
                    "feature_desc": pt["feature_desc"],
                    "area": pt["area"],
                    "axis": pt["axis"],
                    "kpc_level": pt["kpc_level"],
                    "upp_tol": pt["upp_tol"],
                    "low_tol": pt["low_tol"],
                    "tol_type": pt["tol_type"],
                    "spc": spc,
                    "delta_cpk": delta_cpk,
                    "delta_mean": delta_mean,
                }
            )

        items.sort(key=lambda x: x["spc"]["cpk"] if x["spc"]["cpk"] is not None else float("inf"))
        return {
            "summary": summarize_points(items),
            "items": items,
            "sample_vins": [v["vin"] for v in samples],
        }
