'use strict';
window.createRuleCenter=function({byId:$,api,esc,state,toast,switchView}) {
  const selector=$('rcObject'), host=$('rcContent');
  const levels={global:'全局',vehicle:'车型',object:'测量对象',kpc:'对象内 KPC',area:'对象内区域',area_kpc:'区域 × KPC'};
  const order=Object.keys(levels);
  const severity={YELLOW:'黄色',RED:'红色',PURPLE:'紫色'};
  const groups=[
    ['单点分级',[
      ['warning_pct','黄色预警 ≥ (%)',1,100],['purple_pct','紫色严重超差 > (%)',100,1000]]],
    ['连续超差',[
      ['run_length','连续台数',2,10,1],['run_severity','升级级别',['RED','PURPLE']]]],
    ['过程能力与合格率',[
      ['window_n','Cpk 窗口（台）',5,100,1],['cpk_min','Cpk 下限',.0001,5],
      ['pass_min','单车合格率下限 (%)',0,100],['batch_severity','批次预警级别',['YELLOW','RED']]]],
    ['同向漂移',[
      ['drift_enabled','漂移预警',['off','on']],['drift_severity','预警级别',['YELLOW','RED','PURPLE']],
      ['drift_n','连续台数',3,100,1],['drift_delta','首尾差绝对值 ≥ (mm)',.000001,10000]]]
  ];
  const names={...severity,off:'关闭',on:'开启'};
  const fields=groups.flatMap(g=>g[1]);
  const format=v=>typeof v==='boolean'?(v?'开启':'关闭'):(names[v]||v);
  let info, request=0, level='object', area='', kpc='', savedDraft='', busy=false;
  const endpoint=()=>'/api/v1/alert-rules?'+new URLSearchParams({object_id:selector.value});
  const canSave=()=>info.editable.includes(level);
  const same=r=>r.level===level && r.area===area && r.kpc===kpc;
  const title=r=>[levels[r.level], r.level==='vehicle'?info.vehicle:'',r.area,r.kpc].filter(Boolean).join(' · ');
  const msg=t=>`<div class="cq-empty">${esc(t)}</div>`;
  function enter(id) {
    selector.replaceChildren();
    const groups=new Map();
    for(const o of state.objects) {
      const gKey=`${o.brand || '默认品牌'} · ${o.project_code} ${o.project_name || ''}`.trim();
      if(!groups.has(gKey)) groups.set(gKey,[]);
      groups.get(gKey).push(o);
    }
    for(const [label,list] of groups) {
      const og=document.createElement('optgroup');
      og.label=label;
      for(const o of list) og.appendChild(new Option(`[${o.org_unit_name || o.workshop}] ${o.name}`,o.id));
      selector.appendChild(og);
    }
    if(state.objects.some(o=>o.id===id)) selector.value=id;
    return load();
  }
  async function load() {
    const seq=++request;
    info=null;
    $('rcVersion').textContent='';
    if(!selector.value) {host.innerHTML=msg('暂无授权的测量对象');return;}
    host.innerHTML=msg('正在读取报警规则');
    try {
      const result=await api(endpoint());
      if(seq!==request) return;
      info=result;
      choose('object');
    } catch(e) { if(seq===request) host.innerHTML=msg('规则读取失败，点击刷新重试。'+e.message); }
  }

  function choose(next,a='',k='') {
    level=next;
    const source=info.points.map(p=>({area:p.area,kpc:p.kpc_level})).concat(info.profiles.filter(p=>p.level===level));
    const areas=Array.from(new Set(source.map(p=>p.area).filter(Boolean))).sort();
    area=level.includes('area')?(areas.includes(a)?a:areas[0]||''):'';
    const classes=Array.from(new Set(source.filter(p=>!area||p.area===area).map(p=>p.kpc).filter(Boolean))).sort();
    kpc=level.includes('kpc')?(classes.includes(k)?k:classes[0]||''):'';
    const opts=(list,val)=>list.map(x=>`<option ${val===x?'selected':''}>${esc(x)}</option>`).join('');
    const selected=info.profiles.find(same);
    const configured=info.profiles.map((p,i)=>`<button data-profile="${i}" class="${same(p)?'active':''}">
      ${esc(title(p))} · ${p.enabled?Object.keys(p.params).length+' 项':'已停用'}</button>`).join('');
    $('rcVersion').textContent='规则版本 '+info.revision;
    const global=level==='global';
    const missing=(level.includes('area')&&!area)||(level.includes('kpc')&&!kpc);
    const parent={...info.defaults};
    for(const lower of order.slice(1,order.indexOf(level))) {
      const row=info.profiles.find(r=>r.enabled && r.level===lower && (!r.area||r.area===area) && (!r.kpc||r.kpc===kpc));
      if(row) Object.assign(parent,row.params);
    }
    const field=([key,label,lo,hi,step])=>{
      const locked=key==='pass_min' && (area||kpc);
      const custom=global||Object.hasOwn(selected?.params||{},key);
      const value=custom&&!global?selected.params[key]:parent[key];
      const id='rc_'+key;
      const disabled=custom&&!locked?'':'disabled';
      const val=typeof value==='boolean'?(value?'on':'off'):String(value);
      const control=Array.isArray(lo)
        ? `<select class="select" aria-label="${label}" id="${id}" ${disabled}>${lo.map(x=>`<option value="${x}" ${x===val?'selected':''}>${names[x]}</option>`).join('')}</select>`
        : `<input class="input" aria-label="${label}" id="${id}" type="number" min="${lo}" max="${hi}" step="${step||'any'}" value="${val}" required ${disabled}/>`;
      return `<div class="rc-field"><label>${global?'':`<input type="checkbox" data-field="${key}" ${custom?'checked':''} ${locked?'disabled':''}/>`}
        ${key==='batch_severity'&&locked?'Cpk 预警级别':label}</label>${control}<small>${locked?'仅整车范围':global?(hi?lo+' 至 '+hi:'默认值'):'上级 '+format(parent[key])}</small></div>`;
    };
    const form=groups.map(([heading,items])=>`<div class="rc-section"><h4>${heading}</h4>
      <div class="rc-grid">${items.map(field).join('')}</div></div>`).join('');
    host.innerHTML=`<div class="cq-meta"><span>按字段逐级覆盖，右侧优先。未勾选的参数沿用上级，停用本层后保留配置。</span>
      <b>${canSave()?'管理员可保存':'仅可试算，保存需对应范围的管理员权限'}</b></div>
      <div id="rcLevels">${order.map(l=>`<button data-level="${l}" aria-pressed="${level===l}">${levels[l]}</button>`).join('')}</div>
      ${configured?'<div class="rc-existing">已配置 '+configured+'</div>':''}
      <div class="rc-layout">
        <section class="cq-panel">
          <header><h3>${esc(level==='vehicle'?info.vehicle:levels[level])} · 参数</h3>
          ${level.includes('area')?`<select class="select" aria-label="规则区域" id="rcArea">${opts(areas,area)}</select>`:''}
          ${level.includes('kpc')?`<select class="select" aria-label="规则 KPC" id="rcKpc">${opts(classes,kpc)}</select>`:''}
          ${global?'影响全部对象':`<label><input type="checkbox" id="rcEnabled" ${selected?.enabled===false?'':'checked'}/>启用本层</label>`}</header>
          ${missing?msg('该对象暂无可配置的区域或 KPC'):`<form id="rcForm">
            ${form}
            <footer><span id="rcStatus"></span><button class="btn" type="submit" id="rcPreview">试算最新 VIN</button>
            <button class="btn btn-primary" type="button" id="rcSave" disabled>保存规则</button></footer>
          </form>`}
        </section>
        <div id="rcResult" aria-live="polite"></div>
      </div>`;
    for(const b of host.querySelectorAll('[data-level]')) b.onclick=()=>choose(b.dataset.level,area,kpc);
    for(const b of host.querySelectorAll('[data-profile]')) b.onclick=()=>{
      const p=info.profiles[b.dataset.profile]; choose(p.level,p.area,p.kpc);
    };
    if($('rcArea')) $('rcArea').onchange=e=>choose(level,e.target.value,kpc);
    if($('rcKpc')) $('rcKpc').onchange=e=>choose(level,area,e.target.value);
    if(missing) {++request;return;}
    for(const b of host.querySelectorAll('[data-field]')) {
      const control=$('rc_'+b.dataset.field);
      control.setAttribute('aria-label',b.parentElement.textContent.trim());
      b.onchange=()=>{
        control.disabled=!b.checked;
        if(!b.checked) {
          const inherited=parent[b.dataset.field];
          control.value=typeof inherited==='boolean'?(inherited?'on':'off'):String(inherited);
        }
        invalidate();
      };
    }
    $('rcForm').oninput=invalidate;
    if(!global) $('rcEnabled').onchange=invalidate;
    $('rcForm').onsubmit=e=>{e.preventDefault();preview();};
    $('rcSave').onclick=save;
    preview();
  }

  function invalidate() {
    ++request;
    savedDraft='';
    $('rcSave').disabled=true;
    $('rcStatus').textContent='参数有变化，请重新试算';
    $('rcResult').innerHTML=msg('点击「试算最新 VIN」核对生效参数和预警信号');
  }
  function draft() {
    const params={};
    for(const [key] of fields) {
      const input=$('rc_'+key);
      if(input.disabled) continue;
      params[key]=key==='drift_enabled'?input.value==='on':input.type==='number'?Number(input.value):input.value;
    }
    return {level,area,kpc,vehicle:info.vehicle,revision:info.revision,params,enabled:$('rcEnabled')?.checked??true};
  }
  async function preview() {
    const seq=++request, body=draft();
    $('rcSave').disabled=true;
    $('rcResult').innerHTML=msg('正在试算当前测量对象');
    $('rcStatus').textContent='试算中';
    try {
      const result=await api(endpoint(),{method:'POST',body});
      if(seq!==request) return;
      savedDraft=JSON.stringify(body);
      renderResult(result);
      const previous=level==='global'?info.defaults:info.profiles.find(same)?.params||{};
      const changed=JSON.stringify(Object.entries(previous).sort())!==JSON.stringify(Object.entries(body.params).sort())
        || (body.enabled!==(info.profiles.find(same)?.enabled??true) && Object.keys(body.params).length);
      $('rcStatus').textContent=!changed?'当前已保存配置':!canSave()?'试算完成 · 未保存':
        Object.keys(body.params).length?'试算完成 · 未保存':'保存将恢复上级规则';
      $('rcSave').disabled=!canSave()||!changed;
    } catch(e) {
      if(seq===request) {
        $('rcStatus').textContent='试算失败';
        $('rcResult').innerHTML=msg(e.message);
      }
    }
  }

  function renderResult(result) {
    const sig=result.signal;
    const stat=(label,n)=>`<div><span>${label}</span><b>${n??'—'}</b></div>`;
    const numbers=stat('单点',sig?.single.length)+stat('连续超差',sig?.continuous.length)+stat('Cpk 退化',sig?.low_cpk.length)+
      stat('同向漂移',sig?.drift.length);
    const item=(type,r)=>`<tr><td>${esc(type)}</td><td>${esc(r.code)}</td><td>${esc(r.metric)}</td></tr>`;
    const lines=sig?[
      ...sig.drift.map(r=>item('同向漂移',{code:r.code,metric:r.n+' 台 · '+Number(r.delta.toPrecision(6))+' mm'})),
      ...sig.runs.map(r=>item('连续超差',{code:r.code,metric:r.n+' 台'})),
      ...sig.low_cpk.map(r=>item('Cpk 退化',{code:r.code,metric:r.cpk+' < '+r.limit})),
      ...sig.single.map(r=>item('单点',{code:r.code,metric:severity[r.severity]}))
    ].join(''):'';
    const combos=result.combinations.map(c=>{
      const r=c.effective;
      const hint=fields.map(([key,name])=>name+' '+format(r[key])+'（'+levels[r.sources[key]]+'）').join('\n');
      return `<tr title="${esc(hint)}"><td>${esc(c.area)} · ${esc(c.kpc)}</td><td>${c.count}</td>
        <td>${r.warning_pct} / ${r.purple_pct}</td><td>${r.run_length} 台</td><td>${r.window_n} 台 / ${r.cpk_min}</td>
        <td>${r.drift_enabled?r.drift_n+' 台 / '+r.drift_delta+' mm':'关闭'}</td></tr>`;
    }).join('');
    $('rcResult').innerHTML=`<section class="cq-panel"><header><h3>所选范围 · 最新 VIN 试算</h3>
      <span>${esc(sig?.vin||'暂无实测')}</span></header>
      <div class="rc-stats">${numbers}</div>
      <p>整车合格率 <b class="${sig?.low_pass?'cq-risk':''}">${sig?.pass_rate==null?'—':sig.pass_rate+'%'}</b>　下限 ${result.object_rules.pass_min}%
      ${sig?.low_pass?' · 低于下限':''}　漂移可判定 ${sig?.drift_eligible||0} / ${sig?.drift_points||0} 点</p>
      ${lines?'<div class="cq-wrap"><table><tbody>'+lines+'</tbody></table></div>':'<p>'+(sig?'无测点命中，缺测或样本不足时不触发。':'暂无实测，可先配置规则。')+'</p>'}
    </section>
    <section class="cq-panel"><header><h3>所选范围 · 生效参数</h3><span>${result.matched} 点 · 悬停查看来源</span></header>
      <div class="cq-wrap"><table><thead><tr><th>区域 / KPC</th><th>点数</th><th>黄 / 紫 (%)</th><th>连续</th><th>窗口 / Cpk</th><th>漂移</th></tr></thead>
      <tbody>${combos||'<tr><td colspan="6">无匹配测点</td></tr>'}</tbody></table></div>
    </section>
    <div class="rc-help">试算按当前对象最新 VIN 取样，测点信号仅列所选范围，单车合格率始终按整车计算。试算不建单、不推送。保存后实时信号立即更新，历史数据不补单。<br>
    单点超过公差即为红色或紫色。漂移要求偏差连续严格递增或递减，且首尾差绝对值达到阈值。相等、缺测或飞点中断趋势。</div>`;
  }

  async function save() {
    if(busy || !canSave() || savedDraft!==JSON.stringify(draft())) return;
    const seq=++request, body=draft();
    busy=true;
    $('rcSave').disabled=true;
    host.inert=true;
    $('rcRefresh').disabled=selector.disabled=true;
    try {
      const result=await api(endpoint(),{method:'PUT',body});
      toast('规则已保存，历史数据不补单','ok');
      if(seq===request) {info=result;choose(level,area,kpc);}
    } catch(e) {
      if(seq===request) $('rcStatus').textContent='保存失败，请刷新核对';
    } finally {
      busy=false;
      host.inert=false;
      $('rcRefresh').disabled=selector.disabled=false;
    }
  }

  selector.onchange=load;
  $('rcRefresh').onclick=load;
  $('rcFromAlerts').onclick=()=>switchView('view_rules',$('alertObjFilter').value==='ALL'?state.activeObjectId:$('alertObjFilter').value);
  $('rcFromSettings').onclick=()=>switchView('view_rules');
  $('rcAlerts').onclick=()=>{
    $('alertObjFilter').value=selector.value;
    for(const id of ['alertSevFilter','alertRuleFilter','alertStatusFilter']) $(id).value='ALL';
    $('alertVinSearch').value='';
    switchView('view_alerts');
  };
  return {enter};
};
