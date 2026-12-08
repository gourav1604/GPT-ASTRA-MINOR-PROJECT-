import React, { useCallback, useEffect, useRef, useState } from "react";
import { ArrowLeftRight, Save, Trash2, Upload, Wifi } from "lucide-react";
import { ApiError, apiRequest, fetchAuthorizedFrameBlobUrl } from "../api/client";
import type { CameraConfig, RtspTestResponse } from "../api/types";
import { ErrorState, LoadingState, OfflineState, PermissionDeniedState } from "../components/StateViews";
import { CalibrationValues, VirtualLineCanvas } from "../components/VirtualLineCanvas";
import { useAuth } from "../context/AuthContext";

export const CameraSetupPage: React.FC = () => {
  const { user } = useAuth();
  const isAdmin = user?.role === "admin";

  const [config, setConfig] = useState<CameraConfig | null>(null);
  const [sourceType, setSourceType] = useState<"RECORDED_VIDEO" | "RTSP">("RECORDED_VIDEO");
  const [rtspUrl, setRtspUrl] = useState("");
  const [calibration, setCalibration] = useState<CalibrationValues>({
    line_x1: 0.1,
    line_y1: 0.55,
    line_x2: 0.9,
    line_y2: 0.55,
    inside_ref_x: 0.5,
    inside_ref_y: 0.85,
  });
  const [margin, setMargin] = useState(0.025);
  const [previewUrl, setPreviewUrl] = useState<string | null>(null);
  const previewUrlRef = useRef<string | null>(null);

  const [loading, setLoading] = useState(true);
  const [offline, setOffline] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [notice, setNotice] = useState<string | null>(null);
  const [saving, setSaving] = useState(false);
  const [uploading, setUploading] = useState(false);
  const [rtspTest, setRtspTest] = useState<RtspTestResponse | null>(null);
  const [confirmClearOpen, setConfirmClearOpen] = useState(false);
  const [clearingLogs, setClearingLogs] = useState(false);

  const refreshPreviewFrame = useCallback(async () => {
    const url = await fetchAuthorizedFrameBlobUrl(`/api/monitor/frame?ts=${Date.now()}`);
    if (url) {
      if (previewUrlRef.current) {
        URL.revokeObjectURL(previewUrlRef.current);
      }
      previewUrlRef.current = url;
      setPreviewUrl(url);
    }
  }, []);

  const loadConfig = useCallback(async () => {
    if (!isAdmin) {
      setLoading(false);
      return;
    }
    setError(null);
    try {
      const cfg = await apiRequest<CameraConfig>("/api/camera");
      setConfig(cfg);
      setSourceType(cfg.source_type);
      setCalibration({
        line_x1: cfg.line_x1,
        line_y1: cfg.line_y1,
        line_x2: cfg.line_x2,
        line_y2: cfg.line_y2,
        inside_ref_x: cfg.inside_ref_x,
        inside_ref_y: cfg.inside_ref_y,
      });
      const safeMargin = Number(Math.min(0.05, Math.max(0.005, cfg.hysteresis_margin)).toFixed(3));
      setMargin(safeMargin);
      if (cfg.hysteresis_margin > 0.05) {
        setNotice("Hysteresis margin was clamped from an overly wide value to 0.050. Click Save to apply.");
      }
      setOffline(false);
      if (cfg.has_source_configured) {
        await refreshPreviewFrame();
      }
    } catch (err) {
      if (err instanceof ApiError && err.isOffline) {
        setOffline(true);
      } else {
        setError(err instanceof Error ? err.message : "Failed to load camera configuration.");
      }
    } finally {
      setLoading(false);
    }
  }, [isAdmin, refreshPreviewFrame]);

  useEffect(() => {
    void loadConfig();
    return () => {
      if (previewUrlRef.current) {
        URL.revokeObjectURL(previewUrlRef.current);
        previewUrlRef.current = null;
      }
    };
  }, [loadConfig]);

  if (!isAdmin) {
    return <PermissionDeniedState message="Only admins can configure the gate camera or clear event logs." />;
  }
  if (loading) return <LoadingState label="Loading camera setup..." />;
  if (offline) return <OfflineState onRetry={() => void loadConfig()} />;

  const handleFlipInsideSide = () => {
    const midX = (calibration.line_x1 + calibration.line_x2) / 2;
    const midY = (calibration.line_y1 + calibration.line_y2) / 2;
    const nx = Math.max(0.05, Math.min(0.95, 2 * midX - calibration.inside_ref_x));
    const ny = Math.max(0.05, Math.min(0.95, 2 * midY - calibration.inside_ref_y));
    setCalibration({
      ...calibration,
      inside_ref_x: Number(nx.toFixed(3)),
      inside_ref_y: Number(ny.toFixed(3)),
    });
  };

  const handleUploadVideo = async (e: React.ChangeEvent<HTMLInputElement>) => {
    const file = e.target.files?.[0];
    if (!file) return;
    setUploading(true);
    setError(null);
    setNotice(null);
    try {
      const formData = new FormData();
      formData.append("file", file);
      const updated = await apiRequest<CameraConfig>("/api/camera/upload-video", {
        method: "POST",
        body: formData,
      });
      setConfig(updated);
      setSourceType("RECORDED_VIDEO");
      setNotice(`Uploaded '${file.name}'.`);
      await refreshPreviewFrame();
    } catch (err) {
      setError(err instanceof Error ? err.message : "Video upload failed.");
    } finally {
      setUploading(false);
      e.target.value = "";
    }
  };

  const handleTestRtsp = async () => {
    setError(null);
    setRtspTest(null);
    try {
      const res = await apiRequest<RtspTestResponse>("/api/camera/test-rtsp", {
        method: "POST",
        body: JSON.stringify({ rtsp_url: rtspUrl.trim() || null }),
      });
      setRtspTest(res);
    } catch (err) {
      setError(err instanceof Error ? err.message : "RTSP test failed.");
    }
  };

  const handleSave = async () => {
    setSaving(true);
    setError(null);
    setNotice(null);
    try {
      const updated = await apiRequest<CameraConfig>("/api/camera", {
        method: "PUT",
        body: JSON.stringify({
          source_type: sourceType,
          source_uri: sourceType === "RTSP" && rtspUrl.trim() ? rtspUrl.trim() : undefined,
          ...calibration,
          hysteresis_margin: margin,
        }),
      });
      setConfig(updated);
      setRtspUrl("");
      setNotice("Camera setup and gate line saved.");
    } catch (err) {
      setError(err instanceof Error ? err.message : "Failed to save camera setup.");
    } finally {
      setSaving(false);
    }
  };

  const handleConfirmClearLogs = async () => {
    setClearingLogs(true);
    setError(null);
    setNotice(null);
    try {
      const res = await apiRequest<{ deleted: number }>("/api/events", { method: "DELETE" });
      setConfirmClearOpen(false);
      setNotice(`Cleared ${res.deleted} event log(s).`);
    } catch (err) {
      setError(err instanceof Error ? err.message : "Failed to clear logs.");
    } finally {
      setClearingLogs(false);
    }
  };

  return (
    <div className="space-y-6">
      <div className="flex flex-col sm:flex-row sm:items-center justify-between gap-3">
        <div>
          <h2 className="text-xl font-bold text-slate-900">Camera Setup</h2>
          <p className="text-sm text-slate-500">
            Configure the gate video or RTSP source, drag the virtual gate line, and mark the inside campus side
          </p>
        </div>

        <button
          type="button"
          onClick={() => setConfirmClearOpen(true)}
          className="inline-flex items-center gap-1.5 px-3.5 py-2 rounded-lg border border-rose-300 bg-rose-50 text-rose-700 hover:bg-rose-100 text-xs font-semibold"
        >
          <Trash2 className="w-3.5 h-3.5" />
          Clear all logs
        </button>
      </div>

      {error && <ErrorState message={error} onRetry={() => setError(null)} />}
      {notice && (
        <div className="p-3 rounded-xl bg-teal-50 border border-teal-200 text-xs text-teal-900 font-medium">
          {notice}
        </div>
      )}

      <div className="grid grid-cols-1 lg:grid-cols-3 gap-6">
        {/* Source Settings */}
        <div className="p-5 rounded-xl bg-white border border-slate-200 space-y-4">
          <h3 className="text-sm font-bold text-slate-900">Video / RTSP Source</h3>

          {config?.masked_source_uri && (
            <div className="p-2.5 rounded-lg bg-slate-50 border border-slate-200 text-xs">
              <span className="text-slate-500">Current source:</span>{" "}
              <span className="font-mono font-semibold text-slate-800 break-all">
                {config.masked_source_uri}
              </span>
            </div>
          )}

          <div>
            <label htmlFor="source-type" className="block text-xs font-semibold text-slate-700 mb-1">
              Source Type
            </label>
            <select
              id="source-type"
              value={sourceType}
              onChange={(e) => setSourceType(e.target.value as "RECORDED_VIDEO" | "RTSP")}
              className="w-full rounded-lg border border-slate-300 bg-white px-3 py-2 text-sm"
            >
              <option value="RECORDED_VIDEO">Uploaded Video File</option>
              <option value="RTSP">Live RTSP Stream</option>
            </select>
          </div>

          {sourceType === "RECORDED_VIDEO" ? (
            <label className="flex items-center justify-center gap-2 w-full px-3 py-3 rounded-lg border border-dashed border-slate-300 hover:border-teal-500 text-xs font-semibold cursor-pointer bg-slate-50">
              <Upload className="w-4 h-4 text-teal-600" />
              <span>{uploading ? "Uploading..." : "Upload Video (.mp4, .avi, .mov)"}</span>
              <input
                type="file"
                accept=".mp4,.avi,.mov,.mkv,video/*"
                className="hidden"
                onChange={handleUploadVideo}
                disabled={uploading}
              />
            </label>
          ) : (
            <div className="space-y-2.5">
              <div>
                <label htmlFor="rtsp-input" className="block text-xs font-semibold text-slate-700 mb-1">
                  RTSP URL (credentials masked in UI/logs)
                </label>
                <input
                  id="rtsp-input"
                  type="text"
                  value={rtspUrl}
                  onChange={(e) => setRtspUrl(e.target.value)}
                  placeholder="rtsp://user:pass@192.168.1.50:554/stream1"
                  className="w-full rounded-lg border border-slate-300 bg-white px-3 py-2 text-xs font-mono"
                />
              </div>
              <button
                type="button"
                onClick={() => void handleTestRtsp()}
                className="inline-flex items-center gap-1.5 px-3 py-1.5 rounded-lg text-xs font-semibold border border-slate-300 hover:bg-slate-100"
              >
                <Wifi className="w-3.5 h-3.5 text-teal-600" />
                Test RTSP Connection
              </button>
              {rtspTest && (
                <div
                  className={`p-2.5 rounded-lg text-xs border ${
                    rtspTest.reachable
                      ? "bg-emerald-50 border-emerald-200 text-emerald-800"
                      : "bg-rose-50 border-rose-200 text-rose-800"
                  }`}
                >
                  <span className="font-mono">{rtspTest.masked_url}:</span> {rtspTest.message}
                </div>
              )}
            </div>
          )}

          <div>
            <div className="flex items-center justify-between mb-1">
              <label htmlFor="hysteresis-range" className="text-xs font-semibold text-slate-700">
                Line Margin (anti-jitter): <span className="font-mono">{margin.toFixed(3)}</span>
              </label>
              {margin !== 0.025 && (
                <button
                  type="button"
                  onClick={() => setMargin(0.025)}
                  className="text-[11px] font-semibold text-teal-700 hover:underline"
                >
                  Reset (0.025)
                </button>
              )}
            </div>
            <input
              id="hysteresis-range"
              type="range"
              min={0.005}
              max={0.05}
              step={0.005}
              value={margin}
              onChange={(e) => setMargin(Number(e.target.value))}
              className="w-full accent-teal-600"
            />
            <p className="text-[11px] text-slate-500 mt-1">
              Recommended: <span className="font-mono">0.025</span>. Buses must cross past the shaded band around the line.
            </p>
          </div>
        </div>

        {/* Gate Line Drag Calibrator */}
        <div className="lg:col-span-2 p-5 rounded-xl bg-white border border-slate-200 space-y-4">
          <div className="flex flex-wrap items-center justify-between gap-2">
            <div>
              <h3 className="text-sm font-bold text-slate-900">Gate Line &amp; Inside Campus Side</h3>
              <p className="text-xs text-slate-500">
                Drag the two teal line handles or the green INSIDE CAMPUS badge, then click Save.
              </p>
            </div>
            <div className="flex items-center gap-2">
              <button
                type="button"
                onClick={handleFlipInsideSide}
                className="inline-flex items-center gap-1.5 px-3 py-2 rounded-lg text-xs font-semibold border border-slate-300 hover:bg-slate-100"
              >
                <ArrowLeftRight className="w-3.5 h-3.5" />
                Flip Inside Campus
              </button>
              <button
                type="button"
                onClick={() => void handleSave()}
                disabled={saving}
                className="inline-flex items-center gap-1.5 px-4 py-2 rounded-lg text-xs font-semibold bg-teal-600 hover:bg-teal-700 text-white disabled:opacity-60"
              >
                <Save className="w-3.5 h-3.5" />
                {saving ? "Saving..." : "Save"}
              </button>
            </div>
          </div>

          <VirtualLineCanvas
            imageUrl={previewUrl}
            calibration={calibration}
            editable={true}
            hysteresisMargin={margin}
            onChange={setCalibration}
            emptyLabel="Upload a video file to preview the gate frame here, or drag the line using normalized coordinates."
          />
        </div>
      </div>

      {/* Confirmation Dialog for Clear All Logs */}
      {confirmClearOpen && (
        <div className="fixed inset-0 z-50 flex items-center justify-center bg-slate-950/60 p-4">
          <div className="bg-white border border-slate-200 rounded-2xl shadow-xl max-w-md w-full p-6 space-y-4">
            <h3 className="text-base font-bold text-slate-900">Clear all event logs?</h3>
            <p className="text-sm text-slate-600">
              This will permanently delete all recorded bus entry and exit rows from the database.
            </p>
            <div className="flex justify-end gap-2 pt-2">
              <button
                type="button"
                onClick={() => setConfirmClearOpen(false)}
                disabled={clearingLogs}
                className="px-4 py-2 rounded-lg text-sm font-medium border border-slate-300 hover:bg-slate-100"
              >
                Cancel
              </button>
              <button
                type="button"
                onClick={() => void handleConfirmClearLogs()}
                disabled={clearingLogs}
                className="px-4 py-2 rounded-lg text-sm font-semibold bg-rose-600 hover:bg-rose-700 text-white disabled:opacity-60"
              >
                {clearingLogs ? "Clearing..." : "Delete All Logs"}
              </button>
            </div>
          </div>
        </div>
      )}
    </div>
  );
};
