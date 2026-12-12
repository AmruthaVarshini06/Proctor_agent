import { useState } from 'react';
import {
  CheckCircle2,
  Eye,
  EyeOff,
  GraduationCap,
  Lock,
  LogIn,
  ShieldCheck,
  UserPlus,
} from 'lucide-react';
import { apiRequest } from '../api/client.js';

export default function AuthScreen({ onAuthenticated }) {
  const [mode, setMode] = useState('login');
  const [name, setName] = useState('');
  const [department, setDepartment] = useState('');
  const [email, setEmail] = useState('');
  const [password, setPassword] = useState('');
  const [showPassword, setShowPassword] = useState(false);
  const [error, setError] = useState('');
  const [submitting, setSubmitting] = useState(false);

  async function handleSubmit(event) {
    event.preventDefault();
    setError('');
    setSubmitting(true);

    try {
      const endpoint = mode === 'login' ? '/api/auth/login' : '/api/auth/register';
      const payload =
        mode === 'login'
          ? { email, password }
          : { name, department, email, password };

      const data = await apiRequest(endpoint, {
        method: 'POST',
        body: JSON.stringify(payload),
      });
      onAuthenticated(data);
    } catch (err) {
      setError(err.message);
    } finally {
      setSubmitting(false);
    }
  }

  return (
    <div className="min-h-screen bg-slate-50 text-slate-900 flex flex-col">
      <header className="border-b border-slate-200 bg-white">
        <div className="max-w-6xl mx-auto px-4 sm:px-6 h-14 flex items-center justify-between gap-4">
          <div className="flex items-center gap-2.5 whitespace-nowrap shrink-0">
            <div className="w-8 h-8 rounded-lg bg-slate-900 text-white flex items-center justify-center">
              <GraduationCap className="w-4 h-4" aria-hidden="true" />
            </div>
            <span className="text-base font-bold tracking-tight text-slate-900">
              Proctor Agent
            </span>
          </div>
          <span className="text-xs font-medium text-slate-500 hidden sm:inline">
            Faculty Advising &amp; Parent Communication Console
          </span>
        </div>
      </header>

      <main className="flex-1 max-w-6xl w-full mx-auto px-4 sm:px-6 py-8 sm:py-12 flex items-center">
        <div className="w-full grid grid-cols-1 lg:grid-cols-12 gap-6 lg:gap-8 items-stretch">
          <section className="lg:col-span-6 bg-slate-900 text-white rounded-2xl p-7 sm:p-10 flex flex-col justify-between gap-8">
            <div className="space-y-4">
              <div className="inline-flex items-center gap-2 text-xs font-medium text-slate-300 tracking-wide uppercase">
                <ShieldCheck className="w-4 h-4 text-blue-400 shrink-0" aria-hidden="true" />
                <span>Departmental Proctor Workspace</span>
              </div>
              <h1 className="text-2xl sm:text-3xl font-bold tracking-tight text-white text-balance leading-tight">
                Manage allotted students and parent updates with certainty
              </h1>
              <p className="text-sm sm:text-base text-slate-300 leading-relaxed max-w-lg">
                Configure your allotted roll ranges, verify imported academic records, and review every personalized parent update or poll before anything is sent.
              </p>
            </div>

            <div className="border border-slate-800 bg-slate-950/60 rounded-xl p-5 space-y-4">
              <div className="text-xs font-semibold uppercase tracking-wider text-slate-400">
                Built-in Safeguards
              </div>
              <ul className="space-y-3 text-sm text-slate-200">
                <li className="flex items-start gap-3">
                  <Lock className="w-4 h-4 text-blue-400 mt-0.5 shrink-0" aria-hidden="true" />
                  <span>
                    <strong className="font-semibold text-white">Strict roll-range isolation:</strong>{' '}
                    Records outside your assigned prefixes and serial bounds are filtered out automatically.
                  </span>
                </li>
                <li className="flex items-start gap-3">
                  <CheckCircle2 className="w-4 h-4 text-emerald-400 mt-0.5 shrink-0" aria-hidden="true" />
                  <span>
                    <strong className="font-semibold text-white">Human approval before delivery:</strong>{' '}
                    Inspect every recipient, phone number, and rendered message prior to sending.
                  </span>
                </li>
              </ul>
            </div>
          </section>

          <section className="lg:col-span-6 bg-white border border-slate-200 rounded-2xl p-6 sm:p-10 flex flex-col justify-center">
            <div className="max-w-md w-full mx-auto space-y-6">
              <div>
                <h2 className="text-xl font-bold tracking-tight text-slate-900">
                  {mode === 'login' ? 'Sign in to your workspace' : 'Create your proctor account'}
                </h2>
                <p className="text-sm text-slate-600 mt-1">
                  {mode === 'login'
                    ? 'Enter your university email and password to access your students.'
                    : 'Register with your department details to configure your roll ranges.'}
                </p>
              </div>

              <div
                role="tablist"
                aria-label="Authentication mode"
                className="grid grid-cols-2 gap-1 p-1 bg-slate-100 border border-slate-200 rounded-lg"
              >
                <button
                  type="button"
                  role="tab"
                  aria-selected={mode === 'login'}
                  onClick={() => {
                    setMode('login');
                    setError('');
                  }}
                  className={`py-2 px-3 text-sm font-medium rounded-md transition-colors flex items-center justify-center gap-2 whitespace-nowrap cursor-pointer ${
                    mode === 'login'
                      ? 'bg-white text-slate-900 shadow-xs'
                      : 'text-slate-600 hover:text-slate-900'
                  }`}
                >
                  <LogIn className="w-4 h-4 shrink-0" aria-hidden="true" />
                  <span>Sign In</span>
                </button>
                <button
                  type="button"
                  role="tab"
                  aria-selected={mode === 'register'}
                  onClick={() => {
                    setMode('register');
                    setError('');
                  }}
                  className={`py-2 px-3 text-sm font-medium rounded-md transition-colors flex items-center justify-center gap-2 whitespace-nowrap cursor-pointer ${
                    mode === 'register'
                      ? 'bg-white text-slate-900 shadow-xs'
                      : 'text-slate-600 hover:text-slate-900'
                  }`}
                >
                  <UserPlus className="w-4 h-4 shrink-0" aria-hidden="true" />
                  <span>Create Account</span>
                </button>
              </div>

              <form onSubmit={handleSubmit} className="space-y-4">
                {mode === 'register' && (
                  <div className="grid grid-cols-1 sm:grid-cols-2 gap-4">
                    <div>
                      <label htmlFor="auth-name" className="block text-xs font-semibold text-slate-700 mb-1.5">
                        Proctor Full Name
                      </label>
                      <input
                        id="auth-name"
                        type="text"
                        required
                        value={name}
                        onChange={(e) => setName(e.target.value)}
                        placeholder="Prof. Sita Menon"
                        className="w-full px-3 py-2 text-sm bg-white border border-slate-300 rounded-lg focus:outline-none focus:ring-2 focus:ring-blue-700 focus:border-blue-700"
                      />
                    </div>
                    <div>
                      <label htmlFor="auth-department" className="block text-xs font-semibold text-slate-700 mb-1.5">
                        Department
                      </label>
                      <input
                        id="auth-department"
                        type="text"
                        required
                        value={department}
                        onChange={(e) => setDepartment(e.target.value)}
                        placeholder="Information Technology"
                        className="w-full px-3 py-2 text-sm bg-white border border-slate-300 rounded-lg focus:outline-none focus:ring-2 focus:ring-blue-700 focus:border-blue-700"
                      />
                    </div>
                  </div>
                )}

                <div>
                  <label htmlFor="auth-email" className="block text-xs font-semibold text-slate-700 mb-1.5">
                    University Email
                  </label>
                  <input
                    id="auth-email"
                    type="email"
                    required
                    value={email}
                    onChange={(e) => setEmail(e.target.value)}
                    placeholder="proctor@university.edu"
                    className="w-full px-3 py-2 text-sm bg-white border border-slate-300 rounded-lg focus:outline-none focus:ring-2 focus:ring-blue-700 focus:border-blue-700"
                  />
                </div>

                <div>
                  <label htmlFor="auth-password" className="block text-xs font-semibold text-slate-700 mb-1.5">
                    Password
                  </label>
                  <div className="relative">
                    <input
                      id="auth-password"
                      type={showPassword ? 'text' : 'password'}
                      required
                      minLength={8}
                      value={password}
                      onChange={(e) => setPassword(e.target.value)}
                      placeholder="At least 8 characters"
                      className="w-full pl-3 pr-10 py-2 text-sm bg-white border border-slate-300 rounded-lg focus:outline-none focus:ring-2 focus:ring-blue-700 focus:border-blue-700"
                    />
                    <button
                      type="button"
                      onClick={() => setShowPassword((prev) => !prev)}
                      aria-label={showPassword ? 'Hide password' : 'Show password'}
                      className="absolute right-2.5 top-1/2 -translate-y-1/2 p-1 text-slate-400 hover:text-slate-700 rounded cursor-pointer"
                    >
                      {showPassword ? (
                        <EyeOff className="w-4 h-4" aria-hidden="true" />
                      ) : (
                        <Eye className="w-4 h-4" aria-hidden="true" />
                      )}
                    </button>
                  </div>
                </div>

                {error && (
                  <div
                    role="alert"
                    className="p-3 text-sm text-red-800 bg-red-50 border border-red-200 rounded-lg"
                  >
                    {error}
                  </div>
                )}

                <button
                  type="submit"
                  disabled={submitting}
                  className="w-full py-2.5 px-4 text-sm font-semibold text-white bg-blue-800 hover:bg-blue-900 disabled:opacity-60 rounded-lg transition-colors cursor-pointer"
                >
                  {submitting
                    ? 'Please wait...'
                    : mode === 'login'
                    ? 'Sign In'
                    : 'Create Account'}
                </button>
              </form>
            </div>
          </section>
        </div>
      </main>
    </div>
  );
}
