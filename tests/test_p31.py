"""FR-001. A deterministic curved panel for load tests, with no customer geometry."""
from array import array
from pathlib import Path
import json
import math
import struct
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from model_geometry import read_glb


def panel(n=500, extra=False):
    vertices, triangles = array("f"), array("I")
    for y in range(n + 1):
        for x in range(n + 1):
            u, v = 2 * x / n - 1, 2 * y / n - 1
            vertices.extend((2.2 * u, v, 0.38 * (1 - u*u) * math.cos(v)))
            if x < n and y < n:
                i = y * (n + 1) + x
                triangles.extend((i, i + 1, i + n + 1, i + n + 1, i + 1, i + n + 2))
    if extra:
        triangles.extend((0, 1, 2))
    if sys.byteorder == "big":
        vertices.byteswap()
        triangles.byteswap()
    raw = vertices.tobytes() + triangles.tobytes()
    off = len(vertices) * 4
    doc = {
        "asset": {"version": "2.0"}, "scenes": [{"nodes": [0]}], "nodes": [{"mesh": 0}],
        "meshes": [{"primitives": [{"attributes": {"POSITION": 0}, "indices": 1}]}],
        "buffers": [{"byteLength": len(raw)}],
        "bufferViews": [{"buffer": 0, "byteLength": off},
                        {"buffer": 0, "byteOffset": off, "byteLength": len(raw) - off}],
        "accessors": [{"bufferView": 0, "componentType": 5126, "count": len(vertices)//3, "type": "VEC3"},
                      {"bufferView": 1, "componentType": 5125, "count": len(triangles), "type": "SCALAR"}],
    }
    js = json.dumps(doc).encode()
    js += b" " * (-len(js) % 4)
    return (struct.pack("<4sIII4s", b"glTF", 2, 28 + len(js) + len(raw), len(js), b"JSON")
            + js + struct.pack("<I4s", len(raw), b"BIN\0") + raw)


class LargeModel(unittest.TestCase):
    def test_half_million(self):
        mesh = read_glb(panel(), 1000)
        self.assertEqual(mesh["triangles"], 500000)
        part = mesh["parts"][0]
        self.assertEqual(len(part["vertices"]), 501**2)
        self.assertEqual(max(part["indices"]), 501**2 - 1)
        self.assertAlmostEqual(part["vertices"][0][0], -1.7)

    def test_over_limit(self):
        with self.assertRaises(ValueError):
            read_glb(panel(extra=True), 1000)

