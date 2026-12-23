// Batch rankings use the same VIN boundary for every point. Detail is fetched on demand.
(function(global) {
  'use strict';
  const num=(x,d=3)=>Number.isFinite(x)?x.toFixed(d):'—';
  const sign=(x,d=3)=>Number.isFinite(x)?(x>0?'+':'')+num(x,d):'—';
  const rate=x=>Number.isFinite(x)?num(x,1)+'%':'—';
  const color=x=>x>0?'period-up':x<0?'period-down':'';
  const local=value=>value.length===10?value+'T00:00:00':value.slice(0,19).replace(' ','T');
  const titles={half:'前后半段',split:'调模时间',ranges:'自定义双周期',shifts:'A班与B班'};
  const bases={current:'统一当前公差',previous:'统一上一版公差',recorded:'按测量时公差'};
  function tolerance(spec) {
    if(!spec) return '—';
    const [hi,lo,type]=spec;
    return type==='BILATERAL'?`[${lo}, ${hi}]`:type==='UNILATERAL_UPPER'?'≤ '+hi:'≥ '+lo;
  }

  function chart(item,esc) {
    const series=item.series;
    const all=series.flat().map(p=>p.val);
    if(!all.length) return '';
    let min=0,max=0;
    for(const x of all) { min=Math.min(min,x); max=Math.max(max,x); }
    const pad=(max-min)*.12 || .001;
    min-=pad; max+=pad;
    const y=v=>24+112*(max-v)/(max-min);
    let html=`<svg viewBox="0 0 900 164" role="img" aria-label="两期实测偏差，共用纵轴，横轴为各期实测顺序">
      <text x="8" y="14" font-size="11" fill="#64748b">偏差 mm</text>`;
    for(const v of [max,0,min]) html+=`<path d="M72 ${y(v)} H888" stroke="${v===0?'#94a3b8':'#dde6ef'}" stroke-dasharray="4 3"/>
      <text x="65" y="${y(v)+4}" text-anchor="end" fill="#64748b" font-size="11">${num(v,4)}</text>`;
    series.forEach((rows,k)=>{
      const left=85+k*410,stroke=k?'#0f766e':'#0369a1';
      const x=i=>left+(rows.length>1?380*i/(rows.length-1):190);
      html+=`<text x="${left}" y="15" font-weight="700" fill="${stroke}" font-size="12">${k?'B':'A'} 期 · ${rows.length} 条有效实测</text>`;
      if(!rows.length) return;
      html+=`<polyline fill="none" stroke="${stroke}" stroke-width="1.6" points="${rows.map((p,i)=>x(i)+','+y(p.val)).join(' ')}"/>`;
      if(rows.length<=150) rows.forEach((p,i)=>{
        html+=`<circle cx="${x(i)}" cy="${y(p.val)}" r="2.8" fill="${stroke}"><title>${esc(p.vin)} · ${esc(p.time)} · ${p.val} mm</title></circle>`;
      });
      html+=`<text x="${left}" y="156" fill="#475569" font-size="11">${esc(rows[0].time)} 至 ${esc(rows[rows.length-1].time)}</text>`;
    });
    return html+'</svg>';
  }

  global.createImprovementView=function({byId:el,api,esc,toast,downloadCSV,sampleParams,reload,six,locate}) {
    let objectId='',query='',result=null,shown=[],request=0,detailRequest=0;
    const panel=el('periodPanel'),dialog=el('periodDetail'),mode=el('periodMode'),basis=el('periodBasis');
    const fields=['periodAStart','periodAEnd','periodBStart','periodBEnd'];
    const active=()=>!panel.hidden;
    const label=()=>titles[mode.value]+' · '+bases[basis.value];
    function invalidate(message) {
      request++;
      detailRequest++;
      result=null;
      shown=[];
      el('periodTable').replaceChildren();
      el('periodSummary').textContent=message;
      el('periodCount').textContent='';
      el('btnExportSpcCsv').disabled=true;
    }
    function refreshControls() {
      el('periodCutGroup').hidden=mode.value!=='split';
      el('periodRanges').hidden=mode.value!=='ranges';
      el('spcShiftFilter').disabled=active() && mode.value==='shifts';
      el('spcWindowFilter').disabled=active() && mode.value==='ranges';
      const notes={
        half:'按当前 VIN 时间顺序统一对半切分，单数时 B 期多一台。',
        ranges:'两段起止时间均包含在内，取代近期台数和日期范围。沿用设备、版本、班次和 Last 1。',
        split:'在当前窗口内，调模时刻之前为 A 期，从该时刻起为 B 期。',
        shifts:'当前窗口内 A 期取 A班、B 期取 B班，忽略原班次限制。'
      };
      const standards={
        previous:'仅列出有上一版公差的测点。',
        current:'两期均按当前公差计算。',
        recorded:'按每条实测绑定的公差判定。混合公差不计算单期 Cpk，公差不同不参与 ΔCpk 排名。'
      };
      el('periodHint').textContent=notes[mode.value]+standards[basis.value]+' Δ = B − A。';
    }
    function seedFields(periods) {
      const [a,b]=periods;
      const values=[a.start,a.end,b.start,b.end];
      fields.forEach((id,i)=>{ if(!el(id).value) el(id).value=local(values[i]); });
      if(!el('periodCut').value) el('periodCut').value=local(b.start);
    }
    function buildQuery(win,shift) {
      const qs=sampleParams(objectId,win,shift);
      qs.set('object_id',objectId);
      qs.set('basis',basis.value);
      qs.set('mode',mode.value);
      if(mode.value==='split') {
        if(!el('periodCut').value) throw Error('请先选择调模时间');
        qs.set('split_at',el('periodCut').value);
      }
      if(mode.value==='ranges') {
        const values=fields.map(id=>el(id).value).map(v=>v.length===16?v+':00':v);
        if(values.some(v=>!v)) throw Error('请完整填写两期起止时间');
        if(values[0]>values[1] || values[1]>=values[2] || values[2]>values[3])
          throw Error('请按时间先后填写 A、B 两期，区间不能重叠');
        ['a_start','a_end','b_start','b_end'].forEach((key,i)=>qs.set(key,values[i]));
      }
      return '/api/v1/analytics/improvement?'+qs;
    }
    async function load(oid,win,shift) {
      if(objectId!==oid) {
        objectId=oid;
        mode.value='half';
        basis.value='current';
        el('periodSearch').value='';
        el('periodChanged').checked=el('periodEnough').checked=false;
        for(const id of fields.concat('periodCut')) el(id).value='';
      }
      refreshControls();
      invalidate('正在计算两期指标');
      const ticket=request;
      try {
        query=buildQuery(win,shift);
        const response=await api(query);
        if(ticket!==request || !active()) return;
        result=response;
        if(mode.value==='half') seedFields(result.periods);
        render();
      } catch(e) {
        if(ticket===request) invalidate(e.message || '对比失败，请检查样本范围');
      }
    }

    function render() {
      if(!result) return;
      const kw=el('periodSearch').value.trim().toLowerCase();
      shown=result.items.filter(r=>(!el('periodChanged').checked || r.change) &&
        (!el('periodEnough').checked || !r.small) &&
        [r.point_code,r.area,r.change?.reason].some(x=>String(x || '').toLowerCase().includes(kw)));
      const factor=el('periodSort').value==='asc'?1:-1;
      shown.sort((a,b)=>Number(a.delta.cpk==null)-Number(b.delta.cpk==null) ||
        factor*(a.delta.cpk-b.delta.cpk) || a.point_code.localeCompare(b.point_code));
      const valid=shown.filter(r=>r.delta.cpk!=null);
      const up=valid.filter(r=>r.delta.cpk>0).length,down=valid.filter(r=>r.delta.cpk<0).length;
      const counts=result.periods.map((p,k)=>`<div>${k?'B':'A'} 期 · ${p.count} 台 VIN
        <b>${p.count?esc(p.start)+' 至 '+esc(p.end):'当前条件未测'}</b></div>`);
      const warning=shown.filter(r=>r.small).length;
      const baseline=shown.some(r=>r.baseline)?'含升级基线，原始历史公差需核实。':'';
      el('periodSummary').innerHTML=`<div class="period-band">${counts.join('')}
        <div>可比测点<b>${valid.length} / ${shown.length}</b></div>
        <div>能力上升<b style="color:#047857">${up}</b></div>
        <div>能力下降<b style="color:#b91c1c">${down}</b></div></div>
        <div class="period-note">${warning?`<span class="period-caution">${warning} 个测点至少一期少于 25 条有效实测，仅供趋势参考</span>　`:''}${baseline}同口径 ΔCpk 排名，均值与 6σ 单位为 mm，合格率变化为百分点。</div>`;
      el('periodCount').textContent=`显示 ${shown.length} / ${result.total_points} 个测点`;
      el('btnExportSpcCsv').disabled=!shown.length;
      const table=el('periodTable');
      el('periodGrid').scrollTop=0;
      if(!shown.length) {
        table.textContent=basis.value==='previous' && !result.items.length?'此对象尚无上一版公差，请切换口径。':'没有符合条件的测点。';
        return;
      }
      const cols=['排名','测点编码','区域 / KPC','N (A / B)','Cpk A','Cpk B','ΔCpk','ΔMean','Δ6σ','评价','Δ合格率','合格率 A → B','B 期判异','操作'];
      table.innerHTML='<thead><tr>'+cols.map(t=>'<th>'+t+'</th>').join('')+'</tr></thead><tbody>'+
        shown.map((r,i)=>{
          const {a,b,delta:d}=r;
          return `<tr><td>${d.cpk==null?'—':i+1}</td>
            <td><button class="period-link" data-row="${i}">${esc(r.point_code)}</button> ${r.change?'<span class="badge badge-blue">ECN</span>':''}</td>
            <td>${esc(r.area)} / ${esc(r.kpc_level)}</td>
            <td>${a.n} / ${b.n} ${r.small?'<span class="period-caution">小样本</span>':''}</td>
            <td>${num(a.cpk)}</td><td>${num(b.cpk)}</td><td class="${color(d.cpk)}">${sign(d.cpk)}</td>
            <td>${sign(d.mean,4)}</td><td>${sign(d.six_sigma,4)}</td><td>${esc(r.verdict)}</td>
            <td>${sign(d.pass_rate,2)}</td><td>${rate(a.pass_rate)} → ${rate(b.pass_rate)}</td>
            <td title="${esc(b.flags.join(' · '))}">${b.flags.map(x=>esc(x.split(':')[0])).join(' ') || '—'}</td>
            <td><button class="btn btn-sm" data-row="${i}">评价</button> <button class="btn btn-sm" data-six="${i}">六合图</button></td></tr>`;
        }).join('')+'</tbody>';
    }
    function breakdown(r) {
      const change=r.change;
      const effect=change && r.b.n ? `合格率变化 ${sign(change.new.pass_rate-change.old.pass_rate,2)} 个百分点，Cpk 变化 ${change.new.cpk==null || change.old.cpk==null?'—':sign(change.new.cpk-change.old.cpk)}。` : '';
      const metric=(key,a,i)=>`<tr><td>${key} 期</td><td>${esc(a.spec?tolerance(a.spec):a.source)}</td>
        <td>${a.n} / ${r.excluded[i]}</td><td>${num(a.mean,4)}</td><td>${num(a.six_sigma,4)}</td>
        <td>${num(a.cpk)}</td><td>${rate(a.pass_rate)}</td><td>${esc(a.flags.join(' · ') || '—')}</td></tr>`;
      const versions=r.history.map(v=>`<tr><td>${esc(v.effective_at || '基线')}</td>
        <td class="wrap">${esc(v.reason)} · ${esc(v.operator)}</td><td>${esc(tolerance(v.result.spec))}</td>
        <td>${num(v.result.cpk)}</td><td>${rate(v.result.pass_rate)}</td>
        <td>${v.effective_at?`<button class="btn btn-sm" data-cut="${esc(v.effective_at)}">以此时刻切分</button>`:''}</td></tr>`).join('');
      return `<div class="period-note">${esc(label())} ｜ ${esc(r.verdict)} ｜ ΔCpk ${sign(r.delta.cpk)} ｜ ΔMean ${sign(r.delta.mean,4)} mm ｜ Δ6σ ${sign(r.delta.six_sigma,4)} mm
        ${r.small?' ｜ 小样本，仅供参考':''}</div>
        ${chart(r,esc)}
        <div style="overflow:auto"><table class="data-table"><thead><tr><th>周期</th><th>公差 mm</th><th>有效 / 飞点</th><th>Mean</th><th>6σ</th><th>Cpk</th><th>合格率</th><th>Nelson 判异</th></tr></thead>
        <tbody>${metric('A',r.a,0)}${metric('B',r.b,1)}</tbody></table></div>
        <h3>公差版本对照 · 固定 B 期 ${r.b.n} 条有效实测复算</h3>
        <div style="overflow:auto"><table class="data-table"><thead><tr><th>生效时间</th><th>变更原因 / 操作人</th><th>公差 mm</th><th>Cpk</th><th>合格率</th><th></th></tr></thead><tbody>${versions}</tbody></table></div>
        <div class="period-note">${change?'上一版 → 当前版，'+(effect || 'B 期没有有效实测。'):'此测点只有基线公差。'}两期折线按各期有效实测顺序绘制。对比结果不能单独证明调模效果。</div>
        <div class="toolbar-row"><button class="btn" id="periodLocate">3D 定位</button><button class="btn btn-primary" id="periodSix">工作台六合图</button></div>`;
    }
    async function detail(row) {
      const ticket=++detailRequest;
      el('periodPoint').textContent=row.point_code+' ｜ '+row.area+' ｜ 调模与改善评价';
      const body=el('periodBody');
      body.textContent='正在核对测量记录';
      dialog.showModal();
      try {
        const data=await api(query+'&point_id='+encodeURIComponent(row.point_id));
        if(ticket!==detailRequest || !dialog.open) return;
        if(data.revision!==result.revision) {
          body.textContent='数据已变更，请关闭后重新计算对比。';
          return;
        }
        body.innerHTML=breakdown(data.items[0]);
        el('periodLocate').onclick=()=>{dialog.close();locate(objectId,row.point_id);};
        el('periodSix').onclick=()=>{dialog.close();six(objectId,row.point_id);};
        body.querySelectorAll('[data-cut]').forEach(btn=>btn.onclick=()=>{
          mode.value='split';
          el('periodCut').value=local(btn.dataset.cut);
          dialog.close();
          reload();
        });
      } catch(e) { if(ticket===detailRequest) body.textContent=e.message; }
    }
    function exportCsv() {
      if(!result || !shown.length) return toast('请先计算对比','err');
      const headers=['排名','测点','区域','KPC','模式','公差口径','设备','复测版本','班次','A起','A止','B起','B止',
        'A公差','B公差','A有效','B有效','A飞点','B飞点','A均值','B均值','ΔMean','A 6σ','B 6σ','Δ6σ',
        'A Cpk','B Cpk','ΔCpk','A合格率%','B合格率%','Δ合格率(百分点)','评价','样本提示','A判异','B判异',
        '数据版本','窗口台数 (0为不限)','Last 1','所选时间边界','公差来源提示','最新ECN','生效时间','旧公差','新公差','B按旧公差Cpk','B按新公差Cpk','B按旧公差合格率%','B按新公差合格率%'];
      const sc=result.scope;
      const rows=shown.map((r,i)=>{
        const {a,b,delta:d,change:c}=r;
        return [d.cpk==null?'':i+1,r.point_code,r.area,r.kpc_level,titles[result.mode],bases[result.basis],sc.device_code || '全部',sc.remeasure_seq || '最新有效',sc.shift,
          ...result.periods.flatMap(p=>[p.start,p.end]),a.spec?tolerance(a.spec):a.source,b.spec?tolerance(b.spec):b.source,
          a.n,b.n,...r.excluded,a.mean,b.mean,d.mean,a.six_sigma,b.six_sigma,d.six_sigma,a.cpk,b.cpk,d.cpk,
          a.pass_rate,b.pass_rate,d.pass_rate,r.verdict,r.small?'小样本':'',a.flags.join(' / '),b.flags.join(' / '),
          result.revision,sc.window_n,sc.last1_vin,result.limits.join(' / ') || [sc.start_time,sc.end_time].filter(Boolean).join(' / '),
          r.baseline?'含升级基线，历史公差需核实':'',c?.reason,c?.effective_at,c?tolerance(c.old.spec):'',c?tolerance(c.new.spec):'',c?.old.cpk,c?.new.cpk,c?.old.pass_rate,c?.new.pass_rate]
          .map(v=>typeof v==='string' && /^[\s]*[=+@-]/.test(v)?"'"+v:v);
      });
      downloadCSV('DQMS_Improvement_'+objectId+'.csv',headers,rows);
    }
    el('periodToggle').onclick=()=>{
      panel.hidden=!panel.hidden;
      el('view_spc').classList.toggle('comparing',active());
      el('periodToggle').textContent=active()?'返回常规 SPC':'双周期对比与改善评价';
      el('periodToggle').setAttribute('aria-expanded',String(active()));
      el('spcViewTitle').textContent=active()?'双周期对比与改善评价':'多测点批量 SPC 排行与 Nelson R1–R4 判异';
      el('btnExportSpcCsv').textContent=active()?'导出对比 CSV':'⬇ 导出 SPC CSV';
      request++;
      refreshControls();
      el('btnExportSpcCsv').disabled=false;
      reload();
    };
    el('periodClose').onclick=()=>dialog.close();
    el('periodForm').onsubmit=e=>{e.preventDefault();reload();};
    mode.onchange=()=>{
      refreshControls();
      if(mode.value==='half'||mode.value==='shifts') reload();
      else invalidate('请确认时间后点击「计算对比」');
    };
    basis.onchange=reload;
    for(const id of fields.concat('periodCut')) el(id).oninput=()=>invalidate('时间已修改，请重新计算');
    for(const id of ['periodSort','periodChanged','periodEnough']) el(id).onchange=render;
    el('periodSearch').oninput=render;
    el('periodTable').onclick=e=>{
      const btn=e.target.closest('button');
      if(btn?.dataset.row!=null) detail(shown[btn.dataset.row]);
      if(btn?.dataset.six!=null) six(objectId,shown[btn.dataset.six].point_id);
    };
    return {active,load,exportCsv};
  };
})(window);
