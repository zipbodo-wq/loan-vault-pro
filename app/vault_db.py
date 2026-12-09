"""
SQLite data store & domain repository for LoanVault Pro.

Manages counterparties, unified loans (BORROWED & LENT), amortization schedules,
payments with automatic allocation & re-amortization, floating rate revisions,
document vault metadata, reminders, settings, PIN lock, and immutable audit logs.
"""

from __future__ import annotations

import hashlib
import hmac
import json
import os
import secrets
import shutil
import sqlite3
from contextlib import contextmanager
from datetime import date, datetime
from pathlib import Path
from typing import Any, Dict, List, Optional

from app.finance_engine import (
    DEFAULT_FX_TO_INR,
    generate_amortization_schedule,
    parse_iso_date,
    q_money,
    simulate_debt_strategies,
    simulate_prepayment,
)


def utc_now_iso() -> str:
    return datetime.now().strftime("%Y-%m-%d %H:%M:%S")


def hash_pin(pin: str, salt_hex: Optional[str] = None) -> str:
    salt = salt_hex or secrets.token_hex(16)
    dk = hashlib.pbkdf2_hmac("sha256", pin.encode("utf-8"), bytes.fromhex(salt), 120_000)
    return f"pbkdf2_sha256${salt}${dk.hex()}"


def verify_pin_hash(pin: str, stored: str) -> bool:
    if not stored or "$" not in stored:
        return False
    parts = stored.split("$")
    if len(parts) != 3 or parts[0] != "pbkdf2_sha256":
        return False
    _, salt_hex, expected_hex = parts
    dk = hashlib.pbkdf2_hmac("sha256", pin.encode("utf-8"), bytes.fromhex(salt_hex), 120_000)
    return hmac.compare_digest(dk.hex(), expected_hex)


class VaultDB:
    """Thread-safe SQLite repository for all LoanVault Pro operations."""

    def __init__(self, data_dir: str | Path):
        self.data_dir = Path(data_dir)
        self.data_dir.mkdir(parents=True, exist_ok=True)
        self.docs_dir = self.data_dir / "documents"
        self.docs_dir.mkdir(parents=True, exist_ok=True)
        self.db_path = self.data_dir / "loan_vault.db"
        self._init_schema()

    @contextmanager
    def connect(self):
        conn = sqlite3.connect(str(self.db_path), timeout=15.0)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA foreign_keys = ON")
        conn.execute("PRAGMA journal_mode = WAL")
        try:
            yield conn
            conn.commit()
        except Exception:
            conn.rollback()
            raise
        finally:
            conn.close()

    def _init_schema(self) -> None:
        with self.connect() as conn:
            conn.executescript(
                """
                CREATE TABLE IF NOT EXISTS settings (
                    key TEXT PRIMARY KEY,
                    value TEXT NOT NULL,
                    updated_at TEXT NOT NULL
                );

                CREATE TABLE IF NOT EXISTS counterparties (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    name TEXT NOT NULL,
                    party_type TEXT NOT NULL DEFAULT 'BANK',
                    kyc_id TEXT DEFAULT '',
                    phone TEXT DEFAULT '',
                    email TEXT DEFAULT '',
                    address TEXT DEFAULT '',
                    bank_account TEXT DEFAULT '',
                    ifsc_swift_iban TEXT DEFAULT '',
                    credit_rating TEXT DEFAULT '',
                    risk_tier TEXT DEFAULT 'LOW',
                    notes TEXT DEFAULT '',
                    created_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL
                );

                CREATE TABLE IF NOT EXISTS loans (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    loan_code TEXT NOT NULL UNIQUE,
                    direction TEXT NOT NULL CHECK(direction IN ('BORROWED', 'LENT')),
                    category TEXT NOT NULL DEFAULT 'Personal',
                    title TEXT NOT NULL,
                    counterparty_id INTEGER REFERENCES counterparties(id) ON DELETE SET NULL,
                    co_applicant_name TEXT DEFAULT '',
                    currency TEXT NOT NULL DEFAULT 'INR',
                    sanctioned_amount REAL NOT NULL DEFAULT 0,
                    disbursed_amount REAL NOT NULL DEFAULT 0,
                    processing_fee REAL NOT NULL DEFAULT 0,
                    other_charges REAL NOT NULL DEFAULT 0,
                    interest_type TEXT NOT NULL DEFAULT 'REDUCING_BALANCE',
                    interest_rate_annual REAL NOT NULL DEFAULT 0,
                    rate_type TEXT NOT NULL DEFAULT 'FIXED',
                    benchmark_name TEXT DEFAULT '',
                    benchmark_spread REAL DEFAULT 0,
                    effective_apr REAL DEFAULT 0,
                    tenure_months INTEGER NOT NULL DEFAULT 12,
                    repayment_frequency TEXT NOT NULL DEFAULT 'MONTHLY',
                    start_date TEXT NOT NULL,
                    first_emi_date TEXT NOT NULL,
                    maturity_date TEXT NOT NULL,
                    emi_day INTEGER DEFAULT 5,
                    emi_amount REAL NOT NULL DEFAULT 0,
                    moratorium_months INTEGER DEFAULT 0,
                    grace_period_days INTEGER DEFAULT 3,
                    late_fee_pct REAL DEFAULT 2.0,
                    prepayment_penalty_pct REAL DEFAULT 0.0,
                    account_number TEXT DEFAULT '',
                    ifsc_swift_iban TEXT DEFAULT '',
                    autopay_mandate TEXT DEFAULT 'MANUAL',
                    autopay_bank TEXT DEFAULT '',
                    collateral_type TEXT DEFAULT 'UNSECURED',
                    collateral_value REAL DEFAULT 0,
                    collateral_notes TEXT DEFAULT '',
                    tax_deductible INTEGER DEFAULT 0,
                    priority_rank INTEGER DEFAULT 3,
                    status TEXT NOT NULL DEFAULT 'ACTIVE',
                    tags TEXT DEFAULT '',
                    notes TEXT DEFAULT '',
                    created_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL
                );

                CREATE TABLE IF NOT EXISTS schedule_installments (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    loan_id INTEGER NOT NULL REFERENCES loans(id) ON DELETE CASCADE,
                    installment_no INTEGER NOT NULL,
                    due_date TEXT NOT NULL,
                    opening_balance REAL NOT NULL,
                    installment_amount REAL NOT NULL,
                    principal_component REAL NOT NULL,
                    interest_component REAL NOT NULL,
                    closing_balance REAL NOT NULL,
                    paid_amount REAL NOT NULL DEFAULT 0,
                    paid_date TEXT DEFAULT '',
                    status TEXT NOT NULL DEFAULT 'UPCOMING'
                );

                CREATE INDEX IF NOT EXISTS idx_sched_loan_due
                    ON schedule_installments(loan_id, due_date);

                CREATE TABLE IF NOT EXISTS payments (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    loan_id INTEGER NOT NULL REFERENCES loans(id) ON DELETE CASCADE,
                    installment_id INTEGER REFERENCES schedule_installments(id) ON DELETE SET NULL,
                    payment_date TEXT NOT NULL,
                    amount REAL NOT NULL,
                    principal_paid REAL NOT NULL DEFAULT 0,
                    interest_paid REAL NOT NULL DEFAULT 0,
                    penalty_paid REAL NOT NULL DEFAULT 0,
                    fee_paid REAL NOT NULL DEFAULT 0,
                    payment_type TEXT NOT NULL DEFAULT 'EMI',
                    payment_mode TEXT NOT NULL DEFAULT 'NEFT_RTGS',
                    reference_no TEXT DEFAULT '',
                    receipt_no TEXT DEFAULT '',
                    notes TEXT DEFAULT '',
                    created_at TEXT NOT NULL
                );

                CREATE INDEX IF NOT EXISTS idx_payments_loan_date
                    ON payments(loan_id, payment_date);

                CREATE TABLE IF NOT EXISTS rate_revisions (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    loan_id INTEGER NOT NULL REFERENCES loans(id) ON DELETE CASCADE,
                    effective_date TEXT NOT NULL,
                    old_rate REAL NOT NULL,
                    new_rate REAL NOT NULL,
                    benchmark_name TEXT DEFAULT '',
                    recalc_mode TEXT NOT NULL DEFAULT 'REDUCE_EMI',
                    reason TEXT DEFAULT '',
                    created_at TEXT NOT NULL
                );

                CREATE TABLE IF NOT EXISTS documents (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    loan_id INTEGER NOT NULL REFERENCES loans(id) ON DELETE CASCADE,
                    title TEXT NOT NULL,
                    doc_type TEXT NOT NULL DEFAULT 'AGREEMENT',
                    original_filename TEXT NOT NULL,
                    stored_relpath TEXT NOT NULL,
                    mime_type TEXT DEFAULT 'application/octet-stream',
                    file_size INTEGER NOT NULL DEFAULT 0,
                    sha256 TEXT DEFAULT '',
                    expiry_date TEXT DEFAULT '',
                    notes TEXT DEFAULT '',
                    uploaded_at TEXT NOT NULL
                );

                CREATE TABLE IF NOT EXISTS reminders (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    loan_id INTEGER REFERENCES loans(id) ON DELETE CASCADE,
                    title TEXT NOT NULL,
                    due_date TEXT NOT NULL,
                    priority TEXT NOT NULL DEFAULT 'MEDIUM',
                    is_done INTEGER NOT NULL DEFAULT 0,
                    notes TEXT DEFAULT '',
                    created_at TEXT NOT NULL
                );

                CREATE TABLE IF NOT EXISTS audit_log (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    entity_type TEXT NOT NULL,
                    entity_id INTEGER DEFAULT 0,
                    action TEXT NOT NULL,
                    summary TEXT NOT NULL,
                    details_json TEXT DEFAULT '{}',
                    created_at TEXT NOT NULL
                );
                """
            )
            defaults = {
                "owner_name": "KJR Seva Treasury",
                "base_currency": "INR",
                "theme": "dark",
                "alert_lead_days": "7",
                "fx_rates": json.dumps(DEFAULT_FX_TO_INR),
                "pin_hash": "",
                "privacy_mask": "false",
                "cloud_sync_url": "",
            }
            now = utc_now_iso()
            for k, v in defaults.items():
                conn.execute(
                    "INSERT OR IGNORE INTO settings(key, value, updated_at) VALUES (?, ?, ?)",
                    (k, v, now),
                )
            # Forward-compatible column migrations
            loan_cols = {r["name"] for r in conn.execute("PRAGMA table_info(loans)").fetchall()}
            if "day_count_convention" not in loan_cols:
                conn.execute("ALTER TABLE loans ADD COLUMN day_count_convention TEXT DEFAULT '30_360'")
            if "restructure_notes" not in loan_cols:
                conn.execute("ALTER TABLE loans ADD COLUMN restructure_notes TEXT DEFAULT ''")

    def _audit(
        self,
        conn: sqlite3.Connection,
        entity_type: str,
        entity_id: int,
        action: str,
        summary: str,
        details: Optional[Dict[str, Any]] = None,
    ) -> None:
        conn.execute(
            "INSERT INTO audit_log(entity_type, entity_id, action, summary, details_json, created_at) "
            "VALUES (?, ?, ?, ?, ?, ?)",
            (entity_type, entity_id, action, summary, json.dumps(details or {}), utc_now_iso()),
        )

    # ------------------------------------------------------------------
    # Settings & Security
    # ------------------------------------------------------------------
    def get_settings(self, include_secret: bool = False) -> Dict[str, Any]:
        with self.connect() as conn:
            rows = conn.execute("SELECT key, value FROM settings").fetchall()
        raw = {r["key"]: r["value"] for r in rows}
        fx_rates = dict(DEFAULT_FX_TO_INR)
        try:
            fx_rates.update(json.loads(raw.get("fx_rates", "{}")))
        except Exception:
            pass
        result: Dict[str, Any] = {
            "owner_name": raw.get("owner_name", "KJR Seva Treasury"),
            "base_currency": raw.get("base_currency", "INR"),
            "theme": raw.get("theme", "dark"),
            "alert_lead_days": int(raw.get("alert_lead_days", "7") or 7),
            "fx_rates": fx_rates,
            "pin_enabled": bool(raw.get("pin_hash")),
            "privacy_mask": raw.get("privacy_mask", "false") == "true",
            "cloud_sync_url": raw.get("cloud_sync_url", ""),
        }
        if include_secret:
            result["pin_hash"] = raw.get("pin_hash", "")
        return result

    def update_settings(self, payload: Dict[str, Any]) -> Dict[str, Any]:
        now = utc_now_iso()
        allowed = {"owner_name", "base_currency", "theme", "alert_lead_days", "fx_rates", "privacy_mask", "cloud_sync_url"}
        with self.connect() as conn:
            for k, v in payload.items():
                if k not in allowed:
                    continue
                if k == "fx_rates":
                    val_str = json.dumps(v) if isinstance(v, dict) else str(v)
                elif k == "privacy_mask":
                    val_str = "true" if v in (True, "true", "1", 1) else "false"
                else:
                    val_str = str(v)
                conn.execute(
                    "INSERT INTO settings(key, value, updated_at) VALUES (?, ?, ?) "
                    "ON CONFLICT(key) DO UPDATE SET value = excluded.value, updated_at = excluded.updated_at",
                    (k, val_str, now),
                )
            self._audit(conn, "SETTINGS", 0, "UPDATE_SETTINGS", "Updated vault preferences", payload)
        return self.get_settings()

    def set_pin(self, new_pin: Optional[str], current_pin: Optional[str] = None) -> Dict[str, Any]:
        settings = self.get_settings(include_secret=True)
        existing = settings.get("pin_hash", "")
        if existing:
            if not current_pin or not verify_pin_hash(current_pin, existing):
                raise ValueError("Current PIN is incorrect.")
        new_hash = hash_pin(new_pin) if new_pin else ""
        if new_pin and len(str(new_pin).strip()) < 4:
            raise ValueError("PIN/Passcode must be at least 4 characters.")
        with self.connect() as conn:
            conn.execute(
                "INSERT INTO settings(key, value, updated_at) VALUES ('pin_hash', ?, ?) "
                "ON CONFLICT(key) DO UPDATE SET value = excluded.value, updated_at = excluded.updated_at",
                (new_hash, utc_now_iso()),
            )
            action = "ENABLE_PIN" if new_hash else "DISABLE_PIN"
            summary = "Vault passcode protection enabled" if new_hash else "Vault passcode protection disabled"
            self._audit(conn, "SECURITY", 0, action, summary)
        return {"pin_enabled": bool(new_hash)}

    def verify_pin(self, pin: str) -> bool:
        settings = self.get_settings(include_secret=True)
        existing = settings.get("pin_hash", "")
        if not existing:
            return True
        return verify_pin_hash(pin or "", existing)

    # ------------------------------------------------------------------
    # Counterparties
    # ------------------------------------------------------------------
    def list_counterparties(self) -> List[Dict[str, Any]]:
        with self.connect() as conn:
            rows = conn.execute(
                """
                SELECT c.*,
                       COUNT(DISTINCT l.id) AS total_loans,
                       SUM(CASE WHEN l.status IN ('ACTIVE','OVERDUE') THEN 1 ELSE 0 END) AS active_loans
                FROM counterparties c
                LEFT JOIN loans l ON l.counterparty_id = c.id
                GROUP BY c.id
                ORDER BY c.name COLLATE NOCASE ASC
                """
            ).fetchall()
        items = [dict(r) for r in rows]
        # Attach live exposure per counterparty
        all_loans = self.list_loans()
        by_cp: Dict[int, Dict[str, float]] = {}
        for ln in all_loans:
            cid = ln.get("counterparty_id")
            if not cid:
                continue
            bucket = by_cp.setdefault(cid, {"borrowed_base": 0.0, "lent_base": 0.0})
            if ln["direction"] == "BORROWED":
                bucket["borrowed_base"] += float(ln.get("base_currency_outstanding") or 0)
            else:
                bucket["lent_base"] += float(ln.get("base_currency_outstanding") or 0)
        for item in items:
            exp = by_cp.get(item["id"], {"borrowed_base": 0.0, "lent_base": 0.0})
            item["borrowed_outstanding_base"] = round(exp["borrowed_base"], 2)
            item["lent_outstanding_base"] = round(exp["lent_base"], 2)
        return items

    def upsert_counterparty(self, payload: Dict[str, Any], cp_id: Optional[int] = None) -> Dict[str, Any]:
        name = (payload.get("name") or "").strip()
        if not name:
            raise ValueError("Counterparty name is required.")
        now = utc_now_iso()
        fields = {
            "name": name,
            "party_type": (payload.get("party_type") or "BANK").upper(),
            "kyc_id": (payload.get("kyc_id") or "").strip(),
            "phone": (payload.get("phone") or "").strip(),
            "email": (payload.get("email") or "").strip(),
            "address": (payload.get("address") or "").strip(),
            "bank_account": (payload.get("bank_account") or "").strip(),
            "ifsc_swift_iban": (payload.get("ifsc_swift_iban") or "").strip(),
            "credit_rating": (payload.get("credit_rating") or "").strip(),
            "risk_tier": (payload.get("risk_tier") or "LOW").upper(),
            "notes": (payload.get("notes") or "").strip(),
        }
        with self.connect() as conn:
            if cp_id:
                conn.execute(
                    """
                    UPDATE counterparties SET
                        name=:name, party_type=:party_type, kyc_id=:kyc_id, phone=:phone,
                        email=:email, address=:address, bank_account=:bank_account,
                        ifsc_swift_iban=:ifsc_swift_iban, credit_rating=:credit_rating,
                        risk_tier=:risk_tier, notes=:notes, updated_at=:updated_at
                    WHERE id=:id
                    """,
                    {**fields, "updated_at": now, "id": cp_id},
                )
                self._audit(conn, "COUNTERPARTY", cp_id, "UPDATE", f"Updated counterparty {name}")
                target_id = cp_id
            else:
                cur = conn.execute(
                    """
                    INSERT INTO counterparties(
                        name, party_type, kyc_id, phone, email, address, bank_account,
                        ifsc_swift_iban, credit_rating, risk_tier, notes, created_at, updated_at
                    ) VALUES (
                        :name, :party_type, :kyc_id, :phone, :email, :address, :bank_account,
                        :ifsc_swift_iban, :credit_rating, :risk_tier, :notes, :created_at, :updated_at
                    )
                    """,
                    {**fields, "created_at": now, "updated_at": now},
                )
                target_id = int(cur.lastrowid)
                self._audit(conn, "COUNTERPARTY", target_id, "CREATE", f"Added counterparty {name}")
            row = conn.execute("SELECT * FROM counterparties WHERE id = ?", (target_id,)).fetchone()
        return dict(row)

    def delete_counterparty(self, cp_id: int) -> None:
        with self.connect() as conn:
            row = conn.execute("SELECT name FROM counterparties WHERE id = ?", (cp_id,)).fetchone()
            if not row:
                raise ValueError("Counterparty not found.")
            conn.execute("DELETE FROM counterparties WHERE id = ?", (cp_id,))
            self._audit(conn, "COUNTERPARTY", cp_id, "DELETE", f"Deleted counterparty {row['name']}")

    # ------------------------------------------------------------------
    # Loans CRUD + Schedule Generation
    # ------------------------------------------------------------------
    def _next_loan_code(self, conn: sqlite3.Connection, direction: str) -> str:
        prefix = "BRW" if direction == "BORROWED" else "LNT"
        year = date.today().year
        rows = conn.execute(
            "SELECT loan_code FROM loans WHERE loan_code LIKE ?", (f"{prefix}-{year}-%",)
        ).fetchall()
        max_seq = 0
        for r in rows:
            try:
                seq = int(r["loan_code"].split("-")[-1])
                max_seq = max(max_seq, seq)
            except Exception:
                pass
        return f"{prefix}-{year}-{max_seq + 1:04d}"

    def _insert_schedule(
        self,
        conn: sqlite3.Connection,
        loan_id: int,
        sched_rows: List[Dict[str, Any]],
        today_str: str,
        mark_first_n_paid: int = 0,
    ) -> None:
        for idx, item in enumerate(sched_rows):
            is_paid = idx < mark_first_n_paid
            if is_paid:
                status = "PAID"
                paid_amt = item["installment_amount"]
                paid_date = item["due_date"]
            else:
                paid_amt = 0.0
                paid_date = ""
                if item["due_date"] < today_str:
                    status = "OVERDUE"
                elif item["due_date"] == today_str:
                    status = "DUE_TODAY"
                else:
                    status = "UPCOMING"
            conn.execute(
                """
                INSERT INTO schedule_installments(
                    loan_id, installment_no, due_date, opening_balance,
                    installment_amount, principal_component, interest_component,
                    closing_balance, paid_amount, paid_date, status
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    loan_id,
                    item["installment_no"],
                    item["due_date"],
                    item["opening_balance"],
                    item["installment_amount"],
                    item["principal_component"],
                    item["interest_component"],
                    item["closing_balance"],
                    paid_amt,
                    paid_date,
                    status,
                ),
            )

    def create_loan(self, payload: Dict[str, Any]) -> Dict[str, Any]:
        direction = (payload.get("direction") or "BORROWED").upper()
        if direction not in ("BORROWED", "LENT"):
            raise ValueError("Direction must be BORROWED or LENT.")
        title = (payload.get("title") or "").strip()
        if not title:
            raise ValueError("Loan title / description is required.")

        currency = (payload.get("currency") or "INR").upper()
        sanctioned = float(payload.get("sanctioned_amount") or 0)
        disbursed = float(payload.get("disbursed_amount") or sanctioned or 0)
        if disbursed <= 0 and sanctioned <= 0:
            raise ValueError("Sanctioned or disbursed amount must be greater than zero.")
        principal_base = disbursed if disbursed > 0 else sanctioned

        processing_fee = float(payload.get("processing_fee") or 0)
        other_charges = float(payload.get("other_charges") or 0)
        annual_rate = float(payload.get("interest_rate_annual") or 0)
        tenure_months = max(1, int(payload.get("tenure_months") or 12))
        frequency = (payload.get("repayment_frequency") or "MONTHLY").upper()
        interest_type = (payload.get("interest_type") or "REDUCING_BALANCE").upper()
        start_date_str = parse_iso_date(payload.get("start_date")).isoformat()
        first_emi_str = (
            parse_iso_date(payload.get("first_emi_date")).isoformat()
            if payload.get("first_emi_date")
            else None
        )
        emi_day = int(payload.get("emi_day") or parse_iso_date(first_emi_str or start_date_str).day)
        moratorium = int(payload.get("moratorium_months") or 0)
        emi_override = float(payload["emi_amount"]) if payload.get("emi_amount") else None
        already_paid_count = max(0, int(payload.get("already_paid_installments") or 0))
        day_count = (payload.get("day_count_convention") or "30_360").upper()

        sched_res = generate_amortization_schedule(
            principal=principal_base,
            annual_rate_pct=annual_rate,
            tenure_months=tenure_months,
            start_date_str=start_date_str,
            first_emi_date_str=first_emi_str,
            frequency=frequency,
            interest_type=interest_type,
            emi_override=emi_override,
            moratorium_months=moratorium,
            emi_day=emi_day,
            currency=currency,
            upfront_fees=processing_fee + other_charges,
            day_count_convention=day_count,
        )

        actual_first_emi = sched_res["schedule"][0]["due_date"] if sched_res["schedule"] else start_date_str
        maturity_date = sched_res["maturity_date"]
        calc_emi = sched_res["calculated_emi"]
        eff_apr = sched_res["effective_apr"]
        now = utc_now_iso()
        today_str = date.today().isoformat()

        with self.connect() as conn:
            cp_id = payload.get("counterparty_id")
            if not cp_id and payload.get("counterparty_name"):
                cp = self._find_or_create_cp_in_tx(
                    conn,
                    payload["counterparty_name"],
                    "BANK" if direction == "BORROWED" else "INDIVIDUAL",
                )
                cp_id = cp["id"]

            loan_code = (payload.get("loan_code") or "").strip() or self._next_loan_code(conn, direction)
            cur = conn.execute(
                """
                INSERT INTO loans(
                    loan_code, direction, category, title, counterparty_id, co_applicant_name,
                    currency, sanctioned_amount, disbursed_amount, processing_fee, other_charges,
                    interest_type, interest_rate_annual, rate_type, benchmark_name, benchmark_spread,
                    effective_apr, tenure_months, repayment_frequency, start_date, first_emi_date,
                    maturity_date, emi_day, emi_amount, moratorium_months, grace_period_days,
                    late_fee_pct, prepayment_penalty_pct, account_number, ifsc_swift_iban,
                    autopay_mandate, autopay_bank, collateral_type, collateral_value, collateral_notes,
                    tax_deductible, priority_rank, status, tags, notes, day_count_convention, created_at, updated_at
                ) VALUES (
                    ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?,
                    ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?
                )
                """,
                (
                    loan_code,
                    direction,
                    payload.get("category") or "Personal",
                    title,
                    cp_id,
                    (payload.get("co_applicant_name") or "").strip(),
                    currency,
                    sanctioned,
                    principal_base,
                    processing_fee,
                    other_charges,
                    interest_type,
                    annual_rate,
                    (payload.get("rate_type") or "FIXED").upper(),
                    (payload.get("benchmark_name") or "").strip(),
                    float(payload.get("benchmark_spread") or 0),
                    eff_apr,
                    tenure_months,
                    frequency,
                    start_date_str,
                    actual_first_emi,
                    maturity_date,
                    emi_day,
                    calc_emi,
                    moratorium,
                    int(payload.get("grace_period_days") or 3),
                    float(payload.get("late_fee_pct") or 2.0),
                    float(payload.get("prepayment_penalty_pct") or 0.0),
                    (payload.get("account_number") or "").strip(),
                    (payload.get("ifsc_swift_iban") or "").strip(),
                    (payload.get("autopay_mandate") or "MANUAL").upper(),
                    (payload.get("autopay_bank") or "").strip(),
                    (payload.get("collateral_type") or "UNSECURED").upper(),
                    float(payload.get("collateral_value") or 0),
                    (payload.get("collateral_notes") or "").strip(),
                    1 if payload.get("tax_deductible") else 0,
                    int(payload.get("priority_rank") or 3),
                    (payload.get("status") or "ACTIVE").upper(),
                    (payload.get("tags") or "").strip(),
                    (payload.get("notes") or "").strip(),
                    day_count,
                    now,
                    now,
                ),
            )
            loan_id = int(cur.lastrowid)
            mark_paid = min(already_paid_count, len(sched_res["schedule"]))
            self._insert_schedule(conn, loan_id, sched_res["schedule"], today_str, mark_paid)

            # Log historical reconciliation payments if already_paid_installments > 0
            if mark_paid > 0:
                hist_rows = conn.execute(
                    "SELECT * FROM schedule_installments WHERE loan_id = ? AND status = 'PAID' ORDER BY installment_no",
                    (loan_id,),
                ).fetchall()
                tot_p = sum(r["principal_component"] for r in hist_rows)
                tot_i = sum(r["interest_component"] for r in hist_rows)
                tot_a = sum(r["installment_amount"] for r in hist_rows)
                conn.execute(
                    """
                    INSERT INTO payments(
                        loan_id, installment_id, payment_date, amount, principal_paid, interest_paid,
                        penalty_paid, fee_paid, payment_type, payment_mode, reference_no, receipt_no,
                        notes, created_at
                    ) VALUES (?, NULL, ?, ?, ?, ?, 0, 0, 'EMI', 'HISTORICAL_SYNC', 'OPENING-SYNC', ?, ?, ?)
                    """,
                    (
                        loan_id,
                        hist_rows[-1]["due_date"],
                        float(q_money(tot_a, currency)),
                        float(q_money(tot_p, currency)),
                        float(q_money(tot_i, currency)),
                        f"SYNC-{loan_code}",
                        f"Opening historical sync for {mark_paid} prior paid installments",
                        now,
                    ),
                )
                if mark_paid == len(sched_res["schedule"]):
                    conn.execute("UPDATE loans SET status='CLOSED', updated_at=? WHERE id=?", (now, loan_id))

            self._audit(
                conn,
                "LOAN",
                loan_id,
                "CREATE",
                f"Created {direction} loan {loan_code} ({title}) for {currency} {principal_base:,.2f}",
                {"loan_code": loan_code, "direction": direction, "principal": principal_base},
            )
        return self.get_loan(loan_id)

    def _find_or_create_cp_in_tx(
        self, conn: sqlite3.Connection, name: str, party_type: str
    ) -> Dict[str, Any]:
        row = conn.execute(
            "SELECT * FROM counterparties WHERE LOWER(name) = LOWER(?)", (name.strip(),)
        ).fetchone()
        if row:
            return dict(row)
        now = utc_now_iso()
        cur = conn.execute(
            "INSERT INTO counterparties(name, party_type, created_at, updated_at) VALUES (?, ?, ?, ?)",
            (name.strip(), party_type, now, now),
        )
        return {"id": int(cur.lastrowid), "name": name.strip()}

    def update_loan(self, loan_id: int, payload: Dict[str, Any]) -> Dict[str, Any]:
        with self.connect() as conn:
            existing = conn.execute("SELECT * FROM loans WHERE id = ?", (loan_id,)).fetchone()
            if not existing:
                raise ValueError("Loan not found.")
            ex = dict(existing)

            editable = [
                "title", "category", "counterparty_id", "co_applicant_name", "account_number",
                "ifsc_swift_iban", "autopay_mandate", "autopay_bank", "collateral_type",
                "collateral_value", "collateral_notes", "tax_deductible", "priority_rank",
                "status", "tags", "notes", "grace_period_days", "late_fee_pct",
                "prepayment_penalty_pct", "rate_type", "benchmark_name", "benchmark_spread",
                "sanctioned_amount", "disbursed_amount", "processing_fee", "other_charges",
                "day_count_convention",
            ]
            updates: Dict[str, Any] = {}
            for field in editable:
                if field in payload:
                    val = payload[field]
                    if field == "tax_deductible":
                        val = 1 if val else 0
                    updates[field] = val
            if not updates.get("counterparty_id") and payload.get("counterparty_name"):
                cp = self._find_or_create_cp_in_tx(
                    conn,
                    payload["counterparty_name"],
                    "BANK" if ex["direction"] == "BORROWED" else "INDIVIDUAL",
                )
                updates["counterparty_id"] = cp["id"]

            if not updates and not payload.get("recalculate_schedule"):
                return self.get_loan(loan_id)

            updates["updated_at"] = utc_now_iso()
            set_clause = ", ".join(f"{k} = :{k}" for k in updates)
            updates["id"] = loan_id
            conn.execute(f"UPDATE loans SET {set_clause} WHERE id = :id", updates)

            # Optionally rebuild unpaid schedule if financial terms changed explicitly
            if payload.get("recalculate_schedule"):
                new_rate = float(payload.get("interest_rate_annual", ex["interest_rate_annual"]))
                new_tenure = int(payload.get("tenure_months", ex["tenure_months"]))
                new_freq = (payload.get("repayment_frequency", ex["repayment_frequency"])).upper()
                new_itype = (payload.get("interest_type", ex["interest_type"])).upper()
                new_start = payload.get("start_date") or ex["start_date"]
                new_first = payload.get("first_emi_date") or ex["first_emi_date"]
                new_emi_ovr = float(payload["emi_amount"]) if payload.get("emi_amount") else None
                new_disb = float(payload.get("disbursed_amount") or ex["disbursed_amount"])
                new_dcc = (payload.get("day_count_convention") or ex.get("day_count_convention") or "30_360").upper()

                paid_rows = conn.execute(
                    "SELECT COUNT(*) AS cnt FROM payments WHERE loan_id = ?", (loan_id,)
                ).fetchone()
                if paid_rows["cnt"] == 0:
                    sched_res = generate_amortization_schedule(
                        principal=new_disb,
                        annual_rate_pct=new_rate,
                        tenure_months=new_tenure,
                        start_date_str=new_start,
                        first_emi_date_str=new_first,
                        frequency=new_freq,
                        interest_type=new_itype,
                        emi_override=new_emi_ovr,
                        moratorium_months=int(payload.get("moratorium_months") or ex["moratorium_months"] or 0),
                        emi_day=int(payload.get("emi_day") or ex["emi_day"] or 5),
                        currency=ex["currency"],
                        day_count_convention=new_dcc,
                    )
                    actual_first = sched_res["schedule"][0]["due_date"] if sched_res["schedule"] else new_first
                    conn.execute("DELETE FROM schedule_installments WHERE loan_id = ?", (loan_id,))
                    self._insert_schedule(conn, loan_id, sched_res["schedule"], date.today().isoformat())
                    conn.execute(
                        """
                        UPDATE loans SET interest_rate_annual=?, tenure_months=?, repayment_frequency=?,
                            interest_type=?, start_date=?, first_emi_date=?, maturity_date=?,
                            emi_amount=?, effective_apr=?, day_count_convention=?, updated_at=?
                        WHERE id=?
                        """,
                        (
                            new_rate,
                            new_tenure,
                            new_freq,
                            new_itype,
                            new_start,
                            actual_first,
                            sched_res["maturity_date"],
                            sched_res["calculated_emi"],
                            sched_res["effective_apr"],
                            new_dcc,
                            utc_now_iso(),
                            loan_id,
                        ),
                    )
                elif abs(new_rate - float(ex["interest_rate_annual"])) > 0.001:
                    conn.execute(
                        "UPDATE loans SET interest_rate_annual=?, updated_at=? WHERE id=?",
                        (new_rate, utc_now_iso(), loan_id),
                    )
                    refreshed = self._enrich_loans(
                        conn, [conn.execute("SELECT * FROM loans WHERE id=?", (loan_id,)).fetchone()]
                    )[0]
                    self._recalc_unpaid_schedule(
                        conn, refreshed, float(refreshed["outstanding_principal"]), recalc_mode="REDUCE_EMI", new_rate=new_rate
                    )
            self._audit(conn, "LOAN", loan_id, "UPDATE", f"Updated loan {ex['loan_code']}")
        return self.get_loan(loan_id)

    def delete_loan(self, loan_id: int) -> None:
        with self.connect() as conn:
            loan = conn.execute("SELECT loan_code, title FROM loans WHERE id = ?", (loan_id,)).fetchone()
            if not loan:
                raise ValueError("Loan not found.")
            docs = conn.execute(
                "SELECT stored_relpath FROM documents WHERE loan_id = ?", (loan_id,)
            ).fetchall()
            conn.execute("DELETE FROM loans WHERE id = ?", (loan_id,))
            self._audit(
                conn,
                "LOAN",
                loan_id,
                "DELETE",
                f"Deleted loan {loan['loan_code']} ({loan['title']})",
            )
        for d in docs:
            p = self.data_dir / d["stored_relpath"]
            if p.exists():
                try:
                    p.unlink()
                except OSError:
                    pass

    def _enrich_loans(self, conn: sqlite3.Connection, rows: List[sqlite3.Row]) -> List[Dict[str, Any]]:
        if not rows:
            return []
        settings = self.get_settings()
        base_currency = settings["base_currency"]
        fx_rates = settings["fx_rates"]
        base_fx = float(fx_rates.get(base_currency, 1.0) or 1.0)
        today_str = date.today().isoformat()

        loan_ids = [r["id"] for r in rows]
        placeholders = ",".join("?" for _ in loan_ids)

        pay_agg: Dict[int, Dict[str, float]] = {}
        for pr in conn.execute(
            f"""
            SELECT loan_id,
                   COALESCE(SUM(principal_paid), 0) AS prin_paid,
                   COALESCE(SUM(interest_paid), 0) AS int_paid,
                   COALESCE(SUM(penalty_paid), 0) AS pen_paid,
                   COALESCE(SUM(fee_paid), 0) AS fee_paid,
                   COALESCE(SUM(amount), 0) AS tot_paid,
                   COUNT(*) AS pay_count,
                   MAX(payment_date) AS last_pay_date
            FROM payments
            WHERE loan_id IN ({placeholders})
            GROUP BY loan_id
            """,
            loan_ids,
        ).fetchall():
            pay_agg[pr["loan_id"]] = dict(pr)

        sched_by_loan: Dict[int, List[Dict[str, Any]]] = {}
        for sr in conn.execute(
            f"SELECT * FROM schedule_installments WHERE loan_id IN ({placeholders}) ORDER BY installment_no ASC",
            loan_ids,
        ).fetchall():
            sched_by_loan.setdefault(sr["loan_id"], []).append(dict(sr))

        doc_counts: Dict[int, int] = {}
        for dr in conn.execute(
            f"SELECT loan_id, COUNT(*) AS cnt FROM documents WHERE loan_id IN ({placeholders}) GROUP BY loan_id",
            loan_ids,
        ).fetchall():
            doc_counts[dr["loan_id"]] = dr["cnt"]

        enriched: List[Dict[str, Any]] = []
        for r in rows:
            item = dict(r)
            lid = item["id"]
            curr = item["currency"] or "INR"
            principal_base = float(item["disbursed_amount"] or item["sanctioned_amount"] or 0)
            p_stats = pay_agg.get(lid, {})
            prin_paid = float(p_stats.get("prin_paid", 0.0))
            int_paid = float(p_stats.get("int_paid", 0.0))
            pen_paid = float(p_stats.get("pen_paid", 0.0))
            tot_paid = float(p_stats.get("tot_paid", 0.0))

            outstanding = float(q_money(max(0.0, principal_base - prin_paid), curr))
            repaid_pct = round(min(100.0, (prin_paid / principal_base * 100.0)) if principal_base > 0 else 0.0, 1)

            sched = sched_by_loan.get(lid, [])
            paid_inst = 0
            rem_inst = 0
            overdue_cnt = 0
            overdue_amt = 0.0
            max_overdue_days = 0
            next_due_date = ""
            next_due_amount = 0.0
            remaining_interest_proj = 0.0

            for inst in sched:
                st = inst["status"]
                if st in ("PAID", "WAIVED", "PREPAID"):
                    paid_inst += 1
                    continue
                rem_inst += 1
                rem_for_inst = max(0.0, float(inst["installment_amount"]) - float(inst["paid_amount"]))
                rem_int_part = max(0.0, float(inst["interest_component"]) - max(0.0, float(inst["paid_amount"]) - float(inst["principal_component"])))
                remaining_interest_proj += float(inst["interest_component"])
                if not next_due_date:
                    next_due_date = inst["due_date"]
                    next_due_amount = round(rem_for_inst, 2)
                if inst["due_date"] < today_str and item["status"] not in ("CLOSED", "FORECLOSED", "WRITTEN_OFF"):
                    overdue_cnt += 1
                    overdue_amt += rem_for_inst
                    d_diff = (date.today() - parse_iso_date(inst["due_date"])).days
                    max_overdue_days = max(max_overdue_days, d_diff)

            eff_status = item["status"]
            if outstanding <= 0.01 and eff_status not in ("FORECLOSED", "WRITTEN_OFF"):
                eff_status = "CLOSED"
            elif overdue_cnt > 0 and eff_status == "ACTIVE":
                eff_status = "OVERDUE"

            c_fx = float(fx_rates.get(curr, 1.0) or 1.0)
            to_base = lambda x: round(float(x) * c_fx / base_fx, 2)

            item.update({
                "principal_base": round(principal_base, 2),
                "total_principal_paid": round(prin_paid, 2),
                "total_interest_paid": round(int_paid, 2),
                "total_penalty_paid": round(pen_paid, 2),
                "total_paid": round(tot_paid, 2),
                "outstanding_principal": outstanding,
                "remaining_interest_projected": round(remaining_interest_proj, 2),
                "repaid_pct": repaid_pct,
                "total_installments": len(sched),
                "paid_installments": paid_inst,
                "remaining_installments": rem_inst,
                "next_due_date": next_due_date,
                "next_due_amount": next_due_amount,
                "overdue_count": overdue_cnt,
                "overdue_amount": round(overdue_amt, 2),
                "max_overdue_days": max_overdue_days,
                "effective_status": eff_status,
                "payment_count": int(p_stats.get("pay_count", 0)),
                "last_payment_date": p_stats.get("last_pay_date") or "",
                "document_count": doc_counts.get(lid, 0),
                "base_currency": base_currency,
                "base_currency_outstanding": to_base(outstanding),
                "base_currency_emi": to_base(item["emi_amount"]),
                "base_currency_principal": to_base(principal_base),
                "base_currency_overdue": to_base(overdue_amt),
            })
            enriched.append(item)
        return enriched

    def list_loans(self, filters: Optional[Dict[str, str]] = None) -> List[Dict[str, Any]]:
        f = filters or {}
        clauses = ["1=1"]
        params: List[Any] = []
        if f.get("direction") and f["direction"] != "ALL":
            clauses.append("l.direction = ?")
            params.append(f["direction"].upper())
        if f.get("category") and f["category"] != "ALL":
            clauses.append("l.category = ?")
            params.append(f["category"])
        if f.get("currency") and f["currency"] != "ALL":
            clauses.append("l.currency = ?")
            params.append(f["currency"].upper())
        if f.get("counterparty_id"):
            clauses.append("l.counterparty_id = ?")
            params.append(int(f["counterparty_id"]))

        sql = f"""
            SELECT l.*,
                   COALESCE(c.name, 'Unassigned') AS counterparty_name,
                   COALESCE(c.party_type, '') AS counterparty_type,
                   COALESCE(c.phone, '') AS counterparty_phone,
                   COALESCE(c.email, '') AS counterparty_email
            FROM loans l
            LEFT JOIN counterparties c ON c.id = l.counterparty_id
            WHERE {' AND '.join(clauses)}
            ORDER BY l.created_at DESC, l.id DESC
        """
        with self.connect() as conn:
            rows = conn.execute(sql, params).fetchall()
            items = self._enrich_loans(conn, rows)

        st_filter = (f.get("status") or "").upper()
        if st_filter and st_filter != "ALL":
            if st_filter == "ACTIVE_ALL":
                items = [x for x in items if x["effective_status"] in ("ACTIVE", "OVERDUE")]
            else:
                items = [x for x in items if x["effective_status"] == st_filter]

        q = (f.get("q") or "").strip().lower()
        if q:
            items = [
                x for x in items
                if q in x["title"].lower()
                or q in x["loan_code"].lower()
                or q in x["counterparty_name"].lower()
                or q in (x.get("account_number") or "").lower()
                or q in (x.get("category") or "").lower()
                or q in (x.get("tags") or "").lower()
                or q in (x.get("notes") or "").lower()
            ]
        return items

    def get_loan(self, loan_id: int) -> Dict[str, Any]:
        with self.connect() as conn:
            rows = conn.execute(
                """
                SELECT l.*,
                       COALESCE(c.name, 'Unassigned') AS counterparty_name,
                       COALESCE(c.party_type, '') AS counterparty_type,
                       COALESCE(c.phone, '') AS counterparty_phone,
                       COALESCE(c.email, '') AS counterparty_email,
                       COALESCE(c.kyc_id, '') AS counterparty_kyc
                FROM loans l
                LEFT JOIN counterparties c ON c.id = l.counterparty_id
                WHERE l.id = ?
                """,
                (loan_id,),
            ).fetchall()
            if not rows:
                raise ValueError("Loan not found.")
            loan = self._enrich_loans(conn, rows)[0]
            loan["schedule"] = [
                dict(r)
                for r in conn.execute(
                    "SELECT * FROM schedule_installments WHERE loan_id = ? ORDER BY installment_no ASC",
                    (loan_id,),
                ).fetchall()
            ]
            loan["payments"] = [
                dict(r)
                for r in conn.execute(
                    "SELECT * FROM payments WHERE loan_id = ? ORDER BY payment_date DESC, id DESC",
                    (loan_id,),
                ).fetchall()
            ]
            loan["rate_revisions"] = [
                dict(r)
                for r in conn.execute(
                    "SELECT * FROM rate_revisions WHERE loan_id = ? ORDER BY effective_date DESC, id DESC",
                    (loan_id,),
                ).fetchall()
            ]
            loan["documents"] = [
                dict(r)
                for r in conn.execute(
                    "SELECT * FROM documents WHERE loan_id = ? ORDER BY uploaded_at DESC, id DESC",
                    (loan_id,),
                ).fetchall()
            ]
            loan["reminders"] = [
                dict(r)
                for r in conn.execute(
                    "SELECT * FROM reminders WHERE loan_id = ? ORDER BY is_done ASC, due_date ASC",
                    (loan_id,),
                ).fetchall()
            ]
            loan["audit_logs"] = [
                dict(r)
                for r in conn.execute(
                    "SELECT * FROM audit_log WHERE entity_type='LOAN' AND entity_id = ? ORDER BY id DESC LIMIT 40",
                    (loan_id,),
                ).fetchall()
            ]
        return loan

    # ------------------------------------------------------------------
    # Payments, Allocation, Re-Amortization & Reversal
    # ------------------------------------------------------------------
    def _recalc_unpaid_schedule(
        self,
        conn: sqlite3.Connection,
        loan: Dict[str, Any],
        outstanding_principal: float,
        recalc_mode: str = "REDUCE_TENURE",
        new_rate: Optional[float] = None,
    ) -> None:
        loan_id = loan["id"]
        curr = loan["currency"]
        unpaid = conn.execute(
            """
            SELECT * FROM schedule_installments
            WHERE loan_id = ? AND status NOT IN ('PAID', 'WAIVED', 'PREPAID')
            ORDER BY installment_no ASC
            """,
            (loan_id,),
        ).fetchall()

        if outstanding_principal <= 0.01:
            conn.execute(
                """
                UPDATE schedule_installments
                SET status = 'PREPAID', closing_balance = 0
                WHERE loan_id = ? AND status NOT IN ('PAID', 'WAIVED')
                """,
                (loan_id,),
            )
            return

        if not unpaid:
            return

        next_inst_no = unpaid[0]["installment_no"]
        next_due = unpaid[0]["due_date"]
        rem_months_equiv = max(1, len(unpaid))
        freq = (loan["repayment_frequency"] or "MONTHLY").upper()
        if freq == "QUARTERLY":
            rem_months_equiv = len(unpaid) * 3
        elif freq == "BIWEEKLY":
            rem_months_equiv = max(1, round(len(unpaid) * 12 / 26))
        elif freq == "WEEKLY":
            rem_months_equiv = max(1, round(len(unpaid) * 12 / 52))

        rate_val = float(new_rate if new_rate is not None else loan["interest_rate_annual"])
        emi_override = float(loan["emi_amount"]) if recalc_mode == "REDUCE_TENURE" and loan["emi_amount"] > 0 else None

        res = generate_amortization_schedule(
            principal=outstanding_principal,
            annual_rate_pct=rate_val,
            tenure_months=rem_months_equiv,
            start_date_str=next_due,
            first_emi_date_str=next_due,
            frequency=freq,
            interest_type=loan["interest_type"],
            emi_override=emi_override,
            moratorium_months=0,
            emi_day=loan["emi_day"],
            currency=curr,
            start_installment_no=next_inst_no,
            day_count_convention=loan.get("day_count_convention") or "30_360",
        )

        conn.execute(
            "DELETE FROM schedule_installments WHERE loan_id = ? AND status NOT IN ('PAID', 'WAIVED', 'PREPAID')",
            (loan_id,),
        )
        self._insert_schedule(conn, loan_id, res["schedule"], date.today().isoformat())
        conn.execute(
            "UPDATE loans SET maturity_date = ?, emi_amount = ?, updated_at = ? WHERE id = ?",
            (res["maturity_date"], res["calculated_emi"], utc_now_iso(), loan_id),
        )

    def record_payment(self, loan_id: int, payload: Dict[str, Any]) -> Dict[str, Any]:
        loan = self.get_loan(loan_id)
        curr = loan["currency"]
        amount = float(q_money(payload.get("amount") or 0, curr))
        if amount <= 0:
            raise ValueError("Payment amount must be greater than zero.")

        pay_date = parse_iso_date(payload.get("payment_date")).isoformat()
        pay_type = (payload.get("payment_type") or "EMI").upper()
        pay_mode = (payload.get("payment_mode") or "NEFT_RTGS").upper()
        ref_no = (payload.get("reference_no") or "").strip()
        notes = (payload.get("notes") or "").strip()
        penalty_paid = float(q_money(payload.get("penalty_paid") or 0, curr))
        fee_paid = float(q_money(payload.get("fee_paid") or 0, curr))
        installment_id = payload.get("installment_id")
        recalc_mode = (payload.get("recalc_mode") or "REDUCE_TENURE").upper()
        now = utc_now_iso()
        receipt_no = (payload.get("receipt_no") or "").strip() or f"RCP-{loan['loan_code']}-{secrets.token_hex(3).upper()}"

        outstanding = float(loan["outstanding_principal"])

        with self.connect() as conn:
            if pay_type == "PENALTY":
                prin_paid = 0.0
                int_paid = 0.0
                pen = penalty_paid if penalty_paid > 0 else amount
                cur = conn.execute(
                    """
                    INSERT INTO payments(
                        loan_id, installment_id, payment_date, amount, principal_paid, interest_paid,
                        penalty_paid, fee_paid, payment_type, payment_mode, reference_no, receipt_no,
                        notes, created_at
                    ) VALUES (?, NULL, ?, ?, 0, 0, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (loan_id, pay_date, amount, pen, fee_paid, pay_type, pay_mode, ref_no, receipt_no, notes, now),
                )
                pay_id = int(cur.lastrowid)
            elif pay_type in ("PART_PREPAYMENT", "FORECLOSURE"):
                net_towards_loan = max(0.0, amount - penalty_paid - fee_paid)
                if pay_type == "FORECLOSURE":
                    prin_paid = min(outstanding, float(payload.get("principal_paid") or outstanding))
                    int_paid = max(0.0, round(net_towards_loan - prin_paid, 2))
                else:
                    int_paid = float(q_money(payload.get("interest_paid") or 0, curr))
                    prin_paid = min(outstanding, max(0.0, float(q_money(net_towards_loan - int_paid, curr))))

                cur = conn.execute(
                    """
                    INSERT INTO payments(
                        loan_id, installment_id, payment_date, amount, principal_paid, interest_paid,
                        penalty_paid, fee_paid, payment_type, payment_mode, reference_no, receipt_no,
                        notes, created_at
                    ) VALUES (?, NULL, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        loan_id, pay_date, amount, prin_paid, int_paid, penalty_paid, fee_paid,
                        pay_type, pay_mode, ref_no, receipt_no, notes, now,
                    ),
                )
                pay_id = int(cur.lastrowid)
                new_out = max(0.0, round(outstanding - prin_paid, 2))
                self._recalc_unpaid_schedule(conn, loan, new_out, recalc_mode=recalc_mode)
                if new_out <= 0.01:
                    new_st = "FORECLOSED" if pay_type == "FORECLOSURE" else "CLOSED"
                    conn.execute("UPDATE loans SET status=?, updated_at=? WHERE id=?", (new_st, now, loan_id))
            else:
                # Standard EMI / Partial / Multi-EMI allocation
                alloc_pool = max(0.0, amount - penalty_paid - fee_paid)
                if installment_id:
                    target_rows = conn.execute(
                        "SELECT * FROM schedule_installments WHERE loan_id=? AND id=?",
                        (loan_id, int(installment_id)),
                    ).fetchall()
                    extra_rows = conn.execute(
                        """
                        SELECT * FROM schedule_installments
                        WHERE loan_id=? AND id != ? AND status NOT IN ('PAID','WAIVED','PREPAID')
                        ORDER BY installment_no ASC
                        """,
                        (loan_id, int(installment_id)),
                    ).fetchall()
                    candidates = list(target_rows) + list(extra_rows)
                else:
                    candidates = conn.execute(
                        """
                        SELECT * FROM schedule_installments
                        WHERE loan_id=? AND status NOT IN ('PAID','WAIVED','PREPAID')
                        ORDER BY installment_no ASC
                        """,
                        (loan_id,),
                    ).fetchall()

                prin_paid = 0.0
                int_paid = 0.0
                rem = alloc_pool
                first_inst_id = candidates[0]["id"] if candidates else None

                for inst in candidates:
                    if rem <= 0.009:
                        break
                    inst_amt = float(inst["installment_amount"])
                    already = float(inst["paid_amount"])
                    needed = max(0.0, round(inst_amt - already, 2))
                    if needed <= 0.009:
                        continue
                    apply_amt = min(rem, needed)
                    # Proportional / interest-first split for the remaining part of this installment
                    int_comp = float(inst["interest_component"])
                    already_int = min(already, int_comp)
                    rem_int_due = max(0.0, round(int_comp - already_int, 2))
                    int_take = min(apply_amt, rem_int_due)
                    prin_take = round(apply_amt - int_take, 2)

                    int_paid += int_take
                    prin_paid += prin_take
                    new_paid = round(already + apply_amt, 2)
                    new_st = "PAID" if new_paid + 0.01 >= inst_amt else "PARTIAL"
                    conn.execute(
                        "UPDATE schedule_installments SET paid_amount=?, paid_date=?, status=? WHERE id=?",
                        (new_paid, pay_date, new_st, inst["id"]),
                    )
                    rem = round(rem - apply_amt, 2)

                # Any leftover beyond all remaining scheduled installments goes to principal
                if rem > 0.009:
                    extra_p = min(max(0.0, outstanding - prin_paid), rem)
                    prin_paid += extra_p

                prin_paid = float(q_money(prin_paid, curr))
                int_paid = float(q_money(int_paid, curr))

                cur = conn.execute(
                    """
                    INSERT INTO payments(
                        loan_id, installment_id, payment_date, amount, principal_paid, interest_paid,
                        penalty_paid, fee_paid, payment_type, payment_mode, reference_no, receipt_no,
                        notes, created_at
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        loan_id, first_inst_id, pay_date, amount, prin_paid, int_paid,
                        penalty_paid, fee_paid, pay_type, pay_mode, ref_no, receipt_no, notes, now,
                    ),
                )
                pay_id = int(cur.lastrowid)
                if outstanding - prin_paid <= 0.01:
                    conn.execute("UPDATE loans SET status='CLOSED', updated_at=? WHERE id=?", (now, loan_id))

            self._audit(
                conn,
                "LOAN",
                loan_id,
                "PAYMENT",
                f"Recorded {pay_type} payment of {curr} {amount:,.2f} (Receipt {receipt_no})",
                {"payment_id": pay_id, "amount": amount, "principal": prin_paid, "interest": int_paid},
            )
        return {"payment_id": pay_id, "receipt_no": receipt_no, "loan": self.get_loan(loan_id)}

    def delete_payment(self, payment_id: int) -> Dict[str, Any]:
        with self.connect() as conn:
            pay = conn.execute("SELECT * FROM payments WHERE id = ?", (payment_id,)).fetchone()
            if not pay:
                raise ValueError("Payment record not found.")
            loan_id = pay["loan_id"]
            loan_row = conn.execute("SELECT * FROM loans WHERE id = ?", (loan_id,)).fetchone()
            conn.execute("DELETE FROM payments WHERE id = ?", (payment_id,))

            # Recompute installment statuses cleanly from remaining payments
            remaining_pays = conn.execute(
                "SELECT * FROM payments WHERE loan_id = ? ORDER BY payment_date ASC, id ASC",
                (loan_id,),
            ).fetchall()

            # If a prepayment/foreclosure was reversed or remains, rebuild base schedule first for exact parity
            if pay["payment_type"] in ("PART_PREPAYMENT", "FORECLOSURE") or any(
                p["payment_type"] in ("PART_PREPAYMENT", "FORECLOSURE") for p in remaining_pays
            ):
                principal_base = float(loan_row["disbursed_amount"] or loan_row["sanctioned_amount"] or 0)
                base_sched = generate_amortization_schedule(
                    principal=principal_base,
                    annual_rate_pct=float(loan_row["interest_rate_annual"]),
                    tenure_months=int(loan_row["tenure_months"]),
                    start_date_str=loan_row["start_date"],
                    first_emi_date_str=loan_row["first_emi_date"],
                    frequency=loan_row["repayment_frequency"],
                    interest_type=loan_row["interest_type"],
                    moratorium_months=int(loan_row["moratorium_months"] or 0),
                    emi_day=int(loan_row["emi_day"] or 5),
                    currency=loan_row["currency"],
                    day_count_convention=loan_row["day_count_convention"] if "day_count_convention" in loan_row.keys() else "30_360",
                )
                conn.execute("DELETE FROM schedule_installments WHERE loan_id = ?", (loan_id,))
                self._insert_schedule(conn, loan_id, base_sched["schedule"], date.today().isoformat())
                conn.execute(
                    "UPDATE loans SET maturity_date=?, emi_amount=?, updated_at=? WHERE id=?",
                    (base_sched["maturity_date"], base_sched["calculated_emi"], utc_now_iso(), loan_id),
                )

            sched_rows = conn.execute(
                "SELECT * FROM schedule_installments WHERE loan_id = ? ORDER BY installment_no ASC",
                (loan_id,),
            ).fetchall()
            today_str = date.today().isoformat()
            for sr in sched_rows:
                base_st = "OVERDUE" if sr["due_date"] < today_str else ("DUE_TODAY" if sr["due_date"] == today_str else "UPCOMING")
                conn.execute(
                    "UPDATE schedule_installments SET paid_amount=0, paid_date='', status=? WHERE id=?",
                    (base_st, sr["id"]),
                )

            # Re-apply only EMI payments to installments, then handle any remaining PART_PREPAYMENTs
            emi_pays = [p for p in remaining_pays if p["payment_type"] == "EMI"]
            total_emi_paid = sum(float(p["principal_paid"]) + float(p["interest_paid"]) for p in emi_pays)
            last_emi_date = emi_pays[-1]["payment_date"] if emi_pays else ""
            rem = total_emi_paid
            for sr in sched_rows:
                if rem <= 0.009:
                    break
                inst_amt = float(sr["installment_amount"])
                take = min(rem, inst_amt)
                new_st = "PAID" if take + 0.01 >= inst_amt else "PARTIAL"
                conn.execute(
                    "UPDATE schedule_installments SET paid_amount=?, paid_date=?, status=? WHERE id=?",
                    (round(take, 2), last_emi_date, new_st, sr["id"]),
                )
                rem = round(rem - take, 2)

            conn.execute(
                "UPDATE loans SET status='ACTIVE', updated_at=? WHERE id=? AND status IN ('CLOSED','FORECLOSED')",
                (utc_now_iso(), loan_id),
            )
            if any(p["payment_type"] == "PART_PREPAYMENT" for p in remaining_pays):
                principal_base = float(loan_row["disbursed_amount"] or loan_row["sanctioned_amount"] or 0)
                paid_p = sum(float(p["principal_paid"]) for p in remaining_pays)
                rem_out = max(0.0, round(principal_base - paid_p, 2))
                refreshed = dict(conn.execute("SELECT * FROM loans WHERE id = ?", (loan_id,)).fetchone())
                self._recalc_unpaid_schedule(conn, refreshed, rem_out, recalc_mode="REDUCE_TENURE")
            self._audit(
                conn,
                "LOAN",
                loan_id,
                "PAYMENT_REVERSED",
                f"Reversed payment {pay['receipt_no']} ({loan_row['currency']} {pay['amount']:,.2f})",
            )
        return self.get_loan(loan_id)

    # ------------------------------------------------------------------
    # Floating Rate Revisions
    # ------------------------------------------------------------------
    def revise_rate(self, loan_id: int, payload: Dict[str, Any]) -> Dict[str, Any]:
        loan = self.get_loan(loan_id)
        new_rate = float(payload.get("new_rate") if payload.get("new_rate") is not None else loan["interest_rate_annual"])
        effective_date = parse_iso_date(payload.get("effective_date")).isoformat()
        recalc_mode = (payload.get("recalc_mode") or "REDUCE_EMI").upper()
        benchmark = (payload.get("benchmark_name") or loan.get("benchmark_name") or "").strip()
        reason = (payload.get("reason") or "").strip()
        now = utc_now_iso()

        with self.connect() as conn:
            conn.execute(
                """
                INSERT INTO rate_revisions(
                    loan_id, effective_date, old_rate, new_rate, benchmark_name, recalc_mode, reason, created_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (loan_id, effective_date, loan["interest_rate_annual"], new_rate, benchmark, recalc_mode, reason, now),
            )
            conn.execute(
                "UPDATE loans SET interest_rate_annual=?, benchmark_name=?, updated_at=? WHERE id=?",
                (new_rate, benchmark, now, loan_id),
            )
            self._recalc_unpaid_schedule(
                conn, loan, float(loan["outstanding_principal"]), recalc_mode=recalc_mode, new_rate=new_rate
            )
            self._audit(
                conn,
                "LOAN",
                loan_id,
                "RATE_REVISION",
                f"Revised interest rate {loan['interest_rate_annual']}% -> {new_rate}% ({recalc_mode})",
            )
        return self.get_loan(loan_id)

    def restructure_loan(self, loan_id: int, payload: Dict[str, Any]) -> Dict[str, Any]:
        """Restructure / modify an active or overdue loan (tenure extension, rate change, waiver, status)."""
        loan = self.get_loan(loan_id)
        curr = loan["currency"]
        new_rate = float(payload.get("new_rate") if payload.get("new_rate") not in (None, "") else loan["interest_rate_annual"])
        extend_periods = int(payload.get("extend_periods") or 0)
        waiver_amt = max(0.0, float(payload.get("waiver_amount") or 0))
        new_status = (payload.get("new_status") or "RESTRUCTURED").upper()
        reason = (payload.get("reason") or "Customer loan modification / restructuring").strip()
        now = utc_now_iso()

        outstanding = float(loan["outstanding_principal"])
        if waiver_amt > 0 and outstanding > 0:
            waive_prin = min(outstanding, waiver_amt)
            outstanding = max(0.0, round(outstanding - waive_prin, 2))
        else:
            waive_prin = 0.0

        with self.connect() as conn:
            if waive_prin > 0:
                conn.execute(
                    """
                    INSERT INTO payments(
                        loan_id, installment_id, payment_date, amount, principal_paid, interest_paid,
                        penalty_paid, fee_paid, payment_type, payment_mode, reference_no, receipt_no,
                        notes, created_at
                    ) VALUES (?, NULL, ?, ?, ?, 0, 0, 0, 'WAIVER', 'RESTRUCTURE', 'WAIVER-ADJ', ?, ?, ?)
                    """,
                    (
                        loan_id,
                        date.today().isoformat(),
                        waive_prin,
                        waive_prin,
                        f"WVR-{loan['loan_code']}-{secrets.token_hex(2).upper()}",
                        f"Principal waiver during restructure: {reason}",
                        now,
                    ),
                )

            unpaid = conn.execute(
                """
                SELECT * FROM schedule_installments
                WHERE loan_id = ? AND status NOT IN ('PAID', 'WAIVED', 'PREPAID')
                ORDER BY installment_no ASC
                """,
                (loan_id,),
            ).fetchall()

            if new_status == "WRITTEN_OFF" or outstanding <= 0.01:
                conn.execute(
                    "UPDATE schedule_installments SET status='WAIVED' WHERE loan_id=? AND status NOT IN ('PAID','PREPAID')",
                    (loan_id,),
                )
                final_st = "CLOSED" if outstanding <= 0.01 and new_status != "WRITTEN_OFF" else new_status
                conn.execute(
                    "UPDATE loans SET status=?, restructure_notes=?, updated_at=? WHERE id=?",
                    (final_st, reason, now, loan_id),
                )
            else:
                target_n = max(1, len(unpaid) + extend_periods)
                next_inst_no = unpaid[0]["installment_no"] if unpaid else (loan["total_installments"] + 1)
                next_due = unpaid[0]["due_date"] if unpaid else date.today().isoformat()
                freq = (loan["repayment_frequency"] or "MONTHLY").upper()
                months_eq = target_n * 3 if freq == "QUARTERLY" else (
                    max(1, round(target_n * 12 / 26)) if freq == "BIWEEKLY" else (
                        max(1, round(target_n * 12 / 52)) if freq == "WEEKLY" else target_n
                    )
                )
                res = generate_amortization_schedule(
                    principal=outstanding,
                    annual_rate_pct=new_rate,
                    tenure_months=months_eq,
                    start_date_str=next_due,
                    first_emi_date_str=next_due,
                    frequency=freq,
                    interest_type=loan["interest_type"],
                    emi_override=None,
                    moratorium_months=int(payload.get("moratorium_months") or 0),
                    emi_day=loan["emi_day"],
                    currency=curr,
                    start_installment_no=next_inst_no,
                    day_count_convention=loan.get("day_count_convention") or "30_360",
                )
                conn.execute(
                    "DELETE FROM schedule_installments WHERE loan_id = ? AND status NOT IN ('PAID', 'WAIVED', 'PREPAID')",
                    (loan_id,),
                )
                self._insert_schedule(conn, loan_id, res["schedule"], date.today().isoformat())
                conn.execute(
                    """
                    UPDATE loans
                    SET interest_rate_annual=?, emi_amount=?, maturity_date=?, tenure_months=?,
                        status=?, restructure_notes=?, updated_at=?
                    WHERE id=?
                    """,
                    (
                        new_rate,
                        res["calculated_emi"],
                        res["maturity_date"],
                        loan["paid_installments"] + len(res["schedule"]),
                        new_status,
                        reason,
                        now,
                        loan_id,
                    ),
                )

            self._audit(
                conn,
                "LOAN",
                loan_id,
                "RESTRUCTURE",
                f"Restructured {loan['loan_code']}: rate {new_rate}%, ext +{extend_periods}, waiver {curr} {waive_prin:,.2f}, status {new_status}",
                {"reason": reason},
            )
        return self.get_loan(loan_id)

    # ------------------------------------------------------------------
    # Document Vault
    # ------------------------------------------------------------------
    def add_document(
        self,
        loan_id: int,
        title: str,
        doc_type: str,
        original_filename: str,
        file_bytes: bytes,
        mime_type: str = "application/octet-stream",
        expiry_date: str = "",
        notes: str = "",
    ) -> Dict[str, Any]:
        loan = self.get_loan(loan_id)
        safe_name = "".join(ch if ch.isalnum() or ch in "._-" else "_" for ch in (original_filename or "doc.bin"))
        unique_name = f"{datetime.now().strftime('%Y%m%d%H%M%S')}_{secrets.token_hex(3)}_{safe_name}"
        loan_folder = self.docs_dir / loan["loan_code"]
        loan_folder.mkdir(parents=True, exist_ok=True)
        dest = loan_folder / unique_name
        dest.write_bytes(file_bytes)
        rel_path = dest.relative_to(self.data_dir).as_posix()
        sha = hashlib.sha256(file_bytes).hexdigest()
        now = utc_now_iso()

        with self.connect() as conn:
            cur = conn.execute(
                """
                INSERT INTO documents(
                    loan_id, title, doc_type, original_filename, stored_relpath,
                    mime_type, file_size, sha256, expiry_date, notes, uploaded_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    loan_id,
                    title or original_filename,
                    (doc_type or "AGREEMENT").upper(),
                    original_filename,
                    rel_path,
                    mime_type,
                    len(file_bytes),
                    sha,
                    expiry_date,
                    notes,
                    now,
                ),
            )
            doc_id = int(cur.lastrowid)
            self._audit(
                conn,
                "LOAN",
                loan_id,
                "UPLOAD_DOCUMENT",
                f"Uploaded document '{title or original_filename}' ({doc_type})",
                {"document_id": doc_id, "sha256": sha[:12]},
            )
            row = conn.execute("SELECT * FROM documents WHERE id = ?", (doc_id,)).fetchone()
        return dict(row)

    def get_document(self, doc_id: int) -> Dict[str, Any]:
        with self.connect() as conn:
            row = conn.execute("SELECT * FROM documents WHERE id = ?", (doc_id,)).fetchone()
            if not row:
                raise ValueError("Document not found.")
            return dict(row)

    def delete_document(self, doc_id: int) -> None:
        with self.connect() as conn:
            row = conn.execute("SELECT * FROM documents WHERE id = ?", (doc_id,)).fetchone()
            if not row:
                raise ValueError("Document not found.")
            conn.execute("DELETE FROM documents WHERE id = ?", (doc_id,))
            self._audit(
                conn,
                "LOAN",
                row["loan_id"],
                "DELETE_DOCUMENT",
                f"Deleted document '{row['title']}'",
            )
        p = self.data_dir / row["stored_relpath"]
        if p.exists():
            try:
                p.unlink()
            except OSError:
                pass

    # ------------------------------------------------------------------
    # Reminders
    # ------------------------------------------------------------------
    def add_reminder(self, payload: Dict[str, Any]) -> Dict[str, Any]:
        title = (payload.get("title") or "").strip()
        if not title:
            raise ValueError("Reminder title is required.")
        due_d = parse_iso_date(payload.get("due_date")).isoformat()
        with self.connect() as conn:
            cur = conn.execute(
                """
                INSERT INTO reminders(loan_id, title, due_date, priority, is_done, notes, created_at)
                VALUES (?, ?, ?, ?, 0, ?, ?)
                """,
                (
                    payload.get("loan_id"),
                    title,
                    due_d,
                    (payload.get("priority") or "MEDIUM").upper(),
                    (payload.get("notes") or "").strip(),
                    utc_now_iso(),
                ),
            )
            row = conn.execute("SELECT * FROM reminders WHERE id = ?", (cur.lastrowid,)).fetchone()
        return dict(row)

    def toggle_reminder(self, rem_id: int, is_done: bool) -> Dict[str, Any]:
        with self.connect() as conn:
            conn.execute("UPDATE reminders SET is_done = ? WHERE id = ?", (1 if is_done else 0, rem_id))
            row = conn.execute("SELECT * FROM reminders WHERE id = ?", (rem_id,)).fetchone()
            if not row:
                raise ValueError("Reminder not found.")
        return dict(row)

    def delete_reminder(self, rem_id: int) -> None:
        with self.connect() as conn:
            conn.execute("DELETE FROM reminders WHERE id = ?", (rem_id,))

    # ------------------------------------------------------------------
    # Analytics, Dashboard, Calendar & Global Search
    # ------------------------------------------------------------------
    def get_dashboard(self) -> Dict[str, Any]:
        settings = self.get_settings()
        base_currency = settings["base_currency"]
        fx_rates = settings["fx_rates"]
        base_fx = float(fx_rates.get(base_currency, 1.0) or 1.0)
        lead_days = int(settings["alert_lead_days"])

        loans = self.list_loans()
        active_loans = [x for x in loans if x["effective_status"] in ("ACTIVE", "OVERDUE")]
        borrowed_active = [x for x in active_loans if x["direction"] == "BORROWED"]
        lent_active = [x for x in active_loans if x["direction"] == "LENT"]

        total_borrowed_out = round(sum(x["base_currency_outstanding"] for x in borrowed_active), 2)
        total_lent_out = round(sum(x["base_currency_outstanding"] for x in lent_active), 2)
        net_position = round(total_lent_out - total_borrowed_out, 2)

        monthly_outbound_emi = round(sum(x["base_currency_emi"] for x in borrowed_active), 2)
        monthly_inbound_emi = round(sum(x["base_currency_emi"] for x in lent_active), 2)
        net_monthly_flow = round(monthly_inbound_emi - monthly_outbound_emi, 2)

        def weighted_avg_rate(subset: List[Dict[str, Any]]) -> float:
            tot = sum(x["base_currency_outstanding"] for x in subset)
            if tot <= 0:
                return 0.0
            return round(
                sum(x["base_currency_outstanding"] * float(x["interest_rate_annual"]) for x in subset) / tot,
                2,
            )

        def to_base(amt: float, curr: str) -> float:
            c_fx = float(fx_rates.get(curr, 1.0) or 1.0)
            return round(float(amt) * c_fx / base_fx, 2)

        total_interest_paid_base = round(
            sum(to_base(x["total_interest_paid"], x["currency"]) for x in loans), 2
        )
        total_overdue_base = round(sum(x["base_currency_overdue"] for x in active_loans), 2)
        overdue_loans_count = sum(1 for x in active_loans if x["overdue_count"] > 0)

        # Category breakdown & Currency exposure
        category_map: Dict[str, Dict[str, float]] = {}
        currency_map: Dict[str, Dict[str, float]] = {}
        for x in active_loans:
            cat = x["category"] or "Other"
            b = category_map.setdefault(cat, {"borrowed": 0.0, "lent": 0.0, "total": 0.0})
            if x["direction"] == "BORROWED":
                b["borrowed"] += x["base_currency_outstanding"]
            else:
                b["lent"] += x["base_currency_outstanding"]
            b["total"] += x["base_currency_outstanding"]

            c = x["currency"]
            cb = currency_map.setdefault(c, {"native_outstanding": 0.0, "base_outstanding": 0.0, "count": 0})
            cb["native_outstanding"] += x["outstanding_principal"]
            cb["base_outstanding"] += x["base_currency_outstanding"]
            cb["count"] += 1

        categories = [
            {"category": k, **{ik: round(iv, 2) for ik, iv in v.items()}}
            for k, v in sorted(category_map.items(), key=lambda kv: -kv[1]["total"])
        ]
        currencies = [
            {"currency": k, "native_outstanding": round(v["native_outstanding"], 2), "base_outstanding": round(v["base_outstanding"], 2), "count": v["count"]}
            for k, v in sorted(currency_map.items(), key=lambda kv: -kv[1]["base_outstanding"])
        ]

        # Upcoming & overdue installments + 12-month cashflow projection
        today = date.today()
        today_str = today.isoformat()
        horizon_months = []
        month_index: Dict[str, Dict[str, Any]] = {}
        for offset in range(12):
            m_tot = (today.year * 12 + (today.month - 1)) + offset
            y, m = m_tot // 12, (m_tot % 12) + 1
            key = f"{y:04d}-{m:02d}"
            label = date(y, m, 1).strftime("%b %y")
            entry = {"month": key, "label": label, "outbound": 0.0, "inbound": 0.0}
            horizon_months.append(entry)
            month_index[key] = entry

        with self.connect() as conn:
            sched_rows = conn.execute(
                """
                SELECT s.*, l.loan_code, l.title, l.direction, l.currency, l.status AS loan_status,
                       COALESCE(c.name, 'Unassigned') AS counterparty_name
                FROM schedule_installments s
                JOIN loans l ON l.id = s.loan_id
                LEFT JOIN counterparties c ON c.id = l.counterparty_id
                WHERE s.status NOT IN ('PAID', 'WAIVED', 'PREPAID')
                  AND l.status NOT IN ('CLOSED', 'FORECLOSED', 'WRITTEN_OFF')
                ORDER BY s.due_date ASC
                """
            ).fetchall()

            recent_payments = [
                dict(r)
                for r in conn.execute(
                    """
                    SELECT p.*, l.loan_code, l.title, l.direction, l.currency
                    FROM payments p
                    JOIN loans l ON l.id = p.loan_id
                    ORDER BY p.payment_date DESC, p.id DESC
                    LIMIT 10
                    """
                ).fetchall()
            ]
            open_reminders = [
                dict(r)
                for r in conn.execute(
                    """
                    SELECT r.*, l.loan_code, l.title AS loan_title
                    FROM reminders r
                    LEFT JOIN loans l ON l.id = r.loan_id
                    WHERE r.is_done = 0
                    ORDER BY r.due_date ASC
                    LIMIT 12
                    """
                ).fetchall()
            ]

        action_queue = []
        for sr in sched_rows:
            s = dict(sr)
            rem_amt = max(0.0, round(float(s["installment_amount"]) - float(s["paid_amount"]), 2))
            if rem_amt <= 0.01:
                continue
            rem_base = to_base(rem_amt, s["currency"])
            ym = s["due_date"][:7]
            if ym in month_index:
                if s["direction"] == "BORROWED":
                    month_index[ym]["outbound"] = round(month_index[ym]["outbound"] + rem_base, 2)
                else:
                    month_index[ym]["inbound"] = round(month_index[ym]["inbound"] + rem_base, 2)

            days_until = (parse_iso_date(s["due_date"]) - today).days
            if days_until <= lead_days and len(action_queue) < 25:
                s["remaining_amount"] = rem_amt
                s["remaining_base"] = rem_base
                s["days_until"] = days_until
                s["urgency"] = "OVERDUE" if days_until < 0 else ("TODAY" if days_until == 0 else "UPCOMING")
                action_queue.append(s)

        # Aging buckets for overdue receivables & liabilities
        aging = {"0_30": 0.0, "31_60": 0.0, "61_90": 0.0, "90_plus": 0.0}
        for sr in sched_rows:
            if sr["due_date"] >= today_str:
                continue
            rem_base = to_base(max(0.0, float(sr["installment_amount"]) - float(sr["paid_amount"])), sr["currency"])
            days = (today - parse_iso_date(sr["due_date"])).days
            if days <= 30:
                aging["0_30"] = round(aging["0_30"] + rem_base, 2)
            elif days <= 60:
                aging["31_60"] = round(aging["31_60"] + rem_base, 2)
            elif days <= 90:
                aging["61_90"] = round(aging["61_90"] + rem_base, 2)
            else:
                aging["90_plus"] = round(aging["90_plus"] + rem_base, 2)

        return {
            "base_currency": base_currency,
            "summary": {
                "total_loans": len(loans),
                "active_loans": len(active_loans),
                "borrowed_active_count": len(borrowed_active),
                "lent_active_count": len(lent_active),
                "total_borrowed_outstanding": total_borrowed_out,
                "total_lent_outstanding": total_lent_out,
                "net_position": net_position,
                "monthly_outbound_emi": monthly_outbound_emi,
                "monthly_inbound_emi": monthly_inbound_emi,
                "net_monthly_cashflow": net_monthly_flow,
                "weighted_avg_borrowed_rate": weighted_avg_rate(borrowed_active),
                "weighted_avg_lent_rate": weighted_avg_rate(lent_active),
                "total_interest_paid_base": total_interest_paid_base,
                "total_overdue_base": total_overdue_base,
                "overdue_loans_count": overdue_loans_count,
            },
            "categories": categories,
            "currencies": currencies,
            "cashflow_12m": horizon_months,
            "aging_overdue": aging,
            "action_queue": action_queue,
            "recent_payments": recent_payments,
            "open_reminders": open_reminders,
        }

    def get_calendar(self, month_ym: Optional[str] = None) -> Dict[str, Any]:
        ym = month_ym or date.today().strftime("%Y-%m")
        with self.connect() as conn:
            rows = conn.execute(
                """
                SELECT s.*, l.loan_code, l.title, l.direction, l.currency,
                       COALESCE(c.name, 'Unassigned') AS counterparty_name
                FROM schedule_installments s
                JOIN loans l ON l.id = s.loan_id
                LEFT JOIN counterparties c ON c.id = l.counterparty_id
                WHERE substr(s.due_date, 1, 7) = ?
                ORDER BY s.due_date ASC, s.loan_id ASC
                """,
                (ym,),
            ).fetchall()
        events = [dict(r) for r in rows]
        return {"month": ym, "events": events}

    def get_audit_log(self, limit: int = 120) -> List[Dict[str, Any]]:
        with self.connect() as conn:
            rows = conn.execute(
                "SELECT * FROM audit_log ORDER BY id DESC LIMIT ?", (int(limit),)
            ).fetchall()
        return [dict(r) for r in rows]

    def search_vault(self, q: str) -> Dict[str, Any]:
        term = (q or "").strip()
        if not term:
            return {"loans": [], "counterparties": [], "payments": [], "documents": []}
        like = f"%{term}%"
        loans = self.list_loans({"q": term})[:12]
        with self.connect() as conn:
            cps = [
                dict(r)
                for r in conn.execute(
                    "SELECT * FROM counterparties WHERE name LIKE ? OR kyc_id LIKE ? OR phone LIKE ? OR email LIKE ? LIMIT 10",
                    (like, like, like, like),
                ).fetchall()
            ]
            pays = [
                dict(r)
                for r in conn.execute(
                    """
                    SELECT p.*, l.loan_code, l.title, l.currency
                    FROM payments p JOIN loans l ON l.id = p.loan_id
                    WHERE p.receipt_no LIKE ? OR p.reference_no LIKE ? OR p.notes LIKE ?
                    ORDER BY p.payment_date DESC LIMIT 10
                    """,
                    (like, like, like),
                ).fetchall()
            ]
            docs = [
                dict(r)
                for r in conn.execute(
                    """
                    SELECT d.*, l.loan_code, l.title
                    FROM documents d JOIN loans l ON l.id = d.loan_id
                    WHERE d.title LIKE ? OR d.original_filename LIKE ? OR d.doc_type LIKE ?
                    ORDER BY d.uploaded_at DESC LIMIT 10
                    """,
                    (like, like, like),
                ).fetchall()
            ]
        return {"loans": loans, "counterparties": cps, "payments": pays, "documents": docs}

    def simulate_loan_prepayment(self, loan_id: int, payload: Dict[str, Any]) -> Dict[str, Any]:
        loan = self.get_loan(loan_id)
        return simulate_prepayment(
            outstanding_principal=loan["outstanding_principal"],
            annual_rate_pct=loan["interest_rate_annual"],
            current_emi=loan["emi_amount"],
            remaining_installments=max(1, loan["remaining_installments"]),
            lump_sum_prepay=float(payload.get("lump_sum_prepay") or 0),
            extra_per_period=float(payload.get("extra_per_period") or 0),
            prepay_penalty_pct=float(
                payload.get("prepay_penalty_pct")
                if payload.get("prepay_penalty_pct") is not None
                else loan["prepayment_penalty_pct"]
            ),
            frequency=loan["repayment_frequency"],
            interest_type=loan["interest_type"],
            currency=loan["currency"],
            start_date_str=loan["next_due_date"] or date.today().isoformat(),
        )

    def simulate_payoff_planner(self, extra_monthly_budget: float = 0.0) -> Dict[str, Any]:
        settings = self.get_settings()
        borrowed = [
            x
            for x in self.list_loans({"direction": "BORROWED"})
            if x["effective_status"] in ("ACTIVE", "OVERDUE") and x["outstanding_principal"] > 0
        ]
        return simulate_debt_strategies(
            borrowed,
            extra_monthly_budget=extra_monthly_budget,
            fx_rates=settings["fx_rates"],
            base_currency=settings["base_currency"],
        )

    def clear_all_data(self) -> None:
        with self.connect() as conn:
            for tbl in (
                "audit_log",
                "reminders",
                "documents",
                "rate_revisions",
                "payments",
                "schedule_installments",
                "loans",
                "counterparties",
            ):
                conn.execute(f"DELETE FROM {tbl}")
            self._audit(conn, "VAULT", 0, "RESET_ALL", "Cleared all loan records from vault")
        if self.docs_dir.exists():
            shutil.rmtree(self.docs_dir, ignore_errors=True)
            self.docs_dir.mkdir(parents=True, exist_ok=True)
