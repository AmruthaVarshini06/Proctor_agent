import { useState } from 'react';
import {
  AlertTriangle,
  Check,
  Pencil,
  Plus,
  Trash2,
  X,
} from 'lucide-react';
import { apiRequest } from '../api/client.js';

export default function RollRangePanel({
  proctor,
  ranges,
  unsentDraftsCount,
  unsentPollsCount,
  onDepartmentUpdated,
  onRangesChanged,
}) {
  const [department, setDepartment] = useState(proctor.department || '');
  const [deptStatus, setDeptStatus] = useState({ type: '', text: '' });
  const [savingDept, setSavingDept] = useState(false);

  const [startRoll, setStartRoll] = useState('');
  const [endRoll, setEndRoll] = useState('');
  const [rangeError, setRangeError] = useState('');
  const [rangeNotice, setRangeNotice] = useState('');
  const [savingRange, setSavingRange] = useState(false);

  const [editingId, setEditingId] = useState(null);
  const [editStart, setEditStart] = useState('');
  const [editEnd, setEditEnd] = useState('');

  async function handleDepartmentSave(event) {
    event.preventDefault();
    setDeptStatus({ type: '', text: '' });
    setSavingDept(true);
    try {
      const data = await apiRequest('/api/proctor/department', {
        method: 'PUT',
        body: JSON.stringify({ department }),
      });
      onDepartmentUpdated(data.proctor);
      setDeptStatus({ type: 'success', text: 'Department saved.' });
    } catch (err) {
      setDeptStatus({ type: 'error', text: err.message });
    } finally {
      setSavingDept(false);
    }
  }

  function formatCancellationNote(cancelledDrafts, cancelledPolls) {
    if (!cancelledDrafts && !cancelledPolls) return '';
    return ` Range change cancelled ${cancelledDrafts} unsent draft(s) and ${cancelledPolls} unsent poll(s).`;
  }

  async function handleAddRange(event) {
    event.preventDefault();
    setRangeError('');
    setRangeNotice('');
    setSavingRange(true);

    try {
      const data = await apiRequest('/api/proctor/ranges', {
        method: 'POST',
        body: JSON.stringify({ startRoll, endRoll }),
      });
      setStartRoll('');
      setEndRoll('');
      setRangeNotice(
        `Range added.${formatCancellationNote(data.cancelledDrafts, data.cancelledPolls)}`
      );
      onRangesChanged(data.ranges, data.cancelledDrafts, data.cancelledPolls);
    } catch (err) {
      setRangeError(err.message);
    } finally {
      setSavingRange(false);
    }
  }

  function startEdit(range) {
    setEditingId(range.id);
    setEditStart(range.start_roll);
    setEditEnd(range.end_roll);
    setRangeError('');
    setRangeNotice('');
  }

  async function handleUpdateRange(rangeId) {
    setRangeError('');
    setRangeNotice('');
    try {
      const data = await apiRequest(`/api/proctor/ranges/${rangeId}`, {
        method: 'PUT',
        body: JSON.stringify({ startRoll: editStart, endRoll: editEnd }),
      });
      setEditingId(null);
      setRangeNotice(
        `Range updated.${formatCancellationNote(data.cancelledDrafts, data.cancelledPolls)}`
      );
      onRangesChanged(data.ranges, data.cancelledDrafts, data.cancelledPolls);
    } catch (err) {
      setRangeError(err.message);
    }
  }

  async function handleDeleteRange(range) {
    setRangeError('');
    setRangeNotice('');
    try {
      const data = await apiRequest(`/api/proctor/ranges/${range.id}`, {
        method: 'DELETE',
      });
      setRangeNotice(
        `Removed ${range.start_roll}–${range.end_roll}.${formatCancellationNote(
          data.cancelledDrafts,
          data.cancelledPolls
        )}`
      );
      onRangesChanged(data.ranges, data.cancelledDrafts, data.cancelledPolls);
    } catch (err) {
      setRangeError(err.message);
    }
  }

  return (
    <div className="space-y-6">
      <section className="bg-white border border-slate-200 rounded-xl p-5 sm:p-6">
        <div className="flex flex-col lg:flex-row lg:items-center justify-between gap-4">
          <div className="space-y-1">
            <h2 className="text-base font-semibold text-slate-900">Department Profile</h2>
            <p className="text-sm text-slate-600">
              Appears in outgoing parent messages (e.g. From {proctor.name},{' '}
              {proctor.department || 'Department'}).
            </p>
          </div>

          <form onSubmit={handleDepartmentSave} className="flex flex-wrap items-center gap-2.5">
            <label htmlFor="proctor-department" className="sr-only">
              Department
            </label>
            <input
              id="proctor-department"
              type="text"
              required
              value={department}
              onChange={(e) => setDepartment(e.target.value)}
              placeholder="e.g. Information Technology"
              className="w-full sm:w-64 px-3 py-2 text-sm bg-white border border-slate-300 rounded-lg focus:outline-none focus:ring-2 focus:ring-blue-700"
            />
            <button
              type="submit"
              disabled={savingDept}
              className="px-4 py-2 text-sm font-medium text-white bg-blue-800 hover:bg-blue-900 disabled:opacity-60 rounded-lg transition-colors whitespace-nowrap shrink-0 cursor-pointer"
            >
              {savingDept ? 'Saving...' : 'Save Department'}
            </button>
          </form>
        </div>
        {deptStatus.text && (
          <p
            role={deptStatus.type === 'error' ? 'alert' : 'status'}
            className={`mt-3 text-xs font-medium ${
              deptStatus.type === 'error' ? 'text-red-700' : 'text-emerald-700'
            }`}
          >
            {deptStatus.text}
          </p>
        )}
      </section>

      <section className="bg-white border border-slate-200 rounded-xl overflow-hidden">
        <div className="p-5 sm:p-6 border-b border-slate-200 space-y-5">
          <div className="flex flex-col sm:flex-row sm:items-center justify-between gap-2">
            <div>
              <h2 className="text-base font-semibold text-slate-900">Allotted Roll Ranges</h2>
              <p className="text-sm text-slate-600 mt-0.5">
                Format: exact prefix + 3-digit serial (e.g.{' '}
                <span className="font-mono text-slate-800">24B11IT001</span> to{' '}
                <span className="font-mono text-slate-800">24B11IT030</span>). Multiple prefixes supported.
              </p>
            </div>
            <div className="text-xs font-mono tabular-nums text-slate-500 whitespace-nowrap shrink-0">
              {ranges.length} active {ranges.length === 1 ? 'range' : 'ranges'}
            </div>
          </div>

          {(unsentDraftsCount > 0 || unsentPollsCount > 0) && (
            <div className="flex items-start gap-2.5 p-3.5 text-xs sm:text-sm text-amber-900 bg-amber-50/80 border border-amber-200 rounded-lg">
              <AlertTriangle className="w-4 h-4 text-amber-700 mt-0.5 shrink-0" aria-hidden="true" />
              <span>
                You currently have{' '}
                <strong className="font-mono tabular-nums">{unsentDraftsCount}</strong> unsent draft(s) and{' '}
                <strong className="font-mono tabular-nums">{unsentPollsCount}</strong> unsent poll(s).
                Adding, editing, or deleting a roll range will automatically cancel them.
              </span>
            </div>
          )}

          <form
            onSubmit={handleAddRange}
            className="grid grid-cols-1 sm:grid-cols-12 gap-3 items-end bg-slate-50/80 border border-slate-200 rounded-lg p-4"
          >
            <div className="sm:col-span-4">
              <label htmlFor="start-roll" className="block text-xs font-semibold text-slate-700 mb-1.5">
                Start Roll Number
              </label>
              <input
                id="start-roll"
                type="text"
                required
                value={startRoll}
                onChange={(e) => setStartRoll(e.target.value)}
                placeholder="24B11IT001"
                className="w-full px-3 py-2 text-sm font-mono uppercase bg-white border border-slate-300 rounded-lg focus:outline-none focus:ring-2 focus:ring-blue-700"
              />
            </div>
            <div className="sm:col-span-4">
              <label htmlFor="end-roll" className="block text-xs font-semibold text-slate-700 mb-1.5">
                End Roll Number
              </label>
              <input
                id="end-roll"
                type="text"
                required
                value={endRoll}
                onChange={(e) => setEndRoll(e.target.value)}
                placeholder="24B11IT030"
                className="w-full px-3 py-2 text-sm font-mono uppercase bg-white border border-slate-300 rounded-lg focus:outline-none focus:ring-2 focus:ring-blue-700"
              />
            </div>
            <div className="sm:col-span-4">
              <button
                type="submit"
                disabled={savingRange}
                className="w-full px-4 py-2 text-sm font-semibold text-white bg-blue-800 hover:bg-blue-900 disabled:opacity-60 rounded-lg transition-colors flex items-center justify-center gap-2 whitespace-nowrap cursor-pointer"
              >
                <Plus className="w-4 h-4 shrink-0" aria-hidden="true" />
                <span>{savingRange ? 'Adding...' : 'Add Roll Range'}</span>
              </button>
            </div>
          </form>

          {rangeError && (
            <div role="alert" className="p-3 text-sm text-red-800 bg-red-50 border border-red-200 rounded-lg">
              {rangeError}
            </div>
          )}
          {rangeNotice && (
            <div role="status" className="p-3 text-sm text-emerald-800 bg-emerald-50 border border-emerald-200 rounded-lg">
              {rangeNotice}
            </div>
          )}
        </div>

        {ranges.length === 0 ? (
          <div className="p-10 text-center">
            <p className="text-sm font-semibold text-slate-800">No roll ranges configured yet</p>
            <p className="text-xs text-slate-500 mt-1 max-w-md mx-auto">
              Enter your starting and ending roll numbers above to define which students belong to your workspace.
            </p>
          </div>
        ) : (
          <div className="overflow-x-auto">
            <table className="w-full text-left border-collapse">
              <thead>
                <tr className="bg-slate-50 border-b border-slate-200 text-xs font-semibold text-slate-600">
                  <th className="py-3 px-5">Prefix</th>
                  <th className="py-3 px-4">Start Roll</th>
                  <th className="py-3 px-4">End Roll</th>
                  <th className="py-3 px-4 text-right">Slots</th>
                  <th className="py-3 px-5 text-right">Actions</th>
                </tr>
              </thead>
              <tbody className="divide-y divide-slate-200 text-sm">
                {ranges.map((range) => {
                  const isEditing = editingId === range.id;
                  return (
                    <tr key={range.id} className="hover:bg-slate-50/70 transition-colors">
                      <td className="py-3 px-5 font-mono text-slate-900 font-semibold whitespace-nowrap">
                        {range.prefix}
                      </td>
                      <td className="py-3 px-4 font-mono tabular-nums text-slate-700 whitespace-nowrap">
                        {isEditing ? (
                          <input
                            type="text"
                            aria-label={`Edit start roll for ${range.start_roll}`}
                            value={editStart}
                            onChange={(e) => setEditStart(e.target.value)}
                            onKeyDown={(e) => {
                              if (e.key === 'Escape') setEditingId(null);
                            }}
                            className="w-32 px-2.5 py-1 text-sm font-mono uppercase bg-white border border-slate-300 rounded-md"
                          />
                        ) : (
                          range.start_roll
                        )}
                      </td>
                      <td className="py-3 px-4 font-mono tabular-nums text-slate-700 whitespace-nowrap">
                        {isEditing ? (
                          <input
                            type="text"
                            aria-label={`Edit end roll for ${range.end_roll}`}
                            value={editEnd}
                            onChange={(e) => setEditEnd(e.target.value)}
                            onKeyDown={(e) => {
                              if (e.key === 'Escape') setEditingId(null);
                            }}
                            className="w-32 px-2.5 py-1 text-sm font-mono uppercase bg-white border border-slate-300 rounded-md"
                          />
                        ) : (
                          range.end_roll
                        )}
                      </td>
                      <td className="py-3 px-4 text-right font-mono tabular-nums text-slate-700 whitespace-nowrap">
                        {range.capacity}
                      </td>
                      <td className="py-3 px-5 text-right whitespace-nowrap">
                        {isEditing ? (
                          <div className="inline-flex items-center gap-1.5">
                            <button
                              type="button"
                              onClick={() => handleUpdateRange(range.id)}
                              className="px-2.5 py-1 text-xs font-semibold text-white bg-blue-800 hover:bg-blue-900 rounded-md inline-flex items-center gap-1 cursor-pointer"
                            >
                              <Check className="w-3.5 h-3.5" aria-hidden="true" />
                              <span>Save</span>
                            </button>
                            <button
                              type="button"
                              onClick={() => setEditingId(null)}
                              className="px-2.5 py-1 text-xs font-medium text-slate-700 border border-slate-300 hover:bg-slate-100 rounded-md inline-flex items-center gap-1 cursor-pointer"
                            >
                              <X className="w-3.5 h-3.5" aria-hidden="true" />
                              <span>Cancel</span>
                            </button>
                          </div>
                        ) : (
                          <div className="inline-flex items-center gap-1">
                            <button
                              type="button"
                              onClick={() => startEdit(range)}
                              aria-label={`Edit range ${range.start_roll} to ${range.end_roll}`}
                              className="p-1.5 text-slate-500 hover:text-blue-800 hover:bg-blue-50 rounded-md transition-colors cursor-pointer"
                            >
                              <Pencil className="w-4 h-4" aria-hidden="true" />
                            </button>
                            <button
                              type="button"
                              onClick={() => handleDeleteRange(range)}
                              aria-label={`Remove range ${range.start_roll} to ${range.end_roll}`}
                              className="p-1.5 text-slate-500 hover:text-red-700 hover:bg-red-50 rounded-md transition-colors cursor-pointer"
                            >
                              <Trash2 className="w-4 h-4" aria-hidden="true" />
                            </button>
                          </div>
                        )}
                      </td>
                    </tr>
                  );
                })}
              </tbody>
            </table>
          </div>
        )}
      </section>
    </div>
  );
}
