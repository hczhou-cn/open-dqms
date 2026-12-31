/* VDQS 全栈运行版前端主控制器 — 100% 联调真实 Python + SQLite REST API */
(function () {
  'use strict';

  const C = window.VDQS_CHARTS;
  const E3D = window.VDQS_3D;

  const VIEW_META = {
    view_3d: { group: '3d', label: '三维展示 3D' },
    view_ai: { group: 'ai', label: '分析工作台' },
    view_benchmark: { group: 'analysis', label: '多维度对标分析' },
    view_cockpit: { group: 'analysis', label: '尺寸质量驾驶舱' },
    view_carpet: { group: 'analysis', label: '地毯图' },
    view_sixpack: { group: 'analysis', label: '测点六合图' },
    view_spc: { group: 'analysis', label: '批量 SPC' },
    view_funcdim: { group: 'analysis', label: '自定义功能尺寸' },
    view_attribution: { group: 'analysis', label: '跨工序定责与漂移预警' },
    view_msa: { group: 'analysis', label: '测量系统分析 (MSA)' },
    view_rules: { group: 'analysis', label: '报警规则中心' },
    view_alerts: { group: 'analysis', label: '尺寸预警管理' },
    view_dictionary: { group: 'manage', label: '质量本体与数据字典' },
    view_master: { group: 'manage', label: '测量对象主数据管理' },
    view_governance: { group: 'manage', label: '工艺事件与基线版本锁' },
    view_upload: { group: 'manage', label: '测量文件上传与接口' },
    view_colors: { group: 'manage', label: '梯度色差管理' },
    view_rbac: { group: 'manage', label: '用户与功能权限管理' },
    view_audit: { group: 'manage', label: 'VIN 追溯与合规审计' },
    view_settings: { group: 'manage', label: '系统设置' }
  };

  // 整车级功能尺寸全类型算法库（8 大标准整车类型 + 自定义安全公式）
  const FUNC_DIM_TYPES = [
    {
      code: 'GAP_DIFF', name: '间隙差值 / 匹配间隙 (Gap)', minPts: 2,
      desc: '两相邻车身件/灯具/四门两盖之间的间隙偏差（P1 - P2），用于管控外观缝隙均匀度。',
      build: codes => `{${codes[0]}} - {${codes[1] || codes[0]}}`
    },
    {
      code: 'FLUSH_DIFF', name: '面差 / 齐平度 (Flush / Step)', minPts: 2,
      desc: '相邻外板件法向高低阶差（P1 - P2），用于机盖-翼子板、前后门、尾门齐平度管控。',
      build: codes => `{${codes[0]}} - {${codes[1] || codes[0]}}`
    },
    {
      code: 'SYMMETRY', name: '左右对称度 (Symmetry)', minPts: 2,
      desc: '整车左右对称测点的绝对偏移差值（abs(LH) - abs(RH)），识别左右偏斜与夹具不对称。',
      build: codes => `abs({${codes[0]}}) - abs({${codes[1] || codes[0]}})`
    },
    {
      code: 'DISTANCE_2PT', name: '两点轴向偏差差值（绝对值）', minPts: 2,
      desc: '按输入测点的标量偏差计算 abs(P1 - P2)，请核对两点轴向。',
      build: codes => `abs({${codes[0]}} - {${codes[1] || codes[0]}})`
    },
    {
      code: 'DIAGONAL_DIFF', name: '两组轴向偏差差值之差（4 点）', minPts: 4,
      desc: '按两组标量偏差计算 abs(P1-P2) - abs(P3-P4)。',
      build: codes => `abs({${codes[0]}} - {${codes[1] || codes[0]}}) - abs({${codes[2] || codes[0]}} - {${codes[3] || codes[1] || codes[0]}})`
    },
    {
      code: 'PARALLELISM', name: '平行度 / 缝隙锥度 (Parallelism · 4点)', minPts: 4,
      desc: '比较同一缝隙前端与后端的间隙变化量（(P1-P2) - (P3-P4)），防止出现“喇叭口”大小头。',
      build: codes => `({${codes[0]}} - {${codes[1] || codes[0]}}) - ({${codes[2] || codes[0]}} - {${codes[3] || codes[1] || codes[0]}})`
    },
    {
      code: 'FLATNESS_RANGE', name: '多点平面度 / 轮廓极差 (Flatness · ≥3点)', minPts: 3,
      desc: '计算电池包安装面、车顶横梁、前围板等多点最大最小极差（max(...) - min(...)）。',
      build: codes => {
        const list = codes.map(c => `{${c}}`).join(', ');
        return `max(${list}) - min(${list})`;
      }
    },
    {
      code: 'MULTI_AVG', name: '区域多点综合均值 (Regional Mean · ≥2点)', minPts: 2,
      desc: '评估某结构区域（如前纵梁、门槛梁、后轮罩）整体刚体偏移均值（avg(...)）。',
      build: codes => `avg(${codes.map(c => `{${c}}`).join(', ')})`
    },
    {
      code:'XYZ_DISTANCE', name:'两点空间距离偏差（实测 XYZ）', minPts:2, spatial:true,
      desc:'计算实测空间距离减名义距离。标准 CSV 需提供 actual_x、actual_y、actual_z（mm）和 coordinate_system，选点后先试算。',
      build:c=>`D3({${c[0]}},{${c[1]}}) - Nominal`
    },
    {
      code:'XYZ_DIAGONAL',name:'双对角线差（实测 XYZ · 4 点）',minPts:4,spatial:true,
      desc:'计算空间距离 P1–P2 减 P3–P4。四点需来自同一次测量且实测 XYZ 坐标系一致，选点后先试算。',
      build:c=>`D3({${c[0]}},{${c[1]}}) - D3({${c[2]}},{${c[3]}})`
    },
    {
      code: 'CUSTOM', name: '自定义安全公式 (AST Custom)', minPts: 1,
      desc: '自由组合 + - * / ( ) abs() sqrt() min() max() avg() 与 {测点编码}，后端安全 AST 白名单校验。',
      build: codes => codes.length >= 2 ? `{${codes[0]}} - {${codes[1]}}` : `{${codes[0]}}`
    }
  ];

  const NAV_PRESETS = [
    {
      id: 'catia', title: 'CATIA 专业鼠标模式', tag: 'Windows / 三键鼠标推荐',
      lines: ['中键按住拖动：平移视角 (Pan)', '中键 + 右键/左键拖动（或右键拖动）：旋转视角 (Orbit)', '滚轮滚动：平滑缩放 (Zoom)', '左键单击测点：选中/取消选中 ｜ 左键双击测点：弹出悬浮统计卡 ｜ 右键：梯度色差计算 / 添加功能尺寸', '快捷键 F / 双击空白处：居中适配全车']
    },
    {
      id: 'mac', title: 'Mac 触控板模式', tag: 'macOS MacBook 推荐',
      lines: ['两指滑动：旋转视角 (Orbit)', 'Shift + 两指滑动（或按住 Space 拖动）：平移视角 (Pan)', '两指捏合 / 张开（或 ⌘ + 两指上下滑）：平滑缩放 (Zoom)', '单指轻点测点：选中测点 ｜ 双击测点：弹悬浮卡片 ｜ 双指轻点(右键)：梯度色差计算 / 功能尺寸', '已自动拦截浏览器整页缩放与左右滑动后退手势']
    },
    {
      id: 'web', title: '标准 Web 3D 鼠标模式', tag: '通用浏览器习惯',
      lines: ['左键按住拖动：旋转视角 (Orbit)', '右键或中键拖动：平移视角 (Pan)', '滚轮滚动：缩放 (Zoom)', '左键单击测点：选中测点 ｜ 左键双击测点：弹悬浮卡片 ｜ 右键：梯度色差计算 / 功能尺寸', '快捷键 F / 双击空白处：居中适配全车']
    }
  ];

  const state = {
    activeUsername: '',
    usersList: [],
    objects: [],
    dictionary: { domains: [], types: [], relations: [], counts: {}, link_count: 0, items: [] },
    dictActiveType: 'BRAND',
    dictSubTab: 'items',
    interfaces: [],
    colorScales: [],
    rbacData: { feature_catalog: [], roles: [], users: [] },
    activeView: 'view_3d',
    stageMode: '3d',
    sideTab: 'all',
    leftCollapsed: false,
    fdSectionCollapsed: false,
    fdBuilderOpen: false,
    activeObjectId: '',
    selectedInterface: 'QDAS_DFQ',
    sceneData: null,
    pinnedCards: {},
    cardPage: 0,
    activeFuncDimIds: new Set(),
    sixPackTarget: { objId: '', type: 'point', id: '' },
    sixPackReturn: { view: 'view_3d', objectId: null, camera: null },
    carpetTransposed: false,
    andonMode: false,
    alertsCache: [],
    batchesCache: { batches: [], quarantine_items: [] },
    rbacTab: 'users',
    fdBuilderIds: [],
    boxSelectedIds: new Set(),
    gradientMethod: null,
    leftShowAll: false,
    leftFilter: 'ALL',
    collapsedAreas: new Set(),
    syncFilter3d: false,
    reportState: { q: '', area: 'ALL', sortKey: 'cpk', sortDir: 'asc' },
    spcFilter: { q: '', area: 'ALL', sortKey: 'cpk', sortDir: 'asc' },
    masterPtsCache: [],
    globalWindowN: 30,
    globalShift: 'ALL',
    sampleScope: { mode: 'latest_n', windowN: 30, startTime: '', endTime: '', last1Vin: '' },
    playbackVin: '',
    vinScrubberOpen: false,
    vinPlayTimer: null,
    insightTab: 'drift',
    insightsCache: null,
    sixShowBA: false,
    sixSplitIdx: 0,
    lastCarpetData: null,
    lastSpcData: null,
    settings: {
      navMode: localStorage.getItem('vdqs_nav_mode') || (/Mac|iPhone|iPad/i.test(navigator.platform || navigator.userAgent || '') ? 'mac' : 'catia'),
      pointDepthMode: localStorage.getItem('vdqs_depth_mode') || 'occluded',
      pointSize: Math.max(1, Math.min(100, parseInt(localStorage.getItem('vdqs_point_size') || '50', 10) || 50)),
      maxCards: Math.max(1, Math.min(12, parseInt(localStorage.getItem('vdqs_max_cards') || '8', 10) || 8)),
      watermark: true,
    }
  };

  let viewport = null;
  const $ = id => document.getElementById(id);

  function currentUser() {
    return state.usersList.find(u => u.username === state.activeUsername) || { perms: {} };
  }

  const esc = value => String(value ?? '').replace(/[&<>"']/g, ch =>
    ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' })[ch]);
  const numberText = (value, digits) => Number.isFinite(value) ? value.toFixed(digits) : '—';
  const signedValue = (value, digits) => Number.isFinite(value) ? (value >= 0 ? '+' : '') + value.toFixed(digits) : '未测';
  const latestText = item => signedValue(item.latest_dev, C.fineTolerance(item.upp_tol, item.low_tol) ? 4 : 2);
  const canUploadView = () => ['upload','resolveQuarantine','rollbackBatch'].some(k => currentUser().perms[k]);

  const { bindMonitoring, loadMonitorSettings, renderAlertsView, setAndon, openAlertDrawer } =
    window.createMonitoringView?.({ $, state, currentUser, api, toast, esc, signedValue, refreshBadges }) || {};

  const TOAST_ICONS = {
    ok: `<svg class="toast-ico" style="color:#4ade80" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.4" stroke-linecap="round" stroke-linejoin="round"><polyline points="20 6 9 17 4 12"/></svg>`,
    err: `<svg class="toast-ico" style="color:#f87171" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.2" stroke-linecap="round" stroke-linejoin="round"><circle cx="12" cy="12" r="10"/><line x1="12" y1="8" x2="12" y2="12"/><line x1="12" y1="16" x2="12.01" y2="16"/></svg>`,
    info: `<svg class="toast-ico" style="color:#38bdf8" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.2" stroke-linecap="round" stroke-linejoin="round"><circle cx="12" cy="12" r="10"/><line x1="12" y1="16" x2="12" y2="12"/><line x1="12" y1="8" x2="12.01" y2="8"/></svg>`
  };
  function toast(msg, type = 'info') {
    const host = $('toastHost');
    const kind = type === 'err' ? 'err' : type === 'ok' ? 'ok' : 'info';
    const el = document.createElement('div');
    el.className = 'toast ' + (kind === 'info' ? '' : kind);
    el.innerHTML = `${TOAST_ICONS[kind]}<span>${esc(msg)}</span>`;
    const dismiss = () => {
      if (el.classList.contains('leaving')) return;
      el.classList.add('leaving');
      setTimeout(() => el.remove(), 200);
    };
    el.addEventListener('click', dismiss);
    host.appendChild(el);
    setTimeout(dismiss, 4000);
  }

  // 全局防遮挡悬浮提示层（挂在 body，自动贴边防裁切）
  function showGlobalTip(html, anchorX, anchorY) {
    const tip = $('globalChartTip');
    if (!tip) return;
    tip.innerHTML = html;
    tip.classList.add('show');
    const tw = tip.offsetWidth || 180;
    const th = tip.offsetHeight || 42;
    const left = Math.max(8, Math.min(window.innerWidth - tw - 8, anchorX - tw / 2));
    let top = anchorY - th - 12;
    if (top < 8) top = anchorY + 14;
    tip.style.left = left + 'px';
    tip.style.top = top + 'px';
  }
  function hideGlobalTip() {
    const tip = $('globalChartTip');
    if (tip) tip.classList.remove('show');
  }

  // 统一为卡片迷你趋势图 & 六合图绑定：即时防遮挡悬停 Last 1 + 右键删除/恢复样本重算！
  function bindChartPointEvents(container, onAfterMutate) {
    if (!container) return;
    container.querySelectorAll('.evt-marker-hit').forEach(el => {
      if (el.dataset.evtBound) return;
      el.dataset.evtBound = '1';
      el.addEventListener('mouseenter', () => {
        const rect = el.getBoundingClientRect();
        showGlobalTip(
          `<div style="color:#2dd4bf;font-weight:800">工艺变更事件 · ${esc(el.dataset.evtType)}</div>` +
          `<div><b>${esc(el.dataset.evtTitle)}</b></div>` +
          `<div>时间：${esc(el.dataset.evtTime)}${el.dataset.evtStation ? ` ｜ 工位：${esc(el.dataset.evtStation)}` : ''}</div>` +
          (el.dataset.evtDesc ? `<div style="color:#cbd5e1;margin-top:2px">${esc(el.dataset.evtDesc)}</div>` : ''),
          rect.left + rect.width / 2,
          rect.top
        );
      });
      el.addEventListener('mouseleave', hideGlobalTip);
    });
    container.querySelectorAll('.chart-pt-hit').forEach(hit => {
      hit.addEventListener('mouseenter', e => {
        const valNum = parseFloat(hit.dataset.val);
        const sign = valNum >= 0 ? '+' : '';
        const oot = hit.dataset.oot === '1';
        const isOut = hit.dataset.isOutlier === '1';
        const nelson = hit.dataset.nelson === '1';
        const dot = hit.previousElementSibling;
        if (dot && dot.tagName.toLowerCase() === 'circle') {
          dot.dataset.origR = dot.getAttribute('r') || '2.6';
          dot.setAttribute('r', '4.8');
        }
        const rect = hit.getBoundingClientRect();
        const tag = isOut ? ' <span style="color:#94a3b8">[已剔除]</span>' : (nelson ? ' <span style="color:#f87171">[Nelson判异]</span>' : '');
        const rightTip = hit.dataset.deletable === '1' ? `<div style="font-size:9.5px;color:#38bdf8;margin-top:2px">右键可${isOut ? '恢复' : '删除/剔除'}此样本并重算</div>` : '';
        showGlobalTip(
          `<span style="color:${oot ? '#f87171' : '#4ade80'};font-weight:800">${esc(hit.dataset.label || 'Last 1')}: ${sign}${valNum.toFixed(3)} mm</span>${tag}<br>` +
          `<span style="font-size:10px;color:#cbd5e1">${esc(hit.dataset.vin)} ${esc(hit.dataset.shift)} (${hit.dataset.idx}/${hit.dataset.total})</span>${rightTip}`,
          rect.left + rect.width / 2,
          rect.top
        );
      });
      hit.addEventListener('mouseleave', () => {
        const dot = hit.previousElementSibling;
        if (dot && dot.dataset.origR) dot.setAttribute('r', dot.dataset.origR);
        hideGlobalTip();
      });
      hit.addEventListener('contextmenu', e => {
        if (hit.dataset.deletable !== '1' || !hit.dataset.valId) return;
        e.preventDefault();
        e.stopPropagation();
        hideGlobalTip();
        const valId = hit.dataset.valId;
        const isOut = hit.dataset.isOutlier === '1';
        const vin = hit.dataset.vin;
        const valStr = hit.dataset.val;
        const menu = $('pointCtxMenu');
        menu.innerHTML = `
          <div class="ctx-menu-head">${esc(vin)} · 偏差 ${valStr} mm</div>
          <button class="ctx-item" id="ctxDelSample" style="color:${isOut ? '#16a34a' : '#dc2626'}">
            ${isOut ? '恢复此样本点并重新计算 SPC' : '剔除此样本点并重新计算 SPC'}
          </button>`;
        positionContextMenu(menu, e.clientX, e.clientY);
        $('ctxDelSample').onclick = async () => {
          closePointCtxMenu();
          await api(`/api/v1/measurements/${valId}/outlier`, {
            method: 'PATCH',
            body: { is_outlier: !isOut, reason: !isOut ? '图表单点右键删除/剔除并重算' : '图表单点右键恢复' }
          });
          toast(!isOut ? `已删除/剔除样本 ${vin} (${valStr}mm) 并重新计算全部 SPC 指标！` : `已恢复样本 ${vin} 并重新计算！`, 'ok');
          if (onAfterMutate) await onAfterMutate();
        };
      });
    });
  }

  let pendingApiCount = 0;
  function setGlobalLoading(delta) {
    pendingApiCount = Math.max(0, pendingApiCount + delta);
    const bar = $('topProgressBar');
    if (bar) bar.classList.toggle('loading', pendingApiCount > 0);
  }

  async function api(path, opts = {}) {
    const headers = Object.assign({}, opts.headers || {});
    if (opts.body && typeof opts.body === 'object' && !(opts.body instanceof Blob)) {
      headers['Content-Type'] = 'application/json';
      opts.body = JSON.stringify(opts.body);
    }
    setGlobalLoading(1);
    try {
      const resp = await fetch(path, Object.assign({}, opts, { headers }));
      const data = await resp.json().catch(() => ({}));
      if ((resp.status === 401 || (resp.status === 403 && data.error?.includes('账号') && data.error.includes('停用'))) && !document.body.classList.contains('signed-out')) location.reload();
      if (!resp.ok) {
        const msg = data.error || `HTTP ${resp.status}`;
        toast(msg, 'err');
        throw new Error(msg);
      }
      if (opts.method && opts.method !== 'GET' && !path.endsWith('/export-stamp')) {
        state.insightsCache = null;
      }
      return data;
    } finally {
      setGlobalLoading(-1);
    }
  }

  function updateWatermark() {
    if (state.usersList.length) window.SceneAssets.watermark(currentUser());
  }
  setInterval(updateWatermark, 60000);

  async function refreshSession(user) {
    const u = user || (await api('/api/v1/auth/me')).user;
    state.activeUsername = u.username;
    state.settings.compactFields = window.CardLayout.readFields(localStorage.getItem(compactStorageKey()));
    state.usersList = [u];
    $('userChip').textContent = `${u.display_name} · ${u.role_name}`;
    const p = u.perms;
    const access = {
      view_upload: canUploadView(), view_rbac: u.role_id === 'admin' && p.manageRbac,
      view_3d: p.view3d, view_ai: !!(p.view3d || p.viewAnalytics || p.ackAlert), view_sixpack: p.viewAnalytics, view_spc: p.viewAnalytics,
      view_rules: !!(p.view3d || p.viewAnalytics || p.ackAlert || p.editMasterData || p.editFuncDim || p.manageRbac),
      view_benchmark: p.viewAnalytics, view_cockpit: p.viewAnalytics, view_carpet: p.viewAnalytics, view_funcdim: p.editFuncDim, view_colors: p.editColorScale,
      view_dictionary: !!(p.manageDictionary || p.editMasterData),
      view_master: p.editMasterData
    };
    document.querySelectorAll('[data-view]').forEach(el => {
      if (el.dataset.view in access) el.style.display = access[el.dataset.view] ? '' : 'none';
    });
    updateWatermark();
  }

  async function sessionError(response) {
    if (response.status === 404) {
      return '前后端版本不匹配。当前服务缺少登录会话接口，请重启新版服务后刷新页面。';
    }
    const data = await response.json().catch(() => ({}));
    return data.error || ('登录会话接口返回 HTTP ' + response.status + '，请刷新页面重试。');
  }

  async function start() {
    const button = $('loginBtn');
    button.disabled = true;
    if(!C || !E3D || !window.SceneAssets || !window.CardLayout || !window.MeshRenderer || !cockpit || !benchmark || !bindMonitoring) {
      $('loginError').textContent='工作台资源未加载完整，请刷新页面重试。';
      return;
    }
    $('loginForm').onsubmit = async e => {
      e.preventDefault();
      if (button.disabled) return;
      button.disabled = true;
      $('loginError').textContent = '';
      try {
        await api('/api/v1/auth/login', {method:'POST', body:{
          username:$('loginName').value.trim(), password:$('loginPass').value
        }});
        const session = await fetch('/api/v1/auth/me', {cache:'no-store'});
        if (session.status === 401) {
          throw new Error('登录后未能保持会话，请允许此站点使用 Cookie 后重试。');
        }
        if (!session.ok) throw new Error(await sessionError(session));
        location.reload();
      } catch (err) {
        $('loginError').textContent = err.message;
        $('loginPass').value = '';
      } finally { button.disabled = false; }
    };
    try {
      const me = await fetch('/api/v1/auth/me', {cache:'no-store'});
      if (me.status === 401 || me.status === 403) {
        button.disabled = false;
        if (me.status === 403) $('loginError').textContent = await sessionError(me);
        const health = await api('/api/v1/health');
        if (health.demo) {
          $('loginName').value = 'dqe.demo';
          $('loginHint').textContent = '演示模式　默认账号 dqe.demo · 密码 dqms2026（服务重启后数据自动重置）';
        } else {
          $('loginHint').textContent = '当前连接持久库，请使用独立账号密码登录。演示密码仅适用于临时演示服务。';
        }
        return;
      }
      if (!me.ok) throw new Error(await sessionError(me));
      const session=await me.json();
      state.glb=session.glb;
      await refreshSession(session.user);
      $('loginPanel').hidden = true;
      document.body.classList.remove('signed-out');
      await init();
    } catch (err) {
      $('loginError').textContent = err.message;
      toast(err.message, 'err');
    }
  }

  function populateGroupedObjectSelect(el, list, { includeAllLabel = '', selectedValue = '' } = {}) {
    if (!el) return;
    const prev = selectedValue || el.value;
    el.replaceChildren();
    if (includeAllLabel) el.appendChild(new Option(includeAllLabel, 'ALL'));
    const groups = new Map();
    for (const o of list) {
      const b = o.brand || '默认品牌';
      const gLabel = `${b} · ${o.project_code} (${o.project_name || o.vehicle})`;
      if (!groups.has(gLabel)) groups.set(gLabel, []);
      groups.get(gLabel).push(o);
    }
    for (const [label, items] of groups) {
      const og = document.createElement('optgroup');
      og.label = label;
      for (const o of items) {
        const unit = o.org_unit_name || o.workshop || '';
        const tag = o.org_unit_type === 'SUPPLIER' ? '供应商' : '车间';
        og.appendChild(new Option(`[${tag}·${unit}] ${o.name} (${o.source_label})`, o.id));
      }
      el.appendChild(og);
    }
    if (includeAllLabel && prev === 'ALL') el.value = 'ALL';
    else if (list.some(o => o.id === prev)) el.value = prev;
    else if (!includeAllLabel && list.some(o => o.id === state.activeObjectId)) el.value = state.activeObjectId;
    else if (includeAllLabel) el.value = 'ALL';
  }

  function refreshObjectSelectors() {
    const list = state.objects;
    if (list.length) {
      const p = currentUser().perms;
      for (const [name, enabled] of Object.entries({view_3d:p.view3d,view_benchmark:p.viewAnalytics,view_cockpit:p.viewAnalytics,view_carpet:p.viewAnalytics,
            view_sixpack:p.viewAnalytics,view_spc:p.viewAnalytics,view_funcdim:p.editFuncDim,view_upload:canUploadView()}))
        if (enabled) document.querySelector(`[data-view="${name}"]`).style.display = '';
    }
    if (!list.length) {
      state.activeObjectId = '';
    } else if (!list.some(o => o.id === state.activeObjectId)) {
      state.activeObjectId = list[0].id;
    }
    ['carpetObjSelect', 'sixObjSelect', 'spcObjSelect', 'fdObjSelect', 'uploadObjSelect'].forEach(id => {
      populateGroupedObjectSelect($(id), list);
    });
    updateActiveObjectTrigger();

    const abf = $('alertBrandFilter');
    if (abf) {
      const prevB = abf.value || 'ALL';
      const brands = sortByDictOrder('BRAND', Array.from(new Set(list.map(o => o.brand || '默认品牌'))));
      abf.innerHTML = `<option value="ALL">全部品牌 (${brands.length})</option>` +
        brands.map(b => `<option value="${esc(b)}">${esc(b)}</option>`).join('');
      abf.value = (prevB === 'ALL' || brands.includes(prevB)) ? prevB : 'ALL';
    }
    const af = $('alertObjFilter');
    if (af) {
      const bf = $('alertBrandFilter')?.value || 'ALL';
      const tf = $('alertOrgTypeFilter')?.value || 'ALL';
      const subset = list.filter(o =>
        (bf === 'ALL' || (o.brand || '默认品牌') === bf) && (tf === 'ALL' || o.org_unit_type === tf)
      );
      populateGroupedObjectSelect(af, subset, { includeAllLabel: `全部授权测量对象 (${subset.length})` });
    }
    const csEl = $('carpetColorSelect');
    if (csEl) {
      csEl.innerHTML = state.colorScales.map(c => `<option value="${c.id}" ${c.is_default ? 'selected' : ''}>色差: ${c.name}</option>`).join('');
    }
  }

  async function refreshBadges() {
    try {
      const [al, bt] = await Promise.all([api('/api/v1/alerts/dashboard?counts_only=1'), canUploadView() ? api('/api/v1/uploads/batches') : {}]);
      const openCnt = al.summary.open || 0;
      const qCnt = (bt.batches || []).filter(b => b.status === 'Quarantine').length;
      ['navAlertBadge', 'navAlertBadgeGroup'].forEach(id => {
        const el = $(id);
        if (el) { el.textContent = openCnt; el.style.display = openCnt > 0 ? 'inline-block' : 'none'; }
      });
      ['navQuarantineBadge', 'navQuarantineBadgeGroup'].forEach(id => {
        const el = $(id);
        if (el) { el.textContent = qCnt; el.style.display = qCnt > 0 ? 'inline-block' : 'none'; }
      });
    } catch (_) {}
  }

  // ==================== 左侧统一工作栏平滑收缩/展开控制 ====================
  function setLeftSidebar(collapsed) {
    state.leftCollapsed = collapsed;
    $('leftSidebar').classList.toggle('collapsed', collapsed);
    $('handleExpandLeft').classList.toggle('visible', collapsed);
    setTimeout(() => { if (viewport) viewport.resize(); }, 220);
  }

  function setFdBuilderOpen(open) {
    state.fdBuilderOpen = !!open;
    const dock = $('fdQuickBuilder');
    const body = $('fdBuilderBody');
    if (dock) dock.classList.toggle('open', state.fdBuilderOpen);
    if (body) body.hidden = !state.fdBuilderOpen;
    if ($('fdDockTitle')) $('fdDockTitle').textContent = state.fdBuilderOpen ? '收起功能尺寸构建器' : '快速创建功能尺寸';
    if (state.fdBuilderOpen && state.leftCollapsed) setLeftSidebar(false);
    renderLeftSidebar();
  }

  function updatePointSizePreview(val) {
    const n = Math.max(1, Math.min(100, parseInt(val, 10) || 50));
    const px = Math.max(3, Math.min(24, Math.round(10 * (n / 50))));
    if ($('setPointSizeVal')) $('setPointSizeVal').textContent = String(n);
    if ($('setPointSizePreview')) {
      $('setPointSizePreview').style.width = px + 'px';
      $('setPointSizePreview').style.height = px + 'px';
    }
  }

  // ==================== 1. 三维监控工作台 & 右键快速构建功能尺寸 ====================
  function compactStorageKey() {
    return 'vdqs_compact_fields:'+state.activeUsername;
  }
  function selectedCompactFields() {
    return Array.from($('compactChoices').querySelectorAll('input:checked'),input=>input.value);
  }
  function updateCompactSummary() {
    const count=selectedCompactFields().length;
    $('compactSummary').textContent=count?`已选 ${count} 项，编号始终显示`:'请至少选择一项';
    $('compactSummary').classList.toggle('invalid',!count);
  }
  function renderCompactChoices(selected) {
    const labels={trend:'趋势图',meta:'坐标或公式与描述'};
    $('compactChoices').innerHTML=window.CardLayout.fields.map(key=>
      `<label><input type="checkbox" value="${key}" ${selected.includes(key)?'checked':''}>${labels[key] || key}</label>`
    ).join('');
    updateCompactSummary();
  }

  function renderNavPresets() {
    const curMode = state.settings.navMode;
    $('navPresetGrid').innerHTML = NAV_PRESETS.map(p => `
      <div class="nav-preset-card ${curMode === p.id ? 'active' : ''}" data-preset="${p.id}">
        <div style="display:flex;justify-content:space-between;align-items:center;margin-bottom:6px">
          <b style="font-size:13.5px;color:#073b52">${p.title}</b>
          <span class="badge ${curMode === p.id ? 'badge-blue' : 'badge-gray'}">${curMode === p.id ? '当前启用' : p.tag}</span>
        </div>
        <ul style="margin:0;padding-left:16px;font-size:11.5px;color:#475569;line-height:1.65">
          ${p.lines.map(ln => `<li>${ln}</li>`).join('')}
        </ul>
      </div>`).join('');
    $('navPresetGrid').querySelectorAll('.nav-preset-card').forEach(card => {
      card.addEventListener('click', () => {
        state.settings.navMode = card.dataset.preset;
        localStorage.setItem('vdqs_nav_mode', state.settings.navMode);
        if ($('navMode')) $('navMode').value = state.settings.navMode;
        if (viewport) viewport.setNavMode(state.settings.navMode);
        renderNavPresets();
    if (aiWorkbench) aiWorkbench.loadAiSettingsIntoForm();
        toast(`三维操控模式已切换为：${NAV_PRESETS.find(x => x.id === state.settings.navMode)?.title}`, 'ok');
      });
    });
  }

  function renderSystemSettings() {
    renderNavPresets();
    if (aiWorkbench) aiWorkbench.loadAiSettingsIntoForm();
    $('setDepthMode').value = state.settings.pointDepthMode || 'occluded';
    const psz = Math.max(1, Math.min(100, state.settings.pointSize || 50));
    $('setPointSize').value = String(psz);
    $('setPointSizeNum').value = String(psz);
    $('setPointSizeVal').textContent = String(psz);
    updatePointSizePreview(psz);
    $('setMaxCards').value = String(state.settings.maxCards);
    renderCompactChoices(state.settings.compactFields);
    $('setWatermark').checked = true;
    loadMonitorSettings();
  }

  function closePointCtxMenu() {
    const m = $('pointCtxMenu');
    if (m) m.classList.remove('open');
  }

  // 智能视口防溢出定位：先测真实渲染宽高，靠近底边/右边自动向上/向左翻转，绝不裁切
  function positionContextMenu(menu, clientX, clientY) {
    if (!menu) return;
    menu.style.visibility = 'hidden';
    menu.style.left = '0px';
    menu.style.top = '0px';
    menu.classList.add('open');
    const mw = menu.offsetWidth || 235;
    const mh = menu.offsetHeight || 240;
    const pad = 10;

    let left = clientX + 4;
    if (left + mw + pad > window.innerWidth) {
      left = clientX - mw - 4;
    }
    left = Math.max(pad, Math.min(window.innerWidth - mw - pad, left));

    let top = clientY + 4;
    if (top + mh + pad > window.innerHeight) {
      // 优先向上翻转；若上方空间不足则紧贴底部留白
      const upTop = clientY - mh - 4;
      top = upTop >= pad ? upTop : Math.max(pad, window.innerHeight - mh - pad);
    }
    menu.style.left = left + 'px';
    menu.style.top = top + 'px';

    // 同步调整嵌套子菜单的左右/上下防溢出方向
    menu.querySelectorAll('.ctx-submenu').forEach(sub => {
      sub.classList.toggle('flip-left', (left + mw + 206) > window.innerWidth);
      sub.classList.toggle('flip-up', (top + 220) > window.innerHeight);
    });
    menu.style.visibility = 'visible';
  }

  function toggleSelectPoint(ptId) {
    if (state.boxSelectedIds.has(ptId)) {
      state.boxSelectedIds.delete(ptId);
    } else {
      state.boxSelectedIds.add(ptId);
    }
    updateGradientActionBar();
    renderLeftSidebar();
  }

  function runGradientFromMenu(method, fallbackPtId) {
    if (fallbackPtId && !state.boxSelectedIds.has(fallbackPtId)) {
      state.boxSelectedIds.add(fallbackPtId);
    }
    if (!state.boxSelectedIds.size) return;
    updateGradientActionBar();
    computeAndApplyGradient(false, method);
    if (viewport && viewport.boxSelectMode) {
      viewport.setBoxSelectMode(false);
      if ($('tbBoxSelect')) $('tbBoxSelect').classList.remove('active');
    }
    renderLeftSidebar();
  }

  function batchPinCalloutCards(ptIds) {
    const ids = Array.from(new Set(ptIds || [])).filter(Boolean);
    if (!ids.length) return;
    let added=0;
    const points=new Map(state.sceneData.points.map(p=>[p.id,p]));
    for(const id of ids) {
      if(!points.has(id) || Object.hasOwn(state.pinnedCards,id)) continue;
      points.get(id).detailFailed=false;
      state.pinnedCards[id]={type:'point'};
      added++;
    }
    showCardPage(ids[0]);
    renderLeftSidebar();
    if(added) toast(`已新增 ${added} 张卡片${cardPages>1?'，共 '+cardPages+' 页，可在画布下方翻页':''}`,'ok');
  }

  function batchUnpinCalloutCards(ptIds) {
    let removed = 0;
    (ptIds || []).forEach(pid => {
      if (state.pinnedCards[pid]) { delete state.pinnedCards[pid]; removed++; }
    });
    if (removed > 0) {
      renderCalloutCards();
      renderLeftSidebar();
    }
  }

  function exportSelectedPointsCsv(ptIds) {
    if (!state.sceneData || !ptIds || !ptIds.length) return;
    const idSet = new Set(ptIds);
    const selPts = state.sceneData.points.filter(p => idSet.has(p.id));
    if (!selPts.length) return;
    downloadCSV(
      `DQMS_Selected_${selPts.length}pts.csv`,
      ['测点编码', '区域', '轴向', 'KPC', '特征描述', 'LSL', 'USL', 'Last1', 'Mean', '6σ', 'Cp', 'Cpk', '合格率%'],
      selPts.map(p => [p.point_code, p.area, p.axis, p.kpc_level, p.feature_desc, p.low_tol, p.upp_tol, p.latest_dev, p.spc.mean, p.spc.six_sigma, p.spc.cp ?? '', p.spc.cpk ?? '', p.spc.pass_rate])
    );
  }

  function buildGradientSubmenuHtml(countLabel, flipLeft) {
    return `
      <div class="ctx-has-sub">
        <button class="ctx-item" type="button">
          <span>梯度色差计算${countLabel}</span>
          <span style="opacity:0.65;font-size:10px">▸</span>
        </button>
        <div class="ctx-submenu ${flipLeft ? 'flip-left' : ''}">
          <button class="ctx-item" data-gmethod="TOL_PCT">按公差占比 (%) 渲染</button>
          <button class="ctx-item" data-gmethod="ABS_MM">按绝对偏差 (mm) 渲染</button>
          <button class="ctx-item" data-gmethod="CPK">按过程能力 (Cpk) 渲染</button>
          <button class="ctx-item" data-gmethod="SIX_SIGMA">按 6σ 离散度 (mm) 渲染</button>
          ${state.gradientMethod ? `<div class="ctx-sep"></div><button class="ctx-item" id="ctxSubClearGrad" style="color:#dc2626">✕ 清除当前梯度色差</button>` : ''}
        </div>
      </div>`;
  }

  function showSelectionContextMenu(clientX, clientY) {
    if (!state.sceneData || state.boxSelectedIds.size === 0) return;
    const selIds = Array.from(state.boxSelectedIds);
    const cnt = selIds.length;
    const pinnedInSel = selIds.filter(id => !!state.pinnedCards[id]).length;
    const unpinnedInSel = cnt - pinnedInSel;

    const menu = $('pointCtxMenu');
    menu.innerHTML = `
      <div class="ctx-menu-head">已选 ${cnt} 个测点</div>
      ${buildGradientSubmenuHtml(` (${cnt} 点)`, false)}
      ${unpinnedInSel > 0 ? `<button class="ctx-item" id="ctxBatchPin">弹出悬浮统计卡片 (${cnt === 1 ? '1 点' : `已选 ${cnt} 点`})</button>` : ''}
      ${pinnedInSel > 0 ? `<button class="ctx-item" id="ctxBatchUnpin">关闭已选统计卡片 (${pinnedInSel} 张)</button>` : ''}
      ${cnt >= 2 ? `<button class="ctx-item" id="ctxSelCompare">多测点同图叠加对比 (${Math.min(cnt, 6)} 点)</button>` : ''}
      <button class="ctx-item" id="ctxSelExport">导出已选测点 CSV (${cnt} 点)</button>
      <button class="ctx-item" id="ctxSelAiDiag" style="color:#005f6b;font-weight:700">本体与统计联合根因分析 (${cnt} 点)</button>
      <div class="ctx-sep"></div>
      <button class="ctx-item" id="ctxSelClear" style="color:#c81e1e">清除选中与梯度色差</button>
    `;
    positionContextMenu(menu, clientX, clientY);

    menu.querySelectorAll('[data-gmethod]').forEach(btn => {
      btn.onclick = () => { closePointCtxMenu(); runGradientFromMenu(btn.dataset.gmethod); };
    });
    if ($('ctxSubClearGrad')) $('ctxSubClearGrad').onclick = clearSelectedPoints;
    if ($('ctxBatchPin')) $('ctxBatchPin').onclick = () => { closePointCtxMenu(); batchPinCalloutCards(selIds); };
    if ($('ctxBatchUnpin')) $('ctxBatchUnpin').onclick = () => { closePointCtxMenu(); batchUnpinCalloutCards(selIds); };
    if ($('ctxSelCompare')) $('ctxSelCompare').onclick = () => { closePointCtxMenu(); openMultiPointCompare(selIds); };
    $('ctxSelExport').onclick = () => { closePointCtxMenu(); exportSelectedPointsCsv(selIds); };
    if ($('ctxSelAiDiag')) $('ctxSelAiDiag').onclick = () => {
      closePointCtxMenu();
      const codes = selIds.slice(0, 4).map(id => state.sceneData?.points.find(p => p.id === id)?.point_code || id).join('、');
      aiWorkbench?.openCopilot(`请结合统计洞察、夹具/RPS 与质量本体对选中测点（${codes}）进行联合根因诊断`, {
        object_id: state.activeObjectId, selected_point_ids: selIds,
      });
    };
    $('ctxSelClear').onclick = clearSelectedPoints;
  }

  function showPointContextMenu(ptId, clientX, clientY) {
    if (!state.sceneData) return;
    const pt = state.sceneData.points.find(p => p.id === ptId);
    if (!pt) return;
    const inBuilder = state.fdBuilderIds.includes(pt.id);
    const targetSet = new Set(state.boxSelectedIds);
    targetSet.add(pt.id);
    const targetIds = Array.from(targetSet);
    const cnt = targetIds.length;
    const pinnedInTarget = targetIds.filter(id => !!state.pinnedCards[id]).length;
    const unpinnedInTarget = cnt - pinnedInTarget;

    const menu = $('pointCtxMenu');
    menu.innerHTML = `
      <div class="ctx-menu-head">${cnt > 1 ? `已选 ${cnt} 点 · 含 ${esc(pt.point_code)}` : `${esc(pt.point_code)} (${signedValue(pt.latest_dev,3)} mm)`}</div>
      ${buildGradientSubmenuHtml(` (${cnt} 点)`, false)}
      ${unpinnedInTarget > 0 ? `<button class="ctx-item" id="ctxBatchPin">弹出悬浮统计卡片${cnt > 1 ? ` (${cnt} 点)` : '（亦可双击）'}</button>` : ''}
      ${pinnedInTarget > 0 ? `<button class="ctx-item" id="ctxBatchUnpin">关闭悬浮统计卡片${cnt > 1 ? ` (${pinnedInTarget} 张)` : ''}</button>` : ''}
      ${cnt >= 2 ? `<button class="ctx-item" id="ctxCompareSel">多测点同图叠加对比 (${Math.min(cnt, 6)} 点)</button>` : ''}
      <button class="ctx-item" id="ctxExportSel">导出测点明细 CSV (${cnt} 点)</button>
      <div class="ctx-sep"></div>
      <button class="ctx-item" id="ctxAddFd">${inBuilder ? '从功能尺寸构建器移除' : '添加到功能尺寸构建器'}</button>
      <button class="ctx-item" id="ctxCorr">同源波动关联分析 (3D 连线)</button>
      <button class="ctx-item" id="ctxAiDiag" style="color:#005f6b;font-weight:700">本体与统计联合根因分析${cnt > 1 ? ` (${cnt} 点)` : ''}</button>
      <button class="ctx-item" id="ctxOpenSix">穿透至测点六合图 (6-Pack)</button>
      <button class="ctx-item" id="ctxFocusPt">聚焦居中该测点</button>
      ${(state.boxSelectedIds.size > 0 || state.gradientMethod) ? `<div class="ctx-sep"></div><button class="ctx-item" id="ctxClearGrad" style="color:#c81e1e">清除选中与梯度色差</button>` : ''}
    `;
    positionContextMenu(menu, clientX, clientY);

    menu.querySelectorAll('[data-gmethod]').forEach(btn => {
      btn.onclick = () => { closePointCtxMenu(); runGradientFromMenu(btn.dataset.gmethod, pt.id); };
    });
    if ($('ctxSubClearGrad')) $('ctxSubClearGrad').onclick = clearSelectedPoints;
    if ($('ctxClearGrad')) $('ctxClearGrad').onclick = clearSelectedPoints;
    if ($('ctxBatchPin')) $('ctxBatchPin').onclick = () => { closePointCtxMenu(); batchPinCalloutCards(targetIds); };
    if ($('ctxBatchUnpin')) $('ctxBatchUnpin').onclick = () => { closePointCtxMenu(); batchUnpinCalloutCards(targetIds); };
    if ($('ctxCompareSel')) $('ctxCompareSel').onclick = () => { closePointCtxMenu(); openMultiPointCompare(targetIds); };
    $('ctxExportSel').onclick = () => { closePointCtxMenu(); exportSelectedPointsCsv(targetIds); };
    $('ctxAddFd').onclick = () => { closePointCtxMenu(); toggleBuilderPoint(pt.id); };
    $('ctxCorr').onclick = () => { closePointCtxMenu(); showPointCorrelations(pt.id); };
    if ($('ctxAiDiag')) $('ctxAiDiag').onclick = () => {
      closePointCtxMenu();
      const codes = targetIds.slice(0, 4).map(id => state.sceneData?.points.find(p => p.id === id)?.point_code || id).join('、');
      aiWorkbench?.openCopilot(`请结合统计洞察、夹具/RPS 与质量本体对测点 ${codes} 进行联合根因诊断`, {
        object_id: state.activeObjectId, selected_point_ids: targetIds,
      });
    };
    $('ctxOpenSix').onclick = () => { closePointCtxMenu(); openSixPack(state.activeObjectId, 'point', pt.id); };
    $('ctxFocusPt').onclick = () => { closePointCtxMenu(); locatePoint(pt.id); };
  }

  function toggleBuilderPoint(ptId) {
    const idx = state.fdBuilderIds.indexOf(ptId);
    if (idx >= 0) {
      state.fdBuilderIds.splice(idx, 1);
    } else {
      state.fdBuilderIds.push(ptId);
      if (state.leftCollapsed) setLeftSidebar(false);
      if (!state.fdBuilderOpen) setFdBuilderOpen(true);
    }
    if (viewport) {
      viewport.builderPointIds = new Set(state.fdBuilderIds);
      viewport.render();
    }
    renderFdQuickBuilder();
    renderLeftSidebar();
  }

  function renderFdQuickBuilder() {
    const dock = $('fdQuickBuilder');
    const chipsEl = $('fdBuilderChips');
    const formEl = $('fdBuilderForm');
    const clearBtn = $('btnClearFdBuilder');
    const badgeEl = $('fdBuilderCountBadge');
    const importBtn = $('btnImport3dSelToFd');
    if (!state.sceneData || !chipsEl) return;

    const canEditFd = !!currentUser().perms.editFuncDim;
    if (dock) dock.style.display = (canEditFd && state.sideTab !== 'parts') ? 'flex' : 'none';
    if (importBtn) {
      const selN = state.boxSelectedIds.size;
      importBtn.style.display = selN >= 2 ? 'inline-block' : 'none';
      importBtn.textContent = `导入3D选中(${selN})`;
    }

    const selectedPts = state.fdBuilderIds
      .map(id => state.sceneData.points.find(p => p.id === id))
      .filter(Boolean);

    if (badgeEl) {
      badgeEl.style.display = selectedPts.length ? 'inline-block' : 'none';
      badgeEl.textContent = `${selectedPts.length}点`;
    }
    if (!selectedPts.length) {
      clearBtn.style.display = 'none';
      formEl.style.display = 'none';
      chipsEl.innerHTML = `<span style="font-size:11px;color:#64748b">点击上方测点右侧「+」或右键 3D 测点加入，支持间隙/面差/对称度/平行度/平面度等算法</span>`;
      return;
    }

    clearBtn.style.display = 'inline-block';
    formEl.style.display = 'flex';
    chipsEl.innerHTML = selectedPts.map((p, i) => `
      <span class="pt-chip">P${i + 1}: ${esc(p.point_code)} <button onclick="window.__removeBuilderPt('${esc(p.id)}')" title="移除">×</button></span>
    `).join('');

    // Auto-select smart default automotive type based on point count
    const sel = $('qbType');
    const prevType = sel.value;
    sel.innerHTML = FUNC_DIM_TYPES.filter(t=>!t.spatial).map(t => `<option value="${t.code}">${t.name}</option>`).join('');
    if (prevType && FUNC_DIM_TYPES.some(t => t.code === prevType)) {
      sel.value = prevType;
    } else if (selectedPts.length >= 4) {
      sel.value = 'DIAGONAL_DIFF';
    } else if (selectedPts.length === 3) {
      sel.value = 'FLATNESS_RANGE';
    } else if (selectedPts.length === 2 && selectedPts[0].nom_y * selectedPts[1].nom_y < 0) {
      sel.value = 'SYMMETRY';
    } else {
      sel.value = 'GAP_DIFF';
    }
    updateQuickBuilderPreview();
  }

  function updateQuickBuilderPreview() {
    if (!state.sceneData) return;
    const selectedPts = state.fdBuilderIds
      .map(id => state.sceneData.points.find(p => p.id === id))
      .filter(Boolean);
    if (!selectedPts.length) return;
    const typeObj = FUNC_DIM_TYPES.find(t => t.code === $('qbType').value) || FUNC_DIM_TYPES[0];
    const codes = selectedPts.map(p => p.point_code);
    const expr = typeObj.build(codes);
    $('qbFormulaPreview').textContent = `公式: ${expr}`;
    if (!$('qbName').dataset.userEdited) {
      const area = selectedPts[0].area || '整车';
      $('qbName').value = `${area} ${typeObj.name.split(' ')[0]} (${codes.length}点)`;
    }
  }

  function syncVectorToolbar() {
    const button=$('tbVectors'), scale=$('tbVectorScale');
    button.disabled=!viewport.boxSelectedIds.size;
    button.title=button.disabled?'请先点选或框选测点':'仅显示选中测点的偏差矢量，优先使用法向 IJK，未设置时沿 X/Y/Z 轴';
    button.classList.toggle('active',viewport.showVectors);
    button.setAttribute('aria-pressed',String(viewport.showVectors));
    scale.style.display=viewport.showVectors?'inline-block':'none';
    scale.value=String(Math.round(viewport.vectorScale*100));
  }

  function updateGradientActionBar() {
    const count = state.boxSelectedIds.size;
    $('tbClearSelection').disabled = !count && !state.gradientMethod;
    $('tbSelectionCount').textContent = count ? String(count) : '';
    const importBtn = $('btnImport3dSelToFd');
    if (importBtn) {
      importBtn.style.display = count >= 2 ? 'inline-block' : 'none';
      importBtn.textContent = `导入3D选中(${count})`;
    }
    if (viewport) {
      viewport.setPointSelection(state.boxSelectedIds);
      syncVectorToolbar();
    }
  }

  function computeAndApplyGradient(silent = false, methodOverride = null) {
    if (!state.sceneData || state.boxSelectedIds.size === 0) {
      if (!silent) toast('请先左键点选或框选需要分析的测点，再右键计算梯度色差', 'err');
      return;
    }
    const method = methodOverride || state.gradientMethod || 'TOL_PCT';
    state.gradientMethod = method;
    const colorMap = {};
    let legendBands = [];

    if (method === 'TOL_PCT') {
      const cs = state.colorScales.find(c => c.metric_type === 'TOL_PCT') || state.sceneData.color_scale;
      legendBands = cs.bands;
      state.sceneData.points.forEach(p => {
        if (!state.boxSelectedIds.has(p.id)) return;
        const pct = p.tol_pct;
        const b = (cs.id === 'cs_tol_pct' && p.level !== 'OK' && cs.bands.find(x => x.level === p.level))
          || cs.bands.find((x, i) => (i ? pct > x.min : pct >= x.min) && pct <= x.max)
          || cs.bands[cs.bands.length - 1];
        colorMap[p.id] = b.color;
      });
    } else if (method === 'ABS_MM') {
      const cs = state.colorScales.find(c => c.metric_type === 'ABS_MM') || {
        bands: [
          { label: '≤0.3mm', min: 0, max: 0.3, color: '#15803d' },
          { label: '0.3~0.6', min: 0.3, max: 0.6, color: '#65a30d' },
          { label: '0.6~1.0', min: 0.6, max: 1.0, color: '#eab308' },
          { label: '1.0~1.5', min: 1.0, max: 1.5, color: '#dc2626' },
          { label: '>1.5mm', min: 1.5, max: 9999, color: '#7e22ce' }
        ]
      };
      legendBands = cs.bands;
      state.sceneData.points.forEach(p => {
        if (!state.boxSelectedIds.has(p.id)) return;
        const v = Math.abs(p.latest_dev);
        const b = cs.bands.find((x, i) => i === 0 ? (v >= x.min && v <= x.max) : (v > x.min && v <= x.max)) || cs.bands[cs.bands.length - 1];
        colorMap[p.id] = b.color;
      });
    } else if (method === 'CPK') {
      legendBands = [
        { label: 'Cpk≥1.67', color: '#16a34a' },
        { label: '1.33~1.67', color: '#84cc16' },
        { label: '1.00~1.33', color: '#facc15' },
        { label: '<1.00', color: '#ef4444' }
      ];
      state.sceneData.points.forEach(p => {
        if (!state.boxSelectedIds.has(p.id)) return;
        colorMap[p.id] = C.cpkCellColor(p.spc.cpk).bg;
      });
    } else {
      // SIX_SIGMA
      legendBands = [
        { label: '6σ≤0.8', color: '#16a34a' },
        { label: '0.8~1.2', color: '#84cc16' },
        { label: '1.2~1.6', color: '#facc15' },
        { label: '1.6~2.0', color: '#ef4444' },
        { label: '>2.0mm', color: '#9333ea' }
      ];
      state.sceneData.points.forEach(p => {
        if (!state.boxSelectedIds.has(p.id)) return;
        const s6 = p.spc.six_sigma || 0;
        colorMap[p.id] = s6 <= 0.8 ? '#16a34a' : (s6 <= 1.2 ? '#84cc16' : (s6 <= 1.6 ? '#facc15' : (s6 <= 2.0 ? '#ef4444' : '#9333ea')));
      });
    }

    state.sceneData.points.forEach(p => {
      if (p.latest_dev == null && state.boxSelectedIds.has(p.id)) colorMap[p.id] = '#cbd5e1';
    });
    viewport.gradientColorMap = colorMap;
    viewport.render();
    const leg = $('legend3d');
    const titleMap = { TOL_PCT: '公差占比%', ABS_MM: '绝对偏差mm', CPK: 'Cpk能力', SIX_SIGMA: '6σ波动' };
    leg.innerHTML = `<b style="color:#073b52">梯度(${titleMap[method]}):</b>` +
      legendBands.map(b => `<span class="legend-chip"><i class="legend-swatch" style="background:${b.color}"></i>${b.label.split(' ')[0]}</span>`).join('');
    leg.style.display = 'flex';
    if (!silent) toast(`已完成 ${state.boxSelectedIds.size} 个选中测点的【${titleMap[method]}】梯度色差计算与渲染`, 'ok');
  }

  function clearSelectedPoints() {
    closePointCtxMenu();
    viewport.focusId=null;
    clearGradientSelection();
    renderLeftSidebar();
  }

  function clearGradientSelection() {
    state.boxSelectedIds.clear();
    state.gradientMethod = null;
    if (viewport) viewport.gradientColorMap = null;
    $('legend3d').style.display = 'none';
    updateGradientActionBar();
  }

  function sampleParams(objId, windowN = -1, shift = 'FOLLOW', key = 'window_n') {
    const sc = state.sampleScope;
    const follow = windowN === -1;
    const qs = new URLSearchParams({shift: shift === 'FOLLOW' ? state.globalShift || 'ALL' : shift});
    qs.set(key, follow ? (sc.mode === 'date_range' ? 0 : sc.windowN) : windowN);
    if (follow && sc.mode === 'date_range') {
      if (sc.startTime) qs.set('start_time', sc.startTime);
      if (sc.endTime) qs.set('end_time', sc.endTime);
    }
    if (!sc.objectId || sc.objectId===objId) {
      if(sc.deviceCode) qs.set('device_code',sc.deviceCode);
      if(sc.remeasureSeq) qs.set('remeasure_seq',sc.remeasureSeq);
    }
    if (follow && shift === 'FOLLOW' && sc.last1Vin && objId === state.activeObjectId && (!sc.objectId || sc.objectId===objId))
      qs.set('last1_vin', sc.last1Vin);
    return qs;
  }

  function followObject(id) {
    const sc=state.sampleScope;
    if((sc.objectId || state.activeObjectId)!==id) {
      sc.last1Vin='';
      sc.deviceCode='';
      sc.remeasureSeq='';
      state.playbackVin='';
      state.insightsCache=null;
      $('carpetAreaSelect').value='ALL';
      $('carpetKpc').value='ALL';
    }
    sc.objectId=id;
    state.activeObjectId=id;
    for(const key of ['carpetObjSelect','sixObjSelect','spcObjSelect','fdObjSelect']) $(key).value=id;
    updateSampleTriggerLabel();
  }

  let sceneRequest = 0, frameController = null;
  function renderSceneTitle(data) {
    $('breadcrumb3d').textContent = data.object.breadcrumb +
      (data.playback_vin ? `  |  回放单车: ${data.playback_vin}` : '');
    const blBtn = $('baseline3dBadge');
    if (blBtn) {
      const bl = data.active_baseline;
      if (bl) {
        blBtn.style.display = 'inline-flex';
        blBtn.classList.toggle('drifted', !bl.in_sync);
        blBtn.textContent = bl.in_sync ? `基线 ${bl.baseline_code}` : `基线偏移 · ${bl.baseline_code}`;
        blBtn.title = bl.in_sync
          ? `已锁定基线 ${bl.baseline_code} (SHA-256: ${bl.spec_hash})，当前规格一致 — 点击查看详情`
          : `当前实时公差或数模已偏离锁定基线 ${bl.baseline_code} — 点击核验差异`;
        blBtn.onclick = () => metrologyAdvanced?.openGovernanceForObject(data.object.id, 'baselines');
      } else {
        blBtn.style.display = 'none';
      }
    }
  }
  async function loadObjectInto3D(objId, useDefaultPins = false, preservePins = false) {
    if (!objId || !state.objects.some(obj => obj.id === objId) || !currentUser().perms.view3d) return;
    stopVinPlayback();
    const request = ++sceneRequest;
    if (state.activeObjectId !== objId) {
      state.playbackVin = '';
      state.sampleScope.last1Vin = '';
    }
    followObject(objId);
    const sc = state.sampleScope || { mode: 'latest_n', windowN: 30, startTime: '', endTime: '', last1Vin: '' };
    const qs = sampleParams(objId);
    const detailQuery = qs.toString();
    qs.set('sample_mode', sc.mode || 'latest_n');
    qs.set('compact', '1');
    if (state.playbackVin) qs.set('vin', state.playbackVin);
    const qStr = qs.toString() ? `?${qs.toString()}` : '';
    let data, geometry;
    try {
      data = await api(`/api/v1/objects/${encodeURIComponent(objId)}/scene-state${qStr}`);
      if (request !== sceneRequest) return;
      geometry = await window.SceneAssets.load(api,data);
    } catch (error) {
      if (request === sceneRequest) {
        $('breadcrumb3d').textContent = '场景更新失败，当前画面保留上次结果，请重新选择样本范围';
        toast('场景更新失败，请重新选择样本范围或检查连接', 'err');
      }
      throw error;
    }
    if (request !== sceneRequest) return;
    state.insightsCache = null;
    state.sceneData = data;
    data.detailQuery = detailQuery;
    data.request = request;
    updateActiveObjectTrigger();
    renderSceneTitle(data);

    // Update unified top-bar sample trigger label
    updateSampleTriggerLabel(data.sample_scope);
    if (!preservePins) {
      stopVinPlayback();
      state.activeFuncDimIds.clear();
      state.pinnedCards = {};
      state.cardPage=0;
      state.fdBuilderIds = [];
      state.leftShowAll = false;
      state.insightsCache = null;
      clearGradientSelection();
      if (viewport) {
        viewport.focusId=null;
        viewport.previous3d=null;
        viewport.builderPointIds = new Set();
        viewport.setCorrelationLinks([]);
        $('btnClearCorrLinks').style.display = 'none';
      }
    }
    const hasNoModel = data.geometry_source === 'NONE' || !data.active_model;
    const effMeshType = hasNoModel ? 'none' : data.object.mesh_type;
    viewport.setModelType(effMeshType, JSON.stringify([objId, hasNoModel ? 'NONE' : data.geometry_source, data.active_model]), !preservePins, geometry);
    applySceneTo3D();
    renderEmptyModelOverlay(data);

    renderLeftSidebar();
    renderFdQuickBuilder();
    renderRightFdDrawer();
    renderVinScrubber();
    if (state.gradientMethod && state.boxSelectedIds.size > 0) computeAndApplyGradient(true);
    if ($('insightDrawer').classList.contains('open')) loadAndRenderInsights(true);
    if (state.stageMode === 'report') renderReportSubView();
  }

  function renderEmptyModelOverlay(data) {
    const box = $('stage3dEmptyModel');
    if (!box) return;
    if (!data || (data.geometry_source !== 'NONE' && data.active_model)) {
      box.hidden = true;
      box.innerHTML = '';
      box.classList.remove('has-points');
      return;
    }
    const hasPts = (data.points || []).length > 0;
    const canEdit = !!currentUser().perms?.editMasterData;
    box.classList.toggle('has-points', hasPts);
    box.hidden = false;
    box.innerHTML = `<div class="stage-empty-card">
      <div class="stage-empty-title">${hasPts ? '当前对象尚未上传轻量化 3D 数模（仅展示测点空间位置）' : '尚未上传轻量化 3D 数模'}</div>
      <div class="stage-empty-desc">「${esc(data.object.name)}」目前未绑定任何轻量化数模文件（支持 .3dxml / .glb / .stl / .obj）。上传并激活数模后，3D 工作台将自动还原整车坐标系并渲染几何体。</div>
      ${canEdit ? `<button type="button" class="btn btn-sm btn-primary" id="btnGoUploadModel3d">去上传轻量化数模</button>` : ''}
    </div>`;
    if ($('btnGoUploadModel3d')) {
      $('btnGoUploadModel3d').onclick = async () => {
        await switchView('view_master', data.object.id);
        $('btnUploadModel')?.click();
      };
    }
  }

  function applySceneTo3D() {
    if (!state.sceneData || !viewport) return;
    const pts = state.sceneData.points.map(p => ({
      id: p.id, code: p.point_code, desc: p.feature_desc, area: p.area, axis: p.axis,
      pos3d: p.pos3d, vector3d: p.vector3d, latestDev: p.latest_dev, color: p.color,
      cpkColor: C.cpkCellColor(p.spc.cpk).bg
    }));
    viewport.playbackActive = !!(state.vinScrubberOpen || state.playbackVin);
    viewport.setPoints(pts, false);

    const links = [];
    state.sceneData.functional_dims.forEach(fd => {
      if (!state.activeFuncDimIds.has(fd.id) || fd.source_point_ids.length < 2) return;
      const p1 = state.sceneData.points.find(p => p.id === fd.source_point_ids[0]);
      const p2 = state.sceneData.points.find(p => p.id === fd.source_point_ids[1]);
      if (p1 && p2) {
        links.push({
          id: fd.id, p1: p1.pos3d, p2: p2.pos3d, color: fd.color,
          label: `${fd.func_code}: ${latestText(fd)}`
        });
      }
    });
    viewport.setFuncLinks(links);
    renderCalloutCards();
  }

  function render3DLegend() {
    const cs = state.sceneData?.color_scale;
    if (!cs) return;
    $('legend3d').innerHTML = `<b style="color:#073b52">${cs.metric_type === 'CPK' ? 'Cpk' : '梯度色差'}:</b>` +
      cs.bands.map(b => `<span class="legend-chip"><i class="legend-swatch" style="background:${b.color}"></i>${b.label.split(' ')[0]}</span>`).join('');
  }

  let cardEntries=[], cardPages=1, cardBox;
  function showCardPage(id) {
    renderCalloutCards(false,id);
  }

  function pinCalloutCard(id,type='point') {
    if(Object.hasOwn(state.pinnedCards,id)) delete state.pinnedCards[id];
    else {
      const pt=state.sceneData.points.find(p=>p.id===id);
      if(pt) pt.detailFailed=false;
      state.pinnedCards[id]={type};
    }
    showCardPage(id);
    renderLeftSidebar();
  }

  // Batch pins added in one UI action and retain the trends across VIN changes.
  async function loadCardDetails(scene) {
    if (scene !== state.sceneData || scene.request !== sceneRequest) return;
    const visibleIds=new Set(cardEntries.map(([id])=>id));
    const pending = scene.points.filter(p => {
      const meta=state.pinnedCards[p.id];
      if(!visibleIds.has(p.id) || meta?.type!=='point' || p.recent_trend || p.detailPending || p.detailFailed) return false;
      // Keep exclusion evidence available even when the trend is hidden.
      return p.excluded_count>0 || !window.CardLayout.isCompact(meta,cardBox.height) ||
        state.settings.compactFields.includes('trend');
    }).slice(0,100);
    if (!pending.length) return;
    pending.forEach(p => { p.detailPending = true; });
    const params = new URLSearchParams(scene.detailQuery);
    params.set('ids', JSON.stringify(pending.map(p => p.id)));
    try {
      const data = await api(`/api/v1/objects/${encodeURIComponent(scene.object.id)}/card-details?${params}`);
      if (scene !== state.sceneData || scene.request !== sceneRequest) return;
      if (data.revision !== scene.revision) {
        await loadObjectInto3D(scene.object.id, false, true);
        return;
      }
      pending.forEach(p => Object.assign(p, data.points[p.id], {detailPending:false}));
    } catch (err) {
      if (scene !== state.sceneData || scene.request !== sceneRequest) return;
      pending.forEach(p => { p.detailPending = false; p.detailFailed = true; });
    }
    renderCalloutCards();
  }

  function updateCardUsage() {
    const count=Object.keys(state.pinnedCards).length;
    $('tbCardUsage').textContent=count?String(count):'';
    $('tbClearCards').title=`关闭全部 ${count} 张卡片和功能尺寸连线，保留选中测点`;
    $('cardPager').hidden=cardPages<=1;
    $('cardPrev').disabled=state.cardPage===0;
    $('cardNext').disabled=state.cardPage>=cardPages-1;
    const reduced=cardBox.capacity<state.settings.maxCards;
    $('cardTotal').textContent=`本页 ${cardEntries.length} / 共 ${count} 张`+
      (reduced && cardPages>1?` · 画布可放 ${cardBox.capacity} 张`:'');
    const picker=$('cardPage');
    if(picker.options.length!==cardPages) {
      picker.replaceChildren();
      for(let i=0;i<cardPages;i++) picker.add(new Option(`第 ${i+1} / ${cardPages} 页`,String(i)));
    }
    picker.value=String(state.cardPage);
  }

  function renderCalloutCards(reset=false,targetId) {
    const host=$('calloutLayer');
    if(!host || !state.sceneData || !viewport?.width) return;
    const entries=Object.entries(state.pinnedCards);
    const pages=window.CardLayout.paginate(entries,viewport.width,viewport.height,
      state.settings.maxCards,$('insightDrawer').classList.contains('open'));
    const keepId=targetId || (reset && cardEntries[0]?.[0]);
    if(keepId) {
      const page=pages.findIndex(group=>group.entries.some(([id])=>id===keepId));
      if(page>=0) state.cardPage=page;
    }
    cardPages=pages.length;
    state.cardPage=Math.max(0,Math.min(state.cardPage,cardPages-1));
    const {box,entries:nextEntries}=pages[state.cardPage];
    cardBox=box;
    const pageIds=new Set(nextEntries.map(([id])=>id));
    if(pageIds.size!==viewport.pinnedCardIds.size || [...pageIds].some(id=>!viewport.pinnedCardIds.has(id))) {
      viewport.pinnedCardIds=pageIds;
      viewport.render();
    }
    cardEntries=nextEntries;
    updateCardUsage();
    const scene = state.sceneData;
    if (Object.keys(state.pinnedCards).length && !scene.cardsQueued) {
      scene.cardsQueued = true;
      queueMicrotask(() => { scene.cardsQueued = false; loadCardDetails(scene); });
    }
    host.innerHTML = '';

    cardEntries.forEach(([id, meta]) => {
      let detailFailed, title, coordsText, frameText="", desc, area, upp, low, spc, trend, tType, currentDev, currentOot, tolType = 'BILATERAL';
      if (meta.type === 'fd') {
        const fd = state.sceneData.functional_dims.find(x => x.id === id);
        if (!fd) return;
        title = fd.func_code; coordsText = `功能尺寸 | ${fd.formula_expr.slice(0, 28)}`;
        desc = fd.name; area = fd.area; upp = fd.upp_tol; low = fd.low_tol;
        spc = fd.spc; trend = fd.recent_trend; tType = 'fd'; currentDev = fd.latest_dev; currentOot = fd.is_oot;
      } else {
        const pt = state.sceneData.points.find(x => x.id === id);
        if (!pt) return;
        detailFailed = pt.detailFailed;
        title = pt.point_code; coordsText = `x=${pt.nom_x.toFixed(2)}, y=${pt.nom_y.toFixed(2)}, z=${pt.nom_z.toFixed(2)}`;
        if(pt.model_xyz) {
          const xyz=pt.model_xyz.map(v=>Number(v.toFixed(3))).join(', ');
          const ijk=pt.vector3d?.map(v=>Number(v.toFixed(5))).join(', ') || '未指定';
          frameText=`数模 XYZ (mm)  ${xyz} ｜ 数模 IJK  ${ijk}`;
        }
        desc = pt.feature_desc; area = pt.area; upp = pt.upp_tol; low = pt.low_tol;
        spc = pt.spc; trend = pt.recent_trend; tType = 'point'; currentDev = pt.latest_dev; currentOot = pt.is_oot; tolType = pt.tol_type;
      }

      const isPlayback = !!(state.playbackVin && state.sceneData.playback_vin);
      const designatedLast1 = state.sceneData.sample_scope?.last1_vin || '';
      const highlightVin = isPlayback ? state.sceneData.playback_vin : designatedLast1;
      const valShown = currentDev;
      const fine = C.fineTolerance(upp, low);
      const valLabel = isPlayback ? '当前VIN' : (designatedLast1 ? '指定L1' : 'Last 1');
      const fmt = v => (v === null || v === undefined || !isFinite(v)) ? 'N/A' : v.toFixed(3);
      const cpSty = C.cpkCellColor(spc.cp), cpkSty = C.cpkCellColor(spc.cpk);
      const oneLineMeta = `${coordsText} | ${desc}`;
      const compact=window.CardLayout.isCompact(meta,cardBox.height);
      const selection=compact?state.settings.compactFields:undefined;
      const showTrend=!compact || selection.includes('trend');
      const showMeta=!compact || selection.includes('meta');
      const rows=window.CardLayout.metricRows(selection);
      const cells={
        'USL':`<td class="lbl">USL</td><td class="val">${tolType === 'UNILATERAL_LOWER' ? '—' : signedValue(upp,fine?3:2)}</td>`,
        'Area':`<td class="lbl">Area</td><td class="val" style="font-family:var(--sans);font-size:10px">${esc(area)}</td>`,
        'LSL':`<td class="lbl">LSL</td><td class="val">${tolType === 'UNILATERAL_UPPER' ? '—' : numberText(low,fine?3:2)}</td>`,
        'Mean':`<td class="lbl">Mean</td><td class="val">${signedValue(spc.mean,3)}</td>`,
        'Range':`<td class="lbl">Range</td><td class="val">${numberText(spc.range,3)}</td>`,
        'CP':`<td class="lbl">CP</td><td class="val" style="background:${cpSty.bg};color:${cpSty.fg}">${fmt(spc.cp)}</td>`,
        'PP':`<td class="lbl">PP</td><td class="val">${fmt(spc.pp)}</td>`,
        'CPK':`<td class="lbl">CPK</td><td class="val" style="background:${cpkSty.bg};color:${cpkSty.fg}">${fmt(spc.cpk)}</td>`,
        'PPK':`<td class="lbl">PPK</td><td class="val">${fmt(spc.ppk)}</td>`,
        'Last 1':`<td class="lbl" style="${(isPlayback || designatedLast1) ? 'background:#e0f2fe;color:#0369a1' : ''}">${valLabel}</td><td class="val" style="color:${(currentOot) ? '#dc2626' : ((isPlayback || designatedLast1) ? '#0369a1' : '#0f172a')}">${signedValue(valShown,fine?4:3)}</td>`,
        '6σ':`<td class="lbl">6σ</td><td class="val">${numberText(spc.six_sigma,3)}</td>`,
        'Pass%':`<td class="lbl">Pass%</td><td class="val">${numberText(spc.pass_rate,1)}%</td>`
      };
      const card = document.createElement('div');
      card.className = 'callout-card';
      card.classList.toggle('is-compact',compact);
      const compactH=cardBox.small || window.CardLayout.small;
      card.style.setProperty('--card-height',(compact?compactH:window.CardLayout.large)+'px');
      const chartHeight=compact?Math.max(26,compactH-32-rows.length*13-(showMeta?15:0)):68;
      card.dataset.itemId = id;
      card.classList.toggle('focused',id===viewport.focusId);
      card.style.zIndex=String(meta.z || 0);
      card.addEventListener('pointerdown', () => {
        meta.z=1+Math.max(0,...cardEntries.map(([,m])=>m.z || 0));
        card.style.zIndex=String(meta.z);
      });
      card.innerHTML = `
        <div class="callout-head">
          <div style="min-width:0;flex:1">
            <div class="callout-title" title="${esc(title)} · ${esc(oneLineMeta)}${frameText?` · ${esc(frameText)}`:''}">${esc(title)}</div>
            ${showMeta?`<div class="callout-meta-line mono">${esc(oneLineMeta)}</div>`:''}
          </div>
          <div class="callout-actions">
            <button type="button" class="callout-icon-btn btn-card-compact" aria-pressed="${compact}" title="${compact?'展开完整卡片':'切换为紧凑卡片'}">${compact?'展开':'紧凑'}</button>
            <button class="callout-icon-btn btn-jump-6pack">六合图</button>
            <button class="callout-icon-btn btn-close-card">✕</button>
          </div>
        </div>
        ${rows.length?`<table class="callout-grid">${rows.map(row=>
          `<tr>${row.map(key=>cells[key]).join('')}${row.length===1?'<td colspan="2"></td>':''}</tr>`
        ).join('')}</table>`:''}
        ${showTrend?`<div class="callout-chart">${trend ? C.renderMiniTrendSVG(trend, upp, low, { id, type: tType, tolType, activeVin: highlightVin, chartHeight, processEvents: state.sceneData?.process_events || [] }) :
          (detailFailed ? '趋势加载失败，请重新打开卡片' : '正在加载趋势')}</div>`:''}
        ${(trend && tType === 'point' && state.sceneData.points.find(x => x.id === id)?.excluded_count > 0)
          ? `<div class="callout-excl-bar"><span>⚠ 已剔除 ${state.sceneData.points.find(x => x.id === id).excluded_count} 个异常样本</span><button class="btn-restore-excl" data-pt-id="${esc(id)}">一键恢复</button></div>`
          : ''}
      `;

      card.querySelector('.btn-card-compact').onclick=()=>{
        meta.compact=!compact;
        showCardPage(id);
        const updated=Array.from(host.children).find(el=>el.dataset.itemId===id);
        updated?.querySelector('.btn-card-compact').focus({preventScroll:true});
      };
      const restBtn = card.querySelector('.btn-restore-excl');
      if (restBtn) {
        restBtn.addEventListener('click', async e => {
          e.stopPropagation();
          const ptObj = state.sceneData.points.find(x => x.id === id);
          if (!ptObj || !ptObj.excluded_samples?.length) return;
          for (const ex of ptObj.excluded_samples) {
            await api(`/api/v1/measurements/${ex.id}/outlier`, { method: 'PATCH', body: { is_outlier: false, reason: '卡片一键恢复' } });
          }
          toast(`已恢复 ${ptObj.point_code} 的 ${ptObj.excluded_samples.length} 个被剔除样本并重算`, 'ok');
          await loadObjectInto3D(state.activeObjectId, false, true);
        });
      }

      // Keep the model-frame readout in the tooltip to preserve both card sizes.
      const metaEl = card.querySelector('.callout-meta-line');
      if (metaEl) {
        metaEl.addEventListener('mouseenter', () => {
          if (frameText || metaEl.scrollWidth > metaEl.clientWidth + 1) {
            const rect = metaEl.getBoundingClientRect();
            showGlobalTip(
              `<div style="font-weight:700;color:#38bdf8">${esc(title)}</div><div>${esc(coordsText)}</div>${frameText?`<div>${esc(frameText)}</div>`:''}<div style="color:#e2e8f0">${esc(desc)}</div>`,
              rect.left + rect.width / 2,
              rect.top
            );
          }
        });
        metaEl.addEventListener('mouseleave', hideGlobalTip);
      }

      const head = card.querySelector('.callout-head');
      head.addEventListener('pointerdown', e => {
        if (e.button!==0 || !e.isPrimary || e.target.closest('button')) return;
        hideGlobalTip();
        const sx=e.clientX, sy=e.clientY, ox=meta.x, oy=meta.y;
        const pointer=e.pointerId;
        let current=card;
        const onMove=ev=>{
          if(ev.pointerId!==pointer) return;
          // Trend responses can rebuild the card while the pointer is still down.
          if(!current.isConnected) {
            current=Array.from(host.children).find(el=>el.dataset.itemId===id);
            if(!current || state.pinnedCards[id]!==meta) return finish();
          }
          current.classList.add('dragging');
          window.CardLayout.drag(meta,ox+ev.clientX-sx,oy+ev.clientY-sy,
            host.getBoundingClientRect(),current.getBoundingClientRect());
          current.style.left=meta.x+'px';
          current.style.top=meta.y+'px';
          updateLeaderLines();
        };
        const finish=ev=>{
          if(ev?.pointerId!=null && ev.pointerId!==pointer) return;
          current?.classList.remove('dragging');
          window.removeEventListener('pointermove',onMove);
          window.removeEventListener('pointerup',finish);
          window.removeEventListener('pointercancel',finish);
          window.removeEventListener('blur',finish);
        };
        window.addEventListener('pointermove',onMove);
        window.addEventListener('pointerup',finish);
        window.addEventListener('pointercancel',finish);
        window.addEventListener('blur',finish);
      });
      card.querySelector('.btn-close-card').addEventListener('click', () => {
        delete state.pinnedCards[id];
        if(tType==='fd') { state.activeFuncDimIds.delete(id); applySceneTo3D(); renderRightFdDrawer(); }
        renderCalloutCards(); renderLeftSidebar();
      });
      card.querySelector('.btn-jump-6pack').addEventListener('click', () => openSixPack(state.activeObjectId, tType, id, highlightVin));

      // Items 1 & 9: Global unclipped hover tooltip + right-click delete sample point & recalculate SPC!
      bindChartPointEvents(card.querySelector('.callout-chart'), async () => {
        await loadObjectInto3D(state.activeObjectId, false, true);
      });

      host.appendChild(card);
    });
    const layer=host.getBoundingClientRect();
    const cards=Array.from(host.children);
    for(const card of cards) {
      const meta=state.pinnedCards[card.dataset.itemId];
      const rect=card.getBoundingClientRect();
      if(!rect.width || !rect.height) continue;
      meta.width=rect.width;
      meta.height=rect.height;
      if(meta.manual) window.CardLayout.restore(meta,layer,rect);
    }
    window.CardLayout.place(cardEntries,cardBox,cardAnchor,reset);
    for(const card of cards) {
      const meta=state.pinnedCards[card.dataset.itemId];
      card.style.left=meta.x+'px';
      card.style.top=meta.y+'px';
    }
    updateLeaderLines();
  }

  function cardAnchor(id) {
    const meta=state.pinnedCards[id];
    if(!meta) return null;
    let anchor = null;
    if (meta.type === 'fd') {
      const fd = state.sceneData.functional_dims.find(f => f.id === id);
      if (fd && fd.source_point_ids.length >= 2) {
        const p1 = state.sceneData.points.find(p => p.id === fd.source_point_ids[0]);
        const p2 = state.sceneData.points.find(p => p.id === fd.source_point_ids[1]);
        if (p1 && p2) anchor = viewport.project([(p1.pos3d[0] + p2.pos3d[0]) / 2, (p1.pos3d[1] + p2.pos3d[1]) / 2, (p1.pos3d[2] + p2.pos3d[2]) / 2]);
      }
    } else {
      anchor = viewport.getPointScreenCoords(id);
      if (!anchor) {
        const pt = state.sceneData.points.find(p => p.id === id);
        if (pt) anchor = viewport.project(pt.pos3d);
      }
    }
    return anchor;
  }

  let leaderTimer;
  function onViewportRendered() {
    updateLeaderLines();
    clearTimeout(leaderTimer);
    if(cardEntries.length<2) return;
    leaderTimer=setTimeout(()=>{
      const host=$('calloutLayer');
      if(state.activeView!=='view_3d' || host.querySelector('.dragging') || !state.sceneData) return;
      if(!window.CardLayout.untangle(cardEntries,cardAnchor)) return;
      for(const card of host.children) {
        const m=state.pinnedCards[card.dataset.itemId];
        card.style.left=m.x+'px';
        card.style.top=m.y+'px';
      }
      updateLeaderLines();
    },200);
  }

  function updateLeaderLines() {
    const svg = $('leaderSvg');
    if (!svg || !viewport || !state.sceneData) return;
    const html = [];
    cardEntries.forEach(([id, meta]) => {
      const anchor=cardAnchor(id);
      const line=window.CardLayout.leader(anchor,meta);
      if(!line) return;
      const {ex,ey}=line;
      html.push(`<line x1="${ex.toFixed(1)}" y1="${ey.toFixed(1)}" x2="${anchor.sx.toFixed(1)}" y2="${anchor.sy.toFixed(1)}" stroke="#dc2626" stroke-width="1.35"/>` +
        `<circle cx="${anchor.sx.toFixed(1)}" cy="${anchor.sy.toFixed(1)}" r="3.6" fill="#dc2626" stroke="#fff" stroke-width="1.2"/>`);
    });
    const content=html.join('');
    if(svg.dataset.lastFocus!==String(viewport.focusId)) {
      svg.dataset.lastFocus=String(viewport.focusId);
      for(const card of $('calloutLayer').children) card.classList.toggle('focused',card.dataset.itemId===viewport.focusId);
    }
    if(svg.lastMarkup!==content) { svg.innerHTML=content; svg.lastMarkup=content; }
  }

  function locatePoint(id) {
    if(state.stageMode==='report') document.querySelector('[data-stagemode="3d"]').click();
    const pt=state.sceneData.points.find(p=>p.id===id);
    if(!pt) return toast('当前对象没有该测点','err');
    const axis=['x','y','z'].indexOf(viewport.sectionAxis);
    if(axis>=0 && pt.pos3d[axis]>viewport.sectionPos*2.2*[1,0.5,0.55][axis]) {
      return toast('测点位于剖切范围外，请调整或关闭剖切','info');
    }
    if($('insightDrawer').classList.contains('open')) $('insightDrawer').classList.remove('open');
    if(!viewport.focusOnPoint(id)) return toast('测点定位失败，请刷新当前场景','err');
    $('tbTogglePts').classList.add('active');
    showCardPage(id);
    if(cardEntries.some(([,m])=>!m.manual && m.x<viewport.width/2+35 && m.x+252>viewport.width/2-35 &&
      m.y<viewport.height/2+22 && m.y+m.height>viewport.height/2-45)) renderCalloutCards(true);
  }

  function update3dStatusBar(filteredCount = null, totalCount = null) {
    const bar = $('stage3dStatusBar');
    if (!bar) return;
    const pills = [];
    if (viewport?.boxSelectMode) {
      pills.push(`<span class="stage-status-pill">框选模式 · 拖动框选测点，右键执行操作 <button type="button" id="btnExitBoxSelectPill">退出</button></span>`);
    }
    const kw = ($('sideSearch')?.value || '').trim();
    const hasFilter = (state.leftFilter && state.leftFilter !== 'ALL') || !!kw;
    if (state.syncFilter3d && hasFilter && state.sceneData) {
      const tot = totalCount ?? state.sceneData.points.length;
      const vis = filteredCount ?? (viewport?.visiblePointIds ? viewport.visiblePointIds.size : tot);
      pills.push(`<span class="stage-status-pill">3D 仅显示筛选测点 (${vis}/${tot}) <button type="button" id="btnResetSyncFilterPill">恢复全显</button></span>`);
    }
    bar.innerHTML = pills.join('');
    bar.classList.toggle('visible', pills.length > 0);
    if ($('btnExitBoxSelectPill')) {
      $('btnExitBoxSelectPill').onclick = () => {
        viewport.setBoxSelectMode(false);
        $('tbBoxSelect').classList.remove('active');
        update3dStatusBar();
      };
    }
    if ($('btnResetSyncFilterPill')) {
      $('btnResetSyncFilterPill').onclick = () => {
        state.syncFilter3d = false;
        if ($('chkSyncFilter3d')) $('chkSyncFilter3d').checked = false;
        renderLeftSidebar();
      };
    }
  }

  function renderLeftSidebar() {
    if (!state.sceneData) return;
    const pts = state.sceneData.points || [];
    const fds = state.sceneData.functional_dims || [];
    if ($('sidePtCount')) $('sidePtCount').textContent = pts.length;
    if ($('sideFdCount')) $('sideFdCount').textContent = fds.length;

    const tab = state.sideTab || 'all';
    const isParts = tab === 'parts';
    if ($('leftSearchFilterWrap')) $('leftSearchFilterWrap').style.display = isParts ? 'none' : 'flex';
    if ($('syncFilter3dWrap')) $('syncFilter3dWrap').style.display = (tab === 'fds' || isParts) ? 'none' : 'flex';
    if ($('fdQuickBuilder')) $('fdQuickBuilder').style.display = (currentUser().perms.editFuncDim && !isParts) ? 'flex' : 'none';

    const body = $('leftTreeBody');
    if (isParts) {
      const parts = viewport.getParts();
      const isNone = state.sceneData.geometry_source === 'NONE' || !state.sceneData.active_model;
      const isGlb = !isNone && state.sceneData.geometry_source === 'GLB';
      const fmtLabel = state.sceneData.active_model?.source_format || 'GLB';
      const source = esc(isNone ? '未绑定数模' : `${isGlb ? fmtLabel : '演示网格'} · ${state.sceneData.active_model?.version || '未绑定'}`);
      const visCount = parts.filter(p => p.visible).length;
      const allVis = parts.length > 0 && visCount === parts.length;
      const noneVis = visCount === 0;
      const bulkBar = parts.length ? `
        <div style="display:flex;align-items:center;justify-content:space-between;gap:6px;padding:5px 7px;margin-bottom:4px;background:#f8fafc;border:1px solid #e2ebf2;border-radius:5px;font-size:11px">
          <label style="display:flex;align-items:center;gap:5px;cursor:pointer;font-weight:600;color:#073b52">
            <input type="checkbox" id="chkAllPartsVis" ${allVis ? 'checked' : ''}/>
            <span>全部数模 <span class="mono" style="color:#64748b">(${visCount}/${parts.length})</span></span>
          </label>
          <span style="display:flex;gap:4px">
            <button type="button" class="tree-area-ctrl" id="btnPartsShowAll" ${allVis ? 'disabled style="opacity:.45;cursor:default"' : ''}>全选</button>
            <button type="button" class="tree-area-ctrl" id="btnPartsHideAll" ${noneVis ? 'disabled style="opacity:.45;cursor:default"' : ''}>全隐藏</button>
          </span>
        </div>` : '';
      body.innerHTML = `<div class="tree-group-title">
          <span>轻量化装配结构</span>
          <span id="modelSource" class="model-source${isGlb ? ' real' : ''}" title="${source}">${source}</span>
        </div>` + bulkBar +
        (parts.length
          ? parts.map(p => `<label class="pt-item"><input type="checkbox" class="part-vis-cb" data-part-id="${esc(p.id)}" ${p.visible ? 'checked' : ''}/><span>${esc(p.name)}</span></label>`).join('')
          : `<div style="padding:24px 12px;text-align:center;color:#64748b;font-size:12px;line-height:1.6">当前测量对象尚未上传轻量化 3D 数模<br/>请前往「测量对象主数据管理」上传 .3dxml / .glb / .stl / .obj 模型</div>`);
      const masterCb = $('chkAllPartsVis');
      if (masterCb) {
        masterCb.indeterminate = visCount > 0 && visCount < parts.length;
        masterCb.addEventListener('change', () => { viewport.setAllPartsVisible(masterCb.checked); renderLeftSidebar(); });
      }
      if ($('btnPartsShowAll')) $('btnPartsShowAll').onclick = () => { viewport.setAllPartsVisible(true); renderLeftSidebar(); };
      if ($('btnPartsHideAll')) $('btnPartsHideAll').onclick = () => { viewport.setAllPartsVisible(false); renderLeftSidebar(); };
      body.querySelectorAll('.part-vis-cb').forEach(cb => cb.addEventListener('change', () => {
        viewport.setPartVisible(cb.dataset.partId, cb.checked);
        renderLeftSidebar();
      }));
      return;
    }

    const kw = ($('sideSearch').value || '').trim().toLowerCase();
    if ($('btnClearSideSearch')) $('btnClearSideSearch').classList.toggle('visible', kw.length > 0);
    const fKey = state.leftFilter || 'ALL';

    const ptById = new Map(pts.map(p => [p.id, p]));
    const filteredPts = pts.filter(p => {
      if (kw && !(`${p.point_code} ${p.area} ${p.feature_desc} ${(p.aliases || []).join(' ')}`.toLowerCase().includes(kw))) return false;
      if (fKey === 'OOT') return p.is_oot;
      if (fKey === 'LOW_CPK') return p.spc.cpk !== null && p.spc.cpk < 1.33;
      if (fKey === 'CC') return p.kpc_level === 'CC';
      if (fKey === 'X' || fKey === 'Y' || fKey === 'Z') return (p.axis || '').toUpperCase() === fKey;
      return true;
    });
    const filteredFds = fds.filter(fd => {
      if (kw && !(`${fd.func_code} ${fd.name} ${fd.formula_expr} ${fd.area || ''}`.toLowerCase().includes(kw))) return false;
      if (fKey === 'OOT') return fd.is_oot;
      if (fKey === 'LOW_CPK') return fd.spc?.cpk !== null && fd.spc?.cpk < 1.33;
      if (fKey === 'CC') return fd.kpc_level === 'CC';
      if (fKey === 'X' || fKey === 'Y' || fKey === 'Z') {
        const srcAxes = (fd.source_point_ids || []).map(pid => (ptById.get(pid)?.axis || '').toUpperCase());
        return srcAxes.includes(fKey) || (fd.formula_expr || '').toUpperCase().includes(`_${fKey}`);
      }
      return true;
    });

    if (viewport) {
      const hasActiveFilter = (fKey !== 'ALL' || !!kw);
      viewport.setVisiblePointIds((state.syncFilter3d && hasActiveFilter && tab !== 'fds') ? new Set(filteredPts.map(x => x.id)) : null);
    }
    update3dStatusBar(filteredPts.length, pts.length);
    if (state.sceneData.object.mesh_type === 'engine') filteredPts.sort((a, b) => a.point_code.localeCompare(b.point_code));

    const showFds = tab === 'all' || tab === 'fds';
    const showPts = tab === 'all' || tab === 'points';
    const fdDetailed = tab === 'fds';

    const renderFdItem = fd => {
      const act = state.activeFuncDimIds.has(fd.id);
      const cpkStr = fd.spc?.cpk != null ? `Cpk ${fd.spc.cpk.toFixed(2)}` : 'Cpk N/A';
      const tip = `${fd.func_code} · ${fd.name}\n公式: ${fd.formula_expr}\n公差: [${fd.low_tol}, +${fd.upp_tol}] · ${cpkStr}`;
      return `<div class="fd-tree-item ${act ? 'active' : ''}" data-fd-id="${esc(fd.id)}" title="${esc(tip)}">
        <input type="checkbox" class="fd-pin-cb" data-fd-id="${esc(fd.id)}" ${act ? 'checked' : ''} title="勾选开启/关闭 3D 功能尺寸连线与卡片"/>
        <div class="fd-tree-main">
          <div class="fd-tree-row1">
            <span style="display:flex;align-items:center;gap:4px;min-width:0"><span class="fd-tree-tag">FD</span><span class="fd-tree-code">${esc(fd.func_code)}</span></span>
            <span style="display:flex;align-items:center;gap:3px;flex-shrink:0">
              <span class="fd-tree-val" style="background:${fd.color};color:${fd.text_color}">${latestText(fd)}</span>
              <button type="button" class="fd-tree-six" data-fd-six="${esc(fd.id)}" title="穿透至测点六合图">6P</button>
            </span>
          </div>
          <div class="fd-tree-name">${esc(fd.name)}</div>
          ${fdDetailed ? `<div class="fd-tree-sub"><span>${esc(fd.formula_expr)}</span><span>${cpkStr}</span></div>` : ''}
        </div>
      </div>`;
    };

    let fdSectionHtml = '';
    if (showFds) {
      const fdOot = filteredFds.filter(x => x.is_oot).length;
      const fdCollapsed = (tab === 'all') && !kw && state.fdSectionCollapsed;
      const fdCountText = filteredFds.length !== fds.length ? `${filteredFds.length}/${fds.length}` : `${filteredFds.length}`;
      if (tab === 'fds') {
        fdSectionHtml = `<div class="tree-group-title" style="background:#f5f3ff;color:#4c1d95">
            <span>自定义功能尺寸</span>
            <span style="display:flex;align-items:center;gap:4px">${fdOot ? `<span class="tree-oot-pill">超差 ${fdOot}</span>` : ''}<span class="mono">${fdCountText}</span></span>
          </div>` +
          (filteredFds.length
            ? filteredFds.map(renderFdItem).join('')
            : `<div style="padding:26px 12px;text-align:center;color:#64748b;font-size:12px;line-height:1.6">${fds.length ? '当前筛选条件下无匹配功能尺寸' : '当前测量对象暂无自定义功能尺寸<br/>点击下方「+ 快速创建功能尺寸」即可组合测点生成'}</div>`);
      } else {
        fdSectionHtml = `<div class="tree-area-group fd-section ${fdCollapsed ? 'collapsed' : ''}">
          <button type="button" class="tree-area-head" id="btnToggleFdSection">
            <span class="tree-area-title"><span class="tree-area-chev">▾</span><span>功能尺寸 (FD)</span></span>
            <span class="tree-area-badges">${fdOot ? `<span class="tree-oot-pill">超差 ${fdOot}</span>` : ''}<span class="tree-cnt-pill">${fdCountText}</span></span>
          </button>
          <div class="tree-area-body">
            ${fdCollapsed ? '' : (filteredFds.length
              ? filteredFds.map(renderFdItem).join('')
              : `<div style="padding:8px 6px;text-align:center;color:#94a3b8;font-size:11px">${fds.length ? '无匹配功能尺寸' : '暂无功能尺寸，点底部「+ 快速创建」'}</div>`)}
          </div>
        </div>`;
      }
    }

    let ptsSectionHtml = '';
    let areas = [];
    let allCollapsed = false;
    if (showPts) {
      const areaMap = new Map();
      filteredPts.forEach(pt => {
        const a = pt.area || '未分区';
        if (!areaMap.has(a)) areaMap.set(a, []);
        areaMap.get(a).push(pt);
      });
      areas = Array.from(areaMap.entries());
      allCollapsed = areas.length > 0 && areas.every(([a]) => state.collapsedAreas.has(a));
      const countBadge = (filteredPts.length !== pts.length) ? `${filteredPts.length}/${pts.length}` : `${filteredPts.length}`;
      const builderSet = new Set(state.fdBuilderIds);
      const showQuickPick = state.fdBuilderOpen && currentUser().perms.editFuncDim;

      const renderPointRow = pt => {
        const pinned = !!state.pinnedCards[pt.id];
        const isSel = state.boxSelectedIds.has(pt.id);
        const inBuilder = builderSet.has(pt.id);
        const dotCol = (viewport && viewport.gradientColorMap && viewport.gradientColorMap[pt.id]) || (inBuilder ? '#7c3aed' : (isSel ? '#0284c7' : '#f97316'));
        return `<div class="pt-item ${pinned ? 'pinned' : ''} ${isSel ? 'selected-pt' : ''}" data-pt-id="${esc(pt.id)}" title="单击选中测点 ｜ 双击弹出统计卡片 ｜ 右键梯度色差或加入功能尺寸">
          <input type="checkbox" class="pt-pin-cb" data-pt-id="${esc(pt.id)}" ${pinned ? 'checked' : ''} title="勾选直接弹出/关闭统计卡片"/>
          <span class="pt-dot" style="background:${dotCol}"></span>
          <span class="pt-code">${esc(pt.point_code)}</span>
          <span class="pt-val" style="color:${pt.level === 'OK' ? '#15803d' : pt.color}">${latestText(pt)}</span>
          ${showQuickPick ? `<button type="button" class="pt-add-fd ${inBuilder ? 'added' : ''}" data-add-fd="${esc(pt.id)}" title="${inBuilder ? '从功能尺寸构建器移除' : '加入功能尺寸构建器'}">${inBuilder ? '✓' : '+'}</button>` : ''}
          <button class="locate-point" title="居中定位并围绕此点旋转">定位</button>
        </div>`;
      };

      const groupsHtml = !areas.length
        ? '<div style="padding:24px 10px;text-align:center;color:#64748b;font-size:12px">当前筛选条件下无匹配测点</div>'
        : areas.map(([areaName, list]) => {
            const isCollapsed = !kw && state.collapsedAreas.has(areaName);
            const ootCount = list.filter(x => x.is_oot).length;
            return `<div class="tree-area-group ${isCollapsed ? 'collapsed' : ''}" data-area="${esc(areaName)}">
              <button type="button" class="tree-area-head" data-area-toggle="${esc(areaName)}">
                <span class="tree-area-title"><span class="tree-area-chev">▾</span><span>${esc(areaName)}</span></span>
                <span class="tree-area-badges">${ootCount ? `<span class="tree-oot-pill" title="当前超差测点数">超差 ${ootCount}</span>` : ''}<span class="tree-cnt-pill">${list.length}</span></span>
              </button>
              <div class="tree-area-body">${isCollapsed ? '' : list.map(renderPointRow).join('')}</div>
            </div>`;
          }).join('');

      ptsSectionHtml = `<div class="tree-group-title">
          <span>测点 (MP)</span>
          <span style="display:flex;align-items:center;gap:4px;flex-shrink:0">
            ${areas.length > 1 ? `<button type="button" class="tree-area-ctrl" id="btnToggleAllAreas">${allCollapsed ? '展开' : '折叠'}</button>` : ''}
            <span class="mono">${countBadge}</span>
          </span>
        </div>` + groupsHtml;
    }

    body.innerHTML = fdSectionHtml + ptsSectionHtml;

    if ($('btnToggleFdSection')) {
      $('btnToggleFdSection').onclick = () => {
        state.fdSectionCollapsed = !state.fdSectionCollapsed;
        renderLeftSidebar();
      };
    }
    if ($('btnToggleAllAreas')) {
      $('btnToggleAllAreas').onclick = () => {
        if (allCollapsed) state.collapsedAreas.clear();
        else areas.forEach(([a]) => state.collapsedAreas.add(a));
        renderLeftSidebar();
      };
    }
    body.querySelectorAll('[data-area-toggle]').forEach(btn => {
      btn.addEventListener('click', () => {
        const a = btn.dataset.areaToggle;
        if (state.collapsedAreas.has(a)) state.collapsedAreas.delete(a);
        else state.collapsedAreas.add(a);
        renderLeftSidebar();
      });
    });
    // Functional dimension interactions
    body.querySelectorAll('.fd-tree-item').forEach(item => {
      item.addEventListener('click', e => {
        if (e.target.closest('[data-fd-six]')) {
          e.stopPropagation();
          openSixPack(state.activeObjectId, 'fd', e.target.closest('[data-fd-six]').dataset.fdSix);
          return;
        }
        const fid = item.dataset.fdId;
        if (state.activeFuncDimIds.has(fid)) { state.activeFuncDimIds.delete(fid); delete state.pinnedCards[fid]; }
        else { state.activeFuncDimIds.add(fid); pinCalloutCard(fid, 'fd'); }
        applySceneTo3D();
        renderLeftSidebar();
      });
    });
    // Point interactions
    body.querySelectorAll('[data-add-fd]').forEach(btn => {
      btn.addEventListener('click', e => {
        e.stopPropagation();
        toggleBuilderPoint(btn.dataset.addFd);
      });
    });
    body.querySelectorAll('.pt-pin-cb').forEach(cb => {
      cb.addEventListener('click', e => {
        e.stopPropagation();
        pinCalloutCard(cb.dataset.ptId, 'point');
      });
    });
    body.querySelectorAll('.pt-item').forEach(el => {
      el.addEventListener('click', e => {
        if (e.target.closest('.locate-point')) { locatePoint(el.dataset.ptId); return; }
        if (e.target.closest('[data-add-fd]') || e.target.classList.contains('pt-pin-cb') || e.detail > 1) return;
        toggleSelectPoint(el.dataset.ptId);
      });
      el.addEventListener('dblclick', e => {
        if (e.target.closest('.pt-pin-cb,.locate-point,[data-add-fd]')) return;
        state.boxSelectedIds.add(el.dataset.ptId);
        updateGradientActionBar();
        pinCalloutCard(el.dataset.ptId, 'point');
      });
      el.addEventListener('contextmenu', e => {
        e.preventDefault();
        showPointContextMenu(el.dataset.ptId, e.clientX, e.clientY);
      });
    });
  }

  function renderRightFdDrawer() {
    renderLeftSidebar();
  }

  function renderReportSubView() {
    if (!state.sceneData) return;
    const allPts = state.sceneData.points;
    const areas = Array.from(new Set(allPts.map(p => p.area).filter(Boolean)));
    const rs = state.reportState;
    if (rs.area !== 'ALL' && !areas.includes(rs.area)) rs.area = 'ALL';
    const kw = (rs.q || '').trim().toLowerCase();
    const list = allPts.filter(p => {
      if (rs.area !== 'ALL' && p.area !== rs.area) return false;
      if (kw && !(p.point_code.toLowerCase().includes(kw) || (p.area || '').toLowerCase().includes(kw) || (p.feature_desc || '').toLowerCase().includes(kw))) return false;
      return true;
    });
    const dir = rs.sortDir === 'desc' ? -1 : 1;
    const numVal = (v, fallback) => Number.isFinite(v) ? v : fallback;
    const sorted = list.slice().sort((a, b) => {
      if (rs.sortKey === 'code') return dir * a.point_code.localeCompare(b.point_code);
      if (rs.sortKey === 'area') return dir * (a.area || '').localeCompare(b.area || '');
      if (rs.sortKey === 'mean') return dir * (numVal(a.spc.mean, 1e9) - numVal(b.spc.mean, 1e9));
      if (rs.sortKey === 'sigma') return dir * (numVal(a.spc.six_sigma, 1e9) - numVal(b.spc.six_sigma, 1e9));
      if (rs.sortKey === 'pass') return dir * (numVal(a.spc.pass_rate, 1e9) - numVal(b.spc.pass_rate, 1e9));
      return dir * (numVal(a.spc.cpk, 1e9) - numVal(b.spc.cpk, 1e9));
    });
    const thSort = (key, label, isNum = false) => {
      const act = rs.sortKey === key;
      const ind = act ? (rs.sortDir === 'asc' ? '▲' : '▼') : '⇅';
      return `<th class="sortable-th ${isNum ? 'num' : ''} ${act ? 'sort-active' : ''}" data-rsort="${key}">${label}<span class="sort-ind">${ind}</span></th>`;
    };
    const oid = state.sceneData.object.id;
    $('stageReportPane').innerHTML = `<div class="card report-card">
      <div class="card-title">
        <span>尺寸统计汇总报表 <span class="card-subtitle">${esc(state.sceneData.object.breadcrumb)}</span></span>
        <span class="badge badge-gray">显示 ${sorted.length} / 共 ${allPts.length} 个测点</span>
      </div>
      <div class="report-toolbar">
        <input id="reportSearch" class="input" type="search" value="${esc(rs.q)}" placeholder="检索测点编码 / 区域 / 描述..." style="min-width:210px" />
        <select id="reportAreaSelect" class="select">
          <option value="ALL">全部区域 (${areas.length})</option>
          ${areas.map(a => `<option value="${esc(a)}" ${rs.area === a ? 'selected' : ''}>${esc(a)}</option>`).join('')}
        </select>
        <button class="btn btn-sm" id="btnExportReportCsv" style="margin-left:auto">导出汇总 CSV</button>
      </div>
      <div class="report-table-wrap">
        <table class="data-table">
          <thead><tr>
            ${thSort('code', '测点')}${thSort('area', '区域')}<th>公差带</th>
            ${thSort('mean', 'Mean', true)}${thSort('sigma', '6σ', true)}${thSort('cpk', 'Cpk', true)}${thSort('pass', '合格率', true)}
            <th>操作</th>
          </tr></thead>
          <tbody>
          ${sorted.length ? sorted.map(p => {
            const cpk = p.spc.cpk;
            const cpkColor = cpk === null ? '#64748b' : (cpk < 1.0 ? '#dc2626' : (cpk < 1.33 ? '#d97706' : '#15803d'));
            return `<tr>
              <td class="mono" style="font-weight:700">${esc(p.point_code)}</td>
              <td>${esc(p.area)}</td>
              <td class="mono">[${p.low_tol}, +${p.upp_tol}]</td>
              <td class="mono num">${numberText(p.spc.mean,3)}</td>
              <td class="mono num">${numberText(p.spc.six_sigma,3)}</td>
              <td class="mono num" style="color:${cpkColor}"><b>${cpk !== null ? cpk.toFixed(3) : 'N/A'}</b></td>
              <td class="mono num">${numberText(p.spc.pass_rate,1)}%</td>
              <td style="white-space:nowrap">
                <button class="btn btn-sm" data-r3d="${esc(p.id)}">3D 定位</button>
                <button class="btn btn-sm" data-rsix="${esc(p.id)}">六合图</button>
              </td>
            </tr>`;
          }).join('') : '<tr><td colspan="8" style="text-align:center;color:#64748b;padding:28px">无匹配的测点记录</td></tr>'}
          </tbody>
        </table>
      </div>
    </div>`;
    const searchEl = $('reportSearch');
    searchEl.oninput = e => {
      rs.q = e.target.value;
      const pos = e.target.selectionStart;
      renderReportSubView();
      const next = $('reportSearch');
      if (next) { next.focus(); next.setSelectionRange(pos, pos); }
    };
    $('reportAreaSelect').onchange = e => { rs.area = e.target.value; renderReportSubView(); };
    $('btnExportReportCsv').onclick = () => {
      downloadCSV(`DQMS_报表汇总_${oid}.csv`,
        ['测点编码', '区域', '下公差', '上公差', 'Mean', '6σ', 'Cpk', '合格率(%)'],
        sorted.map(p => [p.point_code, p.area, p.low_tol, p.upp_tol, numberText(p.spc.mean, 4), numberText(p.spc.six_sigma, 4), p.spc.cpk !== null ? p.spc.cpk.toFixed(3) : 'N/A', numberText(p.spc.pass_rate, 1)])
      );
    };
    $('stageReportPane').querySelectorAll('[data-rsort]').forEach(th => {
      th.onclick = () => {
        const k = th.dataset.rsort;
        if (rs.sortKey === k) rs.sortDir = rs.sortDir === 'asc' ? 'desc' : 'asc';
        else { rs.sortKey = k; rs.sortDir = (k === 'sigma' ? 'desc' : 'asc'); }
        renderReportSubView();
      };
    });
    $('stageReportPane').querySelectorAll('[data-r3d]').forEach(btn => {
      btn.onclick = () => {
        document.querySelector('#stageModePills [data-stagemode="3d"]')?.click();
        window.__jump3DPoint(oid, btn.dataset.r3d, 'point');
      };
    });
    $('stageReportPane').querySelectorAll('[data-rsix]').forEach(btn => {
      btn.onclick = () => openSixPack(oid, 'point', btn.dataset.rsix);
    });
  }

  // ==================== 2. 地毯图 / 3. 六合图 / 4. 批量 SPC / 5. 功能尺寸 ====================
  let carpetGrid, carpetRequest = 0;
  function drawCarpet() {
    const saved = state.lastCarpetData;
    if (saved) carpetGrid.show(saved.objId, saved.data, state.carpetTransposed, $('carpetShowVal').checked);
  }

  async function renderCarpetPlot() {
    const request = ++carpetRequest;
    if (!carpetGrid) carpetGrid = new window.VDQSCarpet($('carpetContainer'), {
      point: (oid,p) => window.__jump3DPoint(oid,p.id,p.type),
      vin: (oid,p,vin) => window.__playVinIn3D(oid,vin),
      six: (oid,p,vin) => openSixPack(oid,p.type,p.id,vin)
    });
    const objId = $('carpetObjSelect').value || state.activeObjectId;
    const areaSel = $('carpetAreaSelect');
    const query = sampleParams(objId,-1,'FOLLOW','limit_vins');
    query.set('object_id',objId);
    query.set('area',areaSel.value || 'ALL');
    query.set('color_scale_id',$('carpetColorSelect').value || '');
    query.set('only_oot',$('carpetOnlyOot').checked);
    query.set('only_runs',$('carpetOnlyRuns').checked);
    query.set('include_fd',$('carpetIncludeFd').checked);
    query.set('kpc_level',$('carpetKpc').value || 'ALL');
    const status=$('carpetStatus');
    status.textContent='';
    status.classList.remove('has-runs');
    query.set('compact','1');
    state.lastCarpetData = null;
    carpetGrid.reset('正在加载测点与 VIN');
    try {
      const data = await api(`/api/v1/analytics/carpet-plot?${query}`);
      if (request !== carpetRequest) return;
      areaSel.replaceChildren(new Option(`全部区域 (${data.areas.length})`,'ALL'));
      data.areas.forEach(a=>areaSel.add(new Option(a,a)));
      areaSel.value = data.areas.includes(query.get('area')) ? query.get('area') : 'ALL';
      const kpc=$('carpetKpc');
      kpc.replaceChildren(new Option('全部 KPC 等级','ALL'));
      for(const level of data.kpc_levels) kpc.add(new Option(level,level));
      kpc.value=data.kpc_levels.includes(query.get('kpc_level'))?query.get('kpc_level'):'ALL';
      if(areaSel.value!==query.get('area') || kpc.value!==query.get('kpc_level')) return renderCarpetPlot();
      status.classList.toggle('has-runs',data.run_count>0);
      const ruleHint=data.run_lengths?.length>1?'按测点规则（'+data.run_lengths.join('/')+' 台）':'连续 ≥ '+(data.run_lengths?.[0]||data.run_length)+' 台';
      status.textContent=`${data.vins.length} 台 · ${data.rows.length} 行 ｜ ${ruleHint}超差  ${data.run_rows} 行 / ${data.run_count} 段 ｜ 深色边框标记连续段，缺测和飞点中断`;
      if (!data.vins.length || !data.rows.length) {
        const empty=query.get('only_runs')==='true'?`当前范围没有符合规则的连续超差，可取消「仅连续超差」`:'无匹配测点';
        carpetGrid.reset(data.vins.length ? empty : '当前样本范围未测，请调整设备、复测版本或时间范围');
        return;
      }
      state.lastCarpetData={objId,data,query};
      drawCarpet();
    } catch (err) {
      if (request===carpetRequest) carpetGrid.reset('地毯图加载失败，请重新选择测量对象或筛选条件');
    }
  }

  let sixRequest = 0, batchRequest = 0;
  function openSixPack(objId, type, id, vin='') {
    // 记录跳转来源视图与 3D 相机现场，确保返回时 100% 还原之前视图
    const fromView = state.activeView || 'view_3d';
    const fromPeriods=fromView==='view_spc' && periods.active();
    if(fromPeriods) {
      state.sixShowBA=false;
      $('btnSixToggleBA').classList.remove('btn-primary');
    }
    if (fromView !== 'view_sixpack') {
      state.sixPackReturn = {
        view: fromView,
        objectId: state.activeObjectId,
        camera: (fromView === 'view_3d' && viewport) ? viewport.getCameraState() : null
      };
    }
    const backBtn = $('btnSixBack3d');
    if (backBtn) {
      const labelMap = {
        view_3d: '← 返回原 3D 视图',
        view_cockpit: '← 返回驾驶舱',
        view_carpet: '← 返回地毯图',
        view_spc: '← 返回批量 SPC',
        view_funcdim: '← 返回功能尺寸',
        view_alerts: '← 返回预警看板'
      };
      backBtn.textContent = labelMap[state.sixPackReturn.view] || '← 返回 3D 视图';
    }

    $('sixObjSelect').value = objId;
    $('sixWindowSelect').value = '-1';
    $('sixShiftSelect').value = 'FOLLOW';
    if (state.activeView==='view_spc') {
      $('sixShiftSelect').value=$('spcShiftFilter').value;
      const win=$('spcWindowFilter').value;
      if (!Array.from($('sixWindowSelect').options).some(o=>o.value===win))
        $('sixWindowSelect').add(new Option('近 '+win+' 台',win));
      $('sixWindowSelect').value=win;
    }
    state.sixSplitIdx=0;
    state.sixPackTarget = { objId, type, id, vin, fromPeriods };
    switchView('view_sixpack',objId);
  }

  async function renderSixPack() {
    const request=++sixRequest;
    const objId = $('sixObjSelect').value || state.sixPackTarget.objId || state.activeObjectId;
    $('sixPackContainer').textContent='正在计算六合图';
    $('sixMetaTag').textContent='';
    $('sixBeforeAfterCard').style.display='none';
    const [ptsRes, fdsRes] = await Promise.all([
      api(`/api/v1/objects/${encodeURIComponent(objId)}/points`),
      api(`/api/v1/functional-dims?metadata_only=1&object_id=${encodeURIComponent(objId)}`)
    ]).catch(() => [null,null]);
    if (request!==sixRequest) return;
    if (!ptsRes || !fdsRes) {
      $('sixPointSelect').replaceChildren();
      $('sixPackContainer').textContent='测点加载失败，请重新选择对象';
      return;
    }
    const opts = [
      ...ptsRes.points.map(p => ({ key: `point:${p.id}`, label: `${p.point_code} — ${p.feature_desc} (${p.area})` })),
      ...fdsRes.functional_dims.map(f => ({ key: `fd:${f.id}`, label: `[功能尺寸] ${f.func_code} — ${f.name}` }))
    ];
    const sel = $('sixPointSelect');
    sel.replaceChildren();
    opts.forEach(o=>sel.add(new Option(o.label,o.key)));
    const target=state.sixPackTarget;
    const want=`${target.type}:${target.id}`;
    if (target.id && target.objId===objId && !opts.some(o=>o.key===want)) {
      sel.selectedIndex=-1;
      $('sixPackContainer').textContent='目标测点已失效，请重新选择';
      return;
    }
    if (target.id && target.objId===objId) sel.value=want;
    if (!sel.value) {
      $('sixPackContainer').textContent='当前对象没有可用测点';
      return;
    }
    const t=sel.value.split(':')[0], tid=sel.value.slice(t.length+1);
    const vin=target.id===tid && target.objId===objId ? target.vin : '';
    const fromPeriods=target.fromPeriods && target.objId===objId && target.id===tid;
    $('sixPeriodNote').hidden=!fromPeriods;
    state.sixPackTarget={objId,type:t,id:tid,vin,fromPeriods};
    const winN = parseInt($('sixWindowSelect')?.value || '0', 10) || 0;
    const sh = $('sixShiftSelect')?.value || 'ALL';
    const spIdx = state.sixSplitIdx || 0;
    const data = await api(`/api/v1/analytics/six-pack?target_type=${t}&target_id=${encodeURIComponent(tid)}&${sampleParams(objId,winN,sh)}&split_idx=${spIdx}`).catch(() => null);
    if (!data && request===sixRequest) {
      $('sixPackContainer').textContent='六合图加载失败，请重新选择样本范围';
      return;
    }
    if (request!==sixRequest) return;
    const outCnt = data.records.filter(r => r.is_outlier).length;
    const tolChanges = data.tolerance_changes || [];
    const validTimes = data.records.filter(r => !r.is_outlier).map(r => r.measure_time || '').filter(Boolean);
    const firstT = validTimes[0] || '', lastT = validTimes[validTimes.length - 1] || '';
    const inWinEcn = tolChanges.filter(c => firstT && lastT && c.effective_at > firstT && c.effective_at <= lastT).length;
    const ecnTag = inWinEcn > 0 ? ` ｜ ⚠ 窗口内含 ${inWinEcn} 次 ECN 公差变更` : (tolChanges.length ? ` ｜ 历史含 ${tolChanges.length} 次 ECN 变更` : '');
    $('sixMetaTag').textContent = `公差: ${data.meta.tol_type === 'UNILATERAL_UPPER' ? '≤' + data.meta.upp_tol : data.meta.tol_type === 'UNILATERAL_LOWER' ? '≥' + data.meta.low_tol : '[' + data.meta.low_tol + ', ' + data.meta.upp_tol + ']'} mm ｜ 候选 VIN: ${data.sample_vins.length} ｜ 有效样本: ${data.spc.n} ｜ 已剔除样本: ${outCnt}${ecnTag}`;
    $('sixPackContainer').innerHTML = C.renderSixPackHTML(data.meta, data.records, data.spc, t, tolChanges, data.process_events || [], data.drift_forecast || null);

    // Bind hover tooltips on ECN & Process Event vertical marker lines inside Six-Pack trend charts
    $('sixPackContainer').querySelectorAll('.ecn-marker-hit').forEach(el => {
      el.addEventListener('mouseenter', () => {
        const rect = el.getBoundingClientRect();
        showGlobalTip(
          `<div style="color:#fbbf24;font-weight:800">ECN 公差变更节点</div>` +
          `<div>生效时间：${esc(el.dataset.ecnTime)}</div>` +
          `<div>公差变更：${esc(el.dataset.ecnPrev)} → <b style="color:#38bdf8">${esc(el.dataset.ecnNext)} mm</b></div>` +
          `<div>变更原因：${esc(el.dataset.ecnReason)}（${esc(el.dataset.ecnOp)}）</div>`,
          rect.left + rect.width / 2,
          rect.top
        );
      });
      el.addEventListener('mouseleave', hideGlobalTip);
    });
    $('sixPackContainer').querySelectorAll('.evt-marker-hit').forEach(el => {
      el.addEventListener('mouseenter', () => {
        const rect = el.getBoundingClientRect();
        showGlobalTip(
          `<div style="color:#2dd4bf;font-weight:800">工艺变更事件 · ${esc(el.dataset.evtType)}</div>` +
          `<div><b>${esc(el.dataset.evtTitle)}</b></div>` +
          `<div>发生时间：${esc(el.dataset.evtTime)}${el.dataset.evtStation ? ` ｜ 工位：${esc(el.dataset.evtStation)}` : ''}</div>` +
          (el.dataset.evtDesc ? `<div style="color:#cbd5e1;margin-top:2px">${esc(el.dataset.evtDesc)}</div>` : ''),
          rect.left + rect.width / 2,
          rect.top
        );
      });
      el.addEventListener('mouseleave', hideGlobalTip);
    });

    if (vin) {
      const sample = data.records.find(r => r.vin===vin);
      $('sixMetaTag').textContent += ` ｜ VIN ${vin} · ${sample ? signedValue(sample.val,3)+' mm'+(sample.is_outlier?' (飞点)':'') : '当前范围未测'}`;
      $('sixPackContainer').querySelectorAll('[data-vin]').forEach(el=>{
        if (el.dataset.vin===vin) el.closest('.chart-pt-group')?.classList.add('vin-focus');
      });
    }

    // #3 Before vs After panel inside Six-Pack
    const baCard = $('sixBeforeAfterCard');
    if (baCard) {
      baCard.style.display = state.sixShowBA ? 'block' : 'none';
      if (state.sixShowBA) {
        const slider = $('sixSplitSlider');
        const validN = data.spc.n;
        slider.min = 2;
        slider.max = Math.max(3, validN - 2);
        const effSplit = data.before_after ? data.before_after.split_idx : Math.floor(validN / 2);
        slider.value = effSplit;
        $('sixSplitLabel').textContent = `${effSplit} / ${validN}`;
        $('sixBeforeAfterBody').innerHTML = C.renderBeforeAfterHTML(data.before_after, data.meta.upp_tol, data.meta.low_tol, data.meta.tol_type);
      }
    }

    // Items 8 & 9: Instant hover Last 1 tooltip + Right-click delete/restore sample & recalculate!
    bindChartPointEvents($('sixPackContainer'), async () => {
      await renderSixPack();
    });
  }

  const rules=window.createRuleCenter?.({byId:$,api,esc,state,toast,switchView});
  const metrologyAdvanced=window.createMetrologyAdvanced?.({byId:$,api,esc,state,currentUser,toast,switchView,sampleParams});
  const cockpit=window.createCockpit?.({byId:$,api,esc,state,currentUser,followObject,sampleParams,
    openSixPack,downloadCSV,updateSampleTriggerLabel,
    async showTicket(ticket) {
      $('alertObjFilter').value=ticket.object_id;
      for(const id of ['alertSevFilter','alertRuleFilter','alertStatusFilter']) $(id).value='ALL';
      $('alertVinSearch').value=ticket.id;
      await switchView('view_alerts');
      if(state.activeView==='view_alerts') openAlertDrawer(ticket.id);
    }
  });

  const benchmark=window.createBenchmark?.({byId:$,api,esc,state,sampleParams,downloadCSV,
    showObject(member) {
      followObject(member.id);
      Object.assign(state.sampleScope,{deviceCode:member.device_code,remeasureSeq:'',last1Vin:''});
      state.playbackVin='';
      updateSampleTriggerLabel();
      cockpit.focus(member.id);
      return switchView('view_cockpit');
    }
  });

  const periods=window.createImprovementView({byId:$,api,esc,toast,downloadCSV,sampleParams,
    reload:renderBatchSPC, six:(oid,pid)=>openSixPack(oid,'point',pid),
    locate:(oid,pid)=>window.__jump3DPoint(oid,pid,'point')});

  const aiWorkbench = window.DQMS_AI?.create({
    api,
    toast,
    switchView,
    getContext() {
      return {
        object_id: state.activeObjectId || '',
        selected_point_ids: Array.from(state.boxSelectedIds || []),
        window_n: state.sampleScope?.windowN || 30,
        shift: state.sampleScope?.shift || 'ALL',
      };
    },
    async executeAction(act) {
      if (!act) return;
      if (act.type === 'open_view' && act.view) {
        await switchView(act.view, act.object_id || state.activeObjectId);
        return;
      }
      if (act.type === 'open_sixpack' && act.point_id) {
        aiWorkbench?.closeCopilot();
        await openSixPack(act.object_id || state.activeObjectId, 'point', act.point_id);
        return;
      }
      if (act.type === 'highlight_3d' && Array.isArray(act.point_ids)) {
        const oid = act.object_id || state.activeObjectId;
        if (state.activeView !== 'view_3d' || state.activeObjectId !== oid) {
          await switchView('view_3d', oid);
        }
        state.boxSelectedIds = new Set(act.point_ids);
        if (viewport) {
          viewport.setSelectedPointIds(state.boxSelectedIds);
          if (act.point_ids[0]) locatePoint(act.point_ids[0]);
        }
        renderLeftSidebar();
        toast(`已在 3D 视口高亮 ${act.point_ids.length} 个目标测点`, 'ok');
        return;
      }
      if (act.type === 'pin_cards' && Array.isArray(act.point_ids)) {
        const oid = act.object_id || state.activeObjectId;
        if (state.activeView !== 'view_3d' || state.activeObjectId !== oid) {
          await switchView('view_3d', oid);
        }
        batchPinCalloutCards(act.point_ids);
        if (act.point_ids[0]) locatePoint(act.point_ids[0]);
        toast(`已在 3D 视口弹出 ${act.point_ids.length} 张统计卡片`, 'ok');
        return;
      }
      if (act.type === 'show_corr' && act.point_id) {
        const oid = act.object_id || state.activeObjectId;
        if (state.activeView !== 'view_3d' || state.activeObjectId !== oid) {
          await switchView('view_3d', oid);
        }
        await showPointCorrelations(act.point_id);
        return;
      }
      if (act.type === 'refresh_fd_3d') {
        const oid = act.object_id || state.activeObjectId;
        await switchView('view_3d', oid);
        await loadObjectInto3D(oid, true, true);
        if (act.fd_id) pinCalloutCard(act.fd_id, 'fd');
      }
    },
  });

  async function renderBatchSPC() {
    const request=++batchRequest;
    state.lastSpcData=null;
    state.lastSpcTop4=[];
    $('spcTable').replaceChildren();
    $('spcKpiRow').textContent='正在计算测点统计';
    const objId = $('spcObjSelect').value || state.activeObjectId;
    const shift = $('spcShiftFilter').value || 'ALL';
    const winN = parseInt($('spcWindowFilter')?.value || '0', 10) || 0;
    if(periods.active()) return periods.load(objId,winN,shift);
    const data = await api(`/api/v1/analytics/spc-batch?compact=1&object_id=${encodeURIComponent(objId)}&${sampleParams(objId,winN,shift)}`).catch(() => null);
    if (request!==batchRequest) return;
    if (!data) {
      $('spcKpiRow').textContent='SPC 加载失败，请检查筛选条件或网络连接';
      return;
    }
    state.lastSpcData = { objId, shift, winN, data };
    const s = data.summary;
    $('spcKpiRow').innerHTML = `
      <div class="kpi-card"><div class="kpi-label">分析测点总数 · ${data.sample_vins.length} 台 VIN</div><div class="kpi-num">${s.total_points}</div><div class="kpi-sub">按 Cpk 升序锁定问题点</div></div>
      <div class="kpi-card" style="border-top-color:#16a34a"><div class="kpi-label">按实测次数加权合格率</div><div class="kpi-num">${numberText(s.avg_pass_rate,1)}%</div><div class="kpi-sub">${s.valid_count} 条有效实测 · 当前公差</div></div>
      <div class="kpi-card" style="border-top-color:#0d9488"><div class="kpi-label">测点平均合格率</div><div class="kpi-num">${numberText(s.point_avg_pass_rate,1)}%</div><div class="kpi-sub">有效测点等权平均</div></div>
      <div class="kpi-card" style="border-top-color:#64748b"><div class="kpi-label">有效测点覆盖率</div><div class="kpi-num">${numberText(s.coverage_rate,1)}%</div><div class="kpi-sub">${s.measured_points} / ${s.total_points} 个测点有有效实测</div></div>
      <div class="kpi-card" style="border-top-color:#0ea5e9"><div class="kpi-label">Cpk ≥ 1.33 达标率</div><div class="kpi-num">${numberText(s.cpk_ok_rate,1)}%</div><div class="kpi-sub">${s.cpk_ok_count} / ${s.eligible} 可计算测点达标</div></div>
      <div class="kpi-card" style="border-top-color:#9333ea"><div class="kpi-label">CII 综合尺寸指数 (95% 6σ)</div><div class="kpi-num">${numberText(s.cii,3)} mm</div><div class="kpi-sub">整车波动离散度</div></div>
      <div class="kpi-card" style="border-top-color:#ef4444"><div class="kpi-label">Nelson 判异命中</div><div class="kpi-num">${s.nelson_count}</div><div class="kpi-sub">R1~R4 统计失控</div></div>`;
    const areas = Array.from(new Set(data.items.map(it => it.area).filter(Boolean)));
    const areaSel = $('spcAreaFilter');
    if (areaSel) {
      const prevA = state.spcFilter.area || 'ALL';
      areaSel.innerHTML = `<option value="ALL">全部区域 (${areas.length})</option>` +
        areas.map(a => `<option value="${esc(a)}">${esc(a)}</option>`).join('');
      state.spcFilter.area = (prevA === 'ALL' || areas.includes(prevA)) ? prevA : 'ALL';
      areaSel.value = state.spcFilter.area;
    }
    state.lastSpcTop4 = data.items.filter(x => x.spc.cpk != null).slice(0, 4).map(x => x.point_id);
    renderSpcTableRows();
  }

  function renderSpcTableRows() {
    const saved = state.lastSpcData;
    if (!saved) return;
    const sf = state.spcFilter;
    const kw = (sf.q || '').trim().toLowerCase();
    const indexed = saved.data.items.map((it, idx) => ({ it, idx })).filter(({ it }) => {
      if (sf.area !== 'ALL' && it.area !== sf.area) return false;
      if (kw) {
        const hay = `${it.point_code} ${it.area} ${it.kpc_level} ${(it.spc.nelson_flags || []).join(' ')}`.toLowerCase();
        if (!hay.includes(kw)) return false;
      }
      return true;
    });
    const dir = sf.sortDir === 'desc' ? -1 : 1;
    const nv = v => Number.isFinite(v) ? v : (dir > 0 ? 1e9 : -1e9);
    indexed.sort((a, b) => {
      const A = a.it, B = b.it;
      if (sf.sortKey === 'code') return dir * A.point_code.localeCompare(B.point_code);
      if (sf.sortKey === 'area') return dir * (A.area || '').localeCompare(B.area || '');
      if (sf.sortKey === 'n') return dir * (A.spc.n - B.spc.n);
      if (sf.sortKey === 'mean') return dir * (nv(A.spc.mean) - nv(B.spc.mean));
      if (sf.sortKey === 'sigma') return dir * (nv(A.spc.six_sigma) - nv(B.spc.six_sigma));
      if (sf.sortKey === 'cp') return dir * (nv(A.spc.cp) - nv(B.spc.cp));
      if (sf.sortKey === 'ppk') return dir * (nv(A.spc.ppk) - nv(B.spc.ppk));
      if (sf.sortKey === 'delta') return dir * (nv(A.delta_cpk) - nv(B.delta_cpk));
      if (sf.sortKey === 'pass') return dir * (nv(A.spc.pass_rate) - nv(B.spc.pass_rate));
      return dir * (nv(A.spc.cpk) - nv(B.spc.cpk));
    });
    const thS = (key, label, isNum = false, title = '') => {
      const act = sf.sortKey === key;
      const ind = act ? (sf.sortDir === 'asc' ? '▲' : '▼') : '⇅';
      return `<th class="sortable-th ${isNum ? 'num' : ''} ${act ? 'sort-active' : ''}" data-spcsort="${key}" ${title ? `title="${title}"` : ''}>${label}<span class="sort-ind">${ind}</span></th>`;
    };
    $('spcTable').innerHTML = `<thead><tr>${thS('code', '测点编码')}${thS('area', '区域')}<th>KPC</th><th>公差带</th>${thS('n', 'N', true)}${thS('mean', 'Mean', true)}${thS('sigma', '6σ', true)}${thS('cp', 'Cp', true)}${thS('cpk', 'Cpk', true)}${thS('ppk', 'Ppk', true)}${thS('delta', 'ΔCpk', true, '按单点有效记录对半切分，统一分界请打开双周期对比')}${thS('pass', '合格率', true)}<th>Nelson判异</th><th>操作</th></tr></thead><tbody>` +
      (indexed.length ? indexed.map(({ it, idx }) => {
        const spc = it.spc, cs = C.cpkCellColor(spc.cpk);
        const dHtml = it.delta_cpk === null ? '-' : `<span style="color:${it.delta_cpk >= 0 ? '#16a34a' : '#dc2626'};font-weight:700">${it.delta_cpk >= 0 ? '▲ +' : '▼ '}${it.delta_cpk.toFixed(2)}</span>`;
        return `<tr>
          <td class="mono" style="font-weight:700">${esc(it.point_code)}</td><td>${esc(it.area)}</td><td><span class="badge ${it.kpc_level === 'CC' ? 'badge-purple' : 'badge-gray'}">${esc(it.kpc_level)}</span></td>
          <td class="mono">${it.tol_type === 'UNILATERAL_UPPER' ? '≤' + it.upp_tol : it.tol_type === 'UNILATERAL_LOWER' ? '≥' + it.low_tol : '['+it.low_tol+', '+it.upp_tol+']'}</td>
          <td class="mono num">${spc.n}</td><td class="mono num">${numberText(spc.mean,3)}</td>
          <td class="mono num">${numberText(spc.six_sigma,3)}</td><td class="mono num">${spc.cp !== null ? spc.cp.toFixed(3) : 'N/A'}</td>
          <td class="mono num"><span class="badge" style="background:${cs.bg};color:${cs.fg}">${spc.cpk !== null ? spc.cpk.toFixed(3) : 'N/A'}</span></td>
          <td class="mono num">${spc.ppk !== null ? spc.ppk.toFixed(3) : 'N/A'}</td><td class="mono num">${dHtml}</td>
          <td class="mono num">${numberText(spc.pass_rate,1)}%</td>
          <td>${!spc.n ? '未测' : spc.nelson_flags.length ? spc.nelson_flags.map(f => `<span class="badge badge-red">${f}</span>`).join(' ') : '<span class="badge badge-green">受控</span>'}</td>
          <td style="white-space:nowrap"><button class="btn btn-sm" data-spc-action="six" data-index="${idx}">六合图</button> <button class="btn btn-sm" data-spc-action="scene" data-index="${idx}">3D</button></td>
        </tr>`;
      }).join('') : '<tr><td colspan="14" style="text-align:center;color:#64748b;padding:28px">无匹配的测点统计记录</td></tr>') + '</tbody>';
    $('spcTable').querySelectorAll('[data-spcsort]').forEach(th => {
      th.onclick = () => {
        const k = th.dataset.spcsort;
        if (sf.sortKey === k) sf.sortDir = sf.sortDir === 'asc' ? 'desc' : 'asc';
        else { sf.sortKey = k; sf.sortDir = (k === 'sigma' || k === 'n' ? 'desc' : 'asc'); }
        renderSpcTableRows();
      };
    });
  }

  async function populateFdPoints() {
    const objId = $('fdObjSelect').value || state.activeObjectId;
    const typeSel = $('fdCalcType');
    if (typeSel && !typeSel.options.length) {
      typeSel.innerHTML = FUNC_DIM_TYPES.map(t => `<option value="${esc(t.code)}">${esc(t.name)}</option>`).join('');
    }
    if (!objId) {
      ['fdPt1', 'fdPt2', 'fdPt3', 'fdPt4'].forEach(id => { if ($(id)) $(id).innerHTML = ''; });
      syncFdFormula();
      return;
    }
    const res = await api(`/api/v1/objects/${encodeURIComponent(objId)}/points`);
    const html = res.points.map(p => `<option value="${esc(p.id)}" data-code="${esc(p.point_code)}">${esc(p.point_code)} (${esc(p.area)})</option>`).join('');
    ['fdPt1', 'fdPt2', 'fdPt3', 'fdPt4'].forEach((id, idx) => {
      const el = $(id);
      if (!el) return;
      el.innerHTML = html;
      if (res.points.length > idx) el.selectedIndex = idx;
    });
    syncFdFormula();
  }
  let previewVersion=0;
  function invalidateSpatialPreview() {
    previewVersion++;
    $('btnFdSave').disabled=$('fdCalcType').value.startsWith('XYZ_');
    $('fdPreviewResult').textContent='';
  }

  function syncFdFormula() {
    invalidateSpatialPreview();
    const typeObj = FUNC_DIM_TYPES.find(t => t.code === $('fdCalcType').value) || FUNC_DIM_TYPES[0];
    $('fdNominalRow').hidden=typeObj.code!=='XYZ_DISTANCE';
    $('fdFormula').readOnly=!!typeObj.spatial;
    if ($('fdTypeDesc')) $('fdTypeDesc').textContent = typeObj.desc;
    const needExtra = typeObj.minPts >= 3;
    if ($('fdExtraPtsRow')) $('fdExtraPtsRow').style.display = needExtra ? 'grid' : 'none';
    if (typeObj.code === 'CUSTOM') return;
    const c1 = $('fdPt1').selectedOptions[0]?.dataset.code || 'P1';
    const c2 = $('fdPt2').selectedOptions[0]?.dataset.code || 'P2';
    const c3 = $('fdPt3')?.selectedOptions[0]?.dataset.code || c1;
    const c4 = $('fdPt4')?.selectedOptions[0]?.dataset.code || c2;
    const codes = typeObj.minPts >= 4 ? [c1, c2, c3, c4] : (typeObj.minPts === 3 ? [c1, c2, c3] : [c1, c2]);
    $('fdFormula').value = typeObj.build(codes);
  }
  async function renderFuncDimView() {
    await populateFdPoints();
    const oid = $('fdObjSelect').value;
    if (!oid) {
      $('fdListTable').innerHTML = `<thead><tr><th>编码</th><th>名称</th><th>公式</th><th>公差带</th><th>最新值</th><th>Cpk</th><th>操作</th></tr></thead><tbody><tr><td colspan="7" style="text-align:center;color:#64748b;padding:24px">暂无测量对象，请先在主数据管理中创建对象</td></tr></tbody>`;
      return;
    }
    const res = await api(`/api/v1/functional-dims?object_id=${encodeURIComponent(oid)}&${sampleParams(oid)}`);
    if (oid !== $('fdObjSelect').value) return;
    $('fdListTable').innerHTML = `<thead><tr><th>编码</th><th>名称</th><th>公式</th><th>公差带</th><th>最新值</th><th>Cpk</th><th>操作</th></tr></thead><tbody>` +
      (res.functional_dims.length ? res.functional_dims.map(fd => {
        const cs = C.cpkCellColor(fd.spc.cpk);
        return `<tr>
          <td class="mono" style="font-weight:700">${esc(fd.func_code)}</td><td>${esc(fd.name)}</td><td class="mono" style="font-size:11px">${esc(fd.formula_expr)}${fd.calc_type==='XYZ_DISTANCE'?' · 名义距离 '+esc(fd.nominal)+' mm':''}</td>
          <td class="mono">[${fd.low_tol}, +${fd.upp_tol}]</td><td class="mono"><b>${signedValue(fd.latest_dev,3)}</b></td>
          <td class="mono"><span class="badge" style="background:${cs.bg};color:${cs.fg}">${fd.spc.cpk !== null ? fd.spc.cpk.toFixed(2) : 'N/A'}</span></td>
          <td><button class="btn btn-sm" data-fd-six="${esc(fd.id)}" data-fd-obj="${esc(fd.object_id)}">六合图</button> <button class="btn btn-sm btn-primary" data-fd-3d="${esc(fd.id)}" data-fd-obj="${esc(fd.object_id)}">3D连线</button></td>
        </tr>`;
      }).join('') : '<tr><td colspan="7" style="text-align:center;color:#64748b;padding:24px">当前对象尚未配置自定义功能尺寸，可在上方新建</td></tr>') + '</tbody>';
    $('fdListTable').querySelectorAll('[data-fd-six]').forEach(btn => {
      btn.onclick = () => window.__jumpSix(btn.dataset.fdObj, 'fd', btn.dataset.fdSix);
    });
    $('fdListTable').querySelectorAll('[data-fd-3d]').forEach(btn => {
      btn.onclick = () => window.__jump3DFd(btn.dataset.fdObj, btn.dataset.fd3d);
    });
  }

  // ==================== 6. 测量文件上传 & 6大三坐标接口 ====================
  function syncUploadInterfaceFromObject() {
    const obj = state.objects.find(o => o.id === $('uploadObjSelect').value);
    if (obj && obj.default_interface_type) {
      state.selectedInterface = obj.default_interface_type;
      renderInterfaceCards();
    }
  }

  function renderInterfaceCards() {
    $('interfaceGrid').innerHTML = state.interfaces.map(p => `
      <div class="iface-card ${state.selectedInterface === p.code ? 'selected' : ''}" data-iface="${p.code}">
        <div class="iface-head"><b style="font-size:12.5px;color:#073b52">${p.name}</b><span class="badge badge-blue">${p.category}</span></div>
        <div class="iface-code">${p.code} ｜ ${p.vendor}</div>
        <div style="font-size:11px;color:#475569;margin-top:3px">${p.description}</div>
        <div class="iface-hint">${p.format_hint}</div>
        <div style="display:flex;justify-content:space-between;align-items:center;font-size:11px">
          <span class="mono" style="color:#64748b">后缀: ${p.extensions.join(' ')}</span>
          <a href="/api/v1/measurement-interfaces/${p.code}/sample" style="color:#0284c7;font-weight:700;text-decoration:none" onclick="event.stopPropagation()">⬇ 示例文件</a>
        </div>
      </div>`).join('');
    $('interfaceGrid').querySelectorAll('.iface-card').forEach(card => card.addEventListener('click', () => {
      state.selectedInterface = card.dataset.iface;
      $('uploadIfaceSelect').value = state.selectedInterface;
      renderInterfaceCards();
    }));
    const sel = $('uploadIfaceSelect');
    sel.innerHTML = `<option value="AUTO">AUTO — 自动嗅探测量接口</option>` +
      state.interfaces.map(p => `<option value="${p.code}">${p.code} — ${p.name}</option>`).join('');
    sel.value = state.selectedInterface;
  }

  async function renderUploadView() {
    syncUploadInterfaceFromObject();
    const data = await api('/api/v1/uploads/batches');
    state.batchesCache = data;
    const pending = data.batches.filter(b => b.status === 'Quarantine');
    const batch = pending.find(b => b.id === state.qBatchId) || pending[0];
    state.qBatchId = batch?.id || '';
    const picker = $('qBatchSelect');
    picker.replaceChildren(...pending.map(b => new Option(`${b.id} · ${b.file_name}`, b.id)));
    picker.value = state.qBatchId;
    picker.disabled = !batch;
    picker.onchange = () => { state.qBatchId = picker.value; renderUploadView(); };
    const items = data.quarantine_items.filter(x => x.batch_id === state.qBatchId);
    const cmm = currentUser().role_id === 'cmm';
    const restricted = cmm && items.some(x => x.issue_type !== 'UNKNOWN_POINT');
    const canResolve = currentUser().perms.resolveQuarantine;
    $('btnCommitQuarantine').disabled = true;
    $('btnRejectBatch').disabled = !batch || !canResolve || cmm;
    const host = $('quarantineBody');
    host.textContent = batch ? '正在读取隔离记录' : '当前没有待处置批次';
    if (batch) {
      const unknown = items.some(x => x.issue_type === 'UNKNOWN_POINT');
      const pts = unknown && canResolve ? (await api(`/api/v1/objects/${encodeURIComponent(batch.object_id)}/points`)).points : [];
      if (state.qBatchId !== batch.id) return;
      const options = pts.filter(p => p.status === 'ACTIVE').map(p =>
        `<option value="${esc(p.id)}">${esc(p.point_code)} · ${esc(p.area)} · ${esc(p.axis)}</option>`).join('');
      const legacy = items.some(x => x.actual_val == null);
      const disabled = !canResolve || !items.length || restricted || legacy;
      const choices = {
        UNKNOWN_POINT: {map_alias:'绑定永久别名', ignore:'忽略本条'},
        DUPLICATE_VIN: {remeasure_seq2:'保留为复测版本', supersede:'替代旧版本', skip:'跳过本条'},
        OUTLIER_SPIKE: {mark_outlier:'标为飞点', keep:'保留真实超差'}
      };
      const issueLabels = {
        UNKNOWN_POINT: { text: '未知测点', cls: 'badge-yellow' },
        DUPLICATE_VIN: { text: '重复 VIN', cls: 'badge-blue' },
        OUTLIER_SPIKE: { text: '探针飞点', cls: 'badge-red' }
      };
      host.innerHTML = `<p style="margin:0 0 8px;font-size:12px;color:#475569">${esc(batch.object_id)} ｜ ${items.length} 条异常，核准前整批不计入统计。${legacy ? '旧批次缺少原始实测值，请驳回后重传。' : restricted ? '请由尺寸工程师核准混合异常。' : ''}</p>
        <div class="table-scroll-wrap compact"><table class="data-table"><thead><tr><th>异常类型</th><th>原始编码 / VIN</th><th>实测 / 偏差</th><th>拦截原因</th><th>处置方案</th><th>本对象目标测点</th></tr></thead><tbody>
        ${items.map(it => {
          const il = issueLabels[it.issue_type] || { text: it.issue_type, cls: 'badge-gray' };
          return `<tr><td><span class="badge ${il.cls}">${esc(il.text)}</span></td><td class="mono">${esc(it.raw_code)} · 行 ${it.source_line ?? '—'}<br>${esc(it.vin)}</td>
          <td class="mono">${esc(it.actual_val ?? '缺失')} / ${esc(it.raw_value)}</td><td>${esc(it.detail)}</td>
          <td><select class="select q-res-sel" data-qid="${esc(it.id)}" ${disabled?'disabled':''}>
          <option value="">请选择处置</option>${Object.entries(choices[it.issue_type]).filter(([key]) => !cmm || key === 'map_alias').map(([key,label]) => `<option value="${key}">${label}</option>`).join('')}</select></td>
          <td>${it.issue_type === 'UNKNOWN_POINT' ? `<select class="select q-target" disabled><option value="">指定目标测点</option>${options}</select>` : '—'}</td></tr>`;
        }).join('')}</tbody></table></div>`;
      host.onchange = () => {
        let ready = !disabled;
        host.querySelectorAll('.q-res-sel').forEach(el => {
          const target = el.closest('tr').querySelector('.q-target');
          if (target) target.disabled = el.value !== 'map_alias';
          if (!el.value || (target && !target.disabled && !target.value)) ready = false;
        });
        $('btnCommitQuarantine').disabled = !ready;
      };
    }

    const batchStatusMap = { Committed: '已入库', Quarantine: '隔离待审', RolledBack: '已撤回', Rejected: '已驳回' };
    $('batchTable').innerHTML = `<thead><tr><th>批次编号</th><th>对象</th><th>测量接口</th><th>文件名</th><th>VIN/测点/记录</th><th>状态</th><th>上传时间</th><th>操作</th></tr></thead><tbody>` +
      data.batches.map(b => {
        const badge = b.status === 'Committed' ? 'badge-green' : (b.status === 'Quarantine' ? 'badge-yellow' : 'badge-gray');
        return `<tr>
          <td class="mono" style="font-weight:700">${b.id}</td><td class="mono">${b.object_id}</td>
          <td><span class="badge badge-blue">${b.interface_type}</span></td><td class="mono">${esc(b.file_name)}</td>
          <td class="mono">${b.vin_count}/${b.point_count}/${b.record_count}</td>
          <td><span class="badge ${badge}">${batchStatusMap[b.status] || esc(b.status)}</span> ${b.has_locked_mrb ? '<span class="badge badge-purple">MRB锁</span>' : ''}</td>
          <td class="mono">${b.uploaded_by}<br>${b.uploaded_at}</td>
          <td>${b.status === 'Committed' && currentUser().perms.rollbackBatch && (currentUser().role_id !== 'dqe' || b.uploaded_by === currentUser().username) ? `<button class="btn btn-sm btn-danger" onclick="window.__rollbackBatch('${b.id}')">红冲撤回</button>` : '-'}</td>
        </tr>`;
      }).join('') + '</tbody>';
  }

  // ==================== 7B. 企业级数据字典管理（6大核心组织层级字典） ====================
  async function refreshDictionary() {
    const res = await api('/api/v1/dictionary');
    state.dictionary = res;
    return res;
  }

  function dictItemsOf(dictType, { activeOnly = false, parentCode = null, includeCode = '', includeLabel = '' } = {}) {
    const items = (state.dictionary?.items || []).filter(it => it.dict_type === dictType);
    return items.filter(it => {
      const isIncluded = (includeCode && it.code === includeCode) || (includeLabel && it.label === includeLabel);
      if (activeOnly && it.status !== 'ACTIVE' && !isIncluded) return false;
      if (parentCode !== null) {
        if (dictType === 'PROJECT') {
          if (it.parent_code !== parentCode && !isIncluded) return false;
        } else if (it.parent_code && it.parent_code !== parentCode && !isIncluded) {
          return false;
        }
      }
      return true;
    });
  }

  function sortByDictOrder(dictType, values, byCode = false) {
    const order = new Map();
    (state.dictionary?.items || []).forEach((it, idx) => {
      if (it.dict_type !== dictType) return;
      const key = byCode ? it.code : it.label;
      if (!order.has(key)) order.set(key, it.sort_order * 10000 + idx);
    });
    return [...values].sort((a, b) => {
      const oa = order.has(a) ? order.get(a) : 999999999;
      const ob = order.has(b) ? order.get(b) : 999999999;
      return oa !== ob ? oa - ob : String(a).localeCompare(String(b), 'zh-Hans-CN');
    });
  }

  function openDictionaryAt(dictType = 'BRAND', subTab = 'items') {
    state.dictActiveType = dictType;
    state.dictSubTab = subTab;
    $('modalDrawer').classList.remove('open');
    switchView('view_dictionary');
  }

  async function renderDictionaryView() {
    await refreshDictionary();
    const domains = state.dictionary.domains || [];
    const types = state.dictionary.types || [];
    const counts = state.dictionary.counts || {};
    const canManage = !!currentUser().perms.manageDictionary;
    const sub = state.dictSubTab || 'items';

    if ($('ontoLinkCountBadge')) $('ontoLinkCountBadge').textContent = state.dictionary.link_count || 0;
    document.querySelectorAll('#ontoSubTabs .onto-tab').forEach(b => b.classList.toggle('active', b.dataset.otab === sub));
    if ($('dictItemsPane')) $('dictItemsPane').style.display = sub === 'items' ? 'grid' : 'none';
    if ($('dictLinksPane')) $('dictLinksPane').style.display = sub === 'links' ? 'block' : 'none';
    if ($('dictGraphPane')) $('dictGraphPane').style.display = sub === 'graph' ? 'block' : 'none';
    if ($('btnNewDictItem')) $('btnNewDictItem').style.display = (canManage && sub === 'items') ? '' : 'none';
    if ($('btnNewOntoLink')) $('btnNewOntoLink').style.display = (canManage && sub === 'links') ? '' : 'none';
    if ($('btnBootstrapQualityKb')) $('btnBootstrapQualityKb').style.display = canManage ? '' : 'none';

    if (sub === 'links') return renderOntologyLinksPane(canManage);
    if (sub === 'graph') return renderOntologyGraphPane();

    if (!types.some(t => t.type === state.dictActiveType) && types.length) {
      state.dictActiveType = types[0].type;
    }
    const curMeta = types.find(t => t.type === state.dictActiveType) || types[0];

    // Left 3-domain × 11-entity-type navigator
    const groupedHtml = (domains.length ? domains : [{ code: 'ORG', label: '组织与产品域', color: '#0369a1' }]).map(dom => {
      const domTypes = types.filter(t => (t.domain || 'ORG') === dom.code);
      if (!domTypes.length) return '';
      return `<div class="dict-domain-hdr"><span class="dict-domain-dot" style="background:${esc(dom.color || '#0369a1')}"></span><span>${esc(dom.label)}</span></div>` +
        domTypes.map(t => {
          const c = counts[t.type] || { active: 0, total: 0 };
          const act = t.type === state.dictActiveType;
          return `<button class="dict-type-btn ${act ? 'active' : ''}" data-dict-type="${esc(t.type)}">
            <div>
              <div class="dt-name">${esc(t.label)}</div>
              <div class="dt-en">${esc(t.en_label)}</div>
            </div>
            <span class="dt-cnt">${c.active}/${c.total}</span>
          </button>`;
        }).join('');
    }).join('');
    $('dictTypeList').innerHTML = groupedHtml;
    $('dictTypeList').querySelectorAll('[data-dict-type]').forEach(btn => {
      btn.onclick = () => {
        state.dictActiveType = btn.dataset.dictType;
        if ($('dictParentFilter')) $('dictParentFilter').value = 'ALL';
        if ($('dictSearchInput')) $('dictSearchInput').value = '';
        if ($('dictStatusFilter')) $('dictStatusFilter').value = 'ALL';
        renderDictionaryView();
      };
    });

    if (!curMeta) return;
    const c = counts[curMeta.type] || { active: 0, total: 0 };
    $('dictCurTitle').textContent = `${curMeta.label} (${curMeta.en_label})`;
    $('dictCurDesc').textContent = curMeta.description || '';
    $('dictCurStats').textContent = `启用 ${c.active} / 共 ${c.total}`;

    // Optional parent filter
    const pf = $('dictParentFilter');
    if (curMeta.parent_type) {
      const pMeta = types.find(t => t.type === curMeta.parent_type);
      const parents = dictItemsOf(curMeta.parent_type);
      const prevP = pf.value || 'ALL';
      pf.style.display = '';
      pf.innerHTML = `<option value="ALL">全部${esc(pMeta ? pMeta.label : '上级')} (${parents.length})</option>` +
        parents.map(p => `<option value="${esc(p.code)}">${esc(p.label)} (${esc(p.code)})${p.status !== 'ACTIVE' ? ' [停用]' : ''}</option>`).join('');
      pf.value = (prevP === 'ALL' || parents.some(p => p.code === prevP)) ? prevP : 'ALL';
    } else {
      pf.style.display = 'none';
      pf.value = 'ALL';
    }

    const stFilter = $('dictStatusFilter')?.value || 'ALL';
    const kw = ($('dictSearchInput')?.value || '').trim().toLowerCase();
    const rows = (state.dictionary.items || []).filter(it => {
      if (it.dict_type !== curMeta.type) return false;
      if (stFilter !== 'ALL' && it.status !== stFilter) return false;
      if (curMeta.parent_type && pf.value !== 'ALL' && it.parent_code !== pf.value) return false;
      if (kw) {
        const hay = `${it.code} ${it.label} ${it.parent_code} ${it.parent_label} ${it.extra?.vehicle || ''}`.toLowerCase();
        if (!hay.includes(kw)) return false;
      }
      return true;
    });

    const showParent = !!curMeta.parent_type;
    const showVehicle = curMeta.type === 'PROJECT';
    const pColLabel = showParent ? (types.find(t => t.type === curMeta.parent_type)?.label || '上级归属') : '';
    const colCount = 6 + (showParent ? 1 : 0) + (showVehicle ? 1 : 0);

    $('dictItemsTable').innerHTML = `
      <thead><tr>
        <th class="num" style="width:62px">排序</th>
        <th>${esc(curMeta.code_label)}</th>
        <th>${esc(curMeta.name_label)}</th>
        ${showParent ? `<th>所属${esc(pColLabel)}</th>` : ''}
        ${showVehicle ? `<th>车型标识</th>` : ''}
        <th class="num">被引用数</th>
        <th>状态</th>
        <th>操作</th>
      </tr></thead>
      <tbody>
        ${rows.length ? rows.map(it => {
          const isAct = it.status === 'ACTIVE';
          const refTip = `下级字典 ${it.child_refs} 项，测量对象 ${it.object_refs} 项`;
          return `<tr>
            <td class="mono num" style="color:#64748b">${it.sort_order}</td>
            <td class="mono" style="font-weight:700;color:#073b52">${esc(it.code)}</td>
            <td><b>${esc(it.label)}</b></td>
            ${showParent ? `<td>${it.parent_code ? `<span class="badge badge-gray">${esc(it.parent_label || it.parent_code)}</span> <span class="mono" style="font-size:10.5px;color:#64748b">${esc(it.parent_code)}</span>` : '<span style="color:#94a3b8">通用（全范围）</span>'}</td>` : ''}
            ${showVehicle ? `<td class="mono">${esc(it.extra?.vehicle || '—')}</td>` : ''}
            <td class="mono num" title="${esc(refTip)}">${it.ref_count > 0 ? `<span class="badge badge-blue">${it.ref_count}</span>` : '<span style="color:#94a3b8">0</span>'}</td>
            <td><span class="badge ${isAct ? 'badge-green' : 'badge-gray'}">${isAct ? '启用' : '停用'}</span></td>
            <td style="white-space:nowrap">
              ${canManage ? `
                <button class="btn btn-sm btn-primary" data-dict-edit="${esc(it.id)}">编辑</button>
                <button class="btn btn-sm" data-dict-toggle="${esc(it.id)}">${isAct ? '停用' : '启用'}</button>
                <button class="btn btn-sm btn-danger" data-dict-del="${esc(it.id)}" ${it.ref_count > 0 ? 'disabled title="已被引用，仅允许停用"' : ''}>删除</button>
              ` : '<span style="color:#94a3b8;font-size:11.5px">只读</span>'}
            </td>
          </tr>`;
        }).join('') : (c.total > 0
          ? `<tr><td colspan="${colCount}" style="text-align:center;color:#64748b;padding:28px">当前筛选条件下无匹配项（该分类共有 ${c.total} 项） <button class="btn btn-sm" id="btnResetDictFilters" style="margin-left:8px">清空筛选条件</button></td></tr>`
          : `<tr><td colspan="${colCount}" style="text-align:center;color:#64748b;padding:28px">暂无「${esc(curMeta.label)}」字典项${canManage ? '，请点击右上角「+ 新增实体词条」维护标准基础数据' : ''}</td></tr>`)}
      </tbody>`;

    if ($('btnResetDictFilters')) {
      $('btnResetDictFilters').onclick = () => {
        if ($('dictParentFilter')) $('dictParentFilter').value = 'ALL';
        if ($('dictStatusFilter')) $('dictStatusFilter').value = 'ALL';
        if ($('dictSearchInput')) $('dictSearchInput').value = '';
        renderDictionaryView();
      };
    }

    $('dictItemsTable').querySelectorAll('[data-dict-edit]').forEach(btn => {
      btn.onclick = () => {
        const it = state.dictionary.items.find(x => x.id === btn.dataset.dictEdit);
        if (it) openDictItemModal(it);
      };
    });
    $('dictItemsTable').querySelectorAll('[data-dict-toggle]').forEach(btn => {
      btn.onclick = async () => {
        const it = state.dictionary.items.find(x => x.id === btn.dataset.dictToggle);
        if (!it) return;
        const nextStatus = it.status === 'ACTIVE' ? 'DISABLED' : 'ACTIVE';
        await api(`/api/v1/dictionary/${encodeURIComponent(it.id)}`, {
          method: 'PUT', body: { status: nextStatus }
        });
        toast(`已${nextStatus === 'ACTIVE' ? '启用' : '停用'}字典项 [${it.code}] ${it.label}`, 'ok');
        await renderDictionaryView();
      };
    });
    $('dictItemsTable').querySelectorAll('[data-dict-del]').forEach(btn => {
      btn.onclick = async () => {
        const it = state.dictionary.items.find(x => x.id === btn.dataset.dictDel);
        if (!it) return;
        if (!confirm(`确认永久删除字典项 [${it.code}] ${it.label}？`)) return;
        await api(`/api/v1/dictionary/${encodeURIComponent(it.id)}`, { method: 'DELETE' });
        toast(`已删除字典项 [${it.code}] ${it.label}`, 'ok');
        await renderDictionaryView();
      };
    });
  }

  function openDictItemModal(existing = null) {
    const types = state.dictionary.types || [];
    const dtype = existing ? existing.dict_type : state.dictActiveType;
    const meta = types.find(t => t.type === dtype);
    if (!meta) return;
    const isEdit = !!existing;
    const pMeta = meta.parent_type ? types.find(t => t.type === meta.parent_type) : null;
    const parentChoices = meta.parent_type
      ? dictItemsOf(meta.parent_type, { activeOnly: true, includeCode: existing?.parent_code || '' })
      : [];

    $('modalTitle').textContent = `${isEdit ? '编辑' : '新增'}数据字典 · ${meta.label}`;
    const missingRequiredParent = meta.parent_required && !parentChoices.length;
    $('modalBody').innerHTML = `
      ${missingRequiredParent ? `
        <div class="dict-guard-banner">
          <b>需先维护上级「${esc(pMeta.label)}」：</b>当前尚无已启用的${esc(pMeta.label)}字典项，请先添加${esc(pMeta.label)}后再创建${esc(meta.label)}。
          <div class="dict-guard-actions">
            <button type="button" class="btn btn-sm btn-primary" id="btnJumpParentDict">前往维护${esc(pMeta.label)} →</button>
          </div>
        </div>` : ''}
      ${meta.parent_type ? `
        <div class="form-group">
          <label for="diParent">所属${esc(pMeta.label)}${meta.parent_required ? ' *' : '（可选，留空表示通用）'}</label>
          <select id="diParent">
            ${!meta.parent_required ? `<option value="">通用（不限${esc(pMeta.label)}）</option>` : ''}
            ${parentChoices.map(p => `<option value="${esc(p.code)}" ${(existing?.parent_code || '') === p.code ? 'selected' : ''}>${esc(p.label)} (${esc(p.code)})${p.status !== 'ACTIVE' ? ' [已停用]' : ''}</option>`).join('')}
          </select>
        </div>` : ''}
      <div class="form-group">
        <label for="diCode">${esc(meta.code_label)} * ${isEdit ? '<span style="color:#64748b;font-weight:400">（创建后锁定）</span>' : ''}</label>
        <input id="diCode" maxlength="64" value="${esc(existing?.code || '')}" placeholder="${esc(meta.code_placeholder || '')}" ${isEdit ? 'disabled' : ''}/>
      </div>
      <div class="form-group">
        <label for="diLabel">${esc(meta.name_label)} *</label>
        <input id="diLabel" maxlength="120" value="${esc(existing?.label || '')}" placeholder="${esc(meta.name_placeholder || '')}"/>
      </div>
      ${dtype === 'PROJECT' ? `
        <div class="form-group">
          <label for="diVehicle">车型标识 *</label>
          <input id="diVehicle" maxlength="120" value="${esc(existing?.extra?.vehicle || '')}" placeholder="如 Nova-S1 / Apex-X2"/>
        </div>` : ''}
      <div style="display:grid;grid-template-columns:1fr 1fr;gap:8px">
        <div class="form-group">
          <label for="diSort">排序号（越小越靠前）</label>
          <input id="diSort" type="number" min="0" max="99999" value="${existing ? existing.sort_order : 100}"/>
        </div>
        ${isEdit ? `
        <div class="form-group">
          <label for="diStatus">启用状态</label>
          <select id="diStatus">
            <option value="ACTIVE" ${existing.status === 'ACTIVE' ? 'selected' : ''}>启用 (ACTIVE)</option>
            <option value="DISABLED" ${existing.status === 'DISABLED' ? 'selected' : ''}>停用 (DISABLED)</option>
          </select>
        </div>` : '<div></div>'}
      </div>
      ${isEdit && existing.object_refs > 0 ? `
        <label style="display:flex;align-items:center;gap:6px;font-size:12px;color:#073b52;margin:6px 0 12px;cursor:pointer">
          <input type="checkbox" id="diSyncObjs" checked style="width:auto"/>
          <span>改名时同步刷新已关联的 ${existing.object_refs} 个测量对象名称与面包屑</span>
        </label>` : ''}
      <button class="btn btn-primary" id="btnSaveDictItem" style="width:100%" ${missingRequiredParent ? 'disabled' : ''}>${isEdit ? '保存字典修改' : '确认添加到数据字典'}</button>`;
    $('modalDrawer').classList.add('open');

    if ($('btnJumpParentDict')) {
      $('btnJumpParentDict').onclick = () => openDictionaryAt(meta.parent_type);
    }
    $('btnSaveDictItem').onclick = async e => {
      const btn = e.currentTarget;
      const body = {
        dict_type: dtype,
        code: $('diCode').value.trim(),
        label: $('diLabel').value.trim(),
        parent_code: $('diParent') ? $('diParent').value : '',
        sort_order: parseInt($('diSort').value || '100', 10) || 100,
        extra: dtype === 'PROJECT' ? { vehicle: $('diVehicle').value.trim() } : {}
      };
      if (isEdit) {
        body.status = $('diStatus').value;
        body.sync_objects = !!$('diSyncObjs')?.checked;
      }
      if (!body.code || !body.label || (dtype === 'PROJECT' && !body.extra.vehicle)) {
        return toast('请完整填写必填项', 'err');
      }
      btn.disabled = true;
      try {
        if (isEdit) {
          const res = await api(`/api/v1/dictionary/${encodeURIComponent(existing.id)}`, { method: 'PUT', body });
          toast(`已更新字典项 [${res.code}] ${res.label}${res.synced_objects ? `，同步刷新 ${res.synced_objects} 个测量对象` : ''}`, 'ok');
        } else {
          const res = await api('/api/v1/dictionary', { method: 'POST', body });
          toast(`已新增数据字典项 [${res.code}] ${res.label}`, 'ok');
        }
        $('modalDrawer').classList.remove('open');
        await renderDictionaryView();
      } catch {
        btn.disabled = false;
      }
    };
  }

  async function renderOntologyLinksPane(canManage) {
    const relFilter = $('ontoRelFilter')?.value || 'ALL';
    const kw = ($('ontoLinkSearch')?.value || '').trim().toLowerCase();
    const res = await api(`/api/v1/ontology/links?relation=${encodeURIComponent(relFilter)}`);
    const rows = (res.links || []).filter(l => {
      if (!kw) return true;
      return `${l.src_id} ${l.src_label} ${l.dst_id} ${l.dst_label} ${l.relation_label} ${l.note}`.toLowerCase().includes(kw);
    });
    if ($('ontoLinksSummary')) $('ontoLinksSummary').textContent = `显示 ${rows.length} / 共 ${res.links.length} 条语义关系`;
    $('ontoLinksTable').innerHTML = `
      <thead><tr>
        <th>语义关系</th><th>来源节点</th><th>目标节点</th><th class="num">权重</th><th class="num">闭环命中</th><th>工程说明</th><th>操作</th>
      </tr></thead>
      <tbody>
        ${rows.length ? rows.map(l => `<tr>
          <td><span class="badge badge-purple">${esc(l.relation_label)}</span><div class="mono" style="font-size:10px;color:#64748b">${esc(l.relation)}</div></td>
          <td><b>${esc(l.src_label)}</b><div class="mono" style="font-size:10.5px;color:#64748b">${esc(l.src_type)} · ${esc(l.src_id)}</div></td>
          <td><b>${esc(l.dst_label)}</b><div class="mono" style="font-size:10.5px;color:#64748b">${esc(l.dst_type)} · ${esc(l.dst_id)}</div></td>
          <td class="mono num">${Number(l.weight).toFixed(1)}</td>
          <td class="mono num">${l.hit_count > 0 ? `<span class="badge badge-green">×${l.hit_count}</span>` : '<span style="color:#94a3b8">0</span>'}</td>
          <td style="font-size:11.5px;color:#475569;max-width:260px">${esc(l.note || '—')}</td>
          <td>${canManage ? `<button class="btn btn-sm btn-danger" data-del-olink="${esc(l.id)}">删除</button>` : '<span style="color:#94a3b8;font-size:11px">只读</span>'}</td>
        </tr>`).join('') : '<tr><td colspan="7" style="text-align:center;color:#64748b;padding:28px">暂无语义关系，可点击右上角「+ 新增语义关系」或「⚡ 导入行业质量知识模板」</td></tr>'}
      </tbody>`;
    $('ontoLinksTable').querySelectorAll('[data-del-olink]').forEach(btn => {
      btn.onclick = async () => {
        if (!confirm('确认删除该条质量本体语义关系？')) return;
        await api(`/api/v1/ontology/links/${encodeURIComponent(btn.dataset.delOlink)}`, { method: 'DELETE' });
        toast('已删除语义关系', 'ok');
        await renderDictionaryView();
      };
    });
  }

  async function openNewOntoLinkModal() {
    await refreshDictionary();
    const rels = state.dictionary.relations || [];
    $('modalTitle').textContent = '新增质量本体语义关系';
    $('modalBody').innerHTML = `
      <div class="form-group">
        <label for="olRel">关系类型 *</label>
        <select id="olRel">${rels.filter(r => r.code !== 'CONTROLLED_BY').map(r => `<option value="${esc(r.code)}">${esc(r.label)} — ${esc(r.desc)}</option>`).join('')}</select>
      </div>
      <div class="form-group"><label id="olSrcLbl" for="olSrc">来源节点 *</label><select id="olSrc"></select></div>
      <div class="form-group"><label id="olDstLbl" for="olDst">目标节点 *</label><select id="olDst"></select></div>
      <div style="display:grid;grid-template-columns:120px 1fr;gap:8px">
        <div class="form-group"><label for="olWeight">先验权重</label><input id="olWeight" type="number" step="0.1" min="0.1" max="100" value="1.0"/></div>
        <div class="form-group"><label for="olNote">工程说明 / 依据</label><input id="olNote" maxlength="240" placeholder="如 定位销磨损最常引起单向漂移"/></div>
      </div>
      <p style="font-size:11.5px;color:#64748b;margin:0 0 10px">提示：「测点 → 工装夹具/RPS」受控关系请直接在「测量对象主数据管理 → 测点明细清单」点击「夹具」按钮批量绑定。</p>
      <button class="btn btn-primary" id="btnSaveOntoLink" style="width:100%">创建语义关系</button>`;
    const syncEndpoints = () => {
      const relCode = $('olRel').value;
      const meta = rels.find(r => r.code === relCode);
      if (!meta) return;
      const fillSel = (sel, kind, ntype) => {
        if (kind === 'OBJECT') {
          const objs = state.objects || [];
          sel.innerHTML = objs.length
            ? objs.map(o => `<option value="${esc(o.id)}">[${esc(o.project_code)}] ${esc(o.name)} (${esc(o.org_unit_name || o.workshop)})</option>`).join('')
            : '<option value="">（暂无测量对象）</option>';
        } else {
          const items = dictItemsOf(ntype, { activeOnly: true });
          sel.innerHTML = items.length
            ? items.map(it => `<option value="${esc(it.code)}">${esc(it.label)} (${esc(it.code)})</option>`).join('')
            : '<option value="">（该实体域暂无启用词条，请先维护）</option>';
        }
      };
      fillSel($('olSrc'), meta.src_kind, meta.src_type);
      fillSel($('olDst'), meta.dst_kind, meta.dst_type);
      $('olSrcLbl').textContent = `来源节点 (${meta.src_type}) *`;
      $('olDstLbl').textContent = `目标节点 (${meta.dst_type}) *`;
    };
    $('olRel').onchange = syncEndpoints;
    syncEndpoints();
    $('modalDrawer').classList.add('open');
    $('btnSaveOntoLink').onclick = async e => {
      const relCode = $('olRel').value;
      const meta = rels.find(r => r.code === relCode);
      const src_id = $('olSrc').value, dst_id = $('olDst').value;
      if (!meta || !src_id || !dst_id) return toast('请先选择有效的来源节点与目标节点', 'err');
      const btn = e.currentTarget;
      btn.disabled = true;
      try {
        await api('/api/v1/ontology/links', {
          method: 'POST',
          body: {
            src_kind: meta.src_kind, src_type: meta.src_type, src_id,
            relation: relCode,
            dst_kind: meta.dst_kind, dst_type: meta.dst_type, dst_id,
            weight: parseFloat($('olWeight').value) || 1.0,
            note: $('olNote').value.trim()
          }
        });
        $('modalDrawer').classList.remove('open');
        toast('已建立质量本体语义关系', 'ok');
        await renderDictionaryView();
      } catch { btn.disabled = false; }
    };
  }

  async function renderOntologyGraphPane() {
    const dom = $('ontoGraphDomain')?.value || 'ALL';
    const res = await api(`/api/v1/ontology/graph?domain=${encodeURIComponent(dom)}`);
    const nodes = res.nodes || [];
    const edges = res.edges || [];
    if ($('ontoGraphStats')) $('ontoGraphStats').textContent = `实体节点 ${nodes.length} · 关系边 ${edges.length}`;
    const host = $('ontoGraphContainer');
    if (!nodes.length) {
      host.innerHTML = '<div style="padding:48px;text-align:center;color:#64748b;font-size:13px">当前域暂无启用的本体节点，请先在「词条台账」新增词条或一键导入行业质量知识模板</div>';
      return;
    }

    // Layered left-to-right deterministic layout (zero external dependencies)
    const layers = new Map();
    nodes.forEach(n => {
      const col = n.layer ?? 1;
      if (!layers.has(col)) layers.set(col, []);
      layers.get(col).push(n);
    });
    const sortedCols = Array.from(layers.keys()).sort((a, b) => a - b);
    const colW = 248, nodeW = 196, nodeH = 44, rowGap = 16, padX = 28, padY = 26;
    const pos = new Map();
    let maxRows = 1;
    sortedCols.forEach((col, ci) => {
      const colNodes = layers.get(col);
      maxRows = Math.max(maxRows, colNodes.length);
      colNodes.forEach((n, ri) => {
        pos.set(n.id, { x: padX + ci * colW, y: padY + ri * (nodeH + rowGap) });
      });
    });
    const svgW = Math.max(760, padX * 2 + sortedCols.length * colW);
    const svgH = Math.max(380, padY * 2 + maxRows * (nodeH + rowGap));

    const edgeSvg = edges.map(e => {
      const a = pos.get(e.source), b = pos.get(e.target);
      if (!a || !b) return '';
      const x1 = a.x + nodeW, y1 = a.y + nodeH / 2;
      const x2 = b.x, y2 = b.y + nodeH / 2;
      const dx = Math.max(36, Math.abs(x2 - x1) * 0.45);
      const pathD = x2 >= x1
        ? `M ${x1} ${y1} C ${x1 + dx} ${y1}, ${x2 - dx} ${y2}, ${x2} ${y2}`
        : `M ${a.x + nodeW / 2} ${a.y + nodeH} C ${a.x + nodeW / 2} ${a.y + nodeH + 40}, ${b.x + nodeW / 2} ${b.y - 40}, ${b.x + nodeW / 2} ${b.y}`;
      const stroke = e.kind === 'SEMANTIC' ? '#7c3aed' : '#94a3b8';
      const dash = e.kind === 'HIERARCHY' ? 'stroke-dasharray="4 3"' : '';
      const mx = (x1 + x2) / 2, my = (y1 + y2) / 2 - 4;
      const lbl = e.hit_count > 0 ? `${e.label} ×${e.hit_count}` : e.label;
      return `<g class="onto-edge" data-src="${esc(e.source)}" data-dst="${esc(e.target)}">
        <path d="${pathD}" fill="none" stroke="${stroke}" stroke-width="${e.kind === 'SEMANTIC' ? 1.6 : 1.2}" ${dash} opacity="0.68"/>
        <text x="${mx}" y="${my}" text-anchor="middle" font-size="9.5" fill="${stroke}" font-weight="600">${esc(lbl)}</text>
      </g>`;
    }).join('');

    const nodeSvg = nodes.map(n => {
      const p = pos.get(n.id);
      const shortLbl = n.label.length > 15 ? n.label.slice(0, 14) + '…' : n.label;
      return `<g class="onto-node" data-nid="${esc(n.id)}" data-kind="${esc(n.kind)}" data-type="${esc(n.type)}" data-code="${esc(n.code)}" transform="translate(${p.x},${p.y})">
        <rect width="${nodeW}" height="${nodeH}" rx="7" fill="#ffffff" stroke="${esc(n.color)}" stroke-width="1.6"/>
        <rect width="5" height="${nodeH}" rx="3" fill="${esc(n.color)}"/>
        <text x="13" y="16" font-size="9.5" fill="#64748b" font-weight="700">${esc(n.type_label)} · ${esc(n.code)}</text>
        <text x="13" y="33" font-size="11.5" fill="#0f172a" font-weight="700">${esc(shortLbl)}</text>
        <title>${esc(n.type_label)}: ${esc(n.label)} (${esc(n.code)})</title>
      </g>`;
    }).join('');

    host.innerHTML = `<svg width="${svgW}" height="${svgH}" viewBox="0 0 ${svgW} ${svgH}" xmlns="http://www.w3.org/2000/svg">${edgeSvg}${nodeSvg}</svg>`;

    const allNodes = host.querySelectorAll('.onto-node');
    const allEdges = host.querySelectorAll('.onto-edge');
    allNodes.forEach(g => {
      g.addEventListener('mouseenter', () => {
        const nid = g.dataset.nid;
        const connected = new Set([nid]);
        allEdges.forEach(eg => {
          const hit = eg.dataset.src === nid || eg.dataset.dst === nid;
          eg.classList.toggle('hi', hit);
          eg.classList.toggle('dimmed', !hit);
          if (hit) { connected.add(eg.dataset.src); connected.add(eg.dataset.dst); }
        });
        allNodes.forEach(ng => ng.classList.toggle('dimmed', !connected.has(ng.dataset.nid)));
      });
      g.addEventListener('mouseleave', () => {
        allNodes.forEach(ng => ng.classList.remove('dimmed'));
        allEdges.forEach(eg => { eg.classList.remove('hi'); eg.classList.remove('dimmed'); });
      });
      g.addEventListener('click', () => {
        if (g.dataset.kind === 'DICT') {
          state.dictActiveType = g.dataset.type;
          state.dictSubTab = 'items';
          if ($('dictSearchInput')) $('dictSearchInput').value = g.dataset.code;
          renderDictionaryView();
        }
      });
    });
  }

  async function openPointFixtureModal(pt) {
    await refreshDictionary();
    const fixtures = dictItemsOf('FIXTURE_RPS', { activeOnly: true });
    const bound = new Set((pt.fixtures || []).map(f => f.code));
    $('modalTitle').textContent = `绑定受控夹具 / RPS 基准 — ${pt.point_code}`;
    $('modalBody').innerHTML = fixtures.length ? `
      <p style="font-size:12px;color:#475569;margin:0 0 10px">勾选控制该测点的工装夹具或定位基准（RPS），后续触发预警时将自动在处置抽屉提示排查对应夹具。</p>
      <div style="border:1px solid #cbd5e1;border-radius:6px;padding:8px 10px;max-height:280px;overflow:auto;margin-bottom:12px">
        ${fixtures.map(f => `
          <label style="display:flex;align-items:flex-start;gap:8px;padding:6px 4px;border-bottom:1px solid #f1f5f9;cursor:pointer;font-size:12px">
            <input type="checkbox" class="pt-fix-cb" value="${esc(f.code)}" ${bound.has(f.code) ? 'checked' : ''} style="width:auto;margin-top:2px"/>
            <span><b class="mono" style="color:#0f766e">${esc(f.code)}</b> · ${esc(f.label)}${f.parent_label ? `<div style="font-size:10.5px;color:#64748b">归属：${esc(f.parent_label)}</div>` : ''}</span>
          </label>`).join('')}
      </div>
      <button class="btn btn-primary" id="btnSavePtFix" style="width:100%">保存本体关联</button>` : `
      <div class="dict-guard-banner">
        <b>尚未维护「工装夹具 / RPS 基准」本体词条：</b>请先前往「质量本体与数据字典」新增夹具/基准后再绑定。
        <div class="dict-guard-actions"><button type="button" class="btn btn-sm btn-primary" id="btnJumpFixDict">去维护工装夹具 / RPS →</button></div>
      </div>`;
    $('modalDrawer').classList.add('open');
    if ($('btnJumpFixDict')) $('btnJumpFixDict').onclick = () => openDictionaryAt('FIXTURE_RPS', 'items');
    if ($('btnSavePtFix')) {
      $('btnSavePtFix').onclick = async e => {
        const btn = e.currentTarget;
        const codes = Array.from(document.querySelectorAll('.pt-fix-cb:checked')).map(cb => cb.value);
        btn.disabled = true;
        try {
          await api(`/api/v1/points/${encodeURIComponent(pt.id)}/ontology`, { method: 'PUT', body: { fixture_codes: codes } });
          $('modalDrawer').classList.remove('open');
          toast(`已更新测点 ${pt.point_code} 的受控夹具/RPS 关联（${codes.length} 项）`, 'ok');
          await renderMasterLedgerView();
        } catch { btn.disabled = false; }
      };
    }
  }

  // ==================== 8. 测量对象主数据管理（品牌 → 项目 → 车间/供应商 → 测量对象） ====================
  const engineering=window.Engineering.create({byId:$,api,esc,toast,refresh:renderMasterLedgerView});
  let masterRequest=0;
  async function renderMasterLedgerView() {
    const request=++masterRequest;
    const objRes = await api('/api/v1/org-objects/tree');
    if(request!==masterRequest) return;
    state.objects = objRes.objects;
    refreshObjectSelectors();

    const all = state.objects || [];
    // Level 1: Brand filter (ordered by Data Dictionary sort_order)
    const bf = $('ledgerBrandFilter');
    const allBrands = sortByDictOrder('BRAND', Array.from(new Set(all.map(o => o.brand || '默认品牌'))));
    const prevB = bf.value || 'ALL';
    bf.innerHTML = `<option value="ALL">全部品牌 (${allBrands.length})</option>` +
      allBrands.map(b => `<option value="${esc(b)}">${esc(b)}</option>`).join('');
    bf.value = (prevB === 'ALL' || allBrands.includes(prevB)) ? prevB : 'ALL';

    const byBrand = all.filter(o => bf.value === 'ALL' || (o.brand || '默认品牌') === bf.value);

    // Level 2: Project filter (cascaded from Brand, ordered by Data Dictionary)
    const projByCode = new Map();
    byBrand.forEach(o => {
      if (!projByCode.has(o.project_code)) projByCode.set(o.project_code, o.project_name);
    });
    const projCodes = sortByDictOrder('PROJECT', Array.from(projByCode.keys()), true);
    const seenP = new Set(projCodes);
    const projects = projCodes.map(code => ({ code, name: projByCode.get(code) }));
    const pf = $('ledgerProjectFilter');
    const prevP = pf.value || 'ALL';
    pf.innerHTML = `<option value="ALL">全部项目 (${projects.length})</option>` +
      projects.map(p => `<option value="${esc(p.code)}">${esc(p.code)} — ${esc(p.name)}</option>`).join('');
    pf.value = (prevP === 'ALL' || seenP.has(prevP)) ? prevP : 'ALL';

    const byProj = byBrand.filter(o => pf.value === 'ALL' || o.project_code === pf.value);

    // Level 3: Org Unit Type + Org Unit Name filter (cascaded from Brand & Project)
    const tf = $('ledgerOrgTypeFilter');
    const byType = byProj.filter(o => tf.value === 'ALL' || o.org_unit_type === tf.value);
    const uf = $('ledgerOrgUnitFilter');
    const unitMap = new Map();
    byType.forEach(o => {
      const uname = o.org_unit_name || o.workshop || '';
      if (uname && !unitMap.has(uname)) unitMap.set(uname, o.org_unit_type);
    });
    const prevU = uf.value || 'ALL';
    uf.innerHTML = `<option value="ALL">全部车间 / 供应商 (${unitMap.size})</option>` +
      Array.from(unitMap.entries()).map(([u, t]) =>
        `<option value="${esc(u)}">${t === 'SUPPLIER' ? '[供应商] ' : '[车间] '}${esc(u)}</option>`
      ).join('');
    uf.value = (prevU === 'ALL' || unitMap.has(prevU)) ? prevU : 'ALL';

    const kw = ($('ledgerSearch').value || '').trim().toLowerCase();
    const filtered = byType.filter(o => {
      const uname = o.org_unit_name || o.workshop || '';
      if (uf.value !== 'ALL' && uname !== uf.value) return false;
      if (kw) {
        const hay = `${o.brand||''} ${o.project_code} ${o.project_name} ${uname} ${o.workshop} ${o.name} ${o.source_label} ${o.vehicle} ${o.plant} ${o.production_line} ${o.supplier_code||''}`.toLowerCase();
        if (!hay.includes(kw)) return false;
      }
      return true;
    });

    // 4-Level Hierarchy Summary Bar
    if ($('masterHierarchySummary')) {
      const sBrands = new Set(filtered.map(o => o.brand || '默认品牌')).size;
      const sProjects = new Set(filtered.map(o => o.project_code)).size;
      const sWorkshops = new Set(filtered.filter(o => o.org_unit_type !== 'SUPPLIER').map(o => o.org_unit_name || o.workshop)).size;
      const sSuppliers = new Set(filtered.filter(o => o.org_unit_type === 'SUPPLIER').map(o => o.org_unit_name || o.workshop)).size;
      $('masterHierarchySummary').innerHTML = `
        <div class="hierarchy-step"><div><div class="hierarchy-step-lbl">① 品牌</div><div class="hierarchy-step-sub">Brand</div></div><div class="hierarchy-step-val">${sBrands}</div></div>
        <div class="hierarchy-step"><div><div class="hierarchy-step-lbl">② 项目</div><div class="hierarchy-step-sub">Project</div></div><div class="hierarchy-step-val">${sProjects}</div></div>
        <div class="hierarchy-step"><div><div class="hierarchy-step-lbl">③ 车间 / 供应商</div><div class="hierarchy-step-sub">${sWorkshops} 车间 · ${sSuppliers} 供应商</div></div><div class="hierarchy-step-val">${sWorkshops + sSuppliers}</div></div>
        <div class="hierarchy-step"><div><div class="hierarchy-step-lbl">④ 测量对象</div><div class="hierarchy-step-sub">共 ${all.length} 项授权</div></div><div class="hierarchy-step-val">${filtered.length}</div></div>`;
    }

    if (!filtered.some(o => o.id === state.activeObjectId) && filtered.length) {
      state.activeObjectId = filtered[0].id;
    }
    const cur = state.objects.find(o => o.id === state.activeObjectId) || state.objects[0];

    const ifaceOptsHtml = selected => state.interfaces.map(p => `<option value="${esc(p.code)}" ${p.code === selected ? 'selected' : ''}>${esc(p.code)} (${esc(p.name.split(' ')[0])})</option>`).join('');

    $('masterLedgerTable').innerHTML = `
      <thead><tr>
        <th>① 品牌</th><th>② 项目</th><th>③ 车间 / 供应商</th><th>④ 测量对象</th><th>绑定测量接口</th>
        <th>生效数模</th><th class="num">测点数</th><th>测点清单文件</th><th>状态</th><th>操作</th>
      </tr></thead>
      <tbody>
        ${filtered.length ? filtered.map(o => {
          const activeMod = (o.models || []).find(m => m.is_active);
          const isSel = cur && o.id === cur.id;
          const isSup = o.org_unit_type === 'SUPPLIER';
          const unitName = o.org_unit_name || o.workshop;
          const metaLine = [o.plant, o.production_line, o.supplier_code].filter(Boolean).join(' / ');
          return `<tr class="${isSel ? 'ledger-row-active' : ''}" data-select-obj="${esc(o.id)}" style="cursor:pointer">
            <td><span class="badge badge-brand">${esc(o.brand || '默认品牌')}</span></td>
            <td><b class="mono" style="color:#073b52">${esc(o.project_code)}</b><div style="font-size:11px;color:#475569">${esc(o.project_name)}</div></td>
            <td>
              <div style="display:flex;align-items:center;gap:5px;flex-wrap:wrap">
                <span class="badge ${isSup ? 'badge-supplier' : 'badge-workshop'}">${isSup ? '供应商' : '车间'}</span>
                <b style="font-size:12px">${esc(unitName)}</b>
              </div>
              <small style="color:#64748b">${esc(metaLine || o.source_label)}</small>
            </td>
            <td>
              <b>${esc(o.name)}</b>
              <div class="mono" style="font-size:10.5px;color:#64748b">${esc(o.source_type)} · ${esc(o.id)}</div>
            </td>
            <td onclick="event.stopPropagation()">
              <select class="select" data-obj-iface="${esc(o.id)}" style="font-size:11.5px;max-width:180px">
                ${ifaceOptsHtml(o.default_interface_type)}
              </select>
            </td>
            <td class="mono" style="font-size:11px">${activeMod ? `${esc(activeMod.version)} (${activeMod.has_geometry ? esc(activeMod.source_format || 'GLB') : '演示网格'})` : '未绑定'}</td>
            <td class="mono num"><b>${o.point_count}</b></td>
            <td class="mono" style="font-size:11px">${o.point_file_name ? `${esc(o.point_file_name)}<div style="color:#64748b">${esc(o.point_file_updated_at)}</div>` : '<span style="color:#94a3b8">未上传</span>'}</td>
            <td><span class="badge ${o.status === 'ACTIVE' ? 'badge-green' : 'badge-gray'}">${o.status === 'ACTIVE' ? '启用' : '停用'}</span></td>
            <td style="white-space:nowrap" onclick="event.stopPropagation()">
              <button class="btn btn-sm btn-primary" data-bm-edit="${esc(o.id)}">编辑主数据</button>
              <button class="btn btn-sm btn-success" data-import-pts="${esc(o.id)}">导入测点</button>
              <button class="btn btn-sm" data-select-btn="${esc(o.id)}">明细</button>
            </td>
          </tr>`;
        }).join('') : '<tr><td colspan="10" style="text-align:center;color:#64748b;padding:28px">当前筛选条件下无匹配的测量对象</td></tr>'}
      </tbody>`;

    $('masterLedgerTable').querySelectorAll('tr[data-select-obj]').forEach(tr => {
      tr.addEventListener('click', () => window.__selectMasterObj(tr.dataset.selectObj));
    });
    $('masterLedgerTable').querySelectorAll('[data-select-btn]').forEach(btn => {
      btn.addEventListener('click', () => window.__selectMasterObj(btn.dataset.selectBtn));
    });
    $('masterLedgerTable').querySelectorAll('[data-import-pts]').forEach(btn => {
      btn.addEventListener('click', () => {
        const obj = state.objects.find(x => x.id === btn.dataset.importPts);
        if (obj) window.__openPointFileUpload(obj.id, obj.name);
      });
    });
    $('masterLedgerTable').querySelectorAll('[data-obj-iface]').forEach(sel => {
      sel.addEventListener('change', () => window.__updateObjectInterface(sel.dataset.objIface, sel.value));
    });

    ['btnUploadPointsCsv', 'btnNewPoint', 'btnUploadModel'].forEach(id => {
      if ($(id)) $(id).disabled = !cur;
    });
    if (!cur) {
      $('selectedLedgerPtsTitle').textContent = '测点明细清单 — 请先新建或选择测量对象';
      if ($('masterPtsCount')) $('masterPtsCount').textContent = '共 0 点';
      $('masterPointsTable').innerHTML = '<thead><tr><th>测点编码</th><th>特征描述</th><th>区域</th><th>轴向</th><th>坐标 XYZ</th><th>法向 IJK</th><th>公差带</th><th>别名</th><th>操作</th></tr></thead><tbody><tr><td colspan="9" style="text-align:center;color:#64748b;padding:24px">请先新建测量对象后导入或新增测点</td></tr></tbody>';
      $('masterModelList').innerHTML = '<div style="color:#94a3b8;font-size:12px">请先新建测量对象后再上传轻量化 3D 数模</div>';
      return;
    }
    $('selectedLedgerPtsTitle').textContent = `测点明细清单 — ${cur.brand || '默认品牌'} / ${cur.project_code} / ${cur.org_unit_name || cur.workshop} / ${cur.name}`;

    $('masterPointsTable').innerHTML='<tbody><tr><td>正在加载测点</td></tr></tbody>';
    $('masterModelList').textContent='正在加载数模版本';
    const ptRes = await api(`/api/v1/objects/${encodeURIComponent(cur.id)}/points`);
    if(request!==masterRequest || state.activeObjectId!==cur.id) return;
    $('masterModelList').innerHTML = (cur.models || []).map((md,index) => `
      <div style="border:1px solid #e2e8f0;border-radius:6px;padding:8px;margin-bottom:6px;background:${md.is_active ? '#f0f9ff' : '#fff'}">
        <div style="display:flex;justify-content:space-between;align-items:center">
          <b class="mono">${esc(md.version)} · ${esc(md.source_format)} → ${md.has_geometry?'轻量化网格':md.convert_status==='FAILED'?'解析失败':'演示网格'}</b>
          ${md.has_geometry && md.alignment ? `<button class="btn btn-sm" data-align="${index}">坐标转换${md.alignment.rotation_deg.concat(md.alignment.translation_mm).some(Boolean)?' · 已设置':''}</button>` : ''}
          ${md.is_active ? '<span class="badge badge-green">生效中</span>' : (md.convert_status === 'READY' ? `<button class="btn btn-sm" data-activate-model="${esc(md.id)}">切换生效</button>` : `<span class="badge badge-red">${esc(md.convert_status)}</span>`)}
        </div>
        <div class="mono" style="font-size:11px;color:#475569;margin-top:3px">${esc(md.file_name)} ${md.has_geometry ? `(${md.triangles} 面片 · 1 单位 = ${md.unit_scale} mm)` : ''} ${md.convert_status==="FAILED" ? esc(md.convert_message) : ""}</div>
      </div>`).join('') || '<div style="color:#94a3b8;font-size:12px">暂无绑定的轻量化数模，点击右上角上传</div>';

    $('masterModelList').querySelectorAll('[data-align]').forEach(btn=>{
      btn.onclick=()=>engineering.editAlignment(cur,cur.models[Number(btn.dataset.align)],ptRes.points);
    });
    $('masterModelList').querySelectorAll('[data-activate-model]').forEach(btn=>{
      btn.onclick=()=>window.__activateModel(cur.id, btn.dataset.activateModel);
    });
    state.masterPtsCache = ptRes.points || [];
    const ptAreas = Array.from(new Set(state.masterPtsCache.map(p => p.area).filter(Boolean)));
    const mpAreaEl = $('masterPtsAreaFilter');
    if (mpAreaEl) {
      const prevArea = mpAreaEl.value || 'ALL';
      mpAreaEl.innerHTML = `<option value="ALL">全部区域 (${ptAreas.length})</option>` +
        ptAreas.map(a => `<option value="${esc(a)}">${esc(a)}</option>`).join('');
      mpAreaEl.value = (prevArea === 'ALL' || ptAreas.includes(prevArea)) ? prevArea : 'ALL';
    }
    renderMasterPointsRows();
  }

  function renderMasterPointsRows() {
    const allPts = state.masterPtsCache || [];
    const kw = ($('masterPtsSearch')?.value || '').trim().toLowerCase();
    const area = $('masterPtsAreaFilter')?.value || 'ALL';
    const matched = allPts.map((p, index) => ({ p, index })).filter(({ p }) => {
      if (area !== 'ALL' && p.area !== area) return false;
      if (kw) {
        const hay = `${p.point_code} ${p.feature_desc} ${p.area} ${(p.aliases || []).join(' ')}`.toLowerCase();
        if (!hay.includes(kw)) return false;
      }
      return true;
    });
    if ($('masterPtsCount')) {
      $('masterPtsCount').textContent = matched.length === allPts.length ? `共 ${allPts.length} 点` : `显示 ${matched.length} / ${allPts.length}`;
    }
    $('masterPointsTable').innerHTML = `<thead><tr><th>测点编码</th><th>特征描述</th><th>区域</th><th>轴向</th><th>坐标 XYZ</th><th>法向 IJK</th><th>公差带</th><th>受控夹具 / RPS</th><th>别名</th><th>操作</th></tr></thead><tbody>` +
      (matched.length ? matched.map(({ p, index }) => `<tr>
        <td class="mono" style="font-weight:700">${esc(p.point_code)}</td><td>${esc(p.feature_desc)}</td><td>${esc(p.area)}</td><td class="mono">${esc(p.axis)}</td>
        <td class="mono" style="font-size:11px">${p.nom_x.toFixed(1)}, ${p.nom_y.toFixed(1)}, ${p.nom_z.toFixed(1)}</td>
        <td class="mono">${esc(window.Engineering.label(p))}</td>
        <td class="mono">[${p.low_tol}, +${p.upp_tol}]</td>
        <td>${(p.fixtures || []).length ? p.fixtures.map(f => `<span class="badge badge-fixture" title="${esc(f.label)}">${esc(f.code)}</span>`).join(' ') : '<span style="color:#94a3b8">—</span>'}</td>
        <td class="mono" style="font-size:10.5px">${esc((p.aliases || []).join(', ') || '-')}</td>
        <td>${p.normal_explicit!=null?`<button class="btn btn-sm" data-normal="${index}">法向</button>`:''} <button class="btn btn-sm" data-pt-fix="${index}">夹具</button> <button class="btn btn-sm" data-edit-tol="${index}">调公差</button></td>
      </tr>`).join('') : '<tr><td colspan="10" style="text-align:center;color:#64748b;padding:24px">无匹配的测点记录</td></tr>') + '</tbody>';
    $('masterPointsTable').querySelectorAll('[data-normal]').forEach(btn=>{
      btn.onclick=()=>engineering.editNormal(allPts[Number(btn.dataset.normal)]);
    });
    $('masterPointsTable').querySelectorAll('[data-pt-fix]').forEach(btn=>{
      btn.onclick=()=>{
        const pt = allPts[Number(btn.dataset.ptFix)];
        if (pt) openPointFixtureModal(pt);
      };
    });
    $('masterPointsTable').querySelectorAll('[data-edit-tol]').forEach(btn=>{
      btn.onclick=()=>{
        const pt = allPts[Number(btn.dataset.editTol)];
        if (pt) window.__editPointTol(pt.id, pt.point_code, pt.upp_tol, pt.low_tol, pt.tol_type);
      };
    });
  }

  // ==================== 9. 梯度色差 ====================
  async function renderColorScalesView() {
    const res = await api('/api/v1/color-scales');
    state.colorScales = res.color_scales;
    $('colorScalesContainer').innerHTML = state.colorScales.map(cs => `
      <div class="card" style="border-left:4px solid ${cs.is_default ? '#0284c7' : '#cbd5e1'}">
        <div style="display:flex;justify-content:space-between;align-items:center;margin-bottom:8px">
          <div><b>${esc(cs.name)}</b> <span class="badge badge-gray">${esc(cs.metric_type)}</span> ${cs.is_default ? '<span class="badge badge-blue">全局生效</span>' : ''}</div>
          ${!cs.is_default ? `<button class="btn btn-sm btn-primary" data-set-cs="${esc(cs.id)}">设为全局生效</button>` : ''}
        </div>
        <div style="display:flex;gap:8px;flex-wrap:wrap">
          ${cs.bands.map((b, i) => `<div style="border:1px solid #cbd5e1;border-radius:6px;padding:7px 9px;min-width:160px;background:#f8fafc">
            <div style="display:flex;align-items:center;gap:6px;margin-bottom:4px">
              <input type="color" value="${esc(b.color)}" data-cs-id="${esc(cs.id)}" data-band-idx="${i}" style="width:24px;height:22px;border:none;cursor:pointer"/>
              <b style="font-size:11.5px">${esc(b.label)}</b>
            </div>
            <div class="mono" style="font-size:11px;color:#475569">[${b.min}, ${b.max === 9999 ? '∞' : b.max}]</div>
          </div>`).join('')}
        </div>
      </div>`).join('');
    $('colorScalesContainer').querySelectorAll('[data-set-cs]').forEach(btn => {
      btn.onclick = () => window.__setGlobalColorScale(btn.dataset.setCs);
    });
    $('colorScalesContainer').querySelectorAll('input[data-cs-id]').forEach(inp => {
      inp.onchange = () => window.__updateBandColor(inp.dataset.csId, Number(inp.dataset.bandIdx), inp.value);
    });
  }

  // ==================== 10. 用户权限与角色功能权限管理模块 (新增！) ====================
  async function renderRbacView() {
    const [rolesRes, usersRes, objRes] = await Promise.all([
      api('/api/v1/rbac/roles'),
      api('/api/v1/rbac/users'),
      api('/api/v1/org-objects/tree')
    ]);
    state.rbacData = { feature_catalog: rolesRes.feature_catalog, roles: rolesRes.roles, users: usersRes.users };
    state.objects = objRes.objects;

    // Tab 1: Users Table
    $('rbacUsersTable').innerHTML = `
      <thead><tr><th>工号</th><th>登录账号</th><th>姓名</th><th>分配角色</th><th>授权测量对象范围</th><th>状态</th><th>操作</th></tr></thead>
      <tbody>
        ${usersRes.users.map(u => {
          const objTags = u.allowed_object_ids.map(oid => {
            const o = state.objects.find(x => x.id === oid);
            return `<span class="badge badge-gray" style="margin:1px">${esc(o ? o.project_code + '·' + o.source_label : oid)}</span>`;
          }).join(' ');
          return `<tr>
            <td class="mono">${esc(u.emp_no)}</td>
            <td class="mono" style="font-weight:700">${esc(u.username)}</td>
            <td>${esc(u.display_name)}</td>
            <td><span class="badge badge-blue">${esc(u.role_name)}</span> <span class="mono" style="font-size:10.5px;color:#64748b">(${esc(u.role_id)})</span></td>
            <td><div style="max-width:340px">${objTags || esc(u.scope_label)}</div></td>
            <td><span class="badge ${u.status === 'ACTIVE' ? 'badge-green' : 'badge-red'}">${u.status === 'ACTIVE' ? '启用' : '停用'}</span></td>
            <td><button class="btn btn-sm btn-primary" data-edit-user="${Number(u.id)}">编辑角色 / 权限</button></td>
          </tr>`;
        }).join('')}
      </tbody>`;
    $('rbacUsersTable').querySelectorAll('[data-edit-user]').forEach(btn => {
      btn.onclick = () => window.__openEditUser(Number(btn.dataset.editUser));
    });

    // Tab 2: Role x Feature Permission Matrix
    const roles = rolesRes.roles;
    const groups = [];
    const seenG = new Set();
    rolesRes.feature_catalog.forEach(p => { if (!seenG.has(p.group)) { seenG.add(p.group); groups.push(p.group); } });

    const headCols = roles.map(r => `
      <th style="text-align:center;min-width:128px">
        <div style="font-weight:700;color:#073b52">${esc(r.name)}</div>
        <div class="mono" style="font-size:10px;color:#64748b">${esc(r.id)} (${r.user_count}人)</div>
        <div style="margin-top:4px;display:flex;gap:3px;justify-content:center">
          <button class="btn btn-sm btn-primary" data-save-role="${esc(r.id)}">保存</button>
          ${!r.is_builtin ? `<button class="btn btn-sm btn-danger" data-del-role="${esc(r.id)}">删</button>` : ''}
        </div>
      </th>`).join('');

    let bodyHtml = '';
    groups.forEach(g => {
      bodyHtml += `<tr class="perm-group-row"><td colspan="${roles.length + 1}">▸ ${esc(g)}</td></tr>`;
      rolesRes.feature_catalog.filter(p => p.group === g).forEach(p => {
        bodyHtml += `<tr>
          <td><b>${esc(p.label)}</b> <span class="mono" style="font-size:10px;color:#64748b">(${esc(p.key)})</span></td>
          ${roles.map(r => `
            <td style="text-align:center">
              <input type="checkbox" class="role-perm-cb" data-role-id="${esc(r.id)}" data-perm-key="${esc(p.key)}" ${r.perms[p.key] ? 'checked' : ''} style="width:16px;height:16px;cursor:pointer"/>
            </td>`).join('')}
        </tr>`;
      });
    });

    $('rbacMatrixTable').innerHTML = `<thead><tr><th style="min-width:240px">功能权限模块 / 细分动作</th>${headCols}</tr></thead><tbody>${bodyHtml}</tbody>`;
    $('rbacMatrixTable').querySelectorAll('[data-save-role]').forEach(btn => {
      btn.onclick = () => window.__saveRolePerms(btn.dataset.saveRole);
    });
    $('rbacMatrixTable').querySelectorAll('[data-del-role]').forEach(btn => {
      btn.onclick = () => window.__deleteRole(btn.dataset.delRole);
    });
  }

  // ==================== 11. 追溯与审计 ====================
  async function renderAuditView() {
    if (!currentUser().perms.viewAudit) {
      $('auditTable').closest('.card').style.display = 'none';
      return;
    }
    const res = await api('/api/v1/audit-logs?limit=100');
    $('auditTable').innerHTML = `<thead><tr><th>审计号</th><th>时间</th><th>操作人</th><th>动作</th><th>实体</th><th>摘要</th><th>变更快照</th></tr></thead><tbody>` +
      res.audit_logs.map(lg => `<tr>
        <td class="mono">${esc(lg.audit_no)}</td><td class="mono">${esc(lg.created_at)}</td><td>${esc(lg.operator)} (${esc(lg.role_name)})</td>
        <td><span class="badge badge-blue">${esc(lg.action)}</span></td><td class="mono">${esc(lg.entity_id)}</td><td>${esc(lg.summary)}</td>
        <td class="mono" style="font-size:10.5px;max-width:240px;word-break:break-all">${esc(JSON.stringify(lg.after || {}))}</td>
      </tr>`).join('') + '</tbody>';
  }

  // ==================== 统一视图切换与整合导航高亮 ====================
  function closeAllDropdowns() {
    document.querySelectorAll('.nav-dropdown').forEach(d => d.classList.remove('open'));
  }

  function updateTopNavHighlight(viewId) {
    const meta = VIEW_META[viewId] || VIEW_META.view_3d;
    $('navBtn3d').classList.toggle('active', meta.group === '3d');
    if ($('btnOpenAiCopilot')) $('btnOpenAiCopilot').style.borderColor = meta.group === 'ai' ? '#00a3ad' : '';
    $('ddAnalysis').querySelector('.nav-dd-trigger').classList.toggle('active', meta.group === 'analysis');
    $('ddManage').querySelector('.nav-dd-trigger').classList.toggle('active', meta.group === 'manage');
    $('lblAnalysis').textContent = meta.group === 'analysis' ? `尺寸分析 · ${meta.label}` : '尺寸分析';
    $('lblManage').textContent = meta.group === 'manage' ? `管理 · ${meta.label}` : '数据与系统管理';
    document.querySelectorAll('.nav-menu-item').forEach(item => item.classList.toggle('active', item.dataset.view === viewId));
  }

  async function switchView(viewId, objectId = state.activeObjectId) {
    if (viewId !== 'view_3d') stopVinPlayback();
    closeAllDropdowns();
    if (viewId!=='view_alerts' && state.andonMode) setAndon(false);
    state.activeView = viewId;
    $('sampleScopePopover').classList.remove('open');
    if(['view_carpet','view_spc','view_sixpack','view_funcdim'].includes(viewId)) followObject(objectId);
    updateTopNavHighlight(viewId);
    document.querySelectorAll('.view-pane').forEach(p => p.classList.toggle('active', p.id === viewId));
    if (viewId === 'view_3d') {
      const sameObject = !!(state.sceneData && state.sceneData.object.id === objectId);
      setTimeout(() => viewport && viewport.resize(), 20);
      await loadObjectInto3D(objectId, false, sameObject);
    }
    else if (viewId === 'view_ai' && aiWorkbench) await aiWorkbench.enter();
    else if (viewId === 'view_benchmark') await benchmark.enter();
    else if (viewId === 'view_cockpit') await cockpit.enter();
    else if (viewId === 'view_carpet') await renderCarpetPlot();
    else if (viewId === 'view_sixpack') await renderSixPack();
    else if (viewId === 'view_spc') await renderBatchSPC();
    else if (viewId === 'view_funcdim') await renderFuncDimView();
    else if (viewId === 'view_attribution' && metrologyAdvanced) await metrologyAdvanced.enterAttribution();
    else if (viewId === 'view_msa' && metrologyAdvanced) await metrologyAdvanced.enterMsa();
    else if (viewId === 'view_governance' && metrologyAdvanced) await metrologyAdvanced.enterGovernance();
    else if (viewId === 'view_upload') await renderUploadView();
    else if (viewId === 'view_rules') await rules.enter(objectId);
    else if (viewId === 'view_alerts') await renderAlertsView();
    else if (viewId === 'view_dictionary') await renderDictionaryView();
    else if (viewId === 'view_master') await renderMasterLedgerView();
    else if (viewId === 'view_colors') await renderColorScalesView();
    else if (viewId === 'view_rbac') await renderRbacView();
    else if (viewId === 'view_audit') await renderAuditView();
    else if (viewId === 'view_settings') renderSystemSettings();
  }

  // ==================== 全局事件桥接 ====================
  window.__removeBuilderPt = ptId => toggleBuilderPoint(ptId);
  window.__jumpSix = (objId, type, id) => openSixPack(objId, type, id);
  window.__jump3DPoint = async (objId, id, type) => {
    if (type === 'fd') return window.__jump3DFd(objId, id);
    await switchView('view_3d', objId);
    if (state.sceneData?.object.id !== objId || state.activeView !== 'view_3d') return;
    if (!state.pinnedCards[id]) pinCalloutCard(id, type || 'point');
    locatePoint(id);
  };
  window.__jump3DFd = async (objId, fdId) => {
    await switchView('view_3d', objId);
    if (state.sceneData?.object.id !== objId || state.activeView !== 'view_3d') return;
    state.activeFuncDimIds.add(fdId);
    if (!state.pinnedCards[fdId]) pinCalloutCard(fdId, 'fd');
    applySceneTo3D(); renderRightFdDrawer();
  };
  window.__selectMasterObj = objId => { state.activeObjectId = objId; renderMasterLedgerView(); };
  window.__updateObjectInterface = async (objId, ifaceCode) => {
    await api(`/api/v1/org-objects/${encodeURIComponent(objId)}`, { method: 'PUT', body: { default_interface_type: ifaceCode } });
    toast(`测量对象默认接口已更新为 ${ifaceCode}（上传页面将自动联动）`, 'ok');
    renderMasterLedgerView();
  };
  window.__openPointFileUpload = (objId, objName) => {
    state.activeObjectId = objId;
    $('modalTitle').textContent = `上传测点清单文件 — ${objName}`;
    $('modalBody').innerHTML = `
      <div style="font-size:12px;color:#475569;margin-bottom:10px">
        支持上传标准测点清单 <code>.csv</code>（列：<code>point_code,feature_desc,area,axis,kpc_level,nom_x,nom_y,nom_z,upp_tol,low_tol</code>），可选法向列 <code>vec_i,vec_j,vec_k</code> 或 <code>I,J,K</code>。三项全空保留原法向，非零向量自动归一化。
      </div>
      <div class="form-group">
        <label>选择本地测点清单文件 (.csv)</label>
        <input type="file" id="ptCsvFileInput" accept=".csv,.txt"/>
      </div>
      <div style="display:flex;gap:8px;margin-top:10px">
        <button class="btn btn-primary" id="btnDoPtCsvUpload" style="flex:1">上传并解析入库</button>
        <button class="btn btn-success" id="btnDoPtSampleImport">导入标准示例测点</button>
      </div>
      <div style="margin-top:10px"><a href="/api/v1/points/template" style="font-size:12px;color:#0284c7;font-weight:600">⬇ 下载标准测点清单模板 (.csv)</a></div>`;
    $('modalDrawer').classList.add('open');
    $('btnDoPtCsvUpload').onclick = async () => {
      const f = $('ptCsvFileInput').files[0];
      if (!f) { toast('请先选择本地 .csv 测点文件，或点击右侧一键导入示例测点', 'err'); return; }
      const text = await f.text();
      const res = await api(`/api/v1/objects/${encodeURIComponent(objId)}/points/import`, { method: 'POST', body: { file_name: f.name, content: text } });
      $('modalDrawer').classList.remove('open');
      toast(`测点清单 ${res.file_name} 导入成功（新增 ${res.inserted} 点，更新 ${res.updated} 点，法向归一化 ${res.normalized || 0} 点）`, 'ok');
      renderMasterLedgerView();
    };
    $('btnDoPtSampleImport').onclick = async () => {
      const tpl = await api('/api/v1/points/template?format=json');
      const res = await api(`/api/v1/objects/${encodeURIComponent(objId)}/points/import`, { method: 'POST', body: { file_name: tpl.file_name, content: tpl.content } });
      $('modalDrawer').classList.remove('open');
      toast(`示例测点清单导入成功（新增 ${res.inserted} 点，更新 ${res.updated} 点，法向归一化 ${res.normalized || 0} 点）`, 'ok');
      renderMasterLedgerView();
    };
  };
  window.__activateModel = async (objId, mdId) => {
    await api(`/api/v1/objects/${encodeURIComponent(objId)}/models/${encodeURIComponent(mdId)}/activate`, { method: 'POST' });
    toast('已切换生效轻量化数模版本', 'ok');
    renderMasterLedgerView();
  };
  window.__editPointTol = (ptId, code, upp, low, type) => {
    $('modalTitle').textContent = `调整公差 — ${code}`;
    $('modalBody').innerHTML = `
      <div class="form-group"><label>公差类型</label><select id="mTolType" class="select"><option value="BILATERAL">双边</option><option value="UNILATERAL_UPPER">单边上限</option><option value="UNILATERAL_LOWER">单边下限</option></select></div>
      <div class="form-group"><label>上公差 Upp_Tol (mm)</label><input id="mUpp" type="number" step="0.05" value="${upp}"/></div>
      <div class="form-group"><label>下公差 Low_Tol (mm)</label><input id="mLow" type="number" step="0.05" value="${low}"/></div>
      <div class="form-group"><label>ECN 工程变更原因 * (RULE-021 必填)</label><input id="mReason" placeholder="如 ECN-2026-102"/></div>
      <button class="btn btn-primary" id="btnSaveTol" style="width:100%">保存至 SQLite 并记录审计</button>`;
    $('modalDrawer').classList.add('open');
    $('mTolType').value = type;
    $('btnSaveTol').onclick = async () => {
      await api(`/api/v1/points/${encodeURIComponent(ptId)}`, {
        method: 'PUT', body: { tol_type: $('mTolType').value, upp_tol: parseFloat($('mUpp').value), low_tol: parseFloat($('mLow').value), change_reason: $('mReason').value }
      });
      $('modalDrawer').classList.remove('open');
      toast(`已更新 ${code} 公差并写入审计日志`, 'ok');
      renderMasterLedgerView();
    };
  };
  window.__rollbackBatch = async batchId => {
    const reason = prompt(`红冲 ${batchId}，请输入撤回原因`)?.trim();
    if (!reason) return;
    await api(`/api/v1/uploads/${encodeURIComponent(batchId)}/rollback`, { method: 'POST', body: { reason } });
    toast(`批次 ${batchId} 已逻辑红冲撤回`, 'ok');
    renderUploadView(); refreshBadges();
  };
  window.__setGlobalColorScale = async csId => {
    const cs = state.colorScales.find(x => x.id === csId);
    if (!cs) return;
    await api(`/api/v1/color-scales/${encodeURIComponent(csId)}`, { method: 'PUT', body: { name: cs.name, metric_type: cs.metric_type, bands: cs.bands, is_default: true } });
    toast('已切换全局默认梯度色差方案', 'ok');
    renderColorScalesView();
  };
  window.__updateBandColor = async (csId, idx, hex) => {
    const cs = state.colorScales.find(x => x.id === csId);
    if (!cs) return;
    const bands = JSON.parse(JSON.stringify(cs.bands)); bands[idx].color = hex;
    await api(`/api/v1/color-scales/${encodeURIComponent(csId)}`, { method: 'PUT', body: { name: cs.name, metric_type: cs.metric_type, bands, is_default: cs.is_default } });
    toast('梯度色差配色已持久化保存', 'ok');
    renderColorScalesView();
  };

  // RBAC User & Role modal actions
  window.__openEditUser = userId => {
    const u = state.rbacData.users.find(x => x.id === userId);
    if (!u) return;
    $('modalTitle').textContent = `编辑用户角色与权限范围 — ${u.username}`;
    $('modalBody').innerHTML = `
      <div class="form-group"><label>姓名</label><input id="euName" value="${esc(u.display_name)}"/></div>
      <div class="form-group"><label>工号</label><input id="euEmp" value="${esc(u.emp_no)}"/></div>
      <div class="form-group"><label>分配角色</label><select id="euRole">${state.rbacData.roles.map(r => `<option value="${esc(r.id)}" ${r.id === u.role_id ? 'selected' : ''}>${esc(r.name)} (${esc(r.id)})</option>`).join('')}</select></div>
      <div class="form-group"><label>账号状态</label><select id="euStatus"><option value="ACTIVE" ${u.status === 'ACTIVE' ? 'selected' : ''}>ACTIVE (启用)</option><option value="DISABLED" ${u.status === 'DISABLED' ? 'selected' : ''}>DISABLED (停用)</option></select></div>
      <div class="form-group"><label>授权访问的测量对象（品牌 / 项目 / 车间或供应商）</label>
        <div style="border:1px solid #cbd5e1;border-radius:5px;padding:8px;max-height:170px;overflow:auto">
          ${state.objects.map(o => `<label style="display:flex;align-items:center;gap:6px;margin:4px 0;font-weight:500"><input type="checkbox" class="eu-obj-cb" value="${esc(o.id)}" ${u.allowed_object_ids.includes(o.id) ? 'checked' : ''} style="width:auto"/> <span>[${esc(o.brand || '默认品牌')} · ${esc(o.project_code)} · ${esc(o.org_unit_name || o.workshop)}] ${esc(o.name)}</span></label>`).join('')}
        </div>
      </div>
      <button class="btn btn-primary" id="btnSaveEditUser" style="width:100%">保存用户配置</button>`;
    $('modalDrawer').classList.add('open');
    $('btnSaveEditUser').onclick = async () => {
      const objs = Array.from(document.querySelectorAll('.eu-obj-cb:checked')).map(c => c.value);
      await api(`/api/v1/rbac/users/${u.id}`, {
        method: 'PUT', body: { display_name: $('euName').value, emp_no: $('euEmp').value, role_id: $('euRole').value, status: $('euStatus').value, allowed_object_ids: objs }
      });
      $('modalDrawer').classList.remove('open');
      toast(`已更新用户 ${u.username} 的角色与数据范围`, 'ok');
      await refreshSession();
      renderRbacView();
    };
  };
  window.__saveRolePerms = async roleId => {
    const perms = {};
    document.querySelectorAll(`.role-perm-cb[data-role-id="${roleId}"]`).forEach(cb => { perms[cb.dataset.permKey] = cb.checked; });
    await api(`/api/v1/rbac/roles/${encodeURIComponent(roleId)}`, { method: 'PUT', body: { perms } });
    toast(`角色 [${roleId}] 的功能权限矩阵已持久化更新并立即生效！`, 'ok');
    await refreshSession();
    renderRbacView();
  };
  window.__deleteRole = async roleId => {
    await api(`/api/v1/rbac/roles/${encodeURIComponent(roleId)}`, { method: 'DELETE' });
    toast(`已删除自定义角色 ${roleId}`, 'ok');
    renderRbacView();
  };

  // ==================== 启动初始化 ====================
  async function init() {
    viewport = new E3D.CADViewport($('cadCanvas'), $('leaderSvg'), $('triadCanvas'), {
      onClickPoint: pt => { closePointCtxMenu(); toggleSelectPoint(pt.id); },
      onDblClickPoint: pt => {
        closePointCtxMenu();
        state.boxSelectedIds.add(pt.id);
        updateGradientActionBar();
        pinCalloutCard(pt.id, 'point');
      },
      onRightClickPoint: (pt, cx, cy) => showPointContextMenu(pt.id, cx, cy),
      onRightClickCanvas: (cx, cy) => showSelectionContextMenu(cx, cy),
      onBoxSelectPoints: (ids, additive) => {
        if (!additive) state.boxSelectedIds.clear();
        ids.forEach(id => state.boxSelectedIds.add(id));
        state.gradientMethod = null;
        viewport.gradientColorMap = null;
        $('legend3d').style.display = 'none';
        updateGradientActionBar();
        renderLeftSidebar();
        if (ids.length) toast(`已框选 ${state.boxSelectedIds.size} 个测点，按右键即可选择梯度色差计算、批量弹卡或对比`, 'ok');
        else toast('框选区域内未命中可见测点', 'info');
      },
      onResize: () => { if(viewport && state.sceneData) renderCalloutCards(true); },
      onAfterRender: onViewportRendered
    });
    viewport.setNavMode(state.settings.navMode);
    viewport.setPointDepthMode(state.settings.pointDepthMode);
    viewport.setPointSize(state.settings.pointSize);
    $('tbDepthMode').textContent = state.settings.pointDepthMode === 'occluded' ? '非穿透' : '穿透';
    $('tbDepthMode').classList.toggle('active', state.settings.pointDepthMode === 'occluded');

    const [objRes, ifaceRes, csRes, dictRes] = await Promise.all([
      api('/api/v1/org-objects/tree'),
      api('/api/v1/measurement-interfaces'),
      api('/api/v1/color-scales'),
      api('/api/v1/dictionary')
    ]);
    state.objects = objRes.objects;
    state.interfaces = ifaceRes.interfaces;
    state.colorScales = csRes.color_scales;
    state.dictionary = dictRes;

    $('logoutBtn').onclick = async () => {
      await api('/api/v1/auth/logout', {method:'POST'});
      location.reload();
    };

    // Grouped Top Navigation Bar dropdowns & clicks
    $('navBtn3d').addEventListener('click', () => switchView('view_3d'));
    $('navBtnAi')?.addEventListener('click', () => switchView('view_ai'));
    document.querySelectorAll('.nav-dd-trigger').forEach(btn => {
      btn.addEventListener('click', e => {
        e.stopPropagation();
        const dd = $(btn.dataset.dd);
        const wasOpen = dd.classList.contains('open');
        closeAllDropdowns();
        if (!wasOpen) dd.classList.add('open');
      });
    });
    bindMonitoring();
    document.querySelectorAll('.nav-menu-item').forEach(item => {
      item.addEventListener('click', () => switchView(item.dataset.view));
    });
    document.addEventListener('click', e => {
      if (!e.target.closest('.nav-dropdown')) closeAllDropdowns();
      if (!e.target.closest('.ctx-menu')) closePointCtxMenu();
      if (!e.target.closest('#sampleScopePopover') && !e.target.closest('#btnSampleScopeTrigger')) {
        const sp = $('sampleScopePopover');
        if (sp) sp.classList.remove('open');
      }
    });

    // Left Unified Sidebar Collapse/Expand controls
    $('btnCollapseLeft').addEventListener('click', () => setLeftSidebar(true));
    $('handleExpandLeft').addEventListener('click', () => setLeftSidebar(false));
    setLeftSidebar(false);

    refreshObjectSelectors();
    if (!state.objects.length) {
      ['view_3d','view_benchmark','view_cockpit','view_carpet','view_spc','view_sixpack','view_funcdim','view_upload'].forEach(id => {
        document.querySelector(`[data-view="${id}"]`).style.display = 'none';
      });
      const hasBrand = dictItemsOf('BRAND', { activeOnly: true }).length > 0;
      if (!hasBrand && currentUser().perms.manageDictionary) await switchView('view_dictionary');
      else if (currentUser().perms.editMasterData) await switchView('view_master');
    }
    if (state.objects.length && location.hash==='#rules' && document.querySelector('[data-view="view_rules"]').style.display!=='none') {
      await switchView('view_rules');
    } else if (state.objects.length && currentUser().perms.viewAnalytics && ['#cockpit','#benchmark'].includes(location.hash)) {
      await switchView(location.hash==='#benchmark'?'view_benchmark':'view_cockpit');
    } else if (state.objects.length && currentUser().perms.view3d) {
      await loadObjectInto3D(state.activeObjectId, false);
    } else {
      $('breadcrumb3d').textContent = state.objects.length
        ? '暂无授权的三维测量对象，请联系管理员'
        : '暂无测量对象，请先在「测量对象主数据管理」中新建对象';
    }
    refreshBadges();

    // Quick Functional Dimension Builder bindings (Docked Left Footer)
    if ($('btnToggleFdBuilder')) {
      $('btnToggleFdBuilder').addEventListener('click', () => setFdBuilderOpen(!state.fdBuilderOpen));
    }
    if ($('btnImport3dSelToFd')) {
      $('btnImport3dSelToFd').addEventListener('click', () => {
        const ids = Array.from(state.boxSelectedIds);
        if (!ids.length) return;
        ids.forEach(id => { if (!state.fdBuilderIds.includes(id)) state.fdBuilderIds.push(id); });
        if (viewport) { viewport.builderPointIds = new Set(state.fdBuilderIds); viewport.render(); }
        renderFdQuickBuilder();
        renderLeftSidebar();
        toast(`已导入 ${ids.length} 个 3D 选中测点至功能尺寸构建器`, 'ok');
      });
    }
    $('btnClearFdBuilder').addEventListener('click', () => {
      state.fdBuilderIds = [];
      delete $('qbName').dataset.userEdited;
      if (viewport) { viewport.builderPointIds = new Set(); viewport.render(); }
      renderFdQuickBuilder();
      renderLeftSidebar();
    });
    $('qbType').addEventListener('change', () => { delete $('qbName').dataset.userEdited; updateQuickBuilderPreview(); });
    $('qbName').addEventListener('input', () => { $('qbName').dataset.userEdited = '1'; });
    $('btnQbCreate').addEventListener('click', async () => {
      const selectedPts = state.fdBuilderIds.map(id => state.sceneData.points.find(p => p.id === id)).filter(Boolean);
      const typeObj = FUNC_DIM_TYPES.find(t => t.code === $('qbType').value) || FUNC_DIM_TYPES[0];
      if (selectedPts.length < typeObj.minPts) {
        toast(`类型【${typeObj.name}】至少需要添加 ${typeObj.minPts} 个测点（当前已选 ${selectedPts.length} 个）`, 'err');
        return;
      }
      const codes = selectedPts.map(p => p.point_code);
      const expr = typeObj.build(codes);
      const fdCode = `FD-${typeObj.code.slice(0, 4)}-${Date.now().toString().slice(-4)}`;
      const fdName = ($('qbName').value || '').trim() || `${selectedPts[0].area} ${typeObj.name.split(' ')[0]}`;
      const res = await api(`/api/v1/functional-dims?${sampleParams(state.activeObjectId)}`, {
        method: 'POST',
        body: {
          object_id: state.activeObjectId, func_code: fdCode, name: fdName,
          calc_type: typeObj.code, kpc_level: 'CC', formula_expr: expr,
          upp_tol: parseFloat($('qbUpp').value), low_tol: parseFloat($('qbLow').value)
        }
      });
      state.fdBuilderIds = [];
      delete $('qbName').dataset.userEdited;
      setFdBuilderOpen(false);
      if (viewport) viewport.builderPointIds = new Set();
      toast(`已创建功能尺寸「${res.name}」并自动重算 ${res.recomputed_count} 台 VIN！`, 'ok');
      await loadObjectInto3D(state.activeObjectId, false);
      state.activeFuncDimIds.add(res.id);
      pinCalloutCard(res.id, 'fd');
      applySceneTo3D();
      renderLeftSidebar();
    });

    // System Settings Save & Live Point Size bindings
    const applyPointSizeLive = val => {
      const n = Math.max(1, Math.min(100, parseInt(val, 10) || 50));
      state.settings.pointSize = n;
      $('setPointSize').value = String(n);
      $('setPointSizeNum').value = String(n);
      updatePointSizePreview(n);
      localStorage.setItem('vdqs_point_size', String(n));
      if (viewport) viewport.setPointSize(n);
    };
    $('setPointSize').addEventListener('input', e => applyPointSizeLive(e.target.value));
    $('setPointSizeNum').addEventListener('change', e => applyPointSizeLive(e.target.value));

    $('compactChoices').addEventListener('change',updateCompactSummary);
    $('resetCompactFields').onclick=()=>renderCompactChoices(window.CardLayout.defaults);
    $('btnSaveGeneralSettings').addEventListener('click', () => {
      const selected=selectedCompactFields();
      if(!selected.length) {
        $('compactChoices').querySelector('input').focus();
        return toast('紧凑卡片至少需要选择一项显示内容','err');
      }
      state.settings.compactFields=selected;
      localStorage.setItem(compactStorageKey(),JSON.stringify(selected));
      state.settings.pointDepthMode = $('setDepthMode').value || 'occluded';
      state.settings.pointSize = Math.max(1, Math.min(100, parseInt($('setPointSize').value, 10) || 50));
      state.settings.maxCards = Math.max(1, Math.min(12, parseInt($('setMaxCards').value, 10) || 8));
      localStorage.setItem('vdqs_depth_mode', state.settings.pointDepthMode);
      localStorage.setItem('vdqs_point_size', String(state.settings.pointSize));
      localStorage.setItem('vdqs_max_cards', String(state.settings.maxCards));
      renderCalloutCards(true);
      if (viewport) {
        viewport.setPointDepthMode(state.settings.pointDepthMode);
        viewport.setPointSize(state.settings.pointSize);
      }
      $('tbDepthMode').textContent = state.settings.pointDepthMode === 'occluded' ? '非穿透' : '穿透';
      $('tbDepthMode').classList.toggle('active', state.settings.pointDepthMode === 'occluded');
      updateWatermark();
      toast('画布显示与防错偏好已保存生效', 'ok');
    });
    // 3D Stage bindings
    $('btnOpenObjPicker').addEventListener('click', openObjectPicker);
    $('breadcrumb3d').style.cursor = 'pointer';
    $('breadcrumb3d').title = '点击打开项目与测量对象选择对话框';
    $('breadcrumb3d').addEventListener('click', openObjectPicker);
    $('sideSearch').addEventListener('input', () => renderLeftSidebar());
    if ($('btnClearSideSearch')) {
      $('btnClearSideSearch').addEventListener('click', () => {
        $('sideSearch').value = '';
        $('sideSearch').focus();
        renderLeftSidebar();
      });
    }
    $('sideSearch').addEventListener('keydown', e => {
      if (e.key !== 'Enter' || e.isComposing || state.sideTab === 'parts') return;
      const target = $('leftTreeBody').querySelector('.locate-point') || $('leftTreeBody').querySelector('.fd-tree-item');
      if (!target) return toast('当前筛选没有匹配的测点或功能尺寸', 'info');
      e.target.blur();
      target.click();
    });
    document.querySelectorAll('.side-tab').forEach(b => b.addEventListener('click', () => {
      state.sideTab = b.dataset.sidetab;
      document.querySelectorAll('.side-tab').forEach(x => x.classList.toggle('active', x === b));
      renderLeftSidebar();
    }));
    document.querySelectorAll('#stageModePills .pill-btn').forEach(b => b.addEventListener('click', () => {
      state.stageMode = b.dataset.stagemode;
      document.querySelectorAll('#stageModePills .pill-btn').forEach(x => x.classList.toggle('active', x === b));
      viewport.planMode = false;
      $('stage3dPane').classList.remove('plan');
      $('stage3dPane').style.display = state.stageMode !== 'report' ? 'block' : 'none';
      $('btnExportView').disabled = $('btnDiagBrief').disabled = state.stageMode === 'report';
      if (state.stageMode === 'report') stopVinPlayback();
      $('stageReportPane').classList.toggle('active', state.stageMode === 'report');
      if (state.stageMode !== 'report') viewport.resize();
      if (state.stageMode === 'report') renderReportSubView();
    }));
    // Collapsible 3D floating toolbar (collapsed state: subtle mobile-style translucent floating icon)
    const ICON_FLOAT_BALL = `<svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><circle cx="12" cy="12" r="3"/><path d="M19.4 15a1.65 1.65 0 0 0 .33 1.82l.06.06a2 2 0 1 1-2.83 2.83l-.06-.06a1.65 1.65 0 0 0-1.82-.33 1.65 1.65 0 0 0-1 1.51V21a2 2 0 0 1-4 0v-.09A1.65 1.65 0 0 0 9 19.4a1.65 1.65 0 0 0-1.82.33l-.06.06a2 2 0 1 1-2.83-2.83l.06-.06a1.65 1.65 0 0 0 .33-1.82 1.65 1.65 0 0 0-1.51-1H3a2 2 0 0 1 0-4h.09A1.65 1.65 0 0 0 4.6 9a1.65 1.65 0 0 0-.33-1.82l-.06-.06a2 2 0 1 1 2.83-2.83l.06.06a1.65 1.65 0 0 0 1.82.33H9a1.65 1.65 0 0 0 1-1.51V3a2 2 0 0 1 4 0v.09a1.65 1.65 0 0 0 1 1.51 1.65 1.65 0 0 0 1.82-.33l.06-.06a2 2 0 1 1 2.83 2.83l-.06.06a1.65 1.65 0 0 0-.33 1.82V9a1.65 1.65 0 0 0 1.51 1H21a2 2 0 0 1 0 4h-.09a1.65 1.65 0 0 0-1.51 1z"/></svg>`;
    const ICON_COLLAPSE = `<svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.2" stroke-linecap="round" stroke-linejoin="round"><polyline points="9 18 15 12 9 6"/></svg>`;
    const setCadToolbarCollapsed = collapsed => {
      const tb = $('cadToolbar');
      const btn = $('btnToggleCadToolbar');
      if (!tb || !btn) return;
      tb.classList.toggle('collapsed', !!collapsed);
      btn.innerHTML = collapsed ? ICON_FLOAT_BALL : ICON_COLLAPSE;
      btn.title = collapsed ? '展开 3D 工具栏' : '收起 3D 工具栏';
      localStorage.setItem('vdqs_tb_collapsed', collapsed ? '1' : '0');
    };
    setCadToolbarCollapsed(localStorage.getItem('vdqs_tb_collapsed') === '1');
    $('btnToggleCadToolbar').addEventListener('click', () => {
      setCadToolbarCollapsed(!$('cadToolbar').classList.contains('collapsed'));
    });

    $('tbTogglePts').addEventListener('click', e => { viewport.showPoints = !viewport.showPoints; e.target.classList.toggle('active', viewport.showPoints); viewport.render(); });
    $('tbDepthMode').addEventListener('click', e => {
      const next = viewport.pointDepthMode === 'occluded' ? 'through' : 'occluded';
      state.settings.pointDepthMode = next;
      localStorage.setItem('vdqs_depth_mode', next);
      viewport.setPointDepthMode(next);
      e.target.textContent = next === 'occluded' ? '非穿透' : '穿透';
      e.target.classList.toggle('active', next === 'occluded');
      toast(next === 'occluded' ? '已切换为【非穿透模式】：车身实体遮挡背面测点' : '已切换为【穿透模式】：透视展示全车正背面测点', 'ok');
    });
    $('tbBoxSelect').addEventListener('click', e => {
      const next = !viewport.boxSelectMode;
      viewport.setBoxSelectMode(next);
      e.target.classList.toggle('active', next);
      update3dStatusBar();
      if (next) toast('框选模式已开启：在 3D 画布拖动鼠标框选测点，完成后按右键进行操作（按住 Shift 可追加）', 'info');
    });
    $('tbXray').addEventListener('click', e => { viewport.xray = !viewport.xray; e.target.classList.toggle('active', viewport.xray); viewport.render(); });
    $('tbWire').addEventListener('click', e => { viewport.wireframe = !viewport.wireframe; e.target.classList.toggle('active', viewport.wireframe); viewport.render(); });
    $('tbSectionAxis').addEventListener('change', e => { viewport.sectionAxis = e.target.value; $('tbSectionSlider').style.display = viewport.sectionAxis === 'none' ? 'none' : 'inline-block'; viewport.render(); });
    $('tbSectionSlider').addEventListener('input', e => { viewport.sectionPos = parseFloat(e.target.value); viewport.render(); });
    $('viewPreset').onchange=e=>{
      if(e.target.value) viewport.setStandardView(e.target.value);
      e.target.value='';
      e.target.blur();
    };
    if ($('navMode')) {
      $('navMode').value = state.settings.navMode;
      $('navMode').onchange = e => {
        state.settings.navMode = e.target.value;
        localStorage.setItem('vdqs_nav_mode', state.settings.navMode);
        viewport.setNavMode(state.settings.navMode);
        e.target.blur();
      };
    }
    $('cardPrev').onclick=()=>{ state.cardPage--; renderCalloutCards(); };
    $('cardNext').onclick=()=>{ state.cardPage++; renderCalloutCards(); };
    $('cardPage').onchange=e=>{ state.cardPage=Number(e.target.value); renderCalloutCards(); e.target.blur(); };
    new MutationObserver(()=>renderCalloutCards(true)).observe($('insightDrawer'),{attributes:true,attributeFilter:['class']});
    $('tbFit').addEventListener('click', () => viewport.fitAll());
    $('tbClearSelection').addEventListener('click', clearSelectedPoints);
    $('tbClearCards').addEventListener('click', () => { state.pinnedCards = {}; state.activeFuncDimIds.clear(); applySceneTo3D(); renderLeftSidebar(); renderRightFdDrawer(); });
    $('btnQuickNewFd').addEventListener('click', () => switchView('view_funcdim'));

    // Carpet / Six-Pack / SPC / FuncDim
    for(const id of ['carpetObjSelect','sixObjSelect','spcObjSelect','fdObjSelect']) {
      $(id).addEventListener('change',()=>followObject($(id).value));
    }
    $('carpetCollapse').onclick=()=>carpetGrid?.collapseAll(true);
    $('carpetExpand').onclick=()=>carpetGrid?.collapseAll(false);
    $('carpetObjSelect').addEventListener('change',()=>{ $('carpetAreaSelect').value='ALL'; renderCarpetPlot(); });
    $('carpetShowVal').addEventListener('change',drawCarpet);
    ['carpetAreaSelect','carpetColorSelect','carpetOnlyOot','carpetOnlyRuns','carpetKpc','carpetIncludeFd'].forEach(id => $(id).addEventListener('change', () => renderCarpetPlot()));
    $('btnCarpetTranspose').addEventListener('click', () => { state.carpetTransposed = !state.carpetTransposed; drawCarpet(); });
    $('sixObjSelect').addEventListener('change', () => { state.sixPackTarget.objId = $('sixObjSelect').value; state.sixPackTarget.id = ''; renderSixPack(); });
    $('sixPointSelect').addEventListener('change', () => { const value = $('sixPointSelect').value, t = value.split(':')[0], i = value.slice(t.length+1); state.sixPackTarget = { objId: $('sixObjSelect').value, type: t, id: i }; renderSixPack(); });
    $('btnSixBack3d').addEventListener('click', async () => {
      const ret = state.sixPackReturn || { view: 'view_3d', objectId: state.activeObjectId, camera: null };
      if (ret.view === 'view_3d' || !ret.view) {
        const targetObj = ret.objectId || state.activeObjectId;
        await switchView('view_3d', targetObj);
        if (ret.camera && viewport && state.sceneData?.object.id === targetObj) {
          viewport.setCameraState(ret.camera);
          syncVectorToolbar();
        }
      } else {
        await switchView(ret.view);
      }
    });
    $('btnSixLocate3d').addEventListener('click', () => window.__jump3DPoint(state.sixPackTarget.objId, state.sixPackTarget.id, state.sixPackTarget.type));
    ['spcObjSelect', 'spcShiftFilter'].forEach(id => $(id).addEventListener('change', () => renderBatchSPC()));
    if ($('spcAreaFilter')) $('spcAreaFilter').addEventListener('change', e => { state.spcFilter.area = e.target.value; renderSpcTableRows(); });
    if ($('spcSearch')) $('spcSearch').addEventListener('input', e => { state.spcFilter.q = e.target.value; renderSpcTableRows(); });
    if ($('masterPtsSearch')) $('masterPtsSearch').addEventListener('input', () => renderMasterPointsRows());
    if ($('masterPtsAreaFilter')) $('masterPtsAreaFilter').addEventListener('change', () => renderMasterPointsRows());
    $('spcTable').addEventListener('click', e => {
      const button = e.target.closest('[data-spc-action]');
      const saved = state.lastSpcData;
      const point = button && saved?.data.items[button.dataset.index];
      if (!point) return;
      if (button.dataset.spcAction === 'six') openSixPack(saved.objId, 'point', point.point_id);
      else window.__jump3DPoint(saved.objId, point.point_id, 'point');
    });
    $('btnSpcPinTop3d').addEventListener('click', async () => {
      const objId = $('spcObjSelect').value;
      await switchView('view_3d', objId);
      (state.lastSpcTop4 || []).forEach((pid, i) => pinCalloutCard(pid, 'point', i));
    });

    $('fdObjSelect').addEventListener('change', () => { invalidateSpatialPreview(); renderFuncDimView(); });
    ['fdCalcType', 'fdPt1', 'fdPt2', 'fdPt3', 'fdPt4'].forEach(id => { if ($(id)) $(id).addEventListener('change', syncFdFormula); });
    $('fdNominal').addEventListener('input',invalidateSpatialPreview);
    $('btnFdPreview').addEventListener('click', async () => {
      const version=++previewVersion;
      try {
        const res = await api(`/api/v1/functional-dims/preview?${sampleParams($('fdObjSelect').value)}`, { method: 'POST', body: { object_id: $('fdObjSelect').value, calc_type:$('fdCalcType').value, nominal:Number($('fdNominal').value), formula_expr: $('fdFormula').value } });
        if (version!==previewVersion) return;
        $('btnFdSave').disabled=false;
        $('fdPreviewResult').textContent=`校验通过 · 最新有效 VIN ${res.sample_vin} · ${res.preview_value} mm ${res.coordinate_system||''}`;
      } catch(e) {
        if (version!==previewVersion) return;
        $('btnFdSave').disabled=$('fdCalcType').value.startsWith('XYZ_');
        $('fdPreviewResult').textContent=e.message;
      }
    });
    $('btnFdSave').addEventListener('click', async () => {
      const res = await api(`/api/v1/functional-dims?${sampleParams($('fdObjSelect').value)}`, {
        method: 'POST', body: { object_id: $('fdObjSelect').value, func_code: $('fdCode').value, name: $('fdName').value, calc_type: $('fdCalcType').value, kpc_level: $('fdKpc').value, nominal:Number($('fdNominal').value), formula_expr: $('fdFormula').value, upp_tol: parseFloat($('fdUppTol').value), low_tol: parseFloat($('fdLowTol').value) }
      });
      toast(`已保存「${res.name}」，自动重算 ${res.recomputed_count} 台历史 VIN！`, 'ok');
      renderFuncDimView();
    });

    // Upload & 6 CMM Interfaces
    $('uploadObjSelect').addEventListener('change', syncUploadInterfaceFromObject);
    $('uploadIfaceSelect').addEventListener('change', e => { state.selectedInterface = e.target.value; renderInterfaceCards(); });
    $('btnDownloadSample').addEventListener('click', () => {
      const code = state.selectedInterface === 'AUTO' ? 'QDAS_DFQ' : state.selectedInterface;
      window.location.href = `/api/v1/measurement-interfaces/${encodeURIComponent(code)}/sample`;
    });
    $('btnUploadSampleDirect').addEventListener('click', async () => {
      const objId = $('uploadObjSelect').value;
      if (!objId) return toast('请先选择测量对象', 'err');
      const code = state.selectedInterface === 'AUTO' ? 'QDAS_DFQ' : state.selectedInterface;
      const sample = await api(`/api/v1/measurement-interfaces/${encodeURIComponent(code)}/sample?format=json`);
      const res = await api('/api/v1/uploads/measurements', { method: 'POST', body: { object_id: objId, interface_type: state.selectedInterface, file_name: sample.file_name, content: sample.content } });
      toast(`接口 [${res.interface_type}] 解析完成：批次 ${res.batch_id} -> ${res.status}（${res.record_count} 条记录）`, 'ok');
      renderUploadView(); refreshBadges();
    });
    const dz = $('uploadDropzone');
    dz.addEventListener('click', () => $('realFileInput').click());
    dz.addEventListener('dragover', e => { e.preventDefault(); dz.classList.add('dragover'); });
    dz.addEventListener('dragleave', () => dz.classList.remove('dragover'));
    dz.addEventListener('drop', e => { e.preventDefault(); dz.classList.remove('dragover'); if (e.dataTransfer.files.length) uploadRealFile(e.dataTransfer.files[0]); });
    $('realFileInput').addEventListener('change', e => { if (e.target.files.length) uploadRealFile(e.target.files[0]); e.target.value = ''; });
    async function uploadRealFile(file) {
      const objId = $('uploadObjSelect').value;
      if (!objId) return toast('请先选择测量对象', 'err');
      const text = await file.text();
      const res = await api('/api/v1/uploads/measurements', { method: 'POST', body: { object_id: objId, interface_type: $('uploadIfaceSelect').value, file_name: file.name, content: text } });
      toast(`文件 ${file.name} 通过 [${res.interface_type}] 解析完成 -> ${res.status}`, 'ok');
      renderUploadView(); refreshBadges();
    }
    $('btnRejectBatch').onclick = async () => {
      const id = state.qBatchId;
      const reason = prompt(`整批驳回 ${id}，请输入原因`)?.trim();
      if (!reason) return;
      await api(`/api/v1/uploads/${encodeURIComponent(id)}/reject`, {method:'POST', body:{reason}});
      toast('批次已驳回', 'ok');
      renderUploadView(); refreshBadges();
    };
    $('btnCommitQuarantine').addEventListener('click', async () => {
      const decisions = Array.from(document.querySelectorAll('.q-res-sel')).map(el => ({
        id: el.dataset.qid, resolution: el.value,
        target_point_id: el.value === 'map_alias' ? el.closest('tr').querySelector('.q-target').value : undefined
      }));
      const res = await api(`/api/v1/uploads/${encodeURIComponent(state.qBatchId)}/resolve`, { method: 'POST', body: { decisions } });
      toast(`隔离批次 ${res.batch_id} 已核准入库`, 'ok');
      renderUploadView(); refreshBadges();
    });

    // Master Data Management (Brand -> Project -> Workshop/Supplier -> Measurement Object) bindings
    if ($('ledgerBrandFilter')) $('ledgerBrandFilter').addEventListener('change', () => {
      $('ledgerProjectFilter').value = 'ALL';
      $('ledgerOrgUnitFilter').value = 'ALL';
      renderMasterLedgerView();
    });
    $('ledgerProjectFilter').addEventListener('change', () => {
      if ($('ledgerOrgUnitFilter')) $('ledgerOrgUnitFilter').value = 'ALL';
      renderMasterLedgerView();
    });
    if ($('ledgerOrgTypeFilter')) $('ledgerOrgTypeFilter').addEventListener('change', () => {
      if ($('ledgerOrgUnitFilter')) $('ledgerOrgUnitFilter').value = 'ALL';
      renderMasterLedgerView();
    });
    if ($('ledgerOrgUnitFilter')) $('ledgerOrgUnitFilter').addEventListener('change', () => renderMasterLedgerView());
    $('ledgerSearch').addEventListener('input', () => renderMasterLedgerView());
    if ($('btnResetLedgerFilter')) $('btnResetLedgerFilter').addEventListener('click', () => {
      $('ledgerBrandFilter').value = 'ALL';
      $('ledgerProjectFilter').value = 'ALL';
      $('ledgerOrgTypeFilter').value = 'ALL';
      $('ledgerOrgUnitFilter').value = 'ALL';
      $('ledgerSearch').value = '';
      renderMasterLedgerView();
    });
    $('btnUploadPointsCsv').addEventListener('click', () => {
      const cur = state.objects.find(o => o.id === state.activeObjectId);
      if (cur) window.__openPointFileUpload(cur.id, cur.name);
    });
    // Quality Ontology & Data Dictionary bindings
    document.querySelectorAll('#ontoSubTabs .onto-tab').forEach(btn => {
      btn.addEventListener('click', () => {
        state.dictSubTab = btn.dataset.otab;
        renderDictionaryView();
      });
    });
    if ($('btnNewDictItem')) $('btnNewDictItem').addEventListener('click', () => openDictItemModal(null));
    if ($('btnNewOntoLink')) $('btnNewOntoLink').addEventListener('click', () => openNewOntoLinkModal());
    if ($('btnBootstrapQualityKb')) $('btnBootstrapQualityKb').addEventListener('click', async e => {
      const btn = e.currentTarget;
      btn.disabled = true;
      try {
        const res = await api('/api/v1/ontology/bootstrap-standards', { method: 'POST', body: {} });
        toast(`行业标准质量知识模板导入完成：新增 ${res.items_added} 项词条、${res.links_added} 条因果关系`, 'ok');
        await renderDictionaryView();
      } finally { btn.disabled = false; }
    });
    if ($('btnGoMasterFromDict')) $('btnGoMasterFromDict').addEventListener('click', () => switchView('view_master'));
    if ($('btnGoDictFromMaster')) $('btnGoDictFromMaster').addEventListener('click', () => openDictionaryAt('BRAND', 'items'));
    if ($('dictParentFilter')) $('dictParentFilter').addEventListener('change', () => renderDictionaryView());
    if ($('dictStatusFilter')) $('dictStatusFilter').addEventListener('change', () => renderDictionaryView());
    if ($('dictSearchInput')) $('dictSearchInput').addEventListener('input', () => renderDictionaryView());
    if ($('ontoRelFilter')) $('ontoRelFilter').addEventListener('change', () => renderDictionaryView());
    if ($('ontoLinkSearch')) $('ontoLinkSearch').addEventListener('input', () => renderDictionaryView());
    if ($('ontoGraphDomain')) $('ontoGraphDomain').addEventListener('change', () => renderDictionaryView());

    // Strict Dictionary-Governed Measurement Object Form (6 cascading dropdowns; zero free-text drift)
    function findDictCodeByLabelOrCode(dictType, codeVal, labelVal) {
      const items = state.dictionary?.items || [];
      const found = items.find(it => it.dict_type === dictType && (
        (codeVal && it.code === codeVal) || (labelVal && it.label === labelVal)
      ));
      return found ? found.code : '';
    }

    function hierarchyFormHtml(obj, isCreate = false) {
      const utype = obj.org_unit_type || 'WORKSHOP';
      return `
        <div id="loDictGuard" class="dict-guard-banner" style="display:none"></div>
        <div style="font-size:11.5px;color:#475569;margin:0 0 10px;background:#f4f8fb;border:1px solid #dbe7f0;border-radius:6px;padding:7px 10px">
          品牌、项目车型、工厂、车间、供应商、产线均严格来源于「数据字典管理」。如需新选项，请先在数据字典中维护。
        </div>
        <div class="form-group">
          <label for="loBrand">① 所属品牌 *</label>
          <select id="loBrand"></select>
        </div>
        <div class="form-group">
          <label for="loProject">② 所属项目 / 车型 *</label>
          <select id="loProject"></select>
        </div>
        <div id="loProjectPreview" class="dict-preview-box" style="display:none"></div>
        <div class="form-group">
          <label for="loPlant">所属工厂 *</label>
          <select id="loPlant"></select>
        </div>
        <div style="display:grid;grid-template-columns:130px 1fr;gap:8px">
          <div class="form-group"><label for="loOrgType">③ 归属类型 *</label>
            <select id="loOrgType">
              <option value="WORKSHOP" ${utype !== 'SUPPLIER' ? 'selected' : ''}>厂内车间</option>
              <option value="SUPPLIER" ${utype === 'SUPPLIER' ? 'selected' : ''}>场外供应商</option>
            </select>
          </div>
          <div class="form-group"><label for="loOrgUnit" id="lblOrgUnit">${utype === 'SUPPLIER' ? '③ 外部供应商 *' : '③ 厂内车间 *'}</label>
            <select id="loOrgUnit"></select>
          </div>
        </div>
        <div id="loLineRow" class="form-group" style="${utype === 'SUPPLIER' ? 'display:none' : ''}">
          <label for="loLine">产线编码（选填，来源于产线字典）</label>
          <select id="loLine"></select>
        </div>
        <div id="loSupplierPreview" class="dict-preview-box" style="${utype === 'SUPPLIER' ? '' : 'display:none'}"></div>
        <div class="form-group"><label for="loName">④ 测量对象名称 *</label><input id="loName" maxlength="120" value="${esc(obj.name || '')}" placeholder="如 BIW 白车身 CMM / 四门两盖总成"/></div>
        ${isCreate ? `
        <div style="display:grid;grid-template-columns:1fr 1fr;gap:8px">
          <div class="form-group"><label for="loSrc">测量来源</label><select id="loSrc"><option value="CMM">CMM 三坐标</option><option value="VISION">Vision 在线视觉</option><option value="FVS">FVS 外观间隙面差</option><option value="COMPONENT">Component 外协件</option></select></div>
          <div class="form-group"><label for="loIface">默认三坐标测量接口 *</label>
            <select id="loIface">${state.interfaces.map(p => `<option value="${esc(p.code)}">${esc(p.code)} — ${esc(p.name)}</option>`).join('')}</select>
          </div>
        </div>
        <p style="font-size:11.5px;color:#64748b;margin:0 0 10px">新建后默认未绑定 3D 数模，创建完成可在页面右侧「轻量化 3D 数模版本」中上传 .3dxml / .glb / .stl / .obj 模型。</p>` : ''}`;
    }

    function bindHierarchyFormSync(existingObj = null, submitBtnId = 'btnSaveLedgerObj') {
      const brandSel = $('loBrand');
      const projSel = $('loProject');
      const plantSel = $('loPlant');
      const typeSel = $('loOrgType');
      const unitSel = $('loOrgUnit');
      const lineSel = $('loLine');
      if (!brandSel || !projSel || !plantSel || !typeSel || !unitSel) return;

      const initBrandCode = existingObj ? findDictCodeByLabelOrCode('BRAND', '', existingObj.brand) : '';
      const initProjCode = existingObj ? findDictCodeByLabelOrCode('PROJECT', existingObj.project_code, existingObj.project_name) : '';
      const initPlantCode = existingObj ? findDictCodeByLabelOrCode('PLANT', '', existingObj.plant) : '';
      const initUnitCode = existingObj
        ? (existingObj.org_unit_type === 'SUPPLIER'
            ? findDictCodeByLabelOrCode('SUPPLIER', existingObj.supplier_code, existingObj.org_unit_name)
            : findDictCodeByLabelOrCode('WORKSHOP', '', existingObj.org_unit_name || existingObj.workshop))
        : '';
      const initLineCode = existingObj ? findDictCodeByLabelOrCode('PRODUCTION_LINE', existingObj.production_line, existingObj.production_line) : '';

      const renderOptions = (sel, items, { emptyText = '', selectedCode = '', format = it => `${it.label} (${it.code})` } = {}) => {
        const opts = [];
        if (emptyText) opts.push(`<option value="">${esc(emptyText)}</option>`);
        items.forEach(it => {
          const tag = it.status !== 'ACTIVE' ? ' [已停用 · 历史保留]' : '';
          opts.push(`<option value="${esc(it.code)}">${esc(format(it))}${tag}</option>`);
        });
        sel.innerHTML = opts.length ? opts.join('') : '<option value="">（数据字典中暂无启用项）</option>';
        if (selectedCode && items.some(it => it.code === selectedCode)) sel.value = selectedCode;
        else if (!emptyText && items.length) sel.value = items[0].code;
        else sel.value = '';
      };

      const updateGuardsAndPreviews = () => {
        const isSup = typeSel.value === 'SUPPLIER';
        const projItem = (state.dictionary.items || []).find(it => it.dict_type === 'PROJECT' && it.code === projSel.value);
        if ($('loProjectPreview')) {
          if (projItem) {
            $('loProjectPreview').style.display = 'flex';
            $('loProjectPreview').innerHTML = `<span>项目编码：<b class="mono">${esc(projItem.code)}</b></span><span>车型标识：<b class="mono">${esc(projItem.extra?.vehicle || projItem.label)}</b></span>`;
          } else {
            $('loProjectPreview').style.display = 'none';
          }
        }
        const supItem = isSup ? (state.dictionary.items || []).find(it => it.dict_type === 'SUPPLIER' && it.code === unitSel.value) : null;
        if ($('loSupplierPreview')) {
          if (isSup && supItem) {
            $('loSupplierPreview').style.display = 'flex';
            $('loSupplierPreview').innerHTML = `<span>供应商编码：<b class="mono">${esc(supItem.code)}</b></span><span>全称：<b>${esc(supItem.label)}</b></span>`;
          } else {
            $('loSupplierPreview').style.display = 'none';
          }
        }

        const missing = [];
        if (!brandSel.value) missing.push({ type: 'BRAND', label: '品牌' });
        else if (!projSel.value) missing.push({ type: 'PROJECT', label: '该项目归属品牌的项目/车型' });
        if (!plantSel.value) missing.push({ type: 'PLANT', label: '工厂' });
        if (!unitSel.value) missing.push({ type: isSup ? 'SUPPLIER' : 'WORKSHOP', label: isSup ? '外部供应商' : '厂内车间' });

        const guard = $('loDictGuard');
        const submitBtn = $(submitBtnId);
        if (missing.length) {
          guard.style.display = '';
          guard.innerHTML = `<b>请先在「数据字典管理」中维护基础数据：</b>缺少已启用的 ${missing.map(m => `<b>${esc(m.label)}</b>`).join('、')}。
            <div class="dict-guard-actions">${missing.map(m => `<button type="button" class="btn btn-sm btn-primary" data-go-dict="${esc(m.type)}">去维护${esc(m.label)} →</button>`).join('')}</div>`;
          guard.querySelectorAll('[data-go-dict]').forEach(b => { b.onclick = () => openDictionaryAt(b.dataset.goDict); });
          if (submitBtn) submitBtn.disabled = true;
        } else {
          guard.style.display = 'none';
          if (submitBtn) submitBtn.disabled = false;
        }
      };

      const syncProjects = (preferCode = '') => {
        const projs = brandSel.value
          ? dictItemsOf('PROJECT', { activeOnly: true, parentCode: brandSel.value, includeCode: initProjCode })
          : [];
        renderOptions(projSel, projs, {
          selectedCode: preferCode,
          format: it => `${it.code} — ${it.label}${it.extra?.vehicle ? ` (${it.extra.vehicle})` : ''}`
        });
        updateGuardsAndPreviews();
      };

      const syncLines = (preferCode = '') => {
        const isSup = typeSel.value === 'SUPPLIER';
        if ($('loLineRow')) $('loLineRow').style.display = isSup ? 'none' : '';
        if (isSup || !lineSel) {
          updateGuardsAndPreviews();
          return;
        }
        const lines = unitSel.value
          ? dictItemsOf('PRODUCTION_LINE', { activeOnly: true, parentCode: unitSel.value, includeCode: initLineCode })
          : [];
        renderOptions(lineSel, lines, {
          emptyText: '不指定产线（选填）',
          selectedCode: preferCode,
          format: it => it.label === it.code ? it.code : `${it.code} — ${it.label}`
        });
        updateGuardsAndPreviews();
      };

      const syncOrgUnits = (preferCode = '') => {
        const isSup = typeSel.value === 'SUPPLIER';
        if ($('lblOrgUnit')) $('lblOrgUnit').textContent = isSup ? '③ 外部供应商 *' : '③ 厂内车间 *';
        const units = isSup
          ? dictItemsOf('SUPPLIER', { activeOnly: true, includeCode: initUnitCode })
          : dictItemsOf('WORKSHOP', { activeOnly: true, parentCode: plantSel.value || '', includeCode: initUnitCode });
        renderOptions(unitSel, units, {
          selectedCode: preferCode,
          format: it => `${it.label} (${it.code})`
        });
        if ($('loSrc') && isSup) $('loSrc').value = 'COMPONENT';
        syncLines(initLineCode);
      };

      // Populate top-level Brand & Plant
      renderOptions(brandSel, dictItemsOf('BRAND', { activeOnly: true, includeCode: initBrandCode }), { selectedCode: initBrandCode });
      renderOptions(plantSel, dictItemsOf('PLANT', { activeOnly: true, includeCode: initPlantCode }), { selectedCode: initPlantCode });
      syncProjects(initProjCode);
      syncOrgUnits(initUnitCode);

      brandSel.onchange = () => syncProjects('');
      projSel.onchange = () => updateGuardsAndPreviews();
      plantSel.onchange = () => syncOrgUnits(unitSel.value);
      typeSel.onchange = () => syncOrgUnits('');
      unitSel.onchange = () => syncLines('');
    }

    function readHierarchyForm() {
      const orgType = $('loOrgType').value;
      const items = state.dictionary.items || [];
      const brandItem = items.find(it => it.dict_type === 'BRAND' && it.code === $('loBrand').value);
      const projItem = items.find(it => it.dict_type === 'PROJECT' && it.code === $('loProject').value);
      const plantItem = items.find(it => it.dict_type === 'PLANT' && it.code === $('loPlant').value);
      const unitType = orgType === 'SUPPLIER' ? 'SUPPLIER' : 'WORKSHOP';
      const unitItem = items.find(it => it.dict_type === unitType && it.code === $('loOrgUnit').value);
      const lineCode = orgType === 'SUPPLIER' ? '' : ($('loLine')?.value || '');
      return {
        brand_code: brandItem?.code || '',
        brand: brandItem?.label || '',
        project_code: projItem?.code || '',
        project_name: projItem?.label || '',
        vehicle: projItem?.extra?.vehicle || projItem?.label || '',
        plant_code: plantItem?.code || '',
        plant: plantItem?.label || '',
        org_unit_type: orgType,
        org_unit_code: unitItem?.code || '',
        org_unit_name: unitItem?.label || '',
        workshop: unitItem?.label || '',
        supplier_code: orgType === 'SUPPLIER' ? (unitItem?.code || '') : '',
        production_line_code: lineCode,
        production_line: lineCode,
        name: $('loName').value.trim()
      };
    }

    $('masterLedgerTable').addEventListener('click', async e => {
      const btn = e.target.closest('[data-bm-edit]');
      if (!btn) return;
      const obj = state.objects.find(o => o.id === btn.dataset.bmEdit);
      if (!obj) return;
      await refreshDictionary();
      $('modalTitle').textContent = '编辑测量对象主数据 · ' + obj.name;
      $('modalBody').innerHTML = hierarchyFormHtml(obj, false) + `<p style="font-size:11.5px;color:#64748b">修改品牌、项目、车间/供应商或产线归属后，驾驶舱与多维度对标将按新归属汇总历史实测。</p>
        <button class="btn btn-primary" id="saveBenchmarkFields" style="width:100%">保存主数据配置</button>`;
      bindHierarchyFormSync(obj, 'saveBenchmarkFields');
      $('modalDrawer').classList.add('open');
      $('saveBenchmarkFields').onclick = async event => {
        const body = readHierarchyForm();
        if (!body.brand_code || !body.project_code || !body.org_unit_code || !body.name || !body.plant_code) {
          return toast('请先选择有效的字典项并填写测量对象名称', 'err');
        }
        const button = event.currentTarget;
        button.disabled = true;
        try {
          await api('/api/v1/org-objects/' + encodeURIComponent(obj.id), { method: 'PUT', body });
          $('modalDrawer').classList.remove('open');
          await renderMasterLedgerView();
          toast('已更新测量对象主数据', 'ok');
        } catch { button.disabled = false; }
      };
    }, true);
    $('btnNewLedgerObject').addEventListener('click', async () => {
      await refreshDictionary();
      $('modalTitle').textContent = '新建测量对象主数据';
      $('modalBody').innerHTML = hierarchyFormHtml({ org_unit_type: 'WORKSHOP' }, true) +
        `<button class="btn btn-primary" id="btnSaveLedgerObj" style="width:100%">创建测量对象</button>`;
      bindHierarchyFormSync(null, 'btnSaveLedgerObj');
      $('modalDrawer').classList.add('open');
      $('btnSaveLedgerObj').onclick = async event => {
        const form = readHierarchyForm();
        if (!form.brand_code || !form.project_code || !form.org_unit_code || !form.name || !form.plant_code) {
          return toast('请先从数据字典选择品牌、项目、工厂、车间/供应商并填写测量对象名称', 'err');
        }
        const button = event.currentTarget;
        button.disabled = true;
        try {
          const res = await api('/api/v1/org-objects', {
            method: 'POST',
            body: {
              ...form,
              source_type: $('loSrc').value,
              source_label: form.org_unit_type === 'SUPPLIER' ? form.org_unit_name : $('loSrc').value,
              default_interface_type: $('loIface').value,
              mesh_type: 'none'
            }
          });
          $('modalDrawer').classList.remove('open');
          state.activeObjectId = res.id;
          toast(`已新建测量对象 [${res.brand} / ${res.project_code} / ${res.org_unit_name}] ${res.name}`, 'ok');
          await refreshSession();
          renderMasterLedgerView();
        } catch { button.disabled = false; }
      };
    });
    $('btnUploadModel').addEventListener('click', () => {
      $('modalTitle').textContent = '上传轻量化 3D 数模';
      $('modalBody').innerHTML = `
        <div class="form-group"><label>版本号 *</label><input id="umVer" value="v${Math.floor(Math.random() * 9) + 3}.0"/></div>
        <div class="form-group"><label>轻量化数模文件 (.3dxml / .glb / .stl / .obj) *</label><input id="umFile" type="file" accept=".3dxml,.glb,.stl,.obj"/></div>
        <div class="form-group"><label>网格长度单位（选文件后自动匹配）</label>
          <select id="umUnit">
            <option value="1">毫米 mm（CATIA 3DXML / STL / OBJ 整车坐标系默认）</option>
            <option value="1000">米 m（标准 GLB 2.0 默认）</option>
          </select>
        </div>
        <div style="font-size:11.5px;color:#475569;background:#f4f8fb;border:1px solid #dfe7ef;border-radius:6px;padding:9px 11px;margin-bottom:12px;line-height:1.6">
          <b>格式与整车坐标系说明：</b><br/>
          • <b>CATIA .3dxml</b>：原生解析 XML Tessellation 网格，逐级累乘 <code>RelativeMatrix</code> 还原整车绝对坐标系（mm）与装配零件树；若导出为 CGR 二进制模式，请在 CATIA 中切为 XML 网格。<br/>
          • <b>.glb / .stl / .obj</b>：限 ${state.glb ? state.glb.bytes/1048576 : 200} MiB、${(state.glb?.faces || 500000).toLocaleString()} 个三角面。解析成功自动激活，失败保留原版本。
        </div>
        <button class="btn btn-primary" id="btnDoUpModel" style="width:100%">解析并激活版本</button>`;
      $('modalDrawer').classList.add('open');
      $('umFile').onchange = () => {
        const f = $('umFile').files[0];
        if (!f) return;
        $('umUnit').value = /\.glb$/i.test(f.name) ? '1000' : '1';
      };
      const target = state.activeObjectId;
      $('btnDoUpModel').onclick = async e => {
        const button = e.currentTarget;
        const version = $('umVer').value.trim(), file = $('umFile').files[0];
        const scale = Number($('umUnit').value);
        if (!version || !file || !/\.(3dxml|glb|stl|obj)$/i.test(file.name) || !file.size || file.size>(state.glb?.bytes || 200*1024*1024)) {
          toast('请填写版本号并选择符合大小限制的 .3dxml / .glb / .stl / .obj 文件','err'); return;
        }
        button.disabled = true;
        button.textContent = '正在解析数模...';
        try {
          const root=`/api/v1/objects/${encodeURIComponent(target)}/models`;
          let res;
          if (state.glb) {
            const isGlb = /\.glb$/i.test(file.name);
            const url = isGlb ? (root + '/glb') : (root + '/upload');
            const ctype = isGlb ? 'model/gltf-binary' : 'application/octet-stream';
            res = await api(url, {
              method: 'POST', body: file, headers: {
                'Content-Type': ctype, 'X-Model-Version': encodeURIComponent(version),
                'X-File-Name': encodeURIComponent(file.name), 'X-Unit-Scale': String(scale)
              }
            });
          } else {
            const content=await new Promise((resolve,reject)=>{
              const reader=new FileReader();
              reader.onload=()=>resolve(reader.result.split(',')[1]);
              reader.onerror=()=>reject(new Error('无法读取文件'));
              reader.readAsDataURL(file);
            });
            res=await api(root,{method:'POST',body:{version,file_name:file.name,content_base64:content,unit_scale:scale}});
          }
          $('modalDrawer').classList.remove('open');
          toast(res.convert_message,res.is_active?'ok':'err');
          await renderMasterLedgerView();
        } catch (err) { toast(err.message,'err'); }
        finally { button.disabled=false; button.textContent='解析并激活版本'; }
      };
    });
    $('btnNewPoint').addEventListener('click', () => {
      const stdAreas = dictItemsOf('BODY_AREA', { activeOnly: true });
      const areaFieldHtml = stdAreas.length
        ? `<select id="npArea">${stdAreas.map(a => `<option value="${esc(a.label)}">${esc(a.label)} (${esc(a.code)})</option>`).join('')}</select>`
        : `<input id="npArea" value="Roof"/>`;
      $('modalTitle').textContent = '单条新增测点';
      $('modalBody').innerHTML = `
        <div class="form-group"><label>测点编码 *</label><input id="npCode" placeholder="8000D02-10200_Z"/></div>
        <div class="form-group"><label>特征描述</label><input id="npDesc" placeholder="REAR ROOF BOW Z"/></div>
        <div class="form-group"><label>车身/功能区域${stdAreas.length ? '（质量本体标准区域）' : ''}</label>${areaFieldHtml}</div>
        <div class="form-group"><label for="npAxis">轴向</label><select id="npAxis"><option>Z</option><option>X</option><option>Y</option><option>T</option><option>Gap</option><option>Flush</option></select></div>
        ${window.Engineering.fields('nom','XYZ',[3000,0,1200],'名义 (mm)',true)}
        ${window.Engineering.fields('eng','IJK',[],'法向 (选填)')}
        <div style="display:grid;grid-template-columns:1fr 1fr;gap:8px">
          <div class="form-group"><label>下公差</label><input id="npLow" type="number" step="0.1" value="-0.8"/></div>
          <div class="form-group"><label>上公差</label><input id="npUpp" type="number" step="0.1" value="0.8"/></div>
        </div>
        <button class="btn btn-primary" id="btnSaveNp" style="width:100%">创建测点</button>`;
      $('modalDrawer').classList.add('open');
      $('btnSaveNp').onclick = async () => {
        let body;
        try {
          const [nom_x,nom_y,nom_z]=engineering.read('nom','XYZ');
          body=Object.assign(engineering.normalPayload(),{nom_x,nom_y,nom_z,axis:$('npAxis').value,
            point_code:$('npCode').value,feature_desc:$('npDesc').value,area:$('npArea').value,
            upp_tol:$('npUpp').valueAsNumber,low_tol:$('npLow').valueAsNumber});
          if(![body.upp_tol,body.low_tol].every(Number.isFinite)) throw Error('请填写上下公差');
        } catch(e) { return toast(e.message,'err'); }
        const saved=await api(`/api/v1/objects/${encodeURIComponent(state.activeObjectId)}/points`,{method:'POST',body});
        $('modalDrawer').classList.remove('open');
        toast(saved.normalized?'测点创建成功，法向已归一化':'测点创建成功','ok');
        renderMasterLedgerView();
      };
    });

    // RBAC Users & Roles module bindings
    document.querySelectorAll('.rbac-subtab').forEach(btn => btn.addEventListener('click', () => {
      state.rbacTab = btn.dataset.rbactab;
      document.querySelectorAll('.rbac-subtab').forEach(x => x.classList.toggle('btn-primary', x === btn));
      $('rbacUsersPane').style.display = state.rbacTab === 'users' ? 'block' : 'none';
      $('rbacRolesPane').style.display = state.rbacTab === 'roles' ? 'block' : 'none';
    }));

    $('btnOpenNewUser').addEventListener('click', () => {
      $('modalTitle').textContent = '新增系统用户并分配角色';
      $('modalBody').innerHTML = `
        <div style="display:grid;grid-template-columns:1fr 1fr;gap:8px">
          <div class="form-group"><label>登录账号 *</label><input id="nuUser" placeholder="如 analyst.demo"/></div>
          <div class="form-group"><label>员工工号 *</label><input id="nuEmp" placeholder="如 3088"/></div>
        </div>
        <div style="display:grid;grid-template-columns:1fr 1fr;gap:8px">
          <div class="form-group"><label>姓名显示 *</label><input id="nuName" placeholder="如 尺寸分析员 (DQE)"/></div>
          <div class="form-group"><label>初始密码</label><input id="nuPass" type="password" autocomplete="new-password" minlength="12" placeholder="至少 12 位"/></div>
        </div>
        <div class="form-group"><label>分配角色 *</label>
          <select id="nuRole">${state.rbacData.roles.map(r => `<option value="${r.id}">${r.name} (${r.id})</option>`).join('')}</select>
        </div>
        <div class="form-group"><label>授权访问的测量对象（品牌 / 项目 / 车间或供应商）</label>
          <div style="border:1px solid #cbd5e1;border-radius:5px;padding:8px;max-height:160px;overflow:auto">
            ${state.objects.map(o => `<label style="display:flex;align-items:center;gap:6px;margin:4px 0;font-weight:500"><input type="checkbox" class="nu-obj-cb" value="${o.id}" style="width:auto"/> <span>[${esc(o.brand || '默认品牌')} · ${esc(o.project_code)} · ${esc(o.org_unit_name || o.workshop)}] ${esc(o.name)}</span></label>`).join('')}
          </div>
        </div>
        <button class="btn btn-primary" id="btnSaveNewUser" style="width:100%">创建用户</button>`;
      $('modalDrawer').classList.add('open');
      $('btnSaveNewUser').onclick = async () => {
        const objs = Array.from(document.querySelectorAll('.nu-obj-cb:checked')).map(c => c.value);
        const created = await api('/api/v1/rbac/users', {
          method: 'POST', body: { username: $('nuUser').value, emp_no: $('nuEmp').value, display_name: $('nuName').value, password: $('nuPass').value, role_id: $('nuRole').value, allowed_object_ids: objs }
        });
        $('modalDrawer').classList.remove('open');
        toast(`已新增用户 ${created.display_name} (${created.username})，请使用新账号登录`, 'ok');
        await refreshSession();
        renderRbacView();
      };
    });

    $('btnOpenNewRole').addEventListener('click', () => {
      $('modalTitle').textContent = '新增自定义角色与功能权限';
      $('modalBody').innerHTML = `
        <div class="form-group"><label>角色标识 (英文小写/下划线) *</label><input id="nrId" placeholder="如 spc_viewer"/></div>
        <div class="form-group"><label>角色名称 *</label><input id="nrName" placeholder="如 工艺数据分析员"/></div>
        <div class="form-group"><label>角色说明</label><input id="nrDesc" placeholder="仅具备 3D 查看与地毯图/SPC 分析权限"/></div>
        <div class="form-group"><label>勾选该角色对应的功能权限</label>
          <div style="border:1px solid #cbd5e1;border-radius:5px;padding:8px;max-height:220px;overflow:auto">
            ${state.rbacData.feature_catalog.map(p => `<label style="display:flex;align-items:center;gap:6px;margin:4px 0;font-weight:500"><input type="checkbox" class="nr-perm-cb" value="${p.key}" ${['view3d', 'viewAnalytics'].includes(p.key) ? 'checked' : ''} style="width:auto"/> [${p.group}] ${p.label}</label>`).join('')}
          </div>
        </div>
        <button class="btn btn-success" id="btnSaveNewRole" style="width:100%">创建自定义角色</button>`;
      $('modalDrawer').classList.add('open');
      $('btnSaveNewRole').onclick = async () => {
        const perms = {};
        document.querySelectorAll('.nr-perm-cb').forEach(cb => { perms[cb.value] = cb.checked; });
        const created = await api('/api/v1/rbac/roles', {
          method: 'POST', body: { id: $('nrId').value, name: $('nrName').value, description: $('nrDesc').value, perms }
        });
        $('modalDrawer').classList.remove('open');
        toast(`已创建角色「${created.name}」，现在可将其分配给任意用户！`, 'ok');
        renderRbacView();
      };
    });

    // VIN Trace
    $('btnTraceVin').addEventListener('click', async () => {
      const vin = ($('traceVinInput').value || '').trim();
      if (!vin) return;
      const res = await api(`/api/v1/trace/vin/${encodeURIComponent(vin)}`);
      $('traceVinResult').innerHTML = `
        <div style="margin-bottom:6px;font-size:12px">VIN <b class="mono">${esc(res.vin)}</b>：命中实测记录 <b>${res.measurement_count}</b> 条 ｜ 关联报警 <b>${res.alerts.length}</b> 条</div>
        <table class="data-table"><thead><tr><th>批次</th><th>测点</th><th>源行</th><th>复测seq</th><th>测量时公差 / 版本</th><th>实测(mm)</th><th>偏差(mm)</th><th>实测 XYZ (mm) / 坐标系</th><th>时间</th><th>状态</th></tr></thead><tbody>
        ${res.measurements.map(m => `<tr><td class="mono">${m.batch_id}</td><td class="mono">${esc(m.point_code)}</td><td>${m.source_line ?? '—'}</td><td class="mono">${m.remeasure_seq}</td>
          <td title="${esc(m.effective_at)}">${m.tol_type === 'UNILATERAL_UPPER' ? '≤' + m.upp_tol : m.tol_type === 'UNILATERAL_LOWER' ? '≥' + m.low_tol : '[' + m.low_tol + ', ' + m.upp_tol + ']'} · #${m.tolerance_id} ${esc(m.tolerance_reason)} ${m.is_oot?'超差':''}</td><td class="mono">${m.actual_val}</td><td class="mono">${m.deviation}</td><td class="mono">${m.coordinate_system?esc([m.actual_x,m.actual_y,m.actual_z].join(', ')+' / '+m.coordinate_system):'—'}</td><td class="mono">${esc(m.measure_time)}</td><td>${m.is_revoked ? '红冲' : m.is_superseded ? '已替代' : m.is_outlier ? '飞点' : m.is_current ? '当前' : '历史版本'}</td></tr>`).join('')}
        </tbody></table>`;
    });

    $('btnCloseModal').addEventListener('click', () => $('modalDrawer').classList.remove('open'));

    // ==================== ALL 8 CONSUMER UX FEATURES BINDINGS ====================
    bindConsumerFeatures();
  }

  // --- #8 UTF-8 BOM CSV Export Utility ---
  function downloadCSV(filename, headers, rows) {
    const esc = v => {
      const s = (v === null || v === undefined) ? '' : String(v);
      return /[",\n]/.test(s) ? `"${s.replace(/"/g, '""')}"` : s;
    };
    const csv = '\uFEFF' + [headers.map(esc).join(','), ...rows.map(r => r.map(esc).join(','))].join('\n');
    const blob = new Blob([csv], { type: 'text/csv;charset=utf-8;' });
    const url = URL.createObjectURL(blob);
    const a = document.createElement('a');
    a.href = url; a.download = filename; a.click();
    setTimeout(() => URL.revokeObjectURL(url), 1000);
    toast(`已导出 Excel 友好报表：${filename}`, 'ok');
  }

  // --- #5 3D VIN Historical Time Scrubber ---
  let scrubberVins;
  function stopVinPlayback() {
    frameController?.abort();
    frameController = null;
    if (state.vinPlayTimer) { clearInterval(state.vinPlayTimer); state.vinPlayTimer = null; }
    if ($('btnVinPlay')) $('btnVinPlay').textContent = '▶';
  }

  function renderVinScrubber() {
    const bar = $('vinScrubberBar');
    if ($('tbTogglePlayback')) $('tbTogglePlayback').classList.toggle('active', !!state.vinScrubberOpen);
    if (!bar || !state.vinScrubberOpen || !state.sceneData || !state.sceneData.vins || !state.sceneData.vins.length) {
      if (bar) bar.style.display = 'none';
      return;
    }
    const vins = state.sceneData.vins;
    bar.style.display = 'flex';
    const curVin = state.playbackVin || state.sceneData.active_vin || vins[vins.length - 1].vin;
    const idx = Math.max(0, vins.findIndex(v => v.vin === curVin));
    const curObj = vins[idx] || vins[vins.length - 1];
    const isHist = !!state.playbackVin && idx < vins.length - 1;

    bar.classList.toggle('playback-active', isHist);
    $('vinSlider').min = 0;
    $('vinSlider').max = Math.max(0, vins.length - 1);
    $('vinSlider').value = idx;
    if (scrubberVins !== vins) {
      scrubberVins = vins;
      const options = document.createDocumentFragment();
      vins.forEach((v,i) => options.append(new Option(`${i+1}/${vins.length} · ${v.vin.slice(-8)} (${v.shift})`, v.vin)));
      $('vinSelect3d').replaceChildren(options);
    }
    $('vinSelect3d').value = curObj.vin;
    $('vinOotBadge').textContent = `超差 ${curObj.oot_count} 点`;
    $('vinOotBadge').className = 'badge ' + (curObj.oot_count > 10 ? 'badge-red' : (curObj.oot_count > 0 ? 'badge-yellow' : 'badge-green'));
    $('btnVinLatest').style.display = isHist ? 'inline-block' : 'none';
  }

  async function jumpToVinPlayback(vinStr) {
    const scene = state.sceneData;
    if (!scene || scene.request !== sceneRequest || scene.object.id !== state.activeObjectId) return;
    frameController?.abort();
    const controller = frameController = new AbortController();
    const params = new URLSearchParams(scene.detailQuery);
    params.set('vin', vinStr || '');
    try {
      const frame = await api(`/api/v1/objects/${encodeURIComponent(scene.object.id)}/scene-frame?${params}`,
        {signal: controller.signal});
      if (frameController !== controller || scene !== state.sceneData || scene.request !== sceneRequest) return;
      if (frame.revision !== scene.revision) {
        state.playbackVin = '';
        toast('测量数据已更新，正在刷新样本范围');
        return loadObjectInto3D(scene.object.id, false, true);
      }
      for (const key of ['points','functional_dims']) {
        for (const item of scene[key]) {
          const [val,bg,level,oot,pct,fg] = frame[key][item.id] || [null,'#cbd5e1','MISSING',false,null,'#334155'];
          const colors = val != null && item.capability_style ? item.capability_style : [bg,fg];
          Object.assign(item, {latest_dev:val, color:colors[0], text_color:colors[1], level, is_oot:oot, tol_pct:pct});
          if (key === 'functional_dims') item.spc.last1 = val;
        }
      }
      state.playbackVin = scene.playback_vin = frame.playback_vin;
      scene.active_vin = frame.active_vin;
      renderSceneTitle(scene);
      applySceneTo3D();
      renderLeftSidebar();
      renderRightFdDrawer();
      renderVinScrubber();
      if (state.gradientMethod && state.boxSelectedIds.size) computeAndApplyGradient(true);
      if (state.stageMode === 'report') renderReportSubView();
    } catch (err) {
      if (controller.signal.aborted) return;
      stopVinPlayback();
      renderVinScrubber();
      toast('回放未更新，请检查样本范围或网络连接', 'err');
    } finally {
      if (frameController === controller) frameController = null;
    }
  }

  window.__playVinIn3D = async (objId, vin) => {
    state.vinScrubberOpen = true;
    followObject(objId);
    state.playbackVin = vin;
    await switchView('view_3d');
    toast(`已在 3D 场景切换至单车回放：${vin}`, 'ok');
  };

  // --- #1 Auto-Insight Panel & 3D Co-Variation Links ---
  async function loadAndRenderInsights(forceRefresh = false) {
    const body = $('insightBody');
    if (!body) return;
    if (!state.insightsCache || forceRefresh) {
      body.innerHTML = '<div style="padding:18px;text-align:center;color:#64748b">正在扫描全车测点并计算统计洞察...</div>';
      const qs = sampleParams(state.activeObjectId);
      qs.set('object_id',state.activeObjectId);
      const active=state.sceneData;
      const result=await api(`/api/v1/analytics/insights?${qs.toString()}`);
      if (state.sceneData!==active) return;
      state.insightsCache=result;
    }
    const d = state.insightsCache;
    const s = d.summary || {};
    const tabLabels = {
      drift: `拐点漂移(${s.change_point_count || 0})`,
      forecast: `趋势预警(${s.forecast_count || 0})`,
      symmetry: `左右对称(${s.symmetry_count || 0})`,
      shift: `班次差异(${s.shift_diff_count || 0})`,
      covar: `同源联动(${s.covar_count || 0})`
    };
    document.querySelectorAll('#insightTabs .insight-tab').forEach(b => {
      b.textContent = tabLabels[b.dataset.itab] || b.textContent;
      b.classList.toggle('active', b.dataset.itab === state.insightTab);
    });

    const tab = state.insightTab;
    if (tab === 'drift') {
      if (!d.change_points.length) { body.innerHTML = '<div style="padding:16px;color:#16a34a;font-weight:600">未检测到显著均值突变或漂移拐点</div>'; return; }
      body.innerHTML = d.change_points.map(it => `
        <div class="insight-item" data-act="focus_pt" data-pt="${it.point_id}">
          <div style="display:flex;justify-content:space-between;align-items:center">
            <b class="mono" style="color:#073b52;font-size:12px">${esc(it.point_code)}</b>
            <span class="badge ${Math.abs(it.delta_mean) >= 0.35 ? 'badge-red' : 'badge-yellow'}">ΔMean ${it.delta_mean >= 0 ? '+' : ''}${it.delta_mean}mm</span>
          </div>
          <div style="font-size:11px;color:#475569;margin:3px 0">${esc(it.area)} · 基线 ${it.base_mean} → 近${it.recent_k}台 <b>${it.recent_mean}</b></div>
          ${it.matched_event ? `<div style="font-size:10.5px;color:#007a87;margin-bottom:2px">工艺事件：[${esc(it.matched_event.short_label)}] ${esc(it.matched_event.title)}</div>` : ''}
          <div style="font-size:11px;color:#b45309">${esc(it.hint)}</div>
        </div>`).join('');
    } else if (tab === 'forecast') {
      const fcs = d.forecast_alerts || [];
      if (!fcs.length) { body.innerHTML = '<div style="padding:16px;color:#16a34a;font-weight:600">当前无临近超差的持续漂移测点</div>'; return; }
      body.innerHTML = fcs.map(it => {
        const tag = it.risk_level === 'IMMINENT' ? `≤${it.cycles_to_oot}台触线` : (it.risk_level === 'WARNING' ? `≈${it.cycles_to_oot}台触线` : '已超差');
        const cls = it.risk_level === 'IMMINENT' ? 'badge-red' : (it.risk_level === 'WARNING' ? 'badge-yellow' : 'badge-purple');
        return `
        <div class="insight-item" data-act="focus_pt" data-pt="${esc(it.point_id)}">
          <div style="display:flex;justify-content:space-between;align-items:center">
            <b class="mono" style="color:#073b52;font-size:12px">${esc(it.point_code)}</b>
            <span class="badge ${cls}">${tag}</span>
          </div>
          <div style="font-size:11px;color:#475569;margin:3px 0">${esc(it.area)} · 速率 ${it.slope_per_unit >= 0 ? '+' : ''}${it.slope_per_unit}mm/台 · Last1=${it.last1}</div>
          ${it.matched_event ? `<div style="font-size:10.5px;color:#007a87">邻近事件：${esc(it.matched_event)}</div>` : ''}
          <div style="font-size:11px;color:#b45309">${esc(it.hint)}</div>
        </div>`;
      }).join('');
    } else if (tab === 'symmetry') {
      if (!d.symmetry_issues.length) { body.innerHTML = '<div style="padding:16px;color:#16a34a;font-weight:600">✓ 左右镜像测点整体对称良好</div>'; return; }
      body.innerHTML = d.symmetry_issues.map(it => `
        <div class="insight-item" data-act="focus_pair" data-p1="${esc(it.lh_id)}" data-p2="${esc(it.rh_id)}">
          <div style="display:flex;justify-content:space-between;align-items:center">
            <b style="font-size:11.5px;color:#073b52">${esc(it.area)} (${esc(it.axis)}向镜像)</b>
            <span class="badge badge-purple">失衡 ${it.asym_mean}mm</span>
          </div>
          <div class="mono" style="font-size:10.5px;color:#334155;margin:3px 0">LH ${esc(it.lh_code)} (${it.lh_mean}) vs RH ${esc(it.rh_code)} (${it.rh_mean})</div>
          <div style="font-size:11px;color:#6d28d9">${esc(it.hint)}</div>
        </div>`).join('');
    } else if (tab === 'shift') {
      if (!d.shift_diffs.length) { body.innerHTML = '<div style="padding:16px;color:#16a34a;font-weight:600">✓ A/B 班次间未发现显著尺寸均值差异</div>'; return; }
      body.innerHTML = d.shift_diffs.map(it => `
        <div class="insight-item" data-act="focus_pt" data-pt="${esc(it.point_id)}">
          <div style="display:flex;justify-content:space-between;align-items:center">
            <b class="mono" style="color:#073b52;font-size:12px">${esc(it.point_code)}</b>
            <span class="badge badge-blue">A-B = ${it.delta_ab >= 0 ? '+' : ''}${it.delta_ab}mm</span>
          </div>
          <div class="mono" style="font-size:10.5px;color:#334155;margin:3px 0">A班均值 ${it.mean_a}mm ｜ B班均值 ${it.mean_b}mm</div>
          <div style="font-size:11px;color:#0369a1">${esc(it.hint)}</div>
        </div>`).join('');
    } else {
      if (!d.covar_pairs.length) { body.innerHTML = '<div style="padding:16px;color:#64748b">未发现 |r| ≥ 0.68 的强同源波动测点对</div>'; return; }
      body.innerHTML = d.covar_pairs.map(it => `
        <div class="insight-item" data-act="focus_covar" data-p1="${esc(it.p1_id)}" data-p2="${esc(it.p2_id)}" data-r="${it.r}">
          <div style="display:flex;justify-content:space-between;align-items:center">
            <b class="mono" style="font-size:11px;color:#073b52">${esc(it.p1_code)} ⇄ ${esc(it.p2_code)}</b>
            <span class="badge ${it.r > 0 ? 'badge-purple' : 'badge-blue'}">r = ${it.r >= 0 ? '+' : ''}${it.r}</span>
          </div>
          <div style="font-size:11px;color:#475569;margin-top:3px">${esc(it.hint)}</div>
        </div>`).join('');
    }

    body.querySelectorAll('.insight-item').forEach(el => {
      el.addEventListener('click', () => {
        const act = el.dataset.act;
        if (act === 'focus_pt') {
          const pid = el.dataset.pt;
          if (!state.pinnedCards[pid]) pinCalloutCard(pid, 'point');
          locatePoint(pid);
        } else if (act === 'focus_pair') {
          const p1 = el.dataset.p1, p2 = el.dataset.p2;
          if (!state.pinnedCards[p1]) pinCalloutCard(p1, 'point');
          if (!state.pinnedCards[p2]) pinCalloutCard(p2, 'point');
          openMultiPointCompare([p1, p2]);
        } else if (act === 'focus_covar') {
          const p1 = el.dataset.p1, p2 = el.dataset.p2, r = parseFloat(el.dataset.r);
          const pt1 = state.sceneData.points.find(x => x.id === p1);
          const pt2 = state.sceneData.points.find(x => x.id === p2);
          if (pt1 && pt2) {
            viewport.setCorrelationLinks([{ p1: pt1.pos3d, p2: pt2.pos3d, r }]);
            $('btnClearCorrLinks').style.display = 'inline-block';
          }
          if (!state.pinnedCards[p1]) pinCalloutCard(p1, 'point');
          if (!state.pinnedCards[p2]) pinCalloutCard(p2, 'point');
          openMultiPointCompare([p1, p2]);
        }
      });
    });
  }

  async function showPointCorrelations(ptId) {
    const res = await api(`/api/v1/analytics/correlations?object_id=${encodeURIComponent(state.activeObjectId)}&point_id=${encodeURIComponent(ptId)}&min_r=0.58&top_k=8&${sampleParams(state.activeObjectId)}`);
    if (!res.correlations.length) {
      toast(`测点 ${res.source.point_code} 未检测到 |r| ≥ 0.58 的强同源联动测点`, 'info');
      return;
    }
    const links = res.correlations.map(c => ({ p1: res.source.pos3d, p2: c.pos3d, r: c.r }));
    viewport.setCorrelationLinks(links);
    $('btnClearCorrLinks').style.display = 'inline-block';
    if (!state.pinnedCards[ptId]) pinCalloutCard(ptId, 'point');
    toast(`已定位 ${res.source.point_code} 的 ${links.length} 个同源联动测点（Top r=${res.correlations[0].r}），3D 已高亮紫/青关联连线`, 'ok');
  }

  // --- #6 Smart Anti-Overlap Card Auto-Arrange ---
  function autoArrangeCalloutCards() {
    if(!cardEntries.length) return toast('当前没有打开的卡片','info');
    window.CardLayout.arrange(cardEntries);
    renderCalloutCards(true);
  }

  // --- #6 Viewpoint Bookmarks ---
  async function loadBookmarksList() {
    const res = await api(`/api/v1/objects/${encodeURIComponent(state.activeObjectId)}/bookmarks`);
    const body = $('bmListBody');
    if (!res.bookmarks.length) {
      body.innerHTML = '<div style="font-size:11.5px;color:#64748b;padding:8px 0">暂无已保存的分析快照，可在上方输入名称一键保存当前 3D 视角与卡片。</div>';
      return;
    }
    body.innerHTML = res.bookmarks.map(bm => `
      <div style="display:flex;justify-content:space-between;align-items:center;padding:6px 4px;border-bottom:1px solid #f1f5f9;gap:6px">
        <div style="min-width:0;flex:1;cursor:pointer" class="bm-apply-btn" data-bm='${encodeURIComponent(JSON.stringify(bm.state))}'>
          <div style="font-size:12px;font-weight:700;color:#073b52;overflow:hidden;text-overflow:ellipsis;white-space:nowrap">${esc(bm.name)}</div>
          <div style="font-size:10px;color:#64748b">${esc(bm.created_by)} · ${esc((bm.created_at || '').slice(5, 16))}</div>
        </div>
        <button class="btn btn-sm bm-del-btn" data-id="${esc(bm.id)}" style="padding:1px 6px;color:#dc2626">删</button>
      </div>`).join('');

    body.querySelectorAll('.bm-apply-btn').forEach(el => {
      el.addEventListener('click', async () => {
        const st = JSON.parse(decodeURIComponent(el.dataset.bm));
        state.playbackVin = st.playbackVin || '';
        state.globalWindowN = st.globalWindowN ?? 30;
        state.globalShift = st.globalShift || 'ALL';
        state.sampleScope = st.sampleScope || { mode: 'latest_n', windowN: state.globalWindowN, startTime: '', endTime: '', last1Vin: '' };
        await loadObjectInto3D(state.activeObjectId, false, true);
        state.pinnedCards = st.pinnedCards || {};
        state.cardPage=Number.isInteger(st.cardPage)?st.cardPage:0;
        state.activeFuncDimIds = new Set(st.activeFuncDimIds || []);
        const savedIds=new Set(st.boxSelectedIds || []);
        state.boxSelectedIds = new Set(state.sceneData.points.filter(p=>savedIds.has(p.id)).map(p=>p.id));
        updateGradientActionBar();
        if (st.camera && viewport) {
          viewport.setCameraState(st.camera);
          syncVectorToolbar();
        }
        if (st.gradientMethod && state.boxSelectedIds.size > 0) {
          computeAndApplyGradient(true, st.gradientMethod);
        }
        applySceneTo3D();
        renderLeftSidebar();
        renderRightFdDrawer();
        $('bookmarkPopover').classList.remove('open');
        toast('已完整恢复 3D 分析视角与卡片现场', 'ok');
      });
    });
    body.querySelectorAll('.bm-del-btn').forEach(btn => {
      btn.addEventListener('click', async e => {
        e.stopPropagation();
        await api(`/api/v1/bookmarks/${encodeURIComponent(btn.dataset.id)}`, { method: 'DELETE' });
        toast('已删除视角快照', 'ok');
        loadBookmarksList();
      });
    });
  }

  // --- #7 Multi-Point Overlay Comparison Modal ---
  async function openMultiPointCompare(pointIds) {
    if (!pointIds || pointIds.length < 2) {
      toast('请至少框选或指定 2 个测点进行叠加趋势对比', 'err');
      return;
    }
    const res = await api(`/api/v1/analytics/compare-points?${sampleParams(state.activeObjectId)}`, {
      method: 'POST',
      body: { object_id: state.activeObjectId, point_ids: pointIds.slice(0, 6), window_n: state.globalWindowN || 0, shift: state.globalShift || 'ALL' }
    });
    $('wideModalTitle').textContent = `多测点同图叠加趋势与相关性对比 (${res.series.length} 个测点)`;
    $('btnWideModalPrint').style.display = 'none';
    $('wideModalBody').innerHTML = C.renderOverlayTrendHTML(res);
    $('wideModalBackdrop').classList.add('open');
    bindChartPointEvents($('wideModalBody'));
  }

  // --- #8 Single-Page Printable Diagnostic Brief ---
  async function annotatedView(kind) {
    const scene=state.sceneData;
    if (!scene || scene.request!==sceneRequest || state.stageMode==='report') return null;
    const vin=scene.active_vin;
    const mode=state.stageMode;
    const page=state.cardPage;
    const stop=!!state.vinPlayTimer;
    stopVinPlayback();
    if (stop) renderVinScrubber();
    const receipt=await api(`/api/v1/objects/${encodeURIComponent(scene.object.id)}/export-stamp`,{
      method:'POST',body:{kind,revision:scene.revision,vin,scope:Object.fromEntries(new URLSearchParams(scene.detailQuery))}
    });
    if (scene!==state.sceneData || scene.active_vin!==vin || state.activeView!=='view_3d' || state.stageMode!==mode || state.cardPage!==page) {
      toast('当前场景已切换，请重新导出','err'); return null;
    }
    return window.SceneAssets.snapshot(viewport,scene,receipt,state.stageMode,
      cardPages>1?`第 ${page+1}/${cardPages} 页，共 ${Object.keys(state.pinnedCards).length} 张`:'');
  }

  async function openDiagnosticBrief() {
    if (!state.sceneData) return;
    if (!state.insightsCache) {
      const qs = sampleParams(state.activeObjectId);
      qs.set('object_id',state.activeObjectId);
      const active=state.sceneData;
      const result=await api(`/api/v1/analytics/insights?${qs.toString()}`);
      if (state.sceneData!==active) return;
      state.insightsCache=result;
    }
    const imgUrl=await annotatedView('BRIEF');
    if (!imgUrl) return;
    const pts = state.sceneData.points;
    const ootPts = pts.filter(p => p.is_oot).sort((a, b) => Math.abs(b.latest_dev) - Math.abs(a.latest_dev));
    const lowCpk = pts.filter(p => p.spc.cpk !== null && p.spc.cpk < 1.33).sort((a, b) => a.spc.cpk - b.spc.cpk);
    const ins = state.insightsCache;

    $('wideModalTitle').textContent = `整车尺寸诊断简报 — ${state.sceneData.object.name}`;
    $('btnWideModalPrint').style.display = 'inline-block';
    $('wideModalBody').innerHTML = `
      <div style="display:flex;justify-content:space-between;align-items:center;border-bottom:2px solid #073b52;padding-bottom:8px;margin-bottom:12px">
        <div>
          <div style="font-size:16px;font-weight:800;color:#073b52">${esc(state.sceneData.object.breadcrumb)}</div>
          <div style="font-size:11.5px;color:#475569">生成时间：${new Date().toLocaleString()} ｜ 分析人：${esc(currentUser().display_name)} ｜ VIN：${esc(state.sceneData.active_vin || '-')}</div>
        </div>
        <span class="badge badge-blue">总测点 ${pts.length}</span>
      </div>
      <div style="display:grid;grid-template-columns:1.25fr 1fr;gap:12px;margin-bottom:12px">
        <div style="border:1px solid #cbd5e1;border-radius:6px;padding:6px;background:#f8fafc">
          <div style="font-size:11px;font-weight:700;color:#475569;margin-bottom:4px">当前视图与测点标注快照</div>
          ${imgUrl ? `<img src="${imgUrl}" style="width:100%;height:auto;border-radius:4px;background:#eef2f6"/>` : ''}
        </div>
        <div style="display:flex;flex-direction:column;gap:8px">
          <div class="kpi-row" style="grid-template-columns:1fr 1fr;margin-bottom:0">
            <div class="kpi-card" style="padding:8px 10px"><div class="kpi-label">当台超差测点</div><div class="kpi-num" style="font-size:18px;color:#dc2626">${ootPts.length}</div></div>
            <div class="kpi-card" style="padding:8px 10px;border-top-color:#f59e0b"><div class="kpi-label">Cpk &lt; 1.33 测点</div><div class="kpi-num" style="font-size:18px;color:#b45309">${lowCpk.length}</div></div>
            <div class="kpi-card" style="padding:8px 10px;border-top-color:#9333ea"><div class="kpi-label">漂移拐点预警</div><div class="kpi-num" style="font-size:18px">${ins.summary.change_point_count}</div></div>
            <div class="kpi-card" style="padding:8px 10px;border-top-color:#0284c7"><div class="kpi-label">左右镜像失衡</div><div class="kpi-num" style="font-size:18px">${ins.summary.symmetry_count}</div></div>
          </div>
          <div style="border:1px solid #e2e8f0;border-radius:6px;padding:8px;background:#fffbeb;font-size:11.5px">
            <b style="color:#92400e">核心统计异常摘要：</b>
            <ul style="margin:4px 0 0 16px;padding:0;line-height:1.55">
              ${ins.change_points.slice(0, 2).map(x => `<li><b>${esc(x.point_code)}</b>（${esc(x.area)}）：${esc(x.hint)}</li>`).join('') || '<li>当前无显著漂移拐点</li>'}
              ${ins.symmetry_issues.slice(0, 1).map(x => `<li><b>${esc(x.area)}</b>：${esc(x.hint)}</li>`).join('')}
              ${ins.covar_pairs.slice(0, 1).map(x => `<li><b>${esc(x.p1_code)} ⇄ ${esc(x.p2_code)}</b>：${esc(x.hint)}</li>`).join('')}
            </ul>
          </div>
        </div>
      </div>
      <div style="font-size:12.5px;font-weight:700;color:#073b52;margin-bottom:6px">Top 10 重点关注测点明细（按 Cpk 升序）</div>
      <table class="data-table">
        <thead><tr><th>测点编码</th><th>区域</th><th>轴向</th><th>公差带</th><th>Last 1</th><th>Mean</th><th>6σ</th><th>Cpk</th><th>合格率</th></tr></thead>
        <tbody>
          ${lowCpk.slice(0, 10).map(p => `<tr>
            <td class="mono" style="font-weight:700">${esc(p.point_code)}</td><td>${esc(p.area)}</td><td class="mono">${esc(p.axis)}</td>
            <td class="mono">[${p.low_tol}, +${p.upp_tol}]</td>
            <td class="mono" style="color:${(p.is_oot) ? '#dc2626' : '#0f172a'};font-weight:700">${signedValue(p.latest_dev,3)}</td>
            <td class="mono">${numberText(p.spc.mean,3)}</td><td class="mono">${numberText(p.spc.six_sigma,3)}</td>
            <td class="mono" style="font-weight:700;color:#dc2626">${p.spc.cpk !== null ? p.spc.cpk.toFixed(3) : 'N/A'}</td>
            <td class="mono">${numberText(p.spc.pass_rate,1)}%</td>
          </tr>`).join('')}
        </tbody>
      </table>`;
    $('wideModalBackdrop').classList.add('open');
  }

  // --- #4 Global ⌘K Command Palette (with full ↑/↓/Enter keyboard navigation) ---
  let cmdTimer = null;
  let cmdActiveIdx = 0;
  function updateCmdActiveHighlight() {
    const items = Array.from($('cmdResults').querySelectorAll('.cmd-item'));
    if (!items.length) { cmdActiveIdx = 0; return; }
    cmdActiveIdx = Math.max(0, Math.min(items.length - 1, cmdActiveIdx));
    items.forEach((el, i) => el.classList.toggle('kbd-active', i === cmdActiveIdx));
    items[cmdActiveIdx]?.scrollIntoView({ block: 'nearest' });
  }
  function openCmdPalette() {
    $('cmdBackdrop').classList.add('open');
    $('cmdInput').value = '';
    cmdActiveIdx = 0;
    $('cmdInput').focus();
    runCmdSearch('');
  }
  function closeCmdPalette() { $('cmdBackdrop').classList.remove('open'); }
  async function runCmdSearch(q) {
    const res = await api(`/api/v1/search?q=${encodeURIComponent(q)}&object_id=${encodeURIComponent(state.activeObjectId)}`);
    const box = $('cmdResults');
    const blocks = [];
    if (res.vins.length) {
      blocks.push(`<div class="cmd-group-title">历史单车 VIN（点击直接在 3D 回放）</div>` +
        res.vins.map(v => `<div class="cmd-item" data-ctype="vin" data-obj="${v.object_id}" data-val="${esc(v.vin)}">
          <span><b class="mono">${esc(v.vin)}</b> <span style="color:#64748b">· ${esc(v.obj_name)} (${esc(v.shift)})</span></span>
          <span class="badge ${v.oot_count > 0 ? 'badge-red' : 'badge-green'}">超差 ${v.oot_count}/${v.pt_count}</span>
        </div>`).join(''));
    }
    if (res.points.length) {
      blocks.push(`<div class="cmd-group-title">测点主数据（定位 3D 并弹出统计卡）</div>` +
        res.points.map(p => `<div class="cmd-item" data-ctype="point" data-obj="${p.object_id}" data-val="${p.id}">
          <span><b class="mono">${esc(p.point_code)}</b> <span style="color:#64748b">${esc(p.feature_desc)} · ${esc(p.area)} (${esc(p.axis)})</span></span>
          <span class="badge badge-gray">${esc(p.obj_name)}</span>
        </div>`).join(''));
    }
    if (res.functional_dims.length) {
      blocks.push(`<div class="cmd-group-title">自定义功能尺寸</div>` +
        res.functional_dims.map(f => `<div class="cmd-item" data-ctype="fd" data-obj="${f.object_id}" data-val="${f.id}">
          <span><b class="mono">${esc(f.func_code)}</b> · ${esc(f.name)}</span>
          <span class="badge badge-blue">${esc(f.area)}</span>
        </div>`).join(''));
    }
    if (res.alerts.length) {
      blocks.push(`<div class="cmd-group-title">尺寸预警单</div>` +
        res.alerts.map(a => `<div class="cmd-item" data-ctype="alert" data-obj="${a.object_id}" data-val="${a.id}">
          <span><b class="mono">${esc(a.id)}</b> · ${esc(a.feature)} (${esc(a.vin)})</span>
          <span class="badge ${a.severity === 'PURPLE' ? 'badge-purple' : (a.severity === 'RED' ? 'badge-red' : 'badge-yellow')}">${esc(a.status)}</span>
        </div>`).join(''));
    }
    box.innerHTML = blocks.length ? blocks.join('') : '<div style="padding:28px;text-align:center;color:#64748b">未找到匹配的 VIN、测点、功能尺寸或预警</div>';
    cmdActiveIdx = 0;
    const items = box.querySelectorAll('.cmd-item');
    items.forEach((el, idx) => {
      el.addEventListener('mouseenter', () => { cmdActiveIdx = idx; updateCmdActiveHighlight(); });
      el.addEventListener('click', async () => {
        closeCmdPalette();
        const t = el.dataset.ctype, obj = el.dataset.obj, val = el.dataset.val;
        if (t === 'vin') await window.__playVinIn3D(obj, val);
        else if (t === 'point') await window.__jump3DPoint(obj, val, 'point');
        else if (t === 'fd') await window.__jump3DFd(obj, val);
        else if (t === 'alert') {
          for (const id of ['alertObjFilter','alertSevFilter','alertRuleFilter','alertStatusFilter']) $(id).value='ALL';
          $('alertVinSearch').value=val;
          await switchView('view_alerts');
          openAlertDrawer(val);
        }
      });
    });
    updateCmdActiveHighlight();
  }

  function bindConsumerFeatures() {
    // Sync translucent backdrop automatically whenever any slide-drawer opens/closes
    const syncDrawerBackdrop = () => {
      const bd = $('drawerBackdrop');
      if (!bd) return;
      const anyOpen = $('alertDrawer')?.classList.contains('open') || $('modalDrawer')?.classList.contains('open');
      bd.classList.toggle('open', !!anyOpen);
    };
    const drawerObserver = new MutationObserver(syncDrawerBackdrop);
    if ($('alertDrawer')) drawerObserver.observe($('alertDrawer'), { attributes: true, attributeFilter: ['class'] });
    if ($('modalDrawer')) drawerObserver.observe($('modalDrawer'), { attributes: true, attributeFilter: ['class'] });
    if ($('drawerBackdrop')) {
      $('drawerBackdrop').addEventListener('click', () => {
        $('alertDrawer')?.classList.remove('open');
        $('modalDrawer')?.classList.remove('open');
      });
    }

    // #4 Global ⌘K Command Palette
    $('btnOpenCmdPalette').addEventListener('click', openCmdPalette);
    $('cmdBackdrop').addEventListener('click', e => { if (e.target === $('cmdBackdrop')) closeCmdPalette(); });
    $('cmdInput').addEventListener('input', e => {
      clearTimeout(cmdTimer);
      cmdTimer = setTimeout(() => runCmdSearch(e.target.value), 120);
    });
    $('cmdInput').addEventListener('keydown', e => {
      const items = $('cmdResults').querySelectorAll('.cmd-item');
      if (!items.length) return;
      if (e.key === 'ArrowDown') {
        e.preventDefault();
        cmdActiveIdx = (cmdActiveIdx + 1) % items.length;
        updateCmdActiveHighlight();
      } else if (e.key === 'ArrowUp') {
        e.preventDefault();
        cmdActiveIdx = (cmdActiveIdx - 1 + items.length) % items.length;
        updateCmdActiveHighlight();
      } else if (e.key === 'Enter' && !e.isComposing) {
        e.preventDefault();
        items[cmdActiveIdx]?.click();
      }
    });
    window.addEventListener('keydown', e => {
      if ((e.metaKey || e.ctrlKey) && e.key.toLowerCase() === 'k') { e.preventDefault(); openCmdPalette(); }
      if (e.key === 'Escape') {
        closeCmdPalette();
        closePointCtxMenu();
        $('wideModalBackdrop').classList.remove('open');
        $('objPickerBackdrop').classList.remove('open');
        $('bookmarkPopover').classList.remove('open');
        $('sampleScopePopover').classList.remove('open');
        $('alertDrawer')?.classList.remove('open');
        $('modalDrawer')?.classList.remove('open');
        $('insightDrawer')?.classList.remove('open');
        if (viewport?.boxSelectMode) {
          viewport.setBoxSelectMode(false);
          $('tbBoxSelect')?.classList.remove('active');
          update3dStatusBar();
        }
      }
    });

    // #2 3D Deviation Vector Arrows
    $('tbVectors').addEventListener('click', () => {
      viewport.setShowVectors(!viewport.showVectors);
      syncVectorToolbar();
      toast(viewport.showVectors?'已开启选中测点的偏差方向矢量':'已关闭偏差方向矢量','ok');
    });
    $('tbVectorScale').addEventListener('input', e => {
      if (viewport.showVectors) viewport.setShowVectors(true,Number(e.target.value)/100);
    });

    // #1 Auto-Insight Drawer
    $('tbToggleInsight').addEventListener('click', () => {
      const dr = $('insightDrawer');
      const willOpen = !dr.classList.contains('open');
      dr.classList.toggle('open', willOpen);
      if (willOpen) loadAndRenderInsights();
    });
    $('btnCloseInsight').addEventListener('click', () => $('insightDrawer').classList.remove('open'));
    $('btnClearCorrLinks').addEventListener('click', () => {
      viewport.setCorrelationLinks([]);
      $('btnClearCorrLinks').style.display = 'none';
      toast('已清除 3D 同源关联连线', 'info');
    });
    document.querySelectorAll('#insightTabs .insight-tab').forEach(btn => {
      btn.addEventListener('click', () => { state.insightTab = btn.dataset.itab; loadAndRenderInsights(false); });
    });

    // #3 Unified 3D Stage Top-Bar Sample Scope & Last 1 Popover bindings
    document.querySelectorAll('#btnSampleScopeTrigger,.scope-link').forEach(trigger=>trigger.addEventListener('click', e => {
      e.stopPropagation();
      const pop = $('sampleScopePopover');
      const willOpen = !pop.classList.contains('open');
      if (willOpen) {
        const rect = trigger.getBoundingClientRect();
        const popW = Math.min(490, window.innerWidth * 0.92);
        const left = Math.max(10, Math.min(window.innerWidth - popW - 10, rect.right - popW));
        pop.style.left = left + 'px';
        pop.style.right = 'auto';
        pop.style.top = Math.max(8,Math.min(rect.bottom+6,window.innerHeight-440))+'px';
        pop.classList.add('open');
        openStageSamplePopover();
      } else {
        pop.classList.remove('open');
      }
    }));
    for(const [id,key] of [['spDevice','deviceCode'],['spVersion','remeasureSeq']]) {
      $(id).onchange=()=>{
        stageSampleDraft[key]=$(id).value;
        refreshSampleOptions();
      };
    }
    $('btnCloseSamplePop').addEventListener('click', () => $('sampleScopePopover').classList.remove('open'));
    document.querySelectorAll('#spSampleModeSeg .sample-mode-btn').forEach(btn => {
      btn.addEventListener('click', () => {
        stageSampleDraft.mode = btn.dataset.smode;
        renderStageSamplePopover();
      });
    });
    $('spSampleCount').addEventListener('input', e => {
      stageSampleDraft.windowN = Math.max(0, parseInt(e.target.value, 10) || 0);
      renderStageSamplePopover();
    });
    document.querySelectorAll('.sp-cnt-preset').forEach(btn => {
      btn.addEventListener('click', () => {
        const cnt = parseInt(btn.dataset.cnt, 10) || 0;
        stageSampleDraft.mode = 'latest_n';
        stageSampleDraft.windowN = cnt;
        $('spSampleCount').value = cnt > 0 ? String(cnt) : '';
        renderStageSamplePopover();
      });
    });
    $('spStartDate').addEventListener('change', e => { stageSampleDraft.startTime = e.target.value; renderStageSamplePopover(); });
    $('spEndDate').addEventListener('change', e => { stageSampleDraft.endTime = e.target.value; renderStageSamplePopover(); });
    document.querySelectorAll('#spShiftSeg .sample-mode-btn').forEach(btn => {
      btn.addEventListener('click', () => {
        stageSampleDraft.shift = btn.dataset.shift;
        refreshSampleOptions();
      });
    });
    $('spLast1Vin').addEventListener('change', e => { stageSampleDraft.last1Vin = e.target.value; renderStageSamplePopover(); });
    $('btnResetSampleScope').addEventListener('click', async () => {
      stageSampleDraft.mode = 'latest_n';
      stageSampleDraft.windowN = 30;
      stageSampleDraft.startTime = '';
      stageSampleDraft.endTime = '';
      stageSampleDraft.shift = 'ALL';
      stageSampleDraft.deviceCode='';
      stageSampleDraft.remeasureSeq='';
      stageSampleDraft.last1Vin = '';
      $('spLast1Vin').value='';
      $('spSampleCount').value = '30';
      await applyStageSampleScope();
    });
    $('btnApplySampleScope').addEventListener('click', applyStageSampleScope);

    // #5 Left Quick Filter Pills + Sync to 3D
    document.querySelectorAll('#leftFilterPills .filter-pill').forEach(btn => {
      btn.addEventListener('click', () => {
        state.leftFilter = btn.dataset.pfilter;
        document.querySelectorAll('#leftFilterPills .filter-pill').forEach(x => x.classList.toggle('active', x === btn));
        renderLeftSidebar();
      });
    });
    $('chkSyncFilter3d').addEventListener('change', e => {
      state.syncFilter3d = e.target.checked;
      renderLeftSidebar();
    });

    // #5 VIN Historical Playback Scrubber (hidden by default; toggled via 🎞 回放 button)
    const setPlaybackBarOpen = async open => {
      state.vinScrubberOpen = !!open;
      if (!open) {
        stopVinPlayback();
        if (state.playbackVin) {
          await jumpToVinPlayback('');
          return;
        }
      }
      renderVinScrubber();
      applySceneTo3D();
    };
    $('tbTogglePlayback').addEventListener('click', () => setPlaybackBarOpen(!state.vinScrubberOpen));
    $('btnCloseVinScrubber').addEventListener('click', () => setPlaybackBarOpen(false));
    $('vinSelect3d').addEventListener('change', e => { stopVinPlayback(); jumpToVinPlayback(e.target.value); });
    $('vinSlider').addEventListener('change', e => {
      stopVinPlayback();
      const v = state.sceneData?.vins?.[parseInt(e.target.value, 10)];
      if (v) jumpToVinPlayback(v.vin);
    });
    $('btnVinPrev').addEventListener('click', () => {
      stopVinPlayback();
      const idx = Math.max(0, parseInt($('vinSlider').value, 10) - 1);
      const v = state.sceneData?.vins?.[idx];
      if (v) jumpToVinPlayback(v.vin);
    });
    $('btnVinNext').addEventListener('click', () => {
      stopVinPlayback();
      const vins = state.sceneData?.vins || [];
      const idx = Math.min(vins.length - 1, parseInt($('vinSlider').value, 10) + 1);
      if (vins[idx]) jumpToVinPlayback(vins[idx].vin);
    });
    $('btnVinLatest').addEventListener('click', () => { stopVinPlayback(); jumpToVinPlayback(''); });
    $('btnVinPlay').addEventListener('click', () => {
      if (state.vinPlayTimer) { stopVinPlayback(); renderVinScrubber(); return; }
      const vins = state.sceneData?.vins || [];
      if (vins.length < 2) return;
      let curIdx = parseInt($('vinSlider').value, 10);
      if (curIdx >= vins.length - 1) curIdx = -1;
      $('btnVinPlay').textContent = '⏸';
      state.vinPlayTimer = setInterval(async () => {
        if (frameController) return;
        curIdx++;
        if (curIdx >= vins.length) { stopVinPlayback(); return; }
        await jumpToVinPlayback(vins[curIdx].vin);
      }, 950);
    });

    // #6 Auto-Arrange Cards & Viewpoint Bookmarks
    $('tbAutoArrange').addEventListener('click', () => autoArrangeCalloutCards(false));
    $('btnBookmarks').addEventListener('click', () => {
      const pop = $('bookmarkPopover');
      const willOpen = !pop.classList.contains('open');
      pop.classList.toggle('open', willOpen);
      if (willOpen) loadBookmarksList();
    });
    $('btnCloseBookmarks').addEventListener('click', () => $('bookmarkPopover').classList.remove('open'));
    $('btnSaveBookmark').addEventListener('click', async () => {
      const name = ($('bmNameInput').value || '').trim() || `分析快照 ${new Date().toLocaleTimeString()}`;
      const payload = {
        camera: viewport ? viewport.getCameraState() : {},
        pinnedCards: state.pinnedCards, cardPage:state.cardPage,
        activeFuncDimIds: Array.from(state.activeFuncDimIds),
        boxSelectedIds: Array.from(state.boxSelectedIds),
        gradientMethod: state.gradientMethod,
        playbackVin: state.playbackVin,
        globalWindowN: state.globalWindowN,
        globalShift: state.globalShift,
        sampleScope: state.sampleScope
      };
      await api(`/api/v1/objects/${encodeURIComponent(state.activeObjectId)}/bookmarks`, { method: 'POST', body: { name, state: payload } });
      $('bmNameInput').value = '';
      toast(`已保存分析视角快照「${name}」`, 'ok');
      loadBookmarksList();
    });

    // #8 CSV Export from Carpet / SPC / Diagnostic Brief (Box-Selected actions moved into Right-Click Menu)
    $('btnExportSpcCsv').addEventListener('click', () => {
      if(periods.active()) return periods.exportCsv();
      const items = state.lastSpcData?.data?.items || [];
      if (!items.length) { toast('暂无可导出的 SPC 数据', 'err'); return; }
      downloadCSV(
        `DQMS_BatchSPC_${state.lastSpcData.objId}.csv`,
        ['测点编码', '区域', 'KPC', 'LSL', 'USL', 'N', 'Mean', '6σ', 'Cp', 'Cpk', 'Ppk', 'ΔCpk', '合格率%', 'Nelson判异'],
        items.map(it => [it.point_code, it.area, it.kpc_level, it.low_tol, it.upp_tol, it.spc.n, it.spc.mean, it.spc.six_sigma, it.spc.cp ?? '', it.spc.cpk ?? '', it.spc.ppk ?? '', it.delta_cpk ?? '', it.spc.pass_rate, (it.spc.nelson_flags || []).join(';')])
      );
    });
    $('btnExportCarpetCsv').addEventListener('click', () => {
      const d = state.lastCarpetData?.data;
      if (!d || !d.rows.length) { toast('暂无可导出的地毯图数据', 'err'); return; }
      const headers = ['测点编码', '区域', 'KPC 等级', 'Cpk', '合格率%', '设备筛选', '复测版本', '连续超差区间', ...d.vins.map(v => v.vin)];
      const q=state.lastCarpetData.query;
      const rows = d.rows.map(r => [r.code, r.area, r.kpc_level, r.cpk ?? '', r.pass_rate,
        q.get('device_code') || '全部',q.get('remeasure_seq') || '最新有效',
        r.runs.map(([a,b])=>d.vins[a].vin+' 至 '+d.vins[b].vin).join(' / '), ...r.cells.map(cell => cell?.[0] ?? '')]);
      downloadCSV(`DQMS_CarpetPlot_${state.lastCarpetData.objId}.csv`, headers, rows);
    });
    $('btnExportView').addEventListener('click', async () => {
      try {
        const img=await annotatedView('PNG');
        if (!img) return;
        const a=document.createElement('a');
        a.href=img;
        a.download=`DQMS_${state.sceneData.object.id}_${Date.now()}.png`;
        a.click();
      } catch (err) { toast(err.message,'err'); }
    });
    $('btnDiagBrief').addEventListener('click', () => openDiagnosticBrief().catch(err=>toast(err.message,'err')));
    $('btnCloseWideModal').addEventListener('click', () => $('wideModalBackdrop').classList.remove('open'));
    $('wideModalBackdrop').addEventListener('click', e => { if (e.target === $('wideModalBackdrop')) $('wideModalBackdrop').classList.remove('open'); });
    $('btnWideModalPrint').addEventListener('click', () => window.print());

    // #3 Six-Pack Window / Shift / Before-After Controls & Batch SPC Window
    ['sixWindowSelect', 'sixShiftSelect'].forEach(id => $(id).addEventListener('change', () => { state.sixSplitIdx = 0; renderSixPack(); }));
    $('btnSixToggleBA').addEventListener('click', () => {
      state.sixShowBA = !state.sixShowBA;
      $('btnSixToggleBA').classList.toggle('btn-primary', state.sixShowBA);
      renderSixPack();
    });
    $('sixSplitSlider').addEventListener('input', e => { $('sixSplitLabel').textContent = e.target.value; });
    $('sixSplitSlider').addEventListener('change', e => { state.sixSplitIdx = parseInt(e.target.value, 10) || 0; renderSixPack(); });
    $('spcWindowFilter').addEventListener('change', () => renderBatchSPC());

    // 4-Level Measurement Object Picker Dialog bindings
    $('btnCloseObjPicker').addEventListener('click', closeObjectPicker);
    $('btnCancelObjPicker').addEventListener('click', closeObjectPicker);
    $('objPickerBackdrop').addEventListener('click', e => { if (e.target === $('objPickerBackdrop')) closeObjectPicker(); });
    $('objPickerSearch').addEventListener('input', () => renderObjPickerModal());
    document.querySelectorAll('#objPickerOrgTypePills .filter-pill').forEach(btn => {
      btn.addEventListener('click', () => {
        objPickerState.orgType = btn.dataset.otype;
        objPickerState.orgUnit = 'ALL';
        document.querySelectorAll('#objPickerOrgTypePills .filter-pill').forEach(x => x.classList.toggle('active', x === btn));
        renderObjPickerModal();
      });
    });
    document.querySelectorAll('#objPickerSrcPills .filter-pill').forEach(btn => {
      btn.addEventListener('click', () => {
        objPickerState.source = btn.dataset.src;
        document.querySelectorAll('#objPickerSrcPills .filter-pill').forEach(x => x.classList.toggle('active', x === btn));
        renderObjPickerModal();
      });
    });
    $('btnConfirmObjPicker').addEventListener('click', async () => {
      if (!objPickerState.selectedObjId) return;
      await openSelectedMeasurementObject(objPickerState.selectedObjId);
    });
  }

  // --- 3D Stage Top-Bar Unified Sample Scope & Last 1 Controller ---
  const stageSampleDraft = { mode: 'latest_n', windowN: 30, startTime: '', endTime: '', shift: 'ALL', last1Vin: '', deviceCode:'', remeasureSeq:'', info:null };

  function updateSampleTriggerLabel(ss) {
    const lbl = $('sampleTriggerLabel');
    const btn = $('btnSampleScopeTrigger');
    if (!lbl || !btn) return;
    const sc = ss || state.sampleScope || { mode: 'latest_n', window_n: 30, matched_vins: 30 };
    const mode = sc.mode || 'latest_n';
    const winN = sc.window_n !== undefined ? sc.window_n : sc.windowN;
    const shiftTxt = (state.globalShift && state.globalShift !== 'ALL') ? `仅${state.globalShift}` : '全班次';
    const parts = [];
    if (mode === 'date_range') {
      const s = (sc.start_time || sc.startTime || '').slice(5, 10);
      const e = (sc.end_time || sc.endTime || '').slice(5, 10);
      parts.push(`${s || '..'}~${e || '..'}${sc.matched_vins==null?'':`(${sc.matched_vins}台)`}`);
    } else {
      parts.push(winN > 0 ? `近 ${winN} 台` : `全量(${sc.matched_vins ?? '全部'}台)`);
    }
    parts.push(shiftTxt);
    const device=sc.device_code || sc.deviceCode;
    const seq=sc.remeasure_seq || sc.remeasureSeq;
    if(device) parts.push(device);
    if(seq) parts.push(Number(seq)===1?'首测':'版本 '+seq);
    const l1 = sc.last1_vin || sc.last1Vin || '';
    if (l1) parts.push(`L1:${l1.slice(-6)}`);
    lbl.textContent = parts.join(' · ');
    const isCustom = (mode === 'date_range') || !!l1 || (state.globalShift && state.globalShift !== 'ALL') || (winN !== 30);
    btn.title='统一样本筛选 · '+lbl.textContent;
    btn.classList.toggle('filtered', Boolean(isCustom || device || seq));
    for(const link of document.querySelectorAll('.scope-link')) {
      link.textContent='筛选 · '+lbl.textContent+' ▾';
      link.title=btn.title+' ｜ 未指定版本时取最新有效记录';
      link.classList.toggle('filtered',btn.classList.contains('filtered'));
    }
  }

  async function openStageSamplePopover() {
    stageSampleDraft.mode = state.sampleScope?.mode || 'latest_n';
    stageSampleDraft.windowN = state.sampleScope?.mode === 'latest_n' ? (state.sampleScope.windowN ?? 30) : 30;
    stageSampleDraft.startTime = state.sampleScope?.startTime || '';
    stageSampleDraft.endTime = state.sampleScope?.endTime || '';
    stageSampleDraft.shift = state.globalShift || 'ALL';
    stageSampleDraft.last1Vin = state.sampleScope?.last1Vin || '';
    $('spSampleCount').value = stageSampleDraft.windowN > 0 ? String(stageSampleDraft.windowN) : '';

    stageSampleDraft.deviceCode=state.sampleScope.deviceCode || '';
    stageSampleDraft.remeasureSeq=state.sampleScope.remeasureSeq || '';
    stageSampleDraft.info=null;
    stageSampleDraft.aggregate=state.activeView==='view_benchmark' || (state.activeView==='view_cockpit' && cockpit.aggregate());
    $('sampleScopePopover').classList.toggle('cq-aggregate',stageSampleDraft.aggregate);
    await refreshSampleOptions();
  }

  let sampleRequest=0;
  async function refreshSampleOptions() {
    const draft=stageSampleDraft,oid=state.activeObjectId,request=++sampleRequest;
    if(draft.aggregate) {
      $('btnApplySampleScope').disabled=false;
      $('spLast1Vin').value='';
      draft.last1Vin=draft.deviceCode=draft.remeasureSeq='';
      return renderStageSamplePopover();
    }
    const params=new URLSearchParams({shift:draft.shift});
    if(draft.deviceCode) params.set('device_code',draft.deviceCode);
    if(draft.remeasureSeq) params.set('remeasure_seq',draft.remeasureSeq);
    $('btnApplySampleScope').disabled=true;
    $('spLast1Vin').disabled=true;
    $('spSamplePreview').textContent='加载样本中';
    let info;
    try {
      info=await api(`/api/v1/objects/${encodeURIComponent(oid)}/samples?${params}`);
    } catch(e) {
      if(request===sampleRequest) $('spSamplePreview').textContent='样本加载失败，请重新打开';
      return;
    }
    if(request!==sampleRequest || oid!==state.activeObjectId) return;
    draft.info=info;
    const devices=$('spDevice'),versions=$('spVersion');
    devices.replaceChildren(new Option('全部设备',''));
    versions.replaceChildren(new Option('最新有效',''));
    for(const code of info.devices) devices.add(new Option(code,code));
    for(const seq of info.versions) versions.add(new Option(seq===1?'首测 (1)':`复测版本 ${seq}`,String(seq)));
    for(const [select,value] of [[devices,draft.deviceCode],[versions,draft.remeasureSeq]]) {
      select.value=value;
      if(select.selectedIndex<0) select.add(new Option(value+'（无记录）',value,true,true));
    }
    $('spLast1Vin').disabled=false;
    $('btnApplySampleScope').disabled=false;
    if (!stageSampleDraft.startTime && info.min_time) stageSampleDraft.startTime = info.min_time.slice(0, 10);
    if (!stageSampleDraft.endTime && info.max_time) stageSampleDraft.endTime = info.max_time.slice(0, 10);
    renderStageSamplePopover();
  }

  function renderStageSamplePopover() {
    const mode = stageSampleDraft.mode || 'latest_n';
    document.querySelectorAll('#spSampleModeSeg .sample-mode-btn').forEach(b => b.classList.toggle('active', b.dataset.smode === mode));
    $('spLatestNBox').style.display = mode === 'latest_n' ? 'flex' : 'none';
    $('spDateRangeBox').style.display = mode === 'date_range' ? 'flex' : 'none';
    document.querySelectorAll('.sp-cnt-preset').forEach(b => {
      b.classList.toggle('active', parseInt(b.dataset.cnt, 10) === (stageSampleDraft.windowN || 0));
    });
    document.querySelectorAll('#spShiftSeg .sample-mode-btn').forEach(b => {
      b.classList.toggle('active', b.dataset.shift === (stageSampleDraft.shift || 'ALL'));
    });
    if ($('spStartDate').value !== (stageSampleDraft.startTime || '')) $('spStartDate').value = stageSampleDraft.startTime || '';
    if ($('spEndDate').value !== (stageSampleDraft.endTime || '')) $('spEndDate').value = stageSampleDraft.endTime || '';

    if(stageSampleDraft.aggregate) {
      $('spSamplePreview').textContent=state.activeView==='view_benchmark'
        ?'对标按各组独立取样，仅使用日期、样本数和班次'
        :'各对象独立取样，选定对象后可筛设备、版本和 Last 1';
      return;
    }
    const pool=stageSampleDraft.info?.vins || [];
    const l1Sel = $('spLast1Vin');
    const prevL1 = stageSampleDraft.last1Vin || '';
    let scoped = [...pool];
    if (mode === 'date_range') {
      if (stageSampleDraft.startTime) scoped = scoped.filter(v => v.measure_time >= stageSampleDraft.startTime + ' 00:00:00');
      if (stageSampleDraft.endTime) scoped = scoped.filter(v => v.measure_time <= stageSampleDraft.endTime + ' 23:59:59');
    }
    l1Sel.replaceChildren(new Option('自动（取当前样本范围最新一台车）', ''));
    for (const v of scoped.slice().reverse()) {
      l1Sel.add(new Option(`${v.vin} · ${v.measure_time.slice(0,16)} · ${v.shift} (超差${v.oot_count})`, v.vin));
    }
    const idx = scoped.findIndex(v => v.vin === prevL1);
    if (idx >= 0) {
      l1Sel.value = prevL1;
      scoped = scoped.slice(0, idx + 1);
    } else stageSampleDraft.last1Vin = '';
    if (mode === 'latest_n' && stageSampleDraft.windowN > 0) {
      scoped = scoped.slice(-stageSampleDraft.windowN);
    }
    const effL1 = l1Sel.value || (scoped.length ? scoped[scoped.length - 1].vin : '-');
    $('spSamplePreview').textContent = pool.length
      ? `命中 ${scoped.length} / ${pool.length} 台 ｜ Last1: ${effL1.slice(-8)}`
      : '当前条件暂无匹配样本';
  }

  async function applyStageSampleScope() {
    const mode = stageSampleDraft.mode || 'latest_n';
    const winN = mode === 'latest_n' ? Math.max(0, parseInt($('spSampleCount').value || '0', 10) || 0) : 0;
    if (mode === 'date_range' && $('spStartDate').value && $('spEndDate').value && $('spStartDate').value > $('spEndDate').value)
      return toast('开始日期不能晚于结束日期', 'err');
    state.globalWindowN = winN;
    state.globalShift = stageSampleDraft.shift || 'ALL';
    state.playbackVin = '';
    state.insightsCache = null;
    state.sampleScope = {
      mode,
      windowN: winN,
      startTime: mode === 'date_range' ? ($('spStartDate').value || '') : '',
      endTime: mode === 'date_range' ? ($('spEndDate').value || '') : '',
      objectId:state.activeObjectId,
      deviceCode:stageSampleDraft.deviceCode,
      remeasureSeq:stageSampleDraft.remeasureSeq,
      last1Vin: $('spLast1Vin').value || ''
    };
    $('sampleScopePopover').classList.remove('open');
    sampleRequest++;
    updateSampleTriggerLabel();
    for(const id of ['sixWindowSelect','spcWindowFilter']) $(id).value='-1';
    for(const id of ['sixShiftSelect','spcShiftFilter']) $(id).value='FOLLOW';
    if(state.activeView==='view_benchmark') return benchmark.load();
    if(state.activeView==='view_cockpit') return cockpit.load();
    if(state.activeView==='view_carpet') return renderCarpetPlot();
    if(state.activeView==='view_sixpack') return renderSixPack();
    if(state.activeView==='view_spc') return renderBatchSPC();
    if(state.activeView==='view_funcdim') { invalidateSpatialPreview(); return renderFuncDimView(); }
    await loadObjectInto3D(state.activeObjectId, false, true);
    const ss = state.sceneData?.sample_scope;
    toast(`已更新样本范围：${ss ? ss.matched_vins + ' 台' : ''}${state.globalShift !== 'ALL' ? ' · 仅' + state.globalShift : ''}${ss?.last1_vin ? ' · Last1=' + ss.last1_vin.slice(-6) : ''}`, 'ok');
  }

  // --- Enterprise 4-Level Picker Dialog (Brand -> Project -> Workshop/Supplier -> Object) ---
  const objPickerState = { brand: 'ALL', projectCode: 'ALL', orgType: 'ALL', orgUnit: 'ALL', source: 'ALL', selectedObjId: '' };

  function updateActiveObjectTrigger() {
    const obj = state.objects.find(o => o.id === state.activeObjectId) || state.objects[0];
    if (!obj) return;
    if ($('activeObjTriggerTitle')) $('activeObjTriggerTitle').textContent = obj.name;
    if ($('activeObjTriggerSub')) $('activeObjTriggerSub').textContent = `${obj.brand || '默认品牌'} · ${obj.project_code} · ${obj.org_unit_name || obj.workshop}`;
  }

  async function openSelectedMeasurementObject(targetId) {
    state.globalWindowN = 30;
    state.globalShift = 'ALL';
    state.playbackVin = '';
    state.sampleScope = { mode: 'latest_n', windowN: 30, startTime: '', endTime: '', last1Vin: '' };
    closeObjectPicker();
    await loadObjectInto3D(targetId, false, false);
    const obj = state.objects.find(o => o.id === targetId);
    const objName = obj ? `${obj.brand || ''} / ${obj.name}` : targetId;
    toast(`已打开测量对象：${objName}（默认最近 30 台，可在顶部栏调整样本范围与 Last 1）`, 'ok');
  }

  function openObjectPicker() {
    const cur = state.objects.find(o => o.id === state.activeObjectId) || state.objects[0];
    objPickerState.brand = 'ALL';
    objPickerState.projectCode = 'ALL';
    objPickerState.orgType = 'ALL';
    objPickerState.orgUnit = 'ALL';
    objPickerState.source = 'ALL';
    objPickerState.selectedObjId = cur ? cur.id : '';
    $('objPickerSearch').value = '';
    document.querySelectorAll('#objPickerOrgTypePills .filter-pill').forEach(x => x.classList.toggle('active', x.dataset.otype === 'ALL'));
    document.querySelectorAll('#objPickerSrcPills .filter-pill').forEach(x => x.classList.toggle('active', x.dataset.src === 'ALL'));
    renderObjPickerModal();
    $('objPickerBackdrop').classList.add('open');
    setTimeout(() => $('objPickerSearch').focus(), 40);
  }

  function closeObjectPicker() {
    $('objPickerBackdrop').classList.remove('open');
  }

  function renderObjPickerModal() {
    const kw = ($('objPickerSearch').value || '').trim().toLowerCase();
    const src = objPickerState.source || 'ALL';
    const otype = objPickerState.orgType || 'ALL';
    const allObjs = state.objects || [];

    // Level 1: Brand pills (ordered by Data Dictionary sort_order)
    const brands = sortByDictOrder('BRAND', Array.from(new Set(allObjs.map(o => o.brand || '默认品牌'))));
    if (objPickerState.brand !== 'ALL' && !brands.includes(objPickerState.brand)) objPickerState.brand = 'ALL';
    const brandBox = $('objPickerBrandPills');
    if (brandBox) {
      brandBox.innerHTML = `<button class="filter-pill ${objPickerState.brand === 'ALL' ? 'active' : ''}" data-pbrand="ALL">全部品牌 (${brands.length})</button>` +
        brands.map(b => `<button class="filter-pill ${objPickerState.brand === b ? 'active' : ''}" data-pbrand="${esc(b)}">${esc(b)}</button>`).join('');
      brandBox.querySelectorAll('[data-pbrand]').forEach(btn => {
        btn.onclick = () => {
          objPickerState.brand = btn.dataset.pbrand;
          objPickerState.projectCode = 'ALL';
          objPickerState.orgUnit = 'ALL';
          renderObjPickerModal();
        };
      });
    }

    const byBrand = allObjs.filter(o => objPickerState.brand === 'ALL' || (o.brand || '默认品牌') === objPickerState.brand);

    // Level 2: Group projects under Brand in left pane
    const brandProjMap = new Map();
    const validProjCodes = new Set();
    byBrand.forEach(o => {
      const b = o.brand || '默认品牌';
      validProjCodes.add(o.project_code);
      if (!brandProjMap.has(b)) brandProjMap.set(b, new Map());
      const pm = brandProjMap.get(b);
      if (!pm.has(o.project_code)) {
        pm.set(o.project_code, { code: o.project_code, name: o.project_name || o.vehicle, count: 0 });
      }
      pm.get(o.project_code).count++;
    });
    if (objPickerState.projectCode !== 'ALL' && !validProjCodes.has(objPickerState.projectCode)) {
      objPickerState.projectCode = 'ALL';
    }

    const projBox = $('objPickerProjects');
    let leftHtml = `
      <div class="obj-picker-proj-item ${objPickerState.projectCode === 'ALL' ? 'active' : ''}" data-pcode="ALL">
        <div>
          <div style="font-size:12px;font-weight:700">全部项目</div>
          <div class="proj-sub" style="font-size:10px;color:#64748b">${validProjCodes.size} 个项目</div>
        </div>
        <span class="badge badge-gray">${byBrand.length}</span>
      </div>`;
    for (const [bName, pm] of brandProjMap) {
      leftHtml += `<div class="obj-picker-brand-hd">${esc(bName)}</div>`;
      for (const p of pm.values()) {
        leftHtml += `
          <div class="obj-picker-proj-item ${objPickerState.projectCode === p.code ? 'active' : ''}" data-pcode="${esc(p.code)}">
            <div style="min-width:0;flex:1">
              <div class="mono" style="font-size:11.5px;font-weight:700;overflow:hidden;text-overflow:ellipsis;white-space:nowrap">${esc(p.code)}</div>
              <div class="proj-sub" style="font-size:10.5px;color:#64748b;overflow:hidden;text-overflow:ellipsis;white-space:nowrap">${esc(p.name)}</div>
            </div>
            <span class="badge badge-gray">${p.count}</span>
          </div>`;
      }
    }
    projBox.innerHTML = leftHtml;
    projBox.querySelectorAll('.obj-picker-proj-item').forEach(el => {
      el.addEventListener('click', () => {
        objPickerState.projectCode = el.dataset.pcode;
        objPickerState.orgUnit = 'ALL';
        renderObjPickerModal();
      });
    });

    // Level 3: Workshop / Supplier pills in right pane top bar
    const byProjAndType = byBrand.filter(o =>
      (objPickerState.projectCode === 'ALL' || o.project_code === objPickerState.projectCode) &&
      (otype === 'ALL' || o.org_unit_type === otype)
    );
    const unitMap = new Map();
    byProjAndType.forEach(o => {
      const u = o.org_unit_name || o.workshop || '';
      if (u && !unitMap.has(u)) unitMap.set(u, o.org_unit_type);
    });
    if (objPickerState.orgUnit !== 'ALL' && !unitMap.has(objPickerState.orgUnit)) objPickerState.orgUnit = 'ALL';
    const unitBar = $('objPickerUnitBar');
    if (unitBar) {
      unitBar.innerHTML = `<b style="color:#073b52">车间/供应商</b>` +
        `<button class="filter-pill ${objPickerState.orgUnit === 'ALL' ? 'active' : ''}" data-punit="ALL">全部 (${unitMap.size})</button>` +
        Array.from(unitMap.entries()).map(([u, t]) =>
          `<button class="filter-pill ${objPickerState.orgUnit === u ? 'active' : ''}" data-punit="${esc(u)}">${t === 'SUPPLIER' ? '供 · ' : ''}${esc(u)}</button>`
        ).join('');
      unitBar.querySelectorAll('[data-punit]').forEach(btn => {
        btn.onclick = () => {
          objPickerState.orgUnit = btn.dataset.punit;
          renderObjPickerModal();
        };
      });
    }

    // Level 4: Filter right measurement objects
    const filtered = byProjAndType.filter(o => {
      const uname = o.org_unit_name || o.workshop || '';
      if (objPickerState.orgUnit !== 'ALL' && uname !== objPickerState.orgUnit) return false;
      if (src !== 'ALL' && o.source_type !== src) return false;
      if (kw) {
        const hay = `${o.brand||''} ${o.project_code} ${o.project_name} ${uname} ${o.workshop} ${o.name} ${o.source_label} ${o.default_interface_type} ${o.supplier_code||''}`.toLowerCase();
        if (!hay.includes(kw)) return false;
      }
      return true;
    });

    if (filtered.length && !filtered.some(o => o.id === objPickerState.selectedObjId)) {
      objPickerState.selectedObjId = filtered[0].id;
    }

    const objBox = $('objPickerObjects');
    if (!filtered.length) {
      objBox.innerHTML = '<div style="padding:36px;text-align:center;color:#64748b;font-size:12.5px">当前筛选条件下无匹配的测量对象</div>';
    } else {
      objBox.innerHTML = filtered.map(o => {
        const isSel = o.id === objPickerState.selectedObjId;
        const isCur = o.id === state.activeObjectId;
        const isSup = o.org_unit_type === 'SUPPLIER';
        const uname = o.org_unit_name || o.workshop;
        return `
          <div class="obj-picker-card ${isSel ? 'selected' : ''}" data-oid="${o.id}">
            <div style="display:flex;justify-content:space-between;align-items:center;gap:8px">
              <div style="display:flex;align-items:center;gap:6px;min-width:0">
                <span class="badge badge-brand" style="font-size:10px">${esc(o.brand || '默认品牌')}</span>
                <span class="badge ${isSup ? 'badge-supplier' : 'badge-workshop'}" style="font-size:10px">${isSup ? '供应商' : '车间'}</span>
                <b style="font-size:13px;color:#073b52;overflow:hidden;text-overflow:ellipsis;white-space:nowrap">${esc(o.name)}</b>
                ${isCur ? '<span class="badge badge-green" style="font-size:10px">当前已打开</span>' : ''}
              </div>
              <span class="mono" style="font-size:11px;color:#0369a1;font-weight:700">${o.point_count || 0} 测点</span>
            </div>
            <div style="display:flex;flex-wrap:wrap;gap:10px;margin-top:5px;font-size:11px;color:#475569">
              <span>项目：<b class="mono">${esc(o.project_code)}</b> (${esc(o.project_name)})</span>
              <span>${isSup ? '供应商' : '车间'}：<b>${esc(uname)}</b></span>
              <span>来源：<b class="mono">${esc(o.source_type)}</b> · 接口：<b class="mono">${esc(o.default_interface_type || 'QDAS_DFQ')}</b></span>
            </div>
          </div>`;
      }).join('');

      objBox.querySelectorAll('.obj-picker-card').forEach(card => {
        card.addEventListener('click', () => {
          objPickerState.selectedObjId = card.dataset.oid;
          renderObjPickerModal();
        });
        card.addEventListener('dblclick', async () => {
          await openSelectedMeasurementObject(card.dataset.oid);
        });
      });
    }

    const selObj = allObjs.find(o => o.id === objPickerState.selectedObjId);
    $('objPickerSelectionHint').innerHTML = selObj
      ? `已选：<b class="mono" style="color:#073b52">${esc(selObj.brand || '默认品牌')} / ${esc(selObj.project_code)} / ${esc(selObj.org_unit_name || selObj.workshop)} / ${esc(selObj.name)}</b>（双击直接打开）`
      : '请选择一个测量对象';
    $('btnConfirmObjPicker').disabled = !selObj;
  }

  document.addEventListener('DOMContentLoaded', start);
})();
