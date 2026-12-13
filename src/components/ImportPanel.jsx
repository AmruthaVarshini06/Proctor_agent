import { useState } from 'react';
import {
  AlertTriangle,
  Bot,
  CheckCircle2,
  FileSpreadsheet,
  FolderOpen,
  Hash,
  Image as ImageIcon,
  RotateCcw,
  ShieldAlert,
  Sparkles,
  Upload,
  X,
  XCircle,
} from 'lucide-react';
import { apiRequest, apiUpload } from '../api/client.js';

const IMPORT_ATTRIBUTE_OPTIONS = [
  { key: 'roll_no', label: 'Roll Number', required: true },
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

const WHOLE_PAGE_EXTENSIONS = ['.pdf', '.png', '.jpg', '.jpeg', '.webp', '.zip'];

function fileRequiresWholePageWarning(file) {
  const lower = String(file?.name || '').toLowerCase();
  return WHOLE_PAGE_EXTENSIONS.some((ext) => lower.endsWith(ext));
}

export default function ImportPanel({ ranges, onImportConfirmed, onGoToRanges }) {
  const [selectedFiles, setSelectedFiles] = useState([]);
  const [dragActive, setDragActive] = useState(false);
  const [acknowledgedWholePage, setAcknowledgedWholePage] = useState(false);

  const [preview, setPreview] = useState(null);
  const [editableRows, setEditableRows] = useState([]);
  const [editableMeta, setEditableMeta] = useState([]);
  const [selectedIndices, setSelectedIndices] = useState(new Set());
  const [columnMapping, setColumnMapping] = useState({});
  const [consentConfirmed, setConsentConfirmed] = useState(false);

  const [loadingPreview, setLoadingPreview] = useState(false);
  const [savingImport, setSavingImport] = useState(false);
  const [error, setError] = useState('');
  const [successNotice, setSuccessNotice] = useState('');

  // Import AI Assistant state
  const [assistantPrompt, setAssistantPrompt] = useState('');
  const [assistantLoading, setAssistantLoading] = useState(false);
  const [selectedFields, setSelectedFields] = useState(null); // null = all attributes
  const [assistantReply, setAssistantReply] = useState('');

  const requiresWholePageAck = selectedFiles.some(fileRequiresWholePageWarning);

  function handleFilesSelected(fileList) {
    const arr = Array.from(fileList || []);
    setSelectedFiles(arr);
    setAcknowledgedWholePage(false);
    setError('');
    setSuccessNotice('');
  }

  function handleDrop(event) {
    event.preventDefault();
    setDragActive(false);
    if (event.dataTransfer?.files?.length) {
      handleFilesSelected(event.dataTransfer.files);
    }
  }

  async function runPreview(customMapping = null, fieldsOverride = selectedFields) {
    if (selectedFiles.length === 0) {
      setError('Choose a CSV, XLSX, DOCX, PDF, image, ZIP file, or folder first.');
      return;
    }

    if (requiresWholePageAck && !acknowledgedWholePage) {
      setError('Confirm the privacy notice before uploading PDF, image, or ZIP files.');
      return;
    }

    setError('');
    setSuccessNotice('');
    setLoadingPreview(true);

    try {
      const formData = new FormData();
      if (selectedFiles.length === 1) {
        formData.append('file', selectedFiles[0]);
      } else {
        const relativePaths = selectedFiles.map((f) => f.webkitRelativePath || f.name);
        for (const file of selectedFiles) {
          formData.append('files', file);
        }
        formData.append('relativePaths', JSON.stringify(relativePaths));
      }

      if (requiresWholePageAck) {
        formData.append(
          'acknowledgedWholePageUpload',
          acknowledgedWholePage ? 'true' : 'false'
        );
      }

      if (customMapping) {
        formData.append('manualMapping', JSON.stringify(customMapping));
      }

      if (Array.isArray(fieldsOverride) && fieldsOverride.length > 0) {
        formData.append('selectedFields', JSON.stringify(fieldsOverride));
      }

      const data = await apiUpload('/api/import/preview', formData);
      setPreview(data);
      setColumnMapping(data.mapping || {});
      const readyList = data.readyRows || [];
      setEditableRows(readyList.map((item) => ({ ...item.record })));
      setEditableMeta(
        readyList.map((item) => ({
          fromImage: Boolean(item.fromImage),
          sourceFile: item.sourceFile || '',
          uncertainFields: item.uncertainFields || [],
        }))
      );
      setSelectedIndices(new Set(readyList.map((_, idx) => idx)));
      setConsentConfirmed(false);
    } catch (err) {
      setError(err.message);
    } finally {
      setLoadingPreview(false);
    }
  }

  function handleMappingSelect(colIdx, newField) {
    const next = { ...columnMapping };
    if (!newField) {
      delete next[colIdx];
    } else {
      for (const [k, v] of Object.entries(next)) {
        if (v === newField && Number(k) !== colIdx) {
          delete next[k];
        }
      }
      next[colIdx] = newField;
    }
    setColumnMapping(next);
  }

  function toggleRowSelection(idx) {
    const next = new Set(selectedIndices);
    if (next.has(idx)) {
      next.delete(idx);
    } else {
      next.add(idx);
    }
    setSelectedIndices(next);
  }

  function updateRowCell(idx, field, value) {
    setEditableRows((prev) =>
      prev.map((row, i) => (i === idx ? { ...row, [field]: value } : row))
    );
  }

  async function handleConfirmSave() {
    setError('');
    setSuccessNotice('');
    const rowsToSave = editableRows.filter((_, idx) => selectedIndices.has(idx));
    if (rowsToSave.length === 0) {
      setError('Select at least one row to save.');
      return;
    }

    const hasPhones = rowsToSave.some((r) => String(r.parent_phone || '').trim() !== '');
    if (hasPhones && !consentConfirmed) {
      setError('Confirm parent consent before saving parent phone numbers.');
      return;
    }

    setSavingImport(true);
    try {
      const res = await apiRequest('/api/import/confirm', {
        method: 'POST',
        body: JSON.stringify({
          rows: rowsToSave,
          consentConfirmed,
        }),
      });
      setSuccessNotice(
        `Saved ${res.created} new student(s) and updated ${res.updated} existing student(s)` +
          (res.rejected ? ` (${res.rejected} skipped).` : '.')
      );
      setPreview(null);
      setEditableRows([]);
      setEditableMeta([]);
      setSelectedIndices(new Set());
      setSelectedFiles([]);
      setAcknowledgedWholePage(false);
      await onImportConfirmed();
    } catch (err) {
      setError(err.message);
    } finally {
      setSavingImport(false);
    }
  }

  async function handleAssistantSubmit(event) {
    event.preventDefault();
    const instruction = assistantPrompt.trim();
    if (!instruction) {
      setError('Tell the assistant which attributes to take (e.g., "Only take student name, attendance, and mid-2 marks").');
      return;
    }

    setError('');
    setAssistantLoading(true);
    try {
      const res = await apiRequest('/api/import/assistant', {
        method: 'POST',
        body: JSON.stringify({
          instruction,
          headers: preview?.headers || [],
        }),
      });

      const nextFields = Array.isArray(res.selectedFields) ? res.selectedFields : ['roll_no'];
      setSelectedFields(nextFields);

      const labelMap = new Map(IMPORT_ATTRIBUTE_OPTIONS.map((o) => [o.key, o.label]));
      const chosenLabels = nextFields.map((k) => labelMap.get(k) || k).join(', ');
      setAssistantReply(
        `${res.summary ? `${res.summary} ` : ''}Extracting only: ${chosenLabels}.`
      );

      if (selectedFiles.length > 0 && (!requiresWholePageAck || acknowledgedWholePage)) {
        await runPreview(null, nextFields);
      }
    } catch (err) {
      setError(err.message);
    } finally {
      setAssistantLoading(false);
    }
  }

  function toggleAttributeChip(fieldKey) {
    if (fieldKey === 'roll_no') return;
    const current = new Set(
      selectedFields && selectedFields.length > 0
        ? selectedFields
        : IMPORT_ATTRIBUTE_OPTIONS.map((o) => o.key)
    );
    if (current.has(fieldKey)) {
      current.delete(fieldKey);
    } else {
      current.add(fieldKey);
    }
    current.add('roll_no');
    const next = [...current];
    setSelectedFields(next.length === IMPORT_ATTRIBUTE_OPTIONS.length ? null : next);
  }

  function resetAttributeFilter() {
    setSelectedFields(null);
    setAssistantPrompt('');
    setAssistantReply('');
    if (selectedFiles.length > 0 && preview && (!requiresWholePageAck || acknowledgedWholePage)) {
      runPreview(null, null);
    }
  }

  if (ranges.length === 0) {
    return (
      <section className="bg-white border border-slate-200 rounded-xl p-10 text-center space-y-3">
        <h2 className="text-base font-semibold text-slate-900">Configure Roll Ranges First</h2>
        <p className="text-sm text-slate-600 max-w-lg mx-auto">
          Add at least one allotted roll range before importing student files so non-owned rows are filtered out automatically.
        </p>
        {onGoToRanges && (
          <div className="pt-1">
            <button
              type="button"
              onClick={onGoToRanges}
              className="px-4 py-2 text-xs font-semibold text-white bg-blue-800 hover:bg-blue-900 rounded-lg inline-flex items-center gap-1.5 cursor-pointer"
            >
              <Hash className="w-3.5 h-3.5" aria-hidden="true" />
              <span>Go to Roll Ranges</span>
            </button>
          </div>
        )}
      </section>
    );
  }

  const singleTabularMode =
    preview &&
    (preview.processedFiles?.length || 1) === 1 &&
    (preview.imageExtractedRows?.length || 0) === 0;

  return (
    <div className="space-y-6">
      <section className="bg-white border border-slate-200 rounded-xl p-5 sm:p-6 space-y-5">
        <div className="flex flex-col sm:flex-row sm:items-center justify-between gap-2">
          <div>
            <h2 className="text-base font-semibold text-slate-900">Import Student Records</h2>
            <p className="text-sm text-slate-600 mt-0.5">
              Upload CSV, XLSX, DOCX, PDF, images, ZIP archives, or folders. Nothing is saved until you confirm the review screen.
            </p>
          </div>
          {selectedFiles.length > 0 && (
            <button
              type="button"
              onClick={() => handleFilesSelected([])}
              className="px-2.5 py-1 text-xs font-medium text-slate-600 hover:text-slate-900 border border-slate-200 hover:bg-slate-100 rounded-md inline-flex items-center gap-1 self-start sm:self-auto cursor-pointer"
            >
              <X className="w-3.5 h-3.5" aria-hidden="true" />
              <span>Clear Selection</span>
            </button>
          )}
        </div>

        <div
          onDragOver={(e) => {
            e.preventDefault();
            setDragActive(true);
          }}
          onDragLeave={() => setDragActive(false)}
          onDrop={handleDrop}
          className={`border border-dashed rounded-xl p-5 transition-colors flex flex-col lg:flex-row lg:items-center justify-between gap-4 ${
            dragActive
              ? 'border-blue-600 bg-blue-50/60'
              : 'border-slate-300 bg-slate-50/70'
          }`}
        >
          <label className="flex items-center gap-3.5 cursor-pointer min-w-0 flex-1">
            <div className="w-10 h-10 rounded-lg bg-white border border-slate-200 flex items-center justify-center shrink-0">
              <FileSpreadsheet className="w-5 h-5 text-blue-800" aria-hidden="true" />
            </div>
            <div className="min-w-0">
              <div className="text-sm font-medium text-slate-900 truncate">
                {selectedFiles.length === 0
                  ? 'Drop student files here or click to browse'
                  : selectedFiles.length === 1
                  ? selectedFiles[0].name
                  : `${selectedFiles.length} files selected`}
              </div>
              <div className="text-xs text-slate-500 mt-0.5">
                Supports .csv, .xlsx, .docx, .pdf, .png, .jpg, .webp, and .zip (up to 10 MB each)
              </div>
            </div>
            <input
              type="file"
              multiple
              accept=".csv,.xlsx,.docx,.pdf,.png,.jpg,.jpeg,.webp,.zip"
              onChange={(e) => handleFilesSelected(e.target.files)}
              className="sr-only"
            />
          </label>

          <div className="flex flex-wrap items-center gap-2.5 shrink-0">
            <label className="px-3.5 py-2 text-xs font-medium text-slate-700 bg-white hover:bg-slate-100 border border-slate-300 rounded-lg inline-flex items-center justify-center gap-1.5 whitespace-nowrap cursor-pointer">
              <FolderOpen className="w-4 h-4 text-blue-800 shrink-0" aria-hidden="true" />
              <span>Choose Folder</span>
              <input
                type="file"
                multiple
                webkitdirectory=""
                directory=""
                onChange={(e) => handleFilesSelected(e.target.files)}
                className="sr-only"
              />
            </label>

            <button
              type="button"
              disabled={
                loadingPreview ||
                selectedFiles.length === 0 ||
                (requiresWholePageAck && !acknowledgedWholePage)
              }
              onClick={() => runPreview(null)}
              className="px-4 py-2 text-xs font-semibold text-white bg-blue-800 hover:bg-blue-900 disabled:opacity-50 rounded-lg transition-colors inline-flex items-center justify-center gap-1.5 whitespace-nowrap cursor-pointer"
            >
              <Upload className="w-3.5 h-3.5 shrink-0" aria-hidden="true" />
              <span>{loadingPreview ? 'Analyzing...' : 'Preview Import'}</span>
            </button>
          </div>
        </div>

        {selectedFiles.length > 1 && (
          <div className="text-xs text-slate-600 font-mono bg-slate-50 border border-slate-200 rounded-lg px-3.5 py-2.5">
            Files queued:{' '}
            {selectedFiles
              .slice(0, 5)
              .map((f) => f.webkitRelativePath || f.name)
              .join(', ')}
            {selectedFiles.length > 5 ? ` (+${selectedFiles.length - 5} more)` : ''}
          </div>
        )}

        {/* Import AI Assistant: filter which attributes to extract from files/PDFs/folders */}
        <div className="border border-blue-200 bg-blue-50/40 rounded-xl p-4 space-y-3">
          <div className="flex flex-col sm:flex-row sm:items-center justify-between gap-2">
            <div className="flex items-center gap-2">
              <div className="w-7 h-7 rounded-lg bg-blue-800 text-white flex items-center justify-center shrink-0">
                <Bot className="w-4 h-4" aria-hidden="true" />
              </div>
              <div>
                <h3 className="text-xs font-semibold text-slate-900">
                  Import AI Assistant — Attribute Filter
                </h3>
                <p className="text-xs text-slate-600">
                  Tell the assistant which attributes to take from your uploaded files, PDFs, or folders. Unselected fields are ignored so existing student data stays untouched.
                </p>
              </div>
            </div>

            {selectedFields && (
              <button
                type="button"
                onClick={resetAttributeFilter}
                className="px-2.5 py-1 text-xs font-medium text-slate-700 bg-white hover:bg-slate-100 border border-slate-300 rounded-md inline-flex items-center gap-1 self-start sm:self-auto whitespace-nowrap cursor-pointer"
              >
                <RotateCcw className="w-3 h-3" aria-hidden="true" />
                <span>All Attributes</span>
              </button>
            )}
          </div>

          <form onSubmit={handleAssistantSubmit} className="flex flex-col sm:flex-row gap-2">
            <input
              type="text"
              aria-label="Tell import assistant which attributes to extract"
              value={assistantPrompt}
              onChange={(e) => setAssistantPrompt(e.target.value)}
              placeholder='e.g., "Take only student name, attendance, and mid-2 marks"'
              className="flex-1 px-3 py-2 text-xs bg-white border border-slate-300 rounded-lg focus:outline-none focus:ring-2 focus:ring-blue-600"
            />
            <button
              type="submit"
              disabled={assistantLoading || loadingPreview}
              className="px-4 py-2 text-xs font-semibold text-white bg-blue-800 hover:bg-blue-900 disabled:opacity-50 rounded-lg inline-flex items-center justify-center gap-1.5 whitespace-nowrap shrink-0 cursor-pointer"
            >
              <Sparkles className="w-3.5 h-3.5 shrink-0" aria-hidden="true" />
              <span>
                {assistantLoading
                  ? 'Applying...'
                  : selectedFiles.length > 0
                  ? 'Apply & Preview'
                  : 'Apply Attributes'}
              </span>
            </button>
          </form>

          <div className="flex flex-wrap items-center gap-1.5">
            {IMPORT_ATTRIBUTE_OPTIONS.map((attr) => {
              const isSelected = !selectedFields || selectedFields.includes(attr.key);
              return (
                <button
                  key={attr.key}
                  type="button"
                  disabled={attr.required}
                  onClick={() => toggleAttributeChip(attr.key)}
                  title={
                    attr.required
                      ? 'Roll Number is always required to match your students'
                      : `Click to ${isSelected ? 'exclude' : 'include'} ${attr.label}`
                  }
                  className={`px-2.5 py-1 rounded-full text-[11px] font-medium border transition-colors ${
                    attr.required
                      ? 'bg-slate-800 text-white border-slate-800 cursor-default'
                      : isSelected
                      ? 'bg-blue-100 text-blue-900 border-blue-300 hover:bg-blue-200 cursor-pointer'
                      : 'bg-white text-slate-400 border-slate-200 hover:text-slate-600 cursor-pointer'
                  }`}
                >
                  {attr.label}
                  {attr.required ? ' (required)' : ''}
                </button>
              );
            })}
          </div>

          {assistantReply && (
            <div role="status" className="text-xs text-blue-950 bg-white border border-blue-200 rounded-lg px-3 py-2">
              {assistantReply}
            </div>
          )}
        </div>

        {requiresWholePageAck && (
          <div className="p-4 border border-amber-300 bg-amber-50/80 rounded-lg space-y-2.5">
            <div className="flex items-start gap-2 text-xs font-semibold text-amber-950">
              <ShieldAlert className="w-4 h-4 mt-0.5 shrink-0 text-amber-800" aria-hidden="true" />
              <span>Privacy Confirmation Required for PDF, Image, or ZIP Uploads</span>
            </div>
            <p className="text-xs text-amber-900 leading-relaxed">
              Full PDF pages and images are processed externally to extract student records before filtering. Any rows outside your allotted roll ranges are discarded immediately and never stored.
            </p>
            <label className="flex items-start gap-2.5 text-xs font-medium text-amber-950 cursor-pointer">
              <input
                type="checkbox"
                checked={acknowledgedWholePage}
                onChange={(e) => setAcknowledgedWholePage(e.target.checked)}
                className="mt-0.5"
              />
              <span>
                I understand full PDF pages and images will be processed for extraction and confirm I am authorized to upload these files.
              </span>
            </label>
          </div>
        )}

        {error && (
          <div role="alert" className="p-3 text-sm text-red-800 bg-red-50 border border-red-200 rounded-lg">
            {error}
          </div>
        )}
        {successNotice && (
          <div role="status" className="p-3 text-sm text-emerald-800 bg-emerald-50 border border-emerald-200 rounded-lg flex items-center gap-2">
            <CheckCircle2 className="w-4 h-4 shrink-0" aria-hidden="true" />
            <span>{successNotice}</span>
          </div>
        )}
      </section>

      {preview && (
        <section className="bg-white border border-slate-200 rounded-xl overflow-hidden">
          <div className="p-5 sm:p-6 border-b border-slate-200 flex flex-col sm:flex-row sm:items-center justify-between gap-3">
            <div>
              <h3 className="text-base font-semibold text-slate-900">
                Import Review · {preview.filename}
              </h3>
              <p className="text-xs text-slate-600 mt-0.5">
                Inspect parsed student values, flagged conflicts, and parent consent before saving.
              </p>
            </div>
            <button
              type="button"
              onClick={() => setPreview(null)}
              className="px-3 py-1.5 text-xs font-medium text-slate-700 border border-slate-300 hover:bg-slate-100 rounded-lg whitespace-nowrap shrink-0 cursor-pointer"
            >
              Discard Preview
            </button>
          </div>

          <div className="grid grid-cols-2 lg:grid-cols-4 border-b border-slate-200 bg-slate-50/50 text-sm">
            <div className="p-4 border-b border-r lg:border-b-0 border-slate-200">
              <div className="text-xs font-medium text-slate-500">Ready to Save</div>
              <div className="text-xl font-bold font-mono tabular-nums text-slate-900 mt-1">
                {preview.counts.readyToSave}
              </div>
              <div className="text-xs text-slate-500 font-mono tabular-nums mt-0.5">
                {preview.counts.newRecords} new · {preview.counts.overwrites} overwrite(s)
              </div>
            </div>
            <div className="p-4 border-b lg:border-b-0 lg:border-r border-slate-200">
              <div className="text-xs font-medium text-slate-500">Excluded / Invalid Rolls</div>
              <div className="text-xl font-bold font-mono tabular-nums text-amber-700 mt-1">
                {preview.counts.outOfRange +
                  preview.counts.invalidRolls +
                  (preview.discardedNonOwnedCount || 0)}
              </div>
              <div className="text-xs text-slate-500 font-mono tabular-nums mt-0.5">
                {preview.counts.outOfRange + (preview.discardedNonOwnedCount || 0)} non-owned ·{' '}
                {preview.counts.invalidRolls} invalid
              </div>
            </div>
            <div className="p-4 border-r border-slate-200">
              <div className="text-xs font-medium text-slate-500">Duplicates &amp; Conflicts</div>
              <div className="text-xl font-bold font-mono tabular-nums text-red-700 mt-1">
                {preview.counts.duplicates + preview.counts.conflicts}
              </div>
              <div className="text-xs text-slate-500 font-mono tabular-nums mt-0.5">
                {preview.counts.duplicates} duplicates · {preview.counts.conflicts} conflicts
              </div>
            </div>
            <div className="p-4">
              <div className="text-xs font-medium text-slate-500">Images / Missing Roster</div>
              <div className="text-xl font-bold font-mono tabular-nums text-slate-900 mt-1">
                {preview.counts.imageExtracted || 0} / {preview.counts.missingStudents}
              </div>
              <div className="text-xs text-slate-500 font-mono tabular-nums mt-0.5">
                from images/PDF · missing students
              </div>
            </div>
          </div>

          <div className="p-5 sm:p-6 space-y-6">
            {(preview.processedFiles?.length > 1 ||
              preview.discardedNonOwnedCount > 0 ||
              preview.skippedFiles?.length > 0 ||
              preview.fileWarnings?.length > 0) && (
              <div className="p-4 border border-slate-200 bg-slate-50 rounded-lg space-y-2 text-xs">
                <div className="font-semibold text-slate-900">
                  Batch Summary ({preview.processedFiles?.length || 0} processed file(s))
                </div>
                {preview.processedFiles?.length > 0 && (
                  <ul className="space-y-1 text-slate-700 font-mono">
                    {preview.processedFiles.map((pf, idx) => (
                      <li key={idx}>
                        [{pf.type}] {pf.name} — {pf.extractedCount} owned row(s)
                        {pf.discardedNonOwnedCount > 0
                          ? ` · ${pf.discardedNonOwnedCount} non-owned discarded immediately`
                          : ''}
                      </li>
                    ))}
                  </ul>
                )}
                {preview.discardedNonOwnedCount > 0 && (
                  <div className="text-amber-900 font-medium">
                    Excluded {preview.discardedNonOwnedCount} non-owned row(s) outside your roll ranges.
                  </div>
                )}
                {preview.skippedFiles?.map((sk, idx) => (
                  <div key={idx} className="text-slate-600">
                    Skipped {sk.name}: {sk.reason}
                  </div>
                ))}
                {preview.fileWarnings?.map((fw, idx) => (
                  <div key={idx} className="text-red-700">
                    Warning for {fw.file}: {fw.error}
                  </div>
                ))}
              </div>
            )}

            {singleTabularMode && (
              <div className="space-y-3">
                <div className="flex flex-wrap items-center justify-between gap-3">
                  <h4 className="text-sm font-semibold text-slate-900">Column Mapping</h4>
                  <button
                    type="button"
                    onClick={() => runPreview(columnMapping)}
                    disabled={loadingPreview}
                    className="px-3 py-1.5 text-xs font-semibold text-blue-800 border border-blue-200 bg-blue-50 hover:bg-blue-100 rounded-lg whitespace-nowrap shrink-0 cursor-pointer"
                  >
                    Re-run Preview with Mapping
                  </button>
                </div>

                <div className="grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-3 gap-2.5">
                  {(preview.headers || []).map((header, idx) => (
                    <div
                      key={`${header}-${idx}`}
                      className="flex items-center justify-between gap-2 px-3 py-2 border border-slate-200 rounded-lg bg-slate-50/70"
                    >
                      <span className="text-xs font-medium text-slate-800 truncate" title={header}>
                        {header || `Column ${idx + 1}`}
                      </span>
                      <select
                        aria-label={`Map column ${header || idx + 1}`}
                        value={columnMapping[idx] || ''}
                        onChange={(e) => handleMappingSelect(idx, e.target.value)}
                        className="text-xs border border-slate-300 bg-white rounded-md px-2 py-1 text-slate-800"
                      >
                        <option value="">Ignore</option>
                        {(preview.availableFields || []).map((f) => (
                          <option key={f.key} value={f.key}>
                            {f.label}
                          </option>
                        ))}
                      </select>
                    </div>
                  ))}
                </div>
              </div>
            )}

            {(preview.imageExtractedRows?.length > 0 ||
              preview.invalidRolls?.length > 0 ||
              preview.outOfRangeRows?.length > 0 ||
              preview.duplicates?.length > 0 ||
              preview.conflicts?.length > 0 ||
              preview.invalidPhones?.length > 0 ||
              preview.overwrites?.length > 0 ||
              preview.missingStudents?.length > 0) && (
              <div className="grid grid-cols-1 md:grid-cols-2 gap-3.5 text-xs">
                {preview.imageExtractedRows?.length > 0 && (
                  <div className="p-3.5 border border-blue-200 bg-blue-50/70 rounded-lg space-y-1.5">
                    <div className="font-semibold text-blue-950 flex items-center gap-1.5">
                      <ImageIcon className="w-3.5 h-3.5 shrink-0" aria-hidden="true" />
                      <span>
                        Values Read from Images / PDFs ({preview.imageExtractedRows.length}) — Verify Carefully
                      </span>
                    </div>
                    <ul className="space-y-1 text-blue-900">
                      {preview.imageExtractedRows.map((item) => (
                        <li key={`img-${item.rowNumber}-${item.rollNo}`}>
                          <span className="font-mono font-semibold">{item.rollNo}</span>
                          {item.sourceFile ? ` (${item.sourceFile})` : ''}: {item.summary || 'No fields'}
                          {item.uncertainFields?.length > 0 && (
                            <span className="text-amber-900 font-semibold">
                              {' '}
                              [Uncertain: {item.uncertainFields.join(', ')}]
                            </span>
                          )}
                        </li>
                      ))}
                    </ul>
                  </div>
                )}

                {preview.overwrites?.length > 0 && (
                  <div className="p-3.5 border border-amber-200 bg-amber-50/70 rounded-lg space-y-1.5">
                    <div className="font-semibold text-amber-900 flex items-center gap-1.5">
                      <AlertTriangle className="w-3.5 h-3.5 shrink-0" aria-hidden="true" />
                      <span>Overwrites ({preview.overwrites.length})</span>
                    </div>
                    <ul className="space-y-1 text-amber-900">
                      {preview.overwrites.map((ov) => (
                        <li key={ov.rollNo}>
                          <span className="font-mono font-semibold">{ov.rollNo}</span>:{' '}
                          {ov.changedFields
                            .map((c) => `${c.label}: "${c.oldValue || 'empty'}" -> "${c.newValue}"`)
                            .join('; ')}
                        </li>
                      ))}
                    </ul>
                  </div>
                )}

                {(preview.invalidRolls?.length > 0 || preview.outOfRangeRows?.length > 0) && (
                  <div className="p-3.5 border border-red-200 bg-red-50/70 rounded-lg space-y-1.5">
                    <div className="font-semibold text-red-900 flex items-center gap-1.5">
                      <XCircle className="w-3.5 h-3.5 shrink-0" aria-hidden="true" />
                      <span>Excluded &amp; Bad Roll Numbers</span>
                    </div>
                    <ul className="space-y-1 text-red-900">
                      {preview.invalidRolls.map((r) => (
                        <li key={`inv-${r.rowNumber}`}>
                          Row {r.rowNumber} (<span className="font-mono">{r.rawRoll || 'empty'}</span>): {r.reason}
                        </li>
                      ))}
                      {preview.outOfRangeRows.map((r) => (
                        <li key={`oor-${r.rowNumber}`}>
                          Row {r.rowNumber} (<span className="font-mono">{r.rollNo}</span>): {r.reason}
                        </li>
                      ))}
                    </ul>
                  </div>
                )}

                {(preview.duplicates?.length > 0 || preview.conflicts?.length > 0) && (
                  <div className="p-3.5 border border-red-200 bg-red-50/70 rounded-lg space-y-1.5">
                    <div className="font-semibold text-red-900">Duplicates &amp; Conflicts</div>
                    <ul className="space-y-1 text-red-900">
                      {preview.duplicates.map((d) => (
                        <li key={`dup-${d.duplicateRow}`}>
                          <span className="font-mono">{d.rollNo}</span> duplicated at row {d.duplicateRow} (first at row {d.firstRow})
                        </li>
                      ))}
                      {preview.conflicts.map((c, idx) => (
                        <li key={`conf-${idx}`}>
                          <span className="font-mono">{c.rollNo}</span> (row {c.rowNumber}): {c.message}
                        </li>
                      ))}
                    </ul>
                  </div>
                )}

                {(preview.invalidPhones?.length > 0 || preview.missingStudents?.length > 0) && (
                  <div className="p-3.5 border border-slate-200 bg-slate-50 rounded-lg space-y-1.5">
                    <div className="font-semibold text-slate-900">Phones &amp; Missing Roster Students</div>
                    <ul className="space-y-1 text-slate-700">
                      {preview.invalidPhones.map((p) => (
                        <li key={`ph-${p.rowNumber}`}>
                          <span className="font-mono">{p.rollNo}</span>: {p.reason}
                        </li>
                      ))}
                      {preview.missingStudents.length > 0 && (
                        <li>
                          Missing from upload ({preview.missingStudents.length}):{' '}
                          <span className="font-mono">
                            {preview.missingStudents.map((m) => m.rollNo).join(', ')}
                          </span>
                        </li>
                      )}
                    </ul>
                  </div>
                )}
              </div>
            )}
          </div>

          {editableRows.length > 0 && (
            <>
              <div className="overflow-x-auto border-t border-slate-200">
                <table className="w-full text-left border-collapse">
                  <thead>
                    <tr className="bg-slate-50 border-b border-slate-200 text-xs font-semibold text-slate-600">
                      <th className="py-2.5 px-4">Save</th>
                      <th className="py-2.5 px-3">Roll No</th>
                      <th className="py-2.5 px-3">Student Name</th>
                      <th className="py-2.5 px-3">Parent Name</th>
                      <th className="py-2.5 px-3">Parent Phone</th>
                      <th className="py-2.5 px-3 text-right">Mid-2</th>
                      <th className="py-2.5 px-3 text-right">Attendance</th>
                      <th className="py-2.5 px-3 text-right">Fee Due</th>
                      <th className="py-2.5 px-4">Source</th>
                    </tr>
                  </thead>
                  <tbody className="divide-y divide-slate-200 text-xs">
                    {editableRows.map((row, idx) => {
                      const meta = editableMeta[idx] || {};
                      return (
                        <tr key={row.roll_no} className="hover:bg-slate-50/70">
                          <td className="py-2 px-4">
                            <input
                              type="checkbox"
                              aria-label={`Include ${row.roll_no}`}
                              checked={selectedIndices.has(idx)}
                              onChange={() => toggleRowSelection(idx)}
                            />
                          </td>
                          <td className="py-2 px-3 font-mono tabular-nums font-semibold text-slate-900 whitespace-nowrap">
                            {row.roll_no}
                          </td>
                          <td className="py-2 px-3">
                            <input
                              type="text"
                              aria-label={`Student name for ${row.roll_no}`}
                              value={row.name}
                              onChange={(e) => updateRowCell(idx, 'name', e.target.value)}
                              className="w-36 px-2.5 py-1.5 bg-white border border-slate-300 rounded-md text-xs"
                            />
                          </td>
                          <td className="py-2 px-3">
                            <input
                              type="text"
                              aria-label={`Parent name for ${row.roll_no}`}
                              value={row.parent_name}
                              onChange={(e) => updateRowCell(idx, 'parent_name', e.target.value)}
                              className="w-32 px-2.5 py-1.5 bg-white border border-slate-300 rounded-md text-xs"
                            />
                          </td>
                          <td className="py-2 px-3">
                            <input
                              type="text"
                              aria-label={`Parent phone for ${row.roll_no}`}
                              value={row.parent_phone}
                              placeholder="Missing / invalid"
                              onChange={(e) => updateRowCell(idx, 'parent_phone', e.target.value)}
                              className="w-36 px-2.5 py-1.5 font-mono bg-white border border-slate-300 rounded-md text-xs"
                            />
                          </td>
                          <td className="py-2 px-3 text-right font-mono tabular-nums text-slate-700 whitespace-nowrap">
                            {row.mid2_marks || '—'}
                          </td>
                          <td className="py-2 px-3 text-right font-mono tabular-nums text-slate-700 whitespace-nowrap">
                            {row.attendance || '—'}
                          </td>
                          <td className="py-2 px-3 text-right font-mono tabular-nums text-slate-700 whitespace-nowrap">
                            {row.fee_due || '0'}
                          </td>
                          <td className="py-2 px-4 text-slate-600 whitespace-nowrap">
                            {meta.fromImage ? (
                              <span className="font-semibold text-blue-800">
                                OCR · {meta.sourceFile || 'Image/PDF'}
                              </span>
                            ) : (
                              <span className="font-mono">{meta.sourceFile || 'Table'}</span>
                            )}
                          </td>
                        </tr>
                      );
                    })}
                  </tbody>
                </table>
              </div>

              <div className="p-5 sm:p-6 border-t border-slate-200 bg-slate-50/70 flex flex-col sm:flex-row sm:items-center justify-between gap-4">
                <label className="flex items-start gap-2.5 text-xs sm:text-sm text-slate-700 cursor-pointer">
                  <input
                    type="checkbox"
                    checked={consentConfirmed}
                    onChange={(e) => setConsentConfirmed(e.target.checked)}
                    className="mt-0.5 sm:mt-1"
                  />
                  <span>
                    I confirm that every parent whose phone number is being saved agreed to receive academic updates via WhatsApp.
                  </span>
                </label>

                <button
                  type="button"
                  disabled={savingImport}
                  onClick={handleConfirmSave}
                  className="px-5 py-2.5 text-sm font-semibold text-white bg-blue-800 hover:bg-blue-900 disabled:opacity-60 rounded-lg transition-colors whitespace-nowrap shrink-0 cursor-pointer"
                >
                  {savingImport ? 'Saving...' : `Confirm & Save (${selectedIndices.size})`}
                </button>
              </div>
            </>
          )}
        </section>
      )}
    </div>
  );
}
