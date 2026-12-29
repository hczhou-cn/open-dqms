"""VDQS offline maintenance. Backups and recoveries always use a new destination."""

import argparse
import sqlite3
from contextlib import closing
from getpass import getpass
from pathlib import Path

from db import SCHEMA_VERSION, backup_database, hash_password, init_db
from service import VDQSService


def _open_readonly(path):
    resolved = path.resolve(strict=True)
    uri = resolved.as_uri()
    conn = sqlite3.connect(uri + "?mode=ro", uri=True)
    try:
        conn.execute("BEGIN")
        conn.execute("PRAGMA user_version").fetchone()
        return conn
    except sqlite3.OperationalError:
        conn.close()
        wal = Path(str(resolved) + "-wal")
        if wal.exists() and wal.stat().st_size > 0:
            raise
        conn = sqlite3.connect(uri + "?mode=ro&immutable=1", uri=True)
        conn.execute("BEGIN")
        return conn


def check_database(path):
    """Inspect a snapshot without creating a missing DB or running migrations."""
    with closing(_open_readonly(path)) as conn:
        version = conn.execute("PRAGMA user_version").fetchone()[0]
        if version != SCHEMA_VERSION:
            raise ValueError(f"库版本为 {version}，程序要求 {SCHEMA_VERSION}，请先备份并核对迁移")
        if conn.execute("PRAGMA quick_check").fetchall() != [("ok",)]:
            raise ValueError("SQLite 快速检查未通过")
        if conn.execute("PRAGMA foreign_key_check").fetchone():
            raise ValueError("存在外键不一致")
        conn.execute("SELECT brand, org_unit_type, org_unit_name, production_line FROM org_objects LIMIT 1").fetchone()
        for table in ("dict_items", "ontology_links", "ai_settings", "ai_sessions", "measurement_values", "current_values", "sample_index", "rule_hits", "alert_profiles", "audit_logs"):
            conn.execute(f"SELECT 1 FROM {table} LIMIT 1").fetchone()
        if not conn.execute("SELECT 1 FROM users WHERE role_id='admin' AND status='ACTIVE'").fetchone():
            raise ValueError("没有启用的管理员账号")
        return f"结构 v{version}，快速检查与外键检查通过，日志模式 {conn.execute('PRAGMA journal_mode').fetchone()[0]}"


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("operation", choices=("backup", "restore", "password", "check"))
    parser.add_argument("database", type=Path)
    parser.add_argument("target", nargs="?", help="新文件路径或待重置密码的用户名")
    args = parser.parse_args()
    if args.operation == "check":
        if args.target:
            parser.error("检查只需提供数据库路径")
        try:
            print(check_database(args.database))
        except (OSError, sqlite3.Error, ValueError) as exc:
            parser.error(f"检查未通过，{exc}")
        return
    if not args.target:
        parser.error("请提供目标路径或用户名")
    if args.operation in ("backup", "restore"):
        backup_database(args.database, Path(args.target))
        print("已写入并校验", args.target)
        return
    password = getpass("新密码（至少 12 位） ")
    if len(password) < 12 or not password.strip() or password != getpass("再次输入 "):
        parser.error("密码过短或两次输入不一致")
    with closing(init_db(args.database)) as conn, conn:
        svc = VDQSService(conn)
        if not conn.execute(
            "UPDATE users SET password_hash=? WHERE username=?", (hash_password(password), args.target)
        ).rowcount:
            parser.error("未找到用户")
        svc.write_audit(
            {"username": "local-console", "role_name": "离线维护"},
            "PASSWORD_RESET",
            "users",
            args.target,
            "本机管理员重置密码",
        )
    print("密码已更新")


if __name__ == "__main__":
    main()
