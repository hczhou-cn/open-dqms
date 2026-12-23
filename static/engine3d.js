/* VDQS 高精度轻量化 3D CAD 视口引擎 — 曲面化白车身/整车数模 + 非穿透/穿透深度遮挡 + 框选测点 + 按需梯度渲染 */
(function (global) {
  'use strict';

  function vSub(a, b) { return [a[0] - b[0], a[1] - b[1], a[2] - b[2]]; }
  function vCross(a, b) {
    return [a[1] * b[2] - a[2] * b[1], a[2] * b[0] - a[0] * b[2], a[0] * b[1] - a[1] * b[0]];
  }
  function vDot(a, b) { return a[0] * b[0] + a[1] * b[1] + a[2] * b[2]; }
  function vNorm(a) { const l = Math.hypot(a[0], a[1], a[2]) || 1; return [a[0] / l, a[1] / l, a[2] / l]; }
  function lerp(a, b, t) { return a + (b - a) * t; }
  function bezier2(p0, p1, p2, t) {
    const u = 1 - t;
    return [
      u * u * p0[0] + 2 * u * t * p1[0] + t * t * p2[0],
      u * u * p0[1] + 2 * u * t * p1[1] + t * t * p2[1],
      u * u * p0[2] + 2 * u * t * p1[2] + t * t * p2[2]
    ];
  }

  // Smooth multi-segment curved structural tube along quadratic Bezier spline (A/B/C pillars, cant rails, wheel arches)
  function addCurvedTube(faces, partId, p0, p1, p2, segs, w, h, colorHex) {
    const pts = [];
    for (let i = 0; i <= segs; i++) pts.push(bezier2(p0, p1, p2, i / segs));
    const rings = [];
    for (let i = 0; i <= segs; i++) {
      const prev = pts[Math.max(0, i - 1)];
      const next = pts[Math.min(segs, i + 1)];
      const f = vNorm(vSub(next, prev));
      const upRef = Math.abs(f[2]) < 0.88 ? [0, 0, 1] : [0, 1, 0];
      const r = vNorm(vCross(f, upRef));
      const u = vNorm(vCross(r, f));
      const c = pts[i];
      // 6-sided chamfered automotive stamped cross-section
      const prof = [
        [-0.5, -0.35], [-0.35, -0.5], [0.35, -0.5], [0.5, -0.35],
        [0.5, 0.35], [0.35, 0.5], [-0.35, 0.5], [-0.5, 0.35]
      ];
      rings.push(prof.map(([sr, su]) => [
        c[0] + r[0] * sr * w + u[0] * su * h,
        c[1] + r[1] * sr * w + u[1] * su * h,
        c[2] + r[2] * sr * w + u[2] * su * h
      ]));
    }
    const nSide = rings[0].length;
    for (let i = 0; i < segs; i++) {
      for (let j = 0; j < nSide; j++) {
        const jn = (j + 1) % nSide;
        faces.push({ partId, pts: [rings[i][j], rings[i][jn], rings[i + 1][jn], rings[i + 1][j]], color: colorHex });
      }
    }
  }

  // Cylindrical drum / dome (shock towers, wheels, bosses)
  function addCylinder(faces, partId, cx, cy, cz, rx, ry, height, segs, axis, colorHex, capColor) {
    const top = [], bot = [];
    for (let i = 0; i < segs; i++) {
      const a = (i / segs) * Math.PI * 2;
      const ca = Math.cos(a), sa = Math.sin(a);
      if (axis === 'z') {
        bot.push([cx + ca * rx, cy + sa * ry, cz - height / 2]);
        top.push([cx + ca * rx, cy + sa * ry, cz + height / 2]);
      } else {
        // Y-axis cylinder (car wheels)
        bot.push([cx + ca * rx, cy - height / 2, cz + sa * ry]);
        top.push([cx + ca * rx, cy + height / 2, cz + sa * ry]);
      }
    }
    for (let i = 0; i < segs; i++) {
      const j = (i + 1) % segs;
      faces.push({ partId, pts: [bot[i], bot[j], top[j], top[i]], color: colorHex });
    }
    faces.push({ partId, pts: top, color: capColor || colorHex });
    faces.push({ partId, pts: [...bot].reverse(), color: capColor || colorHex });
  }

  // Lofted curved sheet surface from 2D grid of 3D points (curved hood, roof, fenders, doors)
  function addLoftedGrid(faces, partId, grid, colorHex) {
    for (let i = 0; i < grid.length - 1; i++) {
      for (let j = 0; j < grid[i].length - 1; j++) {
        faces.push({
          partId,
          pts: [grid[i][j], grid[i][j + 1], grid[i + 1][j + 1], grid[i + 1][j]],
          color: colorHex
        });
      }
    }
  }

  function addPlate(faces, partId, p0, p1, p2, p3, thickness, colorHex) {
    const n = vNorm(vCross(vSub(p1, p0), vSub(p3, p0)));
    const ht = thickness / 2;
    const top = [p0, p1, p2, p3].map(p => [p[0] + n[0] * ht, p[1] + n[1] * ht, p[2] + n[2] * ht]);
    const bot = [p0, p1, p2, p3].map(p => [p[0] - n[0] * ht, p[1] - n[1] * ht, p[2] - n[2] * ht]);
    faces.push({ partId, pts: top, color: colorHex });
    faces.push({ partId, pts: [bot[0], bot[3], bot[2], bot[1]], color: colorHex });
  }

  // --- 模型 1：曲面化高精度白车身 (Sculpted BIW — 弯管 A/B/C 柱、流线顶盖边梁、圆柱减震塔、轮拱冲压壳) ---
  function buildBIWMesh() {
    const faces = [];
    const parts = [
      { id: 'underbody', name: '下车体冲压地板与电池包框架', visible: true },
      { id: 'front_rails', name: '前纵梁、上边梁与减震塔总成', visible: true },
      { id: 'side_lh', name: '左侧围流线型 A/B/C 柱与轮拱 (LH)', visible: true },
      { id: 'side_rh', name: '右侧围流线型 A/B/C 柱与轮拱 (RH)', visible: true },
      { id: 'roof', name: '弧形车顶横梁与天窗框总成', visible: true },
      { id: 'rear_frame', name: '后地板与尾门框总成', visible: true }
    ];
    const steel = '#98a3b0';
    const steelHi = '#b6c0cc';
    const steelDark = '#788492';

    // 1. Stamped floor pan (curved side edges + central tunnel + cross ribs)
    const floorGrid = [];
    for (let ix = 0; ix <= 6; ix++) {
      const x = lerp(0.95, -1.15, ix / 6);
      const row = [];
      for (let iy = 0; iy <= 6; iy++) {
        const y = lerp(-0.70, 0.70, iy / 6);
        const tunnel = Math.abs(y) < 0.16 ? 0.12 * (1 - Math.abs(y) / 0.16) : 0;
        const rib = (ix % 2 === 1 && Math.abs(y) > 0.18) ? 0.03 : 0;
        row.push([x, y, -0.22 + tunnel + rib]);
      }
      floorGrid.push(row);
    }
    addLoftedGrid(faces, 'underbody', floorGrid, '#8c97a5');
    [-1, 1].forEach(s => {
      addCurvedTube(faces, 'underbody', [0.96, s * 0.73, -0.20], [-0.10, s * 0.76, -0.20], [-1.22, s * 0.73, -0.19], 6, 0.12, 0.11, steelDark);
    });
    [0.64, 0.18, -0.26, -0.72, -1.08].forEach(x => {
      addCurvedTube(faces, 'underbody', [x, -0.70, -0.18], [x, 0, -0.11], [x, 0.70, -0.18], 4, 0.08, 0.06, steelHi);
    });

    // 2. Front longitudinal rails, curved shotgun rails, cylindrical shock towers & curved firewall
    [-1, 1].forEach(s => {
      // S-curved crash rail
      addCurvedTube(faces, 'front_rails', [2.08, s * 0.43, 0.02], [1.50, s * 0.46, 0.01], [0.96, s * 0.52, -0.16], 5, 0.10, 0.11, steel);
      // Curved upper fender apron / shotgun rail
      addCurvedTube(faces, 'front_rails', [1.96, s * 0.60, 0.22], [1.44, s * 0.69, 0.34], [0.88, s * 0.72, 0.42], 6, 0.075, 0.075, steelHi);
      // Cylindrical shock tower dome (real circular casting!)
      addCylinder(faces, 'front_rails', 1.46, s * 0.56, 0.17, 0.15, 0.13, 0.28, 12, 'z', steelHi, '#cfd8e3');
      // Wheelhouse curved splash inner arch
      addCurvedTube(faces, 'front_rails', [1.74, s * 0.65, -0.05], [1.45, s * 0.68, 0.28], [1.06, s * 0.69, -0.12], 7, 0.07, 0.05, steelDark);
    });
    // Curved front bumper beam + radiator frame
    addCurvedTube(faces, 'front_rails', [2.04, -0.62, 0.04], [2.14, 0.0, 0.05], [2.04, 0.62, 0.04], 6, 0.08, 0.09, steelHi);
    addCurvedTube(faces, 'front_rails', [1.95, -0.61, 0.25], [2.03, 0.0, 0.27], [1.95, 0.61, 0.25], 6, 0.06, 0.06, steel);
    // Curved cowl / firewall bulkhead
    addPlate(faces, 'front_rails', [0.92, -0.72, -0.18], [0.92, 0.72, -0.18], [0.80, 0.70, 0.44], [0.80, -0.70, 0.44], 0.04, '#a2adb9');
    addCurvedTube(faces, 'front_rails', [0.82, -0.71, 0.44], [0.88, 0.0, 0.46], [0.82, 0.71, 0.44], 6, 0.08, 0.07, steelHi);

    // 3 & 4. Sculpted curved Side Apertures (A/B/C/D pillars + curved fastback cant rail + circular wheel arch)
    [-1, 1].forEach(s => {
      const pid = s < 0 ? 'side_lh' : 'side_rh';
      // Lower A-pillar + Swept curved windshield A-pillar
      addCurvedTube(faces, pid, [0.90, s * 0.73, -0.18], [0.84, s * 0.74, 0.14], [0.76, s * 0.72, 0.43], 4, 0.11, 0.09, steel);
      addCurvedTube(faces, pid, [0.76, s * 0.72, 0.43], [0.56, s * 0.65, 0.69], [0.30, s * 0.54, 0.87], 7, 0.085, 0.075, steelHi);
      // Swept fastback Roof Cant Rail (continuous smooth curve!)
      addCurvedTube(faces, pid, [0.30, s * 0.54, 0.87], [-0.48, s * 0.55, 0.94], [-1.42, s * 0.49, 0.73], 10, 0.085, 0.075, steelHi);
      // Tapered curved B-pillar
      addCurvedTube(faces, pid, [-0.08, s * 0.77, -0.18], [-0.06, s * 0.75, 0.35], [-0.05, s * 0.55, 0.89], 6, 0.11, 0.075, steel);
      // Curved C-pillar + Rear D-pillar fastback frame
      addCurvedTube(faces, pid, [-1.14, s * 0.75, 0.24], [-1.06, s * 0.67, 0.56], [-0.95, s * 0.54, 0.83], 6, 0.10, 0.08, steel);
      addCurvedTube(faces, pid, [-1.78, s * 0.64, 0.36], [-1.62, s * 0.58, 0.58], [-1.42, s * 0.49, 0.73], 6, 0.10, 0.08, steelHi);
      // Curved Rear Wheel Arch & Quarter Panel Upper Beltline
      addCurvedTube(faces, pid, [-1.02, s * 0.75, -0.16], [-1.36, s * 0.76, 0.25], [-1.76, s * 0.68, -0.02], 9, 0.09, 0.07, steelDark);
      addCurvedTube(faces, pid, [-1.06, s * 0.75, 0.33], [-1.45, s * 0.72, 0.39], [-1.82, s * 0.63, 0.36], 6, 0.09, 0.08, steelHi);
      // Rear quarter stamped skin above wheelhouse
      addPlate(faces, pid, [-1.12, s * 0.74, 0.06], [-1.76, s * 0.66, 0.10], [-1.78, s * 0.64, 0.36], [-1.14, s * 0.74, 0.33], 0.04, '#9ba6b3');
    });

    // 5. Arched Roof Cross Bows & Panoramic Sunroof Frame
    [[0.30, 0.54, 0.87, 0.91], [-0.06, 0.55, 0.89, 0.93], [-0.46, 0.54, 0.89, 0.93], [-0.96, 0.53, 0.82, 0.86], [-1.42, 0.49, 0.73, 0.76]].forEach(([x, y, zSide, zMid]) => {
      addCurvedTube(faces, 'roof', [x, -y, zSide], [x, 0, zMid], [x, y, zSide], 6, 0.085, 0.05, steelHi);
    });

    // 6. Rear Trunk Floor & Curved Tailgate Aperture
    addPlate(faces, 'rear_frame', [-1.15, -0.62, -0.18], [-1.15, 0.62, -0.18], [-1.88, 0.58, -0.02], [-1.88, -0.58, -0.02], 0.04, '#8b96a3');
    addCurvedTube(faces, 'rear_frame', [-1.84, -0.64, 0.00], [-1.92, 0.0, 0.02], [-1.84, 0.64, 0.00], 6, 0.10, 0.09, steelHi);
    addCurvedTube(faces, 'rear_frame', [-1.82, -0.63, 0.35], [-1.89, 0.0, 0.37], [-1.82, 0.63, 0.35], 6, 0.08, 0.08, steel);
    [-1, 1].forEach(s => {
      addCurvedTube(faces, 'rear_frame', [-1.86, s * 0.64, 0.0], [-1.86, s * 0.64, 0.18], [-1.82, s * 0.63, 0.36], 4, 0.09, 0.08, steel);
    });

    return { parts, faces };
  }

  // --- 模型 2：流线型整车外观轻量化数模 (Lofted Curved Fastback SUV, 复刻 FVS&BVS 视频) ---
  function buildExteriorMesh() {
    const faces = [];
    const parts = [
      { id: 'hood_bumper', name: '流线前机盖、前杠与大灯', visible: true },
      { id: 'body_sides', name: '雕塑感左右翼子板与四门外板', visible: true },
      { id: 'greenhouse', name: '全景曲面风挡、车顶与侧窗', visible: true },
      { id: 'rear_body', name: '溜背尾门、贯穿尾灯与轮毂', visible: true }
    ];

    // Smooth lofted cross-section stations along X (from front bumper 2.12 to rear tail -1.92)
    // Each station: [x, halfWidthBot, halfWidthBelt, halfWidthRoof, zBot, zBelt, zRoof]
    const stations = [
      [2.12, 0.56, 0.62, 0.42, -0.14, 0.10, 0.14],
      [1.88, 0.68, 0.74, 0.60, -0.16, 0.24, 0.26],
      [1.42, 0.76, 0.80, 0.68, -0.17, 0.36, 0.38],
      [0.92, 0.80, 0.82, 0.70, -0.18, 0.44, 0.45],
      [0.32, 0.82, 0.83, 0.56, -0.18, 0.45, 0.88],
      [-0.35, 0.82, 0.83, 0.56, -0.18, 0.46, 0.91],
      [-1.02, 0.81, 0.82, 0.53, -0.17, 0.48, 0.83],
      [-1.66, 0.74, 0.75, 0.54, -0.11, 0.48, 0.54],
      [-1.92, 0.64, 0.68, 0.56, -0.05, 0.40, 0.42]
    ];

    // Build smooth curved lower body sides + hood + rear deck
    const leftSide = [], rightSide = [], topSkin = [];
    for (const st of stations) {
      const [x, wb, wm, wr, zb, zm, zr] = st;
      leftSide.push([[x, -wb, zb], [x, -wm * 1.03, lerp(zb, zm, 0.48)], [x, -wm, zm]]);
      rightSide.push([[x, wm, zm], [x, wm * 1.03, lerp(zb, zm, 0.48)], [x, wb, zb]]);
      // Curved crown across roof/hood
      const crown = x > 0.9 ? 0.03 : 0.04;
      topSkin.push([[x, -wr, zr], [x, -wr * 0.48, zr + crown * 0.75], [x, 0, zr + crown], [x, wr * 0.48, zr + crown * 0.75], [x, wr, zr]]);
    }
    addLoftedGrid(faces, 'body_sides', leftSide, '#c6cdd6');
    addLoftedGrid(faces, 'body_sides', rightSide, '#c6cdd6');
    // Hood (stations 0..3)
    addLoftedGrid(faces, 'hood_bumper', topSkin.slice(0, 4), '#d5dce4');
    // Windshield (stations 3..4)
    addLoftedGrid(faces, 'greenhouse', topSkin.slice(3, 5), '#55677a');
    // Roof (stations 4..6)
    addLoftedGrid(faces, 'greenhouse', topSkin.slice(4, 7), '#cfd6df');
    // Rear fastback glass (stations 6..7) + tailgate deck (7..8)
    addLoftedGrid(faces, 'greenhouse', topSkin.slice(6, 8), '#55677a');
    addLoftedGrid(faces, 'rear_body', topSkin.slice(7, 9), '#bcc5d0');

    // Side greenhouse windows (stations 3..7)
    [-1, 1].forEach(s => {
      const winGrid = [];
      for (let i = 3; i <= 7; i++) {
        const [x, , wm, wr, , zm, zr] = stations[i];
        winGrid.push([[x, s * wm * 0.99, zm], [x, s * lerp(wm, wr, 0.55), lerp(zm, zr, 0.55)], [x, s * wr, zr]]);
      }
      addLoftedGrid(faces, 'greenhouse', s < 0 ? winGrid : winGrid.map(r => [...r].reverse()), '#5a6d80');
    });

    // Front fascia & Rear fascia closures
    const f0 = stations[0];
    addPlate(faces, 'hood_bumper', [f0[0], -f0[1], f0[4]], [f0[0], f0[1], f0[4]], [f0[0], f0[2], f0[5]], [f0[0], -f0[2], f0[5]], 0.02, '#b0b9c4');
    const rN = stations[stations.length - 1];
    addPlate(faces, 'rear_body', [rN[0], -rN[1], rN[4]], [rN[0], rN[1], rN[4]], [rN[0], rN[2], rN[5]], [rN[0], -rN[2], rN[5]], 0.02, '#aeb7c2');
    // Slim LED Headlamps & Full-width Rear Taillight bar
    [-1, 1].forEach(s => {
      addCurvedTube(faces, 'hood_bumper', [2.04, s * 0.44, 0.14], [1.96, s * 0.62, 0.19], [1.80, s * 0.72, 0.24], 4, 0.05, 0.04, '#eff6ff');
    });
    addCurvedTube(faces, 'rear_body', [-1.88, -0.66, 0.39], [-1.95, 0.0, 0.40], [-1.88, 0.66, 0.39], 6, 0.045, 0.035, '#dc2626');

    // 4 Cylindrical 16-segment Wheels with Alloy Rims!
    [[1.36, -0.78], [1.36, 0.78], [-1.32, -0.78], [-1.32, 0.78]].forEach(([wx, wy]) => {
      addCylinder(faces, 'rear_body', wx, wy, -0.17, 0.31, 0.31, 0.21, 14, 'y', '#262f3b', '#334155');
      addCylinder(faces, 'rear_body', wx, wy + (wy < 0 ? -0.02 : 0.02), -0.17, 0.19, 0.19, 0.20, 12, 'y', '#94a3b8', '#cbd5e1');
    });

    return { parts, faces };
  }

  // --- 模型 3：曲面压铸铝后轮罩总成 (Component) ---
  function buildCastingMesh() {
    const faces = [];
    const parts = [
      { id: 'cast_main', name: '压铸曲面主体壳体 (CASTING SHELL)', visible: true },
      { id: 'cast_ribs', name: '加强筋网与圆柱减震座 (REINF RIBS)', visible: true },
      { id: 'cast_flanges', name: '安装凸台与搭接法兰 (FLANGES)', visible: true }
    ];
    const alu = '#b0b9c4', aluHi = '#cad2dc', aluDk = '#8793a1';
    const archGrid = [];
    for (let i = 0; i <= 8; i++) {
      const a = lerp(-0.1, Math.PI + 0.1, i / 8);
      const x = Math.cos(a) * 1.12;
      const z = Math.sin(a) * 0.62 - 0.18;
      archGrid.push([[x, -0.36, z - 0.04], [x, -0.04, z + 0.06], [x, 0.32, z]]);
    }
    addLoftedGrid(faces, 'cast_main', archGrid, alu);
    addCylinder(faces, 'cast_ribs', -0.36, -0.14, 0.38, 0.22, 0.20, 0.34, 14, 'z', aluHi, '#dde4ec');
    addCurvedTube(faces, 'cast_ribs', [-0.95, -0.26, -0.10], [-0.20, 0.08, 0.44], [0.85, 0.24, 0.16], 7, 0.06, 0.09, aluDk);
    addCurvedTube(faces, 'cast_ribs', [-0.36, -0.14, 0.44], [0.35, 0.18, 0.34], [1.05, 0.10, -0.14], 6, 0.06, 0.09, aluDk);
    [[0.32, 0.26, 0.42], [0.76, 0.30, 0.36], [-0.92, -0.22, 0.08], [1.05, 0.10, -0.14]].forEach(([bx, by, bz]) => {
      addCylinder(faces, 'cast_flanges', bx, by, bz, 0.12, 0.12, 0.14, 10, 'z', aluHi, '#e2e8f0');
    });
    return { parts, faces };
  }

  function hexToRgb(hex) {
    const h = (hex || '#94a3b8').replace('#', '');
    return [parseInt(h.slice(0, 2), 16), parseInt(h.slice(2, 4), 16), parseInt(h.slice(4, 6), 16)];
  }

  // --- 核心 3D 视口类 ---
  class CADViewport {
    constructor(canvas, svgOverlay, triadCanvas, callbacks) {
      this.canvas = canvas;
      this.ctx = canvas.getContext('2d');
      this.svg = svgOverlay;
      this.triadCanvas = triadCanvas;
      this.triadCtx = triadCanvas ? triadCanvas.getContext('2d') : null;
      this.cb = callbacks || {};

      this.yaw = -0.62;
      this.pitch = 0.36;
      this.zoom = 1.0;
      this.panX = 0;
      this.panY = 0;

      const isMac = /Mac|iPhone|iPad/i.test(navigator.platform || navigator.userAgent || '');
      this.navMode = isMac ? 'mac' : 'catia';
      this.showPoints = true;
      // 非穿透模式 ('occluded', default!) vs 穿透模式 ('through')
      this.pointDepthMode = 'occluded';
      // 3D 测点球体大小系数 (1~100, 默认 50 = 1.0x)
      this.pointSize = 50;
      // 框选测点模式
      this.boxSelectMode = false;
      this.marquee = null; // { x1, y1, x2, y2 }

      // On-demand Gradient Rendering: null = default neutral CMM orange; Map(id -> hex) when user computes gradient!
      this.boxSelectedIds = new Set();
      this.gradientColorMap = null; // null or { pointId: colorHex }
      this.playbackActive = false;  // when single-VIN playback is active, dynamically color points by that VIN's deviation status

      this.xray = false;
      this.wireframe = false;
      this.sectionAxis = 'none';
      this.sectionPos = 1.0;

      this.mesh = { parts: [], faces: [] };
      this.points = [];
      this.funcLinks = [];
      this.correlationLinks = [];
      this.visiblePointIds = null; // null = show all; Set = filter visible points in 3D
      this.showVectors = false;
      this.vectorScale = 0.30; // visual magnification factor (1.0mm -> 0.30 world units)
      this.hoveredPointId = null;
      this.pinnedCardIds = new Set();
      this.builderPointIds = new Set();
      this.projectedPoints = [];
      this.visibleProjectedPoints = [];

      this.drag = { active: false, type: null, sx: 0, sy: 0, lx: 0, ly: 0, moved: false };
      this.spaceDown = false;

      this._bindEvents();
      this.resize();
    }

    setModelType(meshType, version = '', resetView = true, geometry = null) {
      const key = JSON.stringify([meshType, version]);
      if (this.meshKey === key) {
        if (resetView) this.fitAll();
        return this.mesh.parts;
      }
      this.meshKey = key;
      this.isoView = meshType === 'engine' ? [0.52, 0.63] : null;
      this.canvas.dataset.renderer=geometry?'indexed':'canvas';
      if(!geometry && this.mesh.indexed) this.meshRenderer=null;
      if (geometry) this.mesh = geometry;
      else if (meshType === 'none') this.mesh = { parts: [], faces: [] };
      else if (meshType === 'exterior') this.mesh = buildExteriorMesh();
      else if (meshType === 'casting') this.mesh = buildCastingMesh();
      else this.mesh = buildBIWMesh();
      this.fitAll();
      return this.mesh.parts;
    }

    getParts() { return this.mesh.parts; }
    setPartVisible(partId, vis) { const p = this.mesh.parts.find(x => x.id === partId); if (p) { p.visible = vis; this.render(); } }
    setAllPartsVisible(vis) { this.mesh.parts.forEach(p => { p.visible = !!vis; }); this.render(); }
    setPoints(points, redraw = true) { this.points = points || []; if (redraw) this.render(); }
    setFuncLinks(links) { this.funcLinks = links || []; this.render(); }
    setCorrelationLinks(links) { this.correlationLinks = links || []; this.render(); }
    setVisiblePointIds(idSet) { this.visiblePointIds = idSet || null; this.render(); }
    setPointSelection(ids) {
      this.boxSelectedIds = new Set(ids);
      if (!this.boxSelectedIds.size) this.showVectors = false;
      this.render();
    }
    setShowVectors(enabled, scale) {
      this.showVectors = !!enabled && this.boxSelectedIds.size > 0;
      if (typeof scale === 'number' && scale > 0) this.vectorScale = scale;
      this.render();
    }
    getCameraState() {
      return {
        orthographic: !!this.orthographic, yaw: this.yaw, pitch: this.pitch, zoom: this.zoom, panX: this.panX, panY: this.panY,
        xray: this.xray, wireframe: this.wireframe, sectionAxis: this.sectionAxis, sectionPos: this.sectionPos,
        pointDepthMode: this.pointDepthMode, showVectors: this.showVectors, vectorScale: this.vectorScale
      };
    }
    setCameraState(cam) {
      if (!cam) return;
      this.focusId=null; this.orthographic=!!cam.orthographic;
      if (typeof cam.yaw === 'number') this.yaw = cam.yaw;
      if (typeof cam.pitch === 'number') this.pitch = cam.pitch;
      if (typeof cam.zoom === 'number') this.zoom = cam.zoom;
      if (typeof cam.panX === 'number') this.panX = cam.panX;
      if (typeof cam.panY === 'number') this.panY = cam.panY;
      if (typeof cam.xray === 'boolean') this.xray = cam.xray;
      if (typeof cam.wireframe === 'boolean') this.wireframe = cam.wireframe;
      if (cam.sectionAxis) this.sectionAxis = cam.sectionAxis;
      if (typeof cam.sectionPos === 'number') this.sectionPos = cam.sectionPos;
      if (cam.pointDepthMode) this.pointDepthMode = cam.pointDepthMode;
      if (typeof cam.showVectors === 'boolean') this.showVectors = cam.showVectors && this.boxSelectedIds.size > 0;
      if (typeof cam.vectorScale === 'number') this.vectorScale = cam.vectorScale;
      this.render();
    }
    setNavMode(mode) { this.navMode = mode; }
    setPointDepthMode(mode) { this.pointDepthMode = mode; this.render(); }
    setPointSize(sizeVal) {
      const n = Math.max(1, Math.min(100, parseInt(sizeVal, 10) || 50));
      this.pointSize = n;
      this.render();
    }
    setBoxSelectMode(enabled) {
      this.boxSelectMode = !!enabled;
      this.canvas.style.cursor = this.boxSelectMode ? 'crosshair' : 'grab';
    }

    setStandardView(name) {
      const h=Math.PI/2;
      const views={front:[h,0],back:[-h,0],left:[0,0],right:[Math.PI,0],top:[0,h],bottom:[0,-h]};
      [this.yaw,this.pitch]=views[name] || this.isoView || [-0.62,0.36];
      this.orthographic=!!views[name];
      this.focusId=null;
      this.zoom=1; this.panX=0; this.panY=0;
      let x0=Infinity,y0=Infinity,x1=-Infinity,y1=-Infinity;
      const include=p=>{
        const {sx,sy}=this.project(p);
        x0=Math.min(x0,sx); x1=Math.max(x1,sx); y0=Math.min(y0,sy); y1=Math.max(y1,sy);
      };
      for(const face of this.mesh.faces) for(const p of face.pts) include(p);
      if(this.mesh.indexed) {
        for(const x of this.mesh.bounds[0]) for(const y of this.mesh.bounds[1]) for(const z of this.mesh.bounds[2]) include([x,y,z]);
      }
      if(Number.isFinite(x0)) {
        const cx=this.width/2,cy=this.height*(this.planMode?0.5:0.52);
        this.zoom=Math.min(4,this.width*0.88/(x1-x0),this.height*0.78/(y1-y0));
        this.panX=(cx-(x0+x1)/2)*this.zoom;
        this.panY=this.height/2-cy+(cy-(y0+y1)/2)*this.zoom;
      }
      this.render();
    }

    fitAll() { this.setStandardView('iso'); }

    focusOnPoint(id) {
      const pt=this.points.find(p=>p.id===id);
      if(!pt) return false;
      this.focusId=id;
      this.showPoints=true;
      this.zoom=Math.max(this.zoom,1.65);
      const p=this.project(pt.pos3d);
      this.panX+=this.width/2-p.sx;
      this.panY+=this.height/2-p.sy;
      this.render();
      return true;
    }

    zoomAt(x,y,factor) {
      const next=Math.max(0.15,Math.min(12,this.zoom*factor));
      const ratio=1-next/this.zoom;
      this.panX+=(x-this.width/2-this.panX)*ratio;
      this.panY+=(y-this.height*(this.planMode?0.5:0.52)-this.panY)*ratio;
      this.zoom=next;
    }

    orbit(dx,dy) {
      const focus=this.focusId && this.points.find(p=>p.id===this.focusId);
      const before=focus && this.project(focus.pos3d);
      this.orthographic=false;
      this.yaw-=dx*0.0085;
      this.pitch=Math.max(-Math.PI/2,Math.min(Math.PI/2,this.pitch+dy*0.0075));
      if(focus) {
        const after=this.project(focus.pos3d);
        this.panX+=before.sx-after.sx;
        this.panY+=before.sy-after.sy;
      }
    }

    scheduleRender() {
      if(!this.frame) this.frame=requestAnimationFrame(()=>{ this.frame=0; this.render(); });
    }

    resize() {
      const rect = this.canvas.parentElement.getBoundingClientRect();
      if(!rect.width || !rect.height) return;
      const changed=this.width!==rect.width || this.height!==rect.height;
      const restoreFocus=changed && this.focusId;
      const dpr = Math.min(window.devicePixelRatio || 1, 2);
      this.width = Math.max(300, rect.width);
      this.height = Math.max(260, rect.height);
      this.canvas.width = Math.floor(this.width * dpr);
      this.canvas.height = Math.floor(this.height * dpr);
      this.canvas.style.width = this.width + 'px';
      this.canvas.style.height = this.height + 'px';
      this.ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
      if (this.svg) this.svg.setAttribute('viewBox', `0 0 ${this.width} ${this.height}`);
      this.render();
      if(restoreFocus) this.focusOnPoint(restoreFocus);
      if(changed) this.cb.onResize?.();
    }

    project(p) {
      if (this.planMode) {
        const k = Math.min(this.width,this.height) * 0.25 * this.zoom;
        return {sx:this.width/2 + this.panX + p[0]*k, sy:this.height/2 + this.panY - p[1]*k, depth:p[2],persp:1};
      }
      const cy = Math.cos(this.yaw), sy = Math.sin(this.yaw);
      const cp = Math.cos(this.pitch), sp = Math.sin(this.pitch);
      const x1 = p[0] * cy - p[1] * sy;
      const y1 = p[0] * sy + p[1] * cy;
      const z1 = p[2];
      const camX = x1;
      const camY = z1 * cp - y1 * sp;
      const camZ = y1 * cp + z1 * sp;
      const dist = 6.8;
      const fovScale = Math.min(this.width, this.height) * 0.25 * this.zoom;
      const persp = this.orthographic ? 1 : dist / Math.max(1.2, dist - camZ * 0.55);
      const sx = this.width * 0.5 + this.panX + camX * fovScale * persp;
      const syScreen = this.height * 0.52 + this.panY - camY * fovScale * persp;
      return { sx, sy: syScreen, depth: camZ, persp };
    }

    _bindEvents() {
      const el = this.canvas;
      this.triadCanvas?.addEventListener('click',e=>{
        if(this.planMode) { this.fitAll(); return; }
        const axes=this.axes.map(a=>({name:a.name,d:Math.hypot(a.sx-e.offsetX,a.sy-e.offsetY)})).sort((a,b)=>a.d-b.d);
        const preset={X:['front','back'],Y:['left','right'],Z:['top','bottom']};
        this.setStandardView(axes[0].d<17?preset[axes[0].name][Number(e.shiftKey)]:'iso');
      });
      el.addEventListener('contextmenu', e => e.preventDefault());
      ['gesturestart', 'gesturechange', 'gestureend'].forEach(evt => {
        el.addEventListener(evt, e => e.preventDefault(), { passive: false });
      });

      window.addEventListener('keydown', e => {
        if (e.target && ['INPUT', 'TEXTAREA', 'SELECT'].includes(e.target.tagName)) return;
        if(e.ctrlKey || e.metaKey || e.altKey || e.target?.isContentEditable || !el.getClientRects().length) return;
        if (e.code === 'Space' && e.target.tagName!=='BUTTON') { e.preventDefault(); this.spaceDown = true; }
        if (e.key === 'f' || e.key === 'F') this.fitAll();
        if(e.key==='Escape' && this.focusId) { this.focusId=null; this.render(); }
      });
      window.addEventListener('keyup', e => { if (e.code === 'Space') this.spaceDown = false; });

      window.addEventListener('blur',()=>{
        this.spaceDown=false; this.drag.active=false; this.marquee=null; this.scheduleRender();
      });
      el.addEventListener('wheel', e => {
        e.preventDefault();
        e.stopPropagation();
        if (this.navMode === 'mac') {
          if (e.ctrlKey || e.metaKey) {
            this.zoomAt(e.offsetX,e.offsetY,Math.exp(-e.deltaY*0.012));
          } else if (this.planMode || e.shiftKey) {
            this.panX -= e.deltaX * 0.9;
            this.panY -= e.deltaY * 0.9;
          } else {
            this.orbit(e.deltaX*0.88,e.deltaY*0.87);
          }
        } else {
          this.zoomAt(e.offsetX,e.offsetY,Math.exp(-Math.sign(e.deltaY)*0.105));
        }
        this.scheduleRender();
      }, { passive: false });

      el.addEventListener('mousedown', e => {
        e.preventDefault();
        const rect = el.getBoundingClientRect();
        const lx = e.clientX - rect.left, ly = e.clientY - rect.top;

        // Marquee Box-Select mode (toggle button OR Alt + Left Drag)
        if (e.button === 0 && (this.boxSelectMode || e.altKey)) {
          this.marquee = { x1: lx, y1: ly, x2: lx, y2: ly };
          this.drag = { active: true, type: 'box', sx: e.clientX, sy: e.clientY, lx: e.clientX, ly: e.clientY, moved: false };
          return;
        }

        const buttons = e.buttons;
        let type = null;
        if (this.spaceDown && e.button === 0) type = 'pan';
        else if (this.navMode === 'catia') {
          if ((buttons & 4) && ((buttons & 2) || (buttons & 1))) type = 'orbit';
          else if (e.button === 1) type = 'pan';
          else if (e.button === 2 || e.button === 0) type = 'orbit';
        } else if (this.navMode === 'mac') {
          if (e.button === 2 || e.button === 1 || (e.button === 0 && e.shiftKey)) type = 'pan';
          else if (e.button === 0) type = 'orbit';
        } else {
          if (e.button === 0) type = 'orbit';
          else if (e.button === 2 || e.button === 1) type = 'pan';
        }
        this.drag = { active: true, type, sx: e.clientX, sy: e.clientY, lx: e.clientX, ly: e.clientY, moved: false };
      });

      window.addEventListener('mousemove', e => {
        if(!this.drag.active && e.target!==el) {
          if(this.hoveredPointId) { this.hoveredPointId=null; this.scheduleRender(); }
          return;
        }
        const rect = el.getBoundingClientRect();
        const mx = e.clientX - rect.left, my = e.clientY - rect.top;

        if (this.drag.active) {
          const totalDist = Math.hypot(e.clientX - this.drag.sx, e.clientY - this.drag.sy);
          if (totalDist > 4) this.drag.moved = true;

          if (this.drag.type === 'box' && this.marquee) {
            this.marquee.x2 = Math.max(0, Math.min(this.width, mx));
            this.marquee.y2 = Math.max(0, Math.min(this.height, my));
            this.scheduleRender();
            return;
          }

          if(!this.drag.moved) return;
          const dx = e.clientX - this.drag.lx, dy = e.clientY - this.drag.ly;
          let modeType = this.drag.type;
          if (this.navMode === 'catia' && (e.buttons & 4) && ((e.buttons & 2) || (e.buttons & 1))) modeType = 'orbit';
          if (this.planMode && modeType === 'orbit') modeType='pan';
          if (modeType === 'orbit') {
            this.orbit(dx,dy);
          } else if(modeType==='zoom') {
            this.zoomAt(this.width/2,this.height/2,Math.exp(-dy*0.01));
          } else if (modeType === 'pan') {
            this.panX += dx;
            this.panY += dy;
          }
          this.drag.lx = e.clientX; this.drag.ly = e.clientY;
          this.scheduleRender();
          return;
        }

        if (mx < 0 || my < 0 || mx > this.width || my > this.height) return;
        const hit = this._hitTestPoint(mx, my);
        const newId = hit ? hit.id : null;
        if (newId !== this.hoveredPointId) {
          this.hoveredPointId = newId;
          el.style.cursor = this.boxSelectMode ? 'crosshair' : (newId ? 'pointer' : 'grab');
          this.scheduleRender();
        }
      });

      window.addEventListener('mouseup', e => {
        if (!this.drag.active) return;
        if(this.navMode==='catia' && (e.buttons&4) && (e.button===0 || e.button===2)) {
          this.drag.type=this.drag.moved?'pan':'zoom';
          this.drag.moved=true;
          return;
        }
        const wasMoved = this.drag.moved || Math.hypot(e.clientX-this.drag.sx,e.clientY-this.drag.sy)>4;
        const dragType = this.drag.type;
        this.drag.active = false;

        if (dragType === 'box' && this.marquee) {
          const m = this.marquee;
          this.marquee = null;
          if (wasMoved) {
            const minX = Math.min(m.x1, m.x2), maxX = Math.max(m.x1, m.x2);
            const minY = Math.min(m.y1, m.y2), maxY = Math.max(m.y1, m.y2);
            const pool = this.pointDepthMode === 'occluded' ? this.visibleProjectedPoints : this.projectedPoints;
            const ids = pool.filter(p => p.sx >= minX && p.sx <= maxX && p.sy >= minY && p.sy <= maxY).map(p => p.id);
            if (this.cb.onBoxSelectPoints) this.cb.onBoxSelectPoints(ids, e.shiftKey);
          }
          this.render();
          return;
        }

        if (!wasMoved) {
          const rect = el.getBoundingClientRect();
          const mx = e.clientX - rect.left, my = e.clientY - rect.top;
          const hit = this._hitTestPoint(mx, my);
          if (hit && e.button === 0 && e.detail === 1 && this.cb.onClickPoint) {
            this.cb.onClickPoint(hit, e.shiftKey || e.metaKey || e.ctrlKey);
          } else if (hit && e.button === 2 && this.cb.onRightClickPoint) {
            this.cb.onRightClickPoint(hit, e.clientX, e.clientY);
          } else if (!hit && e.button === 2 && this.cb.onRightClickCanvas) {
            this.cb.onRightClickCanvas(e.clientX, e.clientY);
          }
        }
      });

      el.addEventListener('dblclick', e => {
        const rect = el.getBoundingClientRect();
        const hit = this._hitTestPoint(e.clientX - rect.left, e.clientY - rect.top);
        if (hit && this.cb.onDblClickPoint) {
          this.cb.onDblClickPoint(hit);
        } else if (!hit) {
          this.fitAll();
        }
      });

      new ResizeObserver(()=>this.resize()).observe(el.parentElement);
    }

    _hitTestPoint(mx, my) {
      if (!this.showPoints) return null;
      const pool = this.pointDepthMode === 'occluded' ? this.visibleProjectedPoints : this.projectedPoints;
      let best = null, bestScore = -1e9;
      for (const p of pool) {
        const hitR = Math.max(9, (p.screenR || 5) + 3.5);
        const d = Math.hypot(p.sx - mx, p.sy - my);
        if (d <= hitR) {
          // Prefer closer sphere to camera, breaking ties by screen distance
          const score = p.depth * 10 - d * 0.25;
          if (score > bestScore) { bestScore = score; best = p; }
        }
      }
      return best;
    }

    getPointScreenCoords(pointId) {
      return this.projectedPoints.find(p => p.id === pointId) || null;
    }

    // 2D point-in-convex-polygon helper for accurate non-penetrating occlusion test
    _pointInPoly(px, py, poly) {
      let inside = false;
      for (let i = 0, j = poly.length - 1; i < poly.length; j = i++) {
        const xi = poly[i].sx, yi = poly[i].sy;
        const xj = poly[j].sx, yj = poly[j].sy;
        const intersect = ((yi > py) !== (yj > py)) && (px < (xj - xi) * (py - yi) / ((yj - yi) || 1e-9) + xi);
        if (intersect) inside = !inside;
      }
      return inside;
    }

    _drawPointSphere(ctx, p) {
      const isHovered = p.id === this.hoveredPointId;
      const isPinned = this.pinnedCardIds.has(p.id);
      const isBuilder = this.builderPointIds && this.builderPointIds.has(p.id);
      const isBoxSel = this.boxSelectedIds && this.boxSelectedIds.has(p.id);

      // True 3D perspective-scaled sphere radius centered strictly at p.pos3d -> (p.sx, p.sy)
      const sizeScale = Math.max(0.15, (this.pointSize || 50) / 50.0);
      const baseR = p.screenR || (2.8 * sizeScale);
      const boost = (isPinned || isBuilder) ? 1.28 : (isHovered ? 1.22 : (isBoxSel ? 1.14 : 1.0));
      const r = Math.max(1.0, Math.min(28, baseR * boost));

      // On-demand Gradient Color logic:
      // Default: neutral standard CMM orange (#f97316).
      // When gradientColorMap is active: selected points use computed gradient color, unselected dim to subtle slate.
      let fillCol = '#f97316';
      let alpha = 1.0;
      if (this.gradientColorMap) {
        if (p.id in this.gradientColorMap) {
          fillCol = this.gradientColorMap[p.id];
        } else {
          fillCol = '#94a3b8';
          alpha = 0.42;
        }
      } else if (this.playbackActive && p.color) {
        fillCol = p.color;
      } else if (isBoxSel) {
        fillCol = '#0284c7';
      }

      if (p.latestDev == null) fillCol = '#cbd5e1';
      const [cr, cg, cb] = hexToRgb(fillCol);
      const hiR = Math.min(255, cr + 165), hiG = Math.min(255, cg + 165), hiB = Math.min(255, cb + 165);
      const litR = Math.min(255, cr + 38), litG = Math.min(255, cg + 38), litB = Math.min(255, cb + 38);
      const shR = Math.round(cr * 0.34), shG = Math.round(cg * 0.34), shB = Math.round(cb * 0.34);
      const rimR = Math.round(cr * 0.56), rimG = Math.round(cg * 0.56), rimB = Math.round(cb * 0.56);

      ctx.save();
      ctx.globalAlpha = alpha;

      // Selection / Pinned / Builder outer 3D aura
      if (isBuilder) {
        ctx.beginPath(); ctx.arc(p.sx, p.sy, r + 3.4, 0, Math.PI * 2);
        ctx.fillStyle = 'rgba(2, 132, 199, 0.22)'; ctx.fill();
        ctx.strokeStyle = '#0284c7'; ctx.lineWidth = 1.2; ctx.setLineDash([2.5, 2]); ctx.stroke(); ctx.setLineDash([]);
      } else if (isPinned) {
        ctx.beginPath(); ctx.arc(p.sx, p.sy, r + 2.8, 0, Math.PI * 2);
        ctx.fillStyle = 'rgba(239, 68, 68, 0.22)'; ctx.fill();
        ctx.strokeStyle = 'rgba(220, 38, 38, 0.85)'; ctx.lineWidth = 1.1; ctx.stroke();
      } else if (isBoxSel && !this.gradientColorMap) {
        ctx.beginPath(); ctx.arc(p.sx, p.sy, r + 2.2, 0, Math.PI * 2);
        ctx.fillStyle = 'rgba(2, 132, 199, 0.22)'; ctx.fill();
      } else if (isHovered) {
        ctx.beginPath(); ctx.arc(p.sx, p.sy, r + 2.6, 0, Math.PI * 2);
        ctx.fillStyle = 'rgba(250, 204, 21, 0.36)'; ctx.fill();
      }

      // Soft ambient contact drop-shadow behind lower-right hemisphere for 3D depth separation
      const shOffX = r * 0.16, shOffY = r * 0.22;
      const shGrad = ctx.createRadialGradient(p.sx + shOffX, p.sy + shOffY, r * 0.2, p.sx + shOffX, p.sy + shOffY, r * 1.18);
      shGrad.addColorStop(0, 'rgba(15, 23, 42, 0.34)');
      shGrad.addColorStop(1, 'rgba(15, 23, 42, 0)');
      ctx.fillStyle = shGrad;
      ctx.beginPath();
      ctx.arc(p.sx + shOffX, p.sy + shOffY, r * 1.18, 0, Math.PI * 2);
      ctx.fill();

      // 3D Phong-shaded sphere body centered strictly at (p.sx, p.sy)
      const lx = p.sx - r * 0.34;
      const ly = p.sy - r * 0.34;
      const sphereGrad = ctx.createRadialGradient(lx, ly, r * 0.06, p.sx, p.sy, r);
      sphereGrad.addColorStop(0.00, `rgb(${hiR},${hiG},${hiB})`);
      sphereGrad.addColorStop(0.28, `rgb(${litR},${litG},${litB})`);
      sphereGrad.addColorStop(0.68, `rgb(${cr},${cg},${cb})`);
      sphereGrad.addColorStop(0.93, `rgb(${shR},${shG},${shB})`);
      sphereGrad.addColorStop(1.00, `rgb(${rimR},${rimG},${rimB})`);

      ctx.beginPath();
      ctx.arc(p.sx, p.sy, r, 0, Math.PI * 2);
      ctx.fillStyle = sphereGrad;
      ctx.fill();

      // Subtle darker spherical contour rim (gives crisp 3D edge against light sheet metal)
      ctx.strokeStyle = isPinned ? '#b91c1c' : (isBoxSel ? '#0369a1' : `rgba(${shR},${shG},${shB},0.65)`);
      ctx.lineWidth = isPinned ? 1.4 : 0.7;
      ctx.stroke();

      // Crisp specular glint dot on upper-left hemisphere
      if (r >= 2.5) {
        ctx.beginPath();
        ctx.arc(p.sx - r * 0.33, p.sy - r * 0.33, Math.max(0.75, r * 0.20), 0, Math.PI * 2);
        ctx.fillStyle = 'rgba(255, 255, 255, 0.82)';
        ctx.fill();
      }

      // When zoomed in closely (r >= 6.5px), draw subtle 3D equator arc & exact XYZ center pinhole
      if (r >= 6.5) {
        ctx.beginPath();
        ctx.ellipse(p.sx, p.sy, r * 0.96, r * Math.max(0.18, Math.abs(Math.sin(this.pitch)) * 0.55), 0, 0, Math.PI);
        ctx.strokeStyle = 'rgba(255, 255, 255, 0.28)';
        ctx.lineWidth = 0.8;
        ctx.stroke();
        ctx.beginPath();
        ctx.arc(p.sx, p.sy, 1.3, 0, Math.PI * 2);
        ctx.fillStyle = 'rgba(255, 255, 255, 0.75)';
        ctx.fill();
      }

      ctx.restore();
    }

    _drawPointVector(ctx, p) {
      // Only explicit selection drives vectors. Card visibility is independent.
      if (!this.showVectors || !this.boxSelectedIds.has(p.id)) return;
      if (!Number.isFinite(p.latestDev) || p.latestDev === 0) return;
      const axis = (p.axis || '').toUpperCase();
      const direction = p.vector3d ?? ({X:[1,0,0], Y:[0,1,0], Z:[0,0,1]})[axis];
      if (!Array.isArray(direction) || direction.length !== 3 || !direction.every(Number.isFinite)) return;
      const mag = Math.max(-0.95, Math.min(0.95, p.latestDev * this.vectorScale));
      const end3d = p.pos3d.map((v,i) => v + direction[i] * mag);
      const tip = this.project(end3d);
      const dx = tip.sx - p.sx, dy = tip.sy - p.sy;
      const len = Math.hypot(dx, dy);
      if (!Number.isFinite(len) || len < 1e-6) return;
      // Keep the arrowhead outside the point marker even for small deviations.
      const factor = Math.max(1, ((p.screenR || 0) * 1.3 + 9) / len);
      const endX = p.sx + dx * factor, endY = p.sy + dy * factor;
      const vCol = (this.gradientColorMap && this.gradientColorMap[p.id]) || p.color || (p.latestDev >= 0 ? '#dc2626' : '#2563eb');
      ctx.save();
      ctx.strokeStyle = vCol;
      ctx.fillStyle = vCol;
      ctx.lineWidth = 2;
      ctx.beginPath(); ctx.moveTo(p.sx, p.sy); ctx.lineTo(endX, endY); ctx.stroke();
      const ang = Math.atan2(dy, dx);
      const hl = 7;
      ctx.beginPath();
      ctx.moveTo(endX, endY);
      ctx.lineTo(endX - hl * Math.cos(ang - 0.45), endY - hl * Math.sin(ang - 0.45));
      ctx.lineTo(endX - hl * Math.cos(ang + 0.45), endY - hl * Math.sin(ang + 0.45));
      ctx.closePath(); ctx.fill();
      ctx.restore();
    }

    render() {
      if(this.frame) { cancelAnimationFrame(this.frame); this.frame=0; }
      const ctx = this.ctx;
      if (!ctx || !this.width) return;
      ctx.clearRect(0, 0, this.width, this.height);

      const light1 = vNorm([0.42, -0.62, 0.74]);
      const light2 = vNorm([-0.58, 0.48, 0.42]);
      const visParts = new Set(this.mesh.parts.filter(p => p.visible).map(p => p.id));
      const cutLimit = this.sectionPos * 2.2;

      const viewKey=this.mesh.indexed?null:JSON.stringify([this.meshKey,this.width,this.height,this.yaw,this.pitch,
        this.zoom,this.panX,this.panY,this.planMode,this.orthographic,this.sectionAxis,cutLimit,Array.from(visParts)]);
      const cached=viewKey && this.faceCache?.key===viewKey;
      const faceItems=cached?this.faceCache.items:[];
      if(!cached) for (const f of this.mesh.faces) {
        if (!visParts.has(f.partId)) continue;
        let cx = 0, cy = 0, cz = 0;
        for (const pt of f.pts) { cx += pt[0]; cy += pt[1]; cz += pt[2]; }
        cx /= f.pts.length; cy /= f.pts.length; cz /= f.pts.length;
        if (this.sectionAxis === 'x' && cx > cutLimit) continue;
        if (this.sectionAxis === 'y' && cy > cutLimit * 0.5) continue;
        if (this.sectionAxis === 'z' && cz > cutLimit * 0.55) continue;

        const proj = f.pts.map(p => this.project(p));
        let avgDepth = 0, minX = 1e9, maxX = -1e9, minY = 1e9, maxY = -1e9;
        for (const pr of proj) {
          avgDepth += pr.depth;
          if (pr.sx < minX) minX = pr.sx; if (pr.sx > maxX) maxX = pr.sx;
          if (pr.sy < minY) minY = pr.sy; if (pr.sy > maxY) maxY = pr.sy;
        }
        avgDepth /= proj.length;

        const n = vNorm(vCross(vSub(f.pts[1], f.pts[0]), vSub(f.pts[2], f.pts[0])));
        const d1 = Math.max(0, Math.abs(vDot(n, light1)));
        const d2 = Math.max(0, Math.abs(vDot(n, light2)));
        const intensity = Math.min(1.18, 0.36 + d1 * 0.58 + d2 * 0.24);
        faceItems.push({ kind: 'face', proj, depth: avgDepth, minX, maxX, minY, maxY, color: f.color, intensity });
      }

      // Project measurement 3D spheres centered at exact pt.pos3d (scaled by pointSize 1~100, 50 = 1.0x)
      const fovScale = Math.min(this.width, this.height) * 0.25 * this.zoom;
      const sizeScale = Math.max(0.15, (this.pointSize || 50) / 50.0);
      const worldSphereR = (this.points.length > 80 ? 0.013 : 0.019) * sizeScale;
      const minScrR = Math.max(1.0, 2.1 * sizeScale);
      const maxScrR = Math.max(4.0, 13.0 * sizeScale);
      this.projectedPoints = [];
      this.visibleProjectedPoints = [];
      if (this.showPoints && this.points.length > 0) {
        const activePts = this.visiblePointIds
          ? this.points.filter(pt => this.visiblePointIds.has(pt.id) || this.pinnedCardIds.has(pt.id) || this.builderPointIds.has(pt.id) || this.focusId===pt.id)
          : this.points;
        const projPts = [];
        for (const pt of activePts) {
          if (this.sectionAxis === 'x' && pt.pos3d[0] > cutLimit) continue;
          if (this.sectionAxis === 'y' && pt.pos3d[1] > cutLimit * 0.5) continue;
          if (this.sectionAxis === 'z' && pt.pos3d[2] > cutLimit * 0.55) continue;
          const pr = this.project(pt.pos3d);
          const screenR = Math.max(minScrR, Math.min(maxScrR, worldSphereR * fovScale * pr.persp));
          projPts.push(Object.assign({}, pt, pr, { screenR, worldR: worldSphereR }));
        }
        this.projectedPoints = projPts;

      }
      const checkDepth=!this.planMode && this.pointDepthMode==='occluded' && !this.xray && !this.wireframe;
      const inFrame=this.projectedPoints.filter(p=>p.sx>=0 && p.sy>=0 && p.sx<this.width && p.sy<this.height);

      // Ground shadow
      ctx.save();
      const shadowC = this.project([0, 0, -0.36]);
      const grad = ctx.createRadialGradient(shadowC.sx, shadowC.sy, 10, shadowC.sx, shadowC.sy, 185 * this.zoom);
      grad.addColorStop(0, 'rgba(15, 23, 42, 0.08)');
      grad.addColorStop(1, 'rgba(15, 23, 42, 0)');
      ctx.fillStyle = grad;
      ctx.beginPath();
      ctx.ellipse(shadowC.sx, shadowC.sy, 200 * this.zoom, 78 * this.zoom, 0, 0, Math.PI * 2);
      ctx.fill();
      ctx.restore();

      const drawFace = item => {
        const [r, g, b] = hexToRgb(item.color);
        const rr = Math.min(255, Math.round(r * item.intensity));
        const gg = Math.min(255, Math.round(g * item.intensity));
        const bb = Math.min(255, Math.round(b * item.intensity));

        ctx.beginPath();
        ctx.moveTo(item.proj[0].sx, item.proj[0].sy);
        for (let i = 1; i < item.proj.length; i++) ctx.lineTo(item.proj[i].sx, item.proj[i].sy);
        ctx.closePath();

        if (!this.wireframe) {
          ctx.fillStyle = this.xray ? `rgba(${rr},${gg},${bb},0.26)` : `rgb(${rr},${gg},${bb})`;
          ctx.fill();
        }
        ctx.strokeStyle = this.wireframe
          ? 'rgba(30, 58, 95, 0.50)'
          : (this.xray ? 'rgba(71, 85, 105, 0.25)' : 'rgba(51, 65, 85, 0.16)');
        ctx.lineWidth = this.wireframe ? 0.85 : 0.45;
        ctx.stroke();
      };

      let hits;
      if(this.mesh.indexed) {
        if(!this.meshRenderer) this.meshRenderer=new global.MeshRenderer();
        hits=this.meshRenderer.draw(this,checkDepth?inFrame:[]);
      } else {
        if(!cached) {
          faceItems.sort((a,b)=>a.depth-b.depth);
          this.faceCache={key:viewKey,items:faceItems};
        }
        for(const face of faceItems) drawFace(face);
      }
      this.visibleProjectedPoints=inFrame.filter((p,i)=>{
        if(!checkDepth || this.focusId===p.id || this.builderPointIds.has(p.id)) return true;
        if(hits) return !!hits[i*4];
        return !faceItems.some(f=>f.depth>p.depth+0.035 && p.sx>=f.minX && p.sx<=f.maxX &&
          p.sy>=f.minY && p.sy<=f.maxY && this._pointInPoly(p.sx,p.sy,f.proj));
      });

      // Functional Dimension 3D dashed connector lines
      if (this.funcLinks && this.funcLinks.length > 0) {
        ctx.save();
        for (const lk of this.funcLinks) {
          const a = this.project(lk.p1), b = this.project(lk.p2);
          ctx.beginPath(); ctx.setLineDash([6, 4]); ctx.strokeStyle = lk.color || '#0284c7'; ctx.lineWidth = 2.4;
          ctx.moveTo(a.sx, a.sy); ctx.lineTo(b.sx, b.sy); ctx.stroke(); ctx.setLineDash([]);
          const mx = (a.sx + b.sx) / 2, my = (a.sy + b.sy) / 2;
          ctx.fillStyle = lk.color || '#0284c7';
          ctx.beginPath(); ctx.roundRect(mx - 48, my - 11, 96, 22, 11); ctx.fill();
          ctx.fillStyle = '#ffffff'; ctx.font = '600 10px -apple-system, sans-serif';
          ctx.textAlign = 'center'; ctx.textBaseline = 'middle';
          ctx.fillText(lk.label, mx, my);
        }
        ctx.restore();
      }

      // Co-Variation Root-Cause Correlation 3D Links (#1 Insight)
      if (this.correlationLinks && this.correlationLinks.length > 0) {
        ctx.save();
        for (const lk of this.correlationLinks) {
          const a = this.project(lk.p1), b = this.project(lk.p2);
          const col = lk.r >= 0 ? '#9333ea' : '#0891b2';
          ctx.beginPath(); ctx.setLineDash([4, 3]); ctx.strokeStyle = col; ctx.lineWidth = 2.2;
          ctx.moveTo(a.sx, a.sy); ctx.lineTo(b.sx, b.sy); ctx.stroke(); ctx.setLineDash([]);
          const mx = (a.sx + b.sx) / 2, my = (a.sy + b.sy) / 2;
          ctx.fillStyle = col;
          ctx.beginPath(); ctx.roundRect(mx - 28, my - 9, 56, 18, 9); ctx.fill();
          ctx.fillStyle = '#ffffff'; ctx.font = '700 9.5px ui-monospace, monospace';
          ctx.textAlign = 'center'; ctx.textBaseline = 'middle';
          ctx.fillText(`r=${lk.r >= 0 ? '+' : ''}${lk.r.toFixed(2)}`, mx, my);
        }
        ctx.restore();
      }

      // Draw 3D spheres in Penetrating/Wireframe mode, plus 3D Deviation Vector Arrows & Hover label
      if (this.showPoints && this.visibleProjectedPoints.length > 0) {
        const sortedPts = [...this.visibleProjectedPoints].sort((a, b) => a.depth - b.depth);
        for (const p of sortedPts) this._drawPointSphere(ctx,p);
        const focus=this.focusId && sortedPts.find(p=>p.id===this.focusId);
        if(focus) {
          ctx.save();
          ctx.strokeStyle='#0369a1'; ctx.lineWidth=2.5;
          ctx.beginPath(); ctx.arc(focus.sx,focus.sy,focus.screenR+9,0,Math.PI*2); ctx.stroke();
          ctx.font='bold 12px monospace'; ctx.textAlign='center'; ctx.textBaseline='middle';
          const width=ctx.measureText(focus.code).width+14,y=focus.sy-focus.screenR-24;
          ctx.fillStyle='#075985'; ctx.fillRect(focus.sx-width/2,y-10,width,20);
          ctx.fillStyle='white'; ctx.fillText(focus.code,focus.sx,y);
          ctx.restore();
        }
        if (this.showVectors) for (const p of sortedPts) this._drawPointVector(ctx, p);

        // Hover tooltip on canvas sphere
        if (this.hoveredPointId && !this.pinnedCardIds.has(this.hoveredPointId)) {
          const hp = sortedPts.find(x => x.id === this.hoveredPointId);
          if (hp) {
            const label = hp.latestDev == null ? `${hp.code} (未测)` : `${hp.code} (${hp.latestDev >= 0 ? '+' : ''}${hp.latestDev.toFixed(3)} mm)`;
            ctx.font = '600 11px ui-monospace, monospace';
            const tw = ctx.measureText(label).width + 14;
            const lx = Math.min(this.width - tw - 8, hp.sx + (hp.screenR || 6) + 8);
            const ly = Math.max(8, hp.sy - 14);
            ctx.fillStyle = 'rgba(15, 23, 42, 0.92)';
            ctx.beginPath(); ctx.roundRect(lx, ly, tw, 24, 5); ctx.fill();
            ctx.fillStyle = '#f8fafc'; ctx.textAlign = 'left'; ctx.textBaseline = 'middle';
            ctx.fillText(label, lx + 7, ly + 12);
          }
        }
      }

      // Marquee selection box overlay
      if (this.marquee) {
        const x = Math.min(this.marquee.x1, this.marquee.x2);
        const y = Math.min(this.marquee.y1, this.marquee.y2);
        const w = Math.abs(this.marquee.x2 - this.marquee.x1);
        const h = Math.abs(this.marquee.y2 - this.marquee.y1);
        ctx.save();
        ctx.fillStyle = 'rgba(2, 132, 199, 0.14)';
        ctx.strokeStyle = '#0284c7';
        ctx.lineWidth = 1.5;
        ctx.setLineDash([5, 3]);
        ctx.fillRect(x, y, w, h);
        ctx.strokeRect(x, y, w, h);
        ctx.restore();
      }

      this._renderTriad();
      if (this.cb.onAfterRender) this.cb.onAfterRender();
    }

    _renderTriad() {
      if (!this.triadCtx) return;
      const ctx = this.triadCtx;
      const w = this.triadCanvas.width, h = this.triadCanvas.height;
      ctx.clearRect(0, 0, w, h);
      const cx = w / 2, cy = h / 2, len = 26;
      const cyaw = Math.cos(this.yaw), syaw = Math.sin(this.yaw);
      const cp = Math.cos(this.pitch), sp = Math.sin(this.pitch);
      const axes = [
        { name: 'X', vec: [1, 0, 0], color: '#ef4444' },
        { name: 'Y', vec: [0, 1, 0], color: '#16a34a' },
        { name: 'Z', vec: [0, 0, 1], color: '#2563eb' }
      ].map(ax => {
        const [x, y, z] = ax.vec;
        if (this.planMode) return Object.assign({}, ax, {sx:cx+x*len, sy:cy-y*len, depth:z});
        const x1 = x * cyaw - y * syaw, y1 = x * syaw + y * cyaw;
        return Object.assign({}, ax, { sx: cx + x1 * len, sy: cy - (z * cp - y1 * sp) * len, depth: y1 * cp + z * sp });
      }).sort((a, b) => a.depth - b.depth);
      this.axes=axes;
      for (const a of axes) {
        ctx.beginPath(); ctx.moveTo(cx, cy); ctx.lineTo(a.sx, a.sy); ctx.strokeStyle = a.color; ctx.lineWidth = 2; ctx.stroke();
        ctx.fillStyle = a.color; ctx.font = '700 10px ui-monospace, monospace'; ctx.textAlign = 'center'; ctx.textBaseline = 'middle';
        ctx.fillText(a.name, a.sx + (a.sx - cx) * 0.34, a.sy + (a.sy - cy) * 0.34);
      }
      ctx.beginPath(); ctx.arc(cx, cy, 3, 0, Math.PI * 2); ctx.fillStyle = '#334155'; ctx.fill();
    }
  }

  global.VDQS_3D = { CADViewport };
})(window);
