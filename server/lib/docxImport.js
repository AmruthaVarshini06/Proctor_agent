import mammoth from 'mammoth';

function decodeHtmlEntities(text) {
  return String(text || '')
    .replace(/&nbsp;/gi, ' ')
    .replace(/&amp;/gi, '&')
    .replace(/&lt;/gi, '<')
    .replace(/&gt;/gi, '>')
    .replace(/&quot;/gi, '"')
    .replace(/&#39;|&apos;/gi, "'")
    .replace(/&#(\d+);/g, (_m, dec) => String.fromCharCode(Number(dec)))
    .replace(/\s+/g, ' ')
    .trim();
}

function stripTags(html) {
  return decodeHtmlEntities(String(html || '').replace(/<[^>]+>/g, ' '));
}

function extractTablesFromHtml(html) {
  const tables = [];
  const tableMatches = String(html || '').match(/<table[\s\S]*?<\/table>/gi) || [];

  for (const tableHtml of tableMatches) {
    const rowMatches = tableHtml.match(/<tr[\s\S]*?<\/tr>/gi) || [];
    const parsedRows = [];

    for (const rowHtml of rowMatches) {
      const cellMatches = rowHtml.match(/<(?:td|th)\b[^>]*>[\s\S]*?<\/(?:td|th)>/gi) || [];
      const cells = cellMatches.map((cell) => stripTags(cell));
      if (cells.some((c) => c !== '')) {
        parsedRows.push(cells);
      }
    }

    if (parsedRows.length >= 2) {
      tables.push(parsedRows);
    }
  }

  return tables;
}

function extractDelimitedFromText(text) {
  const lines = String(text || '')
    .split(/\r?\n/)
    .map((l) => l.trim())
    .filter(Boolean);

  if (lines.length < 2) return null;

  for (const sep of ['\t', '|', ',']) {
    const splitLines = lines.map((line) => line.split(sep).map((cell) => cell.trim()));
    const colCounts = splitLines.map((cells) => cells.length);
    if (colCounts[0] >= 2 && splitLines.slice(1).some((cells) => cells.length >= 2)) {
      return splitLines;
    }
  }

  return null;
}

export async function parseDocxTable(buffer) {
  const htmlResult = await mammoth.convertToHtml({ buffer });
  const tables = extractTablesFromHtml(htmlResult.value || '');

  let selectedRows = null;
  if (tables.length > 0) {
    // Prefer the table with the most rows
    selectedRows = tables.sort((a, b) => b.length - a.length)[0];
  } else {
    const textResult = await mammoth.extractRawText({ buffer });
    selectedRows = extractDelimitedFromText(textResult.value || '');
  }

  if (!selectedRows || selectedRows.length < 2) {
    throw new Error('No readable student table found in this DOCX file.');
  }

  const colCount = Math.max(...selectedRows.map((r) => r.length));
  const headers = Array.from({ length: colCount }, (_, idx) => String(selectedRows[0][idx] || '').trim());
  const rows = selectedRows
    .slice(1)
    .map((r) => Array.from({ length: colCount }, (_, idx) => String(r[idx] || '').trim()))
    .filter((r) => r.some((cell) => cell !== ''));

  if (rows.length === 0) {
    throw new Error('The DOCX table has headers but no student rows.');
  }

  return { headers, rows };
}
