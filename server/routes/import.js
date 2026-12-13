import express from 'express';
import multer from 'multer';
import path from 'node:path';
import {
  STUDENT_FIELDS,
  buildImportPreview,
  parseUploadedTable,
  resolveColumnMappings,
} from '../lib/tableImport.js';
import { parseDocxTable } from '../lib/docxImport.js';
import {
  SUPPORTED_PHASE_G_EXTENSIONS,
  getMimeTypeForExt,
  isWholePageGeminiExt,
  unpackZipEntries,
} from '../lib/archiveImport.js';
import {
  extractStudentsFromDocumentWithGemini,
  parseImportAttributesWithGemini,
} from '../lib/gemini.js';
import { isRollOwnedByRanges } from '../lib/rollNumbers.js';
import { validateParentPhone } from '../lib/phone.js';

const MAX_UPLOAD_BYTES = 10 * 1024 * 1024; // 10 MB per file

const ALLOWED_UPLOAD_EXTS = new Set([
  ...SUPPORTED_PHASE_G_EXTENSIONS,
  '.zip',
]);

const upload = multer({
  storage: multer.memoryStorage(),
  limits: {
    fileSize: MAX_UPLOAD_BYTES,
    files: 25,
  },
  fileFilter: (_req, file, cb) => {
    const ext = path.extname(String(file.originalname || '')).toLowerCase();
    if (ALLOWED_UPLOAD_EXTS.has(ext)) {
      cb(null, true);
    } else {
      cb(
        new Error(
          'Unsupported file format. Accepted: .csv, .xlsx, .docx, .pdf, .png, .jpg, .jpeg, .webp, .zip.'
        )
      );
    }
  },
});

function sanitizeDisplayPath(rawPath, fallback) {
  const cleaned = String(rawPath || fallback || 'upload')
    .replace(/\\/g, '/')
    .split('/')
    .filter((seg) => seg && seg !== '.' && seg !== '..')
    .join('/');
  return cleaned.slice(0, 160) || 'upload';
}

function buildCanonicalMappingAndHeaders() {
  const headers = STUDENT_FIELDS.map((f) => f.label);
  const mapping = {};
  STUDENT_FIELDS.forEach((f, idx) => {
    mapping[idx] = f.key;
  });
  return { headers, mapping };
}

function mapTableRowToCanonical(rawRow, colMapping) {
  const record = {};
  for (const field of STUDENT_FIELDS) {
    record[field.key] = '';
  }
  for (const [colIdxStr, fieldKey] of Object.entries(colMapping || {})) {
    if (fieldKey in record) {
      record[fieldKey] = String(rawRow[Number(colIdxStr)] || '').trim();
    }
  }
  return STUDENT_FIELDS.map((f) => record[f.key]);
}

function parseAllowedFieldsSet(rawSelectedFields) {
  if (!rawSelectedFields) return null;
  let parsed = rawSelectedFields;
  if (typeof rawSelectedFields === 'string') {
    try {
      parsed = JSON.parse(rawSelectedFields);
    } catch {
      return null;
    }
  }
  if (!Array.isArray(parsed) || parsed.length === 0) return null;

  const validKeys = new Set(STUDENT_FIELDS.map((f) => f.key));
  const allowed = new Set(['roll_no']);
  for (const item of parsed) {
    const key = String(item || '').trim();
    if (validKeys.has(key)) {
      allowed.add(key);
    }
  }
  return allowed;
}

function filterMappingByAllowedFields(mapping, allowedSet) {
  if (!allowedSet) return mapping;
  const filtered = {};
  for (const [colIdx, fieldKey] of Object.entries(mapping || {})) {
    if (allowedSet.has(fieldKey)) {
      filtered[colIdx] = fieldKey;
    }
  }
  return filtered;
}

export function createImportRouter({ db, config, requireAuth, geminiLimiter, geminiOptions = {} }) {
  const router = express.Router();
  router.use(requireAuth);

  const selectRanges = db.prepare(
    'SELECT id, prefix, start_serial, end_serial FROM roll_ranges WHERE proctor_id = ?'
  );
  const selectStudents = db.prepare(
    `SELECT id, roll_no, name, parent_name, parent_phone, consent_confirmed_at, opted_out,
            mid1_marks, mid2_marks, semester_results, attendance, fee_due, course_reg_status
     FROM students WHERE proctor_id = ?`
  );
  const insertAudit = db.prepare(
    'INSERT INTO audit_logs (proctor_id, action, details_json) VALUES (?, ?, ?)'
  );

  const uploadMiddleware = upload.fields([
    { name: 'file', maxCount: 1 },
    { name: 'files', maxCount: 25 },
  ]);

  router.post(
    '/preview',
    geminiLimiter,
    (req, res, next) => {
      uploadMiddleware(req, res, (err) => {
        if (err) {
          return res.status(400).json({ error: err.message || 'Invalid file upload.' });
        }
        return next();
      });
    },
    async (req, res) => {
      try {
        const singleFiles = Array.isArray(req.files?.file) ? req.files.file : [];
        const multiFiles = Array.isArray(req.files?.files) ? req.files.files : [];
        const rawUploaded = [...singleFiles, ...multiFiles];

        if (rawUploaded.length === 0) {
          return res.status(400).json({
            error: 'Please select a CSV, XLSX, DOCX, PDF, image, ZIP archive, or folder to upload.',
          });
        }

        const proctorRanges = selectRanges.all(req.proctor.id);
        if (proctorRanges.length === 0) {
          return res.status(400).json({
            error: 'Configure at least one roll range before importing student records.',
          });
        }

        let relativePaths = [];
        if (req.body?.relativePaths) {
          try {
            const parsed = JSON.parse(req.body.relativePaths);
            if (Array.isArray(parsed)) relativePaths = parsed;
          } catch {
            relativePaths = [];
          }
        }

        const expandedFiles = [];
        const skippedFiles = [];

        for (let i = 0; i < rawUploaded.length; i += 1) {
          const uploaded = rawUploaded[i];
          const displayName = sanitizeDisplayPath(
            i >= singleFiles.length ? relativePaths[i - singleFiles.length] : uploaded.originalname,
            uploaded.originalname
          );
          const ext = path.extname(displayName).toLowerCase();

          if (ext === '.zip') {
            const unpacked = await unpackZipEntries(uploaded.buffer);
            for (const entry of unpacked.supportedFiles) {
              expandedFiles.push({
                originalname: `${displayName} -> ${entry.originalname}`,
                ext: entry.ext,
                buffer: entry.buffer,
              });
            }
            for (const sk of unpacked.skippedFiles) {
              skippedFiles.push({
                name: `${displayName} -> ${sk.name}`,
                reason: sk.reason,
              });
            }
          } else {
            expandedFiles.push({
              originalname: displayName,
              ext,
              buffer: uploaded.buffer,
            });
          }
        }

        if (expandedFiles.length === 0) {
          return res.status(400).json({ error: 'No readable student files found in upload.' });
        }

        const acknowledgedWholePage =
          req.body?.acknowledgedWholePageUpload === 'true' ||
          req.body?.acknowledgedWholePageUpload === true;

        const hasWholePageFiles = expandedFiles.some((f) => isWholePageGeminiExt(f.ext));
        if (hasWholePageFiles && !acknowledgedWholePage) {
          return res.status(400).json({
            error:
              'Whole-page Gemini privacy warning must be acknowledged before uploading PDF or image files.',
          });
        }

        let manualMapping = null;
        if (req.body?.manualMapping) {
          try {
            manualMapping = JSON.parse(req.body.manualMapping);
          } catch {
            return res.status(400).json({ error: 'Invalid manualMapping JSON.' });
          }
        }

        const allowedFieldsSet = parseAllowedFieldsSet(req.body?.selectedFields);
        const existingStudents = selectStudents.all(req.proctor.id);

        // Single-file CSV / XLSX / DOCX preserves exact editable column mapping UI.
        if (expandedFiles.length === 1 && !isWholePageGeminiExt(expandedFiles[0].ext)) {
          const fileItem = expandedFiles[0];
          const { headers, rows } =
            fileItem.ext === '.docx'
              ? await parseDocxTable(fileItem.buffer)
              : await parseUploadedTable(fileItem.buffer, fileItem.originalname);

          const mappingResult = await resolveColumnMappings({
            headers,
            rows,
            proctorRanges,
            manualMapping,
            geminiOptions: {
              model: config.geminiModel,
              ...geminiOptions,
            },
          });

          const activeMapping = manualMapping
            ? mappingResult.mapping
            : filterMappingByAllowedFields(mappingResult.mapping, allowedFieldsSet);

          const rowMeta = rows.map(() => ({
            sourceFile: fileItem.originalname,
            fromImage: false,
            uncertainFields: [],
          }));

          const preview = buildImportPreview({
            rows,
            mapping: activeMapping,
            proctorRanges,
            existingStudents,
            rowMeta,
          });

          insertAudit.run(
            req.proctor.id,
            'IMPORT_PREVIEW_GENERATED',
            JSON.stringify({
              filename: fileItem.originalname.slice(0, 80),
              fileCount: 1,
              totalRows: preview.counts.totalRows,
              readyToSave: preview.counts.readyToSave,
              outOfRangeExcluded: preview.counts.outOfRange,
              geminiStatus: mappingResult.geminiStatus,
              selectedFields: allowedFieldsSet ? [...allowedFieldsSet] : null,
            })
          );

          return res.json({
            filename: fileItem.originalname,
            processedFiles: [
              {
                name: fileItem.originalname,
                type: fileItem.ext.slice(1).toUpperCase(),
                extractedCount: rows.length,
                discardedNonOwnedCount: 0,
              },
            ],
            skippedFiles,
            fileWarnings: [],
            discardedNonOwnedCount: 0,
            availableFields: STUDENT_FIELDS,
            selectedFields: allowedFieldsSet ? [...allowedFieldsSet] : null,
            headers,
            mapping: activeMapping,
            unfamiliarHeaders: mappingResult.unfamiliarHeaders,
            geminiUsed: mappingResult.geminiUsed,
            geminiStatus: mappingResult.geminiStatus,
            geminiError: mappingResult.geminiError,
            ...preview,
          });
        }

        // Unified multi-file / PDF / image pipeline
        const { headers: canonicalHeaders, mapping: canonicalMapping } =
          buildCanonicalMappingAndHeaders();
        const mergedRows = [];
        const mergedMeta = [];
        const processedFiles = [];
        const fileWarnings = [];
        let discardedNonOwnedCount = 0;
        let geminiUsed = false;
        let geminiStatus = 'not_needed';
        let geminiError = null;
        let unfamiliarHeaders = [];

        for (const fileItem of expandedFiles) {
          if (isWholePageGeminiExt(fileItem.ext)) {
            const mimeType = getMimeTypeForExt(fileItem.ext);
            const aiRes = await extractStudentsFromDocumentWithGemini({
              buffer: fileItem.buffer,
              mimeType,
              filename: fileItem.originalname,
              allowedFields: allowedFieldsSet ? [...allowedFieldsSet] : null,
              model: config.geminiModel,
              ...geminiOptions,
            });

            if (!aiRes.ok) {
              geminiStatus = aiRes.status;
              geminiError = aiRes.error;
              fileWarnings.push({
                file: fileItem.originalname,
                error: aiRes.error || 'Gemini extraction failed.',
              });
              continue;
            }

            geminiUsed = true;
            geminiStatus = 'extracted';

            let ownedCount = 0;
            let fileDiscarded = 0;

            for (const extracted of aiRes.rows) {
              const ownership = isRollOwnedByRanges(extracted.roll_no, proctorRanges);
              // Immediately discard non-owned valid rolls in server memory; never return or store them.
              if (ownership.valid && !ownership.owned) {
                discardedNonOwnedCount += 1;
                fileDiscarded += 1;
                continue;
              }

              mergedRows.push(
                STUDENT_FIELDS.map((f) =>
                  !allowedFieldsSet || allowedFieldsSet.has(f.key)
                    ? String(extracted[f.key] || '').trim()
                    : ''
                )
              );
              mergedMeta.push({
                sourceFile: fileItem.originalname,
                fromImage: true,
                uncertainFields: (extracted.uncertain_fields || []).filter(
                  (uf) => !allowedFieldsSet || allowedFieldsSet.has(uf)
                ),
              });
              if (ownership.valid && ownership.owned) {
                ownedCount += 1;
              }
            }

            processedFiles.push({
              name: fileItem.originalname,
              type: fileItem.ext.slice(1).toUpperCase(),
              extractedCount: ownedCount,
              discardedNonOwnedCount: fileDiscarded,
            });
          } else {
            try {
              const { headers, rows } =
                fileItem.ext === '.docx'
                  ? await parseDocxTable(fileItem.buffer)
                  : await parseUploadedTable(fileItem.buffer, fileItem.originalname);

              const mappingResult = await resolveColumnMappings({
                headers,
                rows,
                proctorRanges,
                geminiOptions: {
                  model: config.geminiModel,
                  ...geminiOptions,
                },
              });

              if (mappingResult.geminiUsed) geminiUsed = true;
              if (mappingResult.unfamiliarHeaders?.length > 0) {
                unfamiliarHeaders = [
                  ...new Set([...unfamiliarHeaders, ...mappingResult.unfamiliarHeaders]),
                ];
              }

              const activeFileMapping = filterMappingByAllowedFields(
                mappingResult.mapping,
                allowedFieldsSet
              );

              for (const rawRow of rows) {
                mergedRows.push(mapTableRowToCanonical(rawRow, activeFileMapping));
                mergedMeta.push({
                  sourceFile: fileItem.originalname,
                  fromImage: false,
                  uncertainFields: [],
                });
              }

              processedFiles.push({
                name: fileItem.originalname,
                type: fileItem.ext.slice(1).toUpperCase(),
                extractedCount: rows.length,
                discardedNonOwnedCount: 0,
              });
            } catch (err) {
              fileWarnings.push({
                file: fileItem.originalname,
                error: err.message || 'Could not parse file.',
              });
            }
          }
        }

        if (processedFiles.length === 0 && fileWarnings.length > 0) {
          return res.status(400).json({
            error: fileWarnings[0].error || 'Failed to extract data from uploaded files.',
            fileWarnings,
          });
        }

        const preview = buildImportPreview({
          rows: mergedRows,
          mapping: canonicalMapping,
          proctorRanges,
          existingStudents,
          rowMeta: mergedMeta,
        });

        const summaryName =
          rawUploaded.length === 1
            ? rawUploaded[0].originalname
            : `${rawUploaded.length} uploaded files`;

        insertAudit.run(
          req.proctor.id,
          'IMPORT_PREVIEW_GENERATED',
          JSON.stringify({
            filename: summaryName.slice(0, 80),
            fileCount: processedFiles.length,
            totalRows: preview.counts.totalRows,
            readyToSave: preview.counts.readyToSave,
            outOfRangeExcluded: preview.counts.outOfRange + discardedNonOwnedCount,
            discardedNonOwnedCount,
            imageExtractedCount: preview.counts.imageExtracted,
            geminiStatus,
          })
        );

        return res.json({
          filename: summaryName,
          processedFiles,
          skippedFiles,
          fileWarnings,
          discardedNonOwnedCount,
          availableFields: STUDENT_FIELDS,
          selectedFields: allowedFieldsSet ? [...allowedFieldsSet] : null,
          headers: canonicalHeaders,
          mapping: canonicalMapping,
          unfamiliarHeaders,
          geminiUsed,
          geminiStatus,
          geminiError,
          ...preview,
        });
      } catch (err) {
        return res.status(400).json({ error: err.message || 'Unable to parse uploaded file.' });
      }
    }
  );

  router.post('/assistant', geminiLimiter, async (req, res) => {
    const instruction = typeof req.body?.instruction === 'string' ? req.body.instruction.trim() : '';
    const headers = Array.isArray(req.body?.headers) ? req.body.headers : [];

    if (!instruction) {
      return res.status(400).json({ error: 'Tell the assistant which attributes you want to take.' });
    }

    const result = await parseImportAttributesWithGemini({
      instruction,
      headers,
      model: config.geminiModel,
      ...geminiOptions,
    });

    if (!result.ok) {
      return res.status(400).json({ error: result.error });
    }

    insertAudit.run(
      req.proctor.id,
      'IMPORT_ASSISTANT_APPLIED',
      JSON.stringify({
        selectedFields: result.selectedFields,
        usedGemini: Boolean(result.usedGemini),
      })
    );

    return res.json(result);
  });

  router.post('/confirm', (req, res) => {
    const incomingRows = Array.isArray(req.body?.rows) ? req.body.rows : [];
    const consentConfirmed = Boolean(req.body?.consentConfirmed);

    if (incomingRows.length === 0) {
      return res.status(400).json({ error: 'No confirmed rows to save.' });
    }

    const proctorRanges = selectRanges.all(req.proctor.id);
    if (proctorRanges.length === 0) {
      return res.status(400).json({ error: 'Configure at least one roll range first.' });
    }

    const hasAnyPhone = incomingRows.some(
      (item) => String(item?.parent_phone || '').trim() !== ''
    );
    if (hasAnyPhone && !consentConfirmed) {
      return res.status(400).json({
        error: 'Please confirm that parents consented to receive messages before saving parent contacts.',
      });
    }

    const cleanCell = (val, max = 120) =>
      typeof val === 'string' || typeof val === 'number'
        ? String(val).trim().slice(0, max)
        : '';

    const saveTx = db.transaction(() => {
      let created = 0;
      let updated = 0;
      let rejected = 0;

      const selectExisting = db.prepare(
        'SELECT id, name, consent_confirmed_at FROM students WHERE proctor_id = ? AND roll_no = ?'
      );

      const upsertStmt = db.prepare(`
        INSERT INTO students (
          proctor_id, roll_no, name, parent_name, parent_phone, consent_confirmed_at,
          mid1_marks, mid2_marks, semester_results, attendance, fee_due, course_reg_status, updated_at
        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, datetime('now'))
        ON CONFLICT(proctor_id, roll_no) DO UPDATE SET
          name = CASE WHEN excluded.name != '' THEN excluded.name ELSE students.name END,
          parent_name = CASE WHEN excluded.parent_name != '' THEN excluded.parent_name ELSE students.parent_name END,
          parent_phone = CASE WHEN excluded.parent_phone != '' THEN excluded.parent_phone ELSE students.parent_phone END,
          consent_confirmed_at = COALESCE(excluded.consent_confirmed_at, students.consent_confirmed_at),
          mid1_marks = CASE WHEN excluded.mid1_marks != '' THEN excluded.mid1_marks ELSE students.mid1_marks END,
          mid2_marks = CASE WHEN excluded.mid2_marks != '' THEN excluded.mid2_marks ELSE students.mid2_marks END,
          semester_results = CASE WHEN excluded.semester_results != '' THEN excluded.semester_results ELSE students.semester_results END,
          attendance = CASE WHEN excluded.attendance != '' THEN excluded.attendance ELSE students.attendance END,
          fee_due = CASE WHEN excluded.fee_due != '' THEN excluded.fee_due ELSE students.fee_due END,
          course_reg_status = CASE WHEN excluded.course_reg_status != '' THEN excluded.course_reg_status ELSE students.course_reg_status END,
          updated_at = datetime('now')
      `);

      for (const item of incomingRows) {
        const ownership = isRollOwnedByRanges(item?.roll_no, proctorRanges);
        if (!ownership.valid || !ownership.owned) {
          rejected += 1;
          continue;
        }

        const phoneCheck = validateParentPhone(item?.parent_phone);
        const safePhone = phoneCheck.valid ? phoneCheck.normalized : '';

        const existing = selectExisting.get(req.proctor.id, ownership.normalized);
        const name = cleanCell(item?.name);
        if (!existing && !name) {
          rejected += 1;
          continue;
        }

        const consentTimestamp = safePhone
          ? new Date().toISOString().replace('T', ' ').slice(0, 19)
          : existing?.consent_confirmed_at || null;

        upsertStmt.run(
          req.proctor.id,
          ownership.normalized,
          name,
          cleanCell(item?.parent_name),
          safePhone,
          consentTimestamp,
          cleanCell(item?.mid1_marks, 40),
          cleanCell(item?.mid2_marks, 40),
          cleanCell(item?.semester_results, 60),
          cleanCell(item?.attendance, 40),
          cleanCell(item?.fee_due, 40),
          cleanCell(item?.course_reg_status, 60)
        );

        if (existing) {
          updated += 1;
        } else {
          created += 1;
        }
      }

      insertAudit.run(
        req.proctor.id,
        'STUDENTS_IMPORTED',
        JSON.stringify({ created, updated, rejected })
      );

      return { created, updated, rejected };
    });

    const summary = saveTx();
    return res.json({ ok: true, ...summary });
  });

  return router;
}
