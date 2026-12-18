import { useEffect, useState } from "react";
import { NavLink, Outlet, useLocation } from "react-router-dom";
import {
  ChartColumn, ChevronDown, ClipboardList, Clock, LayoutGrid, LogOut,
  Menu, Settings, ShieldCheck, SlidersHorizontal, Video, X,
} from "lucide-react";
import { useAuth } from "../context/AuthContext";
import { useWorkspace } from "../context/WorkspaceContext";
import type { DataSource } from "../api/types";
import { ErrorState } from "./StateViews";

const monitoring = [
  { path: "/", label: "Dashboard", Icon: LayoutGrid },
  { path: "/live", label: "Live Monitor", Icon: Video },
  { path: "/register", label: "Event Register", Icon: ClipboardList },
  { path: "/reports", label: "Reports", Icon: ChartColumn },
];
const system = [
  { path: "/camera", label: "Camera Setup", Icon: SlidersHorizontal },
  { path: "/settings", label: "Settings", Icon: Settings },
];

export function Wordmark() {
  return (
    <div className="wordmark">
      <svg className="mark" viewBox="0 0 40 40" fill="currentColor" aria-hidden="true">
        <path d="M1 35 17.2 4.3Q18 3 19.2 3h3.5L10 29.5 7.2 35ZM24.6 6.1 39 35h-8.8l-7.6-15.7-3.1 6.5h-7L22.9 5.7q.8-1.4 1.7.4Z"/>
        <path d="M12.7 29h11.6l3 6H9.6Z"/>
      </svg>
      <div className="brand-text">
        <div className="brand">ASTRA <span>AI</span></div>
        <div className="tag">SISTec Campus</div>
      </div>
    </div>
  );
}

function PageHeader({ title }: { title: string }) {
  const { settings, source, setSource } = useWorkspace();
  const { pathname } = useLocation();
  const [clock, setClock] = useState(new Date());
  const zone = settings?.timezone;
  const sortable = ["/", "/register", "/reports"].includes(pathname);

  useEffect(() => {
    const timer = window.setInterval(() => setClock(new Date()), 1000);
    return () => window.clearInterval(timer);
  }, []);

  return (
    <header className="row page-head">
      <div>
        <h1 aria-live="polite">{title}</h1>
        <p className="date">{clock.toLocaleDateString("en-GB", { dateStyle: "full", timeZone: zone })}</p>
      </div>
      <div className="group status">
        <label className={`group mode ${source}`} title={sortable ? "Choose which records to show" : undefined}>
          {source === "demo" ? "Demo mode" : "Live data"}
          {sortable && <>
            <ChevronDown size={12} />
            <select aria-label="Record source" value={source} onChange={(e) => setSource(e.target.value as DataSource)}>
              <option value="demo">Demo · recorded video</option>
              <option value="live">Live · camera records</option>
            </select>
          </>}
        </label>
        <span className="group clock" title={zone}>
          <Clock size={16} />
          {clock.toLocaleTimeString("en-US", {
            hour: "2-digit", minute: "2-digit", second: "2-digit", hour12: true, timeZone: zone,
          })}
        </span>
      </div>
    </header>
  );
}

export function Layout() {
  const { user, logout } = useAuth();
  const { pathname } = useLocation();
  const [expanded, setExpanded] = useState(false);
  const [error, setError] = useState("");
  const title = [...monitoring, ...system].find((item) => item.path === pathname)?.label || "Dashboard";

  useEffect(() => {
    document.title = `${title} · ASTRA AI`;
    window.scrollTo(0, 0);
    setExpanded(false);
  }, [title]);

  const link = ({ path, label, Icon }: typeof monitoring[number]) => (
    <NavLink end className="navitem" key={path} to={path} aria-label={label} title={label} onClick={() => setExpanded(false)}>
      <Icon size={17} /><span>{label}</span>
    </NavLink>
  );

  return (
    <div className="shell">
      <aside className={`sidebar ${expanded ? "expanded" : ""}`} aria-label="ASTRA navigation"
        onKeyDown={(e) => { if (e.key === "Escape") setExpanded(false); }}>
        <Wordmark />
        <nav className="navset" aria-label="Monitoring">
          <div className="section-label">Monitoring</div>
          {monitoring.map(link)}
        </nav>
        <button type="button" className="menu-btn" aria-expanded={expanded} aria-label="Toggle navigation"
          onClick={() => setExpanded(!expanded)}>{expanded ? <X size={19} /> : <Menu size={19} />}</button>
        <nav className="navset secondary" aria-label="System">
          <div className="section-label">System</div>
          {system.filter(({ path }) => path !== "/camera" || user?.role === "admin").map(link)}
        </nav>
        <div className="user">
          <span className="userbadge"><ShieldCheck size={17} /></span>
          <div title={user?.username}>
            <strong>Guard Room</strong>
            <small>{user?.role === "admin" ? "Administrator" : "Operator"}</small>
          </div>
          <button type="button" aria-label="Sign out" className="logout-btn" title="Sign out"
            onClick={() => {setExpanded(false); logout().catch((err) => setError(err.message));}}>
            <LogOut size={17} />
          </button>
        </div>
      </aside>
      <main className="content">
        <PageHeader title={title} />
        {error && <ErrorState message={error} />}
        <Outlet />
      </main>
    </div>
  );
}
