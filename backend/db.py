import json
import re
import sqlite3
import threading
from pathlib import Path
import bcrypt


_PG_NOW_EXPR = "to_char(NOW() AT TIME ZONE 'UTC', 'YYYY-MM-DD HH24:MI:SS')"


def _replace_qmarks(sql: str) -> str:
    """Replace SQLite ? placeholders with PostgreSQL %s outside single-quoted literals."""
    out: list[str] = []
    in_quote = False
    i = 0
    n = len(sql)
    while i < n:
        ch = sql[i]
        if ch == "'":
            out.append(ch)
            if in_quote and i + 1 < n and sql[i + 1] == "'":
                out.append("'")
                i += 2
                continue
            in_quote = not in_quote
        elif ch == "?" and not in_quote:
            out.append("%s")
        else:
            out.append(ch)
        i += 1
    return "".join(out)


def _translate_sql_for_postgres(sql: str) -> tuple[str, bool]:
    """Convert SQLite-flavored SQL into PostgreSQL-compatible SQL and flag if RETURNING id applies."""
    converted = _replace_qmarks(sql.strip().rstrip(";"))
    converted = re.sub(r"datetime\s*\(\s*'now'\s*\)", _PG_NOW_EXPR, converted, flags=re.IGNORECASE)

    ignore_conflict = False
    if re.match(r"^\s*INSERT\s+OR\s+IGNORE\s+INTO\b", converted, flags=re.IGNORECASE):
        converted = re.sub(r"^\s*INSERT\s+OR\s+IGNORE\s+INTO\b", "INSERT INTO", converted, flags=re.IGNORECASE)
        ignore_conflict = True

    if ignore_conflict and "ON CONFLICT" not in converted.upper():
        converted = f"{converted} ON CONFLICT DO NOTHING"

    is_insert = bool(re.match(r"^\s*INSERT\s+INTO\b", converted, flags=re.IGNORECASE))
    wants_returning_id = (
        is_insert
        and not ignore_conflict
        and "RETURNING" not in converted.upper()
        and "ON CONFLICT DO NOTHING" not in converted.upper()
    )
    if wants_returning_id:
        converted = f"{converted} RETURNING id"
    return converted, wants_returning_id


class PostgresCursorWrapper:
    def __init__(self, rows: list[dict] | None = None, lastrowid: int | None = None, rowcount: int = 0):
        self._rows = rows or []
        self._idx = 0
        self.lastrowid = lastrowid
        self.rowcount = rowcount

    def fetchone(self) -> dict | None:
        if self._idx >= len(self._rows):
            return None
        row = self._rows[self._idx]
        self._idx += 1
        return row

    def fetchall(self) -> list[dict]:
        rem = self._rows[self._idx :]
        self._idx = len(self._rows)
        return rem


class PostgresConnection:
    """Thread-safe psycopg wrapper matching the sqlite3.Connection API used by the app."""

    def __init__(self, dsn: str):
        import psycopg
        from psycopg.rows import dict_row

        self._dsn = dsn
        self._psycopg = psycopg
        self._dict_row = dict_row
        self._lock = threading.RLock()
        self._in_tx = 0
        self._conn = self._connect()

    def _connect(self):
        return self._psycopg.connect(self._dsn, row_factory=self._dict_row, autocommit=False)

    def _reconnect_if_needed(self) -> None:
        if self._conn.closed:
            self._conn = self._connect()

    def execute(self, sql: str, params: tuple | list = ()) -> PostgresCursorWrapper:
        pg_sql, wants_returning_id = _translate_sql_for_postgres(sql)
        with self._lock:
            for attempt in range(2):
                try:
                    self._reconnect_if_needed()
                    with self._conn.cursor() as cur:
                        cur.execute(pg_sql, tuple(params) if params else ())
                        rows = cur.fetchall() if cur.description else []
                        rowcount = cur.rowcount if cur.rowcount is not None else 0
                    if self._in_tx == 0:
                        self._conn.commit()
                    lastrowid = rows[0]["id"] if (wants_returning_id and rows and "id" in rows[0]) else None
                    return PostgresCursorWrapper(rows=rows, lastrowid=lastrowid, rowcount=rowcount)
                except (self._psycopg.OperationalError, self._psycopg.InterfaceError):
                    if self._in_tx > 0 or attempt == 1:
                        raise
                    try:
                        self._conn.close()
                    except Exception:
                        pass
                    self._conn = self._connect()
            return PostgresCursorWrapper()

    def commit(self) -> None:
        with self._lock:
            self._conn.commit()

    def close(self) -> None:
        with self._lock:
            self._conn.close()

    def __enter__(self):
        self._lock.acquire()
        self._reconnect_if_needed()
        self._in_tx += 1
        return self

    def __exit__(self, exc_type, exc_val, exc_tb):
        try:
            self._in_tx -= 1
            if self._in_tx == 0:
                if exc_type is not None:
                    self._conn.rollback()
                else:
                    self._conn.commit()
        finally:
            self._lock.release()


def _dict_factory(cursor: sqlite3.Cursor, row: tuple) -> dict:
    return {col[0]: row[idx] for idx, col in enumerate(cursor.description)}


_SCHEMA_SQL = """
        CREATE TABLE IF NOT EXISTS proctors (
          id INTEGER PRIMARY KEY AUTOINCREMENT,
          name TEXT NOT NULL,
          email TEXT NOT NULL UNIQUE,
          password_hash TEXT NOT NULL,
          department TEXT NOT NULL DEFAULT '',
          created_at TEXT NOT NULL DEFAULT (datetime('now'))
        );

        CREATE TABLE IF NOT EXISTS roll_ranges (
          id INTEGER PRIMARY KEY AUTOINCREMENT,
          proctor_id INTEGER NOT NULL,
          prefix TEXT NOT NULL,
          start_serial INTEGER NOT NULL,
          end_serial INTEGER NOT NULL,
          created_at TEXT NOT NULL DEFAULT (datetime('now')),
          FOREIGN KEY (proctor_id) REFERENCES proctors(id) ON DELETE CASCADE
        );

        CREATE TABLE IF NOT EXISTS students (
          id INTEGER PRIMARY KEY AUTOINCREMENT,
          proctor_id INTEGER NOT NULL,
          roll_no TEXT NOT NULL,
          name TEXT NOT NULL,
          parent_name TEXT NOT NULL DEFAULT '',
          parent_phone TEXT NOT NULL DEFAULT '',
          consent_confirmed_at TEXT,
          opted_out INTEGER NOT NULL DEFAULT 0,
          mid1_marks TEXT DEFAULT '',
          mid2_marks TEXT DEFAULT '',
          semester_results TEXT DEFAULT '',
          attendance TEXT DEFAULT '',
          fee_due TEXT DEFAULT '',
          course_reg_status TEXT DEFAULT '',
          created_at TEXT NOT NULL DEFAULT (datetime('now')),
          updated_at TEXT NOT NULL DEFAULT (datetime('now')),
          UNIQUE (proctor_id, roll_no),
          FOREIGN KEY (proctor_id) REFERENCES proctors(id) ON DELETE CASCADE
        );

        CREATE TABLE IF NOT EXISTS message_drafts (
          id INTEGER PRIMARY KEY AUTOINCREMENT,
          proctor_id INTEGER NOT NULL,
          title TEXT NOT NULL,
          template_text TEXT NOT NULL,
          status TEXT NOT NULL DEFAULT 'draft',
          content_hash TEXT DEFAULT '',
          recipient_filter TEXT NOT NULL DEFAULT 'all',
          target_rolls_json TEXT NOT NULL DEFAULT '[]',
          translated_language TEXT NOT NULL DEFAULT '',
          translated_text TEXT NOT NULL DEFAULT '',
          created_at TEXT NOT NULL DEFAULT (datetime('now')),
          updated_at TEXT NOT NULL DEFAULT (datetime('now')),
          FOREIGN KEY (proctor_id) REFERENCES proctors(id) ON DELETE CASCADE
        );

        CREATE TABLE IF NOT EXISTS polls (
          id INTEGER PRIMARY KEY AUTOINCREMENT,
          proctor_id INTEGER NOT NULL,
          question TEXT NOT NULL,
          options_json TEXT NOT NULL,
          status TEXT NOT NULL DEFAULT 'draft',
          recipient_filter TEXT NOT NULL DEFAULT 'all',
          target_rolls_json TEXT NOT NULL DEFAULT '[]',
          content_hash TEXT NOT NULL DEFAULT '',
          dry_run INTEGER NOT NULL DEFAULT 1,
          created_at TEXT NOT NULL DEFAULT (datetime('now')),
          closed_at TEXT,
          FOREIGN KEY (proctor_id) REFERENCES proctors(id) ON DELETE CASCADE
        );

        CREATE TABLE IF NOT EXISTS audit_logs (
          id INTEGER PRIMARY KEY AUTOINCREMENT,
          proctor_id INTEGER,
          action TEXT NOT NULL,
          details_json TEXT NOT NULL DEFAULT '{}',
          created_at TEXT NOT NULL DEFAULT (datetime('now')),
          FOREIGN KEY (proctor_id) REFERENCES proctors(id) ON DELETE SET NULL
        );

        CREATE TABLE IF NOT EXISTS message_batches (
          id INTEGER PRIMARY KEY AUTOINCREMENT,
          proctor_id INTEGER NOT NULL,
          draft_id INTEGER,
          title TEXT NOT NULL,
          content_hash TEXT NOT NULL,
          status TEXT NOT NULL DEFAULT 'completed',
          dry_run INTEGER NOT NULL DEFAULT 1,
          recipient_count INTEGER NOT NULL DEFAULT 0,
          created_at TEXT NOT NULL DEFAULT (datetime('now')),
          FOREIGN KEY (proctor_id) REFERENCES proctors(id) ON DELETE CASCADE
        );

        CREATE TABLE IF NOT EXISTS message_sends (
          id INTEGER PRIMARY KEY AUTOINCREMENT,
          batch_id INTEGER NOT NULL,
          proctor_id INTEGER NOT NULL,
          student_id INTEGER NOT NULL,
          roll_no TEXT NOT NULL,
          parent_phone TEXT NOT NULL,
          rendered_message TEXT NOT NULL,
          idempotency_key TEXT NOT NULL UNIQUE,
          whatsapp_message_id TEXT NOT NULL DEFAULT '',
          status TEXT NOT NULL DEFAULT 'pending',
          error_message TEXT NOT NULL DEFAULT '',
          retry_count INTEGER NOT NULL DEFAULT 0,
          retry_approval_hash TEXT NOT NULL DEFAULT '',
          created_at TEXT NOT NULL DEFAULT (datetime('now')),
          updated_at TEXT NOT NULL DEFAULT (datetime('now')),
          FOREIGN KEY (batch_id) REFERENCES message_batches(id) ON DELETE CASCADE,
          FOREIGN KEY (proctor_id) REFERENCES proctors(id) ON DELETE CASCADE
        );

        CREATE TABLE IF NOT EXISTS webhook_events (
          id INTEGER PRIMARY KEY AUTOINCREMENT,
          event_key TEXT NOT NULL UNIQUE,
          event_type TEXT NOT NULL,
          created_at TEXT NOT NULL DEFAULT (datetime('now'))
        );

        CREATE TABLE IF NOT EXISTS counselling_notes (
          id INTEGER PRIMARY KEY AUTOINCREMENT,
          proctor_id INTEGER NOT NULL,
          student_id INTEGER NOT NULL,
          roll_no TEXT NOT NULL,
          note_text TEXT NOT NULL,
          follow_up_date TEXT NOT NULL DEFAULT '',
          created_at TEXT NOT NULL DEFAULT (datetime('now')),
          FOREIGN KEY (proctor_id) REFERENCES proctors(id) ON DELETE CASCADE,
          FOREIGN KEY (student_id) REFERENCES students(id) ON DELETE CASCADE
        );

        CREATE TABLE IF NOT EXISTS poll_recipients (
          id INTEGER PRIMARY KEY AUTOINCREMENT,
          poll_id INTEGER NOT NULL,
          proctor_id INTEGER NOT NULL,
          student_id INTEGER NOT NULL,
          roll_no TEXT NOT NULL,
          parent_phone TEXT NOT NULL,
          idempotency_key TEXT NOT NULL UNIQUE,
          whatsapp_message_id TEXT NOT NULL DEFAULT '',
          send_status TEXT NOT NULL DEFAULT 'pending',
          error_message TEXT NOT NULL DEFAULT '',
          latest_answer_index INTEGER,
          latest_answer_text TEXT NOT NULL DEFAULT '',
          answered_at TEXT,
          late_after_close INTEGER NOT NULL DEFAULT 0,
          answer_history_json TEXT NOT NULL DEFAULT '[]',
          created_at TEXT NOT NULL DEFAULT (datetime('now')),
          updated_at TEXT NOT NULL DEFAULT (datetime('now')),
          UNIQUE (poll_id, student_id),
          FOREIGN KEY (poll_id) REFERENCES polls(id) ON DELETE CASCADE,
          FOREIGN KEY (proctor_id) REFERENCES proctors(id) ON DELETE CASCADE
        );

        CREATE TABLE IF NOT EXISTS poll_unmatched_replies (
          id INTEGER PRIMARY KEY AUTOINCREMENT,
          proctor_id INTEGER NOT NULL,
          poll_id INTEGER,
          student_id INTEGER,
          roll_no TEXT NOT NULL DEFAULT '',
          parent_phone TEXT NOT NULL,
          reply_text TEXT NOT NULL,
          whatsapp_message_id TEXT NOT NULL DEFAULT '',
          created_at TEXT NOT NULL DEFAULT (datetime('now')),
          FOREIGN KEY (proctor_id) REFERENCES proctors(id) ON DELETE CASCADE
        );
"""


def init_database(db_path: str, database_url: str = "") -> sqlite3.Connection | PostgresConnection:
    if database_url:
        conn = PostgresConnection(database_url)
        pg_schema = (
            _SCHEMA_SQL.replace("INTEGER PRIMARY KEY AUTOINCREMENT", "SERIAL PRIMARY KEY")
            .replace("DEFAULT (datetime('now'))", f"DEFAULT ({_PG_NOW_EXPR})")
        )
        with conn:
            for stmt in pg_schema.split(";"):
                clean_stmt = stmt.strip()
                if clean_stmt:
                    conn.execute(clean_stmt)
        return conn

    if db_path != ":memory:":
        Path(db_path).parent.mkdir(parents=True, exist_ok=True)

    conn = sqlite3.connect(db_path, check_same_thread=False)
    conn.row_factory = _dict_factory
    conn.execute("PRAGMA foreign_keys = ON")
    conn.execute("PRAGMA journal_mode = WAL")
    conn.executescript(_SCHEMA_SQL)

    def ensure_column(table: str, col_name: str, col_def: str) -> None:
        cols = conn.execute(f"PRAGMA table_info({table})").fetchall()
        if not any(c["name"] == col_name for c in cols):
            conn.execute(f"ALTER TABLE {table} ADD COLUMN {col_name} {col_def}")

    ensure_column("message_drafts", "recipient_filter", "TEXT NOT NULL DEFAULT 'all'")
    ensure_column("message_drafts", "target_rolls_json", "TEXT NOT NULL DEFAULT '[]'")
    ensure_column("message_drafts", "translated_language", "TEXT NOT NULL DEFAULT ''")
    ensure_column("message_drafts", "translated_text", "TEXT NOT NULL DEFAULT ''")
    ensure_column("polls", "recipient_filter", "TEXT NOT NULL DEFAULT 'all'")
    ensure_column("polls", "target_rolls_json", "TEXT NOT NULL DEFAULT '[]'")
    ensure_column("polls", "content_hash", "TEXT NOT NULL DEFAULT ''")
    ensure_column("polls", "dry_run", "INTEGER NOT NULL DEFAULT 1")
    ensure_column("message_sends", "retry_approval_hash", "TEXT NOT NULL DEFAULT ''")
    conn.commit()
    return conn


def seed_demo_data(conn: sqlite3.Connection) -> None:
    count_row = conn.execute("SELECT COUNT(*) AS count FROM proctors").fetchone()
    if count_row and count_row["count"] > 0:
        return

    password_hash = bcrypt.hashpw(b"ProctorPass123!", bcrypt.gensalt(rounds=10)).decode("utf-8")

    with conn:
        cur = conn.execute(
            "INSERT INTO proctors (name, email, password_hash, department) VALUES (?, ?, ?, ?)",
            ("Harika", "harika@adityauniversity.in", password_hash, "Information Technology"),
        )
        p1 = cur.lastrowid

        conn.execute(
            "INSERT INTO roll_ranges (proctor_id, prefix, start_serial, end_serial) VALUES (?, ?, ?, ?)",
            (p1, "24B11IT", 1, 10),
        )

        student_sql = """
            INSERT INTO students (
              proctor_id, roll_no, name, parent_name, parent_phone,
              consent_confirmed_at, opted_out, mid1_marks, mid2_marks,
              semester_results, attendance, fee_due, course_reg_status
            ) VALUES (?, ?, ?, ?, ?, datetime('now'), ?, ?, ?, ?, ?, ?, ?)
        """
        conn.execute(
            student_sql,
            (p1, "24B11IT001", "Aarav Sharma", "Rajesh Sharma", "+919000000101", 0, "24/30", "27/30", "8.6 SGPA", "91%", "0", "Registered"),
        )
        conn.execute(
            student_sql,
            (p1, "24B11IT002", "Diya Reddy", "Srinivas Reddy", "+919000000102", 0, "21/30", "23/30", "7.9 SGPA", "84%", "4500", "Registered"),
        )
        conn.execute(
            student_sql,
            (p1, "24B11IT003", "Karthik Varma", "Mohan Varma", "+919000000103", 1, "18/30", "19/30", "7.2 SGPA", "76%", "12000", "Pending"),
        )
        conn.execute(
            "INSERT INTO message_drafts (proctor_id, title, template_text, status) VALUES (?, ?, ?, ?)",
            (p1, "Sample Mid-2 Marks Update", "From Harika, Information Technology: {student_name} ({roll_no}) scored {mid2_marks}.", "draft"),
        )
        conn.execute(
            "INSERT INTO polls (proctor_id, question, options_json, status) VALUES (?, ?, ?, ?)",
            (p1, "Preferred parent-proctor meeting slot this Saturday?", json.dumps(["10:00 AM", "2:00 PM", "4:00 PM"]), "draft"),
        )
        conn.execute(
            "INSERT INTO audit_logs (proctor_id, action, details_json) VALUES (?, ?, ?)",
            (p1, "DEMO_SEED_INITIALIZED", json.dumps({"ranges": ["24B11IT001-24B11IT010"], "studentCount": 3})),
        )

        cur2 = conn.execute(
            "INSERT INTO proctors (name, email, password_hash, department) VALUES (?, ?, ?, ?)",
            ("Prof. Vikram Nair", "vikram.nair@adityauniversity.in", password_hash, "Computer Science"),
        )
        p2 = cur2.lastrowid
        conn.execute(
            "INSERT INTO roll_ranges (proctor_id, prefix, start_serial, end_serial) VALUES (?, ?, ?, ?)",
            (p2, "24B11CS", 1, 10),
        )
        conn.execute(
            student_sql,
            (p2, "24B11CS001", "Meera Iyer", "Subramanian Iyer", "+919000000201", 0, "28/30", "29/30", "9.4 SGPA", "96%", "0", "Registered"),
        )
        conn.execute(
            student_sql,
            (p2, "24B11CS002", "Rohan Patel", "Kiran Patel", "+919000000202", 0, "20/30", "22/30", "7.8 SGPA", "81%", "2500", "Registered"),
        )
        conn.execute(
            "INSERT INTO audit_logs (proctor_id, action, details_json) VALUES (?, ?, ?)",
            (p2, "DEMO_SEED_INITIALIZED", json.dumps({"ranges": ["24B11CS001-24B11CS010"], "studentCount": 2})),
        )
