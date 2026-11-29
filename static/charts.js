/**
 * Zero-dependency SVG charts for LoanVault Pro.
 * Renders crisp dark/light aware Cashflow Bars, Category Donut, and Prepayment Burndown curves.
 */

window.VaultCharts = (() => {
  const PALETTE = ['#3b82f6', '#10b981', '#f59e0b', '#8b5cf6', '#ec4899', '#06b6d4', '#f43f5e'];

  function renderCashflowChart(el, months, fmtMoney) {
    if (!el) return;
    if (!months || !months.length) {
      el.innerHTML = '<div class="text-muted" style="padding:28px;text-align:center">No scheduled cashflows in the next 12 months.</div>';
      return;
    }
    const maxVal = Math.max(1, ...months.flatMap((m) => [m.outbound || 0, m.inbound || 0]));
    const w = 680;
    const h = 230;
    const padL = 56;
    const padR = 14;
    const padT = 18;
    const padB = 34;
    const plotW = w - padL - padR;
    const plotH = h - padT - padB;
    const step = plotW / months.length;
    const barW = Math.max(6, Math.min(18, step * 0.34));

    let gridLines = '';
    for (let i = 0; i <= 4; i++) {
      const y = padT + (plotH * i) / 4;
      const tickVal = maxVal * (1 - i / 4);
      const shortTick = tickVal >= 1e7 ? (tickVal / 1e7).toFixed(1) + 'Cr'
        : tickVal >= 1e5 ? (tickVal / 1e5).toFixed(1) + 'L'
        : tickVal >= 1e3 ? (tickVal / 1e3).toFixed(0) + 'k'
        : Math.round(tickVal);
      gridLines += `<line x1="${padL}" y1="${y}" x2="${w - padR}" y2="${y}" stroke="currentColor" stroke-opacity="0.1" />`;
      gridLines += `<text x="${padL - 8}" y="${y + 4}" text-anchor="end" font-size="10" fill="#94a3b8">${shortTick}</text>`;
    }

    let bars = '';
    months.forEach((m, idx) => {
      const cx = padL + idx * step + step / 2;
      const outH = ((m.outbound || 0) / maxVal) * plotH;
      const inH = ((m.inbound || 0) / maxVal) * plotH;
      const outY = padT + plotH - outH;
      const inY = padT + plotH - inH;
      bars += `
        <g>
          <title>${m.label} — Outbound: ${fmtMoney(m.outbound)} | Inbound: ${fmtMoney(m.inbound)}</title>
          <rect x="${cx - barW - 1}" y="${outY}" width="${barW}" height="${Math.max(1, outH)}" rx="3" fill="#f59e0b" />
          <rect x="${cx + 1}" y="${inY}" width="${barW}" height="${Math.max(1, inH)}" rx="3" fill="#10b981" />
          <text x="${cx}" y="${h - 10}" text-anchor="middle" font-size="10" fill="#94a3b8">${m.label.split(' ')[0]}</text>
        </g>`;
    });

    el.innerHTML = `
      <div style="display:flex;gap:14px;font-size:11.5px;margin-bottom:6px;color:var(--text-muted)">
        <span><span style="display:inline-block;width:10px;height:10px;border-radius:2px;background:#f59e0b;margin-right:5px"></span>Outbound EMI (Borrowed)</span>
        <span><span style="display:inline-block;width:10px;height:10px;border-radius:2px;background:#10b981;margin-right:5px"></span>Inbound EMI (Lent)</span>
      </div>
      <svg viewBox="0 0 ${w} ${h}" style="width:100%;height:auto;display:block;color:var(--text-main)">
        ${gridLines}
        ${bars}
      </svg>`;
  }

  function renderDonutChart(el, items, fmtMoney) {
    if (!el) return;
    const valid = (items || []).filter((i) => i.total > 0);
    if (!valid.length) {
      el.innerHTML = '<div class="text-muted" style="padding:28px;text-align:center">No active portfolio balances yet.</div>';
      return;
    }
    const total = valid.reduce((acc, i) => acc + i.total, 0);
    const size = 180;
    const cx = 90;
    const cy = 90;
    const r = 64;
    const circ = 2 * Math.PI * r;
    let offset = 0;

    const slices = valid.map((item, idx) => {
      const frac = item.total / total;
      const len = frac * circ;
      const color = PALETTE[idx % PALETTE.length];
      const circle = `<circle cx="${cx}" cy="${cy}" r="${r}" fill="transparent" stroke="${color}" stroke-width="24"
        stroke-dasharray="${len} ${circ - len}" stroke-dashoffset="${-offset}" transform="rotate(-90 ${cx} ${cy})">
        <title>${item.category}: ${fmtMoney(item.total)} (${(frac * 100).toFixed(1)}%)</title></circle>`;
      offset += len;
      return { ...item, color, pct: (frac * 100).toFixed(1), circle };
    });

    const legend = slices.slice(0, 6).map((s) => `
      <div style="display:flex;justify-content:space-between;align-items:center;gap:8px;font-size:12px;padding:3px 0">
        <span style="display:flex;align-items:center;gap:6px;min-width:0;overflow:hidden;text-overflow:ellipsis;white-space:nowrap">
          <span style="width:9px;height:9px;border-radius:3px;background:${s.color};flex-shrink:0"></span>
          ${s.category}
        </span>
        <span class="num" style="font-weight:700;color:var(--text-muted)">${s.pct}%</span>
      </div>`).join('');

    el.innerHTML = `
      <div style="display:flex;align-items:center;gap:16px;flex-wrap:wrap">
        <svg width="${size}" height="${size}" viewBox="0 0 ${size} ${size}" style="flex-shrink:0">
          <circle cx="${cx}" cy="${cy}" r="${r}" fill="transparent" stroke="var(--bg-elevated)" stroke-width="24"/>
          ${slices.map((s) => s.circle).join('')}
          <text x="${cx}" y="${cy - 4}" text-anchor="middle" font-size="10" fill="#94a3b8">ACTIVE BOOK</text>
          <text x="${cx}" y="${cy + 14}" text-anchor="middle" font-size="12" font-weight="700" fill="var(--text-main)">${valid.length} Types</text>
        </svg>
        <div style="flex:1;min-width:150px">${legend}</div>
      </div>`;
  }

  function renderPrepayChart(el, curve) {
    if (!el || !curve || curve.length < 2) {
      if (el) el.innerHTML = '';
      return;
    }
    const w = 540;
    const h = 190;
    const pad = 28;
    const maxP = Math.max(1, curve[curve.length - 1].period);
    const maxB = Math.max(1, ...curve.flatMap((c) => [c.baseline_balance, c.simulated_balance]));

    const pt = (p, b) => {
      const x = pad + (p / maxP) * (w - pad * 2);
      const y = h - pad - (b / maxB) * (h - pad * 2);
      return `${x.toFixed(1)},${y.toFixed(1)}`;
    };

    const basePts = curve.map((c) => pt(c.period, c.baseline_balance)).join(' ');
    const simPts = curve.map((c) => pt(c.period, c.simulated_balance)).join(' ');

    el.innerHTML = `
      <div style="display:flex;gap:16px;font-size:11.5px;margin-bottom:6px;color:var(--text-muted)">
        <span><span style="display:inline-block;width:12px;height:3px;background:#94a3b8;margin-right:5px;vertical-align:middle"></span>Current Baseline</span>
        <span><span style="display:inline-block;width:12px;height:3px;background:#10b981;margin-right:5px;vertical-align:middle"></span>With Prepayment</span>
      </div>
      <svg viewBox="0 0 ${w} ${h}" style="width:100%;height:auto;background:var(--bg-elevated);border-radius:8px;border:1px solid var(--border)">
        <line x1="${pad}" y1="${h - pad}" x2="${w - pad}" y2="${h - pad}" stroke="#334155" />
        <polyline fill="none" stroke="#94a3b8" stroke-width="2.2" stroke-dasharray="4 3" points="${basePts}" />
        <polyline fill="none" stroke="#10b981" stroke-width="2.8" points="${simPts}" />
      </svg>`;
  }

  return { renderCashflowChart, renderDonutChart, renderPrepayChart };
})();
