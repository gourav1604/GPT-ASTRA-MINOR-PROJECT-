import { useState } from "react";
import { Link } from "react-router-dom";
import { ArrowDownLeft, ArrowRight, ArrowRightLeft, ArrowUpRight, Bus, ChevronRight, Film, Images } from "lucide-react";
import { useWorkspace } from "../context/WorkspaceContext";
import type { BusEventItem, EventSummary } from "../api/types";
import { useResource } from "../api/useResource";
import { ActivityChart } from "../components/ActivityChart";
import { GatePreview } from "../components/GatePreview";
import { Direction, EventDetails, Snapshot } from "../components/Records";
import { ErrorState, LoadingState } from "../components/StateViews";

export function DashboardPage() {
  const { source } = useWorkspace();
  const summary = useResource<EventSummary>(`/api/events/summary?source=${source}`, 4000);
  const recent = useResource<BusEventItem[]>(`/api/events?source=${source}&limit=2`, 4000);
  const [selected, setSelected] = useState<BusEventItem>();
  const [showLatest, setShowLatest] = useState(false);
  const reload = () => { summary.reload(); recent.reload(); };
  const data = summary.data;
  const error = summary.error || recent.error;
  if (error) return <ErrorState message={error} onRetry={reload} />;
  if (!data || !recent.data) return <LoadingState label="Loading dashboard…" />;

  const tiles = [
    { label: "Entries today", value: data.entries_today, Icon: ArrowUpRight },
    { label: "Exits today", value: data.exits_today, Icon: ArrowDownLeft },
    { label: "Inside now", value: data.inside_now, Icon: Bus, tip: "Estimate based on recorded entries and exits" },
    { label: "Total crossings", value: data.total_today, Icon: ArrowRightLeft, tip: "All crossings today" },
  ];
  const latest = recent.data.find(event => event.snapshot_url);
  const showSnapshot = latest && (source !== "demo" || showLatest);
  const showExamples = source === "demo" && recent.data.length === 0;

  return (
    <div className="column">
      <div className="stats">
        {tiles.map(({ label, value, Icon, tip }) => (
          <div className="plate stat" key={label} title={tip}>
            <span className="tile-icon"><Icon /></span>
            <div><div className="stat-name">{label}</div><strong className="value">{value}</strong></div>
          </div>
        ))}
      </div>
      <div className="pair">
        <section className="plate camera">
          <div className="row head gate-head">
            {source === "demo" && latest ? (
              <div className="switches" role="group" aria-label="Dashboard image">
                <button className="choice" aria-pressed={!showLatest} onClick={() => setShowLatest(false)}>Gate preview</button>
                <button className="choice" aria-pressed={showLatest} onClick={() => setShowLatest(true)}>Latest snapshot</button>
              </div>
            ) : <h2>{showSnapshot ? "Latest snapshot" : "Main gate preview"}</h2>}
            <Link to="/live" className="link">Live Monitor <ArrowUpRight /></Link>
          </div>
          {showSnapshot && latest ? (
            <button className="dashboard-shot" type="button" aria-label="View latest snapshot" onClick={() => setSelected(latest)}>
              <Snapshot event={latest} key={latest.id} />
              <span className="snapshot-label">
                <Direction value={latest.event_type} /><time>{latest.date !== data.date && latest.date + " · "}{latest.time}</time>
              </span>
            </button>
          ) : <GatePreview compact />}
        </section>
        <section className="plate recent">
          <div className="row head">
            {showExamples ? <>
              <h2>Explore the demo</h2>
            </> : <>
              <h2>Recent crossings</h2><Link to="/register" className="link">Register <ArrowRight /></Link>
            </>}
          </div>
          {showExamples ? <div className="logs">
            <Link className="log gate-action" to="/live?view=video">
              <span className="tile-icon"><Film /></span>
              <span><strong>Demo video</strong>Detect buses and save crossings</span>
              <ChevronRight className="chev" />
            </Link>
            <Link className="log gate-action" to="/live">
              <span className="tile-icon"><Images /></span>
              <span><strong>SISTec main gate</strong>Compare the IN and OUT gates</span>
              <ChevronRight className="chev" />
            </Link>
          </div> : recent.data.length ? <div className="logs">
            {recent.data.map(event => (
              <button className="log shot-tile" type="button" key={event.id} onClick={() => setSelected(event)}>
                <Snapshot event={event} />
                <span className="shot-meta">
                  <Direction value={event.event_type} />
                  <time>{event.time}</time>
                  {data.date !== event.date && <span className="muted">{event.date}</span>}
                </span>
                <ChevronRight className="chev" />
              </button>
            ))}
          </div> : (
            <div className="blank recent-empty">
              <span className="tile-icon"><Bus /></span>
              <strong>No {source} crossings yet</strong>
              <Link className="link" to="/live?view=phone">
                Open Live Monitor <ArrowRight />
              </Link>
            </div>
          )}
        </section>
      </div>
      <ActivityChart buckets={data.activity} title="Today's activity" />
      {selected && <EventDetails event={selected} onClose={() => setSelected(undefined)} onChanged={reload} />}
    </div>
  );
}
