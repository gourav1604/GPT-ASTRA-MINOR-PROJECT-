import React, { useCallback, useEffect, useState } from "react";
import { ArrowDownLeft, ArrowUpRight, Bus, Calendar, Download, Image as ImageIcon, RefreshCw, X } from "lucide-react";
import { ApiError, apiRequest, getStoredToken } from "../api/client";
import type { BusEventItem, EventSummary, LiveStatus, PhoneStatus } from "../api/types";
import { EmptyState, ErrorState, LoadingState, OfflineState } from "../components/StateViews";
import { StatusBadge } from "../components/StatusBadge";
import { formatClock12h } from "../utils/time";

export const EventLogPage: React.FC = () => {
  const [events, setEvents] = useState<BusEventItem[]>([]);
  const [summary, setSummary] = useState<EventSummary | null>(null);
  const [dateFilter, setDateFilter] = useState("");
  const [loading, setLoading] = useState(true);
  const [refreshing, setRefreshing] = useState(false);
  const [downloadingCsv, setDownloadingCsv] = useState(false);
  const [selectedEvent, setSelectedEvent] = useState<BusEventItem | null>(null);
  const [liveRunning, setLiveRunning] = useState(false);
  const [lastUpdated, setLastUpdated] = useState<string | null>(null);
  const [offline, setOffline] = useState(false);
  const [error, setError] = useState<string | null>(null);

  const loadEvents = useCallback(async () => {
    setError(null);
    const qs = dateFilter ? `?date=${encodeURIComponent(dateFilter)}` : "";
    try {
      const [rows, sumData, live, phone] = await Promise.all([
        apiRequest<BusEventItem[]>(`/api/events${qs}`),
        apiRequest<EventSummary>("/api/events/summary").catch(() => null),
        apiRequest<LiveStatus>("/api/live/status").catch(() => null),
        apiRequest<PhoneStatus>("/api/phone/status").catch(() => null),
      ]);
      setEvents(rows);
      if (sumData) {
        setSummary(sumData);
      }
      setLiveRunning(Boolean(live?.running || phone?.running));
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

  const handleDownloadCsv = async () => {
    if (downloadingCsv) return;
    setDownloadingCsv(true);
    setError(null);
    const qs = dateFilter ? `?date=${encodeURIComponent(dateFilter)}` : "";
    try {
      const token = getStoredToken();
      const res = await fetch(`/api/events/export${qs}`, {
        headers: token ? { Authorization: `Bearer ${token}` } : {},
        cache: "no-store",
      });
      if (!res.ok) {
        throw new Error(`CSV download failed (${res.status}).`);
      }
      const blob = await res.blob();
      const url = URL.createObjectURL(blob);
      const link = document.createElement("a");
      link.href = url;
      link.download = dateFilter ? `bus_events_${dateFilter}.csv` : "bus_events_report.csv";
      document.body.appendChild(link);
      link.click();
      link.remove();
      URL.revokeObjectURL(url);
    } catch (err) {
      setError(err instanceof Error ? err.message : "Failed to export CSV report.");
    } finally {
      setDownloadingCsv(false);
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

  const token = getStoredToken() || "";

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

        <div className="flex flex-wrap items-center gap-2">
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
            onClick={() => void handleDownloadCsv()}
            disabled={downloadingCsv || events.length === 0}
            className="inline-flex items-center gap-1.5 px-3 py-2 rounded-lg bg-teal-600 hover:bg-teal-700 text-white text-xs font-semibold disabled:opacity-50"
          >
            <Download className="w-3.5 h-3.5" />
            {downloadingCsv ? "Exporting..." : "Download CSV"}
          </button>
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

      {/* Live Bus Traffic Summary */}
      {summary && (
        <div className="grid grid-cols-1 sm:grid-cols-3 gap-3">
          <div className="p-4 rounded-xl bg-white border border-slate-200 shadow-sm flex items-center justify-between">
            <div>
              <p className="text-xs font-semibold uppercase tracking-wider text-slate-500">Entered Today</p>
              <p className="text-2xl font-bold text-emerald-700 mt-1 tabular-nums">{summary.entries_today}</p>
            </div>
            <div className="w-10 h-10 rounded-lg bg-emerald-50 text-emerald-600 flex items-center justify-center">
              <ArrowDownLeft className="w-5 h-5" />
            </div>
          </div>
          <div className="p-4 rounded-xl bg-white border border-slate-200 shadow-sm flex items-center justify-between">
            <div>
              <p className="text-xs font-semibold uppercase tracking-wider text-slate-500">Exited Today</p>
              <p className="text-2xl font-bold text-rose-700 mt-1 tabular-nums">{summary.exits_today}</p>
            </div>
            <div className="w-10 h-10 rounded-lg bg-rose-50 text-rose-600 flex items-center justify-center">
              <ArrowUpRight className="w-5 h-5" />
            </div>
          </div>
          <div className="p-4 rounded-xl bg-white border border-slate-200 shadow-sm flex items-center justify-between">
            <div>
              <p className="text-xs font-semibold uppercase tracking-wider text-slate-500">Inside Campus Now</p>
              <p className="text-2xl font-bold text-teal-700 mt-1 tabular-nums">{summary.inside_now}</p>
              <p className="text-[11px] text-slate-400 mt-0.5">
                {summary.total_today} total crossings on {summary.date}
              </p>
            </div>
            <div className="w-10 h-10 rounded-lg bg-teal-50 text-teal-600 flex items-center justify-center">
              <Bus className="w-5 h-5" />
            </div>
          </div>
        </div>
      )}

      {error && <ErrorState message={error} onRetry={() => void loadEvents()} />}

      {events.length === 0 ? (
        <EmptyState
          title="No Bus Crossings Logged"
          description={
            dateFilter
              ? "No bus crossings were recorded on the selected date."
              : "Start detection on a gate video or laptop camera in Live Monitor to log bus entries and exits."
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
                  <th className="py-3 px-4">Snapshot</th>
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
                    <td className="py-3 px-4">
                      {ev.has_snapshot && ev.snapshot_url ? (
                        <button
                          type="button"
                          onClick={() => setSelectedEvent(ev)}
                          className="inline-flex items-center gap-2 group focus:outline-none"
                          title="View crossing snapshot"
                        >
                          <img
                            src={`${ev.snapshot_url}?token=${encodeURIComponent(token)}`}
                            alt={`${ev.label} at ${ev.time}`}
                            className="w-16 h-10 object-cover rounded-md border border-slate-200 group-hover:border-teal-500 transition"
                          />
                          <span className="text-xs font-semibold text-teal-700 group-hover:underline">
                            View
                          </span>
                        </button>
                      ) : (
                        <span className="inline-flex items-center gap-1 text-xs text-slate-400">
                          <ImageIcon className="w-3.5 h-3.5" />
                          None
                        </span>
                      )}
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        </div>
      )}

      {selectedEvent && selectedEvent.snapshot_url && (
        <div
          className="fixed inset-0 z-50 flex items-center justify-center bg-slate-950/70 p-4"
          onClick={() => setSelectedEvent(null)}
        >
          <div
            className="bg-white border border-slate-200 rounded-2xl shadow-2xl max-w-2xl w-full overflow-hidden"
            onClick={(e) => e.stopPropagation()}
          >
            <div className="px-5 py-3.5 border-b border-slate-200 flex items-center justify-between">
              <div className="flex items-center gap-2.5">
                <StatusBadge value={selectedEvent.label} />
                <span className="text-sm font-semibold text-slate-900">
                  {selectedEvent.date} · {selectedEvent.time}
                </span>
              </div>
              <button
                type="button"
                aria-label="Close snapshot"
                onClick={() => setSelectedEvent(null)}
                className="p-1.5 rounded-lg text-slate-500 hover:bg-slate-100"
              >
                <X className="w-4 h-4" />
              </button>
            </div>
            <div className="bg-slate-900 p-3 flex items-center justify-center">
              <img
                src={`${selectedEvent.snapshot_url}?token=${encodeURIComponent(token)}`}
                alt={`${selectedEvent.label} snapshot`}
                className="max-h-[70vh] w-auto rounded-lg object-contain"
              />
            </div>
          </div>
        </div>
      )}
    </div>
  );
};
