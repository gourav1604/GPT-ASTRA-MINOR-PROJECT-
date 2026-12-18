import { ArrowDownLeft, ArrowUpRight, Video } from "lucide-react";
import "./monitor.css";

export type Direction = "ENTRY" | "EXIT";

declare const __GATE_PHOTOS__: boolean;

// The public checkout has no campus media. Provide a direction diagram offline.
function directionDiagram(direction: Direction) {
  const entering = direction === "ENTRY";
  const svg = `<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 640 360">
    <rect width="640" height="360" fill="#254257"/>
    <path fill="#366252" d="M0 135 Q80 72 148 155 L535 151 Q590 88 640 113V360H0Z"/>
    <path fill="#414b5c" stroke="#bec5c8" stroke-width="6" d="M110 152L-60 366H700L530 152Z"/>
    <path d="M0 300H640" stroke="#ffce51" stroke-width="4" stroke-dasharray="24 12"/>
    <g transform="translate(${entering ? 206 : 182} 82)">
      <rect width="197" height="190" x="16" y="12" rx="16" fill="#0e1d2d"/>
      <rect width="228" height="180" rx="14" fill="#ffc53b"/>
      <rect x="10" y="12" width="208" height="${entering ? 75 : 100}" rx="9" fill="#1b2c3f"/>
      <text x="114" y="45" fill="white" text-anchor="middle" font-family="sans-serif" font-size="20" font-weight="bold">SISTec</text>
      <g fill="${entering ? "#c03944" : "white"}"><circle cx="27" cy="147" r="12"/><circle cx="201" cy="147" r="12"/></g>
      <path stroke="#153048" stroke-width="6" d="M60 145h108M60 155h108"/>
    </g>
    <path d="M0 38V-38M-24 -14L0 -38L24 -14" transform="translate(512 175) rotate(${entering ? 0 : 180})"
      stroke="${entering ? "#4dffae" : "#ff8891"}" stroke-width="10" stroke-linecap="round" stroke-linejoin="round" fill="none"/>
  </svg>`;
  return "data:image/svg+xml," + encodeURIComponent(svg);
}

export function referencePhoto(direction: Direction) {
  if (!__GATE_PHOTOS__) return directionDiagram(direction);
  return direction === "ENTRY" ? "/sistec-entry.webp" : "/sistec-exit.webp";
}

export function DirectionTag({ direction }: { direction: Direction }) {
  const exit = direction === "EXIT";
  const Icon = exit ? ArrowDownLeft : ArrowUpRight;
  return <span className={exit ? "am-tag am-exit" : "am-tag"}><Icon size={16} />{exit ? "Exit" : "Entry"}</span>;
}

/** Static, outside-facing reference. This component never creates a crossing. */
export function GatePreview({ direction = "ENTRY" }: { direction?: Direction }) {
  const exit = direction === "EXIT";
  return (
    <div className={exit ? "am-example am-exit" : "am-example"} aria-live="polite">
      <img
        src={referencePhoto(direction)}
        alt={exit ? "Example of a SISTec bus leaving campus, front view" : "Example of a SISTec bus entering campus, rear view"}
      />
      <div className="am-example-box" aria-hidden="true"><span>BUS</span></div>
      <div className="am-example-line" aria-hidden="true" />
      <DirectionTag direction={direction} />
      <span className="am-reference">Reference image</span>
      <span className="am-view"><Video size={15} />SISTec · Outside view</span>
    </div>
  );
}
