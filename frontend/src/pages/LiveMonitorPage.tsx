import React, { useCallback, useEffect, useRef, useState } from "react";
import { Link } from "react-router-dom";
import { Play, Square } from "lucide-react";
import { ApiError, apiRequest, fetchAuthorizedFrameBlobUrl, getStoredToken } from "../api/client";
import type { LiveStatus, MonitorStatus } from "../api/types";
import { ErrorState, LoadingState, OfflineState } from "../components/StateViews";
import { StatusBadge } from "../components/StatusBadge";
import { VirtualLineCanvas } from "../components/VirtualLineCanvas";
import { useAuth } from "../context/AuthContext";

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
  const [frameUrl, setFrameUrl] = useState<string | null>(null);
  const [streamKey, setStreamKey] = useState(0);
  const [loading, setLoading] = useState(true);
  const [offline, setOffline] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [actionBusy, setActionBusy] = useState(false);

  const lastSeqRef = useRef<number>(-1);
  const frameUrlRef = useRef<string | null>(null);

  const isWebcamMode = Boolean(liveStatus?.running || status?.source_type === "WEBCAM");

  const loadStatus = useCallback(async () => {
    try {
      const [nextMonitor, nextLive] = await Promise.all([
        apiRequest<MonitorStatus>("/api/monitor/status"),
        apiRequest<LiveStatus>("/api/live/status"),
      ]);
      setStatus(nextMonitor);
      setLiveStatus(nextLive);
      setOffline(false);

      if (
        nextMonitor.source_type !== "WEBCAM" &&
        !nextLive.running &&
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
  }, []);

  useEffect(() => {
    void loadStatus();
    return () => {
      if (frameUrlRef.current) {
        URL.revokeObjectURL(frameUrlRef.current);
        frameUrlRef.current = null;
      }
    };
  }, [loadStatus]);

  useEffect(() => {
    const active = Boolean(liveStatus?.running || status?.running);
    const intervalMs = liveStatus?.running ? 1000 : active ? 400 : 2500;
    const timer = window.setInterval(() => void loadStatus(), intervalMs);
    return () => window.clearInterval(timer);
  }, [liveStatus?.running, status?.running, loadStatus]);

  const handleStart = async () => {
    setError(null);
    setActionBusy(true);
    try {
      if (isWebcamMode) {
        const next = await apiRequest<LiveStatus>("/api/live/start", {
          method: "POST",
          body: JSON.stringify({
            source: "webcam",
            camera_index: liveStatus?.camera_index ?? 0,
          }),
        });
        setLiveStatus(next);
        setStreamKey((k) => k + 1);
      } else {
        const next = await apiRequest<MonitorStatus>("/api/camera/start", { method: "POST" });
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
      if (isWebcamMode) {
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
  if (!status || !liveStatus) {
    return error ? <ErrorState message={error} onRetry={() => void loadStatus()} /> : null;
  }

  const running = isWebcamMode ? liveStatus.running : status.running;
  const badgeValue = isWebcamMode ? formatLiveBadgeLabel(liveStatus.status) : status.status;
  const lastEvent = isWebcamMode ? liveStatus.last_event_text : status.last_event_text;
  const statusError = isWebcamMode ? liveStatus.error_message : status.error_message;
  const token = getStoredToken() || "";
  const streamUrl = `/api/live/stream?key=${streamKey}&token=${encodeURIComponent(token)}`;

  return (
    <div className="space-y-5">
      <div className="flex flex-col sm:flex-row sm:items-center justify-between gap-3">
        <div>
          <h2 className="text-xl font-bold text-slate-900">Live Monitor</h2>
          <p className="text-sm text-slate-500">
            Gate feed with calibrated crossing line and detected bus tracking boxes
          </p>
        </div>

        <div className="flex items-center gap-2.5">
          <StatusBadge value={badgeValue} />
          {isAdmin && !running && (
            <button
              type="button"
              onClick={() => void handleStart()}
              disabled={actionBusy || (!isWebcamMode && !status.source_label)}
              className="inline-flex items-center gap-1.5 px-4 py-2 rounded-lg bg-teal-600 hover:bg-teal-700 text-white text-xs font-semibold disabled:opacity-50"
            >
              <Play className="w-3.5 h-3.5" />
              {isWebcamMode ? "Start" : "Start Detection"}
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

      {!isWebcamMode && !status.source_label && isAdmin && (
        <div className="p-3.5 rounded-xl bg-amber-50 border border-amber-200 text-xs text-amber-900">
          No video or RTSP source configured yet.{" "}
          <Link to="/camera" className="font-semibold underline">
            Open Camera Setup →
          </Link>
        </div>
      )}

      {isWebcamMode ? (
        liveStatus.running ? (
          <div className="relative w-full aspect-[16/10] bg-slate-900 rounded-xl overflow-hidden border border-slate-700 select-none">
            <img
              src={streamUrl}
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
          lastEventText={status.last_event_text}
        />
      )}

      <div className="p-4 rounded-xl bg-white border border-slate-200 space-y-3">
        <div className="flex flex-wrap items-center justify-between gap-3">
          <div className="text-sm font-semibold text-slate-900">
            {lastEvent || "Last: No bus crossing detected yet"}
          </div>
          {isWebcamMode ? (
            <div className="text-xs text-slate-500 font-mono tabular-nums">
              Source: Laptop camera #{liveStatus.camera_index} · Frames: {liveStatus.processed_frames} ·{" "}
              {liveStatus.fps.toFixed(1)} FPS
            </div>
          ) : (
            <div className="text-xs text-slate-500 font-mono tabular-nums">
              {status.source_label ? `Source: ${status.source_label}` : "No source"} · Frames:{" "}
              {status.processed_frames}
              {status.total_frames > 0 ? ` / ${status.total_frames}` : ""}
            </div>
          )}
        </div>

        {!isWebcamMode && status.total_frames > 0 && (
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
