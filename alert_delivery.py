"""Transactional notification outbox. Only an operator-configured endpoint is eligible."""

import hashlib
import http.client
import json
import os
import time
import sqlite3
from contextlib import closing
from datetime import datetime
from urllib.parse import urlsplit
from db import get_connection

DELAYS = (10, 60, 300)


CHANNELS = {"webhook": "Webhook", "feishu": "飞书", "wecom": "企业微信"}


def message_format():
    return os.environ.get("VDQS_WEBHOOK_FORMAT", "webhook").strip().lower()


def endpoint():
    if message_format() not in CHANNELS:
        return ""
    value = os.environ.get("VDQS_WEBHOOK_URL", "").strip()
    try:
        p = urlsplit(value)
        if (
            p.hostname
            and not p.username
            and not p.password
            and not p.fragment
            and (p.scheme == "https" or (p.scheme == "http" and p.hostname in ("localhost", "127.0.0.1", "::1")))
        ):
            if p.port != 0:
                return value
    except ValueError:
        pass
    return ""


def fingerprint(url):
    fmt = message_format()
    key = url if fmt == "webhook" else fmt + "\n" + url
    return hashlib.sha256(key.encode()).hexdigest()


def settings(conn):
    conf = dict(conn.execute("SELECT * FROM monitoring WHERE id=1").fetchone())
    conf["drift_enabled"] = bool(conf["drift_enabled"])
    conf["channel"] = CHANNELS.get(message_format(), "格式无效")
    conf["configured"] = bool(endpoint())
    conf["enabled"] = bool(conf["enabled"] and conf["configured"] and conf["destination"] == fingerprint(endpoint()))
    conf.pop("destination")
    return conf


def message(event):
    fmt = message_format()
    if fmt == "webhook":
        return dict(event)
    text = (f"【尺寸报警 · {event['severity']}】{event['feature']} ×{event['repeat_count']}\n"
            f"{event['rule_desc']}\nVIN {event['vin']} · 批次 {event['batch_id']}\n"
            f"工单 {event['id']}")
    if fmt == "feishu":
        return {"msg_type": "text", "content": {"text": text}}
    return {"msgtype": "text", "text": {"content": text}}


def enqueue(conn, alert_id):
    cfg = settings(conn)
    if not cfg["enabled"]:
        return
    event = conn.execute(
        """SELECT id,object_id,feature,vin,severity,rule_type,rule_desc,updated_at,repeat_count,batch_id
        FROM dimension_alerts WHERE id=?""",
        (alert_id,),
    ).fetchone()
    conn.execute(
        """INSERT INTO webhook_deliveries(alert_id,channel,target_url,status,updated_at,payload,destination)
        VALUES(?,?,'服务端配置','PENDING',?,?,?)""",
        (alert_id, cfg["channel"], event["updated_at"], json.dumps(message(event), ensure_ascii=False),
         fingerprint(endpoint())),
    )


def send(url, payload, delivery_id, timeout=4):
    p = urlsplit(url)
    cls = http.client.HTTPSConnection if p.scheme == "https" else http.client.HTTPConnection
    with closing(cls(p.hostname, p.port, timeout=timeout)) as client:
        path = (p.path or "/") + ("?" + p.query if p.query else "")
        client.request(
            "POST",
            path,
            payload.encode(),
            {"Content-Type": "application/json", "Idempotency-Key": f"vdqs-{delivery_id}"},
        )
        res = client.getresponse()
        msg = f"HTTP {res.status}"
        if not 200 <= res.status < 300:
            return False, msg
        raw = res.read(8193)
        if len(raw) > 8192:
            return False, msg + " 回执过大"
        if raw.strip():
            try:
                result = json.loads(raw)
            except (ValueError, UnicodeError):
                return False, msg + " 非 JSON 回执"
            if not isinstance(result, dict):
                return False, msg + " 回执格式错误"
            codes = [result[k] for k in ("code", "errcode", "StatusCode") if k in result]
            if (
                any(str(code) != "0" for code in codes)
                or result.get("ok", True) is not True
                or result.get("success", True) is not True
            ):
                return False, msg + " 业务拒收"
            if not codes and not (result.get("ok") is True or result.get("success") is True):
                return False, msg + " 无成功标识"
        return True, msg


def process_one(path, now=None, timeout=4):
    """Claim briefly, release the SQLite writer before HTTP, then commit only our receipt."""
    now = time.time() if now is None else now
    with closing(get_connection(path)) as c:
        with c:
            c.execute("BEGIN IMMEDIATE")
            url = endpoint()
            if not settings(c)["enabled"]:
                return False
            row = c.execute(
                """SELECT * FROM webhook_deliveries WHERE status='PENDING' AND destination=?
                     AND due_at<=? ORDER BY due_at,id LIMIT 1""",
                (fingerprint(url), now),
            ).fetchone()
            if not row:
                return False
            token = os.urandom(12).hex()
            c.execute("UPDATE webhook_deliveries SET due_at=?,lease=? WHERE id=?", (now + 60, token, row["id"]))
        try:
            ok, msg = send(url, row["payload"], row["id"], timeout)
        except (OSError, http.client.HTTPException, ValueError, RecursionError) as exc:
            ok, msg = False, type(exc).__name__
        n = row["attempts"] + 1
        status = "DELIVERED" if ok else "PUSH_FAILED" if n > len(DELAYS) else "PENDING"
        due = now + DELAYS[n - 1] if status == "PENDING" else 0
        stamp = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
        with c:
            saved = c.execute(
                """UPDATE webhook_deliveries SET attempts=?,status=?,last_error=?,updated_at=?,
                due_at=?,lease='' WHERE id=? AND lease=?""",
                (n, status, "" if ok else msg, stamp, due, row["id"], token),
            )
            if saved.rowcount:
                c.execute("INSERT INTO delivery_receipts VALUES(?,?,?,?)", (row["id"], stamp, status, msg))
        return True


def run(path, stop):
    while not stop.is_set():
        try:
            if endpoint() and process_one(path):
                continue
        except sqlite3.Error:
            pass
        stop.wait(1)
