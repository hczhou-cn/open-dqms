from __future__ import annotations

import json
import re
import sqlite3
import uuid
from typing import Any, Dict, List, Optional
from db import FEATURE_PERMISSIONS, hash_password, password_matches
from service_core import AppError, atomic, now_str


class AccessService:
    # --- Auth & RBAC Helpers (FR-015) ---
    _USER_JOIN_SQL = """
        SELECT u.*, r.name AS role_name, r.perms_json AS role_perms_json
        FROM users u
        JOIN roles r ON u.role_id = r.id
    """

    def get_user_by_identity(self, username: Optional[str] = None, role_id: Optional[str] = None) -> Dict[str, Any]:
        row = None
        if username:
            row = self.conn.execute(self._USER_JOIN_SQL + " WHERE u.username = ? LIMIT 1", (username,)).fetchone()
            if row and row["status"] != "ACTIVE":
                raise AppError(403, f"账号 {username} 已被停用，请联系系统管理员")
        if not username and role_id:
            row = self.conn.execute(
                self._USER_JOIN_SQL + " WHERE u.role_id = ? AND u.status = 'ACTIVE' ORDER BY u.id LIMIT 1",
                (role_id,),
            ).fetchone()
        if not row:
            raise AppError(401, "请登录")
        return self._serialize_user(row)

    def get_user_by_role(self, role_id: str) -> Dict[str, Any]:
        return self.get_user_by_identity(role_id=role_id)

    def authenticate(self, username, password, demo=False):
        row = self.conn.execute(self._USER_JOIN_SQL + " WHERE u.username=?", (username,)).fetchone()
        if (
            not row
            or not isinstance(password, str)
            or not password
            or (not demo and password in ("dqms2026", "vdqs2026"))
            or not password_matches(password, row["password_hash"])
        ):
            raise AppError(401, "用户名或密码错误，正式库已停用演示密码")
        if row["status"] != "ACTIVE":
            raise AppError(403, "账号已停用")
        return self._serialize_user(row)

    def _allowed_scope(self, user, ids):
        if not isinstance(ids, list) or any(
            not isinstance(x, str) or x not in user["allowed_object_ids"] for x in ids
        ):
            raise AppError(422, "仅可分配本人授权范围内的测量对象")
        return list(dict.fromkeys(ids))

    @staticmethod
    def _serialize_user(row: sqlite3.Row) -> Dict[str, Any]:
        return {
            "id": row["id"],
            "username": row["username"],
            "emp_no": row["emp_no"],
            "display_name": row["display_name"],
            "role_id": row["role_id"],
            "role_name": row["role_name"],
            "scope_label": row["scope_label"],
            "allowed_object_ids": json.loads(row["allowed_object_ids_json"]),
            "perms": json.loads(row["role_perms_json"]),
            "status": row["status"],
            "created_at": row["created_at"],
        }

    # --- RBAC Role & User Management Module ---
    def list_rbac_roles(self) -> Dict[str, Any]:
        rows = self.conn.execute("SELECT * FROM roles ORDER BY is_builtin DESC, id").fetchall()
        roles = []
        for r in rows:
            ucnt = self.conn.execute("SELECT COUNT(*) AS c FROM users WHERE role_id = ?", (r["id"],)).fetchone()["c"]
            roles.append({
                "id": r["id"],
                "name": r["name"],
                "description": r["description"],
                "perms": json.loads(r["perms_json"]),
                "is_builtin": bool(r["is_builtin"]),
                "user_count": ucnt,
                "updated_at": r["updated_at"],
            })
        return {"feature_catalog": FEATURE_PERMISSIONS, "roles": roles}

    @atomic
    def create_rbac_role(self, user: Dict[str, Any], payload: Dict[str, Any]) -> Dict[str, Any]:
        self.check_perm(user, "manageRbac", "新建角色与功能权限")
        role_id = (payload.get("id") or f"role_{uuid.uuid4().hex[:6]}").strip().lower()
        name = (payload.get("name") or "").strip()
        if not name or not re.match(r"^[a-z0-9_-]{2,32}$", role_id):
            raise AppError(422, "角色标识须为 2-32 位小写字母/数字/下划线，且名称不能为空")
        raw_perms = payload.get("perms") or {}
        valid_keys = {p["key"] for p in FEATURE_PERMISSIONS}
        perms = {k: bool(raw_perms.get(k, False)) for k in valid_keys}
        try:
            self.conn.execute(
                "INSERT INTO roles (id, name, description, perms_json, is_builtin, updated_at) VALUES (?, ?, ?, ?, 0, ?)",
                (role_id, name, (payload.get("description") or "").strip(), json.dumps(perms), now_str()),
            )
        except sqlite3.IntegrityError:
            raise AppError(409, f"角色标识 {role_id} 已存在")
        self.write_audit(user, "ROLE_CREATE", "roles", role_id, f"新建角色「{name}」", None, {"id": role_id, "perms": perms})
        return [r for r in self.list_rbac_roles()["roles"] if r["id"] == role_id][0]

    @atomic
    def update_rbac_role(self, user: Dict[str, Any], role_id: str, payload: Dict[str, Any]) -> Dict[str, Any]:
        self.check_perm(user, "manageRbac", "修改角色功能权限")
        existing = self.conn.execute("SELECT * FROM roles WHERE id = ?", (role_id,)).fetchone()
        if not existing:
            raise AppError(404, f"角色不存在: {role_id}")
        name = (payload.get("name") or existing["name"]).strip()
        desc = payload.get("description", existing["description"])
        old_perms = json.loads(existing["perms_json"])
        valid_keys = {p["key"] for p in FEATURE_PERMISSIONS}
        if "perms" in payload and isinstance(payload["perms"], dict):
            new_perms = {k: bool(payload["perms"].get(k, old_perms.get(k, False))) for k in valid_keys}
        else:
            new_perms = old_perms
        if role_id == "admin" and not new_perms.get("manageRbac"):
            raise AppError(422, "系统管理员角色必须保留【用户管理与角色功能权限配置】权限以防锁死")
        self.conn.execute(
            "UPDATE roles SET name=?, description=?, perms_json=?, updated_at=? WHERE id=?",
            (name, desc, json.dumps(new_perms), now_str(), role_id),
        )
        self.write_audit(user, "ROLE_UPDATE", "roles", role_id, f"更新角色「{name}」功能权限", old_perms, new_perms)
        return [r for r in self.list_rbac_roles()["roles"] if r["id"] == role_id][0]

    @atomic
    def delete_rbac_role(self, user: Dict[str, Any], role_id: str) -> Dict[str, Any]:
        self.check_perm(user, "manageRbac", "删除自定义角色")
        existing = self.conn.execute("SELECT * FROM roles WHERE id = ?", (role_id,)).fetchone()
        if not existing:
            raise AppError(404, "角色不存在")
        if existing["is_builtin"]:
            raise AppError(422, "系统内置核心角色禁止删除")
        ucnt = self.conn.execute("SELECT COUNT(*) AS c FROM users WHERE role_id = ?", (role_id,)).fetchone()["c"]
        if ucnt > 0:
            raise AppError(422, f"该角色下仍绑定 {ucnt} 名用户，请先调整用户角色再删除")
        self.conn.execute("DELETE FROM roles WHERE id = ?", (role_id,))
        self.write_audit(user, "ROLE_DELETE", "roles", role_id, f"删除自定义角色 {existing['name']}")
        return {"deleted": role_id}

    def list_rbac_users(self, user: Dict[str, Any]) -> List[Dict[str, Any]]:
        self.check_perm(user, "manageRbac", "用户管理")
        rows = self.conn.execute(self._USER_JOIN_SQL + " ORDER BY u.id").fetchall()
        return [self._serialize_user(r) for r in rows]

    @atomic
    def create_rbac_user(self, user: Dict[str, Any], payload: Dict[str, Any]) -> Dict[str, Any]:
        self.check_perm(user, "manageRbac", "新增系统用户")
        username = (payload.get("username") or "").strip()
        emp_no = (payload.get("emp_no") or "").strip()
        display_name = (payload.get("display_name") or username).strip()
        role_id = (payload.get("role_id") or "").strip()
        password = payload.get("password") or ""
        if not isinstance(password, str) or len(password) < 12 or not password.strip():
            raise AppError(422, "用户密码至少 12 位")
        if not username or not emp_no or not role_id:
            raise AppError(422, "登录账号、工号与分配角色为必填项")
        role_row = self.conn.execute("SELECT id, name FROM roles WHERE id = ?", (role_id,)).fetchone()
        if not role_row:
            raise AppError(422, f"指定角色不存在: {role_id}")
        allowed_objs = self._allowed_scope(user, payload.get("allowed_object_ids", []))
        scope_label = (payload.get("scope_label") or f"授权 {len(allowed_objs)} 个测量对象").strip()
        try:
            cur = self.conn.execute(
                """INSERT INTO users (username, emp_no, display_name, role_id, password_hash,
                   scope_label, allowed_object_ids_json, status, created_at)
                   VALUES (?, ?, ?, ?, ?, ?, ?, 'ACTIVE', ?)""",
                (username, emp_no, display_name, role_id, hash_password(password), scope_label,
                 json.dumps(allowed_objs), now_str()),
            )
            uid = cur.lastrowid
        except sqlite3.IntegrityError:
            raise AppError(409, f"用户名 {username} 已存在")
        self.write_audit(user, "USER_CREATE", "users", username, f"新增用户 {display_name} ({username})，角色={role_row['name']}",
                         None, {"username": username, "role_id": role_id, "allowed_object_ids": allowed_objs})
        row = self.conn.execute(self._USER_JOIN_SQL + " WHERE u.id = ?", (uid,)).fetchone()
        return self._serialize_user(row)

    @atomic
    def update_rbac_user(self, user: Dict[str, Any], user_id: int, payload: Dict[str, Any]) -> Dict[str, Any]:
        self.check_perm(user, "manageRbac", "编辑用户角色与数据权限")
        existing = self.conn.execute(self._USER_JOIN_SQL + " WHERE u.id = ?", (user_id,)).fetchone()
        if not existing:
            raise AppError(404, "用户不存在")
        before = self._serialize_user(existing)
        role_id = (payload.get("role_id") or existing["role_id"]).strip()
        if not self.conn.execute("SELECT 1 FROM roles WHERE id = ?", (role_id,)).fetchone():
            raise AppError(422, f"角色不存在: {role_id}")
        display_name = (payload.get("display_name") or existing["display_name"]).strip()
        emp_no = (payload.get("emp_no") or existing["emp_no"]).strip()
        allowed_objs = payload.get("allowed_object_ids")
        if allowed_objs is None:
            allowed_objs = json.loads(existing["allowed_object_ids_json"])
        allowed_objs = self._allowed_scope(user, allowed_objs)
        scope_label = (payload.get("scope_label") or existing["scope_label"]).strip()
        status = (payload.get("status") or existing["status"]).upper()
        if status not in ("ACTIVE", "DISABLED"):
            raise AppError(422, "用户状态仅支持 ACTIVE / DISABLED")
        if existing["username"] == "sys.admin" and (status != "ACTIVE" or role_id != "admin"):
            raise AppError(422, "默认系统管理员账号不可停用或降权")
        self.conn.execute(
            """UPDATE users SET display_name=?, emp_no=?, role_id=?, scope_label=?,
               allowed_object_ids_json=?, status=? WHERE id=?""",
            (display_name, emp_no, role_id, scope_label, json.dumps(allowed_objs), status, user_id),
        )
        updated = self._serialize_user(self.conn.execute(self._USER_JOIN_SQL + " WHERE u.id = ?", (user_id,)).fetchone())
        self.write_audit(user, "USER_UPDATE", "users", existing["username"],
                         f"更新用户 {existing['username']} 角色={updated['role_name']} 状态={status}",
                         {"role_id": before["role_id"], "status": before["status"], "allowed": before["allowed_object_ids"]},
                         {"role_id": updated["role_id"], "status": updated["status"], "allowed": updated["allowed_object_ids"]})
        return updated

    def check_perm(self, user: Dict[str, Any], perm_key: str, action_label: str) -> None:
        if perm_key == "manageRbac" and user["role_id"] != "admin":
            raise AppError(403, "仅系统管理员可管理用户和权限")
        if not user["perms"].get(perm_key):
            raise AppError(403, f"权限拦截 (403)：角色「{user['role_name']}」无权执行【{action_label}】")

    def check_object_scope(self, user: Dict[str, Any], object_id: str) -> sqlite3.Row:
        row = self.conn.execute("SELECT * FROM org_objects WHERE id = ?", (object_id,)).fetchone()
        if not row:
            raise AppError(404, f"测量对象不存在: {object_id}")
        if object_id not in set(user["allowed_object_ids"]):
            raise AppError(403, f"数据范围越权拦截 (403)：账号 {user['username']} 无权访问对象 {object_id}")
        return row

    def write_audit(
        self,
        user: Dict[str, Any],
        action: str,
        entity_type: str,
        entity_id: str,
        summary: str,
        before: Any = None,
        after: Any = None,
    ) -> str:
        cnt = self.conn.execute("SELECT COUNT(*) AS c FROM audit_logs").fetchone()["c"]
        audit_no = f"AUD-{1001 + cnt}-{uuid.uuid4().hex[:4].upper()}"
        self.conn.execute(
            """INSERT INTO audit_logs (audit_no, created_at, operator, role_name, action, entity_type, entity_id,
               summary, before_json, after_json) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
            (
                audit_no, now_str(), user["username"], user["role_name"], action, entity_type, entity_id, summary,
                json.dumps(before, ensure_ascii=False) if before is not None else None,
                json.dumps(after, ensure_ascii=False) if after is not None else None,
            ),
        )
        return audit_no
