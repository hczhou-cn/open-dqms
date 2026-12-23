/* Geometry is already transformed to project axes in mm, then normalized on the server. */
(function(global) {
  'use strict';
  let cached;
  async function load(api, scene) {
    if (scene.geometry_source !== 'GLB') return null;
    const key=scene.active_model.id;
    if (cached?.key===key) return cached.mesh;
    const root=encodeURIComponent(scene.object.id);
    const data=await api(`/api/v1/objects/${root}/models/${encodeURIComponent(key)}/geometry`);
    const bounds=Array.from({length:3},()=>[Infinity,-Infinity]);
    const parts=data.parts.map(p=>{
      const positions=new Float32Array(p.vertices.length*3);
      for(let i=0;i<p.vertices.length;i++) positions.set(p.vertices[i],3*i);
      for(let i=0;i<positions.length;i++) {
        const pair=bounds[i%3];
        pair[0]=Math.min(pair[0],positions[i]); pair[1]=Math.max(pair[1],positions[i]);
      }
      return {id:p.id,name:p.name,visible:true,positions,indices:Uint32Array.from(p.indices)};
    });
    const mesh={parts,bounds,indexed:true,faces:[]};
    cached={key,mesh};
    return mesh;
  }

  function stamp(ctx,w,h,text) {
    ctx.save();
    ctx.fillStyle='rgba(7,59,82,.14)';
    ctx.font='600 12px Arial';
    const step=Math.max(270,ctx.measureText(text).width+30);
    for(let y=70;y<h+125;y+=146) {
      for(let x=-18;x<w;x+=step) {
        ctx.save();
        ctx.translate(x,y);
        ctx.rotate(-Math.PI/8);
        ctx.fillText(text,0,0);
        ctx.restore();
      }
    }
    ctx.restore();
  }

  function watermark(user) {
    const tile=document.createElement('canvas');
    tile.width=344;
    tile.height=146;
    const now=new Date();
    const label=[user.username,user.emp_no,now.toLocaleString('sv-SE').slice(0,16)].join('  ');
    const ctx=tile.getContext('2d');
    ctx.translate(10,126);
    ctx.rotate(-Math.PI/9);
    ctx.fillStyle='#073b52';
    ctx.font='600 12px Arial';
    ctx.fillText(label,0,0,330);
    const url='url('+tile.toDataURL()+')';
    document.querySelectorAll('.watermark-layer').forEach(el=>el.style.backgroundImage=url);
  }

  function snapshot(viewport,scene,receipt,mode,pageInfo='') {
    const source=viewport.canvas;
    const w=viewport.width,h=viewport.height;
    const canvas=document.createElement('canvas');
    canvas.width=Math.round(w*2);
    canvas.height=Math.round((h+68)*2);
    const c=canvas.getContext('2d');
    c.scale(2,2);
    c.fillStyle='#f4f8fc';
    c.fillRect(0,0,w,h+68);
    c.drawImage(source,0,0,w,h);
    c.strokeStyle='#c33b34';
    c.lineWidth=1.2;
    for (const line of document.querySelectorAll('#leaderSvg line')) {
      c.save();
      if(line.hasAttribute('stroke-dasharray')) { c.setLineDash([5,4]); c.globalAlpha=0.5; }
      c.beginPath();
      c.moveTo(line.x1.baseVal.value,line.y1.baseVal.value);
      c.lineTo(line.x2.baseVal.value,line.y2.baseVal.value);
      c.stroke();
      c.restore();
    }
    const items = new Map(scene.points.concat(scene.functional_dims).map(item=>[item.id,item]));
    const boxes=Array.from(document.querySelectorAll('#calloutLayer .callout-card'));
    boxes.sort((a,b)=>Number(a.style.zIndex)-Number(b.style.zIndex));
    for(const card of boxes) {
      const x=Math.max(0,Math.min(w-252,card.offsetLeft));
      const height=Math.min(214,card.offsetHeight);
      const y=Math.max(0,Math.min(h-height,card.offsetTop));
      // Match each card's selected fields, including compact cards without a chart.
      const rows=card.querySelectorAll('tr');
      const withTrend=!!card.querySelector('.callout-chart');
      const compact=card.classList.contains('is-compact');
      const info=card.querySelector('.callout-meta-line');
      const showMeta=!!info;
      const header=compact?18:23;
      const start=y+header+(showMeta?14:0);
      const reserved=withTrend?18:4;
      const rowStep=Math.min(compact?14:16,Math.floor((height-(start-y)-reserved)/Math.max(1,rows.length)));
      const rowTop=start+rowStep;
      const graphTop=start+rows.length*rowStep+(compact?5:20);
      const graphBottom=y+height-(compact?5:10);
      c.fillStyle='#fff'; c.fillRect(x,y,252,height);
      c.strokeStyle='#91a4b5'; c.strokeRect(x,y,252,height);
      c.fillStyle='#073b52'; c.fillRect(x,y,252,header);
      c.fillStyle='#fff'; c.font='bold 12px sans-serif';
      c.fillText(card.querySelector('.callout-title').textContent,x+6,y+header-5,240);
      if(showMeta) {
        c.fillStyle='#475569'; c.font='10px sans-serif';
        c.fillText(info.textContent,x+6,start-2,240);
      }
      rows.forEach((row,i)=>{
        Array.from(row.cells).forEach((cell,j)=>{
          const size=Math.min(11,rowStep-1);
          c.font=j%2?`bold ${size}px monospace`:`${size}px sans-serif`;
          c.fillStyle=getComputedStyle(cell).color==='rgb(220, 38, 38)'?'#dc2626':'#163a55';
          c.fillText(cell.textContent,x+6+[0,52,122,174][j],rowTop+i*rowStep,j%2?64:50);
        });
      });
      if(!withTrend) continue;
      const item=items.get(card.dataset.itemId);
      const trend=item?.recent_trend?.filter(r=>!r.is_outlier && Number.isFinite(r.val)) || [];
      if (!trend.length) {
        c.fillStyle='#64748b';
        c.fillText(item?.recent_trend?'无有效样本':'趋势未加载',x+8,(graphTop+graphBottom)/2+3);
        continue;
      }
      let lo=Math.min(0,item.low_tol), hi=Math.max(0,item.upp_tol);
      for (const r of trend) { lo=Math.min(lo,r.val); hi=Math.max(hi,r.val); }
      const sx=i=>x+8+236*i/Math.max(1,trend.length-1);
      const sy=v=>graphBottom-(graphBottom-graphTop)*(v-lo)/(hi-lo || 1);
      c.lineWidth=.8;
      c.setLineDash([3,2]);
      for (const v of [0,item.low_tol,item.upp_tol]) {
        if ((v===item.low_tol && item.tol_type==='UNILATERAL_UPPER') ||
            (v===item.upp_tol && item.tol_type==='UNILATERAL_LOWER')) continue;
        c.strokeStyle=v===0?'#94a3b8':'#dc2626';
        c.beginPath();c.moveTo(x+8,sy(v));c.lineTo(x+244,sy(v));c.stroke();
      }
      c.setLineDash([]);
      c.beginPath();
      trend.forEach((r,i)=>c.lineTo(sx(i),sy(r.val)));
      c.strokeStyle='#0369a1';
      c.stroke();
      trend.forEach((r,i)=>{
        c.fillStyle=r.is_oot?'#dc2626':'#0369a1';
        c.beginPath();c.arc(sx(i),sy(r.val),r.vin===scene.active_vin?3:1.5,0,Math.PI*2);c.fill();
      });
    }
    stamp(c,w,h,receipt.stamp);
    c.fillStyle='#073b52'; c.fillRect(0,h,w,68);
    c.fillStyle='white'; c.font='bold 12px sans-serif';
    const geometry=(scene.geometry_source==='NONE' || !scene.active_model)?'未绑定数模':(scene.geometry_source==='GLB'?'GLB':'演示网格');
    c.fillText(`${scene.object.name} ｜ ${mode==='2d'?'XY 正投影':'三维视图'} ｜ ${geometry} ${scene.active_model?.version||''} ｜ VIN ${scene.active_vin||'未测'}`,12,h+18,w-24);
    c.font='11px sans-serif';
    const scope=new URLSearchParams(scene.detailQuery);
    c.fillText(`${scene.vins.length} 台 · ${scope.get('shift')==='ALL'?'全班次':scope.get('shift')}${scope.get('device_code')?' · '+scope.get('device_code'):''}${scope.get('remeasure_seq')?' · 测量版本 '+scope.get('remeasure_seq'):''} · 按当前公差重算 · 数据版本 ${scene.revision} · 本页标注 ${boxes.length} 张 ${pageInfo}`,12,h+37,w-24);
    c.fillText(receipt.stamp+'   '+receipt.audit_no,12,h+56,w-24);
    return canvas.toDataURL('image/png');
  }
  global.SceneAssets={load,snapshot,watermark};
})(window);

