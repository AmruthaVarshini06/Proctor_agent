import { useEffect, useMemo, useState } from 'react';
import {
  AlertTriangle,
  CheckCircle2,
  Download,
  Lock,
  RefreshCw,
  Send,
  ShieldAlert,
  Trash2,
  X,
} from 'lucide-react';
import { apiDownload, apiRequest } from '../api/client.js';

function buildRollListKey(recipients) {
  return [...recipients]
    .map((r) => String(r.rollNo || '').trim().toUpperCase())
    .sort()
    .join(',');
}

export function PollPreviewPanel({
  previewData,
  onClosePreview,
  onRefreshPreview,
  onPollSent,
  onOpenResults,
}) {
  const initialEligible = useMemo(
    () => (previewData?.recipients || []).filter((r) => r.eligible),
    [previewData]
  );
  const blockedRecipients = useMemo(
    () => (previewData?.recipients || []).filter((r) => !r.eligible),
    [previewData]
  );

  const [eligibleRecipients, setEligibleRecipients] = useState(initialEligible);
  const [approvedHash, setApprovedHash] = useState(previewData?.contentHash || '');
  const [dataFingerprint, setDataFingerprint] = useState(previewData?.dataFingerprint || '');
  const [approvedKey, setApprovedKey] = useState(() => buildRollListKey(initialEligible));

  const [approving, setApproving] = useState(false);
  const [sending, setSending] = useState(false);
  const [errorMsg, setErrorMsg] = useState('');
  const [leakList, setLeakList] = useState([]);
  const [sendResult, setSendResult] = useState(null);

  const currentKey = buildRollListKey(eligibleRecipients);
  const needsReapproval = currentKey !== approvedKey || !approvedHash;

  function handleRemoveRecipient(rollNo) {
    setErrorMsg('');
    setLeakList([]);
    setEligibleRecipients((prev) => prev.filter((r) => r.rollNo !== rollNo));
  }

  async function handleApproveUpdated() {
    if (eligibleRecipients.length === 0) return;
    setErrorMsg('');
    setLeakList([]);
    setApproving(true);
    try {
      const res = await apiRequest(`/api/polls/${previewData.poll.id}/approve`, {
        method: 'POST',
        body: JSON.stringify({
          recipients: eligibleRecipients.map((r) => ({ rollNo: r.rollNo })),
        }),
      });
      setApprovedHash(res.contentHash);
      setDataFingerprint(res.dataFingerprint);
      setApprovedKey(buildRollListKey(eligibleRecipients));
    } catch (err) {
      setErrorMsg(err.message);
    } finally {
      setApproving(false);
    }
  }

  async function handleSendPoll() {
    if (needsReapproval || eligibleRecipients.length === 0 || sending) return;
    setErrorMsg('');
    setLeakList([]);
    setSending(true);
    try {
      const res = await apiRequest(`/api/polls/${previewData.poll.id}/send`, {
        method: 'POST',
        body: JSON.stringify({
          contentHash: approvedHash,
          dataFingerprint,
          recipients: eligibleRecipients.map((r) => ({ rollNo: r.rollNo })),
        }),
      });
      setSendResult(res);
      if (onPollSent) {
        await onPollSent(res.pollId);
      }
    } catch (err) {
      setErrorMsg(err.message);
      if (err.payload?.leaks) {
        setLeakList(err.payload.leaks);
      }
      if (err.payload?.requiresReapproval) {
        setApprovedHash('');
      }
    } finally {
      setSending(false);
    }
  }

  if (!previewData) return null;

  return (
    <section
      aria-label="Poll send approval preview"
      className="bg-white border-2 border-blue-700/80 rounded-xl overflow-hidden"
    >
      <div className="p-5 sm:p-6 border-b border-slate-200 flex flex-col sm:flex-row sm:items-start justify-between gap-3 bg-blue-50/40">
        <div>
          <div className="text-xs font-mono uppercase tracking-wider text-blue-800 font-semibold">
            Review &amp; Send Poll
          </div>
          <h2 className="text-lg font-bold text-slate-900 mt-1">
            {previewData.promptQuestion || 'Can I send this poll?'}
          </h2>
          <p className="text-sm text-slate-600 mt-0.5">
            Format:{' '}
            <span className="font-semibold text-slate-900">
              {previewData.interactiveType === 'button'
                ? 'Reply Buttons (up to 3 options)'
                : 'Selection List (4–10 options)'}
            </span>
          </p>
        </div>

        <div className="flex items-center gap-2 shrink-0">
          <button
            type="button"
            onClick={onRefreshPreview}
            className="px-3 py-1.5 text-xs font-medium text-slate-700 bg-white border border-slate-300 hover:bg-slate-100 rounded-lg inline-flex items-center gap-1.5 cursor-pointer"
          >
            <RefreshCw className="w-3.5 h-3.5" aria-hidden="true" />
            <span>Refresh Preview</span>
          </button>
          <button
            type="button"
            onClick={onClosePreview}
            aria-label="Close poll preview"
            className="p-1.5 text-slate-500 hover:text-slate-900 bg-white border border-slate-300 rounded-lg cursor-pointer"
          >
            <X className="w-4 h-4" aria-hidden="true" />
          </button>
        </div>
      </div>

      <div className="grid grid-cols-1 sm:grid-cols-3 divide-y sm:divide-y-0 sm:divide-x divide-slate-200 border-b border-slate-200 bg-slate-50/50 text-xs">
        <div className="p-4">
          <div className="text-slate-500 font-medium">Eligible Recipients</div>
          <div className="text-lg font-mono tabular-nums font-bold text-slate-900 mt-0.5">
            {eligibleRecipients.length}
          </div>
        </div>
        <div className="p-4">
          <div className="text-slate-500 font-medium">Blocked Automatically</div>
          <div className="text-lg font-mono tabular-nums font-bold text-amber-700 mt-0.5">
            {blockedRecipients.length}
          </div>
        </div>
        <div className="p-4">
          <div className="text-slate-500 font-medium">Confirmation Status</div>
          <div
            className={`text-sm font-semibold mt-1.5 ${
              needsReapproval ? 'text-amber-700' : 'text-emerald-700'
            }`}
          >
            {needsReapproval ? 'Re-confirmation required' : 'Ready to send'}
          </div>
        </div>
      </div>

      <div className="p-5 sm:p-6 space-y-5">
        <div className="p-4 bg-slate-50 border border-slate-200 rounded-lg space-y-2.5">
          <div className="text-xs font-semibold text-slate-500 uppercase tracking-wide">
            Exact Rendered Poll Body
          </div>
          <div className="text-sm font-semibold text-slate-900">
            {previewData.poll.renderedQuestion}
          </div>
          <div className="grid grid-cols-1 sm:grid-cols-3 gap-2 pt-1">
            {previewData.poll.options.map((opt, idx) => (
              <div
                key={idx}
                className="px-3 py-1.5 text-xs bg-white border border-slate-300 rounded-md text-slate-800 flex items-center justify-between gap-2"
              >
                <span>{opt}</span>
                <span className="font-mono text-slate-400">#{idx + 1}</span>
              </div>
            ))}
          </div>
        </div>

        {errorMsg && (
          <div role="alert" className="p-3.5 text-sm text-red-800 bg-red-50 border border-red-200 rounded-lg space-y-2">
            <div className="flex items-start gap-2 font-medium">
              <ShieldAlert className="w-4 h-4 mt-0.5 shrink-0" aria-hidden="true" />
              <span>{errorMsg}</span>
            </div>
            {leakList.length > 0 && (
              <ul className="list-disc pl-6 text-xs space-y-1">
                {leakList.map((leak, idx) => (
                  <li key={idx}>
                    <span className="font-mono font-semibold">{leak.targetRollNo}</span>: {leak.reason}
                  </li>
                ))}
              </ul>
            )}
          </div>
        )}

        {sendResult && (
          <div
            role="status"
            className="p-3.5 text-sm text-emerald-900 bg-emerald-50 border border-emerald-200 rounded-lg flex flex-wrap items-center justify-between gap-3"
          >
            <div className="flex items-center gap-2">
              <CheckCircle2 className="w-4 h-4 shrink-0" aria-hidden="true" />
              <span>
                {sendResult.deduplicated
                  ? 'This poll has already been sent.'
                  : `Poll sent to ${sendResult.recipients.length} parent(s).`}
              </span>
            </div>
            {onOpenResults && (
              <button
                type="button"
                onClick={() => onOpenResults(sendResult.pollId)}
                className="px-3 py-1.5 text-xs font-semibold text-emerald-950 bg-emerald-200 hover:bg-emerald-300 rounded-md cursor-pointer"
              >
                View Results &amp; Replies
              </button>
            )}
          </div>
        )}

        {blockedRecipients.length > 0 && (
          <div className="border border-amber-200 bg-amber-50/70 rounded-lg p-4 space-y-2">
            <div className="text-xs font-semibold text-amber-900 flex items-center gap-1.5">
              <AlertTriangle className="w-4 h-4 shrink-0" aria-hidden="true" />
              <span>Blocked Recipients ({blockedRecipients.length})</span>
            </div>
            <div className="divide-y divide-amber-200/80">
              {blockedRecipients.map((r) => (
                <div
                  key={r.rollNo}
                  className="py-1.5 flex flex-wrap items-center justify-between gap-2 text-xs text-amber-900"
                >
                  <div>
                    <span className="font-mono font-semibold">{r.rollNo}</span> · {r.studentName}
                  </div>
                  <div className="font-medium">{r.blockReason}</div>
                </div>
              ))}
            </div>
          </div>
        )}
      </div>

      {eligibleRecipients.length === 0 ? (
        <div className="px-6 pb-6">
          <div className="py-8 text-center border border-dashed border-slate-300 rounded-lg text-sm text-slate-600">
            No eligible recipients remain for this poll.
          </div>
        </div>
      ) : (
        <div className="overflow-x-auto border-t border-slate-200">
          <table className="w-full text-left border-collapse text-xs">
            <thead>
              <tr className="bg-slate-50 border-b border-slate-200 text-slate-600">
                <th className="py-2.5 px-5">Roll No</th>
                <th className="py-2.5 px-3">Student</th>
                <th className="py-2.5 px-3">Parent</th>
                <th className="py-2.5 px-3">Parent Phone</th>
                <th className="py-2.5 px-5 text-right">Action</th>
              </tr>
            </thead>
            <tbody className="divide-y divide-slate-200">
              {eligibleRecipients.map((rec) => (
                <tr key={rec.rollNo} className="hover:bg-slate-50/70">
                  <td className="py-2.5 px-5 font-mono font-semibold text-slate-900 whitespace-nowrap">
                    {rec.rollNo}
                  </td>
                  <td className="py-2.5 px-3 text-slate-800">{rec.studentName}</td>
                  <td className="py-2.5 px-3 text-slate-700">{rec.parentName || '—'}</td>
                  <td className="py-2.5 px-3 font-mono tabular-nums text-slate-800 whitespace-nowrap">
                    {rec.parentPhone}
                  </td>
                  <td className="py-2.5 px-5 text-right whitespace-nowrap">
                    <button
                      type="button"
                      onClick={() => handleRemoveRecipient(rec.rollNo)}
                      aria-label={`Remove ${rec.rollNo} from poll`}
                      className="text-xs text-red-700 hover:text-red-900 inline-flex items-center gap-1 cursor-pointer"
                    >
                      <Trash2 className="w-3.5 h-3.5" aria-hidden="true" />
                      <span>Remove</span>
                    </button>
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}

      <div className="p-5 sm:px-6 border-t border-slate-200 bg-slate-50/80 flex flex-wrap items-center justify-between gap-3">
        <div className="text-xs text-slate-600">
          {needsReapproval
            ? 'Recipient list changed. Confirm updated preview before sending.'
            : 'Privacy, consent, and opt-out checks run automatically before sending.'}
        </div>
        <div className="flex flex-wrap items-center gap-2">
          {needsReapproval && eligibleRecipients.length > 0 && (
            <button
              type="button"
              disabled={approving}
              onClick={handleApproveUpdated}
              className="px-4 py-2 text-xs font-semibold text-amber-950 bg-amber-200 hover:bg-amber-300 rounded-lg cursor-pointer disabled:opacity-50"
            >
              {approving ? 'Confirming...' : 'Confirm Updated Poll Preview'}
            </button>
          )}
          <button
            type="button"
            disabled={needsReapproval || eligibleRecipients.length === 0 || sending || Boolean(sendResult)}
            onClick={handleSendPoll}
            className="px-4 py-2 text-xs font-semibold text-white bg-blue-800 hover:bg-blue-900 disabled:opacity-50 rounded-lg inline-flex items-center gap-2 cursor-pointer"
          >
            <Send className="w-3.5 h-3.5" aria-hidden="true" />
            <span>{sending ? 'Sending...' : sendResult ? 'Poll Sent' : 'Send Poll'}</span>
          </button>
        </div>
      </div>
    </section>
  );
}

export function PollResultsPanel({ pollId, dryRun, onClose, onPollUpdated }) {
  const [results, setResults] = useState(null);
  const [loading, setLoading] = useState(true);
  const [errorMsg, setErrorMsg] = useState('');
  const [noticeMsg, setNoticeMsg] = useState('');
  const [closing, setClosing] = useState(false);
  const [exporting, setExporting] = useState(false);

  const [simRollNo, setSimRollNo] = useState('');
  const [simMode, setSimMode] = useState('option');
  const [simOptionIdx, setSimOptionIdx] = useState('0');
  const [simFreeText, setSimFreeText] = useState('');
  const [simulating, setSimulating] = useState(false);

  async function loadResults({ silent = false } = {}) {
    if (!silent) setLoading(true);
    setErrorMsg('');
    try {
      const data = await apiRequest(`/api/polls/${pollId}/results`);
      setResults(data);
      if (data.recipients?.length > 0 && !simRollNo) {
        setSimRollNo(data.recipients[0].roll_no);
      }
    } catch (err) {
      setErrorMsg(err.message);
    } finally {
      if (!silent) setLoading(false);
    }
  }

  useEffect(() => {
    loadResults({ silent: false });
  }, [pollId]);

  async function handleClosePoll() {
    setErrorMsg('');
    setNoticeMsg('');
    setClosing(true);
    try {
      await apiRequest(`/api/polls/${pollId}/close`, { method: 'POST' });
      setNoticeMsg('Poll closed. Any subsequent parent replies will be marked as late after close.');
      await loadResults({ silent: true });
      if (onPollUpdated) await onPollUpdated();
    } catch (err) {
      setErrorMsg(err.message);
    } finally {
      setClosing(false);
    }
  }

  async function handleExportCsv() {
    setErrorMsg('');
    setExporting(true);
    try {
      const csvText = await apiDownload(`/api/polls/${pollId}/export.csv`);
      const blob = new Blob([csvText], { type: 'text/csv;charset=utf-8;' });
      const url = URL.createObjectURL(blob);
      const link = document.createElement('a');
      link.href = url;
      link.download = `poll-${pollId}-results.csv`;
      document.body.appendChild(link);
      link.click();
      link.remove();
      URL.revokeObjectURL(url);
      setNoticeMsg(`Exported poll-${pollId}-results.csv`);
    } catch (err) {
      setErrorMsg(err.message);
    } finally {
      setExporting(false);
    }
  }

  async function handleSimulateReply(event) {
    event.preventDefault();
    if (!simRollNo) return;
    setErrorMsg('');
    setNoticeMsg('');
    setSimulating(true);
    try {
      const payload =
        simMode === 'option'
          ? { rollNo: simRollNo, optionIndex: Number(simOptionIdx) }
          : { rollNo: simRollNo, freeText: simFreeText };

      await apiRequest(`/api/polls/${pollId}/simulate-reply`, {
        method: 'POST',
        body: JSON.stringify(payload),
      });

      if (simMode === 'text') {
        setSimFreeText('');
        setNoticeMsg(`Recorded unmatched free-text reply for ${simRollNo}.`);
      } else {
        setNoticeMsg(`Recorded simulated interactive vote for ${simRollNo}.`);
      }

      await loadResults({ silent: true });
      if (onPollUpdated) await onPollUpdated();
    } catch (err) {
      setErrorMsg(err.message);
    } finally {
      setSimulating(false);
    }
  }

  return (
    <section
      aria-label="Poll results and replies"
      className="bg-white border border-slate-300 rounded-xl overflow-hidden"
    >
      <div className="p-5 sm:p-6 border-b border-slate-200 flex flex-col sm:flex-row sm:items-start justify-between gap-3 bg-slate-50/70">
        <div>
          <div className="text-xs font-mono uppercase tracking-wider text-slate-500 font-semibold">
            Poll Status: {results?.poll?.status || '...'}
          </div>
          <h2 className="text-lg font-bold text-slate-900 mt-1">
            {results?.poll?.question || 'Poll Results'}
          </h2>
          {results?.poll?.closed_at && (
            <p className="text-xs font-mono text-slate-500 mt-0.5">
              Closed at: {results.poll.closed_at}
            </p>
          )}
        </div>

        <div className="flex flex-wrap items-center gap-2 shrink-0">
          <button
            type="button"
            onClick={() => loadResults({ silent: true })}
            className="px-3 py-1.5 text-xs font-medium text-slate-700 bg-white border border-slate-300 hover:bg-slate-100 rounded-lg inline-flex items-center gap-1.5 cursor-pointer"
          >
            <RefreshCw className="w-3.5 h-3.5" aria-hidden="true" />
            <span>Refresh</span>
          </button>
          <button
            type="button"
            disabled={exporting || loading}
            onClick={handleExportCsv}
            className="px-3 py-1.5 text-xs font-medium text-slate-700 bg-white border border-slate-300 hover:bg-slate-100 rounded-lg inline-flex items-center gap-1.5 cursor-pointer disabled:opacity-50"
          >
            <Download className="w-3.5 h-3.5" aria-hidden="true" />
            <span>{exporting ? 'Exporting...' : 'Export CSV'}</span>
          </button>
          {results?.poll?.status === 'sent' && (
            <button
              type="button"
              disabled={closing}
              onClick={handleClosePoll}
              className="px-3 py-1.5 text-xs font-semibold text-amber-950 bg-amber-200 hover:bg-amber-300 rounded-lg inline-flex items-center gap-1.5 cursor-pointer disabled:opacity-50"
            >
              <Lock className="w-3.5 h-3.5" aria-hidden="true" />
              <span>{closing ? 'Closing...' : 'Close Poll'}</span>
            </button>
          )}
          <button
            type="button"
            onClick={onClose}
            aria-label="Close poll results"
            className="p-1.5 text-slate-500 hover:text-slate-900 bg-white border border-slate-300 rounded-lg cursor-pointer"
          >
            <X className="w-4 h-4" aria-hidden="true" />
          </button>
        </div>
      </div>

      {loading || !results ? (
        <div className="p-8 text-sm text-slate-500">Loading poll responses...</div>
      ) : (
        <>
          <div className="grid grid-cols-2 sm:grid-cols-5 border-b border-slate-200 bg-slate-50/50 text-xs">
            <div className="p-4 border-b border-r sm:border-b-0 border-slate-200">
              <div className="text-slate-500 font-medium">Total Sent</div>
              <div className="text-lg font-mono tabular-nums font-bold text-slate-900 mt-0.5">
                {results.summary.totalSent}
              </div>
            </div>
            <div className="p-4 border-b sm:border-b-0 sm:border-r border-slate-200">
              <div className="text-slate-500 font-medium">Responded</div>
              <div className="text-lg font-mono tabular-nums font-bold text-emerald-700 mt-0.5">
                {results.summary.respondedCount}
              </div>
            </div>
            <div className="p-4 border-b border-r sm:border-b-0 border-slate-200">
              <div className="text-slate-500 font-medium">Awaiting</div>
              <div className="text-lg font-mono tabular-nums font-bold text-slate-700 mt-0.5">
                {results.summary.pendingCount}
              </div>
            </div>
            <div className="p-4 border-b sm:border-b-0 sm:border-r border-slate-200">
              <div className="text-slate-500 font-medium">Late After Close</div>
              <div className="text-lg font-mono tabular-nums font-bold text-amber-700 mt-0.5">
                {results.summary.lateCount}
              </div>
            </div>
            <div className="p-4 col-span-2 sm:col-span-1">
              <div className="text-slate-500 font-medium">Failed</div>
              <div className="text-lg font-mono tabular-nums font-bold text-red-700 mt-0.5">
                {results.summary.failedCount}
              </div>
            </div>
          </div>

          <div className="p-5 sm:p-6 space-y-5">
            {errorMsg && (
              <div role="alert" className="p-3 text-xs text-red-800 bg-red-50 border border-red-200 rounded-lg">
                {errorMsg}
              </div>
            )}
            {noticeMsg && (
              <div role="status" className="p-3 text-xs text-emerald-900 bg-emerald-50 border border-emerald-200 rounded-lg">
                {noticeMsg}
              </div>
            )}

            <div className="space-y-3">
              <div className="text-xs font-semibold text-slate-700 uppercase tracking-wide">
                Option Tallies (Latest Choice per Student)
              </div>
              <div className="divide-y divide-slate-200 border border-slate-200 rounded-lg">
                {results.optionCounts.map((opt) => {
                  const denom = Math.max(1, results.summary.respondedCount);
                  const pct = Math.round((opt.totalCount / denom) * 100);
                  return (
                    <div key={opt.index} className="p-3.5 space-y-2">
                      <div className="flex flex-wrap items-center justify-between gap-2 text-xs">
                        <span className="font-semibold text-slate-900">{opt.label}</span>
                        <span className="font-mono tabular-nums text-slate-600">
                          {opt.totalCount} total ({opt.onTimeCount} on time · {opt.lateCount} late) · {pct}%
                        </span>
                      </div>
                      <progress
                        value={pct}
                        max={100}
                        aria-label={`${opt.label} vote percentage`}
                        className="w-full h-2 block rounded-full overflow-hidden [&::-webkit-progress-bar]:bg-slate-100 [&::-webkit-progress-value]:bg-blue-800 [&::-moz-progress-bar]:bg-blue-800"
                      />
                    </div>
                  );
                })}
              </div>
            </div>
          </div>

          <div className="border-t border-slate-200">
            <div className="px-5 sm:px-6 py-3 bg-slate-50 border-b border-slate-200 text-xs font-semibold text-slate-700 uppercase tracking-wide">
              Per-Student Responses
            </div>
            <div className="overflow-x-auto">
              <table className="w-full text-left border-collapse text-xs">
                <thead>
                  <tr className="bg-slate-50/70 border-b border-slate-200 text-slate-600">
                    <th className="py-2.5 px-5">Roll No</th>
                    <th className="py-2.5 px-3">Student</th>
                    <th className="py-2.5 px-3">Masked Phone</th>
                    <th className="py-2.5 px-3">Send Status</th>
                    <th className="py-2.5 px-3">Latest Choice</th>
                    <th className="py-2.5 px-3">Timing</th>
                    <th className="py-2.5 px-5">Answer History</th>
                  </tr>
                </thead>
                <tbody className="divide-y divide-slate-200">
                  {results.recipients.map((r) => (
                    <tr key={r.id} className="hover:bg-slate-50/70">
                      <td className="py-2.5 px-5 font-mono font-semibold text-slate-900 whitespace-nowrap">
                        {r.roll_no}
                      </td>
                      <td className="py-2.5 px-3 text-slate-800 whitespace-nowrap">
                        {r.student_name || '—'}
                      </td>
                      <td className="py-2.5 px-3 font-mono tabular-nums text-slate-600 whitespace-nowrap">
                        {r.parent_phone_masked}
                      </td>
                      <td className="py-2.5 px-3 font-mono text-slate-700 whitespace-nowrap">
                        {r.send_status}
                      </td>
                      <td className="py-2.5 px-3 font-semibold text-slate-900">
                        {r.latest_answer_text || <span className="text-slate-400 font-normal">No reply yet</span>}
                      </td>
                      <td className="py-2.5 px-3 whitespace-nowrap">
                        {r.latest_answer_text ? (
                          r.late_after_close ? (
                            <span className="text-amber-700 font-semibold">Late after close</span>
                          ) : (
                            <span className="text-emerald-700 font-semibold">On time</span>
                          )
                        ) : (
                          <span className="text-slate-400">Awaiting</span>
                        )}
                      </td>
                      <td className="py-2.5 px-5 text-slate-600">
                        {r.answer_history?.length > 0 ? (
                          <span className="font-mono tabular-nums">
                            {r.answer_history.length}x (
                            {r.answer_history.map((h) => h.optionText).join(' → ')})
                          </span>
                        ) : (
                          <span className="text-slate-400">0</span>
                        )}
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          </div>

          {results.unmatchedReplies?.length > 0 && (
            <div className="border-t border-slate-200">
              <div className="px-5 sm:px-6 py-3 bg-slate-50 border-b border-slate-200 text-xs font-semibold text-slate-700 uppercase tracking-wide">
                Unmatched Free-Text Replies ({results.unmatchedReplies.length})
              </div>
              <div className="divide-y divide-slate-200">
                {results.unmatchedReplies.map((u) => (
                  <div
                    key={u.id}
                    className="px-5 sm:px-6 py-3 flex flex-wrap items-center justify-between gap-2 text-xs"
                  >
                    <div>
                      <span className="font-mono font-semibold text-slate-900">{u.roll_no || 'Unknown'}</span>
                      {' · '}
                      <span className="font-mono text-slate-500">{u.parent_phone_masked}</span>
                      {' · '}
                      <span className="text-slate-800">“{u.reply_text}”</span>
                    </div>
                    <span className="font-mono text-slate-500">{u.created_at}</span>
                  </div>
                ))}
              </div>
            </div>
          )}

          {dryRun && results.recipients.length > 0 && (
            <form
              onSubmit={handleSimulateReply}
              className="p-5 sm:p-6 border-t border-slate-200 bg-slate-50/80 space-y-3"
            >
              <div>
                <div className="text-xs font-semibold text-slate-900">Record Test Reply</div>
                <p className="text-xs text-slate-600 mt-0.5">
                  Record a parent reply while external WhatsApp webhooks are offline.
                </p>
              </div>

              <div className="grid grid-cols-1 sm:grid-cols-3 gap-3">
                <div>
                  <label htmlFor="sim-roll" className="block text-xs font-semibold text-slate-700 mb-1">
                    Recipient Student
                  </label>
                  <select
                    id="sim-roll"
                    value={simRollNo}
                    onChange={(e) => setSimRollNo(e.target.value)}
                    className="w-full px-3 py-1.5 text-xs bg-white border border-slate-300 rounded-lg"
                  >
                    {results.recipients.map((r) => (
                      <option key={r.roll_no} value={r.roll_no}>
                        {r.roll_no} · {r.student_name}
                      </option>
                    ))}
                  </select>
                </div>

                <div>
                  <label htmlFor="sim-mode" className="block text-xs font-semibold text-slate-700 mb-1">
                    Reply Type
                  </label>
                  <select
                    id="sim-mode"
                    value={simMode}
                    onChange={(e) => setSimMode(e.target.value)}
                    className="w-full px-3 py-1.5 text-xs bg-white border border-slate-300 rounded-lg"
                  >
                    <option value="option">Interactive Option Vote</option>
                    <option value="text">Unmatched Free-Text Reply</option>
                  </select>
                </div>

                {simMode === 'option' ? (
                  <div>
                    <label htmlFor="sim-option" className="block text-xs font-semibold text-slate-700 mb-1">
                      Select Option
                    </label>
                    <select
                      id="sim-option"
                      value={simOptionIdx}
                      onChange={(e) => setSimOptionIdx(e.target.value)}
                      className="w-full px-3 py-1.5 text-xs bg-white border border-slate-300 rounded-lg"
                    >
                      {results.poll.options.map((opt, idx) => (
                        <option key={idx} value={String(idx)}>
                          #{idx + 1}: {opt}
                        </option>
                      ))}
                    </select>
                  </div>
                ) : (
                  <div>
                    <label htmlFor="sim-free-text" className="block text-xs font-semibold text-slate-700 mb-1">
                      Parent Free-Text Message
                    </label>
                    <input
                      id="sim-free-text"
                      type="text"
                      required
                      value={simFreeText}
                      onChange={(e) => setSimFreeText(e.target.value)}
                      placeholder="Can we meet Monday morning instead?"
                      className="w-full px-3 py-1.5 text-xs bg-white border border-slate-300 rounded-lg"
                    />
                  </div>
                )}
              </div>

              <div className="flex justify-end">
                <button
                  type="submit"
                  disabled={simulating}
                  className="px-4 py-2 text-xs font-semibold text-white bg-blue-800 hover:bg-blue-900 disabled:opacity-50 rounded-lg cursor-pointer"
                >
                  {simulating ? 'Simulating...' : 'Simulate Parent Reply'}
                </button>
              </div>
            </form>
          )}
        </>
      )}
    </section>
  );
}
