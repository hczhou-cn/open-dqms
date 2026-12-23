"""Read-only parser verification against independent measurement references (mm)."""
import argparse
from collections import Counter
import hashlib
import json
import math
from pathlib import Path

from cmm_parsers import INTERFACE_PROFILES, parse_measurement_file

CODES = ("1000G41-40352_X", "1000G41-40361_X", "2000B12-10810_Y", "3000R05-20410_Z", "4000F01-30110_Z")
# Reference values transcribed from the six bundled reports. Do not derive expectations
# from the parser under test. Each report has zero nominal for these five characteristics.
REFERENCE = {
    "QDAS_DFQ": (41, "11:05", "A班", "CMM-ZEISS-PRISMO-01", [.195, .340, .510, .120, -.085]),
    "HEXAGON_PCDMIS": (42, "11:18", "A班", "HEXAGON-GLOBAL-S02", [.220, .480, .920, .145, -.060]),
    "ZEISS_CALYPSO": (43, "11:30", "B班", "BIW_CALYPSO_P1", [.165, .310, .415, .095, -.040]),
    "METROLOG_X4": (44, "11:45", "B班", "METROLOG-CMM-03", [.140, .295, .380, .110, -.055]),
    "POLYWORKS_INSPECTOR": (45, "12:00", "A班", "POLYWORKS-SCAN-01", [.205, .365, .440, .130, -.070]),
    "STANDARD_CSV": (46, "12:15", "A班", "DQMS-STD-01", [.175, .330, .495, .155, -.050]),
}


def sample_expectation(code):
    vin, time, shift, device, values = REFERENCE[code]
    checks = [dict(vin=f"XDMNOVAS260081{vin}", point_code=point, nominal=0,
                   actual_val=value, deviation=value, shift=shift, device_code=device,
                   measure_time=f"2026-12-15 {time}:00") for point, value in zip(CODES, values)]
    return dict(interface=code, records=5, checks=checks)


def verify(path, expected=None, encoding="utf-8-sig"):
    raw = path.read_bytes()
    text = raw.decode(encoding)
    code, rows = parse_measurement_file(text, "AUTO", path.name)
    result = dict(interface=code, sha256=hashlib.sha256(raw).hexdigest(), records=len(rows),
                  samples=len({r.vin for r in rows}), points=len({r.point_code for r in rows}),
                  shifts=dict(Counter(r.shift for r in rows)), checked=0, status="parsed_only")
    if expected is None:
        return result
    if not isinstance(expected, dict) or expected.get("interface") != code:
        raise ValueError("识别接口与对照报告不一致")
    if type(expected.get("records")) is not int or expected["records"] != len(rows):
        raise ValueError(f"记录数与对照报告不一致，实际解析 {len(rows)} 条")
    checks = expected.get("checks")
    if not isinstance(checks, list) or not checks:
        raise ValueError("对照报告至少需要一条核对记录")
    seen = set()
    for n, check in enumerate(checks, 1):
        if not isinstance(check, dict) or not {"vin", "point_code", "nominal", "actual_val", "deviation"} <= check.keys():
            raise ValueError(f"对照第 {n} 项缺少必要字段")
        keys = ("vin", "point_code", "measure_time", "shift", "device_code")
        if set(check).difference(keys, ("nominal", "actual_val", "deviation")):
            raise ValueError(f"对照第 {n} 项包含未识别字段")
        matches = [r for r in rows if all(getattr(r, k) == check[k] for k in keys if k in check)]
        if len(matches) != 1:
            raise ValueError(f"对照第 {n} 项找到 {len(matches)} 条，请核对 VIN、测点、设备及时间")
        row = matches[0]
        if id(row) in seen:
            raise ValueError(f"对照第 {n} 项重复核对同一条记录")
        seen.add(id(row))
        for field in ("nominal", "actual_val", "deviation"):
            target = check[field]
            if type(target) not in (int, float) or not math.isclose(
                getattr(row, field), target, rel_tol=0, abs_tol=0.00005
            ):
                raise ValueError(f"对照第 {n} 项的 {field} 不一致，原文件第 {row.source_line} 行")
    result.update(checked=len(seen), status="matched" if len(seen) == len(rows) else "spot_checked")
    return result


def check_samples():
    root = Path(__file__).parent / "sample_files"
    return [verify(root / p["sample_file"], sample_expectation(p["code"])) for p in INTERFACE_PROFILES]


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    source = parser.add_mutually_exclusive_group(required=True)
    source.add_argument("--samples", action="store_true")
    source.add_argument("--file", type=Path)
    parser.add_argument("--expect", type=Path, help="对照报告 JSON")
    parser.add_argument("--encoding", choices=("utf-8-sig", "gb18030", "utf-16"), default="utf-8-sig")
    args = parser.parse_args()
    if args.samples and args.expect:
        parser.error("内置样例已有固定对照，请勿另传报告")
    try:
        expected = json.loads(args.expect.read_text(encoding="utf-8-sig")) if args.expect else None
        if args.expect and not isinstance(expected, dict):
            raise ValueError("对照报告格式错误")
        results = check_samples() if args.samples else [verify(args.file, expected, args.encoding)]
    except (OSError, ValueError, OverflowError) as exc:
        parser.error(str(exc))
    print(json.dumps(results, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
