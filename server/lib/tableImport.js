import { parse as parseCsvSync } from 'csv-parse/sync';
import ExcelJS from 'exceljs';
import { isRollOwnedByRanges, parseRollNumber } from './rollNumbers.js';
import { looksLikePhone, validateParentPhone } from './phone.js';
import { maskPhone } from './mask.js';
import { mapUnfamiliarHeadersWithGemini } from './gemini.js';

export const STUDENT_FIELDS = [
  { key: 'roll_no', label: 'Roll Number' },
  { key: 'name', label: 'Student Name' },
  { key: 'parent_name', label: 'Parent Name' },
  { key: 'parent_phone', label: 'Parent Phone' },
  { key: 'mid1_marks', label: 'Mid-1 Marks' },
  { key: 'mid2_marks', label: 'Mid-2 Marks' },
  { key: 'semester_results', label: 'Semester Results' },
  { key: 'attendance', label: 'Attendance' },
  { key: 'fee_due', label: 'Fee Due' },
  { key: 'course_reg_status', label: 'Course Reg Status' },
];

const KNOWN_ALIASES = {
  roll: 'roll_no',
  rollno: 'roll_no',
  rollnumber: 'roll_no',
  rollnum: 'roll_no',
  regno: 'roll_no',
  registrationno: 'roll_no',
  registrationnumber: 'roll_no',
  hallticket: 'roll_no',
  htno: 'roll_no',
  studentid: 'roll_no',

  name: 'name',
  studentname: 'name',
  fullname: 'name',
  student: 'name',

  parentname: 'parent_name',
  parent: 'parent_name',
  guardianname: 'parent_name',
  guardian: 'parent_name',
  fathername: 'parent_name',
  mothername: 'parent_name',

  parentphone: 'parent_phone',
  parentmobile: 'parent_phone',
  parentcontact: 'parent_phone',
  phone: 'parent_phone',
  phonenumber: 'parent_phone',
  phoneno: 'parent_phone',
  mobile: 'parent_phone',
  mobileno: 'parent_phone',
  mobilenumber: 'parent_phone',
  whatsapp: 'parent_phone',
  whatsappno: 'parent_phone',
  whatsappnumber: 'parent_phone',
  contact: 'parent_phone',
  contactno: 'parent_phone',

  mid1: 'mid1_marks',
  mid1marks: 'mid1_marks',
  midterm1: 'mid1_marks',
  m1: 'mid1_marks',

  mid2: 'mid2_marks',
  mid2marks: 'mid2_marks',
  midterm2: 'mid2_marks',
  m2: 'mid2_marks',

  semesterresults: 'semester_results',
  semesterresult: 'semester_results',
  semresults: 'semester_results',
  semresult: 'semester_results',
  results: 'semester_results',
  sgpa: 'semester_results',
  cgpa: 'semester_results',
  gpa: 'semester_results',

  attendance: 'attendance',
  attendancepct: 'attendance',
  attendancepercentage: 'attendance',
  att: 'attendance',

  feedue: 'fee_due',
  feedues: 'fee_due',
  dues: 'fee_due',
  fee: 'fee_due',
  pendingfee: 'fee_due',
  feebalance: 'fee_due',

  courseregstatus: 'course_reg_status',
  courseregistration: 'course_reg_status',
  courseregistrationstatus: 'course_reg_status',
  registrationstatus: 'course_reg_status',
  regstatus: 'course_reg_status',
};

function normalizeHeaderKey(header) {
  return String(header || '')
    .trim()
    .toLowerCase()
    .replace(/[^a-z0-9]/g, '');
}

function cellToString(val) {
  if (val === null || val === undefined) return '';
  if (typeof val === 'object') {
    if (val instanceof Date) return val.toISOString().slice(0, 10);
    if (Array.isArray(val.richText)) {
      return val.richText.map((part) => part.text || '').join('').trim();
    }
    if ('result' in val && val.result !== undefined) {
      return cellToString(val.result);
    }
    if ('text' in val && val.text !== undefined) {
      return String(val.text).trim();
    }
    return '';
  }
  return String(val).trim();
}

export async function parseUploadedTable(buffer, filename) {
  const lower = String(filename || '').toLowerCase();

  if (lower.endsWith('.csv')) {
    const text = buffer.toString('utf-8').replace(/^\uFEFF/, '');
    const records = parseCsvSync(text, {
      columns: false,
      skip_empty_lines: true,
      relax_column_count: true,
      trim: true,
    });
    if (records.length === 0) {
      throw new Error('The CSV file is empty.');
    }
    const headers = records[0].map((h) => cellToString(h));
    const rows = records.slice(1).map((row) =>
      headers.map((_, idx) => cellToString(row[idx]))
    );
    return { headers, rows };
  }

  if (lower.endsWith('.xlsx')) {
    const workbook = new ExcelJS.Workbook();
    await workbook.xlsx.load(buffer);
    const sheet = workbook.worksheets.find((ws) => ws.actualRowCount > 0) || workbook.worksheets[0];
    if (!sheet) {
      throw new Error('The XLSX workbook has no readable sheets.');
    }

    const rawRows = [];
    sheet.eachRow({ includeEmpty: false }, (row) => {
      const values = row.values.slice(1).map(cellToString);
      if (values.some((v) => v !== '')) {
        rawRows.push(values);
      }
    });

    if (rawRows.length === 0) {
      throw new Error('The XLSX sheet is empty.');
    }

    const colCount = Math.max(...rawRows.map((r) => r.length));
    const headers = Array.from({ length: colCount }, (_, i) => cellToString(rawRows[0][i]));
    const rows = rawRows.slice(1).map((r) =>
      Array.from({ length: colCount }, (_, i) => cellToString(r[i]))
    );
    return { headers, rows };
  }

  throw new Error('Unsupported file type. Only .csv and .xlsx files are accepted.');
}

export function mapColumnsDeterministically(headers) {
  const mapping = {};
  const usedFields = new Set();
  const unfamiliarIndices = [];

  headers.forEach((header, idx) => {
    const key = normalizeHeaderKey(header);
    const matched = KNOWN_ALIASES[key];
    if (matched && !usedFields.has(matched)) {
      mapping[idx] = matched;
      usedFields.add(matched);
    } else if (String(header || '').trim() !== '') {
      unfamiliarIndices.push(idx);
    }
  });

  return { mapping, unfamiliarIndices };
}

// Find which column holds roll numbers so non-owned rows can ALWAYS be filtered before Gemini sees anything.
export function detectRollColumnIndex(headers, rows, mapping, proctorRanges) {
  for (const [idxStr, field] of Object.entries(mapping)) {
    if (field === 'roll_no') return Number(idxStr);
  }

  let bestIdx = -1;
  let bestScore = 0;
  for (let colIdx = 0; colIdx < headers.length; colIdx += 1) {
    let validCount = 0;
    for (const row of rows.slice(0, 50)) {
      const parsed = parseRollNumber(row[colIdx] || '');
      if (parsed.valid) {
        validCount += isRollOwnedByRanges(parsed.normalized, proctorRanges).owned ? 2 : 1;
      }
    }
    if (validCount > bestScore) {
      bestScore = validCount;
      bestIdx = colIdx;
    }
  }
  return bestIdx;
}

// Build strictly minimized Gemini payload: headers + at most 3 owned rows with all phone numbers masked.
export function buildMinimizedGeminiPayload({ headers, rows, mapping, proctorRanges }) {
  const rollColIdx = detectRollColumnIndex(headers, rows, mapping, proctorRanges);
  if (rollColIdx < 0) {
    return { headers: headers.slice(), sampleRows: [] };
  }

  const ownedRows = [];
  for (const row of rows) {
    const ownership = isRollOwnedByRanges(row[rollColIdx] || '', proctorRanges);
    if (!ownership.owned) continue;

    const maskedRow = headers.map((_, colIdx) => {
      const rawCell = row[colIdx] || '';
      if (mapping[colIdx] === 'parent_phone' || looksLikePhone(rawCell)) {
        return rawCell ? maskPhone(rawCell) : '';
      }
      return rawCell;
    });

    ownedRows.push(maskedRow);
    if (ownedRows.length >= 3) break;
  }

  return {
    headers: headers.slice(),
    sampleRows: ownedRows,
  };
}

export async function resolveColumnMappings({
  headers,
  rows,
  proctorRanges,
  manualMapping = null,
  geminiOptions = {},
}) {
  const { mapping: deterministic, unfamiliarIndices } = mapColumnsDeterministically(headers);
  const combinedMapping = { ...deterministic };

  if (manualMapping && typeof manualMapping === 'object') {
    const validKeys = new Set(STUDENT_FIELDS.map((f) => f.key));
    const nextMapping = {};
    const used = new Set();
    for (const [idxStr, field] of Object.entries(manualMapping)) {
      const idx = Number(idxStr);
      if (Number.isInteger(idx) && idx >= 0 && idx < headers.length && validKeys.has(field) && !used.has(field)) {
        nextMapping[idx] = field;
        used.add(field);
      }
    }
    return {
      mapping: nextMapping,
      unfamiliarHeaders: headers.filter((_, i) => !nextMapping[i] && String(headers[i] || '').trim() !== ''),
      geminiUsed: false,
      geminiStatus: 'manual',
      geminiError: null,
    };
  }

  const unfamiliarHeaders = unfamiliarIndices.map((idx) => headers[idx]);
  let geminiUsed = false;
  let geminiStatus = unfamiliarHeaders.length === 0 ? 'not_needed' : 'skipped';
  let geminiError = null;

  if (unfamiliarHeaders.length > 0 && geminiOptions.enableGemini !== false) {
    // Filter rows to proctor's own students and mask phones BEFORE Gemini sees anything.
    const minimized = buildMinimizedGeminiPayload({
      headers,
      rows,
      mapping: combinedMapping,
      proctorRanges,
    });

    const aiResult = await mapUnfamiliarHeadersWithGemini({
      headers: minimized.headers,
      sampleRows: minimized.sampleRows,
      ...geminiOptions,
    });

    geminiUsed = aiResult.ok;
    geminiStatus = aiResult.status;
    geminiError = aiResult.error || null;

    if (aiResult.ok) {
      const usedFields = new Set(Object.values(combinedMapping));
      for (const idx of unfamiliarIndices) {
        const headerName = headers[idx];
        const suggestedField = aiResult.mappings[headerName];
        if (suggestedField && !usedFields.has(suggestedField)) {
          combinedMapping[idx] = suggestedField;
          usedFields.add(suggestedField);
        }
      }
    }
  }

  const remainingUnfamiliar = headers.filter(
    (h, idx) => !combinedMapping[idx] && String(h || '').trim() !== ''
  );

  return {
    mapping: combinedMapping,
    unfamiliarHeaders: remainingUnfamiliar,
    geminiUsed,
    geminiStatus,
    geminiError,
  };
}

export function buildImportPreview({
  rows,
  mapping,
  proctorRanges,
  existingStudents,
  rowMeta = [],
}) {
  const existingByRoll = new Map();
  for (const student of existingStudents) {
    existingByRoll.set(student.roll_no, student);
  }

  const rollColEntry = Object.entries(mapping).find(([, field]) => field === 'roll_no');
  const rollColIdx = rollColEntry ? Number(rollColEntry[0]) : -1;

  if (rollColIdx < 0) {
    return {
      missingRollColumn: true,
      readyRows: [],
      overwrites: [],
      duplicates: [],
      conflicts: [],
      invalidRolls: [],
      outOfRangeRows: [],
      invalidPhones: [],
      missingStudents: [],
      imageExtractedRows: [],
      counts: {
        totalRows: rows.length,
        readyToSave: 0,
        newRecords: 0,
        overwrites: 0,
        duplicates: 0,
        conflicts: 0,
        invalidRolls: 0,
        outOfRange: 0,
        invalidPhones: 0,
        missingStudents: existingStudents.length,
        imageExtracted: 0,
      },
    };
  }

  const seenRollsInFile = new Map();
  const readyRows = [];
  const overwrites = [];
  const duplicates = [];
  const conflicts = [];
  const invalidRolls = [];
  const outOfRangeRows = [];
  const invalidPhones = [];
  const imageExtractedRows = [];
  const presentOwnedRolls = new Set();

  rows.forEach((row, index) => {
    const meta = rowMeta[index] || {};
    const rowNumber = index + 2; // 1-based header = row 1
    const rawRoll = row[rollColIdx] || '';
    const ownership = isRollOwnedByRanges(rawRoll, proctorRanges);

    if (!ownership.valid) {
      invalidRolls.push({
        rowNumber,
        rawRoll,
        sourceFile: meta.sourceFile || '',
        reason: ownership.reason,
      });
      return;
    }

    if (!ownership.owned) {
      outOfRangeRows.push({
        rowNumber,
        rollNo: ownership.normalized,
        sourceFile: meta.sourceFile || '',
        reason: 'Outside your allotted roll ranges (excluded).',
      });
      return;
    }

    const record = {
      roll_no: ownership.normalized,
      name: '',
      parent_name: '',
      parent_phone: '',
      mid1_marks: '',
      mid2_marks: '',
      semester_results: '',
      attendance: '',
      fee_due: '',
      course_reg_status: '',
    };

    for (const [colIdxStr, field] of Object.entries(mapping)) {
      if (field === 'roll_no') continue;
      record[field] = String(row[Number(colIdxStr)] || '').trim();
    }

    presentOwnedRolls.add(record.roll_no);

    if (seenRollsInFile.has(record.roll_no)) {
      const firstSeen = seenRollsInFile.get(record.roll_no);
      const differingFields = [];
      for (const f of STUDENT_FIELDS) {
        if (f.key === 'roll_no') continue;
        if ((firstSeen.record[f.key] || '') !== (record[f.key] || '')) {
          differingFields.push(f.key);
        }
      }
      duplicates.push({
        rollNo: record.roll_no,
        firstRow: firstSeen.rowNumber,
        duplicateRow: rowNumber,
        sourceFile: meta.sourceFile || '',
        hasConflictingValues: differingFields.length > 0,
        differingFields,
      });
      if (differingFields.length > 0) {
        conflicts.push({
          rowNumber,
          rollNo: record.roll_no,
          sourceFile: meta.sourceFile || '',
          type: 'duplicate_conflict',
          message: `Duplicate row differs on: ${differingFields.join(', ')}`,
        });
      }
      return;
    }

    seenRollsInFile.set(record.roll_no, { rowNumber, record });

    // Validate parent phone without guessing missing values.
    const phoneCheck = validateParentPhone(record.parent_phone);
    let phoneWarning = null;
    if (!phoneCheck.valid) {
      invalidPhones.push({
        rowNumber,
        rollNo: record.roll_no,
        rawPhone: record.parent_phone,
        missing: phoneCheck.missing,
        reason: phoneCheck.reason,
      });
      phoneWarning = phoneCheck.reason;
      record.parent_phone = '';
    } else {
      record.parent_phone = phoneCheck.normalized;
    }

    if (meta.fromImage) {
      imageExtractedRows.push({
        rowNumber,
        rollNo: record.roll_no,
        studentName: record.name || '',
        sourceFile: meta.sourceFile || '',
        uncertainFields: Array.isArray(meta.uncertainFields) ? meta.uncertainFields : [],
        summary: STUDENT_FIELDS.filter((f) => f.key !== 'roll_no' && record[f.key])
          .map((f) => `${f.label}: ${f.key === 'parent_phone' ? maskPhone(record[f.key]) : record[f.key]}`)
          .join(', '),
      });
    }

    const existing = existingByRoll.get(record.roll_no);
    if (existing) {
      const changedFields = [];
      for (const f of STUDENT_FIELDS) {
        if (f.key === 'roll_no') continue;
        const incomingVal = record[f.key];
        const existingVal = String(existing[f.key] || '');
        if (incomingVal !== '' && incomingVal !== existingVal) {
          changedFields.push({
            field: f.key,
            label: f.label,
            oldValue: f.key === 'parent_phone' ? maskPhone(existingVal) : existingVal,
            newValue: f.key === 'parent_phone' ? maskPhone(incomingVal) : incomingVal,
          });
        }
      }

      if (record.name && existing.name && record.name.toLowerCase() !== existing.name.toLowerCase()) {
        conflicts.push({
          rowNumber,
          rollNo: record.roll_no,
          sourceFile: meta.sourceFile || '',
          type: 'name_mismatch',
          message: `Uploaded name "${record.name}" differs from saved "${existing.name}"`,
        });
      }

      if (changedFields.length > 0) {
        overwrites.push({
          rowNumber,
          rollNo: record.roll_no,
          studentName: record.name || existing.name,
          changedFields,
        });
      }
    }

    readyRows.push({
      rowNumber,
      action: existing ? 'update' : 'create',
      phoneValid: phoneCheck.valid,
      phoneWarning,
      fromImage: Boolean(meta.fromImage),
      sourceFile: meta.sourceFile || '',
      uncertainFields: Array.isArray(meta.uncertainFields) ? meta.uncertainFields : [],
      record,
    });
  });

  const missingStudents = existingStudents
    .filter((s) => isRollOwnedByRanges(s.roll_no, proctorRanges).owned && !presentOwnedRolls.has(s.roll_no))
    .map((s) => ({
      rollNo: s.roll_no,
      name: s.name,
    }));

  return {
    missingRollColumn: false,
    readyRows,
    overwrites,
    duplicates,
    conflicts,
    invalidRolls,
    outOfRangeRows,
    invalidPhones,
    missingStudents,
    imageExtractedRows,
    counts: {
      totalRows: rows.length,
      readyToSave: readyRows.length,
      newRecords: readyRows.filter((r) => r.action === 'create').length,
      overwrites: overwrites.length,
      duplicates: duplicates.length,
      conflicts: conflicts.length,
      invalidRolls: invalidRolls.length,
      outOfRange: outOfRangeRows.length,
      invalidPhones: invalidPhones.length,
      missingStudents: missingStudents.length,
      imageExtracted: imageExtractedRows.length,
    },
  };
}
