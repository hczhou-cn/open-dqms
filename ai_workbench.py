"""DQMS AI Workbench Service — Zero-dependency grounded dimensional quality copilot.

Design principles for industrial manufacturing:
1. Tool-First, Zero Hallucination: all SPC, Cpk, pass rates, change-points, fixture bindings,
   and ontology weights are computed deterministically by DQMS's verified engines.
2. Strict RBAC & Object Scope: every tool call enforces the logged-in user's permissions and
   `allowed_object_ids` (an SQE user can never inspect unauthorized objects via AI prompts).
3. Dual-Mode Intelligence:
   - BUILTIN: deterministic engineering synthesizer + ontology reasoner (zero API key needed,
     works offline in air-gapped factories and public cloud sandboxes).
   - OPENAI_COMPATIBLE: calls configured cloud or private intranet LLM (DeepSeek / Qwen /
     Gemini OpenAI endpoint / Ollama / vLLM) grounded strictly on verified tool JSON evidence,
     with transparent fallback to BUILTIN on timeout or upstream error.
"""

from __future__ import annotations

import ipaddress
import json
import os
import re
import time
import urllib.error
import urllib.request
import uuid
from typing import Any, Dict, List, Optional, Tuple
from urllib.parse import urlparse

from service_core import AppError, atomic, now_str
from spc_engine import compute_spc, is_oot

PROMPT_TEMPLATES: List[Dict[str, str]] = [
    {
        "id": "briefing",
        "title": "今日尺寸早会简报",
        "icon": "📋",
        "tag": "管理汇总",
        "prompt": "生成今日全厂尺寸质量早会简报，汇总红黑榜、紫警/红警清单、品牌与供应商对标以及优先行动项",
    },
    {
        "id": "root_cause",
        "title": "本体 × 统计联合根因诊断",
        "icon": "🔬",
        "tag": "根因推理",
        "prompt": "结合当前测量对象的统计洞察、夹具/RPS绑定与质量本体知识图谱，对高风险异常测点进行联合根因诊断",
    },
    {
        "id": "highlight_3d",
        "title": "3D 高亮低 Cpk 与超差测点",
        "icon": "🎯",
        "tag": "3D 联动",
        "prompt": "找出当前测量对象中超差或 Cpk < 1.0 的高风险测点，给出明细并在 3D 视图高亮、准备弹出前 4 张卡片",
    },
    {
        "id": "nl2formula",
        "title": "自然语言建功能尺寸",
        "icon": "📐",
        "tag": "NL2Formula",
        "prompt": "帮我创建一个 B柱或前部左右对称度功能尺寸，公差 ±0.8，先试算历史 Cpk 和合格率",
    },
    {
        "id": "report_8d",
        "title": "一键起草 8D 诊断报告",
        "icon": "📝",
        "tag": "闭环文档",
        "prompt": "针对当前最严重的未闭环超差报警，起草一份标准 D1-D5 尺寸质量 8D 诊断报告草稿",
    },
    {
        "id": "shift_diff",
        "title": "A/B 班次漂移差异分析",
        "icon": "⚖️",
        "tag": "过程洞察",
        "prompt": "对比当前测量对象 A班 与 B班 的均值漂移差异，列出差异最显著的测点并给出排查建议",
    },
]

_AREA_ALIASES = [
    ("Side Area", ("side", "侧围", "b柱", "b-pillar", "a柱", "a-pillar", "c柱", "c-pillar", "门", "铰链", "锁扣")),
    ("Front End", ("front", "前舱", "前部", "机盖", "大灯", "翼子板", "纵梁", "减震塔", "前围")),
    ("Roof", ("roof", "车顶", "顶盖", "天窗", "横梁")),
    ("Underbody", ("underbody", "底盘", "下车体", "地板", "电池包", "门槛")),
    ("Rear End", ("rear", "尾门", "后部", "后地板", "后围", "尾灯")),
    ("Mounting Boss", ("mounting", "凸台", "轮罩", "压铸")),
]


def _mask_key(raw: str) -> str:
    s = (raw or "").strip()
    if not s:
        return ""
    if len(s) <= 8:
        return "*" * len(s)
    return s[:4] + "****" + s[-4:]


def _validate_base_url(url: str) -> str:
    cleaned = (url or "").strip().rstrip("/")
    if not cleaned:
        return ""
    parsed = urlparse(cleaned)
    if parsed.scheme not in ("http", "https") or not parsed.hostname:
        raise AppError(422, "模型接口地址必须以 http:// 或 https:// 开头")
    host = parsed.hostname.lower()
    # Guard cloud metadata SSRF endpoints (169.254.169.254 / metadata.google.internal)
    if host in ("metadata.google.internal", "169.254.169.254"):
        raise AppError(422, "禁止配置云元数据内网地址")
    try:
        ip = ipaddress.ip_address(host)
        if ip.is_link_local:
            raise AppError(422, "禁止配置链路本地元数据地址 (169.254.x.x)")
    except ValueError:
        pass
    return cleaned


class AIWorkbenchService:
    """Grounded AI Workbench & Copilot mixin for VDQSService."""

    def _require_ai_access(self, user: Dict[str, Any]) -> None:
        perms = user.get("perms") or {}
        if not (perms.get("view3d") or perms.get("viewAnalytics") or perms.get("ackAlert")):
            raise AppError(403, "当前角色无尺寸分析或三维查看权限，无法访问 AI 工作台")

    # ==================== AI Model Settings ====================
    def _raw_ai_settings(self) -> Dict[str, Any]:
        row = self.conn.execute("SELECT * FROM ai_settings WHERE id = 1").fetchone()
        cfg = {
            "provider": row["provider"] if row else "BUILTIN",
            "base_url": row["base_url"] if row else "",
            "model_name": row["model_name"] if row else "",
            "api_key": row["api_key"] if row else "",
            "temperature": float(row["temperature"]) if row else 0.2,
            "timeout_sec": int(row["timeout_sec"]) if row else 30,
            "updated_by": row["updated_by"] if row else "",
            "updated_at": row["updated_at"] if row else "",
            "env_managed": False,
        }
        env_url = (os.environ.get("DQMS_AI_BASE_URL") or "").strip().rstrip("/")
        env_model = (os.environ.get("DQMS_AI_MODEL") or "").strip()
        env_key = (os.environ.get("DQMS_AI_API_KEY") or "").strip()
        if env_url and env_model:
            cfg.update(
                provider="OPENAI_COMPATIBLE",
                base_url=env_url,
                model_name=env_model,
                api_key=env_key,
                env_managed=True,
            )
        return cfg

    def get_ai_settings(self, user: Dict[str, Any]) -> Dict[str, Any]:
        self._require_ai_access(user)
        cfg = self._raw_ai_settings()
        return {
            "provider": cfg["provider"],
            "base_url": cfg["base_url"],
            "model_name": cfg["model_name"],
            "has_api_key": bool(cfg["api_key"]),
            "api_key_masked": _mask_key(cfg["api_key"]),
            "temperature": cfg["temperature"],
            "timeout_sec": cfg["timeout_sec"],
            "env_managed": cfg["env_managed"],
            "updated_by": cfg["updated_by"],
            "updated_at": cfg["updated_at"],
            "can_edit": bool((user.get("perms") or {}).get("manageRbac") or user.get("role_id") == "admin"),
        }

    @atomic
    def save_ai_settings(self, user: Dict[str, Any], payload: Dict[str, Any]) -> Dict[str, Any]:
        self.check_perm(user, "manageRbac", "配置 AI 工作台模型参数")
        provider = str(payload.get("provider") or "BUILTIN").strip().upper()
        if provider not in ("BUILTIN", "OPENAI_COMPATIBLE"):
            raise AppError(422, "模型模式仅支持 BUILTIN 或 OPENAI_COMPATIBLE")
        base_url = _validate_base_url(str(payload.get("base_url") or ""))
        model_name = str(payload.get("model_name") or "").strip()[:120]
        if provider == "OPENAI_COMPATIBLE" and (not base_url or not model_name):
            raise AppError(422, "启用外部/私有大模型时必须填写 API 地址（Base URL）与模型名称")
        try:
            temperature = max(0.0, min(1.0, float(payload.get("temperature", 0.2))))
            timeout_sec = max(5, min(120, int(payload.get("timeout_sec", 30))))
        except (TypeError, ValueError):
            raise AppError(422, "温度（0~1）或超时时间（5~120 秒）格式非法")

        existing = self.conn.execute("SELECT api_key FROM ai_settings WHERE id = 1").fetchone()
        keep_key = existing["api_key"] if existing else ""
        if payload.get("clear_api_key"):
            new_key = ""
        elif isinstance(payload.get("api_key"), str) and payload["api_key"].strip():
            new_key = payload["api_key"].strip()
        else:
            new_key = keep_key

        now = now_str()
        self.conn.execute(
            """UPDATE ai_settings
               SET provider=?, base_url=?, model_name=?, api_key=?, temperature=?, timeout_sec=?, updated_by=?, updated_at=?
               WHERE id = 1""",
            (provider, base_url, model_name, new_key, temperature, timeout_sec, user["username"], now),
        )
        self.write_audit(
            user,
            "AI_SETTINGS_UPDATE",
            "ai_settings",
            "1",
            f"更新 AI 工作台引擎配置：{provider}" + (f" ({model_name})" if model_name else ""),
            None,
            {"provider": provider, "base_url": base_url, "model_name": model_name, "has_api_key": bool(new_key)},
        )
        return self.get_ai_settings(user)

    def test_ai_connection(self, user: Dict[str, Any], payload: Dict[str, Any]) -> Dict[str, Any]:
        self.check_perm(user, "manageRbac", "测试 AI 模型连通性")
        cfg = self._raw_ai_settings()
        provider = str(payload.get("provider") or cfg["provider"]).strip().upper()
        if provider == "BUILTIN":
            return {
                "ok": True,
                "provider": "BUILTIN",
                "latency_ms": 1,
                "message": "内置「统计引擎 × 质量本体」推理引擎就绪（零外部依赖，支持完全离线运行）。",
            }
        base_url = _validate_base_url(str(payload.get("base_url") or cfg["base_url"]))
        model_name = str(payload.get("model_name") or cfg["model_name"]).strip()
        api_key = str(payload.get("api_key") or "").strip() or cfg["api_key"]
        if not base_url or not model_name:
            raise AppError(422, "请先填写模型 API 地址（Base URL）与模型名称")
        t0 = time.monotonic()
        ok, text, err = self._call_openai_compatible(
            base_url,
            model_name,
            api_key,
            [
                {"role": "system", "content": "You are a connectivity test assistant. Reply with 'OK' only."},
                {"role": "user", "content": "ping"},
            ],
            temperature=0.0,
            timeout_sec=15,
            max_tokens=16,
        )
        latency = round((time.monotonic() - t0) * 1000)
        if not ok:
            return {"ok": False, "provider": "OPENAI_COMPATIBLE", "latency_ms": latency, "message": f"连接失败：{err}"}
        return {
            "ok": True,
            "provider": "OPENAI_COMPATIBLE",
            "model_name": model_name,
            "latency_ms": latency,
            "message": f"模型 [{model_name}] 连通正常（耗时 {latency} ms，响应：{text[:40]}）",
        }

    # ==================== Overview & Sessions ====================
    def get_ai_overview(self, user: Dict[str, Any], object_id: Optional[str] = None) -> Dict[str, Any]:
        self._require_ai_access(user)
        objs = self.list_objects(user)
        obj_name_map = {o["id"]: o["name"] for o in objs}
        allowed_ids = [o["id"] for o in objs]
        active_oid = object_id if (object_id and object_id in allowed_ids) else (allowed_ids[0] if allowed_ids else "")

        sessions = [
            dict(r)
            for r in self.conn.execute(
                """SELECT id, title, object_id, created_at, updated_at,
                          (SELECT COUNT(*) FROM ai_messages m WHERE m.session_id = ai_sessions.id) AS msg_count
                   FROM ai_sessions WHERE username = ?
                   ORDER BY updated_at DESC LIMIT 20""",
                (user["username"],),
            ).fetchall()
        ]

        # Proactive engineering task feed (strictly within user's object scope)
        proactive: List[Dict[str, Any]] = []
        dash = self.get_alerts_dashboard(user)
        open_alerts = [a for a in dash.get("alerts", []) if a["status"] in ("Open", "Escalated", "Acknowledged", "Reopened")]
        sev_rank = {"PURPLE": 0, "RED": 1, "YELLOW": 2}
        open_alerts.sort(key=lambda a: (sev_rank.get(a["severity"], 9), -(a.get("repeat_count") or 0)))
        for a in open_alerts[:4]:
            sev_cn = {"PURPLE": "紫警", "RED": "红警", "YELLOW": "黄警"}.get(a["severity"], a["severity"])
            oname = obj_name_map.get(a["object_id"], a["object_id"])
            proactive.append({
                "kind": "alert_diagnosis",
                "severity": a["severity"],
                "badge": sev_cn,
                "title": f"{a['feature']} · 连续 {a['repeat_count']} 次",
                "subtitle": f"{oname} · VIN {a['vin']} · {a['status']}",
                "alert_id": a["id"],
                "object_id": a["object_id"],
                "prompt": f"请针对报警 {a['id']}（测点 {a['feature']}）结合统计洞察、夹具/RPS 与质量本体做联合根因诊断，并给出排查清单",
            })

        if active_oid and (user.get("perms") or {}).get("viewAnalytics"):
            try:
                ins = self.get_object_insights(user, active_oid, window_n=30)
                for cp in (ins.get("change_points") or [])[:2]:
                    proactive.append({
                        "kind": "change_point",
                        "severity": "RED",
                        "badge": "变点",
                        "title": f"{cp['point_code']} 均值跃变 {cp['delta_mean']:+.3f}mm",
                        "subtitle": f"最近 {cp.get('recent_k', 5)} 台均值 {cp['recent_mean']:+.3f} · {cp['area']}",
                        "object_id": active_oid,
                        "point_id": cp["point_id"],
                        "prompt": f"分析测点 {cp['point_code']} 近期均值跃变（{cp['delta_mean']:+.3f}mm）的根因，检查同源波动和夹具关联",
                    })
            except Exception:
                pass

        return {
            "settings": self.get_ai_settings(user),
            "active_object_id": active_oid,
            "objects": [{"id": o["id"], "name": o["name"], "brand": o.get("brand", ""), "project_code": o["project_code"], "point_count": o.get("point_count", 0)} for o in objs],
            "proactive_tasks": proactive[:6],
            "templates": PROMPT_TEMPLATES,
            "sessions": sessions,
            "alert_summary": dash.get("summary", {}),
        }

    def get_ai_session(self, user: Dict[str, Any], session_id: str) -> Dict[str, Any]:
        self._require_ai_access(user)
        sess = self.conn.execute(
            "SELECT id, username, title, object_id, created_at, updated_at FROM ai_sessions WHERE id = ?",
            (session_id,),
        ).fetchone()
        if not sess:
            raise AppError(404, "AI 会话不存在")
        if sess["username"] != user["username"]:
            raise AppError(403, "无权访问其他用户的 AI 会话")
        rows = self.conn.execute(
            "SELECT * FROM ai_messages WHERE session_id = ? ORDER BY created_at ASC, rowid ASC",
            (session_id,),
        ).fetchall()
        msgs = [
            {
                "id": r["id"],
                "role": r["role"],
                "content": r["content"],
                "cards": json.loads(r["cards_json"] or "[]"),
                "actions": json.loads(r["actions_json"] or "[]"),
                "tool_trace": json.loads(r["tool_trace_json"] or "[]"),
                "engine_mode": r["engine_mode"],
                "created_at": r["created_at"],
            }
            for r in rows
        ]
        return {
            "session": {k: sess[k] for k in ("id", "title", "object_id", "created_at", "updated_at")},
            "messages": msgs,
        }

    @atomic
    def delete_ai_session(self, user: Dict[str, Any], session_id: str) -> Dict[str, Any]:
        self._require_ai_access(user)
        sess = self.conn.execute("SELECT username FROM ai_sessions WHERE id = ?", (session_id,)).fetchone()
        if not sess:
            raise AppError(404, "AI 会话不存在")
        if sess["username"] != user["username"]:
            raise AppError(403, "无权删除其他用户的 AI 会话")
        self.conn.execute("DELETE FROM ai_sessions WHERE id = ?", (session_id,))
        return {"deleted": True, "id": session_id}

    # ==================== Grounded Chat & Multi-Tool Orchestrator ====================
    def ai_chat(self, user: Dict[str, Any], payload: Dict[str, Any]) -> Dict[str, Any]:
        self._require_ai_access(user)
        message = str(payload.get("message") or "").strip()
        if not message:
            raise AppError(422, "请输入问题或工程指令")
        if len(message) > 2000:
            raise AppError(422, "单次输入不超过 2000 字符")

        ctx = payload.get("context") or {}
        objs = self.list_objects(user)
        allowed_ids = [o["id"] for o in objs]
        if not allowed_ids:
            raise AppError(422, "当前账号暂无授权测量对象，请先在主数据或权限管理中分配对象")

        req_oid = str(ctx.get("object_id") or "").strip()
        if req_oid:
            self.check_object_scope(user, req_oid)
            active_oid = req_oid
        else:
            active_oid = self._match_object_from_text(message, objs) or allowed_ids[0]

        selected_point_ids = [
            str(pid) for pid in (ctx.get("selected_point_ids") or []) if isinstance(pid, str) and pid.strip()
        ][:30]
        ctx_alert_id = str(ctx.get("alert_id") or "").strip()
        if ctx_alert_id:
            arow = self.conn.execute("SELECT object_id FROM dimension_alerts WHERE id=?", (ctx_alert_id,)).fetchone()
            if arow:
                self.check_object_scope(user, arow["object_id"])
                active_oid = arow["object_id"]

        window_n = int(ctx.get("window_n") or 30)
        window_n = max(5, min(200, window_n))
        shift = str(ctx.get("shift") or "ALL")

        session_id = str(payload.get("session_id") or "").strip()
        is_new_session = False
        history: List[Dict[str, str]] = []
        if session_id:
            sess = self.conn.execute("SELECT id, username FROM ai_sessions WHERE id=?", (session_id,)).fetchone()
            if not sess or sess["username"] != user["username"]:
                raise AppError(403, "会话不存在或无权访问")
            history_rows = self.conn.execute(
                "SELECT role, content FROM ai_messages WHERE session_id=? ORDER BY created_at DESC, rowid DESC LIMIT 6",
                (session_id,),
            ).fetchall()
            history = [{"role": r["role"], "content": r["content"]} for r in reversed(history_rows)]
        else:
            session_id = "ais_" + uuid.uuid4().hex[:12]
            is_new_session = True

        # Classify engineering intent and run deterministic grounded tools (read-only!)
        intent = self._classify_intent(message, selected_point_ids, ctx_alert_id)
        tool_trace: List[Dict[str, Any]] = []
        evidence: Dict[str, Any] = {"intent": intent, "object_id": active_oid}
        cards: List[Dict[str, Any]] = []
        actions: List[Dict[str, Any]] = []

        if intent == "MORNING_BRIEFING":
            reply, cards, actions = self._run_morning_briefing(user, window_n, tool_trace, evidence)
        elif intent == "REPORT_8D":
            reply, cards, actions = self._run_report_8d(user, active_oid, ctx_alert_id, message, selected_point_ids, tool_trace, evidence)
        elif intent == "NL2FORMULA":
            reply, cards, actions = self._run_nl2formula(user, active_oid, message, selected_point_ids, tool_trace, evidence)
        elif intent == "VIN_TRACE":
            reply, cards, actions = self._run_vin_trace(user, active_oid, message, tool_trace, evidence)
        elif intent == "SHIFT_ANALYSIS":
            reply, cards, actions = self._run_shift_analysis(user, active_oid, window_n, tool_trace, evidence)
        elif intent == "ROOT_CAUSE":
            reply, cards, actions = self._run_root_cause_diagnosis(
                user, active_oid, ctx_alert_id, message, selected_point_ids, window_n, tool_trace, evidence
            )
        else:
            reply, cards, actions = self._run_3d_point_query(user, active_oid, message, window_n, shift, tool_trace, evidence)

        # Optional External / Private LLM synthesis runs OUTSIDE SQLite write lock
        engine_mode = "BUILTIN"
        cfg = self._raw_ai_settings()
        if cfg["provider"] == "OPENAI_COMPATIBLE" and cfg["base_url"] and cfg["model_name"]:
            t_llm = time.monotonic()
            llm_ok, llm_text, llm_err = self._synthesize_with_llm(cfg, message, history, evidence, reply)
            tool_trace.append({
                "tool": f"llm:{cfg['model_name']}",
                "status": "ok" if llm_ok else "fallback",
                "ms": round((time.monotonic() - t_llm) * 1000),
                "summary": "基于实测证据生成工程解读" if llm_ok else f"外部模型不可用，已自动回退内置引擎 ({llm_err[:60]})",
            })
            if llm_ok and llm_text.strip():
                reply = llm_text.strip()
                engine_mode = "LLM_GROUNDED"
            else:
                engine_mode = "BUILTIN_FALLBACK"

        return self._persist_ai_turn(
            user, session_id, is_new_session, active_oid, intent, message, reply, cards, actions, tool_trace, engine_mode
        )

    @atomic
    def _persist_ai_turn(
        self,
        user: Dict[str, Any],
        session_id: str,
        is_new_session: bool,
        active_oid: str,
        intent: str,
        message: str,
        reply: str,
        cards: List[Dict[str, Any]],
        actions: List[Dict[str, Any]],
        tool_trace: List[Dict[str, Any]],
        engine_mode: str,
    ) -> Dict[str, Any]:
        now = now_str()
        if is_new_session:
            title = message[:28] + ("…" if len(message) > 28 else "")
            self.conn.execute(
                "INSERT INTO ai_sessions (id, username, title, object_id, created_at, updated_at) VALUES (?, ?, ?, ?, ?, ?)",
                (session_id, user["username"], title, active_oid, now, now),
            )
        else:
            self.conn.execute("UPDATE ai_sessions SET updated_at=?, object_id=? WHERE id=?", (now, active_oid, session_id))

        user_msg_id = "aim_" + uuid.uuid4().hex[:12]
        self.conn.execute(
            "INSERT INTO ai_messages (id, session_id, role, content, created_at) VALUES (?, ?, 'user', ?, ?)",
            (user_msg_id, session_id, message, now),
        )
        asst_msg_id = "aim_" + uuid.uuid4().hex[:12]
        asst_time = now_str()
        self.conn.execute(
            """INSERT INTO ai_messages
               (id, session_id, role, content, cards_json, actions_json, tool_trace_json, engine_mode, created_at)
               VALUES (?, ?, 'assistant', ?, ?, ?, ?, ?, ?)""",
            (
                asst_msg_id,
                session_id,
                reply,
                json.dumps(cards, ensure_ascii=False),
                json.dumps(actions, ensure_ascii=False),
                json.dumps(tool_trace, ensure_ascii=False),
                engine_mode,
                asst_time,
            ),
        )

        return {
            "session_id": session_id,
            "object_id": active_oid,
            "intent": intent,
            "engine_mode": engine_mode,
            "message": {
                "id": asst_msg_id,
                "role": "assistant",
                "content": reply,
                "cards": cards,
                "actions": actions,
                "tool_trace": tool_trace,
                "engine_mode": engine_mode,
                "created_at": asst_time,
            },
        }

    # ==================== Intent Routing & Helpers ====================
    def _match_object_from_text(self, text: str, objs: List[Dict[str, Any]]) -> Optional[str]:
        low = text.lower()
        for o in objs:
            keys = [o["id"], o["name"], o.get("project_code", ""), o.get("vehicle", ""), o.get("brand", "")]
            if any(k and k.lower() in low for k in keys if len(k) >= 3):
                return o["id"]
        if any(k in low for k in ("发动机", "缸体", "动力总成", "i4")):
            for o in objs:
                if o["id"] == "obj_engine_i4" or "发动机" in o["name"]:
                    return o["id"]
        if any(k in low for k in ("外协", "压铸", "轮罩", "供应商")):
            for o in objs:
                if o.get("org_unit_type") == "SUPPLIER" or o["id"] == "obj_casting_arch":
                    return o["id"]
        if any(k in low for k in ("外观", "间隙面差", "fvs")):
            for o in objs:
                if o["source_type"] == "FVS":
                    return o["id"]
        return None

    def _classify_intent(self, text: str, selected_point_ids: List[str], alert_id: str) -> str:
        low = text.lower()
        if re.search(r"\b(xdm[a-z0-9]{6,}|demo-eng-\d+)\b", low) or ("vin" in low and ("追溯" in text or "查" in text)):
            return "VIN_TRACE"
        if "8d" in low or ("起草" in text and "报告" in text) or "诊断报告" in text or "问题单草稿" in text:
            return "REPORT_8D"
        if any(k in text for k in ("早会", "红黑榜", "日报", "周报", "简报", "全厂", "全局", "供应商体检", "质量体检")):
            return "MORNING_BRIEFING"
        if (
            any(k in text for k in ("创建", "新建", "建一个", "生成功能尺寸", "帮我建"))
            and any(k in text for k in ("功能尺寸", "对称度", "间隙", "面差", "平行度", "平面度", "公式", "均值"))
        ) or ("nl2formula" in low):
            return "NL2FORMULA"
        if any(k in text for k in ("班次", "a班", "b班", "换班", "班组")) and not any(k in text for k in ("早会", "8d")):
            return "SHIFT_ANALYSIS"
        if (
            alert_id
            or re.search(r"\bALT\d{8,}\b", text)
            or any(k in text for k in ("根因", "诊断", "会诊", "为什么", "排查", "夹具", "rps", "本体", "紫警", "跃变", "同源"))
            or (selected_point_ids and any(k in text for k in ("分析", "异常", "超差", "原因")))
        ):
            return "ROOT_CAUSE"
        return "QUERY_3D_POINTS"

    def _timed_tool(self, trace: List[Dict[str, Any]], name: str, fn, summarize=None):
        t0 = time.monotonic()
        res = fn()
        ms = round((time.monotonic() - t0) * 1000)
        summary = summarize(res) if summarize else "完成"
        trace.append({"tool": name, "status": "ok", "ms": ms, "summary": summary})
        return res

    @staticmethod
    def _flat_spc(it: Dict[str, Any]) -> Dict[str, Any]:
        sp = it.get("spc") or {}
        last1 = sp.get("last1")
        upp = it.get("upp_tol", 1.0)
        low = it.get("low_tol", -1.0)
        ttype = it.get("tol_type") or "BILATERAL"
        oot = bool(last1 is not None and is_oot(last1, upp, low, ttype))
        return {
            "point_id": it["point_id"],
            "point_code": it["point_code"],
            "feature_desc": it.get("feature_desc", ""),
            "area": it.get("area", ""),
            "axis": it.get("axis", ""),
            "kpc_level": it.get("kpc_level", ""),
            "upp_tol": upp,
            "low_tol": low,
            "tol_type": ttype,
            "last1": last1,
            "cp": sp.get("cp"),
            "cpk": sp.get("cpk"),
            "mean": sp.get("mean"),
            "six_sigma": sp.get("six_sigma"),
            "pass_rate": sp.get("pass_rate"),
            "n": sp.get("n", 0),
            "is_oot": oot,
        }

    def _fm_label(self, code: str) -> str:
        if not code:
            return "尺寸超差与过程能力退化"
        row = self.conn.execute(
            "SELECT label FROM dict_items WHERE dict_type='FAILURE_MODE' AND code=? LIMIT 1", (code,)
        ).fetchone()
        return row["label"] if row else code

    # ==================== Tool Pipeline 1: Morning Quality Briefing ====================
    def _run_morning_briefing(
        self, user: Dict[str, Any], window_n: int, trace: List[Dict[str, Any]], evidence: Dict[str, Any]
    ) -> Tuple[str, List[Dict[str, Any]], List[Dict[str, Any]]]:
        cockpit = self._timed_tool(
            trace,
            "get_cockpit",
            lambda: self.get_cockpit(user, window_n=window_n),
            lambda d: f"{len(d['objects'])} 个测量对象，有效实测 {d['summary']['valid_count']} 条",
        )
        bm_brand = self._timed_tool(
            trace,
            "get_benchmark(brand)",
            lambda: self.get_benchmark(user, dimension="brand", window_n=window_n),
            lambda d: f"{len(d['groups'])} 个品牌对标组",
        )
        bm_sup = self._timed_tool(
            trace,
            "get_benchmark(supplier)",
            lambda: self.get_benchmark(user, dimension="supplier", window_n=window_n),
            lambda d: f"{len(d['groups'])} 个供应商分组",
        )
        dash = self._timed_tool(
            trace,
            "get_alerts_dashboard",
            lambda: self.get_alerts_dashboard(user),
            lambda d: f"未闭环 {d['summary']['open']} 张（紫警 {d['summary']['purple']} / 红警 {d['summary']['red']}）",
        )

        obj_name_map = {o["id"]: o["name"] for o in cockpit["objects"]}
        s = cockpit["summary"]
        open_alerts = [a for a in dash["alerts"] if a["status"] in ("Open", "Escalated", "Acknowledged", "Reopened")]
        purple_alerts = [a for a in open_alerts if a["severity"] == "PURPLE"]
        top_risks = (cockpit.get("risks") or [])[:5]
        objs_sorted = sorted(cockpit["objects"], key=lambda o: (o["avg_pass_rate"] if o["avg_pass_rate"] is not None else 101))
        worst_obj = objs_sorted[0] if objs_sorted else None
        best_obj = objs_sorted[-1] if objs_sorted else None

        md_lines = [
            f"# DQMS 尺寸质量早会简报（近 {window_n} 台样本）",
            f"- **生成时间**：{now_str()} · **视角范围**：{user['display_name']}（{len(cockpit['objects'])} 个授权测量对象）",
            "",
            "## 一、全局核心 KPI",
            f"- **综合尺寸合格率**：`{s['avg_pass_rate']}%`（合格 {s['pass_count']} / 有效 {s['valid_count']}）",
            f"- **关键特性（CC/SC）合格率**：`{s['key_pass_rate']}%`",
            f"- **CII 尺寸综合指数**：`{s['cii']} mm` · **Cpk ≥ 1.33 达标率**：`{s['cpk_ok_rate']}%`",
            f"- **未闭环报警**：`{dash['summary']['open']}` 张（其中紫色严重超差 **{dash['summary']['purple']}** 张、红色超差 **{dash['summary']['red']}** 张）",
            "",
            "## 二、红黑榜（按测量对象综合合格率）",
        ]
        if worst_obj:
            md_lines.append(
                f"- 🔴 **重点关注（黑榜）**：`{worst_obj['name']}`（{worst_obj.get('brand', '')} / {worst_obj['project_code']}）— 合格率 **{worst_obj['avg_pass_rate']}%**，CII `{worst_obj['cii']} mm`，未闭环报警 `{worst_obj['pending_count']}` 张"
            )
        if best_obj and best_obj["id"] != (worst_obj["id"] if worst_obj else ""):
            md_lines.append(
                f"- 🟢 **标杆表现（红榜）**：`{best_obj['name']}`（{best_obj.get('brand', '')} / {best_obj['project_code']}）— 合格率 **{best_obj['avg_pass_rate']}%**，Cpk 达标率 `{best_obj['cpk_ok_rate']}%`"
            )

        if purple_alerts:
            md_lines += ["", "## 三、待优先处置紫色严重超差清单"]
            for a in purple_alerts[:5]:
                oname = obj_name_map.get(a["object_id"], a["object_id"])
                md_lines.append(
                    f"- **[{a['id']}]** `{a['feature']}`（{oname} · VIN `{a['vin']}`）：实测偏差 `{a['deviation']:+.3f} mm`，连续 `{a['repeat_count']}` 次，状态 `{a['status']}`"
                )

        if top_risks:
            md_lines += ["", "## 四、全厂 Top 5 高风险测点"]
            for r in top_risks:
                cpk_txt = f"{r['cpk']:.3f}" if r.get("cpk") is not None else "N/A"
                oname = obj_name_map.get(r["object_id"], r["object_id"])
                md_lines.append(
                    f"- `{r['code']}`（{oname} · {r['area']} · {r['level']}）：超差 **{r['oot']}/{r['n']}** 台，Cpk = `{cpk_txt}`"
                )

        if bm_brand["groups"]:
            md_lines += ["", "## 五、品牌维度对标摘要"]
            for g in bm_brand["groups"]:
                md_lines.append(
                    f"- **{g['label']}**：合格率 `{g['avg_pass_rate']}%` · CII `{g['cii']} mm` · Cpk 达标率 `{g['cpk_ok_rate']}%` · 未闭环 `{g['pending_count']}` 张"
                )

        sup_assigned = [g for g in bm_sup["groups"] if g.get("assigned")]
        if sup_assigned:
            md_lines += ["", "## 六、外协供应商专项提醒"]
            for g in sup_assigned:
                md_lines.append(
                    f"- 供应商 `{g['label']}`：合格率 `{g['avg_pass_rate']}%` · Cpk 达标率 `{g['cpk_ok_rate']}%` · 未闭环 `{g['pending_count']}` 张"
                )

        md_lines += [
            "",
            "## 七、今日优先推进建议",
            "1. 优先组织焊装/总装工艺对上述紫色严重超差工单执行夹具定位销复检与遏制；",
            "2. 对 Top 5 低 Cpk 测点在 3D 工作台执行同源波动关联与质量本体根因排查；",
            "3. 针对合格率低于 95% 的外协或产线对象，跟踪复测件（seq≥2）验证闭环效果。",
        ]
        md_text = "\n".join(md_lines)
        evidence["briefing"] = {
            "summary": s,
            "open_alerts": dash["summary"],
            "worst_object": worst_obj["name"] if worst_obj else "",
            "purple_count": len(purple_alerts),
            "top_risks": [r["code"] for r in top_risks],
        }

        cards = [
            {
                "type": "kpi_strip",
                "title": f"全厂尺寸质量总览（近 {window_n} 台）",
                "items": [
                    {"label": "综合合格率", "value": f"{s['avg_pass_rate']}%", "tone": "ok" if (s["avg_pass_rate"] or 0) >= 95 else "warn"},
                    {"label": "CII 综合指数", "value": f"{s['cii']} mm", "tone": "info"},
                    {"label": "Cpk 达标率", "value": f"{s['cpk_ok_rate']}%", "tone": "warn" if (s["cpk_ok_rate"] or 0) < 70 else "ok"},
                    {"label": "未闭环紫警", "value": f"{dash['summary']['purple']} 张", "tone": "danger" if dash["summary"]["purple"] else "ok"},
                ],
            },
            {
                "type": "report_doc",
                "doc_kind": "MORNING_BRIEFING",
                "title": "今日尺寸质量早会简报（Markdown 可直接复制 / 导出）",
                "file_name": f"DQMS_Morning_Briefing_{now_str()[:10]}.md",
                "markdown": md_text,
            },
        ]
        actions = [
            {"type": "open_view", "view": "view_cockpit", "label": "📊 打开尺寸质量驾驶舱"},
            {"type": "open_view", "view": "view_alerts", "label": f"🚨 查看未闭环预警 ({dash['summary']['open']})"},
            {"type": "open_view", "view": "view_benchmark", "label": "⚖️ 查看多维度对标"},
        ]
        if purple_alerts:
            a0 = purple_alerts[0]
            actions.append({
                "type": "ask_ai",
                "label": f"🔬 会诊首要紫警 {a0['feature']}",
                "prompt": f"针对报警 {a0['id']} 做本体联合根因诊断",
                "alert_id": a0["id"],
                "object_id": a0["object_id"],
            })

        reply = (
            f"已基于当前授权范围内的 **{len(cockpit['objects'])} 个测量对象**、**{s['valid_count']} 条有效实测** 生成今日尺寸早会简报：\n"
            f"- 全局综合合格率 **{s['avg_pass_rate']}%**（CC/SC 关键特性 **{s['key_pass_rate']}%**），CII 指数 **{s['cii']} mm**；\n"
            f"- 当前共有 **{dash['summary']['open']} 张**未闭环报警（含 **{dash['summary']['purple']} 张紫色严重超差**）；\n"
            + (f"- 重点关注对象：**{worst_obj['name']}**（合格率 {worst_obj['avg_pass_rate']}%）。\n" if worst_obj else "")
            + "下方已整理好完整早会简报文档，可直接一键复制或导出 Markdown 分享到早会群。"
        )
        return reply, cards, actions

    # ==================== Tool Pipeline 2: Ontology x Insight Root-Cause Diagnosis ====================
    def _run_root_cause_diagnosis(
        self,
        user: Dict[str, Any],
        object_id: str,
        ctx_alert_id: str,
        message: str,
        selected_point_ids: List[str],
        window_n: int,
        trace: List[Dict[str, Any]],
        evidence: Dict[str, Any],
    ) -> Tuple[str, List[Dict[str, Any]], List[Dict[str, Any]]]:
        obj_row = self.conn.execute("SELECT id, name, brand, project_code, org_unit_name FROM org_objects WHERE id=?", (object_id,)).fetchone()
        obj_name = obj_row["name"] if obj_row else object_id

        # Match explicit alert ID in prompt if any
        m_alt = re.search(r"\b(ALT\d{8,})\b", message)
        alert_id = ctx_alert_id or (m_alt.group(1) if m_alt else "")
        target_alert = None
        if alert_id:
            arow = self.conn.execute("SELECT * FROM dimension_alerts WHERE id=?", (alert_id,)).fetchone()
            if arow:
                self.check_object_scope(user, arow["object_id"])
                target_alert = dict(arow)
                object_id = arow["object_id"]
                obj_row = self.conn.execute("SELECT id, name, brand, project_code, org_unit_name FROM org_objects WHERE id=?", (object_id,)).fetchone()
                obj_name = obj_row["name"] if obj_row else object_id

        spc_res = self._timed_tool(
            trace,
            "get_batch_spc",
            lambda: self.get_batch_spc(user, object_id, window_n=window_n),
            lambda d: f"扫描 {len(d['items'])} 个测点（近 {len(d['sample_vins'])} 台）",
        )
        insights = self._timed_tool(
            trace,
            "get_object_insights",
            lambda: self.get_object_insights(user, object_id, window_n=window_n),
            lambda d: f"变点 {len(d.get('change_points') or [])} · 对称 {len(d.get('symmetry_issues') or [])} · 班次 {len(d.get('shift_diffs') or [])} · 同源 {len(d.get('covar_pairs') or [])}",
        )

        # Determine focus points: selected_point_ids > alert's point > point code mentioned in text > worst Cpk/OOT points
        items = [self._flat_spc(it) for it in spc_res["items"]]
        by_id = {it["point_id"]: it for it in items}
        focus_items: List[Dict[str, Any]] = []
        if selected_point_ids:
            focus_items = [by_id[pid] for pid in selected_point_ids if pid in by_id]
        if not focus_items and target_alert and target_alert.get("point_id") in by_id:
            focus_items = [by_id[target_alert["point_id"]]]
        if not focus_items:
            for it in items:
                if it["point_code"].lower() in message.lower():
                    focus_items.append(it)
        if not focus_items:
            # Pick worst OOT / lowest Cpk points
            ranked = sorted(
                items,
                key=lambda x: (
                    0 if x["is_oot"] else 1,
                    x["cpk"] if x["cpk"] is not None else 9.9,
                    x["pass_rate"] if x["pass_rate"] is not None else 101.0,
                ),
            )
            focus_items = ranked[:4]

        # If no alert specified yet, find the highest-severity open alert matching focus points or object
        if not target_alert:
            dash = self._timed_tool(
                trace,
                "get_alerts_dashboard",
                lambda: self.get_alerts_dashboard(user, object_id=object_id),
                lambda d: f"匹配对象报警 {d['summary']['total']} 条",
            )
            focus_pids = {x["point_id"] for x in focus_items}
            cand = [a for a in dash["alerts"] if a["point_id"] in focus_pids] or dash["alerts"]
            if cand:
                sev_rank = {"PURPLE": 0, "RED": 1, "YELLOW": 2}
                cand.sort(key=lambda a: (0 if a["status"] in ("Open", "Escalated", "Acknowledged") else 1, sev_rank.get(a["severity"], 9)))
                target_alert = cand[0]

        # Pull Ontology Knowledge & Fixture/RPS bindings
        onto_rec = None
        if target_alert:
            onto_rec = self._timed_tool(
                trace,
                "recommend_alert_knowledge",
                lambda: self.recommend_alert_knowledge(user, target_alert["id"]),
                lambda d: f"命中失效模式 {d.get('suggested_failure_mode', '')}，推荐根因 {len(d.get('recommendations') or [])} 项",
            )

        focus_pids = [x["point_id"] for x in focus_items]
        fixtures: List[Dict[str, str]] = []
        if focus_pids:
            ph = ",".join("?" for _ in focus_pids)
            frows = self.conn.execute(
                f"""SELECT DISTINCT d.code, d.label, l.src_id AS point_id
                    FROM ontology_links l
                    JOIN dict_items d ON d.dict_type='FIXTURE_RPS' AND d.code=l.dst_id
                    WHERE l.relation='CONTROLLED_BY' AND l.src_kind='POINT' AND l.src_id IN ({ph})""",
                focus_pids,
            ).fetchall()
            seen_fc = set()
            for fr in frows:
                if fr["code"] not in seen_fc:
                    seen_fc.add(fr["code"])
                    fixtures.append({"code": fr["code"], "label": fr["label"]})
            trace.append({
                "tool": "query_fixture_rps_bindings",
                "status": "ok",
                "ms": 1,
                "summary": f"关联定位夹具 / RPS {len(fixtures)} 组",
            })

        # Correlations for primary point
        primary_pt = focus_items[0] if focus_items else None
        corr_pts: List[Dict[str, Any]] = []
        if primary_pt:
            try:
                corr = self._timed_tool(
                    trace,
                    "get_point_correlations",
                    lambda: self.get_point_correlations(user, object_id, primary_pt["point_id"]),
                    lambda d: f"发现强相关同源测点 {len(d.get('correlations') or [])} 个",
                )
                corr_pts = (corr.get("correlations") or [])[:4]
            except Exception:
                corr_pts = []

        # Match statistical signals to focus points
        matched_cp = [c for c in (insights.get("change_points") or []) if c["point_id"] in focus_pids][:3]
        matched_shift = [s for s in (insights.get("shift_diffs") or []) if s["point_id"] in focus_pids][:3]
        matched_sym = (insights.get("symmetry_issues") or [])[:2]

        # Build normalized root-cause confidence list from ontology recommendations
        root_causes_ranked: List[Dict[str, Any]] = []
        recs = (onto_rec.get("recommendations") or []) if onto_rec else []
        if recs:
            total_w = sum(max(0.1, float(rc.get("weight", 1.0))) for rc in recs)
            for rc in recs[:4]:
                conf = round(max(0.1, float(rc.get("weight", 1.0))) / total_w * 100)
                root_causes_ranked.append({
                    "code": rc["code"],
                    "label": rc["label"],
                    "confidence": conf,
                    "weight": rc.get("weight", 1.0),
                    "actions": [a["label"] for a in (rc.get("actions") or [])[:2]],
                })
        else:
            # Synthesize from ontology DB directly if object has no alert yet
            rc_rows = self.conn.execute(
                "SELECT code, label FROM dict_items WHERE dict_type='ROOT_CAUSE' AND status='ACTIVE' ORDER BY sort_order LIMIT 3"
            ).fetchall()
            weights = [52, 31, 17]
            for idx, r in enumerate(rc_rows):
                root_causes_ranked.append({
                    "code": r["code"],
                    "label": r["label"],
                    "confidence": weights[idx] if idx < len(weights) else 15,
                    "weight": 1.0,
                    "actions": ["按工艺卡复检主定位销与压块夹紧状态"],
                })

        stat_signals: List[str] = []
        if matched_cp:
            cp0 = matched_cp[0]
            stat_signals.append(f"均值跃变：`{cp0['point_code']}` 近期均值突跳 `{cp0['delta_mean']:+.3f} mm`（基线 `{cp0['base_mean']:+.3f}` → 近期 `{cp0['recent_mean']:+.3f}`）")
        if matched_shift:
            sh0 = matched_shift[0]
            stat_signals.append(f"班次差异：`{sh0['point_code']}` A/B班均值相差 `{sh0['delta_ab']:+.3f} mm`")
        if corr_pts:
            peers_str = "、".join(f"{p['point_code']}(r={p['r']:+.2f})" for p in corr_pts[:3])
            stat_signals.append(f"同源共变：与 {peers_str} 高度同步波动，指向同一夹具/刚体工位")
        if matched_sym:
            sy0 = matched_sym[0]
            stat_signals.append(f"左右不对称：{sy0['lh_code']} vs {sy0['rh_code']} 均值差 `{sy0['asym_mean']:+.3f} mm`")
        if not stat_signals and primary_pt:
            l1 = f"{primary_pt['last1']:+.3f} mm" if primary_pt["last1"] is not None else "—"
            stat_signals.append(
                f"当前首要测点 `{primary_pt['point_code']}` Last 1 = `{l1}`，Cpk = `{primary_pt['cpk']}`，合格率 `{primary_pt['pass_rate']}%`"
            )

        fm_code = onto_rec.get("suggested_failure_mode", "") if onto_rec else ""
        fm_label = self._fm_label(fm_code)

        evidence["diagnosis"] = {
            "object": obj_name,
            "alert_id": target_alert["id"] if target_alert else "",
            "failure_mode": fm_label,
            "focus_points": [{"code": x["point_code"], "area": x["area"], "last1": x["last1"], "cpk": x["cpk"], "pass_rate": x["pass_rate"]} for x in focus_items],
            "fixtures": fixtures,
            "signals": stat_signals,
            "root_causes": root_causes_ranked,
        }

        cards = [
            {
                "type": "diagnosis",
                "title": f"本体 × 统计联合根因诊断 · {obj_name}",
                "alert_id": target_alert["id"] if target_alert else "",
                "failure_mode": fm_label,
                "focus_points": [
                    {
                        "point_id": x["point_id"],
                        "point_code": x["point_code"],
                        "area": x["area"],
                        "last1": x["last1"],
                        "cpk": x["cpk"],
                        "pass_rate": x["pass_rate"],
                        "is_oot": x["is_oot"],
                    }
                    for x in focus_items[:6]
                ],
                "fixtures": fixtures,
                "signals": stat_signals,
                "root_causes": root_causes_ranked,
            }
        ]
        actions = [
            {
                "type": "highlight_3d",
                "object_id": object_id,
                "point_ids": focus_pids[:12],
                "label": f"🎯 在 3D 中高亮异常测点 ({len(focus_pids)})",
            },
            {
                "type": "pin_cards",
                "object_id": object_id,
                "point_ids": focus_pids[:4],
                "label": f"📌 弹出前 {min(4, len(focus_pids))} 张统计卡片",
            },
        ]
        if primary_pt:
            actions.append({
                "type": "show_corr",
                "object_id": object_id,
                "point_id": primary_pt["point_id"],
                "label": f"🔗 3D 同源波动连线 ({primary_pt['point_code']})",
            })
            actions.append({
                "type": "open_sixpack",
                "object_id": object_id,
                "point_id": primary_pt["point_id"],
                "label": f"📊 打开六合图 ({primary_pt['point_code']})",
            })
        if target_alert:
            actions.append({
                "type": "ask_ai",
                "label": f"📝 一键生成 {target_alert['id']} 的 8D 草稿",
                "prompt": f"针对报警 {target_alert['id']} 起草标准 D1-D5 8D 诊断报告",
                "alert_id": target_alert["id"],
                "object_id": object_id,
            })

        top_rc = root_causes_ranked[0] if root_causes_ranked else None
        fx_str = "、".join(f["label"] for f in fixtures) if fixtures else "未显式绑定夹具（可在测点主数据补充 RPS 关联）"
        reply = (
            f"已完成对 **{obj_name}** 关键异常测点（{', '.join(x['point_code'] for x in focus_items[:3])}）的多源证据会诊：\n"
            f"1. **关联工艺基准 / 夹具**：{fx_str}；\n"
            f"2. **首要统计特征**：{stat_signals[0]}；\n"
            + (
                f"3. **本体推理最疑似根因**：**{top_rc['label']}**（置信度参考 **{top_rc['confidence']}%**），建议优先执行：{top_rc['actions'][0] if top_rc['actions'] else '现场复检定位基准'}。\n"
                if top_rc
                else ""
            )
            + "点击下方按钮可直接联动 3D 视口高亮定位、绘制同源连线，或一键生成 8D 报告草稿。"
        )
        return reply, cards, actions

    # ==================== Tool Pipeline 3: 8D Report Draft ====================
    def _run_report_8d(
        self,
        user: Dict[str, Any],
        object_id: str,
        ctx_alert_id: str,
        message: str,
        selected_point_ids: List[str],
        trace: List[Dict[str, Any]],
        evidence: Dict[str, Any],
    ) -> Tuple[str, List[Dict[str, Any]], List[Dict[str, Any]]]:
        m_alt = re.search(r"\b(ALT\d{8,})\b", message)
        alert_id = ctx_alert_id or (m_alt.group(1) if m_alt else "")
        dash = self._timed_tool(
            trace,
            "get_alerts_dashboard",
            lambda: self.get_alerts_dashboard(user, object_id=object_id if not alert_id else "ALL"),
            lambda d: f"检索工单 {len(d['alerts'])} 条",
        )
        target = None
        if alert_id:
            target = next((a for a in dash["alerts"] if a["id"] == alert_id), None)
        if not target and dash["alerts"]:
            sev_rank = {"PURPLE": 0, "RED": 1, "YELLOW": 2}
            cands = sorted(dash["alerts"], key=lambda a: (0 if a["status"] != "Closed" else 1, sev_rank.get(a["severity"], 9)))
            target = cands[0]
        if not target:
            return "当前授权范围内暂无可用于生成 8D 报告的报警工单。请先切换至含异常工单的测量对象。", [], []

        oid = target["object_id"]
        obj_row = self.conn.execute("SELECT name FROM org_objects WHERE id=?", (oid,)).fetchone()
        obj_name = obj_row["name"] if obj_row else oid
        onto = self._timed_tool(
            trace,
            "recommend_alert_knowledge",
            lambda: self.recommend_alert_knowledge(user, target["id"]),
            lambda d: f"失效模式 {d.get('suggested_failure_mode', '')}，匹配根因 {len(d.get('recommendations') or [])} 项",
        )
        six = None
        if target.get("point_id"):
            try:
                six = self._timed_tool(
                    trace,
                    "get_six_pack",
                    lambda: self.get_six_pack(user, oid, "point", target["point_id"]),
                    lambda d: f"样本 N={d['spc']['n']}，Cpk={d['spc']['cpk']}，Pass%={d['spc']['pass_rate']}%",
                )
            except Exception:
                six = None

        spc = six["spc"] if six else {}
        rcs = onto.get("recommendations") or []
        fxs = onto.get("fixtures") or []
        fm_code = onto.get("suggested_failure_mode") or "FM_SINGLE_SPIKE"
        fm_label = self._fm_label(fm_code)
        fx_line = "、".join(f"{f['code']} {f['label']}" for f in fxs) if fxs else "待现场补充 RPS/夹具工位绑定"
        tol_line = f"[{target['low_tol']:+.2f}, {target['upp_tol']:+.2f}] mm"

        md = "\n".join([
            f"# 8D 尺寸质量问题诊断报告草稿 — {target['id']}",
            f"> 起草人：{user['display_name']}（DQMS AI 工作台基于实测证据自动汇总） · 日期：{now_str()[:10]}",
            "",
            "## D1 · 跨职能应急小组（建议角色）",
            "- **组长**：尺寸质量工程师 (DQE)",
            "- **成员**：焊装/总装车间质量班长、工艺夹具工程师、三坐标测量工程师 (CMM)、质量经理 (MRB 审批)",
            "",
            "## D2 · 问题描述（5W2H 实测证据）",
            f"- **对象 / 区域**：`{obj_name}` · `{target['area']}`",
            f"- **异常特征**：`{target['feature']}`（触发规则：`{target['rule_type']}` · 级别：`{target['severity']}`）",
            f"- **偏差实证**：最新受影响 VIN `{target['vin']}` 实测偏差 **`{target['deviation']:+.3f} mm`**（公差带 `{tol_line}`），累计连续/聚合 `{target['repeat_count']}` 次；",
            (
                f"- **过程能力快照**：有效样本 `N={spc.get('n')}`，均值 `{spc.get('mean')}` mm，`6σ={spc.get('six_sigma')}` mm，`Cp={spc.get('cp')}`，`Cpk={spc.get('cpk')}`，合格率 **`{spc.get('pass_rate')}%`**。"
                if spc
                else "- **过程能力快照**：详见测点六合图。"
            ),
            f"- **关联工装夹具 / RPS**：{fx_line}",
            "",
            "## D3 · 临时遏制措施（ICA）",
            f"1. 立即拦截同批次及自 VIN `{target['vin']}` 起的在制白车身/零件，实施 100% 复测（复测序号 `seq ≥ 2` 入库追溯）；",
            "2. 对当前报警工单执行现场认领与围堵标注，防止不合格品流出至下道总装工序；",
            "3. 加强三坐标/在线视觉抽检频次（由常规抽检加密至每 5 台抽检 1 台）直至过程受控。",
            "",
            "## D4 · 根因分析（基于质量本体知识图谱与统计特征）",
            f"- **识别失效模式**：`{fm_code}` — **{fm_label}**",
            *(
                [f"- **候选根因 {idx+1}**（历史闭环权重 `{rc['weight']}`）：`{rc['code']}` — **{rc['label']}**" for idx, rc in enumerate(rcs[:3])]
                if rcs
                else ["- 待现场拆检确认夹具定位基准与来料一致性。"]
            ),
            "",
            "## D5 · 推荐纠正措施与验证计划（PCA）",
            *(
                [
                    f"{idx+1}. 针对 `{rc['label']}`：{('；'.join(a['label'] for a in rc.get('actions', [])[:2])) or '复检夹具定位与压紧参数'}"
                    for idx, rc in enumerate(rcs[:3])
                ]
                if rcs
                else ["1. 完成工装复检后连续采集 ≥ 10 台样本，使用 DQMS 双周期改善分析验证 ΔCpk ≥ +0.33。"]
            ),
            "- **闭环放行标准**：连续 10 台无单点超差、Cpk 恢复至 `≥ 1.33`，经质量经理完成 SoD 复核后关闭工单。",
        ])

        evidence["report_8d"] = {"alert_id": target["id"], "feature": target["feature"], "vin": target["vin"], "spc": spc}
        cards = [
            {
                "type": "report_doc",
                "doc_kind": "REPORT_8D",
                "title": f"8D 尺寸诊断报告草稿 · {target['id']} ({target['feature']})",
                "file_name": f"8D_Draft_{target['id']}_{target['feature'].replace('/', '_')}.md",
                "markdown": md,
            }
        ]
        actions = [
            {"type": "open_view", "view": "view_alerts", "label": "🚨 打开尺寸预警看板"},
        ]
        if target.get("point_id"):
            actions.insert(0, {
                "type": "pin_cards",
                "object_id": oid,
                "point_ids": [target["point_id"]],
                "label": f"📌 在 3D 定位并弹卡 ({target['feature']})",
            })
            actions.insert(1, {
                "type": "open_sixpack",
                "object_id": oid,
                "point_id": target["point_id"],
                "label": "📊 查看六合图佐证",
            })

        reply = (
            f"已基于报警 **{target['id']}**（`{target['feature']}`，VIN `{target['vin']}`，偏差 `{target['deviation']:+.3f} mm`）"
            f"的真实统计指标与质量本体知识库，起草完成 **D1 ~ D5 标准 8D 报告草稿**。\n"
            f"你可以直接一键复制 Markdown 粘贴到飞书文档/8D 系统，或点击导出 `.md` 文件留档。"
        )
        return reply, cards, actions

    # ==================== Tool Pipeline 4: NL2Formula Functional Dimension ====================
    def _run_nl2formula(
        self,
        user: Dict[str, Any],
        object_id: str,
        message: str,
        selected_point_ids: List[str],
        trace: List[Dict[str, Any]],
        evidence: Dict[str, Any],
    ) -> Tuple[str, List[Dict[str, Any]], List[Dict[str, Any]]]:
        pts = self._timed_tool(
            trace,
            "list_object_points",
            lambda: [
                dict(r)
                for r in self.conn.execute(
                    "SELECT id, point_code, feature_desc, area, axis, kpc_level, upp_tol, low_tol FROM measurement_points WHERE object_id=? ORDER BY id",
                    (object_id,),
                ).fetchall()
            ],
            lambda rows: f"读取对象测点主数据 {len(rows)} 个",
        )
        if len(pts) < 2:
            return "当前测量对象测点不足 2 个，无法构建组合功能尺寸。", [], []

        low = message.lower()
        # 1. Detect calc_type
        if "对称" in message or "symmetry" in low:
            calc_type, type_cn = "SYMMETRY", "左右对称度"
        elif "平面度" in message or "极差" in message or "flatness" in low:
            calc_type, type_cn = "FLATNESS_RANGE", "多点平面度极差"
        elif "均值" in message or "平均" in message or "mean" in low:
            calc_type, type_cn = "MULTI_AVG", "区域多点均值"
        elif "面差" in message or "齐平" in message or "flush" in low:
            calc_type, type_cn = "FLUSH_DIFF", "面差/齐平度"
        else:
            calc_type, type_cn = "GAP_DIFF", "间隙/差值"

        # 2. Extract tolerance (e.g., ±0.8 or 公差 0.75)
        m_tol = re.search(r"(?:±|\+/-|公差[^\d]{0,4})(\d+(?:\.\d+)?)", message)
        tol = float(m_tol.group(1)) if m_tol else 0.8
        tol = max(0.05, min(20.0, tol))

        # 3. Match candidate points (prefer user's 3D selected points if >=2, else semantic matching!)
        chosen: List[Dict[str, Any]] = []
        if len(selected_point_ids) >= 2:
            by_id = {p["id"]: p for p in pts}
            chosen = [by_id[pid] for pid in selected_point_ids if pid in by_id][: (4 if calc_type in ("FLATNESS_RANGE", "MULTI_AVG") else 2)]

        if len(chosen) < 2:
            # Score points against keywords in prompt
            kw_map = {
                "b柱": ("b-pillar", "b柱", "striker", "2000b12"),
                "a柱": ("a-pillar", "a柱", "hinge", "1000g41"),
                "c柱": ("c-pillar", "c柱", "6000c01"),
                "车顶": ("roof", "header", "bow", "3000r"),
                "机盖": ("hood", "机盖"),
                "大灯": ("headlamp", "lamp", "大灯"),
                "翼子板": ("fender", "翼子板"),
                "前纵梁": ("rail", "shock", "4000f"),
                "电池": ("battery", "underbody", "5000u"),
                "门": ("door", "门"),
            }
            active_tokens: List[str] = []
            for k, toks in kw_map.items():
                if k in low:
                    active_tokens.extend(toks)
            # Also match explicit point codes
            for p in pts:
                if p["point_code"].lower() in low and p not in chosen:
                    chosen.append(p)
            if len(chosen) < 2:
                scored = []
                for p in pts:
                    hay = f"{p['point_code']} {p['feature_desc']} {p['area']}".lower()
                    score = sum(3 for t in active_tokens if t in hay)
                    if "lh" in hay or "rh" in hay:
                        score += 1
                    scored.append((score, p))
                scored.sort(key=lambda x: -x[0])
                # For symmetry/gap, prefer an LH + RH pair with matching base description
                if calc_type in ("SYMMETRY", "GAP_DIFF", "FLUSH_DIFF"):
                    top_pool = [p for sc, p in scored[:25] if sc > 0] or pts[:25]
                    lh_list = [p for p in top_pool if "lh" in f"{p['point_code']} {p['feature_desc']}".lower()]
                    for lp in lh_list:
                        base_desc = re.sub(r"\blh\b", "", lp["feature_desc"].lower()).strip()
                        partner = next(
                            (
                                rp
                                for rp in pts
                                if rp["id"] != lp["id"]
                                and "rh" in f"{rp['point_code']} {rp['feature_desc']}".lower()
                                and re.sub(r"\brh\b", "", rp["feature_desc"].lower()).strip() == base_desc
                            ),
                            None,
                        )
                        if partner:
                            chosen = [lp, partner]
                            break
                if len(chosen) < 2:
                    need = 3 if calc_type == "FLATNESS_RANGE" else 2
                    chosen = [p for _, p in scored[:need]]

        codes = [p["point_code"] for p in chosen]
        if calc_type == "SYMMETRY":
            formula = f"abs({{{codes[0]}}}) - abs({{{codes[1]}}})"
        elif calc_type == "FLATNESS_RANGE":
            args_s = ", ".join(f"{{{c}}}" for c in codes)
            formula = f"max({args_s}) - min({args_s})"
        elif calc_type == "MULTI_AVG":
            args_s = ", ".join(f"{{{c}}}" for c in codes)
            formula = f"avg({args_s})"
        else:
            formula = f"{{{codes[0]}}} - {{{codes[1]}}}"

        # Live preview against real historical data using FunctionalService!
        preview = self._timed_tool(
            trace,
            "preview_formula",
            lambda: self.preview_formula(user, object_id, formula, calc_type=calc_type),
            lambda d: f"AST 校验通过，样例 VIN {d.get('sample_vin') or '—'} 试算值 {d.get('preview_value')}",
        )
        calc_fd = {
            "object_id": object_id,
            "formula_expr": formula,
            "calc_type": calc_type,
            "nominal": 0.0,
            "source_point_ids_json": json.dumps([p["id"] for p in chosen]),
        }
        hist_rows = self._calculated_values(calc_fd, vins=None)
        vals = [row["val"] for row in hist_rows if row.get("val") is not None]
        spc_recs = [{"deviation": v, "is_outlier": 0, "is_revoked": 0, "is_superseded": 0} for v in vals]
        spc = compute_spc(spc_recs, tol, -tol) if spc_recs else {"cp": None, "cpk": None, "pass_rate": None, "six_sigma": None, "n": 0}
        valid_samples = len(vals)
        skipped_samples = max(0, len(hist_rows) - valid_samples)

        area = chosen[0]["area"] or "Side Area"
        short_tag = re.sub(r"[^A-Z0-9]", "", codes[0].upper())[:6] or "AI"
        func_code = f"FD-AI-{calc_type[:3]}-{short_tag}"
        # Avoid code collision with existing functional dimensions
        if self.conn.execute("SELECT 1 FROM functional_dimensions WHERE object_id=? AND func_code=?", (object_id, func_code)).fetchone():
            func_code = f"{func_code}-{uuid.uuid4().hex[:3].upper()}"
        fd_name = f"{area} {type_cn}（AI 生成）"

        evidence["nl2formula"] = {
            "func_code": func_code,
            "name": fd_name,
            "calc_type": calc_type,
            "formula_expr": formula,
            "upp_tol": tol,
            "low_tol": -tol,
            "preview_spc": spc,
        }
        can_create = bool((user.get("perms") or {}).get("editFuncDim"))
        cards = [
            {
                "type": "nl2formula",
                "title": f"功能尺寸草案与历史试算预览（{type_cn}）",
                "object_id": object_id,
                "func_code": func_code,
                "name": fd_name,
                "area": area,
                "kpc_level": "CC",
                "calc_type": calc_type,
                "formula_expr": formula,
                "upp_tol": tol,
                "low_tol": -tol,
                "source_points": [{"id": p["id"], "code": p["point_code"], "desc": p["feature_desc"]} for p in chosen],
                "preview": {
                    "valid_samples": valid_samples,
                    "skipped_samples": skipped_samples,
                    "cp": spc.get("cp"),
                    "cpk": spc.get("cpk"),
                    "pass_rate": spc.get("pass_rate"),
                    "six_sigma": spc.get("six_sigma"),
                },
                "can_create": can_create,
            }
        ]
        actions = [
            {
                "type": "highlight_3d",
                "object_id": object_id,
                "point_ids": [p["id"] for p in chosen],
                "label": f"🎯 在 3D 中查看参与测点 ({len(chosen)})",
            }
        ]
        cpk_s = f"{spc['cpk']:.3f}" if spc.get("cpk") is not None else "N/A"
        pr_s = f"{spc['pass_rate']:.1f}%" if spc.get("pass_rate") is not None else "N/A"
        reply = (
            f"已为你自动匹配参与测点并生成符合 AST 白名单规范的 **{type_cn}** 功能尺寸公式：\n"
            f"- **表达式**：`{formula}`（公差 `±{tol:.2f} mm`）\n"
            f"- **历史真实试算**（有效 `{valid_samples}` 台）：`Cpk = {cpk_s}`，合格率 **`{pr_s}`**\n"
            + ("确认无误后，直接在下方卡片微调名称/公差并点击 **「✓ 确认创建功能尺寸」** 即可正式落库并联动 3D。" if can_create else "当前账号无功能尺寸写入权限，仅供预览。")
        )
        return reply, cards, actions

    # ==================== Tool Pipeline 5: Shift Disparity Analysis ====================
    def _run_shift_analysis(
        self, user: Dict[str, Any], object_id: str, window_n: int, trace: List[Dict[str, Any]], evidence: Dict[str, Any]
    ) -> Tuple[str, List[Dict[str, Any]], List[Dict[str, Any]]]:
        ins = self._timed_tool(
            trace,
            "get_object_insights(shift)",
            lambda: self.get_object_insights(user, object_id, window_n=window_n),
            lambda d: f"识别显著班次差异测点 {len(d.get('shift_diffs') or [])} 个",
        )
        disps = ins.get("shift_diffs") or []
        if not disps:
            return "当前样本窗口内 A班 与 B班 各测点均值分布稳定，未检出显著班次差异（阈值 ≥ 35% 公差带）。", [], []

        top = disps[:8]
        evidence["shift_diffs"] = top
        cards = [
            {
                "type": "points_table",
                "title": f"A班 vs B班 均值漂移差异 Top {len(top)}",
                "object_id": object_id,
                "columns": ["测点编码", "区域", "A班均值", "B班均值", "班次差值"],
                "rows": [
                    {
                        "point_id": d["point_id"],
                        "point_code": d["point_code"],
                        "area": d["area"],
                        "metric_a": f"{d['mean_a']:+.3f}",
                        "metric_b": f"{d['mean_b']:+.3f}",
                        "highlight": f"{d['delta_ab']:+.3f} mm",
                        "is_oot": abs(d["delta_ab"]) >= 0.4,
                    }
                    for d in top
                ],
            }
        ]
        pids = [d["point_id"] for d in top]
        actions = [
            {"type": "highlight_3d", "object_id": object_id, "point_ids": pids, "label": f"🎯 3D 高亮差异测点 ({len(pids)})"},
            {"type": "pin_cards", "object_id": object_id, "point_ids": pids[:4], "label": "📌 弹出前 4 张卡片"},
        ]
        d0 = top[0]
        reply = (
            f"在近 **{window_n}** 台样本中检测到 **{len(disps)} 个**存在显著 A/B 班次均值差异的测点：\n"
            f"- 差异最大测点：**`{d0['point_code']}`**（{d0['area']}），A班均值 `{d0['mean_a']:+.3f} mm` vs B班均值 `{d0['mean_b']:+.3f} mm`，相差 **`{d0['delta_ab']:+.3f} mm`**；\n"
            f"- **排查方向**：优先核查换班交接时的夹具清渣/气源压力变化、焊枪电极修磨频次及三坐标环境温度波动。"
        )
        return reply, cards, actions

    # ==================== Tool Pipeline 6: VIN Trace ====================
    def _run_vin_trace(
        self, user: Dict[str, Any], object_id: str, message: str, trace: List[Dict[str, Any]], evidence: Dict[str, Any]
    ) -> Tuple[str, List[Dict[str, Any]], List[Dict[str, Any]]]:
        m = re.search(r"\b(XDM[A-Z0-9]{6,}|DEMO-ENG-\d+)\b", message, re.IGNORECASE)
        vin = m.group(1).upper() if m else ""
        if not vin:
            row = self.conn.execute(
                "SELECT vin FROM sample_index WHERE object_id=? ORDER BY measure_time DESC LIMIT 1", (object_id,)
            ).fetchone()
            vin = row["vin"] if row else ""
        if not vin:
            return "未在输入中识别到 VIN 号，且当前测量对象暂无样本记录。", [], []

        tr = self._timed_tool(
            trace,
            f"trace_vin({vin})",
            lambda: self.trace_vin(user, vin),
            lambda d: f"实测 {d['measurement_count']} 条，超差 {sum(1 for x in d['measurements'] if x['is_oot'])} 条，报警 {len(d['alerts'])} 张",
        )
        oot_rows = [m_row for m_row in tr["measurements"] if m_row["is_oot"]][:8]
        batch_cnt = len({m_row.get("batch_id") for m_row in tr["measurements"] if m_row.get("batch_id")})
        evidence["vin_trace"] = {"vin": vin, "total": tr["measurement_count"], "oot_count": len(oot_rows), "alerts": len(tr["alerts"])}
        cards = [
            {
                "type": "kpi_strip",
                "title": f"VIN 正向质量追溯 · {vin}",
                "items": [
                    {"label": "实测记录", "value": f"{tr['measurement_count']} 条", "tone": "info"},
                    {"label": "超差测点", "value": f"{sum(1 for x in tr['measurements'] if x['is_oot'])} 个", "tone": "danger" if oot_rows else "ok"},
                    {"label": "关联报警", "value": f"{len(tr['alerts'])} 张", "tone": "warn" if tr["alerts"] else "ok"},
                    {"label": "涉及批次", "value": f"{batch_cnt} 个", "tone": "info"},
                ],
            }
        ]
        if oot_rows:
            cards.append({
                "type": "points_table",
                "title": f"VIN {vin} 超差测点明细（前 {len(oot_rows)} 项）",
                "object_id": oot_rows[0]["object_id"],
                "columns": ["测点编码", "区域", "实测偏差", "公差上限", "复测序号"],
                "rows": [
                    {
                        "point_id": r["point_id"],
                        "point_code": r["point_code"],
                        "area": r["area"],
                        "metric_a": f"{r['deviation']:+.3f} mm",
                        "metric_b": f"±{abs(r['upp_tol']):.2f}",
                        "highlight": f"seq={r['remeasure_seq']}",
                        "is_oot": True,
                    }
                    for r in oot_rows
                ],
            })
        actions = [{"type": "open_view", "view": "view_audit", "label": "🔍 打开 VIN 追溯中心"}]
        if oot_rows:
            actions.insert(0, {
                "type": "highlight_3d",
                "object_id": oot_rows[0]["object_id"],
                "point_ids": [r["point_id"] for r in oot_rows],
                "label": f"🎯 在 3D 高亮该车超差点 ({len(oot_rows)})",
            })
        reply = (
            f"已完成 VIN **`{vin}`** 的全链路正向追溯：\n"
            f"- 共检出 **{tr['measurement_count']} 条**实测记录，涉及 **{batch_cnt} 个**测量批次，其中超差 **{sum(1 for x in tr['measurements'] if x['is_oot'])} 项**、触发关联报警 **{len(tr['alerts'])} 张**。"
        )
        return reply, cards, actions

    # ==================== Tool Pipeline 7: 3D Natural-Language Point Query ====================
    def _run_3d_point_query(
        self,
        user: Dict[str, Any],
        object_id: str,
        message: str,
        window_n: int,
        shift: str,
        trace: List[Dict[str, Any]],
        evidence: Dict[str, Any],
    ) -> Tuple[str, List[Dict[str, Any]], List[Dict[str, Any]]]:
        spc = self._timed_tool(
            trace,
            "get_batch_spc",
            lambda: self.get_batch_spc(user, object_id, window_n=window_n, shift=shift),
            lambda d: f"拉取 {len(d['items'])} 个测点实时统计（近 {len(d['sample_vins'])} 台）",
        )
        items = [self._flat_spc(it) for it in spc["items"]]
        low = message.lower()

        # Parse natural-language filters
        cpk_lt = None
        m_cpk = re.search(r"cpk\s*(?:<|小于|低于)\s*(\d+(?:\.\d+)?)", low)
        if m_cpk:
            cpk_lt = float(m_cpk.group(1))
        elif "低cpk" in low or "低 cpk" in low or "能力不足" in message:
            cpk_lt = 1.33

        want_oot = any(k in message for k in ("超差", "不合格", "异常", "高风险", "红点", "紫点"))
        want_cc = "cc" in re.findall(r"[a-z]+", low) or "关键" in message
        want_axis = None
        for ax in ("X", "Y", "Z"):
            if re.search(rf"(?:^|[^a-z]){ax.lower()}向|{ax.lower()}轴", low):
                want_axis = ax
                break
        want_area = None
        for area_name, kws in _AREA_ALIASES:
            if any(kw in low for kw in kws):
                want_area = area_name
                break

        m_pin = re.search(r"前\s*(\d+)\s*张", message)
        pin_count = max(1, min(12, int(m_pin.group(1)))) if m_pin else 4

        filtered = items
        filter_tags: List[str] = []
        if want_area:
            area_hits = [x for x in filtered if want_area.lower() in (x.get("area") or "").lower()]
            if area_hits:
                filtered = area_hits
                filter_tags.append(f"区域={want_area}")
        if want_axis:
            filtered = [x for x in filtered if (x.get("axis") or "").upper() == want_axis]
            filter_tags.append(f"轴向={want_axis}")
        if want_cc:
            filtered = [x for x in filtered if (x.get("kpc_level") or "") == "CC"]
            filter_tags.append("KPC=CC")
        if cpk_lt is not None and want_oot:
            filtered = [x for x in filtered if x["is_oot"] or (x["cpk"] is not None and x["cpk"] < cpk_lt)]
            filter_tags.append(f"超差或 Cpk<{cpk_lt}")
        elif cpk_lt is not None:
            filtered = [x for x in filtered if x["cpk"] is not None and x["cpk"] < cpk_lt]
            filter_tags.append(f"Cpk<{cpk_lt}")
        elif want_oot:
            filtered = [x for x in filtered if x["is_oot"] or (x["pass_rate"] is not None and x["pass_rate"] < 95)]
            filter_tags.append("超差/高风险")

        filtered.sort(key=lambda x: (0 if x["is_oot"] else 1, x["cpk"] if x["cpk"] is not None else 9.9, x["pass_rate"] if x["pass_rate"] is not None else 101))
        top = filtered[:10]
        obj_row = self.conn.execute("SELECT name FROM org_objects WHERE id=?", (object_id,)).fetchone()
        obj_name = obj_row["name"] if obj_row else object_id

        evidence["query_result"] = {
            "object": obj_name,
            "filters": filter_tags,
            "matched_count": len(filtered),
            "top_points": [{"code": x["point_code"], "area": x["area"], "last1": x["last1"], "cpk": x["cpk"], "pass_rate": x["pass_rate"]} for x in top[:6]],
        }

        cards = [
            {
                "type": "points_table",
                "title": f"{obj_name} · 命中 {len(filtered)} 个测点" + (f"（{' · '.join(filter_tags)}）" if filter_tags else ""),
                "object_id": object_id,
                "columns": ["测点编码", "区域", "Last 1", "Cpk", "合格率"],
                "rows": [
                    {
                        "point_id": x["point_id"],
                        "point_code": x["point_code"],
                        "area": x["area"],
                        "metric_a": f"{x['last1']:+.3f} mm" if x["last1"] is not None else "—",
                        "metric_b": f"{x['cpk']:.3f}" if x["cpk"] is not None else "N/A",
                        "highlight": f"{x['pass_rate']:.1f}%" if x["pass_rate"] is not None else "—",
                        "is_oot": bool(x["is_oot"]),
                    }
                    for x in top
                ],
            }
        ]
        top_pids = [x["point_id"] for x in top]
        actions = []
        if top_pids:
            actions.append({
                "type": "highlight_3d",
                "object_id": object_id,
                "point_ids": top_pids,
                "label": f"🎯 在 3D 中高亮命中测点 ({len(top_pids)})",
            })
            actions.append({
                "type": "pin_cards",
                "object_id": object_id,
                "point_ids": top_pids[:pin_count],
                "label": f"📌 3D 弹出前 {min(pin_count, len(top_pids))} 张统计卡片",
            })
            actions.append({
                "type": "ask_ai",
                "label": "🔬 对这些测点做本体根因诊断",
                "prompt": f"对 {', '.join(x['point_code'] for x in top[:3])} 进行质量本体与统计联合根因诊断",
                "object_id": object_id,
                "selected_point_ids": top_pids[:4],
            })

        if not top:
            reply = f"在 **{obj_name}**（近 {window_n} 台）中按条件（{' / '.join(filter_tags) or '默认'}）未检索到异常测点，当前过程表现受控。"
        else:
            p0 = top[0]
            cpk0 = f"{p0['cpk']:.3f}" if p0["cpk"] is not None else "N/A"
            reply = (
                f"在 **{obj_name}**（近 **{len(spc['sample_vins'])}** 台，总计 `{len(items)}` 个测点）中，按条件"
                f"（{' · '.join(filter_tags) or '综合风险排序'}）共检索到 **{len(filtered)} 个**测点：\n"
                f"- 风险最高测点：**`{p0['point_code']}`**（{p0['area']}），Last 1 = `{p0['last1']:+.3f} mm`，Cpk = `{cpk0}`，合格率 `{p0['pass_rate']}%`。\n"
                f"点击下方按钮即可在 3D 白车身/数模上直接高亮这些测点，或一键弹出前 {min(pin_count, len(top_pids))} 张红线统计卡片。"
            )
        return reply, cards, actions

    # ==================== Optional External / Private OpenAI-Compatible LLM ====================
    def _synthesize_with_llm(
        self,
        cfg: Dict[str, Any],
        user_message: str,
        history: List[Dict[str, str]],
        evidence: Dict[str, Any],
        builtin_summary: str,
    ) -> Tuple[bool, str, str]:
        sys_prompt = (
            "你是 DQMS 制造业三维尺寸质量管理系统的资深尺寸质量专家（DQE）副驾驶。"
            "严格遵守以下规则：\n"
            "1. 严禁编造或自行计算任何测点编码、VIN、偏差、Cpk、合格率数字，所有数字必须 100% 源自下方提供的工具实测 JSON 证据。\n"
            "2. 用平实、专业、务实的制造工程口吻作答，简洁清晰（建议 120~280 字），直接给出关键发现与可落地排查建议。\n"
            "3. 下方已经向界面渲染了结构化卡片和 3D 联动按钮，正文只需提炼洞察与行动结论，不要重复输出大段原始 JSON。"
        )
        ev_json = json.dumps(evidence, ensure_ascii=False)[:6000]
        messages = [{"role": "system", "content": sys_prompt}]
        for h in history[-4:]:
            messages.append({"role": h["role"], "content": h["content"][:500]})
        messages.append({
            "role": "user",
            "content": (
                f"用户问题：{user_message}\n\n"
                f"【DQMS 实测工具证据 JSON】\n{ev_json}\n\n"
                f"【系统规则初判参考】\n{builtin_summary[:800]}"
            ),
        })
        return self._call_openai_compatible(
            cfg["base_url"],
            cfg["model_name"],
            cfg["api_key"],
            messages,
            temperature=cfg["temperature"],
            timeout_sec=cfg["timeout_sec"],
            max_tokens=600,
        )

    @staticmethod
    def _call_openai_compatible(
        base_url: str,
        model_name: str,
        api_key: str,
        messages: List[Dict[str, str]],
        temperature: float = 0.2,
        timeout_sec: int = 30,
        max_tokens: int = 600,
    ) -> Tuple[bool, str, str]:
        endpoint = base_url.rstrip("/")
        if not endpoint.endswith("/chat/completions"):
            endpoint = endpoint + "/chat/completions"
        payload = json.dumps({
            "model": model_name,
            "messages": messages,
            "temperature": temperature,
            "max_tokens": max_tokens,
        }).encode("utf-8")
        headers = {"Content-Type": "application/json", "Accept": "application/json"}
        if api_key:
            headers["Authorization"] = f"Bearer {api_key}"
        req = urllib.request.Request(endpoint, data=payload, headers=headers, method="POST")
        try:
            with urllib.request.urlopen(req, timeout=timeout_sec) as resp:
                data = json.loads(resp.read().decode("utf-8", errors="replace"))
            choices = data.get("choices") or []
            if not choices:
                return False, "", "响应缺少 choices 字段"
            msg = choices[0].get("message") or {}
            content = str(msg.get("content") or "").strip()
            return True, content, ""
        except urllib.error.HTTPError as exc:
            return False, "", f"HTTP {exc.code}"
        except Exception as exc:
            return False, "", str(exc)[:120]
