"""SQLite database schema, append-only audit triggers, RBAC roles/users, project-object ledger & seed data."""

from __future__ import annotations

import hashlib
import hmac
import secrets
from contextlib import closing
import json
import random
import sqlite3
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any, Dict, List


# Granular feature permission catalog (drives both backend RBAC checks and Role-Permission Matrix UI)
FEATURE_PERMISSIONS: List[Dict[str, str]] = [
    {"key": "view3d", "group": "三维展示", "label": "3D 轻量化数模与测点查看"},
    {"key": "viewAnalytics", "group": "尺寸分析", "label": "尺寸质量驾驶舱 / 多维度对标分析 / 地毯图 / 六合图 / 批量 SPC 分析"},
    {"key": "editFuncDim", "group": "尺寸分析", "label": "自定义功能尺寸配置与重算"},
    {"key": "ackAlert", "group": "尺寸分析", "label": "尺寸预警看板查看与报警认领"},
    {"key": "disposeAlert", "group": "尺寸分析", "label": "报警现场处置（返工/复测/误报）"},
    {"key": "approveMrbClosePurple", "group": "尺寸分析", "label": "紫警关闭与 MRB 特采审批 (SoD)"},
    {"key": "reopenAlert", "group": "尺寸分析", "label": "质量经理特权反关闭重开报警"},
    {"key": "upload", "group": "数据管理", "label": "多接口测量文件上传与解析"},
    {"key": "resolveQuarantine", "group": "数据管理", "label": "异常隔离区核准与在线标飞点"},
    {"key": "rollbackBatch", "group": "数据管理", "label": "测量批次逻辑红冲撤回"},
    {"key": "editMasterData", "group": "数据管理", "label": "测量对象主数据、接口与测点导入"},
    {"key": "manageDictionary", "group": "系统治理", "label": "质量本体与数据字典管理（组织/工艺基准/失效根因知识库）"},
    {"key": "editColorScale", "group": "系统治理", "label": "梯度色差方案配置"},
    {"key": "manageRbac", "group": "系统治理", "label": "用户管理与角色功能权限配置"},
    {"key": "viewAudit", "group": "系统治理", "label": "VIN 追溯与合规审计日志查阅"},
]


def hash_password(password: str) -> str:
    salt = secrets.token_hex(16)
    digest = hashlib.pbkdf2_hmac("sha256", password.encode(), bytes.fromhex(salt), 300000)
    return salt + "$" + digest.hex()


def password_matches(password, stored):
    if "$" not in stored:
        return hmac.compare_digest(legacy_hash(password), stored)
    salt, digest = stored.split("$", 1)
    value = hashlib.pbkdf2_hmac("sha256", password.encode(), bytes.fromhex(salt), 300000)
    return hmac.compare_digest(value.hex(), digest)


def legacy_hash(password: str, salt: str = "vdqs_mfg_salt_2026") -> str:
    return hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"), salt.encode("utf-8"), 10000).hex()


def get_connection(db_path: Path) -> sqlite3.Connection:
    db_path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(str(db_path), timeout=15.0)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON;")
    # Enable WAL after validating the schema in init_db.
    return conn


SCHEMA_SQL = """
CREATE TABLE IF NOT EXISTS roles (
    id TEXT PRIMARY KEY,
    name TEXT NOT NULL,
    description TEXT NOT NULL DEFAULT '',
    perms_json TEXT NOT NULL,
    is_builtin INTEGER NOT NULL DEFAULT 0,
    updated_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS users (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    username TEXT UNIQUE NOT NULL,
    emp_no TEXT NOT NULL,
    display_name TEXT NOT NULL,
    role_id TEXT NOT NULL REFERENCES roles(id),
    password_hash TEXT NOT NULL,
    scope_label TEXT NOT NULL DEFAULT '',
    allowed_object_ids_json TEXT NOT NULL DEFAULT '[]',
    status TEXT NOT NULL DEFAULT 'ACTIVE' CHECK (status IN ('ACTIVE', 'DISABLED')),
    created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS color_scales (
    id TEXT PRIMARY KEY,
    name TEXT NOT NULL,
    metric_type TEXT NOT NULL CHECK (metric_type IN ('TOL_PCT', 'ABS_MM', 'CPK')),
    description TEXT NOT NULL DEFAULT '',
    bands_json TEXT NOT NULL,
    is_default INTEGER NOT NULL DEFAULT 0,
    is_builtin INTEGER NOT NULL DEFAULT 0,
    updated_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS org_objects (
    id TEXT PRIMARY KEY,
    project_code TEXT NOT NULL,
    project_name TEXT NOT NULL,
    plant TEXT NOT NULL,
    workshop TEXT NOT NULL,
    vehicle TEXT NOT NULL,
    source_type TEXT NOT NULL CHECK (source_type IN ('CMM', 'FVS', 'BVS', 'VISION', 'COMPONENT')),
    source_label TEXT NOT NULL,
    name TEXT NOT NULL,
    breadcrumb TEXT NOT NULL,
    tree_group_name TEXT NOT NULL,
    mesh_type TEXT NOT NULL DEFAULT 'biw',
    default_interface_type TEXT NOT NULL DEFAULT 'QDAS_DFQ',
    point_file_name TEXT NOT NULL DEFAULT '',
    point_file_updated_at TEXT NOT NULL DEFAULT '',
    supplier_code TEXT,
    default_color_scale_id TEXT REFERENCES color_scales(id),
    default_pinned_json TEXT NOT NULL DEFAULT '[]',
    status TEXT NOT NULL DEFAULT 'ACTIVE' CHECK (status IN ('ACTIVE', 'INACTIVE')),
    created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS cad_models (
    id TEXT PRIMARY KEY,
    object_id TEXT NOT NULL REFERENCES org_objects(id),
    version TEXT NOT NULL,
    source_format TEXT NOT NULL,
    render_format TEXT NOT NULL,
    file_name TEXT NOT NULL,
    triangles TEXT NOT NULL DEFAULT '0',
    unit_scale REAL NOT NULL DEFAULT 1.0,
    part_tree_json TEXT NOT NULL DEFAULT '[]',
    convert_status TEXT NOT NULL CHECK (convert_status IN ('PENDING', 'CONVERTING', 'READY', 'FAILED')),
    convert_message TEXT NOT NULL DEFAULT '',
    is_active INTEGER NOT NULL DEFAULT 0,
    uploaded_by TEXT NOT NULL,
    uploaded_at TEXT NOT NULL,
    UNIQUE(object_id, version)
);

CREATE TABLE IF NOT EXISTS measurement_points (
    id TEXT PRIMARY KEY,
    object_id TEXT NOT NULL REFERENCES org_objects(id),
    point_code TEXT NOT NULL,
    feature_desc TEXT NOT NULL DEFAULT '',
    area TEXT NOT NULL DEFAULT 'General',
    axis TEXT NOT NULL DEFAULT 'X',
    kpc_level TEXT NOT NULL DEFAULT 'GENERAL' CHECK (kpc_level IN ('CC', 'SC', 'KPC', 'GENERAL')),
    nom_x REAL NOT NULL DEFAULT 0.0,
    nom_y REAL NOT NULL DEFAULT 0.0,
    nom_z REAL NOT NULL DEFAULT 0.0,
    vec_i REAL NOT NULL DEFAULT 0.0,
    vec_j REAL NOT NULL DEFAULT 0.0,
    vec_k REAL NOT NULL DEFAULT 1.0,
    pos3d_json TEXT NOT NULL DEFAULT '[0,0,0]',
    nominal REAL NOT NULL DEFAULT 0.0,
    tol_type TEXT NOT NULL DEFAULT 'BILATERAL' CHECK (tol_type IN ('BILATERAL', 'UNILATERAL_UPPER', 'UNILATERAL_LOWER')),
    upp_tol REAL NOT NULL DEFAULT 1.0,
    low_tol REAL NOT NULL DEFAULT -1.0,
    status TEXT NOT NULL DEFAULT 'ACTIVE',
    UNIQUE(object_id, point_code)
);

CREATE TABLE IF NOT EXISTS point_aliases (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    object_id TEXT NOT NULL REFERENCES org_objects(id),
    alias_code TEXT NOT NULL,
    point_id TEXT NOT NULL REFERENCES measurement_points(id),
    created_by TEXT NOT NULL,
    created_at TEXT NOT NULL,
    UNIQUE(object_id, alias_code)
);

CREATE TABLE IF NOT EXISTS upload_batches (
    id TEXT PRIMARY KEY,
    object_id TEXT NOT NULL REFERENCES org_objects(id),
    interface_type TEXT NOT NULL,
    file_name TEXT NOT NULL,
    sha256 TEXT NOT NULL,
    vin_count INTEGER NOT NULL DEFAULT 0,
    point_count INTEGER NOT NULL DEFAULT 0,
    record_count INTEGER NOT NULL DEFAULT 0,
    status TEXT NOT NULL CHECK (status IN ('Parsing', 'Quarantine', 'ParseFailed', 'Committed', 'Rejected', 'RolledBack')),
    uploaded_by TEXT NOT NULL,
    uploaded_at TEXT NOT NULL,
    notes TEXT NOT NULL DEFAULT ''
);

CREATE INDEX IF NOT EXISTS idx_batches_sha256 ON upload_batches(object_id, sha256);

CREATE TABLE IF NOT EXISTS measurement_values (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    batch_id TEXT NOT NULL REFERENCES upload_batches(id),
    object_id TEXT NOT NULL REFERENCES org_objects(id),
    point_id TEXT NOT NULL REFERENCES measurement_points(id),
    vin TEXT NOT NULL,
    remeasure_seq INTEGER NOT NULL DEFAULT 1,
    measure_time TEXT NOT NULL,
    shift TEXT NOT NULL DEFAULT 'A班',
    device_code TEXT NOT NULL DEFAULT 'CMM-01',
    actual_val REAL NOT NULL,
    deviation REAL NOT NULL,
    is_outlier INTEGER NOT NULL DEFAULT 0,
    outlier_reason TEXT NOT NULL DEFAULT '',
    is_revoked INTEGER NOT NULL DEFAULT 0,
    is_superseded INTEGER NOT NULL DEFAULT 0
);

CREATE INDEX IF NOT EXISTS idx_meas_obj_pt ON measurement_values(object_id, point_id, measure_time);
CREATE INDEX IF NOT EXISTS idx_meas_vin ON measurement_values(object_id, vin);

CREATE TABLE IF NOT EXISTS quarantine_items (
    id TEXT PRIMARY KEY,
    batch_id TEXT NOT NULL REFERENCES upload_batches(id),
    object_id TEXT NOT NULL REFERENCES org_objects(id),
    issue_type TEXT NOT NULL CHECK (issue_type IN ('UNKNOWN_POINT', 'DUPLICATE_VIN', 'OUTLIER_SPIKE')),
    raw_code TEXT NOT NULL,
    vin TEXT NOT NULL,
    measure_time TEXT NOT NULL,
    shift TEXT NOT NULL DEFAULT 'A班',
    device_code TEXT NOT NULL DEFAULT 'CMM-01',
    raw_value REAL NOT NULL,
    detail TEXT NOT NULL,
    suggested_point_id TEXT,
    resolved INTEGER NOT NULL DEFAULT 0,
    resolution TEXT NOT NULL DEFAULT ''
);

CREATE TABLE IF NOT EXISTS functional_dimensions (
    id TEXT PRIMARY KEY,
    object_id TEXT NOT NULL REFERENCES org_objects(id),
    func_code TEXT NOT NULL,
    name TEXT NOT NULL,
    area TEXT NOT NULL DEFAULT 'General',
    kpc_level TEXT NOT NULL DEFAULT 'CC',
    calc_type TEXT NOT NULL DEFAULT 'CUSTOM',
    formula_expr TEXT NOT NULL,
    source_point_ids_json TEXT NOT NULL,
    nominal REAL NOT NULL DEFAULT 0.0,
    upp_tol REAL NOT NULL DEFAULT 0.8,
    low_tol REAL NOT NULL DEFAULT -0.8,
    created_by TEXT NOT NULL,
    created_at TEXT NOT NULL,
    UNIQUE(object_id, func_code)
);

CREATE TABLE IF NOT EXISTS functional_dim_values (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    func_dim_id TEXT NOT NULL REFERENCES functional_dimensions(id) ON DELETE CASCADE,
    object_id TEXT NOT NULL REFERENCES org_objects(id),
    vin TEXT NOT NULL,
    measure_time TEXT NOT NULL,
    shift TEXT NOT NULL DEFAULT 'A班',
    deviation REAL NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_fdv_dim ON functional_dim_values(func_dim_id, measure_time);

CREATE TABLE IF NOT EXISTS dimension_alerts (
    id TEXT PRIMARY KEY,
    object_id TEXT NOT NULL REFERENCES org_objects(id),
    point_id TEXT NOT NULL REFERENCES measurement_points(id),
    batch_id TEXT,
    feature TEXT NOT NULL,
    area TEXT NOT NULL,
    vin TEXT NOT NULL,
    upp_tol REAL NOT NULL,
    low_tol REAL NOT NULL,
    deviation REAL NOT NULL,
    severity TEXT NOT NULL CHECK (severity IN ('YELLOW', 'RED', 'PURPLE')),
    rule_type TEXT NOT NULL,
    rule_desc TEXT NOT NULL,
    repeat_count INTEGER NOT NULL DEFAULT 1,
    status TEXT NOT NULL CHECK (status IN ('Open', 'Escalated', 'Acknowledged', 'InDisposition', 'PendingVerify', 'Closed', 'Reopened', 'FalsePositive')),
    assignee TEXT NOT NULL DEFAULT '',
    submitted_by TEXT NOT NULL DEFAULT '',
    disposition_type TEXT NOT NULL DEFAULT '',
    root_cause TEXT NOT NULL DEFAULT '',
    action_note TEXT NOT NULL DEFAULT '',
    external_ref_no TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS webhook_deliveries (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    alert_id TEXT NOT NULL REFERENCES dimension_alerts(id),
    channel TEXT NOT NULL,
    target_url TEXT NOT NULL,
    attempts INTEGER NOT NULL DEFAULT 0,
    status TEXT NOT NULL CHECK (status IN ('PENDING', 'DELIVERED', 'PUSH_FAILED')),
    last_error TEXT NOT NULL DEFAULT '',
    updated_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS audit_logs (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    audit_no TEXT UNIQUE NOT NULL,
    created_at TEXT NOT NULL,
    operator TEXT NOT NULL,
    role_name TEXT NOT NULL,
    action TEXT NOT NULL,
    entity_type TEXT NOT NULL,
    entity_id TEXT NOT NULL,
    summary TEXT NOT NULL,
    before_json TEXT,
    after_json TEXT
);

CREATE TRIGGER IF NOT EXISTS trg_audit_no_update
BEFORE UPDATE ON audit_logs
BEGIN
    SELECT RAISE(ABORT, 'RULE-023: audit_logs is append-only and cannot be updated');
END;

CREATE TRIGGER IF NOT EXISTS trg_audit_no_delete
BEFORE DELETE ON audit_logs
BEGIN
    SELECT RAISE(ABORT, 'RULE-023: audit_logs is append-only and cannot be deleted');
END;

CREATE TABLE IF NOT EXISTS viewpoint_bookmarks (
    id TEXT PRIMARY KEY,
    object_id TEXT NOT NULL REFERENCES org_objects(id) ON DELETE CASCADE,
    name TEXT NOT NULL,
    state_json TEXT NOT NULL,
    created_by TEXT NOT NULL,
    created_at TEXT NOT NULL
);
"""


SCHEMA_VERSION = 12


def backup_database(path: Path, destination: Path) -> None:
    """Use SQLite online backup, including committed WAL pages. Never overwrite a file."""
    with closing(sqlite3.connect(path.resolve().as_uri() + "?mode=ro", uri=True)) as src:
        if src.execute("PRAGMA integrity_check").fetchone()[0] != "ok":
            raise RuntimeError("源数据库完整性校验失败")
        destination.parent.mkdir(parents=True, exist_ok=True)
        destination.touch(mode=0o600, exist_ok=False)
        with closing(sqlite3.connect(str(destination))) as dst:
            src.backup(dst)
            if dst.execute("PRAGMA integrity_check").fetchone()[0] != "ok":
                raise RuntimeError("备份完整性校验失败")


def _migrate(conn):
    # Stage accepted rows separately. Preserve pre-upgrade rows under their original batch.
    statements = [
        "ALTER TABLE quarantine_items ADD COLUMN actual_val REAL",
        "ALTER TABLE quarantine_items ADD COLUMN nominal REAL",
        "ALTER TABLE measurement_values ADD COLUMN nominal REAL",
        "ALTER TABLE measurement_values ADD COLUMN source_line INTEGER",
        "ALTER TABLE quarantine_items ADD COLUMN source_line INTEGER",
        "ALTER TABLE dimension_alerts ADD COLUMN verification_note TEXT NOT NULL DEFAULT ''",
        """CREATE TABLE tolerance_versions(
              id INTEGER PRIMARY KEY, point_id TEXT NOT NULL REFERENCES measurement_points(id) ON DELETE CASCADE,
              effective_at TEXT NOT NULL, upp_tol REAL, low_tol REAL, tol_type TEXT,
              reason TEXT NOT NULL, operator TEXT NOT NULL)""",
        "CREATE INDEX idx_tol_history ON tolerance_versions(point_id,effective_at,id)",
        """INSERT INTO tolerance_versions(point_id,effective_at,upp_tol,low_tol,tol_type,reason,operator)
           SELECT id,'',upp_tol,low_tol,tol_type,'升级基线，历史版本待核对','migration' FROM measurement_points""",
        """CREATE TRIGGER point_initial_tol AFTER INSERT ON measurement_points BEGIN
             INSERT INTO tolerance_versions(point_id,effective_at,upp_tol,low_tol,tol_type,reason,operator)
             VALUES(NEW.id,'',NEW.upp_tol,NEW.low_tol,NEW.tol_type,'初始公差','system');
           END""",
        "ALTER TABLE measurement_values ADD COLUMN tolerance_id INTEGER REFERENCES tolerance_versions(id)",
        """UPDATE measurement_values SET tolerance_id=(SELECT id FROM tolerance_versions t
            WHERE t.point_id=measurement_values.point_id)""",
        """CREATE TABLE staged_values(
            batch_id TEXT REFERENCES upload_batches(id), point_id TEXT REFERENCES measurement_points(id),
            vin TEXT, measure_time TEXT, shift TEXT, device_code TEXT, actual_val REAL, deviation REAL, nominal REAL, source_line INTEGER)""",
        """CREATE TABLE substitutions(
            previous_id INTEGER REFERENCES measurement_values(id),
            replacement_id INTEGER REFERENCES measurement_values(id),
            PRIMARY KEY(previous_id, replacement_id))""",
        """CREATE TABLE alert_events(
            alert_id TEXT REFERENCES dimension_alerts(id), value_id INTEGER REFERENCES measurement_values(id),
            severity TEXT NOT NULL, rule_desc TEXT NOT NULL, PRIMARY KEY(alert_id,value_id))""",
        """INSERT INTO alert_events
            SELECT a.id, MAX(m.id), a.severity, a.rule_desc FROM dimension_alerts a
            JOIN measurement_values m ON m.object_id=a.object_id AND m.point_id=a.point_id
            AND m.batch_id=a.batch_id AND m.vin=a.vin GROUP BY a.id HAVING COUNT(*)=1""",
        "ALTER TABLE alert_events ADD COLUMN rule_version TEXT NOT NULL DEFAULT 'legacy'",
        """CREATE VIEW committed_values AS SELECT v.* FROM measurement_values v
            JOIN upload_batches b ON b.id=v.batch_id AND b.status='Committed'""",
        """CREATE VIEW effective_values AS SELECT * FROM committed_values
            WHERE is_revoked=0 AND is_superseded=0""",
        """CREATE UNIQUE INDEX unique_reading ON measurement_values
            (object_id,device_code,vin,measure_time,remeasure_seq,point_id) WHERE is_revoked=0""",
        """CREATE UNIQUE INDEX unique_upload ON upload_batches(object_id,sha256)
            WHERE status IN ('Parsing','Quarantine','Committed')""",
        """CREATE UNIQUE INDEX unique_active_source ON measurement_values
               (object_id,vin,point_id,measure_time,device_code) WHERE is_revoked=0 AND source_line IS NOT NULL""",
        "CREATE INDEX idx_version ON measurement_values(object_id,vin,point_id,remeasure_seq)",
        """CREATE VIEW current_values AS SELECT v.* FROM effective_values v
            WHERE NOT EXISTS (SELECT 1 FROM effective_values n
                WHERE n.object_id=v.object_id AND n.vin=v.vin AND n.point_id=v.point_id
                AND (n.remeasure_seq>v.remeasure_seq OR (n.remeasure_seq=v.remeasure_seq AND n.id>v.id)))""",
        "CREATE INDEX idx_alert_value ON alert_events(value_id)",
        "CREATE INDEX idx_meas_batch ON measurement_values(batch_id)",
    ]
    for sql in statements:
        conn.execute(sql)
    for row in conn.execute("SELECT id,perms_json FROM roles WHERE id='qm_manager'"):
        perms = json.loads(row["perms_json"])
        if row["id"] == "qm_manager":
            perms["manageRbac"] = False
        conn.execute("UPDATE roles SET perms_json=? WHERE id=?", (json.dumps(perms), row["id"]))
    conn.execute("PRAGMA user_version=1")


def _install_v3(conn):
    conn.execute(
        """CREATE TABLE model_geometry(model_id TEXT PRIMARY KEY REFERENCES cad_models(id),
        center TEXT NOT NULL,factor REAL NOT NULL,parts TEXT NOT NULL)"""
    )
    conn.execute(
        """CREATE TABLE spatial_samples(batch_id TEXT REFERENCES upload_batches(id),
        source_line INTEGER, frame TEXT NOT NULL, x REAL NOT NULL, y REAL NOT NULL,z REAL NOT NULL,
        PRIMARY KEY(batch_id,source_line))"""
    )
    conn.execute(
        """CREATE TABLE monitoring(id INTEGER PRIMARY KEY CHECK(id=1), poll_seconds INTEGER,
        outlier_mult INTEGER,enabled INTEGER,destination TEXT,run_length INTEGER,window_n INTEGER,cpk_min REAL,pass_min REAL)"""
    )
    conn.execute("INSERT INTO monitoring VALUES(1,30,5,0,'',3,25,1.0,90)")
    for col in (
        "payload TEXT NOT NULL DEFAULT ''",
        "due_at REAL NOT NULL DEFAULT 0",
        "destination TEXT NOT NULL DEFAULT ''",
        "lease TEXT NOT NULL DEFAULT ''",
    ):
        conn.execute("ALTER TABLE webhook_deliveries ADD COLUMN " + col)
    conn.execute("CREATE INDEX idx_pending_delivery ON webhook_deliveries(status,destination,due_at)")
    conn.execute(
        """CREATE TABLE delivery_receipts(delivery_id INTEGER REFERENCES webhook_deliveries(id),
          received_at TEXT,status TEXT,result TEXT)"""
    )
    conn.execute("PRAGMA user_version=3")


def _install_v4(conn):
    # An object-wide pass rate has no point, tolerance or dimensional deviation.
    start = SCHEMA_SQL.index("CREATE TABLE IF NOT EXISTS dimension_alerts")
    ddl = SCHEMA_SQL[start:SCHEMA_SQL.index(";", start)]
    ddl = ddl.replace("IF NOT EXISTS dimension_alerts", "dimension_alerts_v4")
    ddl = ddl.replace("point_id TEXT NOT NULL", "point_id TEXT")
    for key in ("upp_tol", "low_tol", "deviation"):
        ddl = ddl.replace(key + " REAL NOT NULL", key + " REAL")
    conn.execute(ddl)
    conn.execute("ALTER TABLE dimension_alerts_v4 ADD COLUMN verification_note TEXT NOT NULL DEFAULT ''")
    columns = ",".join(row[1] for row in conn.execute("PRAGMA table_info(dimension_alerts_v4)"))
    conn.execute(f"INSERT INTO dimension_alerts_v4 ({columns}) SELECT {columns} FROM dimension_alerts")
    conn.execute("DROP TABLE dimension_alerts")
    conn.execute("ALTER TABLE dimension_alerts_v4 RENAME TO dimension_alerts")
    conn.execute("CREATE INDEX idx_alert_rule ON dimension_alerts(object_id,point_id,rule_type,status)")
    conn.execute("ALTER TABLE monitoring ADD COLUMN run_severity TEXT NOT NULL DEFAULT 'PURPLE'")
    conn.execute("ALTER TABLE monitoring ADD COLUMN batch_severity TEXT NOT NULL DEFAULT 'YELLOW'")
    conn.execute("""CREATE TABLE rule_hits(
        id INTEGER PRIMARY KEY, alert_id TEXT NOT NULL REFERENCES dimension_alerts(id),
        fingerprint TEXT NOT NULL UNIQUE, rule_type TEXT NOT NULL, metric REAL NOT NULL,
        threshold REAL NOT NULL, window_n INTEGER NOT NULL, vins TEXT NOT NULL, value_ids TEXT NOT NULL,
        detail TEXT NOT NULL, created_at TEXT NOT NULL)""")
    conn.execute("CREATE INDEX idx_rule_hits_alert ON rule_hits(alert_id,id)")
    conn.execute("PRAGMA user_version=4")


def _install_v5(conn):
    conn.execute("ALTER TABLE measurement_points ADD COLUMN normal_explicit INTEGER NOT NULL DEFAULT 0")
    # Older imports always wrote the schema default, even for X and Y.
    conn.execute("""UPDATE measurement_points SET normal_explicit=1
                    WHERE vec_i!=0 OR vec_j!=0 OR vec_k NOT IN (0,1)""")
    from engineering import normal
    for row in conn.execute("SELECT id,vec_i,vec_j,vec_k FROM measurement_points WHERE normal_explicit=1"):
        unit, changed = normal(row[1:])
        if changed:
            conn.execute("UPDATE measurement_points SET vec_i=?,vec_j=?,vec_k=? WHERE id=?", (*unit, row[0]))
    conn.execute("ALTER TABLE cad_models ADD COLUMN alignment_json TEXT")
    conn.execute("PRAGMA user_version=5")


def _install_v7(conn):
    for col in ("warning_pct REAL NOT NULL DEFAULT 75", "purple_pct REAL NOT NULL DEFAULT 150",
                "drift_enabled INTEGER NOT NULL DEFAULT 0", "drift_n INTEGER NOT NULL DEFAULT 6",
                "drift_delta REAL NOT NULL DEFAULT 0.1", "drift_severity TEXT NOT NULL DEFAULT 'YELLOW'",
                "rules_revision INTEGER NOT NULL DEFAULT 1"):
        conn.execute("ALTER TABLE monitoring ADD COLUMN " + col)
    conn.execute("""CREATE TABLE alert_profiles(
        level TEXT NOT NULL, target TEXT NOT NULL, area TEXT NOT NULL, kpc TEXT NOT NULL,
        enabled INTEGER NOT NULL CHECK(enabled IN (0,1)), params TEXT NOT NULL,
        updated_by TEXT NOT NULL, updated_at TEXT NOT NULL,
        PRIMARY KEY(level,target,area,kpc))""")
    conn.execute("PRAGMA user_version=7")


def _install_v8(conn):
    cols = {r[1] for r in conn.execute("PRAGMA table_info(org_objects)")}
    if "brand" not in cols:
        conn.execute("ALTER TABLE org_objects ADD COLUMN brand TEXT NOT NULL DEFAULT ''")
    if "org_unit_type" not in cols:
        conn.execute(
            "ALTER TABLE org_objects ADD COLUMN org_unit_type TEXT NOT NULL DEFAULT 'WORKSHOP' "
            "CHECK (org_unit_type IN ('WORKSHOP', 'SUPPLIER'))"
        )
    if "org_unit_name" not in cols:
        conn.execute("ALTER TABLE org_objects ADD COLUMN org_unit_name TEXT NOT NULL DEFAULT ''")
    demo_hierarchy = {
        "obj_biw_cmm": ("星辰汽车 (Nova Auto)", "WORKSHOP", "车身车间 (Body Shop)"),
        "obj_biw_vision": ("启航汽车 (Apex Mobility)", "WORKSHOP", "车身车间 (Body Shop)"),
        "obj_fvs_ext": ("启航汽车 (Apex Mobility)", "WORKSHOP", "总装车间 (Final Assembly)"),
        "obj_casting_arch": ("星辰汽车 (Nova Auto)", "SUPPLIER", "华东精工压铸示范有限公司"),
        "obj_engine_i4": ("猎户动力 (Orion Power)", "WORKSHOP", "发动机机加工车间"),
    }
    rows = conn.execute(
        "SELECT id, project_code, workshop, source_type, source_label, supplier_code, name, brand, org_unit_name "
        "FROM org_objects"
    ).fetchall()
    for row in rows:
        oid = row["id"]
        if oid in demo_hierarchy and (not row["brand"] or not row["org_unit_name"]):
            brand, utype, uname = demo_hierarchy[oid]
        else:
            brand = (row["brand"] or "").strip() or "默认品牌"
            is_sup = bool((row["supplier_code"] or "").strip()) or row["source_type"] == "COMPONENT"
            utype = "SUPPLIER" if is_sup else "WORKSHOP"
            uname = (row["org_unit_name"] or "").strip() or (
                (row["source_label"] or row["workshop"] or "").strip() if is_sup else (row["workshop"] or "").strip()
            ) or ("外协供应商" if is_sup else "车身车间")
        bc = f"{brand} / {row['project_code']} / {uname} / {row['name']}"
        conn.execute(
            "UPDATE org_objects SET brand=?, org_unit_type=?, org_unit_name=?, breadcrumb=? WHERE id=?",
            (brand, utype, uname, bc, oid),
        )
    conn.execute("PRAGMA user_version=8")


def _dict_code_for(prefix: str, value: str, known: Dict[str, str]) -> str:
    text = (value or "").strip()
    if text in known:
        return known[text]
    cleaned = "".join(ch if (ch.isascii() and (ch.isalnum() or ch in "-_")) else "-" for ch in text).strip("-").upper()
    while "--" in cleaned:
        cleaned = cleaned.replace("--", "-")
    if cleaned and len(cleaned) >= 2 and any(ch.isalnum() for ch in cleaned):
        return cleaned[:48]
    return f"{prefix}-{hashlib.sha1(text.encode('utf-8')).hexdigest()[:6].upper()}"


def _install_v9(conn: sqlite3.Connection) -> None:
    """Upgrade v8 -> v9: add Data Dictionary table (6 org types) & manageDictionary perm, backfill from org_objects."""
    conn.execute("""
        CREATE TABLE IF NOT EXISTS dict_items (
            id TEXT PRIMARY KEY,
            dict_type TEXT NOT NULL CHECK (dict_type IN ('BRAND', 'PROJECT', 'PLANT', 'WORKSHOP', 'SUPPLIER', 'PRODUCTION_LINE')),
            code TEXT NOT NULL,
            label TEXT NOT NULL,
            parent_code TEXT NOT NULL DEFAULT '',
            extra_json TEXT NOT NULL DEFAULT '{}',
            sort_order INTEGER NOT NULL DEFAULT 100,
            status TEXT NOT NULL DEFAULT 'ACTIVE' CHECK (status IN ('ACTIVE', 'DISABLED')),
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL,
            UNIQUE(dict_type, code)
        )
    """)
    conn.execute("CREATE INDEX IF NOT EXISTS idx_dict_type_status ON dict_items(dict_type, status, sort_order, code)")

    # Backfill manageDictionary permission into existing roles
    for role in conn.execute("SELECT id, perms_json FROM roles").fetchall():
        perms = json.loads(role["perms_json"] or "{}")
        if "manageDictionary" not in perms:
            perms["manageDictionary"] = role["id"] in ("admin", "dqe", "qm_manager")
            conn.execute("UPDATE roles SET perms_json=? WHERE id=?", (json.dumps(perms), role["id"]))

    known_brands = {
        "星辰汽车 (Nova Auto)": "NOVA",
        "启航汽车 (Apex Mobility)": "APEX",
        "猎户动力 (Orion Power)": "ORION",
    }
    known_plants = {
        "示范一工厂 (PLT-A1)": "PLT-A1",
        "示范动力工厂 (PLT-PT1)": "PLT-PT1",
        "动力总成工厂（演示）": "PLT-PT1",
    }
    known_lines = {
        "BIW-01": "焊装主线 BIW-01",
        "BIW-02": "焊装视觉线 BIW-02",
        "FA-01": "总装主线 FA-01",
        "ENG-01": "发动机机加工一线 ENG-01",
    }
    known_workshops = {
        "车身车间 (Body Shop)": "WS-BODY",
        "总装车间 (Final Assembly)": "WS-FINAL",
        "冲压车间 (Stamping)": "WS-STAMP",
        "涂装车间 (Paint Shop)": "WS-PAINT",
        "发动机机加工车间": "WS-ENGINE",
    }

    now = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    order_counter = {"BRAND": 10, "PROJECT": 10, "PLANT": 10, "WORKSHOP": 10, "SUPPLIER": 10, "PRODUCTION_LINE": 10}
    code_by_label: Dict[tuple, str] = {}

    def ensure_item(dtype: str, code: str, label: str, parent_code: str = "", extra: Dict[str, Any] = None) -> str:
        existing = conn.execute(
            "SELECT code FROM dict_items WHERE dict_type=? AND (code=? OR (label=? AND parent_code=?)) LIMIT 1",
            (dtype, code, label, parent_code),
        ).fetchone()
        if existing:
            code_by_label[(dtype, label)] = existing["code"]
            return existing["code"]
        item_id = f"di_{dtype.lower()[:4]}_{hashlib.sha1(f'{dtype}:{code}'.encode('utf-8')).hexdigest()[:8]}"
        sort_val = order_counter[dtype]
        order_counter[dtype] += 10
        conn.execute(
            """INSERT OR IGNORE INTO dict_items
               (id, dict_type, code, label, parent_code, extra_json, sort_order, status, created_at, updated_at)
               VALUES (?, ?, ?, ?, ?, ?, ?, 'ACTIVE', ?, ?)""",
            (item_id, dtype, code, label, parent_code, json.dumps(extra or {}, ensure_ascii=False), sort_val, now, now),
        )
        code_by_label[(dtype, label)] = code
        return code

    rows = conn.execute(
        "SELECT brand, project_code, project_name, vehicle, plant, org_unit_type, org_unit_name, supplier_code, production_line "
        "FROM org_objects ORDER BY id"
    ).fetchall()
    for row in rows:
        brand_label = (row["brand"] or "").strip()
        brand_code = ""
        if brand_label:
            brand_code = ensure_item("BRAND", _dict_code_for("BRD", brand_label, known_brands), brand_label)
        pcode = (row["project_code"] or "").strip()
        pname = (row["project_name"] or pcode).strip()
        veh = (row["vehicle"] or pname).strip()
        if pcode:
            ensure_item("PROJECT", pcode, pname, parent_code=brand_code, extra={"vehicle": veh})
        plant_label = (row["plant"] or "").strip()
        plant_code = ""
        if plant_label:
            plant_code = ensure_item("PLANT", _dict_code_for("PLT", plant_label, known_plants), plant_label)
        utype = (row["org_unit_type"] or "WORKSHOP").upper()
        uname = (row["org_unit_name"] or "").strip()
        ws_code = ""
        if utype == "SUPPLIER" and uname:
            scode = (row["supplier_code"] or "").strip() or _dict_code_for("SUP", uname, {})
            ensure_item("SUPPLIER", scode, uname)
        elif uname:
            ws_code = ensure_item("WORKSHOP", _dict_code_for("WS", uname, known_workshops), uname, parent_code=plant_code)
            line_val = (row["production_line"] or "").strip()
            if line_val:
                ensure_item("PRODUCTION_LINE", line_val, known_lines.get(line_val, line_val), parent_code=ws_code)

    conn.execute("PRAGMA user_version=9")


def _install_v10(conn: sqlite3.Connection) -> None:
    """Upgrade v9 -> v10: Quality Ontology fusion (11 entity types across 3 domains + ontology_links + alert ontology codes)."""
    # 1. Expand dict_items CHECK constraint to cover all 3 domains (11 entity types)
    conn.execute("""
        CREATE TABLE dict_items_v10 (
            id TEXT PRIMARY KEY,
            dict_type TEXT NOT NULL CHECK (dict_type IN (
                'BRAND', 'PROJECT', 'PLANT', 'WORKSHOP', 'SUPPLIER', 'PRODUCTION_LINE',
                'BODY_AREA', 'FIXTURE_RPS',
                'FAILURE_MODE', 'ROOT_CAUSE', 'ACTION_TEMPLATE'
            )),
            code TEXT NOT NULL,
            label TEXT NOT NULL,
            parent_code TEXT NOT NULL DEFAULT '',
            extra_json TEXT NOT NULL DEFAULT '{}',
            sort_order INTEGER NOT NULL DEFAULT 100,
            status TEXT NOT NULL DEFAULT 'ACTIVE' CHECK (status IN ('ACTIVE', 'DISABLED')),
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL,
            UNIQUE(dict_type, code)
        )
    """)
    conn.execute("""
        INSERT INTO dict_items_v10 (id, dict_type, code, label, parent_code, extra_json, sort_order, status, created_at, updated_at)
        SELECT id, dict_type, code, label, parent_code, extra_json, sort_order, status, created_at, updated_at
        FROM dict_items
    """)
    conn.execute("DROP TABLE dict_items")
    conn.execute("ALTER TABLE dict_items_v10 RENAME TO dict_items")
    conn.execute("CREATE INDEX IF NOT EXISTS idx_dict_type_status ON dict_items(dict_type, status, sort_order, code)")

    # 2. Semantic Ontology Links table (directed weighted edges across dict entities, objects, points, functional dims)
    conn.execute("""
        CREATE TABLE IF NOT EXISTS ontology_links (
            id TEXT PRIMARY KEY,
            src_kind TEXT NOT NULL CHECK (src_kind IN ('DICT', 'OBJECT', 'POINT', 'FUNC_DIM')),
            src_type TEXT NOT NULL,
            src_id TEXT NOT NULL,
            relation TEXT NOT NULL CHECK (relation IN ('CONTROLLED_BY', 'AFFECTS', 'CAUSED_BY', 'MITIGATED_BY', 'BELONGS_TO_AREA')),
            dst_kind TEXT NOT NULL CHECK (dst_kind IN ('DICT', 'OBJECT', 'POINT', 'FUNC_DIM')),
            dst_type TEXT NOT NULL,
            dst_id TEXT NOT NULL,
            weight REAL NOT NULL DEFAULT 1.0,
            hit_count INTEGER NOT NULL DEFAULT 0,
            note TEXT NOT NULL DEFAULT '',
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL,
            UNIQUE(src_kind, src_type, src_id, relation, dst_kind, dst_type, dst_id)
        )
    """)
    conn.execute("CREATE INDEX IF NOT EXISTS idx_onto_src ON ontology_links(src_kind, src_type, src_id)")
    conn.execute("CREATE INDEX IF NOT EXISTS idx_onto_dst ON ontology_links(dst_kind, dst_type, dst_id)")
    conn.execute("CREATE INDEX IF NOT EXISTS idx_onto_rel ON ontology_links(relation)")

    # 3. Normalized sidecar table for alert ontology attribution (keeps dimension_alerts schema untouched)
    conn.execute("""
        CREATE TABLE IF NOT EXISTS alert_ontology (
            alert_id TEXT PRIMARY KEY REFERENCES dimension_alerts(id) ON DELETE CASCADE,
            failure_mode_code TEXT NOT NULL DEFAULT '',
            root_cause_code TEXT NOT NULL DEFAULT '',
            action_template_code TEXT NOT NULL DEFAULT '',
            updated_at TEXT NOT NULL
        )
    """)

    # 4. Seed rich automotive Quality Ontology ONLY when demo objects exist (keep blank persistent DBs 100% clean!)
    has_demo_biw = conn.execute("SELECT 1 FROM org_objects WHERE id='obj_biw_cmm'").fetchone()
    if has_demo_biw:
        from dictionary_service import seed_demo_ontology
        seed_demo_ontology(conn)

    conn.execute("PRAGMA user_version=10")


def _install_v11(conn: sqlite3.Connection) -> None:
    """Upgrade v10 -> v11: add AI Workbench settings, per-user sessions & grounded message history."""
    conn.execute("""
        CREATE TABLE IF NOT EXISTS ai_settings (
            id INTEGER PRIMARY KEY CHECK (id = 1),
            provider TEXT NOT NULL DEFAULT 'BUILTIN' CHECK (provider IN ('BUILTIN', 'OPENAI_COMPATIBLE')),
            base_url TEXT NOT NULL DEFAULT '',
            model_name TEXT NOT NULL DEFAULT '',
            api_key TEXT NOT NULL DEFAULT '',
            temperature REAL NOT NULL DEFAULT 0.2,
            timeout_sec INTEGER NOT NULL DEFAULT 30,
            updated_by TEXT NOT NULL DEFAULT '',
            updated_at TEXT NOT NULL
        )
    """)
    now = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    conn.execute(
        """INSERT OR IGNORE INTO ai_settings
           (id, provider, base_url, model_name, api_key, temperature, timeout_sec, updated_by, updated_at)
           VALUES (1, 'BUILTIN', '', '', '', 0.2, 30, 'system', ?)""",
        (now,),
    )
    conn.execute("""
        CREATE TABLE IF NOT EXISTS ai_sessions (
            id TEXT PRIMARY KEY,
            username TEXT NOT NULL,
            title TEXT NOT NULL,
            object_id TEXT NOT NULL DEFAULT '',
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL
        )
    """)
    conn.execute("CREATE INDEX IF NOT EXISTS idx_ai_sessions_user ON ai_sessions(username, updated_at DESC)")
    conn.execute("""
        CREATE TABLE IF NOT EXISTS ai_messages (
            id TEXT PRIMARY KEY,
            session_id TEXT NOT NULL REFERENCES ai_sessions(id) ON DELETE CASCADE,
            role TEXT NOT NULL CHECK (role IN ('user', 'assistant')),
            content TEXT NOT NULL,
            cards_json TEXT NOT NULL DEFAULT '[]',
            actions_json TEXT NOT NULL DEFAULT '[]',
            tool_trace_json TEXT NOT NULL DEFAULT '[]',
            engine_mode TEXT NOT NULL DEFAULT 'BUILTIN',
            created_at TEXT NOT NULL
        )
    """)
    conn.execute("CREATE INDEX IF NOT EXISTS idx_ai_messages_session ON ai_messages(session_id, created_at ASC)")
    conn.execute("PRAGMA user_version=11")


def _install_v12(conn: sqlite3.Connection, seed_demo: bool = False) -> None:
    """Upgrade v11 -> v12: Process Events, BOM Attribution, MSA Studies, and Baseline Lock."""
    conn.execute("""
        CREATE TABLE IF NOT EXISTS process_events (
            id TEXT PRIMARY KEY,
            object_id TEXT NOT NULL REFERENCES org_objects(id) ON DELETE CASCADE,
            event_type TEXT NOT NULL CHECK (event_type IN (
                'DIE_CHANGE', 'COIL_BATCH', 'FIXTURE_ADJUST', 'ELECTRODE_DRESS',
                'PM_MAINT', 'PROCESS_PARAM', 'SUPPLIER_LOT', 'OTHER'
            )),
            title TEXT NOT NULL,
            event_time TEXT NOT NULL,
            vin TEXT NOT NULL DEFAULT '',
            area TEXT NOT NULL DEFAULT '',
            station_code TEXT NOT NULL DEFAULT '',
            description TEXT NOT NULL DEFAULT '',
            operator TEXT NOT NULL DEFAULT '',
            created_at TEXT NOT NULL
        )
    """)
    conn.execute("CREATE INDEX IF NOT EXISTS idx_process_events_obj_time ON process_events(object_id, event_time)")

    obj_cols = {r[1] for r in conn.execute("PRAGMA table_info(org_objects)")}
    if "parent_object_id" not in obj_cols:
        conn.execute("ALTER TABLE org_objects ADD COLUMN parent_object_id TEXT NOT NULL DEFAULT ''")

    conn.execute("""
        CREATE TABLE IF NOT EXISTS bom_feature_links (
            id TEXT PRIMARY KEY,
            parent_object_id TEXT NOT NULL REFERENCES org_objects(id) ON DELETE CASCADE,
            parent_point_id TEXT NOT NULL,
            child_object_id TEXT NOT NULL REFERENCES org_objects(id) ON DELETE CASCADE,
            child_point_id TEXT NOT NULL,
            relation_type TEXT NOT NULL DEFAULT 'DIRECT_TRANSFER' CHECK (relation_type IN (
                'DIRECT_TRANSFER', 'DATUM_RPS', 'STACKUP', 'MATING_GAP'
            )),
            weight_hint REAL NOT NULL DEFAULT 1.0,
            notes TEXT NOT NULL DEFAULT '',
            created_by TEXT NOT NULL DEFAULT '',
            created_at TEXT NOT NULL,
            UNIQUE(parent_object_id, parent_point_id, child_object_id, child_point_id)
        )
    """)
    conn.execute("CREATE INDEX IF NOT EXISTS idx_bom_links_parent ON bom_feature_links(parent_object_id, parent_point_id)")

    conn.execute("""
        CREATE TABLE IF NOT EXISTS msa_studies (
            id TEXT PRIMARY KEY,
            object_id TEXT NOT NULL REFERENCES org_objects(id) ON DELETE CASCADE,
            point_id TEXT NOT NULL DEFAULT '',
            point_code TEXT NOT NULL DEFAULT '',
            study_type TEXT NOT NULL CHECK (study_type IN ('GRR', 'BILATERAL_BIAS')),
            title TEXT NOT NULL,
            tolerance_span REAL NOT NULL DEFAULT 1.6,
            unit TEXT NOT NULL DEFAULT 'mm',
            raw_data_json TEXT NOT NULL,
            result_json TEXT NOT NULL,
            verdict TEXT NOT NULL CHECK (verdict IN ('PASS', 'MARGINAL', 'FAIL')),
            created_by TEXT NOT NULL DEFAULT '',
            created_at TEXT NOT NULL
        )
    """)
    conn.execute("CREATE INDEX IF NOT EXISTS idx_msa_studies_obj ON msa_studies(object_id, created_at DESC)")

    conn.execute("""
        CREATE TABLE IF NOT EXISTS baseline_snapshots (
            id TEXT PRIMARY KEY,
            object_id TEXT NOT NULL REFERENCES org_objects(id) ON DELETE CASCADE,
            baseline_code TEXT NOT NULL,
            title TEXT NOT NULL,
            cad_model_id TEXT NOT NULL DEFAULT '',
            cad_version TEXT NOT NULL DEFAULT '',
            point_count INTEGER NOT NULL DEFAULT 0,
            fd_count INTEGER NOT NULL DEFAULT 0,
            spec_hash TEXT NOT NULL,
            snapshot_json TEXT NOT NULL,
            status TEXT NOT NULL DEFAULT 'LOCKED' CHECK (status IN ('LOCKED', 'SUPERSEDED')),
            notes TEXT NOT NULL DEFAULT '',
            created_by TEXT NOT NULL DEFAULT '',
            created_at TEXT NOT NULL,
            UNIQUE(object_id, baseline_code)
        )
    """)
    conn.execute("CREATE INDEX IF NOT EXISTS idx_baseline_obj ON baseline_snapshots(object_id, created_at DESC)")

    batch_cols = {r[1] for r in conn.execute("PRAGMA table_info(upload_batches)")}
    if "baseline_id" not in batch_cols:
        conn.execute("ALTER TABLE upload_batches ADD COLUMN baseline_id TEXT NOT NULL DEFAULT ''")

    has_demo_obj = conn.execute(
        "SELECT 1 FROM org_objects WHERE id IN ('obj_biw_cmm', 'obj_fvs_ext', 'obj_casting_arch') LIMIT 1"
    ).fetchone()
    if seed_demo or has_demo_obj:
        from metrology_advanced import seed_demo_v12
        seed_demo_v12(conn)

    conn.execute("PRAGMA user_version=12")


def init_db(db_path: Path, seed: bool = False) -> sqlite3.Connection:
    conn = get_connection(db_path)
    try:
        version = conn.execute("PRAGMA user_version").fetchone()[0]
        tables = {r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")}
        if version > SCHEMA_VERSION:
            raise RuntimeError("数据库版本高于当前程序，已停止升级")
        if tables:
            required = {
                "roles",
                "users",
                "org_objects",
                "measurement_points",
                "measurement_values",
                "quarantine_items",
                "upload_batches",
                "dimension_alerts",
                "audit_logs",
            }
            cols = {r[1] for r in conn.execute("PRAGMA table_info(org_objects)")}
            if not required <= tables or not {"project_code", "default_interface_type"} <= cols:
                raise RuntimeError("未识别的旧版数据库，请先备份并核对结构，原库已保留")
        if version >= 1:
            if not {"staged_values", "tolerance_versions", "alert_events", "substitutions"} <= tables:
                raise RuntimeError("版本号与表结构不匹配，原库已保留")
        if version >= 2 and "sample_index" not in tables:
            raise RuntimeError("样本索引缺失，原库已保留")
        if version >= 3:
            if not {"model_geometry", "spatial_samples", "monitoring", "delivery_receipts"} <= tables:
                raise RuntimeError("数据库版本与表结构不匹配，原库已保留")
        if version >= 4:
            if "rule_hits" not in tables or "batch_severity" not in {r[1] for r in conn.execute("PRAGMA table_info(monitoring)")}:
                raise RuntimeError("预警规则结构缺失，原库已保留")
        if version >= 5:
            if ("normal_explicit" not in {c[1] for c in conn.execute("PRAGMA table_info(measurement_points)")}
                    or "alignment_json" not in {c[1] for c in conn.execute("PRAGMA table_info(cad_models)")}):
                raise RuntimeError("三维工程数据结构缺失，原库已保留")
        if version >= 6:
            if "production_line" not in cols:
                raise RuntimeError("产线结构缺失，原库已保留")
        if version >= 7:
            rule_cols = {c[1] for c in conn.execute("PRAGMA table_info(monitoring)")}
            if "alert_profiles" not in tables or not {"rules_revision", "warning_pct", "purple_pct",
                    "drift_enabled", "drift_n", "drift_delta", "drift_severity"} <= rule_cols:
                raise RuntimeError("报警规则中心结构缺失，原库已保留")
        if version >= 8:
            if not {"brand", "org_unit_type", "org_unit_name"} <= cols:
                raise RuntimeError("品牌与组织层级结构缺失，原库已保留")
        if version >= 9:
            if "dict_items" not in tables:
                raise RuntimeError("数据字典表结构缺失，原库已保留")
        if version >= 10:
            if "ontology_links" not in tables:
                raise RuntimeError("质量本体关系表结构缺失，原库已保留")
        if version >= 11:
            if not {"ai_settings", "ai_sessions", "ai_messages"} <= tables:
                raise RuntimeError("辅助分析工作台表结构缺失，原库已保留")
        if version == SCHEMA_VERSION:
            if not {"process_events", "bom_feature_links", "msa_studies", "baseline_snapshots"} <= tables:
                raise RuntimeError("工艺事件、定责或MSA基线表结构缺失，原库已保留")
            conn.execute("PRAGMA journal_mode = WAL")
            return conn
        if tables:
            stamp = datetime.now().strftime("%Y%m%d-%H%M%S-%f")
            backup_database(db_path, db_path.with_name(db_path.name + "." + stamp + ".bak"))
        # SQLite requires a table rebuild for nullable aggregate fields. Check all references
        # before committing, then restore enforcement before returning this connection.
        conn.execute("PRAGMA foreign_keys = OFF")
        if version == 0:
            conn.executescript("BEGIN IMMEDIATE;\n" + SCHEMA_SQL)
            if not tables:
                seed_database(conn, demo=seed)
            _migrate(conn)
            if seed and not tables:
                conn.execute(
                    "UPDATE quarantine_items SET actual_val=raw_value,nominal=0 WHERE batch_id='BAT-20261215-Q03'"
                )
            conn.execute("DELETE FROM functional_dim_values")
        else:
            conn.execute("BEGIN IMMEDIATE")
        from measurement_window import install_index

        if version < 2:
            install_index(conn)
        if version < 3:
            _install_v3(conn)
        if version < 4:
            _install_v4(conn)
        if version < 5:
            _install_v5(conn)
        if version < 6:
            conn.execute("ALTER TABLE org_objects ADD COLUMN production_line TEXT NOT NULL DEFAULT ''")
            conn.execute("PRAGMA user_version=6")
        if version < 7:
            _install_v7(conn)
        if version < 8:
            _install_v8(conn)
        if seed and not tables:
            conn.executemany("UPDATE org_objects SET production_line=? WHERE id=?", [
                ("BIW-01", "obj_biw_cmm"), ("BIW-02", "obj_biw_vision"),
                ("FA-01", "obj_fvs_ext"), ("CAST-01", "obj_casting_arch"),
            ])
            from engine_demo import install
            install(conn)
        if version < 9:
            _install_v9(conn)
        if version < 10:
            _install_v10(conn)
        if version < 11:
            _install_v11(conn)
        if version < 12:
            _install_v12(conn, seed_demo=bool(seed and not tables))
        if conn.execute("PRAGMA foreign_key_check").fetchone():
            raise RuntimeError("数据库升级外键检查未通过，已回滚")
        conn.commit()
        conn.execute("PRAGMA foreign_keys = ON")
        conn.execute("PRAGMA journal_mode = WAL")
        return conn
    except BaseException:
        conn.rollback()
        conn.close()
        raise


def seed_database(conn: sqlite3.Connection, demo: bool = True) -> None:
    """Populate realistic 4-scenario automotive dimensional quality seed data with RBAC roles & ledger."""
    now = "2026-12-15 10:00:00"

    # 1. Roles & Granular Feature Permissions
    roles_seed = [
        (
            "dqe", "尺寸工程师 (DQE)", "负责整车与零部件 3D 尺寸分析、测点主数据、自定义功能尺寸及测量文件核准",
            {
                "view3d": True, "viewAnalytics": True, "editFuncDim": True, "ackAlert": True,
                "disposeAlert": True, "approveMrbClosePurple": False, "reopenAlert": False,
                "upload": True, "resolveQuarantine": True, "rollbackBatch": True,
                "editMasterData": True, "manageDictionary": True, "editColorScale": True, "manageRbac": False, "viewAudit": False,
            },
        ),
        (
            "cmm", "CMM 测量员", "负责三坐标测量室批量上传测量报告及异常隔离区编码映射",
            {
                "view3d": True, "viewAnalytics": True, "editFuncDim": False, "ackAlert": False,
                "disposeAlert": False, "approveMrbClosePurple": False, "reopenAlert": False,
                "upload": True, "resolveQuarantine": True, "rollbackBatch": False,
                "editMasterData": False, "manageDictionary": False, "editColorScale": False, "manageRbac": False, "viewAudit": False,
            },
        ),
        (
            "shop_qa", "焊装车间质量班组长", "盯防安灯大屏预警，认领超差报警并提交返工/复测/MRB 处置",
            {
                "view3d": True, "viewAnalytics": True, "editFuncDim": False, "ackAlert": True,
                "disposeAlert": True, "approveMrbClosePurple": False, "reopenAlert": False,
                "upload": False, "resolveQuarantine": False, "rollbackBatch": False,
                "editMasterData": False, "manageDictionary": False, "editColorScale": False, "manageRbac": False, "viewAudit": False,
            },
        ),
        (
            "qm_manager", "质量经理 / 总监", "具备紫警关闭/MRB 特采 SoD 终审权、反关闭重开权与审计追溯权限",
            {
                "view3d": True, "viewAnalytics": True, "editFuncDim": True, "ackAlert": True,
                "disposeAlert": True, "approveMrbClosePurple": True, "reopenAlert": True,
                "upload": True, "resolveQuarantine": True, "rollbackBatch": True,
                "editMasterData": True, "manageDictionary": True, "editColorScale": True, "manageRbac": True, "viewAudit": True,
            },
        ),
        (
            "sqe", "外协 SQE (供应商只读)", "仅可查看被授权供应商零部件的 3D 与统计分析，严格隔离整车数据",
            {
                "view3d": True, "viewAnalytics": True, "editFuncDim": False, "ackAlert": False,
                "disposeAlert": False, "approveMrbClosePurple": False, "reopenAlert": False,
                "upload": False, "resolveQuarantine": False, "rollbackBatch": False,
                "editMasterData": False, "manageDictionary": False, "editColorScale": False, "manageRbac": False, "viewAudit": False,
            },
        ),
        (
            "admin", "平台系统管理员", "全功能系统治理、用户/角色功能权限配置与不可变合规审计查阅",
            {p["key"]: True for p in FEATURE_PERMISSIONS},
        ),
    ]
    for r in roles_seed:
        conn.execute(
            "INSERT INTO roles (id, name, description, perms_json, is_builtin, updated_at) VALUES (?, ?, ?, ?, 1, ?)",
            (r[0], r[1], r[2], json.dumps(r[3]), now),
        )

    # 2. Users bound to Roles + Data Scope
    users_seed = [
        ("dqe.demo", "1001", "林工 (DQE)", "dqe", "示范基地 / 焊装、总装及动力总成", ["obj_biw_cmm", "obj_biw_vision", "obj_fvs_ext", "obj_casting_arch"]),
        ("cmm.demo", "1002", "测量工程师 (CMM)", "cmm", "示范基地 / 三坐标测量室", ["obj_biw_cmm", "obj_biw_vision", "obj_casting_arch"]),
        ("qa.demo", "1003", "焊装质量班长 (QA)", "shop_qa", "示范基地 / Body Shop 焊装车间", ["obj_biw_cmm", "obj_biw_vision", "obj_fvs_ext"]),
        ("qm.demo", "1004", "质量经理 (QM)", "qm_manager", "全基地 / 全项目", ["obj_biw_cmm", "obj_biw_vision", "obj_fvs_ext", "obj_casting_arch"]),
        ("sqe.demo", "S101", "外协工程师 (SQE)", "sqe", "仅授权: 华东精工压铸示范有限公司", ["obj_casting_arch"]),
        ("sys.admin", "0001", "系统管理员", "admin", "集团全域", ["obj_biw_cmm", "obj_biw_vision", "obj_fvs_ext", "obj_casting_arch"]),
    ]
    if not demo:
        users_seed = [(*u[:-1], []) for u in users_seed if u[3] == "admin"]
    pw_hash = hash_password("dqms2026" if demo else secrets.token_hex(32))
    for u in users_seed:
        conn.execute(
            """INSERT INTO users (username, emp_no, display_name, role_id, password_hash,
               scope_label, allowed_object_ids_json, status, created_at)
               VALUES (?, ?, ?, ?, ?, ?, ?, 'ACTIVE', ?)""",
            (u[0], u[1], u[2], u[3], pw_hash, u[4], json.dumps(u[5]), now),
        )

    # 3. Gradient Color Scales
    color_scales = [
        (
            "cs_tol_pct", "主机厂标准五级梯度色差 (公差占比%)", "TOL_PCT",
            "以 |偏差|/公差带半宽 百分比分级，统一驱动 3D 测点、地毯图、悬浮卡片与黄/红/紫报警徽标",
            [
                {"label": "优良 (≤50%)", "min": 0, "max": 50, "color": "#16a34a", "textColor": "#ffffff", "level": "OK"},
                {"label": "合格 (50~75%)", "min": 50, "max": 75, "color": "#84cc16", "textColor": "#1e293b", "level": "OK"},
                {"label": "黄色预警 (75~100%)", "min": 75, "max": 100, "color": "#facc15", "textColor": "#1e293b", "level": "YELLOW"},
                {"label": "红色超差 (100~150%)", "min": 100, "max": 150, "color": "#ef4444", "textColor": "#ffffff", "level": "RED"},
                {"label": "紫色严重超差 (>150%)", "min": 150, "max": 9999, "color": "#9333ea", "textColor": "#ffffff", "level": "PURPLE"},
            ],
            1, 1,
        ),
        (
            "cs_abs_mm", "绝对偏差梯度方案 (mm)", "ABS_MM",
            "按实测绝对偏差值（mm）着色，快速定位物理大偏差区域",
            [
                {"label": "≤0.30 mm", "min": 0, "max": 0.3, "color": "#15803d", "textColor": "#ffffff", "level": "OK"},
                {"label": "0.30~0.60 mm", "min": 0.3, "max": 0.6, "color": "#65a30d", "textColor": "#ffffff", "level": "OK"},
                {"label": "0.60~1.00 mm", "min": 0.6, "max": 1.0, "color": "#eab308", "textColor": "#1e293b", "level": "YELLOW"},
                {"label": "1.00~1.50 mm", "min": 1.0, "max": 1.5, "color": "#dc2626", "textColor": "#ffffff", "level": "RED"},
                {"label": ">1.50 mm", "min": 1.5, "max": 9999, "color": "#7e22ce", "textColor": "#ffffff", "level": "PURPLE"},
            ],
            0, 1,
        ),
        (
            "cs_cpk", "过程能力梯度方案 (Cpk)", "CPK",
            "按 AIAG-VDA 过程能力指数 Cpk 分级着色，用于 3D 能力全景与 SPC 排行",
            [
                {"label": "优秀 (Cpk ≥ 1.67)", "min": 1.67, "max": 99, "color": "#16a34a", "textColor": "#ffffff", "level": "OK"},
                {"label": "达标 (1.33~1.67)", "min": 1.33, "max": 1.67, "color": "#84cc16", "textColor": "#1e293b", "level": "OK"},
                {"label": "预警 (1.00~1.33)", "min": 1.0, "max": 1.33, "color": "#facc15", "textColor": "#1e293b", "level": "YELLOW"},
                {"label": "不足 (< 1.00)", "min": -99, "max": 1.0, "color": "#ef4444", "textColor": "#ffffff", "level": "RED"},
            ],
            0, 1,
        ),
    ]
    for cs in color_scales:
        conn.execute(
            """INSERT INTO color_scales (id, name, metric_type, description, bands_json, is_default, is_builtin, updated_at)
               VALUES (?, ?, ?, ?, ?, ?, ?, ?)""",
            (cs[0], cs[1], cs[2], cs[3], json.dumps(cs[4], ensure_ascii=False), cs[5], cs[6], now),
        )

    if not demo:
        return

    # 4. Project -> Measurement Object Ledger (with per-object default CMM interface & point baseline file)
    objects_seed = [
        ("obj_biw_cmm", "PRJ-NOVA-S1", "Nova-S1 整车项目", "示范一工厂 (PLT-A1)", "Body Shop 焊装车间", "Nova-S1",
         "CMM", "CMM-BIW", "BIW 白车身总成", "Nova-S1 / Body Shop / CMM-BIW / BIW", "物理产品(CMM)", "biw",
         "QDAS_DFQ", "Nova_S1_BIW_Points_v2.1.csv", "2026-12-01 09:30", None, "cs_tol_pct", ["pt_biw_01"]),
        ("obj_biw_vision", "PRJ-APEX-X2", "Apex-X2 换代项目", "示范一工厂 (PLT-A1)", "Body Shop 焊装车间", "Apex-X2",
         "VISION", "Vision-BIW", "Vision-BIW 在线白车身", "Apex-X2 / Body Shop / Vision-BIW / Vision-BIW", "FINISHING LINE", "biw",
         "ZEISS_CALYPSO", "Apex_X2_Vision_BIW_Points.csv", "2026-12-04 16:50", None, "cs_tol_pct", ["pt_vis_01"]),
        ("obj_fvs_ext", "PRJ-APEX-X2", "Apex-X2 换代项目", "示范一工厂 (PLT-A1)", "Final Assembly 总装车间", "Apex-X2",
         "FVS", "FVS&BVS", "APEX-FVS-EXT 整车外观间隙面差", "Apex-X2 / Final / FVS&BVS / APEX-FVS-EXT", "APEX-FVS-EXT", "exterior",
         "POLYWORKS_INSPECTOR", "Apex_X2_FVS_GapFlush_Points.csv", "2026-12-08 11:25", None, "cs_tol_pct",
         ["pt_fvs_01", "pt_fvs_02", "pt_fvs_03", "pt_fvs_04"]),
        ("obj_casting_arch", "PRJ-NOVA-P3", "Nova-P3 平台项目", "示范一工厂 (PLT-A1)", "Outsourced Part 外协零部件", "Nova-P3",
         "COMPONENT", "华东精工压铸示范有限公司", "P0202707 CASTING - RR WHEEL ARCH RH",
         "Nova-P3 / Outsourced Part / 华东精工压铸示范有限公司 / P0202707 CASTING - RR WHEEL ARCH RH",
         "CASTING - RR WHEEL ARCH RH", "casting", "METROLOG_X4", "P0202707_Casting_Points_v1.2.csv",
         "2026-12-06 10:15", "SUP-CAST-01", "cs_tol_pct", ["pt_cst_01"]),
    ]
    for o in objects_seed:
        conn.execute(
            """INSERT INTO org_objects (id, project_code, project_name, plant, workshop, vehicle, source_type,
               source_label, name, breadcrumb, tree_group_name, mesh_type, default_interface_type,
               point_file_name, point_file_updated_at, supplier_code, default_color_scale_id,
               default_pinned_json, status, created_at)
               VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'ACTIVE', ?)""",
            (o[0], o[1], o[2], o[3], o[4], o[5], o[6], o[7], o[8], o[9], o[10], o[11], o[12], o[13], o[14], o[15], o[16], json.dumps(o[17]), now),
        )

    # 5. Lightweight CAD Models
    models_seed = [
        ("mdl_biw_v2", "obj_biw_cmm", "v2.1", "3DXML", "GLB(Draco)", "Nova_S1_BIW_v2.1.3dxml", "542,800", 1, "2026-12-01 09:20"),
        ("mdl_biw_v1", "obj_biw_cmm", "v2.0", "JT", "GLB(Draco)", "Nova_S1_BIW_v2.0.jt", "538,120", 0, "2026-11-12 14:05"),
        ("mdl_vis_v1", "obj_biw_vision", "v1.4", "JT", "GLB(Draco)", "Apex_X2_Vision_BIW_v1.4.jt", "496,200", 1, "2026-12-04 16:40"),
        ("mdl_fvs_v1", "obj_fvs_ext", "v3.0", "3DXML", "GLB(Draco)", "Apex_X2_EXT_FVS_v3.0.3dxml", "618,400", 1, "2026-12-08 11:15"),
        ("mdl_cast_v1", "obj_casting_arch", "v1.2", "STEP", "GLB", "P0202707_RR_WHEEL_ARCH_RH.glb", "184,500", 1, "2026-12-06 10:00"),
    ]
    for m in models_seed:
        conn.execute(
            """INSERT INTO cad_models (id, object_id, version, source_format, render_format, file_name,
               triangles, unit_scale, part_tree_json, convert_status, convert_message, is_active, uploaded_by, uploaded_at)
               VALUES (?, ?, ?, ?, ?, ?, ?, 1.0, '[]', 'READY', 'Converted cleanly', ?, 'dqe.demo', ?)""",
            (m[0], m[1], m[2], m[3], m[4], m[5], m[6], m[7], m[8]),
        )

    # 6. Measurement Points (obj_biw_cmm upgraded to 500 realistic BIW points distributed along real BIW geometry!)
    base_biw_pts = [
        {"id": "pt_biw_01", "code": "1000G41-40352_X", "desc": "FLUSH SURFACE TO COWL", "area": "Front End", "axis": "X", "kpc": "CC", "nom": (2235.125, -755.595, 1024.746), "pos3d": [0.82, -0.56, 0.44], "upp": 1.0, "low": -1.0, "drift": 0.12, "sigma": 0.24, "slope": 0.015},
        {"id": "pt_biw_02", "code": "1000G41-40361_X", "desc": "A-PILLAR UPPER HINGE LH", "area": "Side Area", "axis": "X", "kpc": "CC", "nom": (2380.4, -790.12, 1185.3), "pos3d": [0.58, -0.68, 0.52], "upp": 0.8, "low": -0.8, "drift": 0.42, "sigma": 0.26, "slope": 0.025},
        {"id": "pt_biw_03", "code": "1000G41-40362_X", "desc": "A-PILLAR UPPER HINGE RH", "area": "Side Area", "axis": "X", "kpc": "CC", "nom": (2380.4, 790.12, 1185.3), "pos3d": [0.58, 0.68, 0.52], "upp": 0.8, "low": -0.8, "drift": -0.08, "sigma": 0.16, "slope": 0.0},
        {"id": "pt_biw_04", "code": "2000B12-10810_Y", "desc": "B-PILLAR STRIKER MOUNT LH", "area": "Side Area", "axis": "Y", "kpc": "CC", "nom": (3120.5, -815.0, 960.2), "pos3d": [-0.08, -0.76, 0.34], "upp": 0.75, "low": -0.75, "drift": 0.65, "sigma": 0.25, "slope": 0.03},
        {"id": "pt_biw_05", "code": "2000B12-10811_Y", "desc": "B-PILLAR STRIKER MOUNT RH", "area": "Side Area", "axis": "Y", "kpc": "CC", "nom": (3120.5, 815.0, 960.2), "pos3d": [-0.08, 0.76, 0.34], "upp": 0.75, "low": -0.75, "drift": -0.12, "sigma": 0.18, "slope": 0.004},
        {"id": "pt_biw_06", "code": "3000R05-20410_Z", "desc": "ROOF HEADER FRONT BOW LH", "area": "Roof", "axis": "Z", "kpc": "SC", "nom": (2680.0, -540.0, 1525.8), "pos3d": [0.32, -0.50, 0.86], "upp": 1.0, "low": -1.0, "drift": 0.15, "sigma": 0.20, "slope": 0.002},
        {"id": "pt_biw_07", "code": "3000R05-20411_Z", "desc": "ROOF HEADER FRONT BOW RH", "area": "Roof", "axis": "Z", "kpc": "SC", "nom": (2680.0, 540.0, 1525.8), "pos3d": [0.32, 0.50, 0.86], "upp": 1.0, "low": -1.0, "drift": 0.10, "sigma": 0.19, "slope": -0.003},
        {"id": "pt_biw_08", "code": "3000R08-20450_Z", "desc": "SUNROOF APERTURE REAR BOW", "area": "Roof", "axis": "Z", "kpc": "SC", "nom": (3420.2, 0.0, 1558.4), "pos3d": [-0.36, 0.0, 0.88], "upp": 0.8, "low": -0.8, "drift": -0.35, "sigma": 0.22, "slope": -0.012},
        {"id": "pt_biw_09", "code": "4000F01-30110_Z", "desc": "FRONT RAIL SHOCK TOWER LH", "area": "Front End", "axis": "Z", "kpc": "CC", "nom": (1520.0, -610.0, 880.5), "pos3d": [1.46, -0.54, 0.26], "upp": 0.7, "low": -0.7, "drift": -0.06, "sigma": 0.14, "slope": 0.0},
        {"id": "pt_biw_10", "code": "4000F01-30111_Z", "desc": "FRONT RAIL SHOCK TOWER RH", "area": "Front End", "axis": "Z", "kpc": "CC", "nom": (1520.0, 610.0, 880.5), "pos3d": [1.46, 0.54, 0.26], "upp": 0.7, "low": -0.7, "drift": 0.04, "sigma": 0.15, "slope": 0.002},
        {"id": "pt_biw_11", "code": "4000F03-30200_X", "desc": "FRONT CRASHBOX FLANGE LH", "area": "Front End", "axis": "X", "kpc": "SC", "nom": (1080.0, -490.0, 640.0), "pos3d": [1.96, -0.44, 0.04], "upp": 1.0, "low": -1.0, "drift": 0.25, "sigma": 0.24, "slope": 0.008},
        {"id": "pt_biw_12", "code": "4000F03-30201_X", "desc": "FRONT CRASHBOX FLANGE RH", "area": "Front End", "axis": "X", "kpc": "SC", "nom": (1080.0, 490.0, 640.0), "pos3d": [1.96, 0.44, 0.04], "upp": 1.0, "low": -1.0, "drift": 0.16, "sigma": 0.21, "slope": 0.004},
        {"id": "pt_biw_13", "code": "5000U10-50102_Z", "desc": "BATTERY PACK MOUNT STUD FL", "area": "Underbody", "axis": "Z", "kpc": "CC", "nom": (2450.0, -690.0, 420.0), "pos3d": [0.50, -0.60, -0.22], "upp": 0.6, "low": -0.6, "drift": 0.05, "sigma": 0.12, "slope": 0.0},
        {"id": "pt_biw_14", "code": "5000U10-50103_Z", "desc": "BATTERY PACK MOUNT STUD FR", "area": "Underbody", "axis": "Z", "kpc": "CC", "nom": (2450.0, 690.0, 420.0), "pos3d": [0.50, 0.60, -0.22], "upp": 0.6, "low": -0.6, "drift": -0.04, "sigma": 0.11, "slope": 0.0},
        {"id": "pt_biw_15", "code": "5000U12-50210_Z", "desc": "BATTERY PACK MOUNT STUD RL", "area": "Underbody", "axis": "Z", "kpc": "CC", "nom": (3780.0, -690.0, 420.0), "pos3d": [-0.74, -0.60, -0.22], "upp": 0.6, "low": -0.6, "drift": 0.08, "sigma": 0.13, "slope": 0.003},
        {"id": "pt_biw_16", "code": "6000C01-60110_Y", "desc": "C-PILLAR QUARTER WINDOW LH", "area": "Side Area", "axis": "Y", "kpc": "SC", "nom": (3980.0, -760.0, 1240.0), "pos3d": [-1.02, -0.66, 0.56], "upp": 0.9, "low": -0.9, "drift": -0.76, "sigma": 0.28, "slope": -0.024},
        {"id": "pt_biw_17", "code": "6000C01-60111_Y", "desc": "C-PILLAR QUARTER WINDOW RH", "area": "Side Area", "axis": "Y", "kpc": "SC", "nom": (3980.0, 760.0, 1240.0), "pos3d": [-1.02, 0.66, 0.56], "upp": 0.9, "low": -0.9, "drift": 0.11, "sigma": 0.18, "slope": 0.002},
        {"id": "pt_biw_18", "code": "7000T01-70500_X", "desc": "TAILGATE HINGE MOUNT LH", "area": "Rear End", "axis": "X", "kpc": "CC", "nom": (4320.0, -510.0, 1410.0), "pos3d": [-1.42, -0.46, 0.72], "upp": 0.8, "low": -0.8, "drift": 0.22, "sigma": 0.19, "slope": 0.005},
        {"id": "pt_biw_19", "code": "7000T01-70501_X", "desc": "TAILGATE HINGE MOUNT RH", "area": "Rear End", "axis": "X", "kpc": "CC", "nom": (4320.0, 510.0, 1410.0), "pos3d": [-1.42, 0.46, 0.72], "upp": 0.8, "low": -0.8, "drift": 0.16, "sigma": 0.17, "slope": 0.004},
        {"id": "pt_biw_20", "code": "7000T08-70920_Y", "desc": "REAR LAMP POCKET SEAT LH", "area": "Rear End", "axis": "Y", "kpc": "GENERAL", "nom": (4680.0, -710.0, 920.0), "pos3d": [-1.84, -0.62, 0.28], "upp": 1.0, "low": -1.0, "drift": -0.24, "sigma": 0.21, "slope": -0.006},
    ]

    # Procedurally generate 480 additional realistic BIW CMM points along actual BIW curves (Total = 500 BIW points!)
    pt_rng = random.Random(2026500)
    biw_segments = [
        # (prefix, area, desc_tpl, axis, count, p_start, p_end, mirror_y)
        ("1100FR", "Front End", "FRONT LONGITUDINAL RAIL", "Z", 36, (2.06, -0.46, 0.02), (0.96, -0.52, -0.14), True),
        ("1200SH", "Front End", "SHOTGUN UPPER FENDER RAIL", "Y", 32, (1.96, -0.63, 0.25), (0.88, -0.72, 0.40), True),
        ("1300CW", "Front End", "COWL & FIREWALL SEAL FLANGE", "X", 22, (0.86, -0.68, 0.44), (0.86, 0.68, 0.44), False),
        ("2100AP", "Side Area", "A-PILLAR WINDSHIELD FLANGE", "Y", 44, (0.84, -0.73, 0.02), (0.30, -0.56, 0.87), True),
        ("2200BP", "Side Area", "B-PILLAR DOOR OPENING FLANGE", "Y", 44, (-0.07, -0.77, -0.16), (-0.05, -0.57, 0.88), True),
        ("2300RK", "Side Area", "ROCKER SILL OUTER FLANGE", "Z", 48, (0.94, -0.74, -0.20), (-1.18, -0.74, -0.20), True),
        ("2400CP", "Side Area", "C-PILLAR & QUARTER APERTURE", "Y", 48, (-1.08, -0.75, 0.24), (-1.38, -0.51, 0.74), True),
        ("3100CR", "Roof", "ROOF CANT RAIL LASER SEAM", "Z", 44, (0.30, -0.55, 0.87), (-1.36, -0.51, 0.75), True),
        ("3200RB", "Roof", "ROOF CROSS BOW & SUNROOF FRAME", "Z", 34, (0.28, -0.50, 0.88), (-0.95, 0.50, 0.85), False),
        ("5100FL", "Underbody", "FLOOR PAN & BATTERY MOUNT RAIL", "Z", 64, (0.82, -0.66, -0.22), (-1.06, 0.66, -0.22), False),
        ("7100TG", "Rear End", "TAILGATE APERTURE & LAMP SEAT", "X", 64, (-1.78, -0.66, 0.02), (-1.84, -0.60, 0.54), True),
    ]
    seq_id = 21
    for pref, area, d_tpl, axis, cnt, p0, p1, mirror in biw_segments:
        sides = [-1, 1] if mirror else [1]
        per_side = cnt // len(sides)
        for s in sides:
            side_tag = ("LH" if s < 0 else "RH") if mirror else "CTR"
            for k in range(per_side):
                t = k / max(1, per_side - 1)
                x = p0[0] + (p1[0] - p0[0]) * t + pt_rng.uniform(-0.02, 0.02)
                y_base = p0[1] + (p1[1] - p0[1]) * t
                y = (abs(y_base) * s) if mirror else (y_base + pt_rng.uniform(-0.04, 0.04))
                z = p0[2] + (p1[2] - p0[2]) * t + pt_rng.uniform(-0.015, 0.015)
                # Curve lift for A-pillar & Roof Cant rail so points hug curved BIW geometry
                if pref == "2100AP":
                    z += 0.06 * (4 * t * (1 - t))
                elif pref == "3100CR":
                    z += 0.05 * (4 * t * (1 - t))
                nom_x = round(2950.0 - x * 950.0, 2)
                nom_y = round(y * 1000.0, 2)
                nom_z = round(640.0 + z * 1000.0, 2)
                upp = pt_rng.choice([0.7, 0.75, 0.8, 0.9, 1.0])
                # Make ~12% points drift/warning/OOT for realistic industrial carpet & SPC distribution
                r_mode = pt_rng.random()
                if r_mode < 0.05:
                    drift, sig, slp = pt_rng.choice([-1, 1]) * upp * 0.82, 0.24, pt_rng.choice([-0.018, 0.018])
                elif r_mode < 0.14:
                    drift, sig, slp = pt_rng.choice([-1, 1]) * upp * 0.45, 0.20, pt_rng.uniform(-0.008, 0.008)
                else:
                    drift, sig, slp = pt_rng.uniform(-0.18, 0.18), pt_rng.uniform(0.11, 0.18), pt_rng.uniform(-0.003, 0.003)
                base_biw_pts.append({
                    "id": f"pt_biw_{seq_id:03d}",
                    "code": f"{pref}-{seq_id:03d}_{axis}",
                    "desc": f"{d_tpl} {side_tag} #{k + 1:02d}",
                    "area": area,
                    "axis": axis,
                    "kpc": "CC" if seq_id % 7 == 0 else ("SC" if seq_id % 3 == 0 else "GENERAL"),
                    "nom": (nom_x, nom_y, nom_z),
                    "pos3d": [round(x, 3), round(y, 3), round(z, 3)],
                    "upp": upp, "low": -upp, "drift": drift, "sigma": sig, "slope": slp,
                })
                seq_id += 1

    point_specs: Dict[str, List[Dict[str, Any]]] = {
        "obj_biw_cmm": base_biw_pts,
        "obj_biw_vision": [
            {"id": "pt_vis_01", "code": "4100M_TPS_X", "desc": "FRONT DOOR FLANGE TO B-PILLAR LH", "area": "Side Area", "axis": "X", "kpc": "CC", "nom": (3095.774, -804.885, 1355.893), "pos3d": [-0.05, -0.70, 0.66], "upp": 1.0, "low": -1.0, "drift": 0.90, "sigma": 0.28, "slope": 0.025},
            {"id": "pt_vis_02", "code": "4100M_TPS_Y", "desc": "FRONT DOOR FLANGE TO B-PILLAR RH", "area": "Side Area", "axis": "Y", "kpc": "CC", "nom": (3095.774, 804.885, 1355.893), "pos3d": [-0.05, 0.70, 0.66], "upp": 1.0, "low": -1.0, "drift": 0.12, "sigma": 0.18, "slope": 0.002},
            {"id": "pt_vis_03", "code": "4105M_RRL_Z", "desc": "ROOF RAIL LASER BRAZE LH", "area": "Roof", "axis": "Z", "kpc": "SC", "nom": (2950.1, -560.2, 1510.4), "pos3d": [0.06, -0.52, 0.85], "upp": 0.8, "low": -0.8, "drift": 0.08, "sigma": 0.15, "slope": 0.0},
            {"id": "pt_vis_04", "code": "4106M_RRL_Z", "desc": "ROOF RAIL LASER BRAZE RH", "area": "Roof", "axis": "Z", "kpc": "SC", "nom": (2950.1, 560.2, 1510.4), "pos3d": [0.06, 0.52, 0.85], "upp": 0.8, "low": -0.8, "drift": -0.11, "sigma": 0.16, "slope": -0.002},
            {"id": "pt_vis_05", "code": "4210M_FRT_Y", "desc": "FRONT FENDER APRON STUD LH", "area": "Front End", "axis": "Y", "kpc": "SC", "nom": (1680.5, -735.0, 930.0), "pos3d": [1.34, -0.66, 0.30], "upp": 0.9, "low": -0.9, "drift": 0.50, "sigma": 0.24, "slope": 0.015},
            {"id": "pt_vis_06", "code": "4211M_FRT_Y", "desc": "FRONT FENDER APRON STUD RH", "area": "Front End", "axis": "Y", "kpc": "SC", "nom": (1680.5, 735.0, 930.0), "pos3d": [1.34, 0.66, 0.30], "upp": 0.9, "low": -0.9, "drift": -0.18, "sigma": 0.19, "slope": 0.0},
        ],
        "obj_fvs_ext": [
            {"id": "pt_fvs_01", "code": "A01_03_Hood_Headlamp_X/Y_Gap_LH", "desc": "Hood to Headlamp Gap LH", "area": "Front End", "axis": "GAP", "kpc": "CC", "nom": (1090.5, -690.2, 810.4), "pos3d": [1.82, -0.62, 0.22], "upp": 0.8, "low": -0.8, "drift": 0.10, "sigma": 0.17, "slope": 0.002},
            {"id": "pt_fvs_02", "code": "A01_04_Hood_Headlamp_X/Y_Flush_LH", "desc": "Hood to Headlamp Flush LH", "area": "Front End", "axis": "FLUSH", "kpc": "CC", "nom": (1125.0, -720.0, 835.0), "pos3d": [1.74, -0.68, 0.27], "upp": 0.75, "low": -0.75, "drift": 0.22, "sigma": 0.19, "slope": 0.008},
            {"id": "pt_fvs_03", "code": "A01_03_Hood_Headlamp_X/Y_Gap_RH", "desc": "Hood to Headlamp Gap RH", "area": "Front End", "axis": "GAP", "kpc": "CC", "nom": (1090.5, 690.2, 810.4), "pos3d": [1.82, 0.62, 0.22], "upp": 0.8, "low": -0.8, "drift": -0.05, "sigma": 0.15, "slope": 0.0},
            {"id": "pt_fvs_04", "code": "A02_01_Hood_Fender_Z/Y_Gap_LH", "desc": "Hood to Fender Gap LH", "area": "Front End", "axis": "GAP", "kpc": "CC", "nom": (1495.2, -768.0, 920.5), "pos3d": [1.38, -0.74, 0.36], "upp": 0.7, "low": -0.7, "drift": 0.48, "sigma": 0.23, "slope": 0.014},
            {"id": "pt_fvs_05", "code": "A02_02_Hood_Fender_Z/Y_Flush_LH", "desc": "Hood to Fender Flush LH", "area": "Front End", "axis": "FLUSH", "kpc": "SC", "nom": (1495.2, -768.0, 925.0), "pos3d": [1.38, -0.74, 0.39], "upp": 0.8, "low": -0.8, "drift": 0.12, "sigma": 0.18, "slope": 0.002},
            {"id": "pt_fvs_06", "code": "A02_03_Hood_Fender_Z/Y_Gap_RH", "desc": "Hood to Fender Gap RH", "area": "Front End", "axis": "GAP", "kpc": "CC", "nom": (1495.2, 768.0, 920.5), "pos3d": [1.38, 0.74, 0.36], "upp": 0.7, "low": -0.7, "drift": -0.06, "sigma": 0.16, "slope": 0.0},
            {"id": "pt_fvs_07", "code": "B03_01_FrDoor_RrDoor_Gap_LH", "desc": "Front Door to Rear Door Gap LH", "area": "Side Area", "axis": "GAP", "kpc": "CC", "nom": (3090.0, -860.0, 880.0), "pos3d": [-0.04, -0.84, 0.24], "upp": 0.8, "low": -0.8, "drift": -0.60, "sigma": 0.25, "slope": -0.016},
            {"id": "pt_fvs_08", "code": "B03_02_FrDoor_RrDoor_Flush_LH", "desc": "Front Door to Rear Door Flush LH", "area": "Side Area", "axis": "FLUSH", "kpc": "CC", "nom": (3090.0, -860.0, 880.0), "pos3d": [-0.04, -0.84, 0.32], "upp": 0.75, "low": -0.75, "drift": 0.15, "sigma": 0.17, "slope": 0.003},
        ],
        "obj_casting_arch": [
            {"id": "pt_cst_01", "code": "1000G4-3_Y", "desc": "CASTING WHEEL ARCH UPPER BOSS RH", "area": "Mounting Boss", "axis": "Y", "kpc": "CC", "nom": (3948.0, 663.48, 882.22), "pos3d": [0.32, 0.26, 0.42], "upp": 0.5, "low": -0.5, "drift": 0.34, "sigma": 0.18, "slope": 0.012},
            {"id": "pt_cst_02", "code": "1000G4-5_Z", "desc": "SHOCK MOUNT SEAT FACE RH", "area": "Suspension Seat", "axis": "Z", "kpc": "CC", "nom": (3890.5, 598.2, 912.6), "pos3d": [-0.36, -0.14, 0.52], "upp": 0.4, "low": -0.4, "drift": -0.05, "sigma": 0.09, "slope": 0.0},
            {"id": "pt_cst_03", "code": "1000G4-8_X", "desc": "REAR RAIL MATING FLANGE FR", "area": "Mating Flange", "axis": "X", "kpc": "SC", "nom": (3680.2, 615.0, 740.1), "pos3d": [-0.92, -0.22, 0.08], "upp": 0.6, "low": -0.6, "drift": 0.11, "sigma": 0.14, "slope": 0.002},
            {"id": "pt_cst_04", "code": "1000G4-11_Y", "desc": "C-PILLAR RIVET FLANGE UPPER", "area": "Mating Flange", "axis": "Y", "kpc": "SC", "nom": (4050.8, 688.9, 965.0), "pos3d": [0.76, 0.30, 0.36], "upp": 0.5, "low": -0.5, "drift": -0.36, "sigma": 0.16, "slope": -0.014},
            {"id": "pt_cst_05", "code": "1000G4-14_Z", "desc": "SUBFRAME BUSHING DATUM HOLE A", "area": "Datum Hole", "axis": "Z", "kpc": "CC", "nom": (3820.0, 540.0, 620.0), "pos3d": [-0.15, -0.38, -0.32], "upp": 0.35, "low": -0.35, "drift": 0.03, "sigma": 0.08, "slope": 0.0},
            {"id": "pt_cst_06", "code": "1000G4-19_X", "desc": "REAR BUMPER BEAM BRACKET PAD", "area": "Rear Flange", "axis": "X", "kpc": "GENERAL", "nom": (4210.4, 642.1, 710.8), "pos3d": [1.05, 0.10, -0.14], "upp": 0.6, "low": -0.6, "drift": 0.14, "sigma": 0.15, "slope": 0.004},
        ],
    }

    for obj_id, pts in point_specs.items():
        for pt in pts:
            conn.execute(
                """INSERT INTO measurement_points (id, object_id, point_code, feature_desc, area, axis, kpc_level,
                   nom_x, nom_y, nom_z, pos3d_json, nominal, tol_type, upp_tol, low_tol, status)
                   VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 0.0, 'BILATERAL', ?, ?, 'ACTIVE')""",
                (pt["id"], obj_id, pt["code"], pt["desc"], pt["area"], pt["axis"], pt["kpc"],
                 pt["nom"][0], pt["nom"][1], pt["nom"][2], json.dumps(pt["pos3d"]), pt["upp"], pt["low"]),
            )

    conn.execute(
        """INSERT INTO point_aliases (object_id, alias_code, point_id, created_by, created_at)
           VALUES ('obj_biw_cmm', '1000G41_40352_X_ALIAS', 'pt_biw_01', 'dqe.demo', ?)""",
        (now,),
    )

    # 7. Upload Batches + 30 VIN Measurements
    rng = random.Random(20261215)
    base_dt = datetime(2026, 12, 1, 8, 0, 0)
    obj_batches = [
        ("obj_biw_cmm", "BAT-20261208-001", "BAT-20261214-002", "QDAS_DFQ", "HEXAGON_PCDMIS", "NOVAS", "CMM-ZEISS-01"),
        ("obj_biw_vision", "BAT-VIS-001", "BAT-VIS-002", "ZEISS_CALYPSO", "ZEISS_CALYPSO", "APEXV", "VISION-LINE-02"),
        ("obj_fvs_ext", "BAT-FVS-001", "BAT-FVS-002", "POLYWORKS_INSPECTOR", "POLYWORKS_INSPECTOR", "APEXF", "FVS-GATE-01"),
        ("obj_casting_arch", "BAT-CST-001", "BAT-CST-002", "METROLOG_X4", "METROLOG_X4", "NOVAP", "CMM-SUP-01"),
    ]
    for obj_idx, (obj_id, b1, b2, iface1, iface2, vin_prefix, dev_code) in enumerate(obj_batches):
        pts = point_specs[obj_id]
        conn.execute(
            """INSERT INTO upload_batches (id, object_id, interface_type, file_name, sha256, vin_count, point_count,
               record_count, status, uploaded_by, uploaded_at, notes)
               VALUES (?, ?, ?, ?, ?, 15, ?, ?, 'Committed', 'cmm.demo', '2026-12-08 17:12:00', 'W49 常规量产抽检')""",
            (b1, obj_id, iface1, f"{obj_id}_W49_15Cars.dmo", hashlib.sha256(b1.encode()).hexdigest(), len(pts), 15 * len(pts)),
        )
        conn.execute(
            """INSERT INTO upload_batches (id, object_id, interface_type, file_name, sha256, vin_count, point_count,
               record_count, status, uploaded_by, uploaded_at, notes)
               VALUES (?, ?, ?, ?, ?, 15, ?, ?, 'Committed', 'cmm.demo', '2026-12-14 16:40:00', 'W50 常规量产抽检')""",
            (b2, obj_id, iface2, f"{obj_id}_W50_15Cars.dfq", hashlib.sha256(b2.encode()).hexdigest(), len(pts), 15 * len(pts)),
        )
        if obj_id == "obj_biw_vision":
            # Three earlier roof readings for comparing first pass with the existing final values.
            conn.execute(
                """INSERT INTO upload_batches (id,object_id,interface_type,file_name,sha256,vin_count,
                   point_count,record_count,status,uploaded_by,uploaded_at,notes)
                   VALUES ('BAT-VIS-FIRST',?,'STANDARD_CSV','Vision_Roof_First.csv',?,3,1,3,
                           'Committed','cmm.demo','2026-12-15 09:00:00','演示 · 顶盖首测与复测对照')""",
                (obj_id, hashlib.sha256(b"BAT-VIS-FIRST").hexdigest()),
            )
        meas_batch = []
        for i in range(30):
            vin = f"XDM{vin_prefix}26{str(8101 + i + obj_idx * 100).zfill(6)}"
            mtime = (base_dt + timedelta(hours=i * 11.5)).strftime("%Y-%m-%d %H:%M:%S")
            shift = "A班" if i % 2 == 0 else "B班"
            bid = b1 if i < 15 else b2
            for p_idx, pt in enumerate(pts):
                drift_c = (i - 14) * pt["slope"] if i > 14 else 0.0
                bad_bump = (pt["upp"] * 1.35 * (1 if p_idx % 2 == 0 else -1)) if (i == 23 and p_idx % 3 == 0) else 0.0
                dev = round(pt["drift"] + drift_c + rng.gauss(0, pt["sigma"]) + bad_bump, 3)
                if i == 29 and pt["id"] in ("pt_biw_04", "pt_vis_01", "pt_fvs_04", "pt_cst_01"):
                    dev = round(pt["upp"] * 1.72, 3)
                repeat = pt["id"] == "pt_vis_03" and i >= 27
                if repeat:
                    first = (0.89, 0.93, 0.95)[i - 27]
                    earlier = (datetime.fromisoformat(mtime) - timedelta(minutes=10)).isoformat(" ")
                    meas_batch.append(("BAT-VIS-FIRST", obj_id, pt["id"], vin, 1, earlier, shift,
                                       "VISION-LINE-01", first, first))
                meas_batch.append((bid, obj_id, pt["id"], vin, 2 if repeat else 1, mtime, shift, dev_code, dev, dev))
        conn.executemany(
            """INSERT INTO measurement_values (batch_id, object_id, point_id, vin, remeasure_seq,
               measure_time, shift, device_code, actual_val, deviation)
               VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
            meas_batch,
        )

    q_bid = "BAT-20261215-Q03"
    conn.execute(
        """INSERT INTO upload_batches (id, object_id, interface_type, file_name, sha256, vin_count, point_count,
           record_count, status, uploaded_by, uploaded_at, notes)
           VALUES (?, 'obj_biw_cmm', 'QDAS_DFQ', 'Nova_S1_CMM_20261215_ShiftA.dfq', ?, 2, 3, 3,
           'Quarantine', 'cmm.demo', '2026-12-15 10:25:00', '含未知测点、重复VIN与疑似探针飞点')""",
        (q_bid, hashlib.sha256(q_bid.encode()).hexdigest()),
    )
    for qi in [
        ("QITEM-01", q_bid, "obj_biw_cmm", "UNKNOWN_POINT", "2000B12_10810_Y_OLD", "XDMNOVAS26008131",
         "2026-12-15 10:20:00", "A班", "CMM-ZEISS-01", 0.42, "测点主数据未登记该编码（疑似下划线命名漂移）", "pt_biw_04"),
        ("QITEM-02", q_bid, "obj_biw_cmm", "DUPLICATE_VIN", "2000B12-10810_Y", "XDMNOVAS26008130",
         "2026-12-15 10:22:00", "A班", "CMM-ZEISS-01", 0.31, "系统已存在该 VIN 的初测记录 (seq=1)，疑似返工复测件", "pt_biw_04"),
        ("QITEM-03", q_bid, "obj_biw_cmm", "OUTLIER_SPIKE", "1000G41-40352_X", "XDMNOVAS26008131",
         "2026-12-15 10:24:00", "A班", "CMM-ZEISS-01", 24.85, "单点偏差 24.850mm 超过 5×公差阈值 (5.0mm)，疑似探针飞点", "pt_biw_01"),
    ]:
        conn.execute(
            """INSERT INTO quarantine_items (id, batch_id, object_id, issue_type, raw_code, vin, measure_time,
               shift, device_code, raw_value, detail, suggested_point_id) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
            qi,
        )

    # 8. Functional Dimensions
    for fd in [
        ("fd_biw_01", "obj_biw_cmm", "FD-BIW-SYM-BPILLAR", "B柱锁扣左右对称度", "Side Area", "CC", "SYMMETRY",
         "abs({2000B12-10810_Y}) - abs({2000B12-10811_Y})", ["pt_biw_04", "pt_biw_05"], 0.8, -0.8),
        ("fd_biw_02", "obj_biw_cmm", "FD-BIW-APIL-DIFF", "A柱铰链左右X向差值", "Side Area", "CC", "GAP",
         "{1000G41-40361_X} - {1000G41-40362_X}", ["pt_biw_02", "pt_biw_03"], 0.9, -0.9),
        ("fd_biw_03", "obj_biw_cmm", "FD-BIW-ROOF-FLAT", "车顶前横梁Z向高低差", "Roof", "SC", "FLUSH",
         "{3000R05-20410_Z} - {3000R05-20411_Z}", ["pt_biw_06", "pt_biw_07"], 1.0, -1.0),
        ("fd_fvs_01", "obj_fvs_ext", "FD-FVS-HOOD-SYM", "前机盖-大灯左右间隙对称度", "Front End", "CC", "SYMMETRY",
         "{A01_03_Hood_Headlamp_X/Y_Gap_LH} - {A01_03_Hood_Headlamp_X/Y_Gap_RH}", ["pt_fvs_01", "pt_fvs_03"], 0.8, -0.8),
        ("fd_fvs_02", "obj_fvs_ext", "FD-FVS-FENDER-SYM", "前机盖-翼子板左右间隙差", "Front End", "CC", "GAP",
         "{A02_01_Hood_Fender_Z/Y_Gap_LH} - {A02_03_Hood_Fender_Z/Y_Gap_RH}", ["pt_fvs_04", "pt_fvs_06"], 0.75, -0.75),
    ]:
        conn.execute(
            """INSERT INTO functional_dimensions (id, object_id, func_code, name, area, kpc_level, calc_type,
               formula_expr, source_point_ids_json, nominal, upp_tol, low_tol, created_by, created_at)
               VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, 0.0, ?, ?, 'dqe.demo', ?)""",
            (fd[0], fd[1], fd[2], fd[3], fd[4], fd[5], fd[6], fd[7], json.dumps(fd[8]), fd[9], fd[10], now),
        )

    # 9. Dimension Alerts & Webhooks & Audit Logs
    for a in [
        ("ALT202612150001", "obj_biw_cmm", "pt_biw_04", "BAT-20261214-002", "2000B12-10810_Y", "Side Area",
         "XDMNOVAS26008130", 0.75, -0.75, 1.290, "PURPLE", "SINGLE_OOT", "单点超差 >150% 公差带 & 连续 4 台聚合",
         4, "Open", "", "", "", "", "", ""),
        ("ALT202612150002", "obj_biw_cmm", "pt_biw_16", "BAT-20261214-002", "6000C01-60110_Y", "Side Area",
         "XDMNOVAS26008130", 0.90, -0.90, -1.425, "PURPLE", "CONSECUTIVE_OOT", "C柱侧围连续 3 台负向严重超差",
         3, "PendingVerify", "qa.demo", "qa.demo", "MRB", "焊装夹具定位销磨损导致侧围内倾",
         "已更换侧围 OP40 定位销并完成返工复检，提交质量经理审批关闭", "8D-2026-0418"),
        ("ALT202612150003", "obj_biw_cmm", "pt_biw_02", "BAT-20261214-002", "1000G41-40361_X", "Side Area",
         "XDMNOVAS26008129", 0.80, -0.80, 0.985, "RED", "CPK_DROP", "单点超差 123% 且近 25 台 Cpk < 1.0",
         2, "Acknowledged", "dqe.demo", "", "", "", "", ""),
        ("ALT202612150004", "obj_biw_cmm", "pt_biw_08", "BAT-20261214-002", "3000R08-20450_Z", "Roof",
         "XDMNOVAS26008130", 0.80, -0.80, -0.680, "YELLOW", "SINGLE_OOT", "偏差达公差带 85%（进入黄色预警区）",
         1, "Open", "", "", "", "", "", ""),
        ("ALT202612150005", "obj_biw_vision", "pt_vis_01", "BAT-VIS-002", "4100M_TPS_X", "Side Area",
         "XDMAPEXV26008230", 1.00, -1.00, 1.720, "PURPLE", "SINGLE_OOT", "Vision 在线检测 B柱门框面差严重超差 (>150%)",
         5, "Escalated", "", "", "", "", "", ""),
        ("ALT202612150006", "obj_fvs_ext", "pt_fvs_04", "BAT-FVS-002", "A02_01_Hood_Fender_Z/Y_Gap_LH", "Front End",
         "XDMAPEXF26008330", 0.70, -0.70, 1.204, "PURPLE", "SINGLE_OOT", "FVS 前机盖-翼子板左侧间隙严重超差",
         3, "Open", "", "", "", "", "", ""),
        ("ALT202612150007", "obj_fvs_ext", "pt_fvs_07", "BAT-FVS-002", "B03_01_FrDoor_RrDoor_Gap_LH", "Side Area",
         "XDMAPEXF26008328", 0.80, -0.80, -0.960, "RED", "CONSECUTIVE_OOT", "前后门间隙连续超差 (120%)",
         2, "Closed", "qa.demo", "qa.demo", "REMEASURE", "总装门铰链扭矩枪垫片调整偏位",
         "现场调整铰链位置后复测 seq=2 偏差 -0.21mm 合格", ""),
        ("ALT202612150008", "obj_casting_arch", "pt_cst_01", "BAT-CST-002", "1000G4-3_Y", "Mounting Boss",
         "XDMNOVAP26008430", 0.50, -0.50, 0.860, "PURPLE", "SINGLE_OOT", "外协压铸后轮罩上安装凸台 Y 向严重超差",
         2, "Open", "", "", "", "", "", ""),
    ]:
        conn.execute(
            """INSERT INTO dimension_alerts (id, object_id, point_id, batch_id, feature, area, vin,
               upp_tol, low_tol, deviation, severity, rule_type, rule_desc, repeat_count, status,
               assignee, submitted_by, disposition_type, root_cause, action_note, external_ref_no, created_at, updated_at)
               VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
            (*a, now, now),
        )

    conn.execute(
        """INSERT INTO webhook_deliveries (alert_id, channel, target_url, attempts, status, last_error, updated_at)
           VALUES ('ALT202612150001', 'Feishu/WeCom', 'https://oapi.internal.local/hook/dim-alert', 3, 'PUSH_FAILED',
           'HTTP 504 Gateway Timeout (after 3 retries)', ?)""",
        (now,),
    )

    for ad in [
        ("AUD-1001", "2026-12-14 16:40:12", "cmm.demo", "CMM 测量员", "UPLOAD_COMMIT", "upload_batches",
         "BAT-20261214-002", "上传并自动入库 15 台 VIN × 20 测点测量报告", None, {"status": "Committed", "records": 300}),
        ("AUD-1002", "2026-12-14 19:35:08", "dqe.demo", "尺寸工程师 (DQE)", "ALERT_TRANSITION", "dimension_alerts",
         "ALT202612150003", "认领红色超差报警 1000G41-40361_X", {"status": "Open"}, {"status": "Acknowledged"}),
        ("AUD-1003", "2026-12-14 22:05:44", "qa.demo", "焊装车间质量班组长", "ALERT_TRANSITION", "dimension_alerts",
         "ALT202612150002", "提交返工/MRB与 8D 单号 8D-2026-0418，待质量经理复核", {"status": "Acknowledged"}, {"status": "PendingVerify", "disposition": "MRB"}),
        ("AUD-1004", "2026-12-15 09:10:00", "dqe.demo", "尺寸工程师 (DQE)", "POINT_TOL_UPDATE", "measurement_points",
         "1000G41-40352_X", "ECN-2026-089 收紧前围板面差公差", {"upp_tol": 1.2, "low_tol": -1.2}, {"upp_tol": 1.0, "low_tol": -1.0, "reason": "ECN-2026-089"}),
    ]:
        conn.execute(
            """INSERT INTO audit_logs (audit_no, created_at, operator, role_name, action, entity_type, entity_id,
               summary, before_json, after_json) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
            (ad[0], ad[1], ad[2], ad[3], ad[4], ad[5], ad[6], ad[7],
             json.dumps(ad[8], ensure_ascii=False) if ad[8] else None,
             json.dumps(ad[9], ensure_ascii=False) if ad[9] else None),
        )
