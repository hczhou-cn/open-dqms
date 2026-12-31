"""Advanced Metrology Engineering Service (Schema v12):
- P0-1: Process / Equipment Change Event Log & SPC Timeline Overlay
- P0-2: Upstream-Downstream BOM Tree & Cross-Process Error Contribution Attribution
- P1-3: Lightweight MSA (AIAG 4th Ed Gauge R&R ANOVA/Range & OEM-vs-Supplier Bilateral Bias)
- P1-4: Immutable Baseline Version Lock (CAD + MP Specs + FD Fingerprint) & Drift Forecast Engine
"""

from __future__ import annotations

import hashlib
import json
import math
import sqlite3
import uuid
from collections import defaultdict
from typing import Any, Dict, List, Optional, Tuple

from service_core import AppError, atomic, now_str
from spc_engine import compute_drift_forecast, compute_spc, is_oot, pearson_r


EVENT_TYPE_META: Dict[str, Dict[str, str]] = {
    "DIE_CHANGE": {"label": "换模 / 模芯维护", "short": "换模", "color": "#0284c7"},
    "COIL_BATCH": {"label": "钢卷 / 材料换批", "short": "换料", "color": "#7c3aed"},
    "FIXTURE_ADJUST": {"label": "夹具 / 定位销调整", "short": "调夹具", "color": "#0f766e"},
    "ELECTRODE_DRESS": {"label": "焊枪电极修磨 / 更换", "short": "修磨电极", "color": "#b45309"},
    "PM_MAINT": {"label": "设备保养 / 标定", "short": "设备标定", "color": "#475569"},
    "PROCESS_PARAM": {"label": "工艺参数调整", "short": "改参数", "color": "#0369a1"},
    "SUPPLIER_LOT": {"label": "外协件换批", "short": "外协换批", "color": "#be123c"},
    "OTHER": {"label": "其他现场变更", "short": "变更", "color": "#64748b"},
}

BOM_RELATION_META: Dict[str, str] = {
    "DIRECT_TRANSFER": "直接几何传递",
    "DATUM_RPS": "主定位基准 (RPS) 传递",
    "STACKUP": "公差链叠加传递",
    "MATING_GAP": "配合间隙 / 面差关联",
}

# Student-t critical values for two-sided 95% confidence (alpha = 0.05)
_T_CRIT_95 = {
    1: 12.706, 2: 4.303, 3: 3.182, 4: 2.776, 5: 2.571,
    6: 2.447, 7: 2.365, 8: 2.306, 9: 2.262, 10: 2.228,
    11: 2.201, 12: 2.179, 13: 2.160, 14: 2.145, 15: 2.131,
    16: 2.120, 17: 2.110, 18: 2.101, 19: 2.093, 20: 2.086,
    25: 2.060, 30: 2.042,
}

# Control chart D4 constants for subgroup size r = 2..10
_D4_TABLE = {2: 3.267, 3: 2.574, 4: 2.282, 5: 2.114, 6: 2.004, 7: 1.924, 8: 1.864, 9: 1.816, 10: 1.777}
_D2_TABLE = {2: 1.128, 3: 1.693, 4: 2.059, 5: 2.326, 6: 2.534, 7: 2.704, 8: 2.847, 9: 2.970, 10: 3.078}


def _t_crit(df: int) -> float:
    if df <= 0:
        return 1.96
    if df in _T_CRIT_95:
        return _T_CRIT_95[df]
    if df > 30:
        return 1.96
    lower = max(k for k in _T_CRIT_95 if k < df)
    return _T_CRIT_95[lower]


def _solve_linear_system(a: List[List[float]], b: List[float]) -> Optional[List[float]]:
    """Pure-Python Gaussian elimination with partial pivoting for small k x k normal equations."""
    n = len(b)
    if n == 0:
        return []
    mat = [row[:] + [b[i]] for i, row in enumerate(a)]
    for col in range(n):
        pivot = max(range(col, n), key=lambda r: abs(mat[r][col]))
        if abs(mat[pivot][col]) < 1e-12:
            return None
        if pivot != col:
            mat[col], mat[pivot] = mat[pivot], mat[col]
        div = mat[col][col]
        for j in range(col, n + 1):
            mat[col][j] /= div
        for r in range(n):
            if r == col:
                continue
            factor = mat[r][col]
            if abs(factor) > 1e-15:
                for j in range(col, n + 1):
                    mat[r][j] -= factor * mat[col][j]
    return [mat[i][n] for i in range(n)]


def compute_grr_study(raw: Dict[str, Any], tolerance_span: float) -> Dict[str, Any]:
    """AIAG MSA 4th Edition Two-Way ANOVA + Average/Range Gauge R&R computation."""
    operators = [str(o).strip() for o in (raw.get("operators") or []) if str(o).strip()]
    parts = [str(p).strip() for p in (raw.get("parts") or []) if str(p).strip()]
    values = raw.get("values") or []
    if len(operators) < 2 or len(parts) < 2:
        raise AppError(422, "GR&R 研究至少需要 2 名评价人（或 2 台设备）和 2 个零件样本")
    k = len(operators)
    n = len(parts)
    if len(values) != k:
        raise AppError(422, f"评价人数据维度不匹配：期望 {k} 组，实际 {len(values)} 组")

    r = 0
    cube: List[List[List[float]]] = []
    for oi in range(k):
        op_rows = values[oi]
        if not isinstance(op_rows, list) or len(op_rows) != n:
            raise AppError(422, f"评价人 {operators[oi]} 的零件数不匹配：期望 {n}")
        op_clean = []
        for pi in range(n):
            trials = op_rows[pi]
            if not isinstance(trials, list) or len(trials) < 2:
                raise AppError(422, f"评价人 {operators[oi]} / 零件 {parts[pi]} 至少需要 2 次重复测量")
            if r == 0:
                r = len(trials)
            elif len(trials) != r:
                raise AppError(422, "所有评价人与零件的重复测量次数必须一致")
            nums = []
            for v in trials:
                try:
                    fv = float(v)
                except (TypeError, ValueError):
                    raise AppError(422, "GR&R 测量值必须为有效数字")
                if not math.isfinite(fv):
                    raise AppError(422, "GR&R 测量值不能包含无穷或 NaN")
                nums.append(fv)
            op_clean.append(nums)
        cube.append(op_clean)

    total_n = k * n * r
    all_vals = [v for op in cube for pt in op for v in pt]
    grand_mean = sum(all_vals) / total_n

    op_means = [sum(v for pt in cube[oi] for v in pt) / (n * r) for oi in range(k)]
    part_means = [sum(cube[oi][pi][ti] for oi in range(k) for ti in range(r)) / (k * r) for pi in range(n)]
    cell_means = [[sum(cube[oi][pi]) / r for pi in range(n)] for oi in range(k)]
    cell_ranges = [[max(cube[oi][pi]) - min(cube[oi][pi]) for pi in range(n)] for oi in range(k)]

    # Two-Way ANOVA sums of squares
    ss_part = k * r * sum((pm - grand_mean) ** 2 for pm in part_means)
    ss_op = n * r * sum((om - grand_mean) ** 2 for om in op_means)
    ss_inter = r * sum(
        (cell_means[oi][pi] - op_means[oi] - part_means[pi] + grand_mean) ** 2
        for oi in range(k) for pi in range(n)
    )
    ss_equip = sum(
        (cube[oi][pi][ti] - cell_means[oi][pi]) ** 2
        for oi in range(k) for pi in range(n) for ti in range(r)
    )
    ss_total = ss_part + ss_op + ss_inter + ss_equip

    df_part = n - 1
    df_op = k - 1
    df_inter = (n - 1) * (k - 1)
    df_equip = k * n * (r - 1)

    ms_part = ss_part / df_part if df_part > 0 else 0.0
    ms_op = ss_op / df_op if df_op > 0 else 0.0
    ms_inter = ss_inter / df_inter if df_inter > 0 else 0.0
    ms_equip = ss_equip / df_equip if df_equip > 0 else 0.0

    # Pool interaction into error if interaction variance is negligible (F < 2.0 heuristic)
    f_inter = (ms_inter / ms_equip) if ms_equip > 1e-12 else 0.0
    if f_inter >= 2.0 and df_inter > 0:
        var_repeat = ms_equip
        var_inter = max(0.0, (ms_inter - ms_equip) / r)
        var_op = max(0.0, (ms_op - ms_inter) / (n * r))
        var_part = max(0.0, (ms_part - ms_inter) / (k * r))
    else:
        ms_pooled = (ss_inter + ss_equip) / max(1, df_inter + df_equip)
        var_repeat = ms_pooled
        var_inter = 0.0
        var_op = max(0.0, (ms_op - ms_pooled) / (n * r))
        var_part = max(0.0, (ms_part - ms_pooled) / (k * r))

    var_repro = var_op + var_inter
    var_grr = var_repeat + var_repro
    var_total = var_grr + var_part

    sv_ev = 6.0 * math.sqrt(var_repeat)
    sv_av = 6.0 * math.sqrt(var_repro)
    sv_grr = 6.0 * math.sqrt(var_grr)
    sv_pv = 6.0 * math.sqrt(var_part)
    sv_tv = 6.0 * math.sqrt(var_total)

    pct_ev_tv = (sv_ev / sv_tv * 100.0) if sv_tv > 1e-12 else 0.0
    pct_av_tv = (sv_av / sv_tv * 100.0) if sv_tv > 1e-12 else 0.0
    pct_grr_tv = (sv_grr / sv_tv * 100.0) if sv_tv > 1e-12 else 0.0
    pct_pv_tv = (sv_pv / sv_tv * 100.0) if sv_tv > 1e-12 else 0.0

    tol = max(float(tolerance_span or 0.0), 1e-6)
    pct_grr_tol = (sv_grr / tol) * 100.0
    pct_ev_tol = (sv_ev / tol) * 100.0
    pct_av_tol = (sv_av / tol) * 100.0

    ndc = int(math.floor(1.41 * (sv_pv / sv_grr))) if sv_grr > 1e-12 else 99
    ndc = max(1, min(99, ndc))

    # Range chart diagnostics
    r_bar = sum(cell_ranges[oi][pi] for oi in range(k) for pi in range(n)) / (k * n)
    d4 = _D4_TABLE.get(r, 2.114)
    d2 = _D2_TABLE.get(r, 1.693)
    ucl_r = d4 * r_bar
    oot_ranges = sum(1 for oi in range(k) for pi in range(n) if cell_ranges[oi][pi] > ucl_r + 1e-9)
    ev_range = 6.0 * (r_bar / d2) if d2 > 0 else sv_ev
    xbar_diff = max(op_means) - min(op_means)

    # AIAG 4th Edition decision criterion (focus on %GRR/TV, cross-check %GRR/Tol when TV is tight)
    key_pct = min(pct_grr_tv, pct_grr_tol) if sv_tv < tol * 0.25 else pct_grr_tv
    if key_pct < 10.0 and ndc >= 5 and oot_ranges == 0:
        verdict = "PASS"
        verdict_text = "测量系统合格 (%GR&R < 10% 且 ndc ≥ 5)，可用于过程控制与数据定责"
    elif key_pct <= 30.0:
        verdict = "MARGINAL"
        verdict_text = "测量系统临界可接受 (10% ≤ %GR&R ≤ 30%)，建议排查重复性/夹紧一致性后再用于严格定责"
    else:
        verdict = "FAIL"
        verdict_text = "测量系统不合格 (%GR&R > 30%)，当前测量变差过高，须先整改夹具定位或测头标定"

    dominant = "重复性 (EV · 设备自身波动)" if sv_ev >= sv_av else "再现性 (AV · 人员/设备间差异)"
    return {
        "method": "AIAG MSA 4th Ed (ANOVA)",
        "counts": {"operators": k, "parts": n, "trials": r, "total": total_n},
        "grand_mean": round(grand_mean, 4),
        "ev": round(sv_ev, 4),
        "av": round(sv_av, 4),
        "grr": round(sv_grr, 4),
        "pv": round(sv_pv, 4),
        "tv": round(sv_tv, 4),
        "ev_range_check": round(ev_range, 4),
        "pct_ev_tv": round(pct_ev_tv, 2),
        "pct_av_tv": round(pct_av_tv, 2),
        "pct_grr_tv": round(pct_grr_tv, 2),
        "pct_pv_tv": round(pct_pv_tv, 2),
        "pct_grr_tol": round(pct_grr_tol, 2),
        "pct_ev_tol": round(pct_ev_tol, 2),
        "pct_av_tol": round(pct_av_tol, 2),
        "ndc": ndc,
        "r_bar": round(r_bar, 4),
        "ucl_r": round(ucl_r, 4),
        "oot_ranges": oot_ranges,
        "xbar_diff": round(xbar_diff, 4),
        "dominant_source": dominant,
        "operator_means": [{"operator": operators[oi], "mean": round(op_means[oi], 4), "r_avg": round(sum(cell_ranges[oi]) / n, 4)} for oi in range(k)],
        "part_means": [{"part": parts[pi], "mean": round(part_means[pi], 4)} for pi in range(n)],
        "cell_ranges": [
            {"operator": operators[oi], "part": parts[pi], "range": round(cell_ranges[oi][pi], 4), "mean": round(cell_means[oi][pi], 4)}
            for oi in range(k) for pi in range(n)
        ],
        "anova": {
            "ss_part": round(ss_part, 5), "ss_op": round(ss_op, 5),
            "ss_inter": round(ss_inter, 5), "ss_equip": round(ss_equip, 5),
            "ss_total": round(ss_total, 5), "f_inter": round(f_inter, 3),
        },
        "verdict": verdict,
        "verdict_text": verdict_text,
    }


def compute_bilateral_bias(raw: Dict[str, Any], tolerance_span: float) -> Dict[str, Any]:
    """Paired OEM vs Supplier (or Device A vs Device B) bilateral measurement bias & consistency check."""
    oem_label = (raw.get("oem_label") or "主机厂测量 (OEM)").strip()
    sup_label = (raw.get("supplier_label") or "供应商测量 (Tier-1)").strip()
    pairs = raw.get("pairs") or []
    if len(pairs) < 3:
        raise AppError(422, "双边测量比对至少需要 3 件同批次标件的配对数据")

    clean_pairs = []
    oems, sups, diffs = [], [], []
    for idx, p in enumerate(pairs):
        part_name = str(p.get("part") or f"P{idx + 1:02d}").strip()
        try:
            ov = float(p["oem"])
            sv = float(p["supplier"])
        except (KeyError, TypeError, ValueError):
            raise AppError(422, f"第 {idx + 1} 件标件缺少有效的双边实测值")
        if not (math.isfinite(ov) and math.isfinite(sv)):
            raise AppError(422, "双边比对数值必须为有限实数")
        d = ov - sv
        oems.append(ov)
        sups.append(sv)
        diffs.append(d)
        clean_pairs.append({"part": part_name, "oem": round(ov, 4), "supplier": round(sv, 4), "diff": round(d, 4)})

    n = len(diffs)
    mean_bias = sum(diffs) / n
    std_diff = math.sqrt(sum((d - mean_bias) ** 2 for d in diffs) / (n - 1)) if n > 1 else 0.0
    se = std_diff / math.sqrt(n) if n > 0 else 0.0
    tc = _t_crit(n - 1)
    ci_low = mean_bias - tc * se
    ci_high = mean_bias + tc * se
    t_stat = (mean_bias / se) if se > 1e-12 else (99.0 if abs(mean_bias) > 1e-9 else 0.0)
    bias_significant = (ci_low > 0.0) or (ci_high < 0.0)

    tol = max(float(tolerance_span or 0.0), 1e-6)
    bias_pct_tol = abs(mean_bias) / tol * 100.0
    max_abs_diff = max(abs(d) for d in diffs)
    corr_r = pearson_r(oems, sups)

    if bias_pct_tol > 15.0 or (bias_significant and bias_pct_tol > 10.0) or max_abs_diff > tol * 0.25:
        verdict = "FAIL"
        verdict_text = (
            f"双边存在显著系统偏倚 ({mean_bias:+.4f} mm，占公差带 {bias_pct_tol:.1f}%)，"
            f"须先核对「{oem_label}」与「{sup_label}」的 RPS 基准定位、夹紧力及测头标定"
        )
    elif bias_pct_tol > 8.0 or bias_significant:
        verdict = "MARGINAL"
        verdict_text = (
            f"双边存在轻度系统偏倚 ({mean_bias:+.4f} mm，占公差带 {bias_pct_tol:.1f}%)，"
            f"建议在跨厂定责时计入双边基准差或安排联合标定"
        )
    else:
        verdict = "PASS"
        verdict_text = f"双边测量口径一致 (平均偏倚 {mean_bias:+.4f} mm，95% 置信区间包含 0)，可直接用于供需双方定责"

    return {
        "method": "Paired Bilateral Bias (t-Test 95% CI)",
        "oem_label": oem_label,
        "supplier_label": sup_label,
        "n": n,
        "mean_bias": round(mean_bias, 4),
        "std_diff": round(std_diff, 4),
        "se_bias": round(se, 4),
        "t_stat": round(t_stat, 3),
        "t_crit_95": round(tc, 3),
        "ci_low": round(ci_low, 4),
        "ci_high": round(ci_high, 4),
        "bias_significant": bias_significant,
        "bias_pct_tol": round(bias_pct_tol, 2),
        "max_abs_diff": round(max_abs_diff, 4),
        "corr_r": corr_r,
        "oem_mean": round(sum(oems) / n, 4),
        "supplier_mean": round(sum(sups) / n, 4),
        "pairs": clean_pairs,
        "verdict": verdict,
        "verdict_text": verdict_text,
    }


def _compute_spec_snapshot(conn: sqlite3.Connection, object_id: str) -> Dict[str, Any]:
    """Capture deterministic CAD + measurement point + functional dimension specification snapshot."""
    cad = conn.execute(
        "SELECT id, version, file_name, source_format FROM cad_models WHERE object_id=? AND is_active=1 LIMIT 1",
        (object_id,),
    ).fetchone()
    pts = conn.execute(
        """SELECT id, point_code, area, axis, kpc_level, nom_x, nom_y, nom_z, nominal, tol_type, upp_tol, low_tol
           FROM measurement_points WHERE object_id=? AND status='ACTIVE' ORDER BY point_code""",
        (object_id,),
    ).fetchall()
    fds = conn.execute(
        """SELECT id, func_code, name, calc_type, formula_expr, nominal, upp_tol, low_tol
           FROM functional_dimensions WHERE object_id=? ORDER BY func_code""",
        (object_id,),
    ).fetchall()

    cad_info = dict(cad) if cad else {"id": "", "version": "无激活数模", "file_name": "", "source_format": ""}
    pt_specs = [
        {
            "id": p["id"], "code": p["point_code"], "area": p["area"], "axis": p["axis"], "kpc": p["kpc_level"],
            "nom": [round(float(p["nom_x"]), 3), round(float(p["nom_y"]), 3), round(float(p["nom_z"]), 3)],
            "tol_type": p["tol_type"], "upp": round(float(p["upp_tol"]), 4), "low": round(float(p["low_tol"]), 4),
        }
        for p in pts
    ]
    fd_specs = [
        {
            "id": f["id"], "code": f["func_code"], "calc_type": f["calc_type"],
            "formula": f["formula_expr"], "upp": round(float(f["upp_tol"]), 4), "low": round(float(f["low_tol"]), 4),
        }
        for f in fds
    ]
    canonical = json.dumps({"cad_version": cad_info["version"], "points": pt_specs, "fds": fd_specs}, sort_keys=True, ensure_ascii=False)
    spec_hash = hashlib.sha256(canonical.encode("utf-8")).hexdigest()[:16].upper()
    return {
        "cad_model_id": cad_info["id"],
        "cad_version": cad_info["version"],
        "cad_file_name": cad_info["file_name"],
        "point_count": len(pt_specs),
        "fd_count": len(fd_specs),
        "spec_hash": spec_hash,
        "points_digest": {p["code"]: [p["upp"], p["low"], p["tol_type"]] for p in pt_specs},
        "fds_digest": {f["code"]: [f["formula"], f["upp"], f["low"]] for f in fd_specs},
    }


def seed_demo_v12(conn: sqlite3.Connection) -> None:
    """Idempotently populate realistic v12 demo data for Process Events, BOM Links, MSA Studies & Baselines."""
    now = "2026-12-15 10:30:00"
    objs = {r["id"] for r in conn.execute("SELECT id FROM org_objects").fetchall()}

    # 1. Process / Equipment Change Events aligned to the 30-VIN demo timeline (2026-12-01 ~ 2026-12-15)
    if conn.execute("SELECT COUNT(*) FROM process_events").fetchone()[0] == 0:
        demo_events = [
            ("EVT-BIW-01", "obj_biw_cmm", "FIXTURE_ADJUST", "OP40 左侧围夹具定位销微调 (+0.3mm)",
             "2026-12-08 06:30:00", "XDMNOVAS26008116", "Side Area", "OP40-FIX-LH",
             "夜班例行点检发现左侧围 B 柱主定位销磨损，更换加厚 0.3mm 垫片并复紧压紧臂。", "qa.demo"),
            ("EVT-BIW-02", "obj_biw_cmm", "ELECTRODE_DRESS", "主焊机器人 R04 电极帽更换与压力复标",
             "2026-12-11 04:00:00", "XDMNOVAS26008122", "Side Area", "WELD-R04",
             "累计焊点达到 4500 点后批量更换铜铬锆电极帽，焊接压力复标至 3.8 kN。", "qa.demo"),
            ("EVT-BIW-03", "obj_biw_cmm", "COIL_BATCH", "侧围外板高强钢卷换批 (LOT-ST2612B)",
             "2026-12-12 03:30:00", "XDMNOVAS26008124", "Side Area", "STAMP-L2",
             "切换至新批次 780MPa 高强钢卷，冲压回弹参数沿用上一批次设定。", "dqe.demo"),
            ("EVT-FVS-01", "obj_fvs_ext", "PROCESS_PARAM", "前机盖铰链装配伺服枪扭矩参数微调",
             "2026-12-08 16:00:00", "XDMAPEXF26008316", "Front End", "FA-ST12",
             "总装前机盖左铰链安装工位更换伺服枪套筒并重新标定拧紧顺序。", "qa.demo"),
            ("EVT-CST-01", "obj_casting_arch", "DIE_CHANGE", "6000T 压铸机模芯清理与热油模温调整",
             "2026-12-08 09:00:00", "XDMNOVAP26008416", "Mounting Boss", "CAST-6000T-02",
             "模具累计 12000 模次例行清模，右后轮罩局部冷却水路温控设定下调 8℃。", "dqe.demo"),
        ]
        for ev in demo_events:
            if ev[1] in objs:
                conn.execute(
                    """INSERT OR IGNORE INTO process_events
                       (id, object_id, event_type, title, event_time, vin, area, station_code, description, operator, created_at)
                       VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                    (*ev, now),
                )

    # 2. BOM Hierarchy (parent_object_id) + Cross-Process Feature Links
    if "obj_casting_arch" in objs and "obj_biw_cmm" in objs:
        conn.execute(
            "UPDATE org_objects SET parent_object_id='obj_biw_cmm' WHERE id='obj_casting_arch' AND parent_object_id=''"
        )
    if "obj_biw_vision" in objs and "obj_fvs_ext" in objs:
        conn.execute(
            "UPDATE org_objects SET parent_object_id='obj_fvs_ext' WHERE id='obj_biw_vision' AND parent_object_id=''"
        )

    if conn.execute("SELECT COUNT(*) FROM bom_feature_links").fetchone()[0] == 0:
        pts_exist = {r["id"] for r in conn.execute("SELECT id FROM measurement_points").fetchall()}
        demo_links = [
            ("BOM-LNK-01", "obj_biw_cmm", "pt_biw_16", "obj_casting_arch", "pt_cst_04", "DIRECT_TRANSFER", 1.0,
             "压铸后轮罩 C 柱铆接法兰 Y 向偏差直接传递至白车身 C 柱侧围窗框 Y 向"),
            ("BOM-LNK-02", "obj_biw_cmm", "pt_biw_16", "obj_casting_arch", "pt_cst_01", "DATUM_RPS", 0.85,
             "后轮罩上安装凸台 Y 向偏移通过侧围总拼夹具 RPS 引起局部偏摆"),
            ("BOM-LNK-03", "obj_biw_cmm", "pt_biw_18", "obj_casting_arch", "pt_cst_03", "STACKUP", 0.9,
             "后纵梁搭接法兰 X 向误差传递至尾门铰链安装面 X 向"),
            ("BOM-LNK-04", "obj_fvs_ext", "pt_fvs_07", "obj_biw_vision", "pt_vis_01", "MATING_GAP", 1.0,
             "白车身前门框-B 柱 X 向基准偏差直接影响总装前后门间隙"),
            ("BOM-LNK-05", "obj_fvs_ext", "pt_fvs_04", "obj_biw_vision", "pt_vis_05", "MATING_GAP", 0.95,
             "白车身前翼子板安装柱 Y 向偏差直接传递至前机盖-翼子板左侧间隙"),
        ]
        for lnk in demo_links:
            if lnk[1] in objs and lnk[3] in objs and lnk[2] in pts_exist and lnk[4] in pts_exist:
                conn.execute(
                    """INSERT OR IGNORE INTO bom_feature_links
                       (id, parent_object_id, parent_point_id, child_object_id, child_point_id, relation_type, weight_hint, notes, created_by, created_at)
                       VALUES (?, ?, ?, ?, ?, ?, ?, ?, 'dqe.demo', ?)""",
                    (*lnk, now),
                )

    # 3. MSA Studies (1 Gauge R&R + 1 Bilateral OEM vs Supplier Bias)
    if conn.execute("SELECT COUNT(*) FROM msa_studies").fetchone()[0] == 0:
        if "obj_biw_cmm" in objs:
            grr_raw = {
                "operators": ["测量员 A (张工)", "测量员 B (李工)", "测量员 C (王工)"],
                "parts": [f"BIW-{i:02d}" for i in range(1, 11)],
                "values": [
                    # Op A
                    [[0.12, 0.14, 0.11], [0.46, 0.44, 0.48], [-0.24, -0.21, -0.25], [0.68, 0.71, 0.66], [0.05, 0.03, 0.06],
                     [-0.42, -0.39, -0.44], [0.31, 0.34, 0.29], [0.82, 0.85, 0.80], [-0.11, -0.09, -0.13], [0.54, 0.52, 0.56]],
                    # Op B
                    [[0.15, 0.13, 0.16], [0.49, 0.47, 0.51], [-0.20, -0.23, -0.19], [0.72, 0.69, 0.74], [0.08, 0.06, 0.09],
                     [-0.38, -0.41, -0.37], [0.34, 0.32, 0.36], [0.86, 0.83, 0.88], [-0.08, -0.10, -0.06], [0.57, 0.55, 0.59]],
                    # Op C
                    [[0.11, 0.10, 0.13], [0.44, 0.46, 0.43], [-0.25, -0.27, -0.23], [0.66, 0.68, 0.65], [0.04, 0.02, 0.05],
                     [-0.43, -0.45, -0.41], [0.29, 0.31, 0.28], [0.80, 0.82, 0.79], [-0.13, -0.11, -0.14], [0.52, 0.50, 0.54]],
                ],
            }
            grr_res = compute_grr_study(grr_raw, 1.50)
            conn.execute(
                """INSERT OR IGNORE INTO msa_studies
                   (id, object_id, point_id, point_code, study_type, title, tolerance_span, unit, raw_data_json, result_json, verdict, created_by, created_at)
                   VALUES ('MSA-BIW-GRR-01', 'obj_biw_cmm', 'pt_biw_04', '2000B12-10810_Y', 'GRR',
                           'BIW B柱锁扣测点三坐标 GR&R 验证 (10件×3人×3次)', 1.50, 'mm', ?, ?, ?, 'cmm.demo', ?)""",
                (json.dumps(grr_raw, ensure_ascii=False), json.dumps(grr_res, ensure_ascii=False), grr_res["verdict"], now),
            )
        if "obj_casting_arch" in objs:
            bias_raw = {
                "oem_label": "主机厂复检 CMM-ZEISS-01",
                "supplier_label": "华东精工压铸出厂 CMM-SUP-01",
                "pairs": [
                    {"part": "CAST-01", "oem": 0.48, "supplier": 0.27},
                    {"part": "CAST-02", "oem": 0.55, "supplier": 0.32},
                    {"part": "CAST-03", "oem": 0.41, "supplier": 0.21},
                    {"part": "CAST-04", "oem": 0.62, "supplier": 0.39},
                    {"part": "CAST-05", "oem": 0.36, "supplier": 0.16},
                    {"part": "CAST-06", "oem": 0.59, "supplier": 0.37},
                    {"part": "CAST-07", "oem": 0.44, "supplier": 0.24},
                    {"part": "CAST-08", "oem": 0.51, "supplier": 0.29},
                    {"part": "CAST-09", "oem": 0.66, "supplier": 0.43},
                    {"part": "CAST-10", "oem": 0.47, "supplier": 0.25},
                ],
            }
            bias_res = compute_bilateral_bias(bias_raw, 1.00)
            conn.execute(
                """INSERT OR IGNORE INTO msa_studies
                   (id, object_id, point_id, point_code, study_type, title, tolerance_span, unit, raw_data_json, result_json, verdict, created_by, created_at)
                   VALUES ('MSA-CAST-BIAS-01', 'obj_casting_arch', 'pt_cst_01', '1000G4-3_Y', 'BILATERAL_BIAS',
                           '外协压铸件主机厂 vs 供应商三坐标双边偏倚比对 (10件标件)', 1.00, 'mm', ?, ?, ?, 'dqe.demo', ?)""",
                (json.dumps(bias_raw, ensure_ascii=False), json.dumps(bias_res, ensure_ascii=False), bias_res["verdict"], now),
            )

    # 4. Baseline Version Locks for seeded objects
    if conn.execute("SELECT COUNT(*) FROM baseline_snapshots").fetchone()[0] == 0:
        bl_seeds = [
            ("BL-NOVA-S1-V2.1", "obj_biw_cmm", "Nova-S1 BIW 量产冻结基线 v2.1", "冻结 500 测点公差、3 功能尺寸及 v2.1 数模"),
            ("BL-APEX-X2-V3.0", "obj_fvs_ext", "Apex-X2 外观间隙面差基线 v3.0", "冻结总装 FVS 外观测点与对称度评价公式"),
            ("BL-CAST-ARCH-V1.2", "obj_casting_arch", "后轮罩压铸件供需对账基线 v1.2", "主机厂与华东精工压铸共享冻结基线"),
        ]
        for bcode, oid, title, notes in bl_seeds:
            if oid not in objs:
                continue
            snap = _compute_spec_snapshot(conn, oid)
            bl_id = f"bl_{hashlib.sha1(f'{oid}:{bcode}'.encode()).hexdigest()[:10]}"
            conn.execute(
                """INSERT OR IGNORE INTO baseline_snapshots
                   (id, object_id, baseline_code, title, cad_model_id, cad_version, point_count, fd_count,
                    spec_hash, snapshot_json, status, notes, created_by, created_at)
                   VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'LOCKED', ?, 'dqe.demo', ?)""",
                (
                    bl_id, oid, bcode, title, snap["cad_model_id"], snap["cad_version"],
                    snap["point_count"], snap["fd_count"], snap["spec_hash"],
                    json.dumps(snap, ensure_ascii=False), notes, now,
                ),
            )
            conn.execute(
                "UPDATE upload_batches SET baseline_id=? WHERE object_id=? AND baseline_id=''",
                (bl_id, oid),
            )


class MetrologyAdvancedService:
    """Mixin wired into VDQSService providing P0 & P1 capabilities."""

    # =========================================================================
    # P0-1: Process / Equipment Change Events
    # =========================================================================
    def list_process_events(
        self,
        user: Dict[str, Any],
        object_id: str,
        event_type: str = "ALL",
        start_time: str = "",
        end_time: str = "",
    ) -> List[Dict[str, Any]]:
        self.check_object_scope(user, object_id)
        sql = "SELECT * FROM process_events WHERE object_id = ?"
        params: List[Any] = [object_id]
        if event_type and event_type != "ALL":
            sql += " AND event_type = ?"
            params.append(event_type)
        if start_time:
            sql += " AND event_time >= ?"
            params.append(start_time.replace("T", " "))
        if end_time:
            et = end_time.replace("T", " ")
            if len(et) == 10:
                et += " 23:59:59"
            sql += " AND event_time <= ?"
            params.append(et)
        sql += " ORDER BY event_time DESC, id DESC"
        rows = self.conn.execute(sql, params).fetchall()
        out = []
        for r in rows:
            meta = EVENT_TYPE_META.get(r["event_type"], EVENT_TYPE_META["OTHER"])
            out.append({
                "id": r["id"],
                "object_id": r["object_id"],
                "event_type": r["event_type"],
                "event_type_label": meta["label"],
                "short_label": meta["short"],
                "color": meta["color"],
                "title": r["title"],
                "event_time": r["event_time"],
                "vin": r["vin"],
                "area": r["area"],
                "station_code": r["station_code"],
                "description": r["description"],
                "operator": r["operator"],
                "created_at": r["created_at"],
            })
        return out

    @atomic
    def create_process_event(self, user: Dict[str, Any], payload: Dict[str, Any]) -> Dict[str, Any]:
        self.check_perm(user, "editMasterData", "登记工艺与设备变更事件")
        oid = (payload.get("object_id") or "").strip()
        self.check_object_scope(user, oid)
        etype = (payload.get("event_type") or "OTHER").strip().upper()
        if etype not in EVENT_TYPE_META:
            raise AppError(422, f"不支持的工艺事件类型: {etype}")
        title = (payload.get("title") or "").strip()
        if not title or len(title) > 120:
            raise AppError(422, "事件标题不能为空且不超过 120 字")
        etime = (payload.get("event_time") or "").strip().replace("T", " ")
        if not etime:
            etime = now_str()
        elif len(etime) == 16:
            etime += ":00"
        elif len(etime) == 10:
            etime += " 08:00:00"
        vin = (payload.get("vin") or "").strip()[:48]
        area = (payload.get("area") or "").strip()[:64]
        station = (payload.get("station_code") or "").strip()[:64]
        desc = (payload.get("description") or "").strip()[:500]
        eid = f"EVT-{uuid.uuid4().hex[:8].upper()}"
        ts = now_str()
        self.conn.execute(
            """INSERT INTO process_events
               (id, object_id, event_type, title, event_time, vin, area, station_code, description, operator, created_at)
               VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
            (eid, oid, etype, title, etime, vin, area, station, desc, user["username"], ts),
        )
        self.write_audit(
            user, "PROCESS_EVENT_CREATE", "process_events", eid,
            f"登记工艺变更事件 [{EVENT_TYPE_META[etype]['short']}] {title} ({etime})",
            None, {"object_id": oid, "event_type": etype, "event_time": etime, "station_code": station},
        )
        return next(e for e in self.list_process_events(user, oid) if e["id"] == eid)

    @atomic
    def delete_process_event(self, user: Dict[str, Any], event_id: str) -> Dict[str, Any]:
        self.check_perm(user, "editMasterData", "删除工艺变更事件")
        row = self.conn.execute("SELECT * FROM process_events WHERE id=?", (event_id,)).fetchone()
        if not row:
            raise AppError(404, "工艺事件不存在")
        self.check_object_scope(user, row["object_id"])
        self.conn.execute("DELETE FROM process_events WHERE id=?", (event_id,))
        self.write_audit(
            user, "PROCESS_EVENT_DELETE", "process_events", event_id,
            f"删除工艺变更事件 {row['title']}", dict(row), None,
        )
        return {"deleted": True, "id": event_id}

    def _events_for_samples(self, object_id: str, samples: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
        """Return chronological process events falling within [first_sample, last_sample] for chart overlays."""
        if not samples:
            return []
        first_t = samples[0]["measure_time"]
        last_t = samples[-1]["measure_time"]
        rows = self.conn.execute(
            """SELECT * FROM process_events
               WHERE object_id = ? AND event_time >= ? AND event_time <= ?
               ORDER BY event_time ASC, id ASC""",
            (object_id, first_t, last_t),
        ).fetchall()
        out = []
        for r in rows:
            meta = EVENT_TYPE_META.get(r["event_type"], EVENT_TYPE_META["OTHER"])
            # Find nearest sample index >= event_time
            idx = next((i for i, s in enumerate(samples) if s["measure_time"] >= r["event_time"]), len(samples) - 1)
            out.append({
                "id": r["id"],
                "event_type": r["event_type"],
                "event_type_label": meta["label"],
                "short_label": meta["short"],
                "color": meta["color"],
                "title": r["title"],
                "event_time": r["event_time"],
                "vin": r["vin"] or samples[idx]["vin"],
                "sample_index": idx,
                "area": r["area"],
                "station_code": r["station_code"],
                "description": r["description"],
                "operator": r["operator"],
            })
        return out

    # =========================================================================
    # P0-2: Upstream-Downstream BOM Tree & Cross-Process Error Attribution
    # =========================================================================
    @atomic
    def update_object_parent(self, user: Dict[str, Any], object_id: str, parent_object_id: str) -> Dict[str, Any]:
        self.check_perm(user, "editMasterData", "配置测量对象上下游 BOM 关系")
        obj = self.check_object_scope(user, object_id)
        pid = (parent_object_id or "").strip()
        if pid == object_id:
            raise AppError(422, "测量对象不能将自身设为上级装配对象")
        if pid:
            self.check_object_scope(user, pid)
            # Cycle detection
            cur = pid
            visited = {object_id}
            while cur:
                if cur in visited:
                    raise AppError(422, "上下游 BOM 关系不能形成环形引用")
                visited.add(cur)
                r = self.conn.execute("SELECT parent_object_id FROM org_objects WHERE id=?", (cur,)).fetchone()
                cur = (r["parent_object_id"] or "") if r else ""
        old_pid = obj["parent_object_id"] if "parent_object_id" in obj.keys() else ""
        self.conn.execute("UPDATE org_objects SET parent_object_id=? WHERE id=?", (pid, object_id))
        self.write_audit(
            user, "BOM_PARENT_UPDATE", "org_objects", object_id,
            f"更新对象 {obj['name']} 上级装配 BOM 关联: {old_pid or '无'} -> {pid or '无'}",
            {"parent_object_id": old_pid}, {"parent_object_id": pid},
        )
        return {"object_id": object_id, "parent_object_id": pid}

    def get_bom_tree(self, user: Dict[str, Any]) -> Dict[str, Any]:
        """Return visible objects organized as parent-child BOM hierarchy + all visible feature links."""
        objs = self.list_objects(user)
        by_id = {o["id"]: o for o in objs}
        links = self.list_bom_links(user)
        link_count_by_parent = defaultdict(int)
        for lnk in links:
            link_count_by_parent[lnk["parent_object_id"]] += 1

        children_map: Dict[str, List[Dict[str, Any]]] = defaultdict(list)
        roots = []
        for o in objs:
            pid = o.get("parent_object_id") or ""
            node = {
                "id": o["id"],
                "name": o["name"],
                "brand": o.get("brand", ""),
                "project_code": o["project_code"],
                "org_unit_type": o.get("org_unit_type", "WORKSHOP"),
                "org_unit_name": o.get("org_unit_name", o["workshop"]),
                "source_type": o["source_type"],
                "parent_object_id": pid,
                "point_count": o.get("point_count", 0),
                "link_count": link_count_by_parent.get(o["id"], 0),
                "children": [],
            }
            if pid and pid in by_id:
                children_map[pid].append(node)
            else:
                roots.append(node)

        def attach(node: Dict[str, Any]) -> None:
            node["children"] = children_map.get(node["id"], [])
            for ch in node["children"]:
                attach(ch)

        for r in roots:
            attach(r)
        return {"roots": roots, "links": links, "relation_types": BOM_RELATION_META}

    def list_bom_links(self, user: Dict[str, Any], parent_object_id: str = "") -> List[Dict[str, Any]]:
        allowed = {o["id"] for o in self.list_objects(user)}
        sql = """
            SELECT l.*,
                   po.name AS parent_obj_name, po.org_unit_name AS parent_unit,
                   co.name AS child_obj_name, co.org_unit_name AS child_unit, co.org_unit_type AS child_unit_type,
                   pp.point_code AS parent_point_code, pp.feature_desc AS parent_point_desc, pp.area AS parent_area,
                   cp.point_code AS child_point_code, cp.feature_desc AS child_point_desc, cp.area AS child_area
            FROM bom_feature_links l
            JOIN org_objects po ON po.id = l.parent_object_id
            JOIN org_objects co ON co.id = l.child_object_id
            LEFT JOIN measurement_points pp ON pp.id = l.parent_point_id
            LEFT JOIN measurement_points cp ON cp.id = l.child_point_id
            WHERE 1=1
        """
        params: List[Any] = []
        if parent_object_id:
            sql += " AND l.parent_object_id = ?"
            params.append(parent_object_id)
        sql += " ORDER BY l.parent_object_id, l.parent_point_id, l.id"
        rows = self.conn.execute(sql, params).fetchall()
        out = []
        for r in rows:
            if r["parent_object_id"] not in allowed or r["child_object_id"] not in allowed:
                continue
            out.append({
                "id": r["id"],
                "parent_object_id": r["parent_object_id"],
                "parent_obj_name": r["parent_obj_name"],
                "parent_unit": r["parent_unit"],
                "parent_point_id": r["parent_point_id"],
                "parent_point_code": r["parent_point_code"] or r["parent_point_id"],
                "parent_point_desc": r["parent_point_desc"] or "",
                "parent_area": r["parent_area"] or "",
                "child_object_id": r["child_object_id"],
                "child_obj_name": r["child_obj_name"],
                "child_unit": r["child_unit"],
                "child_unit_type": r["child_unit_type"],
                "child_point_id": r["child_point_id"],
                "child_point_code": r["child_point_code"] or r["child_point_id"],
                "child_point_desc": r["child_point_desc"] or "",
                "child_area": r["child_area"] or "",
                "relation_type": r["relation_type"],
                "relation_label": BOM_RELATION_META.get(r["relation_type"], r["relation_type"]),
                "weight_hint": r["weight_hint"],
                "notes": r["notes"],
                "created_at": r["created_at"],
            })
        return out

    @atomic
    def create_bom_link(self, user: Dict[str, Any], payload: Dict[str, Any]) -> Dict[str, Any]:
        self.check_perm(user, "editMasterData", "配置跨工序特征传递关联")
        p_oid = (payload.get("parent_object_id") or "").strip()
        p_pid = (payload.get("parent_point_id") or "").strip()
        c_oid = (payload.get("child_object_id") or "").strip()
        c_pid = (payload.get("child_point_id") or "").strip()
        if not (p_oid and p_pid and c_oid and c_pid):
            raise AppError(422, "请完整选择下游总成对象/测点与上游零件对象/测点")
        if p_oid == c_oid and p_pid == c_pid:
            raise AppError(422, "不能将同一测点与自身关联")
        self.check_object_scope(user, p_oid)
        self.check_object_scope(user, c_oid)
        if not self.conn.execute("SELECT 1 FROM measurement_points WHERE id=? AND object_id=?", (p_pid, p_oid)).fetchone():
            raise AppError(404, "下游测点不存在")
        if not self.conn.execute("SELECT 1 FROM measurement_points WHERE id=? AND object_id=?", (c_pid, c_oid)).fetchone():
            raise AppError(404, "上游测点不存在")
        rel = (payload.get("relation_type") or "DIRECT_TRANSFER").strip().upper()
        if rel not in BOM_RELATION_META:
            raise AppError(422, f"无效的传递关系类型: {rel}")
        notes = (payload.get("notes") or "").strip()[:300]
        lid = f"BOM-{uuid.uuid4().hex[:8].upper()}"
        ts = now_str()
        try:
            self.conn.execute(
                """INSERT INTO bom_feature_links
                   (id, parent_object_id, parent_point_id, child_object_id, child_point_id, relation_type, weight_hint, notes, created_by, created_at)
                   VALUES (?, ?, ?, ?, ?, ?, 1.0, ?, ?, ?)""",
                (lid, p_oid, p_pid, c_oid, c_pid, rel, notes, user["username"], ts),
            )
        except sqlite3.IntegrityError:
            raise AppError(409, "该上下游测点关联已存在")
        # Also auto-set parent_object_id on child if unset and not creating cycle
        if p_oid != c_oid:
            ch = self.conn.execute("SELECT parent_object_id FROM org_objects WHERE id=?", (c_oid,)).fetchone()
            if ch and not ch["parent_object_id"]:
                try:
                    self.update_object_parent(user, c_oid, p_oid)
                except AppError:
                    pass
        self.write_audit(
            user, "BOM_LINK_CREATE", "bom_feature_links", lid,
            f"建立跨工序传递链 {c_oid}/{c_pid} -> {p_oid}/{p_pid}", None, payload,
        )
        return next(x for x in self.list_bom_links(user, p_oid) if x["id"] == lid)

    @atomic
    def delete_bom_link(self, user: Dict[str, Any], link_id: str) -> Dict[str, Any]:
        self.check_perm(user, "editMasterData", "删除跨工序特征传递关联")
        row = self.conn.execute("SELECT * FROM bom_feature_links WHERE id=?", (link_id,)).fetchone()
        if not row:
            raise AppError(404, "传递关联不存在")
        self.check_object_scope(user, row["parent_object_id"])
        self.conn.execute("DELETE FROM bom_feature_links WHERE id=?", (link_id,))
        self.write_audit(user, "BOM_LINK_DELETE", "bom_feature_links", link_id, f"删除跨工序传递关联 {link_id}", dict(row), None)
        return {"deleted": True, "id": link_id}

    def analyze_bom_attribution(
        self,
        user: Dict[str, Any],
        parent_object_id: str,
        parent_point_id: str = "",
        window_n: int = 30,
        shift: str = "ALL",
        **scope,
    ) -> Dict[str, Any]:
        """Quantify upstream part vs current-station error contribution via standardized OLS & Pratt decomposition."""
        self.check_perm(user, "viewAnalytics", "跨工序误差贡献与数据定责分析")
        parent_obj = self.check_object_scope(user, parent_object_id)
        links = self.list_bom_links(user, parent_object_id)
        if parent_point_id:
            links = [l for l in links if l["parent_point_id"] == parent_point_id]

        # Group links by parent_point_id
        by_parent_pt: Dict[str, List[Dict[str, Any]]] = defaultdict(list)
        for lnk in links:
            by_parent_pt[lnk["parent_point_id"]].append(lnk)

        _, p_samples = self._samples(parent_object_id, shift, window_n, **scope)
        p_vin_order = [s["vin"] for s in p_samples]
        p_vin_set = set(p_vin_order)

        # Cache child object samples & readings
        child_cache: Dict[str, Tuple[List[str], Dict[str, List[Dict[str, Any]]]]] = {}
        parent_events = self._events_for_samples(parent_object_id, p_samples)

        items = []
        for pid, grp_links in by_parent_pt.items():
            pt_row = self.conn.execute("SELECT * FROM measurement_points WHERE id=?", (pid,)).fetchone()
            if not pt_row:
                continue
            p_recs = [r for r in self._load_point_records(parent_object_id, pid, shift, p_vin_set, scope) if not r["is_outlier"]]
            p_spc = compute_spc(p_recs, pt_row["upp_tol"], pt_row["low_tol"], pt_row["tol_type"], compact=True)
            if len(p_recs) < 5:
                continue
            p_by_vin = {r["vin"]: r["val"] for r in p_recs}
            p_seq = [r["val"] for r in p_recs]

            # Build aligned matrix for all child features linked to this parent point
            child_series: List[Dict[str, Any]] = []
            align_mode = "按同 VIN 精确对齐"
            common_vins = [v for v in p_vin_order if v in p_by_vin]

            # Check if all children share >= 6 exact VINs; otherwise fall back to chronological batch alignment
            exact_ok = True
            temp_children = []
            for lnk in grp_links:
                cid = lnk["child_object_id"]
                cpid = lnk["child_point_id"]
                if cid not in child_cache:
                    _, c_samps = self._samples(cid, "ALL", max(window_n, 30))
                    c_vset = {s["vin"] for s in c_samps}
                    child_cache[cid] = ([s["vin"] for s in c_samps], self._bulk_records(cid, "ALL", c_vset))
                _, c_grouped = child_cache[cid]
                c_recs = [r for r in c_grouped.get(cpid, []) if not r["is_outlier"]]
                c_pt = self.conn.execute("SELECT * FROM measurement_points WHERE id=?", (cpid,)).fetchone()
                c_spc = compute_spc(c_recs, c_pt["upp_tol"], c_pt["low_tol"], c_pt["tol_type"], compact=True) if c_pt else {"mean": None, "cpk": None, "n": 0}
                c_by_vin = {r["vin"]: r["val"] for r in c_recs}
                shared = [v for v in common_vins if v in c_by_vin]
                if len(shared) < 6:
                    exact_ok = False
                temp_children.append((lnk, c_pt, c_spc, c_recs, c_by_vin))

            if exact_ok and temp_children:
                aligned_vins = common_vins
                for _, _, _, _, cbv in temp_children:
                    aligned_vins = [v for v in aligned_vins if v in cbv]
                y_vec = [p_by_vin[v] for v in aligned_vins]
                x_vecs = [[cbv[v] for v in aligned_vins] for _, _, _, _, cbv in temp_children]
            else:
                align_mode = "按生产批次时序对齐"
                m_len = min([len(p_seq)] + [len(cr) for _, _, _, cr, _ in temp_children])
                if m_len < 5:
                    continue
                y_vec = p_seq[-m_len:]
                x_vecs = [[r["val"] for r in cr[-m_len:]] for _, _, _, cr, _ in temp_children]

            n_obs = len(y_vec)
            y_mean = sum(y_vec) / n_obs
            y_std = math.sqrt(sum((v - y_mean) ** 2 for v in y_vec) / max(1, n_obs - 1))
            k_feat = len(x_vecs)

            # Standardize Y and X_j for numerical stability & Pratt relative-importance decomposition
            z_y = [(v - y_mean) / y_std if y_std > 1e-12 else 0.0 for v in y_vec]
            z_xs = []
            corrs = []
            for xv in x_vecs:
                xm = sum(xv) / n_obs
                xs_std = math.sqrt(sum((v - xm) ** 2 for v in xv) / max(1, n_obs - 1))
                zx = [(v - xm) / xs_std if xs_std > 1e-12 else 0.0 for v in xv]
                z_xs.append(zx)
                r_xy = pearson_r(xv, y_vec)
                corrs.append(r_xy if r_xy is not None else 0.0)

            # Solve (Z^T Z + lambda I) beta = Z^T z_y
            xtx = [[sum(z_xs[a][i] * z_xs[b][i] for i in range(n_obs)) + (1e-4 if a == b else 0.0) for b in range(k_feat)] for a in range(k_feat)]
            xty = [sum(z_xs[a][i] * z_y[i] for i in range(n_obs)) for a in range(k_feat)]
            betas = _solve_linear_system(xtx, xty) or [0.0] * k_feat

            y_hat = [sum(betas[j] * z_xs[j][i] for j in range(k_feat)) for i in range(n_obs)]
            ss_tot = sum(v * v for v in z_y)
            ss_res = sum((z_y[i] - y_hat[i]) ** 2 for i in range(n_obs))
            r2_raw = max(0.0, min(0.95, 1.0 - (ss_res / ss_tot))) if ss_tot > 1e-12 else 0.0
            # Penalize tiny sample overfitting via adjusted-R2 floor blend
            adj_factor = max(0.0, 1.0 - (k_feat / max(n_obs - 1, 1)) * 0.5)
            r2 = round(r2_raw * adj_factor, 4)

            # Pratt weights: |beta_j * r_j| normalized to sum to R^2
            raw_shares = [max(0.0, abs(betas[j] * corrs[j])) for j in range(k_feat)]
            sum_shares = sum(raw_shares)
            contributions = []
            for j, (lnk, c_pt, c_spc, _, _) in enumerate(temp_children):
                share_pct = round((raw_shares[j] / sum_shares) * r2 * 100.0, 1) if sum_shares > 1e-12 else round((r2 * 100.0) / k_feat, 1)
                c_events = self.list_process_events(user, lnk["child_object_id"])[:2]
                contributions.append({
                    "link_id": lnk["id"],
                    "child_object_id": lnk["child_object_id"],
                    "child_obj_name": lnk["child_obj_name"],
                    "child_unit": lnk["child_unit"],
                    "child_unit_type": lnk["child_unit_type"],
                    "child_point_id": lnk["child_point_id"],
                    "child_point_code": lnk["child_point_code"],
                    "child_point_desc": lnk["child_point_desc"],
                    "relation_type": lnk["relation_type"],
                    "relation_label": lnk["relation_label"],
                    "notes": lnk["notes"],
                    "pearson_r": round(corrs[j], 3),
                    "contribution_pct": share_pct,
                    "child_mean": c_spc["mean"],
                    "child_cpk": c_spc["cpk"],
                    "child_last1": c_spc["last1"],
                    "recent_events": [{"title": e["title"], "event_time": e["event_time"], "short_label": e["short_label"]} for e in c_events],
                })
            contributions.sort(key=lambda c: c["contribution_pct"], reverse=True)
            upstream_total_pct = round(sum(c["contribution_pct"] for c in contributions), 1)
            residual_pct = round(max(0.0, 100.0 - upstream_total_pct), 1)

            # Pull Ontology RPS / Fixture links if available
            onto_evidence = []
            try:
                onto_rows = self.conn.execute(
                    """SELECT l.relation_type, d.dict_type, d.code, d.label
                       FROM ontology_links l
                       JOIN dict_items d ON (d.id = l.source_id OR d.id = l.target_id)
                       WHERE (l.source_type='POINT' AND l.source_id=?) OR (l.target_type='POINT' AND l.target_id=?)
                       LIMIT 6""",
                    (pid, pid),
                ).fetchall()
                onto_evidence = [f"[{r['dict_type']}] {r['label']} ({r['code']})" for r in onto_rows]
            except sqlite3.Error:
                onto_evidence = []

            top_src = contributions[0] if contributions else None
            if upstream_total_pct >= 50.0 and top_src:
                owner_tag = "上游件主导"
                verdict = (
                    f"上游输入累计贡献 {upstream_total_pct:.1f}%（主因：{top_src['child_unit']} · {top_src['child_point_code']}，"
                    f"r={top_src['pearson_r']:+.2f}，占比 {top_src['contribution_pct']:.1f}%），"
                    f"本工序（{parent_obj['org_unit_name']}）残差占 {residual_pct:.1f}%；建议优先核查上游件来料尺寸。"
                )
            elif upstream_total_pct >= 25.0 and top_src:
                owner_tag = "上下游共同作用"
                verdict = (
                    f"上游传递贡献 {upstream_total_pct:.1f}%（{top_src['child_obj_name']}），"
                    f"本工序夹具/装配残差占 {residual_pct:.1f}%；需供需双方协同排查基准与装配应力。"
                )
            else:
                owner_tag = "本工序主导"
                verdict = (
                    f"本工序（{parent_obj['org_unit_name']}）波动占比高达 {residual_pct:.1f}%（上游仅解释 {upstream_total_pct:.1f}%），"
                    f"偏差主要产生于本工序夹具定位、焊接变形或装配环节。"
                )

            items.append({
                "parent_object_id": parent_object_id,
                "parent_point_id": pid,
                "parent_point_code": pt_row["point_code"],
                "parent_point_desc": pt_row["feature_desc"],
                "parent_area": pt_row["area"],
                "parent_kpc": pt_row["kpc_level"],
                "parent_spc": p_spc,
                "upp_tol": pt_row["upp_tol"],
                "low_tol": pt_row["low_tol"],
                "n_aligned": n_obs,
                "align_mode": align_mode,
                "r_squared": r2,
                "upstream_total_pct": upstream_total_pct,
                "current_station_residual_pct": residual_pct,
                "owner_tag": owner_tag,
                "verdict": verdict,
                "contributions": contributions,
                "ontology_evidence": onto_evidence,
                "parent_events": [{"title": e["title"], "event_time": e["event_time"], "short_label": e["short_label"]} for e in parent_events[-3:]],
            })

        items.sort(key=lambda x: (x["parent_spc"]["cpk"] if x["parent_spc"]["cpk"] is not None else 99.0))
        return {
            "parent_object": {
                "id": parent_obj["id"],
                "name": parent_obj["name"],
                "org_unit_name": parent_obj["org_unit_name"],
                "project_code": parent_obj["project_code"],
            },
            "items": items,
            "total_links": len(links),
        }

    # =========================================================================
    # P1-3: MSA Studies (Gauge R&R & Bilateral Bias)
    # =========================================================================
    def list_msa_studies(self, user: Dict[str, Any], object_id: str = "ALL") -> List[Dict[str, Any]]:
        allowed = {o["id"] for o in self.list_objects(user)}
        sql = """
            SELECT m.*, o.name AS object_name, o.org_unit_name
            FROM msa_studies m
            JOIN org_objects o ON o.id = m.object_id
            WHERE 1=1
        """
        params: List[Any] = []
        if object_id and object_id != "ALL":
            self.check_object_scope(user, object_id)
            sql += " AND m.object_id = ?"
            params.append(object_id)
        sql += " ORDER BY m.created_at DESC, m.id DESC"
        rows = self.conn.execute(sql, params).fetchall()
        out = []
        for r in rows:
            if r["object_id"] not in allowed:
                continue
            out.append({
                "id": r["id"],
                "object_id": r["object_id"],
                "object_name": r["object_name"],
                "org_unit_name": r["org_unit_name"],
                "point_id": r["point_id"],
                "point_code": r["point_code"],
                "study_type": r["study_type"],
                "title": r["title"],
                "tolerance_span": r["tolerance_span"],
                "unit": r["unit"],
                "raw_data": json.loads(r["raw_data_json"]),
                "result": json.loads(r["result_json"]),
                "verdict": r["verdict"],
                "created_by": r["created_by"],
                "created_at": r["created_at"],
            })
        return out

    @atomic
    def create_msa_study(self, user: Dict[str, Any], payload: Dict[str, Any]) -> Dict[str, Any]:
        self.check_perm(user, "viewAnalytics", "创建 MSA 测量系统分析")
        oid = (payload.get("object_id") or "").strip()
        self.check_object_scope(user, oid)
        stype = (payload.get("study_type") or "GRR").strip().upper()
        if stype not in ("GRR", "BILATERAL_BIAS"):
            raise AppError(422, f"不支持的 MSA 分析类型: {stype}")
        title = (payload.get("title") or "").strip()
        if not title:
            raise AppError(422, "MSA 研究标题不能为空")
        point_id = (payload.get("point_id") or "").strip()
        point_code = (payload.get("point_code") or "").strip()
        tol_span = float(payload.get("tolerance_span") or 0.0)
        if point_id:
            pt = self.conn.execute("SELECT point_code, upp_tol, low_tol FROM measurement_points WHERE id=? AND object_id=?", (point_id, oid)).fetchone()
            if pt:
                point_code = point_code or pt["point_code"]
                if tol_span <= 0:
                    tol_span = abs(float(pt["upp_tol"]) - float(pt["low_tol"]))
        if tol_span <= 0:
            tol_span = 1.6

        raw = payload.get("raw_data") or {}
        if stype == "GRR":
            result = compute_grr_study(raw, tol_span)
        else:
            result = compute_bilateral_bias(raw, tol_span)

        sid = f"MSA-{uuid.uuid4().hex[:8].upper()}"
        ts = now_str()
        self.conn.execute(
            """INSERT INTO msa_studies
               (id, object_id, point_id, point_code, study_type, title, tolerance_span, unit, raw_data_json, result_json, verdict, created_by, created_at)
               VALUES (?, ?, ?, ?, ?, ?, ?, 'mm', ?, ?, ?, ?, ?)""",
            (
                sid, oid, point_id, point_code, stype, title[:120], tol_span,
                json.dumps(raw, ensure_ascii=False), json.dumps(result, ensure_ascii=False),
                result["verdict"], user["username"], ts,
            ),
        )
        self.write_audit(
            user, "MSA_STUDY_CREATE", "msa_studies", sid,
            f"新建 MSA 研究 [{stype}] {title} -> {result['verdict']}",
            None, {"object_id": oid, "study_type": stype, "verdict": result["verdict"]},
        )
        return next(x for x in self.list_msa_studies(user, oid) if x["id"] == sid)

    @atomic
    def delete_msa_study(self, user: Dict[str, Any], study_id: str) -> Dict[str, Any]:
        self.check_perm(user, "editMasterData", "删除 MSA 研究记录")
        row = self.conn.execute("SELECT * FROM msa_studies WHERE id=?", (study_id,)).fetchone()
        if not row:
            raise AppError(404, "MSA 记录不存在")
        self.check_object_scope(user, row["object_id"])
        self.conn.execute("DELETE FROM msa_studies WHERE id=?", (study_id,))
        self.write_audit(user, "MSA_STUDY_DELETE", "msa_studies", study_id, f"删除 MSA 研究 {row['title']}", {"id": study_id}, None)
        return {"deleted": True, "id": study_id}

    # =========================================================================
    # P1-4a: Immutable Baseline Version Lock (CAD + MP Specs + FD Fingerprint)
    # =========================================================================
    def list_baselines(self, user: Dict[str, Any], object_id: str) -> Dict[str, Any]:
        self.check_object_scope(user, object_id)
        rows = self.conn.execute(
            "SELECT * FROM baseline_snapshots WHERE object_id=? ORDER BY created_at DESC, id DESC",
            (object_id,),
        ).fetchall()
        live = _compute_spec_snapshot(self.conn, object_id)

        batch_counts = {
            r["baseline_id"]: r["cnt"]
            for r in self.conn.execute(
                "SELECT baseline_id, COUNT(*) AS cnt FROM upload_batches WHERE object_id=? AND baseline_id!='' GROUP BY baseline_id",
                (object_id,),
            ).fetchall()
        }

        items = []
        active_drift = {"has_baseline": False, "in_sync": True, "diffs": []}
        for r in rows:
            snap = json.loads(r["snapshot_json"] or "{}")
            is_active = r["status"] == "LOCKED"
            item = {
                "id": r["id"],
                "object_id": r["object_id"],
                "baseline_code": r["baseline_code"],
                "title": r["title"],
                "cad_model_id": r["cad_model_id"],
                "cad_version": r["cad_version"],
                "point_count": r["point_count"],
                "fd_count": r["fd_count"],
                "spec_hash": r["spec_hash"],
                "status": r["status"],
                "notes": r["notes"],
                "created_by": r["created_by"],
                "created_at": r["created_at"],
                "bound_batches": batch_counts.get(r["id"], 0),
                "in_sync_with_live": r["spec_hash"] == live["spec_hash"],
            }
            if is_active and not active_drift["has_baseline"]:
                diffs = []
                if r["cad_version"] != live["cad_version"]:
                    diffs.append(f"激活数模版本变更: {r['cad_version']} → {live['cad_version']}")
                old_pts = snap.get("points_digest") or {}
                new_pts = live["points_digest"]
                added_pts = set(new_pts) - set(old_pts)
                removed_pts = set(old_pts) - set(new_pts)
                changed_pts = [k for k in (set(new_pts) & set(old_pts)) if new_pts[k] != old_pts[k]]
                if added_pts:
                    diffs.append(f"新增测点 {len(added_pts)} 个")
                if removed_pts:
                    diffs.append(f"移除/停用测点 {len(removed_pts)} 个")
                if changed_pts:
                    diffs.append(f"公差规格已修改 {len(changed_pts)} 个 ({', '.join(sorted(changed_pts)[:4])}{'...' if len(changed_pts) > 4 else ''})")
                old_fds = snap.get("fds_digest") or {}
                new_fds = live["fds_digest"]
                if old_fds != new_fds:
                    diffs.append(f"功能尺寸定义变更 (基线 {len(old_fds)} 项 → 当前 {len(new_fds)} 项)")
                active_drift = {
                    "has_baseline": True,
                    "active_baseline_code": r["baseline_code"],
                    "active_spec_hash": r["spec_hash"],
                    "live_spec_hash": live["spec_hash"],
                    "in_sync": len(diffs) == 0 and r["spec_hash"] == live["spec_hash"],
                    "diffs": diffs,
                }
            items.append(item)

        return {
            "object_id": object_id,
            "live": {
                "cad_version": live["cad_version"],
                "point_count": live["point_count"],
                "fd_count": live["fd_count"],
                "spec_hash": live["spec_hash"],
            },
            "drift_check": active_drift,
            "baselines": items,
        }

    def get_active_baseline_brief(self, object_id: str) -> Optional[Dict[str, Any]]:
        row = self.conn.execute(
            "SELECT id, baseline_code, title, cad_version, spec_hash, created_at FROM baseline_snapshots WHERE object_id=? AND status='LOCKED' ORDER BY created_at DESC LIMIT 1",
            (object_id,),
        ).fetchone()
        if not row:
            return None
        live = _compute_spec_snapshot(self.conn, object_id)
        return {
            "id": row["id"],
            "baseline_code": row["baseline_code"],
            "title": row["title"],
            "cad_version": row["cad_version"],
            "spec_hash": row["spec_hash"],
            "in_sync": row["spec_hash"] == live["spec_hash"],
            "created_at": row["created_at"],
        }

    @atomic
    def create_baseline_snapshot(self, user: Dict[str, Any], payload: Dict[str, Any]) -> Dict[str, Any]:
        self.check_perm(user, "editMasterData", "冻结基线版本快照")
        oid = (payload.get("object_id") or "").strip()
        self.check_object_scope(user, oid)
        bcode = (payload.get("baseline_code") or "").strip().upper()
        title = (payload.get("title") or "").strip()
        notes = (payload.get("notes") or "").strip()[:300]
        if not bcode or len(bcode) > 48:
            raise AppError(422, "基线编号不能为空且不超过 48 字符（如 BL-NOVA-2026Q4）")
        if not title:
            title = f"冻结基线 {bcode}"

        snap = _compute_spec_snapshot(self.conn, oid)
        bl_id = f"bl_{uuid.uuid4().hex[:10]}"
        ts = now_str()
        self.conn.execute(
            "UPDATE baseline_snapshots SET status='SUPERSEDED' WHERE object_id=? AND status='LOCKED'",
            (oid,),
        )
        try:
            self.conn.execute(
                """INSERT INTO baseline_snapshots
                   (id, object_id, baseline_code, title, cad_model_id, cad_version, point_count, fd_count,
                    spec_hash, snapshot_json, status, notes, created_by, created_at)
                   VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'LOCKED', ?, ?, ?)""",
                (
                    bl_id, oid, bcode, title[:120], snap["cad_model_id"], snap["cad_version"],
                    snap["point_count"], snap["fd_count"], snap["spec_hash"],
                    json.dumps(snap, ensure_ascii=False), notes, user["username"], ts,
                ),
            )
        except sqlite3.IntegrityError:
            raise AppError(409, f"基线编号 {bcode} 已存在，请使用新版本号")

        self.write_audit(
            user, "BASELINE_LOCK", "baseline_snapshots", bl_id,
            f"冻结新基线 {bcode} (SHA-256: {snap['spec_hash']}，CAD {snap['cad_version']}，{snap['point_count']} 测点)",
            None, {"baseline_code": bcode, "spec_hash": snap["spec_hash"], "cad_version": snap["cad_version"]},
        )
        return self.list_baselines(user, oid)

    # =========================================================================
    # P1-4b: Forward Drift Forecast (Remaining Cycles to OOT)
    # =========================================================================
    def get_object_drift_forecast(
        self,
        user: Dict[str, Any],
        object_id: str,
        window_n: int = 30,
        shift: str = "ALL",
        horizon: int = 8,
        **scope,
    ) -> Dict[str, Any]:
        self.check_perm(user, "viewAnalytics", "查看趋势漂移前瞻预警")
        self.check_object_scope(user, object_id)
        pts = self.list_points(user, object_id)
        _, samples = self._samples(object_id, shift, window_n, **scope)
        vins = {s["vin"] for s in samples}
        grouped = self._bulk_records(object_id, shift, vins, scope=scope)
        events = self._events_for_samples(object_id, samples)

        risk_rank = {"IMMINENT": 0, "WARNING": 1, "ALREADY_OOT": 2, "WATCH": 3, "STABLE": 4, "INSUFFICIENT": 5}
        flagged = []
        counts = {"IMMINENT": 0, "WARNING": 0, "ALREADY_OOT": 0, "WATCH": 0, "STABLE": 0}

        for pt in pts:
            recs = [r for r in grouped.get(pt["id"], []) if not r["is_outlier"]]
            fc = compute_drift_forecast(recs, pt["upp_tol"], pt["low_tol"], pt["tol_type"], horizon=horizon)
            lvl = fc["risk_level"]
            if lvl in counts:
                counts[lvl] += 1
            if lvl in ("IMMINENT", "WARNING", "ALREADY_OOT", "WATCH"):
                # Match nearest process event in same area or object-wide
                near_ev = next((e for e in reversed(events) if not e["area"] or e["area"] == pt["area"]), None)
                tail_vals = [round(float(r["val"]), 4) for r in recs[-15:]]
                flagged.append({
                    "point_id": pt["id"],
                    "point_code": pt["point_code"],
                    "feature_desc": pt["feature_desc"],
                    "area": pt["area"],
                    "axis": pt["axis"],
                    "kpc_level": pt["kpc_level"],
                    "upp_tol": pt["upp_tol"],
                    "low_tol": pt["low_tol"],
                    "tol_type": pt["tol_type"],
                    "history_tail": tail_vals,
                    "forecast": fc,
                    "nearest_event": {
                        "id": near_ev["id"], "title": near_ev["title"],
                        "event_time": near_ev["event_time"], "short_label": near_ev["short_label"],
                    } if near_ev else None,
                })

        flagged.sort(
            key=lambda x: (
                risk_rank.get(x["forecast"]["risk_level"], 9),
                x["forecast"]["cycles_to_oot"] if x["forecast"]["cycles_to_oot"] is not None else 999,
                -abs(x["forecast"]["slope_per_unit"] or 0.0),
            )
        )
        return {
            "object_id": object_id,
            "sample_count": len(samples),
            "horizon": horizon,
            "summary": counts,
            "items": flagged[:80],
            "events": events,
        }
