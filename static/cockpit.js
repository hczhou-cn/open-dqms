'use strict';
// Dimension quality overview. Keep the workbench sample scope on all drill-downs.
window.createCockpit = function({byId:$,api,esc,state,currentUser,followObject,sampleParams,
    openSixPack,downloadCSV,updateSampleTriggerLabel,showTicket}) {
  const brand=$('cockpitBrand'), project=$('cockpitProject'), orgUnit=$('cockpitOrgUnit'), object=$('cockpitObject'), host=$('cockpitContent');
  const aggregate=()=>object.value==='ALL';
  const num=n=>n.toLocaleString('zh-CN');
  const rate=n=>Number.isFinite(n)?n.toFixed(2)+'%':'—';
  const mm=n=>Number.isFinite(n)?n.toFixed(4):'—';
  const link=(action,index,text)=>`<button class="cq-link" data-${action}="${index}">${esc(text)}</button>`;
  const panel=(title,aside,body)=>`<section class="cq-panel"><header><h3>${title}</h3>${aside}</header>${body}</section>`;
  const table=(titles,rows)=>`<div class="cq-wrap"><table><thead><tr>${titles.map(h=>'<th>'+h+'</th>').join('')}</tr></thead>
    <tbody>${rows.join('')}</tbody></table></div>`;
  const empty=text=>`<div class="cq-empty">${esc(text)}</div>`;
  const labels={Open:'待认领',Escalated:'已升级',Acknowledged:'已认领',PendingVerify:'待验证',Closed:'已关闭',
    Reopened:'已重开',FalsePositive:'误报',DRIFT:'同向漂移',LOW_CPK:'低 Cpk',CPK_DROP:'Cpk 下降',LOW_PASS:'低合格率',SINGLE_OOT:'单点超差',CONSECUTIVE_OOT:'连续超差'};
  const colors={YELLOW:'#d99312',RED:'#df4948',PURPLE:'#8057c5'};
  let ticketDays=[],data=null,request=0;

  function syncCascade(selectedObj) {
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

    const options=byProj.filter(o=>!orgUnit.value || (o.org_unit_name || o.workshop)===orgUnit.value);
    object.replaceChildren(new Option('全部授权对象','ALL'));
    for(const o of options) object.add(new Option(`[${o.org_unit_name || o.workshop}] ${o.name}`,o.id));
    object.value=options.some(o=>o.id===selectedObj)?selectedObj:'ALL';
  }

  function enter() {
    const sc=state.sampleScope;
    const specific=sc.last1Vin || sc.deviceCode || sc.remeasureSeq;
    const selected=specific?state.activeObjectId:object.value;
    const prevBrand=specific?'':brand.value;
    brand.replaceChildren(new Option('全部品牌',''));
    const brands=new Set(state.objects.map(o=>o.brand).filter(Boolean));
    for(const b of brands) brand.add(new Option(b,b));
    brand.value=brands.has(prevBrand)?prevBrand:'';
    if(specific) { project.value=''; orgUnit.value=''; }
    syncCascade(selected);
    return load();
  }

  async function load() {
    const id=++request;
    const sc=state.sampleScope;
    if(aggregate()) {
      sc.last1Vin=sc.deviceCode=sc.remeasureSeq='';
      updateSampleTriggerLabel();
    } else followObject(object.value);
    const q=sampleParams(object.value);
    q.set('object_id',object.value);
    if(brand.value) q.set('brand',brand.value);
    if(project.value) q.set('project_code',project.value);
    if(orgUnit.value) q.set('org_unit_name',orgUnit.value);
    data=null;
    $('cockpitExport').disabled=true;
    host.innerHTML=empty('正在汇总授权范围内的实测数据');
    try {
      const result=await api('/api/v1/analytics/cockpit?'+q);
      if(id!==request) return;
      data=result;
      draw();
      $('cockpitExport').disabled=!data.objects.length;
    } catch(err) {
      if(id===request) host.innerHTML=empty('无法加载驾驶舱，请点击刷新重试。'+err.message);
    }
  }

  // Bound the number of date bins without dropping early samples or averaging percentages.
  const dayMs=86400000;
  const iso=t=>new Date(t).toISOString().slice(0,10);
  function bins(items,dateOf) {
    const times=items.map(x=>Date.parse(dateOf(x).slice(0,10)));
    if(times.some(t=>!Number.isFinite(t))) return [];
    const first=times.reduce((a,b)=>Math.min(a,b)), last=times.reduce((a,b)=>Math.max(a,b));
    const step=Math.ceil(((last-first)/dayMs+1)/32)*dayMs;
    const days=[];
    for(let t=first;t<=last;t+=step) {
      const end=Math.min(t+step-dayMs,last);
      days.push({label:iso(t)+(end>t?' 至 '+iso(end):''),short:iso(t).slice(5),rows:[]});
    }
    times.forEach((t,i)=>days[Math.floor((t-first)/step)].rows.push(items[i]));
    return days;
  }

  function trend() {
    if(!data.summary.valid_count) return empty('当前范围没有有效实测');
    const days=bins(data.daily,r=>r.day);
    if(!days.length) return empty('测量日期格式异常，请核对样本');
    const lines=['','key_'].map(prefix=>days.map(d=>{
      const n=d.rows.reduce((a,r)=>a+r[prefix+'valid_count'],0);
      const passed=d.rows.reduce((a,r)=>a+r[prefix+'pass_count'],0);
      return n?100*passed/n:null;
    }));
    const low=Math.max(0,Math.floor(Math.min(98,...lines.flat().filter(Number.isFinite)))-1);
    const x=i=>days.length===1?310:48+i*530/(days.length-1);
    const y=n=>10+(100-n)*114/(100-low);
    let svg='';
    for(const v of [100,(100+low)/2,low]) {
      svg+=`<path d="M44 ${y(v)}H585" stroke="#dce5eb" stroke-dasharray="3 3"/>
        <text x="38" y="${y(v)+4}" text-anchor="end">${v}%</text>`;
    }
    lines.forEach((line,k)=>{
      const color=k?'#008479':'#1276be';
      line.forEach((v,i)=>{
        if(v==null) return;
        if(line[i-1]!=null) svg+=`<line x1="${x(i-1)}" y1="${y(line[i-1])}" x2="${x(i)}" y2="${y(v)}" stroke="${color}" stroke-width="2"/>`;
        svg+=`<circle cx="${x(i)}" cy="${y(v)}" fill="${color}" r="3" stroke="white"/>`;
      });
    });
    days.forEach((d,i)=>{
      if(i===days.length-1 || (i%Math.ceil(days.length/8)===0 && days.length-i>Math.ceil(days.length/8)))
        svg+=`<text x="${x(i)}" y="145" text-anchor="middle">${d.short}</text>`;
      const w=Math.min(65,530/Math.max(1,days.length-1));
      svg+=`<rect x="${x(i)-w/2}" y="0" height="134" width="${w}" fill="transparent"><title>${d.label}　总体 ${rate(lines[0][i])}　关键特性 ${rate(lines[1][i])}</title></rect>`;
    });
    return `<svg class="cq-line" role="img" aria-label="总体与关键特性合格率，按样本测量日" viewBox="0 0 610 152">${svg}</svg>`;
  }

  function bars() {
    if(!data.alerts.length) return empty('没有关联工单');
    ticketDays=bins(data.alerts,a=>a.created_at);
    if(!ticketDays.length) return empty('建单日期格式异常，请核对工单');
    const max=Math.max(...ticketDays.map(d=>d.rows.length));
    return '<div class="cq-bars">'+ticketDays.map((d,i)=>{
      const n=d.rows.length;
      const segments=Object.entries(colors).map(([key,color])=>{
        const count=d.rows.filter(a=>a.severity===key).length;
        return `<i style="height:${count*105/max}px;background:${color}"></i>`;
      }).join('');
      const every=Math.ceil(ticketDays.length/7);
      const label=i===ticketDays.length-1 || (i%every===0 && ticketDays.length-i>every)?d.short:'';
      return `<button data-day="${i}" ${n?'':'disabled'} title="${d.label} · ${n} 张"><b>${n||''}</b>${segments}<span>${label}</span></button>`;
    }).join('')+'</div>';
  }

  function overview(s) {
    const kpi=(name,value,hint)=>`<div><span>${name}</span><strong>${value}</strong><small>${hint}</small></div>`;
    return `<div class="cq-kpis">
      ${kpi(aggregate()?'综合尺寸合格率':'尺寸合格率',rate(s.avg_pass_rate),'合格 '+num(s.pass_count)+' / 有效 '+num(s.valid_count))}
      ${kpi('CII 综合尺寸指数',mm(s.cii),'测点 6σ 的 P95 · mm')}
      ${kpi('Cpk 达标率',Number.isFinite(s.cpk_ok_rate)?s.cpk_ok_rate.toFixed(1)+'%':'—','≥ 1.33　'+s.cpk_ok_count+' / '+s.eligible+' 个测点')}
      ${kpi('关键特性合格率',rate(s.key_pass_rate),'CC / SC / KPC · '+num(s.key_valid_count)+' 条')}
      ${kpi('关联报警工单',s.alert_count,'未结 '+s.pending_count+' 张 · 按工单去重')}
    </div>`;
  }

  function matrix() {
    const rows=data.objects.map((o,i)=>`<tr><td>${esc(o.brand||'—')}<small style="display:block;color:#64748b">${esc(o.project_code||o.vehicle)}</small></td>
      <td>${link('obj',i,o.name)}<small style="display:block;color:#64748b">${o.org_unit_type==='SUPPLIER'?'供应商':'车间'} · ${esc(o.org_unit_name||'')}</small></td>
      <td>${esc(o.latest?.slice(0,10)||'—')}</td><td>${num(o.sample_count)}</td><td>${num(o.valid_count)}</td>
      <td><b>${rate(o.avg_pass_rate)}</b></td><td>${mm(o.cii)}</td><td>${rate(o.cpk_ok_rate)}</td>
      <td>${rate(o.key_pass_rate)}</td><td>${o.pending_count} / ${o.alert_count}</td></tr>`);
    return panel('品牌 / 项目与测量对象','点击对象查看单车合格率和测点明细',
      table(['品牌 / 项目','测量对象 / 归属单位','最新测量','VIN 数','有效实测','尺寸合格率','CII (mm)','Cpk 达标率','关键特性合格率','未结 / 报警'],rows));
  }

  function vinList() {
    const rows=data.vins.map((r,i)=>`<tr><td>${currentUser().perms.view3d?link('vin',i,r.vin):esc(r.vin)}</td>
      <td>${esc(r.time)}</td><td>${r.valid_count}</td><td>${r.valid_count-r.pass_count}</td>
      <td><b>${rate(r.pass_rate)}</b></td><td>${rate(r.key_pass_rate)}</td></tr>`).reverse();
    return panel('整车合格率 · 按 VIN',link('back',0,'返回对象总览'), rows.length?
      table([currentUser().perms.view3d?'VIN / 样本编号 · 3D 回放':'VIN / 样本编号','测量时间','有效实测','超差','单车合格率','关键特性合格率'],rows):empty('所选对象无匹配样本'));
  }

  function levels() {
    const rows=data.levels.map(l=>`<tr><td>${l.level}</td><td>${l.measured_points} / ${l.total_points}</td>
      <td>${num(l.valid_count)}</td><td>${rate(l.avg_pass_rate)}</td><td>${rate(l.cpk_ok_rate)}</td></tr>`);
    return panel('KPC 等级分布','按测点主数据分组',table(['等级','已测 / 全部','有效实测','合格率','Cpk 达标率'],rows));
  }

  function risks(level='') {
    const rows=[];
    data.risks.forEach((p,i)=>{
      if(level && level!==p.level) return;
      rows.push(`<tr><td>${link('point',i,p.code)}</td><td>${esc(p.level)}</td><td>${esc(p.area)}</td>
        <td>${p.n}</td><td class="${p.oot?'cq-risk':''}">${p.oot}</td><td>${mm(p.cpk)}</td>
        <td>${esc(p.flags.join(' / ')||'—')}</td>${aggregate()?'<td>'+esc(names.get(p.object_id))+'</td>':''}</tr>`);
    });
    const titles=['测点 · 六合图','KPC','区域','N','超差','Cpk','Nelson'];
    if(aggregate()) titles.push('对象');
    $('cqRisk').innerHTML=rows.length?table(titles,rows):empty('当前范围无风险测点');
  }

  const names=new Map(),ticketIndex=new Map();
  function tickets(day) {
    const subset=day?.rows||data.alerts;
    const rows=subset.map(a=>`<tr><td>${link('ticket',ticketIndex.get(a.id),a.id)}</td>
      <td>${esc(a.created_at)}</td><td>${esc(names.get(a.object_id))}</td><td>${esc(a.feature)}</td>
      <td>${esc(labels[a.rule_type]||a.rule_type)}</td><td>${esc(labels[a.status]||a.status)}</td></tr>`);
    $('cqTickets').innerHTML=panel('关联报警工单 · '+(day?day.label:'全部')+'（'+rows.length+'）',
      day?link('clear',0,'显示全部'):'点击工单号查看处置详情',
      rows.length?table(['工单号','建单时间','对象','特征','规则','状态'],rows):empty('没有关联工单'));
  }

  function draw() {
    if(!data.objects.length) { host.innerHTML=empty('没有匹配的授权对象'); return; }
    names.clear();
    ticketIndex.clear();
    data.alerts.forEach((a,i)=>ticketIndex.set(a.id,i));
    data.objects.forEach(o=>names.set(o.id,o.name));
    const s=data.summary;
    const dates=data.daily.length?data.daily[0].day+' 至 '+data.daily[data.daily.length-1].day:'';
    const options=data.levels.map(l=>`<option>${l.level}</option>`).join('');
    const legend=(color,name)=>`<span style="color:${color}">● ${name}</span>`;
    host.innerHTML=`<div class="cq-meta"><span>${data.objects.length} 个对象 · ${num(s.sample_count)} 个样本（对象 × VIN） · 测点覆盖 ${s.measured_points} / ${s.total_points}
      ${s.small_count?' · <b>'+s.small_count+' 个测点 N &lt; 25，能力仅供参考</b>':''}</span>
      <span>${esc(dates)}　按当前公差重算　${esc(data.generated_at)} 更新</span></div>
      ${s.valid_count?'':'<div class="cq-note">没有有效实测，请调整样本范围。无法计算的指标显示为 —</div>'}
      ${overview(s)}
      <div class="cq-pair">
        ${panel('合格率趋势 · 测量日','<div>'+legend('#1276be','总体')+'　'+legend('#008479','关键特性')+'</div>',trend())}
        ${panel('报警趋势 · 建单日','<div>'+legend(colors.YELLOW,'黄')+'　'+legend(colors.RED,'红')+'　'+legend(colors.PURPLE,'紫')+'</div>',bars())}
      </div>
      ${aggregate()?matrix():vinList()}
      <div class="cq-pair">
        ${panel('风险测点 · 按超差次数排序','<select class="select" id="cqLevel" aria-label="筛选风险测点等级"><option value="">全部等级</option>'+options+'</select>','<div id="cqRisk"></div>')}
        ${levels()}
      </div>
      <div id="cqTickets"></div>
      <div class="cq-foot">各对象独立取样。测量日按 VIN 在所选范围的最新测量时间确定，跨度超过 32 天时按等长日区间汇总，悬停查看日期。合格率按有效实测加权，不同对象的相同 VIN 分开计数。风险包含超差、Cpk &lt; 1.33 或 Nelson 判异。报警须关联窗口内有效实测，未结排除已关闭和误报。点击柱形可查看对应工单。</div>`;
    $('cqLevel').onchange=e=>risks(e.target.value);
    risks();
    tickets();
  }

  brand.onchange=()=>{project.value='';orgUnit.value='';syncCascade('ALL');load();};
  project.onchange=()=>{orgUnit.value='';syncCascade('ALL');load();};
  orgUnit.onchange=()=>{syncCascade('ALL');load();};
  object.onchange=load;
  $('cockpitRefresh').onclick=load;
  host.onclick=e=>{
    const btn=e.target.closest('button');
    if(!btn || !data) return;
    const d=btn.dataset;
    if('obj' in d || 'back' in d) {
      object.value='obj' in d?data.objects[d.obj].id:'ALL';
      host.parentElement.scrollTop=0;
      load();
    }
    if('vin' in d) window.__playVinIn3D(object.value,data.vins[d.vin].vin);
    if('point' in d) {
      const p=data.risks[d.point];
      openSixPack(p.object_id,'point',p.point_id);
    }
    if('ticket' in d) showTicket(data.alerts[d.ticket]);
    if('day' in d || 'clear' in d) {
      tickets(ticketDays[d.day]);
      $('cqTickets').scrollIntoView({block:'nearest'});
    }
  };
  $('cockpitExport').onclick=()=>{
    if(!data) return;
    const safe=x=>typeof x==='string' && /^\s*[=+@-]/.test(x)?"'"+x:x;
    const scope=Array.from(sampleParams(object.value),([k,v])=>k+'='+v).join(' | ');
    const rows=data.objects.map(o=>[data.generated_at,scope,safe(o.brand),safe(o.project_code),safe(o.org_unit_name),safe(o.name),o.sample_count,
      o.valid_count,o.pass_count,o.avg_pass_rate,o.cii,o.eligible,o.cpk_ok_count,o.cpk_ok_rate,
      o.key_valid_count,o.key_pass_rate,o.pending_count,o.alert_count]);
    downloadCSV('尺寸质量驾驶舱.csv',['生成时间','样本参数','品牌','项目','车间/供应商','测量对象','VIN 数','有效实测','合格数','尺寸合格率%',
      'CII (mm)','Cpk 可计算点数','Cpk 达标点数','Cpk 达标率%','关键特性实测','关键特性合格率%','未结工单','关联工单'],rows);
  };
  function focus(id) {
    brand.value=''; project.value=''; orgUnit.value='';
    syncCascade(id);
  }
  return {enter,load,aggregate,focus};
};
