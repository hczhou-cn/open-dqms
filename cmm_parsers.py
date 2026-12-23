"""6 mainstream automotive CMM & metrology measurement interface parsers + sample file generator."""

from __future__ import annotations

import csv
import io
import math
import re
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Dict, List, Optional, Tuple


@dataclass
class ParsedRecord:
    vin: str
    point_code: str
    deviation: float
    actual_val: float
    nominal: float
    measure_time: str
    shift: str
    device_code: str
    source_line: int = 0
    spatial: tuple = ()


# 6 mainstream market CMM / automotive metrology interface profiles
INTERFACE_PROFILES: List[Dict[str, object]] = [
    {
        "code": "QDAS_DFQ",
        "name": "Q-DAS 标准接口 (.dfq / .dfd)",
        "vendor": "Hexagon Q-DAS (汽车通用)",
        "category": "CMM / 通用统计",
        "extensions": [".dfq", ".dfd", ".txt"],
        "sample_file": "sample_qdas.dfq",
        "description": "汽车行业广泛使用的 K 字段统计交换格式（K0001实测/K0004时间/K0014 VIN/K2001测点/K2101名义），兼容主流三坐标与主机厂统计交换规范。",
        "format_hint": "K2001/1 1000G41-40352_X | K2101/1 0.000 | K0014 XDMNOVAS26008135 | K0004 2026-12-15 11:05:00 | K0001/1 0.185",
    },
    {
        "code": "HEXAGON_PCDMIS",
        "name": "海克斯康 PC-DMIS 接口 (.dmo / .txt / .rpt)",
        "vendor": "Hexagon Manufacturing Intelligence",
        "category": "三坐标 CMM",
        "extensions": [".dmo", ".txt", ".rpt"],
        "sample_file": "sample_pcdmis.dmo",
        "description": "全球汽车白车身三坐标主力软件 PC-DMIS 标准 DMIS/DMO 及文本检验报告接口（支持 VIN 报头、DIM LOC 与 AX/NOMINAL/+TOL/-TOL/MEAS/DEV 表格行）。",
        "format_hint": "VIN: XDMNOVAS26008136 | DIM 1000G41-40352_X  X  0.000  1.000  -1.000  0.215  0.215",
    },
    {
        "code": "ZEISS_CALYPSO",
        "name": "蔡司 ZEISS CALYPSO 接口 (_chr.txt / .chr)",
        "vendor": "Carl Zeiss Industrial Metrology",
        "category": "三坐标 CMM",
        "extensions": [".txt", ".chr", ".tsv"],
        "sample_file": "sample_zeiss_calypso_chr.txt",
        "description": "蔡司三坐标 CALYPSO 经典 Table File（Tab 分隔特征表 `_chr.txt`），字段包含 planid / partnb(VIN) / id(测点) / nom / uptol / lowtol / actual / dev。",
        "format_hint": "planid<TAB>partnb<TAB>id<TAB>nom<TAB>uptol<TAB>lowtol<TAB>actual<TAB>dev<TAB>time",
    },
    {
        "code": "METROLOG_X4",
        "name": "Metrolog X4 / XG 白车身接口 (.txt / .asc / .csv)",
        "vendor": "Metrologic Group (Sandvik)",
        "category": "三坐标 CMM / 跟踪仪",
        "extensions": [".txt", ".asc", ".csv"],
        "sample_file": "sample_metrolog_x4.txt",
        "description": "欧美与合资车企焊装白车身三坐标与激光跟踪仪标配 Metrolog X4 导出接口，采用 #VIN 报头与分号分隔特征行。",
        "format_hint": "#VIN=XDMNOVAS26008138 | Feature;Axis;Nominal;Actual;Deviation;Tol+;Tol-;Shift",
    },
    {
        "code": "POLYWORKS_INSPECTOR",
        "name": "PolyWorks Inspector 接口 (.txt / .csv)",
        "vendor": "InnovMetric PolyWorks",
        "category": "CMM / 蓝光扫描通用",
        "extensions": [".txt", ".csv"],
        "sample_file": "sample_polyworks.csv",
        "description": "覆盖三坐标探针与蓝光/激光扫描测量的 PolyWorks 特征控制表（Control, Nominal, Measured, Deviation, TolMin, TolMax, VIN）。",
        "format_hint": "Control,Nominal,Measured,Deviation,TolMin,TolMax,VIN,Timestamp",
    },
    {
        "code": "STANDARD_CSV",
        "name": "VDQS 通用标准模板 (.csv 长表/宽表)",
        "vendor": "VDQS 通用 / FVS / BVS / 供应商",
        "category": "通用 / 在线视觉 / 外协",
        "extensions": [".csv"],
        "sample_file": "sample_standard.csv",
        "description": "支持标准长表（vin,point_code,deviation,measure_time,shift）与宽表（vin,shift,PT1,PT2,...）自动识别，便于在线视觉系统与外协供应商快速接入。",
        "format_hint": "vin,point_code,actual_val,deviation,measure_time,shift,device_code",
    },
]

PROFILE_BY_CODE: Dict[str, Dict[str, object]] = {p["code"]: p for p in INTERFACE_PROFILES}


def _now_iso() -> str:
    return datetime.now().strftime("%Y-%m-%d %H:%M:%S")


def detect_interface(text: str, file_name: str = "") -> str:
    """Auto-sniff measurement interface from file extension and content signatures."""
    low_name = (file_name or "").lower()
    head = text[:1500]
    if low_name.endswith((".dfq", ".dfd")) or re.search(r"(?m)^K2001(/|\s)", head) or re.search(r"(?m)^K0001(/|\s)", head):
        return "QDAS_DFQ"
    if low_name.endswith((".dmo", ".rpt")) or "DMISMN/" in head or re.search(r"(?m)^(DIM\s+|OUTPUT/FA)", head):
        return "HEXAGON_PCDMIS"
    if low_name.endswith((".chr", "_chr.txt")) or ("\t" in head and "partnb" in head.lower() and "actual" in head.lower()):
        return "ZEISS_CALYPSO"
    if "#METROLOG" in head.upper() or (";" in head and "Feature;Axis;Nominal" in head):
        return "METROLOG_X4"
    if "Control,Nominal,Measured" in head or "#POLYWORKS" in head.upper():
        return "POLYWORKS_INSPECTOR"
    return "STANDARD_CSV"


def parse_qdas_dfq(text: str) -> List[ParsedRecord]:
    """Parse Q-DAS DFQ K-field format (supports indexed K2001/1..N and block format)."""
    point_codes: Dict[str, str] = {}
    nominals: Dict[str, float] = {}
    vins: Dict[str, str] = {}
    times: Dict[str, str] = {}
    shifts: Dict[str, str] = {}
    device = "CMM-QDAS-01"
    global_vin = "LSG_QDAS_UNKNOWN"
    global_time = ""
    global_shift = "A班"
    records: List[ParsedRecord] = []

    for line_no, raw_line in enumerate(text.splitlines(), 1):
        line = raw_line.strip()
        if not line or line.startswith("#"):
            continue
        m = re.match(r"^(K\d{4})(?:/(\d+))?\s+(.*)$", line)
        if not m:
            continue
        kcode, idx, val = m.group(1), m.group(2) or "0", m.group(3).strip()
        if kcode == "K2001":
            point_codes[idx] = val
        elif kcode == "K2101":
            nominals[idx] = float(val)
        elif kcode == "K0014":
            if idx == "0":
                if records and val != global_vin:
                    global_time = ""
                global_vin = val
                vins.clear()
                times.clear()
                shifts.clear()
            else:
                vins[idx] = val
        elif kcode == "K0004":
            if idx == "0":
                global_time = val
            else:
                times[idx] = val
        elif kcode == "K0008":
            if idx == "0":
                global_shift = val
            else:
                shifts[idx] = val
        elif kcode in ("K1001", "K2401"):
            device = val[:32] or device
        elif kcode == "K0001":
            pcode = point_codes.get(idx) or point_codes.get("0")
            if not pcode:
                raise ValueError("Q-DAS 数值前缺少测点编码，请检查 K2001")
            if not times.get(idx, global_time):
                raise ValueError(f"第 {line_no} 行 DFQ 缺少本次测量时间 K0004")
            actual = float(val)
            nom = nominals.get(idx, nominals.get("0", 0.0))
            records.append(
                ParsedRecord(
                    vins.get(idx, global_vin),
                    pcode,
                    round(actual - nom, 4),
                    actual,
                    nom,
                    times.get(idx, global_time),
                    shifts.get(idx, global_shift),
                    device,
                    line_no,
                )
            )
    return records


def parse_hexagon_pcdmis(text: str) -> List[ParsedRecord]:
    """Parse Hexagon PC-DMIS .dmo / .txt inspection report."""
    vin = "LSG_PCDMIS_UNKNOWN"
    mtime = _now_iso()
    shift = "A班"
    device = "CMM-PCDMIS-01"
    records: List[ParsedRecord] = []

    for line_no, raw_line in enumerate(text.splitlines(), 1):
        line = raw_line.strip()
        if not line:
            continue
        m_vin = re.match(r"^(?:VIN|SER\s*NO|SERIAL|PART\s*NB)\s*[:=]\s*(\S+)", line, re.I)
        if m_vin:
            vin = m_vin.group(1).strip()
            continue
        m_dt = re.match(r"^(?:DATE|TIME|MEASURE_TIME)\s*[:=]\s*(.+)$", line, re.I)
        if m_dt:
            mtime = m_dt.group(1).strip()
            continue
        m_sh = re.match(r"^SHIFT\s*[:=]\s*(\S+)", line, re.I)
        if m_sh:
            shift = m_sh.group(1).strip()
            continue
        m_dev = re.match(r"^(?:CMM|MACHINE|DEVICE)\s*[:=]\s*(\S+)", line, re.I)
        if m_dev:
            device = m_dev.group(1).strip()
            continue

        # Pattern 1: DIM <CODE> <AXIS> <NOM> <+TOL> <-TOL> <MEAS> <DEV>
        m_dim = re.match(
            r"^(?:DIM\s+)?([A-Za-z0-9_\-/]+)\s+(?:[XYZT]|GAP|FLUSH|DIA)\s+([+-]?\d+(?:\.\d+)?)\s+([+-]?\d+(?:\.\d+)?)\s+([+-]?\d+(?:\.\d+)?)\s+([+-]?\d+(?:\.\d+)?)\s+([+-]?\d+(?:\.\d+)?)",
            line,
        )
        if m_dim:
            pcode = m_dim.group(1)
            nom = float(m_dim.group(2))
            actual = float(m_dim.group(5))
            dev = float(m_dim.group(6))
            records.append(
                ParsedRecord(
                    vin=vin,
                    point_code=pcode,
                    deviation=round(dev, 4),
                    actual_val=actual,
                    nominal=nom,
                    measure_time=mtime,
                    shift=shift,
                    device_code=device,
                    source_line=line_no,
                )
            )
            continue

        # Pattern 2: DMIS OUTPUT/FA(<CODE>),DEV,<VAL>
        m_fa = re.match(r"^OUTPUT/FA\(([^)]+)\)\s*,\s*([+-]?\d+(?:\.\d+)?)(?:\s*,\s*([+-]?\d+(?:\.\d+)?))?", line, re.I)
        if m_fa:
            pcode = m_fa.group(1).strip()
            actual = float(m_fa.group(2))
            nom = float(m_fa.group(3)) if m_fa.group(3) else 0.0
            records.append(
                ParsedRecord(
                    vin=vin,
                    point_code=pcode,
                    deviation=round(actual - nom, 4),
                    actual_val=actual,
                    nominal=nom,
                    measure_time=mtime,
                    shift=shift,
                    device_code=device,
                    source_line=line_no,
                )
            )
    return records


def parse_zeiss_calypso(text: str) -> List[ParsedRecord]:
    """Parse ZEISS CALYPSO Table File (_chr.txt, tab-delimited)."""
    records: List[ParsedRecord] = []
    reader = csv.DictReader(io.StringIO(text), delimiter="\t")
    if not reader.fieldnames:
        return records
    norm_fields = {f.strip().lower(): f for f in reader.fieldnames}
    for row in reader:
        def get_col(*names: str, default: str = "") -> str:
            for nm in names:
                orig = norm_fields.get(nm)
                if orig and row.get(orig) is not None:
                    return row[orig].strip()
            return default

        pcode = get_col("id", "feature", "point_code", "characteristic")
        if not pcode:
            continue
        vin = get_col("partnb", "vin", "part_id", default="LSG_ZEISS_UNKNOWN")
        nom = float(get_col("nom", "nominal", default="0") or 0)
        actual_s = get_col("actual", "meas", "measured")
        dev_s = get_col("dev", "deviation")
        if dev_s != "":
            dev = float(dev_s)
            actual = float(actual_s) if actual_s != "" else nom + dev
        elif actual_s != "":
            actual = float(actual_s)
            dev = actual - nom
        else:
            continue
        mtime = get_col("time", "timestamp", "measure_time", default=_now_iso())
        shift = get_col("shift", default="A班")
        device = get_col("cmm", "device", "planid", default="CMM-ZEISS-CALYPSO")
        records.append(
            ParsedRecord(
                vin=vin,
                point_code=pcode,
                deviation=round(dev, 4),
                actual_val=actual,
                nominal=nom,
                measure_time=mtime,
                shift=shift,
                device_code=device[:32],
                source_line=reader.line_num,
            )
        )
    return records


def parse_metrolog_x4(text: str) -> List[ParsedRecord]:
    """Parse Metrolog X4/XG semicolon-delimited report."""
    vin = "LSG_METROLOG_UNKNOWN"
    mtime = _now_iso()
    device = "CMM-METROLOG-X4"
    data_lines: List[str] = []
    line_numbers = []

    for line_no, raw_line in enumerate(text.splitlines(), 1):
        line = raw_line.strip()
        if not line:
            continue
        if line.startswith("#"):
            m_v = re.search(r"VIN\s*=\s*(\S+)", line, re.I)
            if m_v:
                vin = m_v.group(1)
            m_t = re.search(r"TIME\s*=\s*([0-9\-: ]+)", line, re.I)
            if m_t:
                mtime = m_t.group(1).strip()
            m_d = re.search(r"DEVICE\s*=\s*(\S+)", line, re.I)
            if m_d:
                device = m_d.group(1)
            continue
        data_lines.append(line)
        line_numbers.append(line_no)

    records: List[ParsedRecord] = []
    if not data_lines:
        return records
    reader = csv.DictReader(io.StringIO("\n".join(data_lines)), delimiter=";")
    if not reader.fieldnames:
        return records
    norm = {f.strip().lower(): f for f in reader.fieldnames}
    for row in reader:
        def g(*names: str, default: str = "") -> str:
            for nm in names:
                orig = norm.get(nm)
                if orig and row.get(orig) is not None:
                    return row[orig].strip()
            return default

        pcode = g("feature", "point", "point_code", "id")
        if not pcode:
            continue
        row_vin = g("vin", default=vin) or vin
        nom = float(g("nominal", "nom", default="0") or 0)
        dev_s = g("deviation", "dev")
        act_s = g("actual", "measured")
        if dev_s != "":
            dev = float(dev_s)
            actual = float(act_s) if act_s != "" else nom + dev
        elif act_s != "":
            actual = float(act_s)
            dev = actual - nom
        else:
            continue
        shift = g("shift", default="A班") or "A班"
        records.append(
            ParsedRecord(
                vin=row_vin,
                point_code=pcode,
                deviation=round(dev, 4),
                actual_val=actual,
                nominal=nom,
                measure_time=mtime,
                shift=shift,
                device_code=device,
                source_line=line_numbers[reader.line_num - 1],
            )
        )
    return records


def parse_polyworks_inspector(text: str) -> List[ParsedRecord]:
    """Parse InnovMetric PolyWorks Inspector control table (.csv / .txt)."""
    default_vin = "LSG_POLYWORKS_UNKNOWN"
    default_time = _now_iso()
    data_lines: List[str] = []
    line_numbers = []
    for line_no, raw_line in enumerate(text.splitlines(), 1):
        line = raw_line.strip()
        if not line:
            continue
        if line.startswith("#"):
            mv = re.search(r"VIN\s*[:=]\s*(\S+)", line, re.I)
            if mv:
                default_vin = mv.group(1)
            continue
        data_lines.append(line)
        line_numbers.append(line_no)

    records: List[ParsedRecord] = []
    if not data_lines:
        return records
    delim = ";" if (";" in data_lines[0] and "," not in data_lines[0]) else ","
    reader = csv.DictReader(io.StringIO("\n".join(data_lines)), delimiter=delim)
    if not reader.fieldnames:
        return records
    norm = {f.strip().lower(): f for f in reader.fieldnames}
    for row in reader:
        def g(*names: str, default: str = "") -> str:
            for nm in names:
                orig = norm.get(nm)
                if orig and row.get(orig) is not None:
                    return row[orig].strip()
            return default

        pcode = g("control", "feature", "point_code", "name")
        if not pcode:
            continue
        vin = g("vin", "piece", "part", default=default_vin) or default_vin
        nom = float(g("nominal", "nom", default="0") or 0)
        dev_s = g("deviation", "dev")
        meas_s = g("measured", "actual")
        if dev_s != "":
            dev = float(dev_s)
            actual = float(meas_s) if meas_s != "" else nom + dev
        elif meas_s != "":
            actual = float(meas_s)
            dev = actual - nom
        else:
            continue
        mtime = g("timestamp", "measure_time", "time", default=default_time) or default_time
        shift = g("shift", default="B班") or "B班"
        records.append(
            ParsedRecord(
                vin=vin,
                point_code=pcode,
                deviation=round(dev, 4),
                actual_val=actual,
                nominal=nom,
                measure_time=mtime,
                shift=shift,
                device_code="POLYWORKS-SCAN-01",
                source_line=line_numbers[reader.line_num - 1],
            )
        )
    return records


def parse_standard_csv(text: str) -> List[ParsedRecord]:
    """Parse VDQS standard CSV in either Long Format or Wide Format."""
    lines = text.splitlines()
    line_numbers = [i for i, ln in enumerate(lines, 1) if ln.strip() and not ln.strip().startswith("#")]
    clean_lines = [lines[i - 1] for i in line_numbers]
    if not clean_lines:
        return []
    reader = csv.DictReader(io.StringIO("\n".join(clean_lines)))
    if not reader.fieldnames:
        return []
    lower_fields = [f.strip().lower() for f in reader.fieldnames]
    norm = {f.strip().lower(): f for f in reader.fieldnames}
    records: List[ParsedRecord] = []

    is_long = any(k in lower_fields for k in ("point_code", "feature", "point"))
    if is_long:
        for row in reader:
            def g(*names: str, default: str = "") -> str:
                for nm in names:
                    orig = norm.get(nm)
                    if orig and row.get(orig) is not None:
                        return row[orig].strip()
                return default

            spatial = ()
            coords = [g("actual_" + axis) for axis in "xyz"]
            frame = g("coordinate_system")
            if any(coords) or frame:
                if not all(coords) or not frame or len(frame) > 80:
                    raise ValueError("实测 XYZ 与 coordinate_system 必须同时提供")
                if g("unit", default="mm").lower() != "mm":
                    raise ValueError("实测 XYZ 仅接受 mm")
                numbers = tuple(map(float, coords))
                if not all(abs(x) < 1e9 for x in numbers):
                    raise ValueError("实测 XYZ 数值无效")
                spatial = (frame, *numbers)
            pcode = g("point_code", "feature", "point")
            vin = g("vin")
            if not pcode or not vin:
                raise ValueError("CSV 缺少测点或 VIN")
            nom = float(g("nominal", default="0") or 0)
            dev_s = g("deviation", "dev")
            act_s = g("actual_val", "actual", "measured")
            if dev_s != "":
                dev = float(dev_s)
                actual = float(act_s) if act_s != "" else nom + dev
            elif act_s != "":
                actual = float(act_s)
                dev = actual - nom
            else:
                raise ValueError(f"源文件第 {line_numbers[reader.line_num-1]} 行缺少实测值和偏差")
            mtime = g("measure_time", "time", default=_now_iso()) or _now_iso()
            shift = g("shift", default="A班") or "A班"
            device = g("device_code", "device", default="VDQS-CSV-IMPORT") or "VDQS-CSV-IMPORT"
            records.append(
                ParsedRecord(
                    vin=vin,
                    point_code=pcode,
                    deviation=round(dev, 4),
                    actual_val=actual,
                    nominal=nom,
                    measure_time=mtime,
                    shift=shift,
                    device_code=device,
                    spatial=spatial,
                    source_line=line_numbers[reader.line_num - 1],
                )
            )
    else:
        # Wide format: vin, measure_time, shift, <PT_CODE_1>, <PT_CODE_2>, ...
        meta_cols = {"vin", "measure_time", "time", "shift", "device_code", "device"}
        pt_cols = [f for f in reader.fieldnames if f.strip().lower() not in meta_cols]
        for row in reader:
            vin = (row.get(norm.get("vin", "")) or "").strip()
            if not vin:
                raise ValueError("CSV 缺少 VIN")
            mtime = (row.get(norm.get("measure_time", norm.get("time", "")), "") or _now_iso()).strip()
            shift = (row.get(norm.get("shift", ""), "A班") or "A班").strip()
            device = (row.get(norm.get("device_code", norm.get("device", "")), "VDQS-WIDE-CSV") or "VDQS-WIDE-CSV").strip()
            for col in pt_cols:
                raw_v = (row.get(col) or "").strip()
                if raw_v == "":
                    continue
                val = float(raw_v)
                records.append(
                    ParsedRecord(
                        vin=vin,
                        point_code=col.strip(),
                        deviation=round(val, 4),
                        actual_val=val,
                        nominal=0.0,
                        measure_time=mtime,
                        shift=shift,
                        device_code=device,
                        source_line=line_numbers[reader.line_num - 1],
                    )
                )
    return records


def parse_measurement_file(text: str, interface_type: str = "AUTO", file_name: str = "") -> Tuple[str, List[ParsedRecord]]:
    """Dispatch to the selected CMM parser (or auto-detect if AUTO)."""
    iface = (interface_type or "AUTO").upper()
    if iface == "AUTO":
        iface = detect_interface(text, file_name)
    dispatch = {
        "QDAS_DFQ": parse_qdas_dfq,
        "HEXAGON_PCDMIS": parse_hexagon_pcdmis,
        "ZEISS_CALYPSO": parse_zeiss_calypso,
        "METROLOG_X4": parse_metrolog_x4,
        "POLYWORKS_INSPECTOR": parse_polyworks_inspector,
        "STANDARD_CSV": parse_standard_csv,
    }
    if iface not in dispatch:
        raise ValueError(f"不支持的测量接口类型: {iface}")
    records = dispatch[iface](text.lstrip("\ufeff"))
    seen = set()
    for i, r in enumerate(records, 1):
        if not r.vin.strip() or r.vin.endswith("_UNKNOWN") or not r.point_code.strip():
            raise ValueError(f"第 {i} 条缺少 VIN 或测点")
        if not all(math.isfinite(x) for x in (r.actual_val, r.nominal, r.deviation)):
            raise ValueError(f"第 {i} 条含无效数值")
        try:
            measured = datetime.fromisoformat(r.measure_time)
            if measured.tzinfo:
                raise ValueError("请使用工厂本地时间")
        except ValueError as exc:
            raise ValueError(f"源文件第 {r.source_line} 行测量时间无效，请使用本地 ISO 日期时间") from exc
        if len(r.measure_time) > 10:
            r.measure_time = measured.isoformat(sep=" ")
        if any(ch in r.vin for ch in "<>\"'\\"):
            raise ValueError(f"源文件第 {r.source_line} 行 VIN 格式无效")
        key = (r.vin, r.point_code.upper(), r.device_code, measured)
        if key in seen:
            raise ValueError(f"第 {i} 条与文件内已有测量重复，请核对 VIN、测点、设备和时间")
        seen.add(key)
    if not records:
        raise ValueError(f"使用接口 [{iface}] 未能解析出任何有效测点记录，请检查所选接口类型与文件格式是否匹配。")
    return iface, records


def build_sample_contents() -> Dict[str, str]:
    """Generate authentic ready-to-upload sample files for all 6 CMM interface profiles."""
    return {
        "sample_qdas.dfq": "\n".join([
            "K0100 5",
            "K1001 CMM-ZEISS-PRISMO-01",
            "K0014 XDMNOVAS26008141",
            "K0004 2026-12-15 11:05:00",
            "K0008 A班",
            "K2001/1 1000G41-40352_X",
            "K2101/1 0.000",
            "K2110/1 -1.000",
            "K2111/1 1.000",
            "K0001/1 0.195",
            "K2001/2 1000G41-40361_X",
            "K2101/2 0.000",
            "K0001/2 0.340",
            "K2001/3 2000B12-10810_Y",
            "K2101/3 0.000",
            "K0001/3 0.510",
            "K2001/4 3000R05-20410_Z",
            "K2101/4 0.000",
            "K0001/4 0.120",
            "K2001/5 4000F01-30110_Z",
            "K2101/5 0.000",
            "K0001/5 -0.085",
        ]) + "\n",
        "sample_pcdmis.dmo": "\n".join([
            "DMISMN/'NOVA_S1_BIW_CMM',05.2",
            "VIN: XDMNOVAS26008142",
            "DATE: 2026-12-15 11:18:00",
            "SHIFT: A班",
            "MACHINE: HEXAGON-GLOBAL-S02",
            "DIM 1000G41-40352_X  X  0.000  1.000  -1.000  0.220  0.220",
            "DIM 1000G41-40361_X  X  0.000  0.800  -0.800  0.480  0.480",
            "DIM 2000B12-10810_Y  Y  0.000  0.750  -0.750  0.920  0.920",
            "DIM 3000R05-20410_Z  Z  0.000  1.000  -1.000  0.145  0.145",
            "DIM 4000F01-30110_Z  Z  0.000  0.700  -0.700  -0.060  -0.060",
        ]) + "\n",
        "sample_zeiss_calypso_chr.txt": "\n".join([
            "planid\tpartnb\tid\tnom\tuptol\tlowtol\tactual\tdev\ttime\tshift",
            "BIW_CALYPSO_P1\tXDMNOVAS26008143\t1000G41-40352_X\t0.000\t1.000\t-1.000\t0.165\t0.165\t2026-12-15 11:30:00\tB班",
            "BIW_CALYPSO_P1\tXDMNOVAS26008143\t1000G41-40361_X\t0.000\t0.800\t-0.800\t0.310\t0.310\t2026-12-15 11:30:00\tB班",
            "BIW_CALYPSO_P1\tXDMNOVAS26008143\t2000B12-10810_Y\t0.000\t0.750\t-0.750\t0.415\t0.415\t2026-12-15 11:30:00\tB班",
            "BIW_CALYPSO_P1\tXDMNOVAS26008143\t3000R05-20410_Z\t0.000\t1.000\t-1.000\t0.095\t0.095\t2026-12-15 11:30:00\tB班",
            "BIW_CALYPSO_P1\tXDMNOVAS26008143\t4000F01-30110_Z\t0.000\t0.700\t-0.700\t-0.040\t-0.040\t2026-12-15 11:30:00\tB班",
        ]) + "\n",
        "sample_metrolog_x4.txt": "\n".join([
            "#METROLOG_X4_EXPORT v4.2",
            "#VIN=XDMNOVAS26008144",
            "#TIME=2026-12-15 11:45:00",
            "#DEVICE=METROLOG-CMM-03",
            "Feature;Axis;Nominal;Actual;Deviation;Tol+;Tol-;Shift",
            "1000G41-40352_X;X;0.000;0.140;0.140;1.000;-1.000;B班",
            "1000G41-40361_X;X;0.000;0.295;0.295;0.800;-0.800;B班",
            "2000B12-10810_Y;Y;0.000;0.380;0.380;0.750;-0.750;B班",
            "3000R05-20410_Z;Z;0.000;0.110;0.110;1.000;-1.000;B班",
            "4000F01-30110_Z;Z;0.000;-0.055;-0.055;0.700;-0.700;B班",
        ]) + "\n",
        "sample_polyworks.csv": "\n".join([
            "#POLYWORKS INSPECTOR 2026 EXPORT",
            "Control,Nominal,Measured,Deviation,TolMin,TolMax,VIN,Timestamp,Shift",
            "1000G41-40352_X,0.000,0.205,0.205,-1.000,1.000,XDMNOVAS26008145,2026-12-15 12:00:00,A班",
            "1000G41-40361_X,0.000,0.365,0.365,-0.800,0.800,XDMNOVAS26008145,2026-12-15 12:00:00,A班",
            "2000B12-10810_Y,0.000,0.440,0.440,-0.750,0.750,XDMNOVAS26008145,2026-12-15 12:00:00,A班",
            "3000R05-20410_Z,0.000,0.130,0.130,-1.000,1.000,XDMNOVAS26008145,2026-12-15 12:00:00,A班",
            "4000F01-30110_Z,0.000,-0.070,-0.070,-0.700,0.700,XDMNOVAS26008145,2026-12-15 12:00:00,A班",
        ]) + "\n",
        "sample_standard.csv": "\n".join([
            "vin,point_code,actual_val,deviation,measure_time,shift,device_code",
            "XDMNOVAS26008146,1000G41-40352_X,0.175,0.175,2026-12-15 12:15:00,A班,DQMS-STD-01",
            "XDMNOVAS26008146,1000G41-40361_X,0.330,0.330,2026-12-15 12:15:00,A班,DQMS-STD-01",
            "XDMNOVAS26008146,2000B12-10810_Y,0.495,0.495,2026-12-15 12:15:00,A班,DQMS-STD-01",
            "XDMNOVAS26008146,3000R05-20410_Z,0.155,0.155,2026-12-15 12:15:00,A班,DQMS-STD-01",
            "XDMNOVAS26008146,4000F01-30110_Z,-0.050,-0.050,2026-12-15 12:15:00,A班,DQMS-STD-01",
        ]) + "\n",
    }


def ensure_sample_files(sample_dir: Path) -> None:
    sample_dir.mkdir(parents=True, exist_ok=True)
    for fname, content in build_sample_contents().items():
        target = sample_dir / fname
        if not target.exists():
            target.write_text(content, encoding="utf-8")
