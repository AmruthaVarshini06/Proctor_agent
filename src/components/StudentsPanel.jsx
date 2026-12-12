import { useMemo, useState } from 'react';
import {
  Ban,
  CheckCircle2,
  Clock,
  FileUp,
  Search,
  UserPlus,
  X,
} from 'lucide-react';
import { apiRequest } from '../api/client.js';

export default function StudentsPanel({
  students,
  outOfRangeCount,
  onStudentSaved,
  onGoToImport,
}) {
  const [query, setQuery] = useState('');
  const [statusFilter, setStatusFilter] = useState('all');
  const [showManualForm, setShowManualForm] = useState(false);

  const [rollNo, setRollNo] = useState('');
  const [name, setName] = useState('');
  const [parentName, setParentName] = useState('');
  const [parentPhone, setParentPhone] = useState('');
  const [consentConfirmed, setConsentConfirmed] = useState(false);
  const [mid1Marks, setMid1Marks] = useState('');
  const [mid2Marks, setMid2Marks] = useState('');
  const [attendance, setAttendance] = useState('');
  const [feeDue, setFeeDue] = useState('');
  const [formError, setFormError] = useState('');
  const [formNotice, setFormNotice] = useState('');
  const [savingManual, setSavingManual] = useState(false);
  const [togglingRoll, setTogglingRoll] = useState('');

  const statusCounts = useMemo(() => {
    let ready = 0;
    let pending = 0;
    let optedOut = 0;
    for (const s of students) {
      if (s.opted_out) optedOut += 1;
      else if (s.consent_confirmed_at && s.parent_phone_masked) ready += 1;
      else pending += 1;
    }
    return { all: students.length, ready, pending, optedOut };
  }, [students]);

  const filtered = useMemo(() => {
    const q = query.trim().toLowerCase();
    return students.filter((student) => {
      if (statusFilter === 'ready') {
        if (student.opted_out || !student.consent_confirmed_at || !student.parent_phone_masked) {
          return false;
        }
      } else if (statusFilter === 'pending') {
        if (student.opted_out || (student.consent_confirmed_at && student.parent_phone_masked)) {
          return false;
        }
      } else if (statusFilter === 'opted_out') {
        if (!student.opted_out) return false;
      }

      if (!q) return true;
      return (
        student.roll_no.toLowerCase().includes(q) ||
        student.name.toLowerCase().includes(q) ||
        String(student.parent_name || '').toLowerCase().includes(q)
      );
    });
  }, [students, statusFilter, query]);

  async function handleToggleOptOut(student) {
    setFormError('');
    setFormNotice('');
    setTogglingRoll(student.roll_no);
    try {
      const nextOptOut = !student.opted_out;
      await apiRequest(`/api/proctor/students/${encodeURIComponent(student.roll_no)}/opt-out`, {
        method: 'POST',
        body: JSON.stringify({ optedOut: nextOptOut }),
      });
      setFormNotice(
        nextOptOut
          ? `Marked ${student.roll_no} parent as opted out.`
          : `Re-enabled messaging for ${student.roll_no}.`
      );
      if (onStudentSaved) {
        await onStudentSaved();
      }
    } catch (err) {
      setFormError(err.message);
    } finally {
      setTogglingRoll('');
    }
  }

  async function handleManualSubmit(event) {
    event.preventDefault();
    setFormError('');
    setFormNotice('');
    setSavingManual(true);

    try {
      const res = await apiRequest('/api/proctor/students', {
        method: 'POST',
        body: JSON.stringify({
          rollNo,
          name,
          parentName,
          parentPhone,
          consentConfirmed,
          mid1Marks,
          mid2Marks,
          attendance,
          feeDue,
        }),
      });
      setFormNotice(`Saved student ${res.rollNo}.`);
      setRollNo('');
      setName('');
      setParentName('');
      setParentPhone('');
      setConsentConfirmed(false);
      setMid1Marks('');
      setMid2Marks('');
      setAttendance('');
      setFeeDue('');
      setShowManualForm(false);
      if (onStudentSaved) {
        await onStudentSaved();
      }
    } catch (err) {
      setFormError(err.message);
    } finally {
      setSavingManual(false);
    }
  }

  return (
    <section className="bg-white border border-slate-200 rounded-xl overflow-hidden">
      <div className="p-5 sm:p-6 border-b border-slate-200 space-y-4">
        <div className="flex flex-col sm:flex-row sm:items-center justify-between gap-4">
          <div>
            <h2 className="text-base font-semibold text-slate-900">Allotted Students</h2>
            <p className="text-sm text-slate-600 mt-0.5">
              Students within your active roll ranges and their parent contact consent status.
            </p>
          </div>

          <button
            type="button"
            onClick={() => {
              setShowManualForm((prev) => !prev);
              setFormError('');
            }}
            className="px-4 py-2 text-xs font-semibold text-white bg-blue-800 hover:bg-blue-900 rounded-lg inline-flex items-center justify-center gap-2 whitespace-nowrap shrink-0 cursor-pointer"
          >
            {showManualForm ? (
              <>
                <X className="w-4 h-4 shrink-0" aria-hidden="true" />
                <span>Close Form</span>
              </>
            ) : (
              <>
                <UserPlus className="w-4 h-4 shrink-0" aria-hidden="true" />
                <span>Add Student</span>
              </>
            )}
          </button>
        </div>

        <div className="flex flex-col md:flex-row md:items-center justify-between gap-3">
          <div
            role="group"
            aria-label="Filter students by messaging status"
            className="grid grid-cols-2 sm:inline-flex items-center gap-1 p-1 bg-slate-100 border border-slate-200 rounded-lg w-full sm:w-auto"
          >
            {[
              { id: 'all', label: 'All', count: statusCounts.all },
              { id: 'ready', label: 'Ready', count: statusCounts.ready },
              { id: 'pending', label: 'Consent Pending', count: statusCounts.pending },
              { id: 'opted_out', label: 'Opted Out', count: statusCounts.optedOut },
            ].map((item) => {
              const active = statusFilter === item.id;
              return (
                <button
                  key={item.id}
                  type="button"
                  onClick={() => setStatusFilter(item.id)}
                  className={`px-3 py-1.5 text-xs font-medium rounded-md inline-flex items-center justify-center sm:justify-start gap-1.5 whitespace-nowrap cursor-pointer ${
                    active
                      ? 'bg-white text-slate-900 shadow-xs'
                      : 'text-slate-600 hover:text-slate-900'
                  }`}
                >
                  <span>{item.label}</span>
                  <span className="font-mono tabular-nums text-slate-400">{item.count}</span>
                </button>
              );
            })}
          </div>

          <div className="relative w-full md:w-72">
            <Search
              className="w-4 h-4 text-slate-400 absolute left-3 top-1/2 -translate-y-1/2 pointer-events-none"
              aria-hidden="true"
            />
            <label htmlFor="student-search" className="sr-only">
              Filter students
            </label>
            <input
              id="student-search"
              type="search"
              value={query}
              onChange={(e) => setQuery(e.target.value)}
              placeholder="Search roll no, student, or parent..."
              className="w-full pl-9 pr-3 py-2 text-sm bg-white border border-slate-300 rounded-lg focus:outline-none focus:ring-2 focus:ring-blue-700"
            />
          </div>
        </div>

        {formNotice && (
          <div role="status" className="p-3 text-sm text-emerald-800 bg-emerald-50 border border-emerald-200 rounded-lg">
            {formNotice}
          </div>
        )}

        {outOfRangeCount > 0 && (
          <div className="p-3 text-xs text-amber-900 bg-amber-50/80 border border-amber-200 rounded-lg">
            <span className="font-mono font-semibold tabular-nums">{outOfRangeCount}</span> stored student record(s) are hidden because they fall outside your current roll ranges.
          </div>
        )}
      </div>

      {showManualForm && (
        <form
          onSubmit={handleManualSubmit}
          className="p-5 sm:p-6 border-b border-slate-200 bg-slate-50/80 space-y-4"
        >
          <div className="flex items-center justify-between gap-2">
            <h3 className="text-sm font-semibold text-slate-900">Manual Student Entry / Update</h3>
            <span className="text-xs text-slate-500">Merges automatically by roll number</span>
          </div>

          <div className="grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-4 gap-3.5">
            <div>
              <label htmlFor="manual-roll" className="block text-xs font-semibold text-slate-700 mb-1">
                Roll Number
              </label>
              <input
                id="manual-roll"
                type="text"
                required
                value={rollNo}
                onChange={(e) => setRollNo(e.target.value)}
                placeholder="24B11IT004"
                className="w-full px-3 py-2 text-sm font-mono uppercase bg-white border border-slate-300 rounded-lg"
              />
            </div>
            <div>
              <label htmlFor="manual-name" className="block text-xs font-semibold text-slate-700 mb-1">
                Student Name
              </label>
              <input
                id="manual-name"
                type="text"
                required
                value={name}
                onChange={(e) => setName(e.target.value)}
                placeholder="Full Name"
                className="w-full px-3 py-2 text-sm bg-white border border-slate-300 rounded-lg"
              />
            </div>
            <div>
              <label htmlFor="manual-parent" className="block text-xs font-semibold text-slate-700 mb-1">
                Parent Name
              </label>
              <input
                id="manual-parent"
                type="text"
                value={parentName}
                onChange={(e) => setParentName(e.target.value)}
                placeholder="Parent / Guardian"
                className="w-full px-3 py-2 text-sm bg-white border border-slate-300 rounded-lg"
              />
            </div>
            <div>
              <label htmlFor="manual-phone" className="block text-xs font-semibold text-slate-700 mb-1">
                Parent Phone
              </label>
              <input
                id="manual-phone"
                type="text"
                value={parentPhone}
                onChange={(e) => setParentPhone(e.target.value)}
                placeholder="+919000000104"
                className="w-full px-3 py-2 text-sm font-mono bg-white border border-slate-300 rounded-lg"
              />
            </div>
            <div>
              <label htmlFor="manual-mid1" className="block text-xs font-semibold text-slate-700 mb-1">
                Mid-1 Marks
              </label>
              <input
                id="manual-mid1"
                type="text"
                value={mid1Marks}
                onChange={(e) => setMid1Marks(e.target.value)}
                placeholder="24/30"
                className="w-full px-3 py-2 text-sm font-mono bg-white border border-slate-300 rounded-lg"
              />
            </div>
            <div>
              <label htmlFor="manual-mid2" className="block text-xs font-semibold text-slate-700 mb-1">
                Mid-2 Marks
              </label>
              <input
                id="manual-mid2"
                type="text"
                value={mid2Marks}
                onChange={(e) => setMid2Marks(e.target.value)}
                placeholder="26/30"
                className="w-full px-3 py-2 text-sm font-mono bg-white border border-slate-300 rounded-lg"
              />
            </div>
            <div>
              <label htmlFor="manual-att" className="block text-xs font-semibold text-slate-700 mb-1">
                Attendance
              </label>
              <input
                id="manual-att"
                type="text"
                value={attendance}
                onChange={(e) => setAttendance(e.target.value)}
                placeholder="90%"
                className="w-full px-3 py-2 text-sm font-mono bg-white border border-slate-300 rounded-lg"
              />
            </div>
            <div>
              <label htmlFor="manual-fee" className="block text-xs font-semibold text-slate-700 mb-1">
                Fee Due
              </label>
              <input
                id="manual-fee"
                type="text"
                value={feeDue}
                onChange={(e) => setFeeDue(e.target.value)}
                placeholder="0"
                className="w-full px-3 py-2 text-sm font-mono bg-white border border-slate-300 rounded-lg"
              />
            </div>
          </div>

          <div className="flex flex-col sm:flex-row sm:items-center justify-between gap-3 pt-1">
            <label className="flex items-start sm:items-center gap-2 text-xs text-slate-700 cursor-pointer">
              <input
                type="checkbox"
                checked={consentConfirmed}
                onChange={(e) => setConsentConfirmed(e.target.checked)}
                className="mt-0.5 sm:mt-0"
              />
              <span>
                Parent confirmed consent to receive WhatsApp updates (required when saving a phone number).
              </span>
            </label>

            <button
              type="submit"
              disabled={savingManual}
              className="px-4 py-2 text-xs font-semibold text-white bg-blue-800 hover:bg-blue-900 disabled:opacity-60 rounded-lg whitespace-nowrap shrink-0 cursor-pointer"
            >
              {savingManual ? 'Saving...' : 'Save Student'}
            </button>
          </div>

          {formError && (
            <div role="alert" className="p-3 text-xs text-red-800 bg-red-50 border border-red-200 rounded-lg">
              {formError}
            </div>
          )}
        </form>
      )}

      {students.length === 0 ? (
        <div className="p-12 text-center space-y-3">
          <p className="text-sm font-semibold text-slate-800">
            No students in your active roll ranges yet
          </p>
          <p className="text-xs text-slate-500 max-w-md mx-auto">
            Upload a student roster file or add an allotted student manually to begin.
          </p>
          <div className="flex flex-wrap items-center justify-center gap-2 pt-1">
            {onGoToImport && (
              <button
                type="button"
                onClick={onGoToImport}
                className="px-4 py-2 text-xs font-semibold text-white bg-blue-800 hover:bg-blue-900 rounded-lg inline-flex items-center gap-1.5 cursor-pointer"
              >
                <FileUp className="w-3.5 h-3.5" aria-hidden="true" />
                <span>Import Student Records</span>
              </button>
            )}
            <button
              type="button"
              onClick={() => setShowManualForm(true)}
              className="px-4 py-2 text-xs font-medium text-slate-700 border border-slate-300 hover:bg-slate-100 rounded-lg inline-flex items-center gap-1.5 cursor-pointer"
            >
              <UserPlus className="w-3.5 h-3.5" aria-hidden="true" />
              <span>Add Manually</span>
            </button>
          </div>
        </div>
      ) : filtered.length === 0 ? (
        <div className="p-10 text-center space-y-2">
          <p className="text-sm font-medium text-slate-700">
            No students match the current filter{query ? ` for "${query}"` : ''}.
          </p>
          <button
            type="button"
            onClick={() => {
              setQuery('');
              setStatusFilter('all');
            }}
            className="text-xs font-semibold text-blue-800 hover:underline cursor-pointer"
          >
            Reset filters
          </button>
        </div>
      ) : (
        <div className="overflow-x-auto">
          <table className="w-full text-left border-collapse">
            <thead>
              <tr className="bg-slate-50 border-b border-slate-200 text-xs font-semibold text-slate-600">
                <th className="py-3 px-5">Roll No</th>
                <th className="py-3 px-4">Student</th>
                <th className="py-3 px-4">Parent &amp; Masked Phone</th>
                <th className="py-3 px-4">Messaging Status</th>
                <th className="py-3 px-4 text-right">Mid-2</th>
                <th className="py-3 px-4 text-right">Attendance</th>
                <th className="py-3 px-4 text-right">Fee Due</th>
                <th className="py-3 px-5 text-right">Opt-Out</th>
              </tr>
            </thead>
            <tbody className="divide-y divide-slate-200 text-sm">
              {filtered.map((student) => (
                <tr key={student.id} className="hover:bg-slate-50/70 transition-colors">
                  <td className="py-3 px-5 font-mono tabular-nums font-semibold text-slate-900 whitespace-nowrap">
                    {student.roll_no}
                  </td>
                  <td className="py-3 px-4 font-medium text-slate-900 whitespace-nowrap">
                    {student.name}
                  </td>
                  <td className="py-3 px-4 text-slate-700">
                    <div className="text-sm text-slate-800">{student.parent_name || '—'}</div>
                    <div className="text-xs font-mono text-slate-500 tabular-nums">
                      {student.parent_phone_masked || 'No phone'}
                    </div>
                  </td>
                  <td className="py-3 px-4 text-xs whitespace-nowrap">
                    {student.opted_out ? (
                      <span className="inline-flex items-center gap-1.5 text-red-700 font-semibold">
                        <Ban className="w-3.5 h-3.5 shrink-0" aria-hidden="true" />
                        <span>Opted out</span>
                      </span>
                    ) : student.consent_confirmed_at && student.parent_phone_masked ? (
                      <span className="inline-flex items-center gap-1.5 text-emerald-700 font-semibold">
                        <CheckCircle2 className="w-3.5 h-3.5 shrink-0" aria-hidden="true" />
                        <span>Consent confirmed</span>
                      </span>
                    ) : (
                      <span className="inline-flex items-center gap-1.5 text-amber-700 font-semibold">
                        <Clock className="w-3.5 h-3.5 shrink-0" aria-hidden="true" />
                        <span>Consent pending</span>
                      </span>
                    )}
                  </td>
                  <td className="py-3 px-4 text-right font-mono tabular-nums text-slate-700 whitespace-nowrap">
                    {student.mid2_marks || '—'}
                  </td>
                  <td className="py-3 px-4 text-right font-mono tabular-nums text-slate-700 whitespace-nowrap">
                    {student.attendance || '—'}
                  </td>
                  <td className="py-3 px-4 text-right font-mono tabular-nums text-slate-700 whitespace-nowrap">
                    {student.fee_due || '0'}
                  </td>
                  <td className="py-3 px-5 text-right whitespace-nowrap">
                    <button
                      type="button"
                      disabled={togglingRoll === student.roll_no}
                      onClick={() => handleToggleOptOut(student)}
                      className={`px-2.5 py-1 text-xs font-medium rounded-md border transition-colors cursor-pointer disabled:opacity-50 ${
                        student.opted_out
                          ? 'text-emerald-800 border-emerald-300 bg-emerald-50 hover:bg-emerald-100'
                          : 'text-slate-700 border-slate-300 bg-white hover:bg-slate-100'
                      }`}
                    >
                      {togglingRoll === student.roll_no
                        ? 'Saving...'
                        : student.opted_out
                        ? 'Re-enable'
                        : 'Opt Out'}
                    </button>
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
    </section>
  );
}
