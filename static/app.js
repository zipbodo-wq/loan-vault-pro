/**
 * LoanVault Pro — Frontend Application Controller
 * Unified Borrowed & Lent Loan Data Store with Instant Ctrl+K Search,
 * Multi-Currency Formatting, Simulators, Document Vault & Security Controls.
 */

window.App = (() => {
  const CURR_SYMBOLS = {
    INR: '₹', USD: '$', EUR: '€', GBP: '£', AED: 'AED ',
    SGD: 'S$', AUD: 'A$', CAD: 'C$', CHF: 'CHF ', JPY: '¥',
  };

  const IS_STATIC_HOST = window.location.protocol === 'file:'
    || /\.(github\.io|vercel\.app|netlify\.app|pages\.dev)$/i.test(window.location.hostname);

  const state = {
    view: 'dashboard',
    browserMode: IS_STATIC_HOST || sessionStorage.getItem('lv_browser_mode') === '1',
    user: null,
    authMode: 'login',
    googleClientId: '',
    settings: { base_currency: 'INR', theme: 'dark', fx_rates: {}, pin_enabled: false, privacy_mask: false },
    dashboard: null,
    loans: [],
    counterparties: [],
    loanFilterDir: 'ALL',
    loanFilterCpId: null,
    activeLoan: null,
    drawerTab: 'overview',
    calMonth: new Date().toISOString().slice(0, 7),
    token: sessionStorage.getItem('lv_token') || '',
  };

  const $ = (id) => document.getElementById(id);

  function esc(val) {
    return String(val ?? '')
      .replace(/&/g, '&amp;')
      .replace(/</g, '&lt;')
      .replace(/>/g, '&gt;')
      .replace(/"/g, '&quot;')
      .replace(/'/g, '&#39;');
  }

  function toast(msg, kind = 'ok') {
    const stack = $('toastStack');
    const div = document.createElement('div');
    div.className = `toast ${kind}`;
    div.textContent = msg;
    stack.appendChild(div);
    setTimeout(() => div.remove(), 3600);
  }

  function fmtMoney(val, currency) {
    const curr = (currency || state.settings.base_currency || 'INR').toUpperCase();
    if (state.settings.privacy_mask) return `${CURR_SYMBOLS[curr] || curr + ' '}•••••`;
    const num = Number(val || 0);
    const locale = curr === 'INR' ? 'en-IN' : 'en-US';
    const decimals = curr === 'JPY' ? 0 : 2;
    const formatted = num.toLocaleString(locale, {
      minimumFractionDigits: decimals,
      maximumFractionDigits: decimals,
    });
    const sym = CURR_SYMBOLS[curr] || `${curr} `;
    return `${sym}${formatted}`;
  }

  async function api(url, opts = {}) {
    const headers = { ...(opts.headers || {}) };
    if (state.token) headers['X-Vault-Token'] = state.token;
    if (opts.body && !(opts.body instanceof FormData) && typeof opts.body !== 'string') {
      headers['Content-Type'] = 'application/json';
      opts.body = JSON.stringify(opts.body);
    }
    if (state.browserMode && window.BrowserVault) {
      try {
        return await window.BrowserVault.request(url, { ...opts, headers });
      } catch (err) {
        if (err.status === 401) {
          if (err.pin_locked) showLockScreen(true);
          else showAuthScreen(true);
        }
        throw err;
      }
    }
    let res;
    try {
      res = await fetch(url, { ...opts, headers });
    } catch (netErr) {
      $('offlineSwitchWrap')?.classList.remove('hidden');
      throw new Error(`Server offline at ${window.location.origin}. Keep launch_loan_vault.bat running or click Browser Mode below.`);
    }
    const text = await res.text();
    let data = {};
    try { data = text ? JSON.parse(text) : {}; } catch { data = { raw: text }; }
    if (res.status === 401) {
      if (data.pin_locked) showLockScreen(true);
      else showAuthScreen(true);
      throw new Error(data.error || 'Authentication required');
    }
    if (!res.ok) throw new Error(data.error || `Request failed (${res.status})`);
    return data;
  }

  function showAuthScreen(show) {
    $('authScreen').classList.toggle('open', !!show);
    if (show) {
      showLockScreen(false);
      initGoogleSignIn();
      setTimeout(() => $('authEmail')?.focus(), 80);
    }
  }

  function showLockScreen(show) {
    $('lockScreen').classList.toggle('open', !!show);
    if (show) setTimeout(() => $('unlockPinInput')?.focus(), 80);
  }

  function initGoogleSignIn() {
    const slot = $('googleBtnSlot');
    if (!slot || !state.googleClientId) return;
    if (window.google && window.google.accounts && window.google.accounts.id) {
      try {
        window.google.accounts.id.initialize({
          client_id: state.googleClientId,
          callback: handleGoogleCredential,
          auto_select: false,
          cancel_on_tap_outside: true,
        });
        slot.innerHTML = '';
        window.google.accounts.id.renderButton(slot, {
          theme: 'outline',
          size: 'large',
          type: 'standard',
          shape: 'pill',
          text: 'signin_with',
          width: 320,
        });
      } catch (e) {
        console.warn('Google GSI init notice:', e);
      }
    } else {
      setTimeout(() => {
        if ($('authScreen').classList.contains('open')) initGoogleSignIn();
      }, 600);
    }
  }

  async function handleGoogleCredential(response) {
    $('authErr').textContent = '';
    try {
      if (!response?.credential) throw new Error('Empty Google credential');
      const res = await api('/api/auth/google', {
        method: 'POST',
        body: { credential: response.credential },
      });
      state.token = res.token;
      state.user = res.user;
      sessionStorage.setItem('lv_token', res.token);
      showAuthScreen(false);
      toast(`Signed in as ${res.user.full_name}`);
      await boot();
    } catch (err) {
      $('authErr').textContent = err.message;
    }
  }

  async function signOut() {
    try { await api('/api/auth/logout', { method: 'POST', body: {} }); } catch {}
    state.token = '';
    state.user = null;
    state.loans = [];
    state.counterparties = [];
    state.dashboard = null;
    state.activeLoan = null;
    sessionStorage.removeItem('lv_token');
    $('loanDrawerBackdrop').classList.remove('open');
    if (window.google && window.google.accounts && window.google.accounts.id) {
      try { window.google.accounts.id.disableAutoSelect(); } catch {}
    }
    showAuthScreen(true);
    toast('Signed out safely. Your data stays private in your account.');
  }

  function applyUserUI() {
    const u = state.user;
    if (!u) return;
    $('sidebarUserName').textContent = u.business_name || u.full_name || 'Business Vault';
    $('sidebarUserEmail').textContent = `${u.email} · FREE`;
    const av = $('sidebarAvatar');
    if (u.avatar_url) {
      av.innerHTML = `<img src="${esc(u.avatar_url)}" alt="" />`;
    } else {
      const initials = (u.full_name || u.email || 'U').trim().slice(0, 2).toUpperCase();
      av.textContent = initials;
    }
  }

  function openModal(id) { $(id)?.classList.add('open'); }
  function closeModal(id) { $(id)?.classList.remove('open'); }

  function statusBadge(st) {
    const s = (st || 'ACTIVE').toUpperCase();
    const cls = s === 'OVERDUE' ? 'badge-overdue'
      : (s === 'CLOSED' || s === 'PAID') ? 'badge-paid'
      : s === 'FORECLOSED' ? 'badge-foreclosed'
      : 'badge-active';
    return `<span class="badge ${cls}">${esc(s)}</span>`;
  }

  function dirBadge(dir) {
    return dir === 'BORROWED'
      ? '<span class="badge badge-borrowed">BORROWED</span>'
      : '<span class="badge badge-lent">LENT</span>';
  }

  // ------------------------------------------------------------------
  // Navigation & Boot
  // ------------------------------------------------------------------
  async function boot() {
    try {
      const auth = await api('/api/auth/status');
      state.googleClientId = auth.google_client_id || '';
      if (!auth.authenticated) {
        state.user = null;
        showAuthScreen(true);
        return;
      }
      state.user = auth.user;
      applyUserUI();
      showAuthScreen(false);
      $('lockOwnerTitle').textContent = auth.owner_name || auth.user?.business_name || 'LoanVault Pro';
      if (auth.pin_locked) {
        showLockScreen(true);
        return;
      }
      showLockScreen(false);
      await loadAllCore();
      const net = await api('/api/network-info');
      $('lanUrlText').textContent = state.browserMode ? 'Saved in Browser Storage (Export JSON to transfer PCs)' : (net.lan_url || net.local_url);
      if ($('storageModeBadge')) {
        $('storageModeBadge').textContent = state.browserMode ? 'Browser Mode' : 'SQLite Server';
      }
    } catch (err) {
      if (!err.message.includes('Authentication') && !err.message.includes('PIN')) {
        $('authErr').textContent = err.message;
        toast(err.message, 'err');
      }
    }
  }

  async function loadAllCore() {
    const [settings, dash, loans, cps] = await Promise.all([
      api('/api/settings'),
      api('/api/dashboard'),
      api('/api/loans'),
      api('/api/counterparties'),
    ]);
    state.settings = settings;
    state.dashboard = dash;
    state.loans = loans;
    state.counterparties = cps;
    applySettingsUI();
    renderCurrentView();
  }

  function applySettingsUI() {
    const s = state.settings;
    document.documentElement.setAttribute('data-theme', s.theme || 'dark');
    $('baseCurrencySelect').value = s.base_currency || 'INR';
    $('sidebarOwner').textContent = s.owner_name || 'International Ledger';
    $('btnLockNow').classList.toggle('hidden', !s.pin_enabled);
    $('btnPrivacyMask').style.borderColor = s.privacy_mask ? 'var(--amber)' : '';
    const cu = s.cloud_sync_url || localStorage.getItem('lv_cloud_url') || '';
    $('btnCloudSyncTop')?.classList.toggle('hidden', !cu);
    const overdueCount = state.dashboard?.summary?.overdue_loans_count || 0;
    const badge = $('navOverdueBadge');
    badge.textContent = overdueCount;
    badge.classList.toggle('hidden', overdueCount === 0);

    // Populate counterparty datalist
    $('cpDatalist').innerHTML = state.counterparties
      .map((c) => `<option value="${esc(c.name)}">${esc(c.party_type)}</option>`)
      .join('');
  }

  function switchView(view) {
    state.view = view;
    document.querySelectorAll('.nav-item').forEach((b) => {
      b.classList.toggle('active', b.dataset.view === view);
    });
    document.querySelectorAll('.view-section').forEach((sec) => {
      sec.classList.toggle('hidden', sec.id !== `view-${view}`);
    });
    $('sidebar').classList.remove('open');
    renderCurrentView();
  }

  function renderCurrentView() {
    if (state.view === 'dashboard') renderDashboard();
    else if (state.view === 'loans') renderLoansTable();
    else if (state.view === 'calendar') loadAndRenderCalendar();
    else if (state.view === 'counterparties') renderCounterparties();
    else if (state.view === 'master_report') renderMasterReport();
    else if (state.view === 'analytics') renderAnalytics();
    else if (state.view === 'vault_admin') renderVaultAdmin();
  }

  // ------------------------------------------------------------------
  // View 1: Dashboard
  // ------------------------------------------------------------------
  function renderDashboard() {
    const d = state.dashboard;
    if (!d) return;
    const s = d.summary;
    const bc = d.base_currency;

    $('emptyWelcomeBanner').classList.toggle('hidden', s.total_loans > 0);

    const netCls = s.net_position >= 0 ? 'text-emerald' : 'text-rose';
    const flowCls = s.net_monthly_cashflow >= 0 ? 'text-emerald' : 'text-amber';

    $('dashKpis').innerHTML = `
      <div class="kpi-card">
        <div class="kpi-label">Borrowed Outstanding (Owed)</div>
        <div class="kpi-val num text-amber">${fmtMoney(s.total_borrowed_outstanding, bc)}</div>
        <div class="kpi-sub">
          <span>${s.borrowed_active_count} active loans</span>
          <span>Avg ${s.weighted_avg_borrowed_rate}% p.a.</span>
        </div>
      </div>
      <div class="kpi-card">
        <div class="kpi-label">Lent Outstanding (Receivable)</div>
        <div class="kpi-val num text-emerald">${fmtMoney(s.total_lent_outstanding, bc)}</div>
        <div class="kpi-sub">
          <span>${s.lent_active_count} active loans</span>
          <span>Avg ${s.weighted_avg_lent_rate}% p.a.</span>
        </div>
      </div>
      <div class="kpi-card">
        <div class="kpi-label">Net Loan Position</div>
        <div class="kpi-val num ${netCls}">${fmtMoney(s.net_position, bc)}</div>
        <div class="kpi-sub">
          <span>Cumul. Int. Paid: ${fmtMoney(s.total_interest_paid_base, bc)}</span>
        </div>
      </div>
      <div class="kpi-card">
        <div class="kpi-label">Monthly Net Cashflow</div>
        <div class="kpi-val num ${flowCls}">${fmtMoney(s.net_monthly_cashflow, bc)}</div>
        <div class="kpi-sub">
          <span>Out: ${fmtMoney(s.monthly_outbound_emi, bc)}</span>
          <span>In: ${fmtMoney(s.monthly_inbound_emi, bc)}</span>
        </div>
      </div>`;

    window.VaultCharts.renderCashflowChart($('cashflowChartBox'), d.cashflow_12m, (v) => fmtMoney(v, bc));
    window.VaultCharts.renderDonutChart($('categoryDonutBox'), d.categories, (v) => fmtMoney(v, bc));

    // Action Queue
    const qBox = $('actionQueueBox');
    if (!d.action_queue.length) {
      qBox.innerHTML = '<div class="text-muted" style="padding:18px 0">No overdue or upcoming installments in the alert window.</div>';
    } else {
      qBox.innerHTML = d.action_queue.slice(0, 8).map((item) => {
        const urgCls = item.urgency === 'OVERDUE' ? 'overdue' : item.urgency === 'TODAY' ? 'today' : 'upcoming';
        const daysLabel = item.days_until < 0
          ? `<span class="text-rose">${Math.abs(item.days_until)}d overdue</span>`
          : item.days_until === 0 ? '<span class="text-amber">Due Today</span>'
          : `In ${item.days_until}d`;
        return `
          <div class="queue-item ${urgCls}">
            <div style="min-width:0">
              <div style="font-weight:700;font-size:13px">${esc(item.title)} <span class="text-muted">(${esc(item.loan_code)})</span></div>
              <div class="text-muted" style="font-size:11.5px">${esc(item.counterparty_name)} &middot; Due ${esc(item.due_date)} &middot; ${daysLabel}</div>
            </div>
            <div style="display:flex;align-items:center;gap:10px;flex-shrink:0">
              <div style="text-align:right">
                <div class="num" style="font-weight:700">${fmtMoney(item.remaining_amount, item.currency)}</div>
                <div style="font-size:10.5px">${dirBadge(item.direction)}</div>
              </div>
              <button class="btn btn-sm" onclick="window.App.openRemindModal(${item.loan_id}, ${item.remaining_amount}, '${esc(item.due_date)}')">Remind</button>
              <button class="btn btn-emerald btn-sm" onclick="window.App.openPaymentModal(${item.loan_id}, ${item.remaining_amount}, ${item.id})">Pay</button>
            </div>
          </div>`;
      }).join('');
    }

    // Reminders
    const rBox = $('remindersBox');
    if (!d.open_reminders.length) {
      rBox.innerHTML = '<div class="text-muted" style="font-size:12px">No pending reminders.</div>';
    } else {
      rBox.innerHTML = d.open_reminders.slice(0, 5).map((r) => `
        <div style="display:flex;justify-content:space-between;align-items:center;padding:7px 10px;background:var(--bg-elevated);border:1px solid var(--border);border-radius:8px;margin-bottom:6px;gap:8px">
          <label style="display:flex;align-items:center;gap:8px;cursor:pointer;font-size:12.5px">
            <input type="checkbox" style="width:auto" onchange="window.App.toggleReminder(${r.id}, this.checked)" />
            <span><strong>${esc(r.title)}</strong> <span class="text-muted">(${esc(r.due_date)}${r.loan_code ? ' · ' + esc(r.loan_code) : ''})</span></span>
          </label>
          <span class="badge ${r.priority === 'HIGH' ? 'badge-overdue' : 'badge-neutral'}">${esc(r.priority)}</span>
        </div>`).join('');
    }

    // Recent Payments
    const pBox = $('recentPaymentsBox');
    if (!d.recent_payments.length) {
      pBox.innerHTML = '<div class="text-muted" style="font-size:12px">No payment transactions logged yet.</div>';
    } else {
      pBox.innerHTML = d.recent_payments.slice(0, 5).map((p) => `
        <div style="display:flex;justify-content:space-between;padding:6px 0;border-bottom:1px solid var(--border);font-size:12px">
          <span><strong>${esc(p.loan_code)}</strong> &middot; ${esc(p.payment_date)} <span class="text-muted">(${esc(p.payment_type)})</span></span>
          <span class="num" style="font-weight:700">${fmtMoney(p.amount, p.currency)}</span>
        </div>`).join('');
    }
  }

  // ------------------------------------------------------------------
  // View 2: All Loans Table
  // ------------------------------------------------------------------
  function renderLoansTable() {
    const q = ($('loanSearchInput').value || '').trim().toLowerCase();
    const cat = $('loanCatFilter').value;
    const curr = $('loanCurrFilter').value;
    const sortBy = $('loanSortSelect').value;
    const dirMode = state.loanFilterDir;

    let list = state.loans.filter((ln) => {
      if (dirMode === 'BORROWED' && ln.direction !== 'BORROWED') return false;
      if (dirMode === 'LENT' && ln.direction !== 'LENT') return false;
      if (dirMode === 'OVERDUE' && ln.effective_status !== 'OVERDUE') return false;
      if (dirMode === 'CLOSED' && !['CLOSED', 'FORECLOSED', 'WRITTEN_OFF'].includes(ln.effective_status)) return false;
      if (state.loanFilterCpId && Number(ln.counterparty_id) !== Number(state.loanFilterCpId)) return false;
      if (cat !== 'ALL' && ln.category !== cat) return false;
      if (curr !== 'ALL' && ln.currency !== curr) return false;
      if (q) {
        const hay = `${ln.loan_code} ${ln.title} ${ln.counterparty_name} ${ln.account_number} ${ln.category} ${ln.tags} ${ln.notes}`.toLowerCase();
        if (!hay.includes(q)) return false;
      }
      return true;
    });

    list.sort((a, b) => {
      if (sortBy === 'rate_desc') return b.interest_rate_annual - a.interest_rate_annual;
      if (sortBy === 'due_asc') return (a.next_due_date || '9999').localeCompare(b.next_due_date || '9999');
      if (sortBy === 'progress_desc') return b.repaid_pct - a.repaid_pct;
      return b.base_currency_outstanding - a.base_currency_outstanding;
    });

    const totalLoans = list.length;
    const activeCnt = list.filter((x) => ['ACTIVE', 'OVERDUE'].includes(x.effective_status)).length;
    const closedCnt = list.filter((x) => ['CLOSED', 'FORECLOSED', 'WRITTEN_OFF'].includes(x.effective_status)).length;
    const paidEmis = list.reduce((a, x) => a + Number(x.paid_installments || 0), 0);
    const remEmis = list.reduce((a, x) => a + Number(x.remaining_installments || 0), 0);

    $('loansCountStrip').innerHTML = `
      <div class="kpi-card" style="padding:11px 14px"><div class="kpi-label">Loans Shown</div><div class="kpi-val num" style="font-size:18px">${totalLoans}</div><div class="kpi-sub"><span>Out of ${state.loans.length} total</span></div></div>
      <div class="kpi-card" style="padding:11px 14px"><div class="kpi-label">Active / Closed</div><div class="kpi-val num" style="font-size:18px">${activeCnt} / ${closedCnt}</div><div class="kpi-sub"><span>Running vs Settled</span></div></div>
      <div class="kpi-card" style="padding:11px 14px"><div class="kpi-label">EMIs Paid / Remaining</div><div class="kpi-val num" style="font-size:18px">${paidEmis} / ${remEmis}</div><div class="kpi-sub"><span>Installments left</span></div></div>
      <div class="kpi-card" style="padding:11px 14px"><div class="kpi-label">Earliest Start</div><div class="kpi-val num" style="font-size:16px">${esc(list.length ? [...list].sort((a,b)=>a.start_date.localeCompare(b.start_date))[0].start_date : '—')}</div><div class="kpi-sub"><span>Oldest contract</span></div></div>
      <div class="kpi-card" style="padding:11px 14px"><div class="kpi-label">Latest End (Maturity)</div><div class="kpi-val num" style="font-size:16px">${esc(list.length ? [...list].sort((a,b)=>b.maturity_date.localeCompare(a.maturity_date))[0].maturity_date : '—')}</div><div class="kpi-sub"><span>Final payoff date</span></div></div>`;

    const tbody = $('loansTableBody');
    if (!list.length) {
      tbody.innerHTML = '<tr><td colspan="9" class="text-muted" style="text-align:center;padding:28px">No matching loans found.</td></tr>';
      return;
    }

    tbody.innerHTML = list.map((ln) => `
      <tr class="clickable-row" onclick="window.App.openLoanDrawer(${ln.id})">
        <td>
          <div style="font-weight:700">${esc(ln.title)}</div>
          <div class="text-muted" style="font-size:11px">${esc(ln.loan_code)} &middot; ${esc(ln.category)} &middot; ${esc(ln.currency)}</div>
        </td>
        <td>
          <div>${dirBadge(ln.direction)}</div>
          <div class="text-muted" style="font-size:11.5px;margin-top:2px">${esc(ln.counterparty_name)}</div>
        </td>
        <td style="font-size:11.5px">
          <div><span class="text-muted">Start:</span> <strong>${esc(ln.start_date)}</strong></div>
          <div><span class="text-muted">End:</span> <strong>${esc(ln.maturity_date)}</strong></div>
        </td>
        <td class="num">
          <div><strong>${fmtMoney(ln.principal_base, ln.currency)}</strong></div>
          <div class="text-muted" style="font-size:11px">${ln.interest_rate_annual}% (APR ${ln.effective_apr}%)</div>
        </td>
        <td class="num">
          <div>${fmtMoney(ln.emi_amount, ln.currency)}</div>
          <div class="text-muted" style="font-size:11px">${ln.paid_installments}/${ln.total_installments} paid &middot; ${ln.remaining_installments} left</div>
        </td>
        <td class="num" style="min-width:155px">
          <div style="font-weight:700">${fmtMoney(ln.outstanding_principal, ln.currency)}</div>
          <div style="display:flex;align-items:center;gap:6px;font-size:11px;color:var(--text-muted)">
            <div class="prog-track" style="flex:1"><div class="prog-fill" style="width:${ln.repaid_pct}%"></div></div>
            <span>${ln.repaid_pct}%</span>
          </div>
        </td>
        <td>
          <div>${esc(ln.next_due_date || 'Settled')}</div>
          ${ln.overdue_count > 0 ? `<div class="text-rose" style="font-size:11px">${ln.overdue_count} overdue (${ln.max_overdue_days}d)</div>` : ''}
        </td>
        <td>${statusBadge(ln.effective_status)}</td>
        <td onclick="event.stopPropagation()">
          <div style="display:flex;gap:5px">
            <button class="btn btn-emerald btn-sm" onclick="window.App.openPaymentModal(${ln.id}, ${ln.next_due_amount || ln.emi_amount})">Pay</button>
            <button class="btn btn-sm" onclick="window.App.openRemindModal(${ln.id})">Remind</button>
            <button class="btn btn-sm" onclick="window.App.openLoanDrawer(${ln.id})">Open</button>
          </div>
        </td>
      </tr>`).join('');
  }

  function renderMasterReport() {
    const list = state.loans;
    const d = state.dashboard;
    const bc = d?.base_currency || state.settings.base_currency || 'INR';
    const s = d?.summary || { total_borrowed_outstanding: 0, total_lent_outstanding: 0, net_position: 0 };

    const activeCnt = list.filter((x) => ['ACTIVE', 'OVERDUE'].includes(x.effective_status)).length;
    const overdueCnt = list.filter((x) => x.effective_status === 'OVERDUE').length;
    const closedCnt = list.filter((x) => ['CLOSED', 'FORECLOSED', 'WRITTEN_OFF'].includes(x.effective_status)).length;
    const paidEmis = list.reduce((a, x) => a + Number(x.paid_installments || 0), 0);
    const remEmis = list.reduce((a, x) => a + Number(x.remaining_installments || 0), 0);

    $('masterReportSummary').innerHTML = `
      <div class="kpi-card"><div class="kpi-label">Total Available Loans</div><div class="kpi-val num">${list.length}</div><div class="kpi-sub"><span>${list.filter(x=>x.direction==='BORROWED').length} Borrowed · ${list.filter(x=>x.direction==='LENT').length} Lent</span></div></div>
      <div class="kpi-card"><div class="kpi-label">Active / Overdue / Closed</div><div class="kpi-val num">${activeCnt} / ${overdueCnt} / ${closedCnt}</div><div class="kpi-sub"><span>Live status breakdown</span></div></div>
      <div class="kpi-card"><div class="kpi-label">Installments (Paid / Rem)</div><div class="kpi-val num">${paidEmis} / ${remEmis}</div><div class="kpi-sub"><span>Total ${paidEmis + remEmis} EMIs</span></div></div>
      <div class="kpi-card"><div class="kpi-label">Borrowed Outstanding</div><div class="kpi-val num text-amber">${fmtMoney(s.total_borrowed_outstanding, bc)}</div><div class="kpi-sub"><span>Total owed</span></div></div>
      <div class="kpi-card"><div class="kpi-label">Lent Outstanding</div><div class="kpi-val num text-emerald">${fmtMoney(s.total_lent_outstanding, bc)}</div><div class="kpi-sub"><span>Net: ${fmtMoney(s.net_position, bc)}</span></div></div>`;

    const tb = $('masterReportBody');
    if (!list.length) {
      tb.innerHTML = '<tr><td colspan="8" class="text-muted" style="text-align:center;padding:28px">No loans recorded yet.</td></tr>';
      return;
    }
    tb.innerHTML = list.map((ln) => `
      <tr class="clickable-row" onclick="window.App.openLoanDrawer(${ln.id})">
        <td>
          <div><strong>${esc(ln.loan_code)}</strong> · ${esc(ln.title)}</div>
          <div class="text-muted" style="font-size:11px">${esc(ln.category)} &middot; ${esc(ln.interest_type)}</div>
        </td>
        <td>
          <div>${dirBadge(ln.direction)} <strong>${esc(ln.counterparty_name)}</strong></div>
          <div class="text-muted" style="font-size:11px">Acct: ${esc(ln.account_number || '—')}</div>
        </td>
        <td style="font-size:11.5px">
          <div><span class="text-muted">Start:</span> <strong>${esc(ln.start_date)}</strong></div>
          <div><span class="text-muted">1st EMI:</span> ${esc(ln.first_emi_date)}</div>
          <div><span class="text-muted">End:</span> <strong>${esc(ln.maturity_date)}</strong></div>
        </td>
        <td class="num" style="font-size:11.5px">
          <div><strong>${ln.paid_installments}</strong> / ${ln.remaining_installments} / ${ln.total_installments}</div>
          <div class="text-muted">${ln.tenure_months} mo (${esc(ln.repayment_frequency)})</div>
        </td>
        <td class="num">
          <div><strong>${fmtMoney(ln.principal_base, ln.currency)}</strong></div>
          <div class="text-muted" style="font-size:11px">${ln.interest_rate_annual}% · EMI ${fmtMoney(ln.emi_amount, ln.currency)}</div>
        </td>
        <td class="num" style="font-size:11.5px">
          <div class="text-emerald">Prin: ${fmtMoney(ln.total_principal_paid, ln.currency)}</div>
          <div>Int: ${fmtMoney(ln.total_interest_paid, ln.currency)}</div>
        </td>
        <td class="num">
          <div><strong>${fmtMoney(ln.outstanding_principal, ln.currency)}</strong></div>
          <div class="text-muted" style="font-size:11px">Next: ${esc(ln.next_due_date || 'Settled')}</div>
        </td>
        <td style="font-size:11.5px">
          <div>${statusBadge(ln.effective_status)}</div>
          <div class="text-muted" style="margin-top:2px">${esc(ln.autopay_mandate)} · ${esc(ln.collateral_type)}</div>
        </td>
      </tr>`).join('');
  }

  // ------------------------------------------------------------------
  // View 3: Calendar
  // ------------------------------------------------------------------
  async function loadAndRenderCalendar() {
    $('calMonthInput').value = state.calMonth;
    const data = await api(`/api/calendar?month=${encodeURIComponent(state.calMonth)}`);
    const [yr, mo] = state.calMonth.split('-').map(Number);
    const firstDay = new Date(yr, mo - 1, 1).getDay();
    const daysInMonth = new Date(yr, mo, 0).getDate();
    const todayIso = new Date().toISOString().slice(0, 10);

    const byDate = {};
    (data.events || []).forEach((ev) => {
      (byDate[ev.due_date] = byDate[ev.due_date] || []).push(ev);
    });

    const headers = ['Sun', 'Mon', 'Tue', 'Wed', 'Thu', 'Fri', 'Sat']
      .map((d) => `<div class="cal-head">${d}</div>`).join('');

    let cells = '';
    for (let i = 0; i < firstDay; i++) cells += '<div class="cal-cell empty"></div>';
    for (let day = 1; day <= daysInMonth; day++) {
      const iso = `${yr}-${String(mo).padStart(2, '0')}-${String(day).padStart(2, '0')}`;
      const evs = byDate[iso] || [];
      const pills = evs.slice(0, 3).map((e) => {
        const cls = e.status === 'PAID' ? 'paid ' + e.direction.toLowerCase()
          : e.due_date < todayIso ? 'overdue'
          : e.direction.toLowerCase();
        return `<div class="cal-pill ${cls}" title="${esc(e.title)} (${fmtMoney(e.installment_amount, e.currency)})" onclick="window.App.openLoanDrawer(${e.loan_id})">${esc(e.loan_code)} ${fmtMoney(e.installment_amount, e.currency)}</div>`;
      }).join('');
      const more = evs.length > 3 ? `<div class="text-muted" style="font-size:10px">+${evs.length - 3} more</div>` : '';
      cells += `<div class="cal-cell ${iso === todayIso ? 'today' : ''}"><div class="cal-day">${day}</div>${pills}${more}</div>`;
    }
    $('calendarGrid').innerHTML = headers + cells;

    const tb = $('calEventsTable');
    if (!data.events.length) {
      tb.innerHTML = '<tr><td colspan="9" class="text-muted" style="text-align:center;padding:22px">No installments scheduled in this month.</td></tr>';
    } else {
      tb.innerHTML = data.events.map((e) => `
        <tr class="clickable-row" onclick="window.App.openLoanDrawer(${e.loan_id})">
          <td>${esc(e.due_date)}</td>
          <td><strong>${esc(e.title)}</strong> <span class="text-muted">(${esc(e.loan_code)})</span></td>
          <td>${dirBadge(e.direction)}</td>
          <td>${esc(e.counterparty_name)}</td>
          <td class="num">${fmtMoney(e.installment_amount, e.currency)}</td>
          <td class="num">${fmtMoney(e.principal_component, e.currency)}</td>
          <td class="num">${fmtMoney(e.interest_component, e.currency)}</td>
          <td>${statusBadge(e.status)}</td>
          <td onclick="event.stopPropagation()">
            ${e.status === 'PAID' ? '<span class="text-emerald">Settled</span>' : `<button class="btn btn-emerald btn-sm" onclick="window.App.openPaymentModal(${e.loan_id}, ${Math.max(0, e.installment_amount - e.paid_amount)}, ${e.id})">Pay</button>`}
          </td>
        </tr>`).join('');
    }
  }

  // ------------------------------------------------------------------
  // View 4: Counterparties
  // ------------------------------------------------------------------
  function renderCounterparties() {
    const bc = state.settings.base_currency || 'INR';
    const tb = $('cpTableBody');
    if (!state.counterparties.length) {
      tb.innerHTML = '<tr><td colspan="9" class="text-muted" style="text-align:center;padding:26px">No banks or borrowers recorded yet.</td></tr>';
      return;
    }
    tb.innerHTML = state.counterparties.map((c) => `
      <tr>
        <td>
          <div style="font-weight:700">${esc(c.name)}</div>
          <div class="text-muted" style="font-size:11px">${esc(c.party_type)}</div>
        </td>
        <td>${esc(c.kyc_id || '—')}</td>
        <td>
          <div>${esc(c.phone || '—')}</div>
          <div class="text-muted" style="font-size:11px">${esc(c.email || '')}</div>
        </td>
        <td>${esc(c.ifsc_swift_iban || '—')}</td>
        <td><span class="badge ${c.risk_tier === 'HIGH' ? 'badge-overdue' : 'badge-neutral'}">${esc(c.risk_tier)} ${c.credit_rating ? '· ' + esc(c.credit_rating) : ''}</span></td>
        <td class="num">${c.active_loans || 0} / ${c.total_loans || 0}</td>
        <td class="num text-amber">${fmtMoney(c.borrowed_outstanding_base, bc)}</td>
        <td class="num text-emerald">${fmtMoney(c.lent_outstanding_base, bc)}</td>
        <td>
          <div style="display:flex;gap:5px;flex-wrap:wrap">
            <a href="/api/counterparties/${c.id}/statement" target="_blank" class="btn btn-sm">Passbook</a>
            <button class="btn btn-sm" onclick="window.App.filterLoansByCustomer(${c.id})">Loans</button>
            <button class="btn btn-sm" onclick='window.App.openCpModal(${JSON.stringify(c).replace(/'/g, "&#39;")})'>Edit</button>
            <button class="btn btn-danger btn-sm" onclick="window.App.deleteCp(${c.id})">Del</button>
          </div>
        </td>
      </tr>`).join('');
  }

  // ------------------------------------------------------------------
  // View 5: Analytics & Debt Payoff Optimizer
  // ------------------------------------------------------------------
  async function renderAnalytics() {
    const bc = state.settings.base_currency || 'INR';
    $('optCurrLbl').textContent = bc;
    const extra = Number($('optExtraBudget').value || 0);
    const plan = await api(`/api/analytics/payoff-planner?extra_budget=${extra}`);

    const box = $('optimizerResultBox');
    if (!plan.loan_count) {
      box.innerHTML = '<div class="text-muted" style="padding:14px 0">No active borrowed loans to optimize.</div>';
    } else {
      box.innerHTML = `
        <div class="grid-3" style="margin-top:8px">
          <div class="kpi-card" style="box-shadow:none;background:var(--bg-elevated)">
            <div class="kpi-label">Current Baseline</div>
            <div class="kpi-val num">${plan.baseline.months} Months</div>
            <div class="kpi-sub"><span>Future Interest: ${fmtMoney(plan.baseline.total_interest, bc)}</span></div>
          </div>
          <div class="kpi-card" style="box-shadow:none;background:var(--bg-elevated);border-color:var(--emerald)">
            <div class="kpi-label">Debt Avalanche (Highest Rate First)</div>
            <div class="kpi-val num text-emerald">${plan.avalanche.months} Months</div>
            <div class="kpi-sub">
              <span>Saved: <strong>${fmtMoney(plan.avalanche.interest_saved, bc)}</strong></span>
              <span>${plan.avalanche.months_saved} mo faster</span>
            </div>
          </div>
          <div class="kpi-card" style="box-shadow:none;background:var(--bg-elevated);border-color:var(--primary)">
            <div class="kpi-label">Debt Snowball (Smallest Balance First)</div>
            <div class="kpi-val num">${plan.snowball.months} Months</div>
            <div class="kpi-sub">
              <span>Saved: <strong>${fmtMoney(plan.snowball.interest_saved, bc)}</strong></span>
              <span>${plan.snowball.months_saved} mo faster</span>
            </div>
          </div>
        </div>
        <div style="margin-top:12px;font-size:12px" class="text-muted">
          <strong>Recommended Avalanche Payoff Order:</strong>
          ${plan.avalanche.payoff_order.map((p, i) => `${i + 1}. ${esc(p.title)} (${p.rate}% · Month ${p.payoff_month})`).join(' &rarr; ')}
        </div>`;
    }

    const d = state.dashboard;
    $('currExposureBody').innerHTML = (d?.currencies || []).map((c) => `
      <tr>
        <td><strong>${esc(c.currency)}</strong></td>
        <td class="num">${c.count}</td>
        <td class="num">${fmtMoney(c.native_outstanding, c.currency)}</td>
        <td class="num">${fmtMoney(c.base_outstanding, bc)}</td>
      </tr>`).join('') || '<tr><td colspan="4" class="text-muted">No active balances.</td></tr>';

    const ag = d?.aging_overdue || { '0_30': 0, '31_60': 0, '61_90': 0, '90_plus': 0 };
    $('agingBucketsBox').innerHTML = `
      <div class="grid-equal" style="gap:10px;margin-bottom:0">
        <div class="kpi-card" style="background:var(--bg-elevated);box-shadow:none"><div class="kpi-label">1 - 30 Days Overdue</div><div class="kpi-val num">${fmtMoney(ag['0_30'], bc)}</div></div>
        <div class="kpi-card" style="background:var(--bg-elevated);box-shadow:none"><div class="kpi-label">31 - 60 Days Overdue</div><div class="kpi-val num text-amber">${fmtMoney(ag['31_60'], bc)}</div></div>
        <div class="kpi-card" style="background:var(--bg-elevated);box-shadow:none"><div class="kpi-label">61 - 90 Days Overdue</div><div class="kpi-val num text-rose">${fmtMoney(ag['61_90'], bc)}</div></div>
        <div class="kpi-card" style="background:var(--bg-elevated);box-shadow:none"><div class="kpi-label">90+ Days Critical</div><div class="kpi-val num text-rose">${fmtMoney(ag['90_plus'], bc)}</div></div>
      </div>`;
  }

  // ------------------------------------------------------------------
  // View 6: Vault Admin, Settings, FX & Audit
  // ------------------------------------------------------------------
  async function renderVaultAdmin() {
    const s = state.settings;
    $('setOwnerName').value = s.owner_name || '';
    $('setAlertDays').value = s.alert_lead_days || 7;
    $('setGoogleClientId').value = s.google_client_id || state.googleClientId || '';
    if ($('setCloudSyncUrl')) $('setCloudSyncUrl').value = s.cloud_sync_url || localStorage.getItem('lv_cloud_url') || '';
    $('pinStatusLabel').textContent = s.pin_enabled ? 'Enabled (Protected)' : 'Disabled';

    const fxBox = $('fxRatesInputs');
    const fx = s.fx_rates || {};
    fxBox.innerHTML = Object.keys(fx).map((code) => `
      <div class="field">
        <label>${esc(code)} &rarr; INR</label>
        <input type="number" step="0.01" data-fx="${esc(code)}" value="${fx[code]}" ${code === 'INR' ? 'readonly' : ''} />
      </div>`).join('');

    const logs = await api('/api/audit?limit=80');
    $('auditTableBody').innerHTML = logs.map((a) => `
      <tr>
        <td class="num text-muted">${esc(a.created_at)}</td>
        <td><span class="badge badge-neutral">${esc(a.entity_type)}</span></td>
        <td><strong>${esc(a.action)}</strong></td>
        <td>${esc(a.summary)}</td>
      </tr>`).join('');
  }

  // ------------------------------------------------------------------
  // Loan Detail Drawer
  // ------------------------------------------------------------------
  async function openLoanDrawer(loanId, tab = null) {
    const isNewLoan = !state.activeLoan || Number(state.activeLoan.id) !== Number(loanId);
    const loan = await api(`/api/loans/${loanId}`);
    state.activeLoan = loan;
    if (tab) state.drawerTab = tab;
    else if (isNewLoan) state.drawerTab = 'overview';
    $('drawerLoanTitle').textContent = `${loan.title} (${loan.loan_code})`;
    $('drawerLoanSub').innerHTML = `${dirBadge(loan.direction)} ${statusBadge(loan.effective_status)} &middot; ${esc(loan.counterparty_name)} &middot; ${esc(loan.category)}`;
    $('drawerStatementLink').href = `/api/loans/${loan.id}/statement`;
    $('drawerRecordPayBtn').onclick = () => openPaymentModal(loan.id, loan.next_due_amount || loan.emi_amount);
    $('drawerDeleteBtn').onclick = () => deleteLoan(loan.id);
    document.querySelectorAll('#drawerTabs .tab-btn').forEach((b) => {
      b.classList.toggle('active', b.dataset.dtab === state.drawerTab);
    });
    $('loanDrawerBackdrop').classList.add('open');
    renderDrawerTab();
  }

  function renderDrawerTab() {
    const ln = state.activeLoan;
    if (!ln) return;
    const c = ln.currency;
    const box = $('drawerContent');

    if (state.drawerTab === 'overview') {
      box.innerHTML = `
        <div class="kpi-grid" style="grid-template-columns:repeat(4,1fr)">
          <div class="kpi-card" style="background:var(--bg-elevated);box-shadow:none"><div class="kpi-label">Principal</div><div class="kpi-val num">${fmtMoney(ln.principal_base, c)}</div></div>
          <div class="kpi-card" style="background:var(--bg-elevated);box-shadow:none"><div class="kpi-label">Outstanding</div><div class="kpi-val num text-amber">${fmtMoney(ln.outstanding_principal, c)}</div></div>
          <div class="kpi-card" style="background:var(--bg-elevated);box-shadow:none"><div class="kpi-label">EMI (${esc(ln.repayment_frequency)})</div><div class="kpi-val num">${fmtMoney(ln.emi_amount, c)}</div></div>
          <div class="kpi-card" style="background:var(--bg-elevated);box-shadow:none"><div class="kpi-label">Rate / Eff. APR</div><div class="kpi-val num">${ln.interest_rate_annual}% / ${ln.effective_apr}%</div></div>
        </div>
        <div class="panel" style="background:var(--bg-elevated)">
          <div class="panel-head">
            <h2>Contract, Mandate &amp; Collateral Metadata</h2>
            <div style="display:flex;gap:6px">
              <button class="btn btn-sm" onclick="window.App.openRemindModal(${ln.id})">Send Reminder</button>
              <button class="btn btn-sm" onclick="window.App.openEditLoan(${ln.id})">Edit Loan Terms</button>
            </div>
          </div>
          <div class="grid-3" style="font-size:12.5px;gap:10px">
            <div><span class="text-muted">Counterparty:</span> <strong>${esc(ln.counterparty_name)}</strong></div>
            <div><span class="text-muted">Account / Ref:</span> <strong>${esc(ln.account_number || '—')}</strong></div>
            <div><span class="text-muted">IFSC / SWIFT:</span> <strong>${esc(ln.ifsc_swift_iban || '—')}</strong></div>
            <div><span class="text-muted">Start / Maturity:</span> <strong>${esc(ln.start_date)} &rarr; ${esc(ln.maturity_date)}</strong></div>
            <div><span class="text-muted">Autopay Mandate:</span> <strong>${esc(ln.autopay_mandate)} ${ln.autopay_bank ? '(' + esc(ln.autopay_bank) + ')' : ''}</strong></div>
            <div><span class="text-muted">Installments:</span> <strong>${ln.paid_installments} / ${ln.total_installments} Paid</strong></div>
            <div><span class="text-muted">Principal Repaid:</span> <strong class="text-emerald">${fmtMoney(ln.total_principal_paid, c)}</strong></div>
            <div><span class="text-muted">Interest Paid:</span> <strong>${fmtMoney(ln.total_interest_paid, c)}</strong></div>
            <div><span class="text-muted">Prepay Penalty:</span> <strong>${ln.prepayment_penalty_pct}%</strong></div>
            <div><span class="text-muted">Collateral:</span> <strong>${esc(ln.collateral_type)} (${fmtMoney(ln.collateral_value, c)})</strong></div>
            <div><span class="text-muted">Rate Type:</span> <strong>${esc(ln.rate_type)} ${ln.benchmark_name ? '(' + esc(ln.benchmark_name) + ')' : ''}</strong></div>
            <div><span class="text-muted">Day-Count Basis:</span> <strong>${esc(ln.day_count_convention || '30_360')}</strong></div>
            <div><span class="text-muted">Tax Deductible:</span> <strong>${ln.tax_deductible ? 'Yes' : 'No'}</strong></div>
          </div>
          ${ln.restructure_notes ? `<div style="margin-top:8px;font-size:12px;color:var(--amber)">Restructure Note: ${esc(ln.restructure_notes)}</div>` : ''}
          ${ln.notes ? `<div style="margin-top:12px;padding-top:10px;border-top:1px solid var(--border);font-size:12px"><span class="text-muted">Notes:</span> ${esc(ln.notes)}</div>` : ''}
        </div>`;
    } else if (state.drawerTab === 'schedule') {
      box.innerHTML = `
        <div class="table-wrap">
          <table>
            <thead><tr><th>#</th><th>Due Date</th><th class="num">Opening</th><th class="num">Installment</th><th class="num">Principal</th><th class="num">Interest</th><th class="num">Closing</th><th>Status</th><th>Action</th></tr></thead>
            <tbody>
              ${ln.schedule.map((s) => `
                <tr>
                  <td>${s.installment_no}</td>
                  <td>${esc(s.due_date)}</td>
                  <td class="num">${fmtMoney(s.opening_balance, c)}</td>
                  <td class="num">${fmtMoney(s.installment_amount, c)}</td>
                  <td class="num">${fmtMoney(s.principal_component, c)}</td>
                  <td class="num">${fmtMoney(s.interest_component, c)}</td>
                  <td class="num">${fmtMoney(s.closing_balance, c)}</td>
                  <td>${statusBadge(s.status)}</td>
                  <td>${['PAID', 'WAIVED', 'PREPAID'].includes(s.status) ? '<span class="text-emerald">Done</span>' : `<button class="btn btn-emerald btn-sm" onclick="window.App.openPaymentModal(${ln.id}, ${Math.max(0, s.installment_amount - s.paid_amount)}, ${s.id})">Pay</button>`}</td>
                </tr>`).join('')}
            </tbody>
          </table>
        </div>`;
    } else if (state.drawerTab === 'payments') {
      box.innerHTML = `
        <div class="table-wrap">
          <table>
            <thead><tr><th>Receipt #</th><th>Date</th><th>Type</th><th>Mode</th><th class="num">Amount</th><th class="num">Principal</th><th class="num">Interest</th><th>Ref</th><th>Actions</th></tr></thead>
            <tbody>
              ${ln.payments.length ? ln.payments.map((p) => `
                <tr>
                  <td><strong>${esc(p.receipt_no)}</strong></td>
                  <td>${esc(p.payment_date)}</td>
                  <td>${esc(p.payment_type)}</td>
                  <td>${esc(p.payment_mode)}</td>
                  <td class="num"><strong>${fmtMoney(p.amount, c)}</strong></td>
                  <td class="num text-emerald">${fmtMoney(p.principal_paid, c)}</td>
                  <td class="num">${fmtMoney(p.interest_paid, c)}</td>
                  <td>${esc(p.reference_no || '—')}</td>
                  <td>
                    <div style="display:flex;gap:5px">
                      <a href="/api/payments/${p.id}/receipt" target="_blank" class="btn btn-sm">Receipt</a>
                      <button class="btn btn-danger btn-sm" onclick="window.App.reversePayment(${p.id})">Reverse</button>
                    </div>
                  </td>
                </tr>`).join('') : '<tr><td colspan="9" class="text-muted" style="text-align:center;padding:24px">No payments recorded yet.</td></tr>'}
            </tbody>
          </table>
        </div>`;
    } else if (state.drawerTab === 'simulator') {
      box.innerHTML = `
        <div class="panel" style="background:var(--bg-elevated)">
          <div class="panel-head"><h2>Prepayment &amp; Foreclosure Impact Simulator</h2></div>
          <div class="form-grid" style="margin-bottom:14px">
            <div class="field"><label>One-Time Lump-Sum Prepayment (${esc(c)})</label><input type="number" id="simLump" value="50000" min="0" step="1000" /></div>
            <div class="field"><label>Extra Recurring Per EMI (${esc(c)})</label><input type="number" id="simExtra" value="5000" min="0" step="500" /></div>
            <div class="field"><label>Prepayment Penalty (%)</label><input type="number" id="simPen" value="${ln.prepayment_penalty_pct}" min="0" step="0.1" /></div>
          </div>
          <button class="btn btn-primary" onclick="window.App.runPrepaySim(${ln.id})">Simulate Savings</button>
          <div id="prepaySimOut" style="margin-top:14px"></div>
          <div id="prepayChartBox" style="margin-top:12px"></div>
        </div>`;
      runPrepaySim(ln.id);
    } else if (state.drawerTab === 'rates') {
      box.innerHTML = `
        <div class="panel" style="background:var(--bg-elevated);margin-bottom:14px">
          <div class="panel-head"><h2>Record Floating Rate / Benchmark Revision</h2></div>
          <div class="form-grid">
            <div class="field"><label>New Annual Rate (%)</label><input type="number" id="rrNewRate" step="0.05" value="${ln.interest_rate_annual}" /></div>
            <div class="field"><label>Effective Date</label><input type="date" id="rrDate" value="${new Date().toISOString().slice(0, 10)}" /></div>
            <div class="field"><label>Recalculation Mode</label><select id="rrMode"><option value="REDUCE_EMI">Adjust EMI (Keep Tenure)</option><option value="REDUCE_TENURE">Adjust Tenure (Keep EMI)</option></select></div>
            <div class="field span-2"><label>Reason / RBI Repo / SOFR Note</label><input type="text" id="rrReason" placeholder="e.g. RBI Repo rate cut -25 bps" /></div>
            <div class="field" style="justify-content:flex-end"><button class="btn btn-primary" onclick="window.App.submitRateRevision(${ln.id})">Apply Rate Revision</button></div>
          </div>
        </div>
        <div class="table-wrap">
          <table>
            <thead><tr><th>Effective Date</th><th>Old Rate</th><th>New Rate</th><th>Mode</th><th>Reason</th></tr></thead>
            <tbody>
              ${ln.rate_revisions.length ? ln.rate_revisions.map((r) => `
                <tr><td>${esc(r.effective_date)}</td><td class="num">${r.old_rate}%</td><td class="num"><strong>${r.new_rate}%</strong></td><td>${esc(r.recalc_mode)}</td><td>${esc(r.reason || '—')}</td></tr>
              `).join('') : '<tr><td colspan="5" class="text-muted" style="text-align:center;padding:20px">No rate revisions logged yet.</td></tr>'}
            </tbody>
          </table>
        </div>`;
    } else if (state.drawerTab === 'restructure') {
      box.innerHTML = `
        <div class="panel" style="background:var(--bg-elevated)">
          <div class="panel-head">
            <div>
              <h2>Loan Modification &amp; Restructuring</h2>
              <span class="sub">Extend tenure, adjust rate, apply principal waiver, or mark restructured / written off</span>
            </div>
          </div>
          <div class="form-grid">
            <div class="field"><label>New Interest Rate (% p.a.)</label><input type="number" id="rsRate" step="0.05" value="${ln.interest_rate_annual}" /></div>
            <div class="field"><label>Extend Tenure (+ Installments)</label><input type="number" id="rsExtend" value="3" min="0" max="120" /></div>
            <div class="field"><label>Principal Waiver / Adjustment (${esc(c)})</label><input type="number" id="rsWaiver" value="0" min="0" step="100" /></div>
            <div class="field"><label>Target Status</label><select id="rsStatus"><option value="RESTRUCTURED">RESTRUCTURED</option><option value="ACTIVE">ACTIVE</option><option value="WRITTEN_OFF">WRITTEN_OFF</option></select></div>
            <div class="field span-2"><label>Modification Reason / Agreement Ref</label><input type="text" id="rsReason" placeholder="e.g. Customer hardship tenure extension (+3 months)" /></div>
          </div>
          <button class="btn btn-primary" style="margin-top:12px" onclick="window.App.submitRestructure(${ln.id})">Apply Restructuring &amp; Rebuild Future Schedule</button>
        </div>`;
    } else if (state.drawerTab === 'documents') {
      box.innerHTML = `
        <div class="panel" style="background:var(--bg-elevated);margin-bottom:14px">
          <div class="panel-head"><h2>Upload Loan Document (Sanction Letter, KYC, Agreement, NOC)</h2></div>
          <div class="form-grid">
            <div class="field"><label>Document Title</label><input type="text" id="docTitle" placeholder="e.g. Sanction Letter PDF" /></div>
            <div class="field"><label>Type</label><select id="docType"><option>SANCTION_LETTER</option><option>AGREEMENT</option><option>KYC</option><option>COLLATERAL_DEED</option><option>NOC_CLOSURE</option><option>STATEMENT</option></select></div>
            <div class="field"><label>Select File (PDF / Image / Doc)</label><input type="file" id="docFile" /></div>
          </div>
          <button class="btn btn-primary" style="margin-top:10px" onclick="window.App.uploadDocument(${ln.id})">Upload to Document Vault</button>
        </div>
        <div class="table-wrap">
          <table>
            <thead><tr><th>Title</th><th>Type</th><th>Filename</th><th class="num">Size</th><th>SHA-256</th><th>Actions</th></tr></thead>
            <tbody>
              ${ln.documents.length ? ln.documents.map((d) => `
                <tr>
                  <td><strong>${esc(d.title)}</strong></td>
                  <td><span class="badge badge-neutral">${esc(d.doc_type)}</span></td>
                  <td>${esc(d.original_filename)}</td>
                  <td class="num">${(d.file_size / 1024).toFixed(1)} KB</td>
                  <td class="num text-muted">${esc((d.sha256 || '').slice(0, 10))}...</td>
                  <td>
                    <div style="display:flex;gap:5px">
                      <a href="/api/documents/${d.id}/download?inline=1" target="_blank" class="btn btn-sm">View</a>
                      <a href="/api/documents/${d.id}/download" class="btn btn-sm">Download</a>
                      <button class="btn btn-danger btn-sm" onclick="window.App.deleteDocument(${d.id}, ${ln.id})">Del</button>
                    </div>
                  </td>
                </tr>`).join('') : '<tr><td colspan="6" class="text-muted" style="text-align:center;padding:20px">No documents attached yet.</td></tr>'}
            </tbody>
          </table>
        </div>`;
    } else if (state.drawerTab === 'audit') {
      box.innerHTML = `
        <div class="table-wrap">
          <table>
            <thead><tr><th>Timestamp</th><th>Action</th><th>Summary</th></tr></thead>
            <tbody>
              ${ln.audit_logs.map((a) => `<tr><td class="num text-muted">${esc(a.created_at)}</td><td><strong>${esc(a.action)}</strong></td><td>${esc(a.summary)}</td></tr>`).join('')}
            </tbody>
          </table>
        </div>`;
    }
  }

  // ------------------------------------------------------------------
  // Actions & Modals
  // ------------------------------------------------------------------
  function openLoanModal() {
    $('loanForm').reset();
    $('lfId').value = '';
    $('lfAlreadyPaidWrap').classList.remove('hidden');
    $('lfDayCount').value = '30_360';
    $('loanModalTitle').textContent = 'Add New Loan';
    $('lfStartDate').value = new Date().toISOString().slice(0, 10);
    $('lfPreviewSummary').textContent = 'Click Preview to calculate exact EMI & APR';
    openModal('loanModal');
  }

  function openEditLoan(loanId) {
    const ln = state.loans.find((x) => x.id === loanId) || state.activeLoan;
    if (!ln) return;
    $('lfId').value = ln.id;
    $('lfAlreadyPaidWrap').classList.add('hidden');
    $('loanModalTitle').textContent = `Edit ${ln.loan_code}`;
    $('lfDirection').value = ln.direction;
    $('lfCategory').value = ln.category;
    $('lfCurrency').value = ln.currency;
    $('lfTitle').value = ln.title;
    $('lfCounterpartyName').value = ln.counterparty_name || '';
    $('lfPrincipal').value = ln.principal_base;
    $('lfRate').value = ln.interest_rate_annual;
    $('lfTenure').value = ln.tenure_months;
    $('lfInterestType').value = ln.interest_type;
    $('lfFreq').value = ln.repayment_frequency;
    $('lfRateType').value = ln.rate_type;
    $('lfStartDate').value = ln.start_date;
    $('lfFirstEmiDate').value = ln.first_emi_date;
    $('lfDayCount').value = ln.day_count_convention || '30_360';
    $('lfFees').value = (ln.processing_fee || 0) + (ln.other_charges || 0);
    $('lfPrepayPenalty').value = ln.prepayment_penalty_pct || 0;
    $('lfAccountNo').value = ln.account_number || '';
    $('lfSwift').value = ln.ifsc_swift_iban || '';
    $('lfAutopay').value = ln.autopay_mandate || 'MANUAL';
    $('lfCollateralType').value = ln.collateral_type || 'UNSECURED';
    $('lfCollateralVal').value = ln.collateral_value || 0;
    $('lfTaxDeductible').checked = !!ln.tax_deductible;
    $('lfNotes').value = ln.notes || '';
    openModal('loanModal');
  }

  function gatherLoanPayload() {
    return {
      direction: $('lfDirection').value,
      category: $('lfCategory').value,
      currency: $('lfCurrency').value,
      title: $('lfTitle').value.trim(),
      counterparty_name: $('lfCounterpartyName').value.trim(),
      sanctioned_amount: Number($('lfPrincipal').value || 0),
      disbursed_amount: Number($('lfPrincipal').value || 0),
      interest_rate_annual: Number($('lfRate').value || 0),
      tenure_months: Number($('lfTenure').value || 12),
      interest_type: $('lfInterestType').value,
      repayment_frequency: $('lfFreq').value,
      rate_type: $('lfRateType').value,
      start_date: $('lfStartDate').value,
      first_emi_date: $('lfFirstEmiDate').value || null,
      already_paid_installments: Number($('lfAlreadyPaid').value || 0),
      day_count_convention: $('lfDayCount').value || '30_360',
      emi_amount: $('lfEmiOverride').value ? Number($('lfEmiOverride').value) : null,
      processing_fee: Number($('lfFees').value || 0),
      prepayment_penalty_pct: Number($('lfPrepayPenalty').value || 0),
      account_number: $('lfAccountNo').value.trim(),
      ifsc_swift_iban: $('lfSwift').value.trim(),
      autopay_mandate: $('lfAutopay').value,
      collateral_type: $('lfCollateralType').value,
      collateral_value: Number($('lfCollateralVal').value || 0),
      tax_deductible: $('lfTaxDeductible').checked,
      notes: $('lfNotes').value.trim(),
    };
  }

  async function previewLoan() {
    try {
      const payload = gatherLoanPayload();
      const res = await api('/api/loans/preview-schedule', { method: 'POST', body: payload });
      $('lfPreviewSummary').innerHTML = `EMI: <strong>${fmtMoney(res.calculated_emi, payload.currency)}</strong> &middot; Effective APR: <strong>${res.effective_apr}%</strong> &middot; Total Interest: <strong>${fmtMoney(res.total_interest, payload.currency)}</strong> &middot; Maturity: <strong>${res.maturity_date}</strong>`;
    } catch (err) {
      toast(err.message, 'err');
    }
  }

  async function saveLoan() {
    try {
      const id = $('lfId').value;
      const payload = gatherLoanPayload();
      if (!payload.title || payload.disbursed_amount <= 0) {
        toast('Please enter a loan title and valid amount.', 'err');
        return;
      }
      if (id) {
        payload.recalculate_schedule = true;
        await api(`/api/loans/${id}`, { method: 'PUT', body: payload });
        toast('Loan updated successfully.');
      } else {
        await api('/api/loans', { method: 'POST', body: payload });
        toast('Loan created & amortization schedule built!');
      }
      closeModal('loanModal');
      await loadAllCore();
      if (id && state.activeLoan?.id === Number(id)) openLoanDrawer(Number(id));
    } catch (err) {
      toast(err.message, 'err');
    }
  }

  async function deleteLoan(loanId) {
    if (!confirm('Delete this loan, its amortization schedule, payments, and uploaded documents?')) return;
    try {
      await api(`/api/loans/${loanId}`, { method: 'DELETE' });
      $('loanDrawerBackdrop').classList.remove('open');
      toast('Loan deleted.');
      await loadAllCore();
    } catch (err) {
      toast(err.message, 'err');
    }
  }

  function openPaymentModal(loanId = null, suggestedAmount = null, installmentId = null) {
    const activeLoans = state.loans.filter((l) => l.outstanding_principal > 0);
    const sel = $('pfLoanId');
    if (!activeLoans.length) {
      toast('Add an active loan first before recording a payment.', 'err');
      return;
    }
    sel.innerHTML = activeLoans.map((l) => `<option value="${l.id}">${esc(l.loan_code)} — ${esc(l.title)} (Bal: ${fmtMoney(l.outstanding_principal, l.currency)})</option>`).join('');
    if (loanId) sel.value = String(loanId);
    const syncPayAmount = () => {
      const ch = activeLoans.find((l) => String(l.id) === sel.value) || activeLoans[0];
      if (!ch) return;
      $('pfAmount').value = $('pfType').value === 'FORECLOSURE'
        ? ch.outstanding_principal
        : (ch.next_due_amount || ch.emi_amount);
    };
    sel.onchange = () => { $('paymentForm').dataset.installmentId = ''; syncPayAmount(); };
    $('pfType').onchange = syncPayAmount;
    const chosen = activeLoans.find((l) => String(l.id) === sel.value) || activeLoans[0];
    $('pfDate').value = new Date().toISOString().slice(0, 10);
    $('pfType').value = 'EMI';
    $('pfAmount').value = suggestedAmount || chosen.next_due_amount || chosen.emi_amount;
    $('pfRef').value = '';
    $('pfNotes').value = '';
    $('paymentForm').dataset.installmentId = installmentId ? String(installmentId) : '';
    openModal('paymentModal');
  }

  async function savePayment() {
    const loanId = $('pfLoanId').value;
    const instId = $('paymentForm').dataset.installmentId;
    try {
      const payload = {
        payment_type: $('pfType').value,
        payment_date: $('pfDate').value,
        amount: Number($('pfAmount').value || 0),
        payment_mode: $('pfMode').value,
        reference_no: $('pfRef').value.trim(),
        recalc_mode: $('pfRecalcMode').value,
        notes: $('pfNotes').value.trim(),
      };
      if (instId && payload.payment_type === 'EMI') payload.installment_id = Number(instId);
      const res = await api(`/api/loans/${loanId}/payments`, { method: 'POST', body: payload });
      closeModal('paymentModal');
      toast(`Payment recorded (${res.receipt_no})!`);
      await loadAllCore();
      if ($('loanDrawerBackdrop').classList.contains('open')) openLoanDrawer(Number(loanId));
    } catch (err) {
      toast(err.message, 'err');
    }
  }

  async function reversePayment(payId) {
    if (!confirm('Reverse this payment transaction and restore installment status?')) return;
    try {
      const updated = await api(`/api/payments/${payId}`, { method: 'DELETE' });
      toast('Payment reversed.');
      await loadAllCore();
      if (updated?.id) openLoanDrawer(updated.id);
    } catch (err) {
      toast(err.message, 'err');
    }
  }

  async function runPrepaySim(loanId) {
    try {
      const ln = state.activeLoan;
      const c = ln.currency;
      const res = await api(`/api/loans/${loanId}/simulate-prepay`, {
        method: 'POST',
        body: {
          lump_sum_prepay: Number($('simLump').value || 0),
          extra_per_period: Number($('simExtra').value || 0),
          prepay_penalty_pct: Number($('simPen').value || 0),
        },
      });
      $('prepaySimOut').innerHTML = `
        <div class="grid-3">
          <div class="kpi-card" style="box-shadow:none"><div class="kpi-label">Net Interest Savings</div><div class="kpi-val num text-emerald">${fmtMoney(res.net_savings, c)}</div><div class="kpi-sub"><span>Penalty: ${fmtMoney(res.prepayment_penalty, c)}</span></div></div>
          <div class="kpi-card" style="box-shadow:none"><div class="kpi-label">Installments Saved</div><div class="kpi-val num">${res.periods_saved} Periods</div><div class="kpi-sub"><span>${res.baseline_periods} &rarr; ${res.simulated_periods}</span></div></div>
          <div class="kpi-card" style="box-shadow:none"><div class="kpi-label">New Debt-Free Date</div><div class="kpi-val num" style="font-size:17px">${esc(res.simulated_payoff_date)}</div><div class="kpi-sub"><span>Was ${esc(res.baseline_payoff_date)}</span></div></div>
        </div>`;
      window.VaultCharts.renderPrepayChart($('prepayChartBox'), res.comparison_curve);
    } catch (err) {
      toast(err.message, 'err');
    }
  }

  async function submitRestructure(loanId) {
    try {
      await api(`/api/loans/${loanId}/restructure`, {
        method: 'POST',
        body: {
          new_rate: Number($('rsRate').value),
          extend_periods: Number($('rsExtend').value || 0),
          waiver_amount: Number($('rsWaiver').value || 0),
          new_status: $('rsStatus').value,
          reason: $('rsReason').value.trim() || 'Restructured loan schedule',
        },
      });
      toast('Loan restructured & future schedule rebuilt.');
      await loadAllCore();
      openLoanDrawer(loanId, 'schedule');
    } catch (err) {
      toast(err.message, 'err');
    }
  }

  function openRemindModal(loanId, amtDue = null, dueDate = null) {
    const ln = state.loans.find((x) => x.id === loanId) || state.activeLoan;
    if (!ln) return;
    const phone = ln.counterparty_phone || '';
    const email = ln.counterparty_email || '';
    const due = dueDate || ln.next_due_date || 'Upcoming';
    const amt = fmtMoney(amtDue || ln.next_due_amount || ln.emi_amount, ln.currency);
    const owner = state.settings.owner_name || state.user?.business_name || 'LoanVault Pro';
    const msg = `Dear ${ln.counterparty_name},\n\nPayment reminder from ${owner} regarding Loan ${ln.loan_code} (${ln.title}):\n• Due Amount: ${amt}\n• Due Date: ${due}\n• Outstanding Balance: ${fmtMoney(ln.outstanding_principal, ln.currency)}\n\nPlease share transaction reference once settled. Thank you.`;

    $('rmPhone').value = phone;
    $('rmEmail').value = email;
    $('rmMessage').value = msg;
    const syncLinks = () => {
      const cleanPhone = $('rmPhone').value.replace(/[^0-9]/g, '');
      const text = encodeURIComponent($('rmMessage').value);
      $('btnWaRemind').href = cleanPhone ? `https://wa.me/${cleanPhone}?text=${text}` : `https://wa.me/?text=${text}`;
      const sub = encodeURIComponent(`Payment Reminder: ${ln.loan_code} (${ln.title})`);
      $('btnEmailRemind').href = `mailto:${encodeURIComponent($('rmEmail').value.trim())}?subject=${sub}&body=${text}`;
    };
    $('rmPhone').oninput = syncLinks;
    $('rmEmail').oninput = syncLinks;
    $('rmMessage').oninput = syncLinks;
    syncLinks();
    openModal('remindModal');
  }

  function filterLoansByCustomer(cpId) {
    state.loanFilterCpId = cpId;
    state.loanFilterDir = 'ALL';
    document.querySelectorAll('#loanDirTabs .tab-btn').forEach((x) => x.classList.toggle('active', x.dataset.dir === 'ALL'));
    switchView('loans');
    toast('Filtered loans for selected customer. Click All Loans tab to reset.');
  }

  async function submitRateRevision(loanId) {
    try {
      await api(`/api/loans/${loanId}/rate-revision`, {
        method: 'POST',
        body: {
          new_rate: Number($('rrNewRate').value),
          effective_date: $('rrDate').value,
          recalc_mode: $('rrMode').value,
          reason: $('rrReason').value.trim(),
        },
      });
      toast('Interest rate revised & remaining schedule updated.');
      await loadAllCore();
      openLoanDrawer(loanId, 'rates');
    } catch (err) {
      toast(err.message, 'err');
    }
  }

  async function uploadDocument(loanId) {
    const file = $('docFile').files[0];
    if (!file) { toast('Please select a file to upload.', 'err'); return; }
    const reader = new FileReader();
    reader.onload = async () => {
      try {
        await api(`/api/loans/${loanId}/documents`, {
          method: 'POST',
          body: {
            title: $('docTitle').value.trim() || file.name,
            doc_type: $('docType').value,
            filename: file.name,
            mime_type: file.type || 'application/octet-stream',
            content_base64: reader.result,
          },
        });
        toast('Document securely stored in Vault.');
        await loadAllCore();
        openLoanDrawer(loanId, 'documents');
      } catch (err) {
        toast(err.message, 'err');
      }
    };
    reader.readAsDataURL(file);
  }

  async function deleteDocument(docId, loanId) {
    if (!confirm('Delete this document from Vault?')) return;
    try {
      await api(`/api/documents/${docId}`, { method: 'DELETE' });
      toast('Document removed.');
      await loadAllCore();
      openLoanDrawer(loanId, 'documents');
    } catch (err) {
      toast(err.message, 'err');
    }
  }

  function openCpModal(cp = null) {
    $('cpForm').reset();
    $('cpId').value = cp?.id || '';
    $('cpModalTitle').textContent = cp ? `Edit ${cp.name}` : 'Add Bank / Borrower';
    if (cp) {
      $('cpName').value = cp.name || '';
      $('cpType').value = cp.party_type || 'BANK';
      $('cpKyc').value = cp.kyc_id || '';
      $('cpPhone').value = cp.phone || '';
      $('cpEmail').value = cp.email || '';
      $('cpBankAcc').value = cp.bank_account || '';
      $('cpSwift').value = cp.ifsc_swift_iban || '';
      $('cpRisk').value = cp.risk_tier || 'LOW';
      $('cpNotes').value = cp.notes || '';
    }
    openModal('cpModal');
  }

  async function saveCp() {
    const id = $('cpId').value;
    const payload = {
      name: $('cpName').value.trim(),
      party_type: $('cpType').value,
      kyc_id: $('cpKyc').value.trim(),
      phone: $('cpPhone').value.trim(),
      email: $('cpEmail').value.trim(),
      bank_account: $('cpBankAcc').value.trim(),
      ifsc_swift_iban: $('cpSwift').value.trim(),
      risk_tier: $('cpRisk').value,
      notes: $('cpNotes').value.trim(),
    };
    try {
      if (id) await api(`/api/counterparties/${id}`, { method: 'PUT', body: payload });
      else await api('/api/counterparties', { method: 'POST', body: payload });
      closeModal('cpModal');
      toast('Counterparty saved.');
      await loadAllCore();
    } catch (err) {
      toast(err.message, 'err');
    }
  }

  async function deleteCp(cpId) {
    if (!confirm('Delete this counterparty? Linked loans will remain preserved.')) return;
    try {
      await api(`/api/counterparties/${cpId}`, { method: 'DELETE' });
      toast('Counterparty deleted.');
      await loadAllCore();
    } catch (err) {
      toast(err.message, 'err');
    }
  }

  async function toggleReminder(id, done) {
    try {
      await api(`/api/reminders/${id}`, { method: 'PUT', body: { is_done: done } });
      await loadAllCore();
    } catch (err) {
      toast(err.message, 'err');
    }
  }

  // Global Command Search
  async function runCmdSearch(q) {
    const box = $('cmdSearchResults');
    if (!q.trim()) {
      box.innerHTML = '<div class="text-muted" style="padding:10px">Start typing to search loans, banks, borrowers, receipts, or documents...</div>';
      return;
    }
    const res = await api(`/api/search?q=${encodeURIComponent(q)}`);
    let htmlOut = '';
    res.loans.forEach((l) => {
      htmlOut += `<div class="cmd-item" onclick="window.App.closeModal('searchModal');window.App.openLoanDrawer(${l.id})">
        <div><strong>${esc(l.title)}</strong> <span class="text-muted">(${esc(l.loan_code)} · ${esc(l.counterparty_name)})</span></div>
        <span class="num">${fmtMoney(l.outstanding_principal, l.currency)}</span>
      </div>`;
    });
    res.payments.forEach((p) => {
      htmlOut += `<div class="cmd-item" onclick="window.App.closeModal('searchModal');window.App.openLoanDrawer(${p.loan_id}, 'payments')">
        <div>Receipt <strong>${esc(p.receipt_no)}</strong> <span class="text-muted">(${esc(p.loan_code)} · ${esc(p.payment_date)})</span></div>
        <span class="num">${fmtMoney(p.amount, p.currency)}</span>
      </div>`;
    });
    res.documents.forEach((d) => {
      htmlOut += `<div class="cmd-item" onclick="window.App.closeModal('searchModal');window.App.openLoanDrawer(${d.loan_id}, 'documents')">
        <div>Doc: <strong>${esc(d.title)}</strong> <span class="text-muted">(${esc(d.loan_code)})</span></div>
        <span class="badge badge-neutral">${esc(d.doc_type)}</span>
      </div>`;
    });
    box.innerHTML = htmlOut || '<div class="text-muted" style="padding:12px">No matches found.</div>';
  }

  // ------------------------------------------------------------------
  // Event Binding
  // ------------------------------------------------------------------
  function bindEvents() {
    document.querySelectorAll('#authModeTabs .tab-btn').forEach((b) => {
      b.onclick = () => {
        state.authMode = b.dataset.amode;
        document.querySelectorAll('#authModeTabs .tab-btn').forEach((x) => x.classList.toggle('active', x === b));
        $('authRegFields').classList.toggle('hidden', state.authMode !== 'register');
        $('authSubmitBtn').textContent = state.authMode === 'register'
          ? 'Create Free Business Account'
          : 'Sign In to My Vault';
      };
    });

    $('authForm').onsubmit = async (e) => {
      e.preventDefault();
      $('authErr').textContent = '';
      try {
        const url = state.authMode === 'register' ? '/api/auth/register' : '/api/auth/login';
        const body = {
          email: $('authEmail').value.trim(),
          password: $('authPassword').value,
        };
        if (state.authMode === 'register') {
          body.full_name = $('authFullName').value.trim();
          body.business_name = $('authBusinessName').value.trim();
        }
        const res = await api(url, { method: 'POST', body });
        state.token = res.token;
        state.user = res.user;
        sessionStorage.setItem('lv_token', res.token);
        $('authForm').reset();
        showAuthScreen(false);
        toast(`Welcome, ${res.user.full_name}!`);
        await boot();
      } catch (err) {
        $('authErr').textContent = err.message;
      }
    };

    $('btnSignOut').onclick = signOut;
    $('btnLockSignOut').onclick = signOut;

    const syncCloudBothWays = async () => {
      const cu = ($('setCloudSyncUrl')?.value || state.settings.cloud_sync_url || localStorage.getItem('lv_cloud_url') || '').trim();
      if (!cu) { toast('Paste your Google Apps Script URL in Backups, FX & Security first.', 'err'); return; }
      localStorage.setItem('lv_cloud_url', cu);
      try {
        if ($('btnCloudSyncTop')) $('btnCloudSyncTop').textContent = 'Syncing...';
        if (state.browserMode) {
          await api('/api/cloud/sync', { method: 'POST', body: { cloud_url: cu, mode: 'push' } });
          await api('/api/cloud/sync', { method: 'POST', body: { cloud_url: cu, mode: 'pull' } });
        } else {
          const snap = await api('/api/export/json');
          const pullRes = await fetch(`${cu}?action=pullVault&email=${encodeURIComponent(state.user?.email || '')}`);
          const pullJson = await pullRes.json();
          const cloudLoans = pullJson?.vault?.tables?.loans || [];
          const localLoans = snap?.tables?.loans || [];
          if (!localLoans.length && cloudLoans.length) {
            await api('/api/backup/restore-json', { method: 'POST', body: pullJson.vault });
          } else {
            const pushRes = await fetch(cu, {
              method: 'POST',
              headers: { 'Content-Type': 'text/plain;charset=utf-8' },
              body: JSON.stringify({ action: 'pushVault', user: state.user, vault: snap }),
            });
            const pj = await pushRes.json();
            if (pj.status !== 'success') throw new Error(pj.message || 'Cloud push failed');
          }
        }
        toast('Synced securely with Google Sheet Cloud!');
        await loadAllCore();
      } catch (err) {
        toast(err.message, 'err');
      } finally {
        if ($('btnCloudSyncTop')) $('btnCloudSyncTop').textContent = 'Cloud Sync';
      }
    };
    if ($('btnCloudSyncTop')) $('btnCloudSyncTop').onclick = syncCloudBothWays;
    if ($('btnSyncCloudNow')) $('btnSyncCloudNow').onclick = syncCloudBothWays;
    if ($('btnCopyCloudLink')) {
      $('btnCopyCloudLink').onclick = async () => {
        const cu = ($('setCloudSyncUrl')?.value || localStorage.getItem('lv_cloud_url') || '').trim();
        if (!cu) { toast('Enter & save your Cloud Sync URL first.', 'err'); return; }
        const base = window.location.hostname === 'localhost' || window.location.hostname === '127.0.0.1'
          ? 'https://zipbodo-wq.github.io/loan-vault-pro/'
          : `${window.location.origin}${window.location.pathname}`;
        const shareUrl = `${base}?cloud=${encodeURIComponent(cu)}`;
        try {
          await navigator.clipboard.writeText(shareUrl);
          toast('Copied Multi-PC Online Link! Open it on any other PC.');
        } catch {
          prompt('Copy this Multi-PC Online Link:', shareUrl);
        }
      };
    }

    if ($('btnUseBrowserMode')) {
      $('btnUseBrowserMode').onclick = () => {
        state.browserMode = true;
        sessionStorage.setItem('lv_browser_mode', '1');
        $('authErr').textContent = '';
        $('offlineSwitchWrap')?.classList.add('hidden');
        toast('Switched to Browser Offline Mode');
        boot();
      };
    }

    document.addEventListener('click', (e) => {
      if (!state.browserMode || !window.BrowserVault) return;
      const a = e.target.closest('a[href^="/api/"]');
      if (!a) return;
      e.preventDefault();
      window.BrowserVault.handleLinkClick(a.getAttribute('href'), state.token);
    });

    $('btnCopyRemind').onclick = async () => {
      try {
        await navigator.clipboard.writeText($('rmMessage').value);
        toast('Reminder copied to clipboard!');
      } catch {
        toast('Select and copy text manually.', 'err');
      }
    };

    $('mobileMenuBtn').onclick = () => $('sidebar').classList.toggle('open');
    document.querySelectorAll('.nav-item').forEach((b) => {
      b.onclick = () => switchView(b.dataset.view);
    });

    $('btnNewLoanTop').onclick = openLoanModal;
    $('btnAddFirstLoan').onclick = openLoanModal;
    $('btnQuickPayTop').onclick = () => openPaymentModal();
    $('btnPreviewLoan').onclick = previewLoan;
    $('btnSaveLoan').onclick = saveLoan;
    $('btnSavePayment').onclick = savePayment;
    $('btnSaveCp').onclick = saveCp;

    $('drawerCloseBtn').onclick = () => $('loanDrawerBackdrop').classList.remove('open');
    document.querySelectorAll('#drawerTabs .tab-btn').forEach((b) => {
      b.onclick = () => {
        state.drawerTab = b.dataset.dtab;
        document.querySelectorAll('#drawerTabs .tab-btn').forEach((x) => x.classList.toggle('active', x === b));
        renderDrawerTab();
      };
    });

    document.querySelectorAll('#loanDirTabs .tab-btn').forEach((b) => {
      b.onclick = () => {
        state.loanFilterDir = b.dataset.dir;
        if (b.dataset.dir === 'ALL') state.loanFilterCpId = null;
        document.querySelectorAll('#loanDirTabs .tab-btn').forEach((x) => x.classList.toggle('active', x === b));
        renderLoansTable();
      };
    });
    ['loanSearchInput', 'loanCatFilter', 'loanCurrFilter', 'loanSortSelect'].forEach((id) => {
      $(id).addEventListener('input', renderLoansTable);
      $(id).addEventListener('change', renderLoansTable);
    });

    $('baseCurrencySelect').onchange = async (e) => {
      await api('/api/settings', { method: 'PUT', body: { base_currency: e.target.value } });
      await loadAllCore();
      toast(`Base display currency set to ${e.target.value}`);
    };

    $('btnThemeToggle').onclick = async () => {
      const next = (state.settings.theme || 'dark') === 'dark' ? 'light' : 'dark';
      await api('/api/settings', { method: 'PUT', body: { theme: next } });
      await loadAllCore();
    };

    $('btnPrivacyMask').onclick = async () => {
      await api('/api/settings', { method: 'PUT', body: { privacy_mask: !state.settings.privacy_mask } });
      await loadAllCore();
    };

    const loadDemoHandler = async () => {
      await api('/api/demo/load', { method: 'POST', body: {} });
      toast('Loaded 6 international sample loans across INR, USD & EUR!');
      await loadAllCore();
    };
    $('btnLoadDemo').onclick = loadDemoHandler;
    $('btnReloadDemoAdmin').onclick = loadDemoHandler;

    $('btnClearVaultAdmin').onclick = async () => {
      if (!confirm('Permanently delete ALL loans, payments, schedules & documents?')) return;
      await api('/api/demo/clear', { method: 'POST', body: {} });
      toast('All vault data cleared.');
      await loadAllCore();
    };

    $('btnAddReminder').onclick = () => {
      $('remTitle').value = '';
      $('remDate').value = new Date().toISOString().slice(0, 10);
      $('remLoanId').innerHTML = '<option value="">General Vault Reminder</option>' +
        state.loans.map((l) => `<option value="${l.id}">${esc(l.loan_code)} — ${esc(l.title)}</option>`).join('');
      openModal('reminderModal');
    };

    $('btnSaveReminder').onclick = async () => {
      try {
        await api('/api/reminders', {
          method: 'POST',
          body: {
            title: $('remTitle').value.trim(),
            due_date: $('remDate').value,
            priority: $('remPriority').value,
            loan_id: $('remLoanId').value ? Number($('remLoanId').value) : null,
          },
        });
        closeModal('reminderModal');
        toast('Reminder added.');
        await loadAllCore();
      } catch (err) { toast(err.message, 'err'); }
    };

    $('calMonthInput').onchange = (e) => { state.calMonth = e.target.value; loadAndRenderCalendar(); };
    const shiftMonth = (delta) => {
      const [y, m] = state.calMonth.split('-').map(Number);
      const d = new Date(y, m - 1 + delta, 1);
      state.calMonth = `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, '0')}`;
      loadAndRenderCalendar();
    };
    $('calPrevBtn').onclick = () => shiftMonth(-1);
    $('calNextBtn').onclick = () => shiftMonth(1);

    $('btnRunOptimizer').onclick = renderAnalytics;
    $('btnRefreshAudit').onclick = renderVaultAdmin;

    $('settingsForm').onsubmit = async (e) => {
      e.preventDefault();
      const fx = {};
      document.querySelectorAll('[data-fx]').forEach((inp) => {
        fx[inp.dataset.fx] = Number(inp.value || 1);
      });
      await api('/api/settings', {
        method: 'PUT',
        body: {
          owner_name: $('setOwnerName').value.trim(),
          alert_lead_days: Number($('setAlertDays').value || 7),
          google_client_id: $('setGoogleClientId').value.trim(),
          cloud_sync_url: ($('setCloudSyncUrl')?.value || '').trim(),
          fx_rates: fx,
        },
      });
      if ($('setCloudSyncUrl')) localStorage.setItem('lv_cloud_url', $('setCloudSyncUrl').value.trim());
      toast('Settings, Cloud URL & FX rates saved.');
      await loadAllCore();
    };

    $('btnSavePin').onclick = async () => {
      try {
        await api('/api/auth/pin', {
          method: 'POST',
          body: { current_pin: $('currentPinInput').value, new_pin: $('newPinInput').value },
        });
        $('currentPinInput').value = '';
        $('newPinInput').value = '';
        toast('Secondary Vault PIN updated.');
        await loadAllCore();
      } catch (err) { toast(err.message, 'err'); }
    };

    $('btnDisablePin').onclick = async () => {
      try {
        await api('/api/auth/pin', {
          method: 'POST',
          body: { current_pin: $('currentPinInput').value, new_pin: '' },
        });
        $('currentPinInput').value = '';
        toast('Secondary Vault PIN disabled.');
        await loadAllCore();
      } catch (err) { toast(err.message, 'err'); }
    };

    $('btnLockNow').onclick = async () => {
      await api('/api/auth/lock', { method: 'POST', body: {} });
      showLockScreen(true);
    };

    $('unlockForm').onsubmit = async (e) => {
      e.preventDefault();
      $('unlockErr').textContent = '';
      try {
        await api('/api/auth/unlock', {
          method: 'POST',
          body: { pin: $('unlockPinInput').value },
        });
        $('unlockPinInput').value = '';
        showLockScreen(false);
        await loadAllCore();
      } catch (err) {
        $('unlockErr').textContent = err.message;
      }
    };

    $('restoreJsonInput').onchange = (e) => {
      const file = e.target.files[0];
      if (!file) return;
      const reader = new FileReader();
      reader.onload = async () => {
        try {
          const parsed = JSON.parse(reader.result);
          await api('/api/backup/restore-json', { method: 'POST', body: parsed });
          toast('Vault restored from JSON backup!');
          await loadAllCore();
        } catch (err) { toast(err.message, 'err'); }
      };
      reader.readAsText(file);
    };

    $('searchTrigger').onclick = () => {
      openModal('searchModal');
      setTimeout(() => $('cmdSearchInput').focus(), 40);
      runCmdSearch($('cmdSearchInput').value);
    };
    $('cmdSearchInput').oninput = (e) => runCmdSearch(e.target.value);

    document.addEventListener('keydown', (e) => {
      if ((e.ctrlKey || e.metaKey) && e.key.toLowerCase() === 'k') {
        e.preventDefault();
        $('searchTrigger').click();
      } else if (e.key === 'Escape') {
        ['searchModal', 'loanModal', 'paymentModal', 'cpModal', 'reminderModal', 'remindModal'].forEach(closeModal);
        $('loanDrawerBackdrop').classList.remove('open');
      }
    });
  }

  document.addEventListener('DOMContentLoaded', () => {
    const cloudParam = new URLSearchParams(window.location.search).get('cloud');
    if (cloudParam && cloudParam.startsWith('https://script.google.com/')) {
      localStorage.setItem('lv_cloud_url', cloudParam.trim());
    }
    bindEvents();
    boot();
  });

  return {
    switchView,
    openModal,
    closeModal,
    openLoanModal,
    openEditLoan,
    openLoanDrawer,
    openPaymentModal,
    openRemindModal,
    filterLoansByCustomer,
    reversePayment,
    runPrepaySim,
    submitRateRevision,
    submitRestructure,
    uploadDocument,
    deleteDocument,
    openCpModal,
    deleteCp,
    toggleReminder,
  };
})();
