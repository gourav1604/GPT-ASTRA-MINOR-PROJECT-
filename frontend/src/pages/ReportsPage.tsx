import { useState } from "react";
import { ArrowDownLeft, ArrowUpRight, Clock, TimerOff } from "lucide-react";
import type { ReportPeriod, ScheduleReport } from "../api/types";
import { useResource } from "../api/useResource";
import { ActivityChart } from "../components/ActivityChart";
import { Exports } from "../components/Records";
import { EmptyState, ErrorState, LoadingState } from "../components/StateViews";
import { useWorkspace } from "../context/WorkspaceContext";

const periods: Record<ReportPeriod, string> = {
  daily: "Daily", weekly: "Weekly", monthly: "Monthly", custom: "Custom",
};

export function ReportsPage() {
  const { source } = useWorkspace();
  const [period, setPeriod] = useState<ReportPeriod>("weekly");
  const [date, setDate] = useState("");
  const [end, setEnd] = useState("");
  const custom = period === "custom";
  const query = new URLSearchParams({ period, source });
  if (date) query.set(custom ? "from_date" : "date", date);
  if (custom && end) query.set("to_date", end);
  const missing = custom && (!date || !end);
  const invalid = custom && date > end;
  const { data, error, reload } = useResource<ScheduleReport>(invalid || missing ? null : `/api/events/report?${query}`);

  return (
    <div className="column report">
      <section className="plate panel report-filters no-print">
        <div className="switches" role="group" aria-label="Report period">
          {(Object.keys(periods) as ReportPeriod[]).map(key => (
            <button type="button" className="choice" key={key} aria-pressed={period === key}
              onClick={() => setPeriod(key)}>{periods[key]}</button>
          ))}
        </div>
        <div className="group wrap">
          <label className="field">{custom ? "From" : "Date in period"}
            <input type="date" value={date} onChange={e => setDate(e.target.value)} max={custom ? end : undefined} />
          </label>
          {custom && <label className="field">To
            <input type="date" value={end} min={date} onChange={e => setEnd(e.target.value)} />
          </label>}
          <button type="button" className="soft" onClick={() => {
            if (!custom && date) setDate("");
            else reload();
          }}>{!custom && date ? "Today" : "Refresh"}</button>
        </div>
      </section>
      {missing ? <EmptyState title="Choose a range" description="Select both dates to build the report." />
        : invalid ? <ErrorState message="The end date must be on or after the start date." />
        : error ? <ErrorState message={error} onRetry={reload} />
        : !data ? <LoadingState label="Preparing report…" />
        : <ReportContent report={data} exportPath={`/api/events/report/export?${query}`} />}
    </div>
  );
}

function ReportContent({ report, exportPath }: { report: ScheduleReport; exportPath: string }) {
  const { source } = useWorkspace();
  const tiles = [
    { label: "Entries", value: report.total_entries, Icon: ArrowUpRight },
    { label: "Exits", value: report.total_exits, Icon: ArrowDownLeft },
    { label: "On time", value: report.total_entries ? report.on_time_rate_pct + "%" : "—", Icon: Clock },
    { label: "Late arrivals", value: report.late_count, Icon: TimerOff },
  ];
  const days = [...report.daily_breakdown].sort((a, b) => a.date_iso.localeCompare(b.date_iso));
  return (
    <>
      <div className="row wrap report-heading">
        <div>
          <h2>{periods[report.period]} · {report.period_label}</h2>
          <p className="muted">{source === "demo" ? "Demo video" : "Live cameras"} · Entry window {report.schedule_window}</p>
        </div>
        {(report.total_entries + report.total_exits > 0) && <Exports path={exportPath} printable />}
      </div>
      <div className="stats">
        {tiles.map(({ Icon, label, value }) => (
          <div className="plate stat" key={label}>
            <span className="tile-icon"><Icon /></span>
            <div><div className="stat-name">{label}</div><strong className="value">{value}</strong></div>
          </div>
        ))}
      </div>
      {days.length > 1 && <div className="no-print">
        <ActivityChart title="Crossings by active day" buckets={days.map(day => ({
          label: day.date_iso.slice(8, 10) + "/" + day.date_iso.slice(5, 7), entries: day.entries, exits: day.exits,
        }))} />
      </div>}
      {!days.length ? <EmptyState title="No crossings" description="There were no recorded crossings during this period." /> : <>
        <section className="plate">
          <div className="row head wrap">
            <h2>Daily punctuality</h2>
            <span className="muted">{report.early_count} early · {report.on_time_count} on time · {report.late_count} late</span>
          </div>
          <div className="table-wrap">
            <table>
              <thead><tr>
                <th>Date</th><th>In</th><th>Out</th><th>Early</th><th>On time</th><th>Late</th><th>Late arrivals</th>
              </tr></thead>
              <tbody>{days.map(day => (
                <tr key={day.date_iso}>
                  <th>{day.date_label} · {day.day_name}</th>
                  <td>{day.entries}</td><td>{day.exits}</td><td>{day.early_count}</td>
                  <td>{day.on_time_count}</td><td className={day.late_count ? "exit" : ""}>{day.late_count}</td>
                  <td>
                    <span className={day.flagged_late ? "exit" : ""}>{day.flag_reason || "—"}</span>
                    {day.late_times.length > 0 && <p className="muted">{day.late_times.join(", ")}</p>}
                  </td>
                </tr>
              ))}</tbody>
            </table>
          </div>
        </section>
        <section className="plate">
          <div className="row head"><h2>Arrival times</h2><span className="muted">{report.flagged_slots_count} flagged</span></div>
          <div className="table-wrap">
            <table>
              <thead><tr><th>Time slot</th><th>Window</th><th>Arrivals</th><th>Share</th><th>Notes</th></tr></thead>
              <tbody>{report.time_slots.map(slot => (
                <tr key={slot.slot_key}>
                  <th>{slot.slot_label}</th>
                  <td>{slot.category === "ON_TIME" ? "On time" : slot.category === "EARLY" ? "Early" : "Late"}</td>
                  <td>{slot.arrivals}</td><td>{slot.share_pct}%</td>
                  <td className={slot.flagged_late ? "exit" : ""}>{slot.flag_reason || "—"}</td>
                </tr>
              ))}</tbody>
            </table>
          </div>
        </section>
      </>}
    </>
  );
}
