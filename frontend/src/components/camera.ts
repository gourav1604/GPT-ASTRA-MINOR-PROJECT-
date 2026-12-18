import { useCallback, useEffect, useRef, useState } from "react";
import { apiRequest, fetchAuthorizedFrameBlobUrl } from "../api/client";
import type { CameraConfig, LiveStatus, MonitorStatus, PhoneStatus } from "../api/types";

export type Source = CameraConfig["source_type"];
export type CameraSettings = CameraConfig & {
  masked_video_uri?: string | null;
  masked_rtsp_uri?: string | null;
  recording_start?: string | null;
};

type Session = { session_id?: string | null };
export type Sources = {
  video: MonitorStatus & Session & { duration_sec?: number; source_fps?: number };
  webcam: LiveStatus & Session;
  phone: PhoneStatus & Session;
};

export const sourceNames: Record<Source, string> = {
  RECORDED_VIDEO: "Demo video",
  PHONE_CAMERA: "Phone camera",
  RTSP: "RTSP camera",
  WEBCAM: "Laptop camera",
};

export const viewNames: Record<Source, string> = {
  RECORDED_VIDEO: "video", PHONE_CAMERA: "phone", WEBCAM: "webcam", RTSP: "rtsp",
};

export function sourceFromView(search: URLSearchParams): Source | undefined {
  return (Object.keys(viewNames) as Source[]).find((key) => viewNames[key] === search.get("view"));
}

export function activeSource(s: Sources): Source | null {
  if (s.phone.running) return "PHONE_CAMERA";
  if (s.webcam.running) return "WEBCAM";
  if (s.video.running) return s.video.source_type === "RTSP" ? "RTSP" : "RECORDED_VIDEO";
  return null;
}

export function statusFor(s: Sources, source: Source) {
  return source === "PHONE_CAMERA" ? s.phone : source === "WEBCAM" ? s.webcam : s.video;
}

export function message(err: unknown) {
  return err instanceof Error ? err.message : "Request failed. Please retry.";
}

export function selectCamera(body: object) {
  return apiRequest<CameraSettings>("/api/camera", { method: "PUT", body: JSON.stringify(body) });
}

export function selectDemo() {
  return apiRequest<CameraSettings>("/api/camera/demo", { method: "POST" });
}

export function useCameraStatus(monitor: boolean) {
  const [cameras, setCameras] = useState<Sources | null>(null);
  const [error, setError] = useState("");
  const [request, setRequest] = useState(0);
  const refresh = useCallback(() => setRequest((v) => v + 1), []);

  useEffect(() => {
    const controller = new AbortController();
    const signal = controller.signal;
    let timer: number;
    const poll = async () => {
      let interval = 2000;
      try {
        const [video, webcam, phone] = await Promise.all([
          apiRequest<Sources["video"]>("/api/monitor/status", { signal }),
          apiRequest<Sources["webcam"]>("/api/live/status", { signal }),
          apiRequest<Sources["phone"]>("/api/phone/status", { signal }),
        ]);
        if (signal.aborted) return;
        setCameras({ video, webcam, phone });
        setError("");
        if (monitor && (video.running || webcam.running || phone.running)) {
          interval = video.running && video.status !== "PAUSED" ? 240 : 500;
        }
      } catch (e) {
        if (!signal.aborted) setError(message(e));
      }
      // Do not queue concurrent polls on a CPU busy running inference.
      if (!signal.aborted) timer = window.setTimeout(poll, interval);
    };
    void poll();
    return () => {
      controller.abort();
      clearTimeout(timer);
    };
  }, [monitor, request]);
  return { cameras, error, refresh };
}

/** Keep the previous JPEG visible while its replacement is in flight. */
export function useFrame(path: string | null, streamId = path) {
  const [response, setResponse] = useState<{ id: string; url: string | null }>();
  const wanted = useRef(path);
  const inFlight = useRef(false);
  const active = useRef(true);
  const currentStream = useRef(streamId);
  const previous = useRef<string | null>(null);

  useEffect(() => {
    active.current = true;
    return () => {
      active.current = false;
      if (previous.current) URL.revokeObjectURL(previous.current);
    };
  }, []);

  useEffect(() => {
    wanted.current = path;
    currentStream.current = streamId;
    async function getLatest() {
      if (inFlight.current) return;
      inFlight.current = true;
      while (active.current && wanted.current && currentStream.current) {
        const requested = wanted.current;
        const id = currentStream.current;
        const url = await fetchAuthorizedFrameBlobUrl(requested).catch(() => null);
        if (!active.current || id !== currentStream.current) {
          if (url) URL.revokeObjectURL(url);
        } else {
          const last = previous.current;
          previous.current = url;
          setResponse({ id, url });
          if (last) URL.revokeObjectURL(last);
        }
        if (requested === wanted.current && id === currentStream.current) break;
      }
      inFlight.current = false;
    }
    void getLatest();
  }, [path, streamId]);

  return path && response?.id === streamId ? response.url : undefined;
}
