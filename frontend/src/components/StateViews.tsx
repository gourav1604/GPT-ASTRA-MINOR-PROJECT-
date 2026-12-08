import React from "react";
import { Inbox, Lock, RefreshCw, WifiOff, XCircle } from "lucide-react";

export const LoadingState: React.FC<{ label?: string }> = ({ label = "Loading..." }) => (
  <div className="flex flex-col items-center justify-center py-14 px-6 bg-white border border-slate-200 rounded-xl">
    <div className="w-8 h-8 border-2 border-teal-600 border-t-transparent rounded-full animate-spin mb-3" />
    <p className="text-sm font-medium text-slate-600">{label}</p>
  </div>
);

export const EmptyState: React.FC<{
  title: string;
  description: string;
}> = ({ title, description }) => (
  <div className="flex flex-col items-center justify-center text-center py-12 px-6 bg-white border border-dashed border-slate-300 rounded-xl">
    <div className="w-11 h-11 rounded-full bg-slate-100 flex items-center justify-center text-slate-500 mb-3">
      <Inbox className="w-5 h-5" />
    </div>
    <h3 className="text-sm font-semibold text-slate-900">{title}</h3>
    <p className="text-sm text-slate-500 max-w-md mt-1">{description}</p>
  </div>
);

export const ErrorState: React.FC<{
  message: string;
  onRetry?: () => void;
}> = ({ message, onRetry }) => (
  <div className="flex items-start gap-3 p-4 rounded-xl bg-rose-50 border border-rose-200 text-rose-900">
    <XCircle className="w-5 h-5 text-rose-600 shrink-0 mt-0.5" />
    <div className="flex-1 text-sm">
      <p className="font-semibold">Error</p>
      <p className="mt-0.5 text-rose-800">{message}</p>
    </div>
    {onRetry && (
      <button
        type="button"
        onClick={onRetry}
        className="inline-flex items-center gap-1.5 px-3 py-1.5 text-xs font-semibold rounded-lg bg-white border border-rose-300 text-rose-700 hover:bg-rose-100"
      >
        <RefreshCw className="w-3.5 h-3.5" />
        Retry
      </button>
    )}
  </div>
);

export const OfflineState: React.FC<{ onRetry?: () => void }> = ({ onRetry }) => (
  <div className="flex flex-col items-center justify-center text-center py-12 px-6 bg-amber-50/70 border border-amber-200 rounded-xl">
    <div className="w-11 h-11 rounded-full bg-amber-100 flex items-center justify-center text-amber-700 mb-3">
      <WifiOff className="w-5 h-5" />
    </div>
    <h3 className="text-base font-semibold text-slate-900">Backend Server Offline</h3>
    <p className="text-sm text-slate-600 max-w-md mt-1">
      Cannot reach the FastAPI server on port 8000. Start the backend and click Reconnect.
    </p>
    {onRetry && (
      <button
        type="button"
        onClick={onRetry}
        className="mt-4 inline-flex items-center gap-1.5 px-4 py-2 text-sm font-semibold rounded-lg bg-slate-900 text-white hover:opacity-90"
      >
        <RefreshCw className="w-4 h-4" />
        Reconnect
      </button>
    )}
  </div>
);

export const PermissionDeniedState: React.FC<{ message?: string }> = ({
  message = "This page is only available to Admin users.",
}) => (
  <div className="flex items-start gap-3 p-4 rounded-xl bg-slate-100 border border-slate-300">
    <Lock className="w-5 h-5 text-slate-600 shrink-0 mt-0.5" />
    <div className="text-sm">
      <p className="font-semibold text-slate-900">Admin Access Required (403)</p>
      <p className="text-slate-600 mt-0.5">{message}</p>
    </div>
  </div>
);
