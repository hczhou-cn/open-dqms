import io
import struct
import sys
import tempfile
import threading
import unittest
import zipfile
from contextlib import closing
from pathlib import Path
from urllib.parse import quote
from urllib.request import Request, urlopen

APP_DIR = Path(__file__).resolve().parents[1]
if str(APP_DIR) not in sys.path:
    sys.path.insert(0, str(APP_DIR))

import db
import model_geometry
from server import VDQSHTTPServer, VDQSRequestHandler
from service import VDQSService


def make_sample_3dxml(cgr_only: bool = False) -> bytes:
    """Build a realistic CATIA v4.3 3DXML ZIP with nested Instance3D RelativeMatrix in mm."""
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as zf:
        zf.writestr(
            "Manifest.xml",
            '<?xml version="1.0" encoding="utf-8"?><Manifest><Root>BIW_Root.3dxml</Root></Manifest>',
        )
        if cgr_only:
            zf.writestr(
                "BIW_Root.3dxml",
                """<?xml version="1.0" encoding="utf-8"?>
                <Model_3dxml xmlns="http://www.3ds.com/xsd/3DXML">
                  <ProductStructure root="1">
                    <Reference3D id="1" name="BIW_ASM"/>
                    <ReferenceRep id="2" name="B_PILLAR_LH" format="CGR" associatedFile="urn:3DXML:b_pillar.cgr"/>
                    <InstanceRep id="3" name="B_PILLAR_LH.1"><IsAggregatedBy>1</IsAggregatedBy><IsInstanceOf>2</IsInstanceOf></InstanceRep>
                  </ProductStructure>
                </Model_3dxml>""",
            )
            zf.writestr("b_pillar.cgr", b"V5_CFV2_PROPRIETARY_BINARY_CGR_PAYLOAD")
        else:
            # Root product translates sub-assembly by (+2000, -500, +1000) mm in Vehicle Coordinate System
            zf.writestr(
                "BIW_Root.3dxml",
                """<?xml version="1.0" encoding="utf-8"?>
                <Model_3dxml xmlns="http://www.3ds.com/xsd/3DXML" xmlns:xsi="http://www.w3.org/2001/XMLSchema-instance">
                  <ProductStructure root="1">
                    <Reference3D id="1" name="VEHICLE_BIW"/>
                    <Reference3D id="2" name="B_PILLAR_LH"/>
                    <Instance3D id="3" name="B_PILLAR_LH_INST">
                      <IsAggregatedBy>1</IsAggregatedBy>
                      <IsInstanceOf>2</IsInstanceOf>
                      <RelativeMatrix>1 0 0 0 1 0 0 0 1 2000 -500 1000</RelativeMatrix>
                    </Instance3D>
                    <ReferenceRep id="4" name="B_PILLAR_REP" format="TESSELLATED" associatedFile="urn:3DXML:B_Pillar.3DRep"/>
                    <InstanceRep id="5" name="B_PILLAR_REP.1">
                      <IsAggregatedBy>2</IsAggregatedBy>
                      <IsInstanceOf>4</IsInstanceOf>
                    </InstanceRep>
                  </ProductStructure>
                </Model_3dxml>""",
            )
            # Local 100x100x100 mm cube using triangles + strips + fans
            zf.writestr(
                "B_Pillar.3DRep",
                """<?xml version="1.0" encoding="utf-8"?>
                <XMLRepresentationDocument xmlns="http://www.3ds.com/xsd/3DXML" xmlns:xsi="http://www.w3.org/2001/XMLSchema-instance">
                  <Root xsi:type="PolygonalRepType" id="1">
                    <Faces>
                      <Face triangles="0 1 2 0 2 3" strips="4 5 7 6" fans="0 4 5 1"/>
                    </Faces>
                    <VertexBuffer>
                      <Positions>
                        0 0 0  100 0 0  100 100 0  0 100 0
                        0 0 100  100 0 100  100 100 100  0 100 100
                      </Positions>
                    </VertexBuffer>
                  </Root>
                </XMLRepresentationDocument>""",
            )
    return buf.getvalue()


def make_binary_stl() -> bytes:
    header = b"solid binary_test_part".ljust(80, b"\0")
    tris = [
        ((0, 0, 0), (100, 0, 0), (0, 100, 0)),
        ((0, 0, 0), (0, 100, 0), (0, 0, 100)),
    ]
    body = bytearray(header + struct.pack("<I", len(tris)))
    for a, b, c in tris:
        body.extend(struct.pack("<12fH", 0, 0, 1, *a, *b, *c, 0))
    return bytes(body)


def make_ascii_stl() -> bytes:
    return b"""solid bracket
  facet normal 0 0 1
    outer loop
      vertex 1000 0 500
      vertex 1100 0 500
      vertex 1000 100 500
    endloop
  endfacet
endsolid bracket
"""


def make_sample_obj() -> bytes:
    return b"""# BIW sample
o Roof_Bow
v 2000 -200 1500
v 2200 -200 1500
v 2200  200 1500
v 2000  200 1500
f 1 2 3 4
g Side_Rail
v 2000 -700 900
v 2400 -700 900
v 2400 -700 1100
f -3 -2 -1
"""


class TestCADFormats(unittest.TestCase):
    def test_3dxml_preserves_catia_vehicle_coords_and_parts(self):
        raw = make_sample_3dxml(cgr_only=False)
        mesh, msg = model_geometry.convert("Nova_BIW.3dxml", raw, 1.0)
        self.assertIsNotNone(mesh, msg)
        self.assertEqual(len(mesh["parts"]), 1)
        self.assertEqual(mesh["parts"][0]["name"], "B_PILLAR_LH_INST")
        self.assertEqual(mesh["triangles"], 6)
        # Local [0..100]^3 shifted by (+2000, -500, +1000) -> exact center [2050, -450, 1050] mm
        self.assertEqual([round(v, 3) for v in mesh["center_mm"]], [2050.0, -450.0, 1050.0])
        # A CMM point measured at exact CATIA center projects to origin [0, 0, 0]
        self.assertEqual(model_geometry.project([2050.0, -450.0, 1050.0], mesh["center_mm"], mesh["factor"]), [0.0, 0.0, 0.0])

    def test_3dxml_cgr_binary_gives_clear_guidance(self):
        raw = make_sample_3dxml(cgr_only=True)
        mesh, msg = model_geometry.convert("catia_cgr.3dxml", raw, 1.0)
        self.assertIsNone(mesh)
        self.assertIn("CGR", msg)
        self.assertIn("XML Tessellation", msg)

    def test_stl_binary_and_ascii_and_obj(self):
        m_bin, _ = model_geometry.convert("part.stl", make_binary_stl(), 1.0)
        self.assertIsNotNone(m_bin)
        self.assertEqual(m_bin["triangles"], 2)

        m_asc, _ = model_geometry.convert("bracket.stl", make_ascii_stl(), 1.0)
        self.assertIsNotNone(m_asc)
        self.assertEqual(m_asc["triangles"], 1)
        self.assertEqual(m_asc["center_mm"], [1050.0, 50.0, 500.0])

        m_obj, _ = model_geometry.convert("biw.obj", make_sample_obj(), 1.0)
        self.assertIsNotNone(m_obj)
        self.assertEqual([p["name"] for p in m_obj["parts"]], ["Roof_Bow", "Side_Rail"])
        self.assertEqual(m_obj["triangles"], 3)

    def test_http_binary_upload_3dxml_and_scene_alignment(self):
        with tempfile.TemporaryDirectory() as tmp:
            db_path = Path(tmp) / "cad.db"
            server = VDQSHTTPServer(
                ("127.0.0.1", 0), VDQSRequestHandler, db_path, APP_DIR / "static", Path(tmp) / "samples", demo=True
            )
            server.quiet = True
            thread = threading.Thread(target=server.serve_forever, daemon=True)
            thread.start()
            try:
                base = f"http://127.0.0.1:{server.server_port}"
                login_req = Request(
                    base + "/api/v1/auth/login",
                    data=b'{"username":"dqe.demo","password":"dqms2026"}',
                    headers={"Content-Type": "application/json"},
                )
                with urlopen(login_req) as resp:
                    cookie = resp.headers.get("Set-Cookie").split(";", 1)[0]

                # Create a new object without model -> NONE
                with closing(db.get_connection(db_path)) as conn:
                    svc = VDQSService(conn, initialize=False)
                    dqe = svc.get_user_by_role("dqe")
                    obj = svc.create_object(dqe, {
                        "brand": "星辰汽车 (Nova Auto)", "project_code": "PRJ-DEMO-EV1",
                        "project_name": "示范纯电项目", "org_unit_type": "WORKSHOP",
                        "org_unit_name": "车身车间", "name": "示范纯电 BIW",
                        "vehicle": "Demo-EV1", "plant": "示范一工厂",
                    })
                    svc.create_point(dqe, obj["id"], {
                        "point_code": "FF-01-Z", "feature_desc": "B柱中心点", "area": "Side Area",
                        "axis": "Z", "nom_x": 2050.0, "nom_y": -450.0, "nom_z": 1050.0,
                        "upp_tol": 0.8, "low_tol": -0.8,
                    })
                    conn.commit()
                    oid = obj["id"]

                # Upload .3dxml via /models/upload
                up_req = Request(
                    f"{base}/api/v1/objects/{oid}/models/upload",
                    data=make_sample_3dxml(False),
                    headers={
                        "Cookie": cookie,
                        "Content-Type": "application/octet-stream",
                        "X-Model-Version": quote("v1.0-catia"),
                        "X-File-Name": quote("Demo_EV1_BIW.3dxml"),
                        "X-Unit-Scale": "1",
                    },
                )
                with urlopen(up_req) as resp:
                    self.assertEqual(resp.status, 201)

                # Check scene-state: now GLB geometry source with exact CMM-to-3DXML alignment [0, 0, 0]
                with closing(db.get_connection(db_path)) as conn:
                    svc = VDQSService(conn, initialize=False)
                    dqe = svc.get_user_by_role("dqe")
                    scene = svc.get_scene_state(dqe, oid, compact=True)
                    self.assertEqual(scene["geometry_source"], "GLB")
                    self.assertEqual(scene["active_model"]["source_format"], "3DXML")
                    self.assertEqual(scene["points"][0]["pos3d"], [0.0, 0.0, 0.0])
            finally:
                server.shutdown()
                server.server_close()


if __name__ == "__main__":
    unittest.main()
