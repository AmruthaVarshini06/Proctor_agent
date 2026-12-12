import { useMemo, useState } from 'react';
import { Search } from 'lucide-react';

function formatDetails(details) {
  const entries = Object.entries(details || {});
  if (entries.length === 0) return '—';
  return entries
    .map(([key, val]) => `${key}: ${Array.isArray(val) ? val.join(', ') : String(val)}`)
    .join(' · ');
}

function getCategory(action) {
  const act = String(action || '').toLowerCase();
  if (act.includes('message') || act.includes('poll') || act.includes('draft') || act.includes('opt_out')) {
    return 'messaging';
  }
  if (act.includes('import') || act.includes('student')) {
    return 'roster';
  }
  return 'account';
}

export default function AuditLogPanel({ logs }) {
  const [query, setQuery] = useState('');
  const [category, setCategory] = useState('all');

  const filtered = useMemo(() => {
    const q = query.trim().toLowerCase();
    return logs.filter((entry) => {
      if (category !== 'all' && getCategory(entry.action) !== category) {
        return false;
      }
      if (!q) return true;
      const detailsStr = formatDetails(entry.details).toLowerCase();
      return (
        String(entry.action || '').toLowerCase().includes(q) ||
        detailsStr.includes(q)
      );
    });
  }, [logs, category, query]);

  return (
    <section className="bg-white border border-slate-200 rounded-xl overflow-hidden">
      <div className="p-5 sm:p-6 border-b border-slate-200 space-y-4">
        <div>
          <h2 className="text-base font-semibold text-slate-900">Activity Log</h2>
          <p className="text-sm text-slate-600 mt-0.5">
            Chronological history of account changes, imports, and parent communications.
          </p>
        </div>

        <div className="flex flex-col md:flex-row md:items-center justify-between gap-3">
          <div
            role="group"
            aria-label="Filter activity by category"
            className="inline-flex flex-wrap items-center gap-1 p-1 bg-slate-100 border border-slate-200 rounded-lg self-start"
          >
            {[
              { id: 'all', label: 'All Events' },
              { id: 'messaging', label: 'Messages & Polls' },
              { id: 'roster', label: 'Roster & Imports' },
              { id: 'account', label: 'Account & Ranges' },
            ].map((item) => (
              <button
                key={item.id}
                type="button"
                onClick={() => setCategory(item.id)}
                className={`px-3 py-1.5 text-xs font-medium rounded-md transition-colors whitespace-nowrap cursor-pointer ${
                  category === item.id
                    ? 'bg-white text-slate-900 shadow-xs'
                    : 'text-slate-600 hover:text-slate-900'
                }`}
              >
                {item.label}
              </button>
            ))}
          </div>

          <div className="relative w-full md:w-64">
            <Search
              className="w-4 h-4 text-slate-400 absolute left-3 top-1/2 -translate-y-1/2 pointer-events-none"
              aria-hidden="true"
            />
            <label htmlFor="audit-search" className="sr-only">
              Search activity log
            </label>
            <input
              id="audit-search"
              type="search"
              value={query}
              onChange={(e) => setQuery(e.target.value)}
              placeholder="Search action or roll no..."
              className="w-full pl-9 pr-3 py-2 text-sm bg-white border border-slate-300 rounded-lg focus:outline-none focus:ring-2 focus:ring-blue-700"
            />
          </div>
        </div>
      </div>

      {logs.length === 0 ? (
        <div className="p-10 text-center">
          <p className="text-sm font-medium text-slate-700">No activity recorded yet.</p>
        </div>
      ) : filtered.length === 0 ? (
        <div className="p-10 text-center space-y-2">
          <p className="text-sm font-medium text-slate-700">No matching activity events.</p>
          <button
            type="button"
            onClick={() => {
              setQuery('');
              setCategory('all');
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
                <th className="py-3 px-5">Timestamp</th>
                <th className="py-3 px-4">Action</th>
                <th className="py-3 px-5">Details</th>
              </tr>
            </thead>
            <tbody className="divide-y divide-slate-200 text-sm">
              {filtered.map((entry) => (
                <tr key={entry.id} className="hover:bg-slate-50/70 transition-colors">
                  <td className="py-3 px-5 font-mono tabular-nums text-xs text-slate-500 whitespace-nowrap">
                    {entry.created_at}
                  </td>
                  <td className="py-3 px-4 font-mono text-xs font-semibold text-slate-900 whitespace-nowrap">
                    {entry.action}
                  </td>
                  <td className="py-3 px-5 text-xs text-slate-700">
                    {formatDetails(entry.details)}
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
