import { useEffect, useRef, useState, type RefObject } from "react";
import { Link, useSearchParams } from "react-router-dom";
import {
  ArrowDownLeft, ArrowUpRight, Film, Image as ImageIcon, Laptop, Maximize, Minimize, Pause,
  Play, RotateCcw, SlidersHorizontal, Smartphone, Square, Video, Volume2, VolumeX, X,
} from "lucide-react";
import { apiRequest } from "../api/client";
import type { BusEventItem } from "../api/types";
import {
  activeSource, message, selectCamera, selectDemo, sourceFromView, sourceNames, statusFor,
  useCameraStatus, useFrame, viewNames, type CameraSettings, type Source, type Sources,
} from "../components/camera";
import { DirectionTag, GatePreview, referencePhoto, type Direction } from "../components/GatePreview";
import { PhonePairing } from "../components/PhonePairing";
import { ErrorState, LoadingState } from "../components/StateViews";
import { VirtualLineCanvas } from "../components/VirtualLineCanvas";
import { useAuth } from "../context/AuthContext";
import { useWorkspace } from "../context/WorkspaceContext";
import { playCrossingChime, unlockCrossingAudio } from "../utils/sound";

type View = Source | "GATE";
type Snapshot = { url: string; title: string; detail: string };
type Action = "start" | "stop" | "pause" | "resume" | "restart";
const icons = { GATE: ImageIcon, RECORDED_VIDEO: Film, PHONE_CAMERA: Smartphone, WEBCAM: Laptop, RTSP: Video };
const apiBase = { RECORDED_VIDEO: "/api/camera", PHONE_CAMERA: "/api/phone", WEBCAM: "/api/live", RTSP: "/api/camera" };

function duration(seconds: number) {
  const whole = Math.floor(seconds);
  return `${Math.floor(whole / 60)}:${String(whole % 60).padStart(2, "0")}`;
}

function SnapshotDialog({ snap, close }: { snap: Snapshot; close: () => void }) {
  const dialog = useRef<HTMLDialogElement>(null);
  useEffect(() => {
    const el = dialog.current;
    el?.showModal();
    return () => el?.close();
  }, []);
  return (
    <dialog className="am-modal" ref={dialog} aria-label={snap.title} onCancel={close}>
      <div className="am-bar">
        <h2>{snap.title}</h2><button className="am-btn" onClick={close} aria-label="Close snapshot"><X size={17} /></button>
      </div>
      <img src={snap.url} alt={snap.title} />
      <div className="am-bar">{snap.detail}</div>
    </dialog>
  );
}

function Expand({ container }: { container: RefObject<HTMLDivElement> }) {
  const [active, setActive] = useState(false);
  const [fallback, setFallback] = useState(false);
  useEffect(() => {
    const el = container.current;
    el?.classList.toggle("am-expanded", fallback);
    const change = () => setActive(!!document.fullscreenElement);
    const escape = (e: KeyboardEvent) => {
      if (e.key === "Escape" && fallback) {
        el?.classList.remove("am-expanded");
        setFallback(false);
      }
    };
    document.addEventListener("fullscreenchange", change);
    document.addEventListener("keydown", escape);
    return () => {
      document.removeEventListener("fullscreenchange", change);
      document.removeEventListener("keydown", escape);
      el?.classList.remove("am-expanded");
    };
  }, [container, fallback]);

  async function toggle() {
    const el = container.current;
    if (!el) return;
    if (document.fullscreenElement) {
      await document.exitFullscreen();
    } else if (fallback) {
      el.classList.remove("am-expanded");
      setFallback(false);
    } else {
      try { await el.requestFullscreen(); }
      catch { setFallback(true); }
    }
  }
  return (
    <button className="am-btn" aria-label={active || fallback ? "Restore monitor" : "Full screen"} onClick={() => void toggle()}>
      {active || fallback ? <Minimize size={18} /> : <Maximize size={18} />}
    </button>
  );
}

function ReferencePanel() {
  const [params] = useSearchParams();
  const [direction, setDirection] = useState<Direction>(params.get("example") === "ENTRY" ? "ENTRY" : "EXIT");
  const [open, setOpen] = useState(false);
  const container = useRef<HTMLDivElement>(null);
  return (
    <div className="am-player" ref={container}>
      <GatePreview direction={direction} />
      <div className="am-bar am-examples">
        <div className="am-wrap" role="group" aria-label="Choose reference image">
          {(["ENTRY", "EXIT"] as const).map((d) => (
            <button className={d === "ENTRY" ? "am-shot" : "am-shot am-exit"} key={d}
              aria-pressed={direction === d} onClick={() => setDirection(d)}>
              <img src={referencePhoto(d)} alt="" />
              <span>
                <strong>{d === "ENTRY" ? <><ArrowUpRight size={15} />Entry</> : <><ArrowDownLeft size={15} />Exit</>}</strong>
                {d === "ENTRY" ? "Into campus" : "Out of campus"}
              </span>
            </button>
          ))}
        </div>
        <div className="am-wrap">
          <button className="am-btn" onClick={() => setOpen(true)}><ImageIcon size={16} />View image</button>
          <Expand container={container} />
        </div>
      </div>
      {open && <SnapshotDialog snap={{
        url: referencePhoto(direction), title: direction === "ENTRY" ? "Campus entry" : "Campus exit",
        detail: "SISTec reference image · No event recorded",
      }} close={() => setOpen(false)} />}
    </div>
  );
}

async function waitForStop() {
  for (let attempt = 0; attempt < 60; attempt++) {
    const { running } = await apiRequest<Sources["video"]>("/api/monitor/status");
    if (!running) return;
    await new Promise((resolve) => window.setTimeout(resolve, 150));
  }
  throw new Error("Camera is still stopping. Wait for it to stop and press Start.");
}

function DetectionPanel({ source, cameras, admin, refresh, offline }: {
  source: Source;
  cameras: Sources;
  admin: boolean;
  refresh: () => void;
  offline: boolean;
}) {
  const [busy, setBusy] = useState<Action | null>(null);
  const [error, setError] = useState("");
  const [last, setLast] = useState<BusEventItem | null>(null);
  const [snapshot, setSnapshot] = useState<Snapshot | null>(null);
  const [flash, setFlash] = useState<Direction | null>(null);
  const [muted, setMuted] = useState(() => localStorage.getItem("astra-muted") === "true");
  const [streamError, setStreamError] = useState(false);
  const [attempt, retry] = useState(0);
  const [savedVideo, setSavedVideo] = useState<string | null>(null);
  const player = useRef<HTMLDivElement>(null);
  const lastSeq = useRef<number | null>(null);
  const timer = useRef<number>();
  const { phone, video, webcam } = cameras;
  const status = statusFor(cameras, source);
  const recorded = source === "RECORDED_VIDEO";
  const mobile = source === "PHONE_CAMERA";
  const rtsp = source === "RTSP";
  const browser = mobile && phone.phone_mode === "BROWSER";
  const selected = video.source_type === source;
  const running = status.running;
  const paused = status.status === "PAUSED";
  const transition = ["STARTING", "STOPPING", "FINALIZING"].includes(status.status);
  const hasVideo = selected && !!video.source_label;
  const canStream = !offline && (!mobile || phone.connected);
  const base = apiBase[source];
  const eventSource = recorded ? "demo" : "live";
  const setup = `/camera?view=${viewNames[source]}`;
  const sessionId = status.session_id;
  const recordedStream = recorded && running && hasVideo && video.has_frame && sessionId && canStream
    ? `/api/monitor/recorded-stream?session_id=${encodeURIComponent(sessionId)}&attempt=${attempt}` : null;
  const stillUrl = !recordedStream && (recorded || rtsp) && hasVideo && !offline && (video.has_frame || (recorded && !running))
    ? `/api/monitor/frame?seq=${video.frame_seq}&retry=${attempt}` : null;
  const still = useFrame(stillUrl, stillUrl ? sessionId || video.source_label : null);
  const preview = !running && browser && admin && phone.connected;
  const stream = recordedStream ?? (canStream && (mobile || source === "WEBCAM") && (running || preview)
    ? `${base}/stream?attempt=${attempt}&preview=${preview ? 1 : 0}` : null);

  useEffect(() => {
    if (!admin || !recorded || hasVideo) return;
    const controller = new AbortController();
    apiRequest<CameraSettings>("/api/camera", { signal: controller.signal })
      .then((cfg) => setSavedVideo(cfg.masked_video_uri || null))
      .catch((e) => { if (!controller.signal.aborted) setError(message(e)); });
    return () => controller.abort();
  }, [admin, recorded, hasVideo]);

  useEffect(() => {
    if (!streamError) return;
    const tid = window.setTimeout(() => { retry((n) => n + 1); setStreamError(false); }, 2500);
    return () => window.clearTimeout(tid);
  }, [streamError]);

  useEffect(() => {
    if (lastSeq.current !== null && status.event_seq > lastSeq.current && status.last_event_type) {
      if (!muted) playCrossingChime(status.last_event_type);
      setFlash(status.last_event_type);
      window.clearTimeout(timer.current);
      timer.current = window.setTimeout(() => setFlash(null), 1800);
    }
    lastSeq.current = status.event_seq;
  }, [status.event_seq, status.last_event_type, muted]);
  useEffect(() => () => window.clearTimeout(timer.current), []);

  // Only show real snapshots from this run. A restart or source change can't inherit an old crossing.
  useEffect(() => {
    setLast(null);
    if (!sessionId || !status.last_event_type) return;
    const controller = new AbortController();
    const qs = new URLSearchParams({ source: eventSource, session_id: sessionId, limit: "1" });
    apiRequest<BusEventItem[]>(`/api/events?${qs}`, { signal: controller.signal })
      .then((items) => { if (!controller.signal.aborted) setLast(items[0] ?? null); })
      .catch((e) => { if (!controller.signal.aborted) setError(message(e)); });
    return () => controller.abort();
  }, [eventSource, sessionId, status.event_seq, status.last_event_type, running]);

  async function action(command: Action) {
    if (busy) return;
    if (!muted) unlockCrossingAudio();
    setError("");
    setBusy(command);
    try {
      if (command === "restart") {
        await apiRequest(`${base}/stop`, { method: "POST" });
        await waitForStop();
      }
      if (command === "start" || command === "restart") {
        if (recorded && !hasVideo) {
          const cfg = await apiRequest<CameraSettings>("/api/camera");
          if (cfg.masked_video_uri) await selectCamera({ source_type: source });
          else await selectDemo();
        } else if (!selected) {
          await selectCamera({ source_type: source });
        }
        const payload = mobile ? { phone_mode: phone.phone_mode }
          : source === "WEBCAM" ? { source: "webcam", camera_index: webcam.camera_index } : undefined;
        const next = await apiRequest<Sources["video"] | Sources["phone"] | Sources["webcam"]>(
          `${base}/start`, { method: "POST", body: JSON.stringify(payload) },
        );
        lastSeq.current = next.event_seq;
        setFlash(null);
        setLast(null);
        retry((n) => n + 1);
      } else {
        await apiRequest(`${base}/${command}`, { method: "POST" });
      }
    } catch (e) {
      setError(message(e));
    } finally {
      refresh();
      setBusy(null);
    }
  }

  function toggleSound() {
    if (muted) {
      unlockCrossingAudio();
      playCrossingChime("ENTRY");
    }
    setMuted(!muted);
    localStorage.setItem("astra-muted", String(!muted));
  }

  const canStart = !offline && !busy && !transition && (!rtsp || hasVideo) &&
    (!recorded || hasVideo || !!savedVideo || video.demo_available) &&
    (!mobile || (browser ? phone.connected : !!phone.masked_stream_url));
  const previewImage = preview ? stream : (recorded && video.processed_frames === 0 && !running ? still : null);
  const image = stream || still;
  const statusText = offline ? "Offline" : paused ? "Paused"
    : status.status === "FINALIZING" ? "Finishing detection" : transition ? (status.status === "STOPPING" ? "Stopping" : "Starting")
    : running ? (mobile && !phone.connected ? "Reconnecting" : "Detecting")
    : status.status === "COMPLETED" ? "Completed" : browser && phone.connected ? "Connected · Preview only" : "Stopped";
  const upload = recorded && admin && !running && !hasVideo;
  const needsPhone = browser && !phone.connected && !running && admin;
  const errorText = error || (selected ? status.error_message : null);
  const durationSec = video.duration_sec || (video.source_fps ? video.total_frames / video.source_fps : 0);

  return (
    <>
      {errorText && <ErrorState message={errorText} />}
      <div className="am-player" ref={player}>
        <div className={`am-stage ${flash ? "am-flash-" + flash : ""}`}>
          {offline ? <div className="am-empty">Camera status unavailable. Reconnecting…</div>
            : needsPhone ? <PhonePairing phone={phone} refresh={refresh} compact />
            : streamError || still === null ?
              <div className="am-empty">
                {streamError ? "Stream interrupted. Reconnecting…" : "Could not load the current frame."}
                <button className="am-btn" onClick={() => { retry((n) => n + 1); setStreamError(false); }}>Retry</button>
              </div>
            : previewImage ? <VirtualLineCanvas imageUrl={previewImage}
                calibration={{ ...status, hysteresis_margin: .025 }} onImageError={() => setStreamError(true)} />
            : image ? <img className="am-feed" src={image} alt={sourceNames[source]} onError={() => setStreamError(true)} />
            : <div className="am-empty">
                <Video size={30} />
                {running ? (mobile && !phone.connected ? "Waiting for phone frames. Keep the phone camera open." : "Waiting for the first frame…")
                  : upload && savedVideo ? `Start detection on ${savedVideo} or choose a different recording in Camera Setup.`
                  : upload ? (video.demo_available ? "Start the included SISTec demo or upload a recording in Camera Setup." : "Upload a recording in Camera Setup to begin detection.")
                  : recorded && hasVideo ? "Loading preview…"
                  : mobile && !browser && !phone.masked_stream_url ? "Set the phone IP camera URL in Camera Setup."
                  : `${sourceNames[source]} is stopped.`}
                {admin && !running && <Link to={setup} className="am-btn">Camera Setup</Link>}
              </div>}
          {flash && <div role="status" className="am-alert"><DirectionTag direction={flash} /></div>}
        </div>
        <div className="am-controls">
          <span className="am-state">{busy ? "Please wait…" : statusText}</span>
          {admin && (!running ? (
            <button className="am-btn am-key" disabled={!canStart} onClick={() => void action("start")}>
              <Play size={15} />{recorded && !hasVideo && !savedVideo && video.demo_available ? "Start demo" : "Start detection"}
            </button>
          ) : <>
            {recorded && <>
              <button className="am-btn" disabled={!!busy || transition} onClick={() => void action(paused ? "resume" : "pause")}>
                {paused ? <><Play size={15} />Resume</> : <><Pause size={15} />Pause</>}
              </button>
              <button className="am-btn" disabled={!!busy || transition} onClick={() => void action("restart")}>
                <RotateCcw size={15} />Restart
              </button>
            </>}
            <button className="am-btn am-stop" disabled={!!busy || status.status === "STOPPING"} onClick={() => void action("stop")}>
              <Square size={14} />Stop
            </button>
          </>)}
          {recorded && hasVideo && video.total_frames > 0 && (
            <span className="am-progress">
              <progress max={100} value={video.progress_pct} aria-label="Detection progress" />
              {durationSec ? `${duration(durationSec * video.progress_pct / 100)} / ${duration(durationSec)}` : `${video.progress_pct}%`}
            </span>
          )}
          <div className="am-wrap am-right">
            <button className="am-btn" aria-label={muted ? "Enable sound alerts" : "Mute sound alerts"}
              title={muted ? "Enable sound alerts" : "Mute sound alerts"} onClick={toggleSound}>
              {muted ? <VolumeX size={18} /> : <Volume2 size={18} />}
            </button>
            <Expand container={player} />
          </div>
        </div>
      </div>
      <div className="am-bar">
        <div className="am-wrap">
          {last?.snapshot_url && <img className="am-thumb" src={last.snapshot_url} alt="Last crossing" />}
          <div>
            <p>Latest crossing</p>
            <strong aria-live="polite">{last ? `${last.label} · ${last.date} · ${last.time}` :
              status.last_event_text || "No crossings this session"}</strong>
          </div>
        </div>
        {last?.snapshot_url && <button className="am-btn" onClick={() => setSnapshot({
          url: last.snapshot_url!, title: `Bus ${last.label.toLowerCase()}`, detail: `${last.date} · ${last.time} · ${sourceNames[source]}`,
        })}><ImageIcon size={15} />View snapshot</button>}
      </div>
      <div className="am-details">
        <span>{recorded || rtsp ? hasVideo ? video.source_label : sourceNames[source] : sourceNames[source]}</span>
        {mobile && <span>{phone.connected ? "Connected" : "Not connected"}</span>}
        {recorded && !!video.source_fps && <span>{video.source_fps.toFixed(1)} source FPS</span>}
        <span>{status.fps.toFixed(1)} {recorded ? "detection FPS" : "FPS"}</span>
        <span>{status.active_tracks.length} tracked</span>
        <span>{status.suppressed_duplicates} duplicates blocked</span>
        {status.active_tracks.map((t) => <span key={t.track_id}>Bus confidence {Math.round(t.conf * 100)}%</span>)}
      </div>
      {snapshot && <SnapshotDialog snap={snapshot} close={() => setSnapshot(null)} />}
    </>
  );
}

export function LiveMonitorPage() {
  const { user } = useAuth();
  const { setSource } = useWorkspace();
  const admin = user?.role === "admin";
  const [search, setSearch] = useSearchParams();
  const { cameras, error, refresh } = useCameraStatus(true);
  const active = cameras && activeSource(cameras);
  const chosen: View = sourceFromView(search) ?? "GATE";
  const [view, setView] = useState<View | null>(null);
  const selected = view ?? active ?? chosen;

  useEffect(() => {
    if (cameras && !view) setView(active ?? chosen);
  }, [active, cameras, chosen, view]);
  useEffect(() => {
    setSource(selected === "GATE" || selected === "RECORDED_VIDEO" ? "demo" : "live");
  }, [setSource, selected]);

  if (!cameras) return error ? <ErrorState message={error} onRetry={refresh} /> : <LoadingState label="Checking cameras…" />;

  const tabs: View[] = ["GATE", "RECORDED_VIDEO", "PHONE_CAMERA"];
  for (const id of ["WEBCAM", "RTSP"] as const) {
    if (active === id || selected === id || cameras.video.source_type === id) tabs.push(id);
  }
  function switchView(id: View) {
    setView(id);
    setSearch(id === "GATE" ? {} : { view: viewNames[id] }, { replace: true });
  }
  const setupPath = selected === "GATE" ? "/camera" : `/camera?view=${viewNames[selected]}`;

  return (
    <div className="am-root">
      {error && <ErrorState message={error} onRetry={refresh} />}
      {active && active !== selected && (
        <div className="am-warning">
          {sourceNames[active]} is active. <button onClick={() => switchView(active)}>Return to detection</button>
        </div>
      )}
      <section className="am-panel">
        <div className="am-bar">
          <div className="am-switch">
            {tabs.map((id) => {
              const Icon = icons[id];
              return <button key={id} aria-pressed={selected === id} onClick={() => switchView(id)}>
                <Icon size={15} />{id === "GATE" ? "Gate preview" : sourceNames[id]}
              </button>;
            })}
          </div>
          {admin && <Link className="am-btn" to={setupPath}><SlidersHorizontal size={15} />Virtual line</Link>}
        </div>
        {selected === "GATE" ? <ReferencePanel />
          : active && active !== selected ? <div className="am-stage"><div className="am-empty">
              Stop {sourceNames[active]} before starting another source.
              <button className="am-btn am-key" onClick={() => switchView(active)}>Show active camera</button>
            </div></div>
          : <DetectionPanel key={selected} source={selected} cameras={cameras} admin={admin}
              refresh={refresh} offline={!!error} />}
      </section>
    </div>
  );
}
