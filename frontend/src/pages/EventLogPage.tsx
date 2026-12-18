import React, { useCallback, useEffect, useState } from "react";
import {
  AlertTriangle,
  ArrowDownLeft,
  ArrowUpRight,
  Bus,
  Calendar,
  Clock,
  Download,
  Image as ImageIcon,
  Printer,
  RefreshCw,
  X,
} from "lucide-react";
import { ApiError, apiRequest, getStoredToken } from "../api/client";
import type {
  BusEventItem,
  EventSummary,
  LiveStatus,
  PhoneStatus,
  ReportPeriod,
  ScheduleReport,
} from "../api/types";
import { EmptyState, ErrorState, LoadingState, OfflineState } from "../components/StateViews";
import { StatusBadge } from "../components/StatusBadge";
import { formatClock12h } from "../utils/time";

type PunctualityFilter = "ALL" | "EARLY" | "ON_TIME" | "LATE";
type DirectionFilter = "ALL" | "ENTRY" | "EXIT";

export const EventLogPage: React.FC = () => {
  const [events, setEvents] = useState<BusEventItem[]>([]);
  const [summary, setSummary] = useState<EventSummary | null>(null);
  const [report, setReport] = useState<ScheduleReport | null>(null);
  const [reportPeriod, setReportPeriod] = useState<ReportPeriod>("weekly");
  const [dateFilter, setDateFilter] = useState("");
  const [punctualityFilter, setPunctualityFilter] = useState<PunctualityFilter>("ALL");
  const [directionFilter, setDirectionFilter] = useState<DirectionFilter>("ALL");
  const [loading, setLoading] = useState(true);
  const [refreshing, setRefreshing] = useState(false);
  const [downloadingCsv, setDownloadingCsv] = useState(false);
  const [downloadingReportCsv, setDownloadingReportCsv] = useState(false);
  const [selectedEvent, setSelectedEvent] = useState<BusEventItem | null>(null);
  const [liveRunning, setLiveRunning] = useState(false);
  const [lastUpdated, setLastUpdated] = useState<string | null>(null);
  const [offline, setOffline] = useState(false);
  const [error, setError] = useState<string | null>(null);

  const buildFilterQuery = useCallback(() => {
    const params = new URLSearchParams();
    if (dateFilter) params.set("date", dateFilter);
    if (punctualityFilter !== "ALL") params.set("punctuality", punctualityFilter);
    if (directionFilter !== "ALL") params.set("event_type", directionFilter);
    const qs = params.toString();
    return qs ? `?${qs}` : "";
  }, [dateFilter, punctualityFilter, directionFilter]);

  const loadEvents = useCallback(async () => {
    setError(null);
    const eventsQs = buildFilterQuery();
    const reportParams = new URLSearchParams({ period: reportPeriod });
    if (dateFilter) reportParams.set("date", dateFilter);

    try {
      const [rows, sumData, repData, live, phone] = await Promise.all([
        apiRequest<BusEventItem[]>(`/api/events${eventsQs}`),
        apiRequest<EventSummary>("/api/events/summary").catch(() => null),
        apiRequest<ScheduleReport>(`/api/events/report?${reportParams.toString()}`).catch(() => null),
        apiRequest<LiveStatus>("/api/live/status").catch(() => null),
        apiRequest<PhoneStatus>("/api/phone/status").catch(() => null),
      ]);
      setEvents(rows);
      if (sumData) setSummary(sumData);
      if (repData) setReport(repData);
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
  }, [buildFilterQuery, dateFilter, reportPeriod]);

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

  const triggerCsvDownload = async (endpoint: string, fallbackName: string) => {
    const token = getStoredToken();
    const res = await fetch(endpoint, {
      headers: token ? { Authorization: `Bearer ${token}` } : {},
      cache: "no-store",
    });
    if (!res.ok) {
      throw new Error(`CSV download failed (${res.status}).`);
    }
    const cd = res.headers.get("Content-Disposition") || "";
    const match = cd.match(/filename="([^"]+)"/i);
    const filename = match?.[1] || fallbackName;
    const blob = await res.blob();
    const url = URL.createObjectURL(blob);
    const link = document.createElement("a");
    link.href = url;
    link.download = filename;
    document.body.appendChild(link);
    link.click();
    link.remove();
    URL.revokeObjectURL(url);
  };

  const handleDownloadCsv = async () => {
    if (downloadingCsv) return;
    setDownloadingCsv(true);
    setError(null);
    try {
      const qs = buildFilterQuery();
      await triggerCsvDownload(
        `/api/events/export${qs}`,
        dateFilter ? `bus_events_${dateFilter}.csv` : "bus_events_report.csv"
      );
    } catch (err) {
      setError(err instanceof Error ? err.message : "Failed to export CSV report.");
    } finally {
      setDownloadingCsv(false);
    }
  };

  const handleDownloadScheduleReportCsv = async () => {
    if (downloadingReportCsv) return;
    setDownloadingReportCsv(true);
    setError(null);
    try {
      const params = new URLSearchParams({ period: reportPeriod });
      if (dateFilter) params.set("date", dateFilter);
      await triggerCsvDownload(
        `/api/events/report/export?${params.toString()}`,
        `bus_schedule_${reportPeriod}_report.csv`
      );
    } catch (err) {
      setError(err instanceof Error ? err.message : "Failed to export schedule report CSV.");
    } finally {
      setDownloadingReportCsv(false);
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
  const hasActiveFilter =
    Boolean(dateFilter) || punctualityFilter !== "ALL" || directionFilter !== "ALL";

  return (
    <div className="space-y-5">
      <div className="hidden print:block border-b border-slate-300 pb-3 mb-4">
        <h1 className="text-xl font-bold text-slate-900">
          Bus Entry/Exit Schedule &amp; Punctuality Report
        </h1>
        <p className="text-xs text-slate-600 mt-1">
          Standard Entry Window: 8:45 AM – 9:35 AM · Early (&lt; 8:45 AM) · Late (&gt; 9:35 AM) · Generated{" "}
          {lastUpdated || formatClock12h(new Date())}
        </p>
      </div>

      <div className="flex flex-col sm:flex-row sm:items-center justify-between gap-3">
        <div>
          <h2 className="text-xl font-bold text-slate-900">Event Log</h2>
          <p className="text-sm text-slate-500">
            Bus campus gate crossings &amp; schedule tracking (8:45 AM – 9:35 AM)
            {lastUpdated ? ` · Updated ${lastUpdated}` : ""}
          </p>
        </div>

        <div className="flex flex-wrap items-center gap-2 print:hidden">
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
          {hasActiveFilter && (
            <button
              type="button"
              onClick={() => {
                setDateFilter("");
                setPunctualityFilter("ALL");
                setDirectionFilter("ALL");
              }}
              className="inline-flex items-center gap-1 px-2.5 py-2 rounded-lg border border-slate-300 bg-white text-xs font-semibold text-slate-700 hover:bg-slate-100"
            >
              <X className="w-3.5 h-3.5" />
              Clear Filters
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
            onClick={() => window.print()}
            className="inline-flex items-center gap-1.5 px-3 py-2 rounded-lg border border-slate-300 bg-white text-xs font-semibold text-slate-700 hover:bg-slate-100"
          >
            <Printer className="w-3.5 h-3.5" />
            Print / PDF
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

      {/* Live Bus Traffic & Schedule Summary */}
      {summary && (
        <div className="grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-4 gap-3">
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
                {summary.total_today} crossings · {summary.date}
              </p>
            </div>
            <div className="w-10 h-10 rounded-lg bg-teal-50 text-teal-600 flex items-center justify-center">
              <Bus className="w-5 h-5" />
            </div>
          </div>
          <div className="p-4 rounded-xl bg-white border border-slate-200 shadow-sm">
            <div className="flex items-center justify-between mb-1.5">
              <p className="text-xs font-semibold uppercase tracking-wider text-slate-500">
                Today Schedule
              </p>
              <Clock className="w-4 h-4 text-slate-400" />
            </div>
            <div className="flex items-center gap-2 text-xs font-semibold">
              <span className="px-2 py-0.5 rounded bg-sky-50 text-sky-700 border border-sky-200 tabular-nums">
                Early: {summary.early_today}
              </span>
              <span className="px-2 py-0.5 rounded bg-emerald-50 text-emerald-700 border border-emerald-200 tabular-nums">
                On Time: {summary.on_time_today}
              </span>
              <span className="px-2 py-0.5 rounded bg-rose-100 text-rose-800 border border-rose-300 tabular-nums">
                Late: {summary.late_today}
              </span>
            </div>
            <p className="text-[11px] text-slate-400 mt-1.5">Window: {summary.schedule_window}</p>
          </div>
        </div>
      )}

      {/* Early / On-Time / Late & Event Direction Filter Bar */}
      <div className="p-3 rounded-xl bg-white border border-slate-200 shadow-sm flex flex-col md:flex-row md:items-center justify-between gap-3 print:hidden">
        <div className="flex flex-wrap items-center gap-1.5">
          <span className="text-xs font-semibold text-slate-500 mr-1">Schedule Filter:</span>
          {(
            [
              { id: "ALL", label: "All Logs" },
              { id: "EARLY", label: "Early (< 8:45 AM)" },
              { id: "ON_TIME", label: "On Time (8:45–9:35 AM)" },
              { id: "LATE", label: "Late (> 9:35 AM)" },
            ] as const
          ).map((item) => {
            const active = punctualityFilter === item.id;
            let activeStyle = "bg-slate-900 text-white border-slate-900";
            if (active && item.id === "EARLY") activeStyle = "bg-sky-600 text-white border-sky-600";
            if (active && item.id === "ON_TIME") activeStyle = "bg-emerald-600 text-white border-emerald-600";
            if (active && item.id === "LATE") activeStyle = "bg-rose-600 text-white border-rose-600";
            return (
              <button
                key={item.id}
                type="button"
                onClick={() => {
                  setPunctualityFilter(item.id);
                  if (item.id !== "ALL") {
                    setDirectionFilter("ALL");
                  }
                }}
                className={`px-3 py-1.5 rounded-lg text-xs font-semibold border transition ${
                  active
                    ? activeStyle
                    : "bg-slate-50 text-slate-700 border-slate-200 hover:bg-slate-100"
                }`}
              >
                {item.label}
              </button>
            );
          })}
        </div>

        <div className="flex items-center gap-1.5">
          <span className="text-xs font-semibold text-slate-500 mr-1">Direction:</span>
          {(
            [
              { id: "ALL", label: "All" },
              { id: "ENTRY", label: "Entered" },
              { id: "EXIT", label: "Exited" },
            ] as const
          ).map((dir) => {
            const active = directionFilter === dir.id;
            return (
              <button
                key={dir.id}
                type="button"
                onClick={() => {
                  setDirectionFilter(dir.id);
                  if (dir.id === "EXIT" && punctualityFilter !== "ALL") {
                    setPunctualityFilter("ALL");
                  }
                }}
                className={`px-2.5 py-1.5 rounded-lg text-xs font-semibold border transition ${
                  active
                    ? "bg-teal-600 text-white border-teal-600"
                    : "bg-slate-50 text-slate-700 border-slate-200 hover:bg-slate-100"
                }`}
              >
                {dir.label}
              </button>
            );
          })}
        </div>
      </div>

      {error && <ErrorState message={error} onRetry={() => void loadEvents()} />}

      {events.length === 0 ? (
        <EmptyState
          title="No Bus Crossings Logged"
          description={
            hasActiveFilter
              ? "No bus crossings match the selected date or Early/On-Time/Late filter."
              : "Start detection on a gate video, laptop camera, or phone camera in Live Monitor to log bus entries and exits."
          }
        />
      ) : (
        <div className="bg-white border border-slate-200 rounded-xl overflow-hidden shadow-sm">
          <div className="overflow-x-auto">
            <table className="w-full text-left text-sm">
              <thead>
                <tr className="bg-slate-50 border-b border-slate-200 text-xs uppercase tracking-wider text-slate-500">
                  <th className="py-3 px-4 w-16">No.</th>
                  <th className="py-3 px-4">Event</th>
                  <th className="py-3 px-4">Date</th>
                  <th className="py-3 px-4">Time</th>
                  <th className="py-3 px-4">Schedule Status</th>
                  <th className="py-3 px-4 print:hidden">Snapshot</th>
                </tr>
              </thead>
              <tbody className="divide-y divide-slate-100">
                {events.map((ev, index) => {
                  const isLate = ev.punctuality === "LATE";
                  return (
                    <tr
                      key={ev.id}
                      className={
                        isLate
                          ? "bg-rose-50/70 hover:bg-rose-50 border-l-4 border-l-rose-500"
                          : "hover:bg-slate-50/80"
                      }
                    >
                      <td className="py-3 px-4 font-mono tabular-nums text-slate-500">{index + 1}</td>
                      <td className="py-3 px-4">
                        <StatusBadge value={ev.label} />
                      </td>
                      <td className="py-3 px-4 font-medium text-slate-800">{ev.date}</td>
                      <td className="py-3 px-4 font-mono tabular-nums text-slate-700">{ev.time}</td>
                      <td className="py-3 px-4">
                        <div className="flex flex-wrap items-center gap-2">
                          <StatusBadge value={ev.punctuality_label} />
                          <span
                            className={`text-xs font-mono tabular-nums ${
                              isLate
                                ? "text-rose-700 font-semibold"
                                : ev.punctuality === "EARLY"
                                ? "text-sky-700"
                                : "text-slate-500"
                            }`}
                          >
                            {ev.schedule_detail}
                          </span>
                        </div>
                      </td>
                      <td className="py-3 px-4 print:hidden">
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
                  );
                })}
              </tbody>
            </table>
          </div>
        </div>
      )}

      {/* Daily / Weekly / Monthly Schedule & Repeated Late Report */}
      {report && (
        <section className="p-5 rounded-xl bg-white border border-slate-200 shadow-sm space-y-4">
          <div className="flex flex-col lg:flex-row lg:items-center justify-between gap-3 border-b border-slate-100 pb-3">
            <div>
              <h3 className="text-base font-bold text-slate-900">
                Schedule Report ({report.schedule_window})
              </h3>
              <p className="text-xs text-slate-500 mt-0.5">
                {report.period.charAt(0).toUpperCase() + report.period.slice(1)} summary:{" "}
                <span className="font-semibold text-slate-700">{report.period_label}</span>
              </p>
            </div>

            <div className="flex flex-wrap items-center gap-2 print:hidden">
              <div className="inline-flex rounded-lg border border-slate-200 bg-slate-50 p-0.5">
                {(["daily", "weekly", "monthly"] as const).map((p) => (
                  <button
                    key={p}
                    type="button"
                    onClick={() => setReportPeriod(p)}
                    className={`px-3 py-1.5 rounded-md text-xs font-semibold capitalize transition ${
                      reportPeriod === p
                        ? "bg-teal-600 text-white shadow-sm"
                        : "text-slate-600 hover:text-slate-900"
                    }`}
                  >
                    {p}
                  </button>
                ))}
              </div>
              <button
                type="button"
                onClick={() => void handleDownloadScheduleReportCsv()}
                disabled={downloadingReportCsv}
                className="inline-flex items-center gap-1.5 px-3 py-2 rounded-lg bg-slate-900 hover:bg-slate-800 text-white text-xs font-semibold disabled:opacity-50"
              >
                <Download className="w-3.5 h-3.5" />
                {downloadingReportCsv ? "Exporting..." : `Export ${reportPeriod} CSV`}
              </button>
            </div>
          </div>

          {(report.flagged_days_count > 0 || report.flagged_slots_count > 0) && (
            <div className="p-3 rounded-lg bg-rose-50 border border-rose-200 text-xs text-rose-900 flex items-center gap-2.5">
              <AlertTriangle className="w-4 h-4 text-rose-600 shrink-0" />
              <span>
                <strong>Repeated Late Flagged:</strong> {report.flagged_days_count} day(s) and{" "}
                {report.flagged_slots_count} late time slot(s) exceeded normal arrival limits in this{" "}
                {report.period} report (highlighted below).
              </span>
            </div>
          )}

          <div className="grid grid-cols-2 sm:grid-cols-6 gap-2.5 text-xs">
            <div className="p-3 rounded-lg bg-slate-50 border border-slate-200">
              <p className="text-[11px] uppercase tracking-wider text-slate-500 font-semibold">Entries</p>
              <p className="text-lg font-bold text-slate-900 mt-0.5 tabular-nums">{report.total_entries}</p>
            </div>
            <div className="p-3 rounded-lg bg-sky-50 border border-sky-200">
              <p className="text-[11px] uppercase tracking-wider text-sky-700 font-semibold">Early (&lt;8:45)</p>
              <p className="text-lg font-bold text-sky-800 mt-0.5 tabular-nums">{report.early_count}</p>
            </div>
            <div className="p-3 rounded-lg bg-emerald-50 border border-emerald-200">
              <p className="text-[11px] uppercase tracking-wider text-emerald-700 font-semibold">On Time</p>
              <p className="text-lg font-bold text-emerald-800 mt-0.5 tabular-nums">{report.on_time_count}</p>
            </div>
            <div className="p-3 rounded-lg bg-rose-50 border border-rose-200">
              <p className="text-[11px] uppercase tracking-wider text-rose-700 font-semibold">Late (&gt;9:35)</p>
              <p className="text-lg font-bold text-rose-800 mt-0.5 tabular-nums">{report.late_count}</p>
            </div>
            <div className="p-3 rounded-lg bg-slate-50 border border-slate-200">
              <p className="text-[11px] uppercase tracking-wider text-slate-500 font-semibold">On-Time Rate</p>
              <p className="text-lg font-bold text-slate-900 mt-0.5 tabular-nums">{report.on_time_rate_pct}%</p>
            </div>
            <div className="p-3 rounded-lg bg-slate-50 border border-slate-200">
              <p className="text-[11px] uppercase tracking-wider text-slate-500 font-semibold">Exits</p>
              <p className="text-lg font-bold text-slate-900 mt-0.5 tabular-nums">{report.total_exits}</p>
            </div>
          </div>

          <div className="grid grid-cols-1 lg:grid-cols-2 gap-4">
            {/* Daily Punctuality Breakdown */}
            <div className="border border-slate-200 rounded-lg overflow-hidden">
              <div className="px-4 py-2.5 bg-slate-50 border-b border-slate-200 flex items-center justify-between">
                <h4 className="text-xs font-bold uppercase tracking-wider text-slate-700">
                  Date-wise Punctuality &amp; Late Flags
                </h4>
                <span className="text-[11px] text-slate-500">
                  {report.daily_breakdown.length} active day(s)
                </span>
              </div>
              {report.daily_breakdown.length === 0 ? (
                <p className="p-4 text-xs text-slate-500">
                  No bus crossings recorded in this {report.period} period yet.
                </p>
              ) : (
                <div className="overflow-x-auto">
                  <table className="w-full text-left text-xs">
                    <thead>
                      <tr className="bg-slate-50/70 border-b border-slate-200 text-[11px] uppercase text-slate-500">
                        <th className="py-2 px-3">Date</th>
                        <th className="py-2 px-2 text-center">In</th>
                        <th className="py-2 px-2 text-center">Early</th>
                        <th className="py-2 px-2 text-center">On Time</th>
                        <th className="py-2 px-2 text-center">Late</th>
                        <th className="py-2 px-3">Flag / Late Arrival Times</th>
                      </tr>
                    </thead>
                    <tbody className="divide-y divide-slate-100">
                      {report.daily_breakdown.map((drow) => (
                        <tr
                          key={drow.date_iso}
                          className={
                            drow.flagged_late
                              ? "bg-rose-50/90 border-l-4 border-l-rose-500"
                              : "bg-white"
                          }
                        >
                          <td className="py-2 px-3 font-medium text-slate-800 whitespace-nowrap">
                            {drow.date_label}{" "}
                            <span className="text-slate-400">({drow.day_name})</span>
                          </td>
                          <td className="py-2 px-2 text-center font-mono tabular-nums">{drow.entries}</td>
                          <td className="py-2 px-2 text-center font-mono tabular-nums text-sky-700">
                            {drow.early_count}
                          </td>
                          <td className="py-2 px-2 text-center font-mono tabular-nums text-emerald-700">
                            {drow.on_time_count}
                          </td>
                          <td className="py-2 px-2 text-center font-mono tabular-nums font-bold text-rose-700">
                            {drow.late_count}
                          </td>
                          <td className="py-2 px-3">
                            <div className="space-y-1">
                              {drow.flagged_late ? (
                                <div className="flex flex-wrap items-center gap-1.5">
                                  <StatusBadge value="Flagged" />
                                  <span className="text-rose-800 font-semibold">{drow.flag_reason}</span>
                                </div>
                              ) : drow.flag_reason ? (
                                <span className="text-amber-700 font-medium">{drow.flag_reason}</span>
                              ) : (
                                <span className="text-emerald-700 font-medium">All on schedule</span>
                              )}
                              {drow.late_times.length > 0 && (
                                <p className="text-[11px] font-mono text-rose-700">
                                  {drow.late_times.join(", ")}
                                </p>
                              )}
                            </div>
                          </td>
                        </tr>
                      ))}
                    </tbody>
                  </table>
                </div>
              )}
            </div>

            {/* Time Slot Breakdown */}
            <div className="border border-slate-200 rounded-lg overflow-hidden">
              <div className="px-4 py-2.5 bg-slate-50 border-b border-slate-200 flex items-center justify-between">
                <h4 className="text-xs font-bold uppercase tracking-wider text-slate-700">
                  Arrival Time Slot Summary
                </h4>
                <span className="text-[11px] text-slate-500">Target: 8:45 AM – 9:35 AM</span>
              </div>
              <div className="overflow-x-auto">
                <table className="w-full text-left text-xs">
                  <thead>
                    <tr className="bg-slate-50/70 border-b border-slate-200 text-[11px] uppercase text-slate-500">
                      <th className="py-2 px-3">Time Slot</th>
                      <th className="py-2 px-2">Window</th>
                      <th className="py-2 px-2 text-center">Arrivals</th>
                      <th className="py-2 px-2 text-center">Share</th>
                      <th className="py-2 px-3">Status</th>
                    </tr>
                  </thead>
                  <tbody className="divide-y divide-slate-100">
                    {report.time_slots.map((slot) => (
                      <tr
                        key={slot.slot_key}
                        className={
                          slot.flagged_late
                            ? "bg-rose-50/90 border-l-4 border-l-rose-500"
                            : "bg-white"
                        }
                      >
                        <td className="py-2 px-3 font-medium text-slate-800 whitespace-nowrap">
                          {slot.slot_label}
                        </td>
                        <td className="py-2 px-2">
                          <StatusBadge
                            value={
                              slot.category === "EARLY"
                                ? "Early"
                                : slot.category === "ON_TIME"
                                ? "On Time"
                                : "Late"
                            }
                          />
                        </td>
                        <td className="py-2 px-2 text-center font-mono tabular-nums font-semibold">
                          {slot.arrivals}
                        </td>
                        <td className="py-2 px-2 text-center font-mono tabular-nums text-slate-600">
                          {slot.share_pct}%
                        </td>
                        <td className="py-2 px-3">
                          {slot.flagged_late ? (
                            <StatusBadge value="Repeated Late" />
                          ) : slot.flag_reason ? (
                            <span className="text-amber-700 font-medium">{slot.flag_reason}</span>
                          ) : (
                            <span className="text-slate-400">Normal</span>
                          )}
                        </td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            </div>
          </div>
        </section>
      )}

      {selectedEvent && selectedEvent.snapshot_url && (
        <div
          className="fixed inset-0 z-50 flex items-center justify-center bg-slate-950/70 p-4 print:hidden"
          onClick={() => setSelectedEvent(null)}
        >
          <div
            className="bg-white border border-slate-200 rounded-2xl shadow-2xl max-w-2xl w-full overflow-hidden"
            onClick={(e) => e.stopPropagation()}
          >
            <div className="px-5 py-3.5 border-b border-slate-200 flex items-center justify-between">
              <div className="flex items-center gap-2.5">
                <StatusBadge value={selectedEvent.label} />
                <StatusBadge value={selectedEvent.punctuality_label} />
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
