import json
import sqlite3
from pathlib import Path
import bcrypt


def _dict_factory(cursor: sqlite3.Cursor, row: tuple) -> dict:
    return {col[0]: row[idx] for idx, col in enumerate(cursor.description)}


def init_database(db_path: str) -> sqlite3.Connection:
    if db_path != ":memory:":
        Path(db_path).parent.mkdir(parents=True, exist_ok=True)

    conn = sqlite3.connect(db_path, check_same_thread=False)
    conn.row_factory = _dict_factory
    conn.execute("PRAGMA foreign_keys = ON")
    conn.execute("PRAGMA journal_mode = WAL")

    conn.executescript(
        """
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
    )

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
