import express from 'express';
import bcrypt from 'bcrypt';
import { signProctorToken } from '../middleware/auth.js';

function sanitizeText(value, maxLen = 120) {
  if (typeof value !== 'string') return '';
  return value.trim().slice(0, maxLen);
}

function getProctorCounts(db, proctorId) {
  const rangesCount = db
    .prepare('SELECT COUNT(*) AS count FROM roll_ranges WHERE proctor_id = ?')
    .get(proctorId).count;
  const studentsCount = db
    .prepare('SELECT COUNT(*) AS count FROM students WHERE proctor_id = ?')
    .get(proctorId).count;
  const unsentDraftsCount = db
    .prepare("SELECT COUNT(*) AS count FROM message_drafts WHERE proctor_id = ? AND status IN ('draft', 'approved')")
    .get(proctorId).count;
  const unsentPollsCount = db
    .prepare("SELECT COUNT(*) AS count FROM polls WHERE proctor_id = ? AND status = 'draft'")
    .get(proctorId).count;

  return {
    rangesCount,
    studentsCount,
    unsentDraftsCount,
    unsentPollsCount,
  };
}

export function createAuthRouter({ db, config, requireAuth, authLimiter }) {
  const router = express.Router();

  const findByEmail = db.prepare('SELECT * FROM proctors WHERE email = ?');
  const insertProctor = db.prepare(
    'INSERT INTO proctors (name, email, password_hash, department) VALUES (?, ?, ?, ?)'
  );
  const insertAudit = db.prepare(
    'INSERT INTO audit_logs (proctor_id, action, details_json) VALUES (?, ?, ?)'
  );

  router.post('/register', authLimiter, async (req, res) => {
    try {
      const name = sanitizeText(req.body?.name, 80);
      const email = sanitizeText(req.body?.email, 120).toLowerCase();
      const password = typeof req.body?.password === 'string' ? req.body.password : '';
      const department = sanitizeText(req.body?.department || '', 80);

      if (name.length < 2) {
        return res.status(400).json({ error: 'Full name must be at least 2 characters.' });
      }
      if (!/^[^\s@]+@[^\s@]+\.[^\s@]+$/.test(email)) {
        return res.status(400).json({ error: 'Please enter a valid email address.' });
      }
      if (password.length < 8 || password.length > 128) {
        return res.status(400).json({ error: 'Password must be between 8 and 128 characters.' });
      }

      const existing = findByEmail.get(email);
      if (existing) {
        return res.status(409).json({ error: 'An account with this email already exists.' });
      }

      const passwordHash = await bcrypt.hash(password, 10);

      const createTx = db.transaction(() => {
        const result = insertProctor.run(name, email, passwordHash, department);
        const proctorId = Number(result.lastInsertRowid);
        insertAudit.run(
          proctorId,
          'PROCTOR_REGISTERED',
          JSON.stringify({ department: department || null })
        );
        return proctorId;
      });

      const proctorId = createTx();
      const proctor = db
        .prepare('SELECT id, name, email, department, created_at FROM proctors WHERE id = ?')
        .get(proctorId);

      const token = signProctorToken(proctor, config.jwtSecret);
      return res.status(201).json({
        token,
        proctor,
        dryRun: config.dryRun,
        counts: getProctorCounts(db, proctor.id),
      });
    } catch {
      return res.status(500).json({ error: 'Unable to register proctor account.' });
    }
  });

  router.post('/login', authLimiter, async (req, res) => {
    try {
      const email = sanitizeText(req.body?.email, 120).toLowerCase();
      const password = typeof req.body?.password === 'string' ? req.body.password : '';

      if (!email || !password) {
        return res.status(400).json({ error: 'Email and password are required.' });
      }

      const user = findByEmail.get(email);
      if (!user) {
        return res.status(401).json({ error: 'Invalid email or password.' });
      }

      const passwordValid = await bcrypt.compare(password, user.password_hash);
      if (!passwordValid) {
        return res.status(401).json({ error: 'Invalid email or password.' });
      }

      insertAudit.run(user.id, 'PROCTOR_LOGIN', JSON.stringify({ method: 'password' }));

      const proctor = {
        id: user.id,
        name: user.name,
        email: user.email,
        department: user.department,
        created_at: user.created_at,
      };
      const token = signProctorToken(proctor, config.jwtSecret);

      return res.json({
        token,
        proctor,
        dryRun: config.dryRun,
        counts: getProctorCounts(db, proctor.id),
      });
    } catch {
      return res.status(500).json({ error: 'Unable to sign in.' });
    }
  });

  router.get('/me', requireAuth, (req, res) => {
    return res.json({
      proctor: req.proctor,
      dryRun: config.dryRun,
      counts: getProctorCounts(db, req.proctor.id),
    });
  });

  return router;
}
