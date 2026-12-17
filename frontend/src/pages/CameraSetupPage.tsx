import React, { useCallback, useEffect, useRef, useState } from "react";
import { ArrowLeftRight, Check, Copy, Laptop, RefreshCw, Save, Smartphone, Trash2, Upload, Wifi } from "lucide-react";
import { ApiError, apiRequest, fetchAuthorizedFrameBlobUrl, getStoredToken } from "../api/client";
import type { CameraConfig, PhoneStatus, RtspTestResponse } from "../api/types";
import { ErrorState, LoadingState, OfflineState, PermissionDeniedState } from "../components/StateViews";
import { CalibrationValues, VirtualLineCanvas } from "../components/VirtualLineCanvas";
import { useAuth } from "../context/AuthContext";

export const CameraSetupPage: React.FC = () => {
  const { user } = useAuth();
  const isAdmin = user?.role === "admin";

  const [config, setConfig] = useState<CameraConfig | null>(null);
  const [sourceType, setSourceType] = useState<"RECORDED_VIDEO" | "RTSP" | "WEBCAM" | "PHONE_CAMERA">("RECORDED_VIDEO");
  const [rtspUrl, setRtspUrl] = useState("");
  const [cameraIndex, setCameraIndex] = useState(0);
  const [phoneMode, setPhoneMode] = useState<"BROWSER" | "STREAM_URL">("BROWSER");
  const [phoneStreamUrl, setPhoneStreamUrl] = useState("");
  const [phoneStatus, setPhoneStatus] = useState<PhoneStatus | null>(null);
  const [phoneTest, setPhoneTest] = useState<RtspTestResponse | null>(null);
  const [phonePreviewError, setPhonePreviewError] = useState<string | null>(null);
  const [phonePreviewAttempt, setPhonePreviewAttempt] = useState(0);
  const [copiedUrl, setCopiedUrl] = useState<string | null>(null);
  const [calibration, setCalibration] = useState<CalibrationValues>({
    line_x1: 0.1,
    line_y1: 0.55,
    line_x2: 0.9,
    line_y2: 0.55,
    inside_ref_x: 0.5,
    inside_ref_y: 0.85,
  });
  const [margin, setMargin] = useState(0.025);
  const [webcamCalibration, setWebcamCalibration] = useState<CalibrationValues>({
    line_x1: 0.1,
    line_y1: 0.55,
    line_x2: 0.9,
    line_y2: 0.55,
    inside_ref_x: 0.5,
    inside_ref_y: 0.85,
  });
  const [webcamMargin, setWebcamMargin] = useState(0.025);
  const [phoneCalibration, setPhoneCalibration] = useState<CalibrationValues>({
    line_x1: 0.1,
    line_y1: 0.55,
    line_x2: 0.9,
    line_y2: 0.55,
    inside_ref_x: 0.5,
    inside_ref_y: 0.85,
  });
  const [phoneMargin, setPhoneMargin] = useState(0.025);
  const [previewUrl, setPreviewUrl] = useState<string | null>(null);
  const previewUrlRef = useRef<string | null>(null);
  const [webcamPreviewError, setWebcamPreviewError] = useState<string | null>(null);
  const [webcamPreviewAttempt, setWebcamPreviewAttempt] = useState(0);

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
      const [cfg, ph] = await Promise.all([
        apiRequest<CameraConfig>("/api/camera"),
        apiRequest<PhoneStatus>("/api/phone/status").catch(() => null),
      ]);
      setConfig(cfg);
      if (ph) {
        setPhoneStatus(ph);
      }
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
      setCameraIndex(cfg.camera_index ?? 0);
      setWebcamCalibration({
        line_x1: cfg.webcam_line_x1,
        line_y1: cfg.webcam_line_y1,
        line_x2: cfg.webcam_line_x2,
        line_y2: cfg.webcam_line_y2,
        inside_ref_x: cfg.webcam_inside_ref_x,
        inside_ref_y: cfg.webcam_inside_ref_y,
      });
      setWebcamMargin(
        Number(Math.min(0.05, Math.max(0.005, cfg.webcam_hysteresis_margin ?? 0.025)).toFixed(3))
      );
      setPhoneMode(cfg.phone_mode ?? "BROWSER");
      setPhoneCalibration({
        line_x1: cfg.phone_line_x1 ?? 0.1,
        line_y1: cfg.phone_line_y1 ?? 0.55,
        line_x2: cfg.phone_line_x2 ?? 0.9,
        line_y2: cfg.phone_line_y2 ?? 0.55,
        inside_ref_x: cfg.phone_inside_ref_x ?? 0.5,
        inside_ref_y: cfg.phone_inside_ref_y ?? 0.85,
      });
      setPhoneMargin(
        Number(Math.min(0.05, Math.max(0.005, cfg.phone_hysteresis_margin ?? 0.025)).toFixed(3))
      );
      if (cfg.hysteresis_margin > 0.05) {
        setNotice("Hysteresis margin was clamped from an overly wide value to 0.050. Click Save to apply.");
      }
      setOffline(false);
      if (cfg.source_type !== "WEBCAM" && cfg.source_type !== "PHONE_CAMERA" && cfg.has_source_configured) {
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

  useEffect(() => {
    if (!isAdmin || sourceType !== "PHONE_CAMERA") return;
    const refreshPhoneStatus = () => {
      apiRequest<PhoneStatus>("/api/phone/status")
        .then((next) => setPhoneStatus(next))
        .catch(() => {});
    };
    refreshPhoneStatus();
    const timer = window.setInterval(refreshPhoneStatus, 2500);
    return () => window.clearInterval(timer);
  }, [isAdmin, sourceType]);

  if (!isAdmin) {
    return <PermissionDeniedState message="Only admins can configure the gate camera or clear event logs." />;
  }
  if (loading) return <LoadingState label="Loading camera setup..." />;
  if (offline) return <OfflineState onRetry={() => void loadConfig()} />;

  const activeCalibration =
    sourceType === "WEBCAM"
      ? webcamCalibration
      : sourceType === "PHONE_CAMERA"
      ? phoneCalibration
      : calibration;
  const activeMargin =
    sourceType === "WEBCAM" ? webcamMargin : sourceType === "PHONE_CAMERA" ? phoneMargin : margin;

  const setActiveCalibration = (next: CalibrationValues) => {
    if (sourceType === "WEBCAM") {
      setWebcamCalibration(next);
    } else if (sourceType === "PHONE_CAMERA") {
      setPhoneCalibration(next);
    } else {
      setCalibration(next);
    }
  };

  const setActiveMargin = (next: number) => {
    if (sourceType === "WEBCAM") {
      setWebcamMargin(next);
    } else if (sourceType === "PHONE_CAMERA") {
      setPhoneMargin(next);
    } else {
      setMargin(next);
    }
  };

  const token = getStoredToken() || "";
  const webcamPreviewStreamUrl =
    sourceType === "WEBCAM" && !webcamPreviewError
      ? `/api/live/stream?preview=1&camera_index=${cameraIndex}&attempt=${webcamPreviewAttempt}&token=${encodeURIComponent(
          token
        )}`
      : null;
  const hasPhoneStreamSource = Boolean(phoneStreamUrl.trim() || config?.masked_phone_stream_url);
  const phonePreviewStreamUrl =
    sourceType === "PHONE_CAMERA" && !phonePreviewError
      ? phoneMode === "BROWSER"
        ? phoneStatus?.connected
          ? `/api/phone/stream?preview=1&phone_mode=BROWSER&attempt=${phonePreviewAttempt}&token=${encodeURIComponent(
              token
            )}`
          : null
        : hasPhoneStreamSource
        ? `/api/phone/stream?preview=1&phone_mode=STREAM_URL${
            phoneStreamUrl.trim() ? `&stream_url=${encodeURIComponent(phoneStreamUrl.trim())}` : ""
          }&attempt=${phonePreviewAttempt}&token=${encodeURIComponent(token)}`
        : null
      : null;

  const handlePhonePreviewError = async () => {
    if (sourceType !== "PHONE_CAMERA" || phoneMode !== "STREAM_URL") return;
    setPhonePreviewError("Unable to open phone IP stream preview.");
    const controller = new AbortController();
    try {
      const qs = phoneStreamUrl.trim() ? `&stream_url=${encodeURIComponent(phoneStreamUrl.trim())}` : "";
      const res = await fetch(`/api/phone/stream?preview=1&phone_mode=STREAM_URL${qs}`, {
        headers: token ? { Authorization: `Bearer ${token}` } : {},
        cache: "no-store",
        signal: controller.signal,
      });
      if (res.ok) {
        controller.abort();
        setPhonePreviewError(null);
        return;
      }
      const errBody = (await res.json().catch(() => null)) as { detail?: string } | null;
      if (errBody?.detail) {
        setPhonePreviewError(errBody.detail);
      }
    } catch {
      // keep fallback error message
    }
  };

  const handleCopyPhoneUrl = async (url: string) => {
    try {
      await navigator.clipboard.writeText(url);
      setCopiedUrl(url);
      window.setTimeout(() => setCopiedUrl((cur) => (cur === url ? null : cur)), 2000);
    } catch {
      setNotice(`Copy link manually: ${url}`);
    }
  };

  const handleRotatePhoneKey = async () => {
    setError(null);
    try {
      const next = await apiRequest<PhoneStatus>("/api/phone/rotate-key", { method: "POST" });
      setPhoneStatus(next);
      setNotice("Generated a new phone pairing key. Re-open the updated link on your phone.");
    } catch (err) {
      setError(err instanceof Error ? err.message : "Failed to rotate phone pairing key.");
    }
  };

  const handleTestPhoneUrl = async () => {
    setError(null);
    setPhoneTest(null);
    try {
      const res = await apiRequest<RtspTestResponse>("/api/phone/test-url", {
        method: "POST",
        body: JSON.stringify({ stream_url: phoneStreamUrl.trim() || null }),
      });
      setPhoneTest(res);
    } catch (err) {
      setError(err instanceof Error ? err.message : "Phone stream test failed.");
    }
  };

  const handleWebcamPreviewError = async () => {
    if (sourceType !== "WEBCAM") return;
    setWebcamPreviewError("Unable to open laptop camera preview.");
    const controller = new AbortController();
    try {
      const res = await fetch(
        `/api/live/stream?preview=1&camera_index=${cameraIndex}`,
        {
          headers: token ? { Authorization: `Bearer ${token}` } : {},
          cache: "no-store",
          signal: controller.signal,
        }
      );
      if (res.ok) {
        controller.abort();
        setWebcamPreviewError(null);
        return;
      }
      const errBody = (await res.json().catch(() => null)) as { detail?: string } | null;
      if (errBody?.detail) {
        setWebcamPreviewError(errBody.detail);
      }
    } catch {
      // keep fallback error message
    }
  };

  const handleFlipInsideSide = () => {
    const midX = (activeCalibration.line_x1 + activeCalibration.line_x2) / 2;
    const midY = (activeCalibration.line_y1 + activeCalibration.line_y2) / 2;
    const nx = Math.max(0.05, Math.min(0.95, 2 * midX - activeCalibration.inside_ref_x));
    const ny = Math.max(0.05, Math.min(0.95, 2 * midY - activeCalibration.inside_ref_y));
    setActiveCalibration({
      ...activeCalibration,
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
      const bodyPayload =
        sourceType === "WEBCAM"
          ? {
              source_type: "WEBCAM",
              camera_index: cameraIndex,
              webcam_line_x1: webcamCalibration.line_x1,
              webcam_line_y1: webcamCalibration.line_y1,
              webcam_line_x2: webcamCalibration.line_x2,
              webcam_line_y2: webcamCalibration.line_y2,
              webcam_inside_ref_x: webcamCalibration.inside_ref_x,
              webcam_inside_ref_y: webcamCalibration.inside_ref_y,
              webcam_hysteresis_margin: webcamMargin,
            }
          : sourceType === "PHONE_CAMERA"
          ? {
              source_type: "PHONE_CAMERA",
              phone_mode: phoneMode,
              phone_stream_url:
                phoneMode === "STREAM_URL" && phoneStreamUrl.trim() ? phoneStreamUrl.trim() : undefined,
              phone_line_x1: phoneCalibration.line_x1,
              phone_line_y1: phoneCalibration.line_y1,
              phone_line_x2: phoneCalibration.line_x2,
              phone_line_y2: phoneCalibration.line_y2,
              phone_inside_ref_x: phoneCalibration.inside_ref_x,
              phone_inside_ref_y: phoneCalibration.inside_ref_y,
              phone_hysteresis_margin: phoneMargin,
            }
          : {
              source_type: sourceType,
              source_uri: sourceType === "RTSP" && rtspUrl.trim() ? rtspUrl.trim() : undefined,
              ...calibration,
              hysteresis_margin: margin,
            };
      const updated = await apiRequest<CameraConfig>("/api/camera", {
        method: "PUT",
        body: JSON.stringify(bodyPayload),
      });
      setConfig(updated);
      setRtspUrl("");
      setPhoneStreamUrl("");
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
              onChange={(e) => {
                const nextType = e.target.value as "RECORDED_VIDEO" | "RTSP" | "WEBCAM" | "PHONE_CAMERA";
                setSourceType(nextType);
                setWebcamPreviewError(null);
                setPhonePreviewError(null);
              }}
              className="w-full rounded-lg border border-slate-300 bg-white px-3 py-2 text-sm"
            >
              <option value="RECORDED_VIDEO">Uploaded Video File</option>
              <option value="RTSP">Live RTSP Stream</option>
              <option value="WEBCAM">Laptop camera</option>
              <option value="PHONE_CAMERA">Phone camera</option>
            </select>
          </div>

          {sourceType === "PHONE_CAMERA" ? (
            <div className="space-y-3">
              <div>
                <label htmlFor="phone-mode" className="block text-xs font-semibold text-slate-700 mb-1">
                  Phone Connection Mode
                </label>
                <select
                  id="phone-mode"
                  value={phoneMode}
                  onChange={(e) => {
                    setPhoneMode(e.target.value as "BROWSER" | "STREAM_URL");
                    setPhonePreviewError(null);
                    setPhonePreviewAttempt((n) => n + 1);
                  }}
                  className="w-full rounded-lg border border-slate-300 bg-white px-3 py-2 text-sm"
                >
                  <option value="BROWSER">Phone Browser (No App Install)</option>
                  <option value="STREAM_URL">Phone IP Camera / DroidCam URL</option>
                </select>
              </div>

              {phoneMode === "BROWSER" ? (
                <div className="space-y-2.5 p-3 rounded-lg bg-slate-50 border border-slate-200 text-xs">
                  <div className="flex items-center justify-between gap-2">
                    <span className="inline-flex items-center gap-1.5 font-semibold text-slate-800">
                      <Smartphone className="w-3.5 h-3.5 text-teal-600" />
                      Phone Status:
                    </span>
                    <span
                      className={`px-2 py-0.5 rounded-full font-semibold ${
                        phoneStatus?.connected
                          ? "bg-emerald-100 text-emerald-800"
                          : "bg-amber-100 text-amber-800"
                      }`}
                    >
                      {phoneStatus?.connected ? "Connected" : "Waiting for phone"}
                    </span>
                  </div>

                  {phoneStatus?.lan_urls && phoneStatus.lan_urls.length > 0 ? (
                    <div className="space-y-1.5">
                      <p className="text-slate-600 font-medium">
                        1. Open this HTTPS link on your phone (same Wi-Fi/Hotspot):
                      </p>
                      {phoneStatus.lan_urls.map((url) => (
                        <div key={url} className="flex items-center gap-1.5">
                          <input
                            type="text"
                            readOnly
                            value={url}
                            className="flex-1 px-2 py-1.5 rounded border border-slate-300 bg-white font-mono text-[11px] text-slate-800"
                          />
                          <button
                            type="button"
                            onClick={() => void handleCopyPhoneUrl(url)}
                            className="inline-flex items-center gap-1 px-2.5 py-1.5 rounded border border-slate-300 bg-white hover:bg-slate-100 font-semibold text-slate-700"
                          >
                            {copiedUrl === url ? (
                              <Check className="w-3.5 h-3.5 text-emerald-600" />
                            ) : (
                              <Copy className="w-3.5 h-3.5" />
                            )}
                            {copiedUrl === url ? "Copied" : "Copy"}
                          </button>
                        </div>
                      ))}
                      <p className="text-[11px] text-slate-500 leading-relaxed">
                        First time on phone: tap <strong>Advanced → Proceed</strong> on the local HTTPS security warning, then allow camera permission and tap <strong>Start Camera</strong>.
                      </p>
                    </div>
                  ) : (
                    <p className="text-[11px] text-amber-800">
                      Local HTTPS listener is starting or Wi-Fi IP was not detected. Over USB with{" "}
                      <span className="font-mono">adb reverse tcp:8000 tcp:8000</span>, use the USB link below.
                    </p>
                  )}

                  {phoneStatus?.usb_url && (
                    <div className="pt-1 border-t border-slate-200 space-y-1">
                      <p className="text-[11px] text-slate-500">USB fallback (no HTTPS prompt):</p>
                      <div className="flex items-center gap-1.5">
                        <input
                          type="text"
                          readOnly
                          value={phoneStatus.usb_url}
                          className="flex-1 px-2 py-1 rounded border border-slate-300 bg-white font-mono text-[11px] text-slate-700"
                        />
                        <button
                          type="button"
                          onClick={() => void handleCopyPhoneUrl(phoneStatus.usb_url)}
                          className="px-2 py-1 rounded border border-slate-300 bg-white hover:bg-slate-100 text-[11px] font-semibold"
                        >
                          {copiedUrl === phoneStatus.usb_url ? "Copied" : "Copy"}
                        </button>
                      </div>
                    </div>
                  )}

                  <div className="pt-1 flex items-center justify-between gap-2">
                    <span className="text-[11px] text-slate-500">
                      Separate phone gate line saved independently.
                    </span>
                    <button
                      type="button"
                      onClick={() => void handleRotatePhoneKey()}
                      className="inline-flex items-center gap-1 text-[11px] font-semibold text-teal-700 hover:underline shrink-0"
                    >
                      <RefreshCw className="w-3 h-3" />
                      Rotate Key
                    </button>
                  </div>
                </div>
              ) : (
                <div className="space-y-2.5">
                  <div>
                    <label htmlFor="phone-stream-url" className="block text-xs font-semibold text-slate-700 mb-1">
                      Phone IP Camera / DroidCam URL (credentials masked)
                    </label>
                    <input
                      id="phone-stream-url"
                      type="text"
                      value={phoneStreamUrl}
                      onChange={(e) => setPhoneStreamUrl(e.target.value)}
                      placeholder={config?.masked_phone_stream_url || "http://192.168.1.25:8080/video"}
                      className="w-full rounded-lg border border-slate-300 bg-white px-3 py-2 text-xs font-mono"
                    />
                  </div>
                  <button
                    type="button"
                    onClick={() => void handleTestPhoneUrl()}
                    className="inline-flex items-center gap-1.5 px-3 py-1.5 rounded-lg text-xs font-semibold border border-slate-300 hover:bg-slate-100"
                  >
                    <Wifi className="w-3.5 h-3.5 text-teal-600" />
                    Test Phone Stream
                  </button>
                  {phoneTest && (
                    <div
                      className={`p-2.5 rounded-lg text-xs border ${
                        phoneTest.reachable
                          ? "bg-emerald-50 border-emerald-200 text-emerald-800"
                          : "bg-rose-50 border-rose-200 text-rose-800"
                      }`}
                    >
                      <span className="font-mono">{phoneTest.masked_url}:</span> {phoneTest.message}
                    </div>
                  )}
                  {phonePreviewError && (
                    <ErrorState
                      message={phonePreviewError}
                      onRetry={() => {
                        setPhonePreviewError(null);
                        setPhonePreviewAttempt((n) => n + 1);
                      }}
                    />
                  )}
                </div>
              )}
            </div>
          ) : sourceType === "WEBCAM" ? (
            <div className="space-y-3">
              <div>
                <label htmlFor="camera-index" className="block text-xs font-semibold text-slate-700 mb-1">
                  Camera Number
                </label>
                <select
                  id="camera-index"
                  value={cameraIndex}
                  onChange={(e) => {
                    setCameraIndex(Number(e.target.value));
                    setWebcamPreviewError(null);
                    setWebcamPreviewAttempt((n) => n + 1);
                  }}
                  className="w-full rounded-lg border border-slate-300 bg-white px-3 py-2 text-sm"
                >
                  <option value={0}>Camera 0 (Built-in / Default)</option>
                  <option value={1}>Camera 1</option>
                  <option value={2}>Camera 2</option>
                  <option value={3}>Camera 3</option>
                </select>
              </div>
              <div className="flex items-start gap-2 p-2.5 rounded-lg bg-slate-50 border border-slate-200 text-xs text-slate-600">
                <Laptop className="w-4 h-4 text-teal-600 shrink-0 mt-0.5" />
                <span>
                  Uses a separate normalized gate line so your saved video setup stays untouched.
                </span>
              </div>
              {webcamPreviewError && (
                <ErrorState
                  message={webcamPreviewError}
                  onRetry={() => {
                    setWebcamPreviewError(null);
                    setWebcamPreviewAttempt((n) => n + 1);
                  }}
                />
              )}
            </div>
          ) : sourceType === "RECORDED_VIDEO" ? (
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
                Line Margin (anti-jitter): <span className="font-mono">{activeMargin.toFixed(3)}</span>
              </label>
              {activeMargin !== 0.025 && (
                <button
                  type="button"
                  onClick={() => setActiveMargin(0.025)}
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
              value={activeMargin}
              onChange={(e) => setActiveMargin(Number(e.target.value))}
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
            imageUrl={
              sourceType === "WEBCAM"
                ? webcamPreviewStreamUrl
                : sourceType === "PHONE_CAMERA"
                ? phonePreviewStreamUrl
                : previewUrl
            }
            calibration={activeCalibration}
            editable={true}
            hysteresisMargin={activeMargin}
            onChange={setActiveCalibration}
            onImageError={
              sourceType === "WEBCAM"
                ? () => void handleWebcamPreviewError()
                : sourceType === "PHONE_CAMERA" && phoneMode === "STREAM_URL"
                ? () => void handlePhonePreviewError()
                : undefined
            }
            emptyLabel={
              sourceType === "WEBCAM"
                ? "Connect or allow access to your laptop camera to see the live preview here, then drag the line and click Save."
                : sourceType === "PHONE_CAMERA"
                ? phoneMode === "BROWSER"
                  ? "Open the HTTPS link on your phone and tap Start Camera to see the live phone preview here, then drag the line and click Save."
                  : "Enter your phone IP camera stream URL (e.g. http://<phone-ip>:8080/video) and Save to preview and calibrate."
                : "Upload a video file to preview the gate frame here, or drag the line using normalized coordinates."
            }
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
