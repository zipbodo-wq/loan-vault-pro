"""
Multi-user account registry, Free Business Plan isolation, Google OAuth 2.0 verification,
and PBKDF2-HMAC-SHA256 local authentication for LoanVault Pro.

Each authenticated user gets an isolated SQLite VaultDB & Document Vault directory
under data/users/<user_slug>/.
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import json
import re
import secrets
import sqlite3
import urllib.error
import urllib.parse
import urllib.request
from contextlib import contextmanager
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any, Dict, Optional

DEFAULT_GOOGLE_CLIENT_ID = "507115072468-bkr2762hf3op046er5atbujkt6q4gf9v.apps.googleusercontent.com"
SESSION_TTL_DAYS = 30


def _now_iso() -> str:
    return datetime.now().strftime("%Y-%m-%d %H:%M:%S")


def _hash_password(password: str, salt_hex: Optional[str] = None) -> str:
    salt = salt_hex or secrets.token_hex(16)
    dk = hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"), bytes.fromhex(salt), 120_000)
    return f"pbkdf2_sha256${salt}${dk.hex()}"


def _verify_password(password: str, stored: str) -> bool:
    if not stored or "$" not in stored:
        return False
    parts = stored.split("$")
    if len(parts) != 3 or parts[0] != "pbkdf2_sha256":
        return False
    _, salt_hex, expected = parts
    dk = hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"), bytes.fromhex(salt_hex), 120_000)
    return hmac.compare_digest(dk.hex(), expected)


def _slugify(email_or_name: str) -> str:
    base = re.sub(r"[^a-z0-9]+", "_", email_or_name.lower()).strip("_")
    return (base[:36] or "user") + "_" + secrets.token_hex(4)


def _decode_jwt_payload(jwt_token: str) -> Dict[str, Any]:
    parts = jwt_token.split(".")
    if len(parts) != 3:
        raise ValueError("Invalid Google ID token format.")
    payload_b64 = parts[1].replace("-", "+").replace("_", "/")
    while len(payload_b64) % 4:
        payload_b64 += "="
    raw = base64.b64decode(payload_b64).decode("utf-8")
    return json.loads(raw)


def verify_google_credential(id_token: str, expected_client_id: str) -> Dict[str, Any]:
    """
    Validate a Google Identity Services JWT via Google's tokeninfo endpoint,
    verifying audience and email verification status.
    """
    if not id_token or "." not in id_token:
        raise ValueError("Missing or malformed Google credential.")
    url = "https://oauth2.googleapis.com/tokeninfo?" + urllib.parse.urlencode({"id_token": id_token})
    try:
        req = urllib.request.Request(url, method="GET")
        with urllib.request.urlopen(req, timeout=8) as resp:
            info = json.loads(resp.read().decode("utf-8"))
    except urllib.error.HTTPError as he:
        raise ValueError(f"Google rejected credential ({he.code}).") from he
    except Exception as exc:
        raise ValueError(f"Could not verify Google token online: {exc}") from exc

    aud = info.get("aud", "")
    if expected_client_id and aud != expected_client_id:
        raise ValueError("Google token audience mismatch for this Client ID.")
    if str(info.get("email_verified", "")).lower() not in ("true", "1"):
        raise ValueError("Google account email is not verified.")
    if not info.get("email"):
        raise ValueError("Google token did not include an email address.")
    return info


class AccountsManager:
    """Master account & session store with strict per-user workspace isolation."""

    def __init__(self, data_dir: str | Path):
        self.data_dir = Path(data_dir)
        self.data_dir.mkdir(parents=True, exist_ok=True)
        self.users_dir = self.data_dir / "users"
        self.users_dir.mkdir(parents=True, exist_ok=True)
        self.db_path = self.data_dir / "master_accounts.db"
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
                CREATE TABLE IF NOT EXISTS app_config (
                    key TEXT PRIMARY KEY,
                    value TEXT NOT NULL,
                    updated_at TEXT NOT NULL
                );

                CREATE TABLE IF NOT EXISTS users (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    email TEXT NOT NULL UNIQUE,
                    full_name TEXT NOT NULL,
                    business_name TEXT NOT NULL DEFAULT '',
                    auth_provider TEXT NOT NULL DEFAULT 'LOCAL',
                    google_sub TEXT DEFAULT '',
                    avatar_url TEXT DEFAULT '',
                    password_hash TEXT DEFAULT '',
                    user_slug TEXT NOT NULL UNIQUE,
                    plan TEXT NOT NULL DEFAULT 'FREE_BUSINESS',
                    created_at TEXT NOT NULL,
                    last_login_at TEXT NOT NULL
                );

                CREATE TABLE IF NOT EXISTS sessions (
                    token TEXT PRIMARY KEY,
                    user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
                    created_at TEXT NOT NULL,
                    expires_at TEXT NOT NULL
                );
                """
            )
            conn.execute(
                "INSERT OR IGNORE INTO app_config(key, value, updated_at) VALUES (?, ?, ?)",
                ("google_client_id", DEFAULT_GOOGLE_CLIENT_ID, _now_iso()),
            )

    def get_public_config(self) -> Dict[str, Any]:
        with self.connect() as conn:
            row = conn.execute("SELECT value FROM app_config WHERE key='google_client_id'").fetchone()
            cnt = conn.execute("SELECT COUNT(*) AS c FROM users").fetchone()["c"]
        return {
            "google_client_id": row["value"] if row else DEFAULT_GOOGLE_CLIENT_ID,
            "registered_users": cnt,
            "plan": "FREE_BUSINESS",
            "plan_label": "Free Forever Business & Customer Plan",
        }

    def set_google_client_id(self, client_id: str) -> Dict[str, Any]:
        val = (client_id or "").strip() or DEFAULT_GOOGLE_CLIENT_ID
        with self.connect() as conn:
            conn.execute(
                "INSERT INTO app_config(key, value, updated_at) VALUES ('google_client_id', ?, ?) "
                "ON CONFLICT(key) DO UPDATE SET value=excluded.value, updated_at=excluded.updated_at",
                (val, _now_iso()),
            )
        return self.get_public_config()

    def _public_user(self, row: sqlite3.Row | Dict[str, Any]) -> Dict[str, Any]:
        d = dict(row)
        d.pop("password_hash", None)
        return d

    def _create_session(self, conn: sqlite3.Connection, user_id: int) -> str:
        tok = secrets.token_urlsafe(36)
        now = datetime.now()
        exp = (now + timedelta(days=SESSION_TTL_DAYS)).strftime("%Y-%m-%d %H:%M:%S")
        conn.execute(
            "INSERT INTO sessions(token, user_id, created_at, expires_at) VALUES (?, ?, ?, ?)",
            (tok, user_id, now.strftime("%Y-%m-%d %H:%M:%S"), exp),
        )
        return tok

    def register_local(
        self,
        email: str,
        password: str,
        full_name: str,
        business_name: str = "",
    ) -> Dict[str, Any]:
        clean_email = (email or "").strip().lower()
        if not clean_email or "@" not in clean_email:
            raise ValueError("Please enter a valid email address.")
        if not password or len(password) < 4:
            raise ValueError("Password must be at least 4 characters.")
        name = (full_name or "").strip() or clean_email.split("@")[0].title()
        biz = (business_name or "").strip() or f"{name} Loan Vault"
        slug = _slugify(clean_email.split("@")[0])
        now = _now_iso()

        with self.connect() as conn:
            existing = conn.execute("SELECT id FROM users WHERE email = ?", (clean_email,)).fetchone()
            if existing:
                raise ValueError("An account with this email already exists. Please sign in.")
            cur = conn.execute(
                """
                INSERT INTO users(
                    email, full_name, business_name, auth_provider, password_hash,
                    user_slug, plan, created_at, last_login_at
                ) VALUES (?, ?, ?, 'LOCAL', ?, ?, 'FREE_BUSINESS', ?, ?)
                """,
                (clean_email, name, biz, _hash_password(password), slug, now, now),
            )
            uid = int(cur.lastrowid)
            tok = self._create_session(conn, uid)
            user_row = conn.execute("SELECT * FROM users WHERE id = ?", (uid,)).fetchone()
        return {"token": tok, "user": self._public_user(user_row)}

    def login_local(self, email: str, password: str) -> Dict[str, Any]:
        clean_email = (email or "").strip().lower()
        if not clean_email or not password:
            raise ValueError("Email and password are required.")
        with self.connect() as conn:
            row = conn.execute("SELECT * FROM users WHERE email = ?", (clean_email,)).fetchone()
            if not row or not row["password_hash"] or not _verify_password(password, row["password_hash"]):
                raise ValueError("Invalid email or password.")
            conn.execute("UPDATE users SET last_login_at = ? WHERE id = ?", (_now_iso(), row["id"]))
            tok = self._create_session(conn, row["id"])
            updated = conn.execute("SELECT * FROM users WHERE id = ?", (row["id"],)).fetchone()
        return {"token": tok, "user": self._public_user(updated)}

    def login_google(
        self,
        credential: str,
        verified_claims: Optional[Dict[str, Any]] = None,
    ) -> Dict[str, Any]:
        cfg = self.get_public_config()
        claims = verified_claims or verify_google_credential(credential, cfg["google_client_id"])
        clean_email = str(claims.get("email", "")).strip().lower()
        if not clean_email:
            raise ValueError("Google account email missing.")
        full_name = (claims.get("name") or clean_email.split("@")[0].title()).strip()
        google_sub = str(claims.get("sub") or "")
        avatar = str(claims.get("picture") or "")
        now = _now_iso()

        with self.connect() as conn:
            row = conn.execute("SELECT * FROM users WHERE email = ?", (clean_email,)).fetchone()
            if row:
                conn.execute(
                    """
                    UPDATE users
                    SET full_name = ?, google_sub = COALESCE(NULLIF(?, ''), google_sub),
                        avatar_url = COALESCE(NULLIF(?, ''), avatar_url),
                        last_login_at = ?
                    WHERE id = ?
                    """,
                    (full_name, google_sub, avatar, now, row["id"]),
                )
                uid = int(row["id"])
            else:
                slug = _slugify(clean_email.split("@")[0])
                cur = conn.execute(
                    """
                    INSERT INTO users(
                        email, full_name, business_name, auth_provider, google_sub,
                        avatar_url, user_slug, plan, created_at, last_login_at
                    ) VALUES (?, ?, ?, 'GOOGLE', ?, ?, ?, 'FREE_BUSINESS', ?, ?)
                    """,
                    (clean_email, full_name, f"{full_name} Business Vault", google_sub, avatar, slug, now, now),
                )
                uid = int(cur.lastrowid)
            tok = self._create_session(conn, uid)
            user_row = conn.execute("SELECT * FROM users WHERE id = ?", (uid,)).fetchone()
        return {"token": tok, "user": self._public_user(user_row)}

    def get_session_user(self, token: Optional[str]) -> Optional[Dict[str, Any]]:
        if not token:
            return None
        now = _now_iso()
        with self.connect() as conn:
            row = conn.execute(
                """
                SELECT u.* FROM sessions s
                JOIN users u ON u.id = s.user_id
                WHERE s.token = ? AND s.expires_at > ?
                """,
                (token, now),
            ).fetchone()
        return self._public_user(row) if row else None

    def logout(self, token: Optional[str]) -> None:
        if not token:
            return
        with self.connect() as conn:
            conn.execute("DELETE FROM sessions WHERE token = ?", (token,))

    def get_user_data_dir(self, user: Dict[str, Any]) -> Path:
        p = self.users_dir / user["user_slug"]
        p.mkdir(parents=True, exist_ok=True)
        return p
