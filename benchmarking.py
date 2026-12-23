"""Compare authorized production groups without pooling raw values across different points."""
from cockpit import overview, quality_window
from service_core import AppError, now_str

DIMENSIONS = ("brand", "vehicle", "plant", "workshop", "line", "device", "supplier")


def group_key(obj, dimension, device):
    # Line and device codes may be reused at different plants.
    if dimension == "brand":
        v = (obj.get("brand") or "").strip()
        return (v,) if v else ()
    if dimension == "workshop":
        v = (obj.get("org_unit_name") or obj.get("workshop") or "").strip()
        return (v,) if v else ()
    if dimension == "line":
        return (obj["plant"], obj["production_line"]) if obj["production_line"].strip() else ()
    if dimension == "device":
        return (obj["plant"], device)
    value = obj["supplier_code" if dimension == "supplier" else dimension]
    return (value,) if value and value.strip() else ()


class BenchmarkService:
    def get_benchmark(self, user, dimension="vehicle", object_id="ALL", vehicle="", brand="",
                      project_code="", org_unit_type="", org_unit_name="",
                      window_n=30, shift="ALL", **scope):
        self.check_perm(user, "viewAnalytics", "多维度对标分析")
        if dimension not in DIMENSIONS:
            raise AppError(422, "未知对标维度")
        if object_id != "ALL":
            self.check_object_scope(user, object_id)
        if any(scope.get(k) for k in ("device_code", "last1_vin", "remeasure_seq")):
            raise AppError(422, "对标仅支持样本数、日期和班次，各组独立取样")
        if window_n < 0 or shift not in ("ALL", "A班", "B班"):
            raise AppError(422, "样本数或班次无效")
        groups = {}
        unmatched = []
        for obj in self.list_objects(user):
            oid = obj["id"]
            if ((object_id != "ALL" and oid != object_id)
                    or (vehicle and obj["vehicle"] != vehicle)
                    or (brand and obj["brand"] != brand)
                    or (project_code and obj["project_code"] != project_code)
                    or (org_unit_type and obj["org_unit_type"] != org_unit_type)
                    or (org_unit_name and obj["org_unit_name"] != org_unit_name)):
                continue
            devices = [""]
            if dimension == "device":
                devices = [r[0] for r in self.conn.execute(
                    "SELECT DISTINCT device_code FROM effective_values WHERE object_id=? ORDER BY device_code",
                    (oid,))]
                if not devices or any(not code.strip() for code in devices):
                    unmatched.append(obj["name"])
                devices = [code for code in devices if code.strip()]
            for device in devices:
                key = group_key(obj, dimension, device)
                sample_scope = dict(scope, device_code=device)
                samples, _, points, tickets = quality_window(self, user, oid, shift, window_n, sample_scope)
                group = groups.setdefault(key, dict(points=[], tickets={}, members=[]))
                group["points"].extend(points)
                group["tickets"].update((a["id"], a) for a in tickets)
                group["members"].append(dict(
                    id=oid, name=obj["name"], brand=obj["brand"], project_code=obj["project_code"],
                    org_unit_type=obj["org_unit_type"], org_unit_name=obj["org_unit_name"],
                    vehicle=obj["vehicle"], plant=obj["plant"],
                    production_line=obj["production_line"], supplier_code=obj["supplier_code"],
                    device_code=device, first=samples[0]["measure_time"] if samples else None,
                    last=samples[-1]["measure_time"] if samples else None,
                    **overview(points, len(samples), tickets)
                ))

        result = []
        for key, group in groups.items():
            members = group["members"]
            n = sum(m["sample_count"] for m in members)
            result.append(dict(
                label=key[-1] if key else "未维护", plant=key[0] if len(key) == 2 else "",
                assigned=bool(key), members=members,
                **overview(group["points"], n, list(group["tickets"].values()))
            ))
        return dict(dimension=dimension, groups=result, unmatched=unmatched, generated_at=now_str())
