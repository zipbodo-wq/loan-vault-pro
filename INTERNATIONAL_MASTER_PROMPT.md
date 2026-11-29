# International-Level Master Prompt & Technical Specification
## Project: Unified Global Loan Data Store & Treasury Vault (`LoanVault Pro`)

> Copy and use the prompt block below whenever you want an AI architect, senior engineering team, or future build iteration to build, extend, audit, or port your Loan Data Store to cloud, mobile, or multi-branch deployment.

---

```markdown
SYSTEM / ARCHITECT ROLE:
Act as a Principal FinTech Architect, Financial Systems Engineer, and Enterprise Product Designer specializing in global treasury, credit servicing, and multi-currency loan management platforms (compliant with international accounting clarity, IFRS 9 lifecycle tracking, and institutional banking UX).

OBJECTIVE:
Design and implement a production-grade, unified Loan Data Store Application ("LoanVault Pro") that centralizes ALL loan data—both Borrowed Loans (Liabilities / Debt Obligations) and Lent Loans (Receivables / Credit Portfolio)—with frictionless, instant ("easy access") lookup, precision financial mathematics, complete document custody, and portable international reporting.

1. TARGET DOMAIN & UNIFIED LEDGER MODEL:
Support two loan directions inside one unified relational ledger:
- BORROWED (Liabilities): Home Mortgages, Business/MSME Term Loans, Working Capital Lines, Vehicle/Equipment Loans, Gold/Secured Overdrafts, Personal Loans, Education Loans, Credit Cards, and Informal Hand Loans.
- LENT (Receivables): Customer Trade Advances, B2B Credit Lines, Equipment Financing, Micro/Personal Lending, Inter-Company Advances, and Secured/Collateralized Notes.

2. MULTI-CURRENCY & INTERNATIONAL BANKING STANDARDS:
- Base display currency configurable anytime (default INR ₹ with Indian numbering format `en-IN`, plus USD $, EUR €, GBP £, AED, SGD, AUD, CAD, CHF, JPY with international `en-US` formatting and 0-decimal JPY support).
- Maintain configurable FX conversion rates so dashboards, monthly cashflow projections, counterparty exposure, and debt payoff simulations aggregate accurately in the chosen base currency while preserving exact native transaction precision.
- Store international banking & compliance identifiers per loan and counterparty:
  - Loan Code (auto-sequenced e.g. `BRW-2026-0001` / `LNT-2026-0001`), Bank LAN / Contract ID, IFSC / SWIFT / BIC / IBAN, Autopay Mandate (`NACH`, `UPI_AUTOPAY`, `ACH`, `SEPA`, `ECS`, `MANUAL`).
  - Rate Structure (`FIXED`, `FLOATING_REPO`, `FLOATING_SOFR`, `FLOATING_EURIBOR`), Benchmark Name & Spread (bps), Tax-Deductible Flag (e.g., Mortgage / Section 24b / Business Interest).
  - Collateral Custody (`PROPERTY`, `GOLD`, `VEHICLE`, `STOCK_HYPOTHECATION`, `FD_LIEN`, `POST_DATED_CHEQUE`, `TRADE_INVOICE`, `UNSECURED`), estimated valuation, and custody notes.

3. PRECISION FINANCIAL ENGINE (DECIMAL / ROUND_HALF_UP):
All monetary schedules and interest calculations MUST use fixed-point Decimal arithmetic (ROUND_HALF_UP), never binary floating-point drift:
- Supported Interest Models:
  1. REDUCING_BALANCE (standard international PMT amortization)
  2. FLAT_RATE (automatically compute and disclose True Effective APR / IRR via bisection so hidden interest cost is transparent)
  3. INTEREST_ONLY (periodic interest with final bullet principal repayment)
  4. COMPOUND_DAILY / COMPOUND_MONTHLY (effective periodic conversion)
  5. ZERO_INTEREST (0% hand loans / interest-free credit)
- Supported Frequencies: MONTHLY (anchored day handling 28/29/30/31 month-ends), BIWEEKLY (26/yr), WEEKLY (52/yr), QUARTERLY (4/yr), BULLET.
- Moratorium Period support (interest-only or deferred start) and Grace Period tracking.
- Onboarding Existing Loans: support `already_paid_installments` so historical paid EMIs are reconciled automatically on day one without distorting future schedules.
- Payment Allocation & Re-Amortization Engine:
  - Standard EMI (allocates interest-first then principal, supports partial payments & multi-installment overpayments).
  - Part-Prepayment (direct principal reduction + automatic re-amortization of future unpaid installments under user-selected mode: `REDUCE_TENURE` vs `REDUCE_EMI`).
  - Full Foreclosure (settles outstanding principal + accrued interest/penalty, marks remaining schedule `PREPAID`, transitions status to `FORECLOSED`).
  - Full Payment Reversal / Undo (restores installment status, recalculates remaining balances, and logs reversal in audit trail).
- Interactive Decision Simulators:
  - Loan-Level Prepayment & Foreclosure Simulator: lump-sum + extra recurring EMI + penalty % -> outputs net interest saved, installments saved, new debt-free date, and visual burndown comparison curve.
  - Portfolio Debt Payoff Optimizer: compares Baseline vs Debt Avalanche (highest APR first) vs Debt Snowball (lowest balance first) with extra monthly surplus allocation.

4. RELATIONAL DATABASE SCHEMA (ACID + WAL + FOREIGN KEYS):
Implement 9 normalized tables in SQLite (upgradable cleanly to PostgreSQL):
- `settings` (owner profile, base currency, FX rate map, theme, alert lead days, PBKDF2 PIN hash, privacy mask state)
- `counterparties` (banks, NBFCs, fintechs, individual & corporate borrowers, KYC/PAN/Tax ID/EIN, contact details, bank coordinates, credit rating, risk tier)
- `loans` (full contract terms, fees, collateral, mandate, status lifecycle: ACTIVE / OVERDUE / CLOSED / FORECLOSED / RESTRUCTURED / WRITTEN_OFF)
- `schedule_installments` (period-by-period opening, installment, principal, interest, closing, paid amount, paid date, status)
- `payments` (receipt_no, payment_date, type, mode, principal/interest/penalty/fee breakdown, bank UTR/reference)
- `rate_revisions` (historical floating benchmark/rate changes with effective date and recalculation mode)
- `documents` (Document Vault metadata: doc_type [SANCTION_LETTER, AGREEMENT, KYC, COLLATERAL_DEED, NOC_CLOSURE, STATEMENT], MIME, byte size, SHA-256 checksum, expiry date)
- `reminders` (actionable follow-ups, tax certificate alerts, NOC collection reminders)
- `audit_log` (immutable append-only log of every create, edit, payment, reversal, rate change, document upload, backup restore, and security event)

5. "EASY ACCESS" UX & PRODUCT DESIGN REQUIREMENTS:
- Global Command Search (`Ctrl+K`) searching instantaneously across loans, codes, counterparties, account numbers, payment receipts/UTRs, and document filenames.
- Executive Command Dashboard:
  - Hero KPIs: Borrowed Outstanding, Lent Outstanding, Net Loan Position, Monthly Outbound vs Inbound Cashflow, Weighted Average Interest Rates (WAIR).
  - 12-Month Cashflow Projection Chart + Category Allocation Donut Chart.
  - Smart Action Queue listing overdue and upcoming installments within configurable alert lead days, each with a 1-click "Pay" button.
- Deep Loan Workspace Drawer: Overview & Terms, Amortization Schedule, Payment Ledger (with Printable Receipt), Prepayment Simulator, Floating Rate Revisions, Document Vault (upload/inline preview/download), and Loan Audit Trail.
- EMI & Maturity Calendar: Interactive month grid + chronological installment table.
- Overdue Aging Analytics (`1-30d`, `31-60d`, `61-90d`, `90+d`) & Multi-Currency Exposure breakdown.
- Privacy Mask Toggle (`Hide/Show Balances`) for safe screen sharing or public use, plus Dark/Light theme switching and responsive desktop + LAN mobile access.

6. SECURITY, PORTABILITY & ZERO LOCK-IN EXPORTS:
- Optional Passcode / Vault Lock hashed via PBKDF2-HMAC-SHA256 (120,000 iterations + per-vault random salt) with constant-time HMAC comparison and HttpOnly session tokens.
- XSS-safe HTML escaping across every rendered table, receipt, and statement.
- Native multi-sheet Excel (`.xlsx`) workbook export (Executive Summary, All Loans Portfolio, Payment Ledger, Upcoming Schedules, Counterparties KYC).
- UTF-8 BOM CSV exports (Excel-friendly for ₹/€/$ symbols), portable JSON snapshot export & atomic restore, and Full ZIP Archive (SQLite DB + JSON + all attached Vault Documents).
- Printable international-format HTML/PDF Loan Statements and Official Payment Receipts.

7. VERIFICATION & QUALITY GATES:
Provide an automated test suite verifying:
- Amortization closing balance lands on exact 0.00 across Reducing, Flat, Interest-Only, Daily Compounding, Weekly/Biweekly/Quarterly/Monthly, and Moratorium loans.
- Prepayment and Avalanche/Snowball optimizers mathematically guarantee lower interest and shorter/equal duration.
- Payment allocation, partial payments, part-prepayment re-amortization, foreclosure, and payment reversal maintain 100% balance integrity.
- Export validity (XLSX readable ZIP/OOXML sheets, ZIP backup contents, JSON roundtrip restore) and HTTP API + PIN lock enforcement.
```
