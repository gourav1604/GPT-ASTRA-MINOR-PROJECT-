import React, { useEffect, useState } from "react";
import { NavLink, Outlet } from "react-router-dom";
import {
  Bus,
  Camera,
  ClipboardList,
  LogOut,
  Menu,
  Radio,
  X,
} from "lucide-react";
import { apiRequest } from "../api/client";
import { useAuth } from "../context/AuthContext";

function formatClock12h(date: Date): string {
  const h = date.getHours();
  const hour12 = h % 12 || 12;
  const mins = String(date.getMinutes()).padStart(2, "0");
  const period = h < 12 ? "AM" : "PM";
  return `${hour12}:${mins} ${period}`;
}

export const Layout: React.FC = () => {
  const { user, logout } = useAuth();
  const [sidebarOpen, setSidebarOpen] = useState(false);
  const [nowStr, setNowStr] = useState(() => formatClock12h(new Date()));
  const [apiOnline, setApiOnline] = useState<boolean>(true);

  const navItems = [
    { to: "/", label: "Event Log", icon: ClipboardList, end: true },
    { to: "/live", label: "Live Monitor", icon: Radio, end: false },
    ...(user?.role === "admin"
      ? [{ to: "/camera", label: "Camera Setup", icon: Camera, end: false }]
      : []),
  ];

  useEffect(() => {
    const timer = window.setInterval(() => {
      setNowStr(formatClock12h(new Date()));
    }, 5000);
    return () => window.clearInterval(timer);
  }, []);

  useEffect(() => {
    let mounted = true;
    const pollHealth = async () => {
      try {
        const res = await apiRequest<{ status: string }>("/api/health");
        if (mounted) setApiOnline(res.status === "ok");
      } catch {
        if (mounted) setApiOnline(false);
      }
    };
    void pollHealth();
    const id = window.setInterval(() => void pollHealth(), 15000);
    return () => {
      mounted = false;
      window.clearInterval(id);
    };
  }, []);

  const SidebarContent = () => (
    <div className="flex flex-col h-full bg-slate-900 text-slate-100 w-60 border-r border-slate-800">
      <div className="px-5 py-5 border-b border-slate-800 flex items-center gap-3">
        <div className="w-9 h-9 rounded-xl bg-teal-600/20 border border-teal-500/40 flex items-center justify-center text-teal-400">
          <Bus className="w-5 h-5" />
        </div>
        <div className="min-w-0">
          <p className="text-[11px] uppercase tracking-widest text-teal-400 font-bold">Campus Gate</p>
          <p className="text-sm font-bold text-white truncate">Bus Time Logger</p>
        </div>
      </div>

      <nav className="flex-1 px-3 py-4 space-y-1" aria-label="Primary Navigation">
        {navItems.map(({ to, label, icon: Icon, end }) => (
          <NavLink
            key={to}
            to={to}
            end={end}
            onClick={() => setSidebarOpen(false)}
            className={({ isActive }) =>
              `flex items-center gap-3 px-3.5 py-2.5 rounded-lg text-sm font-medium transition ${
                isActive
                  ? "bg-teal-600 text-white shadow-sm"
                  : "text-slate-300 hover:bg-slate-800 hover:text-white"
              }`
            }
          >
            <Icon className="w-4 h-4 shrink-0" />
            <span>{label}</span>
          </NavLink>
        ))}
      </nav>

      <div className="p-4 border-t border-slate-800 text-[11px] text-slate-400">
        <p className="font-semibold text-slate-300">YOLO11 + ByteTrack</p>
        <p className="text-slate-500 mt-0.5">Entry / Exit Time Logger</p>
      </div>
    </div>
  );

  return (
    <div className="min-h-screen flex bg-slate-50 text-slate-900">
      <aside className="hidden lg:block shrink-0">
        <div className="sticky top-0 h-screen">
          <SidebarContent />
        </div>
      </aside>

      {sidebarOpen && (
        <div className="fixed inset-0 z-50 lg:hidden flex">
          <div className="fixed inset-0 bg-slate-950/60" onClick={() => setSidebarOpen(false)} />
          <div className="relative z-10 h-full">
            <SidebarContent />
            <button
              type="button"
              aria-label="Close navigation"
              onClick={() => setSidebarOpen(false)}
              className="absolute top-4 right-3 p-1.5 rounded-lg bg-slate-800 text-slate-200"
            >
              <X className="w-4 h-4" />
            </button>
          </div>
        </div>
      )}

      <div className="flex-1 flex flex-col min-w-0">
        <header className="sticky top-0 z-30 h-16 bg-white border-b border-slate-200 px-4 lg:px-6 flex items-center justify-between gap-4">
          <div className="flex items-center gap-3 min-w-0">
            <button
              type="button"
              aria-label="Open navigation menu"
              onClick={() => setSidebarOpen(true)}
              className="lg:hidden p-2 rounded-lg border border-slate-200 text-slate-600"
            >
              <Menu className="w-5 h-5" />
            </button>
            <div className="min-w-0">
              <h1 className="text-sm sm:text-base font-bold text-slate-900 truncate">
                Bus Entry/Exit Time Logger
              </h1>
              <div className="flex items-center gap-2 text-xs text-slate-500">
                <span
                  className={`inline-block w-2 h-2 rounded-full ${
                    apiOnline ? "bg-emerald-500" : "bg-rose-500"
                  }`}
                />
                <span>{apiOnline ? "System Online" : "API Offline"}</span>
              </div>
            </div>
          </div>

          <div className="flex items-center gap-3">
            <div className="hidden sm:flex items-center px-3 py-1.5 rounded-lg bg-slate-100 text-xs font-mono tabular-nums text-slate-700">
              {nowStr}
            </div>

            {user && (
              <div className="flex items-center gap-2.5 pl-2 border-l border-slate-200">
                <div className="hidden md:block text-right">
                  <p className="text-xs font-semibold text-slate-900 leading-tight">{user.username}</p>
                  <p className="text-[11px] uppercase tracking-wider font-semibold text-teal-600">
                    {user.role}
                  </p>
                </div>
                <button
                  type="button"
                  onClick={logout}
                  title="Sign Out"
                  className="inline-flex items-center gap-1.5 px-2.5 py-1.5 rounded-lg text-xs font-semibold border border-slate-200 text-slate-700 hover:bg-slate-100"
                >
                  <LogOut className="w-3.5 h-3.5" />
                  <span className="hidden sm:inline">Sign Out</span>
                </button>
              </div>
            )}
          </div>
        </header>

        <main className="flex-1 p-4 lg:p-6 max-w-6xl w-full mx-auto">
          <Outlet />
        </main>
      </div>
    </div>
  );
};
