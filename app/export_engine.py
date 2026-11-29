"""
Export, native XLSX workbook builder, ZIP backup/restore, and printable
international statement generator for LoanVault Pro (100% Python stdlib).
"""

from __future__ import annotations

import csv
import html
import io
import json
import sqlite3
import zipfile
from datetime import date, datetime
from pathlib import Path
from typing import Any, Dict, List, Tuple
from xml.sax.saxutils import escape as xml_escape

from app.vault_db import VaultDB, utc_now_iso


def _col_letter(idx_1based: int) -> str:
    res = ""
    n = idx_1based
    while n > 0:
        n, rem = divmod(n - 1, 26)
        res = chr(65 + rem) + res
    return res


def _build_sheet_xml(rows: List[List[Any]], has_header: bool = True) -> bytes:
    lines = [
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>',
        '<worksheet xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main">',
        "<sheetData>",
    ]
    for r_idx, row in enumerate(rows, start=1):
        lines.append(f'<row r="{r_idx}">')
        for c_idx, val in enumerate(row, start=1):
            ref = f"{_col_letter(c_idx)}{r_idx}"
            style_attr = ' s="1"' if (has_header and r_idx == 1) else ""
            if val is None or val == "":
                continue
            if isinstance(val, (int, float)) and not isinstance(val, bool):
                num_style = style_attr or (' s="2"' if isinstance(val, float) else "")
                lines.append(f'<c r="{ref}" t="n"{num_style}><v>{val}</v></c>')
            else:
                txt = xml_escape(str(val))
                lines.append(f'<c r="{ref}" t="inlineStr"{style_attr}><is><t>{txt}</t></is></c>')
        lines.append("</row>")
    lines.extend(["</sheetData>", "</worksheet>"])
    return "\n".join(lines).encode("utf-8")


def build_xlsx_workbook(db: VaultDB) -> bytes:
    """Create a multi-sheet native .xlsx workbook with summary, loans, payments, schedules, counterparties."""
    dash = db.get_dashboard()
    loans = db.list_loans()
    cps = db.list_counterparties()
    with db.connect() as conn:
        payments = [
            dict(r)
            for r in conn.execute(
                """
                SELECT p.*, l.loan_code, l.title, l.direction, l.currency
                FROM payments p JOIN loans l ON l.id = p.loan_id
                ORDER BY p.payment_date DESC, p.id DESC
                """
            ).fetchall()
        ]
        upcoming = [
            dict(r)
            for r in conn.execute(
                """
                SELECT s.*, l.loan_code, l.title, l.direction, l.currency,
                       COALESCE(c.name, 'Unassigned') AS counterparty_name
                FROM schedule_installments s
                JOIN loans l ON l.id = s.loan_id
                LEFT JOIN counterparties c ON c.id = l.counterparty_id
                WHERE s.status NOT IN ('PAID', 'WAIVED', 'PREPAID')
                ORDER BY s.due_date ASC
                LIMIT 1000
                """
            ).fetchall()
        ]

    s = dash["summary"]
    base_c = dash["base_currency"]

    sheet1_rows: List[List[Any]] = [
        ["Metric", f"Value ({base_c})", "Notes"],
        ["Generated On", utc_now_iso(), "LoanVault Pro Export"],
        ["Base Currency", base_c, "Multi-currency converted portfolio"],
        ["Total Loans Recorded", s["total_loans"], f"Active: {s['active_loans']}"],
        ["Borrowed Outstanding (Liabilities)", s["total_borrowed_outstanding"], f"{s['borrowed_active_count']} active loans"],
        ["Lent Outstanding (Receivables)", s["total_lent_outstanding"], f"{s['lent_active_count']} active loans"],
        ["Net Loan Position", s["net_position"], "Lent minus Borrowed"],
        ["Monthly Outbound EMI", s["monthly_outbound_emi"], "Scheduled monthly debt outflow"],
        ["Monthly Inbound EMI", s["monthly_inbound_emi"], "Scheduled monthly lending inflow"],
        ["Net Monthly Cashflow", s["net_monthly_cashflow"], "Inbound minus Outbound"],
        ["Weighted Avg Borrowed Rate (%)", s["weighted_avg_borrowed_rate"], "Balance-weighted"],
        ["Weighted Avg Lent Rate (%)", s["weighted_avg_lent_rate"], "Balance-weighted"],
        ["Total Interest Paid (Cumulative)", s["total_interest_paid_base"], "Across all recorded payments"],
        ["Total Overdue Amount", s["total_overdue_base"], f"{s['overdue_loans_count']} overdue loans"],
    ]

    sheet2_rows: List[List[Any]] = [[
        "Loan Code", "Direction", "Category", "Title", "Counterparty", "Currency",
        "Principal", "Rate (%)", "Effective APR (%)", "Interest Type", "Start Date",
        "First EMI Date", "Maturity / End Date", "Tenure (Mo)", "Frequency",
        "Total EMIs", "Paid EMIs", "Remaining EMIs", "EMI Amount",
        "Principal Paid", "Interest Paid", "Outstanding", "Repaid (%)",
        "Next Due Date", "Next Due Amount", "Overdue Amt", "Status",
        "Autopay Mandate", "Account / Ref", "IFSC / SWIFT", "Collateral", "Notes",
    ]]
    for ln in loans:
        sheet2_rows.append([
            ln["loan_code"], ln["direction"], ln["category"], ln["title"], ln["counterparty_name"],
            ln["currency"], ln["principal_base"], ln["interest_rate_annual"], ln["effective_apr"],
            ln["interest_type"], ln["start_date"], ln["first_emi_date"], ln["maturity_date"],
            ln["tenure_months"], ln["repayment_frequency"], ln["total_installments"],
            ln["paid_installments"], ln["remaining_installments"], ln["emi_amount"],
            ln["total_principal_paid"], ln["total_interest_paid"], ln["outstanding_principal"],
            ln["repaid_pct"], ln["next_due_date"], ln["next_due_amount"], ln["overdue_amount"],
            ln["effective_status"], ln["autopay_mandate"], ln["account_number"],
            ln["ifsc_swift_iban"], ln["collateral_type"], ln["notes"],
        ])

    sheet3_rows: List[List[Any]] = [[
        "Receipt No", "Payment Date", "Loan Code", "Loan Title", "Direction", "Currency",
        "Type", "Mode", "Total Amount", "Principal Paid", "Interest Paid",
        "Penalty Paid", "Fee Paid", "Reference No", "Notes",
    ]]
    for p in payments:
        sheet3_rows.append([
            p["receipt_no"], p["payment_date"], p["loan_code"], p["title"], p["direction"],
            p["currency"], p["payment_type"], p["payment_mode"], p["amount"],
            p["principal_paid"], p["interest_paid"], p["penalty_paid"], p["fee_paid"],
            p["reference_no"], p["notes"],
        ])

    sheet4_rows: List[List[Any]] = [[
        "Due Date", "Loan Code", "Loan Title", "Direction", "Counterparty", "Currency",
        "Inst #", "Installment Amount", "Principal Component", "Interest Component",
        "Paid So Far", "Closing Balance", "Status",
    ]]
    for u in upcoming:
        sheet4_rows.append([
            u["due_date"], u["loan_code"], u["title"], u["direction"], u["counterparty_name"],
            u["currency"], u["installment_no"], u["installment_amount"], u["principal_component"],
            u["interest_component"], u["paid_amount"], u["closing_balance"], u["status"],
        ])

    sheet5_rows: List[List[Any]] = [[
        "ID", "Name", "Type", "KYC / Tax ID", "Phone", "Email", "Bank Account",
        "IFSC / SWIFT / IBAN", "Credit Rating", "Risk Tier", "Total Loans",
        f"Borrowed ({base_c})", f"Lent ({base_c})", "Notes",
    ]]
    for cp in cps:
        sheet5_rows.append([
            cp["id"], cp["name"], cp["party_type"], cp["kyc_id"], cp["phone"], cp["email"],
            cp["bank_account"], cp["ifsc_swift_iban"], cp["credit_rating"], cp["risk_tier"],
            cp["total_loans"], cp["borrowed_outstanding_base"], cp["lent_outstanding_base"],
            cp["notes"],
        ])

    sheets: List[Tuple[str, List[List[Any]]]] = [
        ("Executive Summary", sheet1_rows),
        ("All Loans Portfolio", sheet2_rows),
        ("Payment Ledger", sheet3_rows),
        ("Upcoming Schedules", sheet4_rows),
        ("Counterparties KYC", sheet5_rows),
    ]

    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        override_lines = "\n".join(
            f'<Override PartName="/xl/worksheets/sheet{i}.xml" '
            'ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.worksheet+xml"/>'
            for i in range(1, len(sheets) + 1)
        )
        content_types = (
            '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
            '<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">'
            '<Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>'
            '<Default Extension="xml" ContentType="application/xml"/>'
            '<Override PartName="/xl/workbook.xml" '
            'ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet.main+xml"/>'
            '<Override PartName="/xl/styles.xml" '
            'ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.styles+xml"/>'
            f"{override_lines}</Types>"
        )
        zf.writestr("[Content_Types].xml", content_types.encode("utf-8"))

        zf.writestr(
            "_rels/.rels",
            (
                '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
                '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
                '<Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/officeDocument" Target="xl/workbook.xml"/>'
                "</Relationships>"
            ).encode("utf-8"),
        )

        sheet_tags = "\n".join(
            f'<sheet name="{xml_escape(name)}" sheetId="{i}" r:id="rId{i}"/>'
            for i, (name, _) in enumerate(sheets, start=1)
        )
        zf.writestr(
            "xl/workbook.xml",
            (
                '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
                '<workbook xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main" '
                'xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships">'
                f"<sheets>{sheet_tags}</sheets></workbook>"
            ).encode("utf-8"),
        )

        wb_rels = "\n".join(
            f'<Relationship Id="rId{i}" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/worksheet" Target="worksheets/sheet{i}.xml"/>'
            for i in range(1, len(sheets) + 1)
        )
        wb_rels += (
            f'<Relationship Id="rId{len(sheets) + 1}" '
            'Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/styles" Target="styles.xml"/>'
        )
        zf.writestr(
            "xl/_rels/workbook.xml.rels",
            (
                '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
                '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
                f"{wb_rels}</Relationships>"
            ).encode("utf-8"),
        )

        styles_xml = (
            '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
            '<styleSheet xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main">'
            '<numFmts count="1"><numFmt numFmtId="164" formatCode="#,##0.00"/></numFmts>'
            '<fonts count="2">'
            '<font><sz val="11"/><name val="Calibri"/></font>'
            '<font><b/><color rgb="FFFFFFFF"/><sz val="11"/><name val="Calibri"/></font>'
            '</fonts>'
            '<fills count="3">'
            '<fill><patternFill patternType="none"/></fill>'
            '<fill><patternFill patternType="gray125"/></fill>'
            '<fill><patternFill patternType="solid"><fgColor rgb="FF0F172A"/></patternFill></fill>'
            '</fills>'
            '<borders count="1"><border><left/><right/><top/><bottom/><diagonal/></border></borders>'
            '<cellStyleXfs count="1"><xf numFmtId="0" fontId="0" fillId="0" borderId="0"/></cellStyleXfs>'
            '<cellXfs count="3">'
            '<xf numFmtId="0" fontId="0" fillId="0" borderId="0" xfId="0"/>'
            '<xf numFmtId="0" fontId="1" fillId="2" borderId="0" xfId="0" applyFont="1" applyFill="1"/>'
            '<xf numFmtId="164" fontId="0" fillId="0" borderId="0" xfId="0" applyNumberFormat="1"/>'
            '</cellXfs>'
            '</styleSheet>'
        )
        zf.writestr("xl/styles.xml", styles_xml.encode("utf-8"))

        for idx, (_, sheet_rows) in enumerate(sheets, start=1):
            zf.writestr(f"xl/worksheets/sheet{idx}.xml", _build_sheet_xml(sheet_rows))

    return buf.getvalue()


def build_csv_bytes(db: VaultDB, dataset: str = "loans") -> bytes:
    """Export loans, payments, schedules, counterparties, or audit log as UTF-8 BOM CSV."""
    ds = (dataset or "loans").lower()
    out = io.StringIO()
    writer = csv.writer(out)

    if ds == "payments":
        with db.connect() as conn:
            rows = conn.execute(
                """
                SELECT p.receipt_no, p.payment_date, l.loan_code, l.title, l.direction, l.currency,
                       p.payment_type, p.payment_mode, p.amount, p.principal_paid, p.interest_paid,
                       p.penalty_paid, p.fee_paid, p.reference_no, p.notes
                FROM payments p JOIN loans l ON l.id = p.loan_id
                ORDER BY p.payment_date DESC, p.id DESC
                """
            ).fetchall()
        writer.writerow([
            "Receipt No", "Payment Date", "Loan Code", "Title", "Direction", "Currency",
            "Type", "Mode", "Amount", "Principal", "Interest", "Penalty", "Fee", "Reference", "Notes",
        ])
        for r in rows:
            writer.writerow(list(r))
    elif ds == "counterparties":
        cps = db.list_counterparties()
        writer.writerow(["ID", "Name", "Type", "KYC ID", "Phone", "Email", "Bank Account", "IFSC/SWIFT", "Risk Tier"])
        for c in cps:
            writer.writerow([
                c["id"], c["name"], c["party_type"], c["kyc_id"], c["phone"],
                c["email"], c["bank_account"], c["ifsc_swift_iban"], c["risk_tier"],
            ])
    elif ds == "audit":
        logs = db.get_audit_log(500)
        writer.writerow(["ID", "Timestamp", "Entity", "Entity ID", "Action", "Summary"])
        for a in logs:
            writer.writerow([a["id"], a["created_at"], a["entity_type"], a["entity_id"], a["action"], a["summary"]])
    elif ds == "gl":
        with db.connect() as conn:
            rows = conn.execute(
                """
                SELECT p.payment_date, p.receipt_no, l.loan_code, l.direction, l.currency,
                       p.payment_type, p.payment_mode, p.amount, p.principal_paid,
                       p.interest_paid, p.penalty_paid, p.fee_paid,
                       COALESCE(c.name, 'Unassigned') AS counterparty_name
                FROM payments p
                JOIN loans l ON l.id = p.loan_id
                LEFT JOIN counterparties c ON c.id = l.counterparty_id
                ORDER BY p.payment_date ASC, p.id ASC
                """
            ).fetchall()
        writer.writerow([
            "Date", "Voucher / Receipt", "Loan Code", "Counterparty", "Currency",
            "Debit Account", "Credit Account", "Amount", "Narration",
        ])
        for r in rows:
            is_brw = r["direction"] == "BORROWED"
            bank_acct = f"Bank / {r['payment_mode']}"
            if float(r["principal_paid"]) > 0:
                dr = f"Loan Liability ({r['loan_code']})" if is_brw else bank_acct
                cr = bank_acct if is_brw else f"Loans Receivable ({r['loan_code']})"
                writer.writerow([r["payment_date"], r["receipt_no"], r["loan_code"], r["counterparty_name"], r["currency"], dr, cr, r["principal_paid"], f"Principal settlement - {r['payment_type']}"])
            if float(r["interest_paid"]) > 0:
                dr = "Interest Expense" if is_brw else bank_acct
                cr = bank_acct if is_brw else "Interest Income"
                writer.writerow([r["payment_date"], r["receipt_no"], r["loan_code"], r["counterparty_name"], r["currency"], dr, cr, r["interest_paid"], f"Interest component - {r['payment_type']}"])
            pen_fee = float(r["penalty_paid"]) + float(r["fee_paid"])
            if pen_fee > 0:
                dr = "Loan Fees & Penalties Expense" if is_brw else bank_acct
                cr = bank_acct if is_brw else "Late Fee & Charges Income"
                writer.writerow([r["payment_date"], r["receipt_no"], r["loan_code"], r["counterparty_name"], r["currency"], dr, cr, round(pen_fee, 2), "Fees / Penalty"])
    else:
        loans = db.list_loans()
        writer.writerow([
            "Loan Code", "Direction", "Category", "Title", "Counterparty", "Currency",
            "Principal", "Rate (%)", "Effective APR (%)", "Start Date", "First EMI Date",
            "Maturity / End Date", "Total EMIs", "Paid EMIs", "Remaining EMIs",
            "EMI", "Principal Paid", "Interest Paid", "Outstanding", "Repaid (%)",
            "Next Due Date", "Next Due Amt", "Overdue Amt", "Status", "Account / Ref", "Notes",
        ])
        for ln in loans:
            writer.writerow([
                ln["loan_code"], ln["direction"], ln["category"], ln["title"], ln["counterparty_name"],
                ln["currency"], ln["principal_base"], ln["interest_rate_annual"], ln["effective_apr"],
                ln["start_date"], ln["first_emi_date"], ln["maturity_date"],
                ln["total_installments"], ln["paid_installments"], ln["remaining_installments"],
                ln["emi_amount"], ln["total_principal_paid"], ln["total_interest_paid"],
                ln["outstanding_principal"], ln["repaid_pct"], ln["next_due_date"], ln["next_due_amount"],
                ln["overdue_amount"], ln["effective_status"], ln["account_number"], ln["notes"],
            ])

    return ("\ufeff" + out.getvalue()).encode("utf-8")


def export_json_snapshot(db: VaultDB) -> Dict[str, Any]:
    tables = [
        "counterparties", "loans", "schedule_installments", "payments",
        "rate_revisions", "documents", "reminders", "audit_log",
    ]
    data: Dict[str, Any] = {
        "schema_version": 1,
        "exported_at": utc_now_iso(),
        "settings": db.get_settings(),
        "tables": {},
    }
    with db.connect() as conn:
        for t in tables:
            rows = conn.execute(f"SELECT * FROM {t}").fetchall()
            data["tables"][t] = [dict(r) for r in rows]
    return data


def restore_json_snapshot(db: VaultDB, snapshot: Dict[str, Any]) -> Dict[str, Any]:
    """Restore tables from a JSON snapshot inside an atomic transaction."""
    if "tables" not in snapshot or "loans" not in snapshot["tables"]:
        raise ValueError("Invalid LoanVault JSON backup snapshot.")
    tables_order = [
        "counterparties", "loans", "schedule_installments", "payments",
        "rate_revisions", "documents", "reminders", "audit_log",
    ]
    with db.connect() as conn:
        for t in reversed(tables_order):
            conn.execute(f"DELETE FROM {t}")
        for t in tables_order:
            rows = snapshot["tables"].get(t, [])
            if not rows:
                continue
            cols = list(rows[0].keys())
            placeholders = ", ".join("?" for _ in cols)
            col_sql = ", ".join(cols)
            for row in rows:
                conn.execute(
                    f"INSERT INTO {t}({col_sql}) VALUES ({placeholders})",
                    [row.get(c) for c in cols],
                )
        if snapshot.get("settings"):
            for k in ("owner_name", "base_currency", "theme", "alert_lead_days"):
                if k in snapshot["settings"]:
                    conn.execute(
                        "INSERT INTO settings(key, value, updated_at) VALUES (?, ?, ?) "
                        "ON CONFLICT(key) DO UPDATE SET value=excluded.value, updated_at=excluded.updated_at",
                        (k, str(snapshot["settings"][k]), utc_now_iso()),
                    )
        db._audit(conn, "VAULT", 0, "RESTORE_JSON", "Restored vault from JSON backup snapshot")
    return {"restored_loans": len(snapshot["tables"].get("loans", []))}


def build_full_backup_zip(db: VaultDB) -> bytes:
    """Create a complete ZIP archive containing JSON snapshot, SQLite DB file, and uploaded documents."""
    snapshot = export_json_snapshot(db)
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        zf.writestr("vault_snapshot.json", json.dumps(snapshot, indent=2).encode("utf-8"))
        if db.db_path.exists():
            zf.write(db.db_path, arcname="loan_vault.db")
        if db.docs_dir.exists():
            for p in db.docs_dir.rglob("*"):
                if p.is_file():
                    rel = p.relative_to(db.data_dir).as_posix()
                    zf.write(p, arcname=rel)
    return buf.getvalue()


def render_loan_statement_html(db: VaultDB, loan_id: int) -> str:
    """Generate a clean, printable international-grade Loan Statement & Amortization Schedule."""
    ln = db.get_loan(loan_id)
    settings = db.get_settings()
    esc = lambda v: html.escape(str(v or ""))
    curr = esc(ln["currency"])

    sched_rows = "".join(
        f"""
        <tr>
          <td>{r['installment_no']}</td>
          <td>{esc(r['due_date'])}</td>
          <td class="num">{r['opening_balance']:,.2f}</td>
          <td class="num">{r['installment_amount']:,.2f}</td>
          <td class="num">{r['principal_component']:,.2f}</td>
          <td class="num">{r['interest_component']:,.2f}</td>
          <td class="num">{r['closing_balance']:,.2f}</td>
          <td><span class="badge st-{esc(r['status']).lower()}">{esc(r['status'])}</span></td>
        </tr>
        """
        for r in ln["schedule"]
    )

    pay_rows = "".join(
        f"""
        <tr>
          <td>{esc(p['receipt_no'])}</td>
          <td>{esc(p['payment_date'])}</td>
          <td>{esc(p['payment_type'])}</td>
          <td>{esc(p['payment_mode'])}</td>
          <td class="num">{p['amount']:,.2f}</td>
          <td class="num">{p['principal_paid']:,.2f}</td>
          <td class="num">{p['interest_paid']:,.2f}</td>
          <td>{esc(p['reference_no'])}</td>
        </tr>
        """
        for p in ln["payments"]
    ) or '<tr><td colspan="8" style="text-align:center;color:#64748b">No payments recorded yet.</td></tr>'

    return f"""<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="UTF-8">
<title>Loan Statement - {esc(ln['loan_code'])}</title>
<style>
  body {{ font-family: 'Segoe UI', Arial, sans-serif; color: #0f172a; margin: 28px; font-size: 12px; }}
  .header {{ display: flex; justify-content: space-between; align-items: flex-start; border-bottom: 2px solid #0f172a; padding-bottom: 14px; margin-bottom: 18px; }}
  h1 {{ margin: 0 0 4px; font-size: 20px; }}
  .sub {{ color: #475569; font-size: 12px; }}
  .grid {{ display: grid; grid-template-columns: repeat(4, 1fr); gap: 10px; margin-bottom: 18px; }}
  .card {{ border: 1px solid #cbd5e1; border-radius: 6px; padding: 10px; background: #f8fafc; }}
  .card .lbl {{ font-size: 10px; text-transform: uppercase; color: #64748b; font-weight: 700; }}
  .card .val {{ font-size: 15px; font-weight: 700; margin-top: 3px; }}
  h2 {{ font-size: 13px; text-transform: uppercase; letter-spacing: .04em; color: #334155; margin: 18px 0 8px; }}
  table {{ width: 100%; border-collapse: collapse; margin-bottom: 16px; }}
  th, td {{ border: 1px solid #e2e8f0; padding: 6px 8px; text-align: left; }}
  th {{ background: #0f172a; color: #fff; font-size: 11px; }}
  td.num {{ text-align: right; font-variant-numeric: tabular-nums; }}
  .badge {{ padding: 2px 6px; border-radius: 4px; font-size: 10px; font-weight: 700; background: #e2e8f0; }}
  .st-paid {{ background: #dcfce7; color: #166534; }}
  .st-overdue {{ background: #fee2e2; color: #991b1b; }}
  .toolbar {{ margin-bottom: 16px; }}
  .btn {{ background: #0f172a; color: #fff; border: none; padding: 8px 14px; border-radius: 6px; cursor: pointer; font-weight: 600; }}
  @media print {{ .toolbar {{ display: none; }} body {{ margin: 12px; }} }}
</style>
</head>
<body>
  <div class="toolbar"><button class="btn" onclick="window.print()">Print / Save as PDF</button></div>
  <div class="header">
    <div>
      <h1>{esc(settings['owner_name'])} — Official Loan Statement</h1>
      <div class="sub">{esc(ln['loan_code'])} · {esc(ln['title'])} ({esc(ln['direction'])} · {esc(ln['category'])})</div>
      <div class="sub">Counterparty: <strong>{esc(ln['counterparty_name'])}</strong> | Account: {esc(ln['account_number'] or '—')} | IFSC/SWIFT: {esc(ln['ifsc_swift_iban'] or '—')}</div>
    </div>
    <div style="text-align:right">
      <div><strong>Status:</strong> {esc(ln['effective_status'])}</div>
      <div class="sub">Generated: {esc(utc_now_iso())}</div>
      <div class="sub">Currency: {curr}</div>
    </div>
  </div>

  <div class="grid">
    <div class="card"><div class="lbl">Principal Disbursed</div><div class="val">{curr} {ln['principal_base']:,.2f}</div></div>
    <div class="card"><div class="lbl">Outstanding Principal</div><div class="val">{curr} {ln['outstanding_principal']:,.2f}</div></div>
    <div class="card"><div class="lbl">Interest Rate / Eff. APR</div><div class="val">{ln['interest_rate_annual']}% / {ln['effective_apr']}%</div></div>
    <div class="card"><div class="lbl">Installment ({esc(ln['repayment_frequency'])})</div><div class="val">{curr} {ln['emi_amount']:,.2f}</div></div>
    <div class="card"><div class="lbl">Principal Repaid</div><div class="val">{curr} {ln['total_principal_paid']:,.2f}</div></div>
    <div class="card"><div class="lbl">Interest Paid</div><div class="val">{curr} {ln['total_interest_paid']:,.2f}</div></div>
    <div class="card"><div class="lbl">Next Due Date</div><div class="val">{esc(ln['next_due_date'] or 'Settled')}</div></div>
    <div class="card"><div class="lbl">Maturity Date</div><div class="val">{esc(ln['maturity_date'])}</div></div>
  </div>

  <h2>Payment Ledger</h2>
  <table>
    <thead><tr><th>Receipt #</th><th>Date</th><th>Type</th><th>Mode</th><th>Amount</th><th>Principal</th><th>Interest</th><th>Reference</th></tr></thead>
    <tbody>{pay_rows}</tbody>
  </table>

  <h2>Amortization Schedule</h2>
  <table>
    <thead><tr><th>#</th><th>Due Date</th><th>Opening</th><th>Installment</th><th>Principal</th><th>Interest</th><th>Closing</th><th>Status</th></tr></thead>
    <tbody>{sched_rows}</tbody>
  </table>
</body>
</html>"""


def render_payment_receipt_html(db: VaultDB, payment_id: int) -> str:
    """Generate an international-format payment receipt for a single transaction."""
    with db.connect() as conn:
        row = conn.execute(
            """
            SELECT p.*, l.loan_code, l.title, l.direction, l.currency, l.account_number,
                   COALESCE(c.name, 'Unassigned') AS counterparty_name
            FROM payments p
            JOIN loans l ON l.id = p.loan_id
            LEFT JOIN counterparties c ON c.id = l.counterparty_id
            WHERE p.id = ?
            """,
            (payment_id,),
        ).fetchone()
    if not row:
        raise ValueError("Payment not found.")
    p = dict(row)
    settings = db.get_settings()
    esc = lambda v: html.escape(str(v or ""))
    curr = esc(p["currency"])
    return f"""<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="UTF-8">
<title>Receipt {esc(p['receipt_no'])}</title>
<style>
  body {{ font-family: 'Segoe UI', Arial, sans-serif; background: #f1f5f9; margin: 24px; color: #0f172a; }}
  .box {{ max-width: 680px; margin: 0 auto; background: #fff; border: 1px solid #cbd5e1; border-radius: 10px; padding: 28px; }}
  .top {{ display: flex; justify-content: space-between; border-bottom: 2px solid #0f172a; padding-bottom: 12px; margin-bottom: 18px; }}
  .amt {{ background: #f8fafc; border: 1px solid #cbd5e1; padding: 14px; border-radius: 8px; display: flex; justify-content: space-between; align-items: center; margin-bottom: 16px; }}
  .amt strong {{ font-size: 22px; }}
  table {{ width: 100%; border-collapse: collapse; margin-bottom: 16px; font-size: 13px; }}
  td {{ padding: 8px 6px; border-bottom: 1px solid #e2e8f0; }}
  td.lbl {{ color: #64748b; width: 40%; }}
  td.val {{ font-weight: 600; text-align: right; }}
  .btn {{ background: #0f172a; color: #fff; border: none; padding: 8px 14px; border-radius: 6px; cursor: pointer; margin-bottom: 12px; }}
  @media print {{ .btn {{ display: none; }} body {{ background: #fff; margin: 0; }} .box {{ border: none; }} }}
</style>
</head>
<body>
  <div class="box">
    <button class="btn" onclick="window.print()">Print / Save PDF Receipt</button>
    <div class="top">
      <div>
        <h2 style="margin:0">{esc(settings['owner_name'])}</h2>
        <div style="color:#64748b;font-size:12px">Official Loan Payment Receipt</div>
      </div>
      <div style="text-align:right;font-size:12px">
        <div><strong>Receipt:</strong> {esc(p['receipt_no'])}</div>
        <div><strong>Date:</strong> {esc(p['payment_date'])}</div>
      </div>
    </div>
    <div class="amt">
      <span>Total Settled ({esc(p['payment_type'])})</span>
      <strong>{curr} {p['amount']:,.2f}</strong>
    </div>
    <table>
      <tr><td class="lbl">Loan Code & Title</td><td class="val">{esc(p['loan_code'])} · {esc(p['title'])}</td></tr>
      <tr><td class="lbl">Direction / Party</td><td class="val">{esc(p['direction'])} · {esc(p['counterparty_name'])}</td></tr>
      <tr><td class="lbl">Principal Portion</td><td class="val">{curr} {p['principal_paid']:,.2f}</td></tr>
      <tr><td class="lbl">Interest Portion</td><td class="val">{curr} {p['interest_paid']:,.2f}</td></tr>
      <tr><td class="lbl">Penalty / Fees</td><td class="val">{curr} {p['penalty_paid'] + p['fee_paid']:,.2f}</td></tr>
      <tr><td class="lbl">Payment Mode</td><td class="val">{esc(p['payment_mode'])}</td></tr>
      <tr><td class="lbl">Bank Reference / UTR</td><td class="val">{esc(p['reference_no'] or '—')}</td></tr>
      <tr><td class="lbl">Notes</td><td class="val">{esc(p['notes'] or '—')}</td></tr>
    </table>
    <div style="font-size:11px;color:#64748b;text-align:center">Generated by LoanVault Pro · {esc(utc_now_iso())}</div>
  </div>
</body>
</html>"""


def render_all_loans_report_html(db: VaultDB, filters: Dict[str, str] | None = None) -> str:
    """Generate a complete printable Master Portfolio Report of all loans with start/end dates, counts & full details."""
    loans = db.list_loans(filters or {})
    dash = db.get_dashboard()
    settings = db.get_settings()
    s = dash["summary"]
    base_c = dash["base_currency"]
    esc = lambda v: html.escape(str(v or ""))

    total_count = len(loans)
    active_count = sum(1 for x in loans if x["effective_status"] in ("ACTIVE", "OVERDUE"))
    overdue_count = sum(1 for x in loans if x["effective_status"] == "OVERDUE")
    closed_count = sum(1 for x in loans if x["effective_status"] in ("CLOSED", "FORECLOSED", "WRITTEN_OFF"))
    borrowed_cnt = sum(1 for x in loans if x["direction"] == "BORROWED")
    lent_cnt = sum(1 for x in loans if x["direction"] == "LENT")
    total_emis_paid = sum(int(x["paid_installments"]) for x in loans)
    total_emis_rem = sum(int(x["remaining_installments"]) for x in loans)

    rows_html = "".join(
        f"""
        <tr>
          <td>
            <strong>{esc(ln['loan_code'])}</strong><br>
            <span>{esc(ln['title'])}</span><br>
            <span class="sub">{esc(ln['category'])} &middot; {esc(ln['interest_type'])}</span>
          </td>
          <td>
            <span class="badge {'b-brw' if ln['direction']=='BORROWED' else 'b-lnt'}">{esc(ln['direction'])}</span><br>
            <strong>{esc(ln['counterparty_name'])}</strong><br>
            <span class="sub">Acct: {esc(ln['account_number'] or '—')}</span>
          </td>
          <td>
            <div><strong>Start:</strong> {esc(ln['start_date'])}</div>
            <div><strong>1st EMI:</strong> {esc(ln['first_emi_date'])}</div>
            <div><strong>End:</strong> {esc(ln['maturity_date'])}</div>
          </td>
          <td class="num">
            <div><strong>{ln['paid_installments']}</strong> / {ln['total_installments']} Paid</div>
            <div class="sub">{ln['remaining_installments']} Remaining</div>
            <div class="sub">{ln['tenure_months']} mo ({esc(ln['repayment_frequency'])})</div>
          </td>
          <td class="num">
            <div><strong>{esc(ln['currency'])} {ln['principal_base']:,.2f}</strong></div>
            <div class="sub">{ln['interest_rate_annual']}% (APR {ln['effective_apr']}%)</div>
            <div class="sub">EMI: {esc(ln['currency'])} {ln['emi_amount']:,.2f}</div>
          </td>
          <td class="num">
            <div>Prin: {esc(ln['currency'])} {ln['total_principal_paid']:,.2f}</div>
            <div>Int: {esc(ln['currency'])} {ln['total_interest_paid']:,.2f}</div>
            <div class="sub">{ln['repaid_pct']}% repaid</div>
          </td>
          <td class="num">
            <strong style="font-size:12.5px">{esc(ln['currency'])} {ln['outstanding_principal']:,.2f}</strong><br>
            <span class="sub">Next: {esc(ln['next_due_date'] or 'Settled')}</span>
            {f'<br><span class="ov">Overdue: {ln["overdue_amount"]:,.2f}</span>' if ln['overdue_amount'] > 0 else ''}
          </td>
          <td>
            <span class="badge st-{esc(ln['effective_status']).lower()}">{esc(ln['effective_status'])}</span><br>
            <span class="sub">{esc(ln['autopay_mandate'])}</span><br>
            <span class="sub">{esc(ln['collateral_type'])}</span>
          </td>
        </tr>
        """
        for ln in loans
    ) or '<tr><td colspan="8" style="text-align:center;color:#64748b;padding:24px">No loans recorded in vault yet.</td></tr>'

    return f"""<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="UTF-8">
<title>All Loans Master Report — {esc(settings['owner_name'])}</title>
<style>
  body {{ font-family: 'Segoe UI', Arial, sans-serif; color: #0f172a; margin: 24px; font-size: 11.5px; }}
  .head {{ display: flex; justify-content: space-between; align-items: flex-start; border-bottom: 2px solid #0f172a; padding-bottom: 12px; margin-bottom: 16px; }}
  h1 {{ margin: 0 0 4px; font-size: 20px; }}
  .sub {{ color: #64748b; font-size: 10.5px; }}
  .ov {{ color: #b91c1c; font-weight: 700; font-size: 10.5px; }}
  .kpis {{ display: grid; grid-template-columns: repeat(6, 1fr); gap: 8px; margin-bottom: 16px; }}
  .card {{ border: 1px solid #cbd5e1; border-radius: 6px; padding: 9px; background: #f8fafc; }}
  .card .lbl {{ font-size: 9.5px; text-transform: uppercase; color: #64748b; font-weight: 700; }}
  .card .val {{ font-size: 14px; font-weight: 800; margin-top: 3px; }}
  table {{ width: 100%; border-collapse: collapse; }}
  th, td {{ border: 1px solid #cbd5e1; padding: 7px; text-align: left; vertical-align: top; }}
  th {{ background: #0f172a; color: #fff; font-size: 10.5px; text-transform: uppercase; }}
  td.num {{ text-align: right; font-variant-numeric: tabular-nums; }}
  .badge {{ display: inline-block; padding: 2px 6px; border-radius: 4px; font-size: 9.5px; font-weight: 700; }}
  .b-brw {{ background: #fef3c7; color: #92400e; }}
  .b-lnt {{ background: #dcfce7; color: #166534; }}
  .st-active {{ background: #dbeafe; color: #1e40af; }}
  .st-overdue {{ background: #fee2e2; color: #991b1b; }}
  .st-closed, .st-foreclosed {{ background: #dcfce7; color: #166534; }}
  .toolbar {{ margin-bottom: 14px; display: flex; gap: 8px; }}
  .btn {{ background: #0f172a; color: #fff; border: none; padding: 8px 14px; border-radius: 6px; cursor: pointer; font-weight: 600; text-decoration: none; font-size: 12px; }}
  @media print {{ .toolbar {{ display: none; }} body {{ margin: 8px; }} @page {{ size: landscape; margin: 10mm; }} }}
</style>
</head>
<body>
  <div class="toolbar">
    <button class="btn" onclick="window.print()">Print / Save PDF Master Report</button>
    <a class="btn" href="/api/export/xlsx" style="background:#059669">Download Excel (.xlsx)</a>
    <a class="btn" href="/api/export/csv?dataset=loans" style="background:#2563eb">Download CSV</a>
  </div>
  <div class="head">
    <div>
      <h1>{esc(settings['owner_name'])} — All Loans Master Portfolio Report</h1>
      <div class="sub">Complete Registry: Start &amp; Maturity Dates, Installment Counts, Balances, Collateral &amp; Status</div>
    </div>
    <div style="text-align:right">
      <div><strong>Generated:</strong> {esc(utc_now_iso())}</div>
      <div class="sub">Base Reporting Currency: {esc(base_c)}</div>
    </div>
  </div>
  <div class="kpis">
    <div class="card"><div class="lbl">Total Loans</div><div class="val">{total_count}</div><div class="sub">{borrowed_cnt} Borrowed · {lent_cnt} Lent</div></div>
    <div class="card"><div class="lbl">Active / Overdue / Closed</div><div class="val">{active_count} / {overdue_count} / {closed_count}</div><div class="sub">Portfolio status count</div></div>
    <div class="card"><div class="lbl">Installments (Paid / Rem)</div><div class="val">{total_emis_paid} / {total_emis_rem}</div><div class="sub">Across listed loans</div></div>
    <div class="card"><div class="lbl">Borrowed Outstanding</div><div class="val">{esc(base_c)} {s['total_borrowed_outstanding']:,.2f}</div><div class="sub">Avg {s['weighted_avg_borrowed_rate']}% p.a.</div></div>
    <div class="card"><div class="lbl">Lent Outstanding</div><div class="val">{esc(base_c)} {s['total_lent_outstanding']:,.2f}</div><div class="sub">Avg {s['weighted_avg_lent_rate']}% p.a.</div></div>
    <div class="card"><div class="lbl">Net Loan Position</div><div class="val">{esc(base_c)} {s['net_position']:,.2f}</div><div class="sub">Monthly Net: {s['net_monthly_cashflow']:,.2f}</div></div>
  </div>
  <table>
    <thead>
      <tr>
        <th>Loan &amp; Category</th>
        <th>Direction &amp; Party</th>
        <th>Start &rarr; End Dates</th>
        <th class="num">Installments</th>
        <th class="num">Principal / Rate / EMI</th>
        <th class="num">Paid Breakdown</th>
        <th class="num">Outstanding &amp; Next Due</th>
        <th>Status &amp; Security</th>
      </tr>
    </thead>
    <tbody>{rows_html}</tbody>
  </table>
</body>
</html>"""


def render_counterparty_statement_html(db: VaultDB, cp_id: int) -> str:
    """Generate a customer/counterparty passbook statement across all linked loans."""
    cps = [c for c in db.list_counterparties() if c["id"] == cp_id]
    if not cps:
        raise ValueError("Customer / Counterparty not found.")
    cp = cps[0]
    loans = db.list_loans({"counterparty_id": str(cp_id)})
    settings = db.get_settings()
    esc = lambda v: html.escape(str(v or ""))

    with db.connect() as conn:
        pays = [
            dict(r)
            for r in conn.execute(
                """
                SELECT p.*, l.loan_code, l.title, l.currency
                FROM payments p JOIN loans l ON l.id = p.loan_id
                WHERE l.counterparty_id = ?
                ORDER BY p.payment_date DESC, p.id DESC
                """,
                (cp_id,),
            ).fetchall()
        ]

    loan_rows = "".join(
        f"""
        <tr>
          <td><strong>{esc(ln['loan_code'])}</strong> · {esc(ln['title'])}</td>
          <td>{esc(ln['direction'])}</td>
          <td>{esc(ln['start_date'])} &rarr; {esc(ln['maturity_date'])}</td>
          <td class="num">{ln['paid_installments']}/{ln['total_installments']} ({ln['remaining_installments']} left)</td>
          <td class="num">{esc(ln['currency'])} {ln['principal_base']:,.2f}</td>
          <td class="num">{esc(ln['currency'])} {ln['total_paid']:,.2f}</td>
          <td class="num"><strong>{esc(ln['currency'])} {ln['outstanding_principal']:,.2f}</strong></td>
          <td>{esc(ln['effective_status'])}</td>
        </tr>
        """
        for ln in loans
    ) or '<tr><td colspan="8" style="text-align:center;color:#64748b">No loans linked to this customer.</td></tr>'

    pay_rows = "".join(
        f"""
        <tr>
          <td>{esc(p['receipt_no'])}</td>
          <td>{esc(p['payment_date'])}</td>
          <td>{esc(p['loan_code'])}</td>
          <td>{esc(p['payment_type'])} ({esc(p['payment_mode'])})</td>
          <td class="num">{esc(p['currency'])} {p['amount']:,.2f}</td>
          <td class="num">{esc(p['currency'])} {p['principal_paid']:,.2f}</td>
          <td class="num">{esc(p['currency'])} {p['interest_paid']:,.2f}</td>
        </tr>
        """
        for p in pays
    ) or '<tr><td colspan="7" style="text-align:center;color:#64748b">No payments logged yet.</td></tr>'

    return f"""<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="UTF-8">
<title>Customer Passbook — {esc(cp['name'])}</title>
<style>
  body {{ font-family: 'Segoe UI', Arial, sans-serif; color: #0f172a; margin: 24px; font-size: 12px; }}
  .head {{ display: flex; justify-content: space-between; border-bottom: 2px solid #0f172a; padding-bottom: 12px; margin-bottom: 16px; }}
  h1 {{ margin: 0 0 4px; font-size: 19px; }}
  .sub {{ color: #64748b; font-size: 11.5px; }}
  table {{ width: 100%; border-collapse: collapse; margin-bottom: 18px; }}
  th, td {{ border: 1px solid #cbd5e1; padding: 7px 8px; text-align: left; }}
  th {{ background: #0f172a; color: #fff; font-size: 11px; }}
  td.num {{ text-align: right; font-variant-numeric: tabular-nums; }}
  .btn {{ background: #0f172a; color: #fff; border: none; padding: 8px 14px; border-radius: 6px; cursor: pointer; margin-bottom: 12px; }}
  @media print {{ .btn {{ display: none; }} body {{ margin: 10px; }} }}
</style>
</head>
<body>
  <button class="btn" onclick="window.print()">Print / Save Customer Passbook PDF</button>
  <div class="head">
    <div>
      <h1>{esc(settings['owner_name'])} — Customer Loan Passbook</h1>
      <div class="sub"><strong>Customer / Party:</strong> {esc(cp['name'])} ({esc(cp['party_type'])}) | KYC: {esc(cp['kyc_id'] or '—')}</div>
      <div class="sub">Phone: {esc(cp['phone'] or '—')} | Email: {esc(cp['email'] or '—')} | Bank/IFSC: {esc(cp['ifsc_swift_iban'] or '—')}</div>
    </div>
    <div style="text-align:right">
      <div><strong>Total Loans:</strong> {len(loans)}</div>
      <div class="sub">Generated: {esc(utc_now_iso())}</div>
    </div>
  </div>
  <h3>Active &amp; Historical Loans</h3>
  <table>
    <thead><tr><th>Loan</th><th>Direction</th><th>Start &rarr; End</th><th class="num">Installments</th><th class="num">Principal</th><th class="num">Total Paid</th><th class="num">Outstanding</th><th>Status</th></tr></thead>
    <tbody>{loan_rows}</tbody>
  </table>
  <h3>Complete Payment History</h3>
  <table>
    <thead><tr><th>Receipt #</th><th>Date</th><th>Loan Code</th><th>Type / Mode</th><th class="num">Amount</th><th class="num">Principal</th><th class="num">Interest</th></tr></thead>
    <tbody>{pay_rows}</tbody>
  </table>
</body>
</html>"""


