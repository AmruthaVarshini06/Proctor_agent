import { describe, it, expect, beforeEach } from 'vitest';
import request from 'supertest';
import { initDatabase, seedDemoData } from '../server/db.js';
import { createApp } from '../server/app.js';
import {
  isRollOwnedByRanges,
  parseRollNumber,
  parseRollRange,
} from '../server/lib/rollNumbers.js';

function createTestContext() {
  const db = initDatabase(':memory:');
  seedDemoData(db);
  const config = {
    port: 3000,
    dryRun: true,
    dbPath: ':memory:',
    jwtSecret: 'test-only-ephemeral-secret',
    geminiModel: 'gemini-3.8-flash',
  };
  const app = createApp({ db, config });
  return { db, app };
}

describe('Phase A: Roll Number Validation & Ownership', () => {
  it('trims outer spaces and uppercases valid roll numbers', () => {
    const parsed = parseRollNumber('  24b11it001  ');
    expect(parsed.valid).toBe(true);
    expect(parsed.normalized).toBe('24B11IT001');
    expect(parsed.prefix).toBe('24B11IT');
    expect(parsed.serial).toBe(1);
  });

  it('flags badly formatted roll numbers without silently fixing them', () => {
    const badInputs = [
      '24B11IT01',      // 2-digit serial
      '24B11IT0001',    // 4-digit serial
      '24B11IT-001',    // hyphen
      '24B11IT 001',    // internal space
      '24B11IT000',     // serial 000
      '24B11IT',        // missing serial
      '',               // empty
    ];

    for (const raw of badInputs) {
      const parsed = parseRollNumber(raw);
      expect(parsed.valid).toBe(false);
    }
  });

  it('rejects mismatched prefixes or inverted start/end bounds in a range', () => {
    expect(parseRollRange('24B11IT001', '24B11CS010').valid).toBe(false);
    expect(parseRollRange('24B11IT020', '24B11IT010').valid).toBe(false);
    expect(parseRollRange('24B11IT001', '24B11IT030').valid).toBe(true);
  });

  it('enforces exact prefix and inclusive serial boundaries across multiple prefixes', () => {
    const ranges = [
      { prefix: '24B11IT', start_serial: 1, end_serial: 10 },
      { prefix: '24B11CS', start_serial: 5, end_serial: 15 },
    ];

    expect(isRollOwnedByRanges('24B11IT001', ranges).owned).toBe(true);
    expect(isRollOwnedByRanges('24B11IT010', ranges).owned).toBe(true);
    expect(isRollOwnedByRanges('24B11IT011', ranges).owned).toBe(false);
    expect(isRollOwnedByRanges('24B11CS005', ranges).owned).toBe(true);
    expect(isRollOwnedByRanges('24B11CS004', ranges).owned).toBe(false);
    expect(isRollOwnedByRanges('24B11EC005', ranges).owned).toBe(false);
  });
});

describe('Phase A: Auth, Proctor Isolation & Range Change Cancellation', () => {
  let ctx;

  beforeEach(() => {
    ctx = createTestContext();
  });

  it('registers a new proctor, hashes password, and enforces authentication', async () => {
    const unauth = await request(ctx.app).get('/api/proctor/ranges');
    expect(unauth.status).toBe(401);

    const reg = await request(ctx.app)
      .post('/api/auth/register')
      .send({
        name: 'Prof. Kiran Desai',
        email: 'kiran.desai@university.example',
        password: 'StrongPassword123',
        department: 'Electronics',
      });

    expect(reg.status).toBe(201);
    expect(reg.body.token).toBeTruthy();
    expect(reg.body.proctor.department).toBe('Electronics');

    const stored = ctx.db
      .prepare('SELECT password_hash FROM proctors WHERE email = ?')
      .get('kiran.desai@university.example');
    expect(stored.password_hash).not.toBe('StrongPassword123');
    expect(stored.password_hash.startsWith('$2')).toBe(true);
  });

  it('allows multiple ranges with different prefixes and blocks cross-proctor access', async () => {
    const login1 = await request(ctx.app)
      .post('/api/auth/login')
      .send({ email: 'ananya.rao@university.example', password: 'ProctorPass123!' });
    const login2 = await request(ctx.app)
      .post('/api/auth/login')
      .send({ email: 'vikram.nair@university.example', password: 'ProctorPass123!' });

    const token1 = login1.body.token;
    const token2 = login2.body.token;

    // Proctor 1 sees only IT students, never CSE students
    const p1Students = await request(ctx.app)
      .get('/api/proctor/students')
      .set('Authorization', `Bearer ${token1}`);
    expect(p1Students.status).toBe(200);
    expect(p1Students.body.students.every((s) => s.roll_no.startsWith('24B11IT'))).toBe(true);
    expect(p1Students.body.students.some((s) => s.roll_no.startsWith('24B11CS'))).toBe(false);

    // Proctor 1 adds a second range with a different prefix
    const addSecond = await request(ctx.app)
      .post('/api/proctor/ranges')
      .set('Authorization', `Bearer ${token1}`)
      .send({ startRoll: '24B11AI001', endRoll: '24B11AI020' });
    expect(addSecond.status).toBe(201);
    expect(addSecond.body.ranges.length).toBe(2);

    // Proctor 2 cannot update or delete Proctor 1's range
    const p1RangeId = addSecond.body.ranges[0].id;
    const crossUpdate = await request(ctx.app)
      .put(`/api/proctor/ranges/${p1RangeId}`)
      .set('Authorization', `Bearer ${token2}`)
      .send({ startRoll: '24B11CS001', endRoll: '24B11CS050' });
    expect(crossUpdate.status).toBe(404);

    const crossDelete = await request(ctx.app)
      .delete(`/api/proctor/ranges/${p1RangeId}`)
      .set('Authorization', `Bearer ${token2}`);
    expect(crossDelete.status).toBe(404);
  });

  it('cancels all unsent drafts and unsent polls when a roll range changes', async () => {
    const login1 = await request(ctx.app)
      .post('/api/auth/login')
      .send({ email: 'ananya.rao@university.example', password: 'ProctorPass123!' });
    const token1 = login1.body.token;

    expect(login1.body.counts.unsentDraftsCount).toBe(1);
    expect(login1.body.counts.unsentPollsCount).toBe(1);

    const rangesRes = await request(ctx.app)
      .get('/api/proctor/ranges')
      .set('Authorization', `Bearer ${token1}`);
    const rangeId = rangesRes.body.ranges[0].id;

    const updateRes = await request(ctx.app)
      .put(`/api/proctor/ranges/${rangeId}`)
      .set('Authorization', `Bearer ${token1}`)
      .send({ startRoll: '24B11IT001', endRoll: '24B11IT025' });

    expect(updateRes.status).toBe(200);
    expect(updateRes.body.cancelledDrafts).toBe(1);
    expect(updateRes.body.cancelledPolls).toBe(1);

    const afterMe = await request(ctx.app)
      .get('/api/auth/me')
      .set('Authorization', `Bearer ${token1}`);
    expect(afterMe.body.counts.unsentDraftsCount).toBe(0);
    expect(afterMe.body.counts.unsentPollsCount).toBe(0);
  });
});
