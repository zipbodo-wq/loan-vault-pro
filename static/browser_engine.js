/**
 * LoanVault Pro — Pure-Browser Multi-User & Financial Engine
 * Activates automatically on GitHub Pages / static hosts (or offline fallback),
 * mirroring the Python+SQLite REST API with per-user isolated localStorage vaults.
 */

window.BrowserVault = (() => {
  const MASTER_KEY = 'lv_master_accounts_v1';
  const CLOUD_URL_KEY = 'lv_cloud_url';
  const DEFAULT_CLIENT_ID = '507115072468-bkr2762hf3op046er5atbujkt6q4gf9v.apps.googleusercontent.com';
  const DEFAULT_FX = {
    INR: 1.0, USD: 84.5, EUR: 91.2, GBP: 107.8, AED: 23.01,
    SGD: 63.1, AUD: 55.4, CAD: 60.8, CHF: 96.5, JPY: 0.56,
  };
  const PERIODS_PER_YEAR = { MONTHLY: 12, BIWEEKLY: 26, WEEKLY: 52, QUARTERLY: 4, BULLET: 1 };

  const nowIso = () => new Date().toISOString().slice(0, 19).replace('T', ' ');
  const todayIso = () => new Date().toISOString().slice(0, 10);
  const round2 = (v, curr = 'INR') => (String(curr).toUpperCase() === 'JPY' ? Math.round(Number(v || 0)) : Math.round((Number(v || 0) + Number.EPSILON) * 100) / 100);

  function simpleHash(str) {
    let h = 2166136261;
    for (let i = 0; i < str.length; i++) {
      h ^= str.charCodeAt(i);
      h = Math.imul(h, 16777619);
    }
    return 'h_' + (h >>> 0).toString(16);
  }

  function decodeJwtPayload(jwt) {
    const parts = String(jwt || '').split('.');
    if (parts.length !== 3) throw new Error('Invalid Google credential');
    let b64 = parts[1].replace(/-/g, '+').replace(/_/g, '/');
    while (b64.length % 4) b64 += '=';
    const jsonStr = decodeURIComponent(atob(b64).split('').map((c) => '%' + ('00' + c.charCodeAt(0).toString(16)).slice(-2)).join(''));
    return JSON.parse(jsonStr);
  }

  function loadMaster() {
    try {
      const raw = JSON.parse(localStorage.getItem(MASTER_KEY) || 'null');
      if (raw && Array.isArray(raw.users)) return raw;
    } catch {}
    return { users: [], sessions: {}, google_client_id: DEFAULT_CLIENT_ID };
  }

  function saveMaster(m) {
    localStorage.setItem(MASTER_KEY, JSON.stringify(m));
  }

  function vaultKey(slug) { return `lv_vault_${slug}`; }

  function loadVault(user) {
    try {
      const raw = JSON.parse(localStorage.getItem(vaultKey(user.user_slug)) || 'null');
      if (raw && raw.settings) return raw;
    } catch {}
    const fresh = {
      nextIds: { cp: 1, loan: 1, sched: 1, pay: 1, rate: 1, doc: 1, rem: 1, audit: 1 },
      settings: {
        owner_name: user.business_name || user.full_name || 'KJR Seva Treasury',
        base_currency: 'INR',
        theme: 'dark',
        alert_lead_days: 7,
        fx_rates: { ...DEFAULT_FX },
        pin_hash: '',
        privacy_mask: false,
      },
      counterparties: [],
      loans: [],
      schedule_installments: [],
      payments: [],
      rate_revisions: [],
      documents: [],
      reminders: [],
      audit_log: [],
    };
    saveVault(user, fresh);
    return fresh;
  }

  let cloudPushTimer = null;
  function getCloudUrl() {
    return (localStorage.getItem(CLOUD_URL_KEY) || '').trim();
  }

  function buildSnapshot(v) {
    return {
      schema_version: 1,
      exported_at: nowIso(),
      settings: v.settings,
      tables: {
        counterparties: v.counterparties,
        loans: v.loans,
        schedule_installments: v.schedule_installments,
        payments: v.payments,
        rate_revisions: v.rate_revisions,
        documents: v.documents,
        reminders: v.reminders,
        audit_log: v.audit_log,
      },
    };
  }

  function applySnapshot(v, snap) {
    if (!snap || !snap.tables) return;
    const keys = ['counterparties', 'loans', 'schedule_installments', 'payments', 'rate_revisions', 'documents', 'reminders', 'audit_log'];
    keys.forEach((k) => { v[k] = Array.isArray(snap.tables[k]) ? snap.tables[k] : []; });
    if (snap.settings) {
      ['owner_name', 'base_currency', 'theme', 'alert_lead_days', 'fx_rates'].forEach((k) => {
        if (snap.settings[k] !== undefined) v.settings[k] = snap.settings[k];
      });
    }
    const maxId = (arr) => arr.reduce((m, r) => Math.max(m, Number(r.id || 0)), 0) + 1;
    v.nextIds = {
      cp: maxId(v.counterparties),
      loan: maxId(v.loans),
      sched: maxId(v.schedule_installments),
      pay: maxId(v.payments),
      rate: maxId(v.rate_revisions),
      doc: maxId(v.documents),
      rem: maxId(v.reminders),
      audit: maxId(v.audit_log),
    };
  }

  async function pushToCloudNow(user, v) {
    const cu = getCloudUrl();
    if (!cu || typeof fetch !== 'function' || !user) return false;
    try {
      const resp = await fetch(cu, {
        method: 'POST',
        headers: { 'Content-Type': 'text/plain;charset=utf-8' },
        body: JSON.stringify({ action: 'pushVault', user, vault: buildSnapshot(v) }),
      });
      const json = await resp.json();
      return json.status === 'success';
    } catch {
      return false;
    }
  }

  async function pullFromCloud(email) {
    const cu = getCloudUrl();
    if (!cu || typeof fetch !== 'function' || !email) return null;
    try {
      const resp = await fetch(`${cu}?action=pullVault&email=${encodeURIComponent(email.toLowerCase())}`);
      const json = await resp.json();
      return json.status === 'success' ? json : null;
    } catch {
      return null;
    }
  }

  function saveVault(user, v, skipCloud = false) {
    localStorage.setItem(vaultKey(user.user_slug), JSON.stringify(v));
    if (!skipCloud && getCloudUrl() && typeof fetch === 'function') {
      clearTimeout(cloudPushTimer);
      cloudPushTimer = setTimeout(() => { pushToCloudNow(user, v); }, 1000);
    }
  }

  function addAudit(v, entityType, entityId, action, summary) {
    v.audit_log.unshift({
      id: v.nextIds.audit++,
      entity_type: entityType,
      entity_id: entityId || 0,
      action,
      summary,
      created_at: nowIso(),
    });
    if (v.audit_log.length > 400) v.audit_log.length = 400;
  }

  // ------------------------------------------------------------------
  // Financial Math (mirrors app/finance_engine.py)
  // ------------------------------------------------------------------
  function addMonthsAnchored(isoDate, months, anchorDay) {
    const [y, m, d] = isoDate.split('-').map(Number);
    const totalM = (y * 12 + (m - 1)) + months;
    const ny = Math.floor(totalM / 12);
    const nm = (totalM % 12) + 1;
    const maxDay = new Date(ny, nm, 0).getDate();
    const nd = Math.min(anchorDay || d, maxDay);
    return `${ny}-${String(nm).padStart(2, '0')}-${String(nd).padStart(2, '0')}`;
  }

  function addDays(isoDate, days) {
    const dt = new Date(isoDate + 'T00:00:00Z');
    dt.setUTCDate(dt.getUTCDate() + days);
    return dt.toISOString().slice(0, 10);
  }

  function advanceDueDate(firstIso, idx, freq, anchorDay) {
    if (idx === 0) return firstIso;
    if (freq === 'QUARTERLY') return addMonthsAnchored(firstIso, idx * 3, anchorDay);
    if (freq === 'BIWEEKLY') return addDays(firstIso, 14 * idx);
    if (freq === 'WEEKLY') return addDays(firstIso, 7 * idx);
    return addMonthsAnchored(firstIso, idx, anchorDay);
  }

  function computeInstallmentCount(tenureMonths, freq) {
    const m = Math.max(1, parseInt(tenureMonths || 1, 10));
    if (freq === 'QUARTERLY') return Math.max(1, Math.round(m / 3));
    if (freq === 'BIWEEKLY') return Math.max(1, Math.round((m * 26) / 12));
    if (freq === 'WEEKLY') return Math.max(1, Math.round((m * 52) / 12));
    if (freq === 'BULLET') return 1;
    return m;
  }

  function periodicRate(annualPct, freq, itype, dcc) {
    const r = Number(annualPct || 0) / 100;
    if (itype === 'ZERO_INTEREST' || r <= 0) return 0;
    const periods = PERIODS_PER_YEAR[freq] || 12;
    const basis = dcc === 'ACTUAL_360' ? 360 : 365;
    if (itype === 'COMPOUND_DAILY') return Math.pow(1 + r / basis, basis / periods) - 1;
    if (itype === 'COMPOUND_MONTHLY' && periods !== 12) return Math.pow(1 + r / 12, 12 / periods) - 1;
    if (dcc === 'ACTUAL_360') return (r * 365) / 360 / periods;
    return r / periods;
  }

  function estimateApr(principal, emi, nPeriods, periodsYr, upfrontFees) {
    const net = principal - Math.max(0, upfrontFees || 0);
    if (net <= 0 || emi <= 0 || nPeriods <= 0 || emi * nPeriods <= net) return 0;
    let lo = 0; let hi = 2;
    for (let i = 0; i < 65; i++) {
      const mid = (lo + hi) / 2;
      const pv = mid === 0 ? emi * nPeriods : (emi * (1 - Math.pow(1 + mid, -nPeriods))) / mid;
      if (pv > net) lo = mid; else hi = mid;
    }
    return round2(((lo + hi) / 2) * periodsYr * 100);
  }

  function generateSchedule(opts) {
    const curr = (opts.currency || 'INR').toUpperCase();
    const P = round2(opts.principal, curr);
    const freq = (opts.frequency || 'MONTHLY').toUpperCase();
    const itype = (opts.interest_type || 'REDUCING_BALANCE').toUpperCase();
    const dcc = (opts.day_count_convention || '30_360').toUpperCase();
    const startNo = opts.start_installment_no || 1;
    const startD = (opts.start_date_str || todayIso()).slice(0, 10);
    const emiDay = opts.emi_day ? parseInt(opts.emi_day, 10) : parseInt(startD.slice(8, 10), 10);
    const firstD = opts.first_emi_date_str
      ? opts.first_emi_date_str.slice(0, 10)
      : advanceDueDate(startD, 1, freq, emiDay);
    if (P <= 0) {
      return { calculated_emi: 0, effective_apr: 0, total_interest: 0, total_principal: 0, total_payable: 0, maturity_date: firstD, installment_count: 0, schedule: [] };
    }

    const nTotal = computeInstallmentCount(opts.tenure_months || 12, freq);
    const morN = Math.max(0, Math.min(parseInt(opts.moratorium_months || 0, 10), Math.max(0, nTotal - 1)));
    const anchor = parseInt(opts.emi_day || firstD.slice(8, 10), 10);
    const rPer = periodicRate(opts.annual_rate_pct || 0, freq, itype, dcc);
    const periodsYr = PERIODS_PER_YEAR[freq] || 12;

    const schedule = [];
    let bal = P;
    let totInt = 0;
    let totPrin = 0;
    let calcEmi = 0;

    if (itype === 'FLAT_RATE') {
      const years = Math.max(1, parseInt(opts.tenure_months || 12, 10)) / 12;
      const flatInt = round2(P * (Number(opts.annual_rate_pct || 0) / 100) * years, curr);
      const perP = round2(P / nTotal, curr);
      const perI = round2(flatInt / nTotal, curr);
      calcEmi = opts.emi_override ? round2(opts.emi_override, curr) : round2(perP + perI, curr);
      for (let i = 0; i < nTotal; i++) {
        const due = advanceDueDate(firstD, i, freq, anchor);
        const open = bal;
        const pPart = i === nTotal - 1 ? open : Math.min(open, perP);
        const iPart = i === nTotal - 1 ? Math.max(0, round2(flatInt - totInt, curr)) : perI;
        const close = Math.max(0, round2(open - pPart, curr));
        totInt = round2(totInt + iPart, curr);
        totPrin = round2(totPrin + pPart, curr);
        bal = close;
        schedule.push({ installment_no: startNo + i, due_date: due, opening_balance: open, installment_amount: round2(pPart + iPart, curr), principal_component: pPart, interest_component: iPart, closing_balance: close });
      }
    } else if (itype === 'INTEREST_ONLY' || freq === 'BULLET') {
      calcEmi = round2(P * rPer, curr);
      for (let i = 0; i < nTotal; i++) {
        const due = advanceDueDate(firstD, i, freq, anchor);
        const open = bal;
        const iPart = round2(open * rPer, curr);
        const pPart = i === nTotal - 1 ? open : 0;
        const close = Math.max(0, round2(open - pPart, curr));
        totInt = round2(totInt + iPart, curr);
        totPrin = round2(totPrin + pPart, curr);
        bal = close;
        schedule.push({ installment_no: startNo + i, due_date: due, opening_balance: open, installment_amount: round2(pPart + iPart, curr), principal_component: pPart, interest_component: iPart, closing_balance: close });
      }
    } else {
      const amortN = Math.max(1, nTotal - morN);
      calcEmi = rPer <= 0
        ? round2(P / amortN, curr)
        : round2((P * rPer * Math.pow(1 + rPer, amortN)) / (Math.pow(1 + rPer, amortN) - 1), curr);
      if (opts.emi_override && Number(opts.emi_override) > round2(P * rPer, curr)) {
        calcEmi = round2(opts.emi_override, curr);
      }
      for (let i = 0; i < morN; i++) {
        const due = advanceDueDate(firstD, i, freq, anchor);
        const iPart = round2(bal * rPer, curr);
        totInt = round2(totInt + iPart, curr);
        schedule.push({ installment_no: startNo + i, due_date: due, opening_balance: bal, installment_amount: iPart, principal_component: 0, interest_component: iPart, closing_balance: bal });
      }
      let step = 0;
      const guard = Math.max(amortN * 3, 600);
      while (bal > 0 && step < guard) {
        const due = advanceDueDate(firstD, morN + step, freq, anchor);
        const open = bal;
        const iPart = round2(open * rPer, curr);
        const isLast = !opts.emi_override && step === amortN - 1;
        let pPart = (isLast || open + iPart <= calcEmi) ? open : round2(calcEmi - iPart, curr);
        if (pPart <= 0) pPart = open;
        const instAmt = (isLast || open + iPart <= calcEmi) ? round2(pPart + iPart, curr) : calcEmi;
        const close = Math.max(0, round2(open - pPart, curr));
        totInt = round2(totInt + iPart, curr);
        totPrin = round2(totPrin + pPart, curr);
        bal = close;
        schedule.push({ installment_no: startNo + morN + step, due_date: due, opening_balance: open, installment_amount: instAmt, principal_component: pPart, interest_component: iPart, closing_balance: close });
        step++;
      }
    }

    const effApr = itype === 'INTEREST_ONLY'
      ? round2(opts.annual_rate_pct || 0)
      : estimateApr(P, calcEmi, Math.max(1, schedule.length - morN), periodsYr, opts.upfront_fees || 0);
    return {
      calculated_emi: calcEmi,
      effective_apr: effApr,
      total_interest: totInt,
      total_principal: totPrin,
      total_payable: round2(totPrin + totInt, curr),
      maturity_date: schedule.length ? schedule[schedule.length - 1].due_date : firstD,
      installment_count: schedule.length,
      schedule,
    };
  }

  // ------------------------------------------------------------------
  // Enrich Loans & Core Queries
  // ------------------------------------------------------------------
  function enrichLoan(v, loan) {
    const bc = v.settings.base_currency || 'INR';
    const fx = v.settings.fx_rates || DEFAULT_FX;
    const baseFx = Number(fx[bc] || 1) || 1;
    const cFx = Number(fx[loan.currency] || 1) || 1;
    const toBase = (x) => round2((Number(x || 0) * cFx) / baseFx);
    const today = todayIso();

    const cp = v.counterparties.find((c) => c.id === loan.counterparty_id);
    const pays = v.payments.filter((p) => p.loan_id === loan.id);
    const sched = v.schedule_installments
      .filter((s) => s.loan_id === loan.id)
      .sort((a, b) => a.installment_no - b.installment_no);
    const docs = v.documents.filter((d) => d.loan_id === loan.id);

    const principalBase = Number(loan.disbursed_amount || loan.sanctioned_amount || 0);
    const prinPaid = round2(pays.reduce((a, p) => a + Number(p.principal_paid || 0), 0), loan.currency);
    const intPaid = round2(pays.reduce((a, p) => a + Number(p.interest_paid || 0), 0), loan.currency);
    const penPaid = round2(pays.reduce((a, p) => a + Number(p.penalty_paid || 0), 0), loan.currency);
    const totPaid = round2(pays.reduce((a, p) => a + Number(p.amount || 0), 0), loan.currency);
    const outstanding = round2(Math.max(0, principalBase - prinPaid), loan.currency);
    const repaidPct = principalBase > 0 ? Math.min(100, Math.round((prinPaid / principalBase) * 1000) / 10) : 0;

    let paidInst = 0; let remInst = 0; let overdueCnt = 0; let overdueAmt = 0; let maxOverdueDays = 0;
    let nextDueDate = ''; let nextDueAmt = 0; let remIntProj = 0;

    for (const inst of sched) {
      if (['PAID', 'WAIVED', 'PREPAID'].includes(inst.status)) { paidInst++; continue; }
      remInst++;
      const rem = Math.max(0, round2(inst.installment_amount - inst.paid_amount, loan.currency));
      remIntProj += Number(inst.interest_component || 0);
      if (!nextDueDate) { nextDueDate = inst.due_date; nextDueAmt = rem; }
      if (inst.due_date < today && !['CLOSED', 'FORECLOSED', 'WRITTEN_OFF'].includes(loan.status)) {
        overdueCnt++;
        overdueAmt += rem;
        const diff = Math.floor((new Date(today) - new Date(inst.due_date)) / 86400000);
        maxOverdueDays = Math.max(maxOverdueDays, diff);
      }
    }

    let effStatus = loan.status;
    if (outstanding <= 0.01 && !['FORECLOSED', 'WRITTEN_OFF'].includes(effStatus)) effStatus = 'CLOSED';
    else if (overdueCnt > 0 && effStatus === 'ACTIVE') effStatus = 'OVERDUE';

    return {
      ...loan,
      counterparty_name: cp ? cp.name : 'Unassigned',
      counterparty_type: cp ? cp.party_type : '',
      counterparty_phone: cp ? cp.phone : '',
      counterparty_email: cp ? cp.email : '',
      counterparty_kyc: cp ? cp.kyc_id : '',
      principal_base: round2(principalBase, loan.currency),
      total_principal_paid: prinPaid,
      total_interest_paid: intPaid,
      total_penalty_paid: penPaid,
      total_paid: totPaid,
      outstanding_principal: outstanding,
      remaining_interest_projected: round2(remIntProj, loan.currency),
      repaid_pct: repaidPct,
      total_installments: sched.length,
      paid_installments: paidInst,
      remaining_installments: remInst,
      next_due_date: nextDueDate,
      next_due_amount: round2(nextDueAmt, loan.currency),
      overdue_count: overdueCnt,
      overdue_amount: round2(overdueAmt, loan.currency),
      max_overdue_days: maxOverdueDays,
      effective_status: effStatus,
      payment_count: pays.length,
      document_count: docs.length,
      base_currency: bc,
      base_currency_outstanding: toBase(outstanding),
      base_currency_emi: toBase(loan.emi_amount),
      base_currency_principal: toBase(principalBase),
      base_currency_overdue: toBase(overdueAmt),
    };
  }

  function insertScheduleRows(v, loanId, rows, markPaidCount = 0) {
    const t = todayIso();
    rows.forEach((r, idx) => {
      const paid = idx < markPaidCount;
      const st = paid ? 'PAID' : (r.due_date < t ? 'OVERDUE' : r.due_date === t ? 'DUE_TODAY' : 'UPCOMING');
      v.schedule_installments.push({
        id: v.nextIds.sched++,
        loan_id: loanId,
        ...r,
        paid_amount: paid ? r.installment_amount : 0,
        paid_date: paid ? r.due_date : '',
        status: st,
      });
    });
  }

  function recalcUnpaidSchedule(v, loan, outstanding, recalcMode = 'REDUCE_TENURE', newRate = null) {
    const unpaid = v.schedule_installments
      .filter((s) => s.loan_id === loan.id && !['PAID', 'WAIVED', 'PREPAID'].includes(s.status))
      .sort((a, b) => a.installment_no - b.installment_no);
    if (outstanding <= 0.01) {
      unpaid.forEach((s) => { s.status = 'PREPAID'; s.closing_balance = 0; });
      return;
    }
    if (!unpaid.length) return;
    const freq = (loan.repayment_frequency || 'MONTHLY').toUpperCase();
    const nUnpaid = unpaid.length;
    const remMo = freq === 'QUARTERLY' ? nUnpaid * 3 : freq === 'BIWEEKLY' ? Math.max(1, Math.round((nUnpaid * 12) / 26)) : freq === 'WEEKLY' ? Math.max(1, Math.round((nUnpaid * 12) / 52)) : nUnpaid;
    const rateVal = newRate !== null ? Number(newRate) : Number(loan.interest_rate_annual);
    const emiOvr = recalcMode === 'REDUCE_TENURE' && loan.emi_amount > 0 ? loan.emi_amount : null;

    const res = generateSchedule({
      principal: outstanding,
      annual_rate_pct: rateVal,
      tenure_months: remMo,
      start_date_str: unpaid[0].due_date,
      first_emi_date_str: unpaid[0].due_date,
      frequency: freq,
      interest_type: loan.interest_type,
      emi_override: emiOvr,
      emi_day: loan.emi_day,
      currency: loan.currency,
      start_installment_no: unpaid[0].installment_no,
      day_count_convention: loan.day_count_convention || '30_360',
    });

    v.schedule_installments = v.schedule_installments.filter(
      (s) => !(s.loan_id === loan.id && !['PAID', 'WAIVED', 'PREPAID'].includes(s.status)),
    );
    insertScheduleRows(v, loan.id, res.schedule, 0);
    loan.maturity_date = res.maturity_date;
    loan.emi_amount = res.calculated_emi;
    loan.updated_at = nowIso();
  }

  function findOrCreateCp(v, name, partyType = 'BANK') {
    const existing = v.counterparties.find((c) => c.name.toLowerCase() === name.trim().toLowerCase());
    if (existing) return existing;
    const cp = {
      id: v.nextIds.cp++,
      name: name.trim(),
      party_type: partyType,
      kyc_id: '', phone: '', email: '', address: '', bank_account: '',
      ifsc_swift_iban: '', credit_rating: '', risk_tier: 'LOW', notes: '',
      created_at: nowIso(), updated_at: nowIso(),
    };
    v.counterparties.push(cp);
    return cp;
  }

  function createLoanInVault(v, payload) {
    const dir = (payload.direction || 'BORROWED').toUpperCase();
    const title = (payload.title || '').trim();
    if (!title) throw new Error('Loan title is required.');
    const curr = (payload.currency || 'INR').toUpperCase();
    const sanc = Number(payload.sanctioned_amount || 0);
    const disb = Number(payload.disbursed_amount || sanc || 0);
    if (disb <= 0) throw new Error('Loan amount must be greater than zero.');
    const freq = (payload.repayment_frequency || 'MONTHLY').toUpperCase();
    const itype = (payload.interest_type || 'REDUCING_BALANCE').toUpperCase();
    const startD = (payload.start_date || todayIso()).slice(0, 10);
    const dcc = (payload.day_count_convention || '30_360').toUpperCase();
    const fees = Number(payload.processing_fee || 0) + Number(payload.other_charges || 0);

    const res = generateSchedule({
      principal: disb,
      annual_rate_pct: Number(payload.interest_rate_annual || 0),
      tenure_months: Number(payload.tenure_months || 12),
      start_date_str: startD,
      first_emi_date_str: payload.first_emi_date || null,
      frequency: freq,
      interest_type: itype,
      emi_override: payload.emi_amount || null,
      moratorium_months: payload.moratorium_months || 0,
      emi_day: payload.emi_day || null,
      currency: curr,
      upfront_fees: fees,
      day_count_convention: dcc,
    });

    let cpId = payload.counterparty_id ? Number(payload.counterparty_id) : null;
    if (!cpId && payload.counterparty_name) {
      cpId = findOrCreateCp(v, payload.counterparty_name, dir === 'BORROWED' ? 'BANK' : 'INDIVIDUAL').id;
    }

    const prefix = dir === 'BORROWED' ? 'BRW' : 'LNT';
    const code = payload.loan_code || `${prefix}-${new Date().getFullYear()}-${String(v.nextIds.loan).padStart(4, '0')}`;
    const loan = {
      id: v.nextIds.loan++,
      loan_code: code,
      direction: dir,
      category: payload.category || 'Personal',
      title,
      counterparty_id: cpId,
      co_applicant_name: payload.co_applicant_name || '',
      currency: curr,
      sanctioned_amount: sanc || disb,
      disbursed_amount: disb,
      processing_fee: Number(payload.processing_fee || 0),
      other_charges: Number(payload.other_charges || 0),
      interest_type: itype,
      interest_rate_annual: Number(payload.interest_rate_annual || 0),
      rate_type: (payload.rate_type || 'FIXED').toUpperCase(),
      benchmark_name: payload.benchmark_name || '',
      benchmark_spread: Number(payload.benchmark_spread || 0),
      effective_apr: res.effective_apr,
      tenure_months: Number(payload.tenure_months || 12),
      repayment_frequency: freq,
      start_date: startD,
      first_emi_date: res.schedule.length ? res.schedule[0].due_date : startD,
      maturity_date: res.maturity_date,
      emi_day: Number(payload.emi_day || startD.slice(8, 10)),
      emi_amount: res.calculated_emi,
      moratorium_months: Number(payload.moratorium_months || 0),
      grace_period_days: Number(payload.grace_period_days || 3),
      late_fee_pct: Number(payload.late_fee_pct || 2),
      prepayment_penalty_pct: Number(payload.prepayment_penalty_pct || 0),
      account_number: payload.account_number || '',
      ifsc_swift_iban: payload.ifsc_swift_iban || '',
      autopay_mandate: (payload.autopay_mandate || 'MANUAL').toUpperCase(),
      autopay_bank: payload.autopay_bank || '',
      collateral_type: (payload.collateral_type || 'UNSECURED').toUpperCase(),
      collateral_value: Number(payload.collateral_value || 0),
      collateral_notes: payload.collateral_notes || '',
      tax_deductible: !!payload.tax_deductible,
      day_count_convention: dcc,
      restructure_notes: '',
      status: (payload.status || 'ACTIVE').toUpperCase(),
      tags: payload.tags || '',
      notes: payload.notes || '',
      created_at: nowIso(),
      updated_at: nowIso(),
    };
    v.loans.unshift(loan);
    const markPaid = Math.min(Number(payload.already_paid_installments || 0), res.schedule.length);
    insertScheduleRows(v, loan.id, res.schedule, markPaid);

    if (markPaid > 0) {
      const paidRows = v.schedule_installments.filter((s) => s.loan_id === loan.id && s.status === 'PAID');
      const totP = round2(paidRows.reduce((a, r) => a + r.principal_component, 0), curr);
      const totI = round2(paidRows.reduce((a, r) => a + r.interest_component, 0), curr);
      v.payments.push({
        id: v.nextIds.pay++, loan_id: loan.id, installment_id: null,
        payment_date: paidRows[paidRows.length - 1].due_date,
        amount: round2(totP + totI, curr), principal_paid: totP, interest_paid: totI,
        penalty_paid: 0, fee_paid: 0, payment_type: 'EMI', payment_mode: 'HISTORICAL_SYNC',
        reference_no: 'OPENING-SYNC', receipt_no: `SYNC-${code}`,
        notes: `Opening historical sync for ${markPaid} prior installments`, created_at: nowIso(),
      });
      if (markPaid === res.schedule.length) loan.status = 'CLOSED';
    }
    addAudit(v, 'LOAN', loan.id, 'CREATE', `Created ${dir} loan ${code} (${title}) for ${curr} ${disb}`);
    return enrichLoan(v, loan);
  }

  // ------------------------------------------------------------------
  // Session Resolver & REST Router Mirror
  // ------------------------------------------------------------------
  function getAuthContext(token) {
    const m = loadMaster();
    const sess = token ? m.sessions[token] : null;
    if (!sess) return null;
    const user = m.users.find((u) => u.id === sess.user_id);
    if (!user) return null;
    return { master: m, sess, user, vault: loadVault(user) };
  }

  async function request(url, opts = {}) {
    const [path, qsRaw] = url.split('?');
    const qs = Object.fromEntries(new URLSearchParams(qsRaw || ''));
    const method = (opts.method || 'GET').toUpperCase();
    const body = typeof opts.body === 'string' ? JSON.parse(opts.body) : (opts.body || {});
    const token = (opts.headers && opts.headers['X-Vault-Token']) || sessionStorage.getItem('lv_token') || '';
    const m = loadMaster();

    if (path === '/api/health') return { status: 'ok', mode: 'browser' };

    if (path === '/api/auth/status') {
      const ctx = getAuthContext(token);
      if (!ctx) {
        return { authenticated: false, user: null, pin_enabled: false, pin_locked: false, google_client_id: m.google_client_id };
      }
      return {
        authenticated: true, user: ctx.user, pin_enabled: !!ctx.vault.settings.pin_hash,
        pin_locked: !!ctx.vault.settings.pin_hash && !ctx.sess.pin_unlocked,
        owner_name: ctx.vault.settings.owner_name, google_client_id: m.google_client_id,
      };
    }

    if (path === '/api/auth/register' && method === 'POST') {
      const email = (body.email || '').trim().toLowerCase();
      if (!email.includes('@')) throw new Error('Please enter a valid email.');
      if (!body.password || body.password.length < 4) throw new Error('Password must be at least 4 characters.');
      if (m.users.some((u) => u.email === email)) throw new Error('Account already exists. Please sign in.');
      const cloudExisting = await pullFromCloud(email);
      if (cloudExisting && cloudExisting.user && cloudExisting.user.email) {
        throw new Error('This account already exists in Cloud Sync. Please click Sign In.');
      }
      const slug = email.split('@')[0].replace(/[^a-z0-9]/g, '_') + '_' + Math.random().toString(16).slice(2, 8);
      const user = {
        id: m.users.length + 1, email, full_name: (body.full_name || email.split('@')[0]).trim(),
        business_name: (body.business_name || `${body.full_name || email.split('@')[0]} Loan Vault`).trim(),
        auth_provider: 'LOCAL', avatar_url: '', password_hash: simpleHash(body.password),
        user_slug: slug, plan: 'FREE_BUSINESS', created_at: nowIso(), last_login_at: nowIso(),
      };
      m.users.push(user);
      const tok = 'brw_' + Math.random().toString(36).slice(2) + Date.now().toString(36);
      m.sessions[tok] = { user_id: user.id, pin_unlocked: false };
      saveMaster(m);
      const vNew = loadVault(user);
      await pushToCloudNow(user, vNew);
      const pub = { ...user }; delete pub.password_hash;
      return { token: tok, user: pub };
    }

    if (path === '/api/auth/login' && method === 'POST') {
      const email = (body.email || '').trim().toLowerCase();
      let user = m.users.find((u) => u.email === email);
      const cloudData = await pullFromCloud(email);
      if (!user && cloudData && cloudData.user && cloudData.user.email) {
        if (cloudData.user.password_hash !== simpleHash(body.password || '')) {
          throw new Error('Invalid email or password.');
        }
        user = {
          id: m.users.length + 1,
          email,
          full_name: cloudData.user.full_name || email.split('@')[0],
          business_name: cloudData.user.business_name || `${email.split('@')[0]} Loan Vault`,
          auth_provider: cloudData.user.auth_provider || 'LOCAL',
          avatar_url: cloudData.user.avatar_url || '',
          password_hash: cloudData.user.password_hash,
          user_slug: cloudData.user.user_slug || (email.split('@')[0].replace(/[^a-z0-9]/g, '_') + '_cloud'),
          plan: 'FREE_BUSINESS',
          created_at: nowIso(),
          last_login_at: nowIso(),
        };
        m.users.push(user);
      } else {
        if (!user || user.password_hash !== simpleHash(body.password || '')) throw new Error('Invalid email or password.');
        user.last_login_at = nowIso();
      }
      const tok = 'brw_' + Math.random().toString(36).slice(2) + Date.now().toString(36);
      m.sessions[tok] = { user_id: user.id, pin_unlocked: false };
      saveMaster(m);
      const localV = loadVault(user);
      if (cloudData && cloudData.vault && cloudData.vault.tables && (!localV.loans.length || (cloudData.vault.tables.loans || []).length >= localV.loans.length)) {
        applySnapshot(localV, cloudData.vault);
        saveVault(user, localV, true);
      }
      const pub = { ...user }; delete pub.password_hash;
      return { token: tok, user: pub };
    }

    if (path === '/api/auth/google' && method === 'POST') {
      const claims = decodeJwtPayload(body.credential);
      const email = String(claims.email || '').trim().toLowerCase();
      if (!email) throw new Error('Google email missing.');
      const cloudData = await pullFromCloud(email);
      let user = m.users.find((u) => u.email === email);
      if (!user) {
        const slug = (cloudData?.user?.user_slug) || (email.split('@')[0].replace(/[^a-z0-9]/g, '_') + '_' + Math.random().toString(16).slice(2, 8));
        user = {
          id: m.users.length + 1, email, full_name: claims.name || email.split('@')[0],
          business_name: cloudData?.user?.business_name || `${claims.name || email.split('@')[0]} Business Vault`,
          auth_provider: 'GOOGLE', avatar_url: claims.picture || '', password_hash: '',
          user_slug: slug, plan: 'FREE_BUSINESS', created_at: nowIso(), last_login_at: nowIso(),
        };
        m.users.push(user);
      } else {
        user.full_name = claims.name || user.full_name;
        user.avatar_url = claims.picture || user.avatar_url;
        user.last_login_at = nowIso();
      }
      const tok = 'brw_' + Math.random().toString(36).slice(2) + Date.now().toString(36);
      m.sessions[tok] = { user_id: user.id, pin_unlocked: false };
      saveMaster(m);
      const localV = loadVault(user);
      if (cloudData && cloudData.vault && cloudData.vault.tables && (!localV.loans.length || (cloudData.vault.tables.loans || []).length >= localV.loans.length)) {
        applySnapshot(localV, cloudData.vault);
        saveVault(user, localV, true);
      }
      const pub = { ...user }; delete pub.password_hash;
      return { token: tok, user: pub };
    }

    if (path === '/api/auth/logout') {
      if (token && m.sessions[token]) { delete m.sessions[token]; saveMaster(m); }
      return { logged_out: true };
    }

    const ctx = getAuthContext(token);
    if (!ctx) throw Object.assign(new Error('Please sign in first.'), { status: 401 });
    const { user, vault: v, sess } = ctx;

    if (path === '/api/auth/unlock') {
      if (v.settings.pin_hash && simpleHash(body.pin || '') !== v.settings.pin_hash) throw new Error('Invalid Vault PIN.');
      sess.pin_unlocked = true;
      saveMaster(m);
      return { unlocked: true };
    }
    if (path === '/api/auth/lock') {
      sess.pin_unlocked = false; saveMaster(m); return { locked: true };
    }
    if (v.settings.pin_hash && !sess.pin_unlocked) {
      throw Object.assign(new Error('Secondary Vault PIN is locked.'), { status: 401, pin_locked: true });
    }

    if (path === '/api/auth/pin') {
      if (v.settings.pin_hash && simpleHash(body.current_pin || '') !== v.settings.pin_hash) throw new Error('Current PIN incorrect.');
      v.settings.pin_hash = body.new_pin ? simpleHash(body.new_pin) : '';
      sess.pin_unlocked = true;
      saveVault(user, v); saveMaster(m);
      return { pin_enabled: !!v.settings.pin_hash };
    }

    if (path === '/api/network-info') {
      return { local_url: window.location.origin, lan_url: window.location.href.split('#')[0] };
    }

    if (path === '/api/settings') {
      if (method === 'PUT') {
        if (body.google_client_id) { m.google_client_id = body.google_client_id.trim(); saveMaster(m); }
        if (body.cloud_sync_url !== undefined) { localStorage.setItem(CLOUD_URL_KEY, String(body.cloud_sync_url || '').trim()); }
        ['owner_name', 'base_currency', 'theme', 'alert_lead_days', 'fx_rates', 'privacy_mask', 'cloud_sync_url'].forEach((k) => {
          if (body[k] !== undefined) v.settings[k] = body[k];
        });
        saveVault(user, v);
      }
      return { ...v.settings, cloud_sync_url: getCloudUrl() || v.settings.cloud_sync_url || '', pin_enabled: !!v.settings.pin_hash, google_client_id: m.google_client_id, user };
    }

    if (path === '/api/export/json') {
      return buildSnapshot(v);
    }

    if (path === '/api/counterparties') {
      if (method === 'POST') {
        const cp = { id: v.nextIds.cp++, ...body, created_at: nowIso(), updated_at: nowIso() };
        v.counterparties.push(cp);
        addAudit(v, 'COUNTERPARTY', cp.id, 'CREATE', `Added counterparty ${cp.name}`);
        saveVault(user, v);
        return cp;
      }
      const enriched = v.loans.map((l) => enrichLoan(v, l));
      return v.counterparties.map((c) => {
        const myLoans = enriched.filter((l) => l.counterparty_id === c.id);
        return {
          ...c,
          total_loans: myLoans.length,
          active_loans: myLoans.filter((l) => ['ACTIVE', 'OVERDUE'].includes(l.effective_status)).length,
          borrowed_outstanding_base: round2(myLoans.filter((l) => l.direction === 'BORROWED').reduce((a, l) => a + l.base_currency_outstanding, 0)),
          lent_outstanding_base: round2(myLoans.filter((l) => l.direction === 'LENT').reduce((a, l) => a + l.base_currency_outstanding, 0)),
        };
      });
    }

    if (path.startsWith('/api/counterparties/')) {
      const id = Number(path.split('/')[3]);
      if (method === 'PUT') {
        const cp = v.counterparties.find((c) => c.id === id);
        if (!cp) throw new Error('Counterparty not found.');
        Object.assign(cp, body, { updated_at: nowIso() });
        saveVault(user, v);
        return cp;
      }
      if (method === 'DELETE') {
        v.counterparties = v.counterparties.filter((c) => c.id !== id);
        saveVault(user, v);
        return { deleted: true };
      }
    }

    if (path === '/api/loans/preview-schedule') {
      return generateSchedule({
        principal: Number(body.disbursed_amount || body.sanctioned_amount || 0),
        annual_rate_pct: Number(body.interest_rate_annual || 0),
        tenure_months: Number(body.tenure_months || 12),
        start_date_str: body.start_date || todayIso(),
        first_emi_date_str: body.first_emi_date || null,
        frequency: body.repayment_frequency || 'MONTHLY',
        interest_type: body.interest_type || 'REDUCING_BALANCE',
        emi_override: body.emi_amount || null,
        moratorium_months: body.moratorium_months || 0,
        emi_day: body.emi_day || null,
        currency: body.currency || 'INR',
        upfront_fees: Number(body.processing_fee || 0) + Number(body.other_charges || 0),
        day_count_convention: body.day_count_convention || '30_360',
      });
    }

    if (path === '/api/loans') {
      if (method === 'POST') {
        const created = createLoanInVault(v, body);
        saveVault(user, v);
        return created;
      }
      return v.loans.map((l) => enrichLoan(v, l));
    }

    if (path.startsWith('/api/loans/')) {
      const parts = path.split('/');
      const loanId = Number(parts[3]);
      const loan = v.loans.find((l) => l.id === loanId);
      if (!loan) throw new Error('Loan not found.');

      if (parts.length === 4 && method === 'GET') {
        const el = enrichLoan(v, loan);
        el.schedule = v.schedule_installments.filter((s) => s.loan_id === loanId).sort((a, b) => a.installment_no - b.installment_no);
        el.payments = v.payments.filter((p) => p.loan_id === loanId).sort((a, b) => b.payment_date.localeCompare(a.payment_date) || b.id - a.id);
        el.rate_revisions = v.rate_revisions.filter((r) => r.loan_id === loanId);
        el.documents = v.documents.filter((d) => d.loan_id === loanId);
        el.reminders = v.reminders.filter((r) => r.loan_id === loanId);
        el.audit_logs = v.audit_log.filter((a) => a.entity_type === 'LOAN' && a.entity_id === loanId);
        return el;
      }

      if (parts.length === 4 && method === 'PUT') {
        Object.assign(loan, body, { updated_at: nowIso() });
        addAudit(v, 'LOAN', loanId, 'UPDATE', `Updated loan ${loan.loan_code}`);
        saveVault(user, v);
        return enrichLoan(v, loan);
      }

      if (parts.length === 4 && method === 'DELETE') {
        v.loans = v.loans.filter((l) => l.id !== loanId);
        v.schedule_installments = v.schedule_installments.filter((s) => s.loan_id !== loanId);
        v.payments = v.payments.filter((p) => p.loan_id !== loanId);
        v.documents = v.documents.filter((d) => d.loan_id !== loanId);
        addAudit(v, 'LOAN', loanId, 'DELETE', `Deleted loan ${loan.loan_code}`);
        saveVault(user, v);
        return { deleted: true };
      }

      if (parts[4] === 'payments' && method === 'POST') {
        const el = enrichLoan(v, loan);
        const curr = loan.currency;
        const amt = round2(body.amount, curr);
        const pType = (body.payment_type || 'EMI').toUpperCase();
        const pDate = (body.payment_date || todayIso()).slice(0, 10);
        const rcp = `RCP-${loan.loan_code}-${Math.random().toString(16).slice(2, 7).toUpperCase()}`;
        let pPaid = 0; let iPaid = 0;

        if (pType === 'PART_PREPAYMENT' || pType === 'FORECLOSURE') {
          pPaid = Math.min(el.outstanding_principal, pType === 'FORECLOSURE' ? el.outstanding_principal : amt);
          iPaid = Math.max(0, round2(amt - pPaid, curr));
          const pay = {
            id: v.nextIds.pay++, loan_id: loanId, installment_id: null, payment_date: pDate,
            amount: amt, principal_paid: pPaid, interest_paid: iPaid, penalty_paid: 0, fee_paid: 0,
            payment_type: pType, payment_mode: body.payment_mode || 'NEFT_RTGS',
            reference_no: body.reference_no || '', receipt_no: rcp, notes: body.notes || '', created_at: nowIso(),
          };
          v.payments.push(pay);
          const remOut = Math.max(0, round2(el.outstanding_principal - pPaid, curr));
          recalcUnpaidSchedule(v, loan, remOut, body.recalc_mode || 'REDUCE_TENURE');
          if (remOut <= 0.01) loan.status = pType === 'FORECLOSURE' ? 'FORECLOSED' : 'CLOSED';
        } else {
          let rem = amt;
          const unpaid = v.schedule_installments
            .filter((s) => s.loan_id === loanId && !['PAID', 'WAIVED', 'PREPAID'].includes(s.status))
            .sort((a, b) => a.installment_no - b.installment_no);
          for (const inst of unpaid) {
            if (rem <= 0.009) break;
            const needed = Math.max(0, round2(inst.installment_amount - inst.paid_amount, curr));
            if (needed <= 0.009) continue;
            const take = Math.min(rem, needed);
            const remInt = Math.max(0, round2(inst.interest_component - Math.min(inst.paid_amount, inst.interest_component), curr));
            const iTake = Math.min(take, remInt);
            const pTake = round2(take - iTake, curr);
            iPaid = round2(iPaid + iTake, curr);
            pPaid = round2(pPaid + pTake, curr);
            inst.paid_amount = round2(inst.paid_amount + take, curr);
            inst.paid_date = pDate;
            inst.status = inst.paid_amount + 0.01 >= inst.installment_amount ? 'PAID' : 'PARTIAL';
            rem = round2(rem - take, curr);
          }
          if (rem > 0.009) pPaid = round2(pPaid + Math.min(Math.max(0, el.outstanding_principal - pPaid), rem), curr);
          v.payments.push({
            id: v.nextIds.pay++, loan_id: loanId, installment_id: unpaid[0]?.id || null, payment_date: pDate,
            amount: amt, principal_paid: pPaid, interest_paid: iPaid, penalty_paid: 0, fee_paid: 0,
            payment_type: pType, payment_mode: body.payment_mode || 'UPI',
            reference_no: body.reference_no || '', receipt_no: rcp, notes: body.notes || '', created_at: nowIso(),
          });
          if (el.outstanding_principal - pPaid <= 0.01) loan.status = 'CLOSED';
        }
        addAudit(v, 'LOAN', loanId, 'PAYMENT', `Recorded ${pType} ${curr} ${amt} (${rcp})`);
        saveVault(user, v);
        return { receipt_no: rcp, loan: enrichLoan(v, loan) };
      }

      if (parts[4] === 'rate-revision' && method === 'POST') {
        const oldR = loan.interest_rate_annual;
        loan.interest_rate_annual = Number(body.new_rate);
        v.rate_revisions.unshift({
          id: v.nextIds.rate++, loan_id: loanId, effective_date: body.effective_date || todayIso(),
          old_rate: oldR, new_rate: loan.interest_rate_annual, recalc_mode: body.recalc_mode || 'REDUCE_EMI',
          reason: body.reason || '', created_at: nowIso(),
        });
        recalcUnpaidSchedule(v, loan, enrichLoan(v, loan).outstanding_principal, body.recalc_mode || 'REDUCE_EMI', loan.interest_rate_annual);
        addAudit(v, 'LOAN', loanId, 'RATE_REVISION', `Rate ${oldR}% -> ${loan.interest_rate_annual}%`);
        saveVault(user, v);
        return enrichLoan(v, loan);
      }

      if (parts[4] === 'restructure' && method === 'POST') {
        const el = enrichLoan(v, loan);
        const waiver = Math.max(0, Number(body.waiver_amount || 0));
        if (waiver > 0) {
          const w = Math.min(el.outstanding_principal, waiver);
          v.payments.push({
            id: v.nextIds.pay++, loan_id: loanId, installment_id: null, payment_date: todayIso(),
            amount: w, principal_paid: w, interest_paid: 0, penalty_paid: 0, fee_paid: 0,
            payment_type: 'WAIVER', payment_mode: 'RESTRUCTURE', reference_no: 'WAIVER',
            receipt_no: `WVR-${loan.loan_code}`, notes: body.reason || 'Waiver', created_at: nowIso(),
          });
        }
        loan.interest_rate_annual = Number(body.new_rate ?? loan.interest_rate_annual);
        loan.status = (body.new_status || 'RESTRUCTURED').toUpperCase();
        loan.restructure_notes = body.reason || '';
        const newOut = Math.max(0, round2(el.outstanding_principal - waiver, loan.currency));
        const unpaid = v.schedule_installments.filter((s) => s.loan_id === loanId && !['PAID', 'WAIVED', 'PREPAID'].includes(s.status));
        const ext = Number(body.extend_periods || 0);
        if (loan.status === 'WRITTEN_OFF' || newOut <= 0.01) {
          unpaid.forEach((s) => { s.status = 'WAIVED'; });
        } else {
          const res = generateSchedule({
            principal: newOut, annual_rate_pct: loan.interest_rate_annual,
            tenure_months: Math.max(1, unpaid.length + ext),
            start_date_str: unpaid[0]?.due_date || todayIso(), first_emi_date_str: unpaid[0]?.due_date || todayIso(),
            frequency: loan.repayment_frequency, interest_type: loan.interest_type,
            currency: loan.currency, start_installment_no: unpaid[0]?.installment_no || 1,
          });
          v.schedule_installments = v.schedule_installments.filter((s) => !(s.loan_id === loanId && !['PAID', 'WAIVED', 'PREPAID'].includes(s.status)));
          insertScheduleRows(v, loanId, res.schedule, 0);
          loan.emi_amount = res.calculated_emi;
          loan.maturity_date = res.maturity_date;
        }
        addAudit(v, 'LOAN', loanId, 'RESTRUCTURE', `Restructured ${loan.loan_code}`);
        saveVault(user, v);
        return enrichLoan(v, loan);
      }

      if (parts[4] === 'simulate-prepay' && method === 'POST') {
        const el = enrichLoan(v, loan);
        const r = periodicRate(loan.interest_rate_annual, loan.repayment_frequency, loan.interest_type, loan.day_count_convention);
        const runPath = (startB, pmt) => {
          let b = startB; let totI = 0; let steps = 0; const curve = [b];
          while (b > 0 && steps < 600) {
            const i = round2(b * r, loan.currency);
            let p = b + i <= pmt ? b : round2(pmt - i, loan.currency);
            if (p <= 0) p = b;
            b = Math.max(0, round2(b - p, loan.currency));
            totI = round2(totI + i, loan.currency);
            steps++; curve.push(b);
          }
          return { curve, totI, steps };
        };
        const base = runPath(el.outstanding_principal, loan.emi_amount || 1);
        const lump = Math.min(el.outstanding_principal, Number(body.lump_sum_prepay || 0));
        const pen = round2(lump * (Number(body.prepay_penalty_pct || 0) / 100), loan.currency);
        const simStart = Math.max(0, round2(el.outstanding_principal - lump, loan.currency));
        const sim = simStart <= 0 ? { curve: [el.outstanding_principal, 0], totI: 0, steps: 0 } : runPath(simStart, (loan.emi_amount || 1) + Number(body.extra_per_period || 0));
        sim.curve[0] = el.outstanding_principal;
        const maxLen = Math.max(base.curve.length, sim.curve.length);
        const stride = Math.max(1, Math.floor(maxLen / 30));
        const comparison_curve = [];
        for (let i = 0; i < maxLen; i += stride) {
          comparison_curve.push({ period: i, baseline_balance: base.curve[i] || 0, simulated_balance: sim.curve[i] || 0 });
        }
        return {
          baseline_interest: base.totI, simulated_interest: sim.totI, prepayment_penalty: pen,
          net_savings: round2(Math.max(0, base.totI - sim.totI) - pen, loan.currency),
          periods_saved: Math.max(0, base.steps - sim.steps), baseline_periods: base.steps, simulated_periods: sim.steps,
          baseline_payoff_date: advanceDueDate(todayIso(), Math.max(0, base.steps - 1), loan.repayment_frequency, loan.emi_day),
          simulated_payoff_date: sim.steps === 0 ? todayIso() : advanceDueDate(todayIso(), Math.max(0, sim.steps - 1), loan.repayment_frequency, loan.emi_day),
          comparison_curve,
        };
      }

      if (parts[4] === 'documents' && method === 'POST') {
        const doc = {
          id: v.nextIds.doc++, loan_id: loanId, title: body.title || body.filename || 'Doc',
          doc_type: (body.doc_type || 'AGREEMENT').toUpperCase(), original_filename: body.filename || 'file',
          mime_type: body.mime_type || 'application/octet-stream',
          file_size: Math.round((String(body.content_base64 || '').length * 3) / 4),
          sha256: simpleHash(String(body.content_base64 || '').slice(0, 200)),
          data_url: body.content_base64 || '', uploaded_at: nowIso(),
        };
        v.documents.unshift(doc);
        addAudit(v, 'LOAN', loanId, 'UPLOAD_DOCUMENT', `Stored ${doc.title}`);
        saveVault(user, v);
        return doc;
      }
    }

    if (path.startsWith('/api/payments/') && method === 'DELETE') {
      const pid = Number(path.split('/')[3]);
      const p = v.payments.find((x) => x.id === pid);
      if (!p) throw new Error('Payment not found.');
      v.payments = v.payments.filter((x) => x.id !== pid);
      const loan = v.loans.find((l) => l.id === p.loan_id);
      if (loan) {
        const res = generateSchedule({
          principal: loan.disbursed_amount, annual_rate_pct: loan.interest_rate_annual,
          tenure_months: loan.tenure_months, start_date_str: loan.start_date,
          first_emi_date_str: loan.first_emi_date, frequency: loan.repayment_frequency,
          interest_type: loan.interest_type, emi_day: loan.emi_day, currency: loan.currency,
          day_count_convention: loan.day_count_convention || '30_360',
        });
        v.schedule_installments = v.schedule_installments.filter((s) => s.loan_id !== loan.id);
        insertScheduleRows(v, loan.id, res.schedule, 0);
        const remPays = v.payments.filter((x) => x.loan_id === loan.id && x.payment_type === 'EMI');
        let remAmt = remPays.reduce((a, x) => a + x.principal_paid + x.interest_paid, 0);
        for (const sr of v.schedule_installments.filter((s) => s.loan_id === loan.id)) {
          if (remAmt <= 0.009) break;
          const take = Math.min(remAmt, sr.installment_amount);
          sr.paid_amount = round2(take, loan.currency);
          sr.status = take + 0.01 >= sr.installment_amount ? 'PAID' : 'PARTIAL';
          remAmt = round2(remAmt - take, loan.currency);
        }
        loan.status = 'ACTIVE';
      }
      saveVault(user, v);
      return enrichLoan(v, loan);
    }

    if (path.startsWith('/api/documents/') && method === 'DELETE') {
      const did = Number(path.split('/')[3]);
      v.documents = v.documents.filter((d) => d.id !== did);
      saveVault(user, v);
      return { deleted: true };
    }

    if (path === '/api/reminders' && method === 'POST') {
      const rem = { id: v.nextIds.rem++, ...body, is_done: 0, created_at: nowIso() };
      v.reminders.push(rem);
      saveVault(user, v);
      return rem;
    }
    if (path.startsWith('/api/reminders/')) {
      const rid = Number(path.split('/')[3]);
      if (method === 'PUT') {
        const r = v.reminders.find((x) => x.id === rid);
        if (r) r.is_done = body.is_done ? 1 : 0;
        saveVault(user, v);
        return r;
      }
      if (method === 'DELETE') {
        v.reminders = v.reminders.filter((x) => x.id !== rid);
        saveVault(user, v);
        return { deleted: true };
      }
    }

    if (path === '/api/dashboard') {
      const bc = v.settings.base_currency || 'INR';
      const fx = v.settings.fx_rates || DEFAULT_FX;
      const baseFx = Number(fx[bc] || 1) || 1;
      const toBase = (amt, c) => round2((Number(amt || 0) * (Number(fx[c] || 1) || 1)) / baseFx);
      const loans = v.loans.map((l) => enrichLoan(v, l));
      const active = loans.filter((l) => ['ACTIVE', 'OVERDUE'].includes(l.effective_status));
      const brw = active.filter((l) => l.direction === 'BORROWED');
      const lnt = active.filter((l) => l.direction === 'LENT');
      const totBrw = round2(brw.reduce((a, l) => a + l.base_currency_outstanding, 0));
      const totLnt = round2(lnt.reduce((a, l) => a + l.base_currency_outstanding, 0));
      const outEmi = round2(brw.reduce((a, l) => a + l.base_currency_emi, 0));
      const inEmi = round2(lnt.reduce((a, l) => a + l.base_currency_emi, 0));
      const wair = (arr) => {
        const tot = arr.reduce((a, x) => a + x.base_currency_outstanding, 0);
        return tot <= 0 ? 0 : round2(arr.reduce((a, x) => a + x.base_currency_outstanding * x.interest_rate_annual, 0) / tot);
      };

      const today = new Date();
      const cashflow = [];
      const monthIdx = {};
      for (let i = 0; i < 12; i++) {
        const d = new Date(today.getFullYear(), today.getMonth() + i, 1);
        const key = `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, '0')}`;
        const label = d.toLocaleString('en-US', { month: 'short', year: '2-digit' });
        const item = { month: key, label, outbound: 0, inbound: 0 };
        cashflow.push(item); monthIdx[key] = item;
      }

      const action_queue = [];
      const aging = { '0_30': 0, '31_60': 0, '61_90': 0, '90_plus': 0 };
      const tStr = todayIso();
      for (const s of v.schedule_installments) {
        if (['PAID', 'WAIVED', 'PREPAID'].includes(s.status)) continue;
        const ln = loans.find((l) => l.id === s.loan_id);
        if (!ln || ['CLOSED', 'FORECLOSED', 'WRITTEN_OFF'].includes(ln.status)) continue;
        const rem = Math.max(0, round2(s.installment_amount - s.paid_amount, ln.currency));
        const remB = toBase(rem, ln.currency);
        const ym = s.due_date.slice(0, 7);
        if (monthIdx[ym]) {
          if (ln.direction === 'BORROWED') monthIdx[ym].outbound = round2(monthIdx[ym].outbound + remB);
          else monthIdx[ym].inbound = round2(monthIdx[ym].inbound + remB);
        }
        const daysUntil = Math.floor((new Date(s.due_date) - new Date(tStr)) / 86400000);
        if (daysUntil <= (v.settings.alert_lead_days || 7) && action_queue.length < 20) {
          action_queue.push({ ...s, loan_code: ln.loan_code, title: ln.title, direction: ln.direction, currency: ln.currency, counterparty_name: ln.counterparty_name, remaining_amount: rem, days_until: daysUntil, urgency: daysUntil < 0 ? 'OVERDUE' : daysUntil === 0 ? 'TODAY' : 'UPCOMING' });
        }
        if (s.due_date < tStr) {
          const ov = -daysUntil;
          if (ov <= 30) aging['0_30'] += remB;
          else if (ov <= 60) aging['31_60'] += remB;
          else if (ov <= 90) aging['61_90'] += remB;
          else aging['90_plus'] += remB;
        }
      }

      const catMap = {}; const currMap = {};
      active.forEach((x) => {
        catMap[x.category] = (catMap[x.category] || 0) + x.base_currency_outstanding;
        const cb = (currMap[x.currency] = currMap[x.currency] || { currency: x.currency, native_outstanding: 0, base_outstanding: 0, count: 0 });
        cb.native_outstanding += x.outstanding_principal;
        cb.base_outstanding += x.base_currency_outstanding;
        cb.count++;
      });

      return {
        base_currency: bc,
        summary: {
          total_loans: loans.length, active_loans: active.length,
          borrowed_active_count: brw.length, lent_active_count: lnt.length,
          total_borrowed_outstanding: totBrw, total_lent_outstanding: totLnt, net_position: round2(totLnt - totBrw),
          monthly_outbound_emi: outEmi, monthly_inbound_emi: inEmi, net_monthly_cashflow: round2(inEmi - outEmi),
          weighted_avg_borrowed_rate: wair(brw), weighted_avg_lent_rate: wair(lnt),
          total_interest_paid_base: round2(loans.reduce((a, l) => a + toBase(l.total_interest_paid, l.currency), 0)),
          overdue_loans_count: active.filter((l) => l.overdue_count > 0).length,
        },
        categories: Object.entries(catMap).map(([category, total]) => ({ category, total: round2(total) })),
        currencies: Object.values(currMap),
        cashflow_12m: cashflow,
        aging_overdue: aging,
        action_queue: action_queue.sort((a, b) => a.due_date.localeCompare(b.due_date)),
        recent_payments: [...v.payments].sort((a, b) => b.id - a.id).slice(0, 8).map((p) => {
          const ln = v.loans.find((l) => l.id === p.loan_id) || {};
          return { ...p, loan_code: ln.loan_code || '', currency: ln.currency || bc };
        }),
        open_reminders: v.reminders.filter((r) => !r.is_done).map((r) => {
          const ln = v.loans.find((l) => l.id === r.loan_id);
          return { ...r, loan_code: ln?.loan_code || '' };
        }),
      };
    }

    if (path === '/api/calendar') {
      const ym = qs.month || todayIso().slice(0, 7);
      const loans = v.loans.map((l) => enrichLoan(v, l));
      const events = v.schedule_installments
        .filter((s) => s.due_date.startsWith(ym))
        .map((s) => {
          const ln = loans.find((l) => l.id === s.loan_id) || {};
          return { ...s, loan_code: ln.loan_code, title: ln.title, direction: ln.direction, currency: ln.currency, counterparty_name: ln.counterparty_name };
        })
        .sort((a, b) => a.due_date.localeCompare(b.due_date));
      return { month: ym, events };
    }

    if (path === '/api/search') {
      const q = (qs.q || '').toLowerCase();
      const loans = v.loans.map((l) => enrichLoan(v, l)).filter((l) => `${l.title} ${l.loan_code} ${l.counterparty_name} ${l.account_number}`.toLowerCase().includes(q));
      const payments = v.payments.filter((p) => `${p.receipt_no} ${p.reference_no}`.toLowerCase().includes(q)).map((p) => ({ ...p, loan_code: (v.loans.find((l) => l.id === p.loan_id) || {}).loan_code, currency: (v.loans.find((l) => l.id === p.loan_id) || {}).currency }));
      const documents = v.documents.filter((d) => `${d.title} ${d.original_filename}`.toLowerCase().includes(q)).map((d) => ({ ...d, loan_code: (v.loans.find((l) => l.id === d.loan_id) || {}).loan_code }));
      return { loans: loans.slice(0, 10), payments: payments.slice(0, 10), documents: documents.slice(0, 10) };
    }

    if (path === '/api/analytics/payoff-planner') {
      const bc = v.settings.base_currency || 'INR';
      const extra = Number(qs.extra_budget || 0);
      const activeBrw = v.loans.map((l) => enrichLoan(v, l)).filter((l) => l.direction === 'BORROWED' && ['ACTIVE', 'OVERDUE'].includes(l.effective_status) && l.outstanding_principal > 0);
      if (!activeBrw.length) return { loan_count: 0, baseline: { months: 0, total_interest: 0, payoff_order: [] }, avalanche: { months: 0, total_interest: 0, interest_saved: 0, months_saved: 0, payoff_order: [] }, snowball: { months: 0, total_interest: 0, interest_saved: 0, months_saved: 0, payoff_order: [] } };
      const simStrat = (mode) => {
        const st = activeBrw.map((l) => ({ id: l.id, title: l.title, rate: l.interest_rate_annual, bal: l.base_currency_outstanding, emi: Math.max(1, l.base_currency_emi) }));
        if (mode === 'AVALANCHE') st.sort((a, b) => b.rate - a.rate || a.bal - b.bal);
        if (mode === 'SNOWBALL') st.sort((a, b) => a.bal - b.bal || b.rate - a.rate);
        let months = 0; let totI = 0; const order = [];
        const poolTotal = st.reduce((a, x) => a + x.emi, 0) + extra;
        while (st.some((x) => x.bal > 0.01) && months < 600) {
          months++;
          let spent = 0;
          for (const x of st) {
            if (x.bal <= 0.01) continue;
            const mi = x.bal * (x.rate / 100 / 12);
            totI += mi; x.bal += mi;
            const pay = Math.min(x.bal, x.emi);
            x.bal -= pay; spent += pay;
            if (x.bal <= 0.01) { x.bal = 0; order.push({ id: x.id, title: x.title, rate: x.rate, payoff_month: months }); }
          }
          if (mode !== 'BASELINE') {
            let sur = Math.max(0, poolTotal - spent);
            for (const x of st) {
              if (sur <= 0.01) break;
              if (x.bal <= 0.01) continue;
              const p = Math.min(x.bal, sur); x.bal -= p; sur -= p;
              if (x.bal <= 0.01) { x.bal = 0; order.push({ id: x.id, title: x.title, rate: x.rate, payoff_month: months }); }
            }
          }
        }
        return { months, total_interest: round2(totI), payoff_order: order };
      };
      const base = simStrat('BASELINE'); const av = simStrat('AVALANCHE'); const sn = simStrat('SNOWBALL');
      av.interest_saved = round2(Math.max(0, base.total_interest - av.total_interest)); av.months_saved = Math.max(0, base.months - av.months);
      sn.interest_saved = round2(Math.max(0, base.total_interest - sn.total_interest)); sn.months_saved = Math.max(0, base.months - sn.months);
      return { loan_count: activeBrw.length, base_currency: bc, baseline: base, avalanche: av, snowball: sn };
    }

    if (path === '/api/audit') return v.audit_log.slice(0, 100);

    if (path === '/api/demo/load') {
      const mAgo = (mo) => addMonthsAnchored(todayIso().slice(0, 8) + '05', -mo, 5);
      const hdfc = findOrCreateCp(v, 'HDFC Bank Ltd.', 'BANK');
      const sbi = findOrCreateCp(v, 'State Bank of India (MSME)', 'BANK');
      const chase = findOrCreateCp(v, 'JPMorgan Chase Commercial', 'BANK');
      const kal = findOrCreateCp(v, 'Kalinga Infra & Builders Pvt Ltd', 'BUSINESS');
      createLoanInVault(v, { direction: 'BORROWED', category: 'Home/Mortgage', title: 'Kendujhar Residence Home Loan', counterparty_id: hdfc.id, currency: 'INR', sanctioned_amount: 4500000, interest_rate_annual: 8.65, tenure_months: 180, start_date: mAgo(14), already_paid_installments: 13, autopay_mandate: 'NACH', collateral_type: 'PROPERTY' });
      createLoanInVault(v, { direction: 'BORROWED', category: 'Business/MSME', title: 'Store Expansion Term Loan', counterparty_id: sbi.id, currency: 'INR', sanctioned_amount: 1200000, interest_rate_annual: 10.4, tenure_months: 48, start_date: mAgo(8), already_paid_installments: 7, autopay_mandate: 'NACH', collateral_type: 'STOCK_HYPOTHECATION' });
      createLoanInVault(v, { direction: 'BORROWED', category: 'Equipment/Working Capital', title: 'US Cloud & Server Facility', counterparty_id: chase.id, currency: 'USD', sanctioned_amount: 18000, interest_rate_annual: 7.25, tenure_months: 24, start_date: mAgo(5), already_paid_installments: 4, autopay_mandate: 'ACH' });
      createLoanInVault(v, { direction: 'LENT', category: 'Business/MSME', title: 'Kalinga Infra Supply Credit', counterparty_id: kal.id, currency: 'INR', sanctioned_amount: 800000, interest_rate_annual: 14.0, tenure_months: 12, start_date: mAgo(4), already_paid_installments: 2, autopay_mandate: 'UPI_AUTOPAY', collateral_type: 'POST_DATED_CHEQUE' });
      saveVault(user, v);
      return { loans_created: 4 };
    }

    if (path === '/api/demo/clear') {
      v.counterparties = []; v.loans = []; v.schedule_installments = []; v.payments = [];
      v.rate_revisions = []; v.documents = []; v.reminders = []; v.audit_log = [];
      addAudit(v, 'VAULT', 0, 'RESET_ALL', 'Cleared all vault records');
      saveVault(user, v);
      return { cleared: true };
    }

    if (path === '/api/backup/restore-json') {
      if (!body.tables || !body.tables.loans) throw new Error('Invalid JSON backup');
      applySnapshot(v, body);
      saveVault(user, v, true);
      return { restored_loans: v.loans.length };
    }

    if (path === '/api/cloud/sync' && method === 'POST') {
      const cu = (body.cloud_url || getCloudUrl()).trim();
      if (!cu) throw new Error('Please paste your Google Apps Script Cloud Sync URL first.');
      localStorage.setItem(CLOUD_URL_KEY, cu);
      if (body.mode === 'pull') {
        const res = await pullFromCloud(user.email);
        if (res && res.vault && res.vault.tables) {
          applySnapshot(v, res.vault);
          saveVault(user, v, true);
          return { synced: true, action: 'pulled', loans: v.loans.length };
        }
        return { synced: true, action: 'empty_cloud' };
      }
      const ok = await pushToCloudNow(user, v);
      if (!ok) throw new Error('Could not reach Google Apps Script URL. Check deployment permissions (Execute as: Me, Access: Anyone).');
      return { synced: true, action: 'pushed', loans: v.loans.length };
    }

    throw new Error(`Unsupported browser action: ${path}`);
  }

  function triggerDownload(filename, mime, content) {
    const blob = new Blob([content], { type: mime });
    const url = URL.createObjectURL(blob);
    const a = document.createElement('a');
    a.href = url; a.download = filename;
    document.body.appendChild(a); a.click(); a.remove();
    setTimeout(() => URL.revokeObjectURL(url), 4000);
  }

  function openHtmlWindow(htmlText) {
    const w = window.open('', '_blank');
    if (w) { w.document.open(); w.document.write(htmlText); w.document.close(); }
  }

  function handleLinkClick(href, token) {
    const ctx = getAuthContext(token || sessionStorage.getItem('lv_token') || '');
    if (!ctx) return false;
    const { vault: v } = ctx;
    const loans = v.loans.map((l) => enrichLoan(v, l));
    const [path, qsRaw] = href.split('?');
    const qs = Object.fromEntries(new URLSearchParams(qsRaw || ''));

    if (path === '/api/export/json' || path === '/api/export/zip') {
      const snap = { schema_version: 1, exported_at: nowIso(), settings: v.settings, tables: { counterparties: v.counterparties, loans: v.loans, schedule_installments: v.schedule_installments, payments: v.payments, rate_revisions: v.rate_revisions, documents: v.documents, reminders: v.reminders, audit_log: v.audit_log } };
      triggerDownload(`LoanVault_Backup_${todayIso()}.json`, 'application/json', JSON.stringify(snap, null, 2));
      return true;
    }

    if (path === '/api/export/csv' || path === '/api/export/xlsx') {
      const ds = path.endsWith('/xlsx') ? 'loans' : (qs.dataset || 'loans');
      const escCsv = (val) => `"${String(val ?? '').replace(/"/g, '""')}"`;
      let rows = [];
      if (ds === 'payments') {
        rows = [['Receipt', 'Date', 'Loan Code', 'Type', 'Mode', 'Amount', 'Principal', 'Interest', 'Ref'], ...v.payments.map((p) => [p.receipt_no, p.payment_date, (v.loans.find((l) => l.id === p.loan_id) || {}).loan_code, p.payment_type, p.payment_mode, p.amount, p.principal_paid, p.interest_paid, p.reference_no])];
      } else if (ds === 'gl') {
        rows = [['Date', 'Receipt', 'Loan Code', 'Debit', 'Credit', 'Amount', 'Narration']];
        v.payments.forEach((p) => {
          const ln = v.loans.find((l) => l.id === p.loan_id) || {};
          if (p.principal_paid > 0) rows.push([p.payment_date, p.receipt_no, ln.loan_code, ln.direction === 'BORROWED' ? 'Loan Liability' : 'Bank', ln.direction === 'BORROWED' ? 'Bank' : 'Loans Receivable', p.principal_paid, 'Principal']);
          if (p.interest_paid > 0) rows.push([p.payment_date, p.receipt_no, ln.loan_code, ln.direction === 'BORROWED' ? 'Interest Expense' : 'Bank', ln.direction === 'BORROWED' ? 'Bank' : 'Interest Income', p.interest_paid, 'Interest']);
        });
      } else {
        rows = [['Loan Code', 'Direction', 'Category', 'Title', 'Counterparty', 'Currency', 'Principal', 'Rate %', 'Start Date', 'End Date', 'Paid EMIs', 'Remaining EMIs', 'EMI', 'Outstanding', 'Status'], ...loans.map((l) => [l.loan_code, l.direction, l.category, l.title, l.counterparty_name, l.currency, l.principal_base, l.interest_rate_annual, l.start_date, l.maturity_date, l.paid_installments, l.remaining_installments, l.emi_amount, l.outstanding_principal, l.effective_status])];
      }
      const csv = '\ufeff' + rows.map((r) => r.map(escCsv).join(',')).join('\n');
      triggerDownload(`LoanVault_${ds}_${todayIso()}.csv`, 'text/csv;charset=utf-8', csv);
      return true;
    }

    if (path === '/api/reports/all-loans') {
      const trs = loans.map((l) => `<tr><td><b>${l.loan_code}</b> · ${l.title}</td><td>${l.direction} (${l.counterparty_name})</td><td>${l.start_date} &rarr; ${l.maturity_date}</td><td>${l.paid_installments}/${l.total_installments} (${l.remaining_installments} left)</td><td>${l.currency} ${l.principal_base.toLocaleString()}</td><td>${l.currency} ${l.outstanding_principal.toLocaleString()}</td><td>${l.effective_status}</td></tr>`).join('');
      openHtmlWindow(`<!DOCTYPE html><html><head><title>All Loans Report</title><style>body{font-family:Arial,sans-serif;padding:20px;font-size:12px}table{width:100%;border-collapse:collapse}th,td{border:1px solid #ccc;padding:7px;text-align:left}th{background:#0f172a;color:#fff}@media print{button{display:none}}</style></head><body><button onclick="window.print()" style="margin-bottom:12px;padding:8px 14px">Print / Save PDF</button><h2>${v.settings.owner_name} — All Loans Master Report</h2><table><thead><tr><th>Loan</th><th>Party</th><th>Start &rarr; End</th><th>EMIs</th><th>Principal</th><th>Outstanding</th><th>Status</th></tr></thead><tbody>${trs}</tbody></table></body></html>`);
      return true;
    }

    if (path.startsWith('/api/loans/') && path.endsWith('/statement')) {
      const lid = Number(path.split('/')[3]);
      const l = loans.find((x) => x.id === lid);
      if (!l) return true;
      const sched = v.schedule_installments.filter((s) => s.loan_id === lid);
      const trs = sched.map((s) => `<tr><td>${s.installment_no}</td><td>${s.due_date}</td><td>${s.installment_amount}</td><td>${s.principal_component}</td><td>${s.interest_component}</td><td>${s.closing_balance}</td><td>${s.status}</td></tr>`).join('');
      openHtmlWindow(`<!DOCTYPE html><html><head><title>Statement ${l.loan_code}</title><style>body{font-family:Arial,sans-serif;padding:20px;font-size:12px}table{width:100%;border-collapse:collapse}th,td{border:1px solid #ccc;padding:6px}th{background:#0f172a;color:#fff}@media print{button{display:none}}</style></head><body><button onclick="window.print()">Print / Save PDF</button><h2>${l.loan_code} · ${l.title}</h2><p>Counterparty: ${l.counterparty_name} | Principal: ${l.currency} ${l.principal_base} | Outstanding: ${l.currency} ${l.outstanding_principal}</p><table><thead><tr><th>#</th><th>Due Date</th><th>EMI</th><th>Principal</th><th>Interest</th><th>Balance</th><th>Status</th></tr></thead><tbody>${trs}</tbody></table></body></html>`);
      return true;
    }

    if (path.startsWith('/api/counterparties/') && path.endsWith('/statement')) {
      const cid = Number(path.split('/')[3]);
      const cp = v.counterparties.find((c) => c.id === cid);
      const myLoans = loans.filter((l) => l.counterparty_id === cid);
      const trs = myLoans.map((l) => `<tr><td>${l.loan_code} · ${l.title}</td><td>${l.start_date} &rarr; ${l.maturity_date}</td><td>${l.currency} ${l.principal_base}</td><td>${l.currency} ${l.outstanding_principal}</td><td>${l.effective_status}</td></tr>`).join('');
      openHtmlWindow(`<!DOCTYPE html><html><head><title>Passbook ${cp?.name || ''}</title><style>body{font-family:Arial,sans-serif;padding:20px;font-size:12px}table{width:100%;border-collapse:collapse}th,td{border:1px solid #ccc;padding:6px}th{background:#0f172a;color:#fff}@media print{button{display:none}}</style></head><body><button onclick="window.print()">Print / Save PDF</button><h2>Customer Passbook — ${cp?.name || ''}</h2><table><thead><tr><th>Loan</th><th>Start &rarr; End</th><th>Principal</th><th>Outstanding</th><th>Status</th></tr></thead><tbody>${trs}</tbody></table></body></html>`);
      return true;
    }

    if (path.startsWith('/api/payments/') && path.endsWith('/receipt')) {
      const pid = Number(path.split('/')[3]);
      const p = v.payments.find((x) => x.id === pid);
      const ln = p ? loans.find((x) => x.id === p.loan_id) : null;
      if (p && ln) openHtmlWindow(`<!DOCTYPE html><html><head><title>Receipt ${p.receipt_no}</title><style>body{font-family:Arial,sans-serif;padding:24px}@media print{button{display:none}}</style></head><body><button onclick="window.print()">Print Receipt</button><h2>Receipt ${p.receipt_no}</h2><p>Loan: ${ln.loan_code} · ${ln.title}<br>Date: ${p.payment_date}<br>Amount: ${ln.currency} ${p.amount}<br>Principal: ${p.principal_paid} | Interest: ${p.interest_paid}</p></body></html>`);
      return true;
    }

    if (path.startsWith('/api/documents/') && path.endsWith('/download')) {
      const did = Number(path.split('/')[3]);
      const d = v.documents.find((x) => x.id === did);
      if (d && d.data_url) {
        const a = document.createElement('a'); a.href = d.data_url; a.download = d.original_filename; a.click();
      }
      return true;
    }

    return false;
  }

  return { request, handleLinkClick };
})();
