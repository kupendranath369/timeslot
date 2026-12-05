import React, { useEffect, useState } from 'react';
import {
  Clock,
  Fingerprint,
  Calendar,
  CalendarPlus,
  UserCircle,
  LayoutDashboard,
  CheckSquare,
  ShieldCheck,
  Settings,
  LogOut,
} from 'lucide-react';
import { apiRequest, getToken, setToken } from './api';
import LoginScreen from './components/LoginScreen';
import EmployeeHome from './components/EmployeeHome';
import AttendanceCalendar from './components/AttendanceCalendar';
import LeavesView from './components/LeavesView';
import ProfileKycView from './components/ProfileKycView';
import LiveDashboard from './components/LiveDashboard';
import ApprovalsInbox from './components/ApprovalsInbox';
import AdminKycQueue from './components/AdminKycQueue';
import AdminSetup from './components/AdminSetup';

export default function App() {
  const [session, setSession] = useState(null); // { user, company, shift, branch }
  const [booting, setBooting] = useState(true);
  const [activeNav, setActiveNav] = useState('HOME');

  async function refreshMe() {
    if (!getToken()) {
      setSession(null);
      setBooting(false);
      return;
    }
    try {
      const me = await apiRequest('/api/me');
      setSession(me);
    } catch {
      setToken('');
      setSession(null);
    } finally {
      setBooting(false);
    }
  }

  useEffect(() => {
    refreshMe();
  }, []);

  function handleLogin(authData) {
    setSession({
      user: authData.user,
      company: authData.company,
      shift: authData.user?.shiftId || null,
      branch: authData.company?.branches?.[0] || null,
    });
    setActiveNav(authData.user?.role === 'EMPLOYEE' ? 'HOME' : 'DASHBOARD');
    refreshMe();
  }

  function handleLogout() {
    setToken('');
    setSession(null);
    setActiveNav('HOME');
  }

  if (booting) {
    return (
      <div className="min-h-screen flex items-center justify-center bg-slate-50 text-slate-500 text-sm">
        Loading TimeMark...
      </div>
    );
  }

  if (!session?.user) {
    return <LoginScreen onLogin={handleLogin} />;
  }

  const { user, company, shift, branch } = session;
  const isManagerOrAdmin = user.role === 'ADMIN' || user.role === 'MANAGER';

  const navItems = [
    ...(isManagerOrAdmin
      ? [
          { id: 'DASHBOARD', label: 'Live', icon: LayoutDashboard },
          { id: 'APPROVALS', label: 'Approvals', icon: CheckSquare },
          { id: 'KYC_QUEUE', label: 'KYC Queue', icon: ShieldCheck },
        ]
      : []),
    { id: 'HOME', label: 'Punch', icon: Fingerprint },
    { id: 'CALENDAR', label: 'Calendar', icon: Calendar },
    { id: 'LEAVES', label: 'Leaves', icon: CalendarPlus },
    { id: 'PROFILE', label: 'KYC & Pay', icon: UserCircle },
    ...(isManagerOrAdmin ? [{ id: 'SETUP', label: 'Admin', icon: Settings }] : []),
  ];

  // Keep mobile bottom bar clean (up to 5 primary items)
  const mobileNavItems = navItems.slice(0, 5);

  return (
    <div className="min-h-screen bg-slate-50 flex flex-col md:flex-row">
      {/* Desktop Sidebar */}
      <aside className="hidden md:flex md:w-64 md:flex-col bg-slate-900 text-slate-100 shrink-0 no-print">
        <div className="p-5 border-b border-slate-800 flex items-center gap-2.5">
          <div className="h-9 w-9 rounded-xl bg-emerald-600 flex items-center justify-center">
            <Clock className="w-5 h-5 text-white" />
          </div>
          <div className="min-w-0">
            <div className="font-bold text-base tracking-tight">TimeMark</div>
            <div className="text-[11px] text-slate-400 truncate">{company?.name}</div>
          </div>
        </div>

        <nav className="flex-1 p-3 space-y-1">
          {navItems.map((item) => {
            const Icon = item.icon;
            const active = activeNav === item.id;
            return (
              <button
                key={item.id}
                onClick={() => setActiveNav(item.id)}
                className={`w-full flex items-center gap-3 px-3.5 py-2.5 rounded-xl text-sm font-medium transition ${
                  active
                    ? 'bg-emerald-600 text-white shadow-sm'
                    : 'text-slate-300 hover:bg-slate-800 hover:text-white'
                }`}
              >
                <Icon className="w-4 h-4" />
                {item.label}
              </button>
            );
          })}
        </nav>

        <div className="p-4 border-t border-slate-800">
          <div className="text-xs font-semibold text-white truncate">{user.name}</div>
          <div className="text-[11px] text-slate-400 mb-3">
            {user.empCode} · {user.role}
          </div>
          <button
            onClick={handleLogout}
            className="w-full flex items-center justify-center gap-2 py-2 rounded-xl bg-slate-800 hover:bg-slate-700 text-xs font-semibold text-slate-200"
          >
            <LogOut className="w-3.5 h-3.5" /> Sign Out
          </button>
        </div>
      </aside>

      {/* Mobile Top Header */}
      <header className="md:hidden bg-slate-900 text-white px-4 py-3 flex items-center justify-between sticky top-0 z-30 no-print">
        <div className="flex items-center gap-2">
          <Clock className="w-5 h-5 text-emerald-400" />
          <span className="font-bold text-sm">TimeMark</span>
          <span className="text-[10px] px-2 py-0.5 rounded-full bg-emerald-600/30 text-emerald-200 font-semibold">
            {user.role}
          </span>
        </div>
        <div className="flex items-center gap-2">
          {isManagerOrAdmin && (
            <button
              onClick={() => setActiveNav('SETUP')}
              className="p-1.5 rounded-lg bg-slate-800 text-slate-200"
              title="Admin Setup"
            >
              <Settings className="w-4 h-4" />
            </button>
          )}
          <button
            onClick={handleLogout}
            className="p-1.5 rounded-lg bg-slate-800 text-slate-200"
            title="Sign Out"
          >
            <LogOut className="w-4 h-4" />
          </button>
        </div>
      </header>

      {/* Main Content */}
      <main className="flex-1 p-4 md:p-6 pb-24 md:pb-8 overflow-x-hidden">
        {activeNav === 'HOME' && <EmployeeHome user={user} shift={shift} branch={branch} />}
        {activeNav === 'CALENDAR' && <AttendanceCalendar />}
        {activeNav === 'LEAVES' && <LeavesView user={user} onRefreshMe={refreshMe} />}
        {activeNav === 'PROFILE' && (
          <ProfileKycView user={user} company={company} onRefreshMe={refreshMe} />
        )}
        {activeNav === 'DASHBOARD' && isManagerOrAdmin && <LiveDashboard />}
        {activeNav === 'APPROVALS' && isManagerOrAdmin && <ApprovalsInbox />}
        {activeNav === 'KYC_QUEUE' && isManagerOrAdmin && <AdminKycQueue />}
        {activeNav === 'SETUP' && isManagerOrAdmin && <AdminSetup company={company} />}
      </main>

      {/* Mobile Bottom Navigation */}
      <nav className="md:hidden fixed bottom-0 inset-x-0 bg-white border-t border-slate-200 flex justify-around py-2 px-1 z-30 no-print">
        {mobileNavItems.map((item) => {
          const Icon = item.icon;
          const active = activeNav === item.id;
          return (
            <button
              key={item.id}
              onClick={() => setActiveNav(item.id)}
              className={`flex flex-col items-center gap-0.5 px-2 py-1 rounded-lg text-[10px] font-semibold ${
                active ? 'text-emerald-600' : 'text-slate-500'
              }`}
            >
              <Icon className="w-5 h-5" />
              {item.label}
            </button>
          );
        })}
      </nav>
    </div>
  );
}
