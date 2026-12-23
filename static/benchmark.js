'use strict';

window.createBenchmark=function({byId:$,api,esc,state,sampleParams,downloadCSV,showObject}) {
  const dimensions={brand:'品牌',vehicle:'项目/车型',workshop:'车间/供应商',plant:'工厂',line:'产线',device:'设备',supplier:'供应商编码'};
  const metrics={avg_pass_rate:'尺寸合格率',key_pass_rate:'关键特性合格率',cpk_ok_rate:'Cpk 达标率',cii:'CII'};
  const brand=$('bmBrand'), project=$('bmProject'), orgUnit=$('bmOrgUnit'), object=$('bmObject'), metric=$('bmMetric'), base=$('bmBase');
  const host=$('bmContent'), exportBtn=$('bmExport');
  let dimension='brand', request=0, data=null, ordered=[], selected='', reference='', scopeText='';
  const count=n=>n.toLocaleString('zh-CN');
  const pct=n=>Number.isFinite(n)?n.toFixed(2)+'%':'—';
  const mm=n=>Number.isFinite(n)?n.toFixed(4):'—';
  const unit=()=>metric.value==='cii'?'mm':'百分点';
  const direction=()=>metric.value==='cii'?-1:1;
  const eligible=g=>g.assigned && Number.isFinite(g[metric.value]);
  const key=g=>JSON.stringify([dimension,g.assigned,g.plant,g.label]);
  const label=g=>g.plant?g.label+' · '+g.plant:g.label;
  const display=g=>metric.value==='cii'?(g.cii==null?'—':mm(g.cii)+' mm'):pct(g[metric.value]);
  const empty=text=>`<div class="cq-panel cq-empty">${esc(text)}</div>`;
  const button=(action,i,title)=>`<button class="cq-link" data-${action}="${i}">${esc(title)}</button>`;
  const table=(columns,rows)=>`<div class="cq-wrap"><table><thead><tr>${columns.map(c=>'<th>'+esc(c)+'</th>').join('')}</tr></thead>
    <tbody>${rows.join('')}</tbody></table></div>`;

  function syncCascade(id) {
    const byBrand=state.objects.filter(o=>!brand.value || o.brand===brand.value);
    const prevProj=project.value;
    const projMap=new Map();
    for(const o of byBrand) if(!projMap.has(o.project_code)) projMap.set(o.project_code,`${o.project_code} · ${o.project_name}`);
    project.replaceChildren(new Option('全部项目',''));
    for(const [code,lbl] of projMap) project.add(new Option(lbl,code));
    project.value=projMap.has(prevProj)?prevProj:'';

    const byProj=byBrand.filter(o=>!project.value || o.project_code===project.value);
    const prevUnit=orgUnit.value;
    const units=new Set(byProj.map(o=>o.org_unit_name || o.workshop).filter(Boolean));
    orgUnit.replaceChildren(new Option('全部车间/供应商',''));
    for(const u of units) orgUnit.add(new Option(u,u));
    orgUnit.value=units.has(prevUnit)?prevUnit:'';

    const objects=byProj.filter(o=>!orgUnit.value || (o.org_unit_name || o.workshop)===orgUnit.value);
    object.replaceChildren(new Option('全部授权对象','ALL'));
    for(const o of objects) object.add(new Option(`[${o.org_unit_name || o.workshop}] ${o.name}`,o.id));
    object.value=objects.some(o=>o.id===id)?id:'ALL';
  }

  function enter() {
    const prevBrand=brand.value;
    const brands=new Set(state.objects.map(o=>o.brand).filter(Boolean));
    brand.replaceChildren(new Option('全部品牌',''));
    for(const name of brands) brand.add(new Option(name,name));
    brand.value=brands.has(prevBrand)?prevBrand:'';
    syncCascade(object.value);
    return load();
  }

  async function load() {
    const id=++request;
    data=null;
    base.replaceChildren(new Option('计算中',''));
    base.disabled=exportBtn.disabled=true;
    for(const b of $('bmDims').children) b.setAttribute('aria-pressed',b.dataset.dim===dimension);
    const q=sampleParams('ALL');
    for(const k of ['last1_vin','remeasure_seq','device_code']) q.delete(k);
    q.set('dimension',dimension);
    q.set('object_id',object.value);
    if(brand.value) q.set('brand',brand.value);
    if(project.value) q.set('project_code',project.value);
    if(orgUnit.value) q.set('org_unit_name',orgUnit.value);
    const sc=state.sampleScope;
    const range=sc.mode==='date_range'?(sc.startTime||'不限')+' 至 '+(sc.endTime||'不限'):
      sc.windowN?'近 '+sc.windowN+' 台':'全量';
    scopeText=range+' · '+(q.get('shift')==='ALL'?'全班次':q.get('shift'));
    $('bmScope').textContent='筛选 · '+scopeText+' ▾';
    $('bmScope').title=scopeText+'，各对象独立取样';
    $('bmScope').classList.toggle('filtered',sc.mode==='date_range'||sc.windowN!==30||q.get('shift')!=='ALL');
    host.innerHTML=empty('正在计算各组的实测指标');
    try {
      const result=await api('/api/v1/analytics/benchmark?'+q);
      if(id!==request) return;
      data=result;
      render();
    } catch(err) {
      if(id!==request) return;
      base.replaceChildren(new Option('无可用基准',''));
      host.innerHTML=empty('对标加载失败，请刷新重试。'+err.message);
    }
  }

  // Only compare assigned groups with a denominator for the selected metric.
  function rank() {
    const field=metric.value;
    ordered=data.groups.slice().sort((a,b)=>Number(eligible(b))-Number(eligible(a)) ||
      (eligible(a)&&eligible(b)?direction()*(b[field]-a[field]):0) ||
      Number(b.assigned)-Number(a.assigned) || b.valid_count-a.valid_count || label(a).localeCompare(label(b),'zh-CN'));
    const candidates=ordered.filter(eligible);
    const ref=candidates.find(g=>key(g)===reference) ||
      candidates.reduce((best,g)=>!best || g.valid_count>best.valid_count?g:best,null);
    reference=ref?key(ref):'';
    base.replaceChildren();
    for(const g of candidates) base.add(new Option(label(g),key(g)));
    if(!ref) base.add(new Option('无可用基准',''));
    base.value=reference;
    base.disabled=candidates.length<2;
    let rank=0;
    ordered.forEach((g,i)=>{
      if(eligible(g) && (!i || g[field]!==ordered[i-1][field])) rank=i+1;
      g.rank=eligible(g)?rank:null;
      g.delta=eligible(g)?Number((g[field]-ref[field]).toFixed(field==='cii'?4:2)):null;
    });
    return candidates;
  }

  function gap(g,max) {
    if(g.delta==null) return '—';
    const color=g.delta*direction()>0?'bm-better':g.delta?'bm-worse':'';
    const delta=(g.delta>0?'+':'')+g.delta.toFixed(metric.value==='cii'?4:2);
    const size=Math.abs(g.delta)*50/max;
    return `<div class="bm-delta ${color}"><div><i style="width:${size}%;left:${g.delta<0?50-size:50}%"></i></div>
      <b>${key(g)===reference?'基准':delta}</b></div>`;
  }

  function render() {
    if(!data) return;
    const candidates=rank();
    exportBtn.disabled=!ordered.length;
    const dim=dimensions[dimension];
    const missing=data.unmatched.length?'以下对象无设备记录或有空设备编码，缺少编码的记录不参与对标。'+data.unmatched.join('、'):'';
    if(!ordered.length) { host.innerHTML=empty(missing||'当前筛选条件下没有授权对象'); return; }
    if(!ordered.some(g=>key(g)===selected)) selected=key(ordered[0]);
    const max=candidates.reduce((v,g)=>Math.max(v,Math.abs(g.delta)),0)||1;
    const rows=ordered.map((g,i)=>`<tr data-group="${i}" class="${key(g)===selected?'bm-selected':''}">
      <td>${g.rank||'—'}${g.small_count && g.rank?'<small class="bm-warn" title="部分测点 N 小于 25，排名仅供参考">小样本</small>':''}</td><td>${button('group',i,g.label)}${g.plant?'<small>'+esc(g.plant)+'</small>':''}</td>
      <td><strong>${display(g)}</strong></td><td>${gap(g,max)}</td>
      <td>${g.members.length}</td><td>${count(g.sample_count)}</td><td>${count(g.valid_count)}</td>
      <td>${g.measured_points} / ${g.total_points}</td>
      <td class="${g.small_count?'bm-caution':''}">${g.small_count}</td>
      <td>${g.pending_count} / ${g.alert_count}</td>
      <td>${key(g)===reference?'<span class="bm-tag">当前基准</span>':eligible(g)?button('ref',i,'设为基准'):'不排名'}</td></tr>`);
    const note=!ordered.some(g=>g.valid_count)?'当前范围无有效实测，请调整筛选条件。':
      !candidates.length?'没有可计算当前指标的已维护分组。':
      candidates.length===1?'只有一个可比组，请放宽筛选范围或切换维度。':'';
    const guidance=dimension==='device'?'按工厂及设备编码独立取样。同一 VIN 可在多台设备出现，各组不可直接相加。':
      '每个对象独立取样，按当前台账归属汇总。未维护的分组不参与排名。';
    host.innerHTML=`<div class="cq-meta"><span>${guidance}</span><span>${esc(data.generated_at)} 更新</span></div>
      ${note||missing?'<div class="bm-note">'+esc([note,missing].filter(Boolean).join(' '))+'</div>':''}
      <section class="cq-panel">
        <header><h3>${dim}对标　<span>${candidates.length} 个可比组</span></h3>
          <span>${direction()>0?'数值越高越好':'波动越小越好'}　差值 = 当前组 − 基准组　<b class="bm-better">● 更优</b>　<b class="bm-worse">● 较差</b></span></header>
        ${table(['排名',dim,metrics[metric.value],'较基准（'+unit()+'）','对象数','VIN 数','有效实测','已测 / 总测点','小样本点','未结 / 报警','操作'],rows)}
      </section>
      <div id="bmDetail"></div>
      <div class="cq-foot">${dimension==='device'?'按实测记录中的设备编号汇总。若导入文件使用默认编号，请核实实际设备后再比较。':''}按当前公差计算。合格率按有效实测加权，Cpk 达标线为 1.33，CII 为各测点 6σ 的第 95 百分位。小样本点为 0 &lt; N &lt; 25 的测点，结果仅供参考。产品、测点或公差构成不同时，排名不代表工艺或设备本身优劣。</div>`;
    renderDetail();
  }

  function renderDetail() {
    const g=ordered.find(o=>key(o)===selected);
    const rows=g.members.map((o,i)=>`<tr><td>${button('member',i,o.name)}<small>${esc([o.brand,o.project_code||o.vehicle].filter(Boolean).join(' · '))}</small></td>
      <td>${esc(o.org_unit_name||o.plant)}<small>${esc([o.plant,o.production_line,o.supplier_code].filter(Boolean).join(' / '))}</small></td>
      <td>${esc(o.first?o.first.slice(0,10)+' 至 '+o.last.slice(0,10):'—')}</td>
      <td>${count(o.valid_count)}</td><td>${count(o.valid_count-o.pass_count)}</td>
      <td>${pct(o.avg_pass_rate)}</td><td>${pct(o.key_pass_rate)}</td><td>${pct(o.cpk_ok_rate)}</td><td>${mm(o.cii)}</td></tr>`);
    const card=(title,value,hint)=>`<div><span>${title}</span><strong>${value}</strong><small>${hint}</small></div>`;
    $('bmDetail').innerHTML=`<section class="cq-panel">
      <header><h3>${esc(label(g))} · 对象明细</h3><span>点击测量对象进入尺寸质量驾驶舱</span></header>
      <div class="cq-kpis">
        ${card('尺寸合格率',pct(g.avg_pass_rate),'合格 '+count(g.pass_count)+' / '+count(g.valid_count))}
        ${card('关键特性合格率',pct(g.key_pass_rate),count(g.key_valid_count)+' 条关键特性实测')}
        ${card('Cpk 达标率',pct(g.cpk_ok_rate),g.cpk_ok_count+' / '+g.eligible+' 个可计算测点')}
        ${card('CII（mm）',mm(g.cii),'测点 6σ 的 P95')}
        ${card('超差实测',count(g.valid_count-g.pass_count),g.small_count+' 个小样本点')}
      </div>
      ${table(['测量对象 / 车型','工厂 / 产线 / 供应商','样本日期','有效实测','超差','尺寸合格率','关键特性合格率','Cpk 达标率','CII (mm)'],rows)}
    </section>`;
  }

  for(const [value,name] of Object.entries(metrics)) metric.add(new Option(name,value));
  for(const [value,name] of Object.entries(dimensions)) {
    const btn=document.createElement('button');
    btn.dataset.dim=value;
    btn.textContent=name;
    btn.onclick=()=>{
      if(value===dimension) return;
      dimension=value;
      reference=selected='';
      load();
    };
    $('bmDims').appendChild(btn);
  }
  brand.onchange=()=>{project.value='';orgUnit.value='';syncCascade('ALL');load();};
  project.onchange=()=>{orgUnit.value='';syncCascade('ALL');load();};
  orgUnit.onchange=()=>{syncCascade('ALL');load();};
  object.onchange=load;
  metric.onchange=render;
  base.onchange=()=>{reference=base.value;render();};
  $('bmRefresh').onclick=load;
  host.onclick=e=>{
    if(!data) return;
    const target=e.target.closest('[data-ref],[data-group],[data-member]');
    if(!target) return;
    const d=target.dataset;
    if('ref' in d) {
      reference=key(ordered[d.ref]);
      render();
    } else if('member' in d) {
      showObject(ordered.find(g=>key(g)===selected).members[d.member]);
    } else {
      selected=key(ordered[d.group]);
      for(const row of host.querySelectorAll('tr[data-group]')) row.classList.toggle('bm-selected',row.dataset.group===d.group);
      renderDetail();
    }
  };

  exportBtn.onclick=()=>{
    if(!data) return;
    const safe=x=>typeof x==='string' && /^\s*[=+@-]/.test(x)?"'"+x:x;
    const headers=['生成时间','样本范围','维度','分组','工厂限定','排名','指标','基准组','差值 ('+unit()+')',
      '对象数','VIN 数','有效实测','合格数','尺寸合格率%','关键特性合格率%','Cpk 达标率%','CII (mm)',
      '已测点数','总测点数','小样本点','未结','报警','品牌筛选','对象筛选','测量对象'];
    const rows=ordered.map(g=>[data.generated_at,scopeText,dimensions[dimension],g.label,g.plant,g.rank,
      metrics[metric.value],base.selectedOptions[0].text,g.delta,g.members.length,g.sample_count,g.valid_count,
      g.pass_count,g.avg_pass_rate,g.key_pass_rate,g.cpk_ok_rate,g.cii,g.measured_points,g.total_points,
      g.small_count,g.pending_count,g.alert_count,brand.selectedOptions[0].text,object.selectedOptions[0].text,
      g.members.map(m=>m.name).join(' / ')].map(safe));
    downloadCSV('多维度对标-'+dimensions[dimension]+'.csv',headers,rows);
  };
  return {enter,load};
};
