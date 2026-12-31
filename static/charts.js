/* VDQS Full-Stack SVG Chart Renderers (global unclipped hover tooltips + right-click delete/recalc support) */
(function (global) {
  'use strict';
  const esc = value => String(value ?? '').replace(/[&<>"']/g, ch =>
    ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' })[ch]);

  // Preserve sub-0.01 mm deviations and readable chart scales on machined features.
  const fineTolerance = (upper, lower) => Math.max(Math.abs(upper), Math.abs(lower)) <= 0.1;

  function cpkCellColor(cpk) {
    if (cpk === null || cpk === undefined || !isFinite(cpk)) return { bg: '#e2e8f0', fg: '#334155' };
    if (cpk >= 1.67) return { bg: '#16a34a', fg: '#ffffff' };
    if (cpk >= 1.33) return { bg: '#84cc16', fg: '#0f172a' };
    if (cpk >= 1.0) return { bg: '#facc15', fg: '#0f172a' };
    return { bg: '#ef4444', fg: '#ffffff' };
  }

  // Mini trend chart on 3D floating callout card (supports instant unclipped hover + right-click delete sample!)
  function renderMiniTrendSVG(trendList, uppTol, lowTol, pointMeta) {
    const valid = (trendList || []).filter(r => !r.is_outlier).slice(-30);
    const fine = fineTolerance(uppTol, lowTol);
    const w = 236, h = pointMeta?.chartHeight || 68;
    const padL = fine ? 32 : 26, padR = 8, padT = h < 50 ? 4 : 7, padB = h < 50 ? 4 : 10;
    if (!valid.length) return `<svg width="${w}" height="${h}" viewBox="0 0 ${w} ${h}"><text x="118" y="${h/2+3}" text-anchor="middle" font-size="10" fill="#94a3b8">暂无数据</text></svg>`;

    const vals = valid.map(r => r.val);
    const maxV = Math.max(uppTol * 1.25, ...vals, fine ? 0.005 : 0.2);
    const minV = Math.min(lowTol * 1.25, ...vals, fine ? -0.005 : -0.2);
    const span = Math.max(0.01, maxV - minV);
    const sx = i => padL + (valid.length === 1 ? (w - padL - padR) / 2 : (i / (valid.length - 1)) * (w - padL - padR));
    const sy = v => padT + ((maxV - v) / span) * (h - padT - padB);

    const hasUpper = pointMeta?.tolType !== 'UNILATERAL_LOWER';
    const hasLower = pointMeta?.tolType !== 'UNILATERAL_UPPER';
    const yUsl = sy(uppTol), yLsl = sy(lowTol), yZero = sy(0);
    const pts = valid.map((r, i) => `${sx(i).toFixed(1)},${sy(r.val).toFixed(1)}`).join(' ');
    const ptId = pointMeta ? (pointMeta.id || '') : '';
    const isPoint = !pointMeta || pointMeta.type !== 'fd';
    const activeVin = pointMeta ? (pointMeta.activeVin || '') : '';
    const evtList = Array.isArray(pointMeta?.processEvents) ? pointMeta.processEvents : [];
    const firstT = valid[0]?.time || '';
    const lastT = valid[valid.length - 1]?.time || '';
    const miniEvtLines = (evtList.length && firstT && lastT) ? evtList.map(ev => {
      if (!ev.event_time || ev.event_time < firstT || ev.event_time > lastT) return '';
      const idx = valid.findIndex(r => (r.time || '') >= ev.event_time);
      if (idx < 0) return '';
      const x = idx > 0 ? (sx(idx - 1) + sx(idx)) / 2 : sx(0);
      return `<g class="evt-marker-group">
        <line x1="${x.toFixed(1)}" y1="${padT}" x2="${x.toFixed(1)}" y2="${h - padB}" stroke="${esc(ev.color || '#007a87')}" stroke-width="1.1" stroke-dasharray="2,2"/>
        <rect class="evt-marker-hit" x="${(x - 5).toFixed(1)}" y="${padT}" width="10" height="${h - padT - padB}" fill="transparent" style="cursor:pointer"
          data-evt-time="${esc(ev.event_time)}" data-evt-type="${esc(ev.event_type_label || ev.short_label || '')}"
          data-evt-title="${esc(ev.title || '')}" data-evt-station="${esc(ev.station_code || '')}" data-evt-desc="${esc(ev.description || '')}"/>
      </g>`;
    }).join('') : '';
    let playheadLine = '';
    const dots = valid.map((r, i) => {
      const oot = r.is_oot ?? (r.val > uppTol || r.val < lowTol);
      const cx = sx(i).toFixed(1), cy = sy(r.val).toFixed(1);
      const isLast = i === valid.length - 1;
      const isActiveVin = activeVin && r.vin === activeVin;
      if (isActiveVin) {
        playheadLine = `<line x1="${cx}" y1="${padT}" x2="${cx}" y2="${h - padB}" stroke="#0284c7" stroke-width="1.3" stroke-dasharray="2,2"/>`;
      }
      return `<g class="chart-pt-group">
        ${isActiveVin ? `<circle cx="${cx}" cy="${cy}" r="5.2" fill="rgba(2,132,199,0.22)" stroke="#0284c7" stroke-width="1.3"/>` : ''}
        <circle class="chart-pt-dot" cx="${cx}" cy="${cy}" r="${isActiveVin ? 3.2 : (oot ? 2.6 : 1.9)}" fill="${isActiveVin ? '#0284c7' : (oot ? '#dc2626' : '#991b1b')}" stroke="${isLast ? '#0f172a' : 'none'}" stroke-width="0.9"/>
        <circle class="chart-pt-hit" cx="${cx}" cy="${cy}" r="6.5" fill="transparent" style="cursor:pointer"
          data-source="card" data-deletable="${isPoint && r.id ? '1' : '0'}" data-val-id="${r.id || ''}" data-point-id="${esc(ptId)}"
          data-vin="${esc(r.vin || '')}" data-val="${r.val.toFixed(3)}" data-time="${esc(r.time || '')}" data-shift="${esc(r.shift || '')}"
          data-oot="${oot ? '1' : '0'}" data-is-outlier="0" data-idx="${i + 1}" data-total="${valid.length}" data-label="Last 1 / 偏差"/>
      </g>`;
    }).join('');

    return `<svg width="${w}" height="${h}" viewBox="0 0 ${w} ${h}" class="mini-trend-svg">
      <rect x="${padL}" y="${padT}" width="${w - padL - padR}" height="${h - padT - padB}" fill="#ffffff" stroke="#cbd5e1" stroke-width="0.7"/>
      <line x1="${padL}" y1="${yZero.toFixed(1)}" x2="${w - padR}" y2="${yZero.toFixed(1)}" stroke="#22c55e" stroke-width="0.9" stroke-dasharray="2,2"/>
      <line display="${hasUpper ? 'inline' : 'none'}" x1="${padL}" y1="${yUsl.toFixed(1)}" x2="${w - padR}" y2="${yUsl.toFixed(1)}" stroke="#ef4444" stroke-width="1" stroke-dasharray="3,2"/>
      <line display="${hasLower ? 'inline' : 'none'}" x1="${padL}" y1="${yLsl.toFixed(1)}" x2="${w - padR}" y2="${yLsl.toFixed(1)}" stroke="#ef4444" stroke-width="1" stroke-dasharray="3,2"/>
      ${miniEvtLines}
      ${playheadLine}
      <text display="${hasUpper ? 'inline' : 'none'}" x="${padL - 3}" y="${(yUsl + 3).toFixed(1)}" text-anchor="end" font-size="8" fill="#ef4444">${uppTol.toFixed(fine?3:1)}</text>
      <text display="${h < 50 ? 'none' : 'inline'}" x="${padL - 3}" y="${(yZero + 3).toFixed(1)}" text-anchor="end" font-size="8" fill="#64748b">0.0</text>
      <text display="${hasLower ? 'inline' : 'none'}" x="${padL - 3}" y="${(yLsl + 3).toFixed(1)}" text-anchor="end" font-size="8" fill="#ef4444">${lowTol.toFixed(fine?3:1)}</text>
      <polyline fill="none" stroke="#b91c1c" stroke-width="1.25" points="${pts}"/>
      ${dots}
    </svg>`;
  }

  // Full 6-Pack SVG renderer (hover tooltip + right-click delete sample + ECN/Process Event markers + Drift Forecast!)
  function renderSixPackHTML(meta, records, spc, targetType, toleranceChanges, processEvents, driftForecast) {
    const valid = (records || []).filter(r => !r.is_outlier && !r.is_revoked && !r.is_superseded);
    if (!spc.n) return '<div class="card">当前范围无有效样本，无法计算过程能力。已剔除的样本可从三维测点卡恢复。</div>';
    const hasUpper = meta.tol_type !== 'UNILATERAL_LOWER';
    const hasLower = meta.tol_type !== 'UNILATERAL_UPPER';
    const upp = meta.upp_tol, low = meta.low_tol;
    const fine = fineTolerance(upp, low);
    const margin = fine ? Math.max(0.001, (upp-low)*0.1) : 0.08;
    const isPoint = targetType !== 'fd';
    const ecnList = Array.isArray(toleranceChanges) ? toleranceChanges : [];
    const evtList = Array.isArray(processEvents) ? processEvents : [];
    const fcObj = (driftForecast && driftForecast.available) ? driftForecast : null;

    function fmtTolBand(lo, hi, ttype) {
      const digits = fineTolerance(hi, lo) ? 3 : 2;
      if (ttype === 'UNILATERAL_UPPER') return `≤ ${hi >= 0 ? '+' : ''}${Number(hi).toFixed(digits)}`;
      if (ttype === 'UNILATERAL_LOWER') return `≥ ${lo >= 0 ? '+' : ''}${Number(lo).toFixed(digits)}`;
      return `[${Number(lo).toFixed(digits)}, ${hi >= 0 ? '+' : ''}${Number(hi).toFixed(digits)}]`;
    }

    function buildEcnMarkers(recList, sx, pT, h, pB) {
      if (!ecnList.length || !recList.length) return '';
      const firstT = recList[0].measure_time || '';
      const lastT = recList[recList.length - 1].measure_time || '';
      if (!firstT || !lastT) return '';
      const out = [];
      for (const ch of ecnList) {
        const eff = ch.effective_at || '';
        if (!eff || eff <= firstT || eff > lastT) continue;
        const idx = recList.findIndex(r => (r.measure_time || '') >= eff);
        if (idx < 0) continue;
        const x = idx > 0 ? (sx(idx - 1) + sx(idx)) / 2 : sx(0);
        const prevTxt = fmtTolBand(ch.prev_low_tol, ch.prev_upp_tol, ch.prev_tol_type);
        const nextTxt = fmtTolBand(ch.low_tol, ch.upp_tol, ch.tol_type);
        out.push(`<g class="ecn-marker-group">
          <line x1="${x.toFixed(1)}" y1="${pT}" x2="${x.toFixed(1)}" y2="${h - pB}" stroke="#d97706" stroke-width="1.5" stroke-dasharray="4,2"/>
          <rect x="${(x - 16).toFixed(1)}" y="${pT + 2}" width="32" height="13" rx="3" fill="#fef3c7" stroke="#d97706" stroke-width="0.9"/>
          <text x="${x.toFixed(1)}" y="${pT + 11.2}" text-anchor="middle" font-size="8.5" font-weight="700" fill="#92400e">ECN</text>
          <rect class="ecn-marker-hit" x="${(x - 10).toFixed(1)}" y="${pT}" width="20" height="${h - pT - pB}" fill="transparent" style="cursor:pointer"
            data-ecn-time="${esc(eff)}" data-ecn-prev="${esc(prevTxt)}" data-ecn-next="${esc(nextTxt)}"
            data-ecn-reason="${esc(ch.reason || '')}" data-ecn-op="${esc(ch.operator || '')}"/>
        </g>`);
      }
      return out.join('');
    }

    function buildProcessEventMarkers(recList, sx, pT, h, pB) {
      if (!evtList.length || !recList.length) return '';
      const firstT = recList[0].measure_time || '';
      const lastT = recList[recList.length - 1].measure_time || '';
      if (!firstT || !lastT) return '';
      const out = [];
      let lastEvtX = -999;
      let lane = 0;
      for (const ev of evtList) {
        const et = ev.event_time || '';
        if (!et || et < firstT || et > lastT) continue;
        const idx = recList.findIndex(r => (r.measure_time || '') >= et);
        if (idx < 0) continue;
        const x = idx > 0 ? (sx(idx - 1) + sx(idx)) / 2 : sx(0);
        if (x - lastEvtX < 40) lane = (lane + 1) % 3;
        else lane = 0;
        lastEvtX = x;
        const col = ev.color || '#007a87';
        const tag = (ev.short_label || 'EVT').slice(0, 4);
        const pillY = h - pB - 15 - lane * 15;
        out.push(`<g class="evt-marker-group">
          <line x1="${x.toFixed(1)}" y1="${pT}" x2="${x.toFixed(1)}" y2="${h - pB}" stroke="${esc(col)}" stroke-width="1.35" stroke-dasharray="3,2"/>
          <rect x="${(x - 18).toFixed(1)}" y="${pillY.toFixed(1)}" width="36" height="13" rx="2" fill="${esc(col)}" fill-opacity="0.92"/>
          <text x="${x.toFixed(1)}" y="${(pillY + 9.2).toFixed(1)}" text-anchor="middle" font-size="8" font-weight="700" fill="#ffffff">${esc(tag)}</text>
          <rect class="evt-marker-hit" x="${(x - 10).toFixed(1)}" y="${pT}" width="20" height="${h - pT - pB}" fill="transparent" style="cursor:pointer"
            data-evt-time="${esc(et)}" data-evt-type="${esc(ev.event_type_label || ev.short_label || '')}"
            data-evt-title="${esc(ev.title || '')}" data-evt-station="${esc(ev.station_code || '')}" data-evt-desc="${esc(ev.description || '')}"/>
        </g>`);
      }
      return out.join('');
    }

    function buildLineSvg(recList, series, lines, highlightArr, labelName, deletable, showEcn, showForecast) {
      const w = 420, h = 195, pL = 44, pR = fine ? 72 : 54, pT = 16, pB = 26;
      if (!series.length) return `<svg viewBox="0 0 ${w} ${h}" class="sixpack-svg"><text x="210" y="95" text-anchor="middle" fill="#94a3b8">无有效样本</text></svg>`;
      const fcSeries = (showForecast && fcObj && fcObj.risk_level !== 'STABLE' && Array.isArray(fcObj.forecast_vals)) ? fcObj.forecast_vals.slice(0, 5) : [];
      const allY = [...series, ...fcSeries, ...lines.map(l => l.v)];
      const maxY = Math.max(...allY) + margin;
      const minY = Math.min(...allY) - margin;
      const span = Math.max(0.01, maxY - minY);
      const totalSlots = series.length + fcSeries.length;
      const sx = i => pL + (totalSlots <= 1 ? (w - pL - pR) / 2 : (i / (totalSlots - 1)) * (w - pL - pR));
      const sy = v => pT + ((maxY - v) / span) * (h - pT - pB);

      const gridLines = [0, 0.25, 0.5, 0.75, 1].map(f => {
        const y = pT + f * (h - pT - pB);
        const val = maxY - f * span;
        return `<line x1="${pL}" y1="${y.toFixed(1)}" x2="${w - pR}" y2="${y.toFixed(1)}" stroke="#f1f5f9"/>
                <text x="${pL - 5}" y="${(y + 3).toFixed(1)}" text-anchor="end" font-size="9.5" fill="#64748b">${val.toFixed(fine?3:2)}</text>`;
      }).join('');

      const usedLabelYs = [];
      const refLines = lines.map(l => {
        const y = sy(l.v);
        let ly = y + 3;
        while (usedLabelYs.some(prev => Math.abs(prev - ly) < 9.5)) ly += 9.5;
        usedLabelYs.push(ly);
        return `<line x1="${pL}" y1="${y.toFixed(1)}" x2="${w - pR}" y2="${y.toFixed(1)}" stroke="${l.color}" stroke-width="1.2" stroke-dasharray="${l.dash || ''}"/>
                <text x="${w - pR + 4}" y="${ly.toFixed(1)}" font-size="9" font-weight="600" fill="${l.color}">${l.label}=${l.v.toFixed(fine?3:2)}</text>`;
      }).join('');

      const poly = series.map((v, i) => `${sx(i).toFixed(1)},${sy(v).toFixed(1)}`).join(' ');
      const dots = series.map((v, i) => {
        const bad = highlightArr && highlightArr[i];
        const rec = recList[i] || {};
        const oot = deletable && rec.is_oot;
        const cx = sx(i).toFixed(1), cy = sy(v).toFixed(1);
        const shape = bad
          ? `<rect class="chart-pt-dot" x="${(sx(i) - 3.5).toFixed(1)}" y="${(sy(v) - 3.5).toFixed(1)}" width="7" height="7" fill="#dc2626" stroke="#fff"/>`
          : `<circle class="chart-pt-dot" cx="${cx}" cy="${cy}" r="3.0" fill="#1d4ed8"/>`;
        return `<g class="chart-pt-group">
          ${shape}
          <circle class="chart-pt-hit" cx="${cx}" cy="${cy}" r="7.5" fill="transparent" style="cursor:pointer"
            data-source="sixpack" data-deletable="${deletable && rec.id ? '1' : '0'}" data-val-id="${rec.id || ''}"
            data-vin="${esc(rec.vin || '')}" data-val="${v.toFixed(3)}" data-time="${esc(rec.measure_time || '')}" data-shift="${esc(rec.shift || '')}"
            data-oot="${oot || bad ? '1' : '0'}" data-is-outlier="0" data-nelson="${bad ? '1' : '0'}"
            data-idx="${i + 1}" data-total="${series.length}" data-label="${esc(labelName)}"/>
        </g>`;
      }).join('');

      const ecnMarkers = showEcn ? buildEcnMarkers(recList, sx, pT, h, pB) : '';
      const evtMarkers = showEcn ? buildProcessEventMarkers(recList, sx, pT, h, pB) : '';
      const fcPoly = fcSeries.length ? `<polyline fill="none" stroke="#d97706" stroke-width="1.6" stroke-dasharray="4,3" points="${[`${sx(series.length - 1).toFixed(1)},${sy(series[series.length - 1]).toFixed(1)}`, ...fcSeries.map((v, k) => `${sx(series.length + k).toFixed(1)},${sy(v).toFixed(1)}`)].join(' ')}"/>` : '';
      return `<svg viewBox="0 0 ${w} ${h}" class="sixpack-svg">
        <rect x="${pL}" y="${pT}" width="${w - pL - pR}" height="${h - pT - pB}" fill="#fff" stroke="#cbd5e1"/>
        ${gridLines}${refLines}${ecnMarkers}${evtMarkers}
        <polyline fill="none" stroke="#2563eb" stroke-width="1.6" points="${poly}"/>
        ${fcPoly}
        ${dots}
        <text x="${w / 2}" y="${h - 6}" text-anchor="middle" font-size="9.5" fill="#64748b">样本序列 (N=${series.length}${fcSeries.length ? ` + 虚线外推 ${fcSeries.length} 台` : ''}${deletable ? ' · 悬停看偏差 · 右键可剔除重算' : ''})</text>
      </svg>`;
    }

    const iSvg = buildLineSvg(
      valid,
      valid.map(r => r.val),
      [
        { v: spc.ucl_i, label: 'UCL', color: '#dc2626', dash: '4,2' },
        { v: spc.mean, label: 'CL', color: '#16a34a' },
        { v: spc.lcl_i, label: 'LCL', color: '#dc2626', dash: '4,2' },
        { v: upp, label: 'USL', color: '#9333ea', dash: '2,2' },
        { v: low, label: 'LSL', color: '#9333ea', dash: '2,2' }
      ].filter(l => (hasUpper || l.label !== 'USL') && (hasLower || l.label !== 'LSL')),
      spc.nelson_violations,
      'Last 1 / 单值偏差',
      isPoint,
      true,
      true
    );

    const mrSvg = buildLineSvg(
      valid.slice(1),
      spc.mr_values || [],
      [
        { v: spc.ucl_mr, label: 'UCL', color: '#dc2626', dash: '4,2' },
        { v: spc.mr_bar, label: 'MR̄', color: '#16a34a' },
        { v: 0, label: 'LCL', color: '#64748b', dash: '2,2' }
      ],
      (spc.mr_values || []).map(v => v > spc.ucl_mr),
      '移动极差 MR',
      false,
      false
    );

    const lastRecs = (records || []).slice(-25);
    const runSvg = (() => {
      const w = 420, h = 195, pL = 44, pR = 44, pT = 16, pB = 26;
      const vals = lastRecs.map(r => r.val);
      const maxY = Math.max(upp * 1.15, ...vals, fine ? 0 : 0.1) + (fine?margin:0.05);
      const minY = Math.min(low * 1.15, ...vals, fine ? 0 : -0.1) - (fine?margin:0.05);
      const span = Math.max(0.01, maxY - minY);
      const sx = i => pL + (lastRecs.length <= 1 ? (w - pL - pR) / 2 : (i / (lastRecs.length - 1)) * (w - pL - pR));
      const sy = v => pT + ((maxY - v) / span) * (h - pT - pB);
      const yU = sy(upp), yL = sy(low), y0 = sy(0);
      const dots = lastRecs.map((r, i) => {
        const cx = sx(i).toFixed(1), cy = sy(r.val).toFixed(1);
        const oot = r.is_oot;
        const col = r.is_outlier ? '#94a3b8' : (oot ? '#dc2626' : '#0f766e');
        return `<g class="chart-pt-group">
          <line x1="${cx}" y1="${y0.toFixed(1)}" x2="${cx}" y2="${cy}" stroke="${col}" stroke-width="1.2" opacity="0.5"/>
          <circle class="chart-pt-dot" cx="${cx}" cy="${cy}" r="${r.is_outlier ? 4.4 : 3.6}" fill="${r.is_outlier ? '#ffffff' : col}" stroke="${col}" stroke-width="1.8"/>
          <circle class="chart-pt-hit" cx="${cx}" cy="${cy}" r="8" fill="transparent" style="cursor:pointer"
            data-source="sixpack" data-deletable="${isPoint && r.id ? '1' : '0'}" data-val-id="${r.id || ''}"
            data-vin="${esc(r.vin || '')}" data-val="${r.val.toFixed(3)}" data-time="${esc(r.measure_time || '')}" data-shift="${esc(r.shift || '')}"
            data-oot="${oot ? '1' : '0'}" data-is-outlier="${r.is_outlier ? '1' : '0'}"
            data-idx="${i + 1}" data-total="${lastRecs.length}" data-label="Last 1 / 偏差"/>
        </g>`;
      }).join('');
      const runEcnMarkers = buildEcnMarkers(lastRecs, sx, pT, h, pB);
      return `<svg viewBox="0 0 ${w} ${h}" class="sixpack-svg">
        <rect x="${pL}" y="${pT}" width="${w - pL - pR}" height="${h - pT - pB}" fill="#fff" stroke="#cbd5e1"/>
        <line x1="${pL}" y1="${y0.toFixed(1)}" x2="${w - pR}" y2="${y0.toFixed(1)}" stroke="#16a34a" stroke-dasharray="2,2"/>
        <line display="${hasUpper ? 'inline' : 'none'}" x1="${pL}" y1="${yU.toFixed(1)}" x2="${w - pR}" y2="${yU.toFixed(1)}" stroke="#ef4444" stroke-dasharray="4,2"/>
        <line display="${hasLower ? 'inline' : 'none'}" x1="${pL}" y1="${yL.toFixed(1)}" x2="${w - pR}" y2="${yL.toFixed(1)}" stroke="#ef4444" stroke-dasharray="4,2"/>
        ${runEcnMarkers}
        <text display="${hasUpper ? 'inline' : 'none'}" x="${w - pR + 4}" y="${(yU + 3).toFixed(1)}" font-size="9" fill="#ef4444">USL</text>
        <text display="${hasLower ? 'inline' : 'none'}" x="${w - pR + 4}" y="${(yL + 3).toFixed(1)}" font-size="9" fill="#ef4444">LSL</text>
        ${dots}
        <text x="${w / 2}" y="${h - 6}" text-anchor="middle" font-size="9.5" fill="#64748b">最近 ${lastRecs.length} 件样本偏差（悬停查看 Last 1 · 右键可删除/恢复样本重算）</text>
      </svg>`;
    })();

    const histSvg = (() => {
      const w = 420, h = 195, pL = 40, pR = 20, pT = 22, pB = 26;
      const xs = valid.map(r => r.val);
      if (!xs.length) return '';
      const minX = Math.min(low * 1.2, spc.min - (fine?margin:0.15)), maxX = Math.max(upp * 1.2, spc.max + (fine?margin:0.15));
      const span = Math.max(fine?0.001:0.05, maxX - minX);
      const bins = 11, bw = span / bins;
      const counts = new Array(bins).fill(0);
      xs.forEach(x => { counts[Math.min(bins - 1, Math.max(0, Math.floor((x - minX) / bw)))]++; });
      const maxC = Math.max(1, ...counts);
      const sx = x => pL + ((x - minX) / span) * (w - pL - pR);
      const sy = c => h - pB - (c / (maxC * 1.22)) * (h - pT - pB);
      const bars = counts.map((c, i) => {
        const bx = sx(minX + i * bw), barW = Math.max(2, sx(minX + (i + 1) * bw) - bx - 1.5), by = sy(c);
        return `<rect x="${bx.toFixed(1)}" y="${by.toFixed(1)}" width="${barW.toFixed(1)}" height="${(h - pB - by).toFixed(1)}" fill="#93c5fd" stroke="#2563eb" stroke-width="0.8"/>`;
      }).join('');
      function pdfPoly(sigma, color, dash) {
        if (!sigma || sigma <= 1e-6) return '';
        const pts = [];
        for (let k = 0; k <= 50; k++) {
          const x = minX + (k / 50) * span;
          const dens = (1 / (sigma * Math.sqrt(2 * Math.PI))) * Math.exp(-0.5 * Math.pow((x - spc.mean) / sigma, 2));
          pts.push(`${sx(x).toFixed(1)},${sy(dens * xs.length * bw).toFixed(1)}`);
        }
        return `<polyline fill="none" stroke="${color}" stroke-width="1.7" stroke-dasharray="${dash}" points="${pts.join(' ')}"/>`;
      }
      return `<svg viewBox="0 0 ${w} ${h}" class="sixpack-svg">
        <rect x="${pL}" y="${pT}" width="${w - pL - pR}" height="${h - pT - pB}" fill="#fff" stroke="#cbd5e1"/>
        ${bars}${pdfPoly(spc.std_overall, '#0f172a', '')}${pdfPoly(spc.std_within, '#dc2626', '4,2')}
        <line display="${hasLower ? 'inline' : 'none'}" x1="${sx(low).toFixed(1)}" y1="${pT}" x2="${sx(low).toFixed(1)}" y2="${h - pB}" stroke="#dc2626" stroke-width="1.4" stroke-dasharray="3,2"/>
        <line display="${hasUpper ? 'inline' : 'none'}" x1="${sx(upp).toFixed(1)}" y1="${pT}" x2="${sx(upp).toFixed(1)}" y2="${h - pB}" stroke="#dc2626" stroke-width="1.4" stroke-dasharray="3,2"/>
        <text display="${hasLower ? 'inline' : 'none'}" x="${sx(low).toFixed(1)}" y="${pT - 5}" text-anchor="middle" font-size="9" font-weight="600" fill="#dc2626">LSL</text>
        <text display="${hasUpper ? 'inline' : 'none'}" x="${sx(upp).toFixed(1)}" y="${pT - 5}" text-anchor="middle" font-size="9" font-weight="600" fill="#dc2626">USL</text>
        <text x="${pL + 6}" y="${pT + 12}" font-size="9" fill="#0f172a">— Overall</text>
        <text x="${pL + 62}" y="${pT + 12}" font-size="9" fill="#dc2626">-- Within</text>
      </svg>`;
    })();

    const qqSvg = (() => {
      const w = 420, h = 195, pL = 44, pR = 24, pT = 20, pB = 26;
      const pts = spc.qq_points || [];
      if (!pts.length) return '';
      const minX = Math.min(...pts.map(p => p.val)) - 0.1, maxX = Math.max(...pts.map(p => p.val)) + 0.1;
      const sx = x => pL + ((x - minX) / Math.max(0.01, maxX - minX)) * (w - pL - pR);
      const sy = z => pT + ((2.6 - z) / 5.2) * (h - pT - pB);
      const xA = spc.mean - 2.3 * spc.std_overall, xB = spc.mean + 2.3 * spc.std_overall;
      const dots = pts.map(p => `<circle cx="${sx(p.val).toFixed(1)}" cy="${sy(p.z_exp).toFixed(1)}" r="2.8" fill="#1d4ed8"/>`).join('');
      return `<svg viewBox="0 0 ${w} ${h}" class="sixpack-svg">
        <rect x="${pL}" y="${pT}" width="${w - pL - pR}" height="${h - pT - pB}" fill="#fff" stroke="#cbd5e1"/>
        <line x1="${sx(xA).toFixed(1)}" y1="${sy(-2.3).toFixed(1)}" x2="${sx(xB).toFixed(1)}" y2="${sy(2.3).toFixed(1)}" stroke="#dc2626" stroke-width="1.3"/>
        ${dots}
        <text x="${pL + 8}" y="${pT + 14}" font-size="10" font-weight="600" fill="#0f172a">AD = ${spc.ad_stat.toFixed(3)} | P-Value = ${spc.ad_p_value.toFixed(3)} (${spc.ad_p_value >= 0.05 ? '符合正态' : '偏离正态'})</text>
      </svg>`;
    })();

    const fmt = v => (v === null || v === undefined || !isFinite(v)) ? 'N/A' : v.toFixed(3);
    const cpkSty = cpkCellColor(spc.cpk), ppkSty = cpkCellColor(spc.ppk);
    const capCard = `
      <div class="cap-card-grid">
        <div class="cap-block">
          <div class="cap-sub-title">Within (短期组内)</div>
          <div class="cap-kv"><span>StDev(Within)</span><b>${spc.std_within.toFixed(4)}</b></div>
          <div class="cap-kv"><span>Cp</span><b>${fmt(spc.cp)}</b></div>
          <div class="cap-kv"><span>Cpk</span><b class="cap-pill" style="background:${cpkSty.bg};color:${cpkSty.fg}">${fmt(spc.cpk)}</b></div>
        </div>
        <div class="cap-block">
          <div class="cap-sub-title">Overall (长期整体)</div>
          <div class="cap-kv"><span>StDev(Overall)</span><b>${spc.std_overall.toFixed(4)}</b></div>
          <div class="cap-kv"><span>Pp</span><b>${fmt(spc.pp)}</b></div>
          <div class="cap-kv"><span>Ppk</span><b class="cap-pill" style="background:${ppkSty.bg};color:${ppkSty.fg}">${fmt(spc.ppk)}</b></div>
        </div>
        <div class="cap-block cap-full">
          <div class="cap-kv-row">
            <span>公差: <b>${!hasLower ? '≤' + upp : !hasUpper ? '≥' + low : '[' + low + ', ' + upp + ']'}</b></span>
            <span>Mean: <b>${spc.mean >= 0 ? '+' : ''}${spc.mean.toFixed(3)}</b></span>
            <span>6σ: <b>${spc.six_sigma.toFixed(3)}</b></span>
            <span>合格率: <b>${spc.pass_rate.toFixed(1)}%</b></span>
            <span>实测PPM: <b>${spc.ppm_observed.toLocaleString()}</b></span>
            <span>预期PPM: <b>${spc.ppm_expected.toLocaleString()}</b></span>
          </div>
          ${spc.small_sample_warning ? `<div class="nelson-alert" style="background:#fefce8;color:#854d0e;border-color:#fde047">⚠ 样本量提示：当前有效样本 N=${spc.n} &lt; 25，能力指数仅供参考</div>` : ''}
          ${(spc.nelson_flags && spc.nelson_flags.length) ? `<div class="nelson-alert">Nelson 判异命中: ${spc.nelson_flags.join(' ｜ ')}</div>` : `<div class="nelson-ok">未触发 Nelson 统计判异规则 (过程受控)</div>`}
          ${(fcObj && fcObj.risk_level !== 'STABLE' && fcObj.risk_level !== 'INSUFFICIENT') ? `<div class="nelson-alert" style="margin-top:4px;background:#fffbeb;color:#92400e;border-color:#f59e0b">趋势外推预警：${esc(fcObj.summary)} (R²=${fcObj.r_squared})</div>` : ''}
        </div>
      </div>`;

    // ECN tolerance change detail card (ONLY displayed when this point actually has ECN tolerance change history)
    const firstT = valid.length ? (valid[0].measure_time || '') : '';
    const lastT = valid.length ? (valid[valid.length - 1].measure_time || '') : '';
    const ecnDetailHtml = ecnList.length ? `
      <div class="card" style="margin-top:12px;background:#fffbeb;border-color:#fde68a;padding:10px 12px">
        <div style="display:flex;justify-content:space-between;align-items:center;margin-bottom:6px;flex-wrap:wrap;gap:6px">
          <b style="font-size:12px;color:#92400e">📋 公差变更 (ECN) 明细记录（共 ${ecnList.length} 次变更 · 趋势图已按当前生效公差统一核算并标注节点）</b>
        </div>
        <table class="data-table" style="background:#fff;border-radius:5px;overflow:hidden">
          <thead><tr><th>生效时间</th><th>变更前公差 (mm)</th><th>变更后公差 (mm)</th><th>变更原因 / ECN 单号</th><th>操作人</th><th>窗口位置</th></tr></thead>
          <tbody>
            ${[...ecnList].reverse().map(ch => {
              const inWin = firstT && lastT && ch.effective_at > firstT && ch.effective_at <= lastT;
              return `<tr>
                <td class="mono">${esc(ch.effective_at)}</td>
                <td class="mono" style="color:#64748b">${esc(fmtTolBand(ch.prev_low_tol, ch.prev_upp_tol, ch.prev_tol_type))}</td>
                <td class="mono" style="color:#b45309;font-weight:700">${esc(fmtTolBand(ch.low_tol, ch.upp_tol, ch.tol_type))}</td>
                <td>${esc(ch.reason)}</td>
                <td class="mono">${esc(ch.operator)}</td>
                <td>${inWin ? '<span class="badge badge-yellow">当前窗口内（已标竖线）</span>' : '<span class="badge badge-gray">窗口外历史</span>'}</td>
              </tr>`;
            }).join('')}
          </tbody>
        </table>
      </div>` : '';

    return `
      <div class="sixpack-grid">
        <div class="sp-panel"><div class="sp-head">1. I Chart（单值控制图 · 右键样本可剔除重算）</div>${iSvg}</div>
        <div class="sp-panel"><div class="sp-head">4. Capability Histogram（能力分布直方图）</div>${histSvg}</div>
        <div class="sp-panel"><div class="sp-head">2. Moving Range Chart（移动极差控制图）</div>${mrSvg}</div>
        <div class="sp-panel"><div class="sp-head">5. Normal Probability Plot（正态概率 Q-Q 图）</div>${qqSvg}</div>
        <div class="sp-panel"><div class="sp-head">3. Last 25 Observations（悬停看 Last 1 · 右键可删除/恢复样本）</div>${runSvg}</div>
        <div class="sp-panel"><div class="sp-head">6. Capability Indices（后端 AIAG-VDA 核算卡）</div>${capCard}</div>
      </div>${ecnDetailHtml}`;
  }

  // #3 Before vs After Dual-Period Distribution Comparison Chart
  function renderBeforeAfterHTML(ba, upp, low, type) {
    const hasUpper = type !== 'UNILATERAL_LOWER';
    const hasLower = type !== 'UNILATERAL_UPPER';
    if (!ba || !ba.before_spc || !ba.after_spc) {
      return '<div style="font-size:12px;color:#64748b;padding:10px">有效样本不足（需 ≥ 4 台车），暂无法生成调模前后对比图。</div>';
    }
    const bS = ba.before_spc, aS = ba.after_spc;
    const allV = [...(ba.before_vals || []), ...(ba.after_vals || []), upp, low];
    const minX = Math.min(...allV) - 0.18;
    const maxX = Math.max(...allV) + 0.18;
    const W = 540, H = 165, padL = 32, padR = 16, padT = 18, padB = 26;
    const pw = W - padL - padR, ph = H - padT - padB;
    const sx = v => padL + ((v - minX) / (maxX - minX || 1)) * pw;

    const bins = 12;
    const step = (maxX - minX) / bins || 0.1;
    const countBins = arr => {
      const cnt = new Array(bins).fill(0);
      arr.forEach(v => {
        const idx = Math.max(0, Math.min(bins - 1, Math.floor((v - minX) / step)));
        cnt[idx]++;
      });
      return cnt;
    };
    const bCnt = countBins(ba.before_vals || []);
    const aCnt = countBins(ba.after_vals || []);
    const maxC = Math.max(1, ...bCnt, ...aCnt);
    const barW = pw / bins;

    let bars = '';
    for (let i = 0; i < bins; i++) {
      const bh = (bCnt[i] / maxC) * ph * 0.85;
      const ah = (aCnt[i] / maxC) * ph * 0.85;
      bars += `<rect x="${(padL + i * barW + 1).toFixed(1)}" y="${(padT + ph - bh).toFixed(1)}" width="${Math.max(2, barW * 0.46).toFixed(1)}" height="${bh.toFixed(1)}" fill="rgba(100,116,139,0.45)" stroke="#64748b" stroke-width="0.6"/>`;
      bars += `<rect x="${(padL + i * barW + barW * 0.48).toFixed(1)}" y="${(padT + ph - ah).toFixed(1)}" width="${Math.max(2, barW * 0.46).toFixed(1)}" height="${ah.toFixed(1)}" fill="rgba(16,185,129,0.52)" stroke="#059669" stroke-width="0.6"/>`;
    }

    const curvePath = (mean, std, n, color) => {
      if (!std || std < 1e-6) return '';
      const pts = [];
      for (let i = 0; i <= 50; i++) {
        const xv = minX + (maxX - minX) * (i / 50);
        const dens = Math.exp(-0.5 * Math.pow((xv - mean) / std, 2)) / (std * Math.sqrt(2 * Math.PI));
        const freq = dens * n * step;
        const yv = padT + ph - Math.min(ph, (freq / maxC) * ph * 0.85);
        pts.push(`${i === 0 ? 'M' : 'L'}${sx(xv).toFixed(1)},${yv.toFixed(1)}`);
      }
      return `<path d="${pts.join(' ')}" fill="none" stroke="${color}" stroke-width="2"/>`;
    };

    const svg = `
      <svg viewBox="0 0 ${W} ${H}" width="100%" height="${H}" style="display:block;background:#fff;border:1px solid #e2e8f0;border-radius:6px">
        <line display="${hasLower ? 'inline' : 'none'}" x1="${sx(low).toFixed(1)}" y1="${padT}" x2="${sx(low).toFixed(1)}" y2="${padT + ph}" stroke="#dc2626" stroke-dasharray="3,2"/>
        <line display="${hasUpper ? 'inline' : 'none'}" x1="${sx(upp).toFixed(1)}" y1="${padT}" x2="${sx(upp).toFixed(1)}" y2="${padT + ph}" stroke="#dc2626" stroke-dasharray="3,2"/>
        <line x1="${sx(0).toFixed(1)}" y1="${padT}" x2="${sx(0).toFixed(1)}" y2="${padT + ph}" stroke="#16a34a" stroke-dasharray="2,2" opacity="0.6"/>
        ${bars}
        ${curvePath(bS.mean, bS.std_overall, bS.n, '#475569')}
        ${curvePath(aS.mean, aS.std_overall, aS.n, '#059669')}
        <line x1="${sx(bS.mean).toFixed(1)}" y1="${padT}" x2="${sx(bS.mean).toFixed(1)}" y2="${padT + ph}" stroke="#475569" stroke-width="1.3" stroke-dasharray="2,2"/>
        <line x1="${sx(aS.mean).toFixed(1)}" y1="${padT}" x2="${sx(aS.mean).toFixed(1)}" y2="${padT + ph}" stroke="#059669" stroke-width="1.6"/>
        <text display="${hasLower ? 'inline' : 'none'}" x="${sx(low).toFixed(1)}" y="${H - 8}" font-size="9" fill="#dc2626" text-anchor="middle">LSL ${low}</text>
        <text display="${hasUpper ? 'inline' : 'none'}" x="${sx(upp).toFixed(1)}" y="${H - 8}" font-size="9" fill="#dc2626" text-anchor="middle">USL ${upp}</text>
        <text x="${padL}" y="12" font-size="9.5" fill="#475569" font-weight="700">■ 调模前 Before (N=${ba.before_n}, μ=${bS.mean >= 0 ? '+' : ''}${bS.mean.toFixed(3)})</text>
        <text x="${W - padR}" y="12" font-size="9.5" fill="#059669" font-weight="700" text-anchor="end">■ 调模后 After (N=${ba.after_n}, μ=${aS.mean >= 0 ? '+' : ''}${aS.mean.toFixed(3)})</text>
      </svg>`;

    const cpkGood = ba.delta_cpk !== null && ba.delta_cpk >= 0;
    const s6Good = ba.delta_6s <= 0;
    const meanGood = Math.abs(aS.mean) <= Math.abs(bS.mean);
    return `
      <div class="ba-wrap">
        <div>${svg}</div>
        <div class="ba-kpis">
          <div class="ba-kpi"><span>切分起点 VIN</span><b class="mono" style="font-size:11px">${ba.split_vin}</b></div>
          <div class="ba-kpi"><span>均值变化 ΔMean</span><b class="mono" style="color:${meanGood ? '#15803d' : '#dc2626'}">${ba.delta_mean >= 0 ? '+' : ''}${ba.delta_mean.toFixed(3)} mm</b></div>
          <div class="ba-kpi"><span>6σ 波动变化 Δ6σ</span><b class="mono" style="color:${s6Good ? '#15803d' : '#dc2626'}">${ba.delta_6s >= 0 ? '+' : ''}${ba.delta_6s.toFixed(3)} mm</b></div>
          <div class="ba-kpi"><span>能力变化 ΔCpk</span><b class="mono" style="color:${cpkGood ? '#15803d' : '#dc2626'}">${ba.delta_cpk !== null ? (ba.delta_cpk >= 0 ? '+' : '') + ba.delta_cpk.toFixed(3) : 'N/A'}</b></div>
          <div class="ba-kpi"><span>合格率变化（百分点）</span><b class="mono" style="color:${ba.delta_pass >= 0 ? '#15803d' : '#dc2626'}">${ba.delta_pass >= 0 ? '+' : ''}${ba.delta_pass.toFixed(1)}</b></div>
        </div>
      </div>`;
  }

  // #7 Multi-Point Overlay Trend Comparison Chart + Pairwise Correlation Matrix
  function renderOverlayTrendHTML(data) {
    const palette = ['#0284c7', '#dc2626', '#16a34a', '#9333ea', '#ea580c', '#0d9488'];
    const vins = data.vins || [];
    const series = data.series || [];
    if (!vins.length || !series.length) {
      return '<div style="padding:14px;color:#64748b">暂无可叠加对比的 VIN 数据</div>';
    }
    const W = 760, H = 250, padL = 44, padR = 18, padT = 18, padB = 34;
    const pw = W - padL - padR, ph = H - padT - padB;
    const allVals = [0];
    series.forEach(s => {
      allVals.push(s.upp_tol, s.low_tol);
      Object.values(s.values_by_vin || {}).forEach(v => allVals.push(v));
    });
    const minY = Math.min(...allVals) - 0.15;
    const maxY = Math.max(...allVals) + 0.15;
    const sx = i => padL + (vins.length <= 1 ? pw / 2 : (i / (vins.length - 1)) * pw);
    const sy = v => padT + ph - ((v - minY) / (maxY - minY || 1)) * ph;

    let linesHtml = '';
    let dotsHtml = '';
    series.forEach((s, si) => {
      const col = palette[si % palette.length];
      let d = '';
      vins.forEach((v, vi) => {
        if (!(v in s.values_by_vin)) return;
        const val = s.values_by_vin[v];
        const x = sx(vi), y = sy(val);
        d += (d ? 'L' : 'M') + `${x.toFixed(1)},${y.toFixed(1)}`;
        dotsHtml += `<circle cx="${x.toFixed(1)}" cy="${y.toFixed(1)}" r="3.2" fill="${col}" stroke="#fff" stroke-width="0.9"/>`;
        dotsHtml += `<circle class="chart-pt-hit" cx="${x.toFixed(1)}" cy="${y.toFixed(1)}" r="7.5" fill="transparent" data-val="${val.toFixed(3)}" data-vin="${esc(v)}" data-label="${esc(s.point_code)}" data-idx="${vi + 1}" data-total="${vins.length}" data-is-last="${vi === vins.length - 1 ? '1' : '0'}"/>`;
      });
      linesHtml += `<path d="${d}" fill="none" stroke="${col}" stroke-width="2"/>`;
    });

    const tickStep = Math.max(1, Math.ceil(vins.length / 8));
    let xTicks = '';
    for (let i = 0; i < vins.length; i += tickStep) {
      xTicks += `<text x="${sx(i).toFixed(1)}" y="${H - 10}" font-size="9" fill="#64748b" text-anchor="middle">${vins[i].slice(-6)}</text>`;
    }

    const svg = `
      <svg viewBox="0 0 ${W} ${H}" width="100%" height="${H}" style="display:block;background:#fff;border:1px solid #e2e8f0;border-radius:6px">
        <line x1="${padL}" y1="${sy(0).toFixed(1)}" x2="${W - padR}" y2="${sy(0).toFixed(1)}" stroke="#16a34a" stroke-dasharray="3,2"/>
        <text x="6" y="${(sy(0) + 3).toFixed(1)}" font-size="9" fill="#15803d">0.0</text>
        <text x="6" y="${padT + 8}" font-size="9" fill="#64748b">${maxY.toFixed(2)}</text>
        <text x="6" y="${padT + ph}" font-size="9" fill="#64748b">${minY.toFixed(2)}</text>
        ${linesHtml}
        ${dotsHtml}
        ${xTicks}
      </svg>`;

    const legend = `<div style="display:flex;flex-wrap:wrap;gap:10px;margin:8px 0">
      ${series.map((s, si) => `<span style="display:inline-flex;align-items:center;gap:5px;font-size:11.5px;background:#f8fafc;border:1px solid #e2e8f0;padding:3px 8px;border-radius:12px">
        <i style="width:10px;height:10px;border-radius:50%;background:${palette[si % palette.length]};display:inline-block"></i>
        <b class="mono">${s.point_code}</b> (${s.axis}) · Mean ${s.spc.mean == null ? '—' : s.spc.mean.toFixed(3)} · Cpk ${s.spc.cpk !== null ? s.spc.cpk.toFixed(2) : 'N/A'}
      </span>`).join('')}
    </div>`;

    const mat = data.correlation_matrix || [];
    const matHtml = `
      <div style="margin-top:10px">
        <div style="font-size:12px;font-weight:700;color:#073b52;margin-bottom:5px">皮尔逊同源相关系数矩阵 (|r| ≥ 0.70 高亮标示高度同源联动)</div>
        <table class="data-table">
          <thead><tr><th>测点编码</th>${series.map(s => `<th class="mono">${s.point_code}</th>`).join('')}</tr></thead>
          <tbody>
            ${series.map((s, i) => `<tr><td class="mono" style="font-weight:700">${s.point_code}</td>${series.map((_, j) => {
              const r = mat[i] ? mat[i][j] : null;
              if (i === j) return '<td class="mono" style="background:#f1f5f9;color:#94a3b8">1.00</td>';
              if (r === null || r === undefined) return '<td class="mono">-</td>';
              const strong = Math.abs(r) >= 0.70;
              const bg = strong ? (r > 0 ? '#f3e8ff' : '#cffafe') : '';
              const fg = strong ? (r > 0 ? '#7e22ce' : '#0e7490') : '#475569';
              return `<td class="mono" style="background:${bg};color:${fg};font-weight:${strong ? 700 : 400}">${r >= 0 ? '+' : ''}${r.toFixed(2)}</td>`;
            }).join('')}</tr>`).join('')}
          </tbody>
        </table>
      </div>`;

    return legend + svg + matHtml;
  }

  global.VDQS_CHARTS = { fineTolerance, cpkCellColor, renderMiniTrendSVG, renderSixPackHTML, renderBeforeAfterHTML, renderOverlayTrendHTML };
})(window);
