from __future__ import annotations

import sqlite3
import uuid
import alert_delivery
import alert_rules
from rule_profiles import RuleCenter
from datetime import datetime
from typing import Any, Dict, List
from spc_engine import severity_for, tolerance_pct
from service_core import AppError, atomic, now_str


class AlertService(RuleCenter):
    # --- Dimension Alerts & Closed-Loop Disposition (FR-010, FR-011) ---
    def _evaluate_point_alert(
        self, object_id: str, pt: sqlite3.Row, vin: str, dev: float, batch_id: str, value_id: int, notifications: set, profiles
    ) -> int:
        spec = (pt["upp_tol"], pt["low_tol"], pt["tol_type"])
        pct = tolerance_pct(dev, *spec)
        rules = profiles.resolve(pt)
        severity = severity_for(dev, *spec, rules["warning_pct"], rules["purple_pct"])
        if severity == "OK":
            return 0
        rule_desc = f"单点偏差达公差带 {pct:.1f}%（{'严重超差' if severity == 'PURPLE' else '超差' if severity == 'RED' else '预警'}）"

        rule_desc += f" · 黄 ≥ {rules['warning_pct']:g}% / 紫 > {rules['purple_pct']:g}% · 规则版本 {profiles.revision}"

        # RULE-017: Anti-storm aggregation on active unclosed alert for same point
        existing = self.conn.execute(
            """SELECT * FROM dimension_alerts
               WHERE object_id=? AND point_id=? AND rule_type IN ('SINGLE_OOT','CONSECUTIVE_OOT')
               AND status IN ('Open', 'Escalated', 'Acknowledged')
               ORDER BY created_at DESC LIMIT 1""",
            (object_id, pt["id"]),
        ).fetchone()
        sev_rank = {"YELLOW": 1, "RED": 2, "PURPLE": 3}
        if existing:
            new_sev = severity if sev_rank[severity] > sev_rank[existing["severity"]] else existing["severity"]
            new_cnt = existing["repeat_count"] + 1
            self.conn.execute(
                """UPDATE dimension_alerts SET repeat_count=?, severity=?, vin=?, deviation=?, batch_id=?, upp_tol=?, low_tol=?,
                   rule_desc=CASE WHEN rule_type='CONSECUTIVE_OOT' THEN rule_desc ELSE ? END, updated_at=? WHERE id=?""",
                (
                    new_cnt,
                    new_sev,
                    vin,
                    dev,
                    batch_id,
                    pt["upp_tol"],
                    pt["low_tol"],
                    f"{rule_desc} (防风暴聚合 ×{new_cnt})",
                    now_str(),
                    existing["id"],
                ),
            )
            self.conn.execute(
                "INSERT INTO alert_events VALUES(?,?,?,?,'SINGLE_OOT-v1')",
                (existing["id"], value_id, severity, rule_desc),
            )
            if new_sev != existing["severity"] and new_sev in ("RED", "PURPLE"):
                notifications.add(existing["id"])
            return 1

        alert_id = f"ALT{datetime.now().strftime('%Y%m%d')}{uuid.uuid4().hex[:16].upper()}"
        self.conn.execute(
            """INSERT INTO dimension_alerts (id, object_id, point_id, batch_id, feature, area, vin,
               upp_tol, low_tol, deviation, severity, rule_type, rule_desc, repeat_count, status, created_at, updated_at)
               VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'SINGLE_OOT', ?, 1, 'Open', ?, ?)""",
            (alert_id, object_id, pt["id"], batch_id, pt["point_code"], pt["area"], vin,
             pt["upp_tol"], pt["low_tol"], dev, severity, rule_desc, now_str(), now_str()),
        )
        self.conn.execute(
            "INSERT INTO alert_events VALUES(?,?,?,?,'SINGLE_OOT-v1')", (alert_id, value_id, severity, rule_desc)
        )
        if severity in ("RED", "PURPLE"):
            notifications.add(alert_id)
        return 1

    @atomic
    def save_monitoring(self, user, body, *, demo=False):
        self.check_perm(user, "manageRbac", "监控规则配置")
        user = self.get_user_by_identity(username=user["username"])
        self.check_perm(user, "manageRbac", "监控规则配置")
        previous = alert_delivery.settings(self.conn)
        if "rules_revision" in body and body["rules_revision"] != previous["rules_revision"]:
            raise AppError(409, "规则已变更，请刷新后再保存")
        if not {r[0] for r in self.conn.execute("SELECT id FROM org_objects")} <= set(user["allowed_object_ids"]):
            raise AppError(403, "全局监控规则需要全部测量对象权限")
        poll, mult, run, n = (
            int(body.get(k, previous[k])) for k in ("poll_seconds", "outlier_mult", "run_length", "window_n")
        )
        cpk, rate = (float(body.get(k, previous[k])) for k in ("cpk_min", "pass_min"))
        if (
            poll not in (15, 30)
            or mult not in (3, 5, 8)
            or not 2 <= run <= 10
            or not 5 <= n <= 100
            or not 0 < cpk <= 5
            or not 0 <= rate <= 100
        ):
            raise AppError(422, "请核对监控周期、倍率、连续台数及能力阈值")
        run_severity = body.get("run_severity", previous["run_severity"])
        batch_severity = body.get("batch_severity", previous["batch_severity"])
        if run_severity not in ("RED", "PURPLE") or batch_severity not in ("YELLOW", "RED"):
            raise AppError(422, "连续报警限红或紫，批次预警限黄或红")
        enable = body.get("enabled", previous["enabled"])
        if not isinstance(enable, bool) or (enable and (demo or not previous["configured"])):
            raise AppError(422, "通道未配置或演示模式不允许外发")
        target = alert_delivery.fingerprint(alert_delivery.endpoint()) if enable else ""
        self.conn.execute(
            "UPDATE monitoring SET rules_revision=rules_revision+1,poll_seconds=?,outlier_mult=?,enabled=?,destination=?,run_length=?,window_n=?,cpk_min=?,pass_min=?,run_severity=?,batch_severity=? WHERE id=1",
            (poll, mult, enable, target, run, n, cpk, rate, run_severity, batch_severity),
        )
        current = alert_delivery.settings(self.conn)
        self.write_audit(user, "MONITOR_UPDATE", "monitoring", "1", "更新报警与数据防错参数", previous, current)
        return current

    def get_alerts_dashboard(
        self,
        user: Dict[str, Any],
        object_id: str = "ALL",
        severity: str = "ALL",
        status: str = "ALL",
        keyword: str = "",
        counts_only=False,
        rule_type="ALL",
        brand: str = "",
        project_code: str = "",
        org_unit_type: str = "",
        org_unit_name: str = "",
    ) -> Dict[str, Any]:
        if rule_type != "ALL" and rule_type not in alert_rules.RULES:
            raise AppError(422, "未知报警规则")
        allowed = user["allowed_object_ids"]
        if not allowed:
            return {
                "summary": dict.fromkeys(
                    ("total", "yellow", "red", "purple", "open", "closed", "yellow_pct", "red_pct", "purple_pct"), 0
                ),
                "alerts": [],
                "webhooks": [],
            }
        if object_id != "ALL":
            self.check_object_scope(user, object_id)
            target_objs = [object_id]
        elif any((brand, project_code, org_unit_type, org_unit_name)):
            target_objs = [
                o["id"] for o in self.list_objects(user)
                if (not brand or o["brand"] == brand)
                and (not project_code or o["project_code"] == project_code)
                and (not org_unit_type or o["org_unit_type"] == org_unit_type)
                and (not org_unit_name or o["org_unit_name"] == org_unit_name)
            ]
            if not target_objs:
                return {
                    "summary": dict.fromkeys(
                        ("total", "yellow", "red", "purple", "open", "closed", "yellow_pct", "red_pct", "purple_pct"), 0
                    ),
                    "alerts": [],
                    "webhooks": [],
                    "signals": [],
                    "object_names": {},
                    "monitoring": alert_delivery.settings(self.conn),
                }
        else:
            target_objs = allowed
        ph = ",".join("?" for _ in target_objs)
        if counts_only:
            count = self.conn.execute(
                f"SELECT COUNT(*) FROM dimension_alerts WHERE object_id IN ({ph}) AND status IN ('Open','Escalated')",
                target_objs,
            ).fetchone()[0]
            return {"summary": {"open": count}}
        sql = f"SELECT * FROM dimension_alerts WHERE object_id IN ({ph})"
        params: List[Any] = list(target_objs)
        if rule_type == "LOW_CPK":
            sql += " AND rule_type IN ('LOW_CPK','CPK_DROP')"
        elif rule_type != "ALL":
            sql += " AND rule_type=?"
            params.append(rule_type)
        if severity != "ALL":
            sql += " AND severity=?"
            params.append(severity)
        if status != "ALL":
            sql += " AND status=?"
            params.append(status)
        if keyword.strip():
            kw = f"%{keyword.strip()}%"
            sql += """ AND (vin LIKE ? OR feature LIKE ? OR id LIKE ? OR id IN
                (SELECT e.alert_id FROM alert_events e JOIN measurement_values m ON m.id=e.value_id
                  WHERE m.vin LIKE ? OR m.batch_id LIKE ?))"""
            params.extend([kw, kw, kw, kw, kw])
        sql += " ORDER BY CASE severity WHEN 'PURPLE' THEN 1 WHEN 'RED' THEN 2 ELSE 3 END, updated_at DESC"
        rows = [dict(r) for r in self.conn.execute(sql, params).fetchall()]
        onto_map = {
            r["alert_id"]: dict(r)
            for r in self.conn.execute("SELECT alert_id, failure_mode_code, root_cause_code, action_template_code FROM alert_ontology").fetchall()
        }

        for alert in rows:
            ao = onto_map.get(alert["id"], {})
            alert["failure_mode_code"] = ao.get("failure_mode_code", "")
            alert["root_cause_code"] = ao.get("root_cause_code", "")
            alert["action_template_code"] = ao.get("action_template_code", "")
            alert["events"] = [
                dict(r)
                for r in self.conn.execute(
                    """SELECT e.value_id,e.severity,e.rule_version,e.rule_desc,m.tolerance_id,m.batch_id,
                m.vin,m.remeasure_seq,m.deviation,m.is_revoked,m.is_outlier,p.point_code,
                EXISTS(SELECT 1 FROM current_values v WHERE v.id=m.id) AS is_current FROM alert_events e
                JOIN measurement_values m ON m.id=e.value_id JOIN measurement_points p ON p.id=m.point_id
                WHERE e.alert_id=? ORDER BY m.measure_time,m.id""",
                    (alert["id"],),
                )
            ]
        alert_rules.attach_hits(self.conn, rows)
        tot = len(rows)
        y_cnt = sum(1 for r in rows if r["severity"] == "YELLOW")
        r_cnt = sum(1 for r in rows if r["severity"] == "RED")
        p_cnt = sum(1 for r in rows if r["severity"] == "PURPLE")
        open_cnt = sum(1 for r in rows if r["status"] in ("Open", "Escalated"))
        closed_cnt = sum(1 for r in rows if r["status"] == "Closed")

        config = alert_delivery.settings(self.conn)
        webhooks = [
            dict(w)
            for w in self.conn.execute(
                f"""SELECT w.id,w.alert_id,w.attempts,w.channel,w.updated_at,w.due_at,
                    CASE WHEN w.payload='' THEN 'LEGACY' ELSE w.status END status,
                    CASE WHEN w.payload='' THEN '旧版记录，未核实回执' ELSE w.last_error END last_error,
                    (SELECT result FROM delivery_receipts WHERE delivery_id=w.id ORDER BY rowid DESC LIMIT 1) receipt
                    FROM webhook_deliveries w
                    JOIN dimension_alerts a ON w.alert_id = a.id
                    WHERE a.object_id IN ({ph}) ORDER BY w.id DESC LIMIT 20""",
                target_objs,
            ).fetchall()
        ]
        return {
            "summary": {
                "total": tot,
                "open": open_cnt,
                "closed": closed_cnt,
                "yellow": y_cnt,
                "red": r_cnt,
                "purple": p_cnt,
                "yellow_pct": round(y_cnt / tot * 100, 1) if tot else 0.0,
                "red_pct": round(r_cnt / tot * 100, 1) if tot else 0.0,
                "purple_pct": round(p_cnt / tot * 100, 1) if tot else 0.0,
            },
            "alerts": rows,
            "webhooks": webhooks,
            "monitoring": config,
            "object_names": dict(self.conn.execute(f"SELECT id,name FROM org_objects WHERE id IN ({ph})", target_objs)),
            "signals": [item for oid in target_objs if (item := alert_rules.monitor(self.conn, oid, config))],
        }

    @atomic
    def transition_alert(self, user: Dict[str, Any], alert_id: str, payload: Dict[str, Any]) -> Dict[str, Any]:
        row = self.conn.execute("SELECT * FROM dimension_alerts WHERE id = ?", (alert_id,)).fetchone()
        if not row:
            raise AppError(404, f"报警单不存在: {alert_id}")
        self.check_object_scope(user, row["object_id"])

        cur = row["status"]
        action = (payload.get("action") or "").lower()
        new_status = cur
        assignee = row["assignee"]
        submitted_by = row["submitted_by"]
        disp_type = row["disposition_type"]
        root_cause = row["root_cause"]
        action_note = row["action_note"]
        ext_ref = row["external_ref_no"]
        ao_row = self.conn.execute(
            "SELECT failure_mode_code, root_cause_code, action_template_code FROM alert_ontology WHERE alert_id=?",
            (alert_id,),
        ).fetchone()
        fm_code = ao_row["failure_mode_code"] if ao_row else ""
        rc_code = ao_row["root_cause_code"] if ao_row else ""
        act_code = ao_row["action_template_code"] if ao_row else ""

        if action == "ack":
            self.check_perm(user, "ackAlert", "认领尺寸报警")
            if cur not in ("Open", "Escalated"):
                raise AppError(422, f"非法状态跃迁：仅 Open/Escalated 状态可认领（当前: {cur}）")
            new_status = "Acknowledged"
            assignee = user["username"]

        elif action == "start_disposition":
            self.check_perm(user, "disposeAlert", "开始处置")
            if cur not in ("Acknowledged", "Reopened"):
                raise AppError(422, "请先认领或重开报警")
            new_status = "InDisposition"

        elif action == "submit_verify":
            self.check_perm(user, "disposeAlert", "提交报警现场处置")
            if cur != "InDisposition":
                raise AppError(422, f"非法状态跃迁：请先开始处置（当前: {cur}）")
            disp_type = (payload.get("disposition_type") or "REWORK").upper()
            root_cause = (payload.get("root_cause") or "").strip()
            action_note = (payload.get("action_note") or "").strip()
            ext_ref = (payload.get("external_ref_no") or "").strip()
            fm_code = (payload.get("failure_mode_code") or "").strip()
            rc_code = (payload.get("root_cause_code") or "").strip()
            act_code = (payload.get("action_template_code") or "").strip()
            # Auto-fill readable text from ontology codes when engineer picked standard root cause / action
            if rc_code and not root_cause:
                rrow = self.conn.execute("SELECT label FROM dict_items WHERE dict_type='ROOT_CAUSE' AND code=?", (rc_code,)).fetchone()
                if rrow:
                    root_cause = rrow["label"]
            if act_code and not action_note:
                arow = self.conn.execute("SELECT label FROM dict_items WHERE dict_type='ACTION_TEMPLATE' AND code=?", (act_code,)).fetchone()
                if arow:
                    action_note = arow["label"]
            if disp_type not in ("REWORK", "REMEASURE", "8D", "MRB") or (disp_type == "8D" and not ext_ref):
                raise AppError(422, "请选择有效处置路径并填写对应的 8D 单号")
            if not root_cause or not action_note:
                raise AppError(422, "根因分析与现场遏制措施为必填项")
            submitted_by = user["username"]
            new_status = "PendingVerify"

        elif action == "false_positive":
            self.check_perm(user, "disposeAlert", "误报驳回")
            if cur not in ("Acknowledged", "InDisposition", "Reopened"):
                raise AppError(422, f"非法状态跃迁：仅已认领状态可执行误报驳回（当前: {cur}）")
            reason = (payload.get("reason") or payload.get("action_note") or "").strip()
            if len(reason) < 5:
                raise AppError(422, "误报驳回必须填写不少于 5 字的原因说明")
            new_status = "FalsePositive"
            disp_type = "FALSE_POSITIVE"
            action_note = reason
            # Statistical evidence includes conforming measurements. Never exclude it en masse.
            if row["rule_type"] in ("SINGLE_OOT", "CPK_DROP"):
                if not self.conn.execute("SELECT 1 FROM alert_events WHERE alert_id=?", (alert_id,)).fetchone():
                    raise AppError(422, "该历史报警缺少对应实测证据，无法自动回标")
                # Feedback outlier flag into measurement_values & recompute functional dims!
                self.conn.execute(
                    """UPDATE measurement_values SET is_outlier=1, outlier_reason=?
                       WHERE id IN (SELECT value_id FROM alert_events WHERE alert_id=?) AND is_revoked=0""",
                    (f"报警 {alert_id} 误报驳回回标飞点: {reason}", alert_id),
                )
                changes = self.conn.execute(
                    """SELECT m.point_id,m.vin FROM measurement_values m
                    JOIN alert_events e ON m.id=e.value_id WHERE e.alert_id=? AND m.is_revoked=0""",
                    (alert_id,),
                )
                self._refresh_measurements(row["object_id"], changes)

        elif action == "close":
            if cur != "PendingVerify":
                raise AppError(422, f"非法状态跃迁：仅 PendingVerify 状态可执行审核关闭（当前: {cur}）")
            need_sod = (row["severity"] == "PURPLE") or (row["disposition_type"] == "MRB")
            if need_sod:
                if not user["perms"].get("approveMrbClosePurple"):
                    raise AppError(403, "RULE-018 SoD 拦截 (403)：紫色严重超差或 MRB 特采仅限【质量经理/管理员】审核关闭！")
                if row["submitted_by"] and row["submitted_by"] == user["username"]:
                    raise AppError(403, f"RULE-018 SoD 职责分离拦截 (403)：关闭人 ({user['username']}) 不得与处置提交人相同！")
            else:
                self.check_perm(user, "disposeAlert", "关闭常规报警")
            note = (payload.get("verification_note") or "").strip()
            if not note:
                raise AppError(422, "请填写复测结果或处置验证依据")
            self.conn.execute("UPDATE dimension_alerts SET verification_note=? WHERE id=?", (note, alert_id))
            new_status = "Closed"

        elif action == "reject_back":
            self.check_perm(
                user,
                "approveMrbClosePurple" if row["severity"] == "PURPLE" or disp_type == "MRB" else "disposeAlert",
                "驳回重改",
            )
            if cur != "PendingVerify":
                raise AppError(422, f"仅 PendingVerify 状态可驳回重改（当前: {cur}）")
            new_status = "InDisposition"

        elif action == "reopen":
            self.check_perm(user, "reopenAlert", "质量经理特权反关闭重开")
            if cur != "Closed":
                raise AppError(422, f"仅 Closed 状态可执行反关闭重开（当前: {cur}）")
            reason = (payload.get("reason") or "").strip()
            if not reason:
                raise AppError(422, "EX-07: 反关闭重开必须填写原因")
            action_note = f"[重开原因: {reason}] " + action_note
            new_status = "Reopened"

        else:
            raise AppError(422, f"未知报警状态流转动作: {action}")

        ts = now_str()
        self.conn.execute(
            """UPDATE dimension_alerts SET status=?, assignee=?, submitted_by=?, disposition_type=?,
               root_cause=?, action_note=?, external_ref_no=?, updated_at=? WHERE id=?""",
            (new_status, assignee, submitted_by, disp_type, root_cause, action_note, ext_ref, ts, alert_id),
        )
        if fm_code or rc_code or act_code:
            self.conn.execute(
                """INSERT INTO alert_ontology (alert_id, failure_mode_code, root_cause_code, action_template_code, updated_at)
                   VALUES (?, ?, ?, ?, ?)
                   ON CONFLICT(alert_id) DO UPDATE SET
                     failure_mode_code=excluded.failure_mode_code,
                     root_cause_code=excluded.root_cause_code,
                     action_template_code=excluded.action_template_code,
                     updated_at=excluded.updated_at""",
                (alert_id, fm_code, rc_code, act_code, ts),
            )
        ontology_reinforced = 0
        if action == "close" and (fm_code or rc_code or act_code):
            ontology_reinforced = self.record_alert_ontology_feedback(fm_code, rc_code, act_code)
        self.write_audit(
            user,
            "ALERT_TRANSITION",
            "dimension_alerts",
            alert_id,
            f"报警 {alert_id} 状态流转 {cur} → {new_status} ({disp_type or action})",
            {"status": cur},
            {
                "status": new_status,
                "disposition_type": disp_type,
                "external_ref_no": ext_ref,
                "verification_note": note if action == "close" else "",
                "action_note": action_note,
                "failure_mode_code": fm_code,
                "root_cause_code": rc_code,
                "action_template_code": act_code,
                "ontology_reinforced": ontology_reinforced,
            },
        )
        out = dict(self.conn.execute("SELECT * FROM dimension_alerts WHERE id = ?", (alert_id,)).fetchone())
        out["failure_mode_code"] = fm_code
        out["root_cause_code"] = rc_code
        out["action_template_code"] = act_code
        out["ontology_reinforced"] = ontology_reinforced
        return out

    @atomic
    def retry_webhook(self, user: Dict[str, Any], delivery_id: int) -> Dict[str, Any]:
        self.check_perm(user, "ackAlert", "重推外部通知 Webhook")
        row = self.conn.execute("SELECT * FROM webhook_deliveries WHERE id = ?", (delivery_id,)).fetchone()
        if not row:
            raise AppError(404, "通知记录不存在")
        self.check_object_scope(
            user,
            self.conn.execute("SELECT object_id FROM dimension_alerts WHERE id=?", (row["alert_id"],)).fetchone()[0],
        )
        if row["status"] != "PUSH_FAILED" or not row["payload"]:
            raise AppError(409, "仅可重推已失败的真实通知")
        if not alert_delivery.settings(self.conn)["enabled"] or row["destination"] != alert_delivery.fingerprint(
            alert_delivery.endpoint()
        ):
            raise AppError(409, "原通知通道未启用或目标已变更")
        self.conn.execute(
            "UPDATE webhook_deliveries SET attempts=0,status='PENDING',last_error='',due_at=0,updated_at=? WHERE id=?",
            (now_str(), delivery_id),
        )
        self.write_audit(user, "WEBHOOK_RETRY", "webhook_deliveries", str(delivery_id), "通知重新入队，等待回执")
        return dict(id=delivery_id, status="PENDING")
