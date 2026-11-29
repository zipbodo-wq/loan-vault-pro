"""Automated test suite for LoanVault Pro multi-user auth, financial engine, LMS systems, exports & API."""

from __future__ import annotations

import base64
import io
import json
import sys
import tempfile
import threading
import unittest
import urllib.error
import urllib.request
import zipfile
from pathlib import Path

ROOT_DIR = Path(__file__).resolve().parents[1]
if str(ROOT_DIR) not in sys.path:
    sys.path.insert(0, str(ROOT_DIR))

from app.accounts import AccountsManager
from app.export_engine import (
    build_csv_bytes,
    build_full_backup_zip,
    build_xlsx_workbook,
    export_json_snapshot,
    render_counterparty_statement_html,
    render_loan_statement_html,
    render_payment_receipt_html,
    restore_json_snapshot,
)
from app.finance_engine import (
    generate_amortization_schedule,
    simulate_debt_strategies,
    simulate_prepayment,
)
from app.vault_db import VaultDB
from server import create_server


class TestFinanceEngine(unittest.TestCase):
    def test_reducing_balance_amortization_closes_to_zero(self):
        res = generate_amortization_schedule(
            principal=1_000_000,
            annual_rate_pct=9.5,
            tenure_months=36,
            start_date_str="2026-01-31",
            first_emi_date_str="2026-02-28",
            frequency="MONTHLY",
            interest_type="REDUCING_BALANCE",
            emi_day=31,
            currency="INR",
        )
        sched = res["schedule"]
        self.assertEqual(len(sched), 36)
        self.assertEqual(sched[-1]["closing_balance"], 0.0)
        sum_prin = round(sum(r["principal_component"] for r in sched), 2)
        self.assertAlmostEqual(sum_prin, 1_000_000.0, places=2)
        self.assertEqual(sched[1]["due_date"], "2026-03-31")

    def test_day_count_360_uplift_and_flat_apr(self):
        res_30 = generate_amortization_schedule(
            principal=100_000, annual_rate_pct=10.0, tenure_months=12, start_date_str="2026-01-01", day_count_convention="30_360"
        )
        res_360 = generate_amortization_schedule(
            principal=100_000, annual_rate_pct=10.0, tenure_months=12, start_date_str="2026-01-01", day_count_convention="ACTUAL_360"
        )
        self.assertGreater(res_360["total_interest"], res_30["total_interest"])

        flat = generate_amortization_schedule(
            principal=100_000,
            annual_rate_pct=10.0,
            tenure_months=24,
            start_date_str="2026-01-01",
            interest_type="FLAT_RATE",
            currency="INR",
        )
        self.assertGreater(flat["effective_apr"], 17.0)
        self.assertAlmostEqual(flat["total_interest"], 20_000.0, places=2)
        self.assertEqual(flat["schedule"][-1]["closing_balance"], 0.0)

    def test_interest_only_and_biweekly(self):
        io_res = generate_amortization_schedule(
            principal=50_000,
            annual_rate_pct=12.0,
            tenure_months=6,
            start_date_str="2026-01-01",
            interest_type="INTEREST_ONLY",
        )
        self.assertEqual(io_res["schedule"][0]["principal_component"], 0.0)
        self.assertEqual(io_res["schedule"][-1]["principal_component"], 50_000.0)
        self.assertEqual(io_res["schedule"][-1]["closing_balance"], 0.0)

        bw_res = generate_amortization_schedule(
            principal=12_000,
            annual_rate_pct=8.0,
            tenure_months=12,
            start_date_str="2026-01-01",
            frequency="BIWEEKLY",
            currency="USD",
        )
        self.assertEqual(len(bw_res["schedule"]), 26)
        self.assertEqual(bw_res["schedule"][-1]["closing_balance"], 0.0)

    def test_prepayment_and_avalanche_vs_snowball(self):
        sim = simulate_prepayment(
            outstanding_principal=1_000_000,
            annual_rate_pct=10.0,
            current_emi=21_247,
            remaining_installments=60,
            lump_sum_prepay=100_000,
            extra_per_period=5_000,
            prepay_penalty_pct=1.0,
        )
        self.assertGreater(sim["net_savings"], 50_000)
        self.assertGreater(sim["periods_saved"], 10)
        self.assertGreater(len(sim["comparison_curve"]), 2)

        loans = [
            {"id": 1, "loan_code": "A", "title": "High Rate", "outstanding_principal": 200_000, "emi_amount": 8000, "interest_rate_annual": 18.0, "currency": "INR"},
            {"id": 2, "loan_code": "B", "title": "Low Rate", "outstanding_principal": 100_000, "emi_amount": 5000, "interest_rate_annual": 8.0, "currency": "INR"},
        ]
        plan = simulate_debt_strategies(loans, extra_monthly_budget=10_000)
        self.assertGreater(plan["avalanche"]["interest_saved"], 0)
        self.assertGreaterEqual(plan["avalanche"]["interest_saved"], plan["snowball"]["interest_saved"])


class TestVaultDBAndExports(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.db = VaultDB(self.tmp.name)

    def tearDown(self):
        self.tmp.cleanup()

    def test_full_loan_payment_prepay_reversal_restructure_and_exports(self):
        cp = self.db.upsert_counterparty({"name": "Global Test Bank", "party_type": "BANK", "ifsc_swift_iban": "GTBKINBB"})
        loan = self.db.create_loan({
            "direction": "BORROWED",
            "category": "Business/MSME",
            "title": "Test Working Capital Loan",
            "counterparty_id": cp["id"],
            "currency": "INR",
            "sanctioned_amount": 120_000,
            "interest_rate_annual": 12.0,
            "tenure_months": 12,
            "start_date": "2026-01-01",
            "first_emi_date": "2026-02-01",
        })
        self.assertEqual(loan["outstanding_principal"], 120_000.0)
        self.assertEqual(len(loan["schedule"]), 12)

        # Record 1st EMI
        p1 = self.db.record_payment(loan["id"], {
            "payment_type": "EMI",
            "payment_date": "2026-02-01",
            "amount": loan["emi_amount"],
            "payment_mode": "NACH",
        })
        self.assertLess(p1["loan"]["outstanding_principal"], 120_000.0)
        self.assertEqual(p1["loan"]["paid_installments"], 1)

        # Record Part Prepayment -> shrinks remaining schedule
        p2 = self.db.record_payment(loan["id"], {
            "payment_type": "PART_PREPAYMENT",
            "payment_date": "2026-02-15",
            "amount": 50_000,
            "recalc_mode": "REDUCE_TENURE",
        })
        self.assertLess(p2["loan"]["remaining_installments"], 11)

        # Reverse Prepayment -> must restore exact 11 remaining installments and balance!
        rev = self.db.delete_payment(p2["payment_id"])
        self.assertAlmostEqual(rev["outstanding_principal"], p1["loan"]["outstanding_principal"], places=2)
        self.assertEqual(rev["remaining_installments"], 11)

        # Restructure Loan (extend +3 periods and apply waiver)
        rs = self.db.restructure_loan(loan["id"], {
            "new_rate": 10.0,
            "extend_periods": 3,
            "waiver_amount": 5_000,
            "new_status": "RESTRUCTURED",
            "reason": "Customer relief extension",
        })
        self.assertEqual(rs["effective_status"], "RESTRUCTURED")
        self.assertEqual(rs["remaining_installments"], 14)

        # Upload & Verify Document
        doc = self.db.add_document(
            loan_id=loan["id"],
            title="Sanction Letter",
            doc_type="SANCTION_LETTER",
            original_filename="sanction.txt",
            file_bytes=b"Official sanction test payload",
            mime_type="text/plain",
        )
        self.assertEqual(len(doc["sha256"]), 64)
        self.assertTrue((self.db.data_dir / doc["stored_relpath"]).is_file())

        # Customer Passbook & GL CSV & XLSX
        passbook = render_counterparty_statement_html(self.db, cp["id"])
        self.assertIn("Customer Loan Passbook", passbook)
        gl_csv = build_csv_bytes(self.db, "gl").decode("utf-8-sig")
        self.assertIn("Debit Account", gl_csv)
        self.assertIn("Interest Expense", gl_csv)

        xlsx_bytes = build_xlsx_workbook(self.db)
        with zipfile.ZipFile(io.BytesIO(xlsx_bytes), "r") as zf:
            names = set(zf.namelist())
            self.assertIn("xl/workbook.xml", names)
            self.assertIn("xl/worksheets/sheet5.xml", names)

        self.assertIn("Amortization Schedule", render_loan_statement_html(self.db, loan["id"]))
        self.assertIn(p1["receipt_no"], render_payment_receipt_html(self.db, p1["payment_id"]))

        zip_bytes = build_full_backup_zip(self.db)
        with zipfile.ZipFile(io.BytesIO(zip_bytes), "r") as zf:
            self.assertIn("vault_snapshot.json", zf.namelist())

        snap = export_json_snapshot(self.db)
        self.db.clear_all_data()
        restore_json_snapshot(self.db, snap)
        self.assertEqual(len(self.db.list_loans()), 1)


class TestMultiUserAccountsAndHTTPAPI(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.server, self.runtime = create_server(
            host="127.0.0.1",
            port=0,
            data_dir=Path(self.tmp.name),
            static_dir=ROOT_DIR / "static",
        )
        self.port = self.server.server_address[1]
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()

    def tearDown(self):
        self.server.shutdown()
        self.server.server_close()
        self.tmp.cleanup()

    def _req(self, path: str, method: str = "GET", body=None, token: str = ""):
        headers = {}
        data = None
        if body is not None:
            data = json.dumps(body).encode("utf-8")
            headers["Content-Type"] = "application/json"
        if token:
            headers["X-Vault-Token"] = token
        req = urllib.request.Request(f"http://127.0.0.1:{self.port}{path}", data=data, headers=headers, method=method)
        with urllib.request.urlopen(req, timeout=5) as resp:
            return resp.status, resp.read()

    def test_google_accounts_isolation_and_full_api(self):
        # 1. Unauthenticated access to /api/dashboard must return 401
        with self.assertRaises(urllib.error.HTTPError) as ctx:
            self._req("/api/dashboard")
        self.assertEqual(ctx.exception.code, 401)
        ctx.exception.close()

        # 2. Register Business User A (Free Business Plan)
        st, reg_a = self._req("/api/auth/register", method="POST", body={
            "email": "usera@kjrseva.com",
            "password": "passA",
            "full_name": "User A",
            "business_name": "KJR Finance A",
        })
        self.assertEqual(st, 201)
        tok_a = json.loads(reg_a)["token"]

        # Load Demo in User A
        st, raw = self._req("/api/demo/load", method="POST", body={}, token=tok_a)
        self.assertEqual(st, 200)
        self.assertEqual(json.loads(raw)["loans_created"], 6)

        # 3. Register Business User B -> MUST see 0 loans (strict isolation!)
        st, reg_b = self._req("/api/auth/register", method="POST", body={
            "email": "userb@business.com",
            "password": "passB",
            "full_name": "User B",
            "business_name": "Other Business B",
        })
        self.assertEqual(st, 201)
        tok_b = json.loads(reg_b)["token"]

        st, dash_b_raw = self._req("/api/dashboard", token=tok_b)
        self.assertEqual(json.loads(dash_b_raw)["summary"]["total_loans"], 0)

        # 4. Google OAuth Account Login (verified claims unit check) -> separate isolated workspace
        g_res = self.runtime.accounts.login_google(
            credential="mock.jwt",
            verified_claims={"email": "google.user@gmail.com", "name": "Google User", "sub": "sub123", "email_verified": "true"},
        )
        self.assertEqual(g_res["user"]["auth_provider"], "GOOGLE")
        st, dash_g_raw = self._req("/api/dashboard", token=g_res["token"])
        self.assertEqual(json.loads(dash_g_raw)["summary"]["total_loans"], 0)

        # 5. User A Reports, Exports, Restructure & Secondary PIN Lock
        st, report_raw = self._req("/api/reports/all-loans", token=tok_a)
        self.assertEqual(st, 200)
        self.assertIn(b"All Loans Master Portfolio Report", report_raw)

        st, gl_raw = self._req("/api/export/csv?dataset=gl", token=tok_a)
        self.assertEqual(st, 200)
        self.assertIn(b"Debit Account", gl_raw)

        st, cps_raw = self._req("/api/counterparties", token=tok_a)
        cp_id = json.loads(cps_raw)[0]["id"]
        st, cp_stmt = self._req(f"/api/counterparties/{cp_id}/statement", token=tok_a)
        self.assertEqual(st, 200)
        self.assertIn(b"Customer Loan Passbook", cp_stmt)

        st, loans_raw = self._req("/api/loans", token=tok_a)
        first_id = json.loads(loans_raw)[0]["id"]
        st, rs_raw = self._req(
            f"/api/loans/{first_id}/restructure",
            method="POST",
            body={"new_rate": 8.0, "extend_periods": 2, "reason": "API restructure"},
            token=tok_a,
        )
        self.assertEqual(st, 200)
        self.assertEqual(json.loads(rs_raw)["effective_status"], "RESTRUCTURED")

        # Secondary PIN Lock inside User A
        self._req("/api/auth/pin", method="POST", body={"new_pin": "2468"}, token=tok_a)
        self._req("/api/auth/lock", method="POST", body={}, token=tok_a)
        with self.assertRaises(urllib.error.HTTPError) as ctx2:
            self._req("/api/dashboard", token=tok_a)
        self.assertEqual(ctx2.exception.code, 401)
        ctx2.exception.close()

        self._req("/api/auth/unlock", method="POST", body={"pin": "2468"}, token=tok_a)
        st, _ = self._req("/api/dashboard", token=tok_a)
        self.assertEqual(st, 200)


if __name__ == "__main__":
    unittest.main(verbosity=2)
