"""Read-only dimension quality overview. VIN identity stays local to each object."""
from collections import Counter, defaultdict

from service_core import AppError, now_str
from spc_engine import CPK_TARGET, compute_spc, is_oot, summarize_points, valid_records

KEY_LEVELS = ("CC", "SC", "KPC")


def rates(counts):
    result = {}
    for prefix in ("", "key_"):
        n = counts[prefix + "valid_count"]
        passed = counts[prefix + "pass_count"]
        result.update({prefix + "valid_count": n, prefix + "pass_count": passed,
                       prefix + "pass_rate": round(100 * passed / n, 2) if n else None})
    return result


def overview(points, samples, alerts):
    data = summarize_points(points)
    key = [p["spc"] for p in points if p["level"] in KEY_LEVELS]
    n = sum(s["n"] for s in key)
    data.update(
        sample_count=samples, pass_count=sum(p["spc"]["pass_count"] for p in points),
        key_points=len(key), key_valid_count=n,
        key_pass_rate=round(100 * sum(s["pass_count"] for s in key) / n, 2) if n else None,
        small_count=sum(0 < p["spc"]["n"] < 25 for p in points),
        alert_count=len(alerts),
        pending_count=sum(a["status"] not in ("Closed", "FalsePositive") for a in alerts),
    )
    return data


def linked_alerts(conn, oid, reading_ids):
    """Only count tickets with evidence in the effective measurement window."""
    if not reading_ids:
        return []
    rows = conn.execute("""
        SELECT a.id,a.object_id,a.feature,a.severity,a.rule_type,a.status,a.created_at,e.value_id
        FROM dimension_alerts a JOIN alert_events e ON a.id=e.alert_id WHERE a.object_id=?
    """, (oid,))
    tickets = {}
    for row in rows:
        if row["value_id"] in reading_ids and row["id"] not in tickets:
            ticket = dict(row)
            ticket.pop("value_id")
            tickets[row["id"]] = ticket
    return list(tickets.values())


def quality_window(service, user, oid, shift, window_n, scope):
    """One object and one sample window, shared by overview and benchmarking."""
    samples = service._samples(oid, shift, window_n, **scope)[1]
    counts = {sample["vin"]: Counter() for sample in samples}
    records = service._bulk_records(oid, shift, set(counts), scope=scope)
    selected = set()
    local = []
    for pt in service.list_points(user, oid):
        rows = valid_records(records.get(pt["id"], ()))
        spec = pt["upp_tol"], pt["low_tol"], pt["tol_type"]
        stats = compute_spc(rows, *spec, compact=True)
        level = pt["kpc_level"]
        local.append(dict(object_id=oid, point_id=pt["id"], code=pt["point_code"],
                          area=pt["area"], level=level, spc=stats))
        for row in rows:
            selected.add(row["id"])
            count = counts[row["vin"]]
            passed = not is_oot(row["val"], *spec)
            count["valid_count"] += 1
            count["pass_count"] += passed
            if level in KEY_LEVELS:
                count["key_valid_count"] += 1
                count["key_pass_count"] += passed
    return samples, counts, local, linked_alerts(service.conn, oid, selected)


class CockpitService:
    def get_cockpit(self, user, object_id="ALL", vehicle="", brand="", project_code="",
                    org_unit_type="", org_unit_name="", window_n=30, shift="ALL", **scope):
        self.check_perm(user, "viewAnalytics", "尺寸质量驾驶舱")
        single = object_id != "ALL"
        if single:
            self.check_object_scope(user, object_id)
        elif any(scope.get(k) for k in ("device_code", "remeasure_seq", "last1_vin")):
            raise AppError(422, "请先选择单个测量对象，再指定设备、版本或 Last 1")
        targets = [
            o for o in self.list_objects(user)
            if (not single or o["id"] == object_id)
            and (not vehicle or o["vehicle"] == vehicle)
            and (not brand or o["brand"] == brand)
            and (not project_code or o["project_code"] == project_code)
            and (not org_unit_type or o["org_unit_type"] == org_unit_type)
            and (not org_unit_name or o["org_unit_name"] == org_unit_name)
        ]
        daily = defaultdict(Counter)
        objects, points, alerts, vins = [], [], [], []
        for obj in targets:
            oid = obj["id"]
            samples, counts, local, tickets = quality_window(self, user, oid, shift, window_n, scope)
            for sample in samples:
                count = counts[sample["vin"]]
                daily[sample["measure_time"][:10]].update(count)
                if single:
                    vins.append(dict(vin=sample["vin"], time=sample["measure_time"], **rates(count)))
            objects.append(dict(
                id=oid, brand=obj["brand"], project_code=obj["project_code"], project_name=obj["project_name"],
                org_unit_type=obj["org_unit_type"], org_unit_name=obj["org_unit_name"],
                vehicle=obj["vehicle"], name=obj["name"],
                latest=samples[-1]["measure_time"] if samples else None,
                **overview(local, len(samples), tickets)
            ))
            points.extend(local)
            alerts.extend(tickets)

        risks = []
        for point in points:
            s = point["spc"]
            oot = s["n"] - s["pass_count"]
            if oot or s["nelson_flags"] or (s["cpk"] is not None and s["cpk"] < CPK_TARGET):
                risks.append(dict(object_id=point["object_id"], point_id=point["point_id"],
                                  code=point["code"], area=point["area"], level=point["level"],
                                  n=s["n"], oot=oot, cpk=s["cpk"], flags=s["nelson_flags"]))
        risks.sort(key=lambda p: (-p["oot"], p["level"] == "GENERAL",
                                  p["cpk"] if p["cpk"] is not None else float("inf"), p["code"]))
        return dict(
            generated_at=now_str(), objects=objects, vins=vins,
            summary=overview(points, sum(o["sample_count"] for o in objects), alerts),
            daily=[dict(day=day, **rates(daily[day])) for day in sorted(daily)],
            levels=[dict(level=level, **summarize_points([p for p in points if p["level"] == level]))
                    for level in (*KEY_LEVELS, "GENERAL")],
            risks=risks, alerts=sorted(alerts, key=lambda t: (t["created_at"], t["id"]), reverse=True),
        )
