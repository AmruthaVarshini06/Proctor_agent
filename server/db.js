import fs from 'node:fs';
import path from 'node:path';
import Database from 'better-sqlite3';
import bcrypt from 'bcrypt';

export function initDatabase(dbPath) {
  if (dbPath !== ':memory:') {
    fs.mkdirSync(path.dirname(dbPath), { recursive: true });
  }

  const db = new Database(dbPath);
  db.pragma('foreign_keys = ON');
  db.pragma('journal_mode = WAL');

  db.exec(`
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
  `);

  const ensureColumn = (table, colName, colDef) => {
    const cols = db.prepare(`PRAGMA table_info(${table})`).all();
    if (!cols.some((c) => c.name === colName)) {
      db.exec(`ALTER TABLE ${table} ADD COLUMN ${colName} ${colDef}`);
    }
  };

  ensureColumn('message_drafts', 'recipient_filter', "TEXT NOT NULL DEFAULT 'all'");
  ensureColumn('message_drafts', 'target_rolls_json', "TEXT NOT NULL DEFAULT '[]'");
  ensureColumn('message_drafts', 'translated_language', "TEXT NOT NULL DEFAULT ''");
  ensureColumn('message_drafts', 'translated_text', "TEXT NOT NULL DEFAULT ''");
  ensureColumn('polls', 'recipient_filter', "TEXT NOT NULL DEFAULT 'all'");
  ensureColumn('polls', 'target_rolls_json', "TEXT NOT NULL DEFAULT '[]'");
  ensureColumn('polls', 'content_hash', "TEXT NOT NULL DEFAULT ''");
  ensureColumn('polls', 'dry_run', 'INTEGER NOT NULL DEFAULT 1');
  ensureColumn('message_sends', 'retry_approval_hash', "TEXT NOT NULL DEFAULT ''");

  return db;
}

export function seedDemoData(db) {
  const countRow = db.prepare('SELECT COUNT(*) AS count FROM proctors').get();
  if (countRow.count > 0) return;

  const passwordHash = bcrypt.hashSync('ProctorPass123!', 10);

  const insertProctor = db.prepare(
    'INSERT INTO proctors (name, email, password_hash, department) VALUES (?, ?, ?, ?)'
  );
  const insertRange = db.prepare(
    'INSERT INTO roll_ranges (proctor_id, prefix, start_serial, end_serial) VALUES (?, ?, ?, ?)'
  );
  const insertStudent = db.prepare(`
    INSERT INTO students (
      proctor_id, roll_no, name, parent_name, parent_phone,
      consent_confirmed_at, opted_out, mid1_marks, mid2_marks,
      semester_results, attendance, fee_due, course_reg_status
    ) VALUES (?, ?, ?, ?, ?, datetime('now'), ?, ?, ?, ?, ?, ?, ?)
  `);
  const insertDraft = db.prepare(
    'INSERT INTO message_drafts (proctor_id, title, template_text, status) VALUES (?, ?, ?, ?)'
  );
  const insertPoll = db.prepare(
    'INSERT INTO polls (proctor_id, question, options_json, status) VALUES (?, ?, ?, ?)'
  );
  const insertAudit = db.prepare(
    'INSERT INTO audit_logs (proctor_id, action, details_json) VALUES (?, ?, ?)'
  );

  const runSeed = db.transaction(() => {
    const p1 = insertProctor.run(
      'Dr. Ananya Rao',
      'ananya.rao@university.example',
      passwordHash,
      'Information Technology'
    ).lastInsertRowid;

    insertRange.run(p1, '24B11IT', 1, 10);
    insertStudent.run(
      p1, '24B11IT001', 'Aarav Sharma', 'Rajesh Sharma', '+919000000101',
      0, '24/30', '27/30', '8.6 SGPA', '91%', '0', 'Registered'
    );
    insertStudent.run(
      p1, '24B11IT002', 'Diya Reddy', 'Srinivas Reddy', '+919000000102',
      0, '21/30', '23/30', '7.9 SGPA', '84%', '4500', 'Registered'
    );
    insertStudent.run(
      p1, '24B11IT003', 'Karthik Varma', 'Mohan Varma', '+919000000103',
      1, '18/30', '19/30', '7.2 SGPA', '76%', '12000', 'Pending'
    );
    insertDraft.run(
      p1,
      'Sample Mid-2 Marks Update',
      'From Prof. Ananya Rao, Information Technology: {student_name} ({roll_no}) scored {mid2_marks}.',
      'draft'
    );
    insertPoll.run(
      p1,
      'Preferred parent-proctor meeting slot this Saturday?',
      JSON.stringify(['10:00 AM', '2:00 PM', '4:00 PM']),
      'draft'
    );
    insertAudit.run(
      p1,
      'DEMO_SEED_INITIALIZED',
      JSON.stringify({ ranges: ['24B11IT001-24B11IT010'], studentCount: 3 })
    );

    const p2 = insertProctor.run(
      'Prof. Vikram Nair',
      'vikram.nair@university.example',
      passwordHash,
      'Computer Science'
    ).lastInsertRowid;

    insertRange.run(p2, '24B11CS', 1, 10);
    insertStudent.run(
      p2, '24B11CS001', 'Meera Iyer', 'Subramanian Iyer', '+919000000201',
      0, '28/30', '29/30', '9.4 SGPA', '96%', '0', 'Registered'
    );
    insertStudent.run(
      p2, '24B11CS002', 'Rohan Patel', 'Kiran Patel', '+919000000202',
      0, '20/30', '22/30', '7.8 SGPA', '81%', '2500', 'Registered'
    );
    insertAudit.run(
      p2,
      'DEMO_SEED_INITIALIZED',
      JSON.stringify({ ranges: ['24B11CS001-24B11CS010'], studentCount: 2 })
    );
  });

  runSeed();
}
