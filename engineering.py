"""Rigid registration of nominal measurement coordinates to the GLB frame (mm)."""
import json
import math
from service_core import AppError

NORMAL_KEYS = ("vec_i", "vec_j", "vec_k")
AXES = {"X": (1, 0, 0), "Y": (0, 1, 0), "Z": (0, 0, 1)}


def numbers(values, label):
    try:
        if len(values) != 3 or any(isinstance(v, bool) for v in values):
            raise ValueError
        result = [float(v) for v in values]
        if not all(map(math.isfinite, result)):
            raise ValueError
        return result
    except (TypeError, ValueError, OverflowError):
        raise AppError(422, f"{label}须提供三个有限数值")


def normal(values, prefix=""):
    components = numbers(values, prefix + "法向 IJK ")
    scale = max(map(abs, components))
    if not scale:
        raise AppError(422, prefix + "法向 IJK 不能为零向量")
    scaled = [v / scale for v in components]
    length = math.hypot(*scaled)
    return [v / length for v in scaled], not math.isclose(scale * length, 1.0)


def save_normal(conn, point_id, payload, prefix=""):
    if not any(k in payload for k in NORMAL_KEYS):
        return False
    clear = all(k in payload and payload[k] is None for k in NORMAL_KEYS)
    values, changed = (AXES["Z"], False) if clear else normal([payload.get(k) for k in NORMAL_KEYS], prefix)
    conn.execute("UPDATE measurement_points SET vec_i=?,vec_j=?,vec_k=?,normal_explicit=? WHERE id=?",
                 (*values, int(not clear), point_id))
    return changed


def direction(point):
    if point["normal_explicit"]:
        return normal([point[k] for k in NORMAL_KEYS])[0]
    return AXES.get(point["axis"].upper())


def alignment(payload):
    result = {}
    for key, label, limit in (("translation_mm", "平移", 1e7), ("rotation_deg", "旋转", 360)):
        if not isinstance(payload, dict) or not isinstance(payload.get(key), list):
            raise AppError(422, f"{label}须提供 X、Y、Z 三个分量")
        result[key] = numbers(payload[key], label)
        if any(abs(v) > limit for v in result[key]):
            raise AppError(422, f"{label}超出范围 ±{limit:g}")
    return result


def model_info(row):
    model = dict(row)
    stored = model.pop("alignment_json")
    model["alignment"] = json.loads(stored) if stored else dict(translation_mm=[0]*3, rotation_deg=[0]*3)
    return model


def rotation(degrees):
    """Active right-handed extrinsic X, then Y, then Z, about the source origin."""
    angles = list(map(math.radians, degrees))
    a, b, c = map(math.cos, angles)
    u, v, w = map(math.sin, angles)
    return ((c*b, c*v*u-w*a, c*v*a+w*u),
            (w*b, w*v*u+c*a, w*v*a-c*u),
            (-v, b*u, b*a))


def rotate(matrix, values):
    return [sum(coef * value for coef, value in zip(row, values)) for row in matrix]
