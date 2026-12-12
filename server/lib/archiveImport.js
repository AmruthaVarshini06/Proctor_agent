import path from 'node:path';
import JSZip from 'jszip';

const MAX_ZIP_FILES = 25;
const MAX_ENTRY_BYTES = 5 * 1024 * 1024;
const MAX_TOTAL_BYTES = 20 * 1024 * 1024;

export const SUPPORTED_PHASE_G_EXTENSIONS = new Set([
  '.csv',
  '.xlsx',
  '.docx',
  '.pdf',
  '.png',
  '.jpg',
  '.jpeg',
  '.webp',
]);

export function getMimeTypeForExt(ext) {
  switch (ext) {
    case '.pdf':
      return 'application/pdf';
    case '.png':
      return 'image/png';
    case '.jpg':
    case '.jpeg':
      return 'image/jpeg';
    case '.webp':
      return 'image/webp';
    default:
      return 'application/octet-stream';
  }
}

export function isWholePageGeminiExt(ext) {
  return ext === '.pdf' || ext === '.png' || ext === '.jpg' || ext === '.jpeg' || ext === '.webp';
}

function isSafeArchivePath(entryName) {
  const normalized = String(entryName || '').replace(/\\/g, '/');
  if (!normalized || normalized.startsWith('/') || /^[a-zA-Z]:/.test(normalized)) {
    return false;
  }
  const parts = normalized.split('/');
  if (parts.some((p) => p === '..' || p === '.')) {
    return false;
  }
  if (parts[0] === '__MACOSX') {
    return false;
  }
  const baseName = parts[parts.length - 1] || '';
  if (!baseName || baseName.startsWith('.')) {
    return false;
  }
  return true;
}

export async function unpackZipEntries(buffer) {
  let zip;
  try {
    zip = await JSZip.loadAsync(buffer);
  } catch {
    throw new Error('Could not read ZIP archive. Ensure it is a valid .zip file.');
  }

  const supportedFiles = [];
  const skippedFiles = [];
  let totalUncompressedBytes = 0;

  const entries = Object.values(zip.files);
  for (const entry of entries) {
    if (entry.dir) continue;

    if (!isSafeArchivePath(entry.name)) {
      skippedFiles.push({
        name: String(entry.name || 'unknown').slice(0, 120),
        reason: 'Ignored system or unsafe archive path.',
      });
      continue;
    }

    const ext = path.extname(entry.name).toLowerCase();
    if (!SUPPORTED_PHASE_G_EXTENSIONS.has(ext)) {
      skippedFiles.push({
        name: entry.name,
        reason: `Unsupported file type (${ext || 'none'}).`,
      });
      continue;
    }

    if (supportedFiles.length >= MAX_ZIP_FILES) {
      throw new Error(`ZIP archive exceeds maximum of ${MAX_ZIP_FILES} supported files.`);
    }

    const fileBuffer = await entry.async('nodebuffer');
    if (fileBuffer.length > MAX_ENTRY_BYTES) {
      throw new Error(`Archive entry "${entry.name}" exceeds the 5 MB uncompressed limit.`);
    }

    totalUncompressedBytes += fileBuffer.length;
    if (totalUncompressedBytes > MAX_TOTAL_BYTES) {
      throw new Error('ZIP archive exceeds 20 MB total extracted size limit.');
    }

    supportedFiles.push({
      originalname: entry.name,
      ext,
      buffer: fileBuffer,
    });
  }

  if (supportedFiles.length === 0) {
    throw new Error('No supported CSV, XLSX, DOCX, PDF, or image files found inside the ZIP archive.');
  }

  return { supportedFiles, skippedFiles };
}
