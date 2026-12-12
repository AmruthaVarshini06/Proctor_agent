import jwt from 'jsonwebtoken';
import { rateLimit } from 'express-rate-limit';

export function signProctorToken(proctor, jwtSecret) {
  return jwt.sign(
    { sub: proctor.id, email: proctor.email },
    jwtSecret,
    { expiresIn: '12h' }
  );
}

export function createRequireAuth(db, jwtSecret) {
  const selectProctor = db.prepare(
    'SELECT id, name, email, department, created_at FROM proctors WHERE id = ?'
  );

  return function requireAuth(req, res, next) {
    const authHeader = req.headers.authorization || '';
    const match = /^Bearer\s+(.+)$/i.exec(authHeader);
    if (!match) {
      return res.status(401).json({ error: 'Authentication required.' });
    }

    try {
      const payload = jwt.verify(match[1], jwtSecret);
      const proctor = selectProctor.get(payload.sub);
      if (!proctor) {
        return res.status(401).json({ error: 'Proctor session is no longer valid.' });
      }
      req.proctor = proctor;
      return next();
    } catch {
      return res.status(401).json({ error: 'Invalid or expired session token.' });
    }
  };
}

export function createAuthRateLimiter() {
  return rateLimit({
    windowMs: 15 * 60 * 1000,
    max: 60,
    standardHeaders: true,
    legacyHeaders: false,
    message: { error: 'Too many authentication attempts. Please wait a few minutes and try again.' },
  });
}

export function createGeminiRateLimiter() {
  return rateLimit({
    windowMs: 15 * 60 * 1000,
    max: 30,
    standardHeaders: true,
    legacyHeaders: false,
    message: { error: 'Too many AI mapping requests. Please wait a few minutes and try again.' },
  });
}

export function createWebhookRateLimiter() {
  return rateLimit({
    windowMs: 1 * 60 * 1000,
    max: 240,
    standardHeaders: true,
    legacyHeaders: false,
    message: { error: 'Webhook rate limit exceeded.' },
  });
}
