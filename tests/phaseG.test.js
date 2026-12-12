import { afterEach, beforeEach, describe, expect, it } from 'vitest';
import request from 'supertest';
import JSZip from 'jszip';
import { initDatabase, seedDemoData } from '../server/db.js';
import { createApp } from '../server/app.js';

async function buildSampleDocxBuffer(rows) {
  const zip = new JSZip();
  zip.file(
    '[Content_Types].xml',
    `<?xml version="1.0" encoding="UTF-8" standalone="yes"?>
     <Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">
       <Default Extension="rels" ContentType="application/vnd.openxmlformats-officedocument.relationships+xml"/>
       <Default Extension="xml" ContentType="application/xml"/>
       <Override PartName="/word/document.xml" ContentType="application/vnd.openxmlformats-officedocument.wordprocessingml.document.main+xml"/>
     </Types>`
  );
  zip.file(
    '_rels/.rels',
    `<?xml version="1.0" encoding="UTF-8" standalone="yes"?>
     <Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">
       <Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/officeDocument" Target="word/document.xml"/>
     </Relationships>`
  );

  const xmlEscape = (s) =>
    String(s || '')
      .replace(/&/g, '&amp;')
      .replace(/</g, '&lt;')
      .replace(/>/g, '&gt;');

  const trXml = rows
    .map(
      (cells) =>
        `<w:tr>${cells
          .map(
            (cell) =>
              `<w:tc><w:p><w:r><w:t>${xmlEscape(cell)}</w:t></w:r></w:p></w:tc>`
          )
          .join('')}</w:tr>`
    )
    .join('');

  zip.file(
    'word/document.xml',
    `<?xml version="1.0" encoding="UTF-8" standalone="yes"?>
     <w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main">
       <w:body>
         <w:tbl>${trXml}</w:tbl>
       </w:body>
     </w:document>`
  );

  return zip.generateAsync({ type: 'nodebuffer' });
}

describe('Phase G: DOCX, PDF, Images, ZIP & Folder Imports', () => {
  let db;
  let app;
  let proctorToken;
  let geminiCalls;

  beforeEach(async () => {
    geminiCalls = [];
    db = initDatabase(':memory:');
    seedDemoData(db);

    const mockGenerateFn = async (requestParams, meta) => {
      geminiCalls.push({ requestParams, meta });
      return {
        text: JSON.stringify({
          students: [
            {
              roll_no: '24B11IT005',
              name: 'Vikram Aditya',
              parent_name: 'Ramesh Aditya',
              parent_phone: '+919000000105',
              mid2_marks: '26/30',
              attendance: '88%',
              fee_due: '0',
              uncertain_fields: ['attendance'],
            },
            {
              roll_no: '24B11CS008',
              name: 'Secret CS Student',
              parent_name: 'Secret CS Parent',
              parent_phone: '+919888888888',
              mid2_marks: '29/30',
              attendance: '97%',
              fee_due: '0',
              uncertain_fields: [],
            },
          ],
        }),
      };
    };

    const config = {
      port: 3000,
      dryRun: true,
      dbPath: ':memory:',
      jwtSecret: 'test-secret-phase-g',
      geminiModel: 'gemini-3.8-flash',
    };

    app = createApp({
      db,
      config,
      geminiOptions: {
        apiKey: 'mock-key',
        generateFn: mockGenerateFn,
      },
    });

    const loginRes = await request(app).post('/api/auth/login').send({
      email: 'ananya.rao@university.example',
      password: 'ProctorPass123!',
    });
    proctorToken = loginRes.body.token;
  });

  afterEach(() => {
    db.close();
  });

  it('parses DOCX tables in code without calling Gemini and excludes out-of-range rows', async () => {
    const docxBuffer = await buildSampleDocxBuffer([
      ['Roll No', 'Student Name', 'Parent Name', 'Parent Phone', 'Mid 2', 'Attendance'],
      ['24B11IT004', 'Sneha Kulkarni', 'Prakash Kulkarni', '+919000000104', '27/30', '92%'],
      ['24B11CS009', 'Other Dept Student', 'Other Parent', '+919000000299', '25/30', '90%'],
    ]);

    const res = await request(app)
      .post('/api/import/preview')
      .set('Authorization', `Bearer ${proctorToken}`)
      .attach('file', docxBuffer, 'mid2-it.docx');

    expect(res.status).toBe(200);
    expect(geminiCalls.length).toBe(0);
    expect(res.body.counts.readyToSave).toBe(1);
    expect(res.body.counts.outOfRange).toBe(1);
    expect(res.body.readyRows[0].record.roll_no).toBe('24B11IT004');
    expect(res.body.readyRows[0].record.mid2_marks).toBe('27/30');
  });

  it('requires whole-page privacy acknowledgment for PDF/images and immediately discards non-owned extracted rows', async () => {
    const fakePng = Buffer.from('89504e470d0a1a0a', 'hex');

    const rejected = await request(app)
      .post('/api/import/preview')
      .set('Authorization', `Bearer ${proctorToken}`)
      .attach('file', fakePng, 'scan.png');

    expect(rejected.status).toBe(400);
    expect(rejected.body.error).toMatch(/Whole-page Gemini privacy/i);
    expect(geminiCalls.length).toBe(0);

    const okRes = await request(app)
      .post('/api/import/preview')
      .set('Authorization', `Bearer ${proctorToken}`)
      .field('acknowledgedWholePageUpload', 'true')
      .attach('file', fakePng, 'scan.png');

    expect(okRes.status).toBe(200);
    expect(geminiCalls.length).toBe(1);
    expect(okRes.body.discardedNonOwnedCount).toBe(1);
    expect(okRes.body.counts.readyToSave).toBe(1);
    expect(okRes.body.counts.imageExtracted).toBe(1);
    expect(okRes.body.imageExtractedRows[0].rollNo).toBe('24B11IT005');
    expect(okRes.body.imageExtractedRows[0].uncertainFields).toContain('attendance');

    // Non-owned row details must NEVER appear anywhere in API response or DB
    const serialized = JSON.stringify(okRes.body);
    expect(serialized).not.toContain('Secret CS Student');
    expect(serialized).not.toContain('24B11CS008');
    expect(serialized).not.toContain('9888888888');

    const dbStudent = db
      .prepare('SELECT * FROM students WHERE roll_no = ?')
      .get('24B11CS008');
    expect(dbStudent).toBeUndefined();
  });

  it('unpacks ZIP archives safely (blocking zip-slip paths) and supports multi-file folder uploads', async () => {
    const csvContent = [
      'Roll No,Student Name,Parent Name,Parent Phone,Mid 2',
      '24B11IT004,Sneha Kulkarni,Prakash Kulkarni,+919000000104,28/30',
    ].join('\n');
    const docxBuffer = await buildSampleDocxBuffer([
      ['Roll No', 'Student Name', 'Parent Phone', 'Fee Due'],
      ['24B11IT004', 'Sneha Kulkarni', '+919000000104', '1500'],
    ]);
    const fakePdf = Buffer.from('%PDF-1.4\n', 'utf-8');

    const zip = new JSZip();
    zip.file('roster.csv', csvContent);
    zip.file('subfolder/fees.docx', docxBuffer);
    zip.file('marks.pdf', fakePdf);
    zip.file('../../etc/passwd', 'root:x:0:0');
    const zipBuffer = await zip.generateAsync({ type: 'nodebuffer' });

    // Without acknowledgment, ZIP containing PDF is rejected before Gemini call
    const blockedZip = await request(app)
      .post('/api/import/preview')
      .set('Authorization', `Bearer ${proctorToken}`)
      .attach('file', zipBuffer, 'semester-pack.zip');

    expect(blockedZip.status).toBe(400);
    expect(geminiCalls.length).toBe(0);

    const zipRes = await request(app)
      .post('/api/import/preview')
      .set('Authorization', `Bearer ${proctorToken}`)
      .field('acknowledgedWholePageUpload', 'true')
      .attach('file', zipBuffer, 'semester-pack.zip');

    expect(zipRes.status).toBe(200);
    expect(zipRes.body.processedFiles.length).toBe(3);
    expect(zipRes.body.skippedFiles.some((s) => s.name.includes('etc/passwd'))).toBe(true);
    expect(zipRes.body.counts.duplicates).toBe(1); // 24B11IT004 appeared in both csv and docx
    expect(zipRes.body.counts.readyToSave).toBe(2); // 24B11IT004 + 24B11IT005 (from PDF)
    expect(zipRes.body.discardedNonOwnedCount).toBe(1);

    // Nothing saved yet until explicit confirm
    expect(db.prepare('SELECT * FROM students WHERE roll_no = ?').get('24B11IT004')).toBeUndefined();

    // Folder multi-file upload test
    const folderRes = await request(app)
      .post('/api/import/preview')
      .set('Authorization', `Bearer ${proctorToken}`)
      .field('relativePaths', JSON.stringify(['dept-folder/roster.csv', 'dept-folder/fees.docx']))
      .attach('files', Buffer.from(csvContent, 'utf-8'), 'roster.csv')
      .attach('files', docxBuffer, 'fees.docx');

    expect(folderRes.status).toBe(200);
    expect(folderRes.body.processedFiles.map((f) => f.name)).toEqual([
      'dept-folder/roster.csv',
      'dept-folder/fees.docx',
    ]);
  });
});
