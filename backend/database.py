import hashlib
import hmac
import json
import os
import secrets
import sqlite3
from contextlib import contextmanager
from contextvars import ContextVar
from datetime import datetime, timedelta
from typing import Any, Dict, Iterator, List, Optional

from .config import DB_PATH, DEFAULT_DRIVE_FOLDER_ID, INITIAL_ADMIN_PASSWORD, SESSION_TTL_DAYS

_request_conns: ContextVar[Optional[List[sqlite3.Connection]]] = ContextVar("clio_request_conns", default=None)


def begin_request_db_tracking() -> Any:
    """Inicia rastreamento de conexões SQLite abertas durante uma requisição HTTP."""
    return _request_conns.set([])


def cleanup_request_db_tracking(token: Any) -> None:
    """Garante rollback + fechamento de qualquer conexão SQLite não fechada (ex: após exceção)."""
    conns = _request_conns.get() or []
    for c in conns:
        try:
            if c.in_transaction:
                c.rollback()
        except Exception:
            pass
        try:
            c.close()
        except Exception:
            pass
    _request_conns.reset(token)


def get_conn() -> sqlite3.Connection:
    conn = sqlite3.connect(str(DB_PATH), timeout=15.0, check_same_thread=False)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    conn.execute("PRAGMA busy_timeout = 15000")
    tracked = _request_conns.get()
    if tracked is not None:
        tracked.append(conn)
    return conn


@contextmanager
def db_session(commit: bool = False) -> Iterator[sqlite3.Connection]:
    """Context manager seguro: garante rollback em exceção e fechamento sempre (sem vazamento de lock)."""
    conn = get_conn()
    try:
        yield conn
        if commit:
            conn.commit()
    except Exception:
        try:
            conn.rollback()
        except Exception:
            pass
        raise
    finally:
        try:
            conn.close()
        except Exception:
            pass


def hash_password(password: str, salt: Optional[str] = None) -> str:
    salt = salt or secrets.token_hex(16)
    dk = hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"), salt.encode("utf-8"), 120_000)
    return f"{salt}${dk.hex()}"


def verify_password(password: str, stored_hash: str) -> bool:
    try:
        salt, hex_dk = stored_hash.split("$", 1)
    except ValueError:
        return False
    expected = hash_password(password, salt)
    return hmac.compare_digest(expected, stored_hash)


def init_db() -> None:
    conn = get_conn()
    try:
        conn.execute("PRAGMA journal_mode = WAL")
        conn.execute("PRAGMA synchronous = NORMAL")
    except Exception:
        pass
    cur = conn.cursor()

    cur.executescript(
        """
        CREATE TABLE IF NOT EXISTS users (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            username TEXT UNIQUE NOT NULL,
            full_name TEXT NOT NULL,
            email TEXT,
            password_hash TEXT NOT NULL,
            role TEXT NOT NULL DEFAULT 'designer',
            active INTEGER NOT NULL DEFAULT 1,
            created_at TEXT NOT NULL
        );

        CREATE TABLE IF NOT EXISTS sessions (
            token TEXT PRIMARY KEY,
            user_id INTEGER NOT NULL,
            created_at TEXT NOT NULL,
            FOREIGN KEY (user_id) REFERENCES users(id) ON DELETE CASCADE
        );

        CREATE TABLE IF NOT EXISTS shapes (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            name TEXT NOT NULL,
            product_type TEXT NOT NULL,
            file_path TEXT NOT NULL,
            preview_path TEXT NOT NULL,
            original_filename TEXT NOT NULL,
            file_ext TEXT NOT NULL,
            is_builtin INTEGER NOT NULL DEFAULT 0,
            created_by TEXT,
            created_at TEXT NOT NULL
        );

        CREATE TABLE IF NOT EXISTS families (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            base_ref TEXT UNIQUE NOT NULL,
            mother_ref TEXT NOT NULL,
            collection TEXT,
            series TEXT,
            designer TEXT,
            designer_file TEXT,
            responsible TEXT,
            mother_file_path TEXT,
            mother_data_json TEXT NOT NULL,
            folder_path TEXT NOT NULL,
            drive_folder_id TEXT,
            created_by TEXT,
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL
        );

        CREATE TABLE IF NOT EXISTS sheets (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            family_id INTEGER NOT NULL,
            reference TEXT UNIQUE NOT NULL,
            sequence_num INTEGER NOT NULL,
            product_type TEXT NOT NULL,
            item_name TEXT NOT NULL,
            size TEXT,
            shape_id INTEGER,
            data_json TEXT NOT NULL,
            pdf_path TEXT,
            ai_path TEXT,
            excel_path TEXT,
            drive_file_id TEXT,
            status TEXT NOT NULL DEFAULT 'draft',
            created_by TEXT,
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL,
            FOREIGN KEY (family_id) REFERENCES families(id) ON DELETE CASCADE,
            FOREIGN KEY (shape_id) REFERENCES shapes(id) ON DELETE SET NULL
        );

        CREATE TABLE IF NOT EXISTS settings (
            key TEXT PRIMARY KEY,
            value TEXT NOT NULL
        );

        CREATE TABLE IF NOT EXISTS default_assets (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            product_type TEXT NOT NULL,
            slot_code TEXT NOT NULL,
            title TEXT NOT NULL,
            image_path TEXT NOT NULL,
            source_file_path TEXT,
            dimensions TEXT,
            updated_at TEXT NOT NULL,
            UNIQUE(product_type, slot_code)
        );

        CREATE TABLE IF NOT EXISTS product_rules (
            product_type TEXT PRIMARY KEY,
            auto_cross_slots_json TEXT NOT NULL DEFAULT '[]',
            auto_disable_materials_json TEXT NOT NULL DEFAULT '[]',
            color_item_replacement TEXT NOT NULL DEFAULT '',
            scale_factor REAL NOT NULL DEFAULT 1.0,
            updated_at TEXT NOT NULL
        );

        CREATE TABLE IF NOT EXISTS material_library (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            material_name TEXT UNIQUE NOT NULL,
            keywords TEXT NOT NULL DEFAULT '',
            image_path TEXT NOT NULL,
            created_at TEXT NOT NULL
        );

        CREATE TABLE IF NOT EXISTS sheet_versions (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            sheet_id INTEGER NOT NULL,
            version_num INTEGER NOT NULL,
            envio_label TEXT NOT NULL,
            data_json TEXT NOT NULL,
            pdf_path TEXT,
            ai_path TEXT,
            change_summary TEXT NOT NULL DEFAULT '',
            created_by TEXT,
            created_at TEXT NOT NULL,
            FOREIGN KEY (sheet_id) REFERENCES sheets(id) ON DELETE CASCADE
        );
        """
    )

    # Migração segura: adiciona coluna anchors_json em shapes se ainda não existir
    cols = {r["name"] for r in cur.execute("PRAGMA table_info(shapes)").fetchall()}
    if "anchors_json" not in cols:
        cur.execute("ALTER TABLE shapes ADD COLUMN anchors_json TEXT DEFAULT ''")

    # Migração segura: adiciona coluna version_num em sheets se ainda não existir
    sheet_cols = {r["name"] for r in cur.execute("PRAGMA table_info(sheets)").fetchall()}
    if "version_num" not in sheet_cols:
        cur.execute("ALTER TABLE sheets ADD COLUMN version_num INTEGER NOT NULL DEFAULT 1")

    # Default admin user for initial setup/testing
    cur.execute("SELECT id FROM users WHERE username = 'admin'")
    if not cur.fetchone():
        cur.execute(
            """
            INSERT INTO users (username, full_name, email, password_hash, role, active, created_at)
            VALUES (?, ?, ?, ?, ?, 1, ?)
            """,
            (
                "admin",
                "Administrador Clio",
                "admin@cliostyle.com.br",
                hash_password(INITIAL_ADMIN_PASSWORD),
                "admin",
                datetime.now().isoformat(),
            ),
        )

    # Default Google Drive settings
    cur.execute("INSERT OR IGNORE INTO settings (key, value) VALUES ('drive_folder_id', ?)", (DEFAULT_DRIVE_FOLDER_ID,))
    cur.execute("INSERT OR IGNORE INTO settings (key, value) VALUES ('drive_enabled', '0')")

    # Seed default intelligent rules per product type (user-editable via UI!)
    from .templates_catalog import PRODUCT_TYPES
    now_iso = datetime.now().isoformat()
    default_scales = {
        "backpack": 1.0,
        "trolley": 1.0,
        "mini_backpack": 0.85,
        "lunchbag": 0.80,
        "pencilcase": 0.75,
        "double_pencilcase": 0.75,
        "gymbag": 1.0,
        "tote_bag": 0.95,
        "mobile_phone_bag": 0.70,
    }
    for pid, pt in PRODUCT_TYPES.items():
        cur.execute(
            """
            INSERT OR IGNORE INTO product_rules
                (product_type, auto_cross_slots_json, auto_disable_materials_json, color_item_replacement, scale_factor, updated_at)
            VALUES (?, ?, ?, ?, ?, ?)
            """,
            (
                pid,
                json.dumps(pt.get("unlikely_slots", []), ensure_ascii=False),
                json.dumps(pt.get("unlikely_materials", []), ensure_ascii=False),
                pt["name"].upper(),
                default_scales.get(pid, 1.0),
                now_iso,
            ),
        )

    conn.commit()
    conn.close()


def get_setting(key: str, default: str = "") -> str:
    conn = get_conn()
    row = conn.execute("SELECT value FROM settings WHERE key = ?", (key,)).fetchone()
    conn.close()
    return row["value"] if row else default


def set_setting(key: str, value: str) -> None:
    conn = get_conn()
    conn.execute("INSERT OR REPLACE INTO settings (key, value) VALUES (?, ?)", (key, value))
    conn.commit()
    conn.close()


def create_session(user_id: int) -> str:
    token = secrets.token_urlsafe(32)
    conn = get_conn()
    conn.execute(
        "INSERT INTO sessions (token, user_id, created_at) VALUES (?, ?, ?)",
        (token, user_id, datetime.now().isoformat()),
    )
    conn.commit()
    conn.close()
    return token


def get_user_by_token(token: Optional[str]) -> Optional[Dict[str, Any]]:
    if not token:
        return None
    conn = get_conn()
    row = conn.execute(
        """
        SELECT u.id, u.username, u.full_name, u.email, u.role, u.active, u.created_at, s.created_at AS session_created_at
        FROM sessions s
        JOIN users u ON u.id = s.user_id
        WHERE s.token = ? AND u.active = 1
        """,
        (token,),
    ).fetchone()
    if not row:
        conn.close()
        return None
    # Valida expiração da sessão (padrão 30 dias)
    try:
        created_dt = datetime.fromisoformat(row["session_created_at"])
        if datetime.now() - created_dt > timedelta(days=SESSION_TTL_DAYS):
            conn.execute("DELETE FROM sessions WHERE token = ?", (token,))
            conn.commit()
            conn.close()
            return None
    except Exception:
        pass
    conn.close()
    res = dict(row)
    res.pop("session_created_at", None)
    return res


def delete_session(token: str) -> None:
    conn = get_conn()
    conn.execute("DELETE FROM sessions WHERE token = ?", (token,))
    conn.commit()
    conn.close()
