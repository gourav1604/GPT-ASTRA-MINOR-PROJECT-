import React, { useCallback, useEffect, useState } from "react";
import { Calendar, RefreshCw, X } from "lucide-react";
import { ApiError, apiRequest } from "../api/client";
import type { BusEventItem, LiveStatus } from "../api/types";
import { EmptyState, ErrorState, LoadingState, OfflineState } from "../components/StateViews";
import { StatusBadge } from "../components/StatusBadge";
import { formatClock12h } from "../utils/time";

export const EventLogPage: React.FC = () => {
  const [events, setEvents] = useState<BusEventItem[]>([]);
  const [dateFilter, setDateFilter] = useState("");
  const [loading, setLoading] = useState(true);
  const [refreshing, setRefreshing] = useState(false);
  const [liveRunning, setLiveRunning] = useState(false);
  const [lastUpdated, setLastUpdated] = useState<string | null>(null);
  const [offline, setOffline] = useState(false);
  const [error, setError] = useState<string | null>(null);

  const loadEvents = useCallback(async () => {
    setError(null);
    const qs = dateFilter ? `?date=${encodeURIComponent(dateFilter)}` : "";
    try {
      const [rows, live] = await Promise.all([
        apiRequest<BusEventItem[]>(`/api/events${qs}`),
        apiRequest<LiveStatus>("/api/live/status").catch(() => null),
      ]);
      setEvents(rows);
      if (live) {
        setLiveRunning(live.running);
      }
      setOffline(false);
      setLastUpdated(formatClock12h(new Date()));
    } catch (err) {
      if (err instanceof ApiError && err.isOffline) {
        setOffline(true);
      } else {
        setError(err instanceof Error ? err.message : "Failed to load bus events.");
      }
    } finally {
      setLoading(false);
    }
  }, [dateFilter]);

  const handleManualRefresh = async () => {
    if (refreshing) return;
    setRefreshing(true);
    try {
      await Promise.all([
        loadEvents(),
        new Promise((resolve) => window.setTimeout(resolve, 300)),
      ]);
    } finally {
      setRefreshing(false);
    }
  };

  useEffect(() => {
    void loadEvents();
    const intervalMs = liveRunning ? 2000 : 5000;
    const id = window.setInterval(() => void loadEvents(), intervalMs);
    return () => window.clearInterval(id);
  }, [loadEvents, liveRunning]);

  if (loading) return <LoadingState label="Loading event log..." />;
  if (offline) return <OfflineState onRetry={() => void loadEvents()} />;

  return (
    <div className="space-y-5">
      <div className="flex flex-col sm:flex-row sm:items-center justify-between gap-3">
        <div>
          <h2 className="text-xl font-bold text-slate-900">Event Log</h2>
          <p className="text-sm text-slate-500">
            Bus campus gate crossings (newest first)
            {lastUpdated ? ` · Updated ${lastUpdated}` : ""}
          </p>
        </div>

        <div className="flex items-center gap-2">
          <div className="relative flex items-center">
            <Calendar className="w-4 h-4 text-slate-400 absolute left-3 pointer-events-none" />
            <input
              type="date"
              aria-label="Filter by date"
              value={dateFilter}
              onChange={(e) => setDateFilter(e.target.value)}
              className="pl-9 pr-3 py-2 rounded-lg border border-slate-300 bg-white text-sm"
            />
          </div>
          {dateFilter && (
            <button
              type="button"
              onClick={() => setDateFilter("")}
              className="inline-flex items-center gap-1 px-2.5 py-2 rounded-lg border border-slate-300 bg-white text-xs font-semibold text-slate-700 hover:bg-slate-100"
            >
              <X className="w-3.5 h-3.5" />
              Clear
            </button>
          )}
          <button
            type="button"
            onClick={() => void handleManualRefresh()}
            disabled={refreshing}
            className="inline-flex items-center gap-1.5 px-3 py-2 rounded-lg border border-slate-300 bg-white text-xs font-semibold text-slate-700 hover:bg-slate-100 disabled:opacity-60"
          >
            <RefreshCw className={`w-3.5 h-3.5 ${refreshing ? "animate-spin text-teal-600" : ""}`} />
            {refreshing ? "Refreshing..." : "Refresh"}
          </button>
        </div>
      </div>

      {error && <ErrorState message={error} onRetry={() => void loadEvents()} />}

      {events.length === 0 ? (
        <EmptyState
          title="No Bus Crossings Logged"
          description={
            dateFilter
              ? "No bus crossings were recorded on the selected date."
              : "Start detection on a gate video in Live Monitor to log bus entries and exits."
          }
        />
      ) : (
        <div className="bg-white border border-slate-200 rounded-xl overflow-hidden shadow-sm">
          <div className="overflow-x-auto">
            <table className="w-full text-left text-sm">
              <thead>
                <tr className="bg-slate-50 border-b border-slate-200 text-xs uppercase tracking-wider text-slate-500">
                  <th className="py-3 px-4 w-20">No.</th>
                  <th className="py-3 px-4">Event</th>
                  <th className="py-3 px-4">Date</th>
                  <th className="py-3 px-4">Time</th>
                </tr>
              </thead>
              <tbody className="divide-y divide-slate-100">
                {events.map((ev, index) => (
                  <tr key={ev.id} className="hover:bg-slate-50/80">
                    <td className="py-3 px-4 font-mono tabular-nums text-slate-500">{index + 1}</td>
                    <td className="py-3 px-4">
                      <StatusBadge value={ev.label} />
                    </td>
                    <td className="py-3 px-4 font-medium text-slate-800">{ev.date}</td>
                    <td className="py-3 px-4 font-mono tabular-nums text-slate-700">{ev.time}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        </div>
      )}
    </div>
  );
};
