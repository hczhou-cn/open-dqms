#!/usr/bin/env python3
"""VDQS Zero-Dependency Full-Stack HTTP Server (Python stdlib + SQLite + Static Web UI)."""

from __future__ import annotations

import argparse
import gzip
import base64
import json
import mimetypes
import os
import sys
import time
import sqlite3
import ssl
import secrets
import threading
from http.cookies import SimpleCookie
from contextlib import closing
from tempfile import TemporaryDirectory
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any, Dict, Optional
from urllib.parse import parse_qs, unquote, urlparse

APP_DIR = Path(__file__).resolve().parent
DEFAULT_PORT = 8003
if str(APP_DIR) not in sys.path:
    sys.path.insert(0, str(APP_DIR))

from cmm_parsers import ensure_sample_files
from database_tool import _open_readonly
from db import get_connection, init_db
from service import AppError, VDQSService
from model_geometry import MAX_BYTES, MAX_FACES


import alert_delivery
from analysis_cache import AnalysisCache

class VDQSHTTPServer(ThreadingHTTPServer):
    allow_reuse_address = True
    # Accept a 110-client burst without spawning unbounded request threads.
    request_queue_size = 256

    def __init__(self, server_address, handler_class, db_path: Path, static_dir: Path, sample_dir: Path, demo=False):
        self.db_path = db_path
        self.analysis_cache = AnalysisCache()
        self.workers = threading.BoundedSemaphore(128)
        self.sessions = {}
        self.session_lock = threading.Lock()
        self.demo = demo
        with closing(init_db(db_path, seed=demo)) as conn:
            VDQSService(conn)
        self.static_dir = static_dir
        self.sample_dir = sample_dir
        ensure_sample_files(sample_dir)
        super().__init__(server_address, handler_class)
        self.delivery_stop = threading.Event()
        self.delivery_worker = None
        if not demo and alert_delivery.endpoint():
            self.delivery_worker = threading.Thread(
                target=alert_delivery.run, args=(db_path, self.delivery_stop), daemon=True
            )
            self.delivery_worker.start()

    def process_request(self, request, client_address):
        if not self.workers.acquire(timeout=1):
            self.shutdown_request(request)
            return
        try:
            super().process_request(request, client_address)
        except BaseException:
            self.workers.release()
            raise

    def process_request_thread(self, request, client_address):
        try:
            super().process_request_thread(request, client_address)
        finally:
            self.workers.release()

    def server_close(self):
        if hasattr(self, "delivery_stop"):
            self.delivery_stop.set()
            if self.delivery_worker:
                self.delivery_worker.join(timeout=5)
        super().server_close()


class VDQSRequestHandler(BaseHTTPRequestHandler):
    server: VDQSHTTPServer

    timeout = 60

    def log_message(self, format: str, *args: Any) -> None:
        if getattr(self.server, "quiet", False):
            return
        super().log_message(format, *args)

    @staticmethod
    def _json_bytes(data):
        return json.dumps(data, ensure_ascii=False, allow_nan=False, separators=(",", ":")).encode("utf-8")

    def end_headers(self):
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("X-Frame-Options", "DENY")
        self.send_header("Referrer-Policy", "same-origin")
        super().end_headers()

    def _send_json(self, data: Any, status: int = 200) -> None:
        self._send_json_bytes(self._json_bytes(data), status)

    def _bulk_read(self, svc, user, oid, path, qs, load):
        # Only object-wide, non-personalized GET results reach this method. Check the
        # current user's permission in _api and object access in this snapshot, even on hits.
        svc.check_object_scope(user, oid)
        key = (svc._revision(), oid, path, tuple(sorted(qs.items())), user["role_id"])
        svc.analysis_cache = self.server.analysis_cache
        raw = svc.analysis_cache.get(key, lambda: self._json_bytes(load()))
        self._send_json_bytes(raw)

    def _send_json_bytes(self, raw: bytes, status: int = 200) -> None:
        compress = (
            len(raw) >= 4096
            and self.command == "GET"
            and "gzip" in {entry.strip().lower() for entry in self.headers.get("Accept-Encoding", "").split(",")}
        )
        if compress:
            raw = gzip.compress(raw, compresslevel=2)
        conn = getattr(self, "request_db", None)
        if conn and status < 400 and conn.in_transaction:
            conn.commit()
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(raw)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("Vary", "Accept-Encoding")
        if compress:
            self.send_header("Content-Encoding", "gzip")
        if getattr(self, "session_cookie", None):
            self.send_header("Set-Cookie", self.session_cookie)
        self.end_headers()
        try:
            self.wfile.write(raw)
        except (BrokenPipeError, ConnectionResetError):
            return

    def _send_text_download(self, filename: str, content: str) -> None:
        safe_name = "".join(ch if ch.isalnum() or ch in "._- ()" else "_" for ch in Path(filename).name) or "download.txt"
        raw = content.encode("utf-8")
        self.send_response(200)
        self.send_header("Content-Type", "text/plain; charset=utf-8")
        self.send_header("Content-Disposition", f'attachment; filename="{safe_name}"')
        self.send_header("Content-Length", str(len(raw)))
        if getattr(self, "session_cookie", None):
            self.send_header("Set-Cookie", self.session_cookie)
        self.end_headers()
        self.wfile.write(raw)

    def _read_json(self) -> Dict[str, Any]:
        length = int(self.headers.get("Content-Length", "0") or "0")
        if length <= 0:
            return {}
        if length > 280 * 1024 * 1024:
            raise AppError(413, "请求过大")
        raw = self.rfile.read(length)
        try:
            data = json.loads(raw.decode("utf-8"))
            if not isinstance(data, dict):
                raise ValueError("需要 JSON 对象")
            return data
        except Exception as exc:
            raise AppError(400, f"请求 JSON 解析失败: {exc}")

    def _cookie_name(self):
        return f"vdqs_session_{self.server.server_port}"

    def _token(self):
        cookie = SimpleCookie(self.headers.get("Cookie", ""))
        cname = self._cookie_name()
        if cname in cookie:
            return cookie[cname].value
        return cookie["vdqs_session"].value if "vdqs_session" in cookie else ""

    def _session(self, user=None):
        token = self._token()
        now = time.monotonic()
        with self.server.session_lock:
            sessions = self.server.sessions
            sessions.pop(token, None)
            for key in [k for k, v in sessions.items() if v[1] <= now]:
                sessions.pop(key, None)
            token = secrets.token_urlsafe(32) if user else ""
            if user:
                sessions[token] = (user["username"], now + 28800)
        cname = self._cookie_name()
        self.session_cookie = (
            f"{cname}={token}; Path=/; HttpOnly; SameSite=Strict; Max-Age={28800 if user else 0}"
        )

        if (
            isinstance(self.connection, ssl.SSLSocket)
            or self.headers.get("X-Forwarded-Proto", "").split(",", 1)[0].strip().lower() == "https"
        ):
            self.session_cookie += "; Secure"

    def _current_user(self, svc):
        with self.server.session_lock:
            session = self.server.sessions.get(self._token())
        if not session or session[1] <= time.monotonic():
            raise AppError(401, "请重新登录")
        return svc.get_user_by_identity(username=session[0])

    def _serve_static(self, rel_path: str) -> None:
        clean = rel_path.lstrip("/") or "index.html"
        target = (self.server.static_dir / clean).resolve()
        if self.server.static_dir.resolve() not in target.parents or not target.is_file():
            self.send_error(HTTPStatus.NOT_FOUND, "Static file not found")
            return
        ctype, _ = mimetypes.guess_type(str(target))
        data = target.read_bytes()
        self.send_response(200)
        self.send_header("Content-Type", (ctype or "application/octet-stream") + ("; charset=utf-8" if (ctype or "").startswith(("text/", "application/javascript")) else ""))
        self.send_header("Cache-Control", "no-store, must-revalidate")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def _dispatch(self, method: str) -> None:
        parsed = urlparse(self.path)
        path = unquote(parsed.path)
        qs = {k: v[0] for k, v in parse_qs(parsed.query).items()}

        if not path.startswith("/api/"):
            if method != "GET":
                self.send_error(HTTPStatus.METHOD_NOT_ALLOWED)
                return
            self._serve_static("index.html" if path in ("", "/") else path)
            return

        try:
            if method != "GET":
                origin = self.headers.get("Origin")
                if origin and urlparse(origin).netloc != self.headers.get("Host"):
                    raise AppError(403, "请求来源不匹配")
            if method == "GET" and path == "/api/v1/ready":
                try:
                    with closing(_open_readonly(self.server.db_path)) as db:
                        db.execute("SELECT id FROM users LIMIT 1").fetchone()
                except (OSError, sqlite3.Error):
                    return self._send_json({"status": "unavailable"}, 503)
                return self._send_json({"status": "ready"})
            if method == "GET" and path == "/api/v1/health":
                return self._send_json({"status": "ok", "stack": "python-sqlite", "demo": self.server.demo})
            if method == "POST" and path == "/api/v1/auth/logout":
                self._session()
                return self._send_json({"ok": True})
            with closing(get_connection(self.server.db_path)) as conn:
                svc = VDQSService(conn, initialize=False)
                if method == "POST" and path == "/api/v1/auth/login":
                    body = self._read_json()
                    user = svc.authenticate(body.get("username", ""), body.get("password", ""), self.server.demo)
                    self._session(user)
                    return self._send_json({"user": user})
                # Read binary lightweight 3D models before acquiring the SQLite write lock.
                # Keep /models/glb strict for backward compatibility; /models/upload accepts .3dxml/.glb/.stl/.obj.
                upload = _match(path, r"^/api/v1/objects/([^/]+)/models/(glb|upload)$")
                if method == "POST" and upload:
                    user = self._current_user(svc)
                    svc.check_perm(user, "editMasterData", "上传轻量化 3D 数模")
                    svc.check_object_scope(user, upload[0])
                    is_glb_only = upload[1] == "glb"
                    length = int(self.headers.get("Content-Length", 0))
                    if not 0 < length <= MAX_BYTES:
                        raise AppError(413, "请选择不超过 200 MiB 的轻量化数模文件")
                    ctype = self.headers.get_content_type()
                    if is_glb_only and ctype != "model/gltf-binary":
                        raise AppError(415, "需要二进制 GLB 文件")
                    if not is_glb_only and ctype not in ("application/octet-stream", "model/gltf-binary", "application/zip"):
                        raise AppError(415, "需要二进制轻量化数模文件 (.3dxml/.glb/.stl/.obj)")
                    raw = self.rfile.read(length)
                    if len(raw) != length:
                        raise AppError(422, "数模文件上传不完整")
                    raw_name = unquote(self.headers.get("X-File-Name", "model.glb")).replace("\\", "/")
                    fname = Path(raw_name).name.strip() or "model.glb"
                    default_scale = 1000.0 if fname.lower().endswith(".glb") else 1.0
                    conn.execute("BEGIN IMMEDIATE")
                    self.request_db = conn
                    model = svc.upload_cad_model(
                        self._current_user(svc), upload[0], unquote(self.headers.get("X-Model-Version", "")),
                        fname, raw,
                        float(self.headers.get("X-Unit-Scale", default_scale)),
                    )
                    return self._send_json(model, 201)
                if method == "POST" and path == "/api/v1/uploads/measurements":
                    # A slow client must not hold the SQLite writer while sending a file.
                    svc.check_perm(self._current_user(svc), "upload", "上传测量文件")
                    body = self._read_json()
                    conn.execute("BEGIN IMMEDIATE")
                    self.request_db = conn
                    res = svc.upload_measurements(
                        self._current_user(svc), body.get("object_id", ""), body.get("file_name", "upload.txt"),
                        body.get("content", ""), body.get("interface_type", "AUTO"),
                    )
                    return self._send_json(res, 201)
                if method == "POST" and path == "/api/v1/ai/chat":
                    # Run grounded tool reads & optional outbound LLM call outside SQLite write lock.
                    user = self._current_user(svc)
                    body = self._read_json()
                    res = svc.ai_chat(user, body)
                    return self._send_json(res, 200)
                # Snapshot reads. Each mutation begins before authorization and commits before success.
                read_only = method == "GET" or (
                    method == "POST" and path in ("/api/v1/alert-rules", "/api/v1/ai/settings/test")
                )
                conn.execute("BEGIN" if read_only else "BEGIN IMMEDIATE")
                self.request_db = conn
                user = self._current_user(svc)
                if path == "/api/v1/auth/me" and method == "GET":
                    return self._send_json({"user": user, "glb": {"bytes": MAX_BYTES, "faces": MAX_FACES}})
                self._api(method, path, qs, svc, user)
        except AppError as exc:
            self._send_json({"error": exc.message, "detail": exc.detail}, exc.status_code)
        except sqlite3.OperationalError as exc:
            if getattr(exc, "sqlite_errorcode", None) in (5, 6) or "locked" in str(exc).lower():
                self._send_json({"error": "数据库繁忙，本次操作未完成，请核对后重试"}, 503)
            else:
                self.log_error("VDQS database error: %s", path)
                self._send_json({"error": "数据库处理失败"}, 500)
        except sqlite3.IntegrityError:
            self._send_json({"error": "记录冲突，请刷新后核对"}, 409)
        except (ValueError, TypeError, KeyError, OverflowError):
            self._send_json({"error": "请求参数或数据格式无效"}, 422)
        except Exception:
            self.log_error("VDQS request failed: %s", path)
            self._send_json({"error": "内部处理失败"}, 500)

    def _api(self, method, path, qs, svc, user):
        scope = {k: qs[k] for k in ("start_time", "end_time", "last1_vin", "device_code", "remeasure_seq") if qs.get(k)}
        if path.startswith("/api/v1/rbac/"):
            svc.check_perm(user, "manageRbac", "用户与角色管理")
        if path.startswith("/api/v1/analytics/"):
            svc.check_perm(user, "viewAnalytics", "尺寸分析")
        if path.endswith(
            ("/scene-state", "/scene-frame", "/card-details", "/bookmarks")
        ) or path.startswith("/api/v1/bookmarks/"):
            svc.check_perm(user, "view3d", "三维展示")
        if path.endswith("/samples") and not any(user["perms"].get(k) for k in ("view3d", "viewAnalytics", "editFuncDim")):
            raise AppError(403, "无权读取样本范围")
        if path.startswith("/api/v1/uploads/") and method == "GET":
            if not any(user["perms"].get(k) for k in ("upload", "resolveQuarantine", "rollbackBatch")):
                raise AppError(403, "无权查看上传批次")
        if method == "GET" and (
            path.endswith("/points")
            or path in ("/api/v1/functional-dims", "/api/v1/search", "/api/v1/alerts/dashboard")
            or path.startswith("/api/v1/trace/")
        ):
            if not any(
                user["perms"].get(k) for k in ("view3d", "viewAnalytics", "editMasterData", "ackAlert", "editFuncDim")
            ):
                raise AppError(403, "无权查看尺寸数据")
        if path.endswith("/functional-dims/preview"):
            svc.check_perm(user, "editFuncDim", "公式预览")
        reject = _match(path, r"^/api/v1/uploads/([^/]+)/reject$")
        if method == "POST" and reject:
            return self._send_json(svc.reject_batch(user, reject[0], self._read_json().get("reason", "")))
        # Measurement Interface Profiles & Samples (6 CMM interfaces)
        if method == "GET" and path == "/api/v1/measurement-interfaces":
            self._send_json({"interfaces": svc.list_measurement_interfaces()})
            return
        m_sample = _match(path, r"^/api/v1/measurement-interfaces/([^/]+)/sample$")
        if method == "GET" and m_sample:
            fname, content = svc.get_interface_sample(m_sample[0])
            if qs.get("format") == "json":
                self._send_json({"file_name": fname, "content": content})
            else:
                self._send_text_download(fname, content)
            return

        # Data Dictionary Management (6 hierarchical org types)
        if method == "GET" and path == "/api/v1/dictionary":
            self._send_json(
                svc.list_dictionary(
                    user,
                    dict_type=qs.get("dict_type"),
                    status=qs.get("status"),
                    parent_code=qs.get("parent_code"),
                    keyword=qs.get("q", ""),
                )
            )
            return
        if method == "POST" and path == "/api/v1/dictionary":
            self._send_json(svc.create_dict_item(user, self._read_json()), 201)
            return
        m_dict = _match(path, r"^/api/v1/dictionary/([^/]+)$")
        if method == "PUT" and m_dict:
            self._send_json(svc.update_dict_item(user, m_dict[0], self._read_json()))
            return
        if method == "DELETE" and m_dict:
            self._send_json(svc.delete_dict_item(user, m_dict[0]))
            return
        if method == "GET" and path == "/api/v1/ontology/links":
            self._send_json(
                svc.list_ontology_links(
                    user,
                    relation=qs.get("relation"),
                    src_type=qs.get("src_type"),
                    src_id=qs.get("src_id"),
                    dst_type=qs.get("dst_type"),
                    dst_id=qs.get("dst_id"),
                )
            )
            return
        if method == "POST" and path == "/api/v1/ontology/links":
            self._send_json(svc.create_ontology_link(user, self._read_json()), 201)
            return
        m_olink = _match(path, r"^/api/v1/ontology/links/([^/]+)$")
        if method == "DELETE" and m_olink:
            self._send_json(svc.delete_ontology_link(user, m_olink[0]))
            return
        if method == "GET" and path == "/api/v1/ontology/graph":
            self._send_json(svc.get_ontology_graph(user, domain=qs.get("domain")))
            return
        if method == "POST" and path == "/api/v1/ontology/bootstrap-standards":
            self._send_json(svc.bootstrap_quality_standards(user), 201)
            return

        # Org Objects (Project -> Measurement Object Ledger) & Lightweight CAD Models
        if method == "GET" and path == "/api/v1/org-objects/tree":
            self._send_json({"objects": svc.list_objects(user)})
            return
        if method == "POST" and path == "/api/v1/org-objects":
            self._send_json(svc.create_object(user, self._read_json(), strict_dictionary=True), 201)
            return
        m_obj = _match(path, r"^/api/v1/org-objects/([^/]+)$")
        if method == "PUT" and m_obj:
            self._send_json(svc.update_object_ledger(user, m_obj[0], self._read_json(), strict_dictionary=True))
            return
        if method == "DELETE" and m_obj:
            self._send_json(svc.delete_object(user, m_obj[0]))
            return
        m_obj_st = _match(path, r"^/api/v1/org-objects/([^/]+)/status$")
        if method == "PATCH" and m_obj_st:
            body = self._read_json()
            self._send_json(svc.set_object_status(user, m_obj_st[0], body.get("status", "")))
            return

        # Point definition file template & bulk CSV import per Measurement Object
        if method == "GET" and path == "/api/v1/points/template":
            fname, content = svc.get_point_import_template()
            if qs.get("format") == "json":
                self._send_json({"file_name": fname, "content": content})
            else:
                self._send_text_download(fname, content)
            return
        m_pts_imp = _match(path, r"^/api/v1/objects/([^/]+)/points/import$")
        if method == "POST" and m_pts_imp:
            body = self._read_json()
            res = svc.import_points_csv(
                user, m_pts_imp[0], body.get("file_name", "points.csv"), body.get("content", "")
            )
            self._send_json(res, 201)
            return

        # RBAC User Management & Role Feature Permissions Module
        if method == "GET" and path == "/api/v1/rbac/roles":
            self._send_json(svc.list_rbac_roles())
            return
        if method == "POST" and path == "/api/v1/rbac/roles":
            self._send_json(svc.create_rbac_role(user, self._read_json()), 201)
            return
        m_role = _match(path, r"^/api/v1/rbac/roles/([^/]+)$")
        if method == "PUT" and m_role:
            self._send_json(svc.update_rbac_role(user, m_role[0], self._read_json()))
            return
        if method == "DELETE" and m_role:
            self._send_json(svc.delete_rbac_role(user, m_role[0]))
            return
        if method == "GET" and path == "/api/v1/rbac/users":
            self._send_json({"users": svc.list_rbac_users(user)})
            return
        if method == "POST" and path == "/api/v1/rbac/users":
            self._send_json(svc.create_rbac_user(user, self._read_json()), 201)
            return
        m_usr = _match(path, r"^/api/v1/rbac/users/(\d+)$")
        if method == "PUT" and m_usr:
            self._send_json(svc.update_rbac_user(user, int(m_usr[0]), self._read_json()))
            return

        m_samples = _match(path, r"^/api/v1/objects/([^/]+)/samples$")
        if method == "GET" and m_samples:
            self._send_json(svc.list_object_samples(user, m_samples[0], shift=qs.get("shift", "ALL"), **scope))
            return

        m_detail = _match(path, r"^/api/v1/objects/([^/]+)/(scene-frame|card-details)$")
        if method == "GET" and m_detail:
            oid, action = m_detail
            filters = dict(scope, window_n=int(qs.get("window_n", 0)), shift=qs.get("shift", "ALL"))
            if action == "scene-frame":
                return self._send_json(
                    svc.get_playback_frame(
                        user, oid, qs.get("vin", ""), color_scale_id=qs.get("color_scale_id"), **filters
                    )
                )
            return self._send_json(svc.get_card_details(user, oid, json.loads(qs.get("ids", "[]")), **filters))

        m_scene = _match(path, r"^/api/v1/objects/([^/]+)/scene-state$")
        if method == "GET" and m_scene:
            self._bulk_read(
                svc, user, m_scene[0], path, qs, lambda: svc.get_scene_state(
                    user,
                    m_scene[0],
                    qs.get("color_scale_id"),
                    vin=qs.get("vin") or None,
                    window_n=int(qs.get("window_n", "0") or "0"),
                    shift=qs.get("shift", "ALL"),
                    sample_mode=qs.get("sample_mode", "latest_n"),
                    compact=qs.get("compact") == "1",
                    **scope,
                )
            )
            return

        # Viewpoint Bookmarks / Analysis Snapshots
        m_bms = _match(path, r"^/api/v1/objects/([^/]+)/bookmarks$")
        if method == "GET" and m_bms:
            self._send_json({"bookmarks": svc.list_bookmarks(user, m_bms[0])})
            return
        if method == "POST" and m_bms:
            body = self._read_json()
            self._send_json(svc.create_bookmark(user, m_bms[0], body.get("name", ""), body.get("state", {})), 201)
            return
        m_bm = _match(path, r"^/api/v1/bookmarks/([^/]+)$")
        if method == "DELETE" and m_bm:
            self._send_json(svc.delete_bookmark(user, m_bm[0]))
            return

        # AI Workbench & Copilot
        if path == "/api/v1/ai/overview" and method == "GET":
            return self._send_json(svc.get_ai_overview(user, qs.get("object_id")))
        if path == "/api/v1/ai/settings":
            if method == "GET":
                return self._send_json(svc.get_ai_settings(user))
            if method == "PUT":
                return self._send_json(svc.save_ai_settings(user, self._read_json()))
        if path == "/api/v1/ai/settings/test" and method == "POST":
            return self._send_json(svc.test_ai_connection(user, self._read_json()))
        m_ais = _match(path, r"^/api/v1/ai/sessions/([^/]+)$")
        if m_ais:
            if method == "GET":
                return self._send_json(svc.get_ai_session(user, m_ais[0]))
            if method == "DELETE":
                return self._send_json(svc.delete_ai_session(user, m_ais[0]))

        # Global Command Palette Search (⌘K)
        if method == "GET" and path == "/api/v1/search":
            self._send_json(svc.global_search(user, qs.get("q", ""), qs.get("object_id")))
            return

        if path == "/api/v1/alert-rules":
            oid = qs.get("object_id", "")
            if method == "GET":
                return self._send_json(svc.rule_center(user, oid))
            if method == "PUT":
                return self._send_json(svc.save_rules(user, oid, self._read_json()))
            if method == "POST":
                return self._send_json(svc.preview_rules(user, oid, self._read_json()))
        if path == "/api/v1/monitoring":
            if method == "GET":
                cfg = alert_delivery.settings(svc.conn)
                if self.server.demo:
                    cfg.update(enabled=False, configured=False)
                return self._send_json(cfg)
            if method == "PUT":
                return self._send_json(svc.save_monitoring(user, self._read_json(), demo=self.server.demo))
        stamp = _match(path, r"^/api/v1/objects/([^/]+)/export-stamp$")
        if stamp and method == "POST":
            return self._send_json(svc.export_stamp(user, stamp[0], self._read_json()))
        alignment = _match(path, r"^/api/v1/objects/([^/]+)/models/([^/]+)/alignment$")
        if alignment and method == "PUT":
            return self._send_json(svc.set_alignment(user, *alignment, self._read_json()))
        geom = _match(path, r"^/api/v1/objects/([^/]+)/models/([^/]+)/geometry$")
        if geom and method == "GET":
            svc.check_perm(user, "view3d", "三维视图")
            svc.check_object_scope(user, geom[0])
            row = svc.conn.execute(
                """SELECT g.parts FROM model_geometry g JOIN cad_models m ON m.id=g.model_id
                WHERE m.object_id=? AND m.id=? AND m.is_active=1""",
                geom,
            ).fetchone()
            if not row:
                raise AppError(404, "无可用几何，模型可能已切换")
            # Already serialized and validated on import. Avoid rebuilding millions of numbers.
            return self._send_json_bytes(b'{"parts":' + row[0].encode("utf-8") + b"}")
        m_models = _match(path, r"^/api/v1/objects/([^/]+)/models$")
        if method == "POST" and m_models:
            body = self._read_json()
            raw_b64 = body.get("content_base64")
            raw_bytes = (
                base64.b64decode(raw_b64, validate=True)
                if raw_b64
                else (body.get("content_text") or "").encode("utf-8")
            )
            if len(raw_bytes) > MAX_BYTES:
                raise AppError(413, "GLB 文件大于 200 MiB")
            res = svc.upload_cad_model(
                user,
                m_models[0],
                body.get("version", "v2.2"),
                body.get("file_name", "model.glb"),
                raw_bytes,
                float(body.get("unit_scale", 1000.0)),
            )
            self._send_json(res, 201)
            return
        m_act_m = _match(path, r"^/api/v1/objects/([^/]+)/models/([^/]+)/activate$")
        if method == "POST" and m_act_m:
            self._send_json(svc.activate_cad_model(user, m_act_m[0], m_act_m[1]))
            return

        # Measurement Points
        m_pts = _match(path, r"^/api/v1/objects/([^/]+)/points$")
        if method == "GET" and m_pts:
            self._send_json({"points": svc.list_points(user, m_pts[0])})
            return
        if method == "POST" and m_pts:
            self._send_json(svc.create_point(user, m_pts[0], self._read_json()), 201)
            return
        m_pt = _match(path, r"^/api/v1/points/([^/]+)$")
        if method == "PUT" and m_pt:
            self._send_json(svc.update_point(user, m_pt[0], self._read_json()))
            return
        m_pt_onto = _match(path, r"^/api/v1/points/([^/]+)/ontology$")
        if method == "PUT" and m_pt_onto:
            self._send_json(svc.set_point_fixtures(user, m_pt_onto[0], self._read_json()))
            return

        # Uploads & Quarantine & Outlier Toggle
        if method == "GET" and path == "/api/v1/uploads/batches":
            self._send_json(svc.list_batches(user))
            return
        m_res = _match(path, r"^/api/v1/uploads/([^/]+)/resolve$")
        if method == "POST" and m_res:
            body = self._read_json()
            self._send_json(svc.resolve_quarantine_batch(user, m_res[0], body.get("decisions", [])))
            return
        m_rb = _match(path, r"^/api/v1/uploads/([^/]+)/rollback$")
        if method == "POST" and m_rb:
            body = self._read_json()
            self._send_json(svc.rollback_batch(user, m_rb[0], body.get("reason", "")))
            return
        m_out = _match(path, r"^/api/v1/measurements/(\d+)/outlier$")
        if method == "PATCH" and m_out:
            body = self._read_json()
            self._send_json(
                svc.toggle_value_outlier(user, int(m_out[0]), bool(body.get("is_outlier")), body.get("reason", ""))
            )
            return

        # Analytics: Carpet Plot, 6-Pack, Batch SPC
        if method == "GET" and path == "/api/v1/analytics/carpet-plot":
            oid = qs.get("object_id", "obj_biw_cmm")
            self._bulk_read(
                svc, user, oid, path, qs, lambda: svc.get_carpet_plot(
                    user, oid, qs.get("color_scale_id"), qs.get("area", "ALL"),
                    qs.get("only_oot", "false").lower() == "true", int(qs.get("limit_vins", "30")),
                    qs.get("shift", "ALL"), compact=qs.get("compact") == "1",
                    kpc_level=qs.get("kpc_level", "ALL"), only_runs=qs.get("only_runs") == "true",
                    include_fd=qs.get("include_fd") != "false", **scope,
                )
            )
            return
        if method == "GET" and path == "/api/v1/analytics/six-pack":
            self._send_json(
                svc.get_six_pack(
                    user,
                    qs.get("target_type", "point"),
                    qs.get("target_id", ""),
                    window_n=int(qs.get("window_n", "0") or "0"),
                    shift=qs.get("shift", "ALL"),
                    split_idx=int(qs.get("split_idx", "0") or "0"),
                    **scope,
                )
            )
            return
        if method == "GET" and path == "/api/v1/analytics/benchmark":
            return self._send_json(svc.get_benchmark(
                user, qs.get("dimension", "vehicle"), object_id=qs.get("object_id", "ALL"),
                vehicle=qs.get("vehicle", ""), brand=qs.get("brand", ""),
                project_code=qs.get("project_code", ""), org_unit_type=qs.get("org_unit_type", ""),
                org_unit_name=qs.get("org_unit_name", ""),
                window_n=int(qs.get("window_n", 30)), shift=qs.get("shift", "ALL"), **scope
            ))
        if method == "GET" and path == "/api/v1/analytics/cockpit":
            return self._send_json(svc.get_cockpit(
                user, qs.get("object_id", "ALL"), vehicle=qs.get("vehicle", ""),
                brand=qs.get("brand", ""), project_code=qs.get("project_code", ""),
                org_unit_type=qs.get("org_unit_type", ""), org_unit_name=qs.get("org_unit_name", ""),
                window_n=int(qs.get("window_n", 30)), shift=qs.get("shift", "ALL"), **scope
            ))
        if method == "GET" and path == "/api/v1/analytics/improvement":
            oid = qs.get("object_id", "")
            return self._bulk_read(svc, user, oid, path, qs, lambda: svc.compare_periods(
                user, oid, qs, window_n=int(qs.get("window_n", 0)), shift=qs.get("shift", "ALL"), **scope
            ))
        if method == "GET" and path == "/api/v1/analytics/spc-batch":
            oid = qs.get("object_id", "obj_biw_cmm")
            self._bulk_read(
                svc, user, oid, path, qs, lambda: svc.get_batch_spc(
                    user, oid,
                    qs.get("shift", "ALL"),
                    compact=qs.get("compact") == "1",
                    window_n=int(qs.get("window_n", "0") or "0"),
                    **scope,
                )
            )
            return
        if method == "GET" and path == "/api/v1/analytics/insights":
            self._send_json(
                svc.get_object_insights(
                    user,
                    qs.get("object_id", "obj_biw_cmm"),
                    window_n=int(qs.get("window_n", "0") or "0"),
                    shift=qs.get("shift", "ALL"),
                    **scope,
                )
            )
            return
        if method == "GET" and path == "/api/v1/analytics/correlations":
            self._send_json(
                svc.get_point_correlations(
                    user,
                    qs.get("object_id", "obj_biw_cmm"),
                    qs.get("point_id", ""),
                    min_r=float(qs.get("min_r", "0.62") or "0.62"),
                    top_k=int(qs.get("top_k", "10") or "10"),
                    shift=qs.get("shift", "ALL"),
                    window_n=int(qs.get("window_n", 0)),
                    **scope,
                )
            )
            return
        if method == "POST" and path == "/api/v1/analytics/compare-points":
            body = self._read_json()
            self._send_json(
                svc.compare_points(
                    user,
                    body.get("object_id", "obj_biw_cmm"),
                    body.get("point_ids", []),
                    window_n=int(body.get("window_n", 0) or 0),
                    shift=body.get("shift", "ALL"),
                    **scope,
                )
            )
            return

        # Functional Dimensions
        if method == "GET" and path == "/api/v1/functional-dims":
            opts = {}
            if qs.get("object_id") and qs.get("metadata_only") != "1" and (scope or "window_n" in qs or "shift" in qs):
                oid = qs["object_id"]
                svc.check_object_scope(user, oid)
                shift = qs.get("shift", "ALL")
                samples = svc._samples(oid, shift, int(qs.get("window_n", 0)), **scope)[1]
                opts = dict(shift=shift, scope=scope, vin_set={r["vin"] for r in samples},
                            active_vin=samples[-1]["vin"] if samples else None)
            self._send_json(
                {
                    "functional_dims": svc.list_functional_dims(
                        user, qs.get("object_id"), metadata_only=qs.get("metadata_only") == "1", **opts
                    )
                }
            )
            return
        if method == "POST" and path == "/api/v1/functional-dims/preview":
            body = self._read_json()
            self._send_json(
                svc.preview_formula(
                    user,
                    body.get("object_id", ""),
                    body.get("formula_expr", ""),
                    calc_type=body.get("calc_type", "CUSTOM"),
                    nominal=body.get("nominal", 0),
                    window_n=int(qs.get("window_n", 0)),
                    shift=qs.get("shift", "ALL"),
                    **scope,
                )
            )
            return
        if method == "POST" and path == "/api/v1/functional-dims":
            self._send_json(
                svc.create_functional_dim(
                    user, self._read_json(), window_n=int(qs.get("window_n", 0)), shift=qs.get("shift", "ALL"), **scope
                ),
                201,
            )
            return

        # Alerts & Webhooks
        if method == "GET" and path == "/api/v1/alerts/dashboard":
            self._send_json(
                svc.get_alerts_dashboard(
                    user,
                    qs.get("object_id", "ALL"),
                    qs.get("severity", "ALL"),
                    qs.get("status", "ALL"),
                    qs.get("keyword", ""),
                    counts_only=qs.get("counts_only") == "1",
                    rule_type=qs.get("rule_type", "ALL"),
                    brand=qs.get("brand", ""),
                    project_code=qs.get("project_code", ""),
                    org_unit_type=qs.get("org_unit_type", ""),
                    org_unit_name=qs.get("org_unit_name", ""),
                )
            )
            return
        m_al_onto = _match(path, r"^/api/v1/alerts/([^/]+)/ontology-recommendations$")
        if method == "GET" and m_al_onto:
            self._send_json(svc.recommend_alert_knowledge(user, m_al_onto[0]))
            return
        m_tr = _match(path, r"^/api/v1/alerts/([^/]+)/transition$")
        if method == "POST" and m_tr:
            self._send_json(svc.transition_alert(user, m_tr[0], self._read_json()))
            return
        m_wh = _match(path, r"^/api/v1/webhooks/(\d+)/retry$")
        if method == "POST" and m_wh:
            self._send_json(svc.retry_webhook(user, int(m_wh[0])))
            return

        # Color Scales
        if method == "GET" and path == "/api/v1/color-scales":
            self._send_json({"color_scales": svc.list_color_scales()})
            return
        if method == "POST" and path == "/api/v1/color-scales":
            self._send_json(svc.upsert_color_scale(user, self._read_json()), 201)
            return
        m_cs = _match(path, r"^/api/v1/color-scales/([^/]+)$")
        if method == "PUT" and m_cs:
            self._send_json(svc.upsert_color_scale(user, self._read_json(), m_cs[0]))
            return
        if method == "DELETE" and m_cs:
            self._send_json(svc.delete_color_scale(user, m_cs[0]))
            return

        # Traceability & Audit Logs
        m_vin = _match(path, r"^/api/v1/trace/vin/([^/]+)$")
        if method == "GET" and m_vin:
            self._send_json(svc.trace_vin(user, m_vin[0]))
            return
        if method == "GET" and path == "/api/v1/audit-logs":
            self._send_json({"audit_logs": svc.list_audit_logs(user, int(qs.get("limit", "100")))})
            return

        # P0-1: Process / Equipment Change Events
        if method == "GET" and path == "/api/v1/process-events":
            oid = qs.get("object_id", "obj_biw_cmm")
            self._send_json({
                "events": svc.list_process_events(
                    user, oid, qs.get("event_type", "ALL"), qs.get("start_time", ""), qs.get("end_time", "")
                )
            })
            return
        if method == "POST" and path == "/api/v1/process-events":
            self._send_json(svc.create_process_event(user, self._read_json()), 201)
            return
        m_pe = _match(path, r"^/api/v1/process-events/([^/]+)$")
        if method == "DELETE" and m_pe:
            self._send_json(svc.delete_process_event(user, m_pe[0]))
            return

        # P0-2: Upstream-Downstream BOM Tree & Error Contribution Attribution
        m_obj_parent = _match(path, r"^/api/v1/objects/([^/]+)/parent$")
        if method == "PATCH" and m_obj_parent:
            body = self._read_json()
            self._send_json(svc.update_object_parent(user, m_obj_parent[0], body.get("parent_object_id", "")))
            return
        if method == "GET" and path == "/api/v1/bom/tree":
            self._send_json(svc.get_bom_tree(user))
            return
        if method == "GET" and path == "/api/v1/bom/links":
            self._send_json({"links": svc.list_bom_links(user, qs.get("parent_object_id", ""))})
            return
        if method == "POST" and path == "/api/v1/bom/links":
            self._send_json(svc.create_bom_link(user, self._read_json()), 201)
            return
        m_blnk = _match(path, r"^/api/v1/bom/links/([^/]+)$")
        if method == "DELETE" and m_blnk:
            self._send_json(svc.delete_bom_link(user, m_blnk[0]))
            return
        if method == "GET" and path == "/api/v1/analytics/bom-attribution":
            self._send_json(
                svc.analyze_bom_attribution(
                    user,
                    qs.get("parent_object_id", "obj_biw_cmm"),
                    qs.get("parent_point_id", ""),
                    window_n=int(qs.get("window_n", "30") or "30"),
                    shift=qs.get("shift", "ALL"),
                    **scope,
                )
            )
            return

        # P1-3: MSA (GR&R & Bilateral Bias)
        if method == "GET" and path == "/api/v1/msa/studies":
            self._send_json({"studies": svc.list_msa_studies(user, qs.get("object_id", "ALL"))})
            return
        if method == "POST" and path == "/api/v1/msa/studies":
            self._send_json(svc.create_msa_study(user, self._read_json()), 201)
            return
        m_msa = _match(path, r"^/api/v1/msa/studies/([^/]+)$")
        if method == "DELETE" and m_msa:
            self._send_json(svc.delete_msa_study(user, m_msa[0]))
            return

        # P1-4: Baseline Version Lock & Drift Forecast
        if method == "GET" and path == "/api/v1/baselines":
            self._send_json(svc.list_baselines(user, qs.get("object_id", "obj_biw_cmm")))
            return
        if method == "POST" and path == "/api/v1/baselines":
            self._send_json(svc.create_baseline_snapshot(user, self._read_json()), 201)
            return
        if method == "GET" and path == "/api/v1/analytics/drift-forecast":
            self._send_json(
                svc.get_object_drift_forecast(
                    user,
                    qs.get("object_id", "obj_biw_cmm"),
                    window_n=int(qs.get("window_n", "30") or "30"),
                    shift=qs.get("shift", "ALL"),
                    horizon=int(qs.get("horizon", "8") or "8"),
                    **scope,
                )
            )
            return

        self._send_json({"error": f"Not found: {method} {path}"}, 404)

    def do_GET(self) -> None:
        self._dispatch("GET")

    def do_POST(self) -> None:
        self._dispatch("POST")

    def do_PUT(self) -> None:
        self._dispatch("PUT")

    def do_PATCH(self) -> None:
        self._dispatch("PATCH")

    def do_DELETE(self) -> None:
        self._dispatch("DELETE")


def _match(path: str, pattern: str):
    import re
    m = re.match(pattern, path)
    return m.groups() if m else None


def create_server(
    host: str = "127.0.0.1",
    port: int = DEFAULT_PORT,
    db_path: Optional[Path] = None,
    quiet: bool = False,
    demo: bool = False,
    public_demo: bool = False,
) -> VDQSHTTPServer:
    if demo and ((host != "127.0.0.1" and not public_demo) or not db_path or db_path.exists()):
        raise ValueError("演示模式仅允许本机新建临时库（云端托管请显式启用 --public-demo）")
    target_db = db_path or (APP_DIR / "data" / "vdqs.sqlite3")
    srv = VDQSHTTPServer(
        (host, port), VDQSRequestHandler, target_db, APP_DIR / "static", APP_DIR / "sample_files", demo=demo
    )
    srv.quiet = quiet
    return srv


def main() -> None:
    env_port = int(os.environ.get("PORT", str(DEFAULT_PORT))) if os.environ.get("PORT", "").isdigit() else DEFAULT_PORT
    parser = argparse.ArgumentParser(description="Run DQMS Full-Stack Dimensional Quality Management Server.")
    parser.add_argument("--demo", action="store_true", help="隔离临时演示库，退出后丢弃本次数据")
    parser.add_argument("--public-demo", action="store_true", help="显式允许演示模式监听非本机地址（用于云端沙盒/演示站托管）")
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=env_port, help="监听端口，默认读取 PORT 环境变量或 %(default)s")
    parser.add_argument("--tls-cert", type=Path, help="HTTPS 证书链 PEM 文件")
    parser.add_argument("--tls-key", type=Path, help="HTTPS 私钥 PEM 文件")
    parser.add_argument("--db", default=None, help="Path to SQLite database file")
    args = parser.parse_args()
    public_demo = bool(args.public_demo or os.environ.get("DQMS_PUBLIC_DEMO") == "1")

    if args.demo and (args.db or (args.host != "127.0.0.1" and not public_demo)):
        parser.error("演示模式默认仅允许本机临时库；若需云端公开演示站托管，请显式附加 --public-demo")
    if bool(args.tls_cert) != bool(args.tls_key):
        parser.error("HTTPS 必须同时提供证书和私钥")
    context = None
    if args.tls_cert:
        context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
        context.minimum_version = ssl.TLSVersion.TLSv1_2
        try:
            context.load_cert_chain(args.tls_cert, args.tls_key)
        except (OSError, ValueError) as exc:
            parser.error(f"无法加载 HTTPS 证书或私钥，请检查文件和配对关系 ({type(exc).__name__})")
    tmp = TemporaryDirectory() if args.demo else None
    db_path = Path(tmp.name) / "demo.db" if tmp else (Path(args.db) if args.db else None)
    srv = create_server(args.host, args.port, db_path, demo=args.demo, public_demo=public_demo)
    if context:
        # Defer the handshake to the request worker, keeping the accept loop responsive.
        srv.socket = context.wrap_socket(srv.socket, server_side=True, do_handshake_on_connect=False)
    scheme = "https" if context else "http"
    login_host = "localhost" if args.host == "127.0.0.1" else args.host
    mode = "云端公开演示站" if (args.demo and public_demo) else ("本机临时演示" if args.demo else "持久库，请使用独立账号密码")
    print(f"[DQMS] Server running at {scheme}://{login_host}:{srv.server_port}/ ({mode})")
    print(f"[DQMS] SQLite DB: {srv.db_path}")
    print(f"[DQMS] CMM sample files: {APP_DIR / 'sample_files'}")
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        print("\n[DQMS] Shutting down...")
    finally:
        srv.server_close()
        if tmp:
            tmp.cleanup()


if __name__ == "__main__":
    main()
