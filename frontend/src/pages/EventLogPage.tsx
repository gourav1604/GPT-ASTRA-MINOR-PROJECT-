import { useEffect, useState } from "react";
import { ChevronLeft, ChevronRight, RefreshCw, X } from "lucide-react";
import type { BusEventItem } from "../api/types";
import { useResource } from "../api/useResource";
import { Direction, EventDetails, Exports, Snapshot } from "../components/Records";
import { EmptyState, ErrorState, LoadingState } from "../components/StateViews";
import { useAuth } from "../context/AuthContext";
import { useWorkspace } from "../context/WorkspaceContext";

const pageSize = 20;
const defaults = { from_date: "", to_date: "", punctuality: "", event_type: "", include_ignored: false };

export function EventLogPage() {
  const { user } = useAuth();
  const { source, settings } = useWorkspace();
  const [filters, setFilters] = useState(defaults);
  const [offset, setOffset] = useState(0);
  const [selected, setSelected] = useState<BusEventItem>();

  const update = (patch: Partial<typeof filters>) => {
    setFilters({ ...filters, ...patch });
    setOffset(0);
  };
  useEffect(() => setOffset(0), [source]);

  const query = new URLSearchParams({ source });
  for (const [key, value] of Object.entries(filters)) {
    if (value) query.set(key, String(value));
  }
  const invalidRange = !!filters.from_date && !!filters.to_date && filters.from_date > filters.to_date;
  const path = `/api/events?${query}&limit=${pageSize}&offset=${offset}`;
  const { data, error, count, reload } = useResource<BusEventItem[]>(invalidRange ? null : path, !offset && !selected ? 5000 : 0);

  useEffect(() => {
    if (data && offset && offset >= count) setOffset(Math.max(0, offset - pageSize));
  }, [count, data, offset]);

  return (
    <div className="column">
      <section className="plate panel no-print">
        <div className="filter-grid">
          <label className="field">From
            <input type="date" value={filters.from_date} max={filters.to_date}
              onChange={e => update({ from_date: e.target.value })} />
          </label>
          <label className="field">To
            <input type="date" value={filters.to_date} min={filters.from_date}
              onChange={e => update({ to_date: e.target.value })} />
          </label>
          <label className="field">Direction
            <select value={filters.event_type} onChange={e => {
              const event_type = e.target.value;
              update({ event_type, punctuality: event_type === "ENTRY" ? filters.punctuality : "" });
            }}>
              <option value="">All crossings</option>
              <option value="ENTRY">Entry</option><option value="EXIT">Exit</option>
            </select>
          </label>
          <label className="field">Arrival
            <select value={filters.punctuality} onChange={e => {
              const punctuality = e.target.value;
              update({ punctuality, event_type: punctuality ? "ENTRY" : filters.event_type });
            }}>
              <option value="">All times</option>
              <option value="EARLY">Early</option><option value="ON_TIME">On time</option><option value="LATE">Late</option>
            </select>
          </label>
        </div>
        <div className="row wrap filter-footer">
          {user?.role === "admin" && <label className="check-field">
            <input type="checkbox" checked={filters.include_ignored} onChange={e => update({ include_ignored: e.target.checked })} />
            Include excluded crossings
          </label>}
          <div className="group wrap">
            {settings && <span className="muted">Entry window · {settings.entry_start} – {settings.entry_end}</span>}
            {Object.values(filters).some(Boolean) && <button type="button" className="link" onClick={() => update(defaults)}>
              <X />Clear filters
            </button>}
          </div>
        </div>
      </section>
      {invalidRange ? <ErrorState message="The end date must be on or after the start date." />
        : error ? <ErrorState message={error} onRetry={reload} />
        : !data ? <LoadingState label="Loading crossings…" />
        : !data.length ? <EmptyState title="No matching crossings" description="Try a different date range, filter or record source." />
        : <section className="plate register">
            <div className="row head wrap">
              <div className="group">
                <h2>{count} {source} {count === 1 ? "crossing" : "crossings"}</h2>
                <button type="button" className="icon-btn no-print" onClick={reload} aria-label="Refresh register">
                  <RefreshCw size={15} />
                </button>
              </div>
              <Exports path={`/api/events/export?${query}`} />
            </div>
            <div className="register-row register-header">
              <span>Snapshot</span><span>Direction</span><span>Date &amp; time</span><span>Arrival</span><span />
            </div>
            {data.map(event => (
              <button type="button" key={event.id} className="register-row" onClick={() => setSelected(event)}>
                <Snapshot event={event} className="thumb" />
                <span>
                  <Direction value={event.event_type} />
                  {event.ignored ? <small className="exit">Excluded</small>
                    : event.corrected_by && <small className="muted">Corrected</small>}
                </span>
                <span><time>{event.time}</time><small className="muted">{event.date}</small></span>
                {event.punctuality ? <span className={event.punctuality === "LATE" ? "exit" : "arrival"}>
                  {event.punctuality_label}<small className="muted">{event.schedule_detail}</small>
                </span> : <span className="muted">—</span>}
                <ChevronRight className="chev" />
              </button>
            ))}
            <div className="row head pagination">
              <span className="muted">{offset + 1} – {offset + data.length} of {count}</span>
              <div className="group no-print">
                <button type="button" className="soft" disabled={!offset} onClick={() => setOffset(offset - pageSize)}>
                  <ChevronLeft /> Previous
                </button>
                <button type="button" className="soft" disabled={offset + data.length >= count} onClick={() => setOffset(offset + pageSize)}>
                  Next <ChevronRight />
                </button>
              </div>
            </div>
          </section>}
      {selected && <EventDetails event={selected} onClose={() => setSelected(undefined)} onChanged={reload} />}
    </div>
  );
}
