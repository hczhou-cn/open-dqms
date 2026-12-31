"""Public VDQS facade, master data, traceability and cross-object queries."""
from __future__ import annotations

import math
import json
import sqlite3
import uuid
import measurement_window as window
import model_geometry
import engineering as eng
from typing import Any, Dict, List, Optional, Set, Tuple
from cmm_parsers import PROFILE_BY_CODE
from spc_engine import compute_spc, is_oot, pearson_r, validate_color_bands
from service_core import AppError, atomic, now_str
from access_service import AccessService
from scene_service import SceneService
from ingestion_service import IngestionService
from functional_service import FunctionalService
from analysis_service import AnalysisService
from alert_service import AlertService
from dictionary_service import DictionaryService
from ai_workbench import AIWorkbenchService
from metrology_advanced import MetrologyAdvancedService


def benchmark_fields(payload, defaults):
    fields = {}
    for key, label in (("vehicle", "车型"), ("plant", "工厂"), ("production_line", "产线"),
                       ("supplier_code", "供应商编码")):
        if key not in payload:
            fields[key] = defaults[key]
            continue
        value = payload[key]
        if value is None and key in ("production_line", "supplier_code"):
            value = ""
        if not isinstance(value, str) or len(value.strip()) > 120 or any(ord(c) < 32 for c in value):
            raise AppError(422, f"{label}须为不超过 120 个字符的单行文本")
        if key in ("vehicle", "plant") and not value.strip():
            raise AppError(422, f"{label}不能为空")
        fields[key] = value.strip()
    return fields


def _validate_single_line(value: Any, label: str, required: bool = False) -> str:
    if value is None:
        value = ""
    if not isinstance(value, str) or len(value.strip()) > 120 or any(ord(c) < 32 for c in value):
        raise AppError(422, f"{label}须为不超过 120 个字符的单行文本")
    cleaned = value.strip()
    if required and not cleaned:
        raise AppError(422, f"{label}不能为空")
    return cleaned


class VDQSService(
    AccessService,
    SceneService,
    IngestionService,
    FunctionalService,
    AnalysisService,
    AlertService,
    DictionaryService,
    AIWorkbenchService,
    MetrologyAdvancedService,
):

    def __init__(self, conn: sqlite3.Connection, initialize=True):
        self.conn = conn
        self.analysis_cache = None
        self.conn.create_function("is_oot", 4, is_oot)
        # Ensure all seeded functional dimensions have persisted historical values on boot
        if initialize:
            self._recompute_all_func_dims_if_empty()

    # --- Color Scales (FR-014) ---
    def list_color_scales(self) -> List[Dict[str, Any]]:
        rows = self.conn.execute("SELECT * FROM color_scales ORDER BY is_default DESC, id").fetchall()
        return [self._serialize_color_scale(r) for r in rows]

    def get_color_scale(self, cs_id: Optional[str] = None) -> Dict[str, Any]:
        row = None
        if cs_id:
            row = self.conn.execute("SELECT * FROM color_scales WHERE id = ?", (cs_id,)).fetchone()
        if not row:
            row = self.conn.execute("SELECT * FROM color_scales WHERE is_default = 1 LIMIT 1").fetchone()
        if not row:
            row = self.conn.execute("SELECT * FROM color_scales LIMIT 1").fetchone()
        return self._serialize_color_scale(row)

    @staticmethod
    def _serialize_color_scale(r: sqlite3.Row) -> Dict[str, Any]:
        return {
            "id": r["id"],
            "name": r["name"],
            "metric_type": r["metric_type"],
            "description": r["description"],
            "bands": json.loads(r["bands_json"]),
            "is_default": bool(r["is_default"]),
            "is_builtin": bool(r["is_builtin"]),
            "updated_at": r["updated_at"],
        }

    @atomic
    def upsert_color_scale(self, user: Dict[str, Any], payload: Dict[str, Any], cs_id: Optional[str] = None) -> Dict[str, Any]:
        self.check_perm(user, "editColorScale", "配置梯度色差方案")
        name = (payload.get("name") or "").strip()
        metric_type = (payload.get("metric_type") or "TOL_PCT").upper()
        bands = payload.get("bands") or []
        if not name:
            raise AppError(422, "色差方案名称不能为空")
        try:
            validate_color_bands(bands, metric_type)
        except ValueError as exc:
            raise AppError(422, str(exc))

        is_default = 1 if payload.get("is_default") else 0
        if is_default:
            self.conn.execute("UPDATE color_scales SET is_default = 0")

        if cs_id:
            existing = self.conn.execute("SELECT * FROM color_scales WHERE id = ?", (cs_id,)).fetchone()
            if not existing:
                raise AppError(404, f"色差方案不存在: {cs_id}")
            before = self._serialize_color_scale(existing)
            self.conn.execute(
                """UPDATE color_scales SET name=?, metric_type=?, description=?, bands_json=?,
                   is_default=CASE WHEN ?=1 THEN 1 ELSE is_default END, updated_at=? WHERE id=?""",
                (name, metric_type, payload.get("description", existing["description"]),
                 json.dumps(bands, ensure_ascii=False), is_default, now_str(), cs_id),
            )
            after = self.get_color_scale(cs_id)
            self.write_audit(user, "COLOR_SCALE_UPDATE", "color_scales", cs_id, f"更新梯度色差方案 {name}", before, after)
            return after

        new_id = "cs_" + uuid.uuid4().hex[:8]
        self.conn.execute(
            """INSERT INTO color_scales (id, name, metric_type, description, bands_json, is_default, is_builtin, updated_at)
               VALUES (?, ?, ?, ?, ?, ?, 0, ?)""",
            (new_id, name, metric_type, payload.get("description", ""), json.dumps(bands, ensure_ascii=False), is_default, now_str()),
        )
        created = self.get_color_scale(new_id)
        self.write_audit(user, "COLOR_SCALE_CREATE", "color_scales", new_id, f"新建梯度色差方案 {name}", None, created)
        return created

    @atomic
    def delete_color_scale(self, user: Dict[str, Any], cs_id: str) -> Dict[str, Any]:
        self.check_perm(user, "editColorScale", "删除梯度色差方案")
        row = self.conn.execute("SELECT * FROM color_scales WHERE id = ?", (cs_id,)).fetchone()
        if not row:
            raise AppError(404, "色差方案不存在")
        if row["is_builtin"] or row["is_default"]:
            raise AppError(422, "RULE-022: 系统内置或当前默认梯度色差方案禁止删除")
        self.conn.execute("DELETE FROM color_scales WHERE id = ?", (cs_id,))
        self.write_audit(user, "COLOR_SCALE_DELETE", "color_scales", cs_id, f"删除自定义色差方案 {row['name']}")
        return {"deleted": cs_id}

    # --- Measurement Objects & Lightweight CAD Models (FR-001, FR-012) ---
    def list_objects(self, user: Dict[str, Any]) -> List[Dict[str, Any]]:
        allowed = user["allowed_object_ids"]
        if not allowed:
            return []
        placeholders = ",".join("?" for _ in allowed)
        rows = self.conn.execute(
            f"""SELECT * FROM org_objects WHERE id IN ({placeholders})
                ORDER BY CASE id WHEN 'obj_biw_cmm' THEN 0 ELSE 1 END,
                         brand, project_code, org_unit_type, org_unit_name, id""",
            allowed,
        ).fetchall()
        result = []
        for r in rows:
            models = self.conn.execute(
                """SELECT m.*, EXISTS(SELECT 1 FROM model_geometry g WHERE g.model_id=m.id) AS has_geometry
                    FROM cad_models m WHERE m.object_id = ? ORDER BY is_active DESC, uploaded_at DESC""",
                (r["id"],),
            ).fetchall()
            pt_cnt = self.conn.execute(
                "SELECT COUNT(*) AS c FROM measurement_points WHERE object_id = ? AND status='ACTIVE'",
                (r["id"],),
            ).fetchone()["c"]
            result.append({
                "id": r["id"],
                "brand": r["brand"],
                "project_code": r["project_code"],
                "project_name": r["project_name"],
                "org_unit_type": r["org_unit_type"],
                "org_unit_name": r["org_unit_name"],
                "plant": r["plant"],
                "workshop": r["workshop"],
                "production_line": r["production_line"],
                "vehicle": r["vehicle"],
                "source_type": r["source_type"],
                "source_label": r["source_label"],
                "name": r["name"],
                "breadcrumb": r["breadcrumb"],
                "tree_group_name": r["tree_group_name"],
                "mesh_type": r["mesh_type"],
                "default_interface_type": r["default_interface_type"],
                "point_file_name": r["point_file_name"],
                "point_file_updated_at": r["point_file_updated_at"],
                "supplier_code": r["supplier_code"],
                "parent_object_id": r["parent_object_id"] if "parent_object_id" in r.keys() else "",
                "default_color_scale_id": r["default_color_scale_id"],
                "default_pinned": json.loads(r["default_pinned_json"]),
                "status": r["status"],
                "point_count": pt_cnt,
                "models": [eng.model_info(m) for m in models],
            })
        return result

    @atomic
    def create_object(
        self, user: Dict[str, Any], payload: Dict[str, Any], strict_dictionary: bool = False
    ) -> Dict[str, Any]:
        self.check_perm(user, "editMasterData", "新建测量对象主数据")
        obj_id = (payload.get("id") or f"obj_{uuid.uuid4().hex[:8]}").strip()
        if "vehicle" in payload and not isinstance(payload["vehicle"], str):
            raise AppError(422, "车型须为文本")
        source_type = (payload.get("source_type") or "CMM").upper()
        if source_type not in ("CMM", "FVS", "BVS", "VISION", "COMPONENT"):
            raise AppError(422, f"不支持的测量来源类型: {source_type}")
        name = _validate_single_line(payload.get("name"), "测量对象名称", required=True)
        default_iface = (payload.get("default_interface_type") or "QDAS_DFQ").upper()
        if default_iface not in PROFILE_BY_CODE:
            raise AppError(422, f"不支持的测量接口类型: {default_iface}")
        if strict_dictionary:
            resolved = self.resolve_strict_object_dict(payload)
            brand = resolved["brand"]
            project_code = resolved["project_code"]
            project_name = resolved["project_name"]
            vehicle = resolved["vehicle"]
            plant = resolved["plant"]
            org_unit_type = resolved["org_unit_type"]
            org_unit_name = resolved["org_unit_name"]
            workshop = resolved["workshop"]
            dims = {
                "vehicle": vehicle,
                "plant": plant,
                "production_line": resolved["production_line"],
                "supplier_code": resolved["supplier_code"],
            }
            source_label = _validate_single_line(
                payload.get("source_label") or (org_unit_name if org_unit_type == "SUPPLIER" else source_type),
                "测量来源",
            )
        else:
            brand = _validate_single_line(payload.get("brand"), "品牌") or "默认品牌"
            project_code = _validate_single_line(
                payload.get("project_code") or f"PRJ-{(payload.get('vehicle') or 'NEW').upper().replace(' ', '-')}",
                "项目编码",
                required=True,
            )
            project_name = _validate_single_line(
                payload.get("project_name") or f"{payload.get('vehicle') or '新车型'} 项目",
                "项目名称",
                required=True,
            )
            dims = benchmark_fields(payload, dict(plant="示范一工厂 (PLT-A1)", vehicle=project_name,
                                                  production_line="", supplier_code=""))
            plant = dims["plant"]
            vehicle = dims["vehicle"]
            source_label = _validate_single_line(payload.get("source_label") or source_type, "测量来源")
            raw_utype = payload.get("org_unit_type")
            if raw_utype is not None and str(raw_utype).strip():
                org_unit_type = str(raw_utype).strip().upper()
            else:
                org_unit_type = "SUPPLIER" if (source_type == "COMPONENT" or bool(dims["supplier_code"])) else "WORKSHOP"
            if org_unit_type not in ("WORKSHOP", "SUPPLIER"):
                raise AppError(422, "组织类型须为 WORKSHOP（车间）或 SUPPLIER（供应商）")
            org_unit_name = _validate_single_line(
                payload.get("org_unit_name")
                or payload.get("workshop")
                or (source_label if org_unit_type == "SUPPLIER" else "车身车间 (Body Shop)"),
                "车间/供应商名称",
                required=True,
            )
            workshop = _validate_single_line(payload.get("workshop") or org_unit_name, "所属车间")
        breadcrumb = f"{brand} / {project_code} / {org_unit_name} / {name}"
        try:
            self.conn.execute(
                """INSERT INTO org_objects (id, brand, project_code, project_name, org_unit_type, org_unit_name,
                   plant, workshop, vehicle, source_type, source_label, name, breadcrumb, tree_group_name,
                   mesh_type, default_interface_type, supplier_code, production_line, default_color_scale_id,
                   default_pinned_json, status, created_at)
                   VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'cs_tol_pct', '[]', 'ACTIVE', ?)""",
                (obj_id, brand, project_code, project_name, org_unit_type, org_unit_name, plant, workshop, vehicle,
                 source_type, source_label, name, breadcrumb, name, payload.get("mesh_type", "none"), default_iface,
                 dims["supplier_code"], dims["production_line"], now_str()),
            )
        except sqlite3.IntegrityError:
            raise AppError(409, f"测量对象编码已存在: {obj_id}")

        for role_row in self.conn.execute("SELECT id, role_id, allowed_object_ids_json FROM users").fetchall():
            if role_row["role_id"] == "admin" or role_row["id"] == user["id"]:
                ids = json.loads(role_row["allowed_object_ids_json"])
                if obj_id not in ids:
                    ids.append(obj_id)
                    self.conn.execute("UPDATE users SET allowed_object_ids_json=? WHERE id=?", (json.dumps(ids), role_row["id"]))
        if obj_id not in user["allowed_object_ids"]:
            user["allowed_object_ids"].append(obj_id)

        self.write_audit(
            user, "OBJECT_CREATE", "org_objects", obj_id,
            f"新建测量对象 [{brand}/{project_code}/{org_unit_name}] {name} (接口={default_iface})", None, payload,
        )
        return [o for o in self.list_objects(user) if o["id"] == obj_id][0]

    @atomic
    def update_object_ledger(
        self, user: Dict[str, Any], object_id: str, payload: Dict[str, Any], strict_dictionary: bool = False
    ) -> Dict[str, Any]:
        self.check_perm(user, "editMasterData", "更新测量对象主数据")
        row = self.check_object_scope(user, object_id)
        name = _validate_single_line(payload["name"], "测量对象名称", required=True) if "name" in payload else row["name"]
        default_iface = (payload.get("default_interface_type") or row["default_interface_type"]).upper()
        if default_iface not in PROFILE_BY_CODE:
            raise AppError(422, f"不支持的测量接口类型: {default_iface}")
        dict_keys = {
            "brand", "brand_code", "project_code", "project_name", "vehicle",
            "plant", "plant_code", "org_unit_type", "org_unit_name", "org_unit_code",
            "workshop", "supplier_code", "production_line", "production_line_code",
        }
        if strict_dictionary and any(k in payload for k in dict_keys):
            resolved = self.resolve_strict_object_dict(payload, existing=row)
            brand = resolved["brand"]
            project_code = resolved["project_code"]
            project_name = resolved["project_name"]
            org_unit_type = resolved["org_unit_type"]
            org_unit_name = resolved["org_unit_name"]
            workshop = resolved["workshop"]
            dims = {
                "vehicle": resolved["vehicle"],
                "plant": resolved["plant"],
                "production_line": resolved["production_line"],
                "supplier_code": resolved["supplier_code"],
            }
        else:
            brand = _validate_single_line(payload["brand"], "品牌", required=True) if "brand" in payload else row["brand"]
            project_code = _validate_single_line(payload["project_code"], "项目编码", required=True) if "project_code" in payload else row["project_code"]
            project_name = _validate_single_line(payload["project_name"], "项目名称", required=True) if "project_name" in payload else row["project_name"]
            if "org_unit_type" in payload:
                org_unit_type = str(payload["org_unit_type"] or "").strip().upper()
                if org_unit_type not in ("WORKSHOP", "SUPPLIER"):
                    raise AppError(422, "组织类型须为 WORKSHOP（车间）或 SUPPLIER（供应商）")
            else:
                org_unit_type = row["org_unit_type"]
            if "org_unit_name" in payload:
                org_unit_name = _validate_single_line(payload["org_unit_name"], "车间/供应商名称", required=True)
            elif "workshop" in payload:
                org_unit_name = _validate_single_line(payload["workshop"], "车间/供应商名称", required=True)
            else:
                org_unit_name = row["org_unit_name"]
            workshop = _validate_single_line(payload["workshop"], "所属车间") if "workshop" in payload else (
                org_unit_name if "org_unit_name" in payload else row["workshop"]
            )
            dims = benchmark_fields(payload, row)
        after = dict(
            brand=brand, project_code=project_code, project_name=project_name,
            org_unit_type=org_unit_type, org_unit_name=org_unit_name, name=name, workshop=workshop,
            default_interface_type=default_iface, **dims,
        )
        before = {k: row[k] for k in after}
        breadcrumb = row["breadcrumb"]
        if any(after[k] != before[k] for k in ("brand", "project_code", "org_unit_name", "name")):
            breadcrumb = f"{brand} / {project_code} / {org_unit_name} / {name}"
        self.conn.execute(
            """UPDATE org_objects SET brand=:brand, project_code=:project_code, project_name=:project_name,
               org_unit_type=:org_unit_type, org_unit_name=:org_unit_name, name=:name,
               workshop=:workshop, default_interface_type=:default_interface_type, vehicle=:vehicle,
               plant=:plant, production_line=:production_line, supplier_code=:supplier_code, breadcrumb=:breadcrumb
               WHERE id=:oid""",
            dict(after, oid=object_id, breadcrumb=breadcrumb),
        )
        self.write_audit(user, "OBJECT_LEDGER_UPDATE", "org_objects", object_id,
                         f"更新测量对象 [{brand}/{project_code}/{org_unit_name}] {name} 默认测量接口={default_iface}", before, after)
        return [o for o in self.list_objects(user) if o["id"] == object_id][0]

    def get_point_import_template(self) -> Tuple[str, str]:
        content = "\n".join([
            "point_code,feature_desc,area,axis,kpc_level,nom_x,nom_y,nom_z,upp_tol,low_tol",
            "8000M01-10100_Z,ROOF CENTER BOW DATUM Z,Roof,Z,SC,3050.0,0.0,1545.0,0.8,-0.8",
            "8000M02-10200_Y,SIDE OUTER PANEL ROCKER LH,Side Area,Y,CC,2920.0,-810.0,480.0,0.75,-0.75",
            "8000M03-10300_X,FRONT RADIATOR UPPER SUPPORT,Front End,X,GENERAL,1120.0,0.0,780.0,1.0,-1.0",
        ]) + "\n"
        lines = content.splitlines()
        lines[0] += ",tol_type,change_reason,vec_i,vec_j,vec_k"
        return (
            "vdqs_points_import_template.csv",
            "\n".join([lines[0]] + [line + ",BILATERAL,," + ijk for line, ijk in zip(lines[1:], ("0,0,1", "0,1,0", "1,0,0"))]) + "\n",
        )

    @atomic
    def import_points_csv(self, user: Dict[str, Any], object_id: str, file_name: str, csv_text: str) -> Dict[str, Any]:
        import csv as _csv
        import io as _io

        self.check_perm(user, "editMasterData", "上传测量对象测点清单文件")
        self.check_object_scope(user, object_id)
        lines = [ln for ln in (csv_text or "").splitlines() if ln.strip() and not ln.strip().startswith("#")]
        if not lines:
            raise AppError(422, "测点文件内容为空")
        delim = ";" if (";" in lines[0] and "," not in lines[0]) else ("\t" if "\t" in lines[0] else ",")
        reader = _csv.DictReader(_io.StringIO("\n".join(lines)), delimiter=delim)
        if not reader.fieldnames:
            raise AppError(422, "无法解析测点文件表头")
        norm = {f.strip().lower(): f for f in reader.fieldnames}

        def g(row: dict, *names: str, default: str = "") -> str:
            for nm in names:
                orig = norm.get(nm)
                if orig and row.get(orig) is not None:
                    return row[orig].strip()
            return default

        inserted, updated, normalized = 0, 0, 0
        tolerance_changed = False
        for idx, row in enumerate(reader, start=2):
            code = g(row, "point_code", "code", "id", "feature")
            if not code:
                continue
            desc = g(row, "feature_desc", "desc", "description", "name")
            area = g(row, "area", "zone", default="General") or "General"
            axis = (g(row, "axis", "dir", default="Z") or "Z").upper()
            kpc = (g(row, "kpc_level", "kpc", default="SC") or "SC").upper()
            if kpc not in ("CC", "SC", "KPC", "GENERAL"):
                kpc = "GENERAL"
            nom_x, nom_y, nom_z = eng.numbers(
                [g(row, "nom_x", "x") or 2800, g(row, "nom_y", "y") or 0, g(row, "nom_z", "z") or 1100],
                f"第 {idx} 行名义坐标 XYZ ",
            )
            upp = float(g(row, "upp_tol", "usl", "tol+", default="0.8") or 0.8)
            low = float(g(row, "low_tol", "lsl", "tol-", default="-0.8") or -0.8)
            existing = self.conn.execute(
                "SELECT * FROM measurement_points WHERE object_id=? AND point_code=?", (object_id, code)
            ).fetchone()
            tol_type = (g(row, "tol_type") or (existing["tol_type"] if existing else "BILATERAL")).upper()
            if existing:
                desc = desc or existing["feature_desc"]
                if not g(row, "area", "zone"):
                    area = existing["area"]
                if not g(row, "axis", "dir"):
                    axis = existing["axis"]
                if not g(row, "kpc_level", "kpc"):
                    kpc = existing["kpc_level"]
                if not g(row, "nom_x", "x"):
                    nom_x = existing["nom_x"]
                if not g(row, "nom_y", "y"):
                    nom_y = existing["nom_y"]
                if not g(row, "nom_z", "z"):
                    nom_z = existing["nom_z"]
                if not g(row, "upp_tol", "usl", "tol+"):
                    upp = existing["upp_tol"]
                if not g(row, "low_tol", "lsl", "tol-"):
                    low = existing["low_tol"]
            if tol_type not in ("BILATERAL", "UNILATERAL_UPPER", "UNILATERAL_LOWER"):
                raise AppError(422, f"第 {idx} 行公差类型无效")
            if not all(map(math.isfinite, (upp, low, nom_x, nom_y, nom_z))) or (
                tol_type == "BILATERAL" and upp <= low
            ):
                raise AppError(422, f"第 {idx} 行测点 {code} 公差非法 (RULE-020): upp_tol({upp}) 必须大于 low_tol({low})")

            # Map vehicle mm coordinates roughly into 3D viewer space [-2.0..2.0, -0.8..0.8, -0.25..0.9]
            px = max(-1.95, min(1.95, (2950.0 - nom_x) / 950.0))
            py = max(-0.82, min(0.82, nom_y / 1000.0))
            pz = max(-0.25, min(0.90, (nom_z - 640.0) / 1000.0))
            pos3d = [round(px, 3), round(py, 3), round(pz, 3)]

            if existing:
                if not any(g(row, "nom_" + key, key) for key in ("x", "y", "z")):
                    pos3d = json.loads(existing["pos3d_json"])
                if upp != existing["upp_tol"] or low != existing["low_tol"] or tol_type != existing["tol_type"]:
                    self.update_point(
                        user,
                        existing["id"],
                        {
                            "upp_tol": upp,
                            "low_tol": low,
                            "tol_type": tol_type,
                            "change_reason": g(row, "change_reason", "ecn"),
                        },
                        bulk=True,
                    )
                    tolerance_changed = True
                self.conn.execute(
                    """UPDATE measurement_points SET feature_desc=?, area=?, axis=?, kpc_level=?,
                       nom_x=?, nom_y=?, nom_z=?, pos3d_json=?, upp_tol=?, low_tol=? WHERE id=?""",
                    (desc, area, axis, kpc, nom_x, nom_y, nom_z, json.dumps(pos3d), upp, low, existing["id"]),
                )
                updated += 1
            else:
                pid = f"pt_{uuid.uuid4().hex[:8]}"
                self.conn.execute(
                    """INSERT INTO measurement_points (id, object_id, point_code, feature_desc, area, axis, kpc_level,
                       nom_x, nom_y, nom_z, pos3d_json, nominal, tol_type, upp_tol, low_tol, status)
                       VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 0.0, ?, ?, ?, 'ACTIVE')""",
                    (
                        pid,
                        object_id,
                        code,
                        desc,
                        area,
                        axis,
                        kpc,
                        nom_x,
                        nom_y,
                        nom_z,
                        json.dumps(pos3d),
                        tol_type,
                        upp,
                        low,
                    ),
                )
                inserted += 1
            ijk = [g(row, k, k[-1]) for k in eng.NORMAL_KEYS]
            if any(ijk):
                normalized += eng.save_normal(self.conn, existing["id"] if existing else pid,
                                              dict(zip(eng.NORMAL_KEYS, ijk)), f"第 {idx} 行测点 {code} ")

        if tolerance_changed:
            self.refresh_sample_index(object_id)
        if inserted == 0 and updated == 0:
            raise AppError(422, "测点文件中未识别出有效测点行，请确认包含 point_code 列")

        ts = now_str()
        self.conn.execute(
            "UPDATE org_objects SET point_file_name=?, point_file_updated_at=? WHERE id=?",
            (file_name, ts, object_id),
        )
        self.write_audit(
            user, "POINTS_FILE_IMPORT", "org_objects", object_id,
            f"上传测点清单 {file_name}（新增 {inserted} 点，更新 {updated} 点）",
            None, {"file_name": file_name, "inserted": inserted, "updated": updated, "normalized": normalized},
        )
        return {"object_id": object_id, "file_name": file_name, "inserted": inserted, "updated": updated, "normalized": normalized, "updated_at": ts}

    @atomic
    def delete_object(self, user: Dict[str, Any], object_id: str) -> Dict[str, Any]:
        self.check_perm(user, "editMasterData", "删除测量对象")
        self.check_object_scope(user, object_id)
        cnt = self.conn.execute("SELECT COUNT(*) AS c FROM measurement_values WHERE object_id = ?", (object_id,)).fetchone()["c"]
        if cnt > 0:
            raise AppError(422, f"RULE-019: 测量对象 {object_id} 下存在 {cnt} 条历史实测记录，禁止物理删除，请改为软停用 (INACTIVE)")
        self.conn.execute("DELETE FROM org_objects WHERE id = ?", (object_id,))
        self.write_audit(user, "OBJECT_DELETE", "org_objects", object_id, f"删除空测量对象 {object_id}")
        return {"deleted": object_id}

    @atomic
    def set_object_status(self, user: Dict[str, Any], object_id: str, status: str) -> Dict[str, Any]:
        self.check_perm(user, "editMasterData", "变更测量对象状态")
        row = self.check_object_scope(user, object_id)
        st = status.upper()
        if st not in ("ACTIVE", "INACTIVE"):
            raise AppError(422, "状态仅支持 ACTIVE / INACTIVE")
        self.conn.execute("UPDATE org_objects SET status = ? WHERE id = ?", (st, object_id))
        self.write_audit(user, "OBJECT_STATUS", "org_objects", object_id, f"测量对象状态变更为 {st}", {"status": row["status"]}, {"status": st})
        return {"id": object_id, "status": st}

    @atomic
    def upload_cad_model(
        self,
        user: Dict[str, Any],
        object_id: str,
        version: str,
        file_name: str,
        file_bytes: bytes,
        unit_scale: float = 1000.0,
    ) -> Dict[str, Any]:
        self.check_perm(user, "editMasterData", "上传轻量化 3D 数模")
        self.check_object_scope(user, object_id)
        if not version.strip() or len(version) > 80 or not math.isfinite(unit_scale) or unit_scale <= 0:
            raise AppError(422, "版本号或单位比例无效")
        if self.conn.execute(
            "SELECT 1 FROM cad_models WHERE object_id=? AND version=?", (object_id, version)
        ).fetchone():
            raise AppError(409, "版本号已存在")
        mesh, msg = model_geometry.convert(file_name, file_bytes, unit_scale)
        conv_status, render_fmt, triangles = (
            ("READY", "GLB", str(mesh["triangles"])) if mesh else ("FAILED", "N/A", "0")
        )

        mid = f"mdl_{uuid.uuid4().hex[:8]}"
        src_ext = file_name.rsplit(".", 1)[-1].upper() if "." in file_name else "UNKNOWN"
        is_active = 1 if conv_status == "READY" else 0

        # EX-05: Only deactivate previous active model if conversion SUCCEEDED
        if is_active:
            self.conn.execute("UPDATE cad_models SET is_active = 0 WHERE object_id = ?", (object_id,))
        try:
            self.conn.execute(
                """INSERT INTO cad_models (id, object_id, version, source_format, render_format, file_name,
                   triangles, unit_scale, part_tree_json, convert_status, convert_message, is_active, uploaded_by, uploaded_at)
                   VALUES (?, ?, ?, ?, ?, ?, ?, ?, '[]', ?, ?, ?, ?, ?)""",
                (mid, object_id, version, src_ext, render_fmt, file_name, triangles, unit_scale,
                 conv_status, msg, is_active, user["username"], now_str()),
            )
        except sqlite3.IntegrityError:
            raise AppError(409, f"版本号 {version} 已存在于该测量对象下")

        if mesh:
            self.conn.execute(
                "INSERT INTO model_geometry VALUES(?,?,?,?)",
                (
                    mid,
                    json.dumps(mesh["center_mm"]),
                    mesh["factor"],
                    json.dumps(mesh["parts"], separators=(",", ":"), allow_nan=False),
                ),
            )
        self.write_audit(user, "MODEL_UPLOAD", "cad_models", mid, f"上传轻量化数模 {file_name} ({version}) -> {conv_status}", None, {"status": conv_status, "message": msg})
        return eng.model_info(self.conn.execute("SELECT * FROM cad_models WHERE id = ?", (mid,)).fetchone())

    @atomic
    def activate_cad_model(self, user: Dict[str, Any], object_id: str, model_id: str) -> Dict[str, Any]:
        self.check_perm(user, "editMasterData", "切换生效轻量化数模")
        self.check_object_scope(user, object_id)
        row = self.conn.execute("SELECT * FROM cad_models WHERE id = ? AND object_id = ?", (model_id, object_id)).fetchone()
        if not row:
            raise AppError(404, "数模版本不存在")
        if row["convert_status"] != "READY":
            raise AppError(422, "仅 convert_status=READY 的轻量化数模可设为生效")
        self.conn.execute("UPDATE cad_models SET is_active = 0 WHERE object_id = ?", (object_id,))
        self.conn.execute("UPDATE cad_models SET is_active = 1 WHERE id = ?", (model_id,))
        self.write_audit(user, "MODEL_ACTIVATE", "cad_models", model_id, f"激活数模版本 {row['version']}", None, {"is_active": True})
        return eng.model_info(self.conn.execute("SELECT * FROM cad_models WHERE id = ?", (model_id,)).fetchone())

    @atomic
    def set_alignment(self, user, object_id, model_id, payload):
        self.check_perm(user, "editMasterData", "设置数模坐标转换")
        self.check_object_scope(user, object_id)
        model = self.conn.execute(
            """SELECT m.* FROM cad_models m JOIN model_geometry g ON g.model_id=m.id
               WHERE m.object_id=? AND m.id=? AND m.convert_status='READY'""", (object_id, model_id)
        ).fetchone()
        if not model:
            raise AppError(404, "此对象下未找到可配准的轻量化数模版本")
        params = eng.alignment(payload)
        self.conn.execute("UPDATE cad_models SET alignment_json=? WHERE id=?", (json.dumps(params), model_id))
        self.write_audit(user, "MODEL_ALIGNMENT", "cad_models", model_id,
                         f"更新数模 {model['version']} 坐标转换", eng.model_info(model)["alignment"], params)
        return params

    # --- Measurement Points (FR-013) ---
    def list_points(self, user: Dict[str, Any], object_id: str) -> List[Dict[str, Any]]:
        self.check_object_scope(user, object_id)
        rows = self.conn.execute("SELECT * FROM measurement_points WHERE object_id = ? ORDER BY id", (object_id,)).fetchall()
        aliases = self.conn.execute("SELECT point_id, alias_code FROM point_aliases WHERE object_id = ?", (object_id,)).fetchall()
        alias_map: Dict[str, List[str]] = {}
        for al in aliases:
            alias_map.setdefault(al["point_id"], []).append(al["alias_code"])
        fix_rows = self.conn.execute(
            """SELECT l.id AS link_id, l.src_id AS point_id, l.dst_id AS code, d.label
               FROM ontology_links l
               JOIN dict_items d ON d.dict_type='FIXTURE_RPS' AND d.code=l.dst_id
               WHERE l.src_kind='POINT' AND l.relation='CONTROLLED_BY' AND l.dst_kind='DICT' AND l.dst_type='FIXTURE_RPS'
                 AND l.src_id IN (SELECT id FROM measurement_points WHERE object_id=?)""",
            (object_id,),
        ).fetchall()
        fix_map: Dict[str, List[Dict[str, str]]] = {}
        for fr in fix_rows:
            fix_map.setdefault(fr["point_id"], []).append(
                {"code": fr["code"], "label": fr["label"], "link_id": fr["link_id"]}
            )
        out = []
        for r in rows:
            d = dict(r)
            d["pos3d"] = json.loads(d.pop("pos3d_json"))
            d["aliases"] = alias_map.get(r["id"], [])
            d["fixtures"] = fix_map.get(r["id"], [])
            out.append(d)
        return out

    @atomic
    def create_point(self, user: Dict[str, Any], object_id: str, payload: Dict[str, Any]) -> Dict[str, Any]:
        self.check_perm(user, "editMasterData", "新增测点")
        self.check_object_scope(user, object_id)
        code = (payload.get("point_code") or "").strip()
        if not code:
            raise AppError(422, "测点编码不能为空")
        upp = float(payload.get("upp_tol", 0.8))
        low = float(payload.get("low_tol", -0.8))
        tol_type = (payload.get("tol_type") or "BILATERAL").upper()
        if not all(map(math.isfinite, (upp, low))) or tol_type not in (
            "BILATERAL",
            "UNILATERAL_LOWER",
            "UNILATERAL_UPPER",
        ):
            raise AppError(422, "公差类型或数值无效")
        if tol_type == "BILATERAL" and upp <= low:
            raise AppError(422, "RULE-020: 双边公差必须满足 upp_tol > low_tol")
        pid = payload.get("id") or f"pt_{uuid.uuid4().hex[:8]}"
        xyz = eng.numbers([payload.get("nom_x", 3000), payload.get("nom_y", 0), payload.get("nom_z", 1200)], "名义坐标 XYZ ")
        pos3d = payload.get("pos3d") or [0.0, 0.0, 0.86]
        try:
            self.conn.execute(
                """INSERT INTO measurement_points (id, object_id, point_code, feature_desc, area, axis, kpc_level,
                   nom_x, nom_y, nom_z, pos3d_json, nominal, tol_type, upp_tol, low_tol, status)
                   VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'ACTIVE')""",
                (pid, object_id, code, payload.get("feature_desc", ""), payload.get("area", "General"),
                 payload.get("axis", "Z"), payload.get("kpc_level", "SC"),
                 *xyz,
                 json.dumps(pos3d), float(payload.get("nominal", 0.0)), tol_type, upp, low),
            )
        except sqlite3.IntegrityError:
            raise AppError(409, f"RULE-021: 测点编码 {code} 在当前对象内已存在")
        normalized = eng.save_normal(self.conn, pid, payload)
        self.write_audit(user, "POINT_CREATE", "measurement_points", code, f"新增测点 {code}", None, payload)
        return dict(next(p for p in self.list_points(user, object_id) if p["id"] == pid), normalized=normalized)

    @atomic
    def update_point(
        self, user: Dict[str, Any], point_id: str, payload: Dict[str, Any], *, bulk=False
    ) -> Dict[str, Any]:
        self.check_perm(user, "editMasterData", "编辑测点与公差")
        row = self.conn.execute("SELECT * FROM measurement_points WHERE id = ?", (point_id,)).fetchone()
        if not row:
            raise AppError(404, "测点不存在")
        self.check_object_scope(user, row["object_id"])
        upp = float(payload.get("upp_tol", row["upp_tol"]))
        low = float(payload.get("low_tol", row["low_tol"]))
        tol_type = (payload.get("tol_type") or row["tol_type"]).upper()
        if not all(map(math.isfinite, (upp, low))) or tol_type not in (
            "BILATERAL",
            "UNILATERAL_LOWER",
            "UNILATERAL_UPPER",
        ):
            raise AppError(422, "公差类型或数值无效")
        if tol_type == "BILATERAL" and upp <= low:
            raise AppError(422, "RULE-020: 上公差必须严格大于下公差")
        tol_changed = upp != row["upp_tol"] or low != row["low_tol"]
        reason = (payload.get("change_reason") or "").strip()
        if (tol_changed or tol_type != row["tol_type"]) and not reason:
            raise AppError(422, "RULE-021: 修改上下公差必须填写工程变更原因 / ECN 单号")

        before = {"upp_tol": row["upp_tol"], "low_tol": row["low_tol"], "area": row["area"], "kpc_level": row["kpc_level"]}
        after = {
            "upp_tol": upp, "low_tol": low,
            "area": payload.get("area", row["area"]),
            "kpc_level": payload.get("kpc_level", row["kpc_level"]),
            "change_reason": reason,
        }
        self.conn.execute(
            """UPDATE measurement_points SET feature_desc=?, area=?, kpc_level=?, tol_type=?, upp_tol=?, low_tol=?
               WHERE id=?""",
            (payload.get("feature_desc", row["feature_desc"]), after["area"], after["kpc_level"], tol_type, upp, low, point_id),
        )
        before.update(point_id=point_id, tol_type=row["tol_type"])
        after.update(point_id=point_id, tol_type=tol_type)
        if tol_changed or tol_type != row["tol_type"]:
            after["effective_at"] = now_str()
            after["version"] = self.conn.execute(
                """INSERT INTO tolerance_versions
                    (point_id,effective_at,upp_tol,low_tol,tol_type,reason,operator)
                    VALUES(?,?,?,?,?,?,?)""",
                (point_id, after["effective_at"], upp, low, tol_type, reason, user["username"]),
            ).lastrowid
            if not bulk:
                self.refresh_sample_index(row["object_id"])
        normalized = eng.save_normal(self.conn, point_id, payload)
        action = "POINT_TOL_UPDATE"
        if any(k in payload for k in eng.NORMAL_KEYS):
            before["normal"] = eng.direction(row) if row["normal_explicit"] else None
            stored = self.conn.execute(
                "SELECT vec_i,vec_j,vec_k FROM measurement_points WHERE id=? AND normal_explicit=1", (point_id,)
            ).fetchone()
            after["normal"] = list(stored) if stored else None
            if not tol_changed and tol_type == row["tol_type"]:
                action = "POINT_NORMAL_UPDATE"
        self.write_audit(user, action, "measurement_points", row["point_code"],
                         f"更新测点 {row['point_code']} ({reason or '基础属性编辑'})", before, after)
        if bulk:
            return after
        return dict(next(p for p in self.list_points(user, row["object_id"]) if p["id"] == point_id), normalized=normalized)

    # --- VIN & Batch Traceability + Audit Logs (FR-015) ---
    def trace_vin(self, user: Dict[str, Any], vin: str) -> Dict[str, Any]:
        allowed = user["allowed_object_ids"]
        ph = ",".join("?" for _ in allowed)
        meas = [
            dict(r)
            for r in self.conn.execute(
                f"""SELECT mv.*, mp.point_code, mp.area, t.upp_tol, t.low_tol,t.tol_type,t.reason AS tolerance_reason,
                           s.x AS actual_x, s.y AS actual_y, s.z AS actual_z, s.frame AS coordinate_system,
                           t.effective_at, is_oot(mv.deviation,t.upp_tol,t.low_tol,t.tol_type) AS is_oot,
                           EXISTS(SELECT 1 FROM current_values c WHERE c.id=mv.id) AS is_current
                    FROM measurement_values mv
                    LEFT JOIN spatial_samples s ON s.batch_id=mv.batch_id AND s.source_line=mv.source_line
                    JOIN upload_batches b ON b.id=mv.batch_id AND b.status IN ('Committed','RolledBack')
                    JOIN tolerance_versions t ON t.id=mv.tolerance_id
                    JOIN measurement_points mp ON mv.point_id = mp.id
                    WHERE mv.vin = ? AND mv.object_id IN ({ph})
                    ORDER BY mv.measure_time ASC, mv.remeasure_seq ASC""",
                [vin, *allowed],
            ).fetchall()
        ]
        alerts = [
            dict(r)
            for r in self.conn.execute(
                f"""SELECT DISTINCT a.* FROM dimension_alerts a LEFT JOIN alert_events e ON e.alert_id=a.id
                    LEFT JOIN measurement_values v ON e.value_id=v.id
                    WHERE (a.vin=? OR v.vin=?) AND a.object_id IN ({ph})
                    ORDER BY CASE WHEN a.rule_type IN ('SINGLE_OOT','CONSECUTIVE_OOT') THEN 0 ELSE 1 END, a.id""",
                [vin, vin, *allowed],
            ).fetchall()
        ]
        return {"vin": vin, "measurement_count": len(meas), "measurements": meas, "alerts": alerts}

    def list_audit_logs(self, user: Dict[str, Any], limit: int = 100) -> List[Dict[str, Any]]:
        self.check_perm(user, "viewAudit", "合规审计")
        if not {r[0] for r in self.conn.execute("SELECT id FROM org_objects")} <= set(user["allowed_object_ids"]):
            raise AppError(403, "审计日志含全局记录，仅允许全域审计")
        limit = min(max(1, limit), 500)
        rows = self.conn.execute("SELECT * FROM audit_logs ORDER BY id DESC LIMIT ?", (limit,)).fetchall()
        out = []
        for r in rows:
            d = dict(r)
            d["before"] = json.loads(d.pop("before_json")) if d["before_json"] else None
            d["after"] = json.loads(d.pop("after_json")) if d["after_json"] else None
            out.append(d)
        return out

    # --- Auto-Insight Engine (Change-Point, Symmetry, Shift Disparity, Co-Variation) ---
    def get_object_insights(
        self, user: Dict[str, Any], object_id: str, window_n: int = 0, shift: str = "ALL", **scope
    ) -> Dict[str, Any]:
        self.check_object_scope(user, object_id)
        _, sample_rows = self._samples(object_id, shift, window_n, **scope)
        candidates = [v["vin"] for v in sample_rows]
        vin_set = set(candidates)
        pts = self.list_points(user, object_id)
        grouped = window.records(self.conn, object_id, shift, vin_set, scope=scope)
        process_events = self._events_for_samples(object_id, sample_rows)

        change_points = []
        shift_diffs = []
        forecast_alerts = []
        pt_series_by_vin: Dict[str, Dict[str, float]] = {}
        pt_stats: Dict[str, Dict[str, Any]] = {}

        for pt in pts:
            recs = [r for r in grouped.get(pt["id"], []) if not r["is_outlier"] and r["vin"] in vin_set]
            if len(recs) < 4:
                continue
            vals = [float(r["val"]) for r in recs]
            half_tol = max(0.1, (pt["upp_tol"] - pt["low_tol"]) / 2.0)
            pt_series_by_vin[pt["id"]] = {r["vin"]: float(r["val"]) for r in recs}
            mean_all = sum(vals) / len(vals)
            std_all = (sum((v - mean_all) ** 2 for v in vals) / max(1, len(vals) - 1)) ** 0.5
            pt_stats[pt["id"]] = {
                "pt": pt,
                "mean": mean_all,
                "std": std_all,
                "last1": vals[-1],
                "n": len(vals),
                "oot_rate": sum(1 for v in vals if is_oot(v, pt["upp_tol"], pt["low_tol"], pt["tol_type"]))
                / len(vals),
            }

            # 1. Change-point / drift (recent 5 vs prior baseline)
            k = min(5, max(2, len(vals) // 4))
            if len(vals) >= k + 4:
                recent_mean = sum(vals[-k:]) / k
                base_mean = sum(vals[:-k]) / (len(vals) - k)
                delta = recent_mean - base_mean
                pct_shift = abs(delta) / half_tol * 100.0
                if abs(delta) >= 0.15 or pct_shift >= 18.0:
                    near_ev = next(
                        (e for e in reversed(process_events) if (not e["area"] or e["area"] == pt["area"])),
                        None,
                    )
                    hint = f"近 {k} 台均值较基线{'正向漂移' if delta > 0 else '负向漂移'} {abs(delta):.3f}mm，疑似夹具松动或换模偏置"
                    if near_ev:
                        hint += f"（邻近工艺事件：{near_ev['short_label']} · {near_ev['title']}）"
                    change_points.append({
                        "point_id": pt["id"], "point_code": pt["point_code"], "desc": pt["feature_desc"],
                        "area": pt["area"], "axis": pt["axis"], "kpc_level": pt["kpc_level"],
                        "base_mean": round(base_mean, 3), "recent_mean": round(recent_mean, 3),
                        "delta_mean": round(delta, 3), "pct_tol": round(pct_shift, 1),
                        "recent_k": k, "last1": round(vals[-1], 3),
                        "matched_event": {
                            "id": near_ev["id"], "title": near_ev["title"],
                            "short_label": near_ev["short_label"], "event_time": near_ev["event_time"],
                        } if near_ev else None,
                        "hint": hint,
                    })

            # 1b. Drift forecast alert (remaining cycles before OOT)
            from spc_engine import compute_drift_forecast
            fc = compute_drift_forecast(recs, pt["upp_tol"], pt["low_tol"], pt["tol_type"], horizon=8)
            if fc["risk_level"] in ("IMMINENT", "WARNING", "ALREADY_OOT"):
                near_ev = next(
                    (e for e in reversed(process_events) if (not e["area"] or e["area"] == pt["area"])),
                    None,
                )
                forecast_alerts.append({
                    "point_id": pt["id"], "point_code": pt["point_code"], "desc": pt["feature_desc"],
                    "area": pt["area"], "axis": pt["axis"], "kpc_level": pt["kpc_level"],
                    "risk_level": fc["risk_level"], "cycles_to_oot": fc["cycles_to_oot"],
                    "slope_per_unit": fc["slope_per_unit"], "target_limit": fc["target_limit"],
                    "target_limit_label": fc["target_limit_label"], "last1": round(vals[-1], 3),
                    "matched_event": near_ev["title"] if near_ev else "",
                    "hint": fc["summary"],
                })

            # 2. Shift disparity (A班 vs B班)
            a_vals = [float(r["val"]) for r in recs if r["shift"] == "A班"]
            b_vals = [float(r["val"]) for r in recs if r["shift"] == "B班"]
            if len(a_vals) >= 3 and len(b_vals) >= 3:
                ma = sum(a_vals) / len(a_vals)
                mb = sum(b_vals) / len(b_vals)
                diff = ma - mb
                if abs(diff) >= 0.08:
                    shift_diffs.append({
                        "point_id": pt["id"], "point_code": pt["point_code"], "desc": pt["feature_desc"],
                        "area": pt["area"], "axis": pt["axis"],
                        "mean_a": round(ma, 3), "mean_b": round(mb, 3),
                        "delta_ab": round(diff, 3), "abs_delta": round(abs(diff), 3),
                        "hint": f"{'A班' if diff > 0 else 'B班'}均值偏高 {abs(diff):.3f}mm，建议核查换班夹紧参数与节拍差异",
                    })

        change_points.sort(key=lambda x: abs(x["delta_mean"]), reverse=True)
        shift_diffs.sort(key=lambda x: x["abs_delta"], reverse=True)

        # 3. LH vs RH spatial symmetry imbalance
        lh_pts = [p for p in pts if p["nom_y"] < -80 and p["id"] in pt_stats]
        rh_pts = [p for p in pts if p["nom_y"] > 80 and p["id"] in pt_stats]
        symmetry_issues = []
        used_rh: Set[str] = set()
        for lp in lh_pts:
            best_rp = None
            best_dist = 1e9
            for rp in rh_pts:
                if rp["id"] in used_rh or rp["axis"] != lp["axis"]:
                    continue
                dist = abs(lp["nom_x"] - rp["nom_x"]) + abs(lp["nom_z"] - rp["nom_z"]) + abs(abs(lp["nom_y"]) - abs(rp["nom_y"]))
                if dist < best_dist and dist < 420.0:
                    best_dist = dist
                    best_rp = rp
            if best_rp:
                used_rh.add(best_rp["id"])
                sl, sr = pt_stats[lp["id"]], pt_stats[best_rp["id"]]
                asym = abs(abs(sl["mean"]) - abs(sr["mean"]))
                last_asym = abs(abs(sl["last1"]) - abs(sr["last1"]))
                if asym >= 0.12 or last_asym >= 0.25:
                    symmetry_issues.append({
                        "lh_id": lp["id"], "lh_code": lp["point_code"], "lh_mean": round(sl["mean"], 3), "lh_last": round(sl["last1"], 3),
                        "rh_id": best_rp["id"], "rh_code": best_rp["point_code"], "rh_mean": round(sr["mean"], 3), "rh_last": round(sr["last1"], 3),
                        "area": lp["area"], "axis": lp["axis"],
                        "asym_mean": round(asym, 3), "asym_last": round(last_asym, 3),
                        "hint": f"{'左侧' if abs(sl['mean']) > abs(sr['mean']) else '右侧'}偏移明显大于镜像侧 ({asym:.3f}mm)，疑似单侧定位销磨损或压紧力失衡",
                    })
        symmetry_issues.sort(key=lambda x: max(x["asym_mean"], x["asym_last"] * 0.7), reverse=True)

        # 4. Top Co-Variation clusters among highest-variation / OOT candidate points (fast O(K^2), K<=45)
        ranked_ids = sorted(
            pt_stats.keys(),
            key=lambda pid: (pt_stats[pid]["oot_rate"] * 3.0 + pt_stats[pid]["std"]),
            reverse=True,
        )[:45]
        covar_pairs = []
        for i in range(len(ranked_ids)):
            p1_id = ranked_ids[i]
            s1 = pt_series_by_vin[p1_id]
            for j in range(i + 1, len(ranked_ids)):
                p2_id = ranked_ids[j]
                s2 = pt_series_by_vin[p2_id]
                common_vins = [v for v in s1 if v in s2]
                if len(common_vins) < 6:
                    continue
                r = pearson_r([s1[v] for v in common_vins], [s2[v] for v in common_vins])
                if r is not None and abs(r) >= 0.68:
                    pt1, pt2 = pt_stats[p1_id]["pt"], pt_stats[p2_id]["pt"]
                    covar_pairs.append({
                        "p1_id": p1_id, "p1_code": pt1["point_code"], "p1_area": pt1["area"],
                        "p2_id": p2_id, "p2_code": pt2["point_code"], "p2_area": pt2["area"],
                        "r": r, "abs_r": abs(r), "common_n": len(common_vins),
                        "hint": f"两测点呈{'同向正相关' if r > 0 else '反向负相关'} (r={r:+.2f})，高度疑似共享同一上游夹具/分总成定位源",
                    })
        covar_pairs.sort(key=lambda x: x["abs_r"], reverse=True)

        oot_total = sum(1 for s in pt_stats.values() if s["oot_rate"] > 0)
        rank_map = {"IMMINENT": 0, "WARNING": 1, "ALREADY_OOT": 2}
        forecast_alerts.sort(
            key=lambda x: (rank_map.get(x["risk_level"], 9), x["cycles_to_oot"] if x["cycles_to_oot"] is not None else 999)
        )
        return {
            "object_id": object_id,
            "summary": {
                "scanned_points": len(pt_stats),
                "oot_points": oot_total,
                "change_point_count": len(change_points),
                "symmetry_count": len(symmetry_issues),
                "shift_diff_count": len(shift_diffs),
                "covar_count": len(covar_pairs),
                "forecast_count": len(forecast_alerts),
                "event_count": len(process_events),
            },
            "change_points": change_points[:15],
            "symmetry_issues": symmetry_issues[:15],
            "shift_diffs": shift_diffs[:15],
            "covar_pairs": covar_pairs[:15],
            "forecast_alerts": forecast_alerts[:15],
            "process_events": process_events,
        }

    def get_point_correlations(
        self,
        user: Dict[str, Any],
        object_id: str,
        point_id: str,
        min_r: float = 0.62,
        top_k: int = 10,
        window_n=0,
        shift="ALL",
        **scope,
    ) -> Dict[str, Any]:
        self.check_object_scope(user, object_id)
        candidates = [v["vin"] for v in self._samples(object_id, shift, window_n, **scope)[1]]
        vin_set = set(candidates)
        pts = self.list_points(user, object_id)
        pt_map = {p["id"]: p for p in pts}
        if point_id not in pt_map:
            raise AppError(404, "测点不存在")
        grouped = window.records(self.conn, object_id, shift, vin_set, scope=scope)
        src_recs = [r for r in grouped.get(point_id, []) if not r["is_outlier"] and r["vin"] in vin_set]
        src_map = {r["vin"]: float(r["val"]) for r in src_recs}
        matches = []
        for pt in pts:
            if pt["id"] == point_id:
                continue
            other_map = {r["vin"]: float(r["val"]) for r in grouped.get(pt["id"], []) if not r["is_outlier"]}
            common = [v for v in src_map if v in other_map]
            if len(common) < 6:
                continue
            r = pearson_r([src_map[v] for v in common], [other_map[v] for v in common])
            if r is not None and abs(r) >= min_r:
                matches.append({
                    "point_id": pt["id"], "point_code": pt["point_code"], "feature_desc": pt["feature_desc"],
                    "area": pt["area"], "axis": pt["axis"], "pos3d": pt["pos3d"],
                    "r": r, "abs_r": abs(r), "common_n": len(common),
                })
        matches.sort(key=lambda x: x["abs_r"], reverse=True)
        src_pt = pt_map[point_id]
        return {
            "source": {"id": src_pt["id"], "point_code": src_pt["point_code"], "pos3d": src_pt["pos3d"], "area": src_pt["area"]},
            "correlations": matches[:top_k],
        }

    # --- Multi-Point Overlay Trend Comparison (#7) ---
    def compare_points(
        self,
        user: Dict[str, Any],
        object_id: str,
        point_ids: List[str],
        window_n: int = 0,
        shift: str = "ALL",
        **scope,
    ) -> Dict[str, Any]:
        self.check_object_scope(user, object_id)
        candidates = [v["vin"] for v in self._samples(object_id, shift, window_n, **scope)[1]]
        vin_set = set(candidates)
        clean_ids = [pid for pid in point_ids if pid][:6]
        if len(clean_ids) < 2:
            raise AppError(422, "多测点叠加对比至少需要选择 2 个测点")
        pts = {p["id"]: p for p in self.list_points(user, object_id)}
        grouped = window.records(self.conn, object_id, shift, vin_set, clean_ids, scope=scope)

        vin_order = candidates
        series = []
        for pid in clean_ids:
            pt = pts.get(pid)
            if not pt:
                continue
            recs = [r for r in grouped.get(pid, []) if not r["is_outlier"] and r["vin"] in vin_set]
            by_vin = {}
            for r in recs:
                by_vin[r["vin"]] = float(r["val"])
            spc = compute_spc(recs, pt["upp_tol"], pt["low_tol"], pt["tol_type"])
            series.append({
                "point_id": pid, "point_code": pt["point_code"], "feature_desc": pt["feature_desc"],
                "area": pt["area"], "axis": pt["axis"], "upp_tol": pt["upp_tol"], "low_tol": pt["low_tol"],
                "spc": spc, "values_by_vin": by_vin,
            })

        # Pairwise Pearson correlation matrix
        matrix = []
        for i, s1 in enumerate(series):
            row = []
            for j, s2 in enumerate(series):
                if i == j:
                    row.append(1.0)
                else:
                    common = [v for v in vin_order if v in s1["values_by_vin"] and v in s2["values_by_vin"]]
                    r = pearson_r([s1["values_by_vin"][v] for v in common], [s2["values_by_vin"][v] for v in common]) if len(common) >= 4 else None
                    row.append(r)
            matrix.append(row)

        return {"object_id": object_id, "vins": vin_order, "series": series, "correlation_matrix": matrix}

    # --- Global Command Palette Search (⌘K, #4) ---
    def global_search(self, user: Dict[str, Any], query: str, object_id: Optional[str] = None) -> Dict[str, Any]:
        q = (query or "").strip()
        allowed = user["allowed_object_ids"]
        if not allowed:
            return {"query": q, "points": [], "vins": [], "functional_dims": [], "alerts": []}
        ph = ",".join("?" for _ in allowed)
        like = f"%{q}%"

        # 1. Points
        pt_rows = self.conn.execute(
            f"""SELECT mp.id, mp.object_id, mp.point_code, mp.feature_desc, mp.area, mp.axis, mp.kpc_level, oo.name AS obj_name
                FROM measurement_points mp
                JOIN org_objects oo ON mp.object_id = oo.id
                WHERE mp.object_id IN ({ph})
                  AND (? = '' OR mp.point_code LIKE ? OR mp.feature_desc LIKE ? OR mp.area LIKE ?)
                ORDER BY CASE WHEN mp.object_id = ? THEN 0 ELSE 1 END, mp.point_code ASC
                LIMIT 15""",
            [*allowed, q, like, like, like, object_id or ""],
        ).fetchall()

        # 2. VINs
        vin_rows = self.conn.execute(
            f"""SELECT mv.vin, mv.object_id, oo.name AS obj_name, MAX(mv.measure_time) AS last_time, MAX(mv.shift) AS shift,
                       COUNT(*) AS pt_count,
                       SUM(CASE WHEN mv.is_outlier=0 AND is_oot(mv.deviation,mp.upp_tol,mp.low_tol,mp.tol_type) THEN 1 ELSE 0 END) AS oot_count
                FROM current_values mv
                JOIN measurement_points mp ON mv.point_id = mp.id
                JOIN org_objects oo ON mv.object_id = oo.id
                WHERE mv.object_id IN ({ph}) AND mv.is_revoked=0 AND mv.is_superseded=0
                  AND (? = '' OR mv.vin LIKE ?)
                GROUP BY mv.vin, mv.object_id
                ORDER BY last_time DESC
                LIMIT 10""",
            [*allowed, q, like],
        ).fetchall()

        # 3. Functional Dimensions
        fd_rows = self.conn.execute(
            f"""SELECT fd.id, fd.object_id, fd.func_code, fd.name, fd.area, fd.calc_type, oo.name AS obj_name
                FROM functional_dimensions fd
                JOIN org_objects oo ON fd.object_id = oo.id
                WHERE fd.object_id IN ({ph})
                  AND (? = '' OR fd.func_code LIKE ? OR fd.name LIKE ? OR fd.area LIKE ?)
                LIMIT 8""",
            [*allowed, q, like, like, like],
        ).fetchall()

        # 4. Alerts
        alt_rows = self.conn.execute(
            f"""SELECT id, object_id, point_id, feature, area, vin, severity, status, deviation
                FROM dimension_alerts
                WHERE object_id IN ({ph})
                  AND (? = '' OR id LIKE ? OR feature LIKE ? OR vin LIKE ? OR area LIKE ?)
                ORDER BY updated_at DESC
                LIMIT 8""",
            [*allowed, q, like, like, like, like],
        ).fetchall()

        return {
            "query": q,
            "points": [dict(r) for r in pt_rows],
            "vins": [dict(r) for r in vin_rows],
            "functional_dims": [dict(r) for r in fd_rows],
            "alerts": [dict(r) for r in alt_rows],
        }

    # --- Viewpoint Bookmarks / Analysis Snapshots (#6) ---
    def list_bookmarks(self, user: Dict[str, Any], object_id: str) -> List[Dict[str, Any]]:
        self.check_object_scope(user, object_id)
        rows = self.conn.execute(
            "SELECT * FROM viewpoint_bookmarks WHERE object_id=? ORDER BY created_at DESC", (object_id,)
        ).fetchall()
        out = []
        for r in rows:
            d = dict(r)
            d["state"] = json.loads(d.pop("state_json"))
            out.append(d)
        return out

    @atomic
    def create_bookmark(self, user: Dict[str, Any], object_id: str, name: str, state_obj: Dict[str, Any]) -> Dict[str, Any]:
        self.check_object_scope(user, object_id)
        if user["role_id"] == "sqe":
            raise AppError(403, "外协 SQE 仅允许查看")
        nm = (name or "").strip()
        if not nm:
            raise AppError(422, "分析快照名称不能为空")
        bid = f"bm_{uuid.uuid4().hex[:8]}"
        ts = now_str()
        self.conn.execute(
            "INSERT INTO viewpoint_bookmarks (id, object_id, name, state_json, created_by, created_at) VALUES (?, ?, ?, ?, ?, ?)",
            (bid, object_id, nm, json.dumps(state_obj or {}, ensure_ascii=False), user["username"], ts),
        )
        self.write_audit(user, "BOOKMARK_CREATE", "viewpoint_bookmarks", bid, f"保存 3D 分析视角快照「{nm}」")
        return {"id": bid, "object_id": object_id, "name": nm, "state": state_obj or {}, "created_by": user["username"], "created_at": ts}

    @atomic
    def delete_bookmark(self, user: Dict[str, Any], bookmark_id: str) -> Dict[str, Any]:
        row = self.conn.execute("SELECT * FROM viewpoint_bookmarks WHERE id=?", (bookmark_id,)).fetchone()
        if not row:
            raise AppError(404, "分析快照不存在")
        self.check_object_scope(user, row["object_id"])
        if user["role_id"] == "sqe" or (user["username"] != row["created_by"] and user["role_id"] != "admin"):
            raise AppError(403, "仅可删除本人的分析快照")
        self.write_audit(user, "BOOKMARK_DELETE", "viewpoint_bookmarks", bookmark_id, "删除分析快照")
        self.conn.execute("DELETE FROM viewpoint_bookmarks WHERE id=?", (bookmark_id,))
        return {"deleted": bookmark_id}
