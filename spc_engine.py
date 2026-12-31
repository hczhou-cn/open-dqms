"""AIAG-VDA double-precision SPC engine, safe AST formula evaluator, color-scale engine & CAD converter adapter."""

from __future__ import annotations

import ast
import math
import re
from typing import Any, Dict, List, Optional, Tuple


# --- Standard Normal CDF & Inverse CDF ---
def norm_cdf(z: float) -> float:
    return 0.5 * (1.0 + math.erf(z / math.sqrt(2.0)))


def norm_inv(p: float) -> float:
    if p <= 0.0:
        return -4.0
    if p >= 1.0:
        return 4.0
    a1, a2, a3 = -3.969683028665376e1, 2.209460984245205e2, -2.759285104469687e2
    a4, a5, a6 = 1.383577518672690e2, -3.066479806614716e1, 2.506628277459239e0
    b1, b2, b3 = -5.447609879822406e1, 1.615858368580409e2, -1.556989798598866e2
    b4, b5 = 6.680131188771972e1, -1.328068155288572e1
    c1, c2, c3 = -7.784894002430293e-3, -3.223964580411365e-1, -2.400758277161838e0
    c4, c5, c6 = -2.549732539343734e0, 4.374664141464968e0, 2.938163982698783e0
    d1, d2, d3, d4 = 7.784695709041462e-3, 3.224671290700398e-1, 2.445134137142996e0, 3.754408661907416e0
    p_low, p_high = 0.02425, 1.0 - 0.02425
    if p < p_low:
        q = math.sqrt(-2.0 * math.log(p))
        return (((((c1 * q + c2) * q + c3) * q + c4) * q + c5) * q + c6) / ((((d1 * q + d2) * q + d3) * q + d4) * q + 1.0)
    if p <= p_high:
        q = p - 0.5
        r = q * q
        return (((((a1 * r + a2) * r + a3) * r + a4) * r + a5) * r + a6) * q / (((((b1 * r + b2) * r + b3) * r + b4) * r + b5) * r + 1.0)
    q = math.sqrt(-2.0 * math.log(1.0 - p))
    return -(((((c1 * q + c2) * q + c3) * q + c4) * q + c5) * q + c6) / ((((d1 * q + d2) * q + d3) * q + d4) * q + 1.0)


def is_oot(value, upper, lower, tol_type="BILATERAL"):
    return value is not None and (
        (tol_type != "UNILATERAL_LOWER" and value > upper) or (tol_type != "UNILATERAL_UPPER" and value < lower)
    )


def tolerance_pct(value, upper, lower, tol_type="BILATERAL"):
    # Zero is nominal deviation. For limits away from zero, use the band midpoint.
    if tol_type == "UNILATERAL_UPPER":
        return max(0, 100 * (1 + (value - upper) / max(abs(upper), 1e-9)))
    if tol_type == "UNILATERAL_LOWER":
        return max(0, 100 * (1 + (lower - value) / max(abs(lower), 1e-9)))
    center = (upper + lower) / 2
    return 100 * abs(value - center) / max((upper - lower) / 2, 1e-9)


def severity_for(value, upper, lower, tol_type="BILATERAL", warning_pct=75, purple_pct=150):
    if value is None:
        return "MISSING"
    pct = tolerance_pct(value, upper, lower, tol_type)
    if is_oot(value, upper, lower, tol_type):
        return "PURPLE" if pct > purple_pct else "RED"
    return "YELLOW" if pct >= warning_pct else "OK"


# --- AIAG-VDA SPC & 6-Pack Calculator (RULE-013 / RULE-014) ---
def valid_records(records):
    return [
        r for r in records
        if not r.get("is_outlier") and not r.get("is_revoked") and not r.get("is_superseded")
        and r.get("val") is not None and math.isfinite(float(r["val"]))
    ]


def compute_spc(
    records: List[Dict[str, Any]],
    upp_tol: float,
    low_tol: float,
    tol_type: str = "BILATERAL",
    *,
    compact=False,
    nelson=True,
    round_metrics=True,
) -> Dict[str, Any]:
    valid = valid_records(records)
    n = len(valid)
    if n == 0:
        if compact:
            return dict(
                n=0,
                mean=None,
                range=None,
                six_sigma=None,
                cp=None,
                cpk=None,
                pp=None,
                ppk=None,
                pass_count=0,
                pass_rate=None,
                last1=None,
                nelson_flags=[],
            )
        return {
            "n": 0,
            "mean": None,
            "min": None,
            "max": None,
            "range": None,
            "std_overall": None,
            "std_within": None,
            "six_sigma": None,
            "cp": None,
            "cpk": None,
            "pp": None,
            "ppk": None,
            "pass_rate": None,
            "ppm_observed": None,
            "ppm_expected": None,
            "pass_count": 0,
            "last1": None,
            "mr_values": [],
            "mr_bar": None,
            "ucl_i": None,
            "lcl_i": None,
            "ucl_mr": None,
            "nelson_violations": [],
            "nelson_flags": [],
            "ad_stat": None,
            "ad_p_value": None,
            "qq_points": [],
            "small_sample_warning": True,
        }

    xs = [float(r["val"]) for r in valid]
    mean = sum(xs) / n
    mn, mx = min(xs), max(xs)
    rng = mx - mn

    std_overall = math.sqrt(sum((x - mean) ** 2 for x in xs) / (n - 1)) if n > 1 else 0.0
    mr_values = [abs(xs[i] - xs[i - 1]) for i in range(1, n)]
    mr_bar = sum(mr_values) / len(mr_values) if mr_values else 0.0
    std_within = mr_bar / 1.128  # d2 for n=2 moving range

    tol_span = upp_tol - low_tol
    cp = pp = cpk = ppk = None
    if tol_type == "BILATERAL":
        if std_within > 1e-12:
            cp = tol_span / (6.0 * std_within)
            cpk = min((upp_tol - mean) / (3.0 * std_within), (mean - low_tol) / (3.0 * std_within))
        if std_overall > 1e-12:
            pp = tol_span / (6.0 * std_overall)
            ppk = min((upp_tol - mean) / (3.0 * std_overall), (mean - low_tol) / (3.0 * std_overall))
    elif tol_type == "UNILATERAL_UPPER":
        if std_within > 1e-12:
            cpk = (upp_tol - mean) / (3.0 * std_within)
        if std_overall > 1e-12:
            ppk = (upp_tol - mean) / (3.0 * std_overall)
    elif tol_type == "UNILATERAL_LOWER":
        if std_within > 1e-12:
            cpk = (mean - low_tol) / (3.0 * std_within)
        if std_overall > 1e-12:
            ppk = (mean - low_tol) / (3.0 * std_overall)

    six_sigma = 6.0 * std_overall
    pass_cnt = sum(not is_oot(x, upp_tol, low_tol, tol_type) for x in xs)
    pass_rate = (pass_cnt / n) * 100.0
    if compact:

        def metric(value):
            return round(value, 4) if round_metrics and value is not None else value

        summary = dict(
            n=n,
            mean=metric(mean),
            range=metric(rng),
            six_sigma=metric(six_sigma),
            cp=metric(cp),
            cpk=metric(cpk),
            pp=metric(pp),
            ppk=metric(ppk),
            pass_count=pass_cnt,
            pass_rate=round(pass_rate, 2),
            last1=metric(xs[-1]),
            nelson_flags=[],
        )
        if not nelson:
            return summary
    ppm_observed = round(((n - pass_cnt) / n) * 1_000_000)

    ppm_expected = 0
    if std_overall > 1e-12:
        p_above = (1.0 - norm_cdf((upp_tol - mean) / std_overall)) if tol_type != "UNILATERAL_LOWER" else 0.0
        p_below = norm_cdf((low_tol - mean) / std_overall) if tol_type != "UNILATERAL_UPPER" else 0.0
        ppm_expected = round((p_above + p_below) * 1_000_000)

    ucl_i = mean + 3.0 * std_within
    lcl_i = mean - 3.0 * std_within
    ucl_mr = 3.267 * mr_bar

    # Nelson rules R1-R4 (RULE-014)
    nelson_violations = [False] * n
    flags = set()
    for i, x in enumerate(xs):
        if std_within > 1e-12 and (x > ucl_i or x < lcl_i):
            nelson_violations[i] = True
            flags.add("R1:超3σ控制限")

    run_side, last_side = 0, 0
    for i, x in enumerate(xs):
        side = 1 if x > mean else (-1 if x < mean else 0)
        if side != 0 and side == last_side:
            run_side += 1
        else:
            run_side = 1 if side != 0 else 0
            last_side = side
        if run_side >= 9:
            nelson_violations[i] = True
            flags.add("R2:连续9点同侧")

    inc, dec = 1, 1
    for i in range(1, n):
        if xs[i] > xs[i - 1]:
            inc += 1
            dec = 1
        elif xs[i] < xs[i - 1]:
            dec += 1
            inc = 1
        else:
            inc = dec = 1
        if inc >= 6 or dec >= 6:
            nelson_violations[i] = True
            flags.add("R3:连续6点趋势")

    alt, prev_dir = 1, 0
    for i in range(1, n):
        d = 1 if xs[i] > xs[i - 1] else (-1 if xs[i] < xs[i - 1] else 0)
        if d != 0 and d == -prev_dir:
            alt += 1
        else:
            alt = 2 if d else 1
        prev_dir = d
        if alt >= 14:
            nelson_violations[i] = True
            flags.add("R4:连续14点交替")

    if compact:
        summary["nelson_flags"] = sorted(flags)
        return summary

    # Normal Probability Q-Q & Anderson-Darling
    sorted_xs = sorted(xs)
    qq_points = []
    ad_s = 0.0
    for i, val in enumerate(sorted_xs):
        p_plot = (i + 1 - 0.3) / (n + 0.4)
        qq_points.append({"val": round(val, 4), "z_exp": round(norm_inv(p_plot), 4), "pct": round(p_plot * 100, 2)})
        if std_overall > 1e-12:
            f1 = min(0.999999, max(0.000001, norm_cdf((val - mean) / std_overall)))
            f2 = min(0.999999, max(0.000001, norm_cdf((sorted_xs[n - 1 - i] - mean) / std_overall)))
            ad_s += (2 * (i + 1) - 1) * (math.log(f1) + math.log(1.0 - f2))

    ad_raw = (-n - ad_s / n) if (n > 1 and std_overall > 1e-12) else 0.0
    ad_adj = ad_raw * (1.0 + 0.75 / n + 2.25 / (n * n)) if n > 0 else 0.0
    if ad_adj >= 0.6:
        ad_p = math.exp(1.2937 - 5.709 * ad_adj + 0.0186 * ad_adj * ad_adj)
    elif ad_adj >= 0.34:
        ad_p = math.exp(0.9177 - 4.279 * ad_adj - 1.38 * ad_adj * ad_adj)
    elif ad_adj >= 0.2:
        ad_p = 1.0 - math.exp(-8.318 + 42.796 * ad_adj - 59.938 * ad_adj * ad_adj)
    else:
        ad_p = 1.0 - math.exp(-13.436 + 101.14 * ad_adj - 223.73 * ad_adj * ad_adj)
    ad_p = max(0.005, min(0.999, ad_p))

    def r4(v: Optional[float]) -> Optional[float]:
        return None if v is None else round(v, 4)

    return {
        "n": n,
        "mean": round(mean, 4),
        "min": round(mn, 4),
        "max": round(mx, 4),
        "range": round(rng, 4),
        "std_overall": round(std_overall, 5),
        "std_within": round(std_within, 5),
        "six_sigma": round(six_sigma, 4),
        "cp": r4(cp),
        "cpk": r4(cpk),
        "pp": r4(pp),
        "ppk": r4(ppk),
        "pass_count": pass_cnt,
        "pass_rate": round(pass_rate, 2),
        "ppm_observed": ppm_observed,
        "ppm_expected": ppm_expected,
        "last1": round(xs[-1], 4),
        "mr_values": [round(m, 4) for m in mr_values],
        "mr_bar": round(mr_bar, 4),
        "ucl_i": round(ucl_i, 4),
        "lcl_i": round(lcl_i, 4),
        "ucl_mr": round(ucl_mr, 4),
        "nelson_violations": nelson_violations,
        "nelson_flags": sorted(flags),
        "ad_stat": round(ad_raw, 4),
        "ad_p_value": round(ad_p, 4),
        "qq_points": qq_points,
        "small_sample_warning": n < 25,
    }


# --- Strict Whitelist AST Safe Formula Evaluator (RULE-015, ZERO eval/exec!) ---
_SAFE_FUNCS = {
    "abs": lambda *a: abs(a[0]) if len(a) == 1 else _err("abs 仅接受 1 个参数"),
    "sqrt": lambda *a: math.sqrt(a[0]) if len(a) == 1 and a[0] >= 0 else _err("sqrt 参数须为单个非负数"),
    "min": lambda *a: min(a) if len(a) >= 1 else _err("min 至少需要 1 个参数"),
    "max": lambda *a: max(a) if len(a) >= 1 else _err("max 至少需要 1 个参数"),
    "avg": lambda *a: (sum(a) / len(a)) if len(a) >= 1 else _err("avg 至少需要 1 个参数"),
}


def _err(msg: str) -> float:
    raise ValueError(msg)


def _eval_ast_node(node: ast.AST, env: Dict[str, float]) -> float:
    if isinstance(node, ast.Expression):
        return _eval_ast_node(node.body, env)
    if isinstance(node, ast.Constant) and isinstance(node.value, (int, float)) and not isinstance(node.value, bool):
        return float(node.value)
    if isinstance(node, ast.Name):
        if node.id in env:
            return float(env[node.id])
        raise ValueError(f"未授权标识符或未知变量: {node.id}")
    if isinstance(node, ast.UnaryOp):
        v = _eval_ast_node(node.operand, env)
        if isinstance(node.op, ast.UAdd):
            return +v
        if isinstance(node.op, ast.USub):
            return -v
        raise ValueError("不支持的一元运算符")
    if isinstance(node, ast.BinOp):
        l = _eval_ast_node(node.left, env)
        r = _eval_ast_node(node.right, env)
        if isinstance(node.op, ast.Add):
            return l + r
        if isinstance(node.op, ast.Sub):
            return l - r
        if isinstance(node.op, ast.Mult):
            return l * r
        if isinstance(node.op, ast.Div):
            if abs(r) < 1e-12:
                raise ValueError("公式求值发生除零错误")
            return l / r
        raise ValueError("不支持的二元运算符（仅允许 + - * /）")
    if isinstance(node, ast.Call):
        if not isinstance(node.func, ast.Name):
            raise ValueError("禁止属性调用或嵌套调用 (RULE-015)")
        fn_name = node.func.id.lower()
        if fn_name not in _SAFE_FUNCS or node.keywords:
            raise ValueError(f"未授权函数: {node.func.id}（白名单: abs, sqrt, min, max, avg）")
        args = [_eval_ast_node(arg, env) for arg in node.args]
        return float(_SAFE_FUNCS[fn_name](*args))
    raise ValueError(f"公式包含禁止语法节点: {type(node).__name__} (RULE-015)")


def safe_evaluate_formula(expr: str, var_map: Dict[str, float]) -> float:
    """Safely evaluate custom functional dimension expressions without eval()."""
    if not expr or not expr.strip():
        raise ValueError("公式表达式不能为空")
    env: Dict[str, float] = {}
    idx = 0

    def repl(match: re.Match) -> str:
        nonlocal idx
        key = match.group(1).strip()
        if key not in var_map or var_map[key] is None or not math.isfinite(float(var_map[key])):
            raise KeyError(f"缺失依赖测点值: {key}")
        var_name = f"__p{idx}"
        idx += 1
        env[var_name] = float(var_map[key])
        return var_name

    py_expr = re.sub(r"\{([^}]+)\}", repl, expr)
    try:
        tree = ast.parse(py_expr, mode="eval")
    except SyntaxError as exc:
        raise ValueError(f"公式语法错误: {exc.msg}") from exc
    return round(_eval_ast_node(tree, env), 4)


# --- Gradient Color Scale Validator & Evaluator (FR-014 / RULE-022) ---
def validate_color_bands(bands: List[Dict[str, Any]], metric_type: str) -> None:
    if not isinstance(bands, list) or len(bands) < 2:
        raise ValueError("梯度色差至少需要 2 个连续区间")
    ordered = sorted(bands, key=lambda b: float(b["min"]))
    for i, b in enumerate(ordered):
        mn, mx = float(b["min"]), float(b["max"])
        if mx <= mn:
            raise ValueError(f"色带 [{b.get('label', i)}] 上限必须严格大于下限")
        if i > 0:
            prev_mx = float(ordered[i - 1]["max"])
            if abs(mn - prev_mx) > 1e-6:
                raise ValueError(f"RULE-022: 梯度区间存在断层或重叠 ({prev_mx} -> {mn})")


def evaluate_color(
    val: float,
    upp_tol: float,
    low_tol: float,
    color_scale: Dict[str, Any],
    cpk: Optional[float] = None,
    tol_type: str = "BILATERAL",
) -> Dict[str, Any]:
    bands = color_scale.get("bands") or []
    mtype = color_scale.get("metric_type", "TOL_PCT")
    if val is None or not bands or (mtype == "CPK" and (cpk is None or not math.isfinite(cpk))):
        return {
            "color": "#cbd5e1",
            "textColor": "#334155",
            "label": "未测" if val is None else "N/A",
            "level": "MISSING",
            "pct": None,
        }
    pct = tolerance_pct(val, upp_tol, low_tol, tol_type)
    if mtype == "CPK":
        target = cpk
        for b in bands:
            if float(b["min"]) <= target < float(b["max"]):
                return {**b, "pct": round(pct, 1)}
        return {**bands[-1], "pct": round(pct, 1)}

    if mtype == "TOL_PCT" and color_scale.get("id") == "cs_tol_pct":
        level = severity_for(val, upp_tol, low_tol, tol_type)
        if level != "OK":
            for b in bands:
                if b.get("level") == level:
                    return {**b, "pct": round(pct, 1)}
    metric = abs(val) if mtype == "ABS_MM" else pct
    for i, b in enumerate(bands):
        mn, mx = float(b["min"]), float(b["max"])
        if (mn <= metric <= mx) if i == 0 else (mn < metric <= mx):
            return {**b, "pct": round(pct, 1)}
    return {**bands[-1], "pct": round(pct, 1)}


def pearson_r(xs: List[float], ys: List[float]) -> Optional[float]:
    """Compute Pearson correlation coefficient r for two aligned series."""
    n = min(len(xs), len(ys))
    if n < 4:
        return None
    mx = sum(xs[:n]) / n
    my = sum(ys[:n]) / n
    num = sum((xs[i] - mx) * (ys[i] - my) for i in range(n))
    dx = math.sqrt(sum((xs[i] - mx) ** 2 for i in range(n)))
    dy = math.sqrt(sum((ys[i] - my) ** 2 for i in range(n)))
    if dx < 1e-12 or dy < 1e-12:
        return None
    return round(max(-1.0, min(1.0, num / (dx * dy))), 4)


def compute_drift_forecast(
    records: List[Dict[str, Any]],
    upp_tol: float,
    low_tol: float,
    tol_type: str = "BILATERAL",
    horizon: int = 8,
) -> Dict[str, Any]:
    """Weighted linear regression + EWMA drift extrapolator to estimate remaining cycles before OOT."""
    valid = valid_records(records)
    n = len(valid)
    if n < 6:
        return {
            "available": False,
            "n": n,
            "risk_level": "INSUFFICIENT",
            "slope_per_unit": None,
            "r_squared": None,
            "ewma_last": None,
            "fitted_last": None,
            "direction": "NONE",
            "target_limit": None,
            "target_limit_label": "",
            "cycles_to_oot": None,
            "forecast_vals": [],
            "summary": "有效样本不足 6 台，暂不外推趋势",
        }

    xs = [float(r["val"]) for r in valid]
    tail = xs[-min(n, 20):]
    m = len(tail)

    # EWMA smoothing (lambda = 0.30) for robust level estimation
    lam = 0.30
    ewma = tail[0]
    for v in tail[1:]:
        ewma = lam * v + (1.0 - lam) * ewma

    # Exponentially-weighted least squares on recent tail
    weights = [0.88 ** (m - 1 - i) for i in range(m)]
    w_sum = sum(weights)
    t_bar = sum(weights[i] * i for i in range(m)) / w_sum
    y_bar = sum(weights[i] * tail[i] for i in range(m)) / w_sum
    s_tt = sum(weights[i] * ((i - t_bar) ** 2) for i in range(m))
    s_ty = sum(weights[i] * (i - t_bar) * (tail[i] - y_bar) for i in range(m))
    slope = (s_ty / s_tt) if s_tt > 1e-12 else 0.0
    intercept = y_bar - slope * t_bar
    fitted_last = intercept + slope * (m - 1)

    ss_tot = sum(weights[i] * ((tail[i] - y_bar) ** 2) for i in range(m))
    ss_res = sum(weights[i] * ((tail[i] - (intercept + slope * i)) ** 2) for i in range(m))
    r_sq = max(0.0, min(1.0, 1.0 - (ss_res / ss_tot))) if ss_tot > 1e-12 else 0.0

    # Anchor forecast at blend of EWMA & fitted regression endpoint to avoid wild spikes
    anchor = 0.6 * fitted_last + 0.4 * ewma
    forecast_vals = [round(anchor + slope * step, 4) for step in range(1, max(1, horizon) + 1)]

    tol_span = max(abs(upp_tol - low_tol), abs(upp_tol), abs(low_tol), 0.1)
    min_slope = max(tol_span * 0.0035, 0.0025)

    has_upper = tol_type != "UNILATERAL_LOWER"
    has_lower = tol_type != "UNILATERAL_UPPER"
    last_val = tail[-1]
    already_oot = is_oot(last_val, upp_tol, low_tol, tol_type) or is_oot(anchor, upp_tol, low_tol, tol_type)

    direction = "UP" if slope > min_slope else ("DOWN" if slope < -min_slope else "FLAT")
    target_limit = None
    target_limit_label = ""
    cycles_to_oot = None
    risk_level = "STABLE"
    summary = "趋势受控，近期无明显单向漂移风险"

    if direction == "UP" and has_upper:
        target_limit = upp_tol
        target_limit_label = "USL"
    elif direction == "DOWN" and has_lower:
        target_limit = low_tol
        target_limit_label = "LSL"

    if already_oot:
        if target_limit is not None and r_sq >= 0.08:
            risk_level = "ALREADY_OOT"
            cycles_to_oot = 0
            summary = f"已超差且仍以 {slope:+.4f} mm/台 向 {target_limit_label} 持续偏移"
        else:
            risk_level = "ALREADY_OOT"
            cycles_to_oot = 0
            summary = "最新状态已超出公差带，建议结合工艺事件排查"
    elif target_limit is not None and r_sq >= 0.10:
        dist = target_limit - anchor
        if (direction == "UP" and dist > 0) or (direction == "DOWN" and dist < 0):
            rem = dist / slope
            if 0 < rem <= 5.5:
                cycles_to_oot = max(1, int(round(rem)))
                risk_level = "IMMINENT"
                summary = f"预计约 {cycles_to_oot} 台后触碰 {target_limit_label} ({target_limit:+.2f} mm)，漂移速率 {slope:+.4f} mm/台"
            elif 5.5 < rem <= 18.0:
                cycles_to_oot = int(round(rem))
                risk_level = "WARNING"
                summary = f"按当前速率 ({slope:+.4f} mm/台) 预计约 {cycles_to_oot} 台后逼近 {target_limit_label}"
            elif 18.0 < rem <= 35.0:
                cycles_to_oot = int(round(rem))
                risk_level = "WATCH"
                summary = f"存在缓慢单向漂移，预计约 {cycles_to_oot} 台后接近 {target_limit_label}"

    return {
        "available": True,
        "n": n,
        "risk_level": risk_level,
        "slope_per_unit": round(slope, 5),
        "r_squared": round(r_sq, 3),
        "ewma_last": round(ewma, 4),
        "fitted_last": round(anchor, 4),
        "last_val": round(last_val, 4),
        "direction": direction,
        "target_limit": target_limit,
        "target_limit_label": target_limit_label,
        "cycles_to_oot": cycles_to_oot,
        "forecast_vals": forecast_vals,
        "summary": summary,
    }


# --- Lightweight CAD Model Converter Adapter (FR-001 / EX-05) ---
def convert_lightweight_model(file_name: str, file_bytes: bytes) -> Tuple[str, str, str, str]:
    """Compatibility entry point for validated static GLB."""
    from model_geometry import convert

    mesh, msg = convert(file_name, file_bytes, 1000)
    return ("READY", "GLB", str(mesh["triangles"]), msg) if mesh else ("FAILED", "N/A", "0", msg)


CPK_TARGET = 1.33


def summarize_points(items):
    """Shared batch SPC and cockpit statistics over the full set of point estimates."""
    tot = len(items)
    n = sum(x["spc"]["n"] for x in items)
    eligible = sum(x["spc"]["cpk"] is not None for x in items)
    avg_pass = round(100 * sum(x["spc"]["pass_count"] for x in items) / n, 2) if n else None
    measured = [x["spc"] for x in items if x["spc"]["n"]]
    point_avg = (
        round(sum(p["pass_count"] / p["n"] for p in measured) * 100 / len(measured), 2) if measured else None
    )
    cpk_ok = sum(1 for x in items if x["spc"]["cpk"] is not None and x["spc"]["cpk"] >= CPK_TARGET)
    six_list = sorted(x["spc"]["six_sigma"] for x in items if x["spc"]["n"] > 1)
    cii = round(six_list[min(len(six_list) - 1, int(len(six_list) * 0.95))], 4) if six_list else None
    nelson_cnt = sum(1 for x in items if x["spc"]["nelson_flags"])

    return {
        "total_points": tot,
        "avg_pass_rate": avg_pass,
        "point_avg_pass_rate": point_avg,
        "measured_points": len(measured),
        "valid_count": n,
        "coverage_rate": round(100 * len(measured) / tot, 2) if tot else None,
        "cpk_ok_count": cpk_ok,
        "cpk_ok_rate": round(100 * cpk_ok / eligible, 1) if eligible else None,
        "eligible": eligible,
        "cii": cii,
        "nelson_count": nelson_cnt,
    }
