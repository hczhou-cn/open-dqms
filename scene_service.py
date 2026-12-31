from __future__ import annotations

import json
import measurement_window as window
from rule_profiles import Profiles
import model_geometry
import engineering as eng
from typing import Any, Dict, Optional
from spc_engine import compute_spc, is_oot, severity_for, tolerance_pct, evaluate_color
from service_core import AppError, atomic, now_str


class SceneService:
    # --- 3D Scene State & Callout (FR-001, FR-003) ---
    def _bulk_records(self, object_id, shift, vins, point_ids=None, scope=None):
        def load():
            return window.records(self.conn, object_id, shift, vins, point_ids, scope)

        if self.analysis_cache is None or point_ids is not None:
            return load()
        return self.analysis_cache.measurements((self._revision(), object_id, shift, window.selection(scope)), vins, load)

    def _load_point_records(self, object_id, point_id, shift, vins, scope=None):
        table, filters = window.source(scope)
        rows = []
        for batch in window.chunks(vins):
            sql = f"""SELECT id,batch_id,vin,remeasure_seq,measure_time,shift,device_code,deviation AS val,
                    actual_val,is_outlier,outlier_reason,is_revoked,is_superseded FROM {table}
                    WHERE object_id=? AND point_id=? AND (?='ALL' OR shift=?)
                    AND vin IN ({window.placeholders(batch)})"""
            rows.extend(dict(row) for row in self.conn.execute(sql, (*filters, object_id, point_id, shift, shift, *batch)))
        return sorted(rows, key=lambda r: (r["measure_time"], r["remeasure_seq"], r["id"]))

    @atomic
    def refresh_sample_index(self, object_id):
        window.refresh_index(self.conn, object_id)

    def _samples(self, oid, shift="ALL", window_n=0, start_time=None, end_time=None, last1_vin=None, device_code="", remeasure_seq=None):
        if window_n < 0:
            raise AppError(422, "样本数不能为负")
        start = self._normalize_time_bound(start_time)
        end = self._normalize_time_bound(end_time, True)
        if start and end and start > end:
            raise AppError(422, "起始时间不能晚于结束时间")
        all_vins = window.samples(self.conn, oid, shift, dict(device_code=device_code, remeasure_seq=remeasure_seq))
        scoped = [
            r
            for r in all_vins
            if (not start or self._normalize_time_bound(r["measure_time"]) >= start)
            and (not end or self._normalize_time_bound(r["measure_time"]) <= end)
        ]
        if last1_vin:
            index = next((i for i, r in enumerate(scoped) if r["vin"] == last1_vin), None)
            if index is None:
                raise AppError(422, "指定 Last 1 不在当前范围，请重新选择")
            scoped = scoped[: index + 1]
        return all_vins, scoped[-window_n:] if window_n else scoped

    def list_object_samples(self, user: Dict[str, Any], object_id: str, **scope) -> Dict[str, Any]:
        """List chronological VIN samples for the Open Measurement Object sample-scope picker."""
        self.check_object_scope(user, object_id)
        vins, _ = self._samples(object_id, **scope)
        options = self.conn.execute(
            "SELECT DISTINCT device_code,remeasure_seq FROM effective_values WHERE object_id=?", (object_id,)
        ).fetchall()
        return {
            "object_id": object_id,
            "devices": sorted({r[0] for r in options if r[0]}),
            "versions": sorted({r[1] for r in options}),
            "total_vins": len(vins),
            "min_time": vins[0]["measure_time"] if vins else "",
            "max_time": vins[-1]["measure_time"] if vins else "",
            "vins": vins,
        }

    def _normalize_time_bound(self, t: Optional[str], is_end: bool = False) -> str:
        s = (t or "").strip().replace("T", " ")
        if not s:
            return ""
        if len(s) == 10:  # YYYY-MM-DD
            return s + (" 23:59:59" if is_end else " 00:00:00")
        if len(s) == 16:  # YYYY-MM-DD HH:MM
            return s + (":59" if is_end else ":00")
        return s

    @atomic
    def export_stamp(self, user, oid, body):
        self.check_perm(user, "view3d", "导出标注视图")
        self.check_object_scope(user, oid)
        if body.get("revision") != self._revision():
            raise AppError(409, "场景已更新，请刷新工作台再导出")
        kind = body.get("kind")
        if kind not in ("PNG", "BRIEF"):
            raise AppError(422, "无效导出格式")
        if kind == "BRIEF":
            self.check_perm(user, "viewAnalytics", "诊断简报")
        query = body.get("scope", {})
        if not isinstance(query, dict):
            raise AppError(422, "无效样本范围")
        filters = {k: query[k] for k in ("shift", "last1_vin", "start_time", "end_time", "device_code", "remeasure_seq") if query.get(k)}
        filters["window_n"] = int(query.get("window_n", 0))
        vins = [r["vin"] for r in self._samples(oid, **filters)[1]]
        if body.get("vin") and body["vin"] not in vins:
            raise AppError(422, "导出 VIN 不在当前样本范围")
        model = self.conn.execute(
            "SELECT version FROM cad_models WHERE object_id=? AND is_active=1", (oid,)
        ).fetchone()
        stamp = f"{user['username']}  {user['emp_no']}  {now_str()}"
        event = dict(
            kind=kind,
            scope=filters,
            vin=body.get("vin"),
            sample_count=len(vins),
            revision=body["revision"],
            model=model[0] if model else None,
            stamp=stamp,
        )
        number = self.write_audit(
            user, "VIEW_EXPORT", "org_objects", oid, f"生成带水印的 {kind} 标注视图", None, event
        )
        return dict(audit_no=number, stamp=stamp)

    def _revision(self):
        return self.conn.execute(
            "SELECT coalesce(max(id),0) FROM audit_logs WHERE action != 'VIEW_EXPORT'"
        ).fetchone()[0]

    @staticmethod
    def _trend_detail(recs, spec, window_n):
        return {
            "excluded_samples": [
                dict(id=r["id"], vin=r["vin"], val=r["val"], time=r["measure_time"], reason=r["outlier_reason"])
                for r in recs
                if r["is_outlier"]
            ],
            "recent_trend": [
                dict(
                    id=r["id"],
                    vin=r["vin"],
                    time=r["measure_time"],
                    shift=r["shift"],
                    val=r["val"],
                    is_oot=is_oot(r["val"], *spec),
                    is_outlier=bool(r["is_outlier"]),
                )
                for r in recs[-max(30, window_n) :]
            ],
        }

    def get_card_details(self, user, object_id, point_ids, shift="ALL", window_n=0, **scope):
        self.check_object_scope(user, object_id)
        if (
            not isinstance(point_ids, list)
            or not 1 <= len(point_ids) <= 100
            or not all(isinstance(p, str) for p in point_ids)
        ):
            raise AppError(422, "一次可查询 1 至 100 个测点")
        points = self.conn.execute(
            f"""SELECT id,upp_tol,low_tol,tol_type FROM measurement_points
                    WHERE object_id=? AND id IN ({window.placeholders(point_ids)})""",
            (object_id, *point_ids),
        ).fetchall()
        if len(points) != len(set(point_ids)):
            raise AppError(404, "目标测点不属于当前对象")
        vins = [v["vin"] for v in self._samples(object_id, shift, window_n, **scope)[1]]
        grouped = window.records(self.conn, object_id, shift, vins, point_ids, scope)
        return {
            "revision": self._revision(),
            "points": {
                pt["id"]: self._trend_detail(
                    grouped.get(pt["id"], []), (pt["upp_tol"], pt["low_tol"], pt["tol_type"]), window_n
                )
                for pt in points
            },
        }

    def get_playback_frame(self, user, object_id, vin, shift="ALL", window_n=0, color_scale_id=None, **scope):
        obj = self.check_object_scope(user, object_id)
        samples = self._samples(object_id, shift, window_n, **scope)[1]
        if not samples:
            raise AppError(422, "当前样本范围为空")
        target = vin or samples[-1]["vin"]
        if not any(v["vin"] == target for v in samples):
            raise AppError(422, "回放 VIN 不在当前样本范围内")
        scale = self.get_color_scale(color_scale_id or obj["default_color_scale_id"])

        # Capability colors depend on the window. Reuse the original Cpk color on the client.
        profiles = Profiles(self.conn, object_id)

        def cell(val, spec, point=None):
            rules = profiles.resolve(point)
            col = evaluate_color(val, spec[0], spec[1], scale, None, spec[2])
            return [
                val,
                col["color"],
                severity_for(val, *spec, rules["warning_pct"], rules["purple_pct"]),
                is_oot(val, *spec),
                tolerance_pct(val, *spec) if val is not None else None,
                col["textColor"],
            ]

        values = {}
        table, filters = window.source(scope)
        for r in self.conn.execute(
            f"""SELECT v.point_id,v.deviation,p.upp_tol,p.low_tol,p.tol_type,p.area,p.kpc_level
            FROM {table} v JOIN measurement_points p ON p.id=v.point_id
            WHERE v.object_id=? AND v.vin=? AND v.is_outlier=0 AND (?='ALL' OR v.shift=?)""",
            (*filters, object_id, target, shift, shift),
        ):
            values[r[0]] = cell(r[1], (r[2], r[3], r[4]), r)
        dims = {}
        if filters:
            for fd in self.conn.execute("SELECT * FROM functional_dimensions WHERE object_id=?", (object_id,)):
                vals = self._fd_readings(fd, shift, {target}, scope)
                if vals:
                    dims[fd["id"]] = cell(vals[0]["val"], (fd["upp_tol"], fd["low_tol"], "BILATERAL"))
        else:
            for r in self.conn.execute(
                """SELECT f.id,v.deviation,f.upp_tol,f.low_tol FROM functional_dimensions f
                JOIN functional_dim_values v ON v.func_dim_id=f.id WHERE f.object_id=? AND v.vin=?
                AND (?='ALL' OR v.shift=?)""",
                (object_id, target, shift, shift),
            ):
                dims[r[0]] = cell(r[1], (r[2], r[3], "BILATERAL"))
        return dict(
            revision=self._revision(), active_vin=target, playback_vin=vin or "", points=values, functional_dims=dims
        )

    def get_scene_state(
        self,
        user: Dict[str, Any],
        object_id: str,
        color_scale_id: Optional[str] = None,
        vin: Optional[str] = None,
        window_n: int = 0,
        shift: str = "ALL",
        sample_mode: str = "latest_n",
        start_time: Optional[str] = None,
        end_time: Optional[str] = None,
        last1_vin: Optional[str] = None,
        compact=False,
        device_code="",
        remeasure_seq=None,
    ) -> Dict[str, Any]:
        scope = dict(device_code=device_code, remeasure_seq=remeasure_seq)
        obj_row = self.check_object_scope(user, object_id)
        cs = self.get_color_scale(color_scale_id or obj_row["default_color_scale_id"])
        pts = self.list_points(user, object_id)
        all_vins, scoped_vins = self._samples(
            object_id, shift, window_n if sample_mode != "date_range" else 0, start_time, end_time, last1_vin, **scope
        )
        eff_last1_vin = last1_vin or ""
        allowed_vins_set = {r["vin"] for r in scoped_vins}
        if vin and vin not in allowed_vins_set:
            raise AppError(422, "回放 VIN 不在当前样本范围内")
        effective_last1 = scoped_vins[-1]["vin"] if scoped_vins else ""
        active_vin = vin or effective_last1

        grouped = self._bulk_records(object_id, shift, allowed_vins_set, scope=scope)
        enriched_pts = []
        profiles = Profiles(self.conn, object_id)
        for pt in pts:
            rules = profiles.resolve(pt)
            recs = grouped.get(pt["id"], [])
            spc = compute_spc(recs, pt["upp_tol"], pt["low_tol"], pt["tol_type"], compact=compact, nelson=False)

            display_val = next((r["val"] for r in recs if r["vin"] == active_vin and not r["is_outlier"]), None)
            spc["last1"] = next((r["val"] for r in recs if r["vin"] == effective_last1 and not r["is_outlier"]), None)
            spec = (pt["upp_tol"], pt["low_tol"], pt["tol_type"])
            col = evaluate_color(display_val, pt["upp_tol"], pt["low_tol"], cs, spc["cpk"], pt["tol_type"])
            entry = dict(
                pt,
                latest_dev=display_val,
                color=col["color"],
                level=severity_for(display_val, *spec, rules["warning_pct"], rules["purple_pct"]),
                is_oot=is_oot(display_val, *spec),
                tol_pct=tolerance_pct(display_val, *spec) if display_val is not None else None,
                spc=spc,
                excluded_count=sum(bool(r["is_outlier"]) for r in recs),
            )
            if not compact:
                entry.update(self._trend_detail(recs, spec, window_n))
            enriched_pts.append(entry)

        fds = self.list_functional_dims(
            user, object_id, cs["id"], allowed_vins_set, active_vin, shift, compact=compact, scope=scope
        )
        active_model = self.conn.execute(
            "SELECT * FROM cad_models WHERE object_id=? AND is_active=1 LIMIT 1", (object_id,)
        ).fetchone()

        transform = (
            self.conn.execute(
                "SELECT center,factor FROM model_geometry WHERE model_id=?", (active_model["id"],)
            ).fetchone()
            if active_model
            else None
        )
        model = eng.model_info(active_model) if active_model else None
        if transform:
            center = json.loads(transform["center"])
            matrix = eng.rotation(model["alignment"]["rotation_deg"])
            offset = model["alignment"]["translation_mm"]
        for p in enriched_pts:
            direction = eng.direction(p)
            p["vector3d"] = direction
            if transform:
                rotated = eng.rotate(matrix, [p["nom_x"], p["nom_y"], p["nom_z"]])
                p["model_xyz"] = [v + t for v, t in zip(rotated, offset)]
                p["pos3d"] = model_geometry.project(p["model_xyz"], center, transform["factor"])
                if direction:
                    p["vector3d"] = eng.rotate(matrix, direction)
        if compact and cs["metric_type"] == "CPK":
            for item in enriched_pts + fds:
                band = evaluate_color(
                    0, item["upp_tol"], item["low_tol"], cs, item["spc"]["cpk"], item.get("tol_type", "BILATERAL")
                )
                item["capability_style"] = [band["color"], band["textColor"]]
        return {
            "object": {
                "id": obj_row["id"],
                "breadcrumb": obj_row["breadcrumb"],
                "name": obj_row["name"],
                "vehicle": obj_row["vehicle"],
                "source_label": obj_row["source_label"],
                "tree_group_name": obj_row["tree_group_name"],
                "mesh_type": obj_row["mesh_type"],
                "default_pinned": json.loads(obj_row["default_pinned_json"]),
            },
            "revision": self._revision(),
            "geometry_source": "GLB" if transform else ("DEMO" if active_model else "NONE"),
            "active_model": model,
            "color_scale": cs,
            "vins": scoped_vins,
            "all_vins_count": len(all_vins),
            "active_vin": active_vin,
            "playback_vin": vin or "",
            "window_n": window_n,
            "shift": shift or "ALL",
            "sample_scope": {
                **scope,
                "mode": sample_mode,
                "window_n": window_n,
                "start_time": start_time or "",
                "end_time": end_time or "",
                "last1_vin": eff_last1_vin,
                "effective_last1": effective_last1,
                "matched_vins": len(scoped_vins),
                "total_vins": len(all_vins),
            },
            "points": enriched_pts,
            "functional_dims": fds,
            "process_events": self._events_for_samples(object_id, scoped_vins),
            "active_baseline": self.get_active_baseline_brief(object_id),
        }
