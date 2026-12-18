import React from "react";

interface BadgeProps {
  value: string;
}

const STYLES: Record<string, string> = {
  Entered: "bg-emerald-50 text-emerald-700 border-emerald-200",
  Exited: "bg-rose-50 text-rose-700 border-rose-200",
  Early: "bg-sky-50 text-sky-700 border-sky-200",
  "On Time": "bg-emerald-50 text-emerald-700 border-emerald-200",
  Late: "bg-rose-100 text-rose-800 border-rose-300 font-bold",
  "Exit Log": "bg-slate-100 text-slate-600 border-slate-200",
  "Repeated Late": "bg-rose-600 text-white border-rose-700",
  Flagged: "bg-rose-600 text-white border-rose-700",
  RUNNING: "bg-sky-50 text-sky-700 border-sky-200",
  Running: "bg-sky-50 text-sky-700 border-sky-200",
  STARTING: "bg-sky-50 text-sky-700 border-sky-200",
  COMPLETED: "bg-emerald-50 text-emerald-700 border-emerald-200",
  STOPPED: "bg-slate-100 text-slate-700 border-slate-300",
  Stopped: "bg-slate-100 text-slate-700 border-slate-300",
  STOPPING: "bg-amber-50 text-amber-700 border-amber-200",
  IDLE: "bg-slate-100 text-slate-600 border-slate-200",
  FAILED: "bg-rose-50 text-rose-700 border-rose-200",
  Error: "bg-rose-50 text-rose-700 border-rose-200",
};

export const StatusBadge: React.FC<BadgeProps> = ({ value }) => {
  const cls = STYLES[value] || "bg-slate-100 text-slate-700 border-slate-200";
  return (
    <span
      className={`inline-flex items-center px-2.5 py-0.5 text-xs font-semibold rounded-md border whitespace-nowrap ${cls}`}
    >
      {value}
    </span>
  );
};
