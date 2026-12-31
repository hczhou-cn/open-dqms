/* DQMS P0 & P1 Engineering Suite Frontend Controller:
 * - view_attribution: Cross-Process BOM Error Contribution + Forward Drift Forecast
 * - view_msa: AIAG Gauge R&R & OEM-vs-Supplier Bilateral Bias Verification
 * - view_governance: Process Event Log + Immutable Baseline Version Lock
 */
(function (global) {
  'use strict';

  const EVENT_TYPES = [
    ['DIE_CHANGE', '换模 / 模芯维护'],
    ['COIL_BATCH', '钢卷 / 材料换批'],
    ['FIXTURE_ADJUST', '夹具 / 定位销调整'],
    ['ELECTRODE_DRESS', '焊枪电极修磨 / 更换'],
    ['PM_MAINT', '设备保养 / 标定'],
    ['PROCESS_PARAM', '工艺参数调整'],
    ['SUPPLIER_LOT', '外协件换批'],
    ['OTHER', '其他现场变更'],
  ];

  const BOM_REL_TYPES = [
    ['DIRECT_TRANSFER', '直接几何传递'],
    ['DATUM_RPS', '主定位基准 (RPS) 传递'],
    ['STACKUP', '公差链叠加传递'],
    ['MATING_GAP', '配合间隙 / 面差关联'],
  ];

  const RISK_LABELS = {
    IMMINENT: { label: '紧急预警 (≤5台)', cls: 'badge-red' },
    WARNING: { label: '漂移预警 (6~18台)', cls: 'badge-yellow' },
    ALREADY_OOT: { label: '已超差恶化', cls: 'badge-purple' },
    WATCH: { label: '缓慢漂移关注', cls: 'badge-blue' },
    STABLE: { label: '趋势受控', cls: 'badge-green' },
  };

  const VERDICT_LABELS = {
    PASS: { label: '合格 (PASS)', cls: 'badge-green' },
    MARGINAL: { label: '临界 (MARGINAL)', cls: 'badge-yellow' },
    FAIL: { label: '不合格 (FAIL)', cls: 'badge-red' },
  };

  const SEG_COLORS = ['#007a87', '#0284c7', '#7c3aed', '#d97706', '#059669'];

  global.createMetrologyAdvanced = function createMetrologyAdvanced(ctx) {
    const { byId: $, api, esc, state, currentUser, toast, switchView, sampleParams } = ctx;

    const local = {
      attrTab: 'bom',
      govTab: 'events',
      bomParentObjId: '',
      fcObjId: '',
      msaObjId: 'ALL',
      msaSelectedId: '',
      govObjId: '',
      evtTypeFilter: 'ALL',
      bomTreeCache: null,
      msaListCache: [],
      pointsCache: {},
    };

    function populateObjSelect(sel, selectedId, includeAll = false) {
      if (!sel) return '';
      const objs = state.objects || [];
      let html = includeAll ? '<option value="ALL">全部测量对象</option>' : '';
      html += objs.map(o => `<option value="${esc(o.id)}">${esc(o.project_code)} · ${esc(o.name)} (${esc(o.org_unit_name || o.workshop)})</option>`).join('');
      sel.innerHTML = html;
      const valid = includeAll && selectedId === 'ALL'
        ? 'ALL'
        : (objs.some(o => o.id === selectedId) ? selectedId : (objs[0]?.id || ''));
      sel.value = valid;
      return valid;
    }

    async function loadPointsFor(objectId) {
      if (!objectId) return [];
      if (local.pointsCache[objectId]) return local.pointsCache[objectId];
      const res = await api(`/api/v1/org-objects/${encodeURIComponent(objectId)}/points`).catch(() => ({ points: [] }));
      local.pointsCache[objectId] = res.points || [];
      return local.pointsCache[objectId];
    }

    // =========================================================================
    // VIEW A: 跨工序定责与漂移预警 (view_attribution)
    // =========================================================================
    async function enterAttribution(subtab) {
      if (subtab) local.attrTab = subtab;
      const objs = state.objects || [];
      if (!local.bomParentObjId || !objs.some(o => o.id === local.bomParentObjId)) {
        local.bomParentObjId = state.activeObjectId || objs[0]?.id || '';
      }
      if (!local.fcObjId || !objs.some(o => o.id === local.fcObjId)) {
        local.fcObjId = state.activeObjectId || objs[0]?.id || '';
      }
      document.querySelectorAll('#attrSubtabs .ma-subtab').forEach(b => {
        b.classList.toggle('active', b.dataset.subtab === local.attrTab);
      });
      $('attrBomPane').style.display = local.attrTab === 'bom' ? 'block' : 'none';
      $('attrForecastPane').style.display = local.attrTab === 'forecast' ? 'block' : 'none';
      if (local.attrTab === 'bom') {
        await renderBomAttribution();
      } else {
        await renderDriftForecast();
      }
    }

    function renderBomNodeHTML(node) {
      const isAct = node.id === local.bomParentObjId;
      const unitTag = node.org_unit_type === 'SUPPLIER' ? '外协' : '厂内';
      return `
        <div class="bom-tree-node ${isAct ? 'active' : ''}" data-bom-obj="${esc(node.id)}">
          <div class="bom-node-head">
            <span class="bom-node-title">${esc(node.name)}</span>
            <span class="badge ${node.link_count ? 'badge-blue' : 'badge-gray'}">${node.link_count} 条传递链</span>
          </div>
          <div class="bom-node-meta mono">${esc(node.project_code)} · [${unitTag}] ${esc(node.org_unit_name)} · ${node.point_count} 测点</div>
        </div>
        ${(node.children && node.children.length) ? `<div class="bom-tree-children">${node.children.map(renderBomNodeHTML).join('')}</div>` : ''}
      `;
    }

    async function renderBomAttribution() {
      const treeHost = $('bomTreeBody');
      const resultHost = $('bomAttrBody');
      if (!treeHost || !resultHost) return;
      treeHost.innerHTML = '<div style="padding:12px;color:#64748b">正在加载 BOM 装配结构树...</div>';
      resultHost.innerHTML = '<div style="padding:18px;color:#64748b">正在计算跨工序误差贡献拆解...</div>';

      const [tree, attr] = await Promise.all([
        api('/api/v1/bom/tree'),
        api(`/api/v1/analytics/bom-attribution?parent_object_id=${encodeURIComponent(local.bomParentObjId)}&${sampleParams(local.bomParentObjId)}`),
      ]);
      local.bomTreeCache = tree;

      treeHost.innerHTML = (tree.roots && tree.roots.length)
        ? tree.roots.map(renderBomNodeHTML).join('')
        : '<div style="padding:12px;color:#64748b">暂无测量对象</div>';

      treeHost.querySelectorAll('[data-bom-obj]').forEach(el => {
        el.onclick = () => {
          local.bomParentObjId = el.dataset.bomObj;
          renderBomAttribution();
        };
      });

      const items = attr.items || [];
      const pObj = attr.parent_object || {};
      const canEdit = !!currentUser()?.perms?.editMasterData;

      let html = `
        <div class="card" style="margin-bottom:10px">
          <div class="card-title" style="margin-bottom:6px">
            <span>当前分析总成：${esc(pObj.name || local.bomParentObjId)} <span class="mono" style="font-size:11px;color:#64748b">(${esc(pObj.org_unit_name || '')})</span></span>
            <div style="display:flex;gap:6px">
              ${canEdit ? '<button class="btn btn-sm btn-primary" id="btnAddBomLink">+ 新增跨工序传递链</button>' : ''}
              <button class="btn btn-sm" id="btnRefreshBomAttr">重新计算</button>
            </div>
          </div>
          <div style="font-size:12px;color:#475569">
            基于标准化多元回归与方差贡献拆解（Pratt 权重分解），量化上游零件来料波动与本工序夹具/装配残差占比，结合质量本体与工艺变更事件输出数据定责依据。
          </div>
        </div>
      `;

      if (!items.length) {
        html += `
          <div class="card" style="text-align:center;padding:28px;color:#64748b">
            <div style="font-size:13px;font-weight:600;color:#334155;margin-bottom:6px">当前测量对象尚未配置上游零件特征传递链</div>
            <div style="font-size:12px;margin-bottom:12px">请选择左侧已标注传递链的总成对象（如 <b>BIW 白车身总成</b> 或 <b>APEX-FVS-EXT 整车外观间隙面差</b>），或点击上方按钮新增上下游测点关联。</div>
          </div>`;
      } else {
        html += items.map(it => {
          const spc = it.parent_spc || {};
          const segs = it.contributions.map((c, idx) =>
            `<div class="attr-bar-seg" style="width:${Math.max(c.contribution_pct, 4)}%;background:${SEG_COLORS[idx % SEG_COLORS.length]}" title="${esc(c.child_obj_name)} · ${esc(c.child_point_code)}: ${c.contribution_pct}%">${c.contribution_pct >= 9 ? `${c.contribution_pct}%` : ''}</div>`
          ).join('');
          const resSeg = `<div class="attr-bar-seg residual" style="width:${Math.max(it.current_station_residual_pct, 4)}%" title="本工序夹具/焊接/装配残差: ${it.current_station_residual_pct}%">${it.current_station_residual_pct >= 10 ? `本工序 ${it.current_station_residual_pct}%` : ''}</div>`;
          const ownerCls = it.owner_tag === '上游件主导' ? 'badge-red' : (it.owner_tag === '上下游共同作用' ? 'badge-yellow' : 'badge-blue');

          return `
            <div class="attr-card">
              <div class="attr-card-head">
                <div>
                  <div style="display:flex;align-items:center;gap:6px;flex-wrap:wrap">
                    <b class="mono" style="font-size:13.5px;color:#0f172a">${esc(it.parent_point_code)}</b>
                    <span class="badge badge-gray">${esc(it.parent_kpc)}</span>
                    <span class="badge ${ownerCls}">${esc(it.owner_tag)}</span>
                    <span class="mono" style="font-size:11px;color:#64748b">${esc(it.parent_area)} · ${esc(it.parent_point_desc)}</span>
                  </div>
                  <div class="mono" style="font-size:11px;color:#475569;margin-top:4px">
                    Cpk=${spc.cpk ?? '—'} ｜ Mean=${spc.mean ?? '—'}mm ｜ Last1=${spc.last1 ?? '—'}mm ｜ 解释度 R²=${(it.r_squared * 100).toFixed(1)}% ｜ 样本 N=${it.n_aligned} (${esc(it.align_mode)})
                  </div>
                </div>
                <div style="display:flex;gap:5px">
                  <button class="btn btn-sm" data-attr-3d="${esc(it.parent_object_id)}" data-attr-pt="${esc(it.parent_point_id)}">定位 3D</button>
                  <button class="btn btn-sm" data-attr-6p="${esc(it.parent_object_id)}" data-attr-pt="${esc(it.parent_point_id)}">六合图</button>
                </div>
              </div>

              <div class="attr-bar-track">${segs}${resSeg}</div>
              <div style="display:flex;justify-content:space-between;font-size:11px;color:#475569;margin-bottom:6px">
                <span>上游输入累计贡献：<b class="mono" style="color:#007a87">${it.upstream_total_pct}%</b></span>
                <span>本工序夹具/装配残差：<b class="mono" style="color:#334155">${it.current_station_residual_pct}%</b></span>
              </div>

              <div class="attr-verdict">${esc(it.verdict)}</div>

              <table class="data-table" style="margin-top:6px">
                <thead>
                  <tr>
                    <th>上游来源 (车间/外协)</th>
                    <th>上游测点</th>
                    <th>传递关系</th>
                    <th>相关系数 r</th>
                    <th>贡献占比</th>
                    <th>上游 Cpk / Last1</th>
                    <th>操作</th>
                  </tr>
                </thead>
                <tbody>
                  ${it.contributions.map((c, idx) => `
                    <tr>
                      <td>
                        <span style="display:inline-block;width:8px;height:8px;background:${SEG_COLORS[idx % SEG_COLORS.length]};margin-right:5px"></span>
                        <b>${esc(c.child_obj_name)}</b>
                        <div style="font-size:10.5px;color:#64748b">${esc(c.child_unit)}</div>
                      </td>
                      <td class="mono"><b>${esc(c.child_point_code)}</b><div style="font-size:10.5px;color:#64748b;font-family:var(--sans)">${esc(c.child_point_desc)}</div></td>
                      <td><span class="badge badge-gray">${esc(c.relation_label)}</span></td>
                      <td class="mono" style="font-weight:700;color:${Math.abs(c.pearson_r) >= 0.5 ? '#007a87' : '#475569'}">${c.pearson_r >= 0 ? '+' : ''}${c.pearson_r.toFixed(3)}</td>
                      <td class="mono" style="font-weight:700">${c.contribution_pct}%</td>
                      <td class="mono">${c.child_cpk ?? '—'} / ${c.child_last1 ?? '—'}mm</td>
                      <td>
                        <button class="btn btn-sm" data-attr-3d="${esc(c.child_object_id)}" data-attr-pt="${esc(c.child_point_id)}">看上游 3D</button>
                        ${canEdit ? `<button class="btn btn-sm btn-danger" data-del-bom-link="${esc(c.link_id)}" style="margin-left:4px">解绑</button>` : ''}
                      </td>
                    </tr>
                  `).join('')}
                </tbody>
              </table>

              ${(it.ontology_evidence.length || it.parent_events.length) ? `
                <div class="attr-tag-row">
                  ${it.ontology_evidence.map(ev => `<span class="attr-chip">本体基准：${esc(ev)}</span>`).join('')}
                  ${it.parent_events.map(ev => `<span class="attr-chip" style="border-color:#007a87;color:#007a87">工艺事件：[${esc(ev.short_label)}] ${esc(ev.title)} (${esc(ev.event_time.slice(5, 16))})</span>`).join('')}
                </div>
              ` : ''}
            </div>
          `;
        }).join('');
      }

      resultHost.innerHTML = html;
      $('btnRefreshBomAttr')?.addEventListener('click', () => renderBomAttribution());
      $('btnAddBomLink')?.addEventListener('click', openAddBomLinkModal);
      resultHost.querySelectorAll('[data-attr-3d]').forEach(b => {
        b.onclick = () => window.__jump3DPoint?.(b.dataset.attr3d, b.dataset.attrPt, 'point');
      });
      resultHost.querySelectorAll('[data-attr-6p]').forEach(b => {
        b.onclick = () => window.__jumpSix?.(b.dataset.attr6p, 'point', b.dataset.attrPt);
      });
      resultHost.querySelectorAll('[data-del-bom-link]').forEach(b => {
        b.onclick = async () => {
          if (!confirm('确认解除该跨工序测点传递关联？')) return;
          await api(`/api/v1/bom/links/${encodeURIComponent(b.dataset.delBomLink)}`, { method: 'DELETE' });
          toast('已解除跨工序传递关联', 'ok');
          renderBomAttribution();
        };
      });
    }

    async function openAddBomLinkModal() {
      const objs = state.objects || [];
      const parentObj = objs.find(o => o.id === local.bomParentObjId) || objs[0];
      const otherObjs = objs.filter(o => o.id !== parentObj.id);
      const defaultChild = otherObjs[0] || parentObj;
      const [pPts, cPts] = await Promise.all([loadPointsFor(parentObj.id), loadPointsFor(defaultChild.id)]);

      $('modalTitle').textContent = `新增跨工序特征传递链 — ${parentObj.name}`;
      $('modalBody').innerHTML = `
        <div class="form-group">
          <label>下游总成测点 (${esc(parentObj.name)})</label>
          <select id="bomLinkParentPt" class="select" style="width:100%">
            ${pPts.slice(0, 120).map(p => `<option value="${esc(p.id)}">${esc(p.point_code)} · ${esc(p.area)} · ${esc(p.feature_desc)}</option>`).join('')}
          </select>
        </div>
        <div class="form-group">
          <label>上游零件 / 分总成测量对象</label>
          <select id="bomLinkChildObj" class="select" style="width:100%">
            ${objs.map(o => `<option value="${esc(o.id)}" ${o.id === defaultChild.id ? 'selected' : ''}>${esc(o.project_code)} · ${esc(o.name)} (${esc(o.org_unit_name)})</option>`).join('')}
          </select>
        </div>
        <div class="form-group">
          <label>上游来源测点</label>
          <select id="bomLinkChildPt" class="select" style="width:100%">
            ${cPts.slice(0, 120).map(p => `<option value="${esc(p.id)}">${esc(p.point_code)} · ${esc(p.area)} · ${esc(p.feature_desc)}</option>`).join('')}
          </select>
        </div>
        <div class="form-group">
          <label>误差传递机理</label>
          <select id="bomLinkRel" class="select" style="width:100%">
            ${BOM_REL_TYPES.map(([k, v]) => `<option value="${k}">${esc(v)}</option>`).join('')}
          </select>
        </div>
        <div class="form-group">
          <label>工程传递说明（可选）</label>
          <input id="bomLinkNotes" class="input" style="width:100%" placeholder="如：压铸件铆接法兰 Y 向误差传递至侧围窗框" />
        </div>
        <button class="btn btn-primary" id="btnSaveBomLink" style="width:100%">保存关联并重算误差贡献</button>
      `;
      $('modalDrawer').classList.add('open');

      $('bomLinkChildObj').onchange = async () => {
        const pts = await loadPointsFor($('bomLinkChildObj').value);
        $('bomLinkChildPt').innerHTML = pts.slice(0, 120).map(p => `<option value="${esc(p.id)}">${esc(p.point_code)} · ${esc(p.area)} · ${esc(p.feature_desc)}</option>`).join('');
      };
      $('btnSaveBomLink').onclick = async () => {
        try {
          await api('/api/v1/bom/links', {
            method: 'POST',
            body: {
              parent_object_id: parentObj.id,
              parent_point_id: $('bomLinkParentPt').value,
              child_object_id: $('bomLinkChildObj').value,
              child_point_id: $('bomLinkChildPt').value,
              relation_type: $('bomLinkRel').value,
              notes: $('bomLinkNotes').value.trim(),
            },
          });
          $('modalDrawer').classList.remove('open');
          toast('跨工序传递链已建立', 'ok');
          renderBomAttribution();
        } catch (err) {
          toast(err.message || '保存失败', 'err');
        }
      };
    }

    function renderForecastSparklineSVG(hist, fcVals, upp, low, tolType) {
      const hPts = hist || [];
      const fPts = fcVals || [];
      const all = [...hPts, ...fPts];
      if (!all.length) return '';
      const w = 168, h = 36, padX = 4, padY = 4;
      const hasU = tolType !== 'UNILATERAL_LOWER', hasL = tolType !== 'UNILATERAL_UPPER';
      const maxY = Math.max(...all, hasU ? upp * 1.15 : -999, 0.15);
      const minY = Math.min(...all, hasL ? low * 1.15 : 999, -0.15);
      const span = Math.max(0.05, maxY - minY);
      const total = Math.max(2, hPts.length + fPts.length);
      const sx = i => padX + (i / (total - 1)) * (w - padX * 2);
      const sy = v => padY + ((maxY - v) / span) * (h - padY * 2);
      const hPoly = hPts.map((v, i) => `${sx(i).toFixed(1)},${sy(v).toFixed(1)}`).join(' ');
      const fPoly = fPts.length && hPts.length
        ? [`${sx(hPts.length - 1).toFixed(1)},${sy(hPts[hPts.length - 1]).toFixed(1)}`, ...fPts.map((v, i) => `${sx(hPts.length + i).toFixed(1)},${sy(v).toFixed(1)}`)].join(' ')
        : '';
      return `<svg class="fc-sparkline" viewBox="0 0 ${w} ${h}">
        ${hasU ? `<line x1="${padX}" y1="${sy(upp).toFixed(1)}" x2="${w - padX}" y2="${sy(upp).toFixed(1)}" stroke="#dc2626" stroke-width="0.9" stroke-dasharray="2,2"/>` : ''}
        ${hasL ? `<line x1="${padX}" y1="${sy(low).toFixed(1)}" x2="${w - padX}" y2="${sy(low).toFixed(1)}" stroke="#dc2626" stroke-width="0.9" stroke-dasharray="2,2"/>` : ''}
        <line x1="${padX}" y1="${sy(0).toFixed(1)}" x2="${w - padX}" y2="${sy(0).toFixed(1)}" stroke="#94a3b8" stroke-width="0.6"/>
        <polyline fill="none" stroke="#1d4ed8" stroke-width="1.3" points="${hPoly}"/>
        ${fPoly ? `<polyline fill="none" stroke="#d97706" stroke-width="1.5" stroke-dasharray="3,2" points="${fPoly}"/>` : ''}
      </svg>`;
    }

    async function renderDriftForecast() {
      const sel = $('fcObjSelect');
      local.fcObjId = populateObjSelect(sel, local.fcObjId, false);
      const host = $('fcBody');
      if (!host || !local.fcObjId) return;
      host.innerHTML = '<div style="padding:18px;color:#64748b">正在扫描测点加权趋势与 EWMA 外推...</div>';
      const data = await api(`/api/v1/analytics/drift-forecast?object_id=${encodeURIComponent(local.fcObjId)}&${sampleParams(local.fcObjId)}`);
      const s = data.summary || {};
      $('fcKpiRow').innerHTML = `
        <div class="ma-kpi danger"><div class="ma-kpi-label">紧急预警 (≤5台触线)</div><div class="ma-kpi-val">${s.IMMINENT || 0}</div><div class="ma-kpi-sub">建议立即排查定位/模温</div></div>
        <div class="ma-kpi warn"><div class="ma-kpi-label">漂移预警 (6~18台)</div><div class="ma-kpi-val">${s.WARNING || 0}</div><div class="ma-kpi-sub">列入班次预防性点检</div></div>
        <div class="ma-kpi danger"><div class="ma-kpi-label">已超差恶化</div><div class="ma-kpi-val">${s.ALREADY_OOT || 0}</div><div class="ma-kpi-sub">需优先闭环处置</div></div>
        <div class="ma-kpi"><div class="ma-kpi-label">缓慢漂移关注</div><div class="ma-kpi-val">${s.WATCH || 0}</div><div class="ma-kpi-sub">19~35 台趋势跟踪</div></div>
        <div class="ma-kpi ok"><div class="ma-kpi-label">趋势受控测点</div><div class="ma-kpi-val">${s.STABLE || 0}</div><div class="ma-kpi-sub">样本 N=${data.sample_count}</div></div>
      `;

      const items = data.items || [];
      if (!items.length) {
        host.innerHTML = '<div class="card" style="padding:20px;color:#16a34a;font-weight:600">当前样本窗口内所有测点趋势平稳，未检测到临近超差的持续单向漂移。</div>';
        return;
      }

      host.innerHTML = `
        <div class="card">
          <table class="data-table">
            <thead>
              <tr>
                <th>风险等级</th>
                <th>测点编码 / 区域</th>
                <th>漂移速率 (mm/台)</th>
                <th>预计触线余量</th>
                <th>实测 + 外推走势 (蓝实/橙虚)</th>
                <th>邻近工艺变更事件</th>
                <th>操作</th>
              </tr>
            </thead>
            <tbody>
              ${items.map(it => {
                const fc = it.forecast;
                const rl = RISK_LABELS[fc.risk_level] || RISK_LABELS.STABLE;
                const remTxt = fc.risk_level === 'ALREADY_OOT'
                  ? '<b style="color:#9333ea">已超差</b>'
                  : (fc.cycles_to_oot != null ? `<b class="mono" style="color:${fc.cycles_to_oot <= 5 ? '#dc2626' : '#b45309'}">≈ ${fc.cycles_to_oot} 台 → ${esc(fc.target_limit_label)}</b>` : '—');
                return `
                  <tr>
                    <td><span class="badge ${rl.cls}">${rl.label}</span></td>
                    <td>
                      <b class="mono">${esc(it.point_code)}</b> <span class="badge badge-gray">${esc(it.kpc_level)}</span>
                      <div style="font-size:11px;color:#64748b">${esc(it.area)} · ${esc(it.feature_desc)}</div>
                    </td>
                    <td class="mono" style="font-weight:700;color:${(fc.slope_per_unit || 0) >= 0 ? '#dc2626' : '#0284c7'}">
                      ${fc.slope_per_unit != null ? `${fc.slope_per_unit >= 0 ? '+' : ''}${fc.slope_per_unit.toFixed(4)}` : '—'}
                      <div style="font-size:10px;color:#64748b">R²=${fc.r_squared ?? '—'} · Last1=${fc.last_val ?? '—'}</div>
                    </td>
                    <td>${remTxt}</td>
                    <td>${renderForecastSparklineSVG(it.history_tail, fc.forecast_vals, it.upp_tol, it.low_tol, it.tol_type)}</td>
                    <td style="font-size:11px;max-width:210px">
                      ${it.nearest_event ? `<span class="badge badge-blue">${esc(it.nearest_event.short_label)}</span> ${esc(it.nearest_event.title)}<div class="mono" style="color:#64748b;font-size:10px">${esc(it.nearest_event.event_time.slice(5, 16))}</div>` : '<span style="color:#94a3b8">窗口内无登记事件</span>'}
                    </td>
                    <td>
                      <button class="btn btn-sm" data-fc-3d="${esc(local.fcObjId)}" data-fc-pt="${esc(it.point_id)}">3D</button>
                      <button class="btn btn-sm" data-fc-6p="${esc(local.fcObjId)}" data-fc-pt="${esc(it.point_id)}" style="margin-left:3px">六合图</button>
                    </td>
                  </tr>`;
              }).join('')}
            </tbody>
          </table>
        </div>
      `;
      host.querySelectorAll('[data-fc-3d]').forEach(b => {
        b.onclick = () => window.__jump3DPoint?.(b.dataset.fc3d, b.dataset.fcPt, 'point');
      });
      host.querySelectorAll('[data-fc-6p]').forEach(b => {
        b.onclick = () => window.__jumpSix?.(b.dataset.fc6p, 'point', b.dataset.fcPt);
      });
    }

    // =========================================================================
    // VIEW B: 测量系统分析 (view_msa)
    // =========================================================================
    async function enterMsa() {
      const sel = $('msaObjFilter');
      local.msaObjId = populateObjSelect(sel, local.msaObjId, true);
      const listHost = $('msaStudyList');
      const detailHost = $('msaDetailBody');
      if (!listHost || !detailHost) return;
      listHost.innerHTML = '<div style="padding:12px;color:#64748b">正在加载 MSA 记录...</div>';
      const res = await api(`/api/v1/msa/studies?object_id=${encodeURIComponent(local.msaObjId)}`);
      const studies = res.studies || [];
      local.msaListCache = studies;

      if (!studies.length) {
        listHost.innerHTML = '<div style="padding:12px;color:#64748b">当前筛选范围暂无 MSA 研究记录</div>';
        detailHost.innerHTML = '<div class="card" style="padding:28px;text-align:center;color:#64748b">请点击「+ 新建 MSA 研究」发起 Gauge R&R 或主机厂 vs 外协双边偏倚核验。</div>';
        return;
      }
      if (!local.msaSelectedId || !studies.some(s => s.id === local.msaSelectedId)) {
        local.msaSelectedId = studies[0].id;
      }
      listHost.innerHTML = studies.map(st => {
        const vm = VERDICT_LABELS[st.verdict] || VERDICT_LABELS.MARGINAL;
        const typeLabel = st.study_type === 'GRR' ? 'Gauge R&R' : '双边偏倚比对';
        return `
          <div class="msa-study-item v-${esc(st.verdict)} ${st.id === local.msaSelectedId ? 'active' : ''}" data-msa-id="${esc(st.id)}">
            <div style="display:flex;justify-content:space-between;align-items:center;gap:4px">
              <span class="badge badge-gray">${typeLabel}</span>
              <span class="badge ${vm.cls}">${st.verdict}</span>
            </div>
            <div style="font-size:12px;font-weight:700;color:#0f172a;margin-top:4px">${esc(st.title)}</div>
            <div class="mono" style="font-size:10.5px;color:#64748b;margin-top:2px">${esc(st.object_name)} · ${esc(st.point_code || '未绑定测点')}</div>
            <div class="mono" style="font-size:10px;color:#94a3b8;margin-top:2px">${esc(st.created_at)} · ${esc(st.created_by)}</div>
          </div>`;
      }).join('');

      listHost.querySelectorAll('[data-msa-id]').forEach(el => {
        el.onclick = () => {
          local.msaSelectedId = el.dataset.msaId;
          enterMsa();
        };
      });

      const active = studies.find(s => s.id === local.msaSelectedId) || studies[0];
      renderMsaDetail(active, detailHost);
    }

    function renderGrrBarSVG(r) {
      const bars = [
        { label: '重复性 EV', pct: r.pct_ev_tv, val: r.ev, color: '#0284c7' },
        { label: '再现性 AV', pct: r.pct_av_tv, val: r.av, color: '#7c3aed' },
        { label: '总 GR&R', pct: r.pct_grr_tv, val: r.grr, color: r.pct_grr_tv > 30 ? '#dc2626' : (r.pct_grr_tv >= 10 ? '#d97706' : '#16a34a') },
        { label: '零件变差 PV', pct: r.pct_pv_tv, val: r.pv, color: '#007a87' },
      ];
      const w = 400, h = 156, padL = 82, padR = 70, rowH = 30;
      return `<svg viewBox="0 0 ${w} ${h}" style="width:100%;height:auto">
        ${[10, 30, 100].map(mark => {
          const x = padL + (mark / 100) * (w - padL - padR);
          return `<line x1="${x.toFixed(1)}" y1="8" x2="${x.toFixed(1)}" y2="${h - 22}" stroke="${mark === 10 ? '#16a34a' : (mark === 30 ? '#dc2626' : '#cbd5e1')}" stroke-dasharray="3,2" stroke-width="1"/>
                  <text x="${x.toFixed(1)}" y="${h - 8}" text-anchor="middle" font-size="9" fill="#64748b">${mark}%</text>`;
        }).join('')}
        ${bars.map((b, i) => {
          const y = 14 + i * rowH;
          const bw = Math.min(100, Math.max(1, b.pct)) / 100 * (w - padL - padR);
          return `<text x="${padL - 6}" y="${y + 13}" text-anchor="end" font-size="10.5" font-weight="600" fill="#1e293b">${b.label}</text>
                  <rect x="${padL}" y="${y}" width="${bw.toFixed(1)}" height="18" rx="1" fill="${b.color}"/>
                  <text x="${(padL + bw + 5).toFixed(1)}" y="${y + 13}" font-size="10" font-family="monospace" font-weight="700" fill="#0f172a">${b.pct}% (${b.val})</text>`;
        }).join('')}
      </svg>`;
    }

    function renderGrrRangeChartSVG(r) {
      const cells = r.cell_ranges || [];
      if (!cells.length) return '';
      const w = 400, h = 156, padL = 40, padR = 54, padT = 14, padB = 22;
      const maxY = Math.max(r.ucl_r * 1.25, ...cells.map(c => c.range), 0.05);
      const sx = i => padL + (cells.length <= 1 ? (w - padL - padR) / 2 : (i / (cells.length - 1)) * (w - padL - padR));
      const sy = v => padT + ((maxY - v) / maxY) * (h - padT - padB);
      const poly = cells.map((c, i) => `${sx(i).toFixed(1)},${sy(c.range).toFixed(1)}`).join(' ');
      return `<svg viewBox="0 0 ${w} ${h}" style="width:100%;height:auto">
        <rect x="${padL}" y="${padT}" width="${w - padL - padR}" height="${h - padT - padB}" fill="#fff" stroke="#cbd5e1"/>
        <line x1="${padL}" y1="${sy(r.ucl_r).toFixed(1)}" x2="${w - padR}" y2="${sy(r.ucl_r).toFixed(1)}" stroke="#dc2626" stroke-width="1.2" stroke-dasharray="4,2"/>
        <text x="${w - padR + 4}" y="${(sy(r.ucl_r) + 3).toFixed(1)}" font-size="9" font-weight="700" fill="#dc2626">UCL=${r.ucl_r.toFixed(3)}</text>
        <line x1="${padL}" y1="${sy(r.r_bar).toFixed(1)}" x2="${w - padR}" y2="${sy(r.r_bar).toFixed(1)}" stroke="#16a34a" stroke-width="1.1"/>
        <text x="${w - padR + 4}" y="${(sy(r.r_bar) + 3).toFixed(1)}" font-size="9" font-weight="700" fill="#16a34a">R̄=${r.r_bar.toFixed(3)}</text>
        <polyline fill="none" stroke="#007a87" stroke-width="1.4" points="${poly}"/>
        ${cells.map((c, i) => `<circle cx="${sx(i).toFixed(1)}" cy="${sy(c.range).toFixed(1)}" r="2.6" fill="${c.range > r.ucl_r ? '#dc2626' : '#007a87'}"><title>${esc(c.operator)} / ${esc(c.part)}: R=${c.range}</title></circle>`).join('')}
        <text x="${w / 2}" y="${h - 5}" text-anchor="middle" font-size="9.5" fill="#64748b">各评价人 × 零件重复极差序列 (超控 ${r.oot_ranges} 组)</text>
      </svg>`;
    }

    function renderBiasScatterSVG(r) {
      const pairs = r.pairs || [];
      if (!pairs.length) return '';
      const w = 400, h = 180, padL = 44, padR = 20, padT = 16, padB = 26;
      const all = pairs.flatMap(p => [p.oem, p.supplier]);
      const mn = Math.min(...all) - 0.08, mx = Math.max(...all) + 0.08;
      const span = Math.max(0.1, mx - mn);
      const sx = v => padL + ((v - mn) / span) * (w - padL - padR);
      const sy = v => padT + ((mx - v) / span) * (h - padT - padB);
      return `<svg viewBox="0 0 ${w} ${h}" style="width:100%;height:auto">
        <rect x="${padL}" y="${padT}" width="${w - padL - padR}" height="${h - padT - padB}" fill="#fff" stroke="#cbd5e1"/>
        <line x1="${sx(mn).toFixed(1)}" y1="${sy(mn).toFixed(1)}" x2="${sx(mx).toFixed(1)}" y2="${sy(mx).toFixed(1)}" stroke="#16a34a" stroke-width="1.2" stroke-dasharray="4,2"/>
        ${pairs.map(p => `<circle cx="${sx(p.supplier).toFixed(1)}" cy="${sy(p.oem).toFixed(1)}" r="4" fill="#007a87" fill-opacity="0.85" stroke="#fff"><title>${esc(p.part)}: ${esc(r.supplier_label)}=${p.supplier}, ${esc(r.oem_label)}=${p.oem}, Δ=${p.diff >= 0 ? '+' : ''}${p.diff}</title></circle>`).join('')}
        <text x="${w / 2}" y="${h - 6}" text-anchor="middle" font-size="9.5" fill="#475569">横轴: ${esc(r.supplier_label)} (mm) ｜ 绿虚线为 y=x 零偏倚线</text>
        <text x="12" y="${h / 2}" text-anchor="middle" font-size="9.5" fill="#475569" transform="rotate(-90 12 ${h / 2})">${esc(r.oem_label)}</text>
      </svg>`;
    }

    function renderBiasDiffBarSVG(r) {
      const pairs = r.pairs || [];
      if (!pairs.length) return '';
      const w = 400, h = 180, padL = 44, padR = 16, padT = 16, padB = 26;
      const maxAbs = Math.max(0.05, ...pairs.map(p => Math.abs(p.diff))) * 1.25;
      const sy = v => padT + ((maxAbs - v) / (2 * maxAbs)) * (h - padT - padB);
      const y0 = sy(0);
      const slot = (w - padL - padR) / pairs.length;
      const bw = Math.max(8, slot * 0.62);
      return `<svg viewBox="0 0 ${w} ${h}" style="width:100%;height:auto">
        <rect x="${padL}" y="${padT}" width="${w - padL - padR}" height="${h - padT - padB}" fill="#fff" stroke="#cbd5e1"/>
        <line x1="${padL}" y1="${y0.toFixed(1)}" x2="${w - padR}" y2="${y0.toFixed(1)}" stroke="#475569" stroke-width="1"/>
        <line x1="${padL}" y1="${sy(r.mean_bias).toFixed(1)}" x2="${w - padR}" y2="${sy(r.mean_bias).toFixed(1)}" stroke="#dc2626" stroke-width="1.2" stroke-dasharray="3,2"/>
        ${pairs.map((p, i) => {
          const x = padL + i * slot + (slot - bw) / 2;
          const yv = sy(p.diff);
          const top = Math.min(y0, yv), bh = Math.max(2, Math.abs(yv - y0));
          return `<rect x="${x.toFixed(1)}" y="${top.toFixed(1)}" width="${bw.toFixed(1)}" height="${bh.toFixed(1)}" fill="${p.diff >= 0 ? '#007a87' : '#d97706'}"><title>${esc(p.part)}: Δ=${p.diff >= 0 ? '+' : ''}${p.diff} mm</title></rect>
                  <text x="${(x + bw / 2).toFixed(1)}" y="${h - 8}" text-anchor="middle" font-size="8.5" fill="#64748b">${esc(p.part.slice(-4))}</text>`;
        }).join('')}
        <text x="${padL - 5}" y="${(sy(maxAbs) + 4).toFixed(1)}" text-anchor="end" font-size="9" fill="#64748b">+${maxAbs.toFixed(2)}</text>
        <text x="${padL - 5}" y="${(y0 + 3).toFixed(1)}" text-anchor="end" font-size="9" fill="#475569">0.00</text>
        <text x="${padL - 5}" y="${(sy(-maxAbs) + 2).toFixed(1)}" text-anchor="end" font-size="9" fill="#64748b">-${maxAbs.toFixed(2)}</text>
      </svg>`;
    }

    function renderMsaDetail(st, host) {
      const r = st.result || {};
      const vm = VERDICT_LABELS[st.verdict] || VERDICT_LABELS.MARGINAL;
      const canDel = !!currentUser()?.perms?.editMasterData;

      if (st.study_type === 'GRR') {
        host.innerHTML = `
          <div class="msa-banner ${esc(st.verdict)}">
            <div>
              <div style="display:flex;align-items:center;gap:8px;flex-wrap:wrap">
                <b style="font-size:14px;color:#0f172a">${esc(st.title)}</b>
                <span class="badge ${vm.cls}">${vm.label}</span>
                <span class="mono" style="font-size:11px;color:#475569">公差带宽 Tol=${st.tolerance_span} mm · ${esc(r.method || 'ANOVA')}</span>
              </div>
              <div style="font-size:12px;color:#334155;margin-top:4px">${esc(r.verdict_text || '')} ｜ 主要变差来源：<b>${esc(r.dominant_source || '')}</b></div>
            </div>
            ${canDel ? `<button class="btn btn-sm btn-danger" id="btnDelMsaStudy">删除记录</button>` : ''}
          </div>

          <div class="ma-kpi-strip" style="margin-top:10px">
            <div class="ma-kpi ${r.pct_grr_tv > 30 ? 'danger' : (r.pct_grr_tv >= 10 ? 'warn' : 'ok')}">
              <div class="ma-kpi-label">%GR&R (占总变差 TV)</div>
              <div class="ma-kpi-val">${r.pct_grr_tv}%</div>
              <div class="ma-kpi-sub">目标 &lt; 10% · 临界 ≤ 30%</div>
            </div>
            <div class="ma-kpi ${r.pct_grr_tol > 30 ? 'danger' : (r.pct_grr_tol >= 10 ? 'warn' : 'ok')}">
              <div class="ma-kpi-label">%GR&R (占公差带 Tol)</div>
              <div class="ma-kpi-val">${r.pct_grr_tol}%</div>
              <div class="ma-kpi-sub">GRR = ${r.grr} mm (6σ)</div>
            </div>
            <div class="ma-kpi">
              <div class="ma-kpi-label">重复性 EV / 再现性 AV</div>
              <div class="ma-kpi-val">${r.ev} / ${r.av}</div>
              <div class="ma-kpi-sub">EV=${r.pct_ev_tv}% · AV=${r.pct_av_tv}%</div>
            </div>
            <div class="ma-kpi ${r.ndc >= 5 ? 'ok' : 'danger'}">
              <div class="ma-kpi-label">可分辨类别数 ndc</div>
              <div class="ma-kpi-val">${r.ndc}</div>
              <div class="ma-kpi-sub">AIAG 要求 ≥ 5</div>
            </div>
          </div>

          <div class="msa-chart-grid">
            <div class="msa-chart-box">
              <div class="msa-chart-title"><span>变差分量占比 (%TV)</span><span class="mono" style="font-size:10.5px;color:#64748b">绿线 10% · 红线 30%</span></div>
              ${renderGrrBarSVG(r)}
            </div>
            <div class="msa-chart-box">
              <div class="msa-chart-title"><span>重复性极差控制图 (R-Chart)</span><span class="mono" style="font-size:10.5px;color:#64748b">UCL_R = ${r.ucl_r}</span></div>
              ${renderGrrRangeChartSVG(r)}
            </div>
          </div>

          <div class="card" style="margin-top:10px">
            <div class="card-title" style="margin-bottom:6px"><span>评价人 / 设备均值对比</span><span class="mono" style="font-size:11px;color:#64748b">评价人极差 X̄_diff = ${r.xbar_diff} mm</span></div>
            <table class="data-table">
              <thead><tr><th>评价人 / 设备</th><th>测量均值 (mm)</th><th>平均重复极差 R̄ (mm)</th></tr></thead>
              <tbody>
                ${(r.operator_means || []).map(o => `<tr><td><b>${esc(o.operator)}</b></td><td class="mono">${o.mean >= 0 ? '+' : ''}${o.mean}</td><td class="mono">${o.r_avg}</td></tr>`).join('')}
              </tbody>
            </table>
          </div>
        `;
      } else {
        host.innerHTML = `
          <div class="msa-banner ${esc(st.verdict)}">
            <div>
              <div style="display:flex;align-items:center;gap:8px;flex-wrap:wrap">
                <b style="font-size:14px;color:#0f172a">${esc(st.title)}</b>
                <span class="badge ${vm.cls}">${vm.label}</span>
                <span class="mono" style="font-size:11px;color:#475569">公差带宽 Tol=${st.tolerance_span} mm · 配对样本 N=${r.n}</span>
              </div>
              <div style="font-size:12px;color:#334155;margin-top:4px">${esc(r.verdict_text || '')}</div>
            </div>
            ${canDel ? `<button class="btn btn-sm btn-danger" id="btnDelMsaStudy">删除记录</button>` : ''}
          </div>

          <div class="ma-kpi-strip" style="margin-top:10px">
            <div class="ma-kpi ${r.bias_pct_tol > 15 ? 'danger' : (r.bias_pct_tol > 8 ? 'warn' : 'ok')}">
              <div class="ma-kpi-label">双边平均偏倚 Bias</div>
              <div class="ma-kpi-val">${r.mean_bias >= 0 ? '+' : ''}${r.mean_bias} mm</div>
              <div class="ma-kpi-sub">占公差带 ${r.bias_pct_tol}%</div>
            </div>
            <div class="ma-kpi ${r.bias_significant ? 'warn' : 'ok'}">
              <div class="ma-kpi-label">95% 偏倚置信区间</div>
              <div class="ma-kpi-val" style="font-size:15px">[${r.ci_low}, ${r.ci_high}]</div>
              <div class="ma-kpi-sub">${r.bias_significant ? '不含 0 → 统计显著偏倚' : '包含 0 → 无显著系统偏倚'}</div>
            </div>
            <div class="ma-kpi">
              <div class="ma-kpi-label">最大单件差值 / 差值标准差</div>
              <div class="ma-kpi-val">${r.max_abs_diff} mm</div>
              <div class="ma-kpi-sub">Std(Δ) = ${r.std_diff} · t = ${r.t_stat}</div>
            </div>
            <div class="ma-kpi">
              <div class="ma-kpi-label">双边线性相关系数 r</div>
              <div class="ma-kpi-val">${r.corr_r ?? '—'}</div>
              <div class="ma-kpi-sub">均值 ${r.oem_mean} vs ${r.supplier_mean}</div>
            </div>
          </div>

          <div class="msa-chart-grid">
            <div class="msa-chart-box">
              <div class="msa-chart-title"><span>双边实测散点图 (基准线 y=x)</span><span class="mono" style="font-size:10.5px;color:#64748b">r = ${r.corr_r ?? '—'}</span></div>
              ${renderBiasScatterSVG(r)}
            </div>
            <div class="msa-chart-box">
              <div class="msa-chart-title"><span>逐件双边差值 Δ (主机厂 − 供应商)</span><span class="mono" style="font-size:10.5px;color:#dc2626">红虚线 = 平均偏倚 ${r.mean_bias >= 0 ? '+' : ''}${r.mean_bias}</span></div>
              ${renderBiasDiffBarSVG(r)}
            </div>
          </div>

          <div class="card" style="margin-top:10px">
            <div class="card-title" style="margin-bottom:6px"><span>标件双边配对明细</span></div>
            <table class="data-table">
              <thead><tr><th>标件编号</th><th>${esc(r.oem_label)} (mm)</th><th>${esc(r.supplier_label)} (mm)</th><th>双边差值 Δ (mm)</th></tr></thead>
              <tbody>
                ${(r.pairs || []).map(p => `<tr>
                  <td class="mono"><b>${esc(p.part)}</b></td>
                  <td class="mono">${p.oem >= 0 ? '+' : ''}${p.oem}</td>
                  <td class="mono">${p.supplier >= 0 ? '+' : ''}${p.supplier}</td>
                  <td class="mono" style="font-weight:700;color:${Math.abs(p.diff) > st.tolerance_span * 0.15 ? '#dc2626' : '#007a87'}">${p.diff >= 0 ? '+' : ''}${p.diff}</td>
                </tr>`).join('')}
              </tbody>
            </table>
          </div>
        `;
      }

      $('btnDelMsaStudy')?.addEventListener('click', async () => {
        if (!confirm('确认删除该 MSA 研究记录？')) return;
        await api(`/api/v1/msa/studies/${encodeURIComponent(st.id)}`, { method: 'DELETE' });
        local.msaSelectedId = '';
        toast('已删除 MSA 研究记录', 'ok');
        enterMsa();
      });
    }

    async function openCreateMsaModal() {
      const objs = state.objects || [];
      const defObj = objs.find(o => o.id === state.activeObjectId) || objs[0];
      const pts = await loadPointsFor(defObj.id);
      $('modalTitle').textContent = '新建 MSA 测量系统分析';
      $('modalBody').innerHTML = `
        <div class="form-group">
          <label>分析类型</label>
          <select id="msaNewType" class="select" style="width:100%">
            <option value="BILATERAL_BIAS">主机厂 vs 供应商双边偏倚核验 (Paired Bias)</option>
            <option value="GRR">Gauge R&R 重复性与再现性研究 (AIAG ANOVA)</option>
          </select>
        </div>
        <div class="form-group">
          <label>所属测量对象</label>
          <select id="msaNewObj" class="select" style="width:100%">
            ${objs.map(o => `<option value="${esc(o.id)}" ${o.id === defObj.id ? 'selected' : ''}>${esc(o.project_code)} · ${esc(o.name)}</option>`).join('')}
          </select>
        </div>
        <div class="form-group">
          <label>关联测点</label>
          <select id="msaNewPt" class="select" style="width:100%">
            ${pts.slice(0, 100).map(p => `<option value="${esc(p.id)}" data-tol="${Math.abs(p.upp_tol - p.low_tol).toFixed(2)}">${esc(p.point_code)} · ${esc(p.feature_desc)}</option>`).join('')}
          </select>
        </div>
        <div class="form-group">
          <label>研究标题</label>
          <input id="msaNewTitle" class="input" style="width:100%" value="标件双边测量偏倚核验 (10件)" />
        </div>
        <div class="form-group">
          <label>公差总带宽 (USL - LSL, mm)</label>
          <input id="msaNewTol" class="input mono" type="number" step="0.1" value="1.6" style="width:100%" />
        </div>
        <div id="msaBiasFields">
          <div style="display:grid;grid-template-columns:1fr 1fr;gap:6px;margin-bottom:8px">
            <input id="msaOemLbl" class="input" value="主机厂复检 CMM" placeholder="甲方/主机厂标签" />
            <input id="msaSupLbl" class="input" value="外协出厂 CMM" placeholder="乙方/供应商标签" />
          </div>
          <label style="font-size:11.5px;color:#475569;display:block;margin-bottom:4px">配对数据（每行：<code>件号,主机厂值,供应商值</code>，支持直接粘贴 CSV）</label>
          <textarea id="msaBiasText" class="ma-textarea">P01,0.42,0.38
P02,0.51,0.45
P03,0.28,0.25
P04,0.63,0.57
P05,0.35,0.31
P06,0.49,0.44</textarea>
        </div>
        <div id="msaGrrFields" style="display:none">
          <label style="font-size:11.5px;color:#475569;display:block;margin-bottom:4px">GR&R 数据（每行：<code>评价人,件号,第1次,第2次,第3次</code>）</label>
          <textarea id="msaGrrText" class="ma-textarea">OpA,P1,0.12,0.14,0.11
OpA,P2,0.46,0.44,0.47
OpA,P3,-0.22,-0.20,-0.24
OpA,P4,0.65,0.68,0.64
OpB,P1,0.15,0.13,0.16
OpB,P2,0.49,0.47,0.50
OpB,P3,-0.19,-0.21,-0.18
OpB,P4,0.68,0.66,0.70</textarea>
        </div>
        <button class="btn btn-primary" id="btnSubmitMsa" style="width:100%;margin-top:10px">计算并保存 MSA 报告</button>
      `;
      $('modalDrawer').classList.add('open');

      $('msaNewType').onchange = () => {
        const isGrr = $('msaNewType').value === 'GRR';
        $('msaBiasFields').style.display = isGrr ? 'none' : 'block';
        $('msaGrrFields').style.display = isGrr ? 'block' : 'none';
        $('msaNewTitle').value = isGrr ? '三坐标 Gauge R&R 重复性与再现性验证' : '标件双边测量偏倚核验';
      };
      $('msaNewObj').onchange = async () => {
        const list = await loadPointsFor($('msaNewObj').value);
        $('msaNewPt').innerHTML = list.slice(0, 100).map(p => `<option value="${esc(p.id)}" data-tol="${Math.abs(p.upp_tol - p.low_tol).toFixed(2)}">${esc(p.point_code)} · ${esc(p.feature_desc)}</option>`).join('');
      };
      $('msaNewPt').onchange = () => {
        const opt = $('msaNewPt').selectedOptions[0];
        if (opt?.dataset.tol && parseFloat(opt.dataset.tol) > 0) $('msaNewTol').value = opt.dataset.tol;
      };
      $('btnSubmitMsa').onclick = async () => {
        try {
          const stype = $('msaNewType').value;
          let raw_data = {};
          if (stype === 'BILATERAL_BIAS') {
            const lines = $('msaBiasText').value.trim().split(/\r?\n/).filter(Boolean);
            const pairs = lines.map(ln => {
              const cols = ln.split(/[,\t;]+/).map(s => s.trim());
              return { part: cols[0], oem: parseFloat(cols[1]), supplier: parseFloat(cols[2]) };
            });
            raw_data = { oem_label: $('msaOemLbl').value.trim(), supplier_label: $('msaSupLbl').value.trim(), pairs };
          } else {
            const lines = $('msaGrrText').value.trim().split(/\r?\n/).filter(Boolean);
            const ops = [], parts = [], map = {};
            for (const ln of lines) {
              const cols = ln.split(/[,\t;]+/).map(s => s.trim());
              if (cols.length < 4) continue;
              const [op, pt, ...vals] = cols;
              if (!ops.includes(op)) ops.push(op);
              if (!parts.includes(pt)) parts.push(pt);
              map[`${op}__${pt}`] = vals.map(v => parseFloat(v));
            }
            const values = ops.map(op => parts.map(pt => map[`${op}__${pt}`] || []));
            raw_data = { operators: ops, parts, values };
          }
          const created = await api('/api/v1/msa/studies', {
            method: 'POST',
            body: {
              object_id: $('msaNewObj').value,
              point_id: $('msaNewPt').value,
              study_type: stype,
              title: $('msaNewTitle').value.trim(),
              tolerance_span: parseFloat($('msaNewTol').value) || 1.6,
              raw_data,
            },
          });
          $('modalDrawer').classList.remove('open');
          local.msaSelectedId = created.id;
          toast(`MSA 报告已生成：${created.verdict}`, 'ok');
          enterMsa();
        } catch (err) {
          toast(err.message || 'MSA 计算失败，请检查输入格式', 'err');
        }
      };
    }

    // =========================================================================
    // VIEW C: 工艺事件与基线版本锁 (view_governance)
    // =========================================================================
    async function enterGovernance(subtab) {
      if (subtab) local.govTab = subtab;
      const sel = $('govObjSelect');
      local.govObjId = populateObjSelect(sel, local.govObjId || state.activeObjectId, false);
      document.querySelectorAll('#govSubtabs .ma-subtab').forEach(b => {
        b.classList.toggle('active', b.dataset.subtab === local.govTab);
      });
      $('govEventsPane').style.display = local.govTab === 'events' ? 'block' : 'none';
      $('govBaselinesPane').style.display = local.govTab === 'baselines' ? 'block' : 'none';
      if (local.govTab === 'events') {
        await renderProcessEvents();
      } else {
        await renderBaselines();
      }
    }

    async function renderProcessEvents() {
      const host = $('govEventsBody');
      if (!host || !local.govObjId) return;
      const et = $('govEvtTypeFilter')?.value || 'ALL';
      const res = await api(`/api/v1/process-events?object_id=${encodeURIComponent(local.govObjId)}&event_type=${encodeURIComponent(et)}`);
      const events = res.events || [];
      const canEdit = !!currentUser()?.perms?.editMasterData;
      if ($('btnOpenAddEvent')) $('btnOpenAddEvent').style.display = canEdit ? 'inline-flex' : 'none';

      if (!events.length) {
        host.innerHTML = '<div style="padding:20px;text-align:center;color:#64748b">当前测量对象暂无工艺变更事件记录。登记后将自动叠加到 3D 趋势卡、六合图与地毯图。</div>';
        return;
      }
      host.innerHTML = `
        <table class="data-table">
          <thead>
            <tr>
              <th>事件时间</th>
              <th>事件类型</th>
              <th>变更标题与说明</th>
              <th>工位 / 夹具</th>
              <th>影响区域 / 关联 VIN</th>
              <th>登记人</th>
              <th>操作</th>
            </tr>
          </thead>
          <tbody>
            ${events.map(ev => `
              <tr>
                <td class="mono" style="white-space:nowrap">${esc(ev.event_time)}</td>
                <td><span class="evt-pill" style="background:${esc(ev.color)}">${esc(ev.event_type_label)}</span></td>
                <td>
                  <b>${esc(ev.title)}</b>
                  ${ev.description ? `<div style="font-size:11px;color:#475569;margin-top:2px">${esc(ev.description)}</div>` : ''}
                </td>
                <td class="mono">${esc(ev.station_code || '—')}</td>
                <td class="mono" style="font-size:11px">${esc(ev.area || '全区域')}${ev.vin ? `<div style="color:#007a87">${esc(ev.vin)}</div>` : ''}</td>
                <td>${esc(ev.operator)}</td>
                <td>
                  ${canEdit ? `<button class="btn btn-sm btn-danger" data-del-evt="${esc(ev.id)}">删除</button>` : '—'}
                </td>
              </tr>
            `).join('')}
          </tbody>
        </table>
      `;
      host.querySelectorAll('[data-del-evt]').forEach(b => {
        b.onclick = async () => {
          if (!confirm('确认删除该工艺变更事件？')) return;
          await api(`/api/v1/process-events/${encodeURIComponent(b.dataset.delEvt)}`, { method: 'DELETE' });
          toast('已删除工艺变更事件', 'ok');
          renderProcessEvents();
        };
      });
    }

    function openAddEventModal() {
      const obj = (state.objects || []).find(o => o.id === local.govObjId);
      const nowIso = new Date().toISOString().slice(0, 16);
      $('modalTitle').textContent = `登记工艺 / 设备变更事件 — ${obj?.name || ''}`;
      $('modalBody').innerHTML = `
        <div class="form-group">
          <label>变更类型</label>
          <select id="evtNewType" class="select" style="width:100%">
            ${EVENT_TYPES.map(([k, v]) => `<option value="${k}">${esc(v)}</option>`).join('')}
          </select>
        </div>
        <div class="form-group">
          <label>变更标题</label>
          <input id="evtNewTitle" class="input" style="width:100%" placeholder="如：OP40 左侧围夹具定位销更换 +0.2mm 垫片" />
        </div>
        <div class="form-group">
          <label>发生时间</label>
          <input id="evtNewTime" class="input mono" type="datetime-local" value="${nowIso}" style="width:100%" />
        </div>
        <div style="display:grid;grid-template-columns:1fr 1fr;gap:8px">
          <div class="form-group">
            <label>工位 / 夹具编码</label>
            <input id="evtNewStation" class="input mono" style="width:100%" placeholder="OP40-FIX-LH" />
          </div>
          <div class="form-group">
            <label>影响区域（留空表示全对象）</label>
            <input id="evtNewArea" class="input" style="width:100%" placeholder="Side Area" />
          </div>
        </div>
        <div class="form-group">
          <label>关联起始 VIN（可选）</label>
          <input id="evtNewVin" class="input mono" style="width:100%" placeholder="留空则按发生时间自动对齐样本序列" />
        </div>
        <div class="form-group">
          <label>详细说明</label>
          <textarea id="evtNewDesc" class="ma-textarea" style="min-height:70px" placeholder="记录现场调整量、更换件批次号或工艺参数变更明细..."></textarea>
        </div>
        <button class="btn btn-primary" id="btnSaveProcessEvent" style="width:100%">提交并叠加到 SPC 趋势图</button>
      `;
      $('modalDrawer').classList.add('open');
      $('btnSaveProcessEvent').onclick = async () => {
        try {
          await api('/api/v1/process-events', {
            method: 'POST',
            body: {
              object_id: local.govObjId,
              event_type: $('evtNewType').value,
              title: $('evtNewTitle').value.trim(),
              event_time: $('evtNewTime').value.replace('T', ' '),
              station_code: $('evtNewStation').value.trim(),
              area: $('evtNewArea').value.trim(),
              vin: $('evtNewVin').value.trim(),
              description: $('evtNewDesc').value.trim(),
            },
          });
          $('modalDrawer').classList.remove('open');
          toast('工艺变更事件已登记，将自动显示在 3D / 六合图 / 地毯图中', 'ok');
          renderProcessEvents();
        } catch (err) {
          toast(err.message || '登记失败', 'err');
        }
      };
    }

    async function renderBaselines() {
      const host = $('govBaselinesBody');
      if (!host || !local.govObjId) return;
      const data = await api(`/api/v1/baselines?object_id=${encodeURIComponent(local.govObjId)}`);
      const live = data.live || {};
      const dc = data.drift_check || {};
      const list = data.baselines || [];
      const canEdit = !!currentUser()?.perms?.editMasterData;
      if ($('btnOpenLockBaseline')) $('btnOpenLockBaseline').style.display = canEdit ? 'inline-flex' : 'none';

      let statusHtml = '';
      if (!dc.has_baseline) {
        statusHtml = `<div class="bl-status-box none"><b>当前尚未冻结基线版本</b> — 实时规格指纹 <code class="mono">${esc(live.spec_hash)}</code>（数模 ${esc(live.cad_version)} · ${live.point_count} 测点 · ${live.fd_count} 功能尺寸）。建议在正式量产或供需对账前冻结一份不可变基线。</div>`;
      } else if (dc.in_sync) {
        statusHtml = `<div class="bl-status-box"><b>✓ 当前实时规格与锁定基线 [${esc(dc.active_baseline_code)}] 完全一致</b><div class="mono" style="font-size:11.5px;color:#166534;margin-top:3px">SHA-256 指纹：${esc(live.spec_hash)} ｜ CAD ${esc(live.cad_version)} ｜ ${live.point_count} 测点 ｜ ${live.fd_count} 功能尺寸</div></div>`;
      } else {
        statusHtml = `<div class="bl-status-box drifted">
          <b>⚠ 检测到实时规格已偏离当前锁定基线 [${esc(dc.active_baseline_code)}]</b>
          <div class="mono" style="font-size:11px;color:#92400e;margin-top:3px">锁定指纹 ${esc(dc.active_spec_hash)} ≠ 当前指纹 ${esc(dc.live_spec_hash)}</div>
          <ul style="margin:6px 0 0 18px;font-size:12px;color:#92400e">${(dc.diffs || []).map(d => `<li>${esc(d)}</li>`).join('')}</ul>
        </div>`;
      }

      host.innerHTML = statusHtml + `
        <table class="data-table">
          <thead>
            <tr>
              <th>基线编号</th>
              <th>基线名称</th>
              <th>状态</th>
              <th>绑定数模版本</th>
              <th>冻结范围</th>
              <th>规格 SHA-256 指纹</th>
              <th>绑定上传批次</th>
              <th>冻结人 / 时间</th>
            </tr>
          </thead>
          <tbody>
            ${list.length ? list.map(bl => `
              <tr>
                <td class="mono"><b>${esc(bl.baseline_code)}</b></td>
                <td>${esc(bl.title)}${bl.notes ? `<div style="font-size:11px;color:#64748b">${esc(bl.notes)}</div>` : ''}</td>
                <td><span class="badge ${bl.status === 'LOCKED' ? 'badge-green' : 'badge-gray'}">${bl.status === 'LOCKED' ? '当前锁定' : '历史归档'}</span></td>
                <td class="mono">${esc(bl.cad_version)}</td>
                <td class="mono">${bl.point_count} 测点 / ${bl.fd_count} FD</td>
                <td class="mono" style="font-weight:700;color:${bl.in_sync_with_live ? '#16a34a' : '#64748b'}">${esc(bl.spec_hash)}</td>
                <td class="mono">${bl.bound_batches} 批次</td>
                <td class="mono" style="font-size:11px">${esc(bl.created_by)}<br/>${esc(bl.created_at)}</td>
              </tr>
            `).join('') : '<tr><td colspan="8" style="text-align:center;color:#64748b;padding:18px">暂无已冻结的基线版本</td></tr>'}
          </tbody>
        </table>
      `;
    }

    function openLockBaselineModal() {
      const obj = (state.objects || []).find(o => o.id === local.govObjId);
      const stamp = new Date().toISOString().slice(0, 10).replace(/-/g, '');
      const sugCode = `BL-${(obj?.project_code || 'OBJ').replace(/[^A-Z0-9]/gi, '').slice(0, 10).toUpperCase()}-${stamp}`;
      $('modalTitle').textContent = `冻结新基线版本快照 — ${obj?.name || ''}`;
      $('modalBody').innerHTML = `
        <div style="font-size:12px;color:#475569;margin-bottom:10px">
          将当前激活的 <b>CAD 数模版本 + 全部测点名义坐标/公差 + 功能尺寸评价公式</b> 打包计算 SHA-256 规格指纹并锁定，后续测量数据上传将自动关联该基线号。
        </div>
        <div class="form-group">
          <label>基线编号</label>
          <input id="blNewCode" class="input mono" style="width:100%" value="${esc(sugCode)}" />
        </div>
        <div class="form-group">
          <label>基线名称</label>
          <input id="blNewTitle" class="input" style="width:100%" value="${esc(obj?.name || '')} 量产评价冻结基线" />
        </div>
        <div class="form-group">
          <label>发布说明 / ECN 依据</label>
          <textarea id="blNewNotes" class="ma-textarea" style="min-height:68px" placeholder="如：SOP+30 阶段公差收紧后重新冻结，供冲压/焊装/外协统一口径"></textarea>
        </div>
        <button class="btn btn-primary" id="btnConfirmLockBaseline" style="width:100%">确认冻结基线</button>
      `;
      $('modalDrawer').classList.add('open');
      $('btnConfirmLockBaseline').onclick = async () => {
        try {
          await api('/api/v1/baselines', {
            method: 'POST',
            body: {
              object_id: local.govObjId,
              baseline_code: $('blNewCode').value.trim(),
              title: $('blNewTitle').value.trim(),
              notes: $('blNewNotes').value.trim(),
            },
          });
          $('modalDrawer').classList.remove('open');
          toast('新基线版本已锁定并生效', 'ok');
          renderBaselines();
        } catch (err) {
          toast(err.message || '冻结失败', 'err');
        }
      };
    }

    // Bind static UI controls once
    function bindControls() {
      document.querySelectorAll('#attrSubtabs .ma-subtab').forEach(btn => {
        btn.addEventListener('click', () => enterAttribution(btn.dataset.subtab));
      });
      document.querySelectorAll('#govSubtabs .ma-subtab').forEach(btn => {
        btn.addEventListener('click', () => enterGovernance(btn.dataset.subtab));
      });
      $('fcObjSelect')?.addEventListener('change', () => {
        local.fcObjId = $('fcObjSelect').value;
        renderDriftForecast();
      });
      $('btnRefreshForecast')?.addEventListener('click', () => renderDriftForecast());
      $('msaObjFilter')?.addEventListener('change', () => {
        local.msaObjId = $('msaObjFilter').value;
        local.msaSelectedId = '';
        enterMsa();
      });
      $('btnNewMsaStudy')?.addEventListener('click', openCreateMsaModal);
      $('govObjSelect')?.addEventListener('change', () => {
        local.govObjId = $('govObjSelect').value;
        enterGovernance();
      });
      $('govEvtTypeFilter')?.addEventListener('change', () => renderProcessEvents());
      $('btnOpenAddEvent')?.addEventListener('click', openAddEventModal);
      $('btnOpenLockBaseline')?.addEventListener('click', openLockBaselineModal);
    }

    bindControls();

    return {
      enterAttribution,
      enterMsa,
      enterGovernance,
      openGovernanceForObject(objectId, subtab) {
        local.govObjId = objectId;
        local.govTab = subtab || 'baselines';
        return switchView('view_governance');
      },
    };
  };
})(window);
