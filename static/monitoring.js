'use strict';
/* Bind after login. Per-view request counters prevent stale polling responses. */
window.createMonitoringView = function ({ $, state, currentUser, api, toast, esc, signedValue, refreshBadges }) {
  let revision;
  const monitorFields={poll_seconds:'setAndonInterval',outlier_mult:'setOutlierMult',
    run_length:'runLength',window_n:'capWindow',cpk_min:'capLimit',pass_min:'passLimit'};
  async function loadMonitorSettings() {
    $('monitorFields').disabled=true;
    try {
      const cfg=await api('/api/v1/monitoring');
      revision=cfg.rules_revision;
      for (const [key,id] of Object.entries(monitorFields)) $(id).value=cfg[key];
      $('ruleLevels').hidden=!cfg.run_severity;
      $('runSeverity').value=cfg.run_severity||'PURPLE';
      $('batchSeverity').value=cfg.batch_severity||'YELLOW';
      $('enableDelivery').checked=cfg.enabled;
      $('enableDelivery').disabled=!cfg.configured;
      const admin=currentUser().role_id==='admin' && currentUser().perms.manageRbac;
      $('monitorFields').disabled=!admin;
      $('channelHint').textContent=(cfg.configured?'服务端通道为 '+(cfg.channel||'Webhook')+'。':'通道未启用，演示环境不对外发送。')+(admin?'':' 仅系统管理员可修改。');
    } catch (err) { $('channelHint').textContent='监控配置读取失败'; }
  }

  // ==================== 7. 预警管理看板 ====================
  let dashboardRequest=0, pollTimer;
  function setAndon(on) {
    clearTimeout(pollTimer);
    state.andonMode=on;
    document.body.classList.toggle('andon-mode',on);
    $('btnToggleAndon').textContent=on?'退出安灯大屏':'安灯大屏全屏模式';
    if (!on && document.fullscreenElement) document.exitFullscreen().catch(()=>{});
    if (on) renderAlertsView();
  }

  function renderSignals(data) {
    const host=$('monitorSignals');
    const cfg=data.monitoring;
    host.replaceChildren();
    $('deliveryState').textContent=cfg?.enabled?'已启用':'未启用';
    for (const s of data.signals||[]) {
      const block=document.createElement('section');
      block.className='monitor-cell'+(s.low_pass || s.drift?.length || s.continuous.length || s.low_cpk.length?' warn':'');
      const name=data.object_names?.[s.object_id]||state.objects.find(o=>o.id===s.object_id)?.name||s.object_id;
      const line=(label,warning=false)=>{
        const row=document.createElement('div');
        row.textContent=row.title=label;
        if (warning) row.className='alert-value';
        block.append(row);
      };
      line(name+' · 最新 VIN '+s.vin);
      line(`单车合格率 ${s.pass_rate==null?'未测':s.pass_rate+'%'} · ${s.valid} 个有效点 · 下限 ${s.pass_min??cfg.pass_min}%`,s.low_pass);
      const run=s.scoped?'分层连续超差':'连续 '+cfg.run_length+' 台超差';
      const cpk=s.scoped?'分层 Cpk 退化':'近 '+cfg.window_n+' 台 Cpk < '+cfg.cpk_min;
      line(run+' · '+(s.run_eligible?s.continuous.length+' / '+s.run_eligible+' 点':'样本不足')+' '+
        s.runs.map(r=>r.code+' ('+r.n+' 台)').join(' '),s.continuous.length);
      line(cpk+' · '+(s.cpk_eligible?s.low_cpk.length+' / '+s.cpk_eligible+' 点':'暂无可计算测点')+' '+
        s.low_cpk.map(r=>r.code+' ('+r.n+' 台 '+r.cpk+' < '+r.limit+')').join(' '),s.low_cpk.length);
      if(s.drift_points) line('同向漂移 · '+(s.drift_eligible?s.drift.length+' / '+s.drift_eligible+' 点':'样本不足')+' '+
        s.drift.map(r=>r.code+' ('+r.n+' 台 '+signedValue(r.delta,4)+' mm)').join(' '),s.drift.length);
      host.append(block);
    }
  }

  const ruleNames={DRIFT:'同向漂移',SINGLE_OOT:'单点报警',CONSECUTIVE_OOT:'连续超差',LOW_CPK:'Cpk 退化',LOW_PASS:'单车合格率低',CPK_DROP:'Cpk 退化（旧单）'};
  const marksOutlier = a => ['SINGLE_OOT','CPK_DROP'].includes(a?.rule_type);

  function alertMetrics(a) {
    const hit=a.hits?.[0];
    if (hit && a.rule_type==='DRIFT') return [`连续 ${hit.window_n} 台 |Δ| ≥ ${hit.threshold} mm`,signedValue(hit.metric,6)+' mm'];
    if (hit && a.rule_type==='LOW_PASS') return [`< ${hit.threshold}%`,`${hit.metric.toFixed(2)}%`];
    if (hit && a.rule_type==='LOW_CPK') return [`Cpk < ${hit.threshold}`,String(Number(hit.metric.toPrecision(8)))];
    if (hit && a.rule_type==='CONSECUTIVE_OOT') return [`连续 ≥ ${hit.threshold} 台`,`${hit.window_n} 台超差`];
    return [`[${a.low_tol}, ${a.upp_tol}]`, a.deviation==null?'—':signedValue(a.deviation,3)+' mm'];
  }

  function renderRuleEvidence(hits) {
    if (!hits?.length) return '';
    return `<h4>触发记录（${hits.length}）</h4><div class="rule-evidence">${hits.map((h,i)=>`
      <details ${i===0?'open':''}><summary>${esc(h.detail)} ${h.changed?'<strong>样本已变化</strong>':''}</summary>
      <div>${esc(h.created_at)} · ${h.value_ids.length} 条实测</div>
      <div class="mono">${esc(h.vins.join(' / '))}</div></details>`).join('')}</div>`;
  }

  async function renderAlertsView() {
    const request=++dashboardRequest;
    clearTimeout(pollTimer);
    const q = new URLSearchParams({
      object_id: $('alertObjFilter').value || 'ALL',
      severity: $('alertSevFilter').value || 'ALL',
      rule_type: $('alertRuleFilter').value,
      status: $('alertStatusFilter').value || 'ALL',
      keyword: $('alertVinSearch').value || ''
    });
    if ($('alertBrandFilter')?.value && $('alertBrandFilter').value !== 'ALL') q.set('brand', $('alertBrandFilter').value);
    if ($('alertOrgTypeFilter')?.value && $('alertOrgTypeFilter').value !== 'ALL') q.set('org_unit_type', $('alertOrgTypeFilter').value);
    let data;
    try { data=await api(`/api/v1/alerts/dashboard?${q}`); }
    catch (err) {
      if (request!==dashboardRequest) return;
      $('andonClock').textContent='刷新失败 · 显示上次结果';
      if (state.andonMode) pollTimer=setTimeout(renderAlertsView,15000);
      return;
    }
    if (request!==dashboardRequest) return;
    const seconds=data.monitoring?.poll_seconds||30;
    $('andonClock').textContent=new Date().toLocaleTimeString()+' 更新'+(state.andonMode?' · 每 '+seconds+' 秒刷新':'');
    if (state.andonMode) pollTimer=setTimeout(renderAlertsView,seconds*1000);
    renderSignals(data);
    $('alertRuleFilter').hidden=!data.monitoring?.run_severity;
    state.alertsCache = data.alerts;
    const s = data.summary;
    $('alertSummaryBox').innerHTML = `
      <div style="display:flex;justify-content:space-between;flex-wrap:wrap;gap:12px">
        <div>
          <div style="font-weight:700;font-size:13px;margin-bottom:4px">报警工单 · 当前筛选结果</div>
          <div class="alert-summary-meta" style="font-size:12px">报警总数：<b class="mono">${s.total}</b> ｜ 待认领/升级：<b class="mono" style="color:#f87171">${s.open}</b> ｜ 已关闭：<b class="mono" style="color:#22c55e">${s.closed}</b></div>
        </div>
        <div>
          <div style="font-size:11.5px;font-weight:700;margin-bottom:2px">报警级别分布</div>
          <div class="severity-bar">
            <div class="sev-seg" style="width:${Math.max(15, s.yellow_pct)}%;background:#facc15;color:#0f172a">黄 ${s.yellow} (${s.yellow_pct}%)</div>
            <div class="sev-seg" style="width:${Math.max(15, s.red_pct)}%;background:#ef4444;color:#fff">红 ${s.red} (${s.red_pct}%)</div>
            <div class="sev-seg" style="width:${Math.max(15, s.purple_pct)}%;background:#9333ea;color:#fff">紫 ${s.purple} (${s.purple_pct}%)</div>
          </div>
        </div>
      </div>`;
    const sevLabels = { PURPLE: '紫色严重', RED: '红色超差', YELLOW: '黄色预警' };
    const statusLabels = {
      Open: '待认领', Escalated: '已升级', Acknowledged: '已认领', InDisposition: '处置中',
      PendingVerify: '待复核', Closed: '已关闭', Reopened: '已重开', FalsePositive: '误报归档'
    };
    $('alertTable').innerHTML = `<thead><tr><th>报警号</th><th>VIN</th><th>测点 / 对象</th><th>规则</th><th>公差 / 条件</th><th>实测 / 触发值</th><th>级别</th><th>聚合</th><th>状态</th><th>操作</th></tr></thead><tbody>` +
      data.alerts.map(a => {
        const sb = a.severity === 'PURPLE' ? 'badge-purple' : (a.severity === 'RED' ? 'badge-red' : 'badge-yellow');
        const stB = a.status === 'Closed' ? 'badge-green' : (['Open', 'Escalated', 'Reopened'].includes(a.status) ? 'badge-red' : (a.status === 'FalsePositive' ? 'badge-gray' : 'badge-blue'));
        const [limit,metric]=alertMetrics(a);
        const name=data.object_names?.[a.object_id]||state.objects.find(o=>o.id===a.object_id)?.name||a.object_id;
        return `<tr>
          <td class="mono" style="font-weight:700">${esc(a.id)}</td><td class="mono">${esc(a.vin)}</td>
          <td>${esc(a.feature)}<small>${esc(name)} · ${esc(a.area)}</small></td>
          <td>${esc(ruleNames[a.rule_type]||a.rule_type)}</td>
          <td class="mono">${esc(limit)}</td>
          <td class="mono" style="font-weight:800">${esc(metric)}</td>
          <td><span class="badge ${sb}">${sevLabels[a.severity] || esc(a.severity)}</span></td><td class="mono">×${a.repeat_count}</td>
          <td><span class="badge ${stB}">${statusLabels[a.status] || esc(a.status)}</span></td>
          <td><button class="btn btn-sm btn-primary" onclick="window.__openAlertDrawer('${a.id}')">处置闭环</button> ${a.point_id?`<button class="btn btn-sm" onclick="window.__jump3DPoint('${a.object_id}','${a.point_id}','point')">3D</button>`:''}</td>
        </tr>`;
      }).join('') + (data.alerts.length?'':'<tr><td colspan="10" style="text-align:center;color:#64748b;padding:24px">没有符合筛选条件的报警</td></tr>') + '</tbody>';
    const labels={LEGACY:'旧版未核实',PENDING:'等待回执',DELIVERED:'已送达',PUSH_FAILED:'发送失败'};
    $('webhookTable').innerHTML = '<thead><tr><th>ID</th><th>关联报警</th><th>通道</th><th>本轮尝试</th><th>状态</th><th>回执 / 错误</th><th>操作</th></tr></thead><tbody>'+
      (data.webhooks||[]).map(w=>`<tr><td>${w.id}</td><td>${esc(w.alert_id)}</td><td>${esc(w.channel)}</td>
        <td>${w.attempts}</td><td><span class="badge ${w.status==='DELIVERED'?'badge-green':w.status==='PUSH_FAILED'?'badge-red':'badge-gray'}">${labels[w.status] || esc(w.status)}</span></td>
        <td>${esc(w.last_error||w.receipt||'—')}</td><td>${w.status==='PUSH_FAILED' && data.monitoring?.enabled && currentUser().perms.ackAlert?
          `<button class="btn btn-sm btn-primary" onclick="window.__retryWebhook(${w.id})">重新入队</button>`:'—'}</td></tr>`).join('')+'</tbody>';
  }

  function openAlertDrawer(alertId) {
    const a = state.alertsCache.find(x => x.id === alertId);
    if (!a) return;
    const statusMap = {
      Open: '待认领', Escalated: '已升级', Acknowledged: '已认领', InDisposition: '处置中',
      PendingVerify: '待复核', Closed: '已关闭', Reopened: '已重开', FalsePositive: '误报归档'
    };
    $('alertDrawerTitle').textContent = `报警处置 — ${a.id} · ${statusMap[a.status] || a.status}`;
    let ctrl = '';
    if (['Open', 'Escalated'].includes(a.status)) {
      ctrl = `<button class="btn btn-primary" style="width:100%" onclick="window.__alertTransition('${a.id}','ack')">认领报警并进入处理</button>`;
    } else if (['Acknowledged','Reopened'].includes(a.status)) {
      ctrl = `<button class="btn btn-primary" onclick="window.__alertTransition('${a.id}','start_disposition')">开始处置</button>`;
    } else if (a.status === 'InDisposition') {
      ctrl = `
        <div id="alertOntologyBox"></div>
        <div class="form-group"><label>处置路径</label><select id="dispType"><option value="REWORK">现场返工 (Rework)</option><option value="REMEASURE">复测验证</option><option value="MRB">让步特采 (MRB — SoD审批)</option><option value="8D">升级外部 8D</option></select></div>
        <div style="display:grid;grid-template-columns:1fr 1fr;gap:8px">
          <div class="form-group"><label>尺寸失效模式（质量本体）</label><select id="dispFm"><option value="">（可选 · 自动匹配）</option></select></div>
          <div class="form-group"><label>标准根因（质量本体）</label><select id="dispRc"><option value="">（可选 · 从知识库选用）</option></select></div>
        </div>
        <div class="form-group"><label>标准遏制/纠正措施模板（质量本体）</label><select id="dispActTpl"><option value="">（可选 · 选用后自动填充下方措施）</option></select></div>
        <div class="form-group"><label>根因分析 *</label><input id="dispRoot" value="${esc(a.root_cause)}"/></div>
        <div class="form-group"><label>现场遏制措施 *</label><textarea id="dispAction" rows="2">${esc(a.action_note)}</textarea></div>
        <div class="form-group"><label>外部 8D 单号</label><input id="dispExt" value="${esc(a.external_ref_no)}"/></div>
        <div style="display:flex;gap:8px"><button class="btn btn-primary" style="flex:1" onclick="window.__alertTransition('${a.id}','submit_verify')">提交复核验证</button>
        <button class="btn btn-danger" onclick="window.__alertTransition('${a.id}','false_positive')">${marksOutlier(a)?'误报驳回并标飞点':'误报归档（保留实测）'}</button></div>`;
    } else if (a.status === 'PendingVerify') {
      ctrl = `
        <div id="alertOntologyBox"></div>
        <div style="background:#eff6ff;border:1px solid #bfdbfe;padding:10px;border-radius:6px;margin-bottom:10px;font-size:12px">
          <b>处置：</b>${esc(a.disposition_type)} ｜ 提交人：<span class="mono">${esc(a.submitted_by)}</span><br>
          ${a.failure_mode_code || a.root_cause_code ? `<b>本体归类：</b><span class="mono">${esc([a.failure_mode_code, a.root_cause_code, a.action_template_code].filter(Boolean).join(' → '))}</span><br>` : ''}
          <b>根因：</b>${esc(a.root_cause)}<br><b>措施：</b>${esc(a.action_note)}
        </div>
        <div style="display:flex;gap:8px"><button class="btn btn-success" style="flex:1" onclick="window.__alertTransition('${a.id}','close')">审核关闭 (Closed)</button>
        <button class="btn btn-danger" onclick="window.__alertTransition('${a.id}','reject_back')">驳回重改</button></div>`;
    } else if (a.status === 'Closed') {
      ctrl = `<div id="alertOntologyBox"></div>
        <div class="form-group"><label>反关闭重开原因 *</label><input id="reopenReason" placeholder="如：次日复检波动复发"/></div>
        <button class="btn btn-danger" style="width:100%" onclick="window.__alertTransition('${a.id}','reopen')">质量经理特权反关闭重开</button>`;
    } else {
      const note=marksOutlier(a)?'误报已归档，关联实测已标为飞点。':'误报已归档，保留原始实测。';
      ctrl = `<p>${note}</p><p>复核依据　${esc(a.action_note)}</p>`;
    }
    const perms = currentUser().perms;
    const canAct = ['Open','Escalated'].includes(a.status) ? perms.ackAlert :
      a.status === 'Closed' ? perms.reopenAlert :
      a.status === 'PendingVerify' && (a.severity === 'PURPLE' || a.disposition_type === 'MRB') ?
      perms.approveMrbClosePurple : perms.disposeAlert;
    if (!canAct) ctrl = '<p>当前账号仅可查看此报警。</p>';
    const [limit,metric]=alertMetrics(a);
    $('alertDrawerBody').innerHTML = `
      <div class="card" style="background:#f8fafc">
        <div><b>${esc(ruleNames[a.rule_type]||a.rule_type)} · ${esc(a.feature)}</b>
        <span class="badge ${a.severity==='PURPLE'?'badge-purple':a.severity==='RED'?'badge-red':'badge-yellow'}">${esc(a.severity)}</span></div>
        <div class="mono">${esc(a.vin)} · ${esc(a.batch_id)}</div>
        <div>${esc(limit)}　<b>${esc(metric)}</b></div>
        ${a.hits?.length?renderRuleEvidence(a.hits):`<small>${esc(a.rule_desc)}</small>`}
      </div>${ctrl}
      ${a.status === 'Closed' ? `<p>验证依据　${esc(a.verification_note || '旧单未记录')}</p>` : ''}
      <h4>关联实测事件</h4>
      <table class="data-table"><thead><tr><th>VIN / 批次</th><th>测点 / 序号</th><th>偏差</th><th>实测状态</th></tr></thead><tbody>
      ${(a.events || []).map(e => `<tr><td>${esc(e.vin)}<br>${esc(e.batch_id)}</td><td>${esc(e.point_code||a.feature)} / ${e.remeasure_seq}</td><td>${signedValue(e.deviation,3)}</td><td>${e.is_revoked?'已红冲':e.is_current===0?'已替代':e.is_outlier?'飞点':'有效'}</td></tr>`).join('')}</tbody></table>`;
    if ($('dispType') && a.disposition_type) $('dispType').value = a.disposition_type;
    $('alertDrawer').classList.add('open');

    // Hydrate Quality Ontology context (fixtures, impact chain, ranked FMEA recommendations)
    const ontoHost = $('alertOntologyBox');
    if (ontoHost) {
      api(`/api/v1/alerts/${encodeURIComponent(a.id)}/ontology-recommendations`).then(rec => {
        if (!$('alertDrawer').classList.contains('open')) return;
        const blocks = [];
        if (rec.fixtures?.length) {
          blocks.push(`<div style="margin-bottom:5px"><b style="color:#0f766e">受控工装夹具 / RPS：</b>${rec.fixtures.map(f => `<span class="badge badge-fixture" style="margin:1px 3px">${esc(f.code)} · ${esc(f.label)}</span>`).join('')}</div>`);
        }
        if (rec.impact_chain?.upstream?.length || rec.impact_chain?.downstream?.length) {
          const up = (rec.impact_chain.upstream || []).map(x => `${esc(x.name)}`).join('、');
          const dn = (rec.impact_chain.downstream || []).map(x => `${esc(x.name)}`).join('、');
          blocks.push(`<div style="margin-bottom:5px;color:#0369a1"><b>装配传导影响链：</b>${up ? `上游 [${up}] → ` : ''}<b>当前对象</b>${dn ? ` → 下游 [${dn}]` : ''}</div>`);
        }
        if (rec.recommendations?.length && a.status === 'InDisposition') {
          blocks.push(`<div class="onto-rec-title"><span>质量本体智能根因推荐（按历史闭环权重排序）</span><span style="font-weight:500;font-size:10.5px">点击一键回填</span></div>` +
            rec.recommendations.map((rc, idx) => {
              const topAct = rc.actions?.[0];
              return `<button type="button" class="onto-rec-chip" data-rec-idx="${idx}">
                <div style="display:flex;justify-content:space-between;align-items:center;gap:6px">
                  <b>${idx + 1}. ${esc(rc.label)}</b>
                  <span class="badge badge-purple">历史命中 ×${rc.hit_count}</span>
                </div>
                ${topAct ? `<div style="color:#475569;margin-top:2px">推荐对策：${esc(topAct.label)}</div>` : ''}
              </button>`;
            }).join(''));
        }
        ontoHost.innerHTML = blocks.length ? `<div class="onto-rec-box">${blocks.join('')}</div>` : '';

        // Populate standardized dropdowns in InDisposition
        const fmSel = $('dispFm'), rcSel = $('dispRc'), actSel = $('dispActTpl');
        if (fmSel) {
          fmSel.innerHTML = '<option value="">（可选）</option>' + (rec.catalogs?.failure_modes || []).map(x => `<option value="${esc(x.code)}">${esc(x.label)}</option>`).join('');
          fmSel.value = a.failure_mode_code || rec.suggested_failure_mode || '';
        }
        if (rcSel) {
          rcSel.innerHTML = '<option value="">（可选 · 从知识库选用）</option>' + (rec.catalogs?.root_causes || []).map(x => `<option value="${esc(x.code)}">${esc(x.label)}</option>`).join('');
          rcSel.value = a.root_cause_code || '';
          rcSel.onchange = () => {
            const hit = (rec.catalogs?.root_causes || []).find(x => x.code === rcSel.value);
            if (hit && $('dispRoot')) $('dispRoot').value = hit.label;
          };
        }
        if (actSel) {
          actSel.innerHTML = '<option value="">（可选 · 选用后自动填充下方措施）</option>' + (rec.catalogs?.action_templates || []).map(x => `<option value="${esc(x.code)}">${esc(x.label)}</option>`).join('');
          actSel.value = a.action_template_code || '';
          actSel.onchange = () => {
            const hit = (rec.catalogs?.action_templates || []).find(x => x.code === actSel.value);
            if (hit && $('dispAction')) $('dispAction').value = hit.label;
          };
        }
        ontoHost.querySelectorAll('[data-rec-idx]').forEach(btn => {
          btn.onclick = () => {
            const rc = rec.recommendations[Number(btn.dataset.recIdx)];
            if (!rc) return;
            if (fmSel && rec.suggested_failure_mode) fmSel.value = rec.suggested_failure_mode;
            if (rcSel) rcSel.value = rc.code;
            if ($('dispRoot')) $('dispRoot').value = rc.label;
            const act = rc.actions?.[0];
            if (act) {
              if (actSel) actSel.value = act.code;
              if ($('dispAction')) $('dispAction').value = act.label;
            }
            toast('已按质量本体经验回填标准根因与推荐措施', 'ok');
          };
        });
      }).catch(() => {});
    }
  }

  window.__openAlertDrawer = openAlertDrawer;
  window.__alertTransition = async (alertId, action) => {
    const body = { action };
    if (action === 'submit_verify') {
      body.disposition_type = $('dispType').value; body.root_cause = $('dispRoot').value;
      body.action_note = $('dispAction').value; body.external_ref_no = $('dispExt').value;
      if ($('dispFm')?.value) body.failure_mode_code = $('dispFm').value;
      if ($('dispRc')?.value) body.root_cause_code = $('dispRc').value;
      if ($('dispActTpl')?.value) body.action_template_code = $('dispActTpl').value;
    } else if (action === 'close') {
      body.verification_note = prompt('请输入复测结果或处置验证依据')?.trim();
      if (!body.verification_note) return;
    } else if (action === 'false_positive') {
      const alert=state.alertsCache.find(a=>a.id===alertId);
      body.reason = prompt(marksOutlier(alert)?'关联实测将标为飞点，请填写复核依据（至少 5 字）':'误报归档将保留全部实测，请填写复核依据（至少 5 字）')?.trim();
      if (!body.reason) return;
    }
    else if (action === 'reopen') body.reason = $('reopenReason')?.value || '';
    const updated = await api(`/api/v1/alerts/${encodeURIComponent(alertId)}/transition`, { method: 'POST', body });
    const ontoMsg = updated.ontology_reinforced ? `，已自动强化质量本体知识库（+${updated.ontology_reinforced} 条经验权重）` : '';
    toast(`报警 ${alertId} 已流转至 ${updated.status}${ontoMsg}`, 'ok');
    await renderAlertsView();
    refreshBadges();
    if (state.alertsCache.some(a=>a.id===alertId && a.status===updated.status)) openAlertDrawer(alertId);
    else $('alertDrawer').classList.remove('open');
  };
  window.__retryWebhook = async id => { await api(`/api/v1/webhooks/${id}/retry`, { method: 'POST' }); toast('已重新入队，等待通道回执', 'ok'); renderAlertsView(); };

  function bindMonitoring() {
    // Bind monitoring before navigation can be used during the initial 3D load.
    $('btnCloseAlertDrawer').addEventListener('click', () => $('alertDrawer').classList.remove('open'));
    const syncAlertObjOptions = () => {
      const bf = $('alertBrandFilter')?.value || 'ALL';
      const tf = $('alertOrgTypeFilter')?.value || 'ALL';
      const af = $('alertObjFilter');
      if (!af) return;
      const prev = af.value || 'ALL';
      const subset = (state.objects || []).filter(o =>
        (bf === 'ALL' || o.brand === bf) && (tf === 'ALL' || o.org_unit_type === tf)
      );
      af.innerHTML = `<option value="ALL">全部授权测量对象 (${subset.length})</option>` +
        subset.map(o => `<option value="${esc(o.id)}">[${esc(o.brand || '默认品牌')} · ${esc(o.org_unit_name || o.workshop)}] ${esc(o.name)}</option>`).join('');
      af.value = subset.some(o => o.id === prev) ? prev : 'ALL';
    };
    ['alertBrandFilter', 'alertOrgTypeFilter'].forEach(id => {
      if ($(id)) $(id).addEventListener('change', () => { syncAlertObjOptions(); renderAlertsView(); });
    });
    ['alertObjFilter', 'alertSevFilter', 'alertRuleFilter', 'alertStatusFilter'].forEach(id => $(id).addEventListener('change', () => renderAlertsView()));
    $('alertVinSearch').addEventListener('input', () => renderAlertsView());
    $('btnToggleAndon').addEventListener('click', () => {
      setAndon(!state.andonMode);
      if (state.andonMode && document.documentElement.requestFullscreen)
        document.documentElement.requestFullscreen().catch(()=>toast('浏览器未允许全屏，已开启窗口轮询'));
      else if (!state.andonMode) renderAlertsView();
    });
    document.addEventListener('fullscreenchange',()=>{
      if (!document.fullscreenElement && state.andonMode) { setAndon(false); renderAlertsView(); }
    });

    $('btnSaveAdminSettings').addEventListener('click', async () => {
      const body={enabled:$('enableDelivery').checked,rules_revision:revision};
      if (!$('ruleLevels').hidden) {
        body.run_severity=$('runSeverity').value;
        body.batch_severity=$('batchSeverity').value;
      }
      for (const [key,id] of Object.entries(monitorFields)) {
        if (!$(id).value || !$(id).checkValidity()) return toast('请核对监控参数范围','err');
        body[key]=Number($(id).value);
      }
      try {
        await api('/api/v1/monitoring',{method:'PUT',body});
        toast('监控规则已保存，飞点倍率将在下次上传时生效','ok');
        await loadMonitorSettings();
      } catch (err) { await loadMonitorSettings(); }
    });
  }
  return { bindMonitoring, loadMonitorSettings, renderAlertsView, setAndon, openAlertDrawer };
};
