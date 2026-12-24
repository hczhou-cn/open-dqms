// Run with node tests/test_viewport.cjs. No DOM, browser or package dependencies.
'use strict';
const assert = require('node:assert/strict');
require('../static/card-layout.js');
global.window = global;
require('../static/engine3d.js');
require('../static/engineering.js');
require('../static/charts.js');

for (const chartHeight of [34,68]) {
  for (const trend of [[],[{val:0.1},{val:0.2}]]) {
    const svg=VDQS_CHARTS.renderMiniTrendSVG(trend,1,-1,{chartHeight});
    assert.ok(svg.includes(`viewBox="0 0 236 ${chartHeight}"`));
  }
}

// Compact cards follow available space until the individual card is switched.
assert.equal(CardLayout.isCompact({},217),true);
assert.equal(CardLayout.isCompact({},218),false);
assert.equal(CardLayout.isCompact({},149),true);
assert.equal(CardLayout.isCompact({compact:false},96),false);
assert.equal(CardLayout.isCompact({compact:true},248),true);
assert.equal(CardLayout.isCompact({showDetail:true},96),false);
const defaults=['PP','CPK','PPK','Last 1','trend'];
for (const stored of [null,'{','[]','{}','["obsolete"]']) {
  assert.deepEqual(CardLayout.readFields(stored),defaults);
}
assert.deepEqual(CardLayout.readFields('["Last 1","Area","Area","unknown"]'),['Area','Last 1']);
assert.deepEqual(CardLayout.readFields('["trend"]'),['trend']);
assert.deepEqual(CardLayout.metricRows(['USL','Mean','Last 1','trend']),[['USL','Mean'],['Last 1']]);
assert.equal(CardLayout.metricRows(['trend']).length,0);
assert.equal(CardLayout.metricRows().length,6);

for (const w of [360, 640, 738, 998, 1500]) {
  for (const h of [350, 640, 872, 1310, 1920]) {
    for (const limit of [4, 6, 8, 12]) {
      const box = CardLayout.layout(w, h, limit);
      const entries = Array.from({ length: box.capacity }, (_, i) => [i, { x: 11, y: 62 }]);
      CardLayout.place(entries, box, () => ({ sx: w / 2, sy: h / 2 }), false);
      assert.ok(box.capacity > 0 && box.capacity <= limit);
      for (const [id, a] of entries) {
        assert.ok(a.x >= 0 && a.x + box.width <= w && a.y >= 0 && a.y + box.height <= h);
        for (const [other, b] of entries) {
          if (other === id) continue;
          assert.ok(Math.abs(a.x - b.x) >= box.width || Math.abs(a.y - b.y) >= box.height);
        }
      }
    }
  }
}

// A normal desktop and a tall single-column canvas should fit 1..12 limits accurately.
for (const [w,h] of [[738,632],[898,686],[898,812],[998,872],[578,992],[1378,992]]) {
  for (const limit of [1,2,3,4,5,6,7,8,9,10,11,12]) {
    if (w < 664 && limit > 8) continue;
    const page=CardLayout.layout(w,h,limit);
    assert.equal(page.capacity,limit,`${w}x${h} should fit ${limit}`);
    assert.ok(page.height===218 || (page.height>=74 && page.height<=92));
    const few=CardLayout.layout(w,h,limit,false,1);
    assert.equal(few.capacity,limit);
    assert.equal(few.height,218);
  }
}
assert.equal(CardLayout.layout(898,686,12).capacity,12);
assert.equal(CardLayout.layout(898,812,12).capacity,12);
const single=[['A',{}]];
CardLayout.place(single,CardLayout.layout(898,812,8,false,1),()=>({sx:870,sy:60}),true);
assert.ok(single[0][1].x>449);
const narrow=CardLayout.layout(898,812,8,true);
assert.ok(narrow.capacity<8 && narrow.capacity>0);
assert.ok(narrow.slots.every(s=>s.x+narrow.width<=898-392));

// Eliminate the intermediate height even on canvases that previously compressed the table.
for(const h of [632,712,812,872,992,1090,1210]) {
  const box=CardLayout.layout(898,h,8);
  assert.equal(box.height,h<952?92:218);
}
for (const w of [578,738,998]) {
  for (const h of [350,632,812,992]) {
    for (let n=0;n<=8;n++) {
      const entries=Array.from({length:17},(_,i)=>[i,i<n?{compact:false}:{}]);
      const pages=CardLayout.paginate(entries,w,h,8,false);
      assert.deepEqual(pages.flatMap(p=>p.entries.map(([id])=>id)),entries.map(([id])=>id));
      for (const {box,entries:items} of pages) {
        assert.ok(items.length>0 && items.length<=8);
        CardLayout.place(items,box,()=>null,true);
        const rects=items.map(([,m])=>({x:m.x,y:m.y,height:CardLayout.isCompact(m,box.height)?(box.small||92):218}));
        for(const a of rects) {
          assert.ok(a.y>=0 && a.y+a.height<=h);
          for(const b of rects) if(a!==b && a.x===b.x) assert.ok(a.y+a.height<=b.y || b.y+b.height<=a.y);
        }
      }
    }
  }
}
assert.equal(CardLayout.paginate(Array.from({length:8},(_,i)=>[i,i?{}:{compact:false}]),738,632,8)[0].entries.length,8);

// Manual placement uses the full layer and the measured card, even over another card.
const bounds = { width: 998, height: 872 };
const card = { width: 252, height: 218 };
const moved = {};
CardLayout.drag(moved, -50, -60, bounds, card);
assert.deepEqual([moved.x, moved.y], [0, 0]);
CardLayout.drag(moved, 1400, 1000, bounds, card);
assert.deepEqual([moved.x, moved.y], [746, 654]);
CardLayout.restore(moved, { width: 740, height: 580 }, { width: 252, height: 242 });
assert.deepEqual([moved.x, moved.y], [488, 338]);
CardLayout.restore(moved, bounds, card);
assert.deepEqual([moved.x, moved.y], [746, 654]);
const overlap = {};
CardLayout.drag(overlap, 746, 654, bounds, card);
const pins = [['a', moved], ['b', overlap], ['c', {}], ['d', {}]];
const layout = CardLayout.layout(bounds.width, bounds.height, 8);
for (const reset of [false, true]) {
  CardLayout.place(pins, layout, () => null, reset);
  assert.deepEqual([moved.x, moved.y, overlap.x, overlap.y], [746, 654, 746, 654]);
  assert.notDeepEqual(pins[2][1], pins[3][1]);
}
// Explicit arrangement releases manual coordinates and restores reserved margins.
CardLayout.arrange(pins);
CardLayout.place(pins, layout, () => null, true);
assert.equal(new Set(pins.map(([, m]) => m.x + ',' + m.y)).size, pins.length);
for (const [, m] of pins) {
  assert.ok(!m.manual && m.x >= 10 && m.y >= layout.top && m.y + layout.height <= layout.bottom);
}

const v = Object.create(VDQS_3D.CADViewport.prototype);
const pos = [0.8, -0.6, 0.2];
Object.assign(v, { width: 980, height: 720, mesh: { faces: [{ pts: [pos, [0, 0, 0]] }] },
  points: [{ id: 'A', pos3d: pos }], render() {} });
v.fitAll();
assert.equal(v.focusOnPoint('X'), false);
assert.equal(v.focusOnPoint('A'), true);
const centered = () => {
  const p = v.project(pos);
  assert.ok(Math.hypot(p.sx - v.width / 2, p.sy - v.height / 2) < 1e-6);
};
centered();
v.orbit(80, -30);
centered();
v.zoomAt(490, 360, 1.6);
centered();
for (const [i, pair] of [['front', 'back'], ['left', 'right'], ['top', 'bottom']].entries()) {
  const basis = [0, 0, 0];
  basis[i] = 1;
  for (const [sign, view] of pair.entries()) {
    v.setStandardView(view);
    assert.equal(v.project(basis).persp, 1);
    assert.equal(v.project(basis).depth, sign ? -1 : 1);
  }
}
// Opening cards or filtering the scene must never select points for deviation arrows.
const arrows=Object.create(VDQS_3D.CADViewport.prototype);
Object.assign(arrows,{
  showVectors:true, vectorScale:0.3, boxSelectedIds:new Set(), pinnedCardIds:new Set(['card']),
  visibleProjectedPoints:[], project:([x,y,z])=>({sx:x*100,sy:y*100}), render(){}
});
function arrow(id,latestDev,axis='X',vector3d) {
  const lines=[];
  const ctx={save(){},restore(){},beginPath(){},closePath(){},moveTo(){},stroke(){},fill(){},
    lineTo(x,y){lines.push([x,y]);}};
  arrows._drawPointVector(ctx,{id,axis,latestDev,vector3d,sx:0,sy:0,screenR:4,pos3d:[0,0,0]});
  return lines[0];
}
for(const visible of [8,500]) {
  arrows.visibleProjectedPoints.length=visible;
  assert.equal(arrow('other',1),undefined);
  assert.equal(arrow('card',0.6),undefined);
}
arrows.setShowVectors(false);
arrows.setPointSelection(new Set(['selected','second']));
assert.equal(arrow('selected',1),undefined);
arrows.setShowVectors(true);
assert.deepEqual(arrow('selected',1),[30,0]);
assert.deepEqual(arrow('second',-1,'Y'),[0,-30]);
assert.ok(arrow('selected',-0.002)[0]<0);
assert.equal(arrow('other',2),undefined);
assert.equal(arrow('card',0.6),undefined);
for (const val of [null,undefined,NaN,Infinity,0]) assert.equal(arrow('selected',val),undefined);
assert.equal(arrow('selected',1,'Z'),undefined);
assert.deepEqual(arrow('selected',1,'Gap',[.6,.8,0]),[18,24]);
assert.deepEqual(arrow('selected',-1,'X',[.6,.8,0]),[-18,-24]);
assert.equal(arrow('other',1,'X',[.6,.8,0]),undefined);
assert.equal(arrow('selected',1,'Flush'),undefined);
assert.equal(arrow('selected',1,'X',[0,NaN,1]),undefined);
arrows.setPointSelection(new Set(['card']));
assert.equal(arrow('selected',1),undefined);
assert.ok(arrow('card',0.6));
arrows.setPointSelection(new Set());
assert.equal(arrows.showVectors,false);
arrows.setShowVectors(true);
assert.equal(arrows.showVectors,false);
arrows.setCameraState({showVectors:true});
assert.equal(arrows.showVectors,false);
console.log('Selection-only deviation vectors, pinned cards, clearing, tiny and missing values passed');
console.log('100 layout combinations, manual edges, overlap, reset, focus, pivot, zoom and six projections passed');

// Engineering registration preview and automatic leader reassignment.
assert.deepEqual(Engineering.rotate([1,2,3],[90,90,90]).map(Math.round),[3,2,-1]);
assert.equal(Engineering.label({normal_explicit:0,axis:'Y'}),'Y 轴');
assert.equal(Engineering.label({normal_explicit:1,axis:'X',vec_i:0,vec_j:0,vec_k:1}),'0, 0, 1');
const anchors={a:{sx:500,sy:95},b:{sx:500,sy:375}};
const anchor=id=>anchors[id];
const crossed=()=>[['a',{x:10,y:320,width:252,height:92}],['b',{x:10,y:58,width:252,height:92}]];
function intersects(entries) {
  const [a,b]=entries.map(([id,m])=>CardLayout.leader(anchor(id),m));
  return CardLayout.crosses(a,b);
}
const tangled=crossed();
assert.equal(intersects(tangled),true);
assert.ok(CardLayout.untangle(tangled,anchor));
assert.equal(intersects(tangled),false);
assert.equal(CardLayout.untangle(tangled,anchor),false);
for(const change of [{manual:{x:10,y:320}},{height:218}]) {
  const frozen=crossed();
  Object.assign(frozen[0][1],change);
  const saved=JSON.stringify(frozen);
  assert.equal(CardLayout.untangle(frozen,anchor),false);
  assert.equal(JSON.stringify(frozen),saved);
}
assert.equal(CardLayout.untangle(crossed(),()=>null),false);
const testBox={height:92,slots:[{x:10,y:58,height:92},{x:10,y:320,height:92}]};
const retained=crossed();
CardLayout.place(retained,testBox,anchor,false);
assert.equal(intersects(retained),false);
console.log('IJK direction, compound rotation, crossing reduction, manual and mixed-size stability passed');
