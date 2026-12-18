import { useId, useRef, type KeyboardEvent, type PointerEvent } from "react";

export interface CalibrationValues {
  line_x1: number;
  line_y1: number;
  line_x2: number;
  line_y2: number;
  inside_ref_x: number;
  inside_ref_y: number;
}

export interface Line extends CalibrationValues {
  hysteresis_margin: number;
}

type Props = {
  imageUrl: string;
  calibration: Line;
  onChange?: (next: Line) => void;
  onImageError?: () => void;
};

export function normal(line: CalibrationValues) {
  const midX = (line.line_x1 + line.line_x2) / 2;
  const midY = (line.line_y1 + line.line_y2) / 2;
  const dx = line.line_x2 - line.line_x1;
  const dy = line.line_y2 - line.line_y1;
  const length = Math.hypot(dx, dy);
  const dot = (-dy * (line.inside_ref_x - midX) + dx * (line.inside_ref_y - midY)) / (length || 1);
  const scale = (dot < 0 ? -1 : 1) / (length || 1);
  return { x: -dy * scale, y: dx * scale, midX, midY, length, separation: Math.abs(dot) };
}

const clamp = (v: number) => Math.min(0.98, Math.max(0.02, Number(v.toFixed(4))));

/** Move the inside point perpendicular to the line (including tilted and vertical gates). */
export function flipLine(line: Line): Line {
  const { x, y, midX, midY } = normal(line);
  return { ...line, inside_ref_x: clamp(midX - 0.26 * x), inside_ref_y: clamp(midY - 0.26 * y) };
}

type Handle = "left" | "right" | "inside";
const points = {
  left: ["line_x1", "line_y1", "First endpoint"],
  right: ["line_x2", "line_y2", "Second endpoint"],
  inside: ["inside_ref_x", "inside_ref_y", "Inside campus"],
} as const;

/** The image defines the surface size, so phone rotation never changes the coordinate space. */
export function VirtualLineCanvas({ imageUrl, calibration: line, onChange, onImageError }: Props) {
  const surface = useRef<HTMLDivElement>(null);
  const id = useId();
  const { x, y, midX, midY } = normal(line);
  const { line_x1: ax, line_y1: ay, line_x2: bx, line_y2: by, hysteresis_margin: margin } = line;
  const offsetX = x * margin;
  const offsetY = y * margin;

  function move(handle: Handle, px: number, py: number) {
    const [keyX, keyY] = points[handle];
    onChange?.({ ...line, [keyX]: clamp(px), [keyY]: clamp(py) });
  }

  function drag(event: PointerEvent<HTMLButtonElement>, handle: Handle) {
    if (!event.currentTarget.hasPointerCapture(event.pointerId)) return;
    const rect = surface.current?.getBoundingClientRect();
    if (rect?.width && rect.height) {
      move(handle, (event.clientX - rect.left) / rect.width, (event.clientY - rect.top) / rect.height);
    }
  }

  function nudge(event: KeyboardEvent, handle: Handle) {
    const [keyX, keyY] = points[handle];
    const step = event.shiftKey ? 0.05 : 0.005;
    const dx = event.key === "ArrowLeft" ? -step : event.key === "ArrowRight" ? step : 0;
    const dy = event.key === "ArrowUp" ? -step : event.key === "ArrowDown" ? step : 0;
    if (!dx && !dy) return;
    event.preventDefault();
    move(handle, line[keyX] + dx, line[keyY] + dy);
  }

  return (
    <div className="am-canvas" ref={surface}>
      <img src={imageUrl} alt="Camera calibration frame" draggable={false} onError={onImageError} />
      <svg className="am-line" viewBox="0 0 1 1" preserveAspectRatio="none" aria-hidden="true">
        <defs>
          <marker id={id} markerUnits="userSpaceOnUse" markerWidth=".035" markerHeight=".05" refX="7" refY="5"
            viewBox="0 0 10 10" orient="auto">
            <path d="M0 0L10 5L0 10Z" fill="#4dffae" />
          </marker>
        </defs>
        {onChange && (
          <polygon
            points={[
              [ax + offsetX, ay + offsetY], [bx + offsetX, by + offsetY],
              [bx - offsetX, by - offsetY], [ax - offsetX, ay - offsetY],
            ].join(" ")}
            fill="#50f0ff" opacity=".22"
          />
        )}
        <line x1={ax} y1={ay} x2={bx} y2={by} stroke="#50f0ff" strokeWidth="3"
          vectorEffect="non-scaling-stroke" strokeDasharray="8 5" />
        <line x1={midX - x * 0.07} y1={midY - y * 0.07} x2={midX + x * 0.11} y2={midY + y * 0.11}
          stroke="#4dffae" strokeWidth="3" vectorEffect="non-scaling-stroke" markerEnd={`url(#${id})`} />
      </svg>
      {onChange && (Object.keys(points) as Handle[]).map((handle) => {
        const [keyX, keyY, name] = points[handle];
        return (
          <button
            key={handle}
            type="button"
            aria-label={name + " — drag or use arrow keys"}
            className={`am-handle ${handle === "inside" ? "am-inside" : ""}`}
            style={{ left: `${line[keyX] * 100}%`, top: `${line[keyY] * 100}%` }}
            onPointerDown={(e) => e.currentTarget.setPointerCapture(e.pointerId)}
            onPointerMove={(e) => drag(e, handle)}
            onKeyDown={(e) => nudge(e, handle)}
          >
            <span />
          </button>
        );
      })}
      <span className="am-zone"
        style={{ left: `clamp(47px, ${100 * line.inside_ref_x}%, 100% - 47px)`,
          top: `clamp(14px, ${line.inside_ref_y * 100}% ${line.inside_ref_y > .5 ? "+" : "-"} 24px, 100% - 14px)` }}>
        Campus side
      </span>
    </div>
  );
}
