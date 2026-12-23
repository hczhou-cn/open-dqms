"""Read-only two-period process comparisons. Always bind the same VIN cohort to all points."""
from collections import defaultdict
from datetime import datetime

import measurement_window as window
from service_core import AppError
from spc_engine import compute_spc, is_oot


def timestamp(value, end=False):
    try:
        if not isinstance(value, str) or len(value) not in (10, 16, 19):
            raise ValueError
        dt = datetime.fromisoformat(value)
        if dt.tzinfo is not None:
            raise ValueError
    except ValueError:
        raise AppError(422, "请完整填写有效的工厂本地日期和时间")
    if end and len(value) == 10:
        dt = dt.replace(hour=23, minute=59, second=59)
    elif end and len(value) == 16:
        dt = dt.replace(second=59)
    return dt.isoformat(" ")


def boundary(params):
    mode = params.get("mode", "half")
    if mode == "ranges":
        a, b, c, d = [timestamp(params.get(k), k.endswith("end")) for k in
                      ("a_start", "a_end", "b_start", "b_end")]
        if not a <= b < c <= d:
            raise AppError(422, "A、B 区间须按时间先后排列，起止时间不能倒置或重叠")
        return mode, [a, b, c, d]
    if mode == "split":
        return mode, [timestamp(params.get("split_at"))]
    if mode in ("half", "shifts"):
        return mode, []
    raise AppError(422, "无效的周期对比方式")


def side(record, mode, limits, first):
    if mode == "half":
        return 0 if record["vin"] in first else 1
    if mode == "shifts":
        return {"A班": 0, "B班": 1}.get(record["shift"])
    stamp = record["measure_time"].replace("T", " ")
    if len(stamp) == 10:
        stamp += " 00:00:00"
    if mode == "split":
        return int(stamp >= limits[0])
    # Date/time controls specify whole seconds. Include the complete final second.
    stamp = stamp[:19]
    if limits[0] <= stamp <= limits[1]:
        return 0
    if limits[2] <= stamp <= limits[3]:
        return 1
    return None


def spec(row):
    return row["upp_tol"], row["low_tol"], row["tol_type"]


def metrics(records, limits, versions, historical):
    n = len(records)
    source = "固定公差"
    if historical and n:
        used = {r["tolerance_id"] for r in records}
        if not used.issubset(versions):
            source = "缺少版本"
        elif len({spec(versions[k]) for k in used}) > 1:
            source = "混合公差"
        else:
            limits = spec(versions[next(iter(used))])
            source = "测量时"
    result = compute_spc(records, *limits, compact=True, round_metrics=False)
    mixed = source in ("混合公差", "缺少版本")
    if source == "混合公差":
        result["pass_count"] = sum(not is_oot(r["val"], *spec(versions[r["tolerance_id"]])) for r in records)
    rate = 100 * result["pass_count"] / n if n and source != "缺少版本" else None
    return dict(n=n, mean=result["mean"], six_sigma=result["six_sigma"] if n >= 2 else None,
                cpk=None if mixed else result["cpk"], pass_rate=rate, flags=result["nelson_flags"],
                spec=None if mixed or (historical and not n) else limits, source=source)


def delta(a, b, key):
    return None if a[key] is None or b[key] is None else round(b[key] - a[key], 6)


def compare(a, b):
    changes = {k: delta(a, b, k) for k in ("cpk", "mean", "six_sigma", "pass_rate")}
    if min(a["n"], b["n"]) < 2:
        reason = "样本不足"
    elif not a["spec"] or not b["spec"]:
        reason = next(x["source"] for x in (a, b) if not x["spec"])
    elif a["spec"] != b["spec"]:
        reason = "公差不同"
    elif changes["cpk"] is None:
        reason = "无组内波动"
    else:
        reason = ""
    if reason:
        changes["cpk"] = None
        verdict = reason
    elif changes["cpk"] > 0 and changes["pass_rate"] < 0:
        verdict = "能力升 · 合格率降"
    elif changes["cpk"] < 0 and changes["pass_rate"] > 0:
        verdict = "能力降 · 合格率升"
    else:
        verdict = "能力上升" if changes["cpk"] > 0 else "能力下降" if changes["cpk"] < 0 else "能力持平"
    return dict(delta=changes, verdict=verdict, small=min(a["n"], b["n"]) < 25)


class ImprovementService:
    def compare_periods(self, user, object_id, params, window_n=0, shift="ALL", **scope):
        self.check_perm(user, "viewAnalytics", "工程变更与改善评价")
        self.check_object_scope(user, object_id)
        mode, limits = boundary(params)
        basis = params.get("basis", "current")
        if basis not in ("current", "previous", "recorded"):
            raise AppError(422, "无效的公差口径")
        if mode == "shifts":
            shift = "ALL"
        if mode == "ranges":
            # The two explicit time ranges replace the common time window, not its device/version.
            window_n = 0
            scope.pop("start_time", None)
            scope.pop("end_time", None)
        samples = self._samples(object_id, shift, window_n, **scope)[1]
        vins = [r["vin"] for r in samples]
        first = set(vins[:len(vins)//2])
        points = self.list_points(user, object_id)
        focus = params.get("point_id")
        if focus:
            points = [p for p in points if p["id"] == focus]
            if not points:
                raise AppError(404, "当前对象下没有此测点")
        history = defaultdict(list)
        for row in self.conn.execute(
            """SELECT t.* FROM tolerance_versions t JOIN measurement_points p ON p.id=t.point_id
               WHERE p.object_id=? ORDER BY t.point_id,t.effective_at,t.id""", (object_id,)
        ):
            history[row["point_id"]].append(dict(row))
        ids = [focus] if focus else None
        if mode == "ranges":
            # Include date-only rows and fractional seconds, then apply precise bounds in side().
            bounds = [v[:10] if i % 2 == 0 else v[:10] + "T23:59:59.999999" for i, v in enumerate(limits)]
            grouped = window.records(self.conn, object_id, shift, vins, ids, scope, periods=bounds)
        else:
            grouped = self._bulk_records(object_id, shift, vins, ids, scope=scope)
        items = []
        cohorts = [set(), set()]
        times = [{}, {}]
        for p in points:
            pid = p["id"]
            versions = history[pid]
            if basis == "previous" and len(versions) < 2:
                continue
            selected = spec(versions[-2]) if basis == "previous" else spec(p)
            lookup = {v["id"]: v for v in versions}
            parts, excluded = [[], []], [0, 0]
            for r in grouped.get(pid, []):
                index = side(r, mode, limits, first)
                if index is None:
                    continue
                cohorts[index].add(r["vin"])
                stamp = r["measure_time"]
                span = times[index]
                if not span or stamp < span["start"]:
                    span["start"] = stamp
                if "end" not in span or stamp > span["end"]:
                    span["end"] = stamp
                if r["is_outlier"]:
                    excluded[index] += 1
                else:
                    parts[index].append(r)
            a, b = [metrics(rows, selected, lookup, basis == "recorded") for rows in parts]
            baseline = basis == "recorded" and any(
                r["tolerance_id"] in lookup and lookup[r["tolerance_id"]]["operator"] == "migration"
                for part in parts for r in part
            )
            item = dict(baseline=baseline, point_id=pid, point_code=p["point_code"], area=p["area"], kpc_level=p["kpc_level"],
                        a=a, b=b, excluded=excluded, current=spec(p), **compare(a, b))
            if len(versions) >= 2:
                # Counterfactual: hold period B observations fixed, change only the limits.
                old, new = versions[-2:]
                item["change"] = dict(reason=new["reason"], effective_at=new["effective_at"],
                                      old=metrics(parts[1], spec(old), lookup, False),
                                      new=metrics(parts[1], spec(new), lookup, False))
            if focus:
                item["history"] = [dict(v, result=metrics(parts[1], spec(v), lookup, False)) for v in versions]
                item["series"] = [[dict(vin=r["vin"], time=r["measure_time"], val=r["val"]) for r in rows]
                                  for rows in parts]
            items.append(item)
        periods = [dict(count=len(cohorts[i]), start=t.get("start", ""), end=t.get("end", ""))
                   for i, t in enumerate(times)]
        return dict(items=items, mode=mode, basis=basis, limits=limits, periods=periods,
                    scope=dict(scope, window_n=window_n, shift=shift), revision=self._revision(),
                    candidates=len(vins), total_points=len(points))
