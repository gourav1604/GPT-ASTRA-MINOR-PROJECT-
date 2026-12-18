import { useEffect, useState } from "react";
import { Link, useNavigate, useSearchParams } from "react-router-dom";
import { ArrowLeftRight, Film, Laptop, RefreshCw, Save, Smartphone, Upload, Video } from "lucide-react";
import { apiRequest } from "../api/client";
import type { RtspTestResponse } from "../api/types";
import {
  activeSource, message, selectCamera, selectDemo, sourceFromView, sourceNames, useCameraStatus,
  useFrame, viewNames, type CameraSettings, type Source,
} from "../components/camera";
import { PhonePairing } from "../components/PhonePairing";
import { ErrorState, LoadingState, PermissionDeniedState } from "../components/StateViews";
import { flipLine, normal, VirtualLineCanvas, type Line } from "../components/VirtualLineCanvas";
import { useAuth } from "../context/AuthContext";
import { useWorkspace } from "../context/WorkspaceContext";
import "../components/monitor.css";

const icons = { RECORDED_VIDEO: Film, RTSP: Video, WEBCAM: Laptop, PHONE_CAMERA: Smartphone };
const tabs: Source[] = ["RECORDED_VIDEO", "PHONE_CAMERA", "WEBCAM", "RTSP"];
const prefix = (source: Source) => source === "WEBCAM" ? "webcam_" : source === "PHONE_CAMERA" ? "phone_" : "";

function getLine(config: CameraSettings, source: Source): Line {
  const key = prefix(source);
  return {
    line_x1: config[`${key}line_x1`], line_y1: config[`${key}line_y1`],
    line_x2: config[`${key}line_x2`], line_y2: config[`${key}line_y2`],
    inside_ref_x: config[`${key}inside_ref_x`], inside_ref_y: config[`${key}inside_ref_y`],
    hysteresis_margin: config[`${key}hysteresis_margin`],
  };
}

function moveLine(line: Line, y: number): Line {
  const shift = y - (line.line_y1 + line.line_y2) / 2;
  const shifted = { ...line, line_y1: line.line_y1 + shift, line_y2: line.line_y2 + shift,
    inside_ref_y: Math.min(.98, Math.max(.02, line.inside_ref_y + shift)) };
  return shifted;
}

function CameraForm({ initial }: { initial: CameraSettings }) {
  const [params] = useSearchParams();
  const navigate = useNavigate();
  const { setSource, settings } = useWorkspace();
  const { cameras, error: statusError, refresh } = useCameraStatus(false);
  const [config, setConfig] = useState(initial);
  const [source, choose] = useState<Source>(() => sourceFromView(params) ?? initial.source_type);
  const [line, setLine] = useState(() => getLine(initial, source));
  const [recording, setRecording] = useState(initial.recording_start?.slice(0, 19) ?? "");
  const [phoneMode, setMode] = useState(initial.phone_mode);
  const [cameraIndex, setIndex] = useState(initial.camera_index);
  const [url, setUrl] = useState("");
  const [busy, setBusy] = useState("");
  const [error, setError] = useState("");
  const [notice, setNotice] = useState("");
  const [attempt, retry] = useState(0);
  const [failedUrl, setFailed] = useState("");
  const recorded = source === "RECORDED_VIDEO";
  const phone = source === "PHONE_CAMERA";
  const webcam = source === "WEBCAM";
  const rtsp = source === "RTSP";
  const browser = phone && phoneMode === "BROWSER";
  const savedUrl = phone ? config.masked_phone_stream_url : config.masked_rtsp_uri;
  const selected = config.source_type === source;
  const current = cameras && activeSource(cameras);
  const locked = !!busy || !!current || !cameras || !!statusError;
  const sessionLink = `/live?view=${viewNames[source]}`;
  const canPreviewVideo = selected && ((recorded && config.masked_video_uri) || (rtsp && config.masked_rtsp_uri && !url));
  const still = useFrame(!current && canPreviewVideo ? `/api/monitor/frame?preview=1&attempt=${attempt}` : null);

  useEffect(() => { setSource(recorded ? "demo" : "live"); }, [recorded, setSource]);

  let preview = still;
  if (!current) {
    if (webcam) preview = `/api/live/stream?preview=1&camera_index=${cameraIndex}&attempt=${attempt}`;
    if (phone && (browser ? cameras?.phone.connected : (savedUrl && !url))) {
      preview = `/api/phone/stream?preview=1&phone_mode=${phoneMode}&attempt=${attempt}`;
    }
  }
  const failed = preview === null || (!!preview && failedUrl === preview);
  const { separation, length } = normal(line);
  const invalid = length < .01 || separation <= line.hysteresis_margin;
  const halfRise = Math.abs(line.line_y2 - line.line_y1) / 2;
  const needVideo = recorded && !config.masked_video_uri;
  const needUrl = (rtsp || (phone && !browser)) && !url.trim() && !savedUrl;

  function switchTo(next: Source) {
    if (next === source) return;
    choose(next);
    setLine(getLine(config, next));
    setMode(config.phone_mode);
    setIndex(config.camera_index);
    setRecording(config.recording_start?.slice(0, 19) ?? "");
    setUrl("");
    setError("");
    setNotice("");
    retry((n) => n + 1);
  }

  function apply(next: CameraSettings) {
    setConfig(next);
    setUrl("");
    setRecording(next.recording_start?.slice(0, 19) ?? "");
    setLine(getLine(next, next.source_type));
    retry((n) => n + 1);
    refresh();
  }

  async function run(action: string, work: () => Promise<void>) {
    setBusy(action);
    setNotice("");
    setError("");
    try { await work(); } catch (e) { setError(message(e)); } finally { setBusy(""); }
  }

  function loadVideo(file?: File) {
    return run(file ? "Uploading video…" : "Loading demo…", async () => {
      if (!file) {
        apply(await selectDemo());
        setNotice("SISTec demo loaded with its calibrated line. Open the monitor to start detection.");
      } else {
        const data = new FormData();
        data.set("file", file);
        if (recording) data.set("recording_start", recording);
        apply(await apiRequest<CameraSettings>("/api/camera/upload-video", { method: "POST", body: data }));
        setNotice(`${file.name} uploaded. Check the line against this frame before starting.`);
      }
    });
  }

  function save(open: boolean) {
    return run("Saving…", async () => {
      const values = Object.fromEntries(Object.entries(line).map(([k, v]) => [prefix(source) + k, v]));
      apply(await selectCamera({
        ...values, source_type: source,
        ...(recorded ? { recording_start: recording || null } : {}),
        ...(phone ? { phone_mode: phoneMode, phone_stream_url: !browser && url.trim() || undefined } : {}),
        ...(webcam ? { camera_index: cameraIndex } : {}),
        ...(rtsp ? { source_uri: url.trim() || undefined } : {}),
      }));
      if (open) navigate(sessionLink);
      else setNotice("Camera and virtual line saved.");
    });
  }

  function test() {
    return run("Testing connection…", async () => {
      const result = await apiRequest<RtspTestResponse>(phone ? "/api/phone/test-url" : "/api/camera/test-rtsp", {
        method: "POST", body: JSON.stringify({ [phone ? "stream_url" : "rtsp_url"]: url.trim() || null }),
      });
      if (!result.reachable) throw new Error(result.message);
      setNotice(result.message);
    });
  }

  return (
    <div className="am-root">
      {statusError && <ErrorState message={statusError} onRetry={refresh} />}
      {current && <div className="am-warning">Stop {sourceNames[current]} before changing the camera. <Link to="/live">Open Live Monitor</Link></div>}
      <section className="am-panel">
        <div className="am-bar">
          <h2>1. Choose source</h2>
          <div className="am-switch">
            {tabs.map((id) => {
              const Icon = icons[id];
              return <button key={id} disabled={!!busy} aria-pressed={source === id} onClick={() => switchTo(id)}>
                <Icon size={16} />{sourceNames[id]}
              </button>;
            })}
          </div>
        </div>
        <div className="am-body am-stack">
          {recorded && <>
            <div className="am-wrap">
              {config.demo_available && <button className="am-btn am-key" disabled={locked} onClick={() => void loadVideo()}><Film size={16} />Load SISTec demo</button>}
              <label className="am-btn am-upload" aria-disabled={locked}>
                <Upload size={16} />Upload video
                <input type="file" accept=".mp4,.avi,.mov,.mkv" disabled={locked} onChange={(e) => {
                  const file = e.target.files?.[0];
                  if (file) void loadVideo(file);
                  e.target.value = "";
                }} />
              </label>
              {config.masked_video_uri && <strong>{config.masked_video_uri}</strong>}
              {!selected && config.masked_video_uri &&
                <button className="am-btn" disabled={locked} onClick={() => void save(false)}>Use saved video</button>}
            </div>
            <div className="am-wrap">
              <label>Recording start ({settings?.timezone ?? "local time"})
                <input type="datetime-local" step="1" value={recording} disabled={locked} onChange={(e) => setRecording(e.target.value)} />
              </label>
              <p>Leave blank to use playback start. Each crossing uses the video time offset. Demo logs stay separate from live records.</p>
            </div>
          </>}
          {phone && <div className="am-wrap">
            <div className="am-switch">
              <button disabled={locked} aria-pressed={browser} onClick={() => setMode("BROWSER")}>Phone browser</button>
              <button disabled={locked} aria-pressed={!browser} onClick={() => setMode("STREAM_URL")}>IP camera app</button>
            </div>
            <strong>{cameras?.phone.connected && browser && cameras.phone.phone_mode === "BROWSER" ? "Frames arriving" : "Connect and preview before starting"}</strong>
          </div>}
          {browser && cameras && <PhonePairing phone={cameras.phone} refresh={refresh} />}
          {(rtsp || (phone && !browser)) && <>
            <div className="am-wrap">
              <label>{phone ? "Phone IP camera URL" : "RTSP URL"}
                <input type="url" autoComplete="off" value={url} disabled={locked}
                  placeholder={savedUrl || (phone ? "http://192.168.1.2:8080/video" : "rtsp://camera/stream")}
                  onChange={(e) => { setUrl(e.target.value); setNotice(""); }} />
              </label>
              <button className="am-btn" disabled={locked || needUrl} onClick={() => void test()}>Test connection</button>
              <button className="am-btn" disabled={locked || needUrl || invalid} onClick={() => void save(false)}>Save and preview</button>
            </div>
            <p>Use only a trusted camera on your network. The preview uses the saved address.</p>
          </>}
          {webcam && <label>Laptop camera
            <select value={cameraIndex} disabled={locked} onChange={(e) => setIndex(Number(e.target.value))}>
              {[0, 1, 2, 3].map((id) => <option value={id} key={id}>Camera {id}</option>)}
            </select>
          </label>}
          {busy && <p role="status">{busy}</p>}
          {notice && <div className="am-notice" role="status">{notice}</div>}
          {error && <ErrorState message={error} />}
        </div>
      </section>
      {!current && <section className="am-panel">
        <div className="am-bar">
          <h2>2. Position the virtual line</h2>
          <div className="am-wrap">
            <button className="am-btn" disabled={locked} onClick={() => setLine(flipLine(line))}><ArrowLeftRight size={16} />Flip direction</button>
            <button className="am-btn" disabled={locked} onClick={() => retry((n) => n + 1)}><RefreshCw size={15} />Refresh preview</button>
          </div>
        </div>
        <div className="am-stage">
          {preview && !failed ? (
            <VirtualLineCanvas key={preview} imageUrl={preview} calibration={line}
              onChange={!locked ? setLine : undefined} onImageError={() => setFailed(preview)} />
          ) : (
            <div className="am-empty">
              {failed ? "Preview unavailable. Check the source and refresh."
                : browser ? "Waiting for phone video. Start the camera on your phone."
                : needVideo ? (config.demo_available ? "Load the included demo or upload a video." : "Upload a video to preview the crossing line.")
                : !selected && recorded ? "Choose Use saved video to load the preview."
                : (needUrl || url || (rtsp && !selected)) ? "Save the camera URL to load the preview."
                : "Waiting for a preview frame…"}
            </div>
          )}
        </div>
        <div className="am-body am-stack">
          <p>Drag the blue endpoints across the road and the green point inside campus. Buses crossing toward the green side count as entries. Crossings in the opposite direction count as exits. Use arrow keys for fine adjustment.</p>
          <div className="am-wrap">
            <label>Line height · {Math.round((line.line_y1 + line.line_y2) * 50)}%
              <input type="range" min={.02 + halfRise} max={.98 - halfRise} step=".001"
                value={(line.line_y1 + line.line_y2) / 2} disabled={locked}
                onChange={(e) => setLine(moveLine(line, e.target.valueAsNumber))} />
            </label>
            <label>Crossing margin · {(line.hysteresis_margin * 100).toFixed(1)}%
              <input type="range" min=".002" max=".1" step=".001" value={line.hysteresis_margin} disabled={locked}
                onChange={(e) => setLine({ ...line, hysteresis_margin: e.target.valueAsNumber })} />
            </label>
            <button className="am-btn" disabled={locked} onClick={() => setLine(getLine(config, source))}>Revert line</button>
          </div>
          {invalid && <p role="alert">Separate the blue endpoints and move the green point outside the shaded band.</p>}
          <div className="am-wrap">
            <button className="am-btn" disabled={locked || needVideo || needUrl || invalid} onClick={() => void save(false)}><Save size={16} />Save setup</button>
            <button className="am-btn am-key" disabled={locked || needVideo || needUrl || invalid} onClick={() => void save(true)}><Video size={16} />Save and open monitor</button>
          </div>
        </div>
      </section>}
    </div>
  );
}

export function CameraSetupPage() {
  const { user } = useAuth();
  const admin = user?.role === "admin";
  const [initial, setInitial] = useState<CameraSettings>();
  const [error, setError] = useState("");
  const [refresh, retry] = useState(0);
  useEffect(() => {
    if (!admin) return;
    const controller = new AbortController();
    setError("");
    apiRequest<CameraSettings>("/api/camera", { signal: controller.signal })
      .then(setInitial)
      .catch((e) => { if (!controller.signal.aborted) setError(message(e)); });
    return () => controller.abort();
  }, [admin, refresh]);

  if (!admin) return <PermissionDeniedState />;
  if (error) return <ErrorState message={error} onRetry={() => retry((n) => n + 1)} />;
  return initial ? <CameraForm initial={initial} /> : <LoadingState label="Loading camera setup…" />;
}
