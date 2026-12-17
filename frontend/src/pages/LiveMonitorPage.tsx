import React, { useCallback, useEffect, useRef, useState } from "react";
import { Link } from "react-router-dom";
import { Activity, Cpu, Play, ShieldCheck, Square, Volume2, VolumeX } from "lucide-react";
import { ApiError, apiRequest, fetchAuthorizedFrameBlobUrl, getStoredToken } from "../api/client";
import type { LiveStatus, MonitorStatus, PhoneStatus } from "../api/types";
import { ErrorState, LoadingState, OfflineState } from "../components/StateViews";
import { StatusBadge } from "../components/StatusBadge";
import { VirtualLineCanvas } from "../components/VirtualLineCanvas";
import { useAuth } from "../context/AuthContext";
import { playCrossingChime, unlockCrossingAudio } from "../utils/sound";

function formatLiveBadgeLabel(rawStatus: string): string {
  if (rawStatus === "RUNNING" || rawStatus === "STARTING") return "Running";
  if (rawStatus === "ERROR" || rawStatus === "FAILED") return "Error";
  return "Stopped";
}

export const LiveMonitorPage: React.FC = () => {
  const { user } = useAuth();
  const isAdmin = user?.role === "admin";

  const [status, setStatus] = useState<MonitorStatus | null>(null);
  const [liveStatus, setLiveStatus] = useState<LiveStatus | null>(null);
  const [phoneStatus, setPhoneStatus] = useState<PhoneStatus | null>(null);
  const [frameUrl, setFrameUrl] = useState<string | null>(null);
  const [streamKey, setStreamKey] = useState(0);
  const [soundEnabled, setSoundEnabled] = useState(true);
  const [flashType, setFlashType] = useState<"ENTRY" | "EXIT" | null>(null);
  const [toastText, setToastText] = useState<string | null>(null);
  const [loading, setLoading] = useState(true);
  const [offline, setOffline] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [actionBusy, setActionBusy] = useState(false);

  const lastSeqRef = useRef<number>(-1);
  const frameUrlRef = useRef<string | null>(null);
  const prevEventSeqRef = useRef<number | null>(null);
  const soundEnabledRef = useRef<boolean>(true);
  const flashTimerRef = useRef<number | null>(null);

  useEffect(() => {
    soundEnabledRef.current = soundEnabled;
  }, [soundEnabled]);

  const triggerCrossingAlert = useCallback(
    (direction: "ENTRY" | "EXIT", text: string | null) => {
      if (flashTimerRef.current !== null) {
        window.clearTimeout(flashTimerRef.current);
      }
      setFlashType(direction);
      setToastText(
        text || (direction === "ENTRY" ? "Bus Entered Logged" : "Bus Exited Logged")
      );
      if (soundEnabledRef.current) {
        playCrossingChime(direction);
      }
      flashTimerRef.current = window.setTimeout(() => {
        setFlashType(null);
        setToastText(null);
        flashTimerRef.current = null;
      }, 1800);
    },
    []
  );

  const isWebcamMode = Boolean(
    liveStatus?.running || (!phoneStatus?.running && status?.source_type === "WEBCAM")
  );
  const isPhoneMode = Boolean(
    phoneStatus?.running || (!liveStatus?.running && status?.source_type === "PHONE_CAMERA")
  );

  const loadStatus = useCallback(async () => {
    try {
      const [nextMonitor, nextLive, nextPhone] = await Promise.all([
        apiRequest<MonitorStatus>("/api/monitor/status"),
        apiRequest<LiveStatus>("/api/live/status"),
        apiRequest<PhoneStatus>("/api/phone/status"),
      ]);
      setStatus(nextMonitor);
      setLiveStatus(nextLive);
      setPhoneStatus(nextPhone);
      setOffline(false);

      const useWebcam = Boolean(
        nextLive.running || (!nextPhone.running && nextMonitor.source_type === "WEBCAM")
      );
      const usePhone = Boolean(
        nextPhone.running || (!nextLive.running && nextMonitor.source_type === "PHONE_CAMERA")
      );
      const currentEventSeq = usePhone
        ? nextPhone.event_seq
        : useWebcam
        ? nextLive.event_seq
        : nextMonitor.event_seq;
      const currentEventType = usePhone
        ? nextPhone.last_event_type
        : useWebcam
        ? nextLive.last_event_type
        : nextMonitor.last_event_type;
      const currentEventText = usePhone
        ? nextPhone.last_event_text
        : useWebcam
        ? nextLive.last_event_text
        : nextMonitor.last_event_text;
      const isActive = usePhone
        ? nextPhone.running
        : useWebcam
        ? nextLive.running
        : nextMonitor.running;

      if (prevEventSeqRef.current === null) {
        prevEventSeqRef.current = currentEventSeq;
      } else if (currentEventSeq > prevEventSeqRef.current) {
        prevEventSeqRef.current = currentEventSeq;
        if (isActive && (currentEventType === "ENTRY" || currentEventType === "EXIT")) {
          triggerCrossingAlert(currentEventType, currentEventText);
        }
      }

      if (
        nextMonitor.source_type !== "WEBCAM" &&
        nextMonitor.source_type !== "PHONE_CAMERA" &&
        !nextLive.running &&
        !nextPhone.running &&
        (nextMonitor.has_frame || nextMonitor.source_label) &&
        nextMonitor.frame_seq !== lastSeqRef.current
      ) {
        const blobUrl = await fetchAuthorizedFrameBlobUrl(`/api/monitor/frame?seq=${nextMonitor.frame_seq}`);
        if (blobUrl) {
          if (frameUrlRef.current) {
            URL.revokeObjectURL(frameUrlRef.current);
          }
          frameUrlRef.current = blobUrl;
          setFrameUrl(blobUrl);
          lastSeqRef.current = nextMonitor.frame_seq;
        }
      }
    } catch (err) {
      if (err instanceof ApiError && err.isOffline) {
        setOffline(true);
      } else {
        setError(err instanceof Error ? err.message : "Failed to load monitor status.");
      }
    } finally {
      setLoading(false);
    }
  }, [triggerCrossingAlert]);

  useEffect(() => {
    void loadStatus();
    return () => {
      if (flashTimerRef.current !== null) {
        window.clearTimeout(flashTimerRef.current);
      }
      if (frameUrlRef.current) {
        URL.revokeObjectURL(frameUrlRef.current);
        frameUrlRef.current = null;
      }
    };
  }, [loadStatus]);

  useEffect(() => {
    const active = Boolean(liveStatus?.running || phoneStatus?.running || status?.running);
    const intervalMs = liveStatus?.running || phoneStatus?.running ? 500 : active ? 400 : 2500;
    const timer = window.setInterval(() => void loadStatus(), intervalMs);
    return () => window.clearInterval(timer);
  }, [liveStatus?.running, phoneStatus?.running, status?.running, loadStatus]);

  const handleStart = async () => {
    setError(null);
    setActionBusy(true);
    if (soundEnabled) {
      unlockCrossingAudio();
    }
    try {
      if (isPhoneMode) {
        const next = await apiRequest<PhoneStatus>("/api/phone/start", {
          method: "POST",
          body: JSON.stringify({
            phone_mode: phoneStatus?.phone_mode ?? "BROWSER",
          }),
        });
        prevEventSeqRef.current = next.event_seq;
        setPhoneStatus(next);
        setStreamKey((k) => k + 1);
      } else if (isWebcamMode) {
        const next = await apiRequest<LiveStatus>("/api/live/start", {
          method: "POST",
          body: JSON.stringify({
            source: "webcam",
            camera_index: liveStatus?.camera_index ?? 0,
          }),
        });
        prevEventSeqRef.current = next.event_seq;
        setLiveStatus(next);
        setStreamKey((k) => k + 1);
      } else {
        const next = await apiRequest<MonitorStatus>("/api/camera/start", { method: "POST" });
        prevEventSeqRef.current = next.event_seq;
        setStatus(next);
      }
    } catch (err) {
      setError(err instanceof Error ? err.message : "Unable to start detection.");
      await loadStatus();
    } finally {
      setActionBusy(false);
    }
  };

  const handleStop = async () => {
    setError(null);
    setActionBusy(true);
    try {
      if (isPhoneMode) {
        const next = await apiRequest<PhoneStatus>("/api/phone/stop", { method: "POST" });
        setPhoneStatus(next);
      } else if (isWebcamMode) {
        const next = await apiRequest<LiveStatus>("/api/live/stop", { method: "POST" });
        setLiveStatus(next);
      } else {
        const next = await apiRequest<MonitorStatus>("/api/camera/stop", { method: "POST" });
        setStatus(next);
      }
    } catch (err) {
      setError(err instanceof Error ? err.message : "Unable to stop detection.");
    } finally {
      setActionBusy(false);
    }
  };

  if (loading) return <LoadingState label="Loading live gate monitor..." />;
  if (offline) return <OfflineState onRetry={() => void loadStatus()} />;
  if (!status || !liveStatus || !phoneStatus) {
    return error ? <ErrorState message={error} onRetry={() => void loadStatus()} /> : null;
  }

  const running = isPhoneMode
    ? phoneStatus.running
    : isWebcamMode
    ? liveStatus.running
    : status.running;
  const badgeValue = isPhoneMode
    ? formatLiveBadgeLabel(phoneStatus.status)
    : isWebcamMode
    ? formatLiveBadgeLabel(liveStatus.status)
    : status.status;
  const lastEvent = isPhoneMode
    ? phoneStatus.last_event_text
    : isWebcamMode
    ? liveStatus.last_event_text
    : status.last_event_text;
  const statusError = isPhoneMode
    ? phoneStatus.error_message
    : isWebcamMode
    ? liveStatus.error_message
    : status.error_message;
  const liveFps = isPhoneMode
    ? phoneStatus.fps
    : isWebcamMode
    ? liveStatus.fps
    : status.fps;
  const activeCount = isPhoneMode
    ? phoneStatus.active_tracks.length
    : isWebcamMode
    ? liveStatus.active_tracks.length
    : status.active_tracks.length;
  const suppressedDuplicates = isPhoneMode
    ? phoneStatus.suppressed_duplicates
    : isWebcamMode
    ? liveStatus.suppressed_duplicates
    : status.suppressed_duplicates;
  const token = getStoredToken() || "";
  const webcamStreamUrl = `/api/live/stream?key=${streamKey}&token=${encodeURIComponent(token)}`;
  const phoneStreamUrl = `/api/phone/stream?key=${streamKey}&token=${encodeURIComponent(token)}`;
  const streamRingClass =
    flashType === "ENTRY"
      ? "border-emerald-400 ring-4 ring-emerald-400/50"
      : flashType === "EXIT"
      ? "border-rose-500 ring-4 ring-rose-500/50"
      : "border-slate-700";

  return (
    <div className="space-y-5">
      <div className="flex flex-col sm:flex-row sm:items-center justify-between gap-3">
        <div>
          <h2 className="text-xl font-bold text-slate-900">Live Monitor</h2>
          <p className="text-sm text-slate-500">
            Gate feed with calibrated crossing line and detected bus tracking boxes
          </p>
        </div>

        <div className="flex flex-wrap items-center gap-2.5">
          <StatusBadge value={badgeValue} />
          <button
            type="button"
            onClick={() => {
              const next = !soundEnabled;
              setSoundEnabled(next);
              if (next) unlockCrossingAudio();
            }}
            title={soundEnabled ? "Mute crossing alert beep" : "Enable crossing alert beep"}
            className={`inline-flex items-center gap-1.5 px-3 py-2 rounded-lg border text-xs font-semibold transition ${
              soundEnabled
                ? "border-teal-300 bg-teal-50 text-teal-800 hover:bg-teal-100"
                : "border-slate-300 bg-white text-slate-600 hover:bg-slate-100"
            }`}
          >
            {soundEnabled ? <Volume2 className="w-3.5 h-3.5" /> : <VolumeX className="w-3.5 h-3.5" />}
            {soundEnabled ? "Sound On" : "Muted"}
          </button>
          {isAdmin && !running && (
            <button
              type="button"
              onClick={() => void handleStart()}
              disabled={
                actionBusy ||
                (!isWebcamMode && !isPhoneMode && !status.source_label) ||
                (isPhoneMode && phoneStatus.phone_mode === "STREAM_URL" && !phoneStatus.masked_stream_url)
              }
              className="inline-flex items-center gap-1.5 px-4 py-2 rounded-lg bg-teal-600 hover:bg-teal-700 text-white text-xs font-semibold disabled:opacity-50"
            >
              <Play className="w-3.5 h-3.5" />
              {isWebcamMode || isPhoneMode ? "Start" : "Start Detection"}
            </button>
          )}
          {isAdmin && running && (
            <button
              type="button"
              onClick={() => void handleStop()}
              disabled={actionBusy}
              className="inline-flex items-center gap-1.5 px-4 py-2 rounded-lg bg-rose-600 hover:bg-rose-700 text-white text-xs font-semibold disabled:opacity-50"
            >
              <Square className="w-3.5 h-3.5" />
              Stop
            </button>
          )}
        </div>
      </div>

      {error && <ErrorState message={error} onRetry={() => setError(null)} />}

      {!isWebcamMode && !isPhoneMode && !status.source_label && isAdmin && (
        <div className="p-3.5 rounded-xl bg-amber-50 border border-amber-200 text-xs text-amber-900">
          No video or RTSP source configured yet.{" "}
          <Link to="/camera" className="font-semibold underline">
            Open Camera Setup →
          </Link>
        </div>
      )}

      {isPhoneMode && phoneStatus.phone_mode === "STREAM_URL" && !phoneStatus.masked_stream_url && isAdmin && (
        <div className="p-3.5 rounded-xl bg-amber-50 border border-amber-200 text-xs text-amber-900">
          Phone IP Stream mode is selected, but no stream URL is saved yet.{" "}
          <Link to="/camera" className="font-semibold underline">
            Open Camera Setup →
          </Link>
        </div>
      )}

      <div className="relative">
        {isPhoneMode ? (
          phoneStatus.running ? (
            <div
              className={`relative w-full aspect-[16/10] bg-slate-900 rounded-xl overflow-hidden border select-none transition-all duration-150 ${streamRingClass}`}
            >
              <img
                src={phoneStreamUrl}
                alt="Live phone camera stream"
                className="w-full h-full object-contain block"
                onError={() => void loadStatus()}
              />
              {phoneStatus.phone_mode === "BROWSER" && !phoneStatus.connected && (
                <div className="absolute inset-0 flex items-center justify-center p-4 pointer-events-none">
                  <div className="max-w-md px-4 py-3 rounded-xl bg-slate-900/90 border border-amber-400/50 text-xs text-amber-100 text-center">
                    Waiting for phone video frames. Open the phone HTTPS link from Camera Setup and tap{" "}
                    <strong>Start Camera</strong> on your phone.
                  </div>
                </div>
              )}
              {lastEvent && (
                <div className="absolute top-3 left-3 px-3 py-1.5 rounded-lg text-xs font-semibold shadow-md border bg-slate-900/90 text-teal-200 border-teal-500/60 backdrop-blur-sm">
                  {lastEvent}
                </div>
              )}
            </div>
          ) : (
            <VirtualLineCanvas
              imageUrl={null}
              calibration={{
                line_x1: phoneStatus.line_x1,
                line_y1: phoneStatus.line_y1,
                line_x2: phoneStatus.line_x2,
                line_y2: phoneStatus.line_y2,
                inside_ref_x: phoneStatus.inside_ref_x,
                inside_ref_y: phoneStatus.inside_ref_y,
              }}
              flashType={flashType}
              lastEventText={lastEvent}
              emptyLabel={
                isAdmin
                  ? phoneStatus.phone_mode === "BROWSER"
                    ? `Phone browser camera is stopped (${phoneStatus.connected ? "phone ready" : "connect via Camera Setup"}). Click Start to begin live bus detection.`
                    : `Phone IP stream is stopped. Click Start to begin live bus detection.`
                  : "Phone camera detection is currently stopped."
              }
            />
          )
        ) : isWebcamMode ? (
          liveStatus.running ? (
            <div
              className={`relative w-full aspect-[16/10] bg-slate-900 rounded-xl overflow-hidden border select-none transition-all duration-150 ${streamRingClass}`}
            >
              <img
                src={webcamStreamUrl}
                alt="Live laptop camera stream"
                className="w-full h-full object-contain block"
                onError={() => void loadStatus()}
              />
              {lastEvent && (
                <div className="absolute top-3 left-3 px-3 py-1.5 rounded-lg text-xs font-semibold shadow-md border bg-slate-900/90 text-teal-200 border-teal-500/60 backdrop-blur-sm">
                  {lastEvent}
                </div>
              )}
            </div>
          ) : (
            <VirtualLineCanvas
              imageUrl={null}
              calibration={{
                line_x1: liveStatus.line_x1,
                line_y1: liveStatus.line_y1,
                line_x2: liveStatus.line_x2,
                line_y2: liveStatus.line_y2,
                inside_ref_x: liveStatus.inside_ref_x,
                inside_ref_y: liveStatus.inside_ref_y,
              }}
              flashType={flashType}
              lastEventText={lastEvent}
              emptyLabel={
                isAdmin
                  ? `Laptop camera #${liveStatus.camera_index} is stopped. Click Start to begin live bus detection.`
                  : `Laptop camera #${liveStatus.camera_index} is currently stopped.`
              }
            />
          )
        ) : (
          <VirtualLineCanvas
            imageUrl={frameUrl}
            calibration={{
              line_x1: status.line_x1,
              line_y1: status.line_y1,
              line_x2: status.line_x2,
              line_y2: status.line_y2,
              inside_ref_x: status.inside_ref_x,
              inside_ref_y: status.inside_ref_y,
            }}
            tracks={status.active_tracks}
            flashType={flashType}
            lastEventText={status.last_event_text}
          />
        )}

        {flashType && toastText && (
          <div
            role="status"
            className={`absolute top-3 right-3 px-4 py-2 rounded-xl text-xs font-bold shadow-lg border backdrop-blur-sm animate-pulse ${
              flashType === "ENTRY"
                ? "bg-emerald-600/95 text-white border-emerald-300"
                : "bg-rose-600/95 text-white border-rose-300"
            }`}
          >
            {toastText}
          </div>
        )}
      </div>

      <div className="p-4 rounded-xl bg-white border border-slate-200 space-y-3">
        <div className="flex flex-wrap items-center justify-between gap-3">
          <div className="text-sm font-semibold text-slate-900">
            {lastEvent || "Last: No bus crossing detected yet"}
          </div>
          {isPhoneMode ? (
            <div className="text-xs text-slate-500 font-mono tabular-nums">
              Source:{" "}
              {phoneStatus.phone_mode === "STREAM_URL"
                ? phoneStatus.masked_stream_url || "Phone IP Stream"
                : `Phone browser (${phoneStatus.connected ? "Connected" : "Waiting"})`}{" "}
              · Frames: {phoneStatus.processed_frames}
            </div>
          ) : isWebcamMode ? (
            <div className="text-xs text-slate-500 font-mono tabular-nums">
              Source: Laptop camera #{liveStatus.camera_index} · Frames: {liveStatus.processed_frames}
            </div>
          ) : (
            <div className="text-xs text-slate-500 font-mono tabular-nums">
              {status.source_label ? `Source: ${status.source_label}` : "No source"} · Frames:{" "}
              {status.processed_frames}
              {status.total_frames > 0 ? ` / ${status.total_frames}` : ""}
            </div>
          )}
        </div>

        {/* Engineering Telemetry Strip */}
        <div className="grid grid-cols-2 sm:grid-cols-4 gap-2.5 pt-2 border-t border-slate-100 text-xs">
          <div className="px-3 py-2 rounded-lg bg-slate-50 border border-slate-200 flex items-center gap-2">
            <Cpu className="w-3.5 h-3.5 text-teal-600 shrink-0" />
            <div className="min-w-0">
              <p className="text-[10px] uppercase tracking-wider text-slate-500 font-semibold">Pipeline</p>
              <p className="font-semibold text-slate-800 truncate">YOLO11n (640px) + ByteTrack</p>
            </div>
          </div>
          <div className="px-3 py-2 rounded-lg bg-slate-50 border border-slate-200 flex items-center gap-2">
            <Activity className="w-3.5 h-3.5 text-sky-600 shrink-0" />
            <div>
              <p className="text-[10px] uppercase tracking-wider text-slate-500 font-semibold">Live Speed</p>
              <p className="font-mono font-bold text-slate-800 tabular-nums">{liveFps.toFixed(1)} FPS</p>
            </div>
          </div>
          <div className="px-3 py-2 rounded-lg bg-slate-50 border border-slate-200">
            <p className="text-[10px] uppercase tracking-wider text-slate-500 font-semibold">Active Buses</p>
            <p className="font-mono font-bold text-slate-800 tabular-nums">{activeCount} tracked</p>
          </div>
          <div
            className={`px-3 py-2 rounded-lg border flex items-center gap-2 ${
              suppressedDuplicates > 0
                ? "bg-amber-50 border-amber-200 text-amber-900"
                : "bg-slate-50 border-slate-200 text-slate-800"
            }`}
          >
            <ShieldCheck
              className={`w-3.5 h-3.5 shrink-0 ${
                suppressedDuplicates > 0 ? "text-amber-600" : "text-emerald-600"
              }`}
            />
            <div>
              <p className="text-[10px] uppercase tracking-wider text-slate-500 font-semibold">
                Duplicates Blocked
              </p>
              <p className="font-mono font-bold tabular-nums">{suppressedDuplicates}</p>
            </div>
          </div>
        </div>

        {!isWebcamMode && !isPhoneMode && status.total_frames > 0 && (
          <div className="w-full h-2 rounded-full bg-slate-200 overflow-hidden">
            <div
              className="h-full bg-teal-600 transition-all duration-300"
              style={{ width: `${Math.min(100, status.progress_pct)}%` }}
            />
          </div>
        )}

        {statusError && <ErrorState message={statusError} />}
      </div>
    </div>
  );
};
