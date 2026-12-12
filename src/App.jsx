import { useEffect, useMemo, useState } from 'react';
import {
  Activity,
  ChevronRight,
  FileUp,
  GraduationCap,
  Hash,
  LogOut,
  MessageSquareText,
  Users,
} from 'lucide-react';
import { apiRequest, setAuthToken } from './api/client.js';
import AuthScreen from './components/AuthScreen.jsx';
import RollRangePanel from './components/RollRangePanel.jsx';
import StudentsPanel from './components/StudentsPanel.jsx';
import ImportPanel from './components/ImportPanel.jsx';
import AgentDraftsPanel from './components/AgentDraftsPanel.jsx';
import AuditLogPanel from './components/AuditLogPanel.jsx';

const NAV_ITEMS = [
  { id: 'ranges', label: 'Roll Ranges', shortLabel: 'Ranges', icon: Hash },
  { id: 'students', label: 'Allotted Students', shortLabel: 'Students', icon: Users },
  { id: 'import', label: 'Import Data', shortLabel: 'Import', icon: FileUp },
  { id: 'drafts', label: 'Messages & Polls', shortLabel: 'Messages', icon: MessageSquareText },
  { id: 'audit', label: 'Activity Log', shortLabel: 'Activity', icon: Activity },
];

function getInitials(name) {
  const parts = String(name || '')
    .replace(/^(dr\.|prof\.|mr\.|ms\.|mrs\.)\s+/i, '')
    .trim()
    .split(/\s+/)
    .filter(Boolean);
  if (parts.length === 0) return 'P';
  if (parts.length === 1) return parts[0].slice(0, 2).toUpperCase();
  return `${parts[0][0]}${parts[parts.length - 1][0]}`.toUpperCase();
}

export default function App() {
  const [proctor, setProctor] = useState(null);
  const [dryRun, setDryRun] = useState(true);
  const [activeTab, setActiveTab] = useState('ranges');

  const [ranges, setRanges] = useState([]);
  const [students, setStudents] = useState([]);
  const [outOfRangeCount, setOutOfRangeCount] = useState(0);
  const [auditLogs, setAuditLogs] = useState([]);
  const [unsentDraftsCount, setUnsentDraftsCount] = useState(0);
  const [unsentPollsCount, setUnsentPollsCount] = useState(0);
  const [loadingWorkspace, setLoadingWorkspace] = useState(false);

  useEffect(() => {
    apiRequest('/api/health')
      .then((res) => {
        setDryRun(Boolean(res.dryRun));
      })
      .catch(() => {});
  }, []);

  async function loadWorkspace({ silent = false } = {}) {
    if (!silent) setLoadingWorkspace(true);
    try {
      const [rangesData, studentsData, logsData] = await Promise.all([
        apiRequest('/api/proctor/ranges'),
        apiRequest('/api/proctor/students'),
        apiRequest('/api/proctor/audit-logs'),
      ]);
      setRanges(rangesData.ranges || []);
      setUnsentDraftsCount(rangesData.unsentDraftsCount || 0);
      setUnsentPollsCount(rangesData.unsentPollsCount || 0);
      setStudents(studentsData.students || []);
      setOutOfRangeCount(studentsData.outOfRangeCount || 0);
      setAuditLogs(logsData.logs || []);
    } finally {
      if (!silent) setLoadingWorkspace(false);
    }
  }

  async function refreshWorkspace() {
    await loadWorkspace({ silent: true });
  }

  async function handleAuthenticated(authPayload) {
    setAuthToken(authPayload.token);
    setProctor(authPayload.proctor);
    setDryRun(Boolean(authPayload.dryRun));
    setActiveTab('ranges');
    await loadWorkspace({ silent: false });
  }

  function handleSignOut() {
    setAuthToken(null);
    setProctor(null);
    setRanges([]);
    setStudents([]);
    setAuditLogs([]);
    setUnsentDraftsCount(0);
    setUnsentPollsCount(0);
  }

  async function handleRangesChanged(updatedRanges) {
    setRanges(updatedRanges);
    await refreshWorkspace();
  }

  async function handleDepartmentUpdated(updatedProctor) {
    setProctor(updatedProctor);
    const logsData = await apiRequest('/api/proctor/audit-logs');
    setAuditLogs(logsData.logs || []);
  }

  const metrics = useMemo(() => {
    let readyCount = 0;
    let pendingConsentCount = 0;
    let optedOutCount = 0;
    for (const s of students) {
      if (s.opted_out) optedOutCount += 1;
      else if (s.consent_confirmed_at && s.parent_phone_masked) readyCount += 1;
      else pendingConsentCount += 1;
    }
    return {
      readyCount,
      pendingConsentCount,
      optedOutCount,
      unsentTotal: unsentDraftsCount + unsentPollsCount,
    };
  }, [students, unsentDraftsCount, unsentPollsCount]);

  if (!proctor) {
    return <AuthScreen onAuthenticated={handleAuthenticated} />;
  }

  const currentNav = NAV_ITEMS.find((item) => item.id === activeTab) || NAV_ITEMS[0];

  function getNavCount(id) {
    if (id === 'ranges') return ranges.length;
    if (id === 'students') return students.length;
    if (id === 'drafts') return metrics.unsentTotal;
    if (id === 'audit') return auditLogs.length;
    return null;
  }

  return (
    <div className="min-h-screen bg-slate-50 text-slate-900 flex">
      {/* Desktop Sidebar */}
      <aside className="hidden lg:flex lg:w-64 lg:shrink-0 lg:flex-col bg-white border-r border-slate-200 sticky top-0 h-screen">
        <div className="h-14 px-5 border-b border-slate-200 flex items-center gap-2.5">
          <div className="w-8 h-8 rounded-lg bg-slate-900 text-white flex items-center justify-center shrink-0">
            <GraduationCap className="w-4 h-4" aria-hidden="true" />
          </div>
          <span className="text-base font-bold tracking-tight text-slate-900 whitespace-nowrap">
            Proctor Agent
          </span>
        </div>

        <nav aria-label="Workspace sections" className="flex-1 px-3 py-4 space-y-1 overflow-y-auto">
          {NAV_ITEMS.map((item) => {
            const Icon = item.icon;
            const isActive = activeTab === item.id;
            const count = getNavCount(item.id);
            return (
              <button
                key={item.id}
                type="button"
                onClick={() => setActiveTab(item.id)}
                className={`w-full px-3 py-2.5 text-sm font-medium rounded-lg flex items-center justify-between gap-2 cursor-pointer ${
                  isActive
                    ? 'bg-blue-50 text-blue-900'
                    : 'text-slate-600 hover:text-slate-900 hover:bg-slate-100/80'
                }`}
              >
                <span className="flex items-center gap-2.5 min-w-0">
                  <Icon
                    className={`w-4 h-4 shrink-0 ${isActive ? 'text-blue-800' : 'text-slate-400'}`}
                    aria-hidden="true"
                  />
                  <span className="truncate">{item.label}</span>
                </span>
                {count !== null && (
                  <span
                    className={`text-xs font-mono tabular-nums ${
                      isActive ? 'text-blue-800 font-semibold' : 'text-slate-400'
                    }`}
                  >
                    {count}
                  </span>
                )}
              </button>
            );
          })}
        </nav>

        <div className="p-3 border-t border-slate-200 space-y-3">
          <div className="flex items-center gap-3 px-2 py-1.5">
            <div className="w-9 h-9 rounded-lg bg-slate-900 text-white text-xs font-bold flex items-center justify-center shrink-0">
              {getInitials(proctor.name)}
            </div>
            <div className="min-w-0">
              <div className="text-sm font-semibold text-slate-900 truncate">{proctor.name}</div>
              <div className="text-xs text-slate-500 truncate">
                {proctor.department || 'Department not set'}
              </div>
            </div>
          </div>
          <button
            type="button"
            onClick={handleSignOut}
            className="w-full px-3 py-2 text-xs font-medium text-slate-700 bg-white border border-slate-200 hover:bg-slate-100 rounded-lg transition-colors flex items-center justify-center gap-2 cursor-pointer"
          >
            <LogOut className="w-3.5 h-3.5 shrink-0" aria-hidden="true" />
            <span>Sign Out</span>
          </button>
        </div>
      </aside>

      {/* Main Content Area */}
      <div className="flex-1 min-w-0 flex flex-col">
        <header className="bg-white border-b border-slate-200 sticky top-0 z-10">
          <div className="max-w-6xl mx-auto px-4 sm:px-6 h-14 flex items-center justify-between gap-4">
            {/* Breadcrumb / Mobile Brand */}
            <div className="flex items-center gap-2 min-w-0">
              <div className="lg:hidden w-7 h-7 rounded-md bg-slate-900 text-white flex items-center justify-center shrink-0">
                <GraduationCap className="w-3.5 h-3.5" aria-hidden="true" />
              </div>
              <span className="lg:hidden text-sm font-bold tracking-tight text-slate-900 whitespace-nowrap">
                Proctor Agent
              </span>

              <div className="hidden lg:flex items-center gap-1.5 text-sm min-w-0">
                <span className="text-slate-500 truncate">
                  {proctor.department || 'Proctor Workspace'}
                </span>
                <ChevronRight className="w-4 h-4 text-slate-400 shrink-0" aria-hidden="true" />
                <span className="font-semibold text-slate-900 whitespace-nowrap">
                  {currentNav.label}
                </span>
              </div>
            </div>

            <div className="flex items-center gap-2.5 shrink-0">
              {activeTab !== 'drafts' && (
                <button
                  type="button"
                  onClick={() => setActiveTab('drafts')}
                  className="hidden sm:inline-flex px-3.5 py-1.5 text-xs font-semibold text-white bg-blue-800 hover:bg-blue-900 rounded-lg transition-colors items-center gap-1.5 whitespace-nowrap shrink-0 cursor-pointer"
                >
                  <MessageSquareText className="w-3.5 h-3.5 shrink-0" aria-hidden="true" />
                  <span>Draft Message or Poll</span>
                </button>
              )}
              {activeTab !== 'import' && (
                <button
                  type="button"
                  onClick={() => setActiveTab('import')}
                  className="hidden sm:inline-flex px-3 py-1.5 text-xs font-medium text-slate-700 bg-white border border-slate-300 hover:bg-slate-100 rounded-lg transition-colors items-center gap-1.5 whitespace-nowrap shrink-0 cursor-pointer"
                >
                  <FileUp className="w-3.5 h-3.5 shrink-0" aria-hidden="true" />
                  <span>Import Records</span>
                </button>
              )}

              <button
                type="button"
                onClick={handleSignOut}
                className="lg:hidden px-2.5 py-1.5 text-xs font-medium text-slate-700 bg-white border border-slate-300 hover:bg-slate-100 rounded-lg transition-colors inline-flex items-center gap-1.5 whitespace-nowrap shrink-0 cursor-pointer"
              >
                <LogOut className="w-3.5 h-3.5 shrink-0" aria-hidden="true" />
                <span>Sign Out</span>
              </button>
            </div>
          </div>

          {/* Mobile Section Switcher */}
          <nav
            aria-label="Mobile workspace sections"
            className="lg:hidden border-t border-slate-200 px-3 flex items-center justify-between gap-1 bg-slate-50 overflow-x-auto"
          >
            {NAV_ITEMS.map((tab) => (
              <button
                key={tab.id}
                type="button"
                onClick={() => setActiveTab(tab.id)}
                className={`py-2 px-2 text-xs font-medium border-b-2 whitespace-nowrap shrink-0 cursor-pointer ${
                  activeTab === tab.id
                    ? 'text-blue-800 border-blue-800'
                    : 'text-slate-600 border-transparent'
                }`}
              >
                {tab.shortLabel}
              </button>
            ))}
          </nav>
        </header>

        <main className="flex-1 max-w-6xl w-full mx-auto px-4 sm:px-6 py-6 sm:py-8 space-y-6">
          {/* Overview Metric Strip */}
          {!loadingWorkspace && (
            <section
              aria-label="Workspace summary"
              className="bg-white border border-slate-200 rounded-xl grid grid-cols-2 sm:grid-cols-4 overflow-hidden"
            >
              <div className="px-4 py-3.5 border-b border-r sm:border-b-0 border-slate-200">
                <div className="text-xs font-medium text-slate-500">Allotted Students</div>
                <div className="mt-1 flex items-baseline justify-between gap-2">
                  <span className="text-xl font-bold font-mono tabular-nums text-slate-900">
                    {students.length}
                  </span>
                  <span className="text-xs font-mono tabular-nums text-slate-500">
                    {ranges.length} {ranges.length === 1 ? 'range' : 'ranges'}
                  </span>
                </div>
              </div>

              <div className="px-4 py-3.5 border-b sm:border-b-0 sm:border-r border-slate-200">
                <div className="text-xs font-medium text-slate-500">Messaging Ready</div>
                <div className="mt-1 flex items-baseline justify-between gap-2">
                  <span className="text-xl font-bold font-mono tabular-nums text-emerald-700">
                    {metrics.readyCount}
                  </span>
                  <span className="text-xs text-slate-500">consented</span>
                </div>
              </div>

              <div className="px-4 py-3.5 border-r border-slate-200">
                <div className="text-xs font-medium text-slate-500">Consent / Opted Out</div>
                <div className="mt-1 flex items-baseline justify-between gap-2">
                  <span className="text-xl font-bold font-mono tabular-nums text-amber-700">
                    {metrics.pendingConsentCount + metrics.optedOutCount}
                  </span>
                  <span className="text-xs font-mono tabular-nums text-slate-500">
                    {metrics.optedOutCount} opted out
                  </span>
                </div>
              </div>

              <div className="px-4 py-3.5">
                <div className="text-xs font-medium text-slate-500">Unsent Drafts &amp; Polls</div>
                <div className="mt-1 flex items-baseline justify-between gap-2">
                  <span className="text-xl font-bold font-mono tabular-nums text-slate-900">
                    {metrics.unsentTotal}
                  </span>
                  <span className="text-xs font-mono tabular-nums text-slate-500">
                    {unsentDraftsCount} msg · {unsentPollsCount} poll
                  </span>
                </div>
              </div>
            </section>
          )}

          {loadingWorkspace ? (
            <div className="bg-white border border-slate-200 rounded-xl p-6 space-y-4 animate-pulse">
              <div className="h-5 w-48 bg-slate-200 rounded" />
              <div className="h-4 w-80 bg-slate-100 rounded" />
              <div className="h-32 w-full bg-slate-100 rounded-lg" />
            </div>
          ) : activeTab === 'ranges' ? (
            <RollRangePanel
              proctor={proctor}
              ranges={ranges}
              unsentDraftsCount={unsentDraftsCount}
              unsentPollsCount={unsentPollsCount}
              onDepartmentUpdated={handleDepartmentUpdated}
              onRangesChanged={handleRangesChanged}
            />
          ) : activeTab === 'students' ? (
            <StudentsPanel
              students={students}
              outOfRangeCount={outOfRangeCount}
              onStudentSaved={refreshWorkspace}
              onGoToImport={() => setActiveTab('import')}
            />
          ) : activeTab === 'import' ? (
            <ImportPanel
              ranges={ranges}
              onImportConfirmed={refreshWorkspace}
              onGoToRanges={() => setActiveTab('ranges')}
            />
          ) : activeTab === 'drafts' ? (
            <AgentDraftsPanel dryRun={dryRun} onDraftsChanged={refreshWorkspace} />
          ) : (
            <AuditLogPanel logs={auditLogs} />
          )}
        </main>
      </div>
    </div>
  );
}
