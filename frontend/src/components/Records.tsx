import { useEffect, useRef, useState, type FormEvent } from "react";
import { ArrowDownLeft, ArrowUpRight, Download, FileSpreadsheet, ImageOff, Printer, X } from "lucide-react";
import { apiResponse, downloadFile } from "../api/client";
import { useResource } from "../api/useResource";
import type { BusEventItem, Correction } from "../api/types";
import { useAuth } from "../context/AuthContext";
import { useWorkspace } from "../context/WorkspaceContext";
import { ErrorState } from "./StateViews";

export function Direction({ value }: { value: BusEventItem["event_type"] }) {
  return value === "ENTRY"
    ? <span className="etype entry"><ArrowUpRight /> Entry</span>
    : <span className="etype exit"><ArrowDownLeft /> Exit</span>;
}

export function Snapshot({ event, className = "shot-img" }: { event: BusEventItem; className?: string }) {
  const [failed, setFailed] = useState(false);
  if (!event.snapshot_url || failed) {
    return <span className={className + " missing-image"} role="img" aria-label="Snapshot unavailable"><ImageOff size={18} /></span>;
  }
  return (
    <img className={className} src={event.snapshot_url} loading="lazy"
      alt={`${event.label} · ${event.date} · ${event.time}`} onError={() => setFailed(true)} />
  );
}

export function Exports({ path, printable = false }: { path: string; printable?: boolean }) {
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  async function run(format: "csv" | "xlsx") {
    setBusy(true);
    setError("");
    try {
      await downloadFile(`${path}&format=${format}`, `gatescribe.${format}`);
    } catch (err) {
      setError(err instanceof Error ? err.message : "Could not export.");
    } finally {
      setBusy(false);
    }
  }

  return (
    <div className="export-actions no-print">
      <div className="group wrap">
        <button className="soft" type="button" disabled={busy} onClick={() => run("csv")}>
          <Download />CSV
        </button>
        <button className="soft" type="button" disabled={busy} onClick={() => run("xlsx")}>
          <FileSpreadsheet />Excel
        </button>
        {printable && <button className="soft" type="button" onClick={() => window.print()}>
          <Printer />Print / PDF
        </button>}
      </div>
      {error && <ErrorState message={error} />}
    </div>
  );
}

interface DetailProps {
  event: BusEventItem;
  onClose: () => void;
  onChanged: () => void;
}

export function EventDetails({ event, onClose, onChanged }: DetailProps) {
  const dialog = useRef<HTMLDialogElement>(null);
  const { user } = useAuth();
  const { settings } = useWorkspace();
  const admin = user?.role === "admin";
  const [ignored, setIgnored] = useState(event.ignored);
  const [direction, setDirection] = useState(event.event_type);
  const [note, setNote] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const path = `/api/events/${event.id}`;
  const history = useResource<Correction[]>(admin ? path + "/history" : null);

  useEffect(() => {
    const element = dialog.current!;
    element.showModal();
    return () => element.close();
  }, []);

  async function save(e: FormEvent) {
    e.preventDefault();
    setError("");
    setBusy(true);
    try {
      await apiResponse(path, {
        method: "PATCH",
        body: JSON.stringify({ event_type: direction, ignored, note: note.trim() }),
      });
      onChanged();
      onClose();
    } catch (err) {
      setError(err instanceof Error ? err.message : "Could not save correction.");
    } finally {
      setBusy(false);
    }
  }

  return (
    <dialog ref={dialog} className="record-dialog plate" aria-labelledby="detail-title"
      onCancel={e => { e.preventDefault(); if (!busy) onClose(); }}>
      <div className="row head">
        <h2 id="detail-title">Crossing #{event.id}</h2>
        <button type="button" className="icon-btn" disabled={busy} onClick={onClose} aria-label="Close crossing"><X size={19} /></button>
      </div>
      <div className="column details">
        <div className="group wrap">
          <Direction value={event.event_type} />
          <time>{event.date} · {event.time}</time>
          {event.punctuality && <span>{event.punctuality_label} · {event.schedule_detail}</span>}
          {event.ignored && <strong className="exit">Excluded</strong>}
        </div>
        {event.snapshot_url ? <Snapshot event={event} className="detail-image" /> : <p className="muted">No snapshot was saved for this crossing.</p>}
        {admin && <>
          <form onSubmit={save} className="column correction">
            <h2>Correct this record</h2>
            <div className="group wrap">
              <label className="field">Direction
                <select value={direction} onChange={e => setDirection(e.target.value as typeof direction)}>
                  <option value="ENTRY">Entry</option><option value="EXIT">Exit</option>
                </select>
              </label>
              <label className="check-field"><input type="checkbox" checked={ignored} onChange={e => setIgnored(e.target.checked)} />
                Exclude from counts and reports
              </label>
            </div>
            <label className="field">Reason
              <input value={note} required maxLength={200} placeholder="Why does this record need a correction?"
                onChange={e => setNote(e.target.value)} />
            </label>
            {error && <ErrorState message={error} />}
            <div className="group">
              <button type="submit" className="solid" disabled={busy || !note.trim()}>
                {busy ? "Saving…" : "Save correction"}
              </button>
            </div>
          </form>
          {history.error && <ErrorState message={history.error} onRetry={history.reload} />}
          {!!history.data?.length && <section className="column correction">
            <h2>Correction history</h2>
            {history.data.map((item, i) => (
              <div key={i} className="history-entry">
                <strong>{item.changed_by} · {item.event_type === "ENTRY" ? "Entry" : "Exit"}{item.ignored && " · Excluded"}</strong>
                <span className="muted"> · {new Date(item.changed_at).toLocaleString("en-GB", { timeZone: settings?.timezone })}</span>
                <p>{item.note}</p>
              </div>
            ))}
          </section>}
        </>}
      </div>
    </dialog>
  );
}
