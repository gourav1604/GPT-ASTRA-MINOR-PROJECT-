import { useRef, useState, type FormEvent } from "react";
import { Download, Laptop, Moon, RotateCcw, Save, Sun, Upload } from "lucide-react";
import { apiRequest, downloadFile } from "../api/client";
import type { Settings } from "../api/types";
import { ErrorState, LoadingState } from "../components/StateViews";
import { useAuth } from "../context/AuthContext";
import { useWorkspace } from "../context/WorkspaceContext";

const themes = [
  { id: "system", label: "System", Icon: Laptop },
  { id: "light", label: "Light", Icon: Sun },
  { id: "dark", label: "Dark", Icon: Moon },
] as const;

export function SettingsPage() {
  const { user } = useAuth();
  const { theme, setTheme, settings, setSettings, settingsError, reloadSettings } = useWorkspace();
  const fileInput = useRef<HTMLInputElement>(null);
  const [busy, setBusy] = useState(false);
  const [notice, setNotice] = useState("");
  const [error, setError] = useState("");
  const admin = user?.role === "admin";

  async function run(action: () => Promise<string>) {
    setError("");
    setNotice("");
    setBusy(true);
    try {
      setNotice(await action());
    } catch (err) {
      setError(err instanceof Error ? err.message : "The operation could not be completed.");
    } finally {
      setBusy(false);
    }
  }

  function save(e: FormEvent<HTMLFormElement>) {
    e.preventDefault();
    const data = new FormData(e.currentTarget);
    const entry_start = String(data.get("entry_start"));
    const entry_end = String(data.get("entry_end"));
    const retention_days = Number(data.get("retention_days"));
    if (entry_end <= entry_start) {
      setNotice("");
      setError("Entry end must be later than entry start.");
      return;
    }
    if (retention_days && retention_days !== settings?.retention_days &&
      !window.confirm(`Delete snapshots older than ${retention_days} days now and automatically in future? This cannot be undone. The event records will be kept.`)) return;
    void run(async () => {
      const updated = await apiRequest<Settings>("/api/settings", {
        method: "PUT",
        body: JSON.stringify({ entry_start, entry_end, retention_days }),
      });
      setSettings(updated);
      return "Guard room settings saved.";
    });
  }

  function restore(file: File | undefined) {
    if (!file || !window.confirm(`Merge records from “${file.name}” into the register? Existing records will be kept.`)) return;
    void run(async () => {
      const body = new FormData();
      body.set("file", file);
      const result = await apiRequest<{ restored: number; skipped: number }>("/api/events/restore", { method: "POST", body });
      return `Restored ${result.restored} records. Skipped ${result.skipped}.`;
    });
  }

  function resetDemo() {
    if (!window.confirm("Permanently delete all demo crossings and their snapshots? Live camera records will stay intact.")) return;
    void run(async () => {
      const result = await apiRequest<{ deleted: number }>("/api/events?source=demo", { method: "DELETE" });
      return `Removed ${result.deleted} demo records.`;
    });
  }

  return (
    <div className="column preferences">
      <section className="plate panel row wrap">
        <div><h2>Appearance</h2><p className="muted">Saved on this device</p></div>
        <div className="switches" role="group" aria-label="Theme">
          {themes.map(({ id, Icon, label }) => (
            <button key={id} type="button" className="choice" aria-pressed={theme === id} onClick={() => setTheme(id)}>
              <Icon />{label}
            </button>
          ))}
        </div>
      </section>
      {settingsError ? <ErrorState message={settingsError} onRetry={reloadSettings} />
        : !settings ? <LoadingState label="Loading preferences…" />
        : <form className="plate panel column" onSubmit={save}>
            <div>
              <h2>Entry schedule</h2>
              <p className="muted">All reports use the current window in {settings.timezone}. Exits are excluded from punctuality.</p>
            </div>
            <fieldset disabled={!admin || busy} className="settings-fields">
              <label className="field">Entry start
                <input type="time" name="entry_start" required defaultValue={settings.entry_start} />
              </label>
              <label className="field">Entry end
                <input type="time" name="entry_end" required defaultValue={settings.entry_end} />
              </label>
              {admin && <label className="field">Keep snapshots for (days)
                <input type="number" min={0} max={3650} step={1} required name="retention_days" defaultValue={settings.retention_days} />
              </label>}
            </fieldset>
            {admin && <>
              <p className="muted">Set retention to 0 to keep snapshots indefinitely. A positive limit permanently removes older images and keeps the event records.</p>
              <div><button className="solid" type="submit" disabled={busy}><Save size={15} /> Save settings</button></div>
            </>}
          </form>}
      {notice && <p role="status" className="notice">{notice}</p>}
      {error && <ErrorState message={error} />}
      {admin && <>
        <section className="plate panel row wrap">
          <div><h2>Register backup</h2><p className="muted">Download a ZIP archive or merge a previous backup.</p></div>
          <div className="group wrap">
            <button type="button" className="soft" disabled={busy} onClick={() => run(async () => {
              await downloadFile("/api/events/backup", "gatescribe-backup.zip");
              return "Backup download started.";
            })}><Download />Backup ZIP</button>
            <input hidden type="file" ref={fileInput} accept=".zip" onChange={e => {
              restore(e.currentTarget.files?.[0]);
              e.currentTarget.value = "";
            }} />
            <button className="soft" type="button" disabled={busy} onClick={() => fileInput.current?.click()}>
              <Upload />Restore
            </button>
          </div>
        </section>
        <section className="plate panel row wrap">
          <div><h2>Reset demo</h2><p className="muted">Clears recorded video crossings and snapshots. Stop detection first.</p></div>
          <button type="button" className="soft danger" disabled={busy} onClick={resetDemo}><RotateCcw /> Reset demo</button>
        </section>
      </>}
    </div>
  );
}
