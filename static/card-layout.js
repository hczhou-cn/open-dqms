// Automatic slots reserve the toolbar and centre. Manual placement uses the entire canvas.
(function(global) {
  'use strict';
  const width=252,gap=10,top=48,rowGap=6,small=92,minSmall=74,large=218;
  const metrics=['USL','Area','LSL','Mean','Range','CP','PP','CPK','PPK','Last 1','6σ','Pass%'];
  const fields=metrics.concat('trend','meta');
  const defaults=['PP','CPK','PPK','Last 1','trend'];

  function readFields(stored) {
    let selection;
    try { selection=JSON.parse(stored); } catch { return defaults.slice(); }
    const valid=fields.filter(key=>Array.isArray(selection) && selection.includes(key));
    return valid.length?valid:defaults.slice();
  }
  function metricRows(selection=metrics) {
    const keys=metrics.filter(key=>selection.includes(key));
    const rows=[];
    for(let i=0;i<keys.length;i+=2) rows.push(keys.slice(i,i+2));
    return rows;
  }
  function isCompact(meta,height) {
    if(typeof meta.compact==='boolean') return meta.compact;
    // Snapshots saved before the manual toggle may have opened the details table.
    return height<large && !meta.showDetail;
  }

  function normalizeLimit(limit) {
    const n=Number(limit);
    return Number.isInteger(n) && n>=1 && n<=12 ? n : 8;
  }

  function layout(w,h,limit,drawer=false,count=limit,expanded=0) {
    const reqLimit=normalizeLimit(limit);
    const right=Math.max(width+2*gap,w-(drawer?392:0));
    const cols=right>=2*width+160?2:1;
    const bottomReserve=cols>=2?14:46;
    const available=Math.max(minSmall,h-top-bottomReserve);
    const rowsFor=size=>Math.floor((available+rowGap)/(size+rowGap));
    let smallHeight=small;
    if(cols*rowsFor(small)<reqLimit) {
      const targetRows=Math.ceil(reqLimit/cols);
      const fitted=Math.floor((available-(targetRows-1)*rowGap)/targetRows);
      smallHeight=Math.max(minSmall,Math.min(small,fitted));
    }
    const capacity=Math.max(1,Math.min(cols*rowsFor(smallHeight),reqLimit));
    const visible=Number.isFinite(count)?Math.min(count,capacity):capacity;
    const height=visible<=cols*rowsFor(large)?large:smallHeight;
    const columns=Array.from({length:cols},()=>({used:0,sizes:[]}));
    // Place the requested large cards first, then balance the remaining slots.
    for(let i=0;i<visible;i++) {
      const size=i<expanded?large:height;
      const col=columns.reduce((a,b)=>a.used<=b.used?a:b);
      if(col.used+size>available && visible>1) break;
      col.sizes.push(size);
      col.used+=size+rowGap;
    }
    // Leave a choice of left or right for a single card or an odd final row.
    if(cols===2 && visible%2 && (height===large || !expanded)) {
      columns[1].sizes.push(height);
      columns[1].used+=height+rowGap;
    }
    const slots=[];
    columns.forEach(({used,sizes},index)=>{
      const x=index?right-width-gap:gap;
      const extra=sizes.length>1?Math.max(0,(available-used+rowGap)/(sizes.length-1)):0;
      let y=Math.min(top,Math.max(0,h-(sizes[0] || smallHeight)));
      for(const size of sizes) {
        slots.push({x,y:Math.round(y),height:size});
        y+=size+rowGap+extra;
      }
    });
    return {width,height,small:smallHeight,capacity,slots,right,bottom:top+available,top};
  }

  function paginate(entries,w,h,limit,drawer=false) {
    const pages=[];
    const capacity=layout(w,h,limit,drawer,0).capacity;
    let start=0;
    do {
      const group=entries.slice(start,start+capacity);
      let box;
      // A manual expansion can require extra space. Keep the original point order.
      while(true) {
        const expanded=group.filter(([,m])=>!isCompact(m,small)).length;
        box=layout(w,h,limit,drawer,group.length,expanded);
        if(box.slots.length>=group.length || group.length<=1) break;
        group.pop();
      }
      pages.push({entries:group,box});
      start+=group.length;
    } while(start<entries.length);
    return pages;
  }

  // A null coordinate anchors the trailing edge when a trend loads or the layer resizes.
  function restore(meta,layer,card) {
    const right=Math.max(0,layer.width-card.width);
    const bottom=Math.max(0,layer.height-card.height);
    meta.x=Math.max(0,Math.min(right,meta.manual.x ?? right));
    meta.y=Math.max(0,Math.min(bottom,meta.manual.y ?? bottom));
  }
  function drag(meta,x,y,layer,card) {
    meta.manual={
      x:x>0 && x>=layer.width-card.width ? null : Math.max(0,x),
      y:y>0 && y>=layer.height-card.height ? null : Math.max(0,y)
    };
    restore(meta,layer,card);
  }
  function arrange(entries) {
    for(const [,meta] of entries) {
      delete meta.manual;
      delete meta.z;
    }
  }
  // Geometry shared by the SVG renderer and the assignment cost.
  function leader(p,m) {
    if(!p || ![p.sx,p.sy,m.x,m.y].every(Number.isFinite)) return null;
    return {sx:p.sx,sy:p.sy,
      ex:Math.max(m.x,Math.min(p.sx,m.x+(m.width || width))),
      ey:Math.max(m.y,Math.min(p.sy,m.y+(m.height || large)))};
  }
  function side(line,x,y) {
    return (line.ex-line.sx)*(y-line.sy)-(line.ey-line.sy)*(x-line.sx);
  }
  function crosses(a,b) {
    return side(a,b.sx,b.sy)*side(a,b.ex,b.ey)<0 &&
           side(b,a.sx,a.sy)*side(b,a.ex,a.ey)<0;
  }
  function cost(cards) {
    const lines=cards.map(({p,m})=>leader(p,m)).filter(Boolean);
    let count=0,length=0;
    for(let i=0;i<lines.length;i++) {
      const a=lines[i];
      length+=Math.hypot(a.ex-a.sx,a.ey-a.sy);
      for(let j=0;j<i;j++) if(crosses(a,lines[j])) count++;
    }
    return {count,length};
  }
  function swap(a,b) {
    [a.x,b.x]=[b.x,a.x];
    [a.y,b.y]=[b.y,a.y];
  }
  function untangle(entries,anchor) {
    const cards=entries.map(([id,m])=>({p:anchor(id),m})).filter(c=>c.p);
    const movable=cards.filter(c=>!c.m.manual).map(c=>c.m);
    let best=cost(cards), changed=false;
    // Trade identical footprints only. A strict decrease keeps stable layouts still.
    for(let pass=0;pass<cards.length && best.count;pass++) {
      let pair=null;
      const previous=best.count;
      for(let i=0;i<movable.length;i++) for(let j=0;j<i;j++) {
        const a=movable[i], b=movable[j];
        if(a.height!==b.height || a.width!==b.width) continue;
        swap(a,b);
        const trial=cost(cards);
        swap(a,b);
        if(trial.count<best.count || (pair && trial.count===best.count && trial.length<best.length)) {
          pair=[a,b];
          best=trial;
        }
      }
      if(!pair || best.count>=previous) break;
      swap(pair[0],pair[1]);
      changed=true;
    }
    return changed;
  }
  function place(entries,box,anchor,reset) {
    const manual=entries.filter(([,m])=>m.manual).map(([,m])=>m);
    const slots=box.slots.slice();
    const smallH=box.small || small;
    const pending=entries.filter(([,m])=>!m.manual).map(([id,m])=>({
      m,p:anchor(id),size:isCompact(m,box.height)?smallH:large
    }));
    pending.sort((a,b)=>b.size-a.size || (a.p?.sy||0)-(b.p?.sy||0));
    for(const {m,p,size} of pending) {
      const score=s=>{
        if(!reset && s.x===m.x && s.y===m.y) return -1;
        return Math.hypot(s.x+width/2-(p?.sx??box.right/2),s.y+size/2-(p?.sy??top));
      };
      const candidates=slots.filter(s=>s.height>=size).sort((a,b)=>score(a)-score(b));
      // Prefer an unobstructed slot, but never undo an intentional overlap.
      const next=candidates.find(s=>manual.every(c=>Math.abs(s.x-c.x)>=width+5 ||
        s.y+size+5<=c.y || c.y+(c.height || box.height)+5<=s.y)) || candidates[0];
      m.x=next.x;
      m.y=next.y;
      slots.splice(slots.indexOf(next),1);
    }
    untangle(entries,anchor);
  }
  global.CardLayout={small,large,layout,paginate,place,leader,untangle,crosses,drag,restore,arrange,fields,defaults,readFields,metricRows,isCompact};
})(globalThis);
