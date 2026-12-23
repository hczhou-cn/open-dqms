"""Scoped overrides. Resolve once per object and cache by (area, KPC) during evaluation."""
import json
import math

import alert_delivery
from service_core import AppError, atomic, now_str

LIMITS = {
    "warning_pct": (1, 100), "purple_pct": (100, 1000),
    "run_length": (2, 10), "window_n": (5, 100), "cpk_min": (0.0001, 5),
    "pass_min": (0, 100), "drift_n": (3, 100), "drift_delta": (0.000001, 10000),
}
OPTIONS = {"run_severity": ("RED", "PURPLE"), "batch_severity": ("YELLOW", "RED"),
           "drift_severity": ("YELLOW", "RED", "PURPLE")}
FIELDS = (*LIMITS, *OPTIONS, "drift_enabled")
LEVELS = ("global", "vehicle", "object", "kpc", "area", "area_kpc")


def validate(params, level):
    if not isinstance(params, dict) or set(params).difference(FIELDS):
        raise AppError(422, "存在未知规则参数")
    if level in ("area", "kpc", "area_kpc") and "pass_min" in params:
        raise AppError(422, "单车合格率适用于全局、车型或整个测量对象")
    for name, val in params.items():
        if name in LIMITS:
            lo, hi = LIMITS[name]
            valid = type(val) in (int, float) and lo <= val <= hi and math.isfinite(val)
            if name in ("run_length", "window_n", "drift_n"):
                valid = valid and type(val) is int
        elif name in OPTIONS:
            valid = val in OPTIONS[name]
        else:
            valid = type(val) is bool
        if not valid:
            raise AppError(422, f"报警规则参数不合法：{name}")


class Profiles:
    def __init__(self, conn, oid, cfg=None):
        self.oid = oid
        self.vehicle = conn.execute("SELECT vehicle FROM org_objects WHERE id=?", (oid,)).fetchone()[0]
        cfg = cfg or alert_delivery.settings(conn)
        self.revision = cfg["rules_revision"]
        self.defaults = {name: cfg[name] for name in FIELDS}
        self.rows = {}
        for r in conn.execute("""SELECT * FROM alert_profiles WHERE
                (level='vehicle' AND target=?) OR (level!='vehicle' AND target=?)""", (self.vehicle, oid)):
            self.rows[(r["level"], r["area"], r["kpc"])] = dict(
                level=r["level"], area=r["area"], kpc=r["kpc"], enabled=bool(r["enabled"]),
                params=json.loads(r["params"]), updated_at=r["updated_at"])
        self.cache = {}

    def resolve(self, point=None):
        area, kpc = (point["area"], point["kpc_level"]) if point is not None else ("", "")
        if (area, kpc) not in self.cache:
            values = self.defaults.copy()
            sources = dict.fromkeys(values, "global")
            for key in (("vehicle", "", ""), ("object", "", ""), ("kpc", "", kpc),
                        ("area", area, ""), ("area_kpc", area, kpc)):
                row = self.rows.get(key)
                if row and row["enabled"]:
                    values.update(row["params"])
                    sources.update(dict.fromkeys(row["params"], key[0]))
            self.cache[area, kpc] = dict(values, sources=sources)
        return self.cache[area, kpc]


class RuleCenter:
    def rule_center(self, user, oid, draft=None):
        if not any(user["perms"].get(k) for k in ("view3d", "viewAnalytics", "ackAlert", "editMasterData",
                                                   "editFuncDim", "manageRbac")):
            raise AppError(403, "无权查看报警规则")
        self.check_object_scope(user, oid)
        profiles = Profiles(self.conn, oid)
        points = self.conn.execute("""SELECT id,point_code,area,kpc_level FROM measurement_points
            WHERE object_id=? AND status='ACTIVE' ORDER BY point_code""", (oid,)).fetchall()
        allowed = set(user["allowed_object_ids"])
        editable = []
        if user["role_id"] == "admin" and user["perms"].get("manageRbac"):
            editable = list(LEVELS)
            for r in self.conn.execute("SELECT id,vehicle FROM org_objects"):
                if r["id"] not in allowed:
                    editable = [v for v in editable if v != "global" and
                                (v != "vehicle" or r["vehicle"] != profiles.vehicle)]
        result = dict(object_id=oid, vehicle=profiles.vehicle, revision=profiles.revision, editable=editable,
                      defaults=profiles.defaults, profiles=list(profiles.rows.values()),
                      points=[dict(p) for p in points])
        if draft is None:
            return result

        level = draft.get("level")
        area, kpc = draft.get("area", ""), draft.get("kpc", "")
        if level not in LEVELS or not isinstance(area, str) or not isinstance(kpc, str):
            raise AppError(422, "规则范围不合法")
        if bool(area) != (level in ("area", "area_kpc")) or bool(kpc) != (level in ("kpc", "area_kpc")):
            raise AppError(422, "请核对区域及 KPC 范围")
        key = (level, area, kpc)
        matched = [p for p in points if (not area or area == p["area"]) and (not kpc or kpc == p["kpc_level"])]
        if (area or kpc) and not matched and key not in profiles.rows:
            raise AppError(422, "所选区域或 KPC 无对应测点")
        if draft.get("revision") != profiles.revision or draft.get("vehicle") != profiles.vehicle:
            raise AppError(409, "规则或对象归属已变化，请刷新后重试")
        params = draft.get("params")
        validate(params, level)
        enabled = draft.get("enabled", True)
        if type(enabled) is not bool or (level == "global" and not enabled):
            raise AppError(422, "全局默认规则不可停用，启用状态必须为布尔值")
        before = profiles.defaults.copy() if level == "global" else profiles.rows.get(key)
        if level == "global":
            profiles.defaults.update(params)
        else:
            profiles.rows[key] = dict(level=level, area=area, kpc=kpc, params=params, enabled=enabled)
        return profiles, matched, editable, key, before

    def preview_rules(self, user, oid, draft):
        import alert_rules
        if not isinstance(draft, dict):
            raise AppError(422, "缺少规则设置")
        profiles, matched, _, _, _ = self.rule_center(user, oid, draft)
        signal = alert_rules.monitor(self.conn, oid, None, profiles, {p["id"] for p in matched})
        combinations = {}
        for point in matched:
            key = point["area"], point["kpc_level"]
            if key not in combinations:
                combinations[key] = dict(area=key[0], kpc=key[1], count=0, sample=point["point_code"],
                                         effective=profiles.resolve(point))
            combinations[key]["count"] += 1
        return dict(signal=signal, matched=len(matched), combinations=list(combinations.values()),
                    object_rules=profiles.resolve())

    @atomic
    def save_rules(self, user, oid, draft):
        self.check_perm(user, "manageRbac", "报警规则配置")
        if not isinstance(draft, dict):
            raise AppError(422, "缺少规则设置")
        profiles, _, editable, key, before = self.rule_center(user, oid, draft)
        level, area, kpc = key
        if level not in editable:
            raise AppError(403, "无权修改此范围的报警规则")
        target = profiles.vehicle if level == "vehicle" else oid
        if level == "global":
            target = "global"
            after = profiles.defaults
            columns = ", ".join(name + "=?" for name in FIELDS)
            self.conn.execute("UPDATE monitoring SET " + columns + " WHERE id=1",
                              [after[name] for name in FIELDS])
        else:
            after = profiles.rows[key]
            args = (level, target, area, kpc)
            if after["params"]:
                self.conn.execute("""INSERT INTO alert_profiles VALUES(?,?,?,?,?,?,?,?)
                    ON CONFLICT(level,target,area,kpc) DO UPDATE SET enabled=excluded.enabled,
                    params=excluded.params, updated_by=excluded.updated_by, updated_at=excluded.updated_at""",
                    (*args, after["enabled"], json.dumps(after["params"]), user["username"], now_str()))
            else:
                self.conn.execute("DELETE FROM alert_profiles WHERE level=? AND target=? AND area=? AND kpc=?", args)
                after = None
        self.conn.execute("UPDATE monitoring SET rules_revision=rules_revision+1 WHERE id=1")
        self.write_audit(user, "ALERT_RULE_UPDATE", "alert_profiles", target,
                         f"报警规则 {level} · {area} · {kpc} · 版本 {profiles.revision + 1}", before, after)
        return self.rule_center(user, oid)
