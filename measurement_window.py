"""Transaction-local maintenance of per-VIN sample counts and windowed detail reads."""

from collections import defaultdict
from service_core import AppError


def chunks(values, size=400):
    batch = list(values)
    for start in range(0, len(batch), size):
        yield batch[start : start + size]


def placeholders(items):
    return ",".join("?" for _ in items)


def install_index(conn):
    from spc_engine import is_oot

    conn.create_function("is_oot", 4, is_oot)
    conn.execute(
        """CREATE TABLE sample_index(
          object_id TEXT REFERENCES org_objects(id) ON DELETE CASCADE, vin TEXT, shift TEXT,
          measure_time TEXT NOT NULL, total_count INTEGER NOT NULL, oot_count INTEGER NOT NULL,
          PRIMARY KEY(object_id,vin,shift)) WITHOUT ROWID"""
    )
    conn.execute("CREATE INDEX idx_fd_sample ON functional_dim_values(func_dim_id,vin)")
    for obj in conn.execute("SELECT id FROM org_objects"):
        refresh_index(conn, obj[0])


def refresh_index(conn, oid, vins=None):
    """Refresh exactly the affected VINs in the same write transaction as the source rows."""
    for batch in [None] if vins is None else chunks(set(vins)):
        where = "object_id=?"
        args = [oid]
        if batch:
            where += f" AND vin IN ({placeholders(batch)})"
            args.extend(batch)
        conn.execute("DELETE FROM sample_index WHERE " + where, args)
        conn.execute(
            f"""INSERT INTO sample_index
            SELECT v.object_id,v.vin,v.shift,MAX(v.measure_time),SUM(v.is_outlier=0),
                   SUM(v.is_outlier=0 AND is_oot(v.deviation,p.upp_tol,p.low_tol,p.tol_type))
            FROM current_values v JOIN measurement_points p ON p.id=v.point_id
            WHERE v.{where} GROUP BY v.object_id,v.vin,v.shift""",
            args,
        )


def selection(scope):
    """Device and exact active reading version. No filter means the current effective value."""
    device = (scope or {}).get("device_code", "")
    seq = (scope or {}).get("remeasure_seq")
    if not isinstance(device, str):
        raise AppError(422, "测量设备编号无效")
    if seq in ("", None):
        seq = None
    elif not str(seq).isascii() or not str(seq).isdigit() or len(str(seq)) > 10 or int(seq) < 1:
        raise AppError(422, "复测版本必须是正整数")
    return device, int(seq) if seq else None


def source(scope):
    # Apply the device/version predicates to both sides of the latest-reading comparison.
    device, seq = selection(scope)
    if not device and seq is None:
        return "current_values", []
    where, args = [], []
    if device:
        where.append("v.device_code=?")
        args.append(device)
    if seq:
        where.append("v.remeasure_seq=?")
        args.append(seq)
    same_device = "AND n.device_code=v.device_code" if device else ""
    higher = ("n.remeasure_seq=v.remeasure_seq AND n.id>v.id" if seq else
              "n.remeasure_seq>v.remeasure_seq OR (n.remeasure_seq=v.remeasure_seq AND n.id>v.id)")
    return f"""(SELECT v.* FROM effective_values v WHERE {' AND '.join(where)}
            AND NOT EXISTS (SELECT 1 FROM effective_values n WHERE n.object_id=v.object_id
                AND n.vin=v.vin AND n.point_id=v.point_id {same_device} AND ({higher})))""", args


def samples(conn, oid, shift, scope=None):
    table, args = source(scope)
    if args:
        table = f"""(SELECT v.vin,v.shift,MAX(v.measure_time) measure_time,SUM(v.is_outlier=0) total_count,
                SUM(v.is_outlier=0 AND is_oot(v.deviation,p.upp_tol,p.low_tol,p.tol_type)) oot_count,
                v.object_id FROM {table} v JOIN measurement_points p ON p.id=v.point_id
                WHERE v.object_id=? GROUP BY v.vin,v.shift)"""
        args.append(oid)
    else:
        table = "sample_index"
    # One VIN can have points remeasured on a different shift.
    rows = conn.execute(
        f"""SELECT vin,shift,measure_time,total_count,oot_count FROM {table}
        WHERE object_id=? AND (?='ALL' OR shift=?) ORDER BY measure_time,vin,shift""",
        (*args, oid, shift, shift),
    )
    result = {}
    for row in rows:
        item = dict(row)
        previous = result.pop(item["vin"], None)
        if previous:
            item["total_count"] += previous["total_count"]
            item["oot_count"] += previous["oot_count"]
        result[item["vin"]] = item
    return list(result.values())


def records(conn, oid, shift, vins, point_ids=None, scope=None, periods=None):
    """Restrict measurements before materialization. Preserve chronological order across SQL chunks."""
    result = defaultdict(list)
    if point_ids is not None and not point_ids:
        return result
    table, filters = source(scope)
    for batch in chunks(vins):
        args = [*filters, oid, *batch]
        sql = f"""SELECT id,batch_id,point_id,vin,remeasure_seq,measure_time,shift,device_code,tolerance_id,deviation AS val,
                is_outlier,outlier_reason FROM {table}
                WHERE object_id=? AND vin IN ({placeholders(batch)})"""
        if shift and shift != "ALL":
            sql += " AND shift=?"
            args.append(shift)
        if periods:
            # Bound the two explicit intervals before loading a potentially large all-history window.
            sql += """ AND ((measure_time BETWEEN ? AND ?) OR (measure_time BETWEEN ? AND ?))"""
            args.extend(periods)
        if point_ids:
            sql += f" AND point_id IN ({placeholders(point_ids)})"
            args.extend(point_ids)
        for row in conn.execute(sql, args):
            result[row["point_id"]].append(dict(row))
    for values in result.values():
        values.sort(key=lambda r: (r["measure_time"], r["remeasure_seq"], r["id"]))
    return result


def fd_records(conn, fd_id, shift, vins):
    result = []
    for batch in [None] if vins is None else chunks(vins):
        args = [fd_id]
        sql = """SELECT id,vin,measure_time,shift,deviation AS val,0 AS is_outlier,
                      0 AS is_revoked,0 AS is_superseded,'' AS outlier_reason
               FROM functional_dim_values WHERE func_dim_id=?"""
        if batch:
            sql += f" AND vin IN ({placeholders(batch)})"
            args.extend(batch)
        if shift and shift != "ALL":
            sql += " AND shift=?"
            args.append(shift)
        result.extend(dict(r) for r in conn.execute(sql, args))
    result.sort(key=lambda r: (r["measure_time"], r["id"]))
    return result
