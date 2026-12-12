import { useMemo, useState } from 'react';
import {
  AlertTriangle,
  CheckCircle2,
  RefreshCw,
  Send,
  ShieldAlert,
  Trash2,
  X,
} from 'lucide-react';
import { apiRequest } from '../api/client.js';

function buildClientSignature(items) {
  return JSON.stringify(
    [...items]
      .sort((a, b) => String(a.rollNo).localeCompare(String(b.rollNo)))
      .map((item) => ({
        rollNo: item.rollNo,
        renderedText: String(item.renderedText || '').trim(),
      }))
  );
}

export default function MessagePreviewSection({
  previewData,
  onClosePreview,
  onRefreshPreview,
  onBatchSent,
}) {
  const initialEligible = useMemo(
    () => (previewData?.recipients || []).filter((r) => r.eligible),
    [previewData]
  );
  const blockedRecipients = useMemo(
    () => (previewData?.recipients || []).filter((r) => !r.eligible),
    [previewData]
  );

  const [editableRecipients, setEditableRecipients] = useState(initialEligible);
  const [approvedHash, setApprovedHash] = useState(previewData?.contentHash || '');
  const [dataFingerprint, setDataFingerprint] = useState(previewData?.dataFingerprint || '');
  const [approvedSignature, setApprovedSignature] = useState(() =>
    buildClientSignature(initialEligible)
  );

  const [approving, setApproving] = useState(false);
  const [sending, setSending] = useState(false);
  const [errorMsg, setErrorMsg] = useState('');
  const [leakList, setLeakList] = useState([]);
  const [sendResult, setSendResult] = useState(null);

  const currentSignature = buildClientSignature(editableRecipients);
  const needsReapproval = currentSignature !== approvedSignature || !approvedHash;

  function handleEditMessage(rollNo, nextText) {
    setErrorMsg('');
    setLeakList([]);
    setEditableRecipients((prev) =>
      prev.map((r) => (r.rollNo === rollNo ? { ...r, renderedText: nextText } : r))
    );
  }

  function handleRemoveRecipient(rollNo) {
    setErrorMsg('');
    setLeakList([]);
    setEditableRecipients((prev) => prev.filter((r) => r.rollNo !== rollNo));
  }

  async function handleApproveUpdated() {
    if (editableRecipients.length === 0) return;
    setErrorMsg('');
    setLeakList([]);
    setApproving(true);
    try {
      const payloadRecipients = editableRecipients.map((r) => ({
        rollNo: r.rollNo,
        renderedText: r.renderedText,
      }));
      const res = await apiRequest('/api/messages/approve', {
        method: 'POST',
        body: JSON.stringify({
          draftId: previewData.draft.id,
          recipients: payloadRecipients,
        }),
      });
      setApprovedHash(res.contentHash);
      setDataFingerprint(res.dataFingerprint);
      setApprovedSignature(buildClientSignature(editableRecipients));
    } catch (err) {
      setErrorMsg(err.message);
    } finally {
      setApproving(false);
    }
  }

  async function handleSendBatch() {
    if (needsReapproval || editableRecipients.length === 0 || sending) return;
    setErrorMsg('');
    setLeakList([]);
    setSending(true);
    try {
      const payloadRecipients = editableRecipients.map((r) => ({
        rollNo: r.rollNo,
        renderedText: r.renderedText,
      }));
      const res = await apiRequest('/api/messages/send', {
        method: 'POST',
        body: JSON.stringify({
          draftId: previewData.draft.id,
          contentHash: approvedHash,
          dataFingerprint,
          recipients: payloadRecipients,
        }),
      });
      setSendResult(res);
      if (onBatchSent) {
        await onBatchSent();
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
      aria-label="Send approval preview"
      className="bg-white border-2 border-blue-700/80 rounded-xl overflow-hidden"
    >
      <div className="p-5 sm:p-6 border-b border-slate-200 flex flex-col sm:flex-row sm:items-start justify-between gap-3 bg-blue-50/40">
        <div>
          <div className="text-xs font-mono uppercase tracking-wider text-blue-800 font-semibold">
            Review &amp; Send
          </div>
          <h2 className="text-lg font-bold text-slate-900 mt-1">
            {previewData.promptQuestion || 'Can I send this?'}
          </h2>
          <p className="text-sm text-slate-600 mt-0.5">
            Draft: <span className="font-semibold text-slate-900">{previewData.draft.title}</span>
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
            aria-label="Close preview"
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
            {editableRecipients.length}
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
          <div role="status" className="p-3.5 text-sm text-emerald-900 bg-emerald-50 border border-emerald-200 rounded-lg flex items-center gap-2">
            <CheckCircle2 className="w-4 h-4 shrink-0" aria-hidden="true" />
            <span>
              {sendResult.deduplicated
                ? 'Already sent for this exact recipient list and wording.'
                : `Processed messages for ${sendResult.sends.length} parent(s) (${sendResult.batch.status}).`}
            </span>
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

      {editableRecipients.length === 0 ? (
        <div className="px-6 pb-6">
          <div className="py-8 text-center border border-dashed border-slate-300 rounded-lg text-sm text-slate-600">
            No eligible recipients remain for this batch.
          </div>
        </div>
      ) : (
        <div className="divide-y divide-slate-200 border-t border-slate-200">
          {editableRecipients.map((rec) => (
            <div key={rec.rollNo} className="p-4 sm:px-6 space-y-2 hover:bg-slate-50/50 transition-colors">
              <div className="flex flex-wrap items-center justify-between gap-2">
                <div className="text-xs text-slate-700">
                  <span className="font-mono font-semibold text-slate-900">{rec.rollNo}</span>
                  {' · '}
                  <span className="font-medium text-slate-900">{rec.studentName}</span>
                  {' · Parent: '}
                  <span>{rec.parentName || '—'}</span>
                  {' · Phone: '}
                  <span className="font-mono tabular-nums text-slate-900">{rec.parentPhone}</span>
                </div>
                <button
                  type="button"
                  onClick={() => handleRemoveRecipient(rec.rollNo)}
                  aria-label={`Remove ${rec.rollNo} from send batch`}
                  className="text-xs text-red-700 hover:text-red-900 inline-flex items-center gap-1 cursor-pointer"
                >
                  <Trash2 className="w-3.5 h-3.5" aria-hidden="true" />
                  <span>Remove</span>
                </button>
              </div>
              <label htmlFor={`preview-msg-${rec.rollNo}`} className="sr-only">
                Final message for {rec.rollNo}
              </label>
              <textarea
                id={`preview-msg-${rec.rollNo}`}
                rows={2}
                value={rec.renderedText}
                onChange={(e) => handleEditMessage(rec.rollNo, e.target.value)}
                className="w-full px-3 py-2 text-sm border border-slate-300 rounded-lg bg-white focus:outline-none focus:ring-2 focus:ring-blue-700"
              />
            </div>
          ))}
        </div>
      )}

      <div className="p-5 sm:px-6 border-t border-slate-200 bg-slate-50/80 flex flex-wrap items-center justify-between gap-3">
        <div className="text-xs text-slate-600">
          {needsReapproval
            ? 'Wording or recipient list changed. Confirm updated preview before sending.'
            : 'Privacy, consent, and opt-out checks run automatically before sending.'}
        </div>
        <div className="flex flex-wrap items-center gap-2">
          {needsReapproval && editableRecipients.length > 0 && (
            <button
              type="button"
              disabled={approving}
              onClick={handleApproveUpdated}
              className="px-4 py-2 text-xs font-semibold text-amber-950 bg-amber-200 hover:bg-amber-300 rounded-lg cursor-pointer disabled:opacity-50"
            >
              {approving ? 'Confirming...' : 'Confirm Updated Preview'}
            </button>
          )}
          <button
            type="button"
            disabled={needsReapproval || editableRecipients.length === 0 || sending || Boolean(sendResult)}
            onClick={handleSendBatch}
            className="px-4 py-2 text-xs font-semibold text-white bg-blue-800 hover:bg-blue-900 disabled:opacity-50 rounded-lg inline-flex items-center gap-2 cursor-pointer"
          >
            <Send className="w-3.5 h-3.5" aria-hidden="true" />
            <span>{sending ? 'Sending...' : sendResult ? 'Sent' : 'Send Messages'}</span>
          </button>
        </div>
      </div>
    </section>
  );
}

function getStatusClass(status) {
  if (status === 'delivered' || status === 'read' || status === 'dry_run_sent') {
    return 'text-emerald-700';
  }
  if (status === 'failed' || status === 'blocked_leak') {
    return 'text-red-700';
  }
  if (status === 'partial_failed') {
    return 'text-amber-700';
  }
  return 'text-blue-800';
}

export function SendBatchHistory({ batches, onRefreshBatches }) {
  const [refreshing, setRefreshing] = useState(false);
  const [retryDraft, setRetryDraft] = useState(null);
  const [retryText, setRetryText] = useState('');
  const [retryLoadingId, setRetryLoadingId] = useState(null);
  const [retrySending, setRetrySending] = useState(false);
  const [retryError, setRetryError] = useState('');
  const [retryNotice, setRetryNotice] = useState('');

  const retryNeedsReapprove =
    retryDraft && retryText.trim() !== retryDraft.approvedText.trim();

  async function handleRefreshClick() {
    if (!onRefreshBatches) return;
    setRefreshing(true);
    try {
      await onRefreshBatches();
    } finally {
      setRefreshing(false);
    }
  }

  async function handleOpenRetry(sendRow) {
    setRetryError('');
    setRetryNotice('');
    setRetryLoadingId(sendRow.id);
    try {
      const res = await apiRequest(`/api/messages/sends/${sendRow.id}/retry-approve`, {
        method: 'POST',
        body: JSON.stringify({}),
      });
      setRetryDraft({
        ...res,
        approvedText: res.renderedText,
      });
      setRetryText(res.renderedText);
    } catch (err) {
      setRetryError(err.message);
    } finally {
      setRetryLoadingId(null);
    }
  }

  async function handleApproveUpdatedRetry() {
    if (!retryDraft || !retryText.trim()) return;
    setRetryError('');
    setRetryLoadingId(retryDraft.sendId);
    try {
      const res = await apiRequest(`/api/messages/sends/${retryDraft.sendId}/retry-approve`, {
        method: 'POST',
        body: JSON.stringify({ renderedText: retryText }),
      });
      setRetryDraft({
        ...res,
        approvedText: res.renderedText,
      });
      setRetryText(res.renderedText);
    } catch (err) {
      setRetryError(err.message);
    } finally {
      setRetryLoadingId(null);
    }
  }

  async function handleSendRetry() {
    if (!retryDraft || retryNeedsReapprove || retrySending) return;
    setRetryError('');
    setRetryNotice('');
    setRetrySending(true);
    try {
      const res = await apiRequest(`/api/messages/sends/${retryDraft.sendId}/retry`, {
        method: 'POST',
        body: JSON.stringify({
          contentHash: retryDraft.contentHash,
          dataFingerprint: retryDraft.dataFingerprint,
          renderedText: retryText,
        }),
      });
      setRetryNotice(
        res.ok
          ? `Retry succeeded for ${retryDraft.rollNo} (${res.send.status}).`
          : `Retry failed for ${retryDraft.rollNo}: ${res.send.error_message || 'Delivery error'}`
      );
      setRetryDraft(null);
      if (onRefreshBatches) {
        await onRefreshBatches();
      }
    } catch (err) {
      setRetryError(err.message);
    } finally {
      setRetrySending(false);
    }
  }

  return (
    <div className="divide-y divide-slate-200">
      <div className="p-5 sm:p-6 flex flex-col sm:flex-row sm:items-center justify-between gap-3">
        <div>
          <h3 className="text-base font-semibold text-slate-900">Sent Message History</h3>
          <p className="text-sm text-slate-600 mt-0.5">
            Delivery statuses and manual retry options for sent parent updates.
          </p>
        </div>
        {onRefreshBatches && (
          <button
            type="button"
            disabled={refreshing}
            onClick={handleRefreshClick}
            className="px-3.5 py-2 text-xs font-medium text-slate-700 bg-white border border-slate-300 hover:bg-slate-100 rounded-lg inline-flex items-center gap-1.5 whitespace-nowrap shrink-0 cursor-pointer disabled:opacity-50"
          >
            <RefreshCw className="w-3.5 h-3.5" aria-hidden="true" />
            <span>{refreshing ? 'Refreshing...' : 'Refresh Statuses'}</span>
          </button>
        )}
      </div>

      {(retryError || retryNotice || retryDraft) && (
        <div className="p-5 sm:p-6 space-y-4">
          {retryError && (
            <div role="alert" className="p-3 text-xs text-red-800 bg-red-50 border border-red-200 rounded-lg">
              {retryError}
            </div>
          )}
          {retryNotice && (
            <div role="status" className="p-3 text-xs text-emerald-900 bg-emerald-50 border border-emerald-200 rounded-lg">
              {retryNotice}
            </div>
          )}

          {retryDraft && (
            <div className="p-4 border border-amber-300 bg-amber-50/80 rounded-lg space-y-3">
              <div className="flex items-start justify-between gap-2">
                <div>
                  <div className="text-xs font-mono font-semibold text-amber-900 uppercase">
                    Manual Retry Approval (Max 1 Retry)
                  </div>
                  <div className="text-sm font-semibold text-slate-900 mt-0.5">
                    {retryDraft.promptQuestion || 'Can I retry sending this message?'}
                  </div>
                  <div className="text-xs text-slate-700 mt-0.5">
                    <span className="font-mono font-semibold">{retryDraft.rollNo}</span> ·{' '}
                    {retryDraft.studentName} · Phone:{' '}
                    <span className="font-mono tabular-nums">{retryDraft.parentPhone}</span>
                  </div>
                </div>
                <button
                  type="button"
                  onClick={() => setRetryDraft(null)}
                  aria-label="Cancel retry"
                  className="p-1 text-slate-500 hover:text-slate-900 cursor-pointer"
                >
                  <X className="w-4 h-4" aria-hidden="true" />
                </button>
              </div>

              <label htmlFor="retry-msg-input" className="sr-only">
                Retry message text
              </label>
              <textarea
                id="retry-msg-input"
                rows={2}
                value={retryText}
                onChange={(e) => setRetryText(e.target.value)}
                className="w-full px-3 py-2 text-sm bg-white border border-slate-300 rounded-lg"
              />

              <div className="flex flex-wrap items-center justify-end gap-2">
                {retryNeedsReapprove && (
                  <button
                    type="button"
                    disabled={retryLoadingId === retryDraft.sendId || !retryText.trim()}
                    onClick={handleApproveUpdatedRetry}
                    className="px-3.5 py-1.5 text-xs font-semibold text-amber-950 bg-amber-200 hover:bg-amber-300 rounded-lg cursor-pointer disabled:opacity-50"
                  >
                    Approve Updated Retry
                  </button>
                )}
                <button
                  type="button"
                  disabled={retryNeedsReapprove || retrySending || !retryText.trim()}
                  onClick={handleSendRetry}
                  className="px-4 py-1.5 text-xs font-semibold text-white bg-blue-800 hover:bg-blue-900 disabled:opacity-50 rounded-lg cursor-pointer"
                >
                  {retrySending ? 'Retrying...' : 'Send Retry Once'}
                </button>
              </div>
            </div>
          )}
        </div>
      )}

      {batches.length === 0 ? (
        <div className="p-10 text-center">
          <p className="text-sm font-medium text-slate-700">No message batches sent yet.</p>
        </div>
      ) : (
        batches.map((batch) => (
          <div key={batch.id} className="space-y-3">
            <div className="px-5 sm:px-6 pt-5 flex flex-wrap items-center justify-between gap-2 text-xs">
              <div className="text-sm font-semibold text-slate-900">{batch.title}</div>
              <div className="flex items-center gap-3 font-mono tabular-nums text-slate-600">
                <span className={`font-semibold ${getStatusClass(batch.status)}`}>
                  {batch.status}
                </span>
                <span>{batch.recipient_count} recipient(s)</span>
                <span>{batch.created_at}</span>
              </div>
            </div>

            {batch.sends?.length > 0 && (
              <div className="overflow-x-auto pb-2">
                <table className="w-full text-left border-collapse text-xs">
                  <thead>
                    <tr className="bg-slate-50 border-y border-slate-200 text-slate-600">
                      <th className="py-2 px-5">Roll No</th>
                      <th className="py-2 px-3">Masked Phone</th>
                      <th className="py-2 px-3">Status</th>
                      <th className="py-2 px-3">Rendered Message &amp; Details</th>
                      <th className="py-2 px-5 text-right">Action</th>
                    </tr>
                  </thead>
                  <tbody className="divide-y divide-slate-200">
                    {batch.sends.map((s) => (
                      <tr key={s.id} className="hover:bg-slate-50/70">
                        <td className="py-2.5 px-5 font-mono font-semibold text-slate-900 whitespace-nowrap">
                          {s.roll_no}
                        </td>
                        <td className="py-2.5 px-3 font-mono tabular-nums text-slate-600 whitespace-nowrap">
                          {s.parent_phone_masked}
                        </td>
                        <td className={`py-2.5 px-3 font-mono font-semibold whitespace-nowrap ${getStatusClass(s.status)}`}>
                          {s.status}
                        </td>
                        <td className="py-2.5 px-3 text-slate-700">
                          <div>{s.rendered_message}</div>
                          {s.error_message && (
                            <div className="text-red-700 mt-0.5 font-medium">{s.error_message}</div>
                          )}
                        </td>
                        <td className="py-2.5 px-5 text-right whitespace-nowrap">
                          {s.status === 'failed' && (s.retry_count || 0) < 1 ? (
                            <button
                              type="button"
                              disabled={retryLoadingId === s.id}
                              onClick={() => handleOpenRetry(s)}
                              className="px-2.5 py-1 text-xs font-medium text-blue-900 bg-blue-50 border border-blue-200 hover:bg-blue-100 rounded-md cursor-pointer disabled:opacity-50"
                            >
                              {retryLoadingId === s.id ? 'Loading...' : 'Retry Once'}
                            </button>
                          ) : (s.retry_count || 0) >= 1 ? (
                            <span className="text-slate-500 font-mono">Retry 1/1</span>
                          ) : (
                            <span className="text-slate-400">—</span>
                          )}
                        </td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            )}
          </div>
        ))
      )}
    </div>
  );
}
