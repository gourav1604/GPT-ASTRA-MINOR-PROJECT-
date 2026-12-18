import type { ActivityBucket } from "../api/types";

export function ActivityChart({ buckets, title }: { buckets: ActivityBucket[]; title: string }) {
  const max = Math.max(1, ...buckets.flatMap(b => [b.entries, b.exits]));
  const step = Math.ceil(max / 3);
  const top = step * 3;
  return (
    <section className="plate plot">
      <div className="row head">
        <h2>{title}</h2>
        <div className="group legend"><span>Entries</span><span>Exits</span></div>
      </div>
      {buckets.length ? <div className="plot-scroll">
        <div className="axis" style={{ minWidth: buckets.length * 36 }}>
          {[0, 1, 2, 3].map(i => <span key={i} className="rule" style={{ bottom: i / 3 * 100 + "%" }}>
            <span>{step * i}</span>
          </span>)}
          {buckets.map(({ label, entries, exits }, i) => (
            <div key={label} className="bars" role="img" tabIndex={0}
              aria-label={`${label}, ${entries} entries, ${exits} exits`}>
              <i style={{ height: entries / top * 100 + "%" }} />
              <i style={{ height: exits / top * 100 + "%" }} />
              <small className={i % 2 ? "minor-label" : ""}>{label}</small>
              <span className="chart-tooltip">{label} · {entries} in · {exits} out</span>
            </div>
          ))}
        </div>
      </div> : <div className="blank">No crossings in this period.</div>}
    </section>
  );
}
