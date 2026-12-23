"""Read rigid lightweight 3D meshes (GLB 2.0, CATIA 3DXML XML-Tessellation, STL, OBJ) into project mm coordinates."""

from __future__ import annotations

import io
import json
import math
import re
import struct
import xml.etree.ElementTree as ET
import zipfile
from typing import Dict, List, Optional, Tuple

MAX_FACES = 500_000
MAX_BYTES = 200 * 1024 * 1024
MAX_PARTS = 512
SUPPORTED_EXTS = (".glb", ".3dxml", ".stl", ".obj")


def require(ok, msg="数模数据结构或索引无效"):
    if not ok:
        raise ValueError(msg)


def at(items, i):
    require(type(i) is int and 0 <= i < len(items))
    return items[i]


def vector(v, n):
    require(isinstance(v, list) and len(v) == n and all(type(k) in (float, int) and math.isfinite(k) for k in v))
    return v


def transform(node):
    if "matrix" in node:
        a = vector(node["matrix"], 16)
        require([a[3], a[7], a[11], a[15]] == [0, 0, 0, 1] and not {"scale", "rotation", "translation"} & node.keys())
        return a
    x, y, z, w = vector(node.get("rotation", [0, 0, 0, 1]), 4)
    require(abs(x * x + y * y + z * z + w * w - 1) < 1e-4)
    s = vector(node.get("scale", [1, 1, 1]), 3)
    t = vector(node.get("translation", [0, 0, 0]), 3)
    m = [
        1 - 2 * (y * y + z * z),
        2 * (x * y + z * w),
        2 * (x * z - y * w),
        0,
        2 * (x * y - z * w),
        1 - 2 * (x * x + z * z),
        2 * (y * z + x * w),
        0,
        2 * (x * z + y * w),
        2 * (y * z - x * w),
        1 - 2 * (x * x + y * y),
        0,
    ]
    return [n * s[i // 4] for i, n in enumerate(m)] + t + [1]


def multiply(a, b):
    return [sum(a[r + 4 * k] * b[k + 4 * c] for k in range(4)) for c in range(4) for r in range(4)]


def project(xyz, center, factor):
    return [round((v - c) * factor, 8) for v, c in zip(xyz, center)]


def _has_visible_triangle(pts: List[List[float]], indices: List[int]) -> bool:
    for i in range(0, len(indices), 3):
        a, b, c = pts[indices[i]], pts[indices[i + 1]], pts[indices[i + 2]]
        u = (b[0] - a[0], b[1] - a[1], b[2] - a[2])
        v = (c[0] - a[0], c[1] - a[1], c[2] - a[2])
        if (
            abs(u[1] * v[2] - u[2] * v[1]) > 1e-12
            or abs(u[2] * v[0] - u[0] * v[2]) > 1e-12
            or abs(u[0] * v[1] - u[1] * v[0]) > 1e-12
        ):
            return True
    return False


def _finalize_mesh(parts: List[Dict], bounds: List[List[float]]) -> Dict:
    count = sum(len(p["indices"]) // 3 for p in parts)
    require(0 < count <= MAX_FACES, f"有效三角面数须为 1 至 {MAX_FACES}")
    span = max(b - a for a, b in zip(*bounds))
    require(math.isfinite(span) and span > 1e-6, "无可显示的几何尺寸")
    center = [(a + b) / 2 for a, b in zip(*bounds)]
    factor = 3.4 / span
    for part in parts:
        for i, vertex in enumerate(part["vertices"]):
            part["vertices"][i] = project(vertex, center, factor)
    return dict(center_mm=center, factor=factor, parts=parts, triangles=count)


def _apply_matrix_mm(matrix: List[float], xyz: Tuple[float, float, float], mm_per_unit: float) -> List[float]:
    x0, y0, z0 = xyz
    out = [
        mm_per_unit * (matrix[12 + r] + matrix[r] * x0 + matrix[r + 4] * y0 + matrix[r + 8] * z0)
        for r in range(3)
    ]
    for v in out:
        require(math.isfinite(v) and abs(v) < 1e9, "网格坐标异常")
    return out


# ==================== 1. GLB 2.0 ====================
def read_glb(raw: bytes, mm_per_unit: float) -> Dict:
    require(28 <= len(raw) <= MAX_BYTES, "GLB 文件为空、截断或大于 200 MiB")
    require(struct.unpack_from("<4sII", raw) == (b"glTF", 2, len(raw)), "需要完整的 GLB 2.0 文件")
    n, kind = struct.unpack_from("<I4s", raw, 12)
    require(kind == b"JSON" and n % 4 == 0 and 0 < n <= 2 * 1024**2 and 28 + n <= len(raw))
    data = json.loads(raw[20 : 20 + n].decode("utf8"))
    size, kind = struct.unpack_from("<I4s", raw, 20 + n)
    require(kind == b"BIN\0" and size % 4 == 0 and n + 28 + size == len(raw))
    buf = memoryview(raw)[28 + n :]
    require(data["asset"]["version"] == "2.0" and len(data["buffers"]) == 1 and "uri" not in data["buffers"][0])
    length = data["buffers"][0]["byteLength"]
    require(0 <= size - length <= 3)
    require(
        not any(data.get(k) for k in ("extensionsRequired", "animations", "skins")),
        "仅支持无压缩、无动画的静态三角网格",
    )
    scene = at(data["scenes"], data.get("scene", 0))
    remaining = [MAX_FACES * 3, MAX_FACES * 3]

    def unpack(index, position):
        a = at(data["accessors"], index)
        v = at(data["bufferViews"], a["bufferView"])
        require(v["buffer"] == 0 and not a.get("sparse") and not a.get("normalized") and not v.get("extensions"))
        require(a["type"] == ("VEC3" if position else "SCALAR"))
        fmt = ({5126: "<fff"} if position else {5121: "<B", 5123: "<H", 5125: "<I"})[a["componentType"]]
        unit = struct.calcsize(fmt)
        step = v.get("byteStride", unit)
        base, off, count = v.get("byteOffset", 0), a.get("byteOffset", 0), a["count"]
        require(
            type(count) is int and 0 < count <= remaining[int(position)]
            and unit <= step <= 252
            and min(base, off) >= 0
            and off + (count - 1) * step + unit <= v["byteLength"] <= length - base,
            "GLB 缓冲越界或顶点数超过轻量网格限制",
        )
        remaining[int(position)] -= count
        if step == unit:
            return struct.iter_unpack(fmt, buf[base + off : base + off + count * unit])
        return (struct.unpack_from(fmt, buf, base + off + i * step) for i in range(count))

    seen = set()
    parts = []
    bounds = [[math.inf] * 3, [-math.inf] * 3]

    def visit(index, parent, depth):
        require(depth <= 64 and index not in seen and len(seen) < 2048)
        seen.add(index)
        node = at(data["nodes"], index)
        require(not node.get("extensions") and "skin" not in node)
        matrix = multiply(parent, transform(node))
        if "mesh" in node:
            mesh = at(data["meshes"], node["mesh"])
            for prim in mesh["primitives"]:
                require(
                    prim.get("mode", 4) == 4 and not prim.get("targets") and not prim.get("extensions"),
                    "仅支持静态 TRIANGLES 图元",
                )
                positions = unpack(prim["attributes"]["POSITION"], True)
                n_positions = at(data["accessors"], prim["attributes"]["POSITION"])["count"]
                if "indices" not in prim:
                    remaining[0] -= n_positions
                    require(remaining[0] >= 0, "三角面数超过上限")
                indices = (
                    [i[0] for i in unpack(prim["indices"], False)]
                    if "indices" in prim
                    else list(range(n_positions))
                )
                require(len(indices) % 3 == 0 and max(indices) < n_positions)
                pts = []
                for pos in positions:
                    xyz = _apply_matrix_mm(matrix, pos, mm_per_unit)
                    for k, x in enumerate(xyz):
                        bounds[0][k] = min(bounds[0][k], x)
                        bounds[1][k] = max(bounds[1][k], x)
                    pts.append(xyz)
                require(_has_visible_triangle(pts, indices), "三角面全部退化，请核查源网格")
                require(len(parts) < MAX_PARTS)
                parts.append(
                    dict(
                        id=f"part_{len(parts)}",
                        name=str(node.get("name") or mesh.get("name") or f"零件 {len(parts)+1}")[:80],
                        vertices=pts,
                        indices=indices,
                    )
                )
        for child in node.get("children", []):
            visit(child, matrix, depth + 1)

    for root in scene["nodes"]:
        visit(root, transform({}), 0)
    return _finalize_mesh(parts, bounds)


# ==================== 2. CATIA 3DXML (XML Tessellation, Preserving Vehicle Coordinate System) ====================
_NUM_RE = re.compile(r"[-+]?(?:\d+\.?\d*|\.\d+)(?:[eE][-+]?\d+)?")
_INT_RE = re.compile(r"\d+")


def _local_tag(tag: str) -> str:
    return tag.rsplit("}", 1)[-1] if "}" in tag else tag


def _parse_3dxml_matrix(text: Optional[str]) -> List[float]:
    if not text or not text.strip():
        return [1.0, 0.0, 0.0, 0.0, 0.0, 1.0, 0.0, 0.0, 0.0, 0.0, 1.0, 0.0, 0.0, 0.0, 0.0, 1.0]
    nums = [float(x) for x in _NUM_RE.findall(text)]
    if len(nums) == 12:
        # Dassault 3DXML MatrixType: 3 column basis vectors + translation in mm
        # [Xx, Xy, Xz, Yx, Yy, Yz, Zx, Zy, Zz, Tx, Ty, Tz]
        require(all(math.isfinite(v) for v in nums), "3DXML 装配变换矩阵包含非法数值")
        return [
            nums[0], nums[1], nums[2], 0.0,
            nums[3], nums[4], nums[5], 0.0,
            nums[6], nums[7], nums[8], 0.0,
            nums[9], nums[10], nums[11], 1.0,
        ]
    if len(nums) == 16:
        require(all(math.isfinite(v) for v in nums), "3DXML 4x4 矩阵包含非法数值")
        return nums
    raise ValueError("3DXML RelativeMatrix 须为 12 或 16 个浮点数")


def _extract_face_indices(face_el: ET.Element, n_verts: int) -> List[int]:
    indices: List[int] = []
    tri_attr = face_el.attrib.get("triangles")
    if tri_attr:
        vals = [int(x) for x in _INT_RE.findall(tri_attr)]
        require(len(vals) % 3 == 0, "3DRep triangles 索引数量非 3 的倍数")
        for idx in vals:
            require(0 <= idx < n_verts, "3DRep triangles 顶点索引越界")
        indices.extend(vals)

    strips_attr = face_el.attrib.get("strips")
    if strips_attr:
        for chunk in strips_attr.split(","):
            strip = [int(x) for x in _INT_RE.findall(chunk)]
            if len(strip) < 3:
                continue
            for idx in strip:
                require(0 <= idx < n_verts, "3DRep strips 顶点索引越界")
            for k in range(len(strip) - 2):
                a, b, c = strip[k], strip[k + 1], strip[k + 2]
                if a == b or b == c or a == c:
                    continue
                if k % 2 == 0:
                    indices.extend((a, b, c))
                else:
                    indices.extend((a, c, b))

    fans_attr = face_el.attrib.get("fans")
    if fans_attr:
        for chunk in fans_attr.split(","):
            fan = [int(x) for x in _INT_RE.findall(chunk)]
            if len(fan) < 3:
                continue
            for idx in fan:
                require(0 <= idx < n_verts, "3DRep fans 顶点索引越界")
            v0 = fan[0]
            for k in range(1, len(fan) - 1):
                b, c = fan[k], fan[k + 1]
                if v0 != b and b != c and v0 != c:
                    indices.extend((v0, b, c))
    return indices


def _parse_3drep_xml(xml_bytes: bytes) -> Tuple[List[Tuple[float, float, float]], List[int]]:
    stripped = xml_bytes.lstrip()
    if not stripped.startswith(b"<"):
        raise ValueError("__CGR_BINARY__")
    try:
        root = ET.fromstring(xml_bytes)
    except ET.ParseError as exc:
        raise ValueError(f"3DRep XML 解析失败: {exc}")

    all_verts: List[Tuple[float, float, float]] = []
    all_indices: List[int] = []

    def parse_rep_block(el: ET.Element):
        # Collect vertex buffer directly under this polygonal rep (or inside first/finest LOD)
        pos_el = None
        faces_els: List[ET.Element] = []
        lods: List[ET.Element] = []
        nested_reps: List[ET.Element] = []
        for child in el:
            lt = _local_tag(child.tag)
            if lt == "VertexBuffer":
                for sub in child:
                    if _local_tag(sub.tag) == "Positions":
                        pos_el = sub
                        break
            elif lt == "Faces":
                faces_els.append(child)
            elif lt == "PolygonalLOD":
                lods.append(child)
            elif lt in ("Rep", "Root", "BagRep", "PolygonalRep"):
                nested_reps.append(child)

        # If this rep contains LOD levels, take only the highest-detail LOD (smallest accuracy or first)
        if not pos_el and lods:
            lods.sort(key=lambda x: float(x.attrib.get("accuracy", "0") or 0))
            parse_rep_block(lods[0])
            return

        if pos_el is not None and pos_el.text:
            coords = [float(x) for x in _NUM_RE.findall(pos_el.text)]
            require(len(coords) >= 9 and len(coords) % 3 == 0, "3DRep 顶点坐标数量无效")
            base_offset = len(all_verts)
            n_local = len(coords) // 3
            local_verts = [(coords[i], coords[i + 1], coords[i + 2]) for i in range(0, len(coords), 3)]
            local_indices: List[int] = []
            for faces in faces_els:
                for face in faces.iter():
                    if _local_tag(face.tag) == "Face":
                        local_indices.extend(_extract_face_indices(face, n_local))
            if local_indices:
                all_verts.extend(local_verts)
                all_indices.extend(idx + base_offset for idx in local_indices)

        for sub_rep in nested_reps:
            parse_rep_block(sub_rep)

    # Walk top-level polygonal/bag rep nodes (<Root xsi:type="..."> or <Rep xsi:type="...">)
    xsi_type_key = "{http://www.w3.org/2001/XMLSchema-instance}type"
    found_rep = False
    for el in root.iter():
        if el.attrib.get(xsi_type_key, "").endswith(("PolygonalRepType", "BagRepType")):
            found_rep = True
            parse_rep_block(el)
            break
    if not found_rep:
        parse_rep_block(root)

    return all_verts, all_indices


def read_3dxml(raw: bytes, mm_per_unit: float = 1.0) -> Dict:
    require(22 <= len(raw) <= MAX_BYTES, "3DXML 文件为空或大于 200 MiB")
    require(zipfile.is_zipfile(io.BytesIO(raw)), "需要标准的 CATIA .3dxml 压缩包文件")

    with zipfile.ZipFile(io.BytesIO(raw), "r") as zf:
        infos = zf.infolist()
        require(0 < len(infos) <= 2048, "3DXML 压缩包文件数量超出安全限制")
        total_uncompressed = 0
        name_map: Dict[str, zipfile.ZipInfo] = {}
        for info in infos:
            require(not (info.flag_bits & 0x1), "暂不支持加密的 3DXML 压缩包")
            total_uncompressed += info.file_size
            require(total_uncompressed <= MAX_BYTES * 2, "3DXML 解压后体积超出 400 MiB 限制")
            norm = info.filename.replace("\\", "/").lstrip("./")
            name_map[norm.lower()] = info
            base = norm.rsplit("/", 1)[-1].lower()
            name_map.setdefault(base, info)

        def read_entry(ref_name: str) -> Optional[bytes]:
            clean = ref_name.strip()
            if clean.lower().startswith("urn:3dxml:"):
                clean = clean[10:]
            clean = clean.replace("\\", "/").lstrip("./")
            info = name_map.get(clean.lower()) or name_map.get(clean.rsplit("/", 1)[-1].lower())
            return zf.read(info) if info else None

        # 1. Locate root ProductStructure XML via Manifest.xml
        root_file = ""
        manifest_bytes = read_entry("Manifest.xml")
        if manifest_bytes:
            try:
                mroot = ET.fromstring(manifest_bytes)
                for el in mroot.iter():
                    if _local_tag(el.tag) == "Root" and el.text and el.text.strip():
                        root_file = el.text.strip()
                        break
            except ET.ParseError:
                root_file = ""
        if not root_file:
            for info in infos:
                if info.filename.lower().endswith(".3dxml"):
                    root_file = info.filename
                    break

        ref3d_names: Dict[str, str] = {}
        inst3d_by_parent: Dict[str, List[Dict]] = {}
        child_ref3ds: set = set()
        ref_reps: Dict[str, Dict] = {}
        instrep_by_parent: Dict[str, List[Dict]] = {}
        cgr_detected = False

        if root_file:
            ps_bytes = read_entry(root_file)
            if ps_bytes and ps_bytes.lstrip().startswith(b"<"):
                ps_root = ET.fromstring(ps_bytes)
                for el in ps_root.iter():
                    lt = _local_tag(el.tag)
                    if lt == "Reference3D":
                        rid = el.attrib.get("id", "")
                        if rid:
                            ref3d_names[rid] = (el.attrib.get("name") or f"装配件 {rid}")[:80]
                    elif lt == "Instance3D":
                        agg = inst_of = mat_txt = ""
                        for sub in el:
                            slt = _local_tag(sub.tag)
                            if slt == "IsAggregatedBy" and sub.text:
                                agg = sub.text.strip()
                            elif slt == "IsInstanceOf" and sub.text:
                                inst_of = sub.text.strip()
                            elif slt == "RelativeMatrix" and sub.text:
                                mat_txt = sub.text.strip()
                        if agg and inst_of:
                            child_ref3ds.add(inst_of)
                            inst3d_by_parent.setdefault(agg, []).append(
                                dict(
                                    name=(el.attrib.get("name") or "")[:80],
                                    child_id=inst_of,
                                    matrix=_parse_3dxml_matrix(mat_txt),
                                )
                            )
                    elif lt == "ReferenceRep":
                        rid = el.attrib.get("id", "")
                        fmt = (el.attrib.get("format") or "").upper()
                        assoc = (el.attrib.get("associatedFile") or "").strip()
                        if fmt == "CGR" or assoc.lower().endswith(".cgr"):
                            cgr_detected = True
                        if rid:
                            ref_reps[rid] = dict(
                                name=(el.attrib.get("name") or f"零件 {rid}")[:80],
                                format=fmt,
                                file=assoc,
                            )
                    elif lt == "InstanceRep":
                        agg = inst_of = mat_txt = ""
                        for sub in el:
                            slt = _local_tag(sub.tag)
                            if slt == "IsAggregatedBy" and sub.text:
                                agg = sub.text.strip()
                            elif slt == "IsInstanceOf" and sub.text:
                                inst_of = sub.text.strip()
                            elif slt == "RelativeMatrix" and sub.text:
                                mat_txt = sub.text.strip()
                        if agg and inst_of:
                            instrep_by_parent.setdefault(agg, []).append(
                                dict(
                                    name=(el.attrib.get("name") or "")[:80],
                                    rep_id=inst_of,
                                    matrix=_parse_3dxml_matrix(mat_txt),
                                )
                            )

        rep_cache: Dict[str, Optional[Tuple[List[Tuple[float, float, float]], List[int]]]] = {}

        def load_rep(filename: str) -> Optional[Tuple[List[Tuple[float, float, float]], List[int]]]:
            nonlocal cgr_detected
            if filename in rep_cache:
                return rep_cache[filename]
            raw_rep = read_entry(filename)
            if not raw_rep:
                rep_cache[filename] = None
                return None
            try:
                parsed = _parse_3drep_xml(raw_rep)
                rep_cache[filename] = parsed if parsed[1] else None
                return rep_cache[filename]
            except ValueError as exc:
                if str(exc) == "__CGR_BINARY__":
                    cgr_detected = True
                    rep_cache[filename] = None
                    return None
                raise

        parts: List[Dict] = []
        bounds = [[math.inf] * 3, [-math.inf] * 3]
        total_tris = 0
        identity = [1.0, 0.0, 0.0, 0.0, 0.0, 1.0, 0.0, 0.0, 0.0, 0.0, 1.0, 0.0, 0.0, 0.0, 0.0, 1.0]
        visited_nodes = 0

        def emit_part(part_name: str, matrix: List[float], local_verts, local_indices):
            nonlocal total_tris
            tri_cnt = len(local_indices) // 3
            require(total_tris + tri_cnt <= MAX_FACES, f"3DXML 三角面总数超过 {MAX_FACES} 上限")
            pts: List[List[float]] = []
            for pos in local_verts:
                xyz = _apply_matrix_mm(matrix, pos, mm_per_unit)
                for k, x in enumerate(xyz):
                    bounds[0][k] = min(bounds[0][k], x)
                    bounds[1][k] = max(bounds[1][k], x)
                pts.append(xyz)
            if not _has_visible_triangle(pts, local_indices):
                return
            require(len(parts) < MAX_PARTS, f"3DXML 零件数量超过 {MAX_PARTS} 上限")
            total_tris += tri_cnt
            parts.append(
                dict(
                    id=f"part_{len(parts)}",
                    name=(part_name or f"零件 {len(parts) + 1}")[:80],
                    vertices=pts,
                    indices=list(local_indices),
                )
            )

        def traverse(ref_id: str, parent_mat: List[float], label_hint: str, depth: int):
            nonlocal visited_nodes
            require(depth <= 64 and visited_nodes < 2048, "3DXML 装配层级过深或节点过多")
            visited_nodes += 1
            cur_name = label_hint or ref3d_names.get(ref_id, "")
            for irep in instrep_by_parent.get(ref_id, ()):
                rinfo = ref_reps.get(irep["rep_id"])
                if not rinfo or not rinfo["file"]:
                    continue
                rep_mat = multiply(parent_mat, irep["matrix"])
                rep_geom = load_rep(rinfo["file"])
                if rep_geom:
                    pname = cur_name or irep["name"] or rinfo["name"]
                    emit_part(pname, rep_mat, rep_geom[0], rep_geom[1])
            for inst in inst3d_by_parent.get(ref_id, ()):
                child_mat = multiply(parent_mat, inst["matrix"])
                child_label = inst["name"] or ref3d_names.get(inst["child_id"], "")
                traverse(inst["child_id"], child_mat, child_label, depth + 1)

        if ref3d_names:
            roots = [rid for rid in ref3d_names if rid not in child_ref3ds] or [next(iter(ref3d_names))]
            for root_id in roots:
                traverse(root_id, identity, ref3d_names.get(root_id, ""), 0)
        else:
            # Standalone .3DRep XML files inside ZIP without ProductStructure wrapper
            for info in infos:
                if info.filename.lower().endswith(".3drep"):
                    rep_geom = load_rep(info.filename)
                    if rep_geom:
                        emit_part(info.filename.rsplit("/", 1)[-1].rsplit(".", 1)[0], identity, rep_geom[0], rep_geom[1])

        if not parts:
            if cgr_detected:
                raise ValueError(
                    "检测到 CATIA 私有二进制 CGR 网格，无法直接解析；请在 CATIA 导出 3DXML 时选择「XML Tessellation（网格 XML）」模式，或转为 GLB / STL"
                )
            raise ValueError("3DXML 中未找到可渲染的 XML 三角网格（PolygonalRepType）")
        return _finalize_mesh(parts, bounds)


# ==================== 3. STL (Binary & ASCII) ====================
def read_stl(raw: bytes, mm_per_unit: float = 1.0, part_name: str = "STL 网格") -> Dict:
    require(15 <= len(raw) <= MAX_BYTES, "STL 文件为空或大于 200 MiB")
    bounds = [[math.inf] * 3, [-math.inf] * 3]
    verts: List[List[float]] = []
    vert_map: Dict[Tuple[float, float, float], int] = {}
    indices: List[int] = []

    def add_vertex(x: float, y: float, z: float) -> int:
        vx, vy, vz = x * mm_per_unit, y * mm_per_unit, z * mm_per_unit
        require(math.isfinite(vx) and math.isfinite(vy) and math.isfinite(vz), "STL 顶点坐标非法")
        require(max(abs(vx), abs(vy), abs(vz)) < 1e9, "STL 坐标超出有效范围")
        key = (round(vx, 6), round(vy, 6), round(vz, 6))
        idx = vert_map.get(key)
        if idx is None:
            idx = len(verts)
            vert_map[key] = idx
            verts.append([vx, vy, vz])
            bounds[0][0] = min(bounds[0][0], vx)
            bounds[0][1] = min(bounds[0][1], vy)
            bounds[0][2] = min(bounds[0][2], vz)
            bounds[1][0] = max(bounds[1][0], vx)
            bounds[1][1] = max(bounds[1][1], vy)
            bounds[1][2] = max(bounds[1][2], vz)
        return idx

    # Exact byte-length check reliably distinguishes binary STL even if header begins with "solid"
    is_binary = False
    if len(raw) >= 84:
        tri_count = struct.unpack_from("<I", raw, 80)[0]
        if 84 + tri_count * 50 == len(raw):
            is_binary = True
            require(0 < tri_count <= MAX_FACES, f"STL 三角面数须为 1 至 {MAX_FACES}")
            off = 84
            for _ in range(tri_count):
                _, _, _, x1, y1, z1, x2, y2, z2, x3, y3, z3, _ = struct.unpack_from("<12fH", raw, off)
                off += 50
                indices.extend((add_vertex(x1, y1, z1), add_vertex(x2, y2, z2), add_vertex(x3, y3, z3)))

    if not is_binary:
        text = raw.decode("utf-8", errors="replace")
        tri_buf: List[int] = []
        for line in text.splitlines():
            s = line.strip()
            if s.lower().startswith("vertex "):
                toks = s.split()
                require(len(toks) >= 4, "ASCII STL 顶点格式无效")
                tri_buf.append(add_vertex(float(toks[1]), float(toks[2]), float(toks[3])))
                if len(tri_buf) == 3:
                    indices.extend(tri_buf)
                    tri_buf.clear()
                    require(len(indices) // 3 <= MAX_FACES, f"STL 三角面数超过 {MAX_FACES} 上限")
        require(len(indices) >= 3 and len(indices) % 3 == 0, "STL 文件未包含有效三角面")

    require(_has_visible_triangle(verts, indices), "STL 三角面全部退化")
    parts = [dict(id="part_0", name=part_name[:80], vertices=verts, indices=indices)]
    return _finalize_mesh(parts, bounds)


# ==================== 4. Wavefront OBJ (Preserving o/g Part Tree) ====================
def read_obj(raw: bytes, mm_per_unit: float = 1.0) -> Dict:
    require(10 <= len(raw) <= MAX_BYTES, "OBJ 文件为空或大于 200 MiB")
    text = raw.decode("utf-8", errors="replace")
    global_verts: List[Tuple[float, float, float]] = []
    part_faces: Dict[str, List[Tuple[int, int, int]]] = {}
    part_order: List[str] = []
    current_part = "OBJ 网格"
    total_tris = 0

    def ensure_part(name: str):
        if name not in part_faces:
            require(len(part_order) < MAX_PARTS, f"OBJ 零件分组数量超过 {MAX_PARTS} 上限")
            part_faces[name] = []
            part_order.append(name)

    for line in text.splitlines():
        s = line.strip()
        if not s or s.startswith("#"):
            continue
        if s.startswith("v "):
            toks = s.split()
            require(len(toks) >= 4, "OBJ 顶点行格式无效")
            vx, vy, vz = float(toks[1]) * mm_per_unit, float(toks[2]) * mm_per_unit, float(toks[3]) * mm_per_unit
            require(math.isfinite(vx) and math.isfinite(vy) and math.isfinite(vz), "OBJ 顶点坐标非法")
            require(max(abs(vx), abs(vy), abs(vz)) < 1e9, "OBJ 坐标超出有效范围")
            global_verts.append((vx, vy, vz))
        elif s.startswith(("o ", "g ")):
            label = s[2:].strip()
            if label:
                current_part = label[:80]
        elif s.startswith("f "):
            toks = s.split()[1:]
            if len(toks) < 3:
                continue
            n_v = len(global_verts)
            poly: List[int] = []
            for tok in toks:
                v_str = tok.split("/", 1)[0]
                idx = int(v_str)
                idx = idx - 1 if idx > 0 else n_v + idx
                require(0 <= idx < n_v, "OBJ 面片顶点索引越界")
                poly.append(idx)
            ensure_part(current_part)
            v0 = poly[0]
            for k in range(1, len(poly) - 1):
                total_tris += 1
                require(total_tris <= MAX_FACES, f"OBJ 三角面数超过 {MAX_FACES} 上限")
                part_faces[current_part].append((v0, poly[k], poly[k + 1]))

    parts: List[Dict] = []
    bounds = [[math.inf] * 3, [-math.inf] * 3]
    for name in part_order:
        tris = part_faces[name]
        if not tris:
            continue
        local_map: Dict[int, int] = {}
        local_verts: List[List[float]] = []
        local_indices: List[int] = []
        for a, b, c in tris:
            for gi in (a, b, c):
                li = local_map.get(gi)
                if li is None:
                    li = len(local_verts)
                    local_map[gi] = li
                    vx, vy, vz = global_verts[gi]
                    local_verts.append([vx, vy, vz])
                    bounds[0][0] = min(bounds[0][0], vx)
                    bounds[0][1] = min(bounds[0][1], vy)
                    bounds[0][2] = min(bounds[0][2], vz)
                    bounds[1][0] = max(bounds[1][0], vx)
                    bounds[1][1] = max(bounds[1][1], vy)
                    bounds[1][2] = max(bounds[1][2], vz)
                local_indices.append(li)
        if _has_visible_triangle(local_verts, local_indices):
            parts.append(dict(id=f"part_{len(parts)}", name=name, vertices=local_verts, indices=local_indices))

    require(bool(parts), "OBJ 文件中未找到有效三角网格")
    return _finalize_mesh(parts, bounds)


def convert(name: str, raw: bytes, scale: float):
    lower = (name or "").lower()
    if not lower.endswith(SUPPORTED_EXTS):
        return None, "当前支持 3DXML (XML网格)、GLB 2.0、STL、OBJ；JT/STEP 等专有格式请先转换"
    try:
        if lower.endswith(".glb"):
            return read_glb(raw, scale), "GLB 静态网格解析成功，按项目 XYZ 轴和原点对齐"
        if lower.endswith(".3dxml"):
            return read_3dxml(raw, scale), "CATIA 3DXML 解析成功，已按装配矩阵还原整车坐标系与零件树"
        if lower.endswith(".stl"):
            stem = name.rsplit("/", 1)[-1].rsplit(".", 1)[0] or "STL 网格"
            return read_stl(raw, scale, stem), "STL 网格解析成功，已按项目坐标系加载"
        return read_obj(raw, scale), "OBJ 网格解析成功，已保留分组零件树与坐标系"
    except (
        ValueError,
        KeyError,
        TypeError,
        IndexError,
        AttributeError,
        struct.error,
        OverflowError,
        RecursionError,
        zipfile.BadZipFile,
        ET.ParseError,
    ) as exc:
        return None, str(exc)[:140] if type(exc) is ValueError else "数模文件损坏或结构不受支持"
