"""Database SQLite / PostgreSQL (Supabase) per il calendario scadenze condiviso."""

from __future__ import annotations

import calendar
import json
import os
import sqlite3
import threading
from contextlib import contextmanager
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any, Iterator

try:
    import psycopg2
    import psycopg2.extras

    _PG_INTEGRITY_ERROR: tuple[type[Exception], ...] = (
        sqlite3.IntegrityError,
        psycopg2.IntegrityError,
    )
except ImportError:
    psycopg2 = None  # type: ignore[assignment]
    _PG_INTEGRITY_ERROR = (sqlite3.IntegrityError,)

DEFAULT_DB_PATH = Path(__file__).resolve().parent / "data" / "calendar.db"

_DB_LOCK = threading.RLock()

DEFAULT_MEMBERS = [
    ("Marco", "#2563eb"),
    ("Giulia", "#db2777"),
    ("Luca", "#059669"),
]

VALID_PRIORITIES = {"bassa", "media", "alta", "urgente"}
VALID_RECURRENCES = {"none", "daily", "weekly", "monthly"}
VALID_STATUSES = {"pending", "completed"}
DEFAULT_DEADLINE_COLOR = "#2563eb"


def now_local_str() -> str:
    """Restituisce data/ora locale corrente in formato YYYY-MM-DDTHH:MM."""
    return datetime.now().strftime("%Y-%m-%dT%H:%M")


def now_iso_seconds() -> str:
    """Restituisce data/ora locale corrente con secondi."""
    return datetime.now().strftime("%Y-%m-%dT%H:%M:%S")


def normalize_due_at(value: str) -> str:
    """Valida e normalizza due_at nel formato YYYY-MM-DD (solo data, senza orario)."""
    cleaned = value.strip()
    if len(cleaned) > 10 and "T" in cleaned:
        cleaned = cleaned.split("T", 1)[0]
    dt = datetime.fromisoformat(cleaned)
    return dt.strftime("%Y-%m-%d")


def due_trigger_datetime(due_at: str, default_hour: int = 9) -> datetime:
    """Restituisce il datetime di riferimento per gli avvisi (ore 09:00 per date senza orario)."""
    cleaned = due_at.strip()
    if len(cleaned) == 10:
        return datetime.fromisoformat(f"{cleaned}T{default_hour:02d}:00")
    return datetime.fromisoformat(cleaned)


def normalize_color(value: Any, fallback: str = DEFAULT_DEADLINE_COLOR) -> str:
    """Normalizza un colore esadecimale (#rrggbb)."""
    raw = str(value or "").strip()
    if len(raw) == 7 and raw.startswith("#"):
        try:
            int(raw[1:], 16)
            return raw.lower()
        except ValueError:
            pass
    return fallback


def normalize_reminder_offsets(
    raw_offsets: Any, legacy_minutes: Any = None
) -> list[int]:
    """Normalizza una lista di anticipi in minuti (ordinati dal più grande al più piccolo)."""
    cleaned: set[int] = set()
    if isinstance(raw_offsets, list):
        for val in raw_offsets:
            try:
                num = int(val)
                if num > 0:
                    cleaned.add(num)
            except (TypeError, ValueError):
                continue
    elif legacy_minutes is not None:
        try:
            num = int(legacy_minutes)
            if num > 0:
                cleaned.add(num)
        except (TypeError, ValueError):
            pass
    return sorted(cleaned, reverse=True)


def parse_int_list_json(raw: Any) -> list[int]:
    if not raw:
        return []
    try:
        parsed = json.loads(str(raw))
        if isinstance(parsed, list):
            return [int(x) for x in parsed if int(x) > 0]
    except (ValueError, TypeError, json.JSONDecodeError):
        pass
    return []


def compute_next_due_at(due_at: str, recurrence: str) -> str:
    """Calcola la prossima data di scadenza per una ricorrenza (formato YYYY-MM-DD)."""
    dt = datetime.fromisoformat(normalize_due_at(due_at))
    if recurrence == "daily":
        next_dt = dt + timedelta(days=1)
    elif recurrence == "weekly":
        next_dt = dt + timedelta(weeks=1)
    elif recurrence == "monthly":
        year = dt.year + (dt.month // 12)
        month = (dt.month % 12) + 1
        last_day = calendar.monthrange(year, month)[1]
        day = min(dt.day, last_day)
        next_dt = dt.replace(year=year, month=month, day=day)
    else:
        return dt.strftime("%Y-%m-%d")
    return next_dt.strftime("%Y-%m-%d")


def _normalize_pg_url(url: str) -> str:
    dsn = url.strip()
    if dsn.startswith("postgres://"):
        dsn = "postgresql://" + dsn[len("postgres://") :]
    if "sslmode=" not in dsn and "localhost" not in dsn and "127.0.0.1" not in dsn:
        sep = "&" if "?" in dsn else "?"
        dsn = f"{dsn}{sep}sslmode=require"
    return dsn


class _ConnWrapper:
    """Wrapper uniforme sopra SQLite o PostgreSQL (psycopg2)."""

    def __init__(self, raw_conn: Any, is_postgres: bool) -> None:
        self.raw_conn = raw_conn
        self.is_postgres = is_postgres

    def _adapt_sql(self, sql: str) -> str:
        if self.is_postgres:
            return sql.replace("?", "%s")
        return sql

    def execute(self, sql: str, params: tuple[Any, ...] | list[Any] = ()) -> Any:
        adapted = self._adapt_sql(sql)
        if self.is_postgres:
            cur = self.raw_conn.cursor()
            cur.execute(adapted, tuple(params))
            return cur
        return self.raw_conn.execute(adapted, params)

    def insert_returning_id(
        self, sql: str, params: tuple[Any, ...] | list[Any] = ()
    ) -> int:
        if self.is_postgres:
            cur = self.execute(f"{sql} RETURNING id", params)
            row = cur.fetchone()
            return int(row["id"])
        cur = self.execute(sql, params)
        return int(cur.lastrowid)


class Database:
    """Gestore thread-safe del database (Supabase PostgreSQL o SQLite locale)."""

    def __init__(
        self,
        db_path: str | Path | None = None,
        database_url: str | None = None,
    ) -> None:
        env_url = (
            database_url
            if database_url is not None
            else (
                os.environ.get("DATABASE_URL")
                or os.environ.get("SUPABASE_DB_URL")
                or ""
            )
        ).strip()

        # Se db_path viene passato esplicitamente (es. nei test), usa SQLite su quel file
        if db_path is not None and not database_url:
            self.is_postgres = False
            self.database_url = ""
            self.db_path = Path(db_path)
            self.db_path.parent.mkdir(parents=True, exist_ok=True)
        elif env_url:
            if psycopg2 is None:
                raise RuntimeError(
                    "DATABASE_URL è impostata, ma 'psycopg2-binary' non è installato. "
                    "Esegui: pip install -r requirements.txt"
                )
            self.is_postgres = True
            self.database_url = _normalize_pg_url(env_url)
            self.db_path = DEFAULT_DB_PATH
        else:
            self.is_postgres = False
            self.database_url = ""
            self.db_path = DEFAULT_DB_PATH
            self.db_path.parent.mkdir(parents=True, exist_ok=True)

        self.init_schema()

    @contextmanager
    def connection(self) -> Iterator[_ConnWrapper]:
        """Context manager thread-safe per una connessione SQLite o PostgreSQL."""
        if self.is_postgres:
            conn = psycopg2.connect(
                self.database_url,
                cursor_factory=psycopg2.extras.RealDictCursor,
                connect_timeout=10,
            )
            wrapper = _ConnWrapper(conn, is_postgres=True)
            try:
                yield wrapper
                conn.commit()
            except Exception:
                conn.rollback()
                raise
            finally:
                conn.close()
            return

        with _DB_LOCK:
            conn = sqlite3.connect(
                str(self.db_path),
                timeout=15.0,
                check_same_thread=False,
            )
            conn.row_factory = sqlite3.Row
            wrapper = _ConnWrapper(conn, is_postgres=False)
            try:
                conn.execute("PRAGMA foreign_keys = ON")
                conn.execute("PRAGMA journal_mode = WAL")
                yield wrapper
                conn.commit()
            except Exception:
                conn.rollback()
                raise
            finally:
                conn.close()

    def init_schema(self) -> None:
        """Crea tabelle, migrazioni leggere e valori iniziali se mancanti."""
        pk_type = "SERIAL PRIMARY KEY" if self.is_postgres else "INTEGER PRIMARY KEY AUTOINCREMENT"
        statements = [
            f"""
            CREATE TABLE IF NOT EXISTS members (
                id {pk_type},
                name TEXT NOT NULL,
                color TEXT NOT NULL DEFAULT '#2563eb',
                created_at TEXT NOT NULL
            )
            """,
            "CREATE UNIQUE INDEX IF NOT EXISTS idx_members_name_lower ON members (LOWER(name))",
            f"""
            CREATE TABLE IF NOT EXISTS categories (
                id {pk_type},
                name TEXT NOT NULL,
                color TEXT NOT NULL DEFAULT '#6366f1',
                created_at TEXT NOT NULL
            )
            """,
            "CREATE UNIQUE INDEX IF NOT EXISTS idx_categories_name_lower ON categories (LOWER(name))",
            f"""
            CREATE TABLE IF NOT EXISTS deadlines (
                id {pk_type},
                title TEXT NOT NULL,
                description TEXT NOT NULL DEFAULT '',
                due_at TEXT NOT NULL,
                assignee TEXT NOT NULL DEFAULT 'Tutti',
                created_by TEXT NOT NULL DEFAULT '',
                priority TEXT NOT NULL DEFAULT 'media',
                color TEXT NOT NULL DEFAULT '#2563eb',
                status TEXT NOT NULL DEFAULT 'pending',
                remind_before_minutes INTEGER NOT NULL DEFAULT 0,
                reminder_offsets TEXT NOT NULL DEFAULT '[]',
                sent_reminders TEXT NOT NULL DEFAULT '[]',
                recurrence TEXT NOT NULL DEFAULT 'none',
                notify_on_due INTEGER NOT NULL DEFAULT 1,
                reminder_sent INTEGER NOT NULL DEFAULT 0,
                due_notified INTEGER NOT NULL DEFAULT 0,
                completed_at TEXT,
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL
            )
            """,
            """
            CREATE TABLE IF NOT EXISTS deadline_categories (
                deadline_id INTEGER NOT NULL,
                category_id INTEGER NOT NULL,
                PRIMARY KEY (deadline_id, category_id),
                FOREIGN KEY (deadline_id) REFERENCES deadlines(id) ON DELETE CASCADE,
                FOREIGN KEY (category_id) REFERENCES categories(id) ON DELETE CASCADE
            )
            """,
            "CREATE INDEX IF NOT EXISTS idx_deadlines_due_at ON deadlines(due_at)",
            "CREATE INDEX IF NOT EXISTS idx_deadlines_status ON deadlines(status)",
            "CREATE INDEX IF NOT EXISTS idx_dc_category ON deadline_categories(category_id)",
            """
            CREATE TABLE IF NOT EXISTS settings (
                key TEXT PRIMARY KEY,
                value TEXT NOT NULL
            )
            """,
            f"""
            CREATE TABLE IF NOT EXISTS notification_logs (
                id {pk_type},
                deadline_id INTEGER,
                kind TEXT NOT NULL,
                message TEXT NOT NULL,
                success INTEGER NOT NULL,
                error TEXT NOT NULL DEFAULT '',
                sent_at TEXT NOT NULL
            )
            """,
        ]

        with self.connection() as conn:
            for stmt in statements:
                conn.execute(stmt)

            if not self.is_postgres:
                # Migrazioni leggere su SQLite esistenti
                cols = {
                    row["name"]
                    for row in conn.execute("PRAGMA table_info(deadlines)").fetchall()
                }
                if "color" not in cols:
                    conn.execute(
                        f"ALTER TABLE deadlines ADD COLUMN color TEXT NOT NULL DEFAULT '{DEFAULT_DEADLINE_COLOR}'"
                    )
                if "reminder_offsets" not in cols:
                    conn.execute(
                        "ALTER TABLE deadlines ADD COLUMN reminder_offsets TEXT NOT NULL DEFAULT '[]'"
                    )
                    conn.execute(
                        "ALTER TABLE deadlines ADD COLUMN sent_reminders TEXT NOT NULL DEFAULT '[]'"
                    )
                    legacy_rows = conn.execute(
                        "SELECT id, remind_before_minutes, reminder_sent FROM deadlines WHERE remind_before_minutes > 0"
                    ).fetchall()
                    for lr in legacy_rows:
                        offs = json.dumps([int(lr["remind_before_minutes"])])
                        sent = offs if lr["reminder_sent"] else "[]"
                        conn.execute(
                            "UPDATE deadlines SET reminder_offsets = ?, sent_reminders = ? WHERE id = ?",
                            (offs, sent, lr["id"]),
                        )

            now = now_iso_seconds()
            member_count_row = conn.execute("SELECT COUNT(*) AS cnt FROM members").fetchone()
            if int(member_count_row["cnt"]) == 0:
                for name, color in DEFAULT_MEMBERS:
                    conn.execute(
                        "INSERT INTO members (name, color, created_at) VALUES (?, ?, ?) ON CONFLICT DO NOTHING",
                        (name, color, now),
                    )

            defaults = {
                "calendar_title": "Calendario Scadenze Condiviso",
                "telegram_bot_token": os.environ.get("TELEGRAM_BOT_TOKEN", ""),
                "telegram_chat_id": os.environ.get("TELEGRAM_CHAT_ID", ""),
                "telegram_chat_title": "",
                "notify_on_create": "0",
                "notify_on_complete": "0",
            }
            for key, value in defaults.items():
                conn.execute(
                    "INSERT INTO settings (key, value) VALUES (?, ?) ON CONFLICT (key) DO NOTHING",
                    (key, value),
                )

    # ---- Members ----

    def list_members(self) -> list[dict[str, Any]]:
        with self.connection() as conn:
            rows = conn.execute(
                "SELECT id, name, color, created_at FROM members ORDER BY id ASC"
            ).fetchall()
            return [dict(r) for r in rows]

    def add_member(self, name: str, color: str = "#2563eb") -> dict[str, Any]:
        clean_name = name.strip()
        if not clean_name:
            raise ValueError("Il nome del partecipante non può essere vuoto.")
        if len(clean_name) > 40:
            raise ValueError("Il nome del partecipante è troppo lungo (max 40 caratteri).")
        clean_color = normalize_color(color, "#2563eb")
        now = now_iso_seconds()
        with self.connection() as conn:
            try:
                new_id = conn.insert_returning_id(
                    "INSERT INTO members (name, color, created_at) VALUES (?, ?, ?)",
                    (clean_name, clean_color, now),
                )
            except _PG_INTEGRITY_ERROR as exc:
                raise ValueError(f"Esiste già un partecipante chiamato '{clean_name}'.") from exc
            row = conn.execute(
                "SELECT id, name, color, created_at FROM members WHERE id = ?",
                (new_id,),
            ).fetchone()
            return dict(row)

    def delete_member(self, member_id: int) -> bool:
        with self.connection() as conn:
            cur = conn.execute("DELETE FROM members WHERE id = ?", (member_id,))
            return cur.rowcount > 0

    # ---- Categories ----

    def list_categories(self) -> list[dict[str, Any]]:
        with self.connection() as conn:
            rows = conn.execute(
                """
                SELECT
                    c.id,
                    c.name,
                    c.color,
                    c.created_at,
                    COUNT(dc.deadline_id) AS deadline_count,
                    COALESCE(SUM(CASE WHEN d.status = 'pending' THEN 1 ELSE 0 END), 0) AS pending_count
                FROM categories c
                LEFT JOIN deadline_categories dc ON dc.category_id = c.id
                LEFT JOIN deadlines d ON d.id = dc.deadline_id
                GROUP BY c.id, c.name, c.color, c.created_at
                ORDER BY LOWER(c.name) ASC
                """
            ).fetchall()
            result = []
            for r in rows:
                item = dict(r)
                item["deadline_count"] = int(item["deadline_count"] or 0)
                item["pending_count"] = int(item["pending_count"] or 0)
                result.append(item)
            return result

    def get_category(self, category_id: int) -> dict[str, Any] | None:
        with self.connection() as conn:
            row = conn.execute(
                "SELECT id, name, color, created_at FROM categories WHERE id = ?",
                (category_id,),
            ).fetchone()
            return dict(row) if row else None

    def create_category(
        self,
        name: str,
        color: str = "#6366f1",
        deadline_ids: list[int] | None = None,
    ) -> dict[str, Any]:
        clean_name = name.strip()
        if not clean_name:
            raise ValueError("Il nome della categoria non può essere vuoto.")
        if len(clean_name) > 50:
            raise ValueError("Il nome della categoria è troppo lungo (max 50 caratteri).")
        clean_color = normalize_color(color, "#6366f1")
        now = now_iso_seconds()
        with self.connection() as conn:
            try:
                cat_id = conn.insert_returning_id(
                    "INSERT INTO categories (name, color, created_at) VALUES (?, ?, ?)",
                    (clean_name, clean_color, now),
                )
            except _PG_INTEGRITY_ERROR as exc:
                raise ValueError(f"Esiste già una categoria chiamata '{clean_name}'.") from exc
            if deadline_ids is not None:
                self._sync_category_deadlines(conn, cat_id, deadline_ids)
        return self.get_category_with_counts(cat_id)

    def update_category(
        self,
        category_id: int,
        payload: dict[str, Any],
    ) -> dict[str, Any] | None:
        existing = self.get_category(category_id)
        if not existing:
            return None

        clean_name = str(payload.get("name", existing["name"])).strip()
        if not clean_name:
            raise ValueError("Il nome della categoria non può essere vuoto.")
        if len(clean_name) > 50:
            raise ValueError("Il nome della categoria è troppo lungo (max 50 caratteri).")
        clean_color = normalize_color(payload.get("color", existing["color"]), existing["color"])

        with self.connection() as conn:
            try:
                conn.execute(
                    "UPDATE categories SET name = ?, color = ? WHERE id = ?",
                    (clean_name, clean_color, category_id),
                )
            except _PG_INTEGRITY_ERROR as exc:
                raise ValueError(f"Esiste già una categoria chiamata '{clean_name}'.") from exc

            if "deadline_ids" in payload and isinstance(payload["deadline_ids"], list):
                self._sync_category_deadlines(conn, category_id, payload["deadline_ids"])

        return self.get_category_with_counts(category_id)

    def delete_category(self, category_id: int) -> bool:
        with self.connection() as conn:
            cur = conn.execute("DELETE FROM categories WHERE id = ?", (category_id,))
            return cur.rowcount > 0

    def get_category_with_counts(self, category_id: int) -> dict[str, Any]:
        for cat in self.list_categories():
            if cat["id"] == category_id:
                return cat
        raise ValueError("Categoria non trovata.")

    def _sync_category_deadlines(
        self, conn: _ConnWrapper, category_id: int, deadline_ids: list[Any]
    ) -> None:
        conn.execute("DELETE FROM deadline_categories WHERE category_id = ?", (category_id,))
        clean_ids: list[int] = []
        for raw_id in deadline_ids:
            try:
                clean_ids.append(int(raw_id))
            except (TypeError, ValueError):
                continue
        if not clean_ids:
            return
        placeholders = ",".join("?" for _ in clean_ids)
        existing_rows = conn.execute(
            f"SELECT id FROM deadlines WHERE id IN ({placeholders})", clean_ids
        ).fetchall()
        for r in existing_rows:
            conn.execute(
                "INSERT INTO deadline_categories (deadline_id, category_id) VALUES (?, ?) ON CONFLICT DO NOTHING",
                (r["id"], category_id),
            )

    def _sync_deadline_categories(
        self,
        conn: _ConnWrapper,
        deadline_id: int,
        category_ids: list[Any] | None = None,
        category_names: list[str] | None = None,
    ) -> None:
        resolved_ids: list[int] = []

        if category_ids is not None:
            for raw_id in category_ids:
                try:
                    resolved_ids.append(int(raw_id))
                except (TypeError, ValueError):
                    continue

        if category_names:
            now = now_iso_seconds()
            for raw_name in category_names:
                name = str(raw_name).strip()
                if not name:
                    continue
                row = conn.execute(
                    "SELECT id FROM categories WHERE LOWER(name) = LOWER(?)", (name,)
                ).fetchone()
                if row:
                    resolved_ids.append(int(row["id"]))
                else:
                    new_cat_id = conn.insert_returning_id(
                        "INSERT INTO categories (name, color, created_at) VALUES (?, ?, ?)",
                        (name, "#6366f1", now),
                    )
                    resolved_ids.append(new_cat_id)

        conn.execute("DELETE FROM deadline_categories WHERE deadline_id = ?", (deadline_id,))
        if not resolved_ids:
            return
        unique_ids = list(dict.fromkeys(resolved_ids))
        placeholders = ",".join("?" for _ in unique_ids)
        valid_rows = conn.execute(
            f"SELECT id FROM categories WHERE id IN ({placeholders})", unique_ids
        ).fetchall()
        for r in valid_rows:
            conn.execute(
                "INSERT INTO deadline_categories (deadline_id, category_id) VALUES (?, ?) ON CONFLICT DO NOTHING",
                (deadline_id, r["id"]),
            )

    def _attach_categories(
        self, conn: _ConnWrapper, deadlines: list[dict[str, Any]]
    ) -> list[dict[str, Any]]:
        if not deadlines:
            return deadlines
        ids = [d["id"] for d in deadlines]
        placeholders = ",".join("?" for _ in ids)
        rows = conn.execute(
            f"""
            SELECT dc.deadline_id, c.id, c.name, c.color
            FROM deadline_categories dc
            JOIN categories c ON c.id = dc.category_id
            WHERE dc.deadline_id IN ({placeholders})
            ORDER BY LOWER(c.name) ASC
            """,
            ids,
        ).fetchall()
        by_dl: dict[int, list[dict[str, Any]]] = {d_id: [] for d_id in ids}
        for r in rows:
            by_dl[r["deadline_id"]].append(
                {"id": r["id"], "name": r["name"], "color": r["color"]}
            )
        for d in deadlines:
            cats = by_dl.get(d["id"], [])
            d["categories"] = cats
            d["category_ids"] = [c["id"] for c in cats]
        return deadlines

    # ---- Deadlines ----

    def list_deadlines(
        self,
        *,
        status: str | None = None,
        assignee: str | None = None,
        category_id: int | None = None,
        search: str | None = None,
        month: str | None = None,
    ) -> list[dict[str, Any]]:
        clauses: list[str] = []
        params: list[Any] = []

        if status and status in VALID_STATUSES:
            clauses.append("d.status = ?")
            params.append(status)

        if assignee and assignee != "all":
            clauses.append("(d.assignee = ? OR d.assignee = 'Tutti' OR d.assignee LIKE ?)")
            params.extend([assignee, f"%{assignee}%"])

        if category_id is not None:
            clauses.append(
                "EXISTS (SELECT 1 FROM deadline_categories dc WHERE dc.deadline_id = d.id AND dc.category_id = ?)"
            )
            params.append(int(category_id))

        if search:
            clauses.append(
                """(
                    LOWER(d.title) LIKE LOWER(?)
                    OR LOWER(d.description) LIKE LOWER(?)
                    OR EXISTS (
                        SELECT 1 FROM deadline_categories dc
                        JOIN categories c ON c.id = dc.category_id
                        WHERE dc.deadline_id = d.id AND LOWER(c.name) LIKE LOWER(?)
                    )
                )"""
            )
            term = f"%{search.strip()}%"
            params.extend([term, term, term])

        if month:
            clauses.append("d.due_at LIKE ?")
            params.append(f"{month.strip()}%")

        where_sql = f"WHERE {' AND '.join(clauses)}" if clauses else ""
        query = f"SELECT d.* FROM deadlines d {where_sql} ORDER BY d.due_at ASC, d.id ASC"

        with self.connection() as conn:
            rows = conn.execute(query, params).fetchall()
            items = [self._row_to_deadline(r) for r in rows]
            return self._attach_categories(conn, items)

    def get_deadline(self, deadline_id: int) -> dict[str, Any] | None:
        with self.connection() as conn:
            row = conn.execute(
                "SELECT * FROM deadlines WHERE id = ?", (deadline_id,)
            ).fetchone()
            if not row:
                return None
            items = self._attach_categories(conn, [self._row_to_deadline(row)])
            return items[0]

    def create_deadline(self, payload: dict[str, Any]) -> dict[str, Any]:
        title = str(payload.get("title", "")).strip()
        if not title:
            raise ValueError("Il titolo della scadenza è obbligatorio.")
        if len(title) > 160:
            raise ValueError("Il titolo non può superare 160 caratteri.")

        due_raw = str(payload.get("due_at", "")).strip()
        if not due_raw:
            raise ValueError("La data di scadenza è obbligatoria.")
        due_at = normalize_due_at(due_raw)

        priority = str(payload.get("priority", "media")).strip().lower()
        if priority not in VALID_PRIORITIES:
            priority = "media"

        recurrence = str(payload.get("recurrence", "none")).strip().lower()
        if recurrence not in VALID_RECURRENCES:
            recurrence = "none"

        offsets = normalize_reminder_offsets(
            payload.get("reminder_offsets"),
            payload.get("remind_before_minutes"),
        )
        remind_before = offsets[0] if offsets else 0

        notify_on_due = 1 if bool(payload.get("notify_on_due", True)) else 0
        assignee = str(payload.get("assignee", "Tutti")).strip() or "Tutti"
        created_by = str(payload.get("created_by", "")).strip()
        description = str(payload.get("description", "")).strip()
        color = normalize_color(payload.get("color"), DEFAULT_DEADLINE_COLOR)

        category_ids = payload.get("category_ids")
        if not isinstance(category_ids, list):
            category_ids = None
        category_names = payload.get("categories_names")
        if not isinstance(category_names, list):
            single_cat = str(payload.get("category", "")).strip()
            category_names = [single_cat] if single_cat else None

        now = now_iso_seconds()
        with self.connection() as conn:
            dl_id = conn.insert_returning_id(
                """
                INSERT INTO deadlines (
                    title, description, due_at, assignee, created_by,
                    priority, color, status, remind_before_minutes,
                    reminder_offsets, sent_reminders,
                    recurrence, notify_on_due, reminder_sent, due_notified,
                    completed_at, created_at, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, 'pending', ?, ?, '[]', ?, ?, 0, 0, NULL, ?, ?)
                """,
                (
                    title,
                    description,
                    due_at,
                    assignee,
                    created_by,
                    priority,
                    color,
                    remind_before,
                    json.dumps(offsets),
                    recurrence,
                    notify_on_due,
                    now,
                    now,
                ),
            )
            if category_ids is not None or category_names is not None:
                self._sync_deadline_categories(
                    conn,
                    dl_id,
                    category_ids=category_ids,
                    category_names=category_names,
                )

            row = conn.execute("SELECT * FROM deadlines WHERE id = ?", (dl_id,)).fetchone()
            return self._attach_categories(conn, [self._row_to_deadline(row)])[0]

    def update_deadline(
        self, deadline_id: int, payload: dict[str, Any]
    ) -> tuple[dict[str, Any] | None, dict[str, Any] | None]:
        """Aggiorna una scadenza. Ritorna (scadenza_aggiornata, eventuale_nuova_ricorrenza)."""
        existing = self.get_deadline(deadline_id)
        if not existing:
            return None, None

        title = str(payload.get("title", existing["title"])).strip()
        if not title:
            raise ValueError("Il titolo della scadenza è obbligatorio.")

        due_at = existing["due_at"]
        due_changed = False
        if "due_at" in payload and payload["due_at"]:
            new_due = normalize_due_at(str(payload["due_at"]))
            due_changed = new_due != existing["due_at"]
            due_at = new_due

        description = str(payload.get("description", existing["description"])).strip()
        assignee = str(payload.get("assignee", existing["assignee"])).strip() or "Tutti"
        color = normalize_color(payload.get("color", existing["color"]), existing["color"])

        priority = str(payload.get("priority", existing["priority"])).strip().lower()
        if priority not in VALID_PRIORITIES:
            priority = existing["priority"]

        recurrence = str(payload.get("recurrence", existing["recurrence"])).strip().lower()
        if recurrence not in VALID_RECURRENCES:
            recurrence = existing["recurrence"]

        if "reminder_offsets" in payload or "remind_before_minutes" in payload:
            offsets = normalize_reminder_offsets(
                payload.get("reminder_offsets"),
                payload.get("remind_before_minutes"),
            )
        else:
            offsets = list(existing["reminder_offsets"])
        remind_before = offsets[0] if offsets else 0
        offsets_changed = offsets != existing["reminder_offsets"]

        notify_on_due = (
            1
            if bool(payload.get("notify_on_due", existing["notify_on_due"]))
            else 0
        )

        status = str(payload.get("status", existing["status"])).strip().lower()
        if status not in VALID_STATUSES:
            status = existing["status"]

        sent_reminders = list(existing["sent_reminders"])
        due_notified = 1 if existing["due_notified"] else 0

        if due_changed or offsets_changed:
            now_dt = datetime.now()
            due_dt = due_trigger_datetime(due_at)
            if due_dt > now_dt:
                due_notified = 0
                sent_reminders = [
                    off
                    for off in sent_reminders
                    if off in offsets and (due_dt - timedelta(minutes=off)) <= now_dt
                ]

        reminder_sent = 1 if (offsets and set(offsets).issubset(set(sent_reminders))) else 0

        completed_at = existing["completed_at"]
        just_completed = status == "completed" and existing["status"] != "completed"
        if just_completed:
            completed_at = now_iso_seconds()
        elif status == "pending":
            completed_at = None

        now = now_iso_seconds()
        with self.connection() as conn:
            conn.execute(
                """
                UPDATE deadlines
                SET title = ?, description = ?, due_at = ?, assignee = ?,
                    priority = ?, color = ?, status = ?,
                    remind_before_minutes = ?, reminder_offsets = ?, sent_reminders = ?,
                    recurrence = ?, notify_on_due = ?,
                    reminder_sent = ?, due_notified = ?, completed_at = ?, updated_at = ?
                WHERE id = ?
                """,
                (
                    title,
                    description,
                    due_at,
                    assignee,
                    priority,
                    color,
                    status,
                    remind_before,
                    json.dumps(offsets),
                    json.dumps(sent_reminders),
                    recurrence,
                    notify_on_due,
                    reminder_sent,
                    due_notified,
                    completed_at,
                    now,
                    deadline_id,
                ),
            )

            if "category_ids" in payload and isinstance(payload["category_ids"], list):
                self._sync_deadline_categories(
                    conn, deadline_id, category_ids=payload["category_ids"]
                )

            updated_row = conn.execute(
                "SELECT * FROM deadlines WHERE id = ?", (deadline_id,)
            ).fetchone()
            updated = self._attach_categories(conn, [self._row_to_deadline(updated_row)])[0]

        next_instance: dict[str, Any] | None = None
        if just_completed and recurrence != "none":
            next_due = compute_next_due_at(due_at, recurrence)
            next_instance = self.create_deadline(
                {
                    "title": title,
                    "description": description,
                    "due_at": next_due,
                    "assignee": assignee,
                    "created_by": existing["created_by"],
                    "priority": priority,
                    "color": color,
                    "category_ids": updated["category_ids"],
                    "reminder_offsets": offsets,
                    "recurrence": recurrence,
                    "notify_on_due": bool(notify_on_due),
                }
            )

        return updated, next_instance

    def delete_deadline(self, deadline_id: int) -> bool:
        with self.connection() as conn:
            cur = conn.execute("DELETE FROM deadlines WHERE id = ?", (deadline_id,))
            return cur.rowcount > 0

    def get_pending_for_notifications(self) -> list[dict[str, Any]]:
        with self.connection() as conn:
            rows = conn.execute(
                """
                SELECT * FROM deadlines
                WHERE status = 'pending'
                  AND (
                    (notify_on_due = 1 AND due_notified = 0)
                    OR (reminder_offsets != '[]' AND reminder_sent = 0)
                  )
                ORDER BY due_at ASC
                """
            ).fetchall()
            items = [self._row_to_deadline(r) for r in rows]
            return self._attach_categories(conn, items)

    def mark_reminder_offset_sent(self, deadline_id: int, offset_minutes: int) -> None:
        with self.connection() as conn:
            row = conn.execute(
                "SELECT reminder_offsets, sent_reminders FROM deadlines WHERE id = ?",
                (deadline_id,),
            ).fetchone()
            if not row:
                return
            offsets = parse_int_list_json(row["reminder_offsets"])
            sent = set(parse_int_list_json(row["sent_reminders"]))
            sent.add(int(offset_minutes))
            all_done = 1 if (offsets and set(offsets).issubset(sent)) else 0
            conn.execute(
                """
                UPDATE deadlines
                SET sent_reminders = ?, reminder_sent = ?, updated_at = ?
                WHERE id = ?
                """,
                (json.dumps(sorted(sent, reverse=True)), all_done, now_iso_seconds(), deadline_id),
            )

    def mark_notification_sent(self, deadline_id: int, kind: str) -> None:
        if kind == "reminder":
            with self.connection() as conn:
                row = conn.execute(
                    "SELECT reminder_offsets FROM deadlines WHERE id = ?", (deadline_id,)
                ).fetchone()
                offs = row["reminder_offsets"] if row else "[]"
                conn.execute(
                    "UPDATE deadlines SET reminder_sent = 1, sent_reminders = ?, updated_at = ? WHERE id = ?",
                    (offs, now_iso_seconds(), deadline_id),
                )
            return

        with self.connection() as conn:
            conn.execute(
                "UPDATE deadlines SET due_notified = 1, updated_at = ? WHERE id = ?",
                (now_iso_seconds(), deadline_id),
            )

    # ---- Settings & Logs ----

    def get_settings(self) -> dict[str, str]:
        with self.connection() as conn:
            rows = conn.execute("SELECT key, value FROM settings").fetchall()
            return {r["key"]: r["value"] for r in rows}

    def update_settings(self, updates: dict[str, Any]) -> dict[str, str]:
        allowed = {
            "calendar_title",
            "telegram_bot_token",
            "telegram_chat_id",
            "telegram_chat_title",
            "notify_on_create",
            "notify_on_complete",
        }
        with self.connection() as conn:
            for key, value in updates.items():
                if key not in allowed:
                    continue
                if key in {"notify_on_create", "notify_on_complete"}:
                    str_val = "1" if str(value).lower() in {"1", "true", "yes", "on"} else "0"
                else:
                    str_val = str(value).strip()
                conn.execute(
                    "INSERT INTO settings (key, value) VALUES (?, ?) "
                    "ON CONFLICT(key) DO UPDATE SET value = excluded.value",
                    (key, str_val),
                )
        return self.get_settings()

    def add_notification_log(
        self,
        *,
        deadline_id: int | None,
        kind: str,
        message: str,
        success: bool,
        error: str = "",
    ) -> None:
        with self.connection() as conn:
            conn.execute(
                """
                INSERT INTO notification_logs (deadline_id, kind, message, success, error, sent_at)
                VALUES (?, ?, ?, ?, ?, ?)
                """,
                (deadline_id, kind, message, 1 if success else 0, error, now_iso_seconds()),
            )
            conn.execute(
                """
                DELETE FROM notification_logs
                WHERE id NOT IN (
                    SELECT id FROM notification_logs ORDER BY id DESC LIMIT 100
                )
                """
            )

    def list_notification_logs(self, limit: int = 30) -> list[dict[str, Any]]:
        with self.connection() as conn:
            rows = conn.execute(
                "SELECT * FROM notification_logs ORDER BY id DESC LIMIT ?",
                (limit,),
            ).fetchall()
            result = []
            for r in rows:
                item = dict(r)
                item["success"] = bool(item["success"])
                result.append(item)
            return result

    @staticmethod
    def _row_to_deadline(row: Any) -> dict[str, Any]:
        d = dict(row)
        d["notify_on_due"] = bool(d["notify_on_due"])
        d["reminder_sent"] = bool(d["reminder_sent"])
        d["due_notified"] = bool(d["due_notified"])
        offsets = parse_int_list_json(d.get("reminder_offsets"))
        if not offsets and int(d.get("remind_before_minutes") or 0) > 0:
            offsets = [int(d["remind_before_minutes"])]
        d["reminder_offsets"] = sorted(set(offsets), reverse=True)
        d["sent_reminders"] = sorted(set(parse_int_list_json(d.get("sent_reminders"))), reverse=True)
        return d
