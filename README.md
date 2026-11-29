# KJR LoanVault Pro — Multi-User International Customer & Business Loan Data Store

An institutional-grade, **100% free** local web + SQLite data store built for businesses and customers to store, track, and manage **all loan data** — covering both **Loans Taken (Liabilities)** and **Loans Given (Customer Lending & Receivables)** across multiple currencies (`INR ₹` default + `USD`, `EUR`, `GBP`, `AED`, `SGD`, `AUD`, `CAD`, `JPY`).

---

## Quick Start

1. Double-click **`launch_loan_vault.bat`** (or run `python server.py`).
2. Browser opens automatically to `http://localhost:8090` (or set `LOAN_VAULT_PORT=8080` if you want port `8080` for your existing Google OAuth origin).
3. **Sign In or Create Free Business Account**:
   - **Google Sign-In:** One-click login via Google Identity Services (`accounts.google.com/gsi/client`). Note: add `http://localhost:8090` to Authorized JavaScript Origins in Google Cloud Console (or launch on `8080` if your POS server is stopped).
   - **Free Email & Password Signup:** Create unlimited separate business/customer accounts; works 100% offline or online.
4. **Strict Multi-User Isolation:** Every logged-in user gets their own separate SQLite database & document folder under `data/users/<user_slug>/`.

---

## Complete Systems & Capabilities (International LMS Parity)

- **Multi-User Auth & Free Business Plan (`app/accounts.py`)**:
  - Google OAuth 2.0 JWT verification + PBKDF2-HMAC-SHA256 local accounts + 30-day HttpOnly session cookies + optional per-workspace secondary Vault PIN lock.
- **Customer Portal, Passbook & Reminders**:
  - **Customer Loan Passbook (`/api/counterparties/<id>/statement`)**: Complete multi-loan ledger and payment history printable/PDF per customer.
  - **WhatsApp / Email / Copy Reminder Composer**: 1-click overdue or upcoming payment reminders prefilled with customer contact, loan code, due date, and balance.
- **Loan Lifecycle, Restructuring & Financial Engine (`app/finance_engine.py`, `app/vault_db.py`)**:
  - Reducing Balance, Flat Rate (with True Effective APR/IRR), Interest-Only + Bullet, Daily/Monthly Compounding, Zero-Interest, and **Day-Count Conventions (`30/360`, `Actual/365`, `Actual/360`)**.
  - **Loan Restructuring & Modification**: Extend tenure, adjust rate, apply principal waivers, or mark `RESTRUCTURED` / `WRITTEN_OFF`.
  - **Prepayment Simulator & Debt Payoff Optimizer** (Avalanche vs Snowball).
  - **All Loans Master Report (`/api/reports/all-loans`)**: Start date, 1st EMI date, maturity end date, paid/remaining installments, and complete portfolio summary.
- **Enterprise Exports & Accounting (`app/export_engine.py`)**:
  - Multi-sheet **Excel (`.xlsx`)**, **Loans / Payments / Customers / Audit CSV**, **Double-Entry Accounting GL Journal CSV (`dataset=gl`)**, **Full ZIP Backup (DB + JSON + Docs)**, and **JSON Restore**.
