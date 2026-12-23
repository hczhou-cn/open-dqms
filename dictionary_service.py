"""Enterprise Quality Ontology & Data Dictionary service (3 domains, 11 entity types, weighted semantic links)."""
from __future__ import annotations

import hashlib
import json
import re
import sqlite3
import uuid
from typing import Any, Dict, List, Optional

from service_core import AppError, atomic, now_str


ONTOLOGY_DOMAINS: List[Dict[str, str]] = [
    {"code": "ORG", "label": "① 组织与产品域", "en": "Organization & Product", "color": "#0369a1"},
    {"code": "PROCESS", "label": "② 制造工艺与基准域", "en": "Process & Datum (RPS)", "color": "#0d9488"},
    {"code": "QUALITY", "label": "③ 质量知识与失效域", "en": "Quality Knowledge (FMEA)", "color": "#7c3aed"},
]

DICT_TYPE_META: List[Dict[str, Any]] = [
    # Domain 1: Organization & Product (strictly enforced on measurement objects)
    {
        "type": "BRAND",
        "domain": "ORG",
        "label": "品牌",
        "en_label": "Brand",
        "parent_type": "",
        "parent_required": False,
        "code_label": "品牌编码",
        "code_placeholder": "如 NOVA / APEX",
        "name_label": "品牌名称",
        "name_placeholder": "如 星辰汽车 (Nova Auto)",
        "description": "整车品牌主数据（层级①），项目/车型需挂接在已启用品牌下。",
    },
    {
        "type": "PROJECT",
        "domain": "ORG",
        "label": "项目 / 车型",
        "en_label": "Project & Vehicle",
        "parent_type": "BRAND",
        "parent_required": True,
        "code_label": "项目编码",
        "code_placeholder": "如 PRJ-NOVA-S1",
        "name_label": "项目名称",
        "name_placeholder": "如 Nova-S1 整车项目",
        "extra_fields": [
            {"key": "vehicle", "label": "车型标识", "required": True, "placeholder": "如 Nova-S1"}
        ],
        "description": "车型研发/量产项目主数据（层级②），必须归属一个已启用品牌并定义车型代号。",
    },
    {
        "type": "PLANT",
        "domain": "ORG",
        "label": "工厂 / 生产基地",
        "en_label": "Plant",
        "parent_type": "",
        "parent_required": False,
        "code_label": "工厂编码",
        "code_placeholder": "如 PLT-A1 / PLT-B1",
        "name_label": "工厂名称",
        "name_placeholder": "如 示范一工厂 (PLT-A1)",
        "description": "制造基地/工厂标准名录，用于厂内车间归属与跨工厂质量对标。",
    },
    {
        "type": "WORKSHOP",
        "domain": "ORG",
        "label": "厂内车间",
        "en_label": "Workshop",
        "parent_type": "PLANT",
        "parent_required": False,
        "code_label": "车间编码",
        "code_placeholder": "如 WS-BODY / WS-FINAL",
        "name_label": "车间名称",
        "name_placeholder": "如 车身车间 (Body Shop)",
        "description": "厂内生产车间（层级③-厂内），可指定所属工厂或留空作为跨工厂通用车间。",
    },
    {
        "type": "SUPPLIER",
        "domain": "ORG",
        "label": "外部供应商",
        "en_label": "Supplier",
        "parent_type": "",
        "parent_required": False,
        "code_label": "供应商编码",
        "code_placeholder": "如 SUP-CAST-01",
        "name_label": "供应商全称",
        "name_placeholder": "如 华东精工压铸示范有限公司",
        "description": "场外配套供应商标准名录（层级③-外协），选中后自动绑定供应商编码。",
    },
    {
        "type": "PRODUCTION_LINE",
        "domain": "ORG",
        "label": "产线",
        "en_label": "Production Line",
        "parent_type": "WORKSHOP",
        "parent_required": False,
        "code_label": "产线编码",
        "code_placeholder": "如 BIW-01 / FA-01",
        "name_label": "产线名称",
        "name_placeholder": "如 焊装主线 BIW-01",
        "description": "车间下属产线标准名录，可挂接至指定车间或留空通用。",
    },
    # Domain 2: Manufacturing Process & Datum (RPS)
    {
        "type": "BODY_AREA",
        "domain": "PROCESS",
        "label": "车身 / 功能区域",
        "en_label": "Body & Feature Area",
        "parent_type": "",
        "parent_required": False,
        "code_label": "区域编码",
        "code_placeholder": "如 FRONT_END / SIDE_AREA",
        "name_label": "区域标准名",
        "name_placeholder": "如 Side Area / 侧围区域",
        "description": "标准化车身与总成功能区域，用于统一 3D 测点分组、区域合格率汇总与夹具关联。",
    },
    {
        "type": "FIXTURE_RPS",
        "domain": "PROCESS",
        "label": "工装夹具 / RPS 基准",
        "en_label": "Fixture & RPS Datum",
        "parent_type": "WORKSHOP",
        "parent_required": False,
        "code_label": "夹具/基准编码",
        "code_placeholder": "如 RPS-BIW-SIDE-LH",
        "name_label": "夹具 / RPS 名称",
        "name_placeholder": "如 OP20 左侧围总拼夹具 (主定位销 A1)",
        "description": "定义焊装/总装夹具、检具与定位基准点（RPS），可与测点建立受控关系用于根因追溯。",
    },
    # Domain 3: Quality Knowledge & FMEA
    {
        "type": "FAILURE_MODE",
        "domain": "QUALITY",
        "label": "尺寸失效模式",
        "en_label": "Failure Mode",
        "parent_type": "",
        "parent_required": False,
        "code_label": "失效模式编码",
        "code_placeholder": "如 FM_MEAN_SHIFT",
        "name_label": "失效模式名称",
        "name_placeholder": "如 连续单向均值漂移",
        "description": "标准化尺寸异常形态（单向漂移、离散过大、镜像失衡、间隙锥度等），连接常见根因。",
    },
    {
        "type": "ROOT_CAUSE",
        "domain": "QUALITY",
        "label": "标准根因库",
        "en_label": "Root Cause",
        "parent_type": "",
        "parent_required": False,
        "code_label": "根因编码",
        "code_placeholder": "如 RC_PIN_WEAR",
        "name_label": "标准根因描述",
        "name_placeholder": "如 夹具主定位销磨损或松动",
        "description": "企业级尺寸异常根因知识库，报警处置闭环后自动累计命中权重，形成活 FMEA。",
    },
    {
        "type": "ACTION_TEMPLATE",
        "domain": "QUALITY",
        "label": "标准遏制与纠正措施",
        "en_label": "Action Template",
        "parent_type": "",
        "parent_required": False,
        "code_label": "措施编码",
        "code_placeholder": "如 ACT_CHECK_PIN",
        "name_label": "标准措施描述",
        "name_placeholder": "如 停线复检夹具定位销直径与紧固力矩，超差立即更换并复测 3 台验证",
        "description": "标准化现场遏制与纠正措施模板，关联至标准根因，在报警处置抽屉中一键推荐回填。",
    },
]

ONTOLOGY_RELATIONS: List[Dict[str, str]] = [
    {
        "code": "CAUSED_BY",
        "label": "典型根因",
        "desc": "尺寸失效模式 → 标准根因（报警关闭自动累加命中频次）",
        "src_kind": "DICT", "src_type": "FAILURE_MODE",
        "dst_kind": "DICT", "dst_type": "ROOT_CAUSE",
    },
    {
        "code": "MITIGATED_BY",
        "label": "推荐对策",
        "desc": "标准根因 → 标准遏制与纠正措施（用于报警处置一键回填）",
        "src_kind": "DICT", "src_type": "ROOT_CAUSE",
        "dst_kind": "DICT", "dst_type": "ACTION_TEMPLATE",
    },
    {
        "code": "CONTROLLED_BY",
        "label": "受控于夹具/RPS",
        "desc": "测点 / 车身区域 → 工装夹具与定位基准（用于 3D 根因聚合与报警提示）",
        "src_kind": "POINT", "src_type": "POINT",
        "dst_kind": "DICT", "dst_type": "FIXTURE_RPS",
    },
    {
        "code": "AFFECTS",
        "label": "装配传导影响",
        "desc": "上游测量对象（如外协件/BIW） → 下游测量对象（如总装 FVS 外观）",
        "src_kind": "OBJECT", "src_type": "OBJECT",
        "dst_kind": "OBJECT", "dst_type": "OBJECT",
    },
]

DICT_META_BY_TYPE: Dict[str, Dict[str, Any]] = {m["type"]: m for m in DICT_TYPE_META}
CODE_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,63}$")

# Automotive Industry Standard Quality Knowledge Templates (used by demo seed & optional 1-click production bootstrap)
STANDARD_QUALITY_ITEMS = [
    # BODY_AREA
    ("BODY_AREA", "FRONT_END", "Front End", "", 10),
    ("BODY_AREA", "SIDE_AREA", "Side Area", "", 20),
    ("BODY_AREA", "ROOF", "Roof", "", 30),
    ("BODY_AREA", "UNDERBODY", "Underbody", "", 40),
    ("BODY_AREA", "REAR_END", "Rear End", "", 50),
    ("BODY_AREA", "CLOSURES", "Closures (四门两盖)", "", 60),
    # FAILURE_MODE
    ("FAILURE_MODE", "FM_MEAN_SHIFT", "连续单向均值漂移 (Mean Shift)", "", 10),
    ("FAILURE_MODE", "FM_CONSECUTIVE_OOT", "连续多台超差 (Consecutive OOT)", "", 20),
    ("FAILURE_MODE", "FM_HIGH_SPREAD", "过程离散过大 / Cpk 退化 (High Spread)", "", 30),
    ("FAILURE_MODE", "FM_SINGLE_SPIKE", "单车突发性大偏差 (Single OOT)", "", 40),
    ("FAILURE_MODE", "FM_LOW_PASS", "整车/区域单车合格率跌破下限", "", 50),
    ("FAILURE_MODE", "FM_ASYMMETRY", "左右镜像不对称 / 缝隙喇叭口", "", 60),
    # ROOT_CAUSE
    ("ROOT_CAUSE", "RC_PIN_WEAR", "夹具主/副定位销磨损、松动或粘焊渣", "", 10),
    ("ROOT_CAUSE", "RC_CLAMP_PRESSURE", "焊装夹紧单元气压不足或压块偏移", "", 20),
    ("ROOT_CAUSE", "RC_SPRINGBACK", "冲压来料批次板材回弹量波动", "", 30),
    ("ROOT_CAUSE", "RC_WELD_DISTORT", "点焊/激光焊电极帽磨损导致热变形偏移", "", 40),
    ("ROOT_CAUSE", "RC_SUPPLIER_LOT", "外协供应商来料尺寸超差或模具磨损", "", 50),
    ("ROOT_CAUSE", "RC_CMM_PROBE", "CMM 测针碰撞/标定漂移或工装装夹不到位", "", 60),
    # ACTION_TEMPLATE
    ("ACTION_TEMPLATE", "ACT_CHECK_PIN", "停线复检夹具定位销外径及紧固状态，清理焊渣或更换备件，连续复测 3 台验证", "", 10),
    ("ACTION_TEMPLATE", "ACT_CHECK_CLAMP", "排查夹紧气缸气压与压块垫片间隙，恢复标准夹紧序并抽检首件", "", 20),
    ("ACTION_TEMPLATE", "ACT_AUDIT_STAMP", "核查上游冲压来料批次/卷号并开展冲压件蓝光复核，必要时微调垫片补偿", "", 30),
    ("ACTION_TEMPLATE", "ACT_WELD_PARAM", "更换焊枪电极帽并核对焊接电流/压力曲线，监控近 10 台趋势回归", "", 40),
    ("ACTION_TEMPLATE", "ACT_CONTAIN_SUP", "通知 SQE 隔离同批次外协来料并开启 100% 检具全检，发起供应商 8D 整改", "", 50),
    ("ACTION_TEMPLATE", "ACT_RECAL_CMM", "对三坐标测针执行标准球重标定并复查装夹支撑点，复测当前 VIN 确认真伪", "", 60),
]

STANDARD_QUALITY_LINKS = [
    ("DICT", "FAILURE_MODE", "FM_MEAN_SHIFT", "CAUSED_BY", "DICT", "ROOT_CAUSE", "RC_PIN_WEAR", 2.0, 5, "定位销缓慢磨损最常表现为单向均值漂移"),
    ("DICT", "FAILURE_MODE", "FM_MEAN_SHIFT", "CAUSED_BY", "DICT", "ROOT_CAUSE", "RC_WELD_DISTORT", 1.5, 3, "电极帽磨损引起持续热变形偏移"),
    ("DICT", "FAILURE_MODE", "FM_CONSECUTIVE_OOT", "CAUSED_BY", "DICT", "ROOT_CAUSE", "RC_PIN_WEAR", 2.0, 6, "主定位基准移位导致连续多台稳定超差"),
    ("DICT", "FAILURE_MODE", "FM_CONSECUTIVE_OOT", "CAUSED_BY", "DICT", "ROOT_CAUSE", "RC_SPRINGBACK", 1.6, 4, "冲压换卷/换模后批次性回弹偏差"),
    ("DICT", "FAILURE_MODE", "FM_CONSECUTIVE_OOT", "CAUSED_BY", "DICT", "ROOT_CAUSE", "RC_SUPPLIER_LOT", 1.4, 2, "外协批次来料整体偏移"),
    ("DICT", "FAILURE_MODE", "FM_HIGH_SPREAD", "CAUSED_BY", "DICT", "ROOT_CAUSE", "RC_CLAMP_PRESSURE", 2.0, 4, "夹紧力不稳定直接放大 6σ 离散度"),
    ("DICT", "FAILURE_MODE", "FM_HIGH_SPREAD", "CAUSED_BY", "DICT", "ROOT_CAUSE", "RC_SPRINGBACK", 1.4, 2, "板材屈服强度波动引起离散增大"),
    ("DICT", "FAILURE_MODE", "FM_SINGLE_SPIKE", "CAUSED_BY", "DICT", "ROOT_CAUSE", "RC_CMM_PROBE", 2.0, 5, "单台突变优先排查测针装夹/飞点"),
    ("DICT", "FAILURE_MODE", "FM_SINGLE_SPIKE", "CAUSED_BY", "DICT", "ROOT_CAUSE", "RC_CLAMP_PRESSURE", 1.3, 2, "偶发夹紧未到位"),
    ("DICT", "FAILURE_MODE", "FM_LOW_PASS", "CAUSED_BY", "DICT", "ROOT_CAUSE", "RC_SPRINGBACK", 1.8, 3, "整车大面积波动优先查来料与主夹具"),
    ("DICT", "FAILURE_MODE", "FM_LOW_PASS", "CAUSED_BY", "DICT", "ROOT_CAUSE", "RC_SUPPLIER_LOT", 1.5, 2, "外协结构件偏差传导"),
    ("DICT", "FAILURE_MODE", "FM_ASYMMETRY", "CAUSED_BY", "DICT", "ROOT_CAUSE", "RC_PIN_WEAR", 1.8, 3, "单侧夹具基准偏移造成左右镜像失衡"),
    ("DICT", "ROOT_CAUSE", "RC_PIN_WEAR", "MITIGATED_BY", "DICT", "ACTION_TEMPLATE", "ACT_CHECK_PIN", 2.0, 8, "标准夹具定位销排查SOP"),
    ("DICT", "ROOT_CAUSE", "RC_CLAMP_PRESSURE", "MITIGATED_BY", "DICT", "ACTION_TEMPLATE", "ACT_CHECK_CLAMP", 2.0, 5, "夹紧气缸与压块检查SOP"),
    ("DICT", "ROOT_CAUSE", "RC_SPRINGBACK", "MITIGATED_BY", "DICT", "ACTION_TEMPLATE", "ACT_AUDIT_STAMP", 2.0, 4, "来料冲压批次排查SOP"),
    ("DICT", "ROOT_CAUSE", "RC_WELD_DISTORT", "MITIGATED_BY", "DICT", "ACTION_TEMPLATE", "ACT_WELD_PARAM", 2.0, 3, "焊枪电极帽与焊接参数排查"),
    ("DICT", "ROOT_CAUSE", "RC_SUPPLIER_LOT", "MITIGATED_BY", "DICT", "ACTION_TEMPLATE", "ACT_CONTAIN_SUP", 2.0, 4, "供应商围堵与8D整改"),
    ("DICT", "ROOT_CAUSE", "RC_CMM_PROBE", "MITIGATED_BY", "DICT", "ACTION_TEMPLATE", "ACT_RECAL_CMM", 2.0, 5, "三坐标测针与装夹复核"),
]


def _ensure_dict_item(
    conn: sqlite3.Connection, dtype: str, code: str, label: str, parent_code: str = "",
    sort_order: int = 100, extra: Optional[Dict[str, Any]] = None,
) -> bool:
    exists = conn.execute(
        "SELECT 1 FROM dict_items WHERE dict_type=? AND code=?", (dtype, code)
    ).fetchone()
    if exists:
        return False
    now = now_str()
    iid = f"di_{dtype.lower()[:4]}_{hashlib.sha1(f'{dtype}:{code}'.encode('utf-8')).hexdigest()[:8]}"
    conn.execute(
        """INSERT OR IGNORE INTO dict_items
           (id, dict_type, code, label, parent_code, extra_json, sort_order, status, created_at, updated_at)
           VALUES (?, ?, ?, ?, ?, ?, ?, 'ACTIVE', ?, ?)""",
        (iid, dtype, code, label, parent_code, json.dumps(extra or {}, ensure_ascii=False), sort_order, now, now),
    )
    return True


def _ensure_link(
    conn: sqlite3.Connection, src_kind: str, src_type: str, src_id: str, relation: str,
    dst_kind: str, dst_type: str, dst_id: str, weight: float = 1.0, hit_count: int = 0, note: str = "",
) -> bool:
    exists = conn.execute(
        """SELECT 1 FROM ontology_links
           WHERE src_kind=? AND src_type=? AND src_id=? AND relation=? AND dst_kind=? AND dst_type=? AND dst_id=?""",
        (src_kind, src_type, src_id, relation, dst_kind, dst_type, dst_id),
    ).fetchone()
    if exists:
        return False
    now = now_str()
    lid = "ol_" + hashlib.sha1(
        f"{src_kind}:{src_type}:{src_id}:{relation}:{dst_kind}:{dst_type}:{dst_id}".encode("utf-8")
    ).hexdigest()[:10]
    conn.execute(
        """INSERT OR IGNORE INTO ontology_links
           (id, src_kind, src_type, src_id, relation, dst_kind, dst_type, dst_id, weight, hit_count, note, created_at, updated_at)
           VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
        (lid, src_kind, src_type, src_id, relation, dst_kind, dst_type, dst_id, weight, hit_count, note, now, now),
    )
    return True


def seed_demo_ontology(conn: sqlite3.Connection) -> None:
    """Seed realistic automotive Quality Ontology entities & links for demo environments."""
    for dtype, code, label, parent_code, sort_order in STANDARD_QUALITY_ITEMS:
        _ensure_dict_item(conn, dtype, code, label, parent_code, sort_order)

    # Ensure 100% of 3D measurement point areas across all demo objects are present in BODY_AREA
    known_area_codes = {
        "Datum Hole": "DATUM_HOLE",
        "Mating Flange": "MATING_FLANGE",
        "Mounting Boss": "MOUNTING_BOSS",
        "Rear Flange": "REAR_FLANGE",
        "Suspension Seat": "SUSPENSION_SEAT",
        "悬置安装面": "PT_MOUNT_FACE",
        "正时端法兰": "PT_TIMING_FLANGE",
        "气缸孔": "PT_CYL_BORE",
        "缸体顶面": "PT_DECK_FACE",
        "缸盖螺栓孔": "PT_HEAD_BOLT",
        "飞轮端法兰": "PT_FLYWHEEL_FLANGE",
    }
    existing_area_labels = {
        r["label"] for r in conn.execute("SELECT label FROM dict_items WHERE dict_type='BODY_AREA'").fetchall()
    }
    area_sort = 70
    for r in conn.execute("SELECT DISTINCT area FROM measurement_points WHERE TRIM(area) != '' ORDER BY area").fetchall():
        lbl = r["area"].strip()
        if lbl and lbl not in existing_area_labels:
            code = known_area_codes.get(
                lbl, "AREA_" + hashlib.sha1(lbl.encode("utf-8")).hexdigest()[:6].upper()
            )
            _ensure_dict_item(conn, "BODY_AREA", code, lbl, "", area_sort)
            existing_area_labels.add(lbl)
            area_sort += 10

    # Seed realistic BIW / Assembly Fixtures & RPS datums linked to seeded workshops
    demo_fixtures = [
        ("RPS-BIW-SIDE-LH", "OP20 左侧围总拼夹具 (主定位销 A1/B1)", "WS-BODY", 10),
        ("RPS-BIW-SIDE-RH", "OP20 右侧围总拼夹具 (主定位销 A2/B2)", "WS-BODY", 20),
        ("RPS-BIW-FRONT", "OP10 前舱纵梁主定位夹具 (RPS-F1)", "WS-BODY", 30),
        ("RPS-BIW-ROOF", "OP30 顶盖激光焊定位夹具 (RPS-R1)", "WS-BODY", 40),
        ("RPS-BIW-UB", "OP05 下车体电池包基准夹具 (RPS-U1)", "WS-BODY", 50),
        ("RPS-FA-DOOR", "总装四门两盖合装齐平检具 (FVS-D1)", "WS-FINAL", 60),
    ]
    ws_codes = {r["code"] for r in conn.execute("SELECT code FROM dict_items WHERE dict_type='WORKSHOP'").fetchall()}
    for code, label, ws_parent, sort_order in demo_fixtures:
        _ensure_dict_item(conn, "FIXTURE_RPS", code, label, ws_parent if ws_parent in ws_codes else "", sort_order)

    for row in STANDARD_QUALITY_LINKS:
        _ensure_link(conn, *row)

    # Link key demo BIW measurement points to their physical RPS fixtures
    pt_fixture_pairs = [
        ("pt_biw_01", "RPS-BIW-FRONT", "前围与翼子板齐平基准"),
        ("pt_biw_02", "RPS-BIW-SIDE-LH", "A柱上铰链左侧总拼主基准"),
        ("pt_biw_03", "RPS-BIW-SIDE-RH", "A柱上铰链右侧总拼主基准"),
        ("pt_biw_04", "RPS-BIW-SIDE-LH", "B柱锁扣安装面左侧夹具受控"),
        ("pt_biw_05", "RPS-BIW-SIDE-RH", "B柱锁扣安装面右侧夹具受控"),
        ("pt_biw_06", "RPS-BIW-ROOF", "顶盖前横梁激光焊夹具定位"),
        ("pt_biw_09", "RPS-BIW-FRONT", "前纵梁减震塔主定位孔"),
        ("pt_biw_13", "RPS-BIW-UB", "电池包安装柱主基准面"),
        ("pt_fvs_01", "RPS-FA-DOOR", "前门与翼子板外观间隙面差"),
    ]
    existing_pts = {r["id"] for r in conn.execute("SELECT id FROM measurement_points").fetchall()}
    for pid, fcode, note in pt_fixture_pairs:
        if pid in existing_pts:
            _ensure_link(conn, "POINT", "POINT", pid, "CONTROLLED_BY", "DICT", "FIXTURE_RPS", fcode, 1.0, 0, note)

    # Cross-object assembly impact chain: Supplier Casting -> BIW CMM -> Final Assembly FVS
    existing_objs = {r["id"] for r in conn.execute("SELECT id FROM org_objects").fetchall()}
    if {"obj_casting_arch", "obj_biw_cmm"} <= existing_objs:
        _ensure_link(
            conn, "OBJECT", "OBJECT", "obj_casting_arch", "AFFECTS", "OBJECT", "OBJECT", "obj_biw_cmm",
            1.5, 0, "外协后轮罩压铸件直接参与白车身侧围后部总拼定位",
        )
    if {"obj_biw_cmm", "obj_fvs_ext"} <= existing_objs:
        _ensure_link(
            conn, "OBJECT", "OBJECT", "obj_biw_cmm", "AFFECTS", "OBJECT", "OBJECT", "obj_fvs_ext",
            1.8, 0, "白车身四门开口及铰链安装面尺寸直接传导至总装外观间隙面差",
        )


def _clean_text(val: Any, label: str, required: bool = False, max_len: int = 120) -> str:
    if val is None:
        val = ""
    if not isinstance(val, str) or any(ord(c) < 32 for c in val):
        raise AppError(422, f"{label}须为单行有效文本")
    cleaned = val.strip()
    if required and not cleaned:
        raise AppError(422, f"{label}不能为空")
    if len(cleaned) > max_len:
        raise AppError(422, f"{label}长度不能超过 {max_len} 个字符")
    return cleaned


class DictionaryService:
    """Quality Ontology & Data Dictionary CRUD, semantic links, SVG graph, and alert recommendations."""

    def _dict_ref_count(self, dtype: str, code: str, label: str) -> Dict[str, int]:
        obj_cnt = 0
        child_cnt = 0
        link_cnt = self.conn.execute(
            """SELECT COUNT(*) FROM ontology_links
               WHERE (src_kind='DICT' AND src_type=? AND src_id=?)
                  OR (dst_kind='DICT' AND dst_type=? AND dst_id=?)""",
            (dtype, code, dtype, code),
        ).fetchone()[0]
        if dtype == "BRAND":
            obj_cnt = self.conn.execute("SELECT COUNT(*) FROM org_objects WHERE brand = ?", (label,)).fetchone()[0]
            child_cnt = self.conn.execute(
                "SELECT COUNT(*) FROM dict_items WHERE dict_type = 'PROJECT' AND parent_code = ?", (code,)
            ).fetchone()[0]
        elif dtype == "PROJECT":
            obj_cnt = self.conn.execute("SELECT COUNT(*) FROM org_objects WHERE project_code = ?", (code,)).fetchone()[0]
        elif dtype == "PLANT":
            obj_cnt = self.conn.execute("SELECT COUNT(*) FROM org_objects WHERE plant = ?", (label,)).fetchone()[0]
            child_cnt = self.conn.execute(
                "SELECT COUNT(*) FROM dict_items WHERE dict_type = 'WORKSHOP' AND parent_code = ?", (code,)
            ).fetchone()[0]
        elif dtype == "WORKSHOP":
            obj_cnt = self.conn.execute(
                "SELECT COUNT(*) FROM org_objects WHERE org_unit_type = 'WORKSHOP' AND org_unit_name = ?", (label,)
            ).fetchone()[0]
            child_cnt = self.conn.execute(
                "SELECT COUNT(*) FROM dict_items WHERE dict_type IN ('PRODUCTION_LINE', 'FIXTURE_RPS') AND parent_code = ?",
                (code,),
            ).fetchone()[0]
        elif dtype == "SUPPLIER":
            obj_cnt = self.conn.execute(
                "SELECT COUNT(*) FROM org_objects WHERE org_unit_type = 'SUPPLIER' AND (supplier_code = ? OR org_unit_name = ?)",
                (code, label),
            ).fetchone()[0]
        elif dtype == "PRODUCTION_LINE":
            obj_cnt = self.conn.execute(
                "SELECT COUNT(*) FROM org_objects WHERE production_line = ? OR production_line = ?", (code, label)
            ).fetchone()[0]
        elif dtype == "BODY_AREA":
            obj_cnt = self.conn.execute("SELECT COUNT(*) FROM measurement_points WHERE area = ?", (label,)).fetchone()[0]
        elif dtype == "FAILURE_MODE":
            obj_cnt = self.conn.execute(
                "SELECT COUNT(*) FROM alert_ontology WHERE failure_mode_code = ?", (code,)
            ).fetchone()[0]
        elif dtype == "ROOT_CAUSE":
            obj_cnt = self.conn.execute(
                "SELECT COUNT(*) FROM alert_ontology WHERE root_cause_code = ?", (code,)
            ).fetchone()[0]
        elif dtype == "ACTION_TEMPLATE":
            obj_cnt = self.conn.execute(
                "SELECT COUNT(*) FROM alert_ontology WHERE action_template_code = ?", (code,)
            ).fetchone()[0]
        return {
            "object_refs": obj_cnt,
            "child_refs": child_cnt,
            "link_refs": link_cnt,
            "total_refs": obj_cnt + child_cnt + link_cnt,
        }

    def _serialize_dict_item(self, row: sqlite3.Row, parent_labels: Dict[tuple, str]) -> Dict[str, Any]:
        dtype = row["dict_type"]
        meta = DICT_META_BY_TYPE[dtype]
        ptype = meta["parent_type"]
        pcode = row["parent_code"] or ""
        refs = self._dict_ref_count(dtype, row["code"], row["label"])
        return {
            "id": row["id"],
            "dict_type": dtype,
            "domain": meta["domain"],
            "code": row["code"],
            "label": row["label"],
            "parent_code": pcode,
            "parent_label": parent_labels.get((ptype, pcode), "") if (ptype and pcode) else "",
            "extra": json.loads(row["extra_json"] or "{}"),
            "sort_order": row["sort_order"],
            "status": row["status"],
            "object_refs": refs["object_refs"],
            "child_refs": refs["child_refs"],
            "link_refs": refs["link_refs"],
            "ref_count": refs["total_refs"],
            "created_at": row["created_at"],
            "updated_at": row["updated_at"],
        }

    def list_dictionary(
        self,
        user: Dict[str, Any],
        dict_type: Optional[str] = None,
        status: Optional[str] = None,
        parent_code: Optional[str] = None,
        keyword: str = "",
    ) -> Dict[str, Any]:
        all_rows = self.conn.execute(
            "SELECT * FROM dict_items ORDER BY dict_type, sort_order ASC, code ASC"
        ).fetchall()
        parent_labels = {(r["dict_type"], r["code"]): r["label"] for r in all_rows}

        counts: Dict[str, Dict[str, int]] = {
            m["type"]: {"total": 0, "active": 0, "disabled": 0} for m in DICT_TYPE_META
        }
        for r in all_rows:
            if r["dict_type"] not in counts:
                continue
            bucket = counts[r["dict_type"]]
            bucket["total"] += 1
            if r["status"] == "ACTIVE":
                bucket["active"] += 1
            else:
                bucket["disabled"] += 1

        kw = (keyword or "").strip().lower()
        dtype_f = (dict_type or "").strip().upper()
        status_f = (status or "").strip().upper()
        pcode_f = (parent_code or "").strip()

        items = []
        for r in all_rows:
            if r["dict_type"] not in DICT_META_BY_TYPE:
                continue
            if dtype_f and dtype_f != "ALL" and r["dict_type"] != dtype_f:
                continue
            if status_f and status_f != "ALL" and r["status"] != status_f:
                continue
            if pcode_f and pcode_f != "ALL" and (r["parent_code"] or "") != pcode_f:
                continue
            item = self._serialize_dict_item(r, parent_labels)
            if kw:
                hay = f"{item['code']} {item['label']} {item['parent_code']} {item['parent_label']} {json.dumps(item['extra'], ensure_ascii=False)}".lower()
                if kw not in hay:
                    continue
            items.append(item)

        link_total = self.conn.execute("SELECT COUNT(*) FROM ontology_links").fetchone()[0]
        return {
            "domains": ONTOLOGY_DOMAINS,
            "types": DICT_TYPE_META,
            "relations": ONTOLOGY_RELATIONS,
            "counts": counts,
            "link_count": link_total,
            "items": items,
        }

    def _validate_parent(self, dtype: str, parent_code: str) -> str:
        meta = DICT_META_BY_TYPE[dtype]
        ptype = meta["parent_type"]
        pcode = (parent_code or "").strip()
        if not ptype:
            return ""
        if meta["parent_required"] and not pcode:
            plabel = DICT_META_BY_TYPE[ptype]["label"]
            raise AppError(422, f"{meta['label']}必须指定所属{plabel}")
        if pcode:
            parent_row = self.conn.execute(
                "SELECT code, status FROM dict_items WHERE dict_type=? AND code=?", (ptype, pcode)
            ).fetchone()
            if not parent_row:
                plabel = DICT_META_BY_TYPE[ptype]["label"]
                raise AppError(422, f"上级{plabel}编码不存在: {pcode}")
            if parent_row["status"] != "ACTIVE":
                plabel = DICT_META_BY_TYPE[ptype]["label"]
                raise AppError(422, f"上级{plabel} [{pcode}] 已停用，请先启用或更换上级")
        return pcode

    def _validate_extra(self, dtype: str, extra: Any) -> Dict[str, Any]:
        if extra is None:
            extra = {}
        if not isinstance(extra, dict):
            raise AppError(422, "扩展属性须为 JSON 对象")
        cleaned: Dict[str, Any] = {}
        if dtype == "PROJECT":
            vehicle = _clean_text(extra.get("vehicle"), "车型标识", required=True)
            cleaned["vehicle"] = vehicle
        return cleaned

    @atomic
    def create_dict_item(self, user: Dict[str, Any], payload: Dict[str, Any]) -> Dict[str, Any]:
        self.check_perm(user, "manageDictionary", "新增质量本体与数据字典项")
        dtype = _clean_text(payload.get("dict_type"), "字典类型", required=True).upper()
        if dtype not in DICT_META_BY_TYPE:
            raise AppError(422, f"不支持的字典类型: {dtype}")
        meta = DICT_META_BY_TYPE[dtype]
        code = _clean_text(payload.get("code"), meta["code_label"], required=True, max_len=64)
        if not CODE_RE.match(code):
            raise AppError(422, f"{meta['code_label']}须以字母或数字开头，仅允许字母、数字、点、短横线与下划线（最长 64 位）")
        label = _clean_text(payload.get("label"), meta["name_label"], required=True, max_len=120)
        parent_code = self._validate_parent(dtype, payload.get("parent_code") or "")
        extra = self._validate_extra(dtype, payload.get("extra"))
        try:
            sort_order = int(payload.get("sort_order", 100))
        except (TypeError, ValueError):
            raise AppError(422, "排序号须为整数")
        if sort_order < 0 or sort_order > 99999:
            raise AppError(422, "排序号范围须在 0 ~ 99999 之间")

        dup_label = self.conn.execute(
            "SELECT code FROM dict_items WHERE dict_type=? AND label=? AND parent_code=?",
            (dtype, label, parent_code),
        ).fetchone()
        if dup_label:
            raise AppError(409, f"{meta['label']}中已存在同名记录「{label}」({dup_label['code']})")

        item_id = f"di_{dtype.lower()[:4]}_{uuid.uuid4().hex[:8]}"
        ts = now_str()
        try:
            self.conn.execute(
                """INSERT INTO dict_items
                   (id, dict_type, code, label, parent_code, extra_json, sort_order, status, created_at, updated_at)
                   VALUES (?, ?, ?, ?, ?, ?, ?, 'ACTIVE', ?, ?)""",
                (item_id, dtype, code, label, parent_code, json.dumps(extra, ensure_ascii=False), sort_order, ts, ts),
            )
        except sqlite3.IntegrityError:
            raise AppError(409, f"{meta['code_label']}已存在: {code}")

        self.write_audit(
            user, "DICT_CREATE", "dict_items", item_id,
            f"新增本体字典 [{meta['label']}] {code} — {label}",
            None, {"dict_type": dtype, "code": code, "label": label, "parent_code": parent_code, "extra": extra},
        )
        return self._get_serialized_dict_item(item_id)

    def _get_serialized_dict_item(self, item_id: str) -> Dict[str, Any]:
        row = self.conn.execute("SELECT * FROM dict_items WHERE id=?", (item_id,)).fetchone()
        if not row:
            raise AppError(404, f"字典项不存在: {item_id}")
        parent_labels = {
            (r["dict_type"], r["code"]): r["label"]
            for r in self.conn.execute("SELECT dict_type, code, label FROM dict_items").fetchall()
        }
        return self._serialize_dict_item(row, parent_labels)

    @atomic
    def update_dict_item(self, user: Dict[str, Any], item_id: str, payload: Dict[str, Any]) -> Dict[str, Any]:
        self.check_perm(user, "manageDictionary", "编辑质量本体与数据字典项")
        row = self.conn.execute("SELECT * FROM dict_items WHERE id=?", (item_id,)).fetchone()
        if not row:
            raise AppError(404, f"字典项不存在: {item_id}")
        dtype = row["dict_type"]
        meta = DICT_META_BY_TYPE[dtype]

        label = _clean_text(payload["label"], meta["name_label"], required=True, max_len=120) if "label" in payload else row["label"]
        parent_code = (
            self._validate_parent(dtype, payload.get("parent_code") or "")
            if "parent_code" in payload
            else (row["parent_code"] or "")
        )
        extra = (
            self._validate_extra(dtype, payload.get("extra"))
            if "extra" in payload
            else json.loads(row["extra_json"] or "{}")
        )
        if "sort_order" in payload:
            try:
                sort_order = int(payload["sort_order"])
            except (TypeError, ValueError):
                raise AppError(422, "排序号须为整数")
            if sort_order < 0 or sort_order > 99999:
                raise AppError(422, "排序号范围须在 0 ~ 99999 之间")
        else:
            sort_order = row["sort_order"]
        status = (payload.get("status") or row["status"]).upper()
        if status not in ("ACTIVE", "DISABLED"):
            raise AppError(422, "状态须为 ACTIVE 或 DISABLED")

        dup_label = self.conn.execute(
            "SELECT code FROM dict_items WHERE dict_type=? AND label=? AND parent_code=? AND id!=?",
            (dtype, label, parent_code, item_id),
        ).fetchone()
        if dup_label:
            raise AppError(409, f"{meta['label']}中已存在同名记录「{label}」({dup_label['code']})")

        before = {
            "label": row["label"], "parent_code": row["parent_code"],
            "extra": json.loads(row["extra_json"] or "{}"),
            "sort_order": row["sort_order"], "status": row["status"],
        }
        after = {
            "label": label, "parent_code": parent_code, "extra": extra,
            "sort_order": sort_order, "status": status,
        }
        ts = now_str()
        self.conn.execute(
            """UPDATE dict_items SET label=?, parent_code=?, extra_json=?, sort_order=?, status=?, updated_at=?
               WHERE id=?""",
            (label, parent_code, json.dumps(extra, ensure_ascii=False), sort_order, status, ts, item_id),
        )

        synced = 0
        if payload.get("sync_objects") and (label != row["label"] or extra != before["extra"]):
            synced = self._cascade_sync_objects(dtype, row["code"], row["label"], label, extra)

        self.write_audit(
            user, "DICT_UPDATE", "dict_items", item_id,
            f"更新本体字典 [{meta['label']}] {row['code']} — {label} (状态={status}, 联动对象={synced})",
            before, after,
        )
        res = self._get_serialized_dict_item(item_id)
        res["synced_objects"] = synced
        return res

    def _cascade_sync_objects(
        self, dtype: str, code: str, old_label: str, new_label: str, extra: Dict[str, Any]
    ) -> int:
        if dtype == "BRAND":
            rows = self.conn.execute(
                "SELECT id, project_code, org_unit_name, name FROM org_objects WHERE brand=?", (old_label,)
            ).fetchall()
            for r in rows:
                bc = f"{new_label} / {r['project_code']} / {r['org_unit_name']} / {r['name']}"
                self.conn.execute("UPDATE org_objects SET brand=?, breadcrumb=? WHERE id=?", (new_label, bc, r["id"]))
            return len(rows)
        if dtype == "PROJECT":
            veh = extra.get("vehicle") or new_label
            cur = self.conn.execute(
                "UPDATE org_objects SET project_name=?, vehicle=? WHERE project_code=?",
                (new_label, veh, code),
            )
            return cur.rowcount
        if dtype == "PLANT":
            cur = self.conn.execute("UPDATE org_objects SET plant=? WHERE plant=?", (new_label, old_label))
            return cur.rowcount
        if dtype == "WORKSHOP":
            rows = self.conn.execute(
                "SELECT id, brand, project_code, name FROM org_objects WHERE org_unit_type='WORKSHOP' AND org_unit_name=?",
                (old_label,),
            ).fetchall()
            for r in rows:
                bc = f"{r['brand']} / {r['project_code']} / {new_label} / {r['name']}"
                self.conn.execute(
                    "UPDATE org_objects SET org_unit_name=?, workshop=?, breadcrumb=? WHERE id=?",
                    (new_label, new_label, bc, r["id"]),
                )
            return len(rows)
        if dtype == "SUPPLIER":
            rows = self.conn.execute(
                "SELECT id, brand, project_code, name FROM org_objects WHERE org_unit_type='SUPPLIER' AND (supplier_code=? OR org_unit_name=?)",
                (code, old_label),
            ).fetchall()
            for r in rows:
                bc = f"{r['brand']} / {r['project_code']} / {new_label} / {r['name']}"
                self.conn.execute(
                    "UPDATE org_objects SET org_unit_name=?, workshop=?, supplier_code=?, breadcrumb=? WHERE id=?",
                    (new_label, new_label, code, bc, r["id"]),
                )
            return len(rows)
        if dtype == "BODY_AREA":
            cur = self.conn.execute("UPDATE measurement_points SET area=? WHERE area=?", (new_label, old_label))
            return cur.rowcount
        return 0

    @atomic
    def delete_dict_item(self, user: Dict[str, Any], item_id: str) -> Dict[str, Any]:
        self.check_perm(user, "manageDictionary", "删除质量本体与数据字典项")
        row = self.conn.execute("SELECT * FROM dict_items WHERE id=?", (item_id,)).fetchone()
        if not row:
            raise AppError(404, f"字典项不存在: {item_id}")
        refs = self._dict_ref_count(row["dict_type"], row["code"], row["label"])
        if refs["total_refs"] > 0:
            raise AppError(
                409,
                f"该实体已被引用（下级字典 {refs['child_refs']} 项、业务对象 {refs['object_refs']} 项、语义关系 {refs['link_refs']} 条），禁止物理删除，请改为「停用」",
            )
        meta = DICT_META_BY_TYPE[row["dict_type"]]
        self.conn.execute("DELETE FROM dict_items WHERE id=?", (item_id,))
        self.write_audit(
            user, "DICT_DELETE", "dict_items", item_id,
            f"删除本体字典 [{meta['label']}] {row['code']} — {row['label']}",
            {"dict_type": row["dict_type"], "code": row["code"], "label": row["label"]}, None,
        )
        return {"deleted": True, "id": item_id}

    @atomic
    def bootstrap_quality_standards(self, user: Dict[str, Any]) -> Dict[str, Any]:
        """Idempotently load standard automotive Quality Ontology templates (Areas, Failure Modes, Root Causes, Actions + Causal Links)."""
        self.check_perm(user, "manageDictionary", "一键导入汽车行业标准质量知识库")
        items_added = 0
        links_added = 0
        for dtype, code, label, parent_code, sort_order in STANDARD_QUALITY_ITEMS:
            if _ensure_dict_item(self.conn, dtype, code, label, parent_code, sort_order):
                items_added += 1
        for row in STANDARD_QUALITY_LINKS:
            if _ensure_link(self.conn, *row):
                links_added += 1
        self.write_audit(
            user, "ONTOLOGY_BOOTSTRAP", "dict_items", "standard_quality_kb",
            f"导入汽车行业标准质量知识库（新增词条 {items_added} 项，语义因果关系 {links_added} 条）",
            None, {"items_added": items_added, "links_added": links_added},
        )
        return {"items_added": items_added, "links_added": links_added}

    # ==================== Semantic Ontology Links & Graph ====================
    def _entity_label_maps(self) -> Dict[str, Dict[Any, str]]:
        dict_map = {
            (r["dict_type"], r["code"]): r["label"]
            for r in self.conn.execute("SELECT dict_type, code, label FROM dict_items").fetchall()
        }
        obj_map = {
            r["id"]: f"[{r['project_code']}] {r['name']}"
            for r in self.conn.execute("SELECT id, project_code, name FROM org_objects").fetchall()
        }
        pt_map = {
            r["id"]: f"{r['point_code']} ({r['area']})"
            for r in self.conn.execute("SELECT id, point_code, area FROM measurement_points").fetchall()
        }
        fd_map = {
            r["id"]: f"{r['func_code']} — {r['name']}"
            for r in self.conn.execute("SELECT id, func_code, name FROM functional_dimensions").fetchall()
        }
        return {"DICT": dict_map, "OBJECT": obj_map, "POINT": pt_map, "FUNC_DIM": fd_map}

    def _resolve_node_label(self, maps: Dict[str, Dict[Any, str]], kind: str, ntype: str, nid: str) -> str:
        if kind == "DICT":
            return maps["DICT"].get((ntype, nid), nid)
        return maps.get(kind, {}).get(nid, nid)

    def _verify_node_exists(self, kind: str, ntype: str, nid: str) -> None:
        if kind == "DICT":
            if ntype not in DICT_META_BY_TYPE:
                raise AppError(422, f"无效的字典实体类型: {ntype}")
            row = self.conn.execute("SELECT 1 FROM dict_items WHERE dict_type=? AND code=?", (ntype, nid)).fetchone()
            if not row:
                raise AppError(422, f"字典实体不存在: {ntype}/{nid}")
        elif kind == "OBJECT":
            if not self.conn.execute("SELECT 1 FROM org_objects WHERE id=?", (nid,)).fetchone():
                raise AppError(422, f"测量对象不存在: {nid}")
        elif kind == "POINT":
            if not self.conn.execute("SELECT 1 FROM measurement_points WHERE id=?", (nid,)).fetchone():
                raise AppError(422, f"测点不存在: {nid}")
        elif kind == "FUNC_DIM":
            if not self.conn.execute("SELECT 1 FROM functional_dimensions WHERE id=?", (nid,)).fetchone():
                raise AppError(422, f"功能尺寸不存在: {nid}")
        else:
            raise AppError(422, f"不支持的本体节点类型: {kind}")

    def list_ontology_links(
        self,
        user: Dict[str, Any],
        relation: Optional[str] = None,
        src_type: Optional[str] = None,
        src_id: Optional[str] = None,
        dst_type: Optional[str] = None,
        dst_id: Optional[str] = None,
    ) -> Dict[str, Any]:
        sql = "SELECT * FROM ontology_links WHERE 1=1"
        params: List[Any] = []
        if relation and relation != "ALL":
            sql += " AND relation = ?"
            params.append(relation.upper())
        if src_type and src_type != "ALL":
            sql += " AND src_type = ?"
            params.append(src_type.upper())
        if src_id:
            sql += " AND src_id = ?"
            params.append(src_id)
        if dst_type and dst_type != "ALL":
            sql += " AND dst_type = ?"
            params.append(dst_type.upper())
        if dst_id:
            sql += " AND dst_id = ?"
            params.append(dst_id)
        sql += " ORDER BY relation, hit_count DESC, weight DESC, id"

        rows = self.conn.execute(sql, params).fetchall()
        maps = self._entity_label_maps()
        rel_labels = {r["code"]: r["label"] for r in ONTOLOGY_RELATIONS}
        out = []
        for r in rows:
            out.append({
                "id": r["id"],
                "src_kind": r["src_kind"],
                "src_type": r["src_type"],
                "src_id": r["src_id"],
                "src_label": self._resolve_node_label(maps, r["src_kind"], r["src_type"], r["src_id"]),
                "relation": r["relation"],
                "relation_label": rel_labels.get(r["relation"], r["relation"]),
                "dst_kind": r["dst_kind"],
                "dst_type": r["dst_type"],
                "dst_id": r["dst_id"],
                "dst_label": self._resolve_node_label(maps, r["dst_kind"], r["dst_type"], r["dst_id"]),
                "weight": r["weight"],
                "hit_count": r["hit_count"],
                "note": r["note"],
                "created_at": r["created_at"],
                "updated_at": r["updated_at"],
            })
        return {"relations": ONTOLOGY_RELATIONS, "links": out}

    @atomic
    def create_ontology_link(self, user: Dict[str, Any], payload: Dict[str, Any]) -> Dict[str, Any]:
        self.check_perm(user, "manageDictionary", "新增质量本体语义关系")
        src_kind = (payload.get("src_kind") or "DICT").strip().upper()
        src_type = (payload.get("src_type") or "").strip().upper()
        src_id = (payload.get("src_id") or "").strip()
        relation = (payload.get("relation") or "").strip().upper()
        dst_kind = (payload.get("dst_kind") or "DICT").strip().upper()
        dst_type = (payload.get("dst_type") or "").strip().upper()
        dst_id = (payload.get("dst_id") or "").strip()
        note = _clean_text(payload.get("note"), "关系备注", required=False, max_len=240)
        try:
            weight = float(payload.get("weight", 1.0))
        except (TypeError, ValueError):
            raise AppError(422, "关系权重须为数值")
        if weight <= 0 or weight > 100:
            raise AppError(422, "关系权重范围须在 (0, 100]")
        if relation not in ("CONTROLLED_BY", "AFFECTS", "CAUSED_BY", "MITIGATED_BY", "BELONGS_TO_AREA"):
            raise AppError(422, f"不支持的本体语义关系: {relation}")
        if (src_kind, src_type, src_id) == (dst_kind, dst_type, dst_id):
            raise AppError(422, "来源节点与目标节点不能相同")

        self._verify_node_exists(src_kind, src_type, src_id)
        self._verify_node_exists(dst_kind, dst_type, dst_id)

        lid = "ol_" + uuid.uuid4().hex[:10]
        ts = now_str()
        try:
            self.conn.execute(
                """INSERT INTO ontology_links
                   (id, src_kind, src_type, src_id, relation, dst_kind, dst_type, dst_id, weight, hit_count, note, created_at, updated_at)
                   VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, 0, ?, ?, ?)""",
                (lid, src_kind, src_type, src_id, relation, dst_kind, dst_type, dst_id, weight, note, ts, ts),
            )
        except sqlite3.IntegrityError:
            raise AppError(409, "相同的本体语义关系已存在")

        self.write_audit(
            user, "ONTOLOGY_LINK_CREATE", "ontology_links", lid,
            f"建立本体关系 {src_type}:{src_id} -[{relation}]-> {dst_type}:{dst_id}",
            None, {"src": f"{src_type}:{src_id}", "relation": relation, "dst": f"{dst_type}:{dst_id}", "note": note},
        )
        return self.list_ontology_links(user, relation=relation, src_id=src_id, dst_id=dst_id)["links"][0]

    @atomic
    def delete_ontology_link(self, user: Dict[str, Any], link_id: str) -> Dict[str, Any]:
        self.check_perm(user, "manageDictionary", "删除质量本体语义关系")
        row = self.conn.execute("SELECT * FROM ontology_links WHERE id=?", (link_id,)).fetchone()
        if not row:
            raise AppError(404, f"本体关系不存在: {link_id}")
        self.conn.execute("DELETE FROM ontology_links WHERE id=?", (link_id,))
        self.write_audit(
            user, "ONTOLOGY_LINK_DELETE", "ontology_links", link_id,
            f"删除本体关系 {row['src_type']}:{row['src_id']} -[{row['relation']}]-> {row['dst_type']}:{row['dst_id']}",
            dict(row), None,
        )
        return {"deleted": True, "id": link_id}

    def get_ontology_graph(self, user: Dict[str, Any], domain: Optional[str] = None) -> Dict[str, Any]:
        """Build interactive layered graph (nodes + hierarchical & semantic edges) for SVG visualization."""
        dom_filter = (domain or "ALL").upper()
        dict_rows = self.conn.execute(
            "SELECT * FROM dict_items WHERE status='ACTIVE' ORDER BY dict_type, sort_order, code"
        ).fetchall()
        nodes_by_key: Dict[str, Dict[str, Any]] = {}
        edges: List[Dict[str, Any]] = []

        # Layer column index for clean left-to-right SVG layout
        layer_map = {
            "BRAND": 0, "PROJECT": 1, "PLANT": 0, "WORKSHOP": 1, "SUPPLIER": 1, "PRODUCTION_LINE": 2,
            "OBJECT": 2, "BODY_AREA": 2, "FIXTURE_RPS": 3, "POINT": 2,
            "FAILURE_MODE": 0, "ROOT_CAUSE": 1, "ACTION_TEMPLATE": 2,
        }
        dom_colors = {d["code"]: d["color"] for d in ONTOLOGY_DOMAINS}

        for r in dict_rows:
            meta = DICT_META_BY_TYPE.get(r["dict_type"])
            if not meta:
                continue
            if dom_filter != "ALL" and meta["domain"] != dom_filter:
                continue
            key = f"DICT:{r['dict_type']}:{r['code']}"
            nodes_by_key[key] = {
                "id": key,
                "kind": "DICT",
                "type": r["dict_type"],
                "type_label": meta["label"],
                "domain": meta["domain"],
                "color": dom_colors.get(meta["domain"], "#0369a1"),
                "layer": layer_map.get(r["dict_type"], 1),
                "code": r["code"],
                "label": r["label"],
            }

        # Add implicit hierarchical edges (parent_code)
        for r in dict_rows:
            meta = DICT_META_BY_TYPE.get(r["dict_type"])
            if not meta or not meta["parent_type"] or not r["parent_code"]:
                continue
            src_key = f"DICT:{meta['parent_type']}:{r['parent_code']}"
            dst_key = f"DICT:{r['dict_type']}:{r['code']}"
            if src_key in nodes_by_key and dst_key in nodes_by_key:
                edges.append({
                    "id": f"hier:{src_key}->{dst_key}",
                    "source": src_key,
                    "target": dst_key,
                    "relation": "HAS_CHILD",
                    "label": "下属",
                    "kind": "HIERARCHY",
                    "hit_count": 0,
                })

        # Add explicit ontology_links (including OBJECT / POINT endpoints when visible)
        maps = self._entity_label_maps()
        rel_labels = {r["code"]: r["label"] for r in ONTOLOGY_RELATIONS}
        link_rows = self.conn.execute("SELECT * FROM ontology_links ORDER BY relation, hit_count DESC, id").fetchall()
        for lr in link_rows:
            src_key = f"{lr['src_kind']}:{lr['src_type']}:{lr['src_id']}"
            dst_key = f"{lr['dst_kind']}:{lr['dst_type']}:{lr['dst_id']}"

            def _ensure_extra_node(k: str, kind: str, ntype: str, nid: str) -> bool:
                if k in nodes_by_key:
                    return True
                if kind == "OBJECT" and dom_filter in ("ALL", "ORG", "PROCESS"):
                    nodes_by_key[k] = {
                        "id": k, "kind": "OBJECT", "type": "OBJECT", "type_label": "测量对象",
                        "domain": "ORG", "color": "#0284c7", "layer": 2, "code": nid,
                        "label": self._resolve_node_label(maps, kind, ntype, nid),
                    }
                    return True
                if kind == "POINT" and dom_filter in ("ALL", "PROCESS"):
                    nodes_by_key[k] = {
                        "id": k, "kind": "POINT", "type": "POINT", "type_label": "关键测点",
                        "domain": "PROCESS", "color": "#0891b2", "layer": 2, "code": nid,
                        "label": self._resolve_node_label(maps, kind, ntype, nid),
                    }
                    return True
                return False

            s_ok = _ensure_extra_node(src_key, lr["src_kind"], lr["src_type"], lr["src_id"])
            d_ok = _ensure_extra_node(dst_key, lr["dst_kind"], lr["dst_type"], lr["dst_id"])
            if s_ok and d_ok:
                edges.append({
                    "id": lr["id"],
                    "source": src_key,
                    "target": dst_key,
                    "relation": lr["relation"],
                    "label": rel_labels.get(lr["relation"], lr["relation"]),
                    "kind": "SEMANTIC",
                    "weight": lr["weight"],
                    "hit_count": lr["hit_count"],
                    "note": lr["note"],
                })

        return {"domains": ONTOLOGY_DOMAINS, "nodes": list(nodes_by_key.values()), "edges": edges}

    # ==================== Point <-> Fixture/RPS Binding ====================
    @atomic
    def set_point_fixtures(self, user: Dict[str, Any], point_id: str, payload: Dict[str, Any]) -> Dict[str, Any]:
        self.check_perm(user, "editMasterData", "绑定测点受控夹具与定位基准")
        pt = self.conn.execute("SELECT id, object_id, point_code FROM measurement_points WHERE id=?", (point_id,)).fetchone()
        if not pt:
            raise AppError(404, f"测点不存在: {point_id}")
        self.check_object_scope(user, pt["object_id"])
        fixture_codes = payload.get("fixture_codes") or []
        if not isinstance(fixture_codes, list):
            raise AppError(422, "fixture_codes 须为列表")
        cleaned = []
        for fc in fixture_codes:
            code = str(fc or "").strip()
            if not code:
                continue
            row = self.conn.execute(
                "SELECT code FROM dict_items WHERE dict_type='FIXTURE_RPS' AND code=? AND status='ACTIVE'", (code,)
            ).fetchone()
            if not row:
                raise AppError(422, f"夹具/RPS 基准 [{code}] 未在质量本体中启用")
            if code not in cleaned:
                cleaned.append(code)

        self.conn.execute(
            """DELETE FROM ontology_links
               WHERE src_kind='POINT' AND src_type='POINT' AND src_id=?
                 AND relation='CONTROLLED_BY' AND dst_kind='DICT' AND dst_type='FIXTURE_RPS'""",
            (point_id,),
        )
        for code in cleaned:
            _ensure_link(self.conn, "POINT", "POINT", point_id, "CONTROLLED_BY", "DICT", "FIXTURE_RPS", code, 1.0, 0, "测点主数据绑定")

        self.write_audit(
            user, "POINT_ONTOLOGY_BIND", "measurement_points", pt["point_code"],
            f"绑定测点 {pt['point_code']} 受控夹具/RPS: {', '.join(cleaned) or '无'}",
            None, {"point_id": point_id, "fixture_codes": cleaned},
        )
        return {"point_id": point_id, "fixture_codes": cleaned}

    # ==================== Alert Smart Ontology Recommendations & Closed-Loop Learning ====================
    def recommend_alert_knowledge(self, user: Dict[str, Any], alert_id: str) -> Dict[str, Any]:
        row = self.conn.execute("SELECT * FROM dimension_alerts WHERE id=?", (alert_id,)).fetchone()
        if not row:
            raise AppError(404, f"报警单不存在: {alert_id}")
        self.check_object_scope(user, row["object_id"])

        # 1. Bound fixtures/RPS for this point
        fixtures = []
        if row["point_id"]:
            frows = self.conn.execute(
                """SELECT d.code, d.label, d.parent_code, l.note
                   FROM ontology_links l
                   JOIN dict_items d ON d.dict_type='FIXTURE_RPS' AND d.code=l.dst_id
                   WHERE l.src_kind='POINT' AND l.src_id=? AND l.relation='CONTROLLED_BY'""",
                (row["point_id"],),
            ).fetchall()
            fixtures = [dict(r) for r in frows]

        # 2. Cross-object assembly impact chain (upstream & downstream AFFECTS)
        upstream = [
            {"id": r["id"], "name": r["name"], "project_code": r["project_code"], "note": r["note"]}
            for r in self.conn.execute(
                """SELECT o.id, o.name, o.project_code, l.note
                   FROM ontology_links l JOIN org_objects o ON o.id=l.src_id
                   WHERE l.src_kind='OBJECT' AND l.dst_kind='OBJECT' AND l.relation='AFFECTS' AND l.dst_id=?""",
                (row["object_id"],),
            ).fetchall()
        ]
        downstream = [
            {"id": r["id"], "name": r["name"], "project_code": r["project_code"], "note": r["note"]}
            for r in self.conn.execute(
                """SELECT o.id, o.name, o.project_code, l.note
                   FROM ontology_links l JOIN org_objects o ON o.id=l.dst_id
                   WHERE l.src_kind='OBJECT' AND l.dst_kind='OBJECT' AND l.relation='AFFECTS' AND l.src_id=?""",
                (row["object_id"],),
            ).fetchall()
        ]

        # 3. Map alert rule_type to suggested failure_mode_code
        rule_to_fm = {
            "DRIFT": "FM_MEAN_SHIFT",
            "CONSECUTIVE_OOT": "FM_CONSECUTIVE_OOT",
            "LOW_CPK": "FM_HIGH_SPREAD",
            "CPK_DROP": "FM_HIGH_SPREAD",
            "SINGLE_OOT": "FM_SINGLE_SPIKE",
            "LOW_PASS": "FM_LOW_PASS",
        }
        onto_row = self.conn.execute(
            "SELECT failure_mode_code FROM alert_ontology WHERE alert_id=?", (alert_id,)
        ).fetchone()
        suggested_fm = (onto_row["failure_mode_code"] if onto_row else "") or rule_to_fm.get(row["rule_type"], "")

        # 4. Traverse FAILURE_MODE -[CAUSED_BY]-> ROOT_CAUSE -[MITIGATED_BY]-> ACTION_TEMPLATE
        rec_causes = []
        if suggested_fm:
            crows = self.conn.execute(
                """SELECT d.code, d.label, l.weight, l.hit_count, l.note
                   FROM ontology_links l
                   JOIN dict_items d ON d.dict_type='ROOT_CAUSE' AND d.code=l.dst_id AND d.status='ACTIVE'
                   WHERE l.src_kind='DICT' AND l.src_type='FAILURE_MODE' AND l.src_id=? AND l.relation='CAUSED_BY'
                   ORDER BY (l.hit_count * 2 + l.weight) DESC, d.sort_order ASC
                   LIMIT 5""",
                (suggested_fm,),
            ).fetchall()
            for cr in crows:
                arows = self.conn.execute(
                    """SELECT d.code, d.label, l.weight, l.hit_count
                       FROM ontology_links l
                       JOIN dict_items d ON d.dict_type='ACTION_TEMPLATE' AND d.code=l.dst_id AND d.status='ACTIVE'
                       WHERE l.src_kind='DICT' AND l.src_type='ROOT_CAUSE' AND l.src_id=? AND l.relation='MITIGATED_BY'
                       ORDER BY (l.hit_count * 2 + l.weight) DESC, d.sort_order ASC
                       LIMIT 3""",
                    (cr["code"],),
                ).fetchall()
                rec_causes.append({
                    "code": cr["code"],
                    "label": cr["label"],
                    "hit_count": cr["hit_count"],
                    "weight": cr["weight"],
                    "note": cr["note"],
                    "actions": [dict(a) for a in arows],
                })

        # 5. Full active catalogs for dropdown selection
        def _active(dtype: str) -> List[Dict[str, str]]:
            return [
                {"code": r["code"], "label": r["label"]}
                for r in self.conn.execute(
                    "SELECT code, label FROM dict_items WHERE dict_type=? AND status='ACTIVE' ORDER BY sort_order, code",
                    (dtype,),
                ).fetchall()
            ]

        return {
            "alert_id": alert_id,
            "suggested_failure_mode": suggested_fm,
            "fixtures": fixtures,
            "impact_chain": {"upstream": upstream, "downstream": downstream},
            "recommendations": rec_causes,
            "catalogs": {
                "failure_modes": _active("FAILURE_MODE"),
                "root_causes": _active("ROOT_CAUSE"),
                "action_templates": _active("ACTION_TEMPLATE"),
            },
        }

    def record_alert_ontology_feedback(
        self, failure_mode_code: str, root_cause_code: str, action_template_code: str
    ) -> int:
        """Reinforce hit_count (or learn new causal link) whenever an alert closes with structured ontology codes."""
        reinforced = 0
        now = now_str()
        pairs = []
        if failure_mode_code and root_cause_code:
            pairs.append(("FAILURE_MODE", failure_mode_code, "CAUSED_BY", "ROOT_CAUSE", root_cause_code))
        if root_cause_code and action_template_code:
            pairs.append(("ROOT_CAUSE", root_cause_code, "MITIGATED_BY", "ACTION_TEMPLATE", action_template_code))
        for stype, sid, rel, dtype, did in pairs:
            s_ok = self.conn.execute("SELECT 1 FROM dict_items WHERE dict_type=? AND code=?", (stype, sid)).fetchone()
            d_ok = self.conn.execute("SELECT 1 FROM dict_items WHERE dict_type=? AND code=?", (dtype, did)).fetchone()
            if not (s_ok and d_ok):
                continue
            cur = self.conn.execute(
                """UPDATE ontology_links SET hit_count = hit_count + 1, updated_at = ?
                   WHERE src_kind='DICT' AND src_type=? AND src_id=? AND relation=?
                     AND dst_kind='DICT' AND dst_type=? AND dst_id=?""",
                (now, stype, sid, rel, dtype, did),
            )
            if cur.rowcount == 0:
                _ensure_link(self.conn, "DICT", stype, sid, rel, "DICT", dtype, did, 1.0, 1, "由报警闭环自动沉淀")
            reinforced += 1
        return reinforced

    # ==================== Strict Org Dictionary Enforcement ====================
    def _lookup_dict(self, dtype: str, code_or_label: str) -> Optional[sqlite3.Row]:
        val = (code_or_label or "").strip()
        if not val:
            return None
        return self.conn.execute(
            "SELECT * FROM dict_items WHERE dict_type=? AND (code=? OR label=?) ORDER BY CASE WHEN code=? THEN 0 ELSE 1 END LIMIT 1",
            (dtype, val, val, val),
        ).fetchone()

    def resolve_strict_object_dict(
        self, payload: Dict[str, Any], existing: Optional[sqlite3.Row] = None
    ) -> Dict[str, Any]:
        """Strictly verify all 6 org dictionary fields and return canonicalized org_objects values."""
        def _require_active(row: Optional[sqlite3.Row], dtype: str, raw: str, unchanged: bool) -> sqlite3.Row:
            label = DICT_META_BY_TYPE[dtype]["label"]
            if not row:
                raise AppError(422, f"「{label}」({raw or '空'}) 未在质量本体与数据字典中维护，请先前往添加")
            if row["status"] != "ACTIVE" and not unchanged:
                raise AppError(422, f"「{label}」[{row['label']}] 已停用，请选择已启用的字典项")
            return row

        brand_input = (payload.get("brand_code") or payload.get("brand") or (existing["brand"] if existing else "") or "").strip()
        brand_row = self._lookup_dict("BRAND", brand_input)
        brand_unchanged = bool(existing and brand_row and brand_row["label"] == existing["brand"])
        brand_row = _require_active(brand_row, "BRAND", brand_input, brand_unchanged)

        proj_input = (payload.get("project_code") or (existing["project_code"] if existing else "") or "").strip()
        proj_row = self._lookup_dict("PROJECT", proj_input)
        proj_unchanged = bool(existing and proj_row and proj_row["code"] == existing["project_code"])
        proj_row = _require_active(proj_row, "PROJECT", proj_input, proj_unchanged)
        if (proj_row["parent_code"] or "") != brand_row["code"]:
            raise AppError(
                422,
                f"项目 [{proj_row['code']}] 在数据字典中归属品牌 [{proj_row['parent_code']}]，与所选品牌 [{brand_row['code']}] 不一致",
            )
        proj_extra = json.loads(proj_row["extra_json"] or "{}")
        vehicle = (proj_extra.get("vehicle") or payload.get("vehicle") or proj_row["label"]).strip()

        plant_input = (payload.get("plant_code") or payload.get("plant") or (existing["plant"] if existing else "") or "").strip()
        plant_row = self._lookup_dict("PLANT", plant_input)
        plant_unchanged = bool(existing and plant_row and plant_row["label"] == existing["plant"])
        plant_row = _require_active(plant_row, "PLANT", plant_input, plant_unchanged)

        raw_utype = payload.get("org_unit_type")
        if raw_utype is not None and str(raw_utype).strip():
            org_unit_type = str(raw_utype).strip().upper()
        elif existing:
            org_unit_type = existing["org_unit_type"]
        else:
            src = (payload.get("source_type") or "CMM").upper()
            org_unit_type = "SUPPLIER" if (src == "COMPONENT" or bool(payload.get("supplier_code"))) else "WORKSHOP"
        if org_unit_type not in ("WORKSHOP", "SUPPLIER"):
            raise AppError(422, "组织类型须为 WORKSHOP（车间）或 SUPPLIER（供应商）")

        if org_unit_type == "SUPPLIER":
            sup_input = (
                payload.get("org_unit_code")
                or payload.get("supplier_code")
                or payload.get("org_unit_name")
                or (existing["supplier_code"] or existing["org_unit_name"] if existing else "")
                or ""
            ).strip()
            sup_row = self._lookup_dict("SUPPLIER", sup_input)
            sup_unchanged = bool(
                existing
                and existing["org_unit_type"] == "SUPPLIER"
                and sup_row
                and (sup_row["label"] == existing["org_unit_name"] or sup_row["code"] == existing["supplier_code"])
            )
            sup_row = _require_active(sup_row, "SUPPLIER", sup_input, sup_unchanged)
            org_unit_name = sup_row["label"]
            workshop = sup_row["label"]
            supplier_code = sup_row["code"]
            production_line = ""
        else:
            ws_input = (
                payload.get("org_unit_code")
                or payload.get("org_unit_name")
                or payload.get("workshop")
                or (existing["org_unit_name"] if existing else "")
                or ""
            ).strip()
            ws_row = self._lookup_dict("WORKSHOP", ws_input)
            ws_unchanged = bool(
                existing and existing["org_unit_type"] == "WORKSHOP" and ws_row and ws_row["label"] == existing["org_unit_name"]
            )
            ws_row = _require_active(ws_row, "WORKSHOP", ws_input, ws_unchanged)
            if ws_row["parent_code"] and ws_row["parent_code"] != plant_row["code"]:
                raise AppError(
                    422,
                    f"车间 [{ws_row['label']}] 仅归属工厂 [{ws_row['parent_code']}]，与所选工厂 [{plant_row['code']}] 不一致",
                )
            org_unit_name = ws_row["label"]
            workshop = ws_row["label"]
            supplier_code = ""

            if "production_line_code" in payload or "production_line" in payload:
                line_input = (payload.get("production_line_code") or payload.get("production_line") or "").strip()
            else:
                line_input = (existing["production_line"] if existing else "").strip()
            if line_input:
                line_row = self._lookup_dict("PRODUCTION_LINE", line_input)
                line_unchanged = bool(existing and line_row and line_row["code"] == existing["production_line"])
                line_row = _require_active(line_row, "PRODUCTION_LINE", line_input, line_unchanged)
                if line_row["parent_code"] and line_row["parent_code"] != ws_row["code"]:
                    raise AppError(
                        422,
                        f"产线 [{line_row['code']}] 归属车间 [{line_row['parent_code']}]，与所选车间 [{ws_row['code']}] 不一致",
                    )
                production_line = line_row["code"]
            else:
                production_line = ""

        return {
            "brand": brand_row["label"],
            "project_code": proj_row["code"],
            "project_name": proj_row["label"],
            "vehicle": vehicle,
            "plant": plant_row["label"],
            "org_unit_type": org_unit_type,
            "org_unit_name": org_unit_name,
            "workshop": workshop,
            "supplier_code": supplier_code,
            "production_line": production_line,
        }
