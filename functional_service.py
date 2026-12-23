from __future__ import annotations

import math
import json
import re
import sqlite3
import uuid
import measurement_window as window
from typing import Any, Dict, List, Tuple
from spc_engine import compute_spc, is_oot, evaluate_color, safe_evaluate_formula
from service_core import AppError, atomic, now_str


class FunctionalService:
    # --- Custom Functional Dimensions (FR-009) ---
    @atomic
    def _recompute_all_func_dims_if_empty(self) -> None:
        cnt = self.conn.execute("SELECT COUNT(*) AS c FROM functional_dim_values").fetchone()["c"]
        if cnt == 0:
            for row in self.conn.execute("SELECT id FROM functional_dimensions").fetchall():
                self._recompute_single_func_dim(row["id"])

    def _refresh_batch(self, oid, batch_id):
        changed = self.conn.execute("SELECT point_id,vin FROM measurement_values WHERE batch_id=?", (batch_id,))
        previous = [r["vin"] for r in window.samples(self.conn, oid, "ALL")]
        return self._refresh_measurements(oid, changed), previous

    def _refresh_measurements(self, oid, changes):
        # Reverse dependencies avoid recomputing formulas unrelated to the edited point.
        dependents = {}
        for row in self.conn.execute(
            "SELECT id,source_point_ids_json FROM functional_dimensions WHERE object_id=?", (oid,)
        ):
            for pid in json.loads(row["source_point_ids_json"]):
                dependents.setdefault(pid, []).append(row["id"])
        dirty = {}
        affected = set()
        for pid, vin in changes:
            affected.add(vin)
            for fd_id in dependents.get(pid, ()):
                dirty.setdefault(fd_id, set()).add(vin)
        window.refresh_index(self.conn, oid, affected)
        for fd_id, vins in dirty.items():
            self._recompute_single_func_dim(fd_id, vins)
        return affected

    def _formula_samples(self, oid, ids, vins=None, scope=None):
        table, filters = window.source(scope)
        if vins is None:
            vins = [r["vin"] for r in window.samples(self.conn, oid, "ALL")]
        samples = {vin: {"vals": {}, "runs": set(), "time": "", "shift": "", "xyz": {}} for vin in vins}
        for batch in window.chunks(samples):
            sql = f"""SELECT v.vin,v.point_id,v.shift,v.measure_time,v.batch_id,v.remeasure_seq,v.deviation,
                    s.frame,s.x,s.y,s.z FROM {table} v LEFT JOIN spatial_samples s
                    ON s.batch_id=v.batch_id AND s.source_line=v.source_line
                    WHERE v.object_id=? AND v.is_outlier=0
                    AND v.point_id IN ({window.placeholders(ids)}) AND v.vin IN ({window.placeholders(batch)})
                    ORDER BY v.measure_time,v.id"""
            for r in self.conn.execute(sql, (*filters, oid, *ids, *batch)):
                info = samples[r["vin"]]
                info["vals"][r["point_id"]] = r["deviation"]
                if r["frame"]:
                    info["xyz"][r["point_id"]] = (r["frame"], (r["x"], r["y"], r["z"]))
                info["runs"].add((r["batch_id"], r["remeasure_seq"], r["shift"]))
                info.update(time=r["measure_time"], shift=r["shift"])
        for info in samples.values():
            info["complete"] = len(info["runs"]) == 1 and len(info["vals"]) == len(ids)
        return samples

    @staticmethod
    def _spatial(info, ids, kind, nominal):
        points = [info["xyz"][pid] for pid in ids]
        if len({p[0] for p in points}) != 1:
            raise ValueError("坐标系不一致")
        d = math.dist(points[0][1], points[1][1])
        reference = nominal if kind == "XYZ_DISTANCE" else math.dist(points[2][1], points[3][1])
        return round(d - reference, 4)

    def _recompute_single_func_dim(self, fd_id: str, vins=None) -> Tuple[int, int]:
        fd = self.conn.execute("SELECT * FROM functional_dimensions WHERE id = ?", (fd_id,)).fetchone()
        if not fd:
            return 0, 0
        if vins is None:
            self.conn.execute("DELETE FROM functional_dim_values WHERE func_dim_id=?", (fd_id,))
        else:
            self.conn.executemany(
                "DELETE FROM functional_dim_values WHERE func_dim_id=? AND vin=?", ((fd_id, v) for v in vins)
            )
        vals = self._calculated_values(fd, vins)
        self.conn.executemany(
            """INSERT INTO functional_dim_values (func_dim_id, object_id, vin, measure_time, shift, deviation)
               VALUES (?, ?, ?, ?, ?, ?)""",
            ((fd_id, fd["object_id"], r["vin"], r["measure_time"], r["shift"], r["val"]) for r in vals),
        )
        total = len(vins) if vins is not None else len(window.samples(self.conn, fd["object_id"], "ALL"))
        return len(vals), total - len(vals)

    def _fd_readings(self, fd, shift, vins, scope):
        if not any(window.selection(scope)):
            return window.fd_records(self.conn, fd["id"], shift, vins)
        # Reconstruct only complete source runs, without overwriting the current materialized series.
        vals = self._calculated_values(fd, vins, scope)
        return [v for v in vals if shift == "ALL" or v["shift"] == shift]

    def _calculated_values(self, fd, vins, scope=None):
        result = []
        src_ids = json.loads(fd["source_point_ids_json"])
        pts = {
            r["id"]: r["point_code"]
            for r in self.conn.execute("SELECT id, point_code FROM measurement_points WHERE object_id=?", (fd["object_id"],)).fetchall()
        }
        samples = self._formula_samples(fd["object_id"], src_ids, vins, scope)
        for v, info in samples.items():
            if not info["complete"]:
                continue
            var_map = {pts[pid]: info["vals"][pid] for pid in src_ids}
            try:
                if fd["calc_type"] in ("XYZ_DISTANCE", "XYZ_DIAGONAL"):
                    val = self._spatial(info, src_ids, fd["calc_type"], fd["nominal"])
                else:
                    val = safe_evaluate_formula(fd["formula_expr"], var_map)
            except (ValueError, KeyError):
                continue
            result.append(dict(id=None, vin=v, measure_time=info["time"], shift=info["shift"], val=val,
                               is_outlier=0, is_revoked=0, is_superseded=0, outlier_reason=""))
        return sorted(result, key=lambda r: (r["measure_time"], r["vin"]))


    @atomic
    def recompute_object_func_dims(self, object_id: str) -> None:
        for r in self.conn.execute("SELECT id FROM functional_dimensions WHERE object_id = ?", (object_id,)).fetchall():
            self._recompute_single_func_dim(r["id"])

    def list_functional_dims(
        self,
        user,
        object_id=None,
        color_scale_id=None,
        vin_set=None,
        active_vin=None,
        shift="ALL",
        compact=False,
        include_values=False,
        metadata_only=False,
        scope=None,
    ) -> List[Dict[str, Any]]:
        allowed = user["allowed_object_ids"]
        if object_id:
            self.check_object_scope(user, object_id)
            target_objs = [object_id]
        else:
            target_objs = allowed
        if not target_objs:
            return []
        ph = ",".join("?" for _ in target_objs)
        if metadata_only:
            return [
                dict(r)
                for r in self.conn.execute(
                    f"SELECT id,func_code,name FROM functional_dimensions WHERE object_id IN ({ph}) ORDER BY created_at DESC,id",
                    target_objs,
                )
            ]
        cs = self.get_color_scale(color_scale_id)
        rows = self.conn.execute(
            f"SELECT * FROM functional_dimensions WHERE object_id IN ({ph}) ORDER BY created_at DESC, id", target_objs
        ).fetchall()
        out = []
        for r in rows:
            vals = self._fd_readings(r, shift, vin_set, scope)
            spc = compute_spc(vals, r["upp_tol"], r["low_tol"], compact=compact, nelson=False)
            if active_vin is not None:
                spc["last1"] = next((x["val"] for x in vals if x["vin"] == active_vin), None)
            col = evaluate_color(spc["last1"], r["upp_tol"], r["low_tol"], cs, spc["cpk"])
            out.append(
                {
                    "id": r["id"],
                    "object_id": r["object_id"],
                    "func_code": r["func_code"],
                    **({"values": vals} if include_values else {}),
                    "name": r["name"],
                    "area": r["area"],
                    "kpc_level": r["kpc_level"],
                    "calc_type": r["calc_type"],
                    "nominal": r["nominal"],
                    "formula_expr": r["formula_expr"],
                    "source_point_ids": json.loads(r["source_point_ids_json"]),
                    "upp_tol": r["upp_tol"],
                    "low_tol": r["low_tol"],
                    "latest_dev": spc["last1"],
                    "is_oot": is_oot(spc["last1"], r["upp_tol"], r["low_tol"]),
                    "color": col["color"],
                    "text_color": col["textColor"],
                    "spc": spc,
                    "recent_trend": [{"vin": v["vin"], "time": v["measure_time"], "val": v["val"]} for v in vals][
                        -25:
                    ],
                }
            )
        return out

    def preview_formula(
        self, user: Dict[str, Any], object_id: str, formula_expr: str, calc_type="CUSTOM", nominal=0, **scope
    ) -> Dict[str, Any]:
        self.check_object_scope(user, object_id)
        pts = self.conn.execute("SELECT id, point_code FROM measurement_points WHERE object_id=?", (object_id,)).fetchall()
        codes = {m.strip() for m in re.findall(r"\{([^}]+)\}", formula_expr)}
        ids = {p["id"]: p["point_code"] for p in pts if p["point_code"] in codes}
        if not codes or len(ids) != len(codes):
            raise AppError(422, "RULE-015 公式缺少有效测点")
        allowed_vins = {r["vin"] for r in self._samples(object_id, **scope)[1]}
        samples = self._formula_samples(object_id, ids, allowed_vins, scope)
        if calc_type in ("XYZ_DISTANCE", "XYZ_DIAGONAL"):
            refs = re.findall(r"\{([^{}]+)\}", formula_expr)
            pair = calc_type == "XYZ_DISTANCE"
            if len(refs) != (2 if pair else 4) or len(set(refs)) != len(refs) or set(refs) != codes:
                raise AppError(422, "空间公式须使用不同的有效测点")
            if pair and (not math.isfinite(float(nominal)) or not 0 < float(nominal) < 1e9):
                raise AppError(422, "请输入有效的名义距离 mm")

            def distance(i):
                return "D3({" + refs[i] + "},{" + refs[i + 1] + "})"

            canonical = distance(0) + " - " + ("Nominal" if pair else distance(2))
            if formula_expr != canonical:
                raise AppError(422, "请使用空间公式模板")
            lookup = {code: pid for pid, code in ids.items()}
            ordered = [lookup[code] for code in refs]
            for vin in sorted(samples, key=lambda v: (samples[v]["time"], v), reverse=True):
                info = samples[vin]
                if not info["complete"]:
                    continue
                try:
                    val = self._spatial(info, ordered, calc_type, float(nominal))
                except (KeyError, ValueError):
                    continue
                return dict(
                    valid=True, sample_vin=vin, preview_value=val, coordinate_system=info["xyz"][ordered[0]][0]
                )
            raise AppError(422, "当前窗口缺少同一测量批次、同一坐标系的完整实测 XYZ，无法计算空间尺寸")
        latest_vin = max(
            (v for v in samples if samples[v]["complete"] and v in allowed_vins),
            key=lambda v: (samples[v]["time"], v),
            default=None,
        )
        if latest_vin is None:
            raise AppError(422, "找不到同一 VIN、批次及复测版本的完整有效样本")
        var_map = {code: samples[latest_vin]["vals"][pid] for pid, code in ids.items()}
        try:
            val = safe_evaluate_formula(formula_expr, var_map)
        except (ValueError, KeyError) as exc:
            raise AppError(422, f"RULE-015 公式校验拦截: {exc}")
        return {"valid": True, "sample_vin": latest_vin, "preview_value": val}

    @atomic
    def create_functional_dim(self, user: Dict[str, Any], payload: Dict[str, Any], **scope) -> Dict[str, Any]:
        self.check_perm(user, "editFuncDim", "新建自定义功能尺寸")
        object_id = payload.get("object_id", "")
        self.check_object_scope(user, object_id)
        code = (payload.get("func_code") or "").strip()
        name = (payload.get("name") or "").strip()
        expr = (payload.get("formula_expr") or "").strip()
        upp = float(payload.get("upp_tol", 0.8))
        low = float(payload.get("low_tol", -0.8))
        if not code or not name or not expr:
            raise AppError(422, "编码、名称与公式表达式均为必填")
        if not all(map(math.isfinite, (upp, low))) or upp <= low:
            raise AppError(422, "上公差必须严格大于下公差")

        # Validate AST safety & resolve referenced points
        kind = payload.get("calc_type", "CUSTOM")
        nominal = float(payload.get("nominal", 0)) if kind == "XYZ_DISTANCE" else 0
        self.preview_formula(user, object_id, expr, calc_type=kind, nominal=nominal, **scope)
        pts = {r["point_code"]: r for r in self.conn.execute("SELECT * FROM measurement_points WHERE object_id=?", (object_id,)).fetchall()}
        ref_ids: List[str] = []
        for match in re.finditer(r"\{([^}]+)\}", expr):
            pcode = match.group(1).strip()
            if pcode == code:
                raise AppError(422, "RULE-015: 禁止功能尺寸循环引用自身")
            if pcode not in pts:
                raise AppError(422, f"公式引用了当前测量对象不存在的测点: {pcode}")
            pid = pts[pcode]["id"]
            if pid not in ref_ids:
                ref_ids.append(pid)
        if not ref_ids:
            raise AppError(422, "公式至少需引用 1 个测点变量 {测点编码}")

        fd_id = f"fd_{uuid.uuid4().hex[:8]}"
        first_area = pts[next(iter(re.findall(r"\{([^}]+)\}", expr))).strip()]["area"]
        try:
            self.conn.execute(
                """INSERT INTO functional_dimensions (id, object_id, func_code, name, area, kpc_level, calc_type,
                   formula_expr, source_point_ids_json, nominal, upp_tol, low_tol, created_by, created_at)
                   VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                (
                    fd_id,
                    object_id,
                    code,
                    name,
                    payload.get("area") or first_area,
                    payload.get("kpc_level", "CC"),
                    kind,
                    expr,
                    json.dumps(ref_ids),
                    nominal,
                    upp,
                    low,
                    user["username"],
                    now_str(),
                ),
            )
        except sqlite3.IntegrityError:
            raise AppError(409, f"功能尺寸编码 {code} 已存在")

        computed, skipped = self._recompute_single_func_dim(fd_id)
        self.write_audit(
            user,
            "FUNC_DIM_CREATE",
            "functional_dimensions",
            code,
            f"新建功能尺寸 {name}，自动重算 {computed} 台历史 VIN（跳过缺失 {skipped} 台）",
            None,
            {"formula_expr": expr, "nominal": nominal, "computed": computed, "skipped": skipped},
        )
        item = [x for x in self.list_functional_dims(user, object_id) if x["id"] == fd_id][0]
        item["recomputed_count"] = computed
        item["skipped_missing_count"] = skipped
        return item
