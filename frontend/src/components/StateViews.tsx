import { Inbox, Lock, RefreshCw, WifiOff, XCircle } from "lucide-react";

export function LoadingState({ label = "Loading…" }: { label?: string }) {
  return <div role="status" className="plate blank"><RefreshCw className="animate-spin" size={18} />{label}</div>;
}

export function EmptyState({ title, description }: { title: string; description: string }) {
  return <div className="plate blank"><Inbox size={22} /><strong>{title}</strong><p>{description}</p></div>;
}

export function ErrorState({ message, onRetry }: { message: string; onRetry?: () => void }) {
  return (
    <div role="alert" className="issue group">
      <XCircle size={18} /><span>{message}</span>
      {onRetry && <button type="button" className="soft" onClick={onRetry}><RefreshCw size={14} /> Retry</button>}
    </div>
  );
}

export function OfflineState({ onRetry }: { onRetry?: () => void }) {
  return (
    <div className="plate blank">
      <WifiOff size={22} /><strong>Gate server offline</strong><p>Check the connection to the server and try again.</p>
      {onRetry && <button type="button" className="solid" onClick={onRetry}><RefreshCw size={15} /> Reconnect</button>}
    </div>
  );
}

export function PermissionDeniedState({ message = "Sign in as an administrator to view this page." }: { message?: string }) {
  return <div className="plate blank"><Lock size={20} /><strong>Administrator access required</strong><p>{message}</p></div>;
}
