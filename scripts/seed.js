import fs from 'node:fs';
import { loadConfig } from '../server/config.js';
import { initDatabase, seedDemoData } from '../server/db.js';

const config = loadConfig();

if (process.env.NODE_ENV === 'production' && !process.argv.includes('--force')) {
  console.error('Refusing to reset database in production without --force.');
  process.exit(1);
}

for (const suffix of ['', '-wal', '-shm']) {
  const filePath = `${config.dbPath}${suffix}`;
  if (fs.existsSync(filePath)) {
    fs.rmSync(filePath, { force: true });
  }
}

const db = initDatabase(config.dbPath);
seedDemoData(db);

const proctors = db.prepare('SELECT id, name, email, department FROM proctors ORDER BY id ASC').all();
const studentCount = db.prepare('SELECT COUNT(*) AS count FROM students').get().count;
const draftCount = db.prepare('SELECT COUNT(*) AS count FROM message_drafts').get().count;
const pollCount = db.prepare('SELECT COUNT(*) AS count FROM polls').get().count;

db.close();

console.log('Seeded Proctor Agent database with made-up demo data.');
console.log(`Database: ${config.dbPath}`);
console.log(`Proctors: ${proctors.length}, Students: ${studentCount}, Drafts: ${draftCount}, Polls: ${pollCount}`);
for (const p of proctors) {
  console.log(`- ${p.name} (${p.department}): ${p.email} / ProctorPass123!`);
}
