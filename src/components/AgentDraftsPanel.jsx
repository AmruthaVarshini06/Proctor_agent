import { useEffect, useState } from 'react';
import {
  BarChart3,
  Eye,
  Languages,
  Lock,
  MessageSquarePlus,
  SendHorizontal,
  Trash2,
  Vote,
} from 'lucide-react';
import { apiRequest } from '../api/client.js';
import MessagePreviewSection, { SendBatchHistory } from './MessagePreviewSection.jsx';
import { PollPreviewPanel, PollResultsPanel } from './PollPreviewAndResults.jsx';

const FILTER_OPTIONS = [
  { value: 'all', label: 'All allotted students' },
  { value: 'fee_due', label: 'Parents with fee dues' },
  { value: 'low_attendance', label: 'Low attendance (< 75%)' },
  { value: 'course_pending', label: 'Course registration pending' },
];

export default function AgentDraftsPanel({ dryRun = true, onDraftsChanged }) {
  const [sectionTab, setSectionTab] = useState('messages');
  const [taskInput, setTaskInput] = useState('');
  const [runningAgent, setRunningAgent] = useState(false);
  const [agentReply, setAgentReply] = useState(null);
  const [agentError, setAgentError] = useState('');

  const [placeholders, setPlaceholders] = useState([]);
  const [messages, setMessages] = useState([]);
  const [polls, setPolls] = useState([]);
  const [loading, setLoading] = useState(true);

  const [showNewMessage, setShowNewMessage] = useState(false);
  const [newMsgTitle, setNewMsgTitle] = useState('');
  const [newMsgFilter, setNewMsgFilter] = useState('all');
  const [newMsgTemplate, setNewMsgTemplate] = useState('');

  const [showNewPoll, setShowNewPoll] = useState(false);
  const [newPollQuestion, setNewPollQuestion] = useState('');
  const [newPollFilter, setNewPollFilter] = useState('all');
  const [newPollOptions, setNewPollOptions] = useState(['Yes', 'No']);

  const [draftEdits, setDraftEdits] = useState({});
  const [pollEdits, setPollEdits] = useState({});
  const [actionError, setActionError] = useState('');
  const [actionNotice, setActionNotice] = useState('');
  const [translatingId, setTranslatingId] = useState(null);

  const [batches, setBatches] = useState([]);
  const [previewData, setPreviewData] = useState(null);
  const [previewKey, setPreviewKey] = useState(0);
  const [previewingId, setPreviewingId] = useState(null);
  const [lastPreviewOpts, setLastPreviewOpts] = useState(null);

  const [pollPreviewData, setPollPreviewData] = useState(null);
  const [pollPreviewKey, setPollPreviewKey] = useState(0);
  const [previewingPollId, setPreviewingPollId] = useState(null);
  const [lastPreviewPoll, setLastPreviewPoll] = useState(null);
  const [activeResultsPollId, setActiveResultsPollId] = useState(null);

  async function loadDrafts({ silent = true } = {}) {
    if (!silent) setLoading(true);
    try {
      const [data, batchRes] = await Promise.all([
        apiRequest('/api/drafts'),
        apiRequest('/api/messages/batches'),
      ]);
      setPlaceholders(data.whitelistedPlaceholders || []);
      setMessages(data.messages || []);
      setPolls(data.polls || []);
      setBatches(batchRes.batches || []);

      const nextDraftEdits = {};
      for (const m of data.messages || []) {
        nextDraftEdits[m.id] = {
          title: m.title,
          templateText: m.template_text,
          recipientFilter: m.recipient_filter || 'all',
          translatedLanguage: m.translated_language || '',
          translatedText: m.translated_text || '',
        };
      }
      setDraftEdits(nextDraftEdits);

      const nextPollEdits = {};
      for (const p of data.polls || []) {
        nextPollEdits[p.id] = {
          question: p.question,
          options: p.options || [],
          recipientFilter: p.recipient_filter || 'all',
        };
      }
      setPollEdits(nextPollEdits);

      return {
        messagesCount: (data.messages || []).length,
        pollsCount: (data.polls || []).length,
      };
    } finally {
      if (!silent) setLoading(false);
    }
  }

  useEffect(() => {
    loadDrafts({ silent: false });
  }, []);

  async function handleRunTask(event) {
    event.preventDefault();
    if (!taskInput.trim()) return;
    setAgentError('');
    setAgentReply(null);
    setActionError('');
    setActionNotice('');
    setRunningAgent(true);

    const prevMsgsCount = messages.length;
    const prevPollsCount = polls.length;

    try {
      const res = await apiRequest('/api/agent/task', {
        method: 'POST',
        body: JSON.stringify({ task: taskInput }),
      });
      setAgentReply(res);
      setTaskInput('');
      const counts = await loadDrafts();
      if (counts) {
        if (counts.pollsCount > prevPollsCount && counts.messagesCount === prevMsgsCount) {
          setSectionTab('polls');
        } else if (counts.messagesCount > prevMsgsCount) {
          setSectionTab('messages');
        }
      }
      if (onDraftsChanged) await onDraftsChanged();
    } catch (err) {
      setAgentError(err.message);
    } finally {
      setRunningAgent(false);
    }
  }

  async function handleCreateManualMessage(event) {
    event.preventDefault();
    setActionError('');
    setActionNotice('');
    try {
      await apiRequest('/api/drafts/messages', {
        method: 'POST',
        body: JSON.stringify({
          title: newMsgTitle,
          templateText: newMsgTemplate,
          recipientFilter: newMsgFilter,
        }),
      });
      setNewMsgTitle('');
      setNewMsgTemplate('');
      setShowNewMessage(false);
      setSectionTab('messages');
      setActionNotice('Message draft saved.');
      await loadDrafts();
      if (onDraftsChanged) await onDraftsChanged();
    } catch (err) {
      setActionError(err.message);
    }
  }

  async function handleSaveMessageDraft(draftId) {
    const edit = draftEdits[draftId];
    if (!edit) return;
    setActionError('');
    setActionNotice('');
    try {
      await apiRequest(`/api/drafts/messages/${draftId}`, {
        method: 'PUT',
        body: JSON.stringify({
          title: edit.title,
          templateText: edit.templateText,
          recipientFilter: edit.recipientFilter,
          translatedLanguage: edit.translatedLanguage,
          translatedText: edit.translatedText,
        }),
      });
      setActionNotice('Message draft updated.');
      await loadDrafts();
      if (onDraftsChanged) await onDraftsChanged();
    } catch (err) {
      setActionError(err.message);
    }
  }

  async function handleTranslateDraft(draftId, targetLanguage) {
    setActionError('');
    setActionNotice('');
    setTranslatingId(draftId);
    try {
      await apiRequest(`/api/drafts/messages/${draftId}/translate`, {
        method: 'POST',
        body: JSON.stringify({ targetLanguage }),
      });
      setActionNotice(`Translated preview to ${targetLanguage} with all placeholders verified.`);
      await loadDrafts();
    } catch (err) {
      setActionError(err.message);
    } finally {
      setTranslatingId(null);
    }
  }

  async function handleDeleteMessageDraft(draftId) {
    setActionError('');
    setActionNotice('');
    await apiRequest(`/api/drafts/messages/${draftId}`, { method: 'DELETE' });
    if (previewData?.draft?.id === draftId) {
      setPreviewData(null);
    }
    await loadDrafts();
    if (onDraftsChanged) await onDraftsChanged();
  }

  async function handleOpenPreview(draft, useTranslated = false) {
    setActionError('');
    setActionNotice('');
    setPreviewingId(draft.id);
    try {
      const edit = draftEdits[draft.id];
      const hasEdits =
        edit &&
        (edit.title !== draft.title ||
          edit.templateText !== draft.template_text ||
          edit.recipientFilter !== (draft.recipient_filter || 'all') ||
          edit.translatedText !== (draft.translated_text || ''));

      if (hasEdits && draft.status !== 'sent' && draft.status !== 'cancelled') {
        await apiRequest(`/api/drafts/messages/${draft.id}`, {
          method: 'PUT',
          body: JSON.stringify({
            title: edit.title,
            templateText: edit.templateText,
            recipientFilter: edit.recipientFilter,
            translatedLanguage: edit.translatedLanguage,
            translatedText: edit.translatedText,
          }),
        });
      }

      const res = await apiRequest('/api/messages/preview', {
        method: 'POST',
        body: JSON.stringify({ draftId: draft.id, useTranslated }),
      });
      setPreviewData(res);
      setLastPreviewOpts({ draft, useTranslated });
      setPreviewKey((k) => k + 1);
      await loadDrafts();
    } catch (err) {
      setActionError(err.message);
    } finally {
      setPreviewingId(null);
    }
  }

  async function handleRefreshPreview() {
    if (!lastPreviewOpts) return;
    await handleOpenPreview(lastPreviewOpts.draft, lastPreviewOpts.useTranslated);
  }

  async function handleBatchSent() {
    await loadDrafts();
    if (onDraftsChanged) await onDraftsChanged();
  }

  async function handleCreateManualPoll(event) {
    event.preventDefault();
    setActionError('');
    setActionNotice('');
    try {
      await apiRequest('/api/drafts/polls', {
        method: 'POST',
        body: JSON.stringify({
          question: newPollQuestion,
          options: newPollOptions,
          recipientFilter: newPollFilter,
        }),
      });
      setNewPollQuestion('');
      setNewPollOptions(['Yes', 'No']);
      setShowNewPoll(false);
      setSectionTab('polls');
      setActionNotice('Poll draft saved.');
      await loadDrafts();
      if (onDraftsChanged) await onDraftsChanged();
    } catch (err) {
      setActionError(err.message);
    }
  }

  async function handleSavePollDraft(pollId) {
    const edit = pollEdits[pollId];
    if (!edit) return;
    setActionError('');
    setActionNotice('');
    try {
      await apiRequest(`/api/drafts/polls/${pollId}`, {
        method: 'PUT',
        body: JSON.stringify({
          question: edit.question,
          options: edit.options,
          recipientFilter: edit.recipientFilter,
        }),
      });
      setActionNotice('Poll draft updated.');
      await loadDrafts();
      if (onDraftsChanged) await onDraftsChanged();
    } catch (err) {
      setActionError(err.message);
    }
  }

  async function handleDeletePollDraft(pollId) {
    setActionError('');
    setActionNotice('');
    await apiRequest(`/api/drafts/polls/${pollId}`, { method: 'DELETE' });
    if (pollPreviewData?.poll?.id === pollId) {
      setPollPreviewData(null);
    }
    if (activeResultsPollId === pollId) {
      setActiveResultsPollId(null);
    }
    await loadDrafts();
    if (onDraftsChanged) await onDraftsChanged();
  }

  async function handleOpenPollPreview(poll) {
    setActionError('');
    setActionNotice('');
    setPreviewingPollId(poll.id);
    try {
      const edit = pollEdits[poll.id];
      const existingOpts = JSON.stringify(poll.options || []);
      const editedOpts = JSON.stringify(edit?.options || []);
      const hasEdits =
        edit &&
        (edit.question !== poll.question ||
          editedOpts !== existingOpts ||
          edit.recipientFilter !== (poll.recipient_filter || 'all'));

      if (hasEdits && poll.status === 'draft') {
        await apiRequest(`/api/drafts/polls/${poll.id}`, {
          method: 'PUT',
          body: JSON.stringify({
            question: edit.question,
            options: edit.options,
            recipientFilter: edit.recipientFilter,
          }),
        });
      }

      const res = await apiRequest(`/api/polls/${poll.id}/preview`, {
        method: 'POST',
      });
      setPollPreviewData(res);
      setLastPreviewPoll(poll);
      setPollPreviewKey((k) => k + 1);
      setActiveResultsPollId(null);
      await loadDrafts();
    } catch (err) {
      setActionError(err.message);
    } finally {
      setPreviewingPollId(null);
    }
  }

  async function handleRefreshPollPreview() {
    if (!lastPreviewPoll) return;
    await handleOpenPollPreview(lastPreviewPoll);
  }

  async function handlePollSent() {
    await loadDrafts();
    if (onDraftsChanged) await onDraftsChanged();
  }

  async function handleClosePoll(pollId) {
    setActionError('');
    setActionNotice('');
    try {
      await apiRequest(`/api/polls/${pollId}/close`, { method: 'POST' });
      setActionNotice('Poll closed. Late replies will be flagged automatically.');
      await loadDrafts();
      if (onDraftsChanged) await onDraftsChanged();
    } catch (err) {
      setActionError(err.message);
    }
  }

  function updateDraftField(id, field, value) {
    setDraftEdits((prev) => ({
      ...prev,
      [id]: { ...(prev[id] || {}), [field]: value },
    }));
  }

  function updatePollField(id, field, value) {
    setPollEdits((prev) => ({
      ...prev,
      [id]: { ...(prev[id] || {}), [field]: value },
    }));
  }

  function appendPlaceholderToNewMessage(token) {
    setNewMsgTemplate((prev) => {
      const spacer = prev && !prev.endsWith(' ') ? ' ' : '';
      return `${prev}${spacer}{${token}}`;
    });
  }

  function appendPlaceholderToDraft(draftId, currentText, token) {
    const spacer = currentText && !currentText.endsWith(' ') ? ' ' : '';
    updateDraftField(draftId, 'templateText', `${currentText}${spacer}{${token}}`);
  }

  return (
    <div className="space-y-6">
      {/* Draft Assistant */}
      <section className="bg-white border border-slate-200 rounded-xl p-5 sm:p-6 space-y-4">
        <div>
          <h2 className="text-base font-semibold text-slate-900">Draft Assistant</h2>
          <p className="text-sm text-slate-600 mt-0.5">
            Describe a parent update or poll to create a draft for your review.
          </p>
        </div>

        <form onSubmit={handleRunTask} className="flex flex-col sm:flex-row gap-2.5">
          <label htmlFor="agent-task-input" className="sr-only">
            Describe task
          </label>
          <input
            id="agent-task-input"
            type="text"
            value={taskInput}
            onChange={(e) => setTaskInput(e.target.value)}
            placeholder="e.g. Send mid-2 marks to all parents, or Create a poll on student behaviour"
            className="flex-1 px-3.5 py-2.5 text-sm bg-white border border-slate-300 rounded-lg focus:outline-none focus:ring-2 focus:ring-blue-700"
          />
          <button
            type="submit"
            disabled={runningAgent || !taskInput.trim()}
            className="px-4 py-2.5 text-sm font-semibold text-white bg-blue-800 hover:bg-blue-900 disabled:opacity-50 rounded-lg inline-flex items-center justify-center gap-2 whitespace-nowrap shrink-0 cursor-pointer"
          >
            <SendHorizontal className="w-4 h-4 shrink-0" aria-hidden="true" />
            <span>{runningAgent ? 'Drafting...' : 'Create Draft'}</span>
          </button>
        </form>

        <div className="flex flex-wrap items-center gap-2 text-xs text-slate-600">
          <span className="font-medium text-slate-500">Quick prompts:</span>
          {[
            'Send mid-2 marks to all parents',
            'Remind parents with fee dues',
            'Create a poll on student behaviour',
          ].map((preset) => (
            <button
              key={preset}
              type="button"
              onClick={() => setTaskInput(preset)}
              className="px-2.5 py-1 bg-slate-100 hover:bg-slate-200 text-slate-800 rounded-md border border-slate-200 transition-colors cursor-pointer"
            >
              {preset}
            </button>
          ))}
        </div>

        {agentError && (
          <div role="alert" className="p-3 text-sm text-amber-900 bg-amber-50 border border-amber-200 rounded-lg">
            {agentError} You can still create or edit drafts manually below.
          </div>
        )}

        {agentReply && (
          <div role="status" className="p-3.5 text-sm text-slate-800 bg-slate-50 border border-slate-200 rounded-lg">
            {agentReply.reply}
          </div>
        )}
      </section>

      {actionError && (
        <div role="alert" className="p-3.5 text-sm text-red-800 bg-red-50 border border-red-200 rounded-xl">
          {actionError}
        </div>
      )}
      {actionNotice && (
        <div role="status" className="p-3.5 text-sm text-emerald-900 bg-emerald-50 border border-emerald-200 rounded-xl">
          {actionNotice}
        </div>
      )}

      {/* Spotlight Preview / Results Panels */}
      {previewData && (
        <MessagePreviewSection
          key={previewKey}
          previewData={previewData}
          onClosePreview={() => setPreviewData(null)}
          onRefreshPreview={handleRefreshPreview}
          onBatchSent={handleBatchSent}
        />
      )}

      {pollPreviewData && (
        <PollPreviewPanel
          key={pollPreviewKey}
          previewData={pollPreviewData}
          onClosePreview={() => setPollPreviewData(null)}
          onRefreshPreview={handleRefreshPollPreview}
          onPollSent={handlePollSent}
          onOpenResults={(pollId) => {
            setPollPreviewData(null);
            setActiveResultsPollId(pollId);
          }}
        />
      )}

      {activeResultsPollId && (
        <PollResultsPanel
          pollId={activeResultsPollId}
          dryRun={dryRun}
          onClose={() => setActiveResultsPollId(null)}
          onPollUpdated={handlePollSent}
        />
      )}

      {/* Segmented Messages / Polls / History Workspace */}
      <section className="bg-white border border-slate-200 rounded-xl overflow-hidden">
        <div className="px-5 sm:px-6 py-4 border-b border-slate-200 bg-slate-50/70 flex flex-col sm:flex-row sm:items-center justify-between gap-3">
          <div
            role="tablist"
            aria-label="Communication workspace views"
            className="inline-flex flex-wrap items-center gap-1 p-1 bg-slate-200/70 rounded-lg self-start"
          >
            {[
              { id: 'messages', label: 'Message Drafts', count: messages.length },
              { id: 'polls', label: 'Poll Drafts', count: polls.length },
              { id: 'history', label: 'Sent History', count: batches.length },
            ].map((tab) => {
              const active = sectionTab === tab.id;
              return (
                <button
                  key={tab.id}
                  type="button"
                  role="tab"
                  aria-selected={active}
                  onClick={() => setSectionTab(tab.id)}
                  className={`px-3.5 py-1.5 text-xs font-semibold rounded-md transition-colors inline-flex items-center gap-2 whitespace-nowrap cursor-pointer ${
                    active
                      ? 'bg-white text-slate-900 shadow-xs'
                      : 'text-slate-600 hover:text-slate-900'
                  }`}
                >
                  <span>{tab.label}</span>
                  <span className="font-mono tabular-nums text-slate-400">{tab.count}</span>
                </button>
              );
            })}
          </div>

          {sectionTab === 'messages' && (
            <button
              type="button"
              onClick={() => setShowNewMessage((v) => !v)}
              className="px-3.5 py-2 text-xs font-semibold text-white bg-blue-800 hover:bg-blue-900 rounded-lg inline-flex items-center gap-2 whitespace-nowrap shrink-0 cursor-pointer self-start sm:self-auto"
            >
              <MessageSquarePlus className="w-4 h-4 shrink-0" aria-hidden="true" />
              <span>{showNewMessage ? 'Close Form' : 'New Message Draft'}</span>
            </button>
          )}

          {sectionTab === 'polls' && (
            <button
              type="button"
              onClick={() => setShowNewPoll((v) => !v)}
              className="px-3.5 py-2 text-xs font-semibold text-white bg-blue-800 hover:bg-blue-900 rounded-lg inline-flex items-center gap-2 whitespace-nowrap shrink-0 cursor-pointer self-start sm:self-auto"
            >
              <Vote className="w-4 h-4 shrink-0" aria-hidden="true" />
              <span>{showNewPoll ? 'Close Form' : 'New Poll Draft'}</span>
            </button>
          )}
        </div>

        {/* MESSAGE DRAFTS TAB */}
        {sectionTab === 'messages' && (
          <div>
            {showNewMessage && (
              <form
                onSubmit={handleCreateManualMessage}
                className="p-5 sm:p-6 border-b border-slate-200 bg-slate-50/80 space-y-4"
              >
                <div className="grid grid-cols-1 sm:grid-cols-2 gap-3.5">
                  <div>
                    <label htmlFor="new-msg-title" className="block text-xs font-semibold text-slate-700 mb-1">
                      Draft Title
                    </label>
                    <input
                      id="new-msg-title"
                      type="text"
                      required
                      value={newMsgTitle}
                      onChange={(e) => setNewMsgTitle(e.target.value)}
                      placeholder="Mid-2 Marks Update"
                      className="w-full px-3 py-2 text-sm bg-white border border-slate-300 rounded-lg"
                    />
                  </div>
                  <div>
                    <label htmlFor="new-msg-filter" className="block text-xs font-semibold text-slate-700 mb-1">
                      Recipient Group
                    </label>
                    <select
                      id="new-msg-filter"
                      value={newMsgFilter}
                      onChange={(e) => setNewMsgFilter(e.target.value)}
                      className="w-full px-3 py-2 text-sm bg-white border border-slate-300 rounded-lg"
                    >
                      {FILTER_OPTIONS.map((opt) => (
                        <option key={opt.value} value={opt.value}>
                          {opt.label}
                        </option>
                      ))}
                    </select>
                  </div>
                </div>
                <div>
                  <label htmlFor="new-msg-template" className="block text-xs font-semibold text-slate-700 mb-1">
                    Template Text
                  </label>
                  <textarea
                    id="new-msg-template"
                    rows={3}
                    required
                    value={newMsgTemplate}
                    onChange={(e) => setNewMsgTemplate(e.target.value)}
                    placeholder="{student_name} ({roll_no}) scored {mid2_marks} in Mid-2. Attendance: {attendance}."
                    className="w-full px-3 py-2 text-sm font-mono bg-white border border-slate-300 rounded-lg"
                  />
                  {placeholders.length > 0 && (
                    <div className="flex flex-wrap items-center gap-1.5 mt-2">
                      <span className="text-xs text-slate-500">Insert field:</span>
                      {placeholders.map((p) => (
                        <button
                          key={p}
                          type="button"
                          onClick={() => appendPlaceholderToNewMessage(p)}
                          className="px-2 py-0.5 text-xs font-mono text-slate-700 bg-white border border-slate-300 hover:bg-slate-100 rounded cursor-pointer"
                        >
                          {`{${p}}`}
                        </button>
                      ))}
                    </div>
                  )}
                </div>
                <div className="flex justify-end">
                  <button
                    type="submit"
                    className="px-4 py-2 text-xs font-semibold text-white bg-blue-800 hover:bg-blue-900 rounded-lg cursor-pointer"
                  >
                    Save Message Draft
                  </button>
                </div>
              </form>
            )}

            {loading ? (
              <div className="p-8 text-sm text-slate-500">Loading message drafts...</div>
            ) : messages.length === 0 ? (
              <div className="p-10 text-center space-y-2">
                <p className="text-sm font-medium text-slate-700">No message drafts yet.</p>
                <p className="text-xs text-slate-500">
                  Use the Draft Assistant above or click New Message Draft to compose an update.
                </p>
              </div>
            ) : (
              <div className="divide-y divide-slate-200">
                {messages.map((draft) => {
                  const edit = draftEdits[draft.id] || {};
                  const locked = draft.status === 'cancelled' || draft.status === 'sent';
                  const currentTemplate = edit.templateText ?? draft.template_text;
                  return (
                    <div key={draft.id} className="p-5 sm:p-6 space-y-3.5">
                      <div className="flex flex-wrap items-center justify-between gap-2">
                        <div className="flex items-center gap-2 text-xs">
                          <span className="text-slate-500">Status:</span>
                          <span
                            className={`font-mono font-semibold uppercase ${
                              draft.status === 'cancelled'
                                ? 'text-red-700'
                                : draft.status === 'sent'
                                ? 'text-emerald-700'
                                : 'text-blue-800'
                            }`}
                          >
                            {draft.status}
                          </span>
                        </div>
                        <button
                          type="button"
                          onClick={() => handleDeleteMessageDraft(draft.id)}
                          aria-label={`Delete message draft ${draft.title}`}
                          className="p-1.5 text-slate-400 hover:text-red-700 hover:bg-red-50 rounded-md transition-colors cursor-pointer"
                        >
                          <Trash2 className="w-4 h-4" aria-hidden="true" />
                        </button>
                      </div>

                      <div className="grid grid-cols-1 sm:grid-cols-2 gap-3">
                        <input
                          type="text"
                          disabled={locked}
                          aria-label={`Title for draft ${draft.id}`}
                          value={edit.title ?? draft.title}
                          onChange={(e) => updateDraftField(draft.id, 'title', e.target.value)}
                          className="px-3 py-2 text-sm font-semibold bg-white border border-slate-300 rounded-lg disabled:bg-slate-100"
                        />
                        <select
                          disabled={locked}
                          aria-label={`Recipient group for draft ${draft.id}`}
                          value={edit.recipientFilter ?? draft.recipient_filter}
                          onChange={(e) =>
                            updateDraftField(draft.id, 'recipientFilter', e.target.value)
                          }
                          className="px-3 py-2 text-sm bg-white border border-slate-300 rounded-lg disabled:bg-slate-100"
                        >
                          {FILTER_OPTIONS.map((opt) => (
                            <option key={opt.value} value={opt.value}>
                              {opt.label}
                            </option>
                          ))}
                        </select>
                      </div>

                      <div>
                        <textarea
                          rows={3}
                          disabled={locked}
                          aria-label={`Template text for draft ${draft.id}`}
                          value={currentTemplate}
                          onChange={(e) => updateDraftField(draft.id, 'templateText', e.target.value)}
                          className="w-full px-3 py-2 text-sm font-mono bg-white border border-slate-300 rounded-lg disabled:bg-slate-100"
                        />
                        {!locked && placeholders.length > 0 && (
                          <div className="flex flex-wrap items-center gap-1.5 mt-2">
                            <span className="text-xs text-slate-500">Insert field:</span>
                            {placeholders.map((p) => (
                              <button
                                key={p}
                                type="button"
                                onClick={() =>
                                  appendPlaceholderToDraft(draft.id, currentTemplate, p)
                                }
                                className="px-2 py-0.5 text-xs font-mono text-slate-700 bg-slate-50 border border-slate-200 hover:bg-slate-100 rounded cursor-pointer"
                              >
                                {`{${p}}`}
                              </button>
                            ))}
                          </div>
                        )}
                      </div>

                      {edit.translatedText && (
                        <div className="p-3.5 bg-slate-50 border border-slate-200 rounded-lg space-y-1.5">
                          <div className="text-xs font-semibold text-slate-700">
                            Translation Preview ({edit.translatedLanguage || 'Translated'})
                          </div>
                          <textarea
                            rows={2}
                            disabled={locked}
                            aria-label={`Translated preview for draft ${draft.id}`}
                            value={edit.translatedText}
                            onChange={(e) =>
                              updateDraftField(draft.id, 'translatedText', e.target.value)
                            }
                            className="w-full px-3 py-2 text-sm bg-white border border-slate-300 rounded-md"
                          />
                        </div>
                      )}

                      {!locked && (
                        <div className="flex flex-wrap items-center justify-between gap-3 pt-1">
                          <div className="flex flex-wrap items-center gap-2">
                            <button
                              type="button"
                              disabled={translatingId === draft.id}
                              onClick={() => handleTranslateDraft(draft.id, 'Telugu')}
                              className="px-3 py-1.5 text-xs font-medium text-slate-700 bg-white border border-slate-300 hover:bg-slate-100 rounded-lg inline-flex items-center gap-1.5 cursor-pointer"
                            >
                              <Languages className="w-3.5 h-3.5" aria-hidden="true" />
                              <span>Translate Telugu</span>
                            </button>
                            <button
                              type="button"
                              disabled={translatingId === draft.id}
                              onClick={() => handleTranslateDraft(draft.id, 'Hindi')}
                              className="px-3 py-1.5 text-xs font-medium text-slate-700 bg-white border border-slate-300 hover:bg-slate-100 rounded-lg inline-flex items-center gap-1.5 cursor-pointer"
                            >
                              <Languages className="w-3.5 h-3.5" aria-hidden="true" />
                              <span>Translate Hindi</span>
                            </button>
                          </div>

                          <div className="flex flex-wrap items-center gap-2">
                            <button
                              type="button"
                              onClick={() => handleSaveMessageDraft(draft.id)}
                              className="px-3.5 py-1.5 text-xs font-medium text-slate-700 bg-white border border-slate-300 hover:bg-slate-100 rounded-lg cursor-pointer"
                            >
                              Save Draft
                            </button>
                            {edit.translatedText && (
                              <button
                                type="button"
                                disabled={previewingId === draft.id}
                                onClick={() => handleOpenPreview(draft, true)}
                                className="px-3.5 py-1.5 text-xs font-semibold text-blue-900 bg-blue-50 border border-blue-200 hover:bg-blue-100 rounded-lg inline-flex items-center gap-1.5 cursor-pointer disabled:opacity-50"
                              >
                                <Eye className="w-3.5 h-3.5" aria-hidden="true" />
                                <span>Preview Translation</span>
                              </button>
                            )}
                            <button
                              type="button"
                              disabled={previewingId === draft.id}
                              onClick={() => handleOpenPreview(draft, false)}
                              className="px-4 py-1.5 text-xs font-semibold text-white bg-blue-800 hover:bg-blue-900 rounded-lg inline-flex items-center gap-1.5 cursor-pointer disabled:opacity-50"
                            >
                              <Eye className="w-3.5 h-3.5" aria-hidden="true" />
                              <span>
                                {previewingId === draft.id ? 'Loading...' : 'Preview & Send'}
                              </span>
                            </button>
                          </div>
                        </div>
                      )}
                    </div>
                  );
                })}
              </div>
            )}
          </div>
        )}

        {/* POLL DRAFTS TAB */}
        {sectionTab === 'polls' && (
          <div>
            {showNewPoll && (
              <form
                onSubmit={handleCreateManualPoll}
                className="p-5 sm:p-6 border-b border-slate-200 bg-slate-50/80 space-y-4"
              >
                <div className="grid grid-cols-1 sm:grid-cols-2 gap-3.5">
                  <div>
                    <label htmlFor="new-poll-question" className="block text-xs font-semibold text-slate-700 mb-1">
                      Poll Question
                    </label>
                    <input
                      id="new-poll-question"
                      type="text"
                      required
                      value={newPollQuestion}
                      onChange={(e) => setNewPollQuestion(e.target.value)}
                      placeholder="How is student study progress at home?"
                      className="w-full px-3 py-2 text-sm bg-white border border-slate-300 rounded-lg"
                    />
                  </div>
                  <div>
                    <label htmlFor="new-poll-filter" className="block text-xs font-semibold text-slate-700 mb-1">
                      Recipient Group
                    </label>
                    <select
                      id="new-poll-filter"
                      value={newPollFilter}
                      onChange={(e) => setNewPollFilter(e.target.value)}
                      className="w-full px-3 py-2 text-sm bg-white border border-slate-300 rounded-lg"
                    >
                      {FILTER_OPTIONS.map((opt) => (
                        <option key={opt.value} value={opt.value}>
                          {opt.label}
                        </option>
                      ))}
                    </select>
                  </div>
                </div>

                <div className="space-y-2">
                  <div className="text-xs font-semibold text-slate-700">
                    Options (2–10 options, max 20 characters each)
                  </div>
                  {newPollOptions.map((opt, idx) => (
                    <div key={idx} className="flex items-center gap-2">
                      <input
                        type="text"
                        required
                        maxLength={20}
                        value={opt}
                        onChange={(e) =>
                          setNewPollOptions((prev) =>
                            prev.map((o, i) => (i === idx ? e.target.value : o))
                          )
                        }
                        className="flex-1 px-3 py-1.5 text-sm bg-white border border-slate-300 rounded-lg"
                      />
                      <span className="text-xs font-mono tabular-nums text-slate-500 w-12 text-right">
                        {opt.length}/20
                      </span>
                      {newPollOptions.length > 2 && (
                        <button
                          type="button"
                          onClick={() =>
                            setNewPollOptions((prev) => prev.filter((_, i) => i !== idx))
                          }
                          className="text-xs text-red-700 px-2 py-1 cursor-pointer"
                        >
                          Remove
                        </button>
                      )}
                    </div>
                  ))}
                  {newPollOptions.length < 10 && (
                    <button
                      type="button"
                      onClick={() => setNewPollOptions((prev) => [...prev, ''])}
                      className="text-xs font-semibold text-blue-800 hover:underline cursor-pointer"
                    >
                      + Add option
                    </button>
                  )}
                </div>

                <div className="flex justify-end">
                  <button
                    type="submit"
                    className="px-4 py-2 text-xs font-semibold text-white bg-blue-800 hover:bg-blue-900 rounded-lg cursor-pointer"
                  >
                    Save Poll Draft
                  </button>
                </div>
              </form>
            )}

            {loading ? (
              <div className="p-8 text-sm text-slate-500">Loading poll drafts...</div>
            ) : polls.length === 0 ? (
              <div className="p-10 text-center space-y-2">
                <p className="text-sm font-medium text-slate-700">No poll drafts yet.</p>
                <p className="text-xs text-slate-500">
                  Ask the Draft Assistant to create a poll or click New Poll Draft.
                </p>
              </div>
            ) : (
              <div className="divide-y divide-slate-200">
                {polls.map((poll) => {
                  const edit = pollEdits[poll.id] || {
                    question: poll.question,
                    options: poll.options || [],
                    recipientFilter: poll.recipient_filter || 'all',
                  };
                  const locked = poll.status !== 'draft';
                  return (
                    <div key={poll.id} className="p-5 sm:p-6 space-y-3.5">
                      <div className="flex items-center justify-between gap-2">
                        <div className="flex items-center gap-2 text-xs">
                          <span className="text-slate-500">Status:</span>
                          <span
                            className={`font-mono font-semibold uppercase ${
                              poll.status === 'cancelled'
                                ? 'text-red-700'
                                : poll.status === 'sent'
                                ? 'text-emerald-700'
                                : poll.status === 'closed'
                                ? 'text-slate-700'
                                : 'text-blue-800'
                            }`}
                          >
                            {poll.status}
                          </span>
                        </div>
                        <button
                          type="button"
                          onClick={() => handleDeletePollDraft(poll.id)}
                          aria-label={`Delete poll ${poll.question}`}
                          className="p-1.5 text-slate-400 hover:text-red-700 hover:bg-red-50 rounded-md transition-colors cursor-pointer"
                        >
                          <Trash2 className="w-4 h-4" aria-hidden="true" />
                        </button>
                      </div>

                      <input
                        type="text"
                        disabled={locked}
                        aria-label={`Question for poll ${poll.id}`}
                        value={edit.question}
                        onChange={(e) => updatePollField(poll.id, 'question', e.target.value)}
                        className="w-full px-3 py-2 text-sm font-semibold bg-white border border-slate-300 rounded-lg disabled:bg-slate-100"
                      />

                      <div className="grid grid-cols-1 sm:grid-cols-2 gap-2.5">
                        {(edit.options || []).map((opt, idx) => (
                          <div key={idx} className="flex items-center gap-2">
                            <input
                              type="text"
                              disabled={locked}
                              maxLength={20}
                              aria-label={`Poll ${poll.id} option ${idx + 1}`}
                              value={opt}
                              onChange={(e) => {
                                const nextOpts = edit.options.map((o, i) =>
                                  i === idx ? e.target.value : o
                                );
                                updatePollField(poll.id, 'options', nextOpts);
                              }}
                              className="flex-1 px-3 py-1.5 text-sm bg-white border border-slate-300 rounded-lg disabled:bg-slate-100"
                            />
                            <span className="text-xs font-mono tabular-nums text-slate-500 w-12 text-right">
                              {opt.length}/20
                            </span>
                          </div>
                        ))}
                      </div>

                      {!locked ? (
                        <div className="flex flex-wrap items-center justify-end gap-2 pt-1">
                          <button
                            type="button"
                            onClick={() => handleSavePollDraft(poll.id)}
                            className="px-3.5 py-1.5 text-xs font-medium text-slate-700 bg-white border border-slate-300 hover:bg-slate-100 rounded-lg cursor-pointer"
                          >
                            Save Poll
                          </button>
                          <button
                            type="button"
                            disabled={previewingPollId === poll.id}
                            onClick={() => handleOpenPollPreview(poll)}
                            className="px-4 py-1.5 text-xs font-semibold text-white bg-blue-800 hover:bg-blue-900 rounded-lg inline-flex items-center gap-1.5 cursor-pointer disabled:opacity-50"
                          >
                            <Eye className="w-3.5 h-3.5" aria-hidden="true" />
                            <span>
                              {previewingPollId === poll.id ? 'Loading...' : 'Preview & Send Poll'}
                            </span>
                          </button>
                        </div>
                      ) : poll.status === 'sent' || poll.status === 'closed' ? (
                        <div className="flex flex-wrap items-center justify-end gap-2 pt-1">
                          {poll.status === 'sent' && (
                            <button
                              type="button"
                              onClick={() => handleClosePoll(poll.id)}
                              className="px-3.5 py-1.5 text-xs font-semibold text-amber-950 bg-amber-100 border border-amber-300 hover:bg-amber-200 rounded-lg inline-flex items-center gap-1.5 cursor-pointer"
                            >
                              <Lock className="w-3.5 h-3.5" aria-hidden="true" />
                              <span>Close Poll</span>
                            </button>
                          )}
                          <button
                            type="button"
                            onClick={() => {
                              setPollPreviewData(null);
                              setActiveResultsPollId(poll.id);
                            }}
                            className="px-4 py-1.5 text-xs font-semibold text-white bg-blue-800 hover:bg-blue-900 rounded-lg inline-flex items-center gap-1.5 cursor-pointer"
                          >
                            <BarChart3 className="w-3.5 h-3.5" aria-hidden="true" />
                            <span>View Results &amp; Replies</span>
                          </button>
                        </div>
                      ) : null}
                    </div>
                  );
                })}
              </div>
            )}
          </div>
        )}

        {/* SENT HISTORY TAB */}
        {sectionTab === 'history' && (
          <SendBatchHistory batches={batches} onRefreshBatches={handleBatchSent} />
        )}
      </section>
    </div>
  );
}
