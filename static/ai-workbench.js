/* DQMS AI 工作台 & 全局上下文副驾驶（⌘J）前端模块 */
(function (global) {
  'use strict';

  function esc(s) {
    return String(s ?? '').replace(/[&<>"']/g, m => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[m]));
  }

  function formatProse(text) {
    const safe = esc(text || '');
    return safe
      .replace(/`([^`]+)`/g, '<code class="mono" style="background:#f1f5f9;padding:1px 4px;border-radius:3px;font-size:11.5px;color:#0f172a">$1</code>')
      .replace(/\*\*([^*]+)\*\*/g, '<b>$1</b>')
      .replace(/\n/g, '<br>');
  }

  function createAIWorkbench(deps) {
    const { api, toast, getContext, executeAction, switchView } = deps;
    const st = {
      overview: null,
      sessionId: '',
      messages: [],
      busy: false,
      copilotOpen: false,
      overrideObjectId: '',
    };

    const $ = id => document.getElementById(id);

    function currentObjectId() {
      const ctx = getContext();
      return st.overrideObjectId || ctx.object_id || st.overview?.active_object_id || '';
    }

    async function loadOverview() {
      const oid = currentObjectId();
      const qs = oid ? `?object_id=${encodeURIComponent(oid)}` : '';
      st.overview = await api(`/api/v1/ai/overview${qs}`);
      if (!st.overrideObjectId && st.overview.active_object_id) {
        st.overrideObjectId = st.overview.active_object_id;
      }
      renderWorkbenchChrome();
      renderCopilotContext();
      return st.overview;
    }

    function renderEngineBadge(settings) {
      if (!settings) return '<span class="ai-engine-pill">内置本体×统计引擎</span>';
      if (settings.provider === 'OPENAI_COMPATIBLE' && settings.model_name) {
        return `<span class="ai-engine-pill llm">大模型 · ${esc(settings.model_name)}</span>`;
      }
      return '<span class="ai-engine-pill">内置本体×统计引擎（零幻觉）</span>';
    }

    function renderWorkbenchChrome() {
      const ov = st.overview;
      if (!ov) return;
      const objSel = $('aiObjSelect');
      if (objSel) {
        objSel.innerHTML = (ov.objects || []).map(o =>
          `<option value="${esc(o.id)}">${esc(o.brand ? o.brand + ' · ' : '')}${esc(o.name)} (${o.point_count} 点)</option>`
        ).join('');
        objSel.value = currentObjectId();
      }
      const badgeEl = $('aiEngineStatusBadge');
      if (badgeEl) badgeEl.innerHTML = renderEngineBadge(ov.settings);

      // Proactive tasks
      const taskHost = $('aiProactiveList');
      if (taskHost) {
        const tasks = ov.proactive_tasks || [];
        if (!tasks.length) {
          taskHost.innerHTML = '<div style="font-size:11.5px;color:#64748b;padding:8px 4px">当前授权对象暂无高危待诊任务。</div>';
        } else {
          taskHost.innerHTML = tasks.map((t, i) => {
            const cls = t.severity === 'PURPLE' ? 'badge-purple' : (t.severity === 'RED' ? 'badge-red' : 'badge-amber');
            return `<button type="button" class="ai-task-card" data-proactive-idx="${i}">
              <div class="ai-task-top"><span class="badge ${cls}" style="font-size:10px">${esc(t.badge)}</span><span style="overflow:hidden;text-overflow:ellipsis;white-space:nowrap">${esc(t.title)}</span></div>
              <div class="ai-task-sub">${esc(t.subtitle)}</div>
            </button>`;
          }).join('');
          taskHost.querySelectorAll('[data-proactive-idx]').forEach(btn => {
            btn.onclick = () => {
              const t = tasks[Number(btn.dataset.proactiveIdx)];
              if (!t) return;
              if (t.object_id) st.overrideObjectId = t.object_id;
              sendMessage(t.prompt, {
                object_id: t.object_id || currentObjectId(),
                alert_id: t.alert_id || '',
                selected_point_ids: t.point_id ? [t.point_id] : [],
              });
            };
          });
        }
      }

      // Session list
      const sessHost = $('aiSessionList');
      if (sessHost) {
        const list = ov.sessions || [];
        if (!list.length) {
          sessHost.innerHTML = '<div style="font-size:11.5px;color:#94a3b8;padding:6px 4px">暂无历史会话，直接发起提问即可创建。</div>';
        } else {
          sessHost.innerHTML = list.map(s => `
            <div class="ai-sess-item ${s.id === st.sessionId ? 'active' : ''}" data-sid="${esc(s.id)}">
              <span class="ai-sess-title" title="${esc(s.title)}">${esc(s.title)}</span>
              <button type="button" class="ai-sess-del" data-del-sid="${esc(s.id)}" title="删除会话">✕</button>
            </div>`).join('');
          sessHost.querySelectorAll('.ai-sess-item').forEach(el => {
            el.onclick = e => {
              if (e.target.closest('[data-del-sid]')) return;
              openSession(el.dataset.sid);
            };
          });
          sessHost.querySelectorAll('[data-del-sid]').forEach(btn => {
            btn.onclick = async e => {
              e.stopPropagation();
              const sid = btn.dataset.delSid;
              await api(`/api/v1/ai/sessions/${encodeURIComponent(sid)}`, { method: 'DELETE' });
              if (st.sessionId === sid) { st.sessionId = ''; st.messages = []; renderFeeds(); }
              await loadOverview();
              toast('已删除会话', 'ok');
            };
          });
        }
      }

      // Right templates
      const tplHost = $('aiTemplateList');
      if (tplHost) {
        const tpls = ov.templates || [];
        tplHost.innerHTML = tpls.map((t, i) => `
          <button type="button" class="ai-tpl-btn" data-tpl-idx="${i}">
            <div class="ai-tpl-head"><span>${esc(t.icon)} ${esc(t.title)}</span><span class="ai-tpl-tag">${esc(t.tag)}</span></div>
            <div class="ai-tpl-desc">${esc(t.prompt)}</div>
          </button>`).join('');
        tplHost.querySelectorAll('[data-tpl-idx]').forEach(btn => {
          btn.onclick = () => {
            const t = tpls[Number(btn.dataset.tplIdx)];
            if (t) sendMessage(t.prompt);
          };
        });
      }

      const infoHost = $('aiRightEngineInfo');
      if (infoHost) {
        const cfg = ov.settings || {};
        const modeTxt = cfg.provider === 'OPENAI_COMPATIBLE' ? `外部/私有大模型 (${cfg.model_name})` : '内置规则 × 质量本体引擎（免 Key 离线可用）';
        infoHost.innerHTML = `
          <div style="font-size:11.5px;color:#334155;line-height:1.65">
            <div><b>当前模式：</b>${esc(modeTxt)}</div>
            <div><b>数据权限：</b>已授权 <b>${(ov.objects || []).length}</b> 个测量对象（严格遵循 RBAC 隔离）</div>
            <div><b>工程防线：</b>数值 100% 由后端统计引擎实时计算，写库与审批需人工确认。</div>
          </div>`;
      }
    }

    function renderCardHtml(card, msgIdx, cardIdx) {
      if (card.type === 'kpi_strip') {
        return `<div class="ai-rich-card">
          <div class="ai-rich-head"><span>${esc(card.title)}</span></div>
          <div class="ai-rich-body"><div class="ai-kpi-strip">
            ${(card.items || []).map(it => `<div class="ai-kpi-box ${esc(it.tone || '')}"><span>${esc(it.label)}</span><strong>${esc(it.value)}</strong></div>`).join('')}
          </div></div></div>`;
      }
      if (card.type === 'diagnosis') {
        const fxHtml = (card.fixtures || []).length
          ? card.fixtures.map(f => `<span class="badge badge-blue" style="font-size:10.5px">🔧 ${esc(f.code)} ${esc(f.label)}</span>`).join(' ')
          : '<span style="font-size:11px;color:#64748b">未显式绑定夹具/RPS（可在质量本体中心补充）</span>';
        const sigHtml = (card.signals || []).map(s => `<li style="margin-bottom:3px">${formatProse(s)}</li>`).join('');
        const rcHtml = (card.root_causes || []).map(rc => `
          <div class="ai-diag-rc">
            <div class="ai-diag-rc-top">
              <b>${esc(rc.label)} <span class="mono" style="font-size:10.5px;color:#64748b">(${esc(rc.code)})</span></b>
              <span class="mono" style="color:#0369a1;font-weight:800">${rc.confidence}%</span>
            </div>
            <div class="ai-conf-track"><div class="ai-conf-fill" style="width:${Math.max(6, Math.min(100, rc.confidence))}%"></div></div>
            ${(rc.actions || []).length ? `<div style="font-size:11px;color:#475569">建议对策：${esc(rc.actions.join('；'))}</div>` : ''}
          </div>`).join('');
        return `<div class="ai-rich-card">
          <div class="ai-rich-head">
            <span>🔬 ${esc(card.title)}</span>
            <span class="badge badge-purple" style="font-size:10px">${esc(card.failure_mode || '异常诊断')}</span>
          </div>
          <div class="ai-rich-body">
            <div style="margin-bottom:7px;display:flex;flex-wrap:wrap;gap:5px;align-items:center"><b style="font-size:11.5px;color:#073b52">关联夹具/RPS：</b>${fxHtml}</div>
            <div style="font-size:11.5px;color:#334155;margin-bottom:8px"><b style="color:#073b52">统计实测证据：</b><ul style="margin:4px 0 0 18px;padding:0">${sigHtml}</ul></div>
            <div style="font-size:11.5px;font-weight:700;color:#073b52;margin-bottom:5px">质量本体根因置信度排序：</div>
            ${rcHtml}
          </div></div>`;
      }
      if (card.type === 'points_table') {
        const cols = card.columns || ['测点编码', '区域', '指标1', '指标2', '结果'];
        const rowsHtml = (card.rows || []).map(r => `
          <tr>
            <td><button type="button" class="ai-pt-link" data-jump-oid="${esc(card.object_id)}" data-jump-pid="${esc(r.point_id)}">${esc(r.point_code)}</button></td>
            <td>${esc(r.area || '—')}</td>
            <td class="mono">${esc(r.metric_a)}</td>
            <td class="mono">${esc(r.metric_b)}</td>
            <td class="mono" style="font-weight:700;color:${r.is_oot ? '#dc2626' : '#16a34a'}">${esc(r.highlight)}</td>
          </tr>`).join('');
        return `<div class="ai-rich-card">
          <div class="ai-rich-head"><span>📋 ${esc(card.title)}</span><span style="font-size:10.5px;color:#64748b">点击测点直达六合图</span></div>
          <div class="ai-rich-body" style="padding:0;overflow-x:auto">
            <table class="ai-mini-table">
              <thead><tr>${cols.map(c => `<th>${esc(c)}</th>`).join('')}</tr></thead>
              <tbody>${rowsHtml || '<tr><td colspan="5" style="text-align:center;color:#94a3b8;padding:12px">无命中记录</td></tr>'}</tbody>
            </table>
          </div></div>`;
      }
      if (card.type === 'report_doc') {
        return `<div class="ai-rich-card">
          <div class="ai-rich-head">
            <span>📄 ${esc(card.title)}</span>
            <div style="display:flex;gap:5px">
              <button type="button" class="btn btn-sm" data-copy-doc="${msgIdx}:${cardIdx}">📋 复制</button>
              <button type="button" class="btn btn-sm btn-primary" data-dl-doc="${msgIdx}:${cardIdx}">⬇ 导出 .md</button>
            </div>
          </div>
          <div class="ai-rich-body"><pre class="ai-report-pre">${esc(card.markdown || '')}</pre></div></div>`;
      }
      if (card.type === 'nl2formula') {
        const pv = card.preview || {};
        const key = `${msgIdx}_${cardIdx}`;
        const cpkTxt = pv.cpk !== null && pv.cpk !== undefined ? Number(pv.cpk).toFixed(3) : 'N/A';
        const prTxt = pv.pass_rate !== null && pv.pass_rate !== undefined ? `${Number(pv.pass_rate).toFixed(1)}%` : 'N/A';
        return `<div class="ai-rich-card" data-nl2fd-box="${key}">
          <div class="ai-rich-head">
            <span>📐 ${esc(card.title)}</span>
            <span class="badge badge-green" style="font-size:10px">AST 安全校验通过 · 历史 ${pv.valid_samples || 0} 台</span>
          </div>
          <div class="ai-rich-body">
            <div style="background:#fff;border:1px solid #e2e8f0;border-radius:6px;padding:7px 9px;margin-bottom:8px;font-size:12px">
              <div><b>公式表达式：</b><code class="mono" style="color:#0369a1;font-weight:700">${esc(card.formula_expr)}</code></div>
              <div style="margin-top:4px;display:flex;gap:12px;flex-wrap:wrap;color:#475569">
                <span>历史 Cpk：<b class="mono" style="color:#073b52">${cpkTxt}</b></span>
                <span>历史合格率：<b class="mono" style="color:#073b52">${prTxt}</b></span>
                <span>6σ：<b class="mono">${pv.six_sigma != null ? Number(pv.six_sigma).toFixed(3) : 'N/A'}</b></span>
              </div>
            </div>
            <div class="ai-fd-grid">
              <div><label>功能尺寸编码</label><input class="mono" data-fd-field="code" value="${esc(card.func_code)}"/></div>
              <div><label>名称</label><input data-fd-field="name" value="${esc(card.name)}"/></div>
              <div><label>对称公差 ±mm</label><input type="number" step="0.05" min="0.05" data-fd-field="tol" value="${esc(card.upp_tol)}"/></div>
            </div>
            ${card.can_create
              ? `<button type="button" class="btn btn-sm btn-primary" data-confirm-nl2fd="${msgIdx}:${cardIdx}">✓ 确认创建功能尺寸并联动 3D</button>`
              : `<span style="font-size:11px;color:#64748b">当前角色仅有查看权限，无法创建功能尺寸。</span>`}
          </div></div>`;
      }
      return '';
    }

    function renderMessageHtml(msg, msgIdx) {
      if (msg.role === 'user') {
        return `<div class="ai-msg user"><div class="ai-bubble">${esc(msg.content).replace(/\n/g, '<br>')}</div></div>`;
      }
      const modePill = msg.engine_mode === 'LLM_GROUNDED'
        ? '<span class="ai-engine-pill llm">✨ 大模型 · 实测证据增强</span>'
        : (msg.engine_mode === 'BUILTIN_FALLBACK'
          ? '<span class="ai-engine-pill fb">⚡ 已自动回退内置本体引擎</span>'
          : '<span class="ai-engine-pill">🔬 内置统计 × 质量本体引擎</span>');
      const cardsHtml = (msg.cards || []).map((c, ci) => renderCardHtml(c, msgIdx, ci)).join('');
      const actsHtml = (msg.actions || []).length
        ? `<div class="ai-actions-row">${msg.actions.map((a, ai) =>
            `<button type="button" class="ai-act-btn" data-act="${msgIdx}:${ai}">${esc(a.label)}</button>`
          ).join('')}</div>`
        : '';
      const traces = msg.tool_trace || [];
      const totalMs = traces.reduce((s, t) => s + (t.ms || 0), 0);
      const traceHtml = traces.length
        ? `<details class="ai-trace-details">
            <summary>🔍 证据溯源：已调用 ${traces.length} 个真实后端工具 · 共耗时 ${totalMs} ms</summary>
            <ul class="ai-trace-list">${traces.map(t =>
              `<li><span class="badge ${t.status === 'ok' ? 'badge-green' : 'badge-amber'}" style="font-size:9.5px">${esc(t.status)}</span> <b>${esc(t.tool)}</b> (${t.ms}ms) — ${esc(t.summary)}</li>`
            ).join('')}</ul>
          </details>`
        : '';
      return `<div class="ai-msg assistant">
        <div class="ai-bubble">
          <div class="ai-msg-meta">${modePill}<span>${esc(msg.created_at || '')}</span></div>
          <div>${formatProse(msg.content)}</div>
          ${cardsHtml}
          ${actsHtml}
          ${traceHtml}
        </div>
      </div>`;
    }

    function renderWelcomeHtml() {
      const tpls = (st.overview?.templates || []).slice(0, 4);
      return `<div class="ai-welcome">
        <h3>✨ DQMS 制造业尺寸质量 AI 工作台</h3>
        <p>深度融合 <b>3D 轻量化数模</b>、<b>AIAG-VDA 实时统计</b> 与 <b>质量本体知识图谱</b>。所有偏差与 Cpk 均由后端确定性引擎实测计算（零幻觉），支持一键联动 3D 视口、本体根因推理、自然语言建功能尺寸与 8D 报告起草。</p>
        <div class="ai-welcome-grid">
          ${tpls.map((t, i) => `<button type="button" class="ai-welcome-chip" data-w-tpl="${i}">
            <b>${esc(t.icon)} ${esc(t.title)}</b>
            <span>${esc(t.prompt.slice(0, 34))}…</span>
          </button>`).join('')}
        </div>
      </div>`;
    }

    function bindFeedHandlers(host) {
      if (!host) return;
      host.querySelectorAll('[data-w-tpl]').forEach(btn => {
        btn.onclick = () => {
          const t = (st.overview?.templates || [])[Number(btn.dataset.wTpl)];
          if (t) sendMessage(t.prompt);
        };
      });
      host.querySelectorAll('[data-jump-pid]').forEach(btn => {
        btn.onclick = () => executeAction({
          type: 'open_sixpack',
          object_id: btn.dataset.jumpOid,
          point_id: btn.dataset.jumpPid,
        });
      });
      host.querySelectorAll('[data-act]').forEach(btn => {
        btn.onclick = () => {
          const [mi, ai] = btn.dataset.act.split(':').map(Number);
          const act = st.messages[mi]?.actions?.[ai];
          if (!act) return;
          if (act.type === 'ask_ai') {
            sendMessage(act.prompt, {
              object_id: act.object_id || currentObjectId(),
              alert_id: act.alert_id || '',
              selected_point_ids: act.selected_point_ids || [],
            });
          } else {
            executeAction(act);
          }
        };
      });
      host.querySelectorAll('[data-copy-doc]').forEach(btn => {
        btn.onclick = async () => {
          const [mi, ci] = btn.dataset.copyDoc.split(':').map(Number);
          const card = st.messages[mi]?.cards?.[ci];
          if (!card?.markdown) return;
          try {
            await navigator.clipboard.writeText(card.markdown);
            toast('Markdown 报告已复制到剪贴板', 'ok');
          } catch {
            toast('浏览器未授权剪贴板，请使用导出 .md 按钮', 'info');
          }
        };
      });
      host.querySelectorAll('[data-dl-doc]').forEach(btn => {
        btn.onclick = () => {
          const [mi, ci] = btn.dataset.dlDoc.split(':').map(Number);
          const card = st.messages[mi]?.cards?.[ci];
          if (!card?.markdown) return;
          const blob = new Blob([card.markdown], { type: 'text/markdown;charset=utf-8' });
          const a = document.createElement('a');
          a.href = URL.createObjectURL(blob);
          a.download = card.file_name || 'DQMS_AI_Report.md';
          a.click();
          setTimeout(() => URL.revokeObjectURL(a.href), 1000);
          toast('已导出 Markdown 报告文件', 'ok');
        };
      });
      host.querySelectorAll('[data-confirm-nl2fd]').forEach(btn => {
        btn.onclick = async () => {
          const [mi, ci] = btn.dataset.confirmNl2fd.split(':').map(Number);
          const card = st.messages[mi]?.cards?.[ci];
          if (!card) return;
          const box = btn.closest('[data-nl2fd-box]');
          const code = box.querySelector('[data-fd-field="code"]').value.trim();
          const name = box.querySelector('[data-fd-field="name"]').value.trim();
          const tol = parseFloat(box.querySelector('[data-fd-field="tol"]').value) || card.upp_tol;
          btn.disabled = true;
          try {
            const created = await api('/api/v1/functional-dims', {
              method: 'POST',
              body: {
                object_id: card.object_id,
                func_code: code,
                name,
                area: card.area,
                kpc_level: card.kpc_level || 'CC',
                calc_type: card.calc_type,
                formula_expr: card.formula_expr,
                upp_tol: Math.abs(tol),
                low_tol: -Math.abs(tol),
              },
            });
            btn.textContent = `✓ 已创建 ${created.func_code}`;
            toast(`功能尺寸 ${created.func_code} 创建成功，正在联动 3D 刷新`, 'ok');
            executeAction({ type: 'refresh_fd_3d', object_id: card.object_id, fd_id: created.id });
          } catch (err) {
            btn.disabled = false;
            toast(err.message || '创建功能尺寸失败', 'err');
          }
        };
      });
    }

    function renderFeeds() {
      const html = (st.messages.length ? st.messages.map((m, i) => renderMessageHtml(m, i)).join('') : renderWelcomeHtml())
        + (st.busy ? '<div class="ai-typing">⏳ 正在调用后端统计引擎与质量本体图谱分析实测数据…</div>' : '');
      for (const id of ['aiChatFeed', 'aiCopilotFeed']) {
        const host = $(id);
        if (!host) continue;
        host.innerHTML = html;
        bindFeedHandlers(host);
        host.scrollTop = host.scrollHeight;
      }
    }

    function renderCopilotContext() {
      const el = $('aiCopilotCtxBar');
      if (!el) return;
      const ctx = getContext();
      const obj = (st.overview?.objects || []).find(o => o.id === (ctx.object_id || currentObjectId()));
      const selCnt = (ctx.selected_point_ids || []).length;
      el.innerHTML = `<span>上下文：<b>${esc(obj ? obj.name : '全厂视图')}</b>${selCnt ? ` · 已选 <b>${selCnt}</b> 个测点` : ''}</span>`
        + `<button type="button" class="btn btn-sm" id="btnCopilotExpandFull" style="padding:2px 7px;font-size:11px">全屏工作台 ↗</button>`;
      const btn = $('btnCopilotExpandFull');
      if (btn) btn.onclick = () => { closeCopilot(); switchView('view_ai'); };
    }

    async function openSession(sid) {
      const data = await api(`/api/v1/ai/sessions/${encodeURIComponent(sid)}`);
      st.sessionId = data.session.id;
      if (data.session.object_id) st.overrideObjectId = data.session.object_id;
      st.messages = data.messages || [];
      renderWorkbenchChrome();
      renderFeeds();
    }

    function startNewSession() {
      st.sessionId = '';
      st.messages = [];
      renderWorkbenchChrome();
      renderFeeds();
    }

    async function sendMessage(text, extraCtx = null) {
      const prompt = String(text || '').trim();
      if (!prompt || st.busy) return;
      st.busy = true;
      st.messages.push({ role: 'user', content: prompt });
      renderFeeds();
      const liveCtx = getContext();
      const context = {
        object_id: extraCtx?.object_id || currentObjectId(),
        selected_point_ids: extraCtx?.selected_point_ids || liveCtx.selected_point_ids || [],
        alert_id: extraCtx?.alert_id || '',
        window_n: liveCtx.window_n || 30,
        shift: liveCtx.shift || 'ALL',
      };
      try {
        const res = await api('/api/v1/ai/chat', {
          method: 'POST',
          body: { session_id: st.sessionId || '', message: prompt, context },
        });
        st.sessionId = res.session_id;
        st.messages.push(res.message);
        st.busy = false;
        renderFeeds();
        await loadOverview();
      } catch (err) {
        st.busy = false;
        st.messages.push({
          role: 'assistant',
          content: `请求失败：${err.message || '请稍后重试'}`,
          cards: [],
          actions: [],
          tool_trace: [],
          engine_mode: 'BUILTIN',
          created_at: '',
        });
        renderFeeds();
        toast(err.message || 'AI 分析请求失败', 'err');
      }
    }

    function openCopilot(autoPrompt = '', extraCtx = null) {
      st.copilotOpen = true;
      $('aiCopilotDrawer')?.classList.add('open');
      loadOverview().then(() => {
        renderCopilotContext();
        renderFeeds();
        if (autoPrompt) sendMessage(autoPrompt, extraCtx);
        else $('aiCopilotInput')?.focus();
      });
    }

    function closeCopilot() {
      st.copilotOpen = false;
      $('aiCopilotDrawer')?.classList.remove('open');
    }

    // ==================== System Settings: AI Model Config ====================
    async function loadAiSettingsIntoForm() {
      const card = $('aiModelSettingsCard');
      if (!card) return;
      try {
        const cfg = await api('/api/v1/ai/settings');
        $('setAiProvider').value = cfg.provider || 'BUILTIN';
        $('setAiBaseUrl').value = cfg.base_url || '';
        $('setAiModelName').value = cfg.model_name || '';
        $('setAiApiKey').value = '';
        $('setAiApiKey').placeholder = cfg.has_api_key ? `已保存密钥 (${cfg.api_key_masked})，留空保持不变` : '如 sk-...（本机 Ollama 可留空）';
        $('setAiTemp').value = String(cfg.temperature ?? 0.2);
        $('setAiTimeout').value = String(cfg.timeout_sec ?? 30);
        const fs = $('aiSettingsFieldset');
        if (fs) fs.disabled = !cfg.can_edit || cfg.env_managed;
        const hint = $('aiSettingsHint');
        if (hint) {
          hint.textContent = cfg.env_managed
            ? '当前由环境变量 DQMS_AI_* 托管（只读）。'
            : (cfg.can_edit
              ? '支持云端 OpenAI 兼容接口（DeepSeek / 通义千问 / Gemini / OpenAI）或工厂内网 Ollama / vLLM；未配置时自动使用内置「统计×质量本体」引擎。'
              : '仅系统管理员可修改 AI 模型配置，当前为只读预览。');
        }
        toggleAiProviderFields();
      } catch (_) {}
    }

    function toggleAiProviderFields() {
      const isExt = $('setAiProvider')?.value === 'OPENAI_COMPATIBLE';
      const box = $('aiExternalFields');
      if (box) box.style.display = isExt ? 'block' : 'none';
    }

    function bindAll() {
      $('btnAiNewSession')?.addEventListener('click', startNewSession);
      $('aiObjSelect')?.addEventListener('change', e => {
        st.overrideObjectId = e.target.value;
        loadOverview();
      });
      $('btnAiGoSettings')?.addEventListener('click', () => switchView('view_settings'));
      $('btnOpenAiCopilot')?.addEventListener('click', () => {
        if (st.copilotOpen) closeCopilot();
        else openCopilot();
      });
      $('btnCloseAiCopilot')?.addEventListener('click', closeCopilot);
      $('btnCopilotNew')?.addEventListener('click', startNewSession);

      function wireComposer(inputId, btnId) {
        const inp = $(inputId);
        const btn = $(btnId);
        const submit = () => {
          const val = inp.value.trim();
          if (!val) return;
          inp.value = '';
          sendMessage(val);
        };
        btn?.addEventListener('click', submit);
        inp?.addEventListener('keydown', e => {
          if (e.key === 'Enter' && !e.shiftKey) {
            e.preventDefault();
            submit();
          }
        });
      }
      wireComposer('aiWorkbenchInput', 'btnAiWorkbenchSend');
      wireComposer('aiCopilotInput', 'btnAiCopilotSend');

      $('setAiProvider')?.addEventListener('change', toggleAiProviderFields);
      $('btnTestAiConn')?.addEventListener('click', async () => {
        const resEl = $('aiTestResult');
        if (resEl) resEl.textContent = '测试连通性中...';
        try {
          const r = await api('/api/v1/ai/settings/test', {
            method: 'POST',
            body: {
              provider: $('setAiProvider').value,
              base_url: $('setAiBaseUrl').value.trim(),
              model_name: $('setAiModelName').value.trim(),
              api_key: $('setAiApiKey').value.trim(),
            },
          });
          if (resEl) resEl.innerHTML = `<span style="color:${r.ok ? '#16a34a' : '#dc2626'};font-weight:700">${esc(r.message)}</span>`;
          toast(r.message, r.ok ? 'ok' : 'err');
        } catch (err) {
          if (resEl) resEl.innerHTML = `<span style="color:#dc2626">${esc(err.message)}</span>`;
          toast(err.message || '测试失败', 'err');
        }
      });
      $('btnSaveAiSettings')?.addEventListener('click', async () => {
        try {
          await api('/api/v1/ai/settings', {
            method: 'PUT',
            body: {
              provider: $('setAiProvider').value,
              base_url: $('setAiBaseUrl').value.trim(),
              model_name: $('setAiModelName').value.trim(),
              api_key: $('setAiApiKey').value.trim(),
              temperature: parseFloat($('setAiTemp').value) || 0.2,
              timeout_sec: parseInt($('setAiTimeout').value, 10) || 30,
            },
          });
          toast('AI 工作台模型配置已保存生效', 'ok');
          await loadAiSettingsIntoForm();
          if (st.overview) await loadOverview();
        } catch (err) {
          toast(err.message || '保存 AI 配置失败', 'err');
        }
      });

      // Global shortcut ⌘J / Ctrl+J toggles AI Copilot Drawer
      document.addEventListener('keydown', e => {
        if ((e.metaKey || e.ctrlKey) && e.key.toLowerCase() === 'j') {
          e.preventDefault();
          if (st.copilotOpen) closeCopilot();
          else openCopilot();
        } else if (e.key === 'Escape' && st.copilotOpen) {
          closeCopilot();
        }
      });
    }

    bindAll();

    return {
      enter: async () => {
        closeCopilot();
        await loadOverview();
        renderFeeds();
      },
      openCopilot,
      closeCopilot,
      loadAiSettingsIntoForm,
      syncContext: renderCopilotContext,
    };
  }

  global.DQMS_AI = { create: createAIWorkbench };
})(window);
