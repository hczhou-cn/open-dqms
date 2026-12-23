"""Synthetic inline-four block for a new local demo database only. All dimensions in mm."""

from datetime import datetime, timedelta
import json
from pathlib import Path
from random import Random

OBJECT = "obj_engine_i4"
MODEL = Path(__file__).parent / "sample_files" / "I4_demo.glb"
PIN = "DECK-03-Z"


def features():
    """Point code, description, area, axis, KPC level, nominal XYZ, bilateral half-width."""
    for i, x in enumerate((-144, -48, 48, 144), 1):
        for side, dx, dy in (("XP", 43, 0), ("XN", -43, 0), ("YP", 0, 43), ("YN", 0, -43)):
            yield (f"BORE-{i:02}-{side}", f"第 {i} 缸孔壁 · 上截面 {side}", "气缸孔", side[0],
                   "CC", x + dx, dy, 110, .015)
        for j, sign in enumerate((1, -1)):
            num = i + j * 4
            yield (f"DECK-{num:02}-Z", f"第 {i} 缸顶面高度 · 第 {j+1} 排", "缸体顶面",
                   "Z", "CC", x, sign * 51, 130, .030)
            yield (f"MOUNT-{num:02}-Y", f"悬置安装座 {num} · 端面", "悬置安装面",
                   "Y", "SC", x, sign * 101, 12, .100)
    for j, sign in enumerate((1, -1)):
        for i, x in enumerate((-192, -96, 0, 96, 192), 1):
            num = i + j * 5
            yield (f"BOLT-{num:02}-X", f"缸盖螺栓孔 {num} · 中心位置", "缸盖螺栓孔",
                   "X", "SC", x, sign * 70, 130, .060)
        area = "飞轮端法兰" if sign > 0 else "正时端法兰"
        for i, (y, z) in enumerate(((-50, -40), (50, -40), (0, 10)), 1):
            yield (f"END-{i+j*3:02}-X", f"{area} · 基准凸台 {i}", area,
                   "X", "CC", sign * 218, y, z, .050)


def measurements(points, start, rng):
    lines = ["vin,point_code,deviation,measure_time,shift,device_code,actual_x,actual_y,actual_z,coordinate_system"]
    for k in range(start, start + 15):
        stamp = datetime(2026, 12, 1, 8) + timedelta(hours=k * 11)
        shift = "A班" if 7 <= stamp.hour < 19 else "B班"
        for code, _, _, axis, _, x, y, z, tol in points:
            ratio = max(-.67, min(.67, rng.gauss(0, .19)))
            if code == PIN and k >= 21:
                ratio = (.22, .31, .40, .52, .63, .72, 1.10, 1.18, 1.28)[k - 21]
            elif code == "BOLT-08-X":
                ratio = (.33 if k % 2 else -.33) + ratio / 4
            elif code == "MOUNT-02-Y" and k == 29:
                ratio = -.86
            deviation = round(tol * ratio, 4)
            xyz = [x, y, z]
            idx = "XYZ".index(axis)
            xyz[idx] = round(xyz[idx] + deviation, 4)
            lines.append(f"DEMO-ENG-{k+1:04},{code},{deviation},{stamp},{shift},CMM-ENG-01,"
                         f"{xyz[0]},{xyz[1]},{xyz[2]},I4-BLOCK")
    return "\n".join(lines)


def install(conn):
    from service import VDQSService

    service = VDQSService(conn)
    dqe = service.get_user_by_role("dqe")
    service.create_object(dqe, dict(
        id=OBJECT, brand="猎户动力 (Orion Power)", project_code="PRJ-PT-I4", project_name="动力总成 · 直列四缸发动机",
        plant="示范动力工厂 (PLT-PT1)", production_line="ENG-01", supplier_code="SUP-DEMO-02",
        vehicle="I4", org_unit_type="WORKSHOP", org_unit_name="发动机机加工车间",
        workshop="发动机机加工车间", source_type="CMM", source_label="CMM-ENG-01",
        name="直列四缸发动机缸体（演示）", default_interface_type="STANDARD_CSV", mesh_type="engine",
    ))
    # DQE and admin already have scope through create_object. Keep supplier and body shop scopes separate.
    for role in ("cmm", "qm_manager"):
        user = service.get_user_by_role(role)
        conn.execute("UPDATE users SET allowed_object_ids_json=? WHERE id=?",
                     (json.dumps(user["allowed_object_ids"] + [OBJECT]), user["id"]))
    model = service.upload_cad_model(dqe, OBJECT, "演示 v1.0", MODEL.name, MODEL.read_bytes())
    if not model["is_active"]:
        raise ValueError(model["convert_message"])
    points = list(features())
    header = "point_code,feature_desc,area,axis,kpc_level,nom_x,nom_y,nom_z,upp_tol,low_tol,vec_i,vec_j,vec_k"
    # Simulated bore normals point radially away from each cylinder centre.
    radial = {"XP": "1,0,0", "XN": "-1,0,0", "YP": "0,1,0", "YN": "0,-1,0"}
    rows = [",".join(map(str, (*p, -p[-1], radial.get(p[0].split("-")[-1], ",,")))) for p in points]
    service.import_points_csv(dqe, OBJECT, "I4_points.csv", "\n".join([header, *rows]))
    pin = conn.execute("SELECT id FROM measurement_points WHERE object_id=? AND point_code=?", (OBJECT, PIN)).fetchone()
    conn.execute("UPDATE org_objects SET default_pinned_json=? WHERE id=?", (json.dumps([pin[0]]), OBJECT))
    # One simulated engineering change between the two lots. Keep the current drawing unchanged.
    conn.execute("UPDATE tolerance_versions SET upp_tol=.040,low_tol=-.040 WHERE point_id=?", (pin[0],))
    conn.execute("""INSERT INTO tolerance_versions(point_id,effective_at,upp_tol,low_tol,tol_type,reason,operator)
                    VALUES(?,'2026-12-08 00:00:00',.030,-.030,'BILATERAL','DEMO-ECN-001 缸体顶面公差收紧','demo')""",
                 (pin[0],))
    rng = Random(426)
    cmm = service.get_user_by_role("cmm")
    for batch in range(2):
        result = service.upload_measurements(cmm, OBJECT, f"I4_CMM_0{batch+1}.csv",
                                             measurements(points, 15 * batch, rng), "STANDARD_CSV")
        if result["status"] != "Committed":
            raise ValueError("发动机演示数据未通过核准")
    service.create_functional_dim(dqe, dict(
        object_id=OBJECT, func_code="FD-I4-BOLT-SPAN", name="缸盖首末螺栓孔中心距偏差",
        calc_type="XYZ_DISTANCE", formula_expr="D3({BOLT-01-X},{BOLT-05-X}) - Nominal",
        nominal=384, upp_tol=.080, low_tol=-.080, kpc_level="SC",
    ))
    service.create_functional_dim(dqe, dict(
        object_id=OBJECT, func_code="FD-I4-DECK-DIFF", name="第 3 缸顶面两侧高度差",
        calc_type="FLUSH", formula_expr="{DECK-03-Z} - {DECK-07-Z}",
        upp_tol=.040, low_tol=-.040, kpc_level="CC",
    ))

