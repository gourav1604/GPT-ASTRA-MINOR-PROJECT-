import React, { useRef, useState } from "react";
import type { TrackBox } from "../api/types";

export interface CalibrationValues {
  line_x1: number;
  line_y1: number;
  line_x2: number;
  line_y2: number;
  inside_ref_x: number;
  inside_ref_y: number;
}

interface Props {
  imageUrl?: string | null;
  calibration: CalibrationValues;
  editable?: boolean;
  hysteresisMargin?: number;
  onChange?: (next: CalibrationValues) => void;
  onImageError?: () => void;
  tracks?: TrackBox[];
  lastEventText?: string | null;
  flashType?: "ENTRY" | "EXIT" | null;
  emptyLabel?: string;
}

type DragTarget = "p1" | "p2" | "inside" | null;

export const VirtualLineCanvas: React.FC<Props> = ({
  imageUrl,
  calibration,
  editable = false,
  hysteresisMargin = 0.025,
  onChange,
  onImageError,
  tracks = [],
  lastEventText,
  flashType = null,
  emptyLabel = "No video frame available yet. Ask an admin to upload a video or set an RTSP stream in Camera Setup.",
}) => {
  const containerRef = useRef<HTMLDivElement>(null);
  const [dragging, setDragging] = useState<DragTarget>(null);

  const clamp = (v: number) => Math.max(0.03, Math.min(0.97, Number(v.toFixed(3))));

  const handlePointerMove = (e: React.PointerEvent<SVGSVGElement>) => {
    if (!editable || !dragging || !onChange || !containerRef.current) return;
    const rect = containerRef.current.getBoundingClientRect();
    const nx = clamp((e.clientX - rect.left) / Math.max(rect.width, 1));
    const ny = clamp((e.clientY - rect.top) / Math.max(rect.height, 1));
    if (dragging === "p1") {
      onChange({ ...calibration, line_x1: nx, line_y1: ny });
    } else if (dragging === "p2") {
      onChange({ ...calibration, line_x2: nx, line_y2: ny });
    } else if (dragging === "inside") {
      onChange({ ...calibration, inside_ref_x: nx, inside_ref_y: ny });
    }
  };

  const stopDrag = () => setDragging(null);

  const midX = (calibration.line_x1 + calibration.line_x2) / 2;
  const midY = (calibration.line_y1 + calibration.line_y2) / 2;
  const dx = calibration.line_x2 - calibration.line_x1;
  const dy = calibration.line_y2 - calibration.line_y1;
  const len = Math.hypot(dx, dy) || 1;
  let nx = -dy / len;
  let ny = dx / len;
  const dot = nx * (calibration.inside_ref_x - midX) + ny * (calibration.inside_ref_y - midY);
  if (dot < 0) {
    nx = -nx;
    ny = -ny;
  }

  const frameRingClass =
    flashType === "ENTRY"
      ? "border-emerald-400 ring-4 ring-emerald-400/50"
      : flashType === "EXIT"
      ? "border-rose-500 ring-4 ring-rose-500/50"
      : "border-slate-700";
  const lineStroke =
    flashType === "ENTRY" ? "#10B981" : flashType === "EXIT" ? "#EF4444" : "#14B8A6";

  return (
    <div
      ref={containerRef}
      className={`relative w-full aspect-[16/10] bg-slate-900 rounded-xl overflow-hidden border select-none transition-all duration-150 ${frameRingClass}`}
    >
      {imageUrl ? (
        <img
          src={imageUrl}
          alt="Gate camera view"
          className="w-full h-full object-fill block"
          draggable={false}
          onError={onImageError}
        />
      ) : (
        <div className="w-full h-full flex flex-col items-center justify-center text-slate-400 p-6 text-center bg-gradient-to-b from-slate-900 to-slate-950">
          <div className="w-12 h-12 rounded-full border border-slate-700 flex items-center justify-center mb-3 text-teal-400 font-mono text-xs">
            GATE
          </div>
          <p className="text-xs max-w-sm leading-relaxed">{emptyLabel}</p>
        </div>
      )}

      <svg
        viewBox="0 0 1000 625"
        preserveAspectRatio="none"
        className={`absolute inset-0 w-full h-full ${editable ? "cursor-crosshair" : "pointer-events-none"}`}
        onPointerMove={handlePointerMove}
        onPointerUp={stopDrag}
        onPointerLeave={stopDrag}
      >
        {/* Deadband ribbon (crossing margin preview while calibrating) */}
        {editable && hysteresisMargin > 0 && (
          <polygon
            points={[
              `${(calibration.line_x1 + nx * hysteresisMargin) * 1000},${(calibration.line_y1 + ny * hysteresisMargin) * 625}`,
              `${(calibration.line_x2 + nx * hysteresisMargin) * 1000},${(calibration.line_y2 + ny * hysteresisMargin) * 625}`,
              `${(calibration.line_x2 - nx * hysteresisMargin) * 1000},${(calibration.line_y2 - ny * hysteresisMargin) * 625}`,
              `${(calibration.line_x1 - nx * hysteresisMargin) * 1000},${(calibration.line_y1 - ny * hysteresisMargin) * 625}`,
            ].join(" ")}
            fill="rgba(20, 184, 166, 0.16)"
            stroke="rgba(20, 184, 166, 0.38)"
            strokeWidth="1"
            strokeDasharray="4 4"
            pointerEvents="none"
          />
        )}

        {/* Gate Line */}
        <line
          x1={calibration.line_x1 * 1000}
          y1={calibration.line_y1 * 625}
          x2={calibration.line_x2 * 1000}
          y2={calibration.line_y2 * 625}
          stroke={lineStroke}
          strokeWidth={flashType ? "6" : "4"}
          strokeDasharray="12 8"
        />

        {/* Entry arrow pointing OUTSIDE -> INSIDE */}
        <line
          x1={(midX - nx * 0.08) * 1000}
          y1={(midY - ny * 0.08) * 625}
          x2={(midX + nx * 0.10) * 1000}
          y2={(midY + ny * 0.10) * 625}
          stroke="#10B981"
          strokeWidth="3.5"
        />
        <circle
          cx={(midX + nx * 0.10) * 1000}
          cy={(midY + ny * 0.10) * 625}
          r="6"
          fill="#10B981"
        />

        {/* Inside Campus Marker */}
        <g transform={`translate(${calibration.inside_ref_x * 1000}, ${calibration.inside_ref_y * 625})`}>
          <rect x="-78" y="-16" width="156" height="32" rx="8" fill="rgba(16,185,129,0.9)" />
          <text
            x="0"
            y="5"
            textAnchor="middle"
            fill="#FFFFFF"
            fontSize="14"
            fontWeight="700"
            fontFamily="sans-serif"
          >
            INSIDE CAMPUS
          </text>
          {editable && (
            <circle
              cx="0"
              cy="0"
              r="18"
              fill="transparent"
              stroke="#FFFFFF"
              strokeWidth="2"
              className="cursor-grab"
              onPointerDown={(e) => {
                e.stopPropagation();
                setDragging("inside");
              }}
            />
          )}
        </g>

        <g
          transform={`translate(${Math.max(90, Math.min(910, (midX - nx * 0.20) * 1000))}, ${Math.max(
            26,
            Math.min(595, (midY - ny * 0.20) * 625)
          )})`}
        >
          <rect x="-82" y="-15" width="164" height="30" rx="8" fill="rgba(15,23,42,0.85)" stroke="#64748B" />
          <text
            x="0"
            y="5"
            textAnchor="middle"
            fill="#E2E8F0"
            fontSize="13"
            fontWeight="700"
            fontFamily="sans-serif"
          >
            OUTSIDE CAMPUS
          </text>
        </g>

        {/* Bus Bounding Boxes */}
        {tracks.map((t) => {
          const rx = t.x1 * 1000;
          const ry = t.y1 * 625;
          const rw = Math.max(4, (t.x2 - t.x1) * 1000);
          const rh = Math.max(4, (t.y2 - t.y1) * 625);
          return (
            <g key={t.track_id}>
              <rect
                x={rx}
                y={ry}
                width={rw}
                height={rh}
                fill="rgba(56, 189, 248, 0.12)"
                stroke="#38BDF8"
                strokeWidth="3"
                rx="4"
              />
              <circle cx={rx + rw / 2} cy={ry + rh} r="5" fill="#14B8A6" stroke="#FFFFFF" strokeWidth="1.5" />
              <rect x={rx} y={Math.max(0, ry - 26)} width="128" height="24" rx="4" fill="#0284C7" />
              <text
                x={rx + 8}
                y={Math.max(16, ry - 9)}
                fill="#FFFFFF"
                fontSize="13"
                fontWeight="700"
                fontFamily="monospace"
              >
                Bus #{t.track_id} ({Math.round(t.conf * 100)}%)
              </text>
            </g>
          );
        })}

        {/* Draggable Endpoints */}
        {editable && (
          <>
            <circle
              cx={calibration.line_x1 * 1000}
              cy={calibration.line_y1 * 625}
              r="11"
              fill="#14B8A6"
              stroke="#FFFFFF"
              strokeWidth="3"
              className="cursor-grab"
              onPointerDown={(e) => {
                e.stopPropagation();
                setDragging("p1");
              }}
            />
            <circle
              cx={calibration.line_x2 * 1000}
              cy={calibration.line_y2 * 625}
              r="11"
              fill="#14B8A6"
              stroke="#FFFFFF"
              strokeWidth="3"
              className="cursor-grab"
              onPointerDown={(e) => {
                e.stopPropagation();
                setDragging("p2");
              }}
            />
          </>
        )}
      </svg>

      {lastEventText && (
        <div className="absolute top-3 left-3 px-3 py-1.5 rounded-lg text-xs font-semibold shadow-md border bg-slate-900/90 text-teal-200 border-teal-500/60 backdrop-blur-sm">
          {lastEventText}
        </div>
      )}
    </div>
  );
};
