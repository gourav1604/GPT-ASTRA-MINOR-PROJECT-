import { useEffect, useRef, useState, type ReactNode } from "react";
import {
  ArrowDown, ArrowDownLeft, ArrowUp, ArrowUpRight, BusFront, ChevronLeft, ChevronRight,
  Expand, Images, Info, X,
} from "lucide-react";
import "./monitor.css";
import "./gate.css";

export type Direction = "ENTRY" | "EXIT";
declare const __GATE_SCENES__: boolean;
declare const __GATE_PHOTOS__: boolean;

export function DirectionTag({ direction }: { direction: Direction }) {
  const exit = direction === "EXIT";
  const Icon = exit ? ArrowDownLeft : ArrowUpRight;
  return <span className={exit ? "am-tag am-exit" : "am-tag"}><Icon size={16} />{exit ? "Exit" : "Entry"}</span>;
}

// Both bus illustrations look in the direction of travel.
function diagram(entering: boolean) {
  const sign = entering ? "IN" : "OUT";
  const svg = `<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 640 480">
    <rect width="640" height="480" fill="#b0d5ec"/>
    <path fill="#396859" d="M0 120Q80 25 150 142L520 142Q591 41 640 103V480H0Z"/>
    <path fill="#535e6b" stroke="#ccd4da" stroke-width="6" d="M182 193L0 435V480H640V435L458 193Z"/>
    ${[126, 454].map(x => `<g transform="translate(${x} 120)">
      <rect width="60" height="185" rx="4" fill="#7a4840"/>
      <rect x="5" y="10" width="50" height="38" rx="2" fill="#1f549d"/>
      <text x="30" y="35" text-anchor="middle" fill="white" font-family="sans-serif" font-weight="bold" font-size="19">${sign}</text>
    </g>`).join("")}
    <g transform="translate(209 ${entering ? 123 : 88})">
      <rect x="12" y="21" width="198" height="196" rx="16" fill="#112237"/>
      <rect width="222" height="196" rx="14" fill="#ffc53b"/>
      <rect x="10" y="12" width="202" height="76" rx="9" fill="#1b2c3f"/>
      <text x="111" y="48" fill="white" text-anchor="middle" font-family="sans-serif" font-size="24" font-weight="bold">SISTec</text>
      <g fill="#b32333"><circle cx="27" cy="163" r="13"/><circle cx="195" cy="163" r="13"/></g>
      <path stroke="#153048" stroke-width="6" d="M65 158h92M65 169h92"/>
    </g>
  </svg>`;
  return "data:image/svg+xml," + encodeURIComponent(svg);
}

type View = {
  sign?: "IN" | "OUT";
  approaching?: boolean;
  title: string;
  detail: string;
  src: string;
  alt: string;
};

const scenes: View[] = [
  {
    sign: "IN", title: "Campus entry", detail: "Rear view · Entering campus",
    src: __GATE_SCENES__ ? "/sistec-gate/entry.webp" : diagram(true),
    alt: "Rear and side of a yellow SISTec bus entering campus through the IN gate",
  },
  {
    sign: "OUT", title: "Campus exit", detail: "Rear view · Moving away from the camera",
    src: __GATE_SCENES__ ? "/sistec-gate/exit.webp" : diagram(false),
    alt: "Rear of a yellow SISTec bus leaving campus through the OUT gate",
  },
];

const originals: View[] = [
  { sign: "IN", approaching: true, title: "Entry gate", detail: "Into campus", src: "/sistec-gate/in.jpg",
    alt: "Blue IN signs on both pillars of the tree-lined entrance" },
  { sign: "OUT", title: "Exit gate", detail: "Out of campus", src: "/sistec-gate/out.jpg",
    alt: "Blue OUT signs beside the yellow guard room" },
  { title: "Side view", detail: "Main gate", src: "/sistec-gate/side.jpg",
    alt: "Side view of the white metal gate and red pillars" },
];

function GateBadge({ sign, approaching }: Pick<View, "sign" | "approaching">) {
  if (!sign) return null;
  const Icon = approaching ? ArrowDown : ArrowUp;
  return <span className="gate-badge" data-sign={sign}><Icon aria-hidden size={16} strokeWidth={2.6} />{sign}</span>;
}

function GateDialog({ views, initial, label, close }: {
  views: View[]; initial: number; label: string; close: () => void;
}) {
  const dialog = useRef<HTMLDialogElement>(null);
  const [index, setIndex] = useState(initial);
  const current = views[index];
  function move(step: number) {
    setIndex(value => (value + step + views.length) % views.length);
  }

  useEffect(() => {
    const el = dialog.current!;
    el.showModal();
    return () => el.close();
  }, []);

  return (
    <dialog className="am-modal gate-dialog" aria-label="Main gate gallery" ref={dialog}
      onCancel={close} onClick={e => { if (e.target === e.currentTarget) close(); }}
      onKeyDown={e => {
        if (e.key === "ArrowRight") move(1);
        if (e.key === "ArrowLeft") move(-1);
      }}>
      <div className="am-bar">
        <div className="group" aria-live="polite"><GateBadge sign={current.sign} approaching={current.approaching} /><h2>{current.title}</h2></div>
        <button className="am-btn" onClick={close} aria-label="Close gallery"><X size={18} /></button>
      </div>
      <img src={current.src} alt={current.alt} />
      <div className="am-bar">
        <span>{label} · {current.detail}</span>
        <div className="group">
          <button className="am-btn" onClick={() => move(-1)} aria-label="Previous image"><ChevronLeft size={17} /></button>
          <span>{index + 1} / {views.length}</span>
          <button className="am-btn" onClick={() => move(1)} aria-label="Next image"><ChevronRight size={17} /></button>
        </div>
      </div>
    </dialog>
  );
}

/** Read-only illustrations and original photos. Never calls the camera or event APIs. */
export function GatePreview({ compact, example, expand }: {
  compact?: boolean; example?: string | null; expand?: ReactNode;
}) {
  const [photos, setPhotos] = useState(__GATE_PHOTOS__ && example === "photos");
  const [opened, setOpened] = useState<number | null>(example === "ENTRY" ? 0 : example === "EXIT" ? 1 : null);
  const views = photos ? originals : scenes;
  const label = photos ? "Original photo" : __GATE_SCENES__ ? "Simulated view" : "Direction diagram";

  return (
    <div className={compact ? "gate compact" : "gate"}>
      {!compact && <div className="gate-toolbar">
        <div>
          <h2>SISTec main gate</h2>
          <p>{photos ? "View from inside campus" : "IN from outside · OUT from inside campus"}</p>
        </div>
        <div className="group">
          {__GATE_PHOTOS__ && <div className="switches" role="group" aria-label="Preview type">
            <button className="choice" aria-pressed={!photos} onClick={() => setPhotos(false)}><BusFront /> Bus preview</button>
            <button className="choice" aria-pressed={photos} onClick={() => setPhotos(true)}><Images /> Gate photos</button>
          </div>}
          {expand}
        </div>
      </div>}
      <div className={photos ? "gate-grid originals" : "gate-grid"}>
        {views.map((view, i) => (
          <button key={view.src} className="gate-frame" aria-label={`Enlarge ${view.title.toLowerCase()}`} onClick={() => setOpened(i)}>
            <img src={view.src} alt={view.alt} />
            <GateBadge sign={view.sign} approaching={view.approaching} />
            <span className="gate-enlarge"><Expand size={16} /></span>
            <span className="gate-caption">
              <strong>{view.title}</strong>
              {!compact && <span>{view.detail}</span>}
            </span>
          </button>
        ))}
      </div>
      {!compact && <div className="gate-note">
        <Info size={15} />
        {photos ? "Original campus photos" : __GATE_SCENES__ ? "Simulated bus views" : "Direction diagrams"} · No crossings are recorded here.
      </div>}
      {opened !== null && <GateDialog views={views} initial={opened} label={label} close={() => setOpened(null)} />}
    </div>
  );
}
