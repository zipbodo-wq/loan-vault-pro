"""
Optional international demo portfolio loader for LoanVault Pro.
Demonstrates unified BORROWED (liabilities) and LENT (receivables) loans
across INR, USD, and EUR with realistic payment history and reminders.
"""

from __future__ import annotations

from datetime import date, timedelta
from typing import Dict

from app.vault_db import VaultDB


def _get_or_create_cp(db: VaultDB, payload: Dict) -> Dict:
    existing = [c for c in db.list_counterparties() if c["name"].strip().lower() == payload["name"].strip().lower()]
    if existing:
        return existing[0]
    return db.upsert_counterparty(payload)


def load_demo_portfolio(db: VaultDB) -> Dict[str, int]:
    """Populate a realistic international loan portfolio if vault is empty or requested."""
    today = date.today()
    iso_months_ago = lambda m: (today.replace(day=5) - timedelta(days=30 * m)).isoformat()

    hdfc = _get_or_create_cp(db, {
        "name": "HDFC Bank Ltd.",
        "party_type": "BANK",
        "kyc_id": "AAACH2702H",
        "phone": "+91-1800-202-6161",
        "email": "loans@hdfcbank.example",
        "bank_account": "XXXX-XXXX-8821",
        "ifsc_swift_iban": "HDFC0000240 / HDFCINBB",
        "credit_rating": "AAA",
        "risk_tier": "LOW",
        "notes": "Primary retail & mortgage lender",
    })
    sbi = _get_or_create_cp(db, {
        "name": "State Bank of India (MSME)",
        "party_type": "BANK",
        "kyc_id": "AAACS8577K",
        "phone": "+91-1800-1234",
        "email": "sme.odisha@sbi.example",
        "ifsc_swift_iban": "SBIN0001122 / SBININBB",
        "credit_rating": "AAA",
        "risk_tier": "LOW",
        "notes": "Mudra & MSME Working Capital Term Loan",
    })
    chase = _get_or_create_cp(db, {
        "name": "JPMorgan Chase Commercial",
        "party_type": "BANK",
        "kyc_id": "US-EIN-13-4994650",
        "phone": "+1-800-935-9935",
        "email": "commercial@chase.example",
        "ifsc_swift_iban": "CHASUS33",
        "credit_rating": "AA-",
        "risk_tier": "LOW",
        "notes": "International SaaS & hardware procurement line (USD)",
    })
    muthoot = _get_or_create_cp(db, {
        "name": "Muthoot Finance Gold Desk",
        "party_type": "NBFC",
        "kyc_id": "AABCM4012N",
        "phone": "+91-9946-112233",
        "email": "desk@muthoot.example",
        "ifsc_swift_iban": "MUTH0001",
        "risk_tier": "LOW",
    })
    borrower1 = _get_or_create_cp(db, {
        "name": "Kalinga Infra & Builders Pvt Ltd",
        "party_type": "BUSINESS",
        "kyc_id": "21AABCK4921M1Z5",
        "phone": "+91-94370-55109",
        "email": "accounts@kalingainfra.example",
        "bank_account": "39100291044",
        "ifsc_swift_iban": "ICIC0000812",
        "credit_rating": "A-",
        "risk_tier": "MEDIUM",
        "notes": "B2B Trade Credit / Equipment Bridge Loan",
    })
    borrower2 = _get_or_create_cp(db, {
        "name": "Nordic Hardware Distribution GmbH",
        "party_type": "BUSINESS",
        "kyc_id": "DE298441022",
        "phone": "+49-30-901820",
        "email": "treasury@nordichw.example",
        "ifsc_swift_iban": "DEUTDEFFXXX / DE89370400440532013000",
        "credit_rating": "A",
        "risk_tier": "LOW",
    })

    # 1. Borrowed: Home Mortgage (INR)
    l1 = db.create_loan({
        "direction": "BORROWED",
        "category": "Home/Mortgage",
        "title": "Kendujhar Residence Home Loan",
        "counterparty_id": hdfc["id"],
        "currency": "INR",
        "sanctioned_amount": 4500000,
        "disbursed_amount": 4500000,
        "processing_fee": 12000,
        "interest_type": "REDUCING_BALANCE",
        "interest_rate_annual": 8.65,
        "rate_type": "FLOATING_REPO",
        "benchmark_name": "RBI Repo + 2.15%",
        "benchmark_spread": 2.15,
        "tenure_months": 180,
        "repayment_frequency": "MONTHLY",
        "start_date": iso_months_ago(14),
        "emi_day": 5,
        "autopay_mandate": "NACH",
        "autopay_bank": "HDFC Savings **4410",
        "account_number": "HDFC-HL-994021",
        "ifsc_swift_iban": "HDFC0000240",
        "collateral_type": "PROPERTY",
        "collateral_value": 6800000,
        "collateral_notes": "Registered sale deed deposited with HDFC RAC",
        "tax_deductible": True,
        "already_paid_installments": 13,
        "tags": "priority,tax-24b,mortgage",
        "notes": "Eligible for Sec 24(b) & 80C tax deductions.",
    })

    # 2. Borrowed: MSME Business Loan (INR)
    l2 = db.create_loan({
        "direction": "BORROWED",
        "category": "Business/MSME",
        "title": "Store Expansion & Inventory Term Loan",
        "counterparty_id": sbi["id"],
        "currency": "INR",
        "sanctioned_amount": 1200000,
        "disbursed_amount": 1200000,
        "processing_fee": 6000,
        "interest_type": "REDUCING_BALANCE",
        "interest_rate_annual": 10.40,
        "rate_type": "FLOATING_REPO",
        "benchmark_name": "SBI EBLR",
        "tenure_months": 48,
        "repayment_frequency": "MONTHLY",
        "start_date": iso_months_ago(8),
        "emi_day": 10,
        "autopay_mandate": "NACH",
        "account_number": "SBI-MSME-77120",
        "collateral_type": "STOCK_HYPOTHECATION",
        "collateral_value": 1800000,
        "tax_deductible": True,
        "already_paid_installments": 7,
        "tags": "msme,business",
    })

    # 3. Borrowed: International Equipment Credit Line (USD)
    l3 = db.create_loan({
        "direction": "BORROWED",
        "category": "Equipment/Working Capital",
        "title": "US Cloud & Server Equipment Facility",
        "counterparty_id": chase["id"],
        "currency": "USD",
        "sanctioned_amount": 18000,
        "disbursed_amount": 18000,
        "processing_fee": 250,
        "interest_type": "REDUCING_BALANCE",
        "interest_rate_annual": 7.25,
        "rate_type": "FLOATING_SOFR",
        "benchmark_name": "SOFR + 2.40%",
        "benchmark_spread": 2.40,
        "tenure_months": 24,
        "repayment_frequency": "MONTHLY",
        "start_date": iso_months_ago(5),
        "emi_day": 15,
        "autopay_mandate": "ACH",
        "account_number": "CHASE-EQ-4409",
        "ifsc_swift_iban": "CHASUS33",
        "collateral_type": "UNSECURED",
        "already_paid_installments": 4,
        "tags": "usd,international,tech",
    })

    # 4. Borrowed: Gold Loan (INR, Interest-Only Bullet)
    l4 = db.create_loan({
        "direction": "BORROWED",
        "category": "Gold/Jewel",
        "title": "Short-Term Gold Overdraft Facility",
        "counterparty_id": muthoot["id"],
        "currency": "INR",
        "sanctioned_amount": 350000,
        "disbursed_amount": 350000,
        "interest_type": "INTEREST_ONLY",
        "interest_rate_annual": 11.50,
        "tenure_months": 12,
        "repayment_frequency": "MONTHLY",
        "start_date": iso_months_ago(4),
        "emi_day": 20,
        "collateral_type": "GOLD",
        "collateral_value": 490000,
        "collateral_notes": "65g 22K Gold Pledge Packet #GL-892",
        "already_paid_installments": 3,
        "tags": "gold,short-term",
    })

    # 5. Lent: Domestic B2B Working Capital Advance (INR) — with 1 overdue demo installment
    l5 = db.create_loan({
        "direction": "LENT",
        "category": "Business/MSME",
        "title": "Kalinga Infra Pipe & Paint Supply Credit",
        "counterparty_id": borrower1["id"],
        "currency": "INR",
        "sanctioned_amount": 800000,
        "disbursed_amount": 800000,
        "interest_type": "REDUCING_BALANCE",
        "interest_rate_annual": 14.00,
        "tenure_months": 12,
        "repayment_frequency": "MONTHLY",
        "start_date": iso_months_ago(4),
        "emi_day": 1,
        "autopay_mandate": "UPI_AUTOPAY",
        "account_number": "KJR-LNT-2026-01",
        "collateral_type": "POST_DATED_CHEQUE",
        "collateral_value": 800000,
        "collateral_notes": "3 Security Cheques + Signed Promissory Note",
        "already_paid_installments": 2,
        "tags": "b2b,receivable",
    })

    # 6. Lent: International Export Financing (EUR)
    l6 = db.create_loan({
        "direction": "LENT",
        "category": "Inter-Company",
        "title": "Nordic Distribution Bridge Advance (EUR)",
        "counterparty_id": borrower2["id"],
        "currency": "EUR",
        "sanctioned_amount": 12000,
        "disbursed_amount": 12000,
        "interest_type": "REDUCING_BALANCE",
        "interest_rate_annual": 9.00,
        "rate_type": "FLOATING_EURIBOR",
        "benchmark_name": "EURIBOR 3M + 5.5%",
        "tenure_months": 12,
        "repayment_frequency": "QUARTERLY",
        "start_date": iso_months_ago(3),
        "emi_day": 28,
        "autopay_mandate": "SEPA",
        "ifsc_swift_iban": "DEUTDEFFXXX",
        "collateral_type": "TRADE_INVOICE",
        "collateral_value": 16500,
        "already_paid_installments": 1,
        "tags": "eur,export,receivable",
    })

    # Add sample reminders
    db.add_reminder({
        "loan_id": l1["id"],
        "title": "Download FY Interest Certificate for Tax Filing",
        "due_date": (today + timedelta(days=10)).isoformat(),
        "priority": "HIGH",
        "notes": "Submit Sec 24(b) & 80C proof to CA",
    })
    db.add_reminder({
        "loan_id": l5["id"],
        "title": "Follow up overdue installment with Kalinga Infra",
        "due_date": (today + timedelta(days=1)).isoformat(),
        "priority": "HIGH",
        "notes": "Call accounts desk + send WhatsApp statement link",
    })
    db.add_reminder({
        "loan_id": l4["id"],
        "title": "Evaluate Gold Loan partial closure from Q3 surplus",
        "due_date": (today + timedelta(days=18)).isoformat(),
        "priority": "MEDIUM",
    })

    return {"loans_created": 6, "counterparties_created": 6}
