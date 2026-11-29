"""
LoanVault Pro - Multi-Tenant Enterprise Web Server & REST API

Supports:
- Free Business & Customer Accounts (Google Sign-In + Email/Password Registration)
- Strict Per-User Data Isolation (separate SQLite DB + Document Vault per user)
- Optional Secondary Vault PIN Lock per workspace
- Full Loan Lifecycle, Amortization, Prepayment, Restructuring, Exports & Reports
"""

from __future__ import annotations

import base64
import json
import mimetypes
import os
import socket
import sys
import threading
import webbrowser
from datetime import date
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any, Dict, Optional, Set, Tuple
from urllib.parse import parse_qs, unquote, urlparse

BASE_DIR = Path(__file__).resolve().parent
if str(BASE_DIR) not in sys.path:
    sys.path.insert(0, str(BASE_DIR))

from app.accounts import AccountsManager
from app.export_engine import (
    build_csv_bytes,
    build_full_backup_zip,
    build_xlsx_workbook,
    export_json_snapshot,
    render_all_loans_report_html,
    render_counterparty_statement_html,
    render_loan_statement_html,
    render_payment_receipt_html,
    restore_json_snapshot,
)
from app.finance_engine import generate_amortization_schedule
from app.seed_demo import load_demo_portfolio
from app.vault_db import VaultDB

DEFAULT_PORT = 8090
MAX_UPLOAD_BYTES = 25 * 1024 * 1024


class VaultRuntime:
    """Manages master accounts and cached per-user isolated VaultDB instances."""

    def __init__(self, data_dir: Path, static_dir: Path):
        self.data_dir = Path(data_dir)
        self.static_dir = Path(static_dir)
        self.accounts = AccountsManager(self.data_dir)
        self._vault_cache: Dict[str, VaultDB] = {}
        self._pin_unlocked_tokens: Set[str] = set()
        self._lock = threading.Lock()

    def get_user_db(self, user: Dict[str, Any]) -> VaultDB:
        slug = user["user_slug"]
        with self._lock:
            db = self._vault_cache.get(slug)
            if db is None:
                user_dir = self.accounts.get_user_data_dir(user)
                is_new = not (user_dir / "loan_vault.db").exists()
                db = VaultDB(user_dir)
                if is_new:
                    biz_title = (user.get("business_name") or user.get("full_name") or "").strip()
                    if biz_title:
                        db.update_settings({"owner_name": biz_title})
                self._vault_cache[slug] = db
            return db

    def is_pin_locked(self, db: VaultDB, token: Optional[str]) -> bool:
        settings = db.get_settings()
        if not settings["pin_enabled"]:
            return False
        if not token:
            return True
        with self._lock:
            return token not in self._pin_unlocked_tokens

    def mark_pin_unlocked(self, token: Optional[str]) -> None:
        if not token:
            return
        with self._lock:
            self._pin_unlocked_tokens.add(token)

    def revoke_pin_token(self, token: Optional[str]) -> None:
        if not token:
            return
        with self._lock:
            self._pin_unlocked_tokens.discard(token)


def get_lan_ip() -> str:
    ip = "127.0.0.1"
    try:
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
            s.connect(("8.8.8.8", 80))
            ip = s.getsockname()[0]
    except Exception:
        pass
    return ip


def make_handler(runtime: VaultRuntime):
    class LoanVaultHandler(BaseHTTPRequestHandler):
        protocol_version = "HTTP/1.1"

        def log_message(self, format: str, *args: Any) -> None:
            pass

        def _extract_token(self) -> Optional[str]:
            hdr = self.headers.get("X-Vault-Token")
            if hdr:
                return hdr.strip()
            cookie_hdr = self.headers.get("Cookie", "")
            for part in cookie_hdr.split(";"):
                if "=" in part:
                    k, v = part.strip().split("=", 1)
                    if k == "lv_session":
                        return v.strip()
            return None

        def _send_json(self, code: int, data: Any, extra_headers: Optional[Dict[str, str]] = None) -> None:
            body = json.dumps(data).encode("utf-8")
            self.send_response(code)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-store")
            if extra_headers:
                for k, v in extra_headers.items():
                    self.send_header(k, v)
            self.end_headers()
            self.wfile.write(body)

        def _send_bytes(
            self,
            code: int,
            content_type: str,
            raw: bytes,
            download_filename: Optional[str] = None,
        ) -> None:
            self.send_response(code)
            self.send_header("Content-Type", content_type)
            self.send_header("Content-Length", str(len(raw)))
            self.send_header("Cache-Control", "no-store")
            if download_filename:
                safe_fname = "".join(ch if ch.isalnum() or ch in "._-" else "_" for ch in download_filename)
                self.send_header("Content-Disposition", f'attachment; filename="{safe_fname}"')
            self.end_headers()
            self.wfile.write(raw)

        def _read_json_body(self) -> Dict[str, Any]:
            length = int(self.headers.get("Content-Length", 0) or 0)
            if length > MAX_UPLOAD_BYTES:
                raise ValueError("Payload exceeds 25 MB size limit.")
            raw = self.rfile.read(length) if length > 0 else b"{}"
            if not raw:
                return {}
            return json.loads(raw.decode("utf-8"))

        def _require_context(self) -> Optional[Tuple[Dict[str, Any], VaultDB, str]]:
            token = self._extract_token()
            user = runtime.accounts.get_session_user(token)
            if not user:
                self._send_json(401, {"error": "Please sign in to access your LoanVault.", "auth_required": True})
                return None
            db = runtime.get_user_db(user)
            if runtime.is_pin_locked(db, token):
                self._send_json(401, {"error": "Secondary Vault PIN is locked.", "pin_locked": True})
                return None
            return user, db, token or ""

        def _require_user_only(self) -> Optional[Tuple[Dict[str, Any], VaultDB, str]]:
            token = self._extract_token()
            user = runtime.accounts.get_session_user(token)
            if not user:
                self._send_json(401, {"error": "Please sign in first.", "auth_required": True})
                return None
            return user, runtime.get_user_db(user), token or ""

        def _serve_static(self, rel_path: str) -> None:
            clean = "index.html" if rel_path in ("", "/") else rel_path.lstrip("/")
            target = (runtime.static_dir / clean).resolve()
            if not str(target).startswith(str(runtime.static_dir.resolve())) or not target.is_file():
                self._send_json(404, {"error": "Asset not found."})
                return
            mime, _ = mimetypes.guess_type(str(target))
            self._send_bytes(200, mime or "application/octet-stream", target.read_bytes())

        def do_OPTIONS(self) -> None:
            self.send_response(204)
            self.send_header("Access-Control-Allow-Origin", "*")
            self.send_header("Access-Control-Allow-Methods", "GET, POST, PUT, DELETE, OPTIONS")
            self.send_header("Access-Control-Allow-Headers", "Content-Type, X-Vault-Token")
            self.end_headers()

        def do_GET(self) -> None:
            parsed = urlparse(self.path)
            path = unquote(parsed.path)
            qs = {k: v[0] for k, v in parse_qs(parsed.query).items()}

            if not path.startswith("/api/"):
                return self._serve_static(path)

            try:
                if path == "/api/health":
                    return self._send_json(200, {"status": "ok", "service": "LoanVault Pro"})

                if path == "/api/auth/status":
                    token = self._extract_token()
                    user = runtime.accounts.get_session_user(token)
                    cfg = runtime.accounts.get_public_config()
                    if not user:
                        return self._send_json(200, {
                            "authenticated": False,
                            "user": None,
                            "pin_enabled": False,
                            "pin_locked": False,
                            **cfg,
                        })
                    db = runtime.get_user_db(user)
                    settings = db.get_settings()
                    return self._send_json(200, {
                        "authenticated": True,
                        "user": user,
                        "pin_enabled": settings["pin_enabled"],
                        "pin_locked": runtime.is_pin_locked(db, token),
                        "owner_name": settings["owner_name"],
                        **cfg,
                    })

                ctx = self._require_context()
                if not ctx:
                    return
                user, user_db, _ = ctx

                if path == "/api/network-info":
                    port = self.server.server_address[1]
                    lan_ip = get_lan_ip()
                    return self._send_json(200, {
                        "local_url": f"http://localhost:{port}",
                        "lan_url": f"http://{lan_ip}:{port}",
                        "lan_ip": lan_ip,
                        "port": port,
                    })

                if path == "/api/settings":
                    settings = user_db.get_settings()
                    settings["google_client_id"] = runtime.accounts.get_public_config()["google_client_id"]
                    settings["user"] = user
                    return self._send_json(200, settings)

                if path == "/api/dashboard":
                    return self._send_json(200, user_db.get_dashboard())

                if path == "/api/search":
                    return self._send_json(200, user_db.search_vault(qs.get("q", "")))

                if path == "/api/calendar":
                    return self._send_json(200, user_db.get_calendar(qs.get("month")))

                if path == "/api/audit":
                    return self._send_json(200, user_db.get_audit_log(int(qs.get("limit", 120))))

                if path == "/api/counterparties":
                    return self._send_json(200, user_db.list_counterparties())

                if path.startswith("/api/counterparties/") and path.endswith("/statement"):
                    cp_id = int(path.split("/")[3])
                    html_doc = render_counterparty_statement_html(user_db, cp_id)
                    return self._send_bytes(200, "text/html; charset=utf-8", html_doc.encode("utf-8"))

                if path == "/api/loans":
                    return self._send_json(200, user_db.list_loans(qs))

                if path.startswith("/api/loans/") and path.endswith("/statement"):
                    loan_id = int(path.split("/")[3])
                    html_doc = render_loan_statement_html(user_db, loan_id)
                    return self._send_bytes(200, "text/html; charset=utf-8", html_doc.encode("utf-8"))

                if path.startswith("/api/loans/") and len(path.split("/")) == 4:
                    loan_id = int(path.split("/")[3])
                    return self._send_json(200, user_db.get_loan(loan_id))

                if path.startswith("/api/payments/") and path.endswith("/receipt"):
                    pay_id = int(path.split("/")[3])
                    html_doc = render_payment_receipt_html(user_db, pay_id)
                    return self._send_bytes(200, "text/html; charset=utf-8", html_doc.encode("utf-8"))

                if path == "/api/analytics/payoff-planner":
                    extra = float(qs.get("extra_budget", 0) or 0)
                    return self._send_json(200, user_db.simulate_payoff_planner(extra))

                if path.startswith("/api/documents/") and path.endswith("/download"):
                    doc_id = int(path.split("/")[3])
                    doc = user_db.get_document(doc_id)
                    fpath = (user_db.data_dir / doc["stored_relpath"]).resolve()
                    if not fpath.is_file():
                        return self._send_json(404, {"error": "Stored file missing on disk."})
                    disp = "inline" if qs.get("inline") == "1" else "attachment"
                    safe_name = "".join(ch if ch.isalnum() or ch in "._-" else "_" for ch in doc["original_filename"])
                    self.send_response(200)
                    self.send_header("Content-Type", doc["mime_type"] or "application/octet-stream")
                    self.send_header("Content-Length", str(fpath.stat().st_size))
                    self.send_header("Content-Disposition", f'{disp}; filename="{safe_name}"')
                    self.end_headers()
                    self.wfile.write(fpath.read_bytes())
                    return

                if path == "/api/reports/all-loans":
                    html_doc = render_all_loans_report_html(user_db, qs)
                    return self._send_bytes(200, "text/html; charset=utf-8", html_doc.encode("utf-8"))

                if path == "/api/export/xlsx":
                    raw = build_xlsx_workbook(user_db)
                    fname = f"LoanVault_Portfolio_{date.today().isoformat()}.xlsx"
                    return self._send_bytes(
                        200,
                        "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
                        raw,
                        download_filename=fname,
                    )

                if path == "/api/export/csv":
                    ds = qs.get("dataset", "loans")
                    raw = build_csv_bytes(user_db, ds)
                    fname = f"LoanVault_{ds}_{date.today().isoformat()}.csv"
                    return self._send_bytes(200, "text/csv; charset=utf-8", raw, download_filename=fname)

                if path == "/api/export/json":
                    snap = json.dumps(export_json_snapshot(user_db), indent=2).encode("utf-8")
                    fname = f"LoanVault_Backup_{date.today().isoformat()}.json"
                    return self._send_bytes(200, "application/json; charset=utf-8", snap, download_filename=fname)

                if path == "/api/export/zip":
                    raw = build_full_backup_zip(user_db)
                    fname = f"LoanVault_FullBackup_{date.today().isoformat()}.zip"
                    return self._send_bytes(200, "application/zip", raw, download_filename=fname)

                return self._send_json(404, {"error": f"Unknown GET endpoint: {path}"})
            except ValueError as ve:
                return self._send_json(400, {"error": str(ve)})
            except Exception as exc:
                return self._send_json(500, {"error": str(exc)})

        def do_POST(self) -> None:
            parsed = urlparse(self.path)
            path = unquote(parsed.path)

            try:
                body = self._read_json_body()

                if path == "/api/auth/register":
                    res = runtime.accounts.register_local(
                        email=body.get("email", ""),
                        password=body.get("password", ""),
                        full_name=body.get("full_name", ""),
                        business_name=body.get("business_name", ""),
                    )
                    runtime.get_user_db(res["user"])
                    return self._send_json(
                        201,
                        res,
                        extra_headers={"Set-Cookie": f"lv_session={res['token']}; Path=/; HttpOnly; SameSite=Lax"},
                    )

                if path == "/api/auth/login":
                    res = runtime.accounts.login_local(
                        email=body.get("email", ""),
                        password=body.get("password", ""),
                    )
                    runtime.get_user_db(res["user"])
                    return self._send_json(
                        200,
                        res,
                        extra_headers={"Set-Cookie": f"lv_session={res['token']}; Path=/; HttpOnly; SameSite=Lax"},
                    )

                if path == "/api/auth/google":
                    res = runtime.accounts.login_google(credential=body.get("credential", ""))
                    runtime.get_user_db(res["user"])
                    return self._send_json(
                        200,
                        res,
                        extra_headers={"Set-Cookie": f"lv_session={res['token']}; Path=/; HttpOnly; SameSite=Lax"},
                    )

                if path == "/api/auth/logout":
                    tok = self._extract_token()
                    runtime.accounts.logout(tok)
                    runtime.revoke_pin_token(tok)
                    return self._send_json(
                        200,
                        {"logged_out": True},
                        extra_headers={"Set-Cookie": "lv_session=; Path=/; Max-Age=0"},
                    )

                if path == "/api/auth/unlock":
                    u_ctx = self._require_user_only()
                    if not u_ctx:
                        return
                    _, user_db, tok = u_ctx
                    pin = str(body.get("pin") or "")
                    if not user_db.verify_pin(pin):
                        return self._send_json(403, {"error": "Invalid Vault PIN."})
                    runtime.mark_pin_unlocked(tok)
                    return self._send_json(200, {"unlocked": True})

                if path == "/api/auth/lock":
                    runtime.revoke_pin_token(self._extract_token())
                    return self._send_json(200, {"locked": True})

                ctx = self._require_context()
                if not ctx:
                    return
                _, user_db, tok = ctx

                if path == "/api/auth/pin":
                    res = user_db.set_pin(body.get("new_pin"), body.get("current_pin"))
                    if res["pin_enabled"]:
                        runtime.mark_pin_unlocked(tok)
                    return self._send_json(200, res)

                if path == "/api/counterparties":
                    return self._send_json(201, user_db.upsert_counterparty(body))

                if path == "/api/loans/preview-schedule":
                    p = float(body.get("disbursed_amount") or body.get("sanctioned_amount") or 0)
                    res = generate_amortization_schedule(
                        principal=p,
                        annual_rate_pct=float(body.get("interest_rate_annual") or 0),
                        tenure_months=int(body.get("tenure_months") or 12),
                        start_date_str=body.get("start_date") or date.today().isoformat(),
                        first_emi_date_str=body.get("first_emi_date") or None,
                        frequency=body.get("repayment_frequency") or "MONTHLY",
                        interest_type=body.get("interest_type") or "REDUCING_BALANCE",
                        emi_override=float(body["emi_amount"]) if body.get("emi_amount") else None,
                        moratorium_months=int(body.get("moratorium_months") or 0),
                        emi_day=int(body["emi_day"]) if body.get("emi_day") else None,
                        currency=body.get("currency") or "INR",
                        upfront_fees=float(body.get("processing_fee") or 0) + float(body.get("other_charges") or 0),
                        day_count_convention=body.get("day_count_convention") or "30_360",
                    )
                    return self._send_json(200, res)

                if path == "/api/loans":
                    return self._send_json(201, user_db.create_loan(body))

                if path.startswith("/api/loans/") and path.endswith("/payments"):
                    loan_id = int(path.split("/")[3])
                    return self._send_json(201, user_db.record_payment(loan_id, body))

                if path.startswith("/api/loans/") and path.endswith("/rate-revision"):
                    loan_id = int(path.split("/")[3])
                    return self._send_json(200, user_db.revise_rate(loan_id, body))

                if path.startswith("/api/loans/") and path.endswith("/restructure"):
                    loan_id = int(path.split("/")[3])
                    return self._send_json(200, user_db.restructure_loan(loan_id, body))

                if path.startswith("/api/loans/") and path.endswith("/simulate-prepay"):
                    loan_id = int(path.split("/")[3])
                    return self._send_json(200, user_db.simulate_loan_prepayment(loan_id, body))

                if path.startswith("/api/loans/") and path.endswith("/documents"):
                    loan_id = int(path.split("/")[3])
                    b64 = body.get("content_base64") or ""
                    if "," in b64:
                        b64 = b64.split(",", 1)[1]
                    raw_bytes = base64.b64decode(b64)
                    if not raw_bytes:
                        raise ValueError("Uploaded file is empty.")
                    doc = user_db.add_document(
                        loan_id=loan_id,
                        title=body.get("title") or body.get("filename") or "Document",
                        doc_type=body.get("doc_type") or "AGREEMENT",
                        original_filename=body.get("filename") or "document.bin",
                        file_bytes=raw_bytes,
                        mime_type=body.get("mime_type") or "application/octet-stream",
                        expiry_date=body.get("expiry_date") or "",
                        notes=body.get("notes") or "",
                    )
                    return self._send_json(201, doc)

                if path == "/api/reminders":
                    return self._send_json(201, user_db.add_reminder(body))

                if path == "/api/backup/restore-json":
                    res = restore_json_snapshot(user_db, body)
                    return self._send_json(200, res)

                if path == "/api/demo/load":
                    return self._send_json(200, load_demo_portfolio(user_db))

                if path == "/api/demo/clear":
                    user_db.clear_all_data()
                    return self._send_json(200, {"cleared": True})

                return self._send_json(404, {"error": f"Unknown POST endpoint: {path}"})
            except ValueError as ve:
                return self._send_json(400, {"error": str(ve)})
            except Exception as exc:
                return self._send_json(500, {"error": str(exc)})

        def do_PUT(self) -> None:
            parsed = urlparse(self.path)
            path = unquote(parsed.path)
            ctx = self._require_context()
            if not ctx:
                return
            _, user_db, _ = ctx
            try:
                body = self._read_json_body()
                if path == "/api/settings":
                    if "google_client_id" in body:
                        runtime.accounts.set_google_client_id(body["google_client_id"])
                    return self._send_json(200, user_db.update_settings(body))
                if path.startswith("/api/counterparties/"):
                    cp_id = int(path.split("/")[3])
                    return self._send_json(200, user_db.upsert_counterparty(body, cp_id=cp_id))
                if path.startswith("/api/loans/"):
                    loan_id = int(path.split("/")[3])
                    return self._send_json(200, user_db.update_loan(loan_id, body))
                if path.startswith("/api/reminders/"):
                    rem_id = int(path.split("/")[3])
                    return self._send_json(200, user_db.toggle_reminder(rem_id, bool(body.get("is_done"))))
                return self._send_json(404, {"error": f"Unknown PUT endpoint: {path}"})
            except ValueError as ve:
                return self._send_json(400, {"error": str(ve)})
            except Exception as exc:
                return self._send_json(500, {"error": str(exc)})

        def do_DELETE(self) -> None:
            parsed = urlparse(self.path)
            path = unquote(parsed.path)
            ctx = self._require_context()
            if not ctx:
                return
            _, user_db, _ = ctx
            try:
                if path.startswith("/api/counterparties/"):
                    cp_id = int(path.split("/")[3])
                    user_db.delete_counterparty(cp_id)
                    return self._send_json(200, {"deleted": True})
                if path.startswith("/api/loans/"):
                    loan_id = int(path.split("/")[3])
                    user_db.delete_loan(loan_id)
                    return self._send_json(200, {"deleted": True})
                if path.startswith("/api/payments/"):
                    pay_id = int(path.split("/")[3])
                    return self._send_json(200, user_db.delete_payment(pay_id))
                if path.startswith("/api/documents/"):
                    doc_id = int(path.split("/")[3])
                    user_db.delete_document(doc_id)
                    return self._send_json(200, {"deleted": True})
                if path.startswith("/api/reminders/"):
                    rem_id = int(path.split("/")[3])
                    user_db.delete_reminder(rem_id)
                    return self._send_json(200, {"deleted": True})
                return self._send_json(404, {"error": f"Unknown DELETE endpoint: {path}"})
            except ValueError as ve:
                return self._send_json(400, {"error": str(ve)})
            except Exception as exc:
                return self._send_json(500, {"error": str(exc)})

    return LoanVaultHandler


def is_port_in_use(port: int) -> bool:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        return s.connect_ex(("127.0.0.1", port)) == 0


class LoanVaultServer(ThreadingHTTPServer):
    allow_reuse_address = True
    daemon_threads = True


def create_server(
    host: str = "0.0.0.0",
    port: int = DEFAULT_PORT,
    data_dir: Optional[Path] = None,
    static_dir: Optional[Path] = None,
) -> Tuple[ThreadingHTTPServer, VaultRuntime]:
    d_dir = data_dir or (BASE_DIR / "data")
    s_dir = static_dir or (BASE_DIR / "static")
    runtime = VaultRuntime(d_dir, s_dir)
    handler_cls = make_handler(runtime)
    return LoanVaultServer((host, port), handler_cls), runtime


def main() -> None:
    port = int(os.environ.get("PORT") or os.environ.get("LOAN_VAULT_PORT") or DEFAULT_PORT)
    no_browser = "--no-browser" in sys.argv or bool(os.environ.get("PORT"))
    local_url = f"http://localhost:{port}"

    if is_port_in_use(port):
        print(f"[*] LoanVault Pro is already running on {local_url}")
        if not no_browser:
            webbrowser.open(local_url)
        return

    server, _ = create_server(host="0.0.0.0", port=port)
    lan_ip = get_lan_ip()
    print("=" * 72)
    print("  KJR LOANVAULT PRO - Multi-User Business & Customer Loan Data Store")
    print("=" * 72)
    print(f"  [+] Local URL : {local_url}")
    print(f"  [+] LAN URL   : http://{lan_ip}:{port}")
    print(f"  [+] Data Root : {BASE_DIR / 'data' / 'users'}")
    print("=" * 72)
    print("  Press Ctrl+C anytime to stop the server cleanly.")

    if not no_browser:
        threading.Timer(0.6, lambda: webbrowser.open(local_url)).start()

    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\nShutting down LoanVault Pro...")
        server.server_close()


if __name__ == "__main__":
    main()
