"""Measurement-window alerts. Caller owns the write transaction and permission checks."""

import hashlib
import json
import math
from rule_profiles import Profiles
import uuid
from datetime import datetime

import alert_delivery
import measurement_window as window
from spc_engine import compute_spc, is_oot, severity_for

RUN = "CONSECUTIVE_OOT"
CPK = "LOW_CPK"
RATE = "LOW_PASS"
RANK = {"YELLOW": 1, "RED": 2, "PURPLE": 3}
DRIFT = "DRIFT"
RULES = ("SINGLE_OOT", RUN, CPK, RATE, DRIFT)


def _plan(points, profiles):
    plan = [(p, profiles.resolve(p)) for p in points]
    size = max((max(r["run_length"], r["window_n"], r["drift_n"] if r["drift_enabled"] else 0)
                for _, r in plan), default=1)
    return plan, size


def _inspect(samples, plan, index, cfg, record=None):
    """Same VIN order, valid-point denominator and Cpk algorithm for Andon and tickets."""
    latest = samples[-1]
    vins = [s["vin"] for s in samples]
    total = latest["total_count"]
    rate = 100 * (total - latest["oot_count"]) / total if total else None
    signal = dict(vin=vins[-1], valid=total, pass_rate=round(rate, 2) if total else None,
                  low_pass=rate is not None and rate < cfg["pass_min"], continuous=[], low_cpk=[],
                  run_eligible=0, cpk_eligible=0, pass_min=cfg["pass_min"], drift=[], drift_eligible=0,
                  single=[], drift_points=0, runs=[], scoped=False)
    if record and signal["low_pass"]:
        rows = sorted((v[vins[-1]] for v in index.values() if vins[-1] in v), key=lambda r: r["id"])
        if rows:
            desc = (f"单车合格率 {rate:.2f}% < {cfg['pass_min']:g}% · "
                    f"合格 {total - latest['oot_count']} / 有效 {total} 点")
            record(RATE, None, rows, rate, cfg["pass_min"], desc)
    for p, rules in plan:
        run, n = rules["run_length"], rules["window_n"]
        if not record:
            signal["drift_points"] += int(rules["drift_enabled"])
            if any(rules[k] != cfg[k] for k in ("run_length", "window_n", "cpk_min")):
                signal["scoped"] = True
        by_vin = index.get(p["id"])
        if not by_vin or vins[-1] not in by_vin:
            continue
        spec = p["upp_tol"], p["low_tol"], p["tol_type"]
        if not record:
            severity = severity_for(by_vin[vins[-1]]["val"], *spec, rules["warning_pct"], rules["purple_pct"])
            if severity != "OK":
                signal["single"].append(dict(code=p["point_code"], severity=severity))
        if rules["drift_enabled"] and len(vins) >= rules["drift_n"]:
            tail = vins[-rules["drift_n"]:]
            if all(v in by_vin for v in tail):
                signal["drift_eligible"] += 1
                rows = [by_vin[v] for v in tail]
                values = [r["val"] for r in rows]
                delta = values[-1] - values[0]
                limit = rules["drift_delta"]
                if (abs(delta) >= limit or math.isclose(abs(delta), limit, rel_tol=1e-12)) and all(
                        (b > a if delta > 0 else b < a) for a, b in zip(values, values[1:])):
                    desc = (f"连续 {len(rows)} 台严格{'递增' if delta > 0 else '递减'} · "
                            f"首尾差 {delta:+.8g} mm · 绝对值 ≥ {limit:g} mm")
                    signal["drift"].append(dict(code=p["point_code"], delta=delta, n=len(rows), limit=limit))
                    if record:
                        record(DRIFT, p, rows, delta, limit, desc)
        if len(vins) >= run and all(v in by_vin for v in vins[-run:]):
            signal["run_eligible"] += 1
            rows = [by_vin[v] for v in vins[-run:]]
            if all(is_oot(r["val"], *spec) for r in rows):
                signal["continuous"].append(p["point_code"])
                signal["runs"].append(dict(code=p["point_code"], n=run))
                if record:
                    record(RUN, p, rows, run, run, f"连续 {run} 台超差 · {vins[-run]} 至 {vins[-1]}")
        if len(vins) >= n and all(v in by_vin for v in vins[-n:]):
            rows = [by_vin[v] for v in vins[-n:]]
            cpk = compute_spc(rows, *spec, compact=True, nelson=False, round_metrics=False)["cpk"]
            if cpk is not None:
                signal["cpk_eligible"] += 1
                if cpk < rules["cpk_min"]:
                    signal["low_cpk"].append(dict(code=p["point_code"], cpk=float(f"{cpk:.8g}"), n=n, limit=rules["cpk_min"]))
                    if record:
                        record(CPK, p, rows, cpk, rules["cpk_min"], f"近 {n} 台 Cpk {cpk:.8g} < {rules['cpk_min']:g}")
    return signal


def _index(c, oid, samples):
    rows = window.records(c, oid, "ALL", [s["vin"] for s in samples])
    return {pid: {r["vin"]: r for r in values if not r["is_outlier"]} for pid, values in rows.items()}


def _points(c, oid):
    return c.execute("SELECT * FROM measurement_points WHERE object_id=? AND status='ACTIVE'", (oid,)).fetchall()


def monitor(c, oid, cfg, profiles=None, point_ids=None):
    profiles = profiles or Profiles(c, oid, cfg)
    points = _points(c, oid)
    if point_ids is not None:
        points = [p for p in points if p["id"] in point_ids]
    plan, size = _plan(points, profiles)
    samples = window.samples(c, oid, "ALL")[-size:]
    if samples:
        signal = _inspect(samples, plan, _index(c, oid, samples), profiles.resolve())
        signal["scoped"] = signal["scoped"] or any(
            profiles.resolve()[k] != profiles.defaults[k] for k in ("run_length", "window_n", "cpk_min"))
        return dict(object_id=oid, **signal)


def evaluate(svc, user, oid, affected, notifications, batch_id=None, previous=None, profiles=None):
    """Check each impacted window end, including intermediate VINs in a multi-car upload."""
    c = svc.conn
    profiles = profiles or Profiles(c, oid)
    cfg = profiles.resolve()
    samples = window.samples(c, oid, "ALL")
    plan, size = _plan(_points(c, oid), profiles)
    # A removal or remeasurement can join two previously separated VINs.
    # Only evaluate new windows that cross that gap, not unaffected historical rates.
    joined = set()
    if previous:
        vins = [s["vin"] for s in samples]
        old_pairs = set(zip(previous, previous[1:]))
        joined = {b for a, b in zip(vins, vins[1:]) if (a, b) not in old_pairs}
    ends = set()
    for i, sample in enumerate(samples):
        if sample["vin"] in affected or sample["vin"] in joined:
            ends.update(range(i, min(len(samples), i + size)))
    count = 0
    stamp = datetime.now().strftime("%Y-%m-%d %H:%M:%S")

    def record(rule, point, rows, metric, threshold, desc):
        nonlocal count
        ids = [r["id"] for r in rows]
        vins = list(dict.fromkeys(r["vin"] for r in rows))
        if not affected.intersection(vins) and not joined.intersection(vins[1:]):
            return
        key = hashlib.sha256(json.dumps([rule, ids, threshold]).encode()).hexdigest()
        if c.execute("SELECT 1 FROM rule_hits WHERE fingerprint=?", (key,)).fetchone():
            return
        end = rows[-1]
        pid = point["id"] if point else None
        bid = end["batch_id"]
        if rule == RATE and batch_id and any(r["batch_id"] == batch_id for r in rows):
            bid = batch_id
        resolved = profiles.resolve(point)
        severity = resolved[{RUN: "run_severity", DRIFT: "drift_severity"}.get(rule, "batch_severity")]
        desc += f" · 规则版本 {profiles.revision}"
        match = {
            RUN: "rule_type IN ('SINGLE_OOT','CONSECUTIVE_OOT') AND point_id=?",
            DRIFT: "rule_type='DRIFT' AND point_id=?",
            CPK: "rule_type='LOW_CPK' AND point_id=?",
            RATE: "rule_type='LOW_PASS' AND batch_id=?",
        }[rule]
        existing = c.execute(
            f"""SELECT * FROM dimension_alerts WHERE object_id=? AND {match}
            AND status IN ('Open','Escalated','Acknowledged') ORDER BY rowid DESC LIMIT 1""",
            (oid, bid if rule == RATE else pid),
        ).fetchone()
        feature = point["point_code"] if point else "单车合格率"
        area = point["area"] if point else "全部有效测点"
        # A rate or capability warning has its own unit, never store its metric as a deviation.
        spec = (point["upp_tol"], point["low_tol"], end["val"]) if rule == RUN else (None, None, None)
        status = "Escalated" if rule == RUN else "Open"
        if existing:
            aid = existing["id"]
            status = status if rule == RUN and existing["status"] == "Open" else existing["status"]
            severity = max(severity, existing["severity"], key=RANK.get)
            # Single-point processing already counted each individual measurement.
            increment = int(rule != RUN)
            if rule == RUN and existing["rule_type"] == "CONSECUTIVE_OOT":
                increment = int(not c.execute("SELECT 1 FROM alert_events WHERE alert_id=? AND value_id=?",
                                              (aid, end["id"])).fetchone())
            c.execute("""UPDATE dimension_alerts SET rule_type=?, rule_desc=?, severity=?, status=?,
                       repeat_count=repeat_count+?, updated_at=? WHERE id=?""",
                      (rule, desc, severity, status, increment, stamp, aid))
            # A late insertion may finish a run on a different VIN from the just-uploaded one.
            c.execute("""UPDATE dimension_alerts SET vin=?, batch_id=?, upp_tol=?, low_tol=?, deviation=?
                         WHERE id=?""", (end["vin"], bid, *spec, aid))
        else:
            aid = f"ALT{datetime.now():%Y%m%d}{uuid.uuid4().hex[:16].upper()}"
            c.execute("""INSERT INTO dimension_alerts
                (id,object_id,point_id,batch_id,feature,area,vin,upp_tol,low_tol,deviation,
                 severity,rule_type,rule_desc,status,created_at,updated_at)
                VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
                (aid, oid, pid, bid, feature, area, end["vin"], *spec, severity, rule, desc, status, stamp, stamp))
        c.executemany("""INSERT INTO alert_events(alert_id,value_id,severity,rule_desc,rule_version)
                        VALUES(?,?,?,?,?) ON CONFLICT(alert_id,value_id) DO NOTHING""",
                      ((aid, v, severity, desc, rule + "-v1") for v in ids))
        c.execute("""INSERT INTO rule_hits
            (alert_id,fingerprint,rule_type,metric,threshold,window_n,vins,value_ids,detail,created_at)
            VALUES(?,?,?,?,?,?,?,?,?,?)""",
            (aid, key, rule, metric, threshold, len(vins), json.dumps(vins), json.dumps(ids), desc, stamp))
        if severity in ("RED", "PURPLE") and (not existing or severity != existing["severity"]
                                              or existing["rule_type"] != rule):
            notifications.add(aid)
        svc.write_audit(user, "RULE_HIT", "dimension_alerts", aid, desc,
                        dict(status=existing["status"], severity=existing["severity"]) if existing else None,
                        dict(rule=rule, status=status, severity=severity, batch_id=bid, vin=end["vin"],
                             metric=metric, threshold=threshold, evidence_count=len(ids)))
        count += 1

    for group in window.chunks(sorted(ends), 64):
        indices = sorted({j for i in group for j in range(max(0, i-size+1), i+1)})
        index = _index(c, oid, [samples[j] for j in indices])
        for i in group:
            _inspect(samples[max(0, i-size+1):i+1], plan, index, cfg, record)
    for aid in sorted(notifications):
        alert_delivery.enqueue(c, aid)
    return count


def attach_hits(conn, alerts):
    by_id = {a["id"]: a for a in alerts}
    current = {}
    positions = {}
    for aid, a in by_id.items():
        a["hits"] = []
        current[aid] = {e["value_id"] for e in a["events"] if e["is_current"] and not e["is_outlier"]}
    for ids in window.chunks(by_id):
        for row in conn.execute(f"""SELECT alert_id,rule_type,metric,threshold,window_n,vins,value_ids,detail,created_at
                FROM rule_hits WHERE alert_id IN ({window.placeholders(ids)}) ORDER BY id DESC""", ids):
            hit = dict(row)
            aid = hit.pop("alert_id")
            hit["vins"] = json.loads(hit["vins"])
            hit["value_ids"] = json.loads(hit["value_ids"])
            hit["changed"] = not current[aid].issuperset(hit["value_ids"])
            oid = by_id[aid]["object_id"]
            if oid not in positions:
                positions[oid] = {s["vin"]: (i, s["total_count"])
                                  for i, s in enumerate(window.samples(conn, oid, "ALL"))}
            if not hit["changed"]:
                order = positions[oid]
                at, total = order.get(hit["vins"][0], (-1, 0))
                if hit["rule_type"] == RATE:
                    hit["changed"] = total != len(hit["value_ids"])
                else:
                    hit["changed"] = any(order.get(v, (-1, 0))[0] != at + i
                                         for i, v in enumerate(hit["vins"]))
            by_id[aid]["hits"].append(hit)

