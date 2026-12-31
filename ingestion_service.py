from __future__ import annotations

import hashlib
import uuid
import alert_delivery
import alert_rules
from datetime import datetime
from typing import Any, Dict, List, Set, Tuple
from cmm_parsers import INTERFACE_PROFILES, PROFILE_BY_CODE, build_sample_contents, parse_measurement_file
from spc_engine import is_oot
from service_core import AppError, atomic, now_str


class IngestionService:
    # --- Measurement File Upload (6 CMM Interfaces) & Quarantine (FR-004, FR-005) ---
    def list_measurement_interfaces(self) -> List[Dict[str, Any]]:
        return INTERFACE_PROFILES

    def get_interface_sample(self, interface_code: str) -> Tuple[str, str]:
        code = interface_code.upper()
        prof = PROFILE_BY_CODE.get(code)
        if not prof:
            raise AppError(404, f"未找到测量接口类型: {interface_code}")
        fname = str(prof["sample_file"])
        content = build_sample_contents()[fname]
        return fname, content

    @atomic
    def upload_measurements(
        self,
        user: Dict[str, Any],
        object_id: str,
        file_name: str,
        text_content: str,
        interface_type: str = "AUTO",
    ) -> Dict[str, Any]:
        self.check_perm(user, "upload", "上传测量文件")
        obj_row = self.check_object_scope(user, object_id)
        if obj_row["status"] != "ACTIVE":
            raise AppError(422, f"测量对象 {object_id} 已停用 (INACTIVE)，拒收新上传数据")

        sha = hashlib.sha256(text_content.encode("utf-8")).hexdigest()
        dup_batch = self.conn.execute(
            "SELECT id, status FROM upload_batches WHERE object_id=? AND sha256=? AND status IN ('Parsing','Quarantine','Committed') LIMIT 1",
            (object_id, sha),
        ).fetchone()
        if dup_batch:
            raise AppError(
                409,
                f"RULE-007 幂等拦截 (409 Conflict)：相同文件 ({file_name}) 已于批次 {dup_batch['id']} ({dup_batch['status']}) 导入，禁止重复入库！",
                {"existing_batch_id": dup_batch["id"]},
            )

        try:
            detected_iface, parsed = parse_measurement_file(text_content, interface_type, file_name)
        except ValueError as exc:
            raise AppError(422, str(exc))

        # Build point lookup (exact code + normalized + alias table)
        pts = self.conn.execute(
            "SELECT * FROM measurement_points WHERE object_id=? AND status='ACTIVE'", (object_id,)
        ).fetchall()
        pt_by_code = {p["point_code"].strip().upper(): p for p in pts}
        if len(pt_by_code) != len(pts):
            raise AppError(409, "同一对象存在仅大小写不同的重复测点，请核对主数据")
        pt_by_id = {p["id"]: p for p in pts}
        for al in self.conn.execute("SELECT alias_code, point_id FROM point_aliases WHERE object_id=?", (object_id,)).fetchall():
            if al["point_id"] in pt_by_id:
                key = al["alias_code"].strip().upper()
                if key in pt_by_code and pt_by_code[key]["id"] != al["point_id"]:
                    raise AppError(409, "历史别名与其他测点编码冲突，请核对主数据")
                pt_by_code[key] = pt_by_id[al["point_id"]]

        # Existing VINs on this object
        existing_vins = {
            r["vin"]
            for r in self.conn.execute(
                "SELECT DISTINCT vin FROM effective_values WHERE object_id=?", (object_id,)
            ).fetchall()
        }

        multiplier = alert_delivery.settings(self.conn)["outlier_mult"]
        clean_rows = []
        quarantine_rows = []
        vins_seen: Set[str] = set()
        pts_seen: Set[str] = set()

        for rec in parsed:
            vins_seen.add(rec.vin)
            pts_seen.add(rec.point_code)
            pt = pt_by_code.get(rec.point_code.strip().upper())
            if not pt:
                # Suggest closest point if possible
                suggested = None
                quarantine_rows.append(("UNKNOWN_POINT", rec, "测点主数据未登记该编码（可绑定为永久别名）", suggested))
                continue

            tol_max = max(abs(pt["upp_tol"]), abs(pt["low_tol"]), 1e-9)
            if abs(rec.deviation) > tol_max * multiplier and is_oot(
                rec.deviation, pt["upp_tol"], pt["low_tol"], pt["tol_type"]
            ):
                quarantine_rows.append(
                    (
                        "OUTLIER_SPIKE",
                        rec,
                        f"偏差 {rec.deviation:.3f}mm 超过 {multiplier}×公差阈值 ({tol_max * multiplier:.2f}mm)，疑似探针飞点",
                        pt["id"],
                    )
                )
                continue

            if rec.vin in existing_vins:
                quarantine_rows.append((
                    "DUPLICATE_VIN", rec,
                    f"VIN {rec.vin} 已存在历史测量记录，疑似返工复测件（推荐设为 remeasure_seq+1）",
                    pt["id"],
                ))
                continue

            clean_rows.append((pt, rec))

        batch_id = f"BAT-{datetime.now().strftime('%Y%m%d')}-{uuid.uuid4().hex[:16].upper()}"
        status = "Quarantine" if quarantine_rows else "Committed"

        has_bl_table = bool(
            self.conn.execute(
                "SELECT 1 FROM sqlite_master WHERE type='table' AND name='baseline_snapshots'"
            ).fetchone()
        )
        active_bl_id = ""
        if has_bl_table:
            active_bl = self.conn.execute(
                "SELECT id FROM baseline_snapshots WHERE object_id=? AND status='LOCKED' ORDER BY created_at DESC LIMIT 1",
                (object_id,),
            ).fetchone()
            active_bl_id = active_bl["id"] if active_bl else ""

        batch_cols = {r[1] for r in self.conn.execute("PRAGMA table_info(upload_batches)")}
        if "baseline_id" in batch_cols:
            self.conn.execute(
                """INSERT INTO upload_batches (id, object_id, interface_type, file_name, sha256, vin_count,
                   point_count, record_count, status, uploaded_by, uploaded_at, notes, baseline_id)
                   VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                (
                    batch_id,
                    object_id,
                    detected_iface,
                    file_name,
                    sha,
                    len(vins_seen),
                    len(pts_seen),
                    len(parsed),
                    status,
                    user["username"],
                    now_str(),
                    (
                        f"隔离异常项 {len(quarantine_rows)} 条"
                        if quarantine_rows
                        else f"通过接口 [{detected_iface}] 自动校验入库"
                    ),
                    active_bl_id,
                ),
            )
        else:
            self.conn.execute(
                """INSERT INTO upload_batches (id, object_id, interface_type, file_name, sha256, vin_count,
                   point_count, record_count, status, uploaded_by, uploaded_at, notes)
                   VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                (
                    batch_id,
                    object_id,
                    detected_iface,
                    file_name,
                    sha,
                    len(vins_seen),
                    len(pts_seen),
                    len(parsed),
                    status,
                    user["username"],
                    now_str(),
                    (
                        f"隔离异常项 {len(quarantine_rows)} 条"
                        if quarantine_rows
                        else f"通过接口 [{detected_iface}] 自动校验入库"
                    ),
                ),
            )

        self.conn.executemany(
            "INSERT INTO spatial_samples VALUES(?,?,?,?,?,?)",
            ((batch_id, r.source_line, *r.spatial) for r in parsed if r.spatial),
        )

        # Stage the full batch. Even clean rows stay invisible until approval.
        self.conn.executemany(
            """INSERT INTO staged_values(batch_id,point_id,vin,measure_time,shift,device_code,
               actual_val,deviation,nominal,source_line) VALUES(?,?,?,?,?,?,?,?,?,?)""",
            [
                (
                    batch_id,
                    p["id"],
                    r.vin,
                    r.measure_time,
                    r.shift,
                    r.device_code,
                    r.actual_val,
                    r.deviation,
                    r.nominal,
                    r.source_line,
                )
                for p, r in clean_rows
            ],
        )
        for issue, rec, detail, target in quarantine_rows:
            self.conn.execute(
                """INSERT INTO quarantine_items(id,batch_id,object_id,issue_type,raw_code,vin,measure_time,
                   shift,device_code,raw_value,detail,suggested_point_id,actual_val,nominal,source_line)
                   VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
                (
                    "QI-" + uuid.uuid4().hex,
                    batch_id,
                    object_id,
                    issue,
                    rec.point_code,
                    rec.vin,
                    rec.measure_time,
                    rec.shift,
                    rec.device_code,
                    rec.deviation,
                    detail,
                    target,
                    rec.actual_val,
                    rec.nominal,
                    rec.source_line,
                ),
            )
        alerts_triggered = 0
        if status == "Committed":
            alerts_triggered = self._commit_measurements(user, batch_id, object_id, [])
        self.write_audit(
            user, "UPLOAD_" + status.upper(), "upload_batches", batch_id,
            f"通过接口 [{detected_iface}] 上传 {file_name} -> {status}（{len(parsed)} 条记录，异常隔离 {len(quarantine_rows)} 条）",
            None, {"interface_type": detected_iface, "status": status, "alerts_triggered": alerts_triggered},
        )
        return {
            "batch_id": batch_id,
            "interface_type": detected_iface,
            "status": status,
            "vin_count": len(vins_seen),
            "point_count": len(pts_seen),
            "record_count": len(parsed),
            "quarantine_count": len(quarantine_rows),
            "alerts_triggered": alerts_triggered,
        }

    def list_batches(self, user: Dict[str, Any]) -> Dict[str, Any]:
        allowed = user["allowed_object_ids"]
        if not allowed:
            return {"batches": [], "quarantine_items": []}
        ph = ",".join("?" for _ in allowed)
        batches = [
            dict(r) for r in self.conn.execute(
                f"SELECT * FROM upload_batches WHERE object_id IN ({ph}) ORDER BY uploaded_at DESC, id DESC", allowed
            ).fetchall()
        ]
        # Mark batches that have downstream MRB / 8D locks
        for b in batches:
            b["has_locked_mrb"] = bool(self._locks(b["id"]))

        q_items = [
            dict(r) for r in self.conn.execute(
                f"""SELECT q.* FROM quarantine_items q
                    JOIN upload_batches b ON q.batch_id = b.id
                    WHERE q.object_id IN ({ph}) AND b.status = 'Quarantine' AND q.resolved = 0
                    ORDER BY q.id""",
                allowed,
            ).fetchall()
        ]
        return {"batches": batches, "quarantine_items": q_items}

    def _pending_batch(self, user, batch_id):
        self.check_perm(user, "resolveQuarantine", "隔离批次处置")
        batch = self.conn.execute("SELECT * FROM upload_batches WHERE id=?", (batch_id,)).fetchone()
        if not batch:
            raise AppError(404, "批次不存在")
        obj = self.check_object_scope(user, batch["object_id"])
        if batch["status"] != "Quarantine":
            raise AppError(422, "仅待核准批次允许处置")
        return obj

    @atomic
    def reject_batch(self, user, batch_id, reason):
        self._pending_batch(user, batch_id)
        if user["role_id"] == "cmm":
            raise AppError(403, "CMM 测量员仅可绑定别名")
        if not reason.strip():
            raise AppError(422, "请填写整批驳回原因")
        self.conn.execute("UPDATE upload_batches SET status='Rejected',notes=? WHERE id=?", (reason, batch_id))
        self.write_audit(
            user,
            "QUARANTINE_REJECT",
            "upload_batches",
            batch_id,
            reason,
            {"status": "Quarantine"},
            {"status": "Rejected"},
        )
        return {"batch_id": batch_id, "status": "Rejected"}

    @atomic
    def resolve_quarantine_batch(self, user, batch_id, decisions):
        obj = self._pending_batch(user, batch_id)
        oid = obj["id"]
        if obj["status"] != "ACTIVE":
            raise AppError(422, "对象已停用")
        items = self.conn.execute(
            "SELECT * FROM quarantine_items WHERE batch_id=? AND resolved=0", (batch_id,)
        ).fetchall()
        actions = {
            "UNKNOWN_POINT": {"map_alias", "ignore"},
            "DUPLICATE_VIN": {"remeasure_seq2", "supersede", "skip"},
            "OUTLIER_SPIKE": {"mark_outlier", "keep"},
        }
        if any(item["actual_val"] is None for item in items):
            raise AppError(422, "旧批次缺少原始实测值，请驳回后重传源文件")
        if not isinstance(decisions, list) or not all(isinstance(d, dict) for d in decisions):
            raise AppError(422, "隔离项格式错误")
        selected = {d.get("id"): d for d in decisions}
        if len(items) != len(decisions) or set(selected) != {i["id"] for i in items}:
            raise AppError(422, "请逐项确认当前批次，不能遗漏或重复")
        resolved = []
        for it in items:
            decision = selected[it["id"]]
            action = decision.get("resolution")
            if action not in actions[it["issue_type"]]:
                raise AppError(422, "请明确选择有效的处置方案")
            if user["role_id"] == "cmm" and action != "map_alias":
                raise AppError(403, "CMM 测量员仅可执行测点映射")
            pid = it["suggested_point_id"]
            if action == "map_alias":
                pid = decision.get("target_point_id")
                if not pid:
                    raise AppError(422, "请选择本对象的目标测点")
                alias = it["raw_code"].strip().upper()
                prior = self.conn.execute(
                    """SELECT point_id FROM point_aliases WHERE object_id=? AND upper(trim(alias_code))=?
                    UNION SELECT id FROM measurement_points WHERE object_id=? AND upper(trim(point_code))=?""",
                    (oid, alias, oid, alias),
                ).fetchall()
                if any(r[0] != pid for r in prior):
                    raise AppError(409, "编码已绑定其他测点，禁止覆盖")
                if not self.conn.execute(
                    "SELECT 1 FROM measurement_points WHERE object_id=? AND id=? AND status='ACTIVE'", (oid, pid)
                ).fetchone():
                    raise AppError(422, "目标测点不属于当前对象或已停用")
                if not prior:
                    self.conn.execute(
                        "INSERT INTO point_aliases(object_id,alias_code,point_id,created_by,created_at) VALUES(?,?,?,?,?)",
                        (oid, alias, pid, user["username"], now_str()),
                    )
            if action not in ("ignore", "skip"):
                resolved.append((dict(it, point_id=pid, deviation=it["raw_value"]), action))
            self.conn.execute("UPDATE quarantine_items SET resolved=1,resolution=? WHERE id=?", (action, it["id"]))
        count = self._commit_measurements(user, batch_id, oid, resolved)
        self.write_audit(
            user,
            "QUARANTINE_RESOLVE",
            "upload_batches",
            batch_id,
            "逐项核准隔离批次",
            {"status": "Quarantine"},
            {"status": "Committed", "decisions": decisions},
        )
        return {"batch_id": batch_id, "status": "Committed", "resolved_count": len(items), "alerts_triggered": count}

    def _commit_measurements(self, user, bid, oid, resolved):
        points = {
            p["id"]: p
            for p in self.conn.execute(
                "SELECT * FROM measurement_points WHERE object_id=? AND status='ACTIVE'", (oid,)
            )
        }
        rows = [(r, "clean") for r in self.conn.execute("SELECT * FROM staged_values WHERE batch_id=?", (bid,))]
        rows.extend(resolved)
        if not rows:
            raise AppError(422, "没有可提交的实测记录，请整批驳回")
        # Allocate one sequence per measurement run, including points absent from earlier runs.
        sequences = {}
        rows.sort(key=lambda pair: (pair[0]["measure_time"], pair[0]["source_line"] or 0))
        seen = set()
        for rec, action in rows:
            pid, vin = rec["point_id"], rec["vin"]
            if pid not in points:
                raise AppError(422, "无效映射或测点已停用")
            key = (pid, vin, rec["measure_time"], rec["device_code"])
            if key in seen:
                raise AppError(409, "同一测量内存在重复测点，请检查别名映射")
            seen.add(key)
            prior = self.conn.execute(
                """SELECT id,remeasure_seq,is_superseded,measure_time,device_code
                FROM effective_values WHERE object_id=? AND point_id=? AND vin=?""",
                (oid, pid, vin),
            ).fetchall()
            if prior and action in ("clean", "map_alias"):
                raise AppError(409, "待核准期间出现重复测量，请驳回并重新上传核对复测版本")
            if any(r["measure_time"] == rec["measure_time"] and r["device_code"] == rec["device_code"] for r in prior):
                raise AppError(409, "相同设备、测点、VIN 和时间已入库")
            run = (vin, rec["device_code"], rec["measure_time"])
            if run not in sequences:
                sequences[run] = (
                    1
                    + self.conn.execute(
                        """SELECT coalesce(max(remeasure_seq),0)
                    FROM measurement_values WHERE object_id=? AND vin=?""",
                        (oid, vin),
                    ).fetchone()[0]
                )
            seq = sequences[run]
            out = action == "mark_outlier"
            version = self.conn.execute(
                """SELECT id FROM tolerance_versions
                 WHERE point_id=? AND effective_at<=? ORDER BY effective_at DESC,id DESC LIMIT 1""",
                (pid, rec["measure_time"].replace("T", " ")),
            ).fetchone()
            value_id = self.conn.execute(
                """INSERT INTO measurement_values(batch_id,object_id,point_id,vin,remeasure_seq,
                measure_time,shift,device_code,actual_val,deviation,nominal,is_outlier,outlier_reason,source_line,tolerance_id)
                VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
                (
                    bid,
                    oid,
                    pid,
                    vin,
                    seq,
                    rec["measure_time"],
                    rec["shift"],
                    rec["device_code"],
                    rec["actual_val"],
                    rec["deviation"],
                    rec["nominal"],
                    out,
                    "隔离区确认探针飞点" if out else "",
                    rec["source_line"],
                    version[0],
                ),
            ).lastrowid
            if action == "supersede":
                for old in prior:
                    if not old["is_superseded"]:
                        self.conn.execute("INSERT INTO substitutions VALUES(?,?)", (old["id"], value_id))
                        self.conn.execute("UPDATE measurement_values SET is_superseded=1 WHERE id=?", (old["id"],))
        self.conn.execute("UPDATE upload_batches SET status='Committed' WHERE id=?", (bid,))
        self.conn.execute("DELETE FROM staged_values WHERE batch_id=?", (bid,))
        count = 0
        notifications = set()
        profiles = alert_rules.Profiles(self.conn, oid)
        for r in self.conn.execute(
            "SELECT * FROM effective_values WHERE batch_id=? AND is_outlier=0 ORDER BY measure_time,id", (bid,)
        ):
            spec = self.conn.execute("SELECT * FROM tolerance_versions WHERE id=?", (r["tolerance_id"],)).fetchone()
            pt = dict(points[r["point_id"]])
            if spec:
                pt.update({k: spec[k] for k in ("upp_tol", "low_tol", "tol_type")})
            count += self._evaluate_point_alert(oid, pt, r["vin"], r["deviation"], bid, r["id"], notifications, profiles)
        affected, previous = self._refresh_batch(oid, bid)
        return count + alert_rules.evaluate(self, user, oid, affected, notifications, bid, previous, profiles)

    def _locks(self, bid):
        return self.conn.execute(
            """SELECT DISTINCT a.id FROM dimension_alerts a
            LEFT JOIN alert_events e ON e.alert_id=a.id LEFT JOIN measurement_values v ON v.id=e.value_id
            WHERE (a.batch_id=? OR v.batch_id=?) AND (a.disposition_type IN ('MRB','8D') OR a.external_ref_no!='')
            AND a.status NOT IN ('Closed','FalsePositive')""",
            (bid, bid),
        ).fetchall()

    @atomic
    def rollback_batch(self, user: Dict[str, Any], batch_id: str, reason: str = "") -> Dict[str, Any]:
        self.check_perm(user, "rollbackBatch", "批次撤回(红冲)")
        batch = self.conn.execute("SELECT * FROM upload_batches WHERE id = ?", (batch_id,)).fetchone()
        if not batch:
            raise AppError(404, "批次不存在")
        self.check_object_scope(user, batch["object_id"])
        if batch["status"] != "Committed":
            raise AppError(422, f"仅 Committed 状态批次允许撤回（当前: {batch['status']}）")

        locked = self._locks(batch_id)
        if locked:
            ids = ", ".join(r["id"] for r in locked)
            raise AppError(422, f"RULE-009 撤回阻断 (422)：批次 {batch_id} 下游存在未关闭 MRB/8D 报警单 ({ids})，禁止红冲！")

        if user["role_id"] == "dqe" and batch["uploaded_by"] != user["username"]:
            raise AppError(403, "DQE 仅可撤回本人上传的批次")
        if not reason.strip():
            raise AppError(422, "请填写红冲原因")
        if self.conn.execute(
            """SELECT 1 FROM measurement_values WHERE batch_id=? AND is_superseded=1
                                LIMIT 1""",
            (batch_id,),
        ).fetchone():
            raise AppError(422, "存在后续替代版本，请先按逆序撤回替代批次")
        # Logical revoke only (RULE-010: never physical delete)
        self.conn.execute("UPDATE measurement_values SET is_revoked = 1 WHERE batch_id = ?", (batch_id,))
        self.conn.execute(
            """UPDATE measurement_values SET is_superseded=0 WHERE is_revoked=0
            AND id IN (SELECT s.previous_id FROM substitutions s JOIN measurement_values v
                ON v.id=s.replacement_id WHERE v.batch_id=?)""",
            (batch_id,),
        )
        self.conn.execute("UPDATE upload_batches SET status = 'RolledBack', notes = ? WHERE id = ?", (reason or "人工红冲撤回", batch_id))
        affected, previous = self._refresh_batch(batch["object_id"], batch_id)
        alert_rules.evaluate(self, user, batch["object_id"], affected, set(), previous=previous)
        self.write_audit(user, "BATCH_ROLLBACK", "upload_batches", batch_id,
                         f"逻辑红冲撤回批次 {batch_id} ({reason or '人工撤回'})", {"status": "Committed"}, {"status": "RolledBack"})
        return {"batch_id": batch_id, "status": "RolledBack"}

    @atomic
    def toggle_value_outlier(self, user: Dict[str, Any], value_id: int, is_outlier: bool, reason: str = "") -> Dict[str, Any]:
        self.check_perm(user, "resolveQuarantine", "在线标记/恢复飞点")
        row = self.conn.execute("SELECT * FROM measurement_values WHERE id = ?", (value_id,)).fetchone()
        if not row:
            raise AppError(404, "实测记录不存在")
        self.check_object_scope(user, row["object_id"])
        if user["role_id"] == "cmm":
            raise AppError(403, "测量员无权剔除飞点")
        if not self.conn.execute("SELECT 1 FROM current_values WHERE id=?", (value_id,)).fetchone():
            raise AppError(422, "仅有效版本可标记飞点")
        if is_outlier and not reason.strip():
            raise AppError(422, "剔除须填写原因")
        flag = 1 if is_outlier else 0
        r_txt = reason or ("六合图人工判定飞点剔除" if is_outlier else "")
        self.conn.execute("UPDATE measurement_values SET is_outlier=?, outlier_reason=? WHERE id=?", (flag, r_txt, value_id))
        self._refresh_measurements(row["object_id"], [(row["point_id"], row["vin"])])
        if flag != row["is_outlier"]:
            alert_rules.evaluate(self, user, row["object_id"], {row["vin"]}, set())
        self.write_audit(
            user, "OUTLIER_MARK" if is_outlier else "OUTLIER_RESTORE", "measurement_values", str(value_id),
            f"{'标为飞点剔除' if is_outlier else '恢复飞点'} VIN={row['vin']} 值={row['deviation']}mm",
            {"is_outlier": bool(row["is_outlier"])}, {"is_outlier": is_outlier, "reason": r_txt},
        )
        return {"id": value_id, "is_outlier": is_outlier, "outlier_reason": r_txt}
